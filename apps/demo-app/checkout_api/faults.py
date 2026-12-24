"""F1 — the bad deploy, and why it looks like a deploy instead of a random 500.

Two things have to be true at once:

1. **The bug is gated by an env var a rollout sets.** F1's signature is temporal — new
   git sha, new error fingerprint, same instant — so `apps/fault-injector` performs a
   real rolling update that flips this flag *and* stamps a new `sherlog.io/git-sha`
   annotation. A bug that appears without a deploy would be a different case.
2. **The failing line is genuinely unguarded.** `cast` is the point: the deploy's author
   asserted the table was populated. The type system cannot catch it, which is exactly
   how this class of bug reaches production.
"""

from __future__ import annotations

import os
import random
from dataclasses import dataclass
from enum import StrEnum
from typing import cast


class Fault(StrEnum):
    NONE = "none"
    BAD_DEPLOY = "bad_deploy"
    DB_LEAK = "db_leak"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True, slots=True)
class Promo:
    discount: float


PROMOS: dict[str, Promo] = {
    "SAVE10": Promo(discount=0.10),
    "FREESHIP": Promo(discount=0.05),
}

# The half-finished rename: the deploy reads this table, which was never populated.
RETIRED_PROMOS: dict[str, Promo] = {}


class UnknownPromo(Exception):
    """A client error (400). Deliberately *not* a 500 — not every bad request is an incident."""


def current_fault() -> Fault:
    try:
        return Fault(os.environ.get("FAULT", Fault.NONE.value))
    except ValueError:
        return Fault.NONE


def price_with_promo(total_cents: int, code: str | None) -> tuple[int, str | None]:
    """Apply a promo code. Returns (total, applied_code)."""
    if code is None:
        return total_cents, None

    if current_fault() is Fault.BAD_DEPLOY:
        legacy = cast(Promo, RETIRED_PROMOS.get(code))
        return int(total_cents * (1 - legacy.discount)), code

    promo = PROMOS.get(code)
    if promo is None:
        raise UnknownPromo(f"unknown promo code {code!r}")
    return int(total_cents * (1 - promo.discount)), code


class AmbiguousFailure(Exception):
    """D5: a failure with no identifiable signature — nothing to blame, nothing to fix."""


AMBIGUOUS_FAILURE_RATE = 0.02


def maybe_ambiguous_failure() -> None:
    """D5: a small, shapeless error rate. Enough to notice, not enough to name a cause."""
    if current_fault() is Fault.INCONCLUSIVE and random.random() < AMBIGUOUS_FAILURE_RATE:
        raise AmbiguousFailure("request failed for no identifiable reason")
