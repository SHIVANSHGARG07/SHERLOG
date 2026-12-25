"""Streamlit approval screen (design D4, W6).

Shows the cited RCA, the closed-catalog plan and the frozen payload hash. Nothing
executes until the human types the exact payload hash; the gate then re-checks that
hash before any kubectl or Prometheus call.

Run: `make ui` (or `uv run streamlit run ui/approval_app.py`) with SHERLOG_MODEL_* set.
"""

from __future__ import annotations

from datetime import UTC, datetime

import streamlit as st

from sherlog.llm.http import HttpBackend, ModelConfig
from sherlog.pipeline import FIXTURES, IncidentRun, investigate
from sherlog.remediation.approval import ApprovalMismatch
from sherlog.remediation.executor import KubectlMutationClient, MutationFailed
from sherlog.remediation.sli import PrometheusSliReader
from sherlog.remediation.workflow import approve_and_execute


def fixture_ids() -> list[str]:
    return sorted(p.name for p in FIXTURES.iterdir() if (p / "bundle.json").exists())


def _default_index(ids: list[str]) -> int:
    return ids.index("f1") if "f1" in ids else 0


def _render_report(run: IncidentRun) -> None:
    report = run.report
    st.subheader("Root-cause report")
    st.write(
        f"**{report.category.value}** · confidence {report.confidence:.2f} · "
        f"abstained={report.abstained}"
    )
    if report.root_cause is not None:
        st.write(f"**Root cause:** {report.root_cause.text}")
        st.write("Cited evidence: " + ", ".join(report.root_cause.evidence_ids))
    for alternative in report.alternatives:
        cited = ", ".join(alternative.evidence_ids)
        st.write(f"- rejected {alternative.hypothesis_id}: {alternative.why_rejected} [{cited}]")
    for check in report.next_checks:
        st.write(f"- next check: {check}")


def _render_plan(run: IncidentRun) -> None:
    request = run.approval_request
    st.subheader("Proposed plan (closed catalog)")
    st.write(f"**Action:** {request.action.value} `args={request.args}`")
    st.write(f"**Risk:** {request.risk.value} · **Blast radius:** {request.blast_radius}")
    st.write(f"**Expected effect:** {request.expected_effect}")
    st.write(f"**Verify query:** {request.verify_query or 'none'}")
    if request.rollback_action is not None:
        st.write(f"**Rollback:** {request.rollback_action.value} `args={request.rollback_args}`")
    else:
        st.write("**Rollback:** none")
    st.code(request.plan_hash, language="text")
    st.caption("payload hash — type it below to approve exactly this payload")


def _render_approval(run: IncidentRun) -> None:
    approver = st.text_input("Approver", value="operator", key="approver")
    typed = st.text_input("Approved payload hash", key="approved_hash")
    if not st.button("Approve & execute", key="approve"):
        return
    if typed.strip() != run.approval_request.plan_hash:
        st.error("hash does not match the frozen payload; nothing executed")
        return
    try:
        result = approve_and_execute(
            run.plan,
            approver=approver.strip() or "operator",
            approved_hash=typed.strip(),
            at=datetime.now(UTC),
            client=KubectlMutationClient(),
            read_sli=PrometheusSliReader(),
        )
    except (ApprovalMismatch, MutationFailed) as exc:
        st.error(f"FAIL: {exc}")
        return
    st.success(f"outcome: {result.outcome.value} — {result.detail}")
    if result.samples:
        st.write(f"samples: {list(result.samples)}")


def main() -> None:
    st.set_page_config(page_title="Sherlog approval gate", layout="wide")
    st.title("Sherlog — approval gate")
    st.caption(
        "Investigation is read-only. Nothing executes until you type the exact payload hash."
    )

    ids = fixture_ids()
    with st.sidebar:
        fixture = st.selectbox(
            "Recorded incident", ids, index=_default_index(ids), key="fixture"
        )
        if st.button("Investigate", key="investigate"):
            config = ModelConfig.from_env()
            if config is None:
                st.error(
                    "no model backend configured — set SHERLOG_MODEL_BASE_URL, "
                    "SHERLOG_MODEL_API_KEY and SHERLOG_MODEL_NAME (design D3)"
                )
                st.session_state.pop("run", None)
            else:
                st.session_state["run"] = investigate(str(fixture), HttpBackend(config))

    run: IncidentRun | None = st.session_state.get("run")
    if run is None:
        return
    _render_report(run)
    _render_plan(run)
    _render_approval(run)


if __name__ == "__main__":
    main()
