"""F1 as a real deploy, not a flag flip on a running pod.

Why this exists at all: the eval case F1 is "bad deploy — null dereference on
promo_code", and its *value* is the temporal signature. A fault that appears without a
rollout would be caught by other evidence (nothing changed, yet errors started), so a toy
injector would quietly weaken the case it is supposed to set up.

So `inject` performs one strategic-merge patch that changes, together:
  * the pod-template annotation `sherlog.io/git-sha`  → DeployRecord.git_sha
  * the pod `version` label                           → the series label
  * FAULT / GIT_SHA / VERSION env on the container    → the actual bug

One patch, one rollout, one timestamp. `heal` reverts all three.

Usage:
    uv run python apps/fault-injector/inject.py inject bad_deploy
    uv run python apps/fault-injector/inject.py heal
    uv run python apps/fault-injector/inject.py status
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

NAMESPACE = "sherlog"
CONTEXT = "kind-sherlog"
DEPLOYMENT = "checkout-api"
ANNOTATION = "sherlog.io/git-sha"

# Both are real-looking short shas; F1's is deliberately recognisable in a demo.
GOOD_SHA = "a1b2c3d4"
INNOCENT_SHA = "1a0ce07"
BAD_SHA = "badc0de"

FAULTS = {"bad_deploy": BAD_SHA, "db_leak": GOOD_SHA, "oom": GOOD_SHA}


def _kubectl(*args: str) -> str:
    result = subprocess.run(
        ["kubectl", "--context", CONTEXT, "-n", NAMESPACE, *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise SystemExit(f"kubectl {' '.join(args)} failed:\n{result.stderr.strip()}")
    return result.stdout


def _scale(deployment: str, replicas: int) -> None:
    _kubectl("scale", "deployment", deployment, f"--replicas={replicas}")


def _roll(sha: str, fault: str) -> None:
    """The single patch that makes (or unmakes) the deploy."""
    version = sha[:7]
    container: dict[str, Any] = {
        "name": DEPLOYMENT,
        # Strategic merge keys containers by name and env by name, so DATABASE_URL and
        # POOL_SIZE survive untouched.
        "env": [
            {"name": "FAULT", "value": fault},
            {"name": "GIT_SHA", "value": sha},
            {"name": "VERSION", "value": version},
        ],
    }
    if fault == "oom":
        # F3: the limit is too small for the workload. Same git sha — nothing was deployed.
        container["resources"] = {"requests": {"memory": "16Mi"}, "limits": {"memory": "32Mi"}}
    elif fault == "none":
        container["resources"] = {
            "requests": {"memory": "128Mi"},
            "limits": {"memory": "256Mi"},
        }
    patch: dict[str, Any] = {
        "spec": {
            "template": {
                "metadata": {
                    "labels": {"version": version},
                    "annotations": {ANNOTATION: sha},
                },
                "spec": {"containers": [container]},
            }
        }
    }
    _kubectl("patch", "deployment", DEPLOYMENT, "--type=strategic", "--patch", json.dumps(patch))
    if fault == "oom":
        # The point of F3 is that the pods never become ready: waiting for rollout status
        # here would block for the full timeout and then fail the injection.
        print("patched: OOMing pods never become ready, not waiting for rollout status")
        return
    print(_kubectl("rollout", "status", f"deployment/{DEPLOYMENT}", "--timeout=180s").strip())


def status() -> None:
    out = _kubectl(
        "get",
        "deployment",
        DEPLOYMENT,
        "-o",
        "jsonpath={.spec.template.metadata.annotations.sherlog\\.io/git-sha}"
        "{'\\t'}{.spec.template.spec.containers[0].env[?(@.name==\"FAULT\")].value}"
        "{'\\t'}{.status.readyReplicas}",
    )
    parts = [*out.split("\t"), "", "", ""]
    sha, fault, ready = parts[0], parts[1], parts[2]
    print(f"git_sha={sha or '?'} fault={fault or '?'} ready={ready or 0}")


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    command = argv[1]

    if command == "inject":
        fault = argv[2] if len(argv) > 2 else "bad_deploy"
        if fault == "downstream_db":
            # D4: the datastore is the culprit; the app is only the victim. No app change —
            # scaling Postgres to zero is the whole fault.
            _scale("postgres", 0)
            return 0
        if fault == "none":
            # D3: nothing is broken. The scenario is twice the requests, same error ratio.
            _scale("loadgen", 2)
            return 0
        if fault == "db_leak_with_innocent_deploy":
            # D1: a deploy that changed nothing relevant lands first; the pool leak starts
            # afterwards with the same sha, so the deploy's sha never changes at onset.
            _roll(INNOCENT_SHA, "none")
            _roll(INNOCENT_SHA, "db_leak")
            return 0
        if fault == "inconclusive":
            # D5: nothing to blame. Same sha, no leak, no OOM, no datastore outage — only a
            # small shapeless error rate. The honest answer is to abstain.
            _roll(GOOD_SHA, "inconclusive")
            return 0
        if fault == "bad_deploy_with_noisy_neighbour":
            # D2: the deploy really is bad; an unrelated pod starts burning CPU at the same
            # moment, so a loud infra-shaped graph can try to steal the diagnosis.
            _scale("noisy-neighbour", 1)
            _roll(BAD_SHA, "bad_deploy")
            return 0
        if fault not in FAULTS:
            # Not wired yet — refusing loudly beats injecting a no-op that looks like a
            # successful fault.
            print(f"FAIL: fault {fault!r} is not wired yet. Known: {sorted(FAULTS)}")
            return 2
        _roll(FAULTS[fault], fault)
        return 0

    if command == "heal":
        _scale("postgres", 1)
        _scale("loadgen", 1)
        _scale("noisy-neighbour", 0)
        _roll(GOOD_SHA, "none")
        return 0

    if command == "status":
        status()
        return 0

    print(f"FAIL: unknown command {command!r}. Use inject|heal|status.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
