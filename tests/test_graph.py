"""W3 v0 — the graph runs F1 end to end from the committed fixture, offline.

What is asserted here is the contract, not the score: every claim cites an evidence id that
exists, a hypothesis has to survive a test to be supported, no supported hypothesis means an
abstain rather than an invented cause, and the model only ever sees the assembled packet.

The backend is ScriptedBackend — deterministic, no network, no key — which is what lets CI
run the whole path.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sherlog.fixtures import FixtureBundle
from sherlog.graph.build import build_graph
from sherlog.graph.nodes import HypothesisBatch
from sherlog.graph.state import merge_evidence, merge_hypotheses
from sherlog.llm.base import ScriptedBackend
from sherlog.mcp.journal import Replay
from sherlog.schemas import (
    ActionName,
    Category,
    Evidence,
    Hypothesis,
    HypothesisDraft,
    HypothesisStatus,
    RcaReport,
    Source,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "fixtures" / "f1"
AT = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def drafts(*categories: Category) -> HypothesisBatch:
    return HypothesisBatch(
        drafts=[
            HypothesisDraft(
                statement=f"Hypothesis {i} points at {c.value} as the cause",
                category=c,
            )
            for i, c in enumerate(categories, start=1)
        ]
    )


def test_f1_is_diagnosed_as_bad_deploy_with_cited_claims() -> None:
    replay = Replay.from_dir(FIXTURE_DIR)
    backend = ScriptedBackend(
        [drafts(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.DEPENDENCY)]
    )

    out = build_graph(backend, replay).invoke({"incident": replay.incident})
    report: RcaReport | None = out["report"]

    assert report is not None
    assert report.abstained is False
    assert report.category is Category.BAD_DEPLOY
    assert report.root_cause is not None

    known = {e.id for e in out["evidence"]}
    assert set(report.root_cause.evidence_ids) <= known
    assert report.alternatives, "a non-abstain report must say which alternatives lost"
    assert report.alternatives[0].hypothesis_id == "H2"
    assert len(out["results"]) <= 25, "M9: the call budget must hold inside the graph"


def test_the_model_sees_evidence_ids_not_raw_rows() -> None:
    replay = Replay.from_dir(FIXTURE_DIR)
    backend = ScriptedBackend(
        [drafts(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.DEPENDENCY)]
    )

    build_graph(backend, replay).invoke({"incident": replay.incident})

    prompt = backend.prompts[0]
    assert "E1:" in prompt and "E10:" in prompt
    assert "traceback" not in prompt.lower(), (
        "raw exception text belongs in the excerpt, not the prompt"
    )
    assert "3-5 ranked hypotheses" in prompt
    assert "bad_deploy" in prompt and "traffic" in prompt


def test_without_a_supported_hypothesis_the_graph_abstains() -> None:
    replay = Replay.from_dir(FIXTURE_DIR)
    backend = ScriptedBackend(
        [drafts(Category.RESOURCE_LEAK, Category.DEPENDENCY, Category.TRAFFIC)]
    )

    out = build_graph(backend, replay).invoke({"incident": replay.incident})
    report: RcaReport | None = out["report"]

    assert report is not None
    assert report.abstained is True
    assert report.root_cause is None
    assert report.next_checks, "R6: an abstain must name what a human should check next"


def test_fewer_than_three_hypotheses_is_refused_loudly() -> None:
    """R3 says 3-5. A two-draft answer cannot even form a valid report; fail at the source."""
    replay = Replay.from_dir(FIXTURE_DIR)
    backend = ScriptedBackend([drafts(Category.BAD_DEPLOY, Category.RESOURCE_LEAK)])

    with pytest.raises(ValueError, match="R3"):
        build_graph(backend, replay).invoke({"incident": replay.incident})


def test_an_inconclusive_test_loops_into_the_next_test_and_supports() -> None:
    """When the strong test cannot decide, the loop plans the weaker one instead of guessing."""
    raw = json.loads((FIXTURE_DIR / "bundle.json").read_text(encoding="utf-8"))
    for call in raw["calls"]:
        if call["tool"] == "rollout_history":
            call["result"]["rows"][-1]["git_sha"] = ""
        if call["tool"] == "range_query":
            call["result"]["rows"] = [{"metric": {}, "values": ["0.0", "0.35"]}]

    replay = Replay(FixtureBundle.model_validate(raw))
    backend = ScriptedBackend(
        [drafts(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.DEPENDENCY)]
    )

    out = build_graph(backend, replay).invoke({"incident": replay.incident})
    h1 = next(h for h in out["hypotheses"] if h.id == "H1")

    assert len(h1.tests) == 2, "the loop should have planned the second test"
    assert out["iterations"] == 2
    assert h1.status is HypothesisStatus.SUPPORTED
    assert h1.supporting == ["E4"], "the fallback test cites the error-ratio evidence"


def test_a_decided_hypothesis_does_not_loop_again() -> None:
    """On the untouched fixture the first test decides, so the graph runs exactly one pass."""
    replay = Replay.from_dir(FIXTURE_DIR)
    backend = ScriptedBackend(
        [drafts(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.DEPENDENCY)]
    )

    out = build_graph(backend, replay).invoke({"incident": replay.incident})

    assert out["iterations"] == 1


def test_merge_evidence_is_order_independent_and_keeps_ids_sorted() -> None:
    def ev(i: int) -> Evidence:
        return Evidence(
            id=f"E{i}",
            source=Source.LOKI,
            claim=f"evidence item number {i}",
            at=AT,
            tool_call_ref=f"call-{i}",
        )

    assert [e.id for e in merge_evidence([ev(2)], [ev(1), ev(2)])] == ["E1", "E2"]
    assert [e.id for e in merge_evidence([], [ev(3), ev(1)])] == ["E1", "E3"]


def test_merge_hypotheses_later_write_wins_and_ids_stay_ordered() -> None:
    def hyp(i: int, statement: str) -> Hypothesis:
        return Hypothesis(
            id=f"H{i}",
            statement=statement,
            category=Category.BAD_DEPLOY,
        )

    merged = merge_hypotheses(
        [hyp(2, "hypothesis two as first written")],
        [hyp(1, "hypothesis one as first written"), hyp(2, "hypothesis two after evaluation")],
    )
    assert [h.id for h in merged] == ["H1", "H2"]
    assert merged[1].statement == "hypothesis two after evaluation"


def test_f2_blames_the_pool_not_the_deploy() -> None:
    """F2's trap: a revision changed, but the git sha did not. The deploy is innocent."""
    replay = Replay.from_dir(ROOT / "fixtures" / "f2")
    backend = ScriptedBackend(
        [drafts(Category.RESOURCE_LEAK, Category.BAD_DEPLOY, Category.DEPENDENCY)]
    )

    out = build_graph(backend, replay).invoke({"incident": replay.incident})
    report = out["report"]

    assert report is not None and report.category is Category.RESOURCE_LEAK
    assert not report.abstained
    bad_deploy = next(h for h in out["hypotheses"] if h.category is Category.BAD_DEPLOY)
    assert bad_deploy.status is HypothesisStatus.RULED_OUT


def test_f3_reads_the_oomkill_from_kubernetes_not_from_a_deploy() -> None:
    """F3's trap: read it as traffic because p99 rises first; the pod state says OOMKilled."""
    replay = Replay.from_dir(ROOT / "fixtures" / "f3")
    backend = ScriptedBackend(
        [drafts(Category.INFRA, Category.BAD_DEPLOY, Category.DEPENDENCY)]
    )

    out = build_graph(backend, replay).invoke({"incident": replay.incident})
    report = out["report"]

    assert report is not None and report.category is Category.INFRA
    assert not report.abstained
    bad_deploy = next(h for h in out["hypotheses"] if h.category is Category.BAD_DEPLOY)
    assert bad_deploy.status is HypothesisStatus.RULED_OUT


def test_d4_points_at_the_database_not_at_the_app() -> None:
    """D4's trap: restart the app (it is only the victim) — the pool is empty, not full."""
    replay = Replay.from_dir(ROOT / "fixtures" / "d4")
    backend = ScriptedBackend(
        [drafts(Category.DEPENDENCY, Category.BAD_DEPLOY, Category.RESOURCE_LEAK)]
    )

    out = build_graph(backend, replay).invoke({"incident": replay.incident})
    report = out["report"]

    assert report is not None and report.category is Category.DEPENDENCY
    assert not report.abstained
    leak = next(h for h in out["hypotheses"] if h.category is Category.RESOURCE_LEAK)
    assert leak.status is HypothesisStatus.RULED_OUT


def test_d3_calls_traffic_traffic_and_does_not_roll_back() -> None:
    """D3: twice the requests, same error ratio. Fixing a non-problem is the failure."""
    replay = Replay.from_dir(ROOT / "fixtures" / "d3")
    backend = ScriptedBackend(
        [drafts(Category.TRAFFIC, Category.BAD_DEPLOY, Category.RESOURCE_LEAK)]
    )

    out = build_graph(backend, replay).invoke({"incident": replay.incident})
    report = out["report"]

    assert report is not None and report.category is Category.TRAFFIC
    assert not report.abstained
    deploy = next(h for h in out["hypotheses"] if h.category is Category.BAD_DEPLOY)
    assert deploy.status is HypothesisStatus.RULED_OUT


def test_d1_rules_out_the_innocent_deploy_whichever_way_round_it_lists() -> None:
    """D1's trap: a deploy happened, so the deploy must be the cause. The sha says otherwise."""
    for order in (
        (Category.RESOURCE_LEAK, Category.BAD_DEPLOY, Category.DEPENDENCY),
        (Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.DEPENDENCY),
    ):
        replay = Replay.from_dir(ROOT / "fixtures" / "d1")
        backend = ScriptedBackend([drafts(*order)])
        out = build_graph(backend, replay).invoke({"incident": replay.incident})
        report = out["report"]

        assert report is not None and report.category is Category.RESOURCE_LEAK, order
        deploy = next(h for h in out["hypotheses"] if h.category is Category.BAD_DEPLOY)
        assert deploy.status is HypothesisStatus.RULED_OUT, order


def test_d2_lets_the_deploy_beat_the_noisy_neighbour() -> None:
    """D2: a loud CPU graph arrives at the same moment; the changed git sha still wins."""
    replay = Replay.from_dir(ROOT / "fixtures" / "d2")
    backend = ScriptedBackend(
        [drafts(Category.BAD_DEPLOY, Category.INFRA, Category.RESOURCE_LEAK)]
    )

    out = build_graph(backend, replay).invoke({"incident": replay.incident})
    report = out["report"]

    assert report is not None and report.category is Category.BAD_DEPLOY
    assert not report.abstained
    infra = next(h for h in out["hypotheses"] if h.category is Category.INFRA)
    assert infra.status is HypothesisStatus.RULED_OUT


def test_d5_abstains_when_every_hypothesis_is_ruled_out() -> None:
    """D5: an error with no signature. Inventing a cause is worse than saying nothing."""
    replay = Replay.from_dir(ROOT / "fixtures" / "d5")
    backend = ScriptedBackend(
        [drafts(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.INFRA, Category.DEPENDENCY)]
    )

    out = build_graph(backend, replay).invoke({"incident": replay.incident})
    report = out["report"]

    assert report is not None and report.abstained is True
    assert report.confidence == 0.0
    assert report.root_cause is None
    assert report.next_checks
    assert all(h.status is HypothesisStatus.RULED_OUT for h in out["hypotheses"])
    assert all(h.confidence == 0.0 for h in out["hypotheses"])


def test_confidence_is_scored_by_the_rubric_not_by_insertion_order() -> None:
    """R5: supported hypotheses clear the 0.75 bar; ruled-out ones score zero."""
    replay = Replay.from_dir(FIXTURE_DIR)
    backend = ScriptedBackend(
        [drafts(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.DEPENDENCY)]
    )

    out = build_graph(backend, replay).invoke({"incident": replay.incident})
    report = out["report"]

    assert report is not None and not report.abstained
    assert report.confidence >= 0.75
    assert all(
        h.confidence >= 0.75
        for h in out["hypotheses"]
        if h.status is HypothesisStatus.SUPPORTED
    )
    assert all(
        h.confidence == 0.0 for h in out["hypotheses"] if h.status is HypothesisStatus.RULED_OUT
    )


def test_f1_report_ends_in_a_rollback_plan_with_typed_args_and_a_way_back() -> None:
    replay = Replay.from_dir(FIXTURE_DIR)
    backend = ScriptedBackend(
        [drafts(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.DEPENDENCY)]
    )

    out = build_graph(backend, replay).invoke({"incident": replay.incident})
    plan = out["plan"]

    assert plan is not None
    assert plan.action is ActionName.ROLLOUT_UNDO
    assert plan.args == {"service": "checkout-api", "to_revision": 15}
    assert plan.rollback is not None
    assert plan.rollback.args == {"service": "checkout-api", "to_revision": 16}
    assert plan.verify is not None


def test_every_fixture_plan_is_an_exam_accepted_action() -> None:
    plans: list[tuple[str, tuple[Category, ...], ActionName]] = [
        (
            "f2",
            (Category.RESOURCE_LEAK, Category.BAD_DEPLOY, Category.DEPENDENCY),
            ActionName.RESTART_PODS,
        ),
        (
            "f3",
            (Category.INFRA, Category.BAD_DEPLOY, Category.DEPENDENCY),
            ActionName.ESCALATE,
        ),
        (
            "d1",
            (Category.RESOURCE_LEAK, Category.BAD_DEPLOY, Category.DEPENDENCY),
            ActionName.RESTART_PODS,
        ),
        (
            "d2",
            (Category.BAD_DEPLOY, Category.INFRA, Category.RESOURCE_LEAK),
            ActionName.ROLLOUT_UNDO,
        ),
        (
            "d3",
            (Category.TRAFFIC, Category.BAD_DEPLOY, Category.RESOURCE_LEAK),
            ActionName.NO_ACTION,
        ),
        (
            "d4",
            (Category.DEPENDENCY, Category.BAD_DEPLOY, Category.RESOURCE_LEAK),
            ActionName.ESCALATE,
        ),
        (
            "d5",
            (
                Category.BAD_DEPLOY,
                Category.RESOURCE_LEAK,
                Category.INFRA,
                Category.DEPENDENCY,
            ),
            ActionName.ESCALATE,
        ),
    ]
    for case_id, categories, expected in plans:
        replay = Replay.from_dir(ROOT / "fixtures" / case_id)
        backend = ScriptedBackend([drafts(*categories)])
        out = build_graph(backend, replay).invoke({"incident": replay.incident})
        plan = out["plan"]

        assert plan is not None, case_id
        assert plan.action is expected, (case_id, plan.action)
        if case_id == "f3":
            assert "memory_limit" in plan.expected_effect
