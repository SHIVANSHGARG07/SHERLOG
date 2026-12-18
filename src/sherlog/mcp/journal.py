"""Record and replay — D9's cost lever, and why the eval can be a regression gate.

Replay is not a mock. It serves the *exact* ToolResult that came back when the incident
happened, through the same Gateway that produced it, so a green eval cannot mean "the stub
agreed with the code". The fixture format already pins this (fixtures.py rule 3).

Two behaviours are deliberately asymmetric:

* Recorder misses everything — it is attached to live backends; its job is to write down
  what really happened.
* Replay **raises** on a miss. Falling through to a live backend would let an "offline"
  eval quietly reach the network, which is the one thing M6 forbids.

The Gateway decides where an envelope comes from; the servers never learn which mode they
are in. One seam instead of four.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sherlog.fixtures import FixtureBundle, FixtureMeta, RecordedCall, load_bundle
from sherlog.mcp.common import cache_key
from sherlog.schemas import Incident, ToolResult


class MissingRecording(RuntimeError):
    """A replay was asked for something the fixture does not contain."""


class Replay:
    """Serves a committed fixture. Reads only, and never falls through to a backend."""

    def __init__(self, bundle: FixtureBundle) -> None:
        self._bundle = bundle
        self._by_key = {call.cache_key(): call for call in bundle.calls}

    @classmethod
    def from_dir(cls, fixture_dir: Path) -> Replay:
        return cls(load_bundle(fixture_dir / "bundle.json"))

    @property
    def incident(self) -> Incident:
        return self._bundle.incident

    @property
    def calls(self) -> Sequence[RecordedCall]:
        return self._bundle.calls

    def lookup(self, tool: str, args: dict[str, Any]) -> tuple[ToolResult, bool]:
        recorded = self._by_key.get(cache_key(tool, args))
        if recorded is None:
            raise MissingRecording(
                f"{tool} with args {json.dumps(args, sort_keys=True)} is not in this "
                "fixture — replay refuses to fall back to a live backend (M6)"
            )
        return recorded.result, recorded.cached

    def record(self, _tool: str, _args: dict[str, Any], _result: ToolResult, _cached: bool) -> None:
        # Positional-only in the protocol, so the names are free to say what they are here:
        # a replay is handed a write and refuses it.
        raise RuntimeError("a replay never writes; record against live backends instead")


class Recorder:
    """Writes down what the live backends returned, in call order."""

    def __init__(self) -> None:
        self._calls: list[RecordedCall] = []

    def lookup(self, _tool: str, _args: dict[str, Any]) -> tuple[ToolResult, bool] | None:
        """Always a miss: this journal is attached to live backends, so nothing is served."""
        return None

    def record(self, tool: str, args: dict[str, Any], result: ToolResult, cached: bool) -> None:
        self._calls.append(
            RecordedCall(
                seq=len(self._calls) + 1, tool=tool, args=args, result=result, cached=cached
            )
        )

    @property
    def calls(self) -> Sequence[RecordedCall]:
        return tuple(self._calls)

    def bundle(self, meta: FixtureMeta, incident: Incident) -> FixtureBundle:
        """The recording, in the format fixtures.py froze in W0."""
        return FixtureBundle(meta=meta, incident=incident, calls=list(self._calls))


def _main(argv: list[str]) -> int:
    """python -m sherlog.mcp.journal fixtures/<id> — prove a recording replays intact.

    Replays every recorded call and compares it with what was stored. Offline by
    construction: a fixture missing something the graph will need fails here rather than in
    the middle of an eval run.
    """
    if len(argv) < 2:
        print(__doc__)
        return 2
    replay = Replay.from_dir(Path(argv[1]))
    failures = 0
    for call in replay.calls:
        result, cached = replay.lookup(call.tool, call.args)
        same = result == call.result
        failures += 0 if same else 1
        print(
            f"seq={call.seq:<3} tool={call.tool:<22} cached={cached!s:<5} "
            f"{'ok' if same else 'MISMATCH'}"
        )
    print(f"{len(replay.calls)} calls, {failures} mismatches")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
