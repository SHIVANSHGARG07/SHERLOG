"""R11: every executed action is verified, and failure triggers rollback or escalation."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from sherlog.remediation.approval import ApprovalMismatch, grant_approval
from sherlog.remediation.verify import (
    Outcome,
    execute_and_verify,
    sample_verify,
)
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


class ScriptedSli:
    def __init__(self, values: list[float]) -> None:
        self._values = list(values)
        self.queries: list[str] = []

    def __call__(self, query: str) -> float:
        self.queries.append(query)
        return self._values.pop(0)


class Sleeps:
    def __init__(self) -> None:
        self.steps: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.steps.append(seconds)


def verify_spec(**overrides: Any) -> VerifySpec:
    base: dict[str, Any] = {
        "query": 'sum(rate(http_requests_total{status=~"5.."}[5m]))',
        "threshold": 0.02,
        "duration_s": 30,
    }
    base.update(overrides)
    return VerifySpec(**base)


def plan(**overrides: Any) -> RemediationPlan:
    base: dict[str, Any] = {
        "action": ActionName.ROLLOUT_UNDO,
        "args": {"service": "checkout-api", "to_revision": 27},
        "risk": Risk.MEDIUM,
        "expected_effect": "error rate returns to the pre-deploy baseline",
        "blast_radius": "checkout-api only, 3 pods",
        "verify": verify_spec(),
        "rollback": RollbackSpec(
            action=ActionName.ROLLOUT_UNDO,
            args={"service": "checkout-api", "to_revision": 28},
        ),
    }
    base.update(overrides)
    return RemediationPlan(**base)


def test_the_verify_window_samples_from_start_to_duration() -> None:
    """R11: the same SLI is re-run across the full window (default 300s)."""
    spec = VerifySpec(query="err_ratio", threshold=0.02, duration_s=300)
    seen: list[str] = []

    def read(query: str) -> float:
        seen.append(query)
        return 0.01

    sleeps = Sleeps()
    samples = sample_verify(spec, read, interval_s=15.0, sleep=sleeps)

    assert samples == tuple([0.01] * 21)
    assert seen == ["err_ratio"] * 21
    assert len(sleeps.steps) == 20
    assert sum(sleeps.steps) == 300.0


def test_recovery_at_or_below_threshold_returns_recovered_without_rollback() -> None:
    p = plan()
    approval = grant_approval(p, approver="shivansh", at=AT)
    client = SpyClient()
    sli = ScriptedSli([0.09, 0.04, 0.02, 0.01])
    sleeps = Sleeps()

    result = execute_and_verify(p, approval, client, sli, interval_s=10.0, sleep=sleeps)

    assert result.outcome is Outcome.RECOVERED
    assert result.samples == (0.09, 0.04, 0.02, 0.01)
    assert client.calls == [
        (ActionName.ROLLOUT_UNDO, {"service": "checkout-api", "to_revision": 27})
    ]
    verify = p.verify
    assert verify is not None
    assert sli.queries == [verify.query] * 4
    assert sleeps.steps == [10.0, 10.0, 10.0]


def test_non_recovery_runs_the_plans_rollback() -> None:
    p = plan()
    approval = grant_approval(p, approver="shivansh", at=AT)
    client = SpyClient()
    sli = ScriptedSli([0.2, 0.1, 0.05, 0.04])

    result = execute_and_verify(p, approval, client, sli, interval_s=10.0, sleep=Sleeps())

    assert result.outcome is Outcome.ROLLED_BACK
    assert client.calls == [
        (ActionName.ROLLOUT_UNDO, {"service": "checkout-api", "to_revision": 27}),
        (ActionName.ROLLOUT_UNDO, {"service": "checkout-api", "to_revision": 28}),
    ]
    assert "rolled back" in result.detail


def test_non_recovery_without_a_rollback_escalates_never_silent() -> None:
    p = plan(
        action=ActionName.RESTART_PODS,
        args={"service": "checkout-api"},
        risk=Risk.LOW,
        rollback=None,
    )
    approval = grant_approval(p, approver="shivansh", at=AT)
    client = SpyClient()
    sli = ScriptedSli([0.2, 0.1, 0.05, 0.04])

    result = execute_and_verify(p, approval, client, sli, interval_s=10.0, sleep=Sleeps())

    assert result.outcome is Outcome.ESCALATED
    assert client.calls == [(ActionName.RESTART_PODS, {"service": "checkout-api"})]
    assert "escalate" in result.detail.lower()


def test_no_action_and_escalate_verify_nothing() -> None:
    for action, expected in (
        (ActionName.NO_ACTION, Outcome.NO_ACTION),
        (ActionName.ESCALATE, Outcome.ESCALATED),
    ):
        p = plan(action=action, args={}, risk=Risk.NONE, verify=None, rollback=None)
        approval = grant_approval(p, approver="shivansh", at=AT)
        client = SpyClient()
        sli = ScriptedSli([])

        result = execute_and_verify(p, approval, client, sli, sleep=Sleeps())

        assert result.outcome is expected
        assert client.calls == []
        assert sli.queries == []


def test_a_tampered_plan_fails_before_execution_and_verification() -> None:
    approval = grant_approval(plan(), approver="shivansh", at=AT)
    edited = plan(args={"service": "checkout-api", "to_revision": 28})
    client = SpyClient()
    sli = ScriptedSli([0.01, 0.01, 0.01, 0.01])

    with pytest.raises(ApprovalMismatch):
        execute_and_verify(edited, approval, client, sli, interval_s=10.0, sleep=Sleeps())

    assert client.calls == []
    assert sli.queries == []
