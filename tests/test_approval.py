"""ADR-0004: the human approves a hash, not a description.

These tests pin the substitution hole the gate exists to close: a plan edited after
approval must not run, a plan approved for one action must not run another, and prose
re-wording must not silently invalidate an approval (the hash covers action + args only).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from sherlog.remediation.approval import (
    Approval,
    ApprovalMismatch,
    grant_approval,
    verify_approval,
)
from sherlog.schemas import (
    ActionName,
    RemediationPlan,
    Risk,
    RollbackSpec,
    VerifySpec,
)

AT = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def verify() -> VerifySpec:
    return VerifySpec(query="sum(rate(http_requests_total[5m])) < 0.01", threshold=0.01)


def rollback() -> RollbackSpec:
    return RollbackSpec(
        action=ActionName.ROLLOUT_UNDO,
        args={"service": "checkout-api", "to_revision": 2},
    )


def plan(**overrides: Any) -> RemediationPlan:
    base: dict[str, Any] = {
        "action": ActionName.ROLLOUT_UNDO,
        "args": {"service": "checkout-api", "to_revision": 1},
        "risk": Risk.MEDIUM,
        "expected_effect": "error rate returns to the pre-deploy baseline",
        "blast_radius": "checkout-api only, 3 pods",
        "verify": verify(),
        "rollback": rollback(),
    }
    base.update(overrides)
    return RemediationPlan(**base)


def test_grant_and_verify_round_trip() -> None:
    p = plan()
    approval = grant_approval(p, approver="shivansh", at=AT)

    assert approval.plan_hash == p.payload_hash()
    assert approval.approver == "shivansh"
    assert approval.approved_at == AT
    verify_approval(p, approval)


def test_a_changed_arg_invalidates_the_approval() -> None:
    approval = grant_approval(plan(), approver="shivansh", at=AT)
    edited = plan(args={"service": "checkout-api", "to_revision": 2})

    assert edited.payload_hash() != approval.plan_hash
    with pytest.raises(ApprovalMismatch, match="fresh approval"):
        verify_approval(edited, approval)


def test_a_changed_action_invalidates_the_approval() -> None:
    approval = grant_approval(plan(), approver="shivansh", at=AT)
    edited = plan(
        action=ActionName.RESTART_PODS,
        args={"service": "checkout-api"},
        risk=Risk.LOW,
        rollback=None,
    )

    assert edited.payload_hash() != approval.plan_hash
    with pytest.raises(ApprovalMismatch, match="does not match"):
        verify_approval(edited, approval)


def test_prose_re_wording_does_not_invalidate_an_approval() -> None:
    """The hash covers action + args only (ADR-0004); wording is context for the human."""
    approval = grant_approval(plan(), approver="shivansh", at=AT)
    reworded = plan(
        expected_effect="5xx ratio falls back under 1% after the rollback",
        blast_radius="checkout-api deployment only",
        verify=VerifySpec(query="sum(rate(http_requests_total[5m])) < 0.02", threshold=0.02),
    )

    verify_approval(reworded, approval)


def test_approval_requires_identity_and_a_tz_aware_timestamp() -> None:
    with pytest.raises(ValidationError):
        Approval(plan_hash="abc123", approver="", approved_at=AT)
    with pytest.raises(ValidationError):
        Approval(plan_hash="abc123", approver="shivansh", approved_at=datetime(2026, 12, 24, 12, 0))
