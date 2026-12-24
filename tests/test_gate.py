"""The execution gate: hash verified before any mutation client is touched (ADR-0004 / M2).

The spy client records every call, so "aborted on mismatch" is proven by zero calls —
not by an error message that arrived after something had already been mutated.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from sherlog.remediation.approval import Approval, ApprovalMismatch, grant_approval
from sherlog.remediation.gate import execute_remediation
from sherlog.schemas import (
    ActionName,
    RemediationPlan,
    Risk,
    RollbackSpec,
    VerifySpec,
)

AT = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


class SpyClient:
    def __init__(self) -> None:
        self.calls: list[tuple[ActionName, dict[str, Any]]] = []

    def apply(self, action: ActionName, args: dict[str, Any]) -> str:
        self.calls.append((action, args))
        return "applied"


def plan(**overrides: Any) -> RemediationPlan:
    base: dict[str, Any] = {
        "action": ActionName.ROLLOUT_UNDO,
        "args": {"service": "checkout-api", "to_revision": 1},
        "risk": Risk.MEDIUM,
        "expected_effect": "error rate returns to the pre-deploy baseline",
        "blast_radius": "checkout-api only, 3 pods",
        "verify": VerifySpec(query="sum(rate(http_requests_total[5m])) < 0.01", threshold=0.01),
        "rollback": RollbackSpec(
            action=ActionName.ROLLOUT_UNDO,
            args={"service": "checkout-api", "to_revision": 2},
        ),
    }
    base.update(overrides)
    return RemediationPlan(**base)


def test_an_approved_plan_reaches_the_client_with_the_exact_payload() -> None:
    p = plan()
    approval = grant_approval(p, approver="shivansh", at=AT)
    client = SpyClient()

    result = execute_remediation(p, approval, client)

    assert result == "applied"
    assert client.calls == [
        (ActionName.ROLLOUT_UNDO, {"service": "checkout-api", "to_revision": 1})
    ]


def test_an_edited_plan_is_blocked_before_the_client_is_touched() -> None:
    approval = grant_approval(plan(), approver="shivansh", at=AT)
    edited = plan(args={"service": "checkout-api", "to_revision": 2})
    client = SpyClient()

    with pytest.raises(ApprovalMismatch):
        execute_remediation(edited, approval, client)

    assert client.calls == []


def test_a_forged_approval_cannot_run_a_plan() -> None:
    forged = Approval(plan_hash="0000000000000000", approver="shivansh", approved_at=AT)
    client = SpyClient()

    with pytest.raises(ApprovalMismatch):
        execute_remediation(plan(), forged, client)

    assert client.calls == []


@pytest.mark.parametrize("action", [ActionName.NO_ACTION, ActionName.ESCALATE])
def test_non_mutating_actions_execute_nothing(action: ActionName) -> None:
    p = plan(
        action=action,
        args={},
        risk=Risk.NONE,
        verify=None,
        rollback=None,
    )
    approval = grant_approval(p, approver="shivansh", at=AT)
    client = SpyClient()

    result = execute_remediation(p, approval, client)

    assert "no mutation executed" in result
    assert client.calls == []
