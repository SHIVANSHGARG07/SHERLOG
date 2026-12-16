"""The W1 gate: **seven** assertions, against a live stack.

`make gate-w1` is the only caller, and it deselects everything else. These are not unit
tests — each one crosses a real boundary (kubelet, Prometheus, Loki, Grafana), because the
failure being guarded against is "the YAML looks right and nothing is scraped".

The numbering is load-bearing:

    1-5  the healthy system: pods, real DB, scrape, contract metrics, clean baseline
    6-7  F1 is injected, becomes visible everywhere it must, and heals

A gate that only ever sees a broken system cannot tell a working pipeline from a dead one,
which is why the baseline is asserted before the injection.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

pytestmark = pytest.mark.w1

PROM = "http://127.0.0.1:9090"
LOKI = "http://127.0.0.1:3100"
GRAFANA = "http://127.0.0.1:3001"

CONTEXT = "kind-sherlog"
NAMESPACE = "sherlog"
INJECTOR = Path(__file__).resolve().parents[1] / "apps" / "fault-injector" / "inject.py"

SHA_PATTERN = re.compile(r"^[0-9a-f]{7,40}$")


def kubectl(*args: str) -> str:
    result = subprocess.run(
        ["kubectl", "--context", CONTEXT, "-n", NAMESPACE, *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"kubectl {' '.join(args)}:\n{result.stderr.strip()}"
    return result.stdout


def promql(query: str) -> float:
    response = httpx.get(f"{PROM}/api/v1/query", params={"query": query}, timeout=15.0)
    response.raise_for_status()
    results: list[dict[str, Any]] = response.json()["data"]["result"]
    return float(results[0]["value"][1]) if results else 0.0


def wait_until(predicate: Callable[[], bool], timeout_s: float, what: str) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(5)
    raise AssertionError(f"timed out after {timeout_s:.0f}s waiting for: {what}")


def injector(*args: str) -> None:
    result = subprocess.run(
        [sys.executable, str(INJECTOR), *args], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, f"injector {args} failed:\n{result.stderr.strip()}"


def error_ratio() -> float:
    return promql(
        'sum(rate(http_requests_total{service="checkout-api",status=~"5.."}[2m]))'
        " / "
        'sum(rate(http_requests_total{service="checkout-api"}[2m]))'
    )


def five_xx_last_minute() -> float:
    """Recent 5xx, used to prove the heal actually stopped the bleeding."""
    return promql('sum(increase(http_requests_total{service="checkout-api",status=~"5.."}[1m]))')


def alerting(state: str) -> set[str]:
    """Alert names Prometheus currently reports in a given state."""
    payload = httpx.get(f"{PROM}/api/v1/alerts", timeout=15.0).json()
    return {
        str(alert["labels"].get("alertname"))
        for alert in payload["data"]["alerts"]
        if alert["state"] == state
    }


# --------------------------------------------------------------------------- #
# 1-5: the healthy system
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module", autouse=True)
def clean_baseline() -> Iterator[None]:
    """The gate owns the fault lifecycle, so it starts from "no fault".

    An interrupted run can leave F1 injected. Without this, test 05 fails on a dirty
    baseline and tests 06-07 pass for the wrong reason -- 5xx was already there. Healing
    first is not hiding a fault: it puts the system in the state the assertions then have
    to prove it can leave.
    """

    injector("heal")
    yield


def test_01_three_ready_pods_carry_a_git_sha() -> None:
    pods_raw = kubectl("get", "pods", "-l", "app=checkout-api", "-o", "json")
    pods: list[dict[str, Any]] = json.loads(pods_raw)["items"]
    assert len(pods) == 3, f"expected 3 replicas, found {len(pods)}"
    for pod in pods:
        name = pod["metadata"]["name"]
        assert all(s["ready"] for s in pod["status"]["containerStatuses"]), f"{name} not ready"
        sha = pod["metadata"]["annotations"]["sherlog.io/git-sha"]
        assert SHA_PATTERN.match(sha), f"{name} has an unusable git sha {sha!r}"
        assert pod["metadata"]["labels"].get("version"), f"{name} has no version label"


def test_02_the_app_has_a_real_database_not_a_stand_in() -> None:
    out = kubectl(
        "exec",
        "deploy/checkout-api",
        "--",
        "python",
        "-c",
        "import urllib.request;"
        "print(urllib.request.urlopen('http://localhost:8000/healthz').read().decode())",
    )
    body = json.loads(out.strip().splitlines()[-1])
    assert body == {"status": "ok", "db": "up"}, f"/healthz says {body}"


def test_03_prometheus_scrapes_every_replica() -> None:
    wait_until(lambda: promql('count(up{job="checkout-api"} == 1)') == 3, 180, "3 UP targets")


def test_04_all_four_contract_metrics_are_queryable() -> None:
    """The names design §8.2 froze, queried the way W2's metrics server will query them."""
    for expr, what in [
        ('count(http_requests_total{service="checkout-api"})', "http_requests_total"),
        ('count(http_request_duration_seconds_count{service="checkout-api"})', "duration"),
        ('count(db_pool_checked_out{service="checkout-api"})', "pool_checked_out"),
        ('count(db_pool_size{service="checkout-api"})', "pool_size"),
    ]:
        assert promql(expr) > 0, f"{what} is not queryable from Prometheus"


def test_05_traffic_flows_and_the_baseline_is_clean() -> None:
    """Both halves matter: `0 errors` with `0 requests` is not a healthy baseline."""
    wait_until(
        lambda: promql('sum(rate(http_requests_total{service="checkout-api"}[1m]))') > 1,
        120,
        "rps > 1",
    )
    # The ratio is a 2m rate, so a fault healed a minute ago is still inside the window.
    # Wait for the window to drain; if it never drains, the baseline really is dirty.
    wait_until(lambda: error_ratio() == 0, 240, "clean 5xx baseline")


# --------------------------------------------------------------------------- #
# 6-7: F1 is injected, observed, and healed
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def f1() -> Iterator[None]:
    injector("inject", "bad_deploy")
    try:
        yield
    finally:
        injector("heal")


@pytest.mark.usefixtures("f1")
def test_06_f1_raises_the_error_rate_and_fires_the_alert() -> None:
    wait_until(lambda: error_ratio() > 0.02, 300, "5xx ratio above 2%")
    # Crossing the threshold is not the same event as the alert firing: the rule has
    # `for: 30s`. Asserting once, right after the ratio moves, races that duration --
    # so wait for the state transition instead.
    wait_until(lambda: "HighErrorRate" in alerting("firing"), 180, "HighErrorRate firing")


@pytest.mark.usefixtures("f1")
def test_07_loki_has_the_stack_trace_and_heal_clears_the_rate() -> None:
    now = time.time()

    def loki_errors() -> list[dict[str, Any]]:
        response = httpx.get(
            f"{LOKI}/loki/api/v1/query_range",
            params={
                "query": '{namespace="sherlog", level="error"}',
                "start": f"{int((now - 900) * 1e9)}",
                "end": f"{int(time.time() * 1e9)}",
                "limit": "50",
                "direction": "backward",
            },
            timeout=20.0,
        )
        response.raise_for_status()
        return [
            json.loads(line)
            for stream in response.json()["data"]["result"]
            for _, line in stream["values"]
        ]

    def has_our_fingerprint() -> bool:
        return any(
            entry.get("fingerprint", "").startswith("AttributeError:")
            and "discount" in str(entry.get("exc", ""))
            for entry in loki_errors()
        )

    wait_until(has_our_fingerprint, 180, "a fingerprinted AttributeError in Loki")

    injector("heal")
    wait_until(lambda: five_xx_last_minute() == 0, 300, "5xx back to zero after heal")
