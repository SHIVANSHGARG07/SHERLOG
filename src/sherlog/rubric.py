"""The deterministic confidence rubric (ADR-0003, R5).

The model never states a confidence — this module computes it from the evidence set.
Every point is attributable to a named signal, and the same inputs always produce the
same score: that is what makes the number replayable (M6) and explainable to a human
deciding whether to approve a rollback.

Weights and thresholds live in `RubricConfig`, not buried in the formula (ADR-0003:
"weights and thresholds are configuration, not constants, because W4's eval decides them").
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from sherlog.schemas import (
    Evidence,
    Hypothesis,
    HypothesisStatus,
    Incident,
    Verdict,
)


@dataclass(frozen=True, slots=True)
class RubricConfig:
    """The ADR-0003 weight table, plus the two routing thresholds."""

    independent_sources: float = 0.35
    onset_aligned: float = 0.25
    test_passed: float = 0.20
    competitor_ruled_out: float = 0.10
    single_source: float = -0.15
    unaddressed_contradiction: float = -0.30
    synthesise_threshold: float = 0.75
    abstain_threshold: float = 0.40
    min_independent_sources: int = 3
    onset_slack_s: int = 300


DEFAULT_RUBRIC = RubricConfig()

# ADR-0003: the eval report states the rubric version next to the accuracy number, because
# tuning the weights without saying so would make two accuracy numbers incomparable.
RUBRIC_VERSION = "adr-0003/v1"


class Route(StrEnum):
    SYNTHESISE = "synthesise"
    CONTINUE = "continue"
    ABSTAIN = "abstain"


@dataclass(frozen=True, slots=True)
class Signal:
    """One named contribution to a score — what the report can point at."""

    name: str
    points: float
    reason: str


@dataclass(frozen=True, slots=True)
class Score:
    total: float
    signals: tuple[Signal, ...]

    def route(self, config: RubricConfig = DEFAULT_RUBRIC) -> Route:
        if self.total >= config.synthesise_threshold:
            return Route.SYNTHESISE
        if self.total < config.abstain_threshold:
            return Route.ABSTAIN
        return Route.CONTINUE


def score_hypothesis(
    hypothesis: Hypothesis,
    *,
    evidence: list[Evidence],
    hypotheses: list[Hypothesis],
    incident: Incident,
    config: RubricConfig = DEFAULT_RUBRIC,
) -> Score:
    """Score one hypothesis over the evidence set. Deterministic by construction."""
    by_id = {e.id: e for e in evidence}
    supporting = [by_id[i] for i in hypothesis.supporting if i in by_id]
    signals: list[Signal] = []

    if hypothesis.status is HypothesisStatus.RULED_OUT:
        signals.append(
            Signal(
                "contradicted_by_test",
                config.unaddressed_contradiction,
                "a falsification test contradicted the hypothesis",
            )
        )
    elif hypothesis.status is HypothesisStatus.SUPPORTED:
        predicted = any(t.verdict is Verdict.PREDICTED for t in hypothesis.tests)
        if predicted and supporting:
            signals.append(
                Signal(
                    "falsification_passed",
                    config.test_passed,
                    "a falsification test predicted correctly and cited supporting evidence",
                )
            )

        families = {e.source for e in evidence}
        if len(families) >= config.min_independent_sources:
            signals.append(
                Signal(
                    "independent_sources",
                    config.independent_sources,
                    f"{len(families)} independent sources "
                    f"({', '.join(sorted(s.value for s in families))})",
                )
            )

        deadline = incident.window.end + timedelta(seconds=config.onset_slack_s)
        if any(incident.window.start <= e.at <= deadline for e in supporting):
            signals.append(
                Signal(
                    "onset_aligned",
                    config.onset_aligned,
                    "supporting evidence was collected at the incident onset",
                )
            )

        competing = any(
            other.id != hypothesis.id
            and other.status is HypothesisStatus.RULED_OUT
            and bool(other.contradicting)
            for other in hypotheses
        )
        if competing:
            signals.append(
                Signal(
                    "competitor_ruled_out",
                    config.competitor_ruled_out,
                    "a competing hypothesis was ruled out by positive evidence",
                )
            )

        if supporting and len({e.source for e in supporting}) == 1:
            signals.append(
                Signal(
                    "single_source",
                    config.single_source,
                    "supporting evidence comes from a single source (temporal coincidence only)",
                )
            )

        if hypothesis.contradicting:
            signals.append(
                Signal(
                    "unaddressed_contradiction",
                    config.unaddressed_contradiction,
                    f"{len(hypothesis.contradicting)} contradicting evidence item(s) "
                    "left unaddressed",
                )
            )

    raw = sum(s.points for s in signals)
    total = round(min(1.0, max(0.0, raw)), 4)
    return Score(total=total, signals=tuple(signals))
