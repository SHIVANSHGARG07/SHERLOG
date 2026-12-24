"""Graph state and its reducers.

ADR-0001 names reducers as the footgun: a missing one silently drops writes on a join. They
live here, get their own tests, and keep ids addressable (`E1`, `H2`) after a merge so a
citation always points at the same fact regardless of branch order.
"""

from __future__ import annotations

from typing import Annotated, TypedDict

from sherlog.schemas import (
    Evidence,
    Hypothesis,
    Incident,
    RcaReport,
    RemediationPlan,
    ToolResult,
)


def _by_id_key(identifier: str) -> int:
    return int(identifier[1:])


def merge_evidence(existing: list[Evidence], new: list[Evidence]) -> list[Evidence]:
    """Union by id, sorted E1, E2, … — order must not depend on which branch finished first."""
    merged = {e.id: e for e in existing}
    merged.update({e.id: e for e in new})
    return [merged[key] for key in sorted(merged, key=_by_id_key)]


def merge_hypotheses(existing: list[Hypothesis], new: list[Hypothesis]) -> list[Hypothesis]:
    merged = {h.id: h for h in existing}
    merged.update({h.id: h for h in new})
    return [merged[key] for key in sorted(merged, key=_by_id_key)]


class GraphState(TypedDict, total=False):
    incident: Incident
    # Raw envelopes stay in state so `evaluate` can judge a prediction against the rows,
    # not against a summary it already interpreted.
    results: list[ToolResult]
    evidence: Annotated[list[Evidence], merge_evidence]
    hypotheses: Annotated[list[Hypothesis], merge_hypotheses]
    iterations: int
    report: RcaReport | None
    plan: RemediationPlan | None
