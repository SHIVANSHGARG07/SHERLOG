"""The deterministic rubric (ADR-0003, R5) — the score is computed, never claimed.

A rubric that only ever produces 0.9 for anything called "supported" would pass the graph
tests and still be decoration. These tests pin each signal, the two routing thresholds and
the reproducibility property the eval depends on: same evidence set in, same score out.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sherlog.rubric import DEFAULT_RUBRIC, RUBRIC_VERSION, Route, Score, score_hypothesis
from sherlog.schemas import (
    Category,
    Evidence,
    Hypothesis,
    HypothesisStatus,
    HypothesisTest,
    Incident,
    Source,
    Verdict,
    Window,
)

AT = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def incident() -> Incident:
    return Incident(
        id="inc-rubric",
        service="checkout-api",
        alert_name="HighErrorRate",
        severity="critical",
        window=Window(start=AT - timedelta(minutes=30), end=AT),
        baseline=Window(start=AT - timedelta(hours=24), end=AT - timedelta(minutes=30)),
        created_at=AT,
    )


def ev(i: int, source: Source, *, at: datetime | None = None) -> Evidence:
    return Evidence(
        id=f"E{i}",
        source=source,
        claim=f"evidence item {i} from {source.value}",
        at=at or AT + timedelta(seconds=20),
        tool_call_ref=f"call-{i}",
    )


FOUR_SOURCES = [
    ev(1, Source.LOKI),
    ev(2, Source.PROM),
    ev(3, Source.K8S),
    ev(4, Source.GIT),
]


def hyp(
    *,
    hid: str = "H1",
    status: HypothesisStatus,
    supporting: list[str],
    contradicting: list[str] | None = None,
) -> Hypothesis:
    tests = []
    if status is HypothesisStatus.SUPPORTED:
        tests = [
            HypothesisTest(
                tool=Source.K8S,
                query="list_pods",
                prediction="a prediction that could have failed",
                verdict=Verdict.PREDICTED,
                evidence_ids=list(supporting),
            )
        ]
    return Hypothesis(
        id=hid,
        statement="a plausible hypothesis statement",
        category=Category.BAD_DEPLOY,
        supporting=supporting,
        contradicting=contradicting or [],
        tests=tests,
        status=status,
        ruled_out_reason="test contradicted the hypothesis"
        if status is HypothesisStatus.RULED_OUT
        else None,
    )


def test_snapshot_multi_source_supported_hypothesis_scores_the_adr0003_signals() -> None:
    h1 = hyp(status=HypothesisStatus.SUPPORTED, supporting=["E1", "E3"])
    h2 = hyp(
        hid="H2",
        status=HypothesisStatus.RULED_OUT,
        supporting=[],
        contradicting=["E2"],
    )

    score = score_hypothesis(
        h1, evidence=FOUR_SOURCES, hypotheses=[h1, h2], incident=incident()
    )

    assert score.total == 0.9
    assert tuple((s.name, s.points) for s in score.signals) == (
        ("falsification_passed", 0.2),
        ("independent_sources", 0.35),
        ("onset_aligned", 0.25),
        ("competitor_ruled_out", 0.1),
    )
    assert score.route() is Route.SYNTHESISE


def test_the_same_evidence_set_always_produces_the_same_score() -> None:
    """R5: reproducible in replay (M6). No randomness, no clock read, no model call."""
    h1 = hyp(status=HypothesisStatus.SUPPORTED, supporting=["E1", "E3"])
    h2 = hyp(hid="H2", status=HypothesisStatus.RULED_OUT, supporting=[], contradicting=["E2"])

    first = score_hypothesis(h1, evidence=FOUR_SOURCES, hypotheses=[h1, h2], incident=incident())
    second = score_hypothesis(h1, evidence=FOUR_SOURCES, hypotheses=[h1, h2], incident=incident())

    assert first == second


def test_single_source_support_pays_the_penalty_and_still_clears_the_threshold() -> None:
    """F2/F3/D3 rest on one source; -0.15 leaves them exactly at 0.75."""
    h1 = hyp(status=HypothesisStatus.SUPPORTED, supporting=["E2"])
    h2 = hyp(
        hid="H2", status=HypothesisStatus.RULED_OUT, supporting=[], contradicting=["E2"]
    )

    score = score_hypothesis(h1, evidence=FOUR_SOURCES, hypotheses=[h1, h2], incident=incident())

    assert score.total == 0.75
    assert ("single_source", -0.15) in tuple((s.name, s.points) for s in score.signals)
    assert score.route() is Route.SYNTHESISE


def test_a_thin_evidence_set_cannot_reach_the_synthesis_threshold() -> None:
    """With only metrics collected there is no multi-source signal — continue, not claim."""
    thin = [ev(2, Source.PROM)]
    h1 = hyp(status=HypothesisStatus.SUPPORTED, supporting=["E2"])
    h2 = hyp(hid="H2", status=HypothesisStatus.RULED_OUT, supporting=[], contradicting=["E2"])

    score = score_hypothesis(h1, evidence=thin, hypotheses=[h1, h2], incident=incident())

    assert score.total == 0.4
    assert "independent_sources" not in {s.name for s in score.signals}
    assert score.route() is Route.CONTINUE


def test_evidence_outside_the_onset_window_earns_no_onset_signal() -> None:
    old = [
        ev(1, Source.LOKI, at=AT - timedelta(hours=2)),
        ev(2, Source.PROM, at=AT - timedelta(hours=2)),
        ev(3, Source.K8S, at=AT - timedelta(hours=2)),
        ev(4, Source.GIT, at=AT - timedelta(hours=2)),
    ]
    h1 = hyp(status=HypothesisStatus.SUPPORTED, supporting=["E1", "E3"])
    h2 = hyp(hid="H2", status=HypothesisStatus.RULED_OUT, supporting=[], contradicting=["E2"])

    score = score_hypothesis(h1, evidence=old, hypotheses=[h1, h2], incident=incident())

    assert score.total == 0.65
    assert "onset_aligned" not in {s.name for s in score.signals}
    assert score.route() is Route.CONTINUE


def test_unaddressed_contradiction_drops_a_supported_hypothesis_below_threshold() -> None:
    h1 = hyp(
        status=HypothesisStatus.SUPPORTED,
        supporting=["E1", "E3"],
        contradicting=["E2"],
    )
    h2 = hyp(hid="H2", status=HypothesisStatus.RULED_OUT, supporting=[], contradicting=["E2"])

    score = score_hypothesis(h1, evidence=FOUR_SOURCES, hypotheses=[h1, h2], incident=incident())

    assert score.total == 0.6
    assert ("unaddressed_contradiction", -0.3) in tuple((s.name, s.points) for s in score.signals)
    assert score.route() is Route.CONTINUE


def test_ruled_out_hypothesis_scores_zero_and_routes_to_abstain() -> None:
    h2 = hyp(hid="H2", status=HypothesisStatus.RULED_OUT, supporting=[], contradicting=["E2"])

    score = score_hypothesis(h2, evidence=FOUR_SOURCES, hypotheses=[h2], incident=incident())

    assert score.total == 0.0
    assert score.route() is Route.ABSTAIN


def test_routes_use_the_thresholds_from_config_not_hardcoded_numbers() -> None:
    assert Score(0.75, ()).route() is Route.SYNTHESISE
    assert Score(0.74, ()).route() is Route.CONTINUE
    assert Score(0.4, ()).route() is Route.CONTINUE
    assert Score(0.39, ()).route() is Route.ABSTAIN
    assert DEFAULT_RUBRIC.synthesise_threshold == 0.75
    assert DEFAULT_RUBRIC.abstain_threshold == 0.40
    assert RUBRIC_VERSION
