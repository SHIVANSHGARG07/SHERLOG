"""Two-phase approval on a frozen payload (ADR-0004, R9).

The human approves a hash, not a description: `sha256(canonical_json(action, args))`.
Execution re-computes that hash and aborts on any mismatch, so the plan that runs is
provably the plan that was approved — not a re-worded or re-validated near-miss.

The hash deliberately covers `action` and `args` only. Prose (`expected_effect`,
`blast_radius`, `verify`) is context for the human; hashing it would invalidate an
approval on a wording change (ADR-0004).
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from sherlog.schemas import FrozenModel, RemediationPlan, UtcDatetime


class ApprovalMismatch(RuntimeError):
    """The plan asked to run is not the plan the human approved."""


class Approval(FrozenModel):
    """Who approved exactly which frozen payload, and when."""

    plan_hash: str = Field(min_length=1)
    approver: str = Field(min_length=1)
    approved_at: UtcDatetime


def grant_approval(plan: RemediationPlan, *, approver: str, at: datetime) -> Approval:
    """Record a human's approval of this plan's current payload hash."""
    return Approval(plan_hash=plan.payload_hash(), approver=approver, approved_at=at)


def verify_approval(plan: RemediationPlan, approval: Approval) -> None:
    """Abort unless the plan's current hash equals the approved hash (ADR-0004 step 4)."""
    actual = plan.payload_hash()
    if actual != approval.plan_hash:
        raise ApprovalMismatch(
            f"plan hash {actual} does not match the approved payload {approval.plan_hash}; "
            "the draft changed after approval and needs a fresh approval"
        )
