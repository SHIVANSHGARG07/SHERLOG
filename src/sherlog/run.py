"""`python -m sherlog.run <fixture>` — investigate, show the frozen payload, then approve.

The default run is read-only: it prints the cited RCA and the remediation request
(payload hash, action, args, risk, blast radius, verify query) and stops. Nothing is
executed without `--approve <hash>`: the typed hash must equal the plan's payload
hash, and the gate re-checks it before any kubectl or Prometheus call.

The model backend comes from SHERLOG_MODEL_BASE_URL / SHERLOG_MODEL_API_KEY /
SHERLOG_MODEL_NAME (design D3); with no backend configured it fails loudly.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from sherlog.llm.base import ModelBackend
from sherlog.llm.http import HttpBackend, ModelConfig
from sherlog.pipeline import FIXTURES, IncidentRun, investigate
from sherlog.remediation.approval import ApprovalMismatch
from sherlog.remediation.executor import KubectlMutationClient, MutationFailed
from sherlog.remediation.gate import MutationClient
from sherlog.remediation.sli import PrometheusSliReader
from sherlog.remediation.verify import SliReader
from sherlog.remediation.workflow import approve_and_execute

APPROVE_HINT = "not executing: approval required (re-run with --approve <hash>)"


def render(run: IncidentRun) -> str:
    """Everything a human needs to approve or refuse — and nothing that executes."""
    report = run.report
    request = run.approval_request
    lines = [
        f"incident {report.incident_id}: {report.category.value} "
        f"(confidence {report.confidence:.2f}, abstained={report.abstained})",
    ]
    if report.root_cause is not None:
        cited = ", ".join(report.root_cause.evidence_ids)
        lines.append(f"root cause: {report.root_cause.text} [{cited}]")
    for check in report.next_checks:
        lines.append(f"next check: {check}")
    lines.append("")
    lines.append("proposed plan (closed catalog):")
    lines.append(f"  action: {request.action.value} args={request.args}")
    lines.append(f"  risk: {request.risk.value}")
    lines.append(f"  expected effect: {request.expected_effect}")
    lines.append(f"  blast radius: {request.blast_radius}")
    lines.append(f"  verify query: {request.verify_query or 'none'}")
    if request.rollback_action is not None:
        lines.append(f"  rollback: {request.rollback_action.value} args={request.rollback_args}")
    else:
        lines.append("  rollback: none")
    lines.append(f"  payload hash: {request.plan_hash}")
    return "\n".join(lines)


def run(
    case_id: str,
    backend: ModelBackend,
    *,
    fixtures_root: Path = FIXTURES,
    approve_hash: str | None = None,
    approver: str = "operator",
    client: MutationClient | None = None,
    read_sli: SliReader | None = None,
    interval_s: float = 15.0,
    sleep: Callable[[float], None] = time.sleep,
    out: Callable[[str], None] = print,
) -> int:
    incident = investigate(case_id, backend, fixtures_root=fixtures_root)
    out(render(incident))

    if approve_hash is None:
        out(APPROVE_HINT)
        return 0

    if approve_hash != incident.plan.payload_hash():
        out("FAIL: hash does not match the frozen payload; nothing executed")
        return 1

    mutation_client = client if client is not None else KubectlMutationClient()
    sli_reader = read_sli if read_sli is not None else PrometheusSliReader()
    try:
        result = approve_and_execute(
            incident.plan,
            approver=approver,
            approved_hash=approve_hash,
            at=datetime.now(UTC),
            client=mutation_client,
            read_sli=sli_reader,
            interval_s=interval_s,
            sleep=sleep,
        )
    except (ApprovalMismatch, MutationFailed) as exc:
        out(f"FAIL: {exc}")
        return 1

    out(f"outcome: {result.outcome.value} — {result.detail}")
    if result.samples:
        out(f"samples: {list(result.samples)}")
    return 0


def main(
    argv: list[str],
    *,
    backend: ModelBackend | None = None,
    client: MutationClient | None = None,
    read_sli: SliReader | None = None,
    sleep: Callable[[float], None] = time.sleep,
    out: Callable[[str], None] = print,
) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m sherlog.run",
        description="Investigate a recorded incident and show the approval payload.",
    )
    parser.add_argument("case_id", help="recorded fixture id, e.g. f1")
    parser.add_argument(
        "--approve",
        metavar="HASH",
        default=None,
        help="approve and execute exactly this top-level payload hash",
    )
    parser.add_argument(
        "--approver", default="operator", help="identity recorded with the approval"
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=15.0,
        dest="interval_s",
        help="verify sampling interval in seconds (default 15)",
    )
    args = parser.parse_args(argv)

    if backend is None:
        config = ModelConfig.from_env()
        if config is None:
            out(
                "FAIL: no model backend configured — set SHERLOG_MODEL_BASE_URL, "
                "SHERLOG_MODEL_API_KEY and SHERLOG_MODEL_NAME (design D3)"
            )
            return 1
        backend = HttpBackend(config)

    try:
        return run(
            args.case_id,
            backend,
            approve_hash=args.approve,
            approver=args.approver,
            client=client,
            read_sli=read_sli,
            interval_s=args.interval_s,
            sleep=sleep,
            out=out,
        )
    except FileNotFoundError as exc:
        out(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
