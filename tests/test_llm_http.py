"""The HTTP model backend — offline tests with a fake transport.

What is asserted is the contract the whole eval rests on: a completion either validates
against the requested schema or raises. A backend that "tried its best" would let M1 be
measured against garbage the model never really said.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.error import URLError

import pytest
from pydantic import BaseModel

from sherlog.llm import http
from sherlog.llm.http import HttpBackend, ModelConfig, ModelError


class Answer(BaseModel):
    value: int
    label: str


def completion(content: str) -> dict[str, Any]:
    return {"choices": [{"message": {"content": content}}]}


def config() -> ModelConfig:
    return ModelConfig(base_url="http://model.invalid/v1", api_key="k", model="test-model")


def test_from_env_is_none_until_all_required_vars_are_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SHERLOG_MODEL_BASE_URL", raising=False)
    monkeypatch.delenv("SHERLOG_MODEL_NAME", raising=False)
    assert ModelConfig.from_env() is None

    monkeypatch.setenv("SHERLOG_MODEL_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("SHERLOG_MODEL_API_KEY", "ollama")
    monkeypatch.setenv("SHERLOG_MODEL_NAME", "qwen2.5:7b")
    cfg = ModelConfig.from_env()
    assert cfg is not None and cfg.model == "qwen2.5:7b" and cfg.api_key == "ollama"


def test_a_valid_completion_is_parsed_into_the_requested_schema(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_post(
        url: str, payload: dict[str, Any], headers: dict[str, str], _timeout: float
    ) -> Any:
        captured.update(url=url, payload=payload, headers=headers)
        return completion(json.dumps({"value": 7, "label": "ok"}))

    monkeypatch.setattr(http, "_post_json", fake_post)
    answer = HttpBackend(config()).complete_structured(Answer, "what is the answer?")

    assert answer == Answer(value=7, label="ok")
    assert captured["url"] == "http://model.invalid/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer k"
    assert captured["payload"]["model"] == "test-model"
    assert captured["payload"]["response_format"] == {"type": "json_object"}


def test_a_completion_that_is_not_json_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http, "_post_json", lambda *_a, **_k: completion("not json at all"))
    with pytest.raises(ModelError, match="unusable completion"):
        HttpBackend(config()).complete_structured(Answer, "q")


def test_json_that_violates_the_schema_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http, "_post_json", lambda *_a, **_k: completion('{"value": "nope"}'))
    with pytest.raises(ModelError, match="does not match Answer"):
        HttpBackend(config()).complete_structured(Answer, "q")


def test_a_transport_failure_raises_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise URLError("connection refused")

    monkeypatch.setattr(http, "urlopen", boom)
    with pytest.raises(ModelError, match="failed"):
        http._post_json("http://model.invalid/v1/chat/completions", {}, {}, 5.0)


def test_usage_is_summed_across_calls_for_the_m4_token_metric(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replies: list[dict[str, Any]] = [
        {**completion(json.dumps({"value": 1, "label": "a"})), "usage": {"total_tokens": 120}},
        {**completion(json.dumps({"value": 2, "label": "b"})), "usage": {"total_tokens": 80}},
        completion(json.dumps({"value": 3, "label": "c"})),
    ]
    monkeypatch.setattr(http, "_post_json", lambda *_a, **_k: replies.pop(0))

    backend = HttpBackend(config())
    assert backend.complete_structured(Answer, "q1") == Answer(value=1, label="a")
    assert backend.complete_structured(Answer, "q2") == Answer(value=2, label="b")
    backend.complete_structured(Answer, "q3")

    assert backend.calls == 3
    assert backend.total_tokens == 200
