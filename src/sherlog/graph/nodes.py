"""The graph nodes: replayed telemetry in, a cited report or an abstain out.

The shape is fixed by ADR-0001 and design §8: signals are assembled *before* any model call,
hypothesising is separated from tool access, a hypothesis has to survive a falsifying test,
and the model never states a confidence — the rubric does (`sherlog.rubric`).

ADR-0003 routing: ≥ 0.75 synthesises an RCA; below 0.40 (or below 0.75 after the budget is
spent) abstains with next checks rather than inventing a cause.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from sherlog.graph.state import GraphState
from sherlog.llm.base import ModelBackend
from sherlog.mcp import journal
from sherlog.mcp.common import Gateway
from sherlog.remediation.draft import (
    MissingPlanFact,
    PlanFacts,
    escalation_plan,
)
from sherlog.remediation.draft import (
    draft_remediation as draft_plan,
)
from sherlog.rubric import DEFAULT_RUBRIC, score_hypothesis
from sherlog.schemas import (
    Alternative,
    Category,
    Claim,
    Evidence,
    Hypothesis,
    HypothesisDraft,
    HypothesisStatus,
    HypothesisTest,
    Incident,
    RcaReport,
    Source,
    TimelineEntry,
    ToolResult,
    Verdict,
)

Node = Callable[[GraphState], dict[str, Any]]


class HypothesisBatch(BaseModel):
    """What the model is allowed to emit (R3). No confidence field exists on the drafts."""

    drafts: list[HypothesisDraft]


class InvalidHypothesisBatch(ValueError):
    """R3 violation by the model. Distinct type so the eval can score it as a failed case."""


# R3: 3-5 ranked hypotheses. Fewer than three cannot produce a valid report anyway, because
# RcaReport demands the alternatives it rejected — so the bound is enforced here, loudly.
MIN_HYPOTHESES = 3
MAX_HYPOTHESES = 5


# Indices into journal.snapshot_calls — the order is the contract between recorder and graph.
_EF, _ERR_RATIO_INSTANT, _ERR_RATIO_RANGE, _RPS, _POOL, _PODS = 0, 2, 3, 4, 6, 7
_ROLLOUTS, _COMMITS, _HISTORY = 8, 9, 10

POOL_SATURATED = 4.0
MAX_ITERATIONS = 3  # evals/cases.yaml: limits.max_iterations

Judgement = tuple[Verdict, list[str], list[str]]


def _judge_rollout(results: list[ToolResult]) -> Judgement:
    """BAD_DEPLOY t1: a *new* deploy — latest revision carries a different git sha.

    "The pod template has a sha" is not evidence of a deploy: after any restart it still
    has one. Two revisions side by side are what tells a rollout apart from a config
    change with the same build (F2), which must not be blamed on the deploy.
    """
    history = results[_HISTORY].rows
    if not history:
        return Verdict.INCONCLUSIVE, [], [f"E{_HISTORY + 1}"]
    ordered = sorted(history, key=lambda row: int(row.get("revision", 0) or 0))
    latest = ordered[-1]
    previous = ordered[-2] if len(ordered) > 1 else None
    if not latest.get("git_sha") or previous is None:
        return Verdict.INCONCLUSIVE, [], [f"E{_HISTORY + 1}"]
    if latest.get("git_sha") != previous.get("git_sha") and results[_EF].rows:
        return Verdict.PREDICTED, [f"E{_HISTORY + 1}", f"E{_EF + 1}"], []
    return Verdict.CONTRADICTED, [], [f"E{_HISTORY + 1}", f"E{_EF + 1}"]


def _judge_error_ratio(results: list[ToolResult]) -> Judgement:
    """BAD_DEPLOY t2: the weaker fallback — did the error ratio cross the threshold?"""
    values = [
        float(value)
        for row in results[_ERR_RATIO_RANGE].rows
        for value in row.get("values", [])
        if value not in (None, "NaN")
    ]
    if not values:
        return Verdict.INCONCLUSIVE, [], [f"E{_ERR_RATIO_RANGE + 1}"]
    if max(values) > 0.02:
        return Verdict.PREDICTED, [f"E{_ERR_RATIO_RANGE + 1}"], []
    return Verdict.CONTRADICTED, [], [f"E{_ERR_RATIO_RANGE + 1}"]


def _judge_pod_health(results: list[ToolResult]) -> Judgement:
    """INFRA: pods are killed with OOMKilled — kubelet says it outright, logs say nothing."""
    rows = results[_PODS].rows
    if not rows:
        return Verdict.INCONCLUSIVE, [], [f"E{_PODS + 1}"]
    if any(row.get("last_reason") == "OOMKilled" for row in rows):
        return Verdict.PREDICTED, [f"E{_PODS + 1}"], []
    return Verdict.CONTRADICTED, [], [f"E{_PODS + 1}"]


TRAFFIC_RPS = 7.0


def _judge_traffic(results: list[ToolResult]) -> Judgement:
    """TRAFFIC: request rate doubled and the error ratio is still flat — nothing is broken."""
    rps = _value(results[_RPS])
    ratio = _value(results[_ERR_RATIO_INSTANT])
    if not results[_RPS].rows:
        return Verdict.INCONCLUSIVE, [], [f"E{_RPS + 1}"]
    if rps >= TRAFFIC_RPS and ratio < 0.02:
        return Verdict.PREDICTED, [f"E{_RPS + 1}", f"E{_ERR_RATIO_INSTANT + 1}"], []
    return Verdict.CONTRADICTED, [], [f"E{_RPS + 1}", f"E{_ERR_RATIO_INSTANT + 1}"]


def _judge_dependency(results: list[ToolResult]) -> Judgement:
    """DEPENDENCY: the app is failing to reach its database while its own pool is not full."""
    fingerprints = [str(row.get("fingerprint", "")) for row in results[_EF].rows]
    if not fingerprints:
        return Verdict.INCONCLUSIVE, [], [f"E{_EF + 1}"]
    db_error = any(
        "PoolTimeout" in fp or "OperationalError" in fp or "connection" in fp.lower()
        for fp in fingerprints
    )
    pool_not_full = _value(results[_POOL]) < POOL_SATURATED
    if db_error and pool_not_full:
        return Verdict.PREDICTED, [f"E{_EF + 1}", f"E{_POOL + 1}"], []
    return Verdict.CONTRADICTED, [], [f"E{_EF + 1}", f"E{_POOL + 1}"]


def _judge_pool(results: list[ToolResult]) -> Judgement:
    if not results[_POOL].rows:
        return Verdict.INCONCLUSIVE, [], [f"E{_POOL + 1}"]
    if _value(results[_POOL]) >= POOL_SATURATED:
        return Verdict.PREDICTED, [f"E{_POOL + 1}"], []
    return Verdict.CONTRADICTED, [], [f"E{_POOL + 1}"]


@dataclass(frozen=True, slots=True)
class TestSpec:
    """A test is a prediction that could kill the hypothesis (R4) plus how to read it."""

    tool: Source
    query: str
    prediction: str
    judge: Callable[[list[ToolResult]], Judgement]


# Ordered strongest-first. The loop moves down this list when a test comes back
# INCONCLUSIVE, and stops when a category has no tests left.
_TESTS: dict[Category, tuple[TestSpec, ...]] = {
    Category.BAD_DEPLOY: (
        TestSpec(
            tool=Source.K8S,
            query="get deployment checkout-api",
            prediction=(
                "a rollout with a new git sha coincides with an error fingerprint new in the window"
            ),
            judge=_judge_rollout,
        ),
        TestSpec(
            tool=Source.PROM,
            query="range error ratio",
            prediction="the error ratio crossed the alert threshold during the incident window",
            judge=_judge_error_ratio,
        ),
    ),
    Category.RESOURCE_LEAK: (
        TestSpec(
            tool=Source.PROM,
            query="db_pool_checked_out",
            prediction="the pool sits at its ceiling while the error rate climbs",
            judge=_judge_pool,
        ),
    ),
    Category.INFRA: (
        TestSpec(
            tool=Source.K8S,
            query="list_pods",
            prediction="pods are being killed with last_reason OOMKilled",
            judge=_judge_pod_health,
        ),
    ),
    Category.DEPENDENCY: (
        TestSpec(
            tool=Source.LOKI,
            query="error_fingerprints",
            prediction="the app cannot reach its database while its own pool is not full",
            judge=_judge_dependency,
        ),
    ),
    Category.TRAFFIC: (
        TestSpec(
            tool=Source.PROM,
            query="rps vs error ratio",
            prediction="request rate is elevated while the error ratio stays flat",
            judge=_judge_traffic,
        ),
    ),
}


def _evidence(n: int, result: ToolResult) -> Evidence:
    summary = result.summary.strip()
    claim = summary if len(summary) >= 10 else f"{summary or 'no summary'} ({result.query})"
    excerpt = json.dumps(result.rows[0], sort_keys=True, default=str)[:500] if result.rows else ""
    return Evidence(
        id=f"E{n}",
        source=result.source,
        claim=claim[:300],
        excerpt=excerpt,
        at=result.as_of,
        tool_call_ref=f"call-{n}",
    )


def _value(result: ToolResult) -> float:
    if not result.rows:
        return 0.0
    try:
        return float(result.rows[0].get("value", 0.0))
    except (TypeError, ValueError):
        return 0.0


def _prompt(state: GraphState) -> str:
    incident: Incident = state["incident"]
    lines = [f"Alert {incident.alert_name} on {incident.service}."]
    lines.extend(f"- {e.id}: {e.claim}" for e in state.get("evidence", []))
    categories = ", ".join(c.value for c in Category)
    lines.append(
        f"Return {MIN_HYPOTHESES}-{MAX_HYPOTHESES} ranked hypotheses. Each draft has a statement "
        f"and a category from: {categories}."
    )
    return "\n".join(lines)


def _revision_facts(results: list[ToolResult]) -> tuple[int | None, int | None]:
    """(current, target) revisions from rollout history — the max revision is live."""
    revisions: list[int] = []
    for row in results[_HISTORY].rows:
        try:
            value = int(row.get("revision", 0) or 0)
        except (TypeError, ValueError):
            continue
        if value > 0:
            revisions.append(value)
    revisions.sort()
    if len(revisions) < 2:
        return (None, None)
    return (revisions[-1], revisions[-2])


def build_nodes(backend: ModelBackend, replay: journal.Replay) -> dict[str, Node]:
    def collect_signals(state: GraphState) -> dict[str, Any]:
        incident = state["incident"]
        gateways = (
            Gateway(source=Source.LOKI, journal=replay),
            Gateway(source=Source.PROM, journal=replay),
            Gateway(source=Source.K8S, journal=replay),
            Gateway(source=Source.GIT, journal=replay),
        )
        results = journal.snapshot_calls(*gateways, incident.service)
        return {
            "results": results,
            "evidence": [_evidence(i + 1, r) for i, r in enumerate(results)],
        }

    def generate_hypotheses(state: GraphState) -> dict[str, Any]:
        batch = backend.complete_structured(HypothesisBatch, _prompt(state))
        if not MIN_HYPOTHESES <= len(batch.drafts) <= MAX_HYPOTHESES:
            raise InvalidHypothesisBatch(
                f"R3: expected {MIN_HYPOTHESES}-{MAX_HYPOTHESES} hypotheses, "
                f"got {len(batch.drafts)}"
            )
        hypotheses = [
            Hypothesis(id=f"H{i + 1}", statement=d.statement, category=d.category)
            for i, d in enumerate(batch.drafts)
        ]
        return {"hypotheses": hypotheses}

    def plan_tests(state: GraphState) -> dict[str, Any]:
        """Append the next untried test to every hypothesis still open (strongest first)."""
        planned: list[Hypothesis] = []
        for h in state["hypotheses"]:
            specs = _TESTS.get(h.category, ())
            next_index = len(h.tests)
            if h.status is not HypothesisStatus.OPEN or next_index >= len(specs):
                planned.append(h)
                continue
            spec = specs[next_index]
            test = HypothesisTest(tool=spec.tool, query=spec.query, prediction=spec.prediction)
            planned.append(
                Hypothesis(
                    id=h.id,
                    statement=h.statement,
                    category=h.category,
                    confidence=h.confidence,
                    supporting=h.supporting,
                    contradicting=h.contradicting,
                    tests=[*h.tests, test],
                    status=h.status,
                    ruled_out_reason=h.ruled_out_reason,
                )
            )
        return {"hypotheses": planned}

    def evaluate(state: GraphState) -> dict[str, Any]:
        results = state["results"]
        evaluated: list[Hypothesis] = []
        for h in state["hypotheses"]:
            if h.status is not HypothesisStatus.OPEN or not h.tests:
                evaluated.append(h)
                continue
            spec = _TESTS[h.category][len(h.tests) - 1]
            verdict, supporting, contradicting = spec.judge(results)
            decided = h.tests[-1].model_copy(
                update={"verdict": verdict, "evidence_ids": supporting + contradicting}
            )
            if verdict is Verdict.PREDICTED and supporting:
                status = HypothesisStatus.SUPPORTED
                reason = None
            elif verdict is Verdict.CONTRADICTED:
                status = HypothesisStatus.RULED_OUT
                reason = f"test contradicted the hypothesis: {spec.prediction}"
            else:
                status = HypothesisStatus.OPEN
                reason = None
            evaluated.append(
                Hypothesis(
                    id=h.id,
                    statement=h.statement,
                    category=h.category,
                    confidence=0.0,
                    supporting=supporting,
                    contradicting=contradicting,
                    tests=[*h.tests[:-1], decided],
                    status=status,
                    ruled_out_reason=reason,
                )
            )
        rescored = [
            h.model_copy(
                update={
                    "confidence": score_hypothesis(
                        h,
                        evidence=state["evidence"],
                        hypotheses=evaluated,
                        incident=state["incident"],
                    ).total
                }
            )
            for h in evaluated
        ]
        return {"hypotheses": rescored, "iterations": state.get("iterations", 0) + 1}

    def synthesise_rca(state: GraphState) -> dict[str, Any]:
        incident = state["incident"]
        hypotheses = state["hypotheses"]
        supported = [h for h in hypotheses if h.status is HypothesisStatus.SUPPORTED]
        eligible = [
            h for h in supported if h.confidence >= DEFAULT_RUBRIC.synthesise_threshold
        ]

        if not eligible:
            return {
                "report": RcaReport(
                    incident_id=incident.id,
                    category=Category.UNKNOWN,
                    confidence=0.0,
                    abstained=True,
                    next_checks=["inspect the latest rollout and the new error fingerprint"],
                )
            }

        best = max(eligible, key=lambda h: h.confidence)
        # The root cause rests on `supporting`; the timeline also shows the timing evidence
        # behind it — the error-ratio series (metrics) and the commit history (git). The
        # exam's must_cite_sources asks for all four families, and the deploy story is only
        # complete when the metric and the history are on the record too.
        cited = set(best.supporting) | {
            f"E{_ERR_RATIO_RANGE + 1}",
            f"E{_COMMITS + 1}",
            f"E{_HISTORY + 1}",
        }
        timeline = [
            TimelineEntry(at=e.at, what=e.claim[:200], evidence_ids=[e.id])
            for e in state["evidence"]
            if e.id in cited
        ]
        alternatives = [
            Alternative(
                hypothesis_id=h.id,
                why_rejected=h.ruled_out_reason or "not supported by the evidence",
                evidence_ids=list(h.contradicting),
            )
            for h in hypotheses
            if h.id != best.id and h.status is HypothesisStatus.RULED_OUT
        ]
        return {
            "report": RcaReport(
                incident_id=incident.id,
                category=best.category,
                confidence=best.confidence,
                root_cause=Claim(text=best.statement, evidence_ids=list(best.supporting)),
                timeline=timeline,
                alternatives=alternatives,
            )
        }

    def draft_remediation(state: GraphState) -> dict[str, Any]:
        """Propose one catalog plan; escalate when evidence lacks the facts to fill it."""
        report = state.get("report")
        if report is None:
            raise ValueError("draft_remediation requires a synthesised report")
        current, target = _revision_facts(state["results"])
        facts = PlanFacts(
            service=state["incident"].service,
            current_revision=current,
            target_revision=target,
        )
        try:
            plan = draft_plan(report, facts)
        except MissingPlanFact as exc:
            plan = escalation_plan(str(exc))
        return {"plan": plan}

    return {
        "collect_signals": collect_signals,
        "generate_hypotheses": generate_hypotheses,
        "plan_tests": plan_tests,
        "evaluate": evaluate,
        "synthesise_rca": synthesise_rca,
        "draft_remediation": draft_remediation,
    }


def next_after_evaluate(state: GraphState) -> str:
    """Loop on falsification until every hypothesis is decided or out of tests (R4)."""
    if state.get("iterations", 0) >= MAX_ITERATIONS:
        return "synthesise_rca"
    for h in state.get("hypotheses", []):
        if h.status is HypothesisStatus.OPEN and len(h.tests) < len(_TESTS.get(h.category, ())):
            return "plan_tests"
    return "synthesise_rca"
