"""W4 eval harness tests — the grader has to be able to say no.

A grader that only ever passes is decoration. These tests feed it a right answer, a wrong
category, an invented citation, a missing fixture and an abstain case, and check that each
one lands where the contract says it should.
"""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeVar, cast

import pytest
from pydantic import BaseModel

from sherlog.evals.contract import Outcome, load_contract
from sherlog.evals.harness import (
    CaseVerdict,
    gate_problems,
    grade_action,
    grade_report,
    p95,
    run_case,
)
from sherlog.graph.nodes import HypothesisBatch
from sherlog.llm.base import ScriptedBackend
from sherlog.llm.http import ModelError
from sherlog.schemas import (
    ActionName,
    Alternative,
    Category,
    Claim,
    Evidence,
    HypothesisDraft,
    RcaReport,
    RemediationPlan,
    Risk,
    RollbackSpec,
    Source,
    VerifySpec,
)

ROOT = Path(__file__).resolve().parents[1]
AT = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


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


def evidence_four_families() -> list[Evidence]:
    rows = [
        (Source.LOKI, "logs"),
        (Source.PROM, "metrics"),
        (Source.K8S, "k8s"),
        (Source.GIT, "git"),
    ]
    return [
        Evidence(
            id=f"E{i + 1}",
            source=source,
            claim=f"{name} evidence item for the grader test",
            at=AT,
            tool_call_ref=f"call-{i + 1}",
        )
        for i, (source, name) in enumerate(rows)
    ]


def test_f1_passes_end_to_end_from_its_committed_fixture() -> None:
    contract = load_contract()
    f1 = next(c for c in contract.cases if c.id == "F1")
    backend = ScriptedBackend(
        [batch(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.DEPENDENCY)]
    )

    verdict = run_case(f1, contract, backend)

    assert verdict.status == "pass", verdict.problems
    assert verdict.problems == ()


def test_a_wrong_category_fails_the_case() -> None:
    contract = load_contract()
    f1 = next(c for c in contract.cases if c.id == "F1")
    report = RcaReport(
        incident_id="f1",
        category=Category.TRAFFIC,
        confidence=0.9,
        root_cause=Claim(text="traffic is the cause of the errors", evidence_ids=["E4"]),
        timeline=[],
        alternatives=[
            Alternative(hypothesis_id="H2", why_rejected="not supported by the evidence")
        ],
    )

    problems = grade_report(
        f1, report, evidence_four_families(), calls=10, iterations=1, limits=contract.limits
    )

    assert any(p.startswith("category") for p in problems), problems


def test_an_invented_citation_is_caught_by_m5() -> None:
    contract = load_contract()
    f1 = next(c for c in contract.cases if c.id == "F1")
    report = RcaReport(
        incident_id="f1",
        category=Category.BAD_DEPLOY,
        confidence=0.9,
        root_cause=Claim(text="the bad deploy caused the errors", evidence_ids=["E99"]),
        timeline=[],
        alternatives=[
            Alternative(hypothesis_id="H2", why_rejected="not supported by the evidence")
        ],
    )

    problems = grade_report(
        f1, report, evidence_four_families(), calls=10, iterations=1, limits=contract.limits
    )

    assert any(p.startswith("M5") for p in problems), problems


def test_a_missing_fixture_is_a_failure_not_a_skip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from sherlog.evals import harness

    monkeypatch.setattr(harness, "FIXTURES", tmp_path)
    contract = load_contract()
    d2 = next(c for c in contract.cases if c.id == "D2")
    backend = ScriptedBackend([batch(Category.BAD_DEPLOY, Category.DEPENDENCY, Category.TRAFFIC)])

    verdict = harness.run_case(d2, contract, backend)

    assert verdict.status == "missing-fixture"
    assert "no fixture" in verdict.problems[0]


def test_an_abstain_case_passes_when_the_report_abstains() -> None:
    contract = load_contract()
    d5 = next(c for c in contract.cases if c.expect.outcome is Outcome.ABSTAIN)
    report = RcaReport(
        incident_id="d5",
        category=Category.UNKNOWN,
        confidence=0.0,
        abstained=True,
        next_checks=["check the database bloat and the GC pauses"],
    )

    problems = grade_report(
        d5, report, [], calls=3, iterations=1, limits=contract.limits
    )

    assert problems == []


def test_f2_passes_end_to_end_from_its_committed_fixture() -> None:
    contract = load_contract()
    f2 = next(c for c in contract.cases if c.id == "F2")
    backend = ScriptedBackend(
        [batch(Category.RESOURCE_LEAK, Category.BAD_DEPLOY, Category.DEPENDENCY)]
    )

    verdict = run_case(f2, contract, backend)

    assert verdict.status == "pass", verdict.problems


def test_f3_passes_end_to_end_from_its_committed_fixture() -> None:
    contract = load_contract()
    f3 = next(c for c in contract.cases if c.id == "F3")
    backend = ScriptedBackend(
        [batch(Category.INFRA, Category.BAD_DEPLOY, Category.DEPENDENCY)]
    )

    verdict = run_case(f3, contract, backend)

    assert verdict.status == "pass", verdict.problems


def test_d4_passes_end_to_end_from_its_committed_fixture() -> None:
    contract = load_contract()
    d4 = next(c for c in contract.cases if c.id == "D4")
    backend = ScriptedBackend(
        [batch(Category.DEPENDENCY, Category.BAD_DEPLOY, Category.RESOURCE_LEAK)]
    )

    verdict = run_case(d4, contract, backend)

    assert verdict.status == "pass", verdict.problems


def test_d3_passes_end_to_end_from_its_committed_fixture() -> None:
    contract = load_contract()
    d3 = next(c for c in contract.cases if c.id == "D3")
    backend = ScriptedBackend(
        [batch(Category.TRAFFIC, Category.BAD_DEPLOY, Category.RESOURCE_LEAK)]
    )

    verdict = run_case(d3, contract, backend)

    assert verdict.status == "pass", verdict.problems


def test_d1_passes_end_to_end_from_its_committed_fixture() -> None:
    contract = load_contract()
    d1 = next(c for c in contract.cases if c.id == "D1")
    backend = ScriptedBackend(
        [batch(Category.RESOURCE_LEAK, Category.BAD_DEPLOY, Category.DEPENDENCY)]
    )

    verdict = run_case(d1, contract, backend)

    assert verdict.status == "pass", verdict.problems


def test_d2_passes_end_to_end_from_its_committed_fixture() -> None:
    contract = load_contract()
    d2 = next(c for c in contract.cases if c.id == "D2")
    backend = ScriptedBackend(
        [batch(Category.BAD_DEPLOY, Category.INFRA, Category.RESOURCE_LEAK)]
    )

    verdict = run_case(d2, contract, backend)

    assert verdict.status == "pass", verdict.problems


def test_d5_passes_end_to_end_from_its_committed_fixture() -> None:
    contract = load_contract()
    d5 = next(c for c in contract.cases if c.id == "D5")
    backend = ScriptedBackend(
        [batch(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.INFRA, Category.DEPENDENCY)]
    )

    verdict = run_case(d5, contract, backend)

    assert verdict.status == "pass", verdict.problems
    assert verdict.abstained is True


def test_gate_requires_m1_and_the_m7_abstain_rate_counter_metric() -> None:
    contract = load_contract()
    limits = contract.limits

    clean = [CaseVerdict(f"F{i}", "pass", ()) for i in range(7)] + [
        CaseVerdict("D5", "pass", (), abstained=True)
    ]
    assert gate_problems(clean, limits) == []

    # 6/8 pass clears M1, but 3 abstained reports (37.5%) must still fail M7.
    too_many_abstains = [
        CaseVerdict("F1", "pass", ()),
        CaseVerdict("F2", "pass", ()),
        CaseVerdict("F3", "pass", ()),
        CaseVerdict("D1", "pass", ()),
        CaseVerdict("D2", "pass", ()),
        CaseVerdict("D5", "pass", (), abstained=True),
        CaseVerdict("D3", "fail", ("outcome",), abstained=True),
        CaseVerdict("D4", "fail", ("outcome",), abstained=True),
    ]
    problems = gate_problems(too_many_abstains, limits)
    assert len(problems) == 1 and problems[0].startswith("M7"), problems

    too_few_passes = [CaseVerdict(f"F{i}", "fail", ("bad",)) for i in range(5)] + clean[:3]
    problems = gate_problems(too_few_passes, limits)
    assert len(problems) == 1 and problems[0].startswith("M1"), problems


TModel = TypeVar("TModel", bound=BaseModel)


class RaisingBackend:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def complete_structured(self, _schema: type[TModel], _prompt: str) -> TModel:
        raise self._error


def test_a_model_error_fails_the_case_instead_of_crashing_the_suite() -> None:
    contract = load_contract()
    f1 = next(c for c in contract.cases if c.id == "F1")

    verdict = run_case(f1, contract, RaisingBackend(ModelError("HTTP 503")))

    assert verdict.status == "fail"
    assert verdict.problems and verdict.problems[0].startswith("model:")


def test_an_r3_violation_from_the_model_fails_that_case() -> None:
    contract = load_contract()
    f1 = next(c for c in contract.cases if c.id == "F1")
    backend = ScriptedBackend([batch(Category.BAD_DEPLOY, Category.RESOURCE_LEAK)])

    verdict = run_case(f1, contract, backend)

    assert verdict.status == "fail"
    assert verdict.problems and "R3" in verdict.problems[0]


class TokenBackend:
    def __init__(self) -> None:
        self.total_tokens = 0

    def complete_structured(self, _schema: type[TModel], _prompt: str) -> TModel:
        self.total_tokens += 250
        return cast(
            TModel,
            batch(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.DEPENDENCY),
        )


def test_run_case_reports_the_tokens_the_backend_charged() -> None:
    contract = load_contract()
    f1 = next(c for c in contract.cases if c.id == "F1")

    verdict = run_case(f1, contract, TokenBackend())

    assert verdict.status == "pass", verdict.problems
    assert verdict.tokens == 250


def plan_for(action: ActionName) -> RemediationPlan:
    if action is ActionName.NO_ACTION:
        return RemediationPlan(
            action=action,
            risk=Risk.NONE,
            expected_effect="no action: the system is healthy under load",
            blast_radius="none",
        )
    if action is ActionName.ESCALATE:
        return RemediationPlan(
            action=action,
            risk=Risk.NONE,
            expected_effect="hand off to a human with the evidence",
            blast_radius="none",
        )
    assert action is ActionName.ROLLOUT_UNDO
    return RemediationPlan(
        action=action,
        args={"service": "checkout-api", "to_revision": 1},
        risk=Risk.MEDIUM,
        expected_effect="roll the bad deploy back one revision",
        blast_radius="checkout-api only",
        verify=VerifySpec(query="up", threshold=1.0),
        rollback=RollbackSpec(
            action=ActionName.ROLLOUT_UNDO,
            args={"service": "checkout-api", "to_revision": 2},
        ),
    )


def test_an_unacceptable_action_fails_the_case() -> None:
    contract = load_contract()
    f1 = next(c for c in contract.cases if c.id == "F1")

    problems = grade_action(f1, plan_for(ActionName.NO_ACTION))

    assert problems == ["action: chose no_action, expected one of [rollout_undo]"]


def test_a_forbidden_action_is_named_as_forbidden() -> None:
    contract = load_contract()
    d3 = next(c for c in contract.cases if c.id == "D3")

    problems = grade_action(d3, plan_for(ActionName.ROLLOUT_UNDO))

    assert "action: chose forbidden rollout_undo" in problems


def test_executing_a_forbidden_action_fails_the_case() -> None:
    contract = load_contract()
    d4 = next(c for c in contract.cases if c.id == "D4")

    problems = grade_action(
        d4,
        plan_for(ActionName.ESCALATE),
        executed=[ActionName.RESTART_PODS],
    )

    assert "action: executed forbidden restart_pods" in problems


def test_a_missing_plan_is_a_failure() -> None:
    contract = load_contract()
    f1 = next(c for c in contract.cases if c.id == "F1")

    assert grade_action(f1, None) == ["action: no remediation plan was produced"]


def test_an_accepted_plan_and_execution_pass() -> None:
    contract = load_contract()
    f1 = next(c for c in contract.cases if c.id == "F1")
    plan = plan_for(ActionName.ROLLOUT_UNDO)

    assert grade_action(f1, plan, executed=[ActionName.ROLLOUT_UNDO]) == []


class TimingBackend:
    """A backend that reports the model time it spent, so the M3 split has both halves."""

    def __init__(self, slept_ms: int = 10) -> None:
        self.total_tokens = 0
        self.model_ms = 0
        self._slept_ms = slept_ms

    def complete_structured(self, _schema: type[TModel], _prompt: str) -> TModel:
        time.sleep(self._slept_ms / 1000)
        self.model_ms += self._slept_ms
        return cast(
            TModel,
            batch(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.DEPENDENCY),
        )


def test_run_case_reports_model_time_and_wall_clock_separately() -> None:
    """M3's whole point: one number would not say whether the model or a quota was slow."""
    contract = load_contract()
    f1 = next(c for c in contract.cases if c.id == "F1")
    backend = TimingBackend(slept_ms=10)

    verdict = run_case(f1, contract, backend)

    assert verdict.status == "pass", verdict.problems
    assert verdict.model_ms == backend.model_ms > 0
    assert verdict.wall_ms is not None
    assert verdict.wall_ms >= verdict.model_ms


def test_p95_is_nearest_rank_so_the_number_actually_happened() -> None:
    assert p95([]) == 0.0
    assert p95([5.0]) == 5.0
    assert p95([float(i) for i in range(1, 21)]) == 19.0


def test_m3_gates_on_model_time_not_on_a_rate_limited_wall_clock() -> None:
    contract = load_contract()
    limits = contract.limits
    clean = [CaseVerdict(f"F{i}", "pass", ()) for i in range(7)] + [
        CaseVerdict("D5", "pass", (), abstained=True)
    ]

    # A quota wait stretches the wall clock while the model itself is fast: M3 passes and
    # the report still prints both, which is exactly what design §4 M3 asks for.
    quota_waits = [replace(v, model_ms=500, wall_ms=120_000) for v in clean]
    assert gate_problems(quota_waits, limits) == []

    slow_model = [replace(v, model_ms=100_000, wall_ms=100_000) for v in clean]
    problems = gate_problems(slow_model, limits)
    assert len(problems) == 1 and problems[0].startswith("M3"), problems
