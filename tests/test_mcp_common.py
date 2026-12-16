"""Contract tests for the envelope every MCP tool returns (design §8, ADR-0002).

These are written against the *rules*, not the four servers: any future tool that returns a
`ToolResult` through `Gateway.envelope` inherits them. That is deliberate -- the failure mode
being guarded against is a fifth tool that quietly returns 5,000 rows because it bypassed the
envelope.
"""

from __future__ import annotations

import pytest

from sherlog.mcp.common import (
    DEFAULT_MAX_CALLS,
    MAX_SUMMARY,
    Gateway,
    ToolBudgetExceeded,
    cache_key,
    redact,
)
from sherlog.schemas import MAX_ROWS, Source, ToolResult

ROWS = [{"line": f"event {i}"} for i in range(120)]


def envelope(gateway: Gateway, *, rows: list[dict[str, str]] | None = None, tool: str = "query_logs",
             total: int | None = None, summary: str = "12 events matched") -> ToolResult:
    return gateway.envelope(
        tool=tool,
        args={"q": "SELECT"},
        query='{service="checkout-api"}',
        rows=rows if rows is not None else ROWS,
        total_matches=total if total is not None else len(rows if rows is not None else ROWS),
        duration_ms=42,
        summary=summary,
    )


def test_rows_are_bounded_and_the_envelope_admits_it() -> None:
    result = envelope(Gateway(source=Source.LOKI))
    assert len(result.rows) == MAX_ROWS
    assert result.truncated is True
    assert result.total_matches == 120


def test_an_exact_fit_is_not_reported_as_truncated() -> None:
    result = envelope(Gateway(source=Source.LOKI), rows=ROWS[:MAX_ROWS])
    assert len(result.rows) == MAX_ROWS
    assert result.truncated is False


def test_a_summary_that_does_not_fit_the_packet_raises_rather_than_being_trimmed() -> None:
    with pytest.raises(ValueError, match="budget"):
        envelope(Gateway(source=Source.LOKI), summary="x" * (MAX_SUMMARY + 1))
    with pytest.raises(ValueError, match="empty"):
        envelope(Gateway(source=Source.LOKI), summary="   ")


def test_credentials_are_redacted_in_summaries_and_rows() -> None:
    gateway = Gateway(source=Source.LOKI)
    result = gateway.envelope(
        tool="query_logs",
        args={"q": "SELECT"},
        query="{service=\"checkout-api\"}",
        rows=[{"line": "connecting with password=hunter2 to db"}],
        total_matches=1,
        duration_ms=3,
        summary="Authorization: Bearer abcdef1234567890 was rejected",
    )
    assert "hunter2" not in str(result.rows)
    assert "abcdef1234567890" not in result.summary
    assert "[redacted]" in result.summary


def test_a_repeated_call_is_a_cache_hit_and_does_not_spend_budget() -> None:
    gateway = Gateway(source=Source.PROM)
    first = envelope(gateway, tool="instant_query")
    second = envelope(gateway, tool="instant_query")

    assert first is second
    assert [c.cached for c in gateway.calls] == [False, True]
    assert gateway.spent == 2


def test_the_budget_stops_at_the_limit_named_in_the_design() -> None:
    gateway = Gateway(source=Source.K8S, max_calls=3)
    for i in range(3):
        envelope(gateway, tool=f"tool_{i}")
    with pytest.raises(ToolBudgetExceeded, match="budget"):
        envelope(gateway, tool="one_too_many")
    assert gateway.spent == 3


def test_the_cache_key_is_stable_under_key_order() -> None:
    assert cache_key("t", {"a": 1, "b": 2}) == cache_key("t", {"b": 2, "a": 1})
    assert cache_key("t", {"a": 1}) != cache_key("u", {"a": 1})


def test_redaction_leaves_ordinary_text_alone() -> None:
    assert redact("pool exhausted after 5 retries") == "pool exhausted after 5 retries"
