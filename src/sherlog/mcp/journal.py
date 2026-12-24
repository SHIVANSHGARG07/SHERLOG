"""Record and replay — D9's cost lever, and why the eval can be a regression gate.

Replay is not a mock. It serves the *exact* ToolResult that came back when the incident
happened, through the same Gateway that produced it, so a green eval cannot mean "the stub
agreed with the code". The fixture format already pins this (fixtures.py rule 3).

Two behaviours are deliberately asymmetric:

* Recorder misses everything — it is attached to live backends; its job is to write down
  what really happened.
* Replay **raises** on a miss. Falling through to a live backend would let an "offline"
  eval quietly reach the network, which is the one thing M6 forbids.

The Gateway decides where an envelope comes from; the servers never learn which mode they
are in. One seam instead of four.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sherlog.fixtures import FixtureBundle, FixtureMeta, RecordedCall, load_bundle, save_bundle
from sherlog.mcp import backends, git, k8s, logs, metrics
from sherlog.mcp.common import Gateway, cache_key
from sherlog.schemas import Incident, Source, ToolResult, Window


class MissingRecording(RuntimeError):
    """A replay was asked for something the fixture does not contain."""


class Replay:
    """Serves a committed fixture. Reads only, and never falls through to a backend."""

    def __init__(self, bundle: FixtureBundle) -> None:
        self._bundle = bundle
        self._by_key = {call.cache_key(): call for call in bundle.calls}

    @classmethod
    def from_dir(cls, fixture_dir: Path) -> Replay:
        return cls(load_bundle(fixture_dir / "bundle.json"))

    @property
    def incident(self) -> Incident:
        return self._bundle.incident

    @property
    def calls(self) -> Sequence[RecordedCall]:
        return self._bundle.calls

    def lookup(self, tool: str, args: dict[str, Any]) -> tuple[ToolResult, bool]:
        recorded = self._by_key.get(cache_key(tool, args))
        if recorded is None:
            raise MissingRecording(
                f"{tool} with args {json.dumps(args, sort_keys=True)} is not in this "
                "fixture — replay refuses to fall back to a live backend (M6)"
            )
        return recorded.result, recorded.cached

    def record(self, _tool: str, _args: dict[str, Any], _result: ToolResult, _cached: bool) -> None:
        # Positional-only in the protocol, so the names are free to say what they are here:
        # a replay is handed a write and refuses it.
        raise RuntimeError("a replay never writes; record against live backends instead")


class Recorder:
    """Writes down what the live backends returned, in call order."""

    def __init__(self) -> None:
        self._calls: list[RecordedCall] = []

    def lookup(self, _tool: str, _args: dict[str, Any]) -> tuple[ToolResult, bool] | None:
        """Always a miss: this journal is attached to live backends, so nothing is served."""
        return None

    def record(self, tool: str, args: dict[str, Any], result: ToolResult, cached: bool) -> None:
        self._calls.append(
            RecordedCall(
                seq=len(self._calls) + 1, tool=tool, args=args, result=result, cached=cached
            )
        )

    @property
    def calls(self) -> Sequence[RecordedCall]:
        return tuple(self._calls)

    def bundle(self, meta: FixtureMeta, incident: Incident) -> FixtureBundle:
        """The recording, in the format fixtures.py froze in W0."""
        return FixtureBundle(meta=meta, incident=incident, calls=list(self._calls))


REPO_ROOT = Path(__file__).resolve().parents[3]
INJECTOR = REPO_ROOT / "apps" / "fault-injector" / "inject.py"

ERROR_SELECTOR = '{namespace="sherlog", level="error"}'
ERROR_RATIO = (
    'sum(rate(http_requests_total{service="checkout-api",status=~"5.."}[5m]))'
    " / "
    'sum(rate(http_requests_total{service="checkout-api"}[5m]))'
)
RPS = 'sum(rate(http_requests_total{service="checkout-api"}[1m]))'
P99 = (
    "histogram_quantile(0.99, "
    'sum by (le) (rate(http_request_duration_seconds_bucket{service="checkout-api"}[5m])))'
)
POOL = 'db_pool_checked_out{service="checkout-api"}'


def incident_window(incident_id: str, service: str, *, now: datetime | None = None) -> Incident:
    """R1: window = [alert_start - 30m, now], baseline = [-24h, -30m], both UTC and tz-aware."""
    at = now or datetime.now(UTC)
    return Incident(
        id=incident_id,
        service=service,
        alert_name="HighErrorRate",
        severity="critical",
        window=Window(start=at - timedelta(minutes=30), end=at),
        baseline=Window(
            start=at - timedelta(hours=24, minutes=30), end=at - timedelta(minutes=30)
        ),
        labels={"service": service, "severity": "critical"},
        annotations={"summary": f"{service} 5xx ratio above 2% for 30s"},
        created_at=at,
    )


def _injector(*args: str) -> None:
    subprocess.run([sys.executable, str(INJECTOR), *args], check=True)


def _first_value(query: str) -> float:
    samples = backends.prom_instant(query)
    try:
        return float(samples[0]["value"]) if samples else 0.0
    except (KeyError, TypeError, ValueError):
        return 0.0


POOL_SATURATED_GAUGE = 4.0


def wait_for_fault(fault: str, timeout_s: float = 300.0) -> None:
    """Block until the injected fault is visible in the telemetry the graph will read."""
    checks: dict[str, Callable[[], bool]] = {
        "bad_deploy": lambda: _first_value(ERROR_RATIO) > 0.02,
        "db_leak": lambda: (
            _first_value('db_pool_checked_out{service="checkout-api"}') >= POOL_SATURATED_GAUGE
            and _first_value(
                'sum(increase(http_requests_total{service="checkout-api",status=~"5.."}[2m]))'
            )
            > 0
        ),
        "oom": lambda: _first_value(
            'sum(increase(kube_pod_container_status_restarts_total{pod=~"checkout-api.*"}[5m]))'
        )
        > 0,        "downstream_db": lambda: _first_value(
            'sum(increase(http_requests_total{service="checkout-api",status=~"5.."}[2m]))'
        )
        > 0,
        "none": lambda: _first_value(RPS) > 8,
        "inconclusive": lambda: _first_value(
            'sum(increase(http_requests_total{service="checkout-api",status=~"5.."}[2m]))'
        )
        > 0,
    }
    aliases = {
        "db_leak_with_innocent_deploy": "db_leak",
        "bad_deploy_with_noisy_neighbour": "bad_deploy",
    }
    check = checks.get(aliases.get(fault, fault))
    if check is None:
        raise ValueError(f"no visibility check for fault {fault!r} — refusing to record blind")
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(5)
    raise RuntimeError(
        "the fault never showed up in Prometheus — refusing to record a healthy incident"
    )


def snapshot_calls(
    gw_logs: Gateway, gw_prom: Gateway, gw_k8s: Gateway, gw_git: Gateway, service: str
) -> list[ToolResult]:
    """The fixed question set. Shared by `make record` and the graph's collect_signals.

    Sharing it is what makes replay match by construction: a recording answers exactly the
    calls the graph will make, so Replay never has to guess and never misses.
    """
    return [
        logs.error_fingerprints(gw_logs, ERROR_SELECTOR, minutes=30),
        logs.query_logs(gw_logs, ERROR_SELECTOR, minutes=30, limit=20),
        metrics.instant(gw_prom, ERROR_RATIO),
        metrics.range_query(gw_prom, ERROR_RATIO, minutes=30, step_s=60),
        metrics.instant(gw_prom, RPS),
        metrics.instant(gw_prom, P99),
        metrics.instant(gw_prom, POOL),
        k8s.list_pods(gw_k8s, service),
        k8s.recent_rollouts(gw_k8s, service),
        git.recent_commits(gw_git, limit=5),
        k8s.rollout_history(gw_k8s, service),
    ]


def record_incident(
    incident_id: str, case_id: str, *, service: str = "checkout-api", fault: str = "bad_deploy"
) -> Path:
    """Inject, capture what the graph will ask for, heal, write fixtures/<id>/bundle.json."""
    now = datetime.now(UTC)
    incident = incident_window(incident_id, service, now=now)

    recorder = Recorder()
    gw_logs = Gateway(source=Source.LOKI, journal=recorder)
    gw_prom = Gateway(source=Source.PROM, journal=recorder)
    gw_k8s = Gateway(source=Source.K8S, journal=recorder)
    gw_git = Gateway(source=Source.GIT, journal=recorder)

    _injector("inject", fault)
    try:
        wait_for_fault(fault)
        snapshot_calls(gw_logs, gw_prom, gw_k8s, gw_git, service)
    finally:
        _injector("heal")

    meta = FixtureMeta(
        incident_id=incident_id,
        case_id=case_id,
        recorded_at=now,
        code_sha=backends.git("rev-parse", "--short=8", "HEAD").strip(),
        model_backend="none",
        contract_version=1,
        notes=f"recorded by `make record` against the live kind stack, {fault} injected",
    )
    return save_bundle(recorder.bundle(meta, incident), REPO_ROOT / "fixtures")


def _fault_for_case(case_id: str) -> str:
    """The exam is the source of truth for which fault a case needs (evals/cases.yaml)."""
    from sherlog.evals.contract import load_contract

    for case in load_contract().cases:
        if case.id == case_id:
            return case.fault
    raise ValueError(f"unknown case id {case_id!r}")


def _main(argv: list[str]) -> int:
    """python -m sherlog.mcp.journal fixtures/<id> — prove a recording replays intact.

    Replays every recorded call and compares it with what was stored. Offline by
    construction: a fixture missing something the graph will need fails here rather than in
    the middle of an eval run.
    """
    if len(argv) < 2:
        print(__doc__)
        return 2

    if argv[1] == "record":
        if len(argv) < 4:
            print("usage: python -m sherlog.mcp.journal record <ID> <CASE> [FAULT]")
            return 2
        fault = argv[4] if len(argv) > 4 else _fault_for_case(argv[3])
        print(f"recorded {record_incident(argv[2], argv[3], fault=fault)}")
        return 0

    replay = Replay.from_dir(Path(argv[1]))
    failures = 0
    for call in replay.calls:
        result, cached = replay.lookup(call.tool, call.args)
        same = result == call.result
        failures += 0 if same else 1
        print(
            f"seq={call.seq:<3} tool={call.tool:<22} cached={cached!s:<5} "
            f"{'ok' if same else 'MISMATCH'}"
        )
    print(f"{len(replay.calls)} calls, {failures} mismatches")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
