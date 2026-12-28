"""The HTTP model backend — one OpenAI-compatible client for Groq, Gemini and Ollama.

D3 makes the model a replaceable part: the graph asks for `complete_structured(schema)` and
gets a validated object back. Every free-tier option (Groq, Gemini's OpenAI endpoint) and
local Ollama speak the same chat-completions shape, so one adapter covers them all and
swapping providers is environment only.

Configuration, read once from the environment:
    SHERLOG_MODEL_BASE_URL   e.g. https://api.groq.com/openai/v1
    SHERLOG_MODEL_API_KEY    the free-tier key (empty string allowed for local Ollama)
    SHERLOG_MODEL_NAME       the model id the provider expects

Failure is loud by design: a non-2xx response, a completion that is not JSON, or JSON that
does not validate against the schema all raise `ModelError` — never a silently coerced
"best effort" object.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Any, TypeVar
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


class ModelError(RuntimeError):
    """The model backend could not produce a usable structured answer."""


@dataclass(frozen=True, slots=True)
class ModelConfig:
    base_url: str
    api_key: str
    model: str
    timeout_s: float = 60.0

    @classmethod
    def from_env(cls) -> ModelConfig | None:
        base_url = os.environ.get("SHERLOG_MODEL_BASE_URL", "").strip()
        model = os.environ.get("SHERLOG_MODEL_NAME", "").strip()
        if not base_url or not model:
            return None
        return cls(
            base_url=base_url,
            api_key=os.environ.get("SHERLOG_MODEL_API_KEY", "").strip(),
            model=model,
        )


def _post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float) -> Any:
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise ModelError(f"POST {url} failed: {exc}") from exc


class HttpBackend:
    """`complete_structured` over a chat-completions endpoint."""

    def __init__(self, config: ModelConfig) -> None:
        self._config = config
        self._url = f"{config.base_url.rstrip('/')}/chat/completions"
        self._headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config.api_key}",
        }
        # M4's portable cost metric: tokens per incident, summed across calls.
        self.total_tokens = 0
        # M3 asks for model time and wall clock *separately*: free-tier rate limits stretch
        # the wall clock without the system being slow. This is the model half.
        self.model_ms = 0
        self.calls = 0

    def complete_structured(self, schema: type[T], prompt: str) -> T:
        body: dict[str, Any] = {
            "model": self._config.model,
            "messages": [
                {"role": "system", "content": "You answer with JSON only, no prose."},
                {
                    "role": "user",
                    "content": f"{prompt}\n\nRespond with JSON matching this schema:\n"
                    f"{json.dumps(schema.model_json_schema())}",
                },
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0,
        }
        started = time.monotonic()
        try:
            payload = _post_json(self._url, body, self._headers, self._config.timeout_s)
        finally:
            # Counted even when the call raises: a timeout is wall time the run spent waiting,
            # and hiding it would make a slow provider look like a fast one.
            self.model_ms += int((time.monotonic() - started) * 1000)
        self.calls += 1
        usage = payload.get("usage") if isinstance(payload, dict) else None
        tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
        if isinstance(tokens, int):
            self.total_tokens += tokens
        try:
            content = payload["choices"][0]["message"]["content"]
            data = json.loads(content)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise ModelError(f"unusable completion from {self._config.model}: {exc}") from exc
        try:
            return schema.model_validate(data)
        except ValidationError as exc:
            raise ModelError(
                f"completion does not match {schema.__name__}: {exc.error_count()} error(s)"
            ) from exc
