"""The kubectl implementation of MutationClient — reachable only through the gate.

Commands are built from the validated `action` and typed `args`; nothing here accepts
free text from a model or from a log line. `kubectl` runs through an injectable runner
so tests can assert the exact argv without touching a cluster. A non-zero exit raises
`MutationFailed` loudly instead of retrying or pretending the mutation worked.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from typing import Any

from sherlog.schemas import (
    ActionName,
    PatchConfigArgs,
    RestartPodsArgs,
    RolloutUndoArgs,
    ScaleReplicasArgs,
)

KUBECTL_CONTEXT = "kind-sherlog"
KUBECTL_NAMESPACE = "sherlog"

Runner = Callable[[list[str]], str]

_RESOURCE_FLAGS: dict[str, str] = {
    "memory_limit": "--limits=memory",
    "memory_request": "--requests=memory",
    "cpu_limit": "--limits=cpu",
    "cpu_request": "--requests=cpu",
}


class MutationFailed(RuntimeError):
    """kubectl exited non-zero; the mutation did not complete."""


def _run_kubectl(args: list[str]) -> str:
    result = subprocess.run(
        ["kubectl", "--context", KUBECTL_CONTEXT, "-n", KUBECTL_NAMESPACE, *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise MutationFailed(f"kubectl {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def _resource_args(service: str, key: str, value: str) -> list[str]:
    flag = _RESOURCE_FLAGS.get(key)
    if flag is None:
        allowed = ", ".join(sorted(_RESOURCE_FLAGS))
        raise ValueError(f"patch_config key {key!r} is not supported (allowed: {allowed})")
    return ["set", "resources", f"deployment/{service}", f"{flag}={value}"]


class KubectlMutationClient:
    """MutationClient that runs kubectl. Constructed only inside the approved path."""

    def __init__(self, runner: Runner = _run_kubectl) -> None:
        self._run = runner

    def apply(self, action: ActionName, args: dict[str, Any]) -> str:
        if action is ActionName.ROLLOUT_UNDO:
            undo = RolloutUndoArgs.model_validate(args)
            cmd = [
                "rollout",
                "undo",
                f"deployment/{undo.service}",
                f"--to-revision={undo.to_revision}",
            ]
        elif action is ActionName.RESTART_PODS:
            restart = RestartPodsArgs.model_validate(args)
            cmd = ["rollout", "restart", f"deployment/{restart.service}"]
        elif action is ActionName.SCALE_REPLICAS:
            scale = ScaleReplicasArgs.model_validate(args)
            cmd = ["scale", f"deployment/{scale.service}", f"--replicas={scale.n}"]
        elif action is ActionName.PATCH_CONFIG:
            patch = PatchConfigArgs.model_validate(args)
            cmd = _resource_args(patch.service, patch.key, patch.value)
        else:
            raise ValueError(f"{action.value} is not a mutating action")
        return self._run(cmd)
