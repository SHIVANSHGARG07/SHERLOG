"""The two-phase approval workflow around a drafted plan (ADR-0004, R9).

`request_approval(plan)` produces exactly what a human is shown — the frozen payload
hash, action, args, risk, blast radius, verify query and rollback. `approve_and_execute`
takes the hash the human approved: a stale or edited plan aborts in the gate before any
mutation client or SLI reader is touched, and the verify/rollback loop runs only after
the approved action has executed.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sherlog.remediation.approval import Approval
from sherlog.remediation.gate import MutationClient
from sherlog.remediation.verify import SliReader, VerificationResult, execute_and_verify
from sherlog.schemas import ActionName, RemediationPlan, Risk


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    """What the human is asked to approve — everything a reviewer needs, plus the hash."""

    plan_hash: str
    action: ActionName
    args: dict[str, Any]
    risk: Risk
    expected_effect: str
    blast_radius: str
    verify_query: str | None
    rollback_action: ActionName | None
    rollback_args: dict[str, Any] | None


def request_approval(plan: RemediationPlan) -> ApprovalRequest:
    """Render the frozen payload a human approves (ADR-0004 step 2)."""
    return ApprovalRequest(
        plan_hash=plan.payload_hash(),
        action=plan.action,
        args=dict(plan.args),
        risk=plan.risk,
        expected_effect=plan.expected_effect,
        blast_radius=plan.blast_radius,
        verify_query=plan.verify.query if plan.verify is not None else None,
        rollback_action=plan.rollback.action if plan.rollback is not None else None,
        rollback_args=dict(plan.rollback.args) if plan.rollback is not None else None,
    )


def approve_and_execute(
    plan: RemediationPlan,
    *,
    approver: str,
    approved_hash: str,
    at: datetime,
    client: MutationClient,
    read_sli: SliReader,
    interval_s: float = 15.0,
    sleep: Callable[[float], None] = time.sleep,
) -> VerificationResult:
    """Record the approval the human granted and run gate → execute → verify."""
    approval = Approval(plan_hash=approved_hash, approver=approver, approved_at=at)
    return execute_and_verify(
        plan,
        approval,
        client,
        read_sli,
        interval_s=interval_s,
        sleep=sleep,
    )
