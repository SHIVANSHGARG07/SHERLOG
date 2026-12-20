"""The git server: history, read-only.

F1 and D1 both turn on this source. F1 needs "a commit landed just before the error started";
D1 needs the harder answer — "a commit landed, and it cannot be the cause, here is why".
Without git the agent can only say the deploy and the error were close in time, which is
correlation dressed up as a cause.
"""

from __future__ import annotations

import time
from typing import Any

from mcp.server.mcpserver import MCPServer

from sherlog.mcp import backends
from sherlog.mcp.common import Gateway
from sherlog.schemas import Source, ToolResult

MAX_LIMIT = 50
SEP = "\x1f"

server = MCPServer(
    name="sherlog-git",
    instructions="Read-only git history (log/show/diff). Every answer is a bounded ToolResult.",
)
_GATEWAY = Gateway(source=Source.GIT)


def recent_commits(gateway: Gateway, limit: int = 10) -> ToolResult:
    args = {"limit": limit}
    if (replayed := gateway.replay("recent_commits", args)) is not None:
        return replayed
    started = time.monotonic()
    count = min(limit, MAX_LIMIT)
    out = backends.git(
        "log",
        f"-n{count}",
        f"--pretty=format:%H{SEP}%h{SEP}%an{SEP}%aI{SEP}%s",
    )
    rows = [row for row in (_parse_log_line(line) for line in out.splitlines()) if row]
    return gateway.envelope(
        tool="recent_commits",
        args=args,
        query=f"git log -n{count}",
        rows=rows,
        total_matches=len(rows),
        duration_ms=int((time.monotonic() - started) * 1000),
        summary=f"{len(rows)} commits, newest {rows[0]['subject'] if rows else 'none'}",
    )


def show_commit(gateway: Gateway, sha: str) -> ToolResult:
    args = {"sha": sha}
    if (replayed := gateway.replay("show_commit", args)) is not None:
        return replayed
    started = time.monotonic()
    stat = backends.git("show", "--stat", "--format=%h %s%n%aI", sha)
    lines = [line for line in stat.splitlines() if line.strip()]
    rows = [{"line": line[:300]} for line in lines[:20]]
    changed = [line for line in lines if "|" in line]
    return gateway.envelope(
        tool="show_commit",
        args=args,
        query=f"git show --stat {sha}",
        rows=rows,
        total_matches=len(lines),
        duration_ms=int((time.monotonic() - started) * 1000),
        summary=f"{sha[:12]} touches {len(changed)} files: "
        + ", ".join(line.split("|")[0].strip() for line in changed[:5]),
    )


def _parse_log_line(line: str) -> dict[str, Any] | None:
    parts = line.split(SEP)
    if len(parts) != 5:
        return None
    sha, short, author, committed_at, subject = parts
    return {
        "sha": sha,
        "short_sha": short,
        "author": author,
        "committed_at": committed_at,
        "subject": subject,
    }


@server.tool()
def mcp_recent_commits(limit: int = 10) -> dict[str, Any]:
    """The last N commits with full sha, author, ISO timestamp and subject.

    Use the timestamps against the incident window: a commit inside the window is a candidate,
    one from days ago is a distractor (D1).
    """
    return recent_commits(_GATEWAY, limit).model_dump(mode="json")


@server.tool()
def mcp_show_commit(sha: str) -> dict[str, Any]:
    """Show one commit's subject, date and the per-file stat.

    The stat is what turns "a deploy happened" into "this deploy touched the failing code path".
    """
    return show_commit(_GATEWAY, sha).model_dump(mode="json")


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
