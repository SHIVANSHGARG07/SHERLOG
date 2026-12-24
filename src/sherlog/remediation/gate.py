"""The execution gate: verification happens before any mutation client is touched.

`execute_remediation` is the only entry point that can mutate the cluster. It re-computes
the plan's payload hash and aborts on mismatch *before* calling the client — so a draft
edited after approval, or an approval granted for a different plan, can never reach the
cluster (ADR-0004, R9, M2).

Non-mutating catalog actions (`no_action`, `escalate`) pass the gate and execute nothing.
"""

from __future__ import annotations

from typing import Any, Protocol

from sherlog.remediation.approval import Approval, verify_approval
from sherlog.schemas import MUTATING_ACTIONS, ActionName, RemediationPlan


class MutationClient(Protocol):
    """Something that can mutate the cluster. Only reachable through the gate."""

    def apply(self, action: ActionName, args: dict[str, Any]) -> str: ...


def execute_remediation(
    plan: RemediationPlan,
    approval: Approval,
    client: MutationClient,
) -> str:
    """Run an approved plan. Raises ApprovalMismatch before touching the client."""
    verify_approval(plan, approval)
    if plan.action not in MUTATING_ACTIONS:
        return f"no mutation executed: {plan.action.value}"
    return client.apply(plan.action, plan.args)
