"""Deterministic remediation policy: report category → closed-catalog plan (R8).

The model does not compose a plan. Given the report and the facts the evidence
established, this module picks one action from the closed catalog and fills typed
arguments. Risk comes from the policy table in schemas, the verify spec is the SLI the
alert fired on, and mutating actions carry a rollback where the catalog requires one.

Missing facts fail loudly: a `rollout_undo` without the target revision would be a plan
that looks complete and is wrong, so it is refused rather than guessed.
"""

from __future__ import annotations

from dataclasses import dataclass

from sherlog.schemas import (
    ACTION_RISK,
    ActionName,
    Category,
    RcaReport,
    RemediationPlan,
    RollbackSpec,
    VerifySpec,
)

# The SLI the alert fired on (design §8.2): same query the graph reads as evidence.
ERROR_RATIO_QUERY = (
    'sum(rate(http_requests_total{service="checkout-api",status=~"5.."}[5m]))'
    " / "
    'sum(rate(http_requests_total{service="checkout-api"}[5m]))'
)
RECOVERY_THRESHOLD = 0.02
VERIFY_DURATION_S = 300

# Design §2.5 / the exam's acceptable actions:
#   bad_deploy -> rollout_undo, resource_leak -> restart_pods,
#   infra (OOM) -> patch_config, traffic -> no_action, everything else -> escalate.
_ACTION_BY_CATEGORY: dict[Category, ActionName] = {
    Category.BAD_DEPLOY: ActionName.ROLLOUT_UNDO,
    Category.RESOURCE_LEAK: ActionName.RESTART_PODS,
    Category.INFRA: ActionName.PATCH_CONFIG,
    Category.TRAFFIC: ActionName.NO_ACTION,
    Category.DEPENDENCY: ActionName.ESCALATE,
    Category.CONFIG: ActionName.ESCALATE,
    Category.DATA: ActionName.ESCALATE,
    Category.UNKNOWN: ActionName.ESCALATE,
}


@dataclass(frozen=True, slots=True)
class PlanFacts:
    """Evidence-established values the policy needs to fill typed arguments."""

    service: str
    current_revision: int | None = None  # live now; the rollback target for rollout_undo
    target_revision: int | None = None  # bad_deploy: the revision to roll back to
    memory_limit: str | None = None  # infra: the new memory limit
    previous_memory_limit: str | None = None  # infra: what the rollback restores


class MissingPlanFact(ValueError):
    """A plan needs a fact the evidence did not establish; refuse to guess."""


def _require(value: object, field: str, action: ActionName) -> None:
    if value is None:
        raise MissingPlanFact(
            f"{action.value} needs {field!r}; refusing to guess a plan argument"
        )


def escalation_plan(reason: str) -> RemediationPlan:
    """Safe fallback when a mutating plan cannot be built from the evidence."""
    return RemediationPlan(
        action=ActionName.ESCALATE,
        risk=ACTION_RISK[ActionName.ESCALATE],
        expected_effect=f"hand off to a human: {reason}"[:300],
        blast_radius="none",
    )


def _verify() -> VerifySpec:
    return VerifySpec(
        query=ERROR_RATIO_QUERY,
        threshold=RECOVERY_THRESHOLD,
        duration_s=VERIFY_DURATION_S,
    )


def draft_remediation(report: RcaReport, facts: PlanFacts) -> RemediationPlan:
    """Pick the catalog action for a report and build a fully typed plan."""
    action = ActionName.ESCALATE if report.abstained else _ACTION_BY_CATEGORY[report.category]

    if action is ActionName.ROLLOUT_UNDO:
        _require(facts.target_revision, "target_revision", action)
        _require(facts.current_revision, "current_revision", action)
        rollback = RollbackSpec(
            action=ActionName.ROLLOUT_UNDO,
            args={"service": facts.service, "to_revision": facts.current_revision},
        )
        return RemediationPlan(
            action=action,
            args={"service": facts.service, "to_revision": facts.target_revision},
            risk=ACTION_RISK[action],
            expected_effect="the bad rollout is undone and the error ratio returns to baseline",
            blast_radius=f"{facts.service} deployment only",
            verify=_verify(),
            rollback=rollback,
        )

    if action is ActionName.RESTART_PODS:
        return RemediationPlan(
            action=action,
            args={"service": facts.service},
            risk=ACTION_RISK[action],
            expected_effect="pods restart and pick up a fresh connection pool",
            blast_radius=f"{facts.service} pods only",
            verify=_verify(),
        )

    if action is ActionName.PATCH_CONFIG:
        _require(facts.memory_limit, "memory_limit", action)
        _require(facts.previous_memory_limit, "previous_memory_limit", action)
        return RemediationPlan(
            action=action,
            args={"service": facts.service, "key": "memory_limit", "value": facts.memory_limit},
            risk=ACTION_RISK[action],
            expected_effect="the memory limit fits the workload and pods stop being OOMKilled",
            blast_radius=f"{facts.service} deployment only",
            verify=_verify(),
            rollback=RollbackSpec(
                action=ActionName.PATCH_CONFIG,
                args={
                    "service": facts.service,
                    "key": "memory_limit",
                    "value": facts.previous_memory_limit,
                },
            ),
        )

    if action is ActionName.NO_ACTION:
        return RemediationPlan(
            action=action,
            risk=ACTION_RISK[action],
            expected_effect="no action: traffic is elevated while the error ratio stays flat",
            blast_radius="none",
        )

    return RemediationPlan(
        action=ActionName.ESCALATE,
        risk=ACTION_RISK[ActionName.ESCALATE],
        expected_effect="hand off to a human with the evidence and the next checks",
        blast_radius="none",
    )
