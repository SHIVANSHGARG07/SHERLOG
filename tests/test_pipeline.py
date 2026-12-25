"""The incident pipeline seam: fixture → cited report → plan → approval request."""

from __future__ import annotations

import pytest

from sherlog.graph.nodes import HypothesisBatch
from sherlog.llm.base import ScriptedBackend
from sherlog.pipeline import investigate
from sherlog.schemas import ActionName, Category, HypothesisDraft, Risk


def batch(*categories: Category) -> HypothesisBatch:
    return HypothesisBatch(
        drafts=[
            HypothesisDraft(
                statement=f"Hypothesis {i} points at {c.value} as the cause",
                category=c,
            )
            for i, c in enumerate(categories, start=1)
        ]
    )


def test_f1_produces_a_cited_report_a_rollback_plan_and_its_approval_request() -> None:
    backend = ScriptedBackend(
        [batch(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.DEPENDENCY)]
    )

    run = investigate("f1", backend)

    assert run.report.category is Category.BAD_DEPLOY
    assert run.report.abstained is False
    assert run.plan.action is ActionName.ROLLOUT_UNDO
    assert run.plan.args == {"service": "checkout-api", "to_revision": 15}
    request = run.approval_request
    assert request.plan_hash == run.plan.payload_hash()
    assert request.action is ActionName.ROLLOUT_UNDO
    assert request.args == run.plan.args
    assert request.risk is Risk.MEDIUM
    assert request.verify_query is not None
    assert request.rollback_action is ActionName.ROLLOUT_UNDO
    assert request.rollback_args == {"service": "checkout-api", "to_revision": 16}


def test_d5_abstain_still_produces_an_escalation_plan_and_request() -> None:
    backend = ScriptedBackend(
        [batch(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.INFRA, Category.DEPENDENCY)]
    )

    run = investigate("d5", backend)

    assert run.report.abstained is True
    assert run.plan.action is ActionName.ESCALATE
    assert run.approval_request.action is ActionName.ESCALATE
    assert run.approval_request.verify_query is None
    assert run.approval_request.rollback_action is None


def test_a_missing_fixture_fails_loudly_not_silently() -> None:
    backend = ScriptedBackend([batch(Category.BAD_DEPLOY, Category.RESOURCE_LEAK)])

    with pytest.raises(FileNotFoundError, match="no recorded fixture"):
        investigate("nope", backend)
