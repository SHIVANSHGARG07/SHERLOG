"""The human approval workflow: show the hash, then execute only that exact payload."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from sherlog.remediation.approval import ApprovalMismatch
from sherlog.remediation.draft import ERROR_RATIO_QUERY, PlanFacts, draft_remediation
from sherlog.remediation.verify import Outcome
from sherlog.remediation.workflow import approve_and_execute, request_approval
from sherlog.schemas import (
    ActionName,
    Alternative,
    Category,
    Claim,
    RcaReport,
    RemediationPlan,
)

AT = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


class SpyClient:
    def __init__(self) -> None:
        self.calls: list[tuple[ActionName, dict[str, Any]]] = []

    def apply(self, action: ActionName, args: dict[str, Any]) -> str:
        self.calls.append((action, args))
        return "applied"


class ScriptedSli:
    def __init__(self, values: list[float]) -> None:
        self._values = list(values)
        self.queries: list[str] = []

    def __call__(self, query: str) -> float:
        self.queries.append(query)
        return self._values.pop(0)


def make_plan() -> RemediationPlan:
    report = RcaReport(
        incident_id="inc-1",
        category=Category.BAD_DEPLOY,
        confidence=0.9,
        root_cause=Claim(text="the last deploy broke the promo path", evidence_ids=["E1"]),
        alternatives=[
            Alternative(
                hypothesis_id="H2",
                why_rejected="the pool gauge stayed flat throughout the window",
            )
        ],
    )
    facts = PlanFacts(service="checkout-api", current_revision=16, target_revision=15)
    return draft_remediation(report, facts)


def test_the_approval_request_shows_the_exact_frozen_payload() -> None:
    plan = make_plan()

    request = request_approval(plan)

    assert request.plan_hash == plan.payload_hash()
    assert request.action is ActionName.ROLLOUT_UNDO
    assert request.args == {"service": "checkout-api", "to_revision": 15}
    assert request.verify_query == ERROR_RATIO_QUERY
    assert request.rollback_action is ActionName.ROLLOUT_UNDO
    assert request.rollback_args == {"service": "checkout-api", "to_revision": 16}


def test_approving_the_shown_hash_executes_and_verifies_recovery() -> None:
    plan = make_plan()
    request = request_approval(plan)
    client = SpyClient()
    sli = ScriptedSli([0.02, 0.01])

    result = approve_and_execute(
        plan,
        approver="shivansh",
        approved_hash=request.plan_hash,
        at=AT,
        client=client,
        read_sli=sli,
        interval_s=300.0,
        sleep=lambda _seconds: None,
    )

    assert result.outcome is Outcome.RECOVERED
    assert client.calls == [
        (ActionName.ROLLOUT_UNDO, {"service": "checkout-api", "to_revision": 15})
    ]
    assert sli.queries == [ERROR_RATIO_QUERY, ERROR_RATIO_QUERY]


def test_an_edited_plan_cannot_use_the_old_approval_hash() -> None:
    plan = make_plan()
    old_request = request_approval(plan)
    edited = make_plan().model_copy(
        update={"args": {"service": "checkout-api", "to_revision": 14}}
    )
    client = SpyClient()
    sli = ScriptedSli([0.01])

    with pytest.raises(ApprovalMismatch):
        approve_and_execute(
            edited,
            approver="shivansh",
            approved_hash=old_request.plan_hash,
            at=AT,
            client=client,
            read_sli=sli,
            sleep=lambda _seconds: None,
        )

    assert client.calls == []
    assert sli.queries == []


def test_a_transcription_error_in_the_hash_blocks_execution() -> None:
    plan = make_plan()
    client = SpyClient()
    sli = ScriptedSli([0.01])

    with pytest.raises(ApprovalMismatch):
        approve_and_execute(
            plan,
            approver="shivansh",
            approved_hash="not-the-right-hash",
            at=AT,
            client=client,
            read_sli=sli,
            sleep=lambda _seconds: None,
        )

    assert client.calls == []
    assert sli.queries == []
