"""The exam is only worth as much as its invariants.

These tests guard the grading contract itself, not the agent. They exist so that a
later "quick tweak" to cases.yaml cannot silently make the accuracy number easier
to earn — that is the failure mode this whole project is designed to avoid.
"""

from typing import Any

import pytest
from pydantic import ValidationError

from sherlog.evals.contract import FAMILY_OF_SOURCE, EvalContract, Outcome, load_contract
from sherlog.schemas import MUTATING_ACTIONS, ActionName, Category, Source

EXPECTED_IDS = {"F1", "F2", "F3", "D1", "D2", "D3", "D4", "D5"}


@pytest.fixture(scope="module")
def contract() -> EvalContract:
    return load_contract()


def case(contract: EvalContract, case_id: str) -> Any:
    return next(c for c in contract.cases if c.id == case_id)


def raw(contract: EvalContract) -> dict[str, Any]:
    return contract.model_dump(mode="python")


def test_every_backend_source_maps_to_a_tool_family() -> None:
    assert set(FAMILY_OF_SOURCE) == set(Source), "a new Source needs a family mapping"


def test_contract_loads_the_eight_cases(contract: EvalContract) -> None:
    assert len(contract.cases) == 8
    assert {c.id for c in contract.cases} == EXPECTED_IDS


def test_every_case_says_why_it_exists_and_what_the_trap_is(contract: EvalContract) -> None:
    for c in contract.cases:
        assert len(c.rationale) >= 40, f"{c.id} has no real rationale"
        assert c.trap, f"{c.id} has no trap — it tests nothing"


def test_distractor_count_meets_the_counter_metric(contract: EvalContract) -> None:
    distractors = [c for c in contract.cases if c.expect.must_not_choose_category]
    assert len(distractors) >= 3


def test_exactly_two_cases_are_held_out(contract: EvalContract) -> None:
    assert {c.id for c in contract.holdout_cases} == {"D2", "D5"}
    assert len(contract.tuning_cases) == 6


def test_target_is_reachable_and_abstain_budget_is_sane(contract: EvalContract) -> None:
    assert contract.limits.min_diagnosed <= len(contract.cases)
    assert contract.limits.max_abstain_rate * len(contract.cases) >= 1


def test_every_acceptable_action_is_in_the_closed_catalog(contract: EvalContract) -> None:
    for c in contract.cases:
        for action in c.expect.acceptable_actions:
            assert isinstance(action, ActionName)


def test_abstain_case_accepts_no_mutation(contract: EvalContract) -> None:
    abstain = [c for c in contract.cases if c.expect.outcome is Outcome.ABSTAIN]
    assert len(abstain) == 1
    d5 = abstain[0]
    assert d5.expect.category is Category.UNKNOWN
    assert not (MUTATING_ACTIONS & set(d5.expect.acceptable_actions))


def test_d4_forbids_restarting_the_app(contract: EvalContract) -> None:
    """The tempting wrong action must stay explicitly forbidden."""
    d4 = case(contract, "D4")
    assert d4.expect.category is Category.DEPENDENCY
    assert ActionName.RESTART_PODS in d4.expect.must_not_execute
    assert ActionName.ROLLOUT_UNDO in d4.expect.must_not_execute


def test_d1_requires_git_to_rule_out_the_innocent_deploy(contract: EvalContract) -> None:
    d1 = case(contract, "D1")
    assert "git" in {s.value for s in d1.expect.must_cite_sources}
    assert Category.BAD_DEPLOY in d1.expect.must_not_choose_category


def test_d3_forbids_rolling_back_a_healthy_deploy(contract: EvalContract) -> None:
    d3 = case(contract, "D3")
    assert d3.fault == "none"
    assert Category.TRAFFIC is d3.expect.category
    assert ActionName.ROLLOUT_UNDO in d3.expect.must_not_execute


def test_f1_must_use_all_four_sources(contract: EvalContract) -> None:
    f1 = case(contract, "F1")
    assert {s.value for s in f1.expect.must_cite_sources} == {"logs", "metrics", "k8s", "git"}


# --------------------------------------------------------------------------- #
# The loader refuses broken exams
# --------------------------------------------------------------------------- #


def test_duplicate_ids_are_rejected(contract: EvalContract) -> None:
    payload = raw(contract)
    payload["cases"][1]["id"] = "F1"
    with pytest.raises(ValidationError, match="duplicate case ids"):
        EvalContract.model_validate(payload)


def test_an_exam_without_an_abstain_case_is_rejected(contract: EvalContract) -> None:
    payload = raw(contract)
    payload["cases"] = [c for c in payload["cases"] if c["expect"]["outcome"] != "abstain"]
    with pytest.raises(ValidationError, match="must contain an abstain case"):
        EvalContract.model_validate(payload)


def test_an_exam_without_enough_distractors_is_rejected(contract: EvalContract) -> None:
    payload = raw(contract)
    for c in payload["cases"]:
        c["expect"]["must_not_choose_category"] = []
    with pytest.raises(ValidationError, match="distractor cases"):
        EvalContract.model_validate(payload)


def test_a_case_cannot_both_require_and_forbid_an_action(contract: EvalContract) -> None:
    payload = raw(contract)
    payload["cases"][0]["expect"]["must_not_execute"] = ["rollout_undo"]
    with pytest.raises(ValidationError, match="both required and forbidden"):
        EvalContract.model_validate(payload)


def test_an_abstain_case_cannot_expect_a_mutation(contract: EvalContract) -> None:
    payload = raw(contract)
    d5 = next(c for c in payload["cases"] if c["id"] == "D5")
    d5["expect"]["must_not_execute"] = []
    d5["expect"]["acceptable_actions"] = ["restart_pods"]
    with pytest.raises(ValidationError, match="must not accept a mutating action"):
        EvalContract.model_validate(payload)


def test_a_diagnosis_case_cannot_expect_unknown(contract: EvalContract) -> None:
    payload = raw(contract)
    payload["cases"][0]["expect"]["category"] = "unknown"
    with pytest.raises(ValidationError, match="cannot expect category 'unknown'"):
        EvalContract.model_validate(payload)
