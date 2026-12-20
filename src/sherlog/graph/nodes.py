"""W3 v0 nodes: F1 end to end, from replayed telemetry to a cited report.

The shape is fixed by ADR-0001 and design §8: signals are assembled *before* any model call,
hypothesising is separated from tool access, a hypothesis has to survive a falsifying test,
and the model never states a confidence — the rubric does (`_confidence`).

v0 keeps the rubric deliberately dumb and deterministic: what is being proven here is the
wiring and the invariants (citations, falsification, abstain), not the weights. W4 replaces
`_confidence` with the real rubric and adds the eval harness.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from sherlog.graph.state import GraphState
from sherlog.llm.base import ModelBackend
from sherlog.mcp import journal
from sherlog.mcp.common import Gateway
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


# R3: 3-5 ranked hypotheses. Fewer than three cannot produce a valid report anyway, because
# RcaReport demands the alternatives it rejected — so the bound is enforced here, loudly.
MIN_HYPOTHESES = 3
MAX_HYPOTHESES = 5


# Fixed test per category: the prediction is the thing that could have killed the hypothesis
# (R4). A category with no test yet is left OPEN rather than blessed.
_TESTS: dict[Category, tuple[Source, str, str]] = {
    Category.BAD_DEPLOY: (
        Source.K8S,
        "get deployment checkout-api",
        "a rollout with a new git sha coincides with an error fingerprint new in the window",
    ),
    Category.RESOURCE_LEAK: (
        Source.PROM,
        "db_pool_checked_out",
        "the pool sits at its ceiling while the error rate climbs",
    ),
}

# Indices into journal.snapshot_calls — the order is the contract between recorder and graph.
_EF, _POOL, _ROLLOUTS = 0, 6, 8

POOL_SATURATED = 4.0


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


def _judge(category: Category, results: list[ToolResult]) -> tuple[Verdict, list[str], list[str]]:
    """Check one category's prediction against the recorded rows. Deterministic."""
    if category is Category.BAD_DEPLOY:
        rollout = results[_ROLLOUTS].rows[0] if results[_ROLLOUTS].rows else {}
        fingerprints = results[_EF].rows
        if rollout.get("git_sha") and fingerprints:
            return Verdict.PREDICTED, [f"E{_ROLLOUTS + 1}", f"E{_EF + 1}"], []
        return Verdict.CONTRADICTED, [], [f"E{_ROLLOUTS + 1}"]

    if category is Category.RESOURCE_LEAK:
        if _value(results[_POOL]) >= POOL_SATURATED:
            return Verdict.PREDICTED, [f"E{_POOL + 1}"], []
        return Verdict.CONTRADICTED, [], [f"E{_POOL + 1}"]

    return Verdict.INCONCLUSIVE, [], []


def _confidence(status: HypothesisStatus) -> float:
    """Rubric v0: deterministic, never model-asserted (R5). W4 replaces the weights."""
    if status is HypothesisStatus.SUPPORTED:
        return 0.9
    if status is HypothesisStatus.RULED_OUT:
        return 0.1
    return 0.2


def _prompt(state: GraphState) -> str:
    incident: Incident = state["incident"]
    lines = [f"Alert {incident.alert_name} on {incident.service}."]
    lines.extend(f"- {e.id}: {e.claim}" for e in state.get("evidence", []))
    return "\n".join(lines)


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
            raise ValueError(
                f"R3: expected {MIN_HYPOTHESES}-{MAX_HYPOTHESES} hypotheses, "
                f"got {len(batch.drafts)}"
            )
        hypotheses = [
            Hypothesis(id=f"H{i + 1}", statement=d.statement, category=d.category)
            for i, d in enumerate(batch.drafts)
        ]
        return {"hypotheses": hypotheses}

    def plan_tests(state: GraphState) -> dict[str, Any]:
        planned: list[Hypothesis] = []
        for h in state["hypotheses"]:
            tool, query, prediction = _TESTS.get(
                h.category,
                (Source.PROM, "no test", "no falsifying test exists for this category yet"),
            )
            planned.append(
                Hypothesis(
                    id=h.id,
                    statement=h.statement,
                    category=h.category,
                    tests=[HypothesisTest(tool=tool, query=query, prediction=prediction)],
                )
            )
        return {"hypotheses": planned}

    def evaluate(state: GraphState) -> dict[str, Any]:
        results = state["results"]
        evaluated: list[Hypothesis] = []
        for h in state["hypotheses"]:
            verdict, supporting, contradicting = _judge(h.category, results)
            test = h.tests[0].model_copy(
                update={"verdict": verdict, "evidence_ids": supporting + contradicting}
            )
            if verdict is Verdict.PREDICTED and supporting:
                status = HypothesisStatus.SUPPORTED
                reason = None
            elif verdict is Verdict.CONTRADICTED:
                status = HypothesisStatus.RULED_OUT
                reason = f"test contradicted the hypothesis: {h.tests[0].prediction}"
            else:
                status = HypothesisStatus.OPEN
                reason = None
            evaluated.append(
                Hypothesis(
                    id=h.id,
                    statement=h.statement,
                    category=h.category,
                    confidence=_confidence(status),
                    supporting=supporting,
                    contradicting=contradicting,
                    tests=[test],
                    status=status,
                    ruled_out_reason=reason,
                )
            )
        return {"hypotheses": evaluated, "iterations": state.get("iterations", 0) + 1}

    def synthesise_rca(state: GraphState) -> dict[str, Any]:
        incident = state["incident"]
        hypotheses = state["hypotheses"]
        supported = [h for h in hypotheses if h.status is HypothesisStatus.SUPPORTED]

        if not supported:
            return {
                "report": RcaReport(
                    incident_id=incident.id,
                    category=Category.UNKNOWN,
                    confidence=0.0,
                    abstained=True,
                    next_checks=["inspect the latest rollout and the new error fingerprint"],
                )
            }

        best = max(supported, key=lambda h: h.confidence)
        cited = set(best.supporting)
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

    return {
        "collect_signals": collect_signals,
        "generate_hypotheses": generate_hypotheses,
        "plan_tests": plan_tests,
        "evaluate": evaluate,
        "synthesise_rca": synthesise_rca,
    }
