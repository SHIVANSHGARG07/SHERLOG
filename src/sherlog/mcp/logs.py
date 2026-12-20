"""The logs server: Loki, LogQL, read-only.

Two tools, and the split is deliberate. `query_logs` answers "what did the app say"; the model
is expected to reach for `error_fingerprints` first, because a 2,000-token packet cannot hold
raw lines and a count per fingerprint is the thing that answers "is this new?".
"""

from __future__ import annotations

import json
import time
from typing import Any

from mcp.server.mcpserver import MCPServer

from sherlog.mcp import backends
from sherlog.mcp.common import Gateway
from sherlog.schemas import Source, ToolResult

MAX_LIMIT = 200

server = MCPServer(
    name="sherlog-logs",
    instructions="Read-only Loki access. Every answer is a bounded ToolResult.",
)
_GATEWAY = Gateway(source=Source.LOKI)


def query_logs(gateway: Gateway, selector: str, minutes: int = 30, limit: int = 50) -> ToolResult:
    args = {"selector": selector, "minutes": minutes, "limit": limit}
    if (replayed := gateway.replay("query_logs", args)) is not None:
        return replayed
    started = time.monotonic()
    end = time.time()
    fetched = backends.loki_lines(selector, end - minutes * 60, end, min(limit, MAX_LIMIT))
    rows = fetched[: min(limit, MAX_LIMIT)]
    return gateway.envelope(
        tool="query_logs",
        args=args,
        query=selector,
        rows=rows,
        total_matches=len(fetched),
        duration_ms=int((time.monotonic() - started) * 1000),
        summary=f"{len(rows)} log lines for {selector} over the last {minutes}m",
    )


def error_fingerprints(gateway: Gateway, selector: str, minutes: int = 30) -> ToolResult:
    """Counts per `fingerprint` field. A fingerprint that is new in the window is the signal."""
    args = {"selector": selector, "minutes": minutes}
    if (replayed := gateway.replay("error_fingerprints", args)) is not None:
        return replayed
    started = time.monotonic()
    end = time.time()
    fetched = backends.loki_lines(selector, end - minutes * 60, end, MAX_LIMIT)

    counts: dict[str, dict[str, Any]] = {}
    for row in fetched:
        try:
            payload = json.loads(row["line"])
        except (json.JSONDecodeError, KeyError, TypeError):
            continue
        fingerprint = str(payload.get("fingerprint") or "").strip()
        if not fingerprint:
            continue
        entry = counts.setdefault(fingerprint, {"fingerprint": fingerprint, "count": 0})
        entry["count"] += 1
        if "sample" not in entry:
            entry["sample"] = str(payload.get("msg") or payload.get("exc") or "")[:200]

    rows = sorted(counts.values(), key=lambda e: int(e["count"]), reverse=True)
    return gateway.envelope(
        tool="error_fingerprints",
        args=args,
        query=selector,
        rows=rows,
        total_matches=len(rows),
        duration_ms=int((time.monotonic() - started) * 1000),
        summary=f"{len(rows)} distinct fingerprints in {minutes}m of {selector}",
    )


@server.tool()
def mcp_query_logs(selector: str, minutes: int = 30, limit: int = 50) -> dict[str, Any]:
    """Search Loki with a LogQL selector (e.g. `{namespace="sherlog", app="checkout-api"}`).

    Returns a bounded ToolResult: at most 50 rows, with total_matches saying how many were
    found. Use this for a sample of lines, not for counting.
    """
    return query_logs(_GATEWAY, selector, minutes, limit).model_dump(mode="json")


@server.tool()
def mcp_error_fingerprints(selector: str, minutes: int = 30) -> dict[str, Any]:
    """Count log lines per `fingerprint` field for a LogQL selector.

    This is the cheap "what is new since the baseline" question: one row per distinct
    exception shape, sorted by count, instead of thousands of lines.
    """
    return error_fingerprints(_GATEWAY, selector, minutes).model_dump(mode="json")


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
