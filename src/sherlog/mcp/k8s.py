"""The k8s server: cluster state, read-only.

This is the source that answers F3 (OOMKill) — application logs say nothing useful while a pod
is being killed, but `restarts` and `last_reason` say it outright. It is also where `git_sha`
and `revision` come from, which is what lets a deploy be correlated with an error onset.
"""

from __future__ import annotations

import time
from typing import Any

from mcp.server.mcpserver import MCPServer

from sherlog.mcp import backends
from sherlog.mcp.common import Gateway
from sherlog.schemas import Source, ToolResult

GIT_SHA_ANNOTATION = "sherlog.io/git-sha"
REVISION_ANNOTATION = "deployment.kubernetes.io/revision"

server = MCPServer(
    name="sherlog-k8s",
    instructions="Read-only kubectl (get/describe only). Every answer is a bounded ToolResult.",
)
_GATEWAY = Gateway(source=Source.K8S)


def list_pods(gateway: Gateway, service: str) -> ToolResult:
    args = {"service": service}
    if (replayed := gateway.replay("list_pods", args)) is not None:
        return replayed
    started = time.monotonic()
    payload = backends.kubectl_json("get", "pods", "-l", f"app={service}")
    rows = [_pod_row(item) for item in payload.get("items", [])]
    oom = sum(1 for row in rows if row["last_reason"] == "OOMKilled")
    return gateway.envelope(
        tool="list_pods",
        args=args,
        query=f"get pods -l app={service}",
        rows=rows,
        total_matches=len(rows),
        duration_ms=int((time.monotonic() - started) * 1000),
        summary=f"{len(rows)} pods, {sum(1 for r in rows if r['ready'])} ready, "
        f"{sum(int(r['restarts']) for r in rows)} restarts, {oom} OOMKilled",
    )


def recent_rollouts(gateway: Gateway, service: str) -> ToolResult:
    args = {"service": service}
    if (replayed := gateway.replay("recent_rollouts", args)) is not None:
        return replayed
    started = time.monotonic()
    deployment = backends.kubectl_json("get", "deployment", service)
    meta = deployment.get("metadata", {})
    annotations = meta.get("annotations", {})
    spec_template = deployment.get("spec", {}).get("template", {}).get("metadata", {})
    revision = int(annotations.get(REVISION_ANNOTATION, "0") or 0)
    row = {
        "deployment": meta.get("name", service),
        "revision": revision,
        "git_sha": spec_template.get("annotations", {}).get(GIT_SHA_ANNOTATION, ""),
        "image": _image_of(deployment),
        "ready_replicas": int(deployment.get("status", {}).get("readyReplicas", 0) or 0),
        "updated_replicas": int(deployment.get("status", {}).get("updatedReplicas", 0) or 0),
        "available": int(deployment.get("status", {}).get("availableReplicas", 0) or 0),
    }
    return gateway.envelope(
        tool="recent_rollouts",
        args=args,
        query=f"get deployment {service}",
        rows=[row],
        total_matches=1,
        duration_ms=int((time.monotonic() - started) * 1000),
        summary=f"deployment {service} at revision {revision}, "
        f"sha {row['git_sha'] or 'unlabelled'}, {row['ready_replicas']} ready",
    )


def _pod_row(item: dict[str, Any]) -> dict[str, Any]:
    meta = item.get("metadata", {})
    status = item.get("status", {})
    statuses = status.get("containerStatuses") or []
    terminated = [
        s.get("lastState", {}).get("terminated", {})
        for s in statuses
        if s.get("lastState", {}).get("terminated")
    ]
    return {
        "pod": meta.get("name", ""),
        "phase": status.get("phase", ""),
        "ready": bool(statuses) and all(s.get("ready") for s in statuses),
        "restarts": sum(int(s.get("restartCount", 0) or 0) for s in statuses),
        "last_reason": str(terminated[-1].get("reason", "")) if terminated else "",
        "version": meta.get("labels", {}).get("version", ""),
        "git_sha": meta.get("annotations", {}).get(GIT_SHA_ANNOTATION, ""),
    }


def _image_of(deployment: dict[str, Any]) -> str:
    containers = (
        deployment.get("spec", {}).get("template", {}).get("spec", {}).get("containers") or []
    )
    return str(containers[0].get("image", "")) if containers else ""


@server.tool()
def mcp_list_pods(service: str) -> dict[str, Any]:
    """List pods for a service with phase, readiness, restart count and last termination reason.

    `last_reason` is where an OOMKill shows up; `git_sha` is the deploy the pod is running.
    """
    return list_pods(_GATEWAY, service).model_dump(mode="json")


@server.tool()
def mcp_recent_rollouts(service: str) -> dict[str, Any]:
    """Current deployment revision, image, git sha and replica counts for a service.

    A revision that changed recently, next to a new error fingerprint, is what a bad deploy
    looks like; a revision that has not moved rules that hypothesis out.
    """
    return recent_rollouts(_GATEWAY, service).model_dump(mode="json")


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
