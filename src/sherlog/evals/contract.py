"""The eval contract: what "correct" means, loaded and enforced.

The YAML (evals/cases.yaml) is the human-editable source of truth. This module makes
a broken exam impossible to load: ids must be unique, the target must be reachable,
an action cannot be both required and forbidden, and an abstain case cannot smuggle
in a mutation.

The point is not tidiness. The point is that the accuracy number in the README has
to be earned by an exam that cannot be gamed.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Self

import yaml
from pydantic import Field, model_validator

from sherlog.schemas import MUTATING_ACTIONS, ActionName, Category, FrozenModel, Source

CONTRACT_PATH = Path(__file__).resolve().parents[3] / "evals" / "cases.yaml"

MIN_DISTRACTOR_CASES = 3


class Outcome(StrEnum):
    DIAGNOSIS = "diagnosis"
    ABSTAIN = "abstain"


class ToolFamily(StrEnum):
    """Which *kind* of evidence is required — not which backend produced it.

    The exam says "this answer must cite git". Whether that evidence travelled through
    a git CLI or a hosted API is an implementation detail, so the contract stays stable
    if a backend is ever swapped.
    """

    LOGS = "logs"
    METRICS = "metrics"
    K8S = "k8s"
    GIT = "git"


FAMILY_OF_SOURCE: dict[Source, ToolFamily] = {
    Source.LOKI: ToolFamily.LOGS,
    Source.PROM: ToolFamily.METRICS,
    Source.K8S: ToolFamily.K8S,
    Source.GIT: ToolFamily.GIT,
}


class Expectation(FrozenModel):
    outcome: Outcome
    category: Category
    acceptable_actions: list[ActionName] = Field(min_length=1)
    must_cite_sources: list[ToolFamily] = Field(default_factory=list)
    must_not_choose_category: list[Category] = Field(default_factory=list)
    must_not_execute: list[ActionName] = Field(default_factory=list)

    @model_validator(mode="after")
    def _expectations_are_coherent(self) -> Self:
        overlap = set(self.acceptable_actions) & set(self.must_not_execute)
        if overlap:
            names = sorted(a.value for a in overlap)
            raise ValueError(f"action both required and forbidden: {names}")
        if self.category in self.must_not_choose_category:
            raise ValueError("expected category is also listed as forbidden")
        if self.outcome is Outcome.ABSTAIN:
            if self.category is not Category.UNKNOWN:
                raise ValueError("an abstain case must expect category 'unknown'")
            if MUTATING_ACTIONS & set(self.acceptable_actions):
                raise ValueError("an abstain case must not accept a mutating action")
        elif self.category is Category.UNKNOWN:
            raise ValueError("a diagnosis case cannot expect category 'unknown'")
        return self


class Limits(FrozenModel):
    """M1/M7/M9 targets live next to the exam so they are reviewable, not buried."""

    max_tool_calls: int = Field(ge=1)
    max_iterations: int = Field(ge=1)
    wall_clock_s: int = Field(ge=1)
    min_diagnosed: int = Field(ge=1)
    max_abstain_rate: float = Field(gt=0.0, le=1.0)


class EvalCase(FrozenModel):
    id: str = Field(pattern=r"^[A-Z]\d$")
    title: str = Field(min_length=5)
    fault: str = Field(min_length=1)
    rationale: str = Field(min_length=40)
    trap: str = Field(min_length=5)
    expect: Expectation
    holdout: bool = False


class EvalContract(FrozenModel):
    version: int
    limits: Limits
    cases: list[EvalCase] = Field(min_length=1)

    @model_validator(mode="after")
    def _exam_cannot_be_gamed(self) -> Self:
        ids = [c.id for c in self.cases]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate case ids")
        if self.limits.min_diagnosed > len(self.cases):
            raise ValueError("target exceeds the number of cases")
        if self.limits.max_abstain_rate * len(self.cases) < 1:
            raise ValueError("abstain budget is tighter than a single case")
        if not any(c.expect.outcome is Outcome.ABSTAIN for c in self.cases):
            raise ValueError("the exam must contain an abstain case")
        distractors = [c for c in self.cases if c.expect.must_not_choose_category]
        if len(distractors) < MIN_DISTRACTOR_CASES:
            raise ValueError("fewer than 3 distractor cases — accuracy is gameable")
        holdouts = [c for c in self.cases if c.holdout]
        if not 1 <= len(holdouts) < len(self.cases):
            raise ValueError("need holdouts, and cases left over to tune on")
        return self

    @property
    def tuning_cases(self) -> list[EvalCase]:
        return [c for c in self.cases if not c.holdout]

    @property
    def holdout_cases(self) -> list[EvalCase]:
        return [c for c in self.cases if c.holdout]


def load_contract(path: Path | None = None) -> EvalContract:
    source = path or CONTRACT_PATH
    raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    return EvalContract.model_validate(raw)
