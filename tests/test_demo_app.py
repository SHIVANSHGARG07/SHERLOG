"""W1's honest half: the victim must emit exactly the signals design §8.2 promised.

These run in CI with no cluster, no Postgres and no network — that is the point. The
*contract* is checkable before the infrastructure exists, and `make gate-w1` then checks
the same names from outside a pod. If the two ever disagree, one of them is lying.
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY
from prometheus_client.parser import text_string_to_metric_families

from checkout_api import logs
from checkout_api.app import create_app
from checkout_api.metrics import CONTRACT_METRICS, DB_POOL_CHECKED_OUT, SERVICE

CHECKOUT = {"service": SERVICE, "route": "/checkout", "method": "POST"}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("FAULT", "none")
    # raise_server_exceptions=False so a 500 is observed as F1 would see it: a status
    # code and a log line, not a Python exception in the test client.
    with TestClient(create_app(), raise_server_exceptions=False) as test_client:
        yield test_client


def count(status: str) -> float:
    value = REGISTRY.get_sample_value("http_requests_total", {**CHECKOUT, "status": status})
    return value if value is not None else 0.0


def test_happy_path_is_2xx_and_creates_no_5xx(client: TestClient) -> None:
    before = count("500")
    response = client.post("/checkout", json={"item_id": "sku-1", "promo_code": "SAVE10"})
    assert response.status_code == 200
    assert response.json()["total_cents"] == 1799  # 1999 with SAVE10 (10%)
    assert count("500") == before


def test_unknown_promo_is_a_client_error_not_an_incident(client: TestClient) -> None:
    """If a typo produced a 500, F1 would not be the only source of 5xx and the eval
    case would be ungradeable."""
    before = count("500")
    response = client.post("/checkout", json={"item_id": "sku-1", "promo_code": "EXPIRED2024"})
    assert response.status_code == 400
    assert count("500") == before


def test_bad_deploy_is_the_only_source_of_5xx(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAULT", "bad_deploy")
    before = count("500")
    response = client.post("/checkout", json={"item_id": "sku-1", "promo_code": "SAVE10"})
    assert response.status_code == 500
    assert count("500") == before + 1


def test_failure_line_carries_the_log_contract_and_a_stable_fingerprint(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FAULT", "bad_deploy")
    for _ in range(2):
        client.post("/checkout", json={"item_id": "sku-1", "promo_code": "SAVE10"})

    stdout = capsys.readouterr().out
    entries = [json.loads(line) for line in stdout.splitlines() if line.startswith("{")]
    errors = [entry for entry in entries if entry["level"] == "error"]

    assert len(errors) == 2
    for entry in errors:
        assert set(entry) == set(logs.LOG_FIELDS)
        assert entry["status"] == 500
        assert entry["route"] == "/checkout"
        assert entry["service"] == SERVICE
        assert "AttributeError" in entry["exc"]

    first, second = (errors[0]["fingerprint"], errors[1]["fingerprint"])
    assert first == second, "the same failure must produce the same fingerprint"
    assert first.startswith("AttributeError:price_with_promo:")
    assert len(first) <= logs.FINGERPRINT_MAX


def test_fingerprint_collapses_values_that_differ_per_request() -> None:
    """Window-vs-baseline counts are only comparable if N identical failures are one key."""
    low = logs.normalise("unknown promo code 'SAVE10' for order 12345")
    high = logs.normalise("unknown promo code 'FREESHIP' for order 98765")
    assert low == high


def test_every_contract_metric_is_scrapeable(client: TestClient) -> None:
    client.post("/checkout", json={"item_id": "sku-1", "promo_code": "SAVE10"})
    body = client.get("/metrics").text
    # A Counter's family is named without `_total` and a Histogram's samples carry
    # `_bucket`/`_count`/`_sum`, so compare against families *and* sample names.
    exposed = {
        candidate
        for family in text_string_to_metric_families(body)
        for sample in family.samples
        for candidate in (family.name, sample.name)
    }
    missing = {
        name
        for name in CONTRACT_METRICS
        if not any(found == name or found.startswith(f"{name}_") for found in exposed)
    }
    assert not missing, f"design §8.2 names these, the app does not emit them: {missing}"


def test_pool_gauges_are_live_and_bounded(client: TestClient) -> None:
    client.post("/checkout", json={"item_id": "sku-1"})
    size = REGISTRY.get_sample_value("db_pool_size", {"service": SERVICE})
    checked_out = REGISTRY.get_sample_value("db_pool_checked_out", {"service": SERVICE})
    assert size is not None and size >= 1
    # Released after the request: a gauge stuck above zero with no traffic would look
    # exactly like F2's leak, and W5's eval case could never be trusted.
    assert checked_out == 0


def test_route_label_is_a_template_never_a_raw_path(client: TestClient) -> None:
    client.post("/checkout", json={"item_id": "sku-1"})
    client.get("/checkout/999")
    body = client.get("/metrics").text
    assert 'route="/checkout"' in body
    assert 'route="unmatched"' in body
    assert 'route="/checkout/999"' not in body


def test_healthz_admits_when_there_is_no_database(client: TestClient) -> None:
    """The stand-in pool must be visible, or `make gate-w1` could pass on a NullPool."""
    assert client.get("/healthz").json() == {"status": "ok", "db": "absent"}


def test_db_leak_climbs_the_pool_gauge_and_never_gives_it_back(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F2: checked_out rises with every request and stays — the only signal the case has."""
    gauge = DB_POOL_CHECKED_OUT.labels(service=SERVICE)
    gauge.set(0)
    monkeypatch.setenv("FAULT", "db_leak")

    for _ in range(3):
        assert client.post("/checkout", json={"item_id": "sku-1"}).status_code == 200

    assert REGISTRY.get_sample_value("db_pool_checked_out", {"service": SERVICE}) == 3.0
    gauge.set(0)  # shared REGISTRY: do not leak F2's state into the next test


def test_inconclusive_fault_fails_without_a_usable_signature(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D5: errors that name no cause — the graph must not be handed something to blame."""
    monkeypatch.setenv("FAULT", "inconclusive")
    monkeypatch.setattr("random.random", lambda: 0.0)
    before = count("500")
    response = client.post("/checkout", json={"item_id": "sku-1"})
    assert response.status_code == 500
    assert count("500") == before + 1
