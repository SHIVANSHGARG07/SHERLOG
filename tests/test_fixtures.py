"""The fixture contract — what `make record` writes and `make eval` replays.

These tests protect R12 (offline replay) and M6 (CI runs from fixtures). If one of them
breaks, the eval can still be green while measuring nothing.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from sherlog.fixtures import FixtureBundle, load_bundle, save_bundle
from sherlog.schemas import ToolResult

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "fixtures" / "f1-demo" / "bundle.json"


@pytest.fixture(scope="module")
def bundle() -> FixtureBundle:
    return load_bundle(EXAMPLE)


def test_the_committed_example_is_valid(bundle: FixtureBundle) -> None:
    assert bundle.meta.case_id == "F1"
    assert bundle.meta.incident_id == bundle.incident.id
    assert bundle.tools_called() == ["search_logs", "query_range", "rollout_history"]


def test_every_call_carries_a_bounded_envelope(bundle: FixtureBundle) -> None:
    for call in bundle.calls:
        assert isinstance(call.result, ToolResult)
        assert len(call.result.rows) <= 50


def test_bundle_round_trips_through_disk(bundle: FixtureBundle, tmp_path: Path) -> None:
    written = save_bundle(bundle, tmp_path)
    assert written.exists()
    reloaded = load_bundle(written)
    assert reloaded.content_hash() == bundle.content_hash()
    assert reloaded.tools_called() == bundle.tools_called()


def test_hash_changes_when_a_tool_response_changes(bundle: FixtureBundle) -> None:
    raw = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    raw["calls"][0]["result"]["total_matches"] = 411
    tampered = FixtureBundle.model_validate(raw)
    assert tampered.content_hash() != bundle.content_hash()


# --------------------------------------------------------------------------- #
# The invariants replay depends on
# --------------------------------------------------------------------------- #


def raw_example() -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    return payload


def test_a_gap_in_sequence_is_rejected() -> None:
    raw = raw_example()
    raw["calls"][1]["seq"] = 5
    with pytest.raises(ValidationError, match="contiguous"):
        FixtureBundle.model_validate(raw)


def test_a_repeated_call_must_be_a_cache_hit() -> None:
    raw = raw_example()
    raw["calls"].append(dict(raw["calls"][0]))
    raw["calls"][-1]["seq"] = 4
    with pytest.raises(ValidationError, match="cached=False"):
        FixtureBundle.model_validate(raw)
    raw["calls"][-1]["cached"] = True
    assert len(FixtureBundle.model_validate(raw).calls) == 4


def test_incident_id_must_match_the_meta() -> None:
    raw = raw_example()
    raw["incident"]["id"] = "some-other-incident"
    with pytest.raises(ValidationError, match=r"must match meta\.incident_id"):
        FixtureBundle.model_validate(raw)


def test_recorded_at_must_be_timezone_aware() -> None:
    raw = raw_example()
    raw["meta"]["recorded_at"] = "2026-12-05T04:00:00"
    with pytest.raises(ValidationError, match="timezone-aware"):
        FixtureBundle.model_validate(raw)
