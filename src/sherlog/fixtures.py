"""Record/replay of an incident run — the format that makes offline eval possible.

R12: `make record` writes every tool response; `make eval` replays them with no network.
M6: CI runs entirely from committed fixtures.

On-disk layout — one directory per incident, so future artefacts (rendered report,
approval record) can live beside the recording without changing this contract:

    fixtures/<incident_id>/
        bundle.json      # { meta, incident, calls[] }

Three rules replay depends on:

1. **Sequential order is the recorded order.** `seq` is contiguous from 1 and replay never
   re-plans; it re-executes against what was actually returned.
2. **A repeated (tool, args) pair is only legal as a cache hit** (`cached=True`). The
   fixture therefore proves the gateway's dedupe behaved, instead of hiding a bug.
3. **A fixture is pinned to the code and contract that produced it** (`code_sha`,
   `contract_version`). A fixture from an older contract must be re-recorded, never
   silently reinterpreted — otherwise a green eval can mean two different systems.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Self

from pydantic import Field, model_validator

from sherlog.schemas import FrozenModel, Incident, ToolResult, UtcDatetime, _content_hash

BUNDLE_FILENAME = "bundle.json"


class RecordedCall(FrozenModel):
    """One tool invocation and the envelope it returned."""

    seq: int = Field(ge=1)
    tool: str = Field(min_length=1)
    args: dict[str, Any] = Field(default_factory=dict)
    result: ToolResult
    cached: bool = False

    def cache_key(self) -> str:
        """Identity of the call — the same key the gateway's dedupe cache uses."""
        return json.dumps({"tool": self.tool, "args": self.args}, sort_keys=True)


class FixtureMeta(FrozenModel):
    incident_id: str = Field(min_length=1)
    case_id: str = Field(pattern=r"^[A-Z]\d$")
    recorded_at: UtcDatetime
    code_sha: str = Field(pattern=r"^[0-9a-f]{7,40}$")
    model_backend: str = Field(min_length=1)
    contract_version: int = Field(ge=1)
    notes: str = ""


class FixtureBundle(FrozenModel):
    meta: FixtureMeta
    incident: Incident
    calls: list[RecordedCall] = Field(min_length=1)

    @model_validator(mode="after")
    def _ids_agree(self) -> Self:
        if self.incident.id != self.meta.incident_id:
            raise ValueError("incident.id must match meta.incident_id")
        return self

    @model_validator(mode="after")
    def _sequence_is_contiguous(self) -> Self:
        expected = list(range(1, len(self.calls) + 1))
        actual = [c.seq for c in self.calls]
        if actual != expected:
            raise ValueError(f"call seq must be contiguous from 1, got {actual}")
        return self

    @model_validator(mode="after")
    def _duplicates_must_be_cache_hits(self) -> Self:
        seen: set[str] = set()
        for call in self.calls:
            key = call.cache_key()
            if key in seen and not call.cached:
                raise ValueError(
                    f"call {call.seq} repeats {call.tool} with identical args but cached=False"
                )
            seen.add(key)
        return self

    def tools_called(self) -> list[str]:
        return [c.tool for c in self.calls]

    def content_hash(self) -> str:
        return _content_hash(self.model_dump(mode="json"))


def load_bundle(path: Path) -> FixtureBundle:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return FixtureBundle.model_validate(raw)


def save_bundle(bundle: FixtureBundle, fixtures_root: Path) -> Path:
    """Write `fixtures/<incident_id>/bundle.json`, creating the directory if needed."""
    target = fixtures_root / bundle.meta.incident_id / BUNDLE_FILENAME
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(bundle.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return target
