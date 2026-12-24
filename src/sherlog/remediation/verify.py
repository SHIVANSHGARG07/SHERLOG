"""Post-execution verification and recovery (R11).

After an approved action runs, the same SLI the alert fired on is re-read across the
verify window (`VerifySpec.duration_s`, default 300s). Recovery means the final sample
is at or below the threshold. Non-recovery never ends in silence: the plan's typed
rollback runs if the catalog defines one, otherwise the incident is escalated to a
human.

The rollback comes from the frozen plan (`RollbackSpec`, validated like the primary
action) and is applied only after verification has already failed — it is a recovery
path, not a second unapproved mutation invented at runtime.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from sherlog.remediation.approval import Approval
from sherlog.remediation.gate import MutationClient, execute_remediation
from sherlog.schemas import (
    MUTATING_ACTIONS,
    ActionName,
    RemediationPlan,
    VerifySpec,
)


class Outcome(StrEnum):
    RECOVERED = "recovered"
    ROLLED_BACK = "rolled_back"
    ESCALATED = "escalated"
    NO_ACTION = "no_action"


@dataclass(frozen=True, slots=True)
class VerificationResult:
    outcome: Outcome
    detail: str
    samples: tuple[float, ...] = ()


SliReader = Callable[[str], float]


def sample_verify(
    verify: VerifySpec,
    read_sli: SliReader,
    *,
    interval_s: float = 15.0,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[float, ...]:
    """Re-run the verify query over the whole window: t=0, interval, …, duration."""
    if interval_s <= 0:
        raise ValueError("interval_s must be positive")
    samples = [read_sli(verify.query)]
    elapsed = 0.0
    while elapsed < verify.duration_s:
        step = min(interval_s, verify.duration_s - elapsed)
        sleep(step)
        elapsed += step
        samples.append(read_sli(verify.query))
    return tuple(samples)


def execute_and_verify(
    plan: RemediationPlan,
    approval: Approval,
    client: MutationClient,
    read_sli: SliReader,
    *,
    interval_s: float = 15.0,
    sleep: Callable[[float], None] = time.sleep,
) -> VerificationResult:
    """Execute an approved plan, verify recovery, and roll back or escalate on failure."""
    execute_remediation(plan, approval, client)

    if plan.action not in MUTATING_ACTIONS:
        if plan.action is ActionName.NO_ACTION:
            return VerificationResult(
                Outcome.NO_ACTION, "no mutation executed; nothing to verify"
            )
        return VerificationResult(Outcome.ESCALATED, "handed off to a human; nothing to verify")

    verify = plan.verify
    if verify is None:
        raise ValueError(f"{plan.action.value} has no verify spec; refusing to run blind")

    samples = sample_verify(verify, read_sli, interval_s=interval_s, sleep=sleep)
    final = samples[-1]
    if final <= verify.threshold:
        return VerificationResult(
            Outcome.RECOVERED,
            f"SLI {final:.4f} is at or below threshold {verify.threshold} for "
            f"{verify.duration_s}s",
            samples,
        )

    if plan.rollback is not None:
        rollback = plan.rollback
        client.apply(rollback.action, rollback.args)
        return VerificationResult(
            Outcome.ROLLED_BACK,
            f"SLI {final:.4f} stayed above threshold {verify.threshold}; rolled back via "
            f"{rollback.action.value}",
            samples,
        )

    return VerificationResult(
        Outcome.ESCALATED,
        f"SLI {final:.4f} stayed above threshold {verify.threshold} and no rollback is "
        "defined; escalate to a human",
        samples,
    )
