"""Package marker for the four MCP servers.

Each server is a separate process (`python -m sherlog.mcp.logs`), so they can be pointed at
with one credential each and none of them can borrow another's capability (ADR-0002).
"""

from __future__ import annotations

__all__ = ["common"]
