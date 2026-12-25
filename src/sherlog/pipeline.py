"""One incident, from a recorded fixture to an approval-ready plan.

`investigate` is the single seam shared by the CLI and the UI (W6): it runs the
read-only graph over a fixture and returns the cited report, the closed-catalog plan,
and the frozen payload a human is asked to approve. No mutation client exists here.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sherlog.graph.build import build_graph
from sherlog.llm.base import ModelBackend
from sherlog.mcp.journal import Replay
from sherlog.remediation.workflow import ApprovalRequest, request_approval
from sherlog.schemas import RcaReport, RemediationPlan

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "fixtures"


@dataclass(frozen=True, slots=True)
class IncidentRun:
    report: RcaReport
    plan: RemediationPlan
    approval_request: ApprovalRequest


def resolve_fixture(case_id: str, fixtures_root: Path = FIXTURES) -> Path:
    path = fixtures_root / case_id.lower()
    if not (path / "bundle.json").exists():
        raise FileNotFoundError(f"no recorded fixture at {path / 'bundle.json'}")
    return path


def investigate(
    case_id: str,
    backend: ModelBackend,
    *,
    fixtures_root: Path = FIXTURES,
) -> IncidentRun:
    """Replay one fixture through the graph and prepare its approval request."""
    replay = Replay.from_dir(resolve_fixture(case_id, fixtures_root))
    out: dict[str, Any] = build_graph(backend, replay).invoke({"incident": replay.incident})
    report: RcaReport | None = out.get("report")
    plan: RemediationPlan | None = out.get("plan")
    if report is None or plan is None:
        raise ValueError("graph finished without a report or plan")
    return IncidentRun(report=report, plan=plan, approval_request=request_approval(plan))
