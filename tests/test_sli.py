"""PrometheusSliReader: a missing series is an error, never a silent zero."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from sherlog.remediation.approval import grant_approval
from sherlog.remediation.sli import PrometheusSliReader, SliReadError
from sherlog.remediation.verify import Outcome, execute_and_verify
from sherlog.schemas import ActionName, RemediationPlan, Risk, VerifySpec

AT = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


class FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return

    def json(self) -> dict[str, Any]:
        return self._payload


def series(value: str) -> dict[str, Any]:
    return {"status": "success", "data": {"result": [{"value": [1234.0, value]}]}}


def test_reads_the_instant_query_value_and_sends_the_exact_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_get(url: str, *, params: dict[str, str], timeout: float) -> FakeResponse:
        captured.update(url=url, params=params, timeout=timeout)
        return FakeResponse(series("0.0125"))

    monkeypatch.setattr(httpx, "get", fake_get)

    assert PrometheusSliReader("http://prom.local:9090/", timeout_s=5.0)("up") == 0.0125
    assert captured == {
        "url": "http://prom.local:9090/api/v1/query",
        "params": {"query": "up"},
        "timeout": 5.0,
    }


def test_an_empty_result_set_is_an_error_not_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    empty: dict[str, Any] = {"status": "success", "data": {"result": []}}
    monkeypatch.setattr(httpx, "get", lambda *_a, **_k: FakeResponse(empty))

    with pytest.raises(SliReadError, match="no usable series"):
        PrometheusSliReader()("up")


@pytest.mark.parametrize("raw", ["NaN", "Inf", "-Inf"])
def test_a_non_finite_value_cannot_pass_the_threshold(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setattr(httpx, "get", lambda *_a, **_k: FakeResponse(series(raw)))

    with pytest.raises(SliReadError, match="non-finite"):
        PrometheusSliReader()("up")


def test_a_transport_error_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "get", boom)

    with pytest.raises(SliReadError, match="failed"):
        PrometheusSliReader()("up")


def test_the_reader_drives_the_real_verify_loop_to_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    readings = iter(["0.05", "0.01"])

    def fake_get(*_args: Any, **_kwargs: Any) -> FakeResponse:
        return FakeResponse(series(next(readings)))

    monkeypatch.setattr(httpx, "get", fake_get)
    plan = RemediationPlan(
        action=ActionName.RESTART_PODS,
        args={"service": "checkout-api"},
        risk=Risk.LOW,
        expected_effect="pods restart and pick up a fresh connection pool",
        blast_radius="checkout-api pods only",
        verify=VerifySpec(query="err_ratio", threshold=0.02, duration_s=30),
    )
    approval = grant_approval(plan, approver="shivansh", at=AT)

    class Client:
        def __init__(self) -> None:
            self.calls = 0

        def apply(self, _action: ActionName, _args: dict[str, Any]) -> str:
            self.calls += 1
            return "restarted"

    client = Client()
    result = execute_and_verify(
        plan,
        approval,
        client,
        PrometheusSliReader(),
        interval_s=30.0,
        sleep=lambda _seconds: None,
    )

    assert result.outcome is Outcome.RECOVERED
    assert result.samples == (0.05, 0.01)
    assert client.calls == 1
