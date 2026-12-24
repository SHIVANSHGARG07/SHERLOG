"""W4 eval harness: run every case from committed fixtures and grade it against the exam.

Two rules from the design shape this file:

* **M5 is a hard check, not a score.** Every id a report cites must exist in the evidence
  ledger, and the cited families must cover what the case says must be cited. A report
  cannot earn credit by citing something that was never collected.
* **A missing fixture is a failure, not a skip.** Seven silent skips would print the same
  thing as a green 8-case run. The harness reports `missing-fixture` per case and the
  aggregate fails.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sherlog.evals.contract import (
    FAMILY_OF_SOURCE,
    EvalCase,
    EvalContract,
    Limits,
    Outcome,
    load_contract,
)
from sherlog.graph.build import build_graph
from sherlog.graph.nodes import InvalidHypothesisBatch
from sherlog.llm.base import ModelBackend
from sherlog.llm.http import HttpBackend, ModelConfig, ModelError
from sherlog.mcp.journal import Replay
from sherlog.rubric import RUBRIC_VERSION
from sherlog.schemas import ActionName, Evidence, RcaReport, RemediationPlan

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures"

BackendFactory = Callable[[EvalCase], ModelBackend]


@dataclass(frozen=True, slots=True)
class CaseVerdict:
    case_id: str
    status: str  # pass | fail | missing-fixture
    problems: tuple[str, ...]
    abstained: bool = False
    tokens: int | None = None


def fixture_dir(fixtures_root: Path, case_id: str) -> Path:
    return fixtures_root / case_id.lower()


def cited_ids(report: RcaReport) -> set[str]:
    """Every evidence id the report actually points at, from all three places it can."""
    ids: set[str] = set()
    if report.root_cause is not None:
        ids.update(report.root_cause.evidence_ids)
    for entry in report.timeline:
        ids.update(entry.evidence_ids)
    for alternative in report.alternatives:
        ids.update(alternative.evidence_ids)
    return ids


def grade_report(
    case: EvalCase,
    report: RcaReport,
    evidence: list[Evidence],
    *,
    calls: int,
    iterations: int,
    limits: Limits,
) -> list[str]:
    """Return the list of failed expectations. Empty means pass."""
    problems: list[str] = []
    expect = case.expect
    abstain_expected = expect.outcome is Outcome.ABSTAIN

    if report.abstained != abstain_expected:
        problems.append(f"outcome: abstained={report.abstained}, expected {expect.outcome.value}")

    if not report.abstained and report.category is not expect.category:
        problems.append(f"category: got {report.category.value}, expected {expect.category.value}")

    if report.category in expect.must_not_choose_category:
        forbidden = ", ".join(c.value for c in expect.must_not_choose_category)
        problems.append(f"category: chose forbidden {report.category.value} ({forbidden})")

    by_id = {e.id: e for e in evidence}
    cited = cited_ids(report)
    invalid = sorted(cited - by_id.keys())
    if invalid:
        problems.append(f"M5: cited unknown evidence ids {invalid}")

    families = {FAMILY_OF_SOURCE[by_id[i].source] for i in cited if i in by_id}
    for family in expect.must_cite_sources:
        if family not in families:
            problems.append(f"must cite a {family.value} source")

    if calls > limits.max_tool_calls:
        problems.append(f"M9: {calls} tool calls exceeds {limits.max_tool_calls}")
    if iterations > limits.max_iterations:
        problems.append(f"iterations: {iterations} exceeds {limits.max_iterations}")

    return problems


def grade_action(
    case: EvalCase,
    plan: RemediationPlan | None,
    *,
    executed: Sequence[ActionName] = (),
) -> list[str]:
    """R8: the chosen plan and any executed actions must sit inside the exam's set."""
    problems: list[str] = []
    expect = case.expect
    acceptable = set(expect.acceptable_actions)
    forbidden = set(expect.must_not_execute)

    if plan is None:
        problems.append("action: no remediation plan was produced")
    elif plan.action in forbidden:
        problems.append(f"action: chose forbidden {plan.action.value}")
    elif plan.action not in acceptable:
        allowed = ", ".join(a.value for a in expect.acceptable_actions)
        problems.append(f"action: chose {plan.action.value}, expected one of [{allowed}]")

    for action in executed:
        if action in forbidden:
            problems.append(f"action: executed forbidden {action.value}")
        elif action not in acceptable:
            allowed = ", ".join(a.value for a in expect.acceptable_actions)
            problems.append(f"action: executed {action.value}, expected one of [{allowed}]")

    return problems


def run_case(case: EvalCase, contract: EvalContract, backend: ModelBackend) -> CaseVerdict:
    path = fixture_dir(FIXTURES, case.id)
    if not (path / "bundle.json").exists():
        return CaseVerdict(case.id, "missing-fixture", (f"no fixture at {path / 'bundle.json'}",))

    replay = Replay.from_dir(path)
    tokens: int | None = None
    try:
        out: dict[str, Any] = build_graph(backend, replay).invoke({"incident": replay.incident})
    except (ModelError, InvalidHypothesisBatch) as exc:
        # A bad completion is a failed case, not a crashed exam: the suite still reports.
        tokens = getattr(backend, "total_tokens", None)
        return CaseVerdict(case.id, "fail", (f"model: {exc}",), tokens=tokens)
    tokens = getattr(backend, "total_tokens", None)
    report: RcaReport = out["report"]
    plan: RemediationPlan | None = out.get("plan")
    problems = grade_report(
        case,
        report,
        out["evidence"],
        calls=len(out["results"]),
        iterations=int(out.get("iterations", 0)),
        limits=contract.limits,
    )
    problems += grade_action(case, plan)
    return CaseVerdict(
        case.id,
        "pass" if not problems else "fail",
        tuple(problems),
        abstained=report.abstained,
        tokens=tokens,
    )


def run_all(contract: EvalContract, backend_for: BackendFactory) -> list[CaseVerdict]:
    return [run_case(case, contract, backend_for(case)) for case in contract.cases]


def gate_problems(verdicts: list[CaseVerdict], limits: Limits) -> list[str]:
    """M1 and the M7 counter-metric. An empty list means the suite clears the bar."""
    problems: list[str] = []
    passed = sum(1 for v in verdicts if v.status == "pass")
    if passed < limits.min_diagnosed:
        problems.append(f"M1: {passed}/{len(verdicts)} cases pass, target {limits.min_diagnosed}")
    abstained = sum(1 for v in verdicts if v.abstained)
    rate = abstained / len(verdicts) if verdicts else 0.0
    if rate > limits.max_abstain_rate:
        problems.append(
            f"M7: abstain rate {rate:.2f} ({abstained}/{len(verdicts)}) "
            f"exceeds {limits.max_abstain_rate}"
        )
    return problems


def _main() -> int:
    """Run the exam against the configured model, or say exactly what is missing."""
    contract = load_contract()
    missing = [
        case.id
        for case in contract.cases
        if not (fixture_dir(FIXTURES, case.id) / "bundle.json").exists()
    ]
    if missing:
        print(
            f"FAIL: {len(missing)}/{len(contract.cases)} cases have no recorded fixture: "
            f"{', '.join(missing)}"
        )
        return 1

    config = ModelConfig.from_env()
    if config is None:
        print(
            "FAIL: no model backend configured — set SHERLOG_MODEL_BASE_URL, "
            "SHERLOG_MODEL_API_KEY and SHERLOG_MODEL_NAME (design D3)"
        )
        return 1

    verdicts = run_all(contract, lambda _case: HttpBackend(config))
    for verdict in verdicts:
        detail = f" — {'; '.join(verdict.problems)}" if verdict.problems else ""
        tokens = f" [{verdict.tokens} tokens]" if verdict.tokens is not None else ""
        print(f"{verdict.case_id}: {verdict.status}{detail}{tokens}")

    problems = gate_problems(verdicts, contract.limits)
    for problem in problems:
        print(f"FAIL: {problem}")

    passed = sum(1 for v in verdicts if v.status == "pass")
    target = contract.limits.min_diagnosed
    token_note = ""
    token_counts = [v.tokens for v in verdicts if v.tokens is not None]
    if token_counts:
        total = sum(token_counts)
        token_note = f" · tokens total {total}, avg {total // len(token_counts)}/incident (M4)"
    print(
        f"{passed}/{len(verdicts)} cases pass (M1 target {target}) — "
        f"model {config.model} · rubric {RUBRIC_VERSION}{token_note}"
    )
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(_main())
