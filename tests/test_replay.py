"""Record/replay (D9) — the property that makes a green eval mean something.

The failure being guarded against is a "replay" that quietly calls the real Loki because a
fixture was missing a call: the eval would pass, offline-ness would be fiction, and nobody
would notice until a live run disagreed with a green CI. Hence the asymmetry under test —
a Recorder misses everything, a Replay raises.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from sherlog.fixtures import load_bundle, save_bundle
from sherlog.mcp.common import Gateway, ToolBudgetExceeded
from sherlog.mcp.journal import MissingRecording, Recorder, Replay, _main, incident_window
from sherlog.schemas import Source

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "fixtures" / "f1-demo"


@pytest.fixture(scope="module")
def replay() -> Replay:
    return Replay.from_dir(FIXTURE_DIR)


def emit(gateway: Gateway, tool: str = "query_logs", **args: object) -> None:
    gateway.envelope(
        tool=tool,
        args=args or {"selector": '{app="checkout-api"}'},
        query='{app="checkout-api"}',
        rows=[{"line": "boom"}],
        total_matches=1,
        duration_ms=7,
        summary="1 line matched",
    )


def test_every_recorded_call_replays_identically(replay: Replay) -> None:
    assert replay.calls, "the committed fixture must contain at least one call"
    for call in replay.calls:
        result, cached = replay.lookup(call.tool, call.args)
        assert result == call.result
        assert cached is call.cached


def test_a_call_the_fixture_does_not_have_raises_instead_of_going_live(replay: Replay) -> None:
    with pytest.raises(MissingRecording, match="fixture"):
        replay.lookup("query_logs", {"selector": "{app=never-recorded}"})


def test_the_gateway_serves_a_replay_before_any_backend_is_touched(replay: Replay) -> None:
    call = replay.calls[0]
    gateway = Gateway(source=Source.LOKI, journal=replay)
    result = gateway.replay(call.tool, call.args)
    assert result is not None
    assert result == call.result
    assert [c.cached for c in gateway.calls] == [call.cached]


def test_an_envelope_built_under_replay_refuses_to_write_into_the_recording(
    replay: Replay,
) -> None:
    """A tool that forgot the replay check must fail loudly here, never hit the network."""
    call = replay.calls[0]
    gateway = Gateway(source=Source.LOKI, journal=replay)
    with pytest.raises(RuntimeError, match="never writes"):
        gateway.envelope(
            tool=call.tool,
            args=call.args,
            query="q",
            rows=[{"line": "fetched live by mistake"}],
            total_matches=1,
            duration_ms=0,
            summary="computed live during replay",
        )


def test_replay_still_respects_the_call_budget(replay: Replay) -> None:
    """M9 must not be bypassable by having recorded a long run."""
    gateway = Gateway(source=Source.LOKI, max_calls=1, journal=replay)
    first, second = replay.calls[0], replay.calls[1]
    assert gateway.replay(first.tool, first.args) is not None
    with pytest.raises(ToolBudgetExceeded, match="M9"):
        gateway.replay(second.tool, second.args)


def test_a_replay_refuses_to_write(replay: Replay) -> None:
    call = replay.calls[0]
    with pytest.raises(RuntimeError, match="never writes"):
        replay.record(call.tool, call.args, call.result, False)


def test_a_recorder_never_serves_anything() -> None:
    assert Recorder().lookup("query_logs", {"x": 1}) is None


def test_recording_round_trips_through_disk(tmp_path: Path) -> None:
    template = load_bundle(FIXTURE_DIR / "bundle.json")
    recorder = Recorder()
    gateway = Gateway(source=Source.LOKI, journal=recorder)

    emit(gateway, selector="a")
    emit(gateway, selector="a")  # duplicate -> cache hit, recorded as cached=True
    emit(gateway, tool="error_fingerprints", selector="a")

    assert [c.seq for c in recorder.calls] == [1, 2, 3]
    assert [c.cached for c in recorder.calls] == [False, True, False]

    saved = save_bundle(recorder.bundle(template.meta, template.incident), tmp_path)
    replayed = Replay.from_dir(saved.parent)

    assert replayed.calls[1].cached is True
    for call in replayed.calls:
        served, _ = replayed.lookup(call.tool, call.args)
        assert served == call.result


def test_the_cli_verifies_a_committed_fixture() -> None:
    assert _main(["journal", str(FIXTURE_DIR)]) == 0


def test_the_cli_fails_loudly_without_a_fixture_argument() -> None:
    assert _main(["journal"]) == 2


def test_the_incident_window_is_r1_shaped() -> None:
    """R1: window [alert_start - 30m, now], baseline [now - 24h30m, now - 30m]."""
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    incident = incident_window("f1", "checkout-api", now=now)
    assert incident.window.start == now - timedelta(minutes=30)
    assert incident.window.end == now
    assert incident.baseline.end == incident.window.start
    assert incident.baseline.start == now - timedelta(hours=24, minutes=30)
    assert incident.service == "checkout-api"
