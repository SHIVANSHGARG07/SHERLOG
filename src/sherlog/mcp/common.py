"""The envelope every MCP tool returns, plus the per-run state that makes it safe.

Four servers (logs, metrics, k8s, git) are only swappable because they answer with the same
bounded ``ToolResult``: the model cannot tell which backend it is talking to. Everything here
exists to keep that true --

* **Bounded rows.** A tool never hands the model an unbounded table. ``total_matches`` states
  how much was left out, so "50 rows" can never be mistaken for "50 events happened".
* **A stated total.** ``truncated`` and ``total_matches`` are validated together by the schema,
  so a lying envelope is a validation error rather than a subtle bias.
* **Redaction.** Log and manifest text is the most likely place for a token to appear; it is
  redacted before the model sees it, not after something goes wrong.
* **Dedupe.** A repeated (tool, args) pair costs nothing and is recorded as a cache hit, which
  is what lets a fixture prove the gateway behaved instead of hiding a bug (fixtures.py rule 2).
* **Budget.** Counting calls here means M9 (<= 25 calls per incident) is enforced in one place
  instead of being a claim in a report.

Investigation is read-only by construction (ADR-0002): nothing in this module can mutate.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, Protocol

from sherlog.schemas import MAX_ROWS, Source, ToolResult, UtcDatetime

MAX_SUMMARY: Final = 600
DEFAULT_MAX_CALLS: Final = 25

_REDACTIONS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (
        re.compile(r"(?i)(authorization:\s*bearer\s+)[\w\-.=+/]{8,}"),
        r"\1[redacted]",
    ),
    (
        re.compile(
            r"(?i)\b(password|passwd|secret|token|api[_-]?key)(\s*[=:]\s*)[^\s,;\"']{3,}",
        ),
        r"\1\2[redacted]",
    ),
)


def redact(text: str) -> str:
    """Remove the credential shapes that actually show up in logs and manifests."""
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def cache_key(tool: str, args: dict[str, Any]) -> str:
    """Identity of a call. The same function the fixture format uses for its dedupe check."""
    return json.dumps({"tool": tool, "args": args}, sort_keys=True)


class ToolBudgetExceeded(RuntimeError):
    """Raised instead of quietly making the 26th call."""


@dataclass(frozen=True, slots=True)
class Call:
    """One invocation, as a fixture will record it."""

    tool: str
    args: dict[str, Any]
    cached: bool


class Journal(Protocol):
    """Where envelopes come from when a run is recorded or replayed (D9).

    Implemented in `sherlog.mcp.journal`, declared here structurally so the dependency runs
    one way: journal -> common. The Gateway must not import the recording layer.
    """

    def lookup(self, tool: str, args: dict[str, Any], /) -> tuple[ToolResult, bool] | None: ...

    def record(
        self, tool: str, args: dict[str, Any], result: ToolResult, cached: bool, /
    ) -> None: ...


@dataclass
class Gateway:
    """Per-run state. One instance per investigation, never shared between incidents."""

    source: Source
    max_calls: int = DEFAULT_MAX_CALLS
    journal: Journal | None = None
    _cache: dict[str, ToolResult] = field(default_factory=dict, repr=False)
    _calls: list[Call] = field(default_factory=list, repr=False)

    def _serve(self, tool: str, args: dict[str, Any]) -> ToolResult | None:
        """A recorded answer, if this run is a replay. None means "compute it live"."""
        if self.journal is None:
            return None
        recorded = self.journal.lookup(tool, args)
        if recorded is None:
            return None
        # The budget holds in replay too: a 40-call fixture must not bypass M9 silently.
        if self.spent >= self.max_calls:
            raise ToolBudgetExceeded(
                f"{tool}: replaying call {self.spent + 1} exceeds the {self.max_calls}-call "
                "budget (M9)"
            )
        result, cached = recorded
        self._calls.append(Call(tool=tool, args=args, cached=cached))
        return result

    def _write_down(
        self, tool: str, args: dict[str, Any], result: ToolResult, *, cached: bool
    ) -> None:
        if self.journal is not None:
            self.journal.record(tool, args, result, cached)

    @property
    def calls(self) -> Sequence[Call]:
        return tuple(self._calls)

    @property
    def spent(self) -> int:
        return len(self._calls)

    def envelope(
        self,
        *,
        tool: str,
        args: dict[str, Any],
        query: str,
        rows: Sequence[dict[str, Any]],
        total_matches: int,
        duration_ms: int,
        summary: str,
        as_of: UtcDatetime | None = None,
    ) -> ToolResult:
        """Build the one envelope a tool is allowed to return.

        Raises rather than silently fixing a bad summary: a summary that does not fit the
        packet is a caller bug, and truncating it here would hide which tool wrote nonsense.
        """
        if not summary.strip():
            raise ValueError("summary must not be empty")
        if len(summary) > MAX_SUMMARY:
            raise ValueError(f"summary is {len(summary)} chars, budget is {MAX_SUMMARY}")

        key = cache_key(tool, args)

        # A replay answers from the fixture and never reaches a backend (M6). Validation
        # above still runs: a server that writes an oversized summary is a bug in either
        # mode, and silently passing it only in replay would hide it exactly where it counts.
        replayed = self._serve(tool, args)
        if replayed is not None:
            return replayed

        previous = self._cache.get(key)
        if previous is not None:
            self._calls.append(Call(tool=tool, args=args, cached=True))
            self._write_down(tool, args, previous, cached=True)
            return previous

        if self.spent >= self.max_calls:
            raise ToolBudgetExceeded(
                f"{tool}: call {self.spent + 1} exceeds the {self.max_calls}-call budget (M9)"
            )

        kept = [_redact_row(row) for row in rows[:MAX_ROWS]]
        result = ToolResult(
            source=self.source,
            query=query,
            as_of=as_of or datetime.now(UTC),
            summary=redact(summary),
            rows=kept,
            total_matches=total_matches,
            truncated=total_matches > len(kept),
            duration_ms=duration_ms,
        )
        self._cache[key] = result
        self._calls.append(Call(tool=tool, args=args, cached=False))
        self._write_down(tool, args, result, cached=False)
        return result


def _redact_row(row: dict[str, Any]) -> dict[str, Any]:
    """Rows are model-facing too, so string values get the same treatment as summaries."""
    return {k: redact(v) if isinstance(v, str) else v for k, v in row.items()}


def stable_id(*parts: str) -> str:
    """Short, stable identifier for a fixture or a log line. Not a security primitive."""
    return hashlib.sha256(":".join(parts).encode()).hexdigest()[:12]
