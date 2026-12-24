"""KubectlMutationClient: exact argv from typed args, and only after the gate (M2)."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from typing import Any

import pytest

from sherlog.remediation.approval import ApprovalMismatch, grant_approval
from sherlog.remediation.executor import KubectlMutationClient, MutationFailed
from sherlog.remediation.gate import execute_remediation
from sherlog.schemas import ActionName, RemediationPlan, Risk, RollbackSpec, VerifySpec

AT = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


class RecordingRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        return "ok"


def plan(**overrides: Any) -> RemediationPlan:
    base: dict[str, Any] = {
        "action": ActionName.ROLLOUT_UNDO,
        "args": {"service": "checkout-api", "to_revision": 27},
        "risk": Risk.MEDIUM,
        "expected_effect": "error rate returns to the pre-deploy baseline",
        "blast_radius": "checkout-api only, 3 pods",
        "verify": VerifySpec(query="up", threshold=1.0),
        "rollback": RollbackSpec(
            action=ActionName.ROLLOUT_UNDO,
            args={"service": "checkout-api", "to_revision": 28},
        ),
    }
    base.update(overrides)
    return RemediationPlan(**base)


@pytest.mark.parametrize(
    ("action", "args", "expected"),
    [
        (
            ActionName.ROLLOUT_UNDO,
            {"service": "checkout-api", "to_revision": 27},
            ["rollout", "undo", "deployment/checkout-api", "--to-revision=27"],
        ),
        (
            ActionName.RESTART_PODS,
            {"service": "checkout-api"},
            ["rollout", "restart", "deployment/checkout-api"],
        ),
        (
            ActionName.SCALE_REPLICAS,
            {"service": "checkout-api", "n": 4},
            ["scale", "deployment/checkout-api", "--replicas=4"],
        ),
        (
            ActionName.PATCH_CONFIG,
            {"service": "checkout-api", "key": "memory_limit", "value": "512Mi"},
            ["set", "resources", "deployment/checkout-api", "--limits=memory=512Mi"],
        ),
    ],
)
def test_each_mutating_action_builds_the_exact_kubectl_argv(
    action: ActionName, args: dict[str, Any], expected: list[str]
) -> None:
    runner = RecordingRunner()

    assert KubectlMutationClient(runner).apply(action, args) == "ok"
    assert runner.calls == [expected]


def test_an_unsupported_patch_key_is_refused() -> None:
    runner = RecordingRunner()
    client = KubectlMutationClient(runner)

    with pytest.raises(ValueError, match="not supported"):
        client.apply(
            ActionName.PATCH_CONFIG,
            {"service": "checkout-api", "key": "container_image", "value": "evil:latest"},
        )
    assert runner.calls == []


def test_non_mutating_actions_cannot_reach_kubectl() -> None:
    runner = RecordingRunner()
    client = KubectlMutationClient(runner)

    for action in (ActionName.NO_ACTION, ActionName.ESCALATE):
        with pytest.raises(ValueError, match="not a mutating action"):
            client.apply(action, {})
    assert runner.calls == []


def test_an_approved_plan_runs_through_the_gate_to_the_exact_kubectl_command() -> None:
    p = plan()
    approval = grant_approval(p, approver="shivansh", at=AT)
    runner = RecordingRunner()

    execute_remediation(p, approval, KubectlMutationClient(runner))

    assert runner.calls == [["rollout", "undo", "deployment/checkout-api", "--to-revision=27"]]


def test_a_tampered_plan_never_reaches_kubectl() -> None:
    approval = grant_approval(plan(), approver="shivansh", at=AT)
    edited = plan(args={"service": "checkout-api", "to_revision": 28})
    runner = RecordingRunner()

    with pytest.raises(ApprovalMismatch):
        execute_remediation(edited, approval, KubectlMutationClient(runner))

    assert runner.calls == []


def test_the_default_runner_uses_the_sherlog_context_and_namespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="restarted\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    output = KubectlMutationClient().apply(ActionName.RESTART_PODS, {"service": "checkout-api"})

    assert output == "restarted"
    assert seen == [
        [
            "kubectl",
            "--context",
            "kind-sherlog",
            "-n",
            "sherlog",
            "rollout",
            "restart",
            "deployment/checkout-api",
        ]
    ]


def test_a_nonzero_kubectl_exit_raises_mutation_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="deployments.apps not found")

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(MutationFailed, match="not found"):
        KubectlMutationClient().apply(ActionName.RESTART_PODS, {"service": "checkout-api"})
