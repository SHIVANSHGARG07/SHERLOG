"""Read-only clients for the four telemetry sources.

Three rules, and each one is a bug that was easy to write:

1. **Only reads exist here.** The kubectl and git helpers take an allowlist of read verbs;
   anything else raises ``MutationRefused`` before a process is spawned. That is what makes
   "investigation is structurally read-only" (ADR-0002, M2) a property of the code rather than
   a promise in a prompt.
2. **A backend failure raises.** Returning ``[]`` when Loki is down would make "nothing
   matched" and "nothing was asked" indistinguishable — the exact ambiguity the abstain path
   exists to avoid.
3. **This is the only place credentials are read**, from the environment, once per server.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping
from typing import Any, Final
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

KUBECTL_READ_VERBS: Final = frozenset(
    {"get", "describe", "logs", "top", "explain", "api-resources"}
)
GIT_READ_VERBS: Final = frozenset(
    {"log", "show", "diff", "rev-parse", "describe", "ls-files", "blame"}
)

DEFAULT_TIMEOUT_S: Final = 10.0


class BackendError(RuntimeError):
    """The source could not be read. Never swallowed."""


class MutationRefused(RuntimeError):
    """A mutating command reached the investigation client. This is a bug, not an error path."""


def loki_url() -> str:
    return os.environ.get("SHERLOG_LOKI_URL", "http://localhost:3100")


def prom_url() -> str:
    return os.environ.get("SHERLOG_PROM_URL", "http://localhost:9090")


def kube_context() -> str:
    return os.environ.get("SHERLOG_KUBE_CONTEXT", "kind-sherlog")


def namespace() -> str:
    return os.environ.get("SHERLOG_NAMESPACE", "sherlog")


def repo_path() -> str:
    return os.environ.get("SHERLOG_REPO", ".")


def _get_json(url: str, params: Mapping[str, str], timeout: float = DEFAULT_TIMEOUT_S) -> Any:
    query = urlencode(params)
    target = f"{url}?{query}" if query else url
    try:
        with urlopen(target, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise BackendError(f"GET {url} failed: {exc}") from exc


def loki_lines(selector: str, start_s: float, end_s: float, limit: int) -> list[dict[str, Any]]:
    """Logql lines in a window, newest first. Fetches `limit + 1` so truncation is visible."""
    payload = _get_json(
        f"{loki_url()}/loki/api/v1/query_range",
        {
            "query": selector,
            "start": str(int(start_s * 1_000_000_000)),
            "end": str(int(end_s * 1_000_000_000)),
            "limit": str(limit + 1),
            "direction": "backward",
        },
    )
    streams = payload.get("data", {}).get("result", [])
    return [
        {"ts": timestamp, "line": line, "labels": stream.get("stream", {})}
        for stream in streams
        for timestamp, line in stream.get("values", [])
    ]


def prom_instant(query: str) -> list[dict[str, Any]]:
    payload = _get_json(f"{prom_url()}/api/v1/query", {"query": query})
    return [
        {"metric": sample["metric"], "value": sample["value"][1]}
        for sample in payload.get("data", {}).get("result", [])
    ]


def prom_range(query: str, start_s: float, end_s: float, step_s: int) -> list[dict[str, Any]]:
    payload = _get_json(
        f"{prom_url()}/api/v1/query_range",
        {"query": query, "start": str(start_s), "end": str(end_s), "step": f"{step_s}s"},
    )
    return [
        {"metric": sample["metric"], "values": [value for _, value in sample.get("values", [])]}
        for sample in payload.get("data", {}).get("result", [])
    ]


def kubectl(*args: str) -> str:
    """`kubectl get|describe|logs|top|explain` only — see KUBECTL_READ_VERBS."""
    if not args or args[0] not in KUBECTL_READ_VERBS:
        raise MutationRefused(f"kubectl {args[0] if args else '<nothing>'} is not a read verb")
    command = ["kubectl", "--context", kube_context(), "-n", namespace(), *args]
    return _run(command, "kubectl")


def kubectl_json(*args: str) -> Any:
    return json.loads(kubectl(*args, "-o", "json"))


def git(*args: str) -> str:
    """`git log|show|diff|rev-parse|...` only — see GIT_READ_VERBS."""
    if not args or args[0] not in GIT_READ_VERBS:
        raise MutationRefused(f"git {args[0] if args else '<nothing>'} is not a read verb")
    return _run(["git", "-C", repo_path(), *args], "git")


def _run(command: list[str], what: str) -> str:
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BackendError(f"{what} could not run: {exc}") from exc
    if completed.returncode != 0:
        raise BackendError(f"{what} failed: {completed.stderr.strip()[:400]}")
    return completed.stdout
