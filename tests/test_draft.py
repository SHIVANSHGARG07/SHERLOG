"""R8: the remediator chooses from the closed catalog, never composes a plan."""

from __future__ import annotations

from typing import Any

import pytest

from sherlog.evals.contract import Outcome, load_contract
from sherlog.remediation.draft import (
    ERROR_RATIO_QUERY,
    MissingPlanFact,
    PlanFacts,
    draft_remediation,
    escalation_plan,
)
from sherlog.schemas import (
    ACTION_RISK,
    ActionName,
    Alternative,
    Category,
    Claim,
    RcaReport,
    RemediationPlan,
    Risk,
)

SERVICE = "checkout-api"


def facts(**overrides: Any) -> PlanFacts:
    base: dict[str, Any] = {
        "service": SERVICE,
        "current_revision": 28,
        "target_revision": 27,
        "memory_limit": "512Mi",
        "previous_memory_limit": "128Mi",
    }
    base.update(overrides)
    return PlanFacts(**base)


def report(category: Category, *, abstained: bool = False) -> RcaReport:
    if abstained:
        return RcaReport(
            incident_id="inc-1",
            category=Category.UNKNOWN,
            confidence=0.0,
            abstained=True,
            next_checks=["inspect the latest rollout and the new error fingerprint"],
        )
    return RcaReport(
        incident_id="inc-1",
        category=category,
        confidence=0.9,
        root_cause=Claim(text="the evidence points at this category", evidence_ids=["E1"]),
        alternatives=[
            Alternative(hypothesis_id="H2", why_rejected="contradicted by the falsification test")
        ],
    )


def test_every_category_maps_to_an_action_the_exam_accepts() -> None:
    """Policy and exam must agree: no drift between what we propose and what scores."""
    contract = load_contract()
    seen: set[str] = set()
    for case in contract.cases:
        if case.expect.outcome is Outcome.ABSTAIN:
            plan = draft_remediation(report(Category.UNKNOWN, abstained=True), facts())
        else:
            plan = draft_remediation(report(case.expect.category), facts())
        assert plan.action in case.expect.acceptable_actions, (case.id, plan.action)
        assert plan.action not in case.expect.must_not_execute, (case.id, plan.action)
        seen.add(case.expect.category.value)
    assert len(seen) >= 4


@pytest.mark.parametrize(
    ("category", "action"),
    [
        (Category.BAD_DEPLOY, ActionName.ROLLOUT_UNDO),
        (Category.RESOURCE_LEAK, ActionName.RESTART_PODS),
        (Category.INFRA, ActionName.PATCH_CONFIG),
        (Category.TRAFFIC, ActionName.NO_ACTION),
        (Category.DEPENDENCY, ActionName.ESCALATE),
        (Category.CONFIG, ActionName.ESCALATE),
        (Category.DATA, ActionName.ESCALATE),
        (Category.UNKNOWN, ActionName.ESCALATE),
    ],
)
def test_category_to_action_table(category: Category, action: ActionName) -> None:
    plan = draft_remediation(report(category), facts())
    assert plan.action is action
    assert plan.risk is ACTION_RISK[action]


def test_bad_deploy_plan_rolls_back_to_the_previous_revision_with_a_way_back() -> None:
    plan = draft_remediation(report(Category.BAD_DEPLOY), facts())

    assert plan.args == {"service": SERVICE, "to_revision": 27}
    assert plan.verify is not None
    assert plan.verify.query == ERROR_RATIO_QUERY
    assert plan.verify.duration_s == 300
    assert plan.rollback is not None
    assert plan.rollback.action is ActionName.ROLLOUT_UNDO
    assert plan.rollback.args == {"service": SERVICE, "to_revision": 28}


def test_resource_leak_restarts_pods_without_requiring_a_rollback() -> None:
    plan = draft_remediation(report(Category.RESOURCE_LEAK), facts())

    assert plan.action is ActionName.RESTART_PODS
    assert plan.args == {"service": SERVICE}
    assert plan.verify is not None
    assert plan.rollback is None


def test_infra_patches_the_memory_limit_and_can_restore_the_old_one() -> None:
    plan = draft_remediation(report(Category.INFRA), facts())

    assert plan.action is ActionName.PATCH_CONFIG
    assert plan.args == {"service": SERVICE, "key": "memory_limit", "value": "512Mi"}
    assert plan.rollback is not None
    assert plan.rollback.args == {"service": SERVICE, "key": "memory_limit", "value": "128Mi"}


def test_traffic_is_a_no_action_and_abstain_escalates() -> None:
    no_action = draft_remediation(report(Category.TRAFFIC), facts())
    assert no_action.action is ActionName.NO_ACTION
    assert no_action.verify is None and no_action.rollback is None

    escalated = draft_remediation(report(Category.UNKNOWN, abstained=True), facts())
    assert escalated.action is ActionName.ESCALATE
    assert escalated.verify is None and escalated.rollback is None


def test_missing_facts_fail_loudly_instead_of_guessing_a_revision() -> None:
    with pytest.raises(ValueError, match="target_revision"):
        draft_remediation(report(Category.BAD_DEPLOY), facts(target_revision=None))
    with pytest.raises(ValueError, match="current_revision"):
        draft_remediation(report(Category.BAD_DEPLOY), facts(current_revision=None))
    with pytest.raises(ValueError, match="memory_limit"):
        draft_remediation(report(Category.INFRA), facts(memory_limit=None))
    with pytest.raises(ValueError, match="previous_memory_limit"):
        draft_remediation(report(Category.INFRA), facts(previous_memory_limit=None))


def test_plans_are_validated_by_the_frozen_schema() -> None:
    plan = draft_remediation(report(Category.BAD_DEPLOY), facts())
    assert isinstance(plan, RemediationPlan)
    assert plan.risk is Risk.MEDIUM


def test_escalation_plan_is_the_safe_fallback_when_a_fact_is_missing() -> None:
    with pytest.raises(MissingPlanFact, match="memory_limit"):
        draft_remediation(report(Category.INFRA), facts(memory_limit=None))

    plan = escalation_plan("patch_config needs 'memory_limit'")

    assert plan.action is ActionName.ESCALATE
    assert "memory_limit" in plan.expected_effect
    assert plan.verify is None and plan.rollback is None
