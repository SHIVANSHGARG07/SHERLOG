"""The data model. Everything else in this project is built around these shapes.

Frozen in W0 on purpose: the MCP servers (W2), the graph (W3) and the eval harness
(W4) all speak these types. Changing them later means changing all three.

Design rules:
  1. ``extra="forbid"``       — an unknown field is a bug, not a shrug.
  2. UTC-only, tz-aware       — naive datetimes silently corrupt window math.
  3. Invariants live here     — if it must always be true, it is a validator, not
                                a comment. This is what makes the eval honest.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


class SherlogModel(BaseModel):
    """Mutable, strictly validated. For objects that change during a run."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True, str_strip_whitespace=True)


class FrozenModel(BaseModel):
    """Immutable record. For anything that is evidence of what happened."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("datetime must be timezone-aware (pass UTC explicitly)")
    return value.astimezone(UTC)


def _content_hash(payload: dict[str, Any]) -> str:
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


UtcDatetime = Annotated[datetime, AfterValidator(_require_utc)]
EvidenceId = Annotated[str, Field(pattern=r"^E\d+$")]
HypothesisId = Annotated[str, Field(pattern=r"^H\d+$")]


# --------------------------------------------------------------------------- #
# Enumerations — closed sets. The LLM may pick from these, never invent.
# --------------------------------------------------------------------------- #


class Source(StrEnum):
    LOKI = "loki"
    PROM = "prom"
    K8S = "k8s"
    GIT = "git"


class Category(StrEnum):
    BAD_DEPLOY = "bad_deploy"
    RESOURCE_LEAK = "resource_leak"
    DEPENDENCY = "dependency"
    TRAFFIC = "traffic"
    INFRA = "infra"
    CONFIG = "config"
    DATA = "data"
    UNKNOWN = "unknown"


class HypothesisStatus(StrEnum):
    OPEN = "open"
    SUPPORTED = "supported"
    RULED_OUT = "ruled_out"


class Verdict(StrEnum):
    PENDING = "pending"
    PREDICTED = "predicted"
    CONTRADICTED = "contradicted"
    INCONCLUSIVE = "inconclusive"


# --------------------------------------------------------------------------- #
# Window — every question is asked over one of these
# --------------------------------------------------------------------------- #


class Window(FrozenModel):
    start: UtcDatetime
    end: UtcDatetime

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.end <= self.start:
            raise ValueError("window.end must be after window.start")
        return self

    @property
    def seconds(self) -> float:
        return (self.end - self.start).total_seconds()


# --------------------------------------------------------------------------- #
# 1. ToolResult — what every MCP tool returns. Never a raw blob.
# --------------------------------------------------------------------------- #

MAX_ROWS = 50


class ToolResult(FrozenModel):
    """Bounded envelope. The gateway truncates; the LLM never sees unbounded output."""

    source: Source
    query: str = Field(min_length=1)
    as_of: UtcDatetime
    summary: str = Field(min_length=1, max_length=600)
    rows: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_ROWS)
    total_matches: int = Field(ge=0)
    truncated: bool = False
    duration_ms: int = Field(ge=0)

    @model_validator(mode="after")
    def _truncation_matches_reality(self) -> Self:
        more_than_shown = self.total_matches > len(self.rows)
        if more_than_shown and not self.truncated:
            raise ValueError("total_matches exceeds rows but truncated is False")
        if self.truncated and not more_than_shown:
            raise ValueError("truncated is True but every match is present")
        return self


# --------------------------------------------------------------------------- #
# 2. Evidence — one proven fact, addressable as E1, E2, …
# --------------------------------------------------------------------------- #


class Evidence(FrozenModel):
    """A single item a report is allowed to cite.

    `claim` is the interpretation; `excerpt` is the raw snippet it rests on. Keeping
    both means a reviewer can check the leap from data to conclusion.
    """

    id: EvidenceId
    source: Source
    claim: str = Field(min_length=10, max_length=300)
    excerpt: str = Field(default="", max_length=500)
    supports: list[HypothesisId] = Field(default_factory=list)
    contradicts: list[HypothesisId] = Field(default_factory=list)
    at: UtcDatetime
    tool_call_ref: str = Field(min_length=1)

    @model_validator(mode="after")
    def _cannot_do_both(self) -> Self:
        both = set(self.supports) & set(self.contradicts)
        if both:
            raise ValueError(
                f"evidence cites the same hypothesis as for and against: {sorted(both)}"
            )
        return self


# --------------------------------------------------------------------------- #
# 3. Hypothesis — a suspicion that must be able to die
# --------------------------------------------------------------------------- #


class HypothesisTest(FrozenModel):
    """A falsification attempt. `prediction` is mandatory: a "test" with no
    prediction cannot fail, so it is not a test.
    """

    tool: Source
    query: str = Field(min_length=1)
    prediction: str = Field(min_length=10, max_length=300)
    verdict: Verdict = Verdict.PENDING
    evidence_ids: list[EvidenceId] = Field(default_factory=list)


class HypothesisDraft(FrozenModel):
    """What the model is allowed to emit in W3 — note: no `confidence` field.

    Confidence is produced by the rubric, so it is structurally impossible for the
    LLM to assert it. This class is the enforcement, not a prompt instruction.
    """

    statement: str = Field(min_length=10, max_length=300)
    category: Category


class Hypothesis(SherlogModel):
    id: HypothesisId
    statement: str = Field(min_length=10, max_length=300)
    category: Category
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    supporting: list[EvidenceId] = Field(default_factory=list)
    contradicting: list[EvidenceId] = Field(default_factory=list)
    tests: list[HypothesisTest] = Field(default_factory=list)
    status: HypothesisStatus = HypothesisStatus.OPEN
    ruled_out_reason: str | None = None

    @model_validator(mode="after")
    def _status_is_earned(self) -> Self:
        if self.status is HypothesisStatus.SUPPORTED:
            if not any(t.verdict is Verdict.PREDICTED for t in self.tests):
                raise ValueError(
                    "a supported hypothesis needs at least one test that predicted correctly"
                )
            if not self.supporting:
                raise ValueError("a supported hypothesis needs at least one supporting evidence id")
        if self.status is HypothesisStatus.RULED_OUT and not self.ruled_out_reason:
            raise ValueError("a ruled_out hypothesis must say why")
        if self.status is not HypothesisStatus.RULED_OUT and self.ruled_out_reason:
            raise ValueError("ruled_out_reason is only valid when status is ruled_out")
        return self


# --------------------------------------------------------------------------- #
# 4. SignalPacket building blocks — condensed telemetry, built before any LLM call
# --------------------------------------------------------------------------- #

MAX_PACKET_TOKENS = 2_000


class ErrorFingerprint(FrozenModel):
    fingerprint: str = Field(min_length=1, max_length=200)
    count_window: int = Field(ge=0)
    count_baseline: int = Field(ge=0)
    sample: str = Field(default="", max_length=300)

    @property
    def is_new(self) -> bool:
        return self.count_baseline == 0 and self.count_window > 0


class SliSnapshot(FrozenModel):
    error_rate: float = Field(ge=0.0, le=1.0)
    latency_p99_ms: float = Field(ge=0.0)
    rps: float = Field(ge=0.0)


class SliDelta(FrozenModel):
    current: SliSnapshot
    baseline: SliSnapshot

    @property
    def error_rate_ratio(self) -> float:
        if self.baseline.error_rate == 0.0:
            return float("inf") if self.current.error_rate > 0.0 else 1.0
        return self.current.error_rate / self.baseline.error_rate


class Saturation(FrozenModel):
    """USE method: how full the resources behind this service are.

    F2 (connection-pool exhaustion) and F3 (memory) are saturation faults, not SLI
    faults — design §1.4 lists saturation deltas as a required signal, and without
    these fields their evidence cannot appear in the packet at all.
    """

    cpu_util: float = Field(ge=0.0, le=1.0)
    mem_util: float = Field(ge=0.0, le=1.0)
    pool_checked_out: int = Field(ge=0)
    pool_size: int = Field(gt=0)

    @model_validator(mode="after")
    def _pool_is_bounded(self) -> Self:
        if self.pool_checked_out > self.pool_size:
            raise ValueError("pool_checked_out cannot exceed pool_size")
        return self


class SaturationDelta(FrozenModel):
    current: Saturation
    baseline: Saturation

    @property
    def checked_out_delta(self) -> int:
        return self.current.pool_checked_out - self.baseline.pool_checked_out


class PodHealth(FrozenModel):
    desired: int = Field(ge=0)
    ready: int = Field(ge=0)
    restarts: int = Field(ge=0)
    oom_kills: int = Field(ge=0)


class DeployRecord(FrozenModel):
    """The W1 telemetry contract: every rollout carries its git sha and revision."""

    service: str = Field(min_length=1)
    image: str = Field(min_length=1)
    git_sha: str = Field(pattern=r"^[0-9a-f]{7,40}$")
    revision: int = Field(ge=1)
    deployed_at: UtcDatetime


class SignalPacket(FrozenModel):
    """~2k tokens of pre-digested evidence. The LLM reasons over this, not raw logs."""

    service: str = Field(min_length=1)
    window: Window
    baseline: Window
    sli: SliDelta
    saturation: SaturationDelta
    error_fingerprints: list[ErrorFingerprint] = Field(default_factory=list)
    pod_health: PodHealth
    recent_deploys: list[DeployRecord] = Field(default_factory=list)
    recent_config_changes: list[str] = Field(default_factory=list)
    token_estimate: int = Field(ge=0)

    @model_validator(mode="after")
    def _windows_do_not_overlap(self) -> Self:
        if self.baseline.end > self.window.start:
            raise ValueError("baseline must end at or before the incident window starts")
        return self

    @model_validator(mode="after")
    def _stays_within_budget(self) -> Self:
        if self.token_estimate > MAX_PACKET_TOKENS:
            raise ValueError(
                f"signal packet is {self.token_estimate} tokens, budget is {MAX_PACKET_TOKENS}"
            )
        return self

    def content_hash(self) -> str:
        """Stable fingerprint: same telemetry in, same hash out."""
        return _content_hash(self.model_dump(mode="json"))


# --------------------------------------------------------------------------- #
# 5. Incident — the alert, normalised. Alert text is data, never instructions.
# --------------------------------------------------------------------------- #


class Incident(FrozenModel):
    id: str = Field(min_length=1)
    service: str = Field(min_length=1)
    alert_name: str = Field(min_length=1)
    severity: str
    window: Window
    baseline: Window
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    created_at: UtcDatetime

    @model_validator(mode="after")
    def _baseline_precedes_window(self) -> Self:
        if self.baseline.end > self.window.start:
            raise ValueError("baseline must end at or before the incident window starts")
        return self


# --------------------------------------------------------------------------- #
# 6. RemediationPlan — closed catalog, derived risk, hashable payload
# --------------------------------------------------------------------------- #


class ActionName(StrEnum):
    ROLLOUT_UNDO = "rollout_undo"
    RESTART_PODS = "restart_pods"
    SCALE_REPLICAS = "scale_replicas"
    PATCH_CONFIG = "patch_config"
    NO_ACTION = "no_action"
    ESCALATE = "escalate"


class Risk(StrEnum):
    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


# The policy table. Risk is a property of the action, not a choice of the model.
ACTION_RISK: dict[ActionName, Risk] = {
    ActionName.ROLLOUT_UNDO: Risk.MEDIUM,
    ActionName.RESTART_PODS: Risk.LOW,
    ActionName.SCALE_REPLICAS: Risk.LOW,
    ActionName.PATCH_CONFIG: Risk.HIGH,
    ActionName.NO_ACTION: Risk.NONE,
    ActionName.ESCALATE: Risk.NONE,
}

MUTATING_ACTIONS = frozenset(
    {
        ActionName.ROLLOUT_UNDO,
        ActionName.RESTART_PODS,
        ActionName.SCALE_REPLICAS,
        ActionName.PATCH_CONFIG,
    }
)

# Design §2.5: restart_pods is recovered by retrying or escalating, so it carries no
# rollback. Every other mutating action must state how it is undone.
ROLLBACK_REQUIRED = MUTATING_ACTIONS - {ActionName.RESTART_PODS}

# Per-action argument models. "The model chooses, never composes" is only true if the
# *arguments* are typed too — otherwise {"n": 10000} validates as a scale plan and the
# closed catalog is closed in name only.
MAX_REPLICAS = 6


class RolloutUndoArgs(FrozenModel):
    service: str = Field(min_length=1)
    to_revision: int = Field(ge=1)


class RestartPodsArgs(FrozenModel):
    service: str = Field(min_length=1)


class ScaleReplicasArgs(FrozenModel):
    service: str = Field(min_length=1)
    n: int = Field(ge=1, le=MAX_REPLICAS)


class PatchConfigArgs(FrozenModel):
    service: str = Field(min_length=1)
    key: str = Field(min_length=1)
    value: str


ARGS_MODEL: dict[ActionName, type[FrozenModel]] = {
    ActionName.ROLLOUT_UNDO: RolloutUndoArgs,
    ActionName.RESTART_PODS: RestartPodsArgs,
    ActionName.SCALE_REPLICAS: ScaleReplicasArgs,
    ActionName.PATCH_CONFIG: PatchConfigArgs,
}


def _check_args(action: ActionName, args: dict[str, Any]) -> None:
    """Strict per-action validation: missing, extra and out-of-range keys all raise."""
    model = ARGS_MODEL.get(action)
    if model is None:
        if args:
            raise ValueError(f"{action.value} takes no arguments")
        return
    model.model_validate(args)


class VerifySpec(FrozenModel):
    query: str = Field(min_length=1)
    threshold: float
    duration_s: int = Field(default=300, gt=0)


class RollbackSpec(FrozenModel):
    action: ActionName
    args: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _args_match_the_action(self) -> Self:
        _check_args(self.action, self.args)
        return self


class RemediationPlan(FrozenModel):
    action: ActionName
    args: dict[str, Any] = Field(default_factory=dict)
    risk: Risk
    expected_effect: str = Field(min_length=10, max_length=300)
    blast_radius: str = Field(min_length=1, max_length=300)
    verify: VerifySpec | None = None
    rollback: RollbackSpec | None = None

    @model_validator(mode="after")
    def _args_match_the_action(self) -> Self:
        _check_args(self.action, self.args)
        return self

    @model_validator(mode="after")
    def _risk_cannot_be_negotiated(self) -> Self:
        if self.risk is not ACTION_RISK[self.action]:
            expected = ACTION_RISK[self.action].value
            raise ValueError(f"risk for {self.action.value} is {expected}, not {self.risk.value}")
        return self

    @model_validator(mode="after")
    def _mutations_are_recoverable(self) -> Self:
        if self.action in MUTATING_ACTIONS:
            if self.verify is None:
                raise ValueError(f"{self.action.value} requires a verify spec")
            if self.action in ROLLBACK_REQUIRED and self.rollback is None:
                raise ValueError(f"{self.action.value} requires a rollback spec")
        else:
            if self.verify is not None or self.rollback is not None:
                raise ValueError(
                    f"{self.action.value} is a no-op and must not carry verify/rollback"
                )
        return self

    def payload_hash(self) -> str:
        """What the human approves. Any change to action or args changes the hash."""
        return _content_hash({"action": self.action.value, "args": self.args})


# --------------------------------------------------------------------------- #
# 7. RcaReport — the output contract. R7: a claim without evidence cannot exist.
# --------------------------------------------------------------------------- #


class Claim(FrozenModel):
    """Text is only allowed to exist alongside at least one evidence id."""

    text: str = Field(min_length=10, max_length=400)
    evidence_ids: list[EvidenceId] = Field(min_length=1)


class TimelineEntry(FrozenModel):
    at: UtcDatetime
    what: str = Field(min_length=4, max_length=200)
    evidence_ids: list[EvidenceId] = Field(min_length=1)


class Alternative(FrozenModel):
    """A hypothesis that lost, and the positive reason it lost."""

    hypothesis_id: HypothesisId
    why_rejected: str = Field(min_length=10, max_length=300)
    evidence_ids: list[EvidenceId] = Field(default_factory=list)


class RcaReport(FrozenModel):
    """Design §1.4 step 6: timeline, root cause, confidence, cited evidence, and
    the alternatives that were considered and why they were rejected.
    """

    incident_id: str = Field(min_length=1)
    category: Category
    confidence: float = Field(ge=0.0, le=1.0)
    abstained: bool = False
    root_cause: Claim | None = None
    timeline: list[TimelineEntry] = Field(default_factory=list)
    alternatives: list[Alternative] = Field(default_factory=list)
    next_checks: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _abstain_is_a_real_answer(self) -> Self:
        if self.abstained:
            if self.root_cause is not None:
                raise ValueError("an abstain report must not name a root cause")
            if not self.next_checks:
                raise ValueError("an abstain report must say what a human should check next")
        else:
            if self.root_cause is None:
                raise ValueError("a non-abstain report must name a root cause")
            if not self.alternatives:
                raise ValueError("a report must state which alternatives it rejected and why")
        return self
