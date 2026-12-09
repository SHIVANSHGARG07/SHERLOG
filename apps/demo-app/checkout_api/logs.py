"""JSON logs on stdout — the Loki half of design §8.2.

Two decisions worth stating:

1. **JSON, not prose.** Alloy parses fields; a regex over free text breaks the day
   somebody adds a word to a log line.
2. **`fingerprint` is computed here, not in the agent.** A fingerprint assembled at
   query time would differ between the incident window and the baseline, which is
   exactly the comparison that has to be trustworthy (`ErrorFingerprint.count_window`
   vs `count_baseline`).

Fingerprint shape: `ExceptionType:function:normalised-message`, digits and quoted
values collapsed, truncated to 200 chars (the schema's limit).
"""

from __future__ import annotations

import json
import os
import re
import sys
import traceback
import types
from datetime import UTC, datetime
from typing import Any, Final

from checkout_api.metrics import SERVICE

FINGERPRINT_MAX: Final = 200

# The log contract as data — asserted by tests so Alloy's parser cannot silently rot.
LOG_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "ts",
        "level",
        "service",
        "version",
        "git_sha",
        "route",
        "method",
        "status",
        "duration_ms",
        "fingerprint",
        "exc",
    }
)

_DIGITS = re.compile(r"\b\d+\b")
_HEX = re.compile(r"\b[0-9a-f]{8,}\b")
_QUOTED = re.compile(r"'[^']*'")


def normalise(message: str) -> str:
    """Collapse the parts that vary per request but mean the same thing."""
    text = _HEX.sub("<id>", message)
    text = _DIGITS.sub("N", text)
    text = _QUOTED.sub("'<x>'", text)
    return text[:FINGERPRINT_MAX]


def _innermost_function(exc: BaseException) -> str:
    tb: types.TracebackType | None = exc.__traceback__
    if tb is None:
        return "unknown"
    while tb.tb_next is not None:
        tb = tb.tb_next
    return tb.tb_frame.f_code.co_name


def fingerprint(exc: BaseException) -> str:
    """Stable, low-cardinality identity for one class of failure."""
    return f"{type(exc).__name__}:{_innermost_function(exc)}:{normalise(str(exc))}"[
        :FINGERPRINT_MAX
    ]


def _version() -> str:
    return os.environ.get("VERSION", "dev")


def _git_sha() -> str:
    return os.environ.get("GIT_SHA", "unknown")


def _now() -> str:
    """UTC, tz-aware, second precision. Same clock the incident window is computed from."""
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, separators=(",", ":"), default=str), file=sys.stdout, flush=True)


def access(route: str, method: str, status: int, duration_ms: float) -> None:
    _emit(
        {
            "ts": _now(),
            "level": "info",
            "service": SERVICE,
            "version": _version(),
            "git_sha": _git_sha(),
            "route": route,
            "method": method,
            "status": status,
            "duration_ms": round(duration_ms, 3),
            "fingerprint": "",
            "exc": None,
        }
    )


def failure(route: str, method: str, duration_ms: float, exc: BaseException) -> None:
    """The line F1 is found by: status 500 plus the traceback that caused it."""
    _emit(
        {
            "ts": _now(),
            "level": "error",
            "service": SERVICE,
            "version": _version(),
            "git_sha": _git_sha(),
            "route": route,
            "method": method,
            "status": 500,
            "duration_ms": round(duration_ms, 3),
            "fingerprint": fingerprint(exc),
            "exc": "".join(traceback.format_exception(exc)),
        }
    )
