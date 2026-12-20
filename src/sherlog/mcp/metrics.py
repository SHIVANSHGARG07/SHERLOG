"""The metrics server: Prometheus, PromQL, read-only.

PromQL is already a read language, so the tool surface is thin on purpose: the model writes the
query, this server bounds the answer. Both tools return a ToolResult, so "how many series came
back" is visible instead of implied.
"""

from __future__ import annotations

import time
from typing import Any

from mcp.server.mcpserver import MCPServer

from sherlog.mcp import backends
from sherlog.mcp.common import Gateway
from sherlog.schemas import Source, ToolResult

MAX_MINUTES = 24 * 60
MAX_STEP_S = 300

server = MCPServer(
    name="sherlog-metrics",
    instructions="Read-only Prometheus access. Every answer is a bounded ToolResult.",
)
_GATEWAY = Gateway(source=Source.PROM)


def instant(gateway: Gateway, query: str) -> ToolResult:
    args = {"query": query}
    if (replayed := gateway.replay("instant_query", args)) is not None:
        return replayed
    started = time.monotonic()
    rows = backends.prom_instant(query)
    return gateway.envelope(
        tool="instant_query",
        args=args,
        query=query,
        rows=rows,
        total_matches=len(rows),
        duration_ms=int((time.monotonic() - started) * 1000),
        summary=f"{len(rows)} series at the current instant",
    )


def range_query(gateway: Gateway, query: str, minutes: int = 30, step_s: int = 30) -> ToolResult:
    args = {"query": query, "minutes": minutes, "step_s": step_s}
    if (replayed := gateway.replay("range_query", args)) is not None:
        return replayed
    started = time.monotonic()
    end = time.time()
    span = min(minutes, MAX_MINUTES) * 60
    rows = backends.prom_range(query, end - span, end, min(step_s, MAX_STEP_S))
    return gateway.envelope(
        tool="range_query",
        args=args,
        query=query,
        rows=rows,
        total_matches=len(rows),
        duration_ms=int((time.monotonic() - started) * 1000),
        summary=f"{len(rows)} series over {minutes}m at {step_s}s resolution",
    )


@server.tool()
def mcp_instant_query(query: str) -> dict[str, Any]:
    """Evaluate a PromQL expression at the current instant.

    Use for "what is the value now" — error ratio, pool usage, restart counts, replica health.
    """
    return instant(_GATEWAY, query).model_dump(mode="json")


@server.tool()
def mcp_range_query(query: str, minutes: int = 30, step_s: int = 30) -> dict[str, Any]:
    """Evaluate a PromQL expression over a window, one series per matching label set.

    Use for shape over time: when did the error ratio move, was the ramp gradual or a step.
    """
    return range_query(_GATEWAY, query, minutes, step_s).model_dump(mode="json")


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
