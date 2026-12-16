"""Contract tests for the four MCP servers.

Everything here runs offline: each test substitutes the backend function, so `make check` stays
green without a cluster, Prometheus or Loki. What is being tested is the *tool contract* — bounded
envelopes, honest truncation, failures that raise — not the backends, which W1's gate already
proves against a live stack.

Two of these tests exist for M2: a mutating verb reaching the investigation client must be an
exception, not a request. If that ever regresses, the safety claim is gone and nothing else in
this file matters.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from sherlog.mcp import backends, git, k8s, logs, metrics
from sherlog.mcp.backends import BackendError, MutationRefused
from sherlog.mcp.common import Gateway
from sherlog.schemas import Source

SELECTOR = '{namespace="sherlog", app="checkout-api"}'


def gateway(source: Source) -> Gateway:
    return Gateway(source=source)


def log_line(fingerprint: str, message: str = "boom") -> dict[str, Any]:
    return {
        "ts": "1700000000000000000",
        "line": json.dumps({"level": "error", "fingerprint": fingerprint, "msg": message}),
        "labels": {"pod": "checkout-api-1"},
    }


LINES = [
    log_line("AttributeError:apply_promo:NoneType has no attribute discount"),
    log_line("AttributeError:apply_promo:NoneType has no attribute discount", "boom again"),
    log_line("TimeoutError:checkout_db:pool exhausted"),
    {"ts": "1700000000000000001", "line": "not json at all", "labels": {}},
]


def test_logs_query_is_bounded_and_truncation_is_stated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backends, "loki_lines", lambda *_: LINES)
    result = logs.query_logs(gateway(Source.LOKI), SELECTOR, minutes=30, limit=2)

    assert result.source is Source.LOKI
    assert len(result.rows) == 2
    assert result.truncated is True
    assert result.total_matches == len(LINES)


def test_fingerprints_are_grouped_by_shape_not_by_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backends, "loki_lines", lambda *_: LINES)
    result = logs.error_fingerprints(gateway(Source.LOKI), SELECTOR)

    top = result.rows[0]
    assert top["fingerprint"].startswith("AttributeError:apply_promo:")
    assert top["count"] == 2
    assert len(result.rows) == 2, "two distinct fingerprints; the unparseable line is skipped"


def test_a_failing_backend_raises_rather_than_reporting_an_empty_finding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def down(*_: Any, **__: Any) -> list[dict[str, Any]]:
        raise BackendError("loki unreachable")

    monkeypatch.setattr(backends, "loki_lines", down)
    with pytest.raises(BackendError):
        logs.query_logs(gateway(Source.LOKI), SELECTOR)


def test_metrics_instant_returns_one_row_per_series(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        backends,
        "prom_instant",
        lambda _q: [
            {"metric": {"pod": "a"}, "value": "0.02"},
            {"metric": {"pod": "b"}, "value": "0.01"},
        ],
    )
    result = metrics.instant(gateway(Source.PROM), "sum(rate(http_requests_total[2m]))")
    assert len(result.rows) == 2
    assert "2 series" in result.summary


def test_k8s_reports_the_oom_and_the_deploy_sha(monkeypatch: pytest.MonkeyPatch) -> None:
    pods = {
        "items": [
            {
                "metadata": {
                    "name": "checkout-api-1",
                    "labels": {"version": "a1b2c3d"},
                    "annotations": {k8s.GIT_SHA_ANNOTATION: "a1b2c3d4"},
                },
                "status": {
                    "phase": "Running",
                    "containerStatuses": [
                        {
                            "ready": True,
                            "restartCount": 3,
                            "lastState": {"terminated": {"reason": "OOMKilled"}},
                        }
                    ],
                },
            }
        ]
    }
    monkeypatch.setattr(backends, "kubectl_json", lambda *_: pods)
    result = k8s.list_pods(gateway(Source.K8S), "checkout-api")

    row = result.rows[0]
    assert row["last_reason"] == "OOMKilled"
    assert row["restarts"] == 3
    assert row["git_sha"] == "a1b2c3d4"
    assert "1 OOMKilled" in result.summary


def test_k8s_rollout_exposes_the_revision_that_answers_what_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deployment = {
        "metadata": {"name": "checkout-api", "annotations": {k8s.REVISION_ANNOTATION: "7"}},
        "spec": {
            "template": {
                "metadata": {"annotations": {k8s.GIT_SHA_ANNOTATION: "badc0de"}},
                "spec": {"containers": [{"image": "sherlog/checkout-api:dev"}]},
            }
        },
        "status": {"readyReplicas": 3, "updatedReplicas": 3, "availableReplicas": 3},
    }
    monkeypatch.setattr(backends, "kubectl_json", lambda *_: deployment)
    result = k8s.recent_rollouts(gateway(Source.K8S), "checkout-api")

    assert result.rows[0]["revision"] == 7
    assert result.rows[0]["git_sha"] == "badc0de"


def test_git_log_is_parsed_into_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    sep = git.SEP
    out = f"abc123{sep}abc123{sep}Shivansh{sep}2026-12-08T10:00:00Z{sep}fix promo\nmalformed line"
    monkeypatch.setattr(backends, "git", lambda *_: out)
    result = git.recent_commits(gateway(Source.GIT), limit=5)

    assert len(result.rows) == 1, "the malformed line is skipped, not guessed at"
    assert result.rows[0]["short_sha"] == "abc123"
    assert "fix promo" in result.summary


def test_commit_stat_names_the_files_a_deploy_touched(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        backends,
        "git",
        lambda *_: "badc0de null deref\n2026-12-08T10:00:00Z\n\n checkout_api/faults.py | 4 ++--",
    )
    result = git.show_commit(gateway(Source.GIT), "badc0de")
    assert "checkout_api/faults.py" in result.summary


def test_mutating_commands_are_refused_before_a_process_is_spawned() -> None:
    with pytest.raises(MutationRefused):
        backends.kubectl("delete", "pod", "checkout-api-1")
    with pytest.raises(MutationRefused):
        backends.kubectl("rollout", "undo", "deployment/checkout-api")
    with pytest.raises(MutationRefused):
        backends.git("push")
    with pytest.raises(MutationRefused):
        backends.kubectl()


def test_each_server_exposes_only_its_own_read_tools() -> None:
    expected = {
        logs.server: {"mcp_query_logs", "mcp_error_fingerprints"},
        metrics.server: {"mcp_instant_query", "mcp_range_query"},
        k8s.server: {"mcp_list_pods", "mcp_recent_rollouts"},
        git.server: {"mcp_recent_commits", "mcp_show_commit"},
    }
    for server, names in expected.items():
        registered = {tool.name for tool in asyncio.run(server.list_tools())}
        assert registered == names, f"{server.name} exposes {sorted(registered)}"
