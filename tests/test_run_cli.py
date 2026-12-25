"""python -m sherlog.run: read-only until the human types the approved hash."""

from __future__ import annotations

from typing import Any

import pytest

from sherlog.graph.nodes import HypothesisBatch
from sherlog.llm.base import ScriptedBackend
from sherlog.pipeline import investigate
from sherlog.run import main
from sherlog.schemas import ActionName, Category, HypothesisDraft


class SpyClient:
    def __init__(self) -> None:
        self.calls: list[tuple[ActionName, dict[str, Any]]] = []

    def apply(self, action: ActionName, args: dict[str, Any]) -> str:
        self.calls.append((action, args))
        return "ok"


class ScriptedSli:
    def __init__(self, values: list[float]) -> None:
        self._values = list(values)
        self.queries: list[str] = []

    def __call__(self, query: str) -> float:
        self.queries.append(query)
        return self._values.pop(0)


def batch(*categories: Category) -> HypothesisBatch:
    return HypothesisBatch(
        drafts=[
            HypothesisDraft(
                statement=f"Hypothesis {i} points at {c.value} as the cause",
                category=c,
            )
            for i, c in enumerate(categories, start=1)
        ]
    )


def f1_backend() -> ScriptedBackend:
    return ScriptedBackend(
        [batch(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.DEPENDENCY)]
    )


def d5_backend() -> ScriptedBackend:
    return ScriptedBackend(
        [batch(Category.BAD_DEPLOY, Category.RESOURCE_LEAK, Category.INFRA, Category.DEPENDENCY)]
    )


def f1_hash() -> str:
    return investigate("f1", f1_backend()).plan.payload_hash()


def d5_hash() -> str:
    return investigate("d5", d5_backend()).plan.payload_hash()


def test_without_approval_it_prints_the_frozen_payload_and_executes_nothing() -> None:
    lines: list[str] = []
    client = SpyClient()
    sli = ScriptedSli([])

    rc = main(
        ["f1"],
        backend=f1_backend(),
        client=client,
        read_sli=sli,
        sleep=lambda _seconds: None,
        out=lines.append,
    )

    text = "\n".join(lines)
    assert rc == 0
    assert f"payload hash: {f1_hash()}" in text
    assert "action: rollout_undo" in text
    assert "approval required" in text
    assert client.calls == []
    assert sli.queries == []


def test_a_wrong_hash_is_refused_before_any_client_or_sli_call() -> None:
    lines: list[str] = []
    client = SpyClient()
    sli = ScriptedSli([])

    rc = main(
        ["f1", "--approve", "not-the-approved-hash"],
        backend=f1_backend(),
        client=client,
        read_sli=sli,
        sleep=lambda _seconds: None,
        out=lines.append,
    )

    assert rc == 1
    assert "FAIL: hash does not match" in "\n".join(lines)
    assert client.calls == []
    assert sli.queries == []


def test_approving_the_hash_executes_and_verifies_recovery() -> None:
    lines: list[str] = []
    client = SpyClient()
    sli = ScriptedSli([0.01, 0.005])

    rc = main(
        ["f1", "--approve", f1_hash(), "--approver", "shivansh", "--interval", "300"],
        backend=f1_backend(),
        client=client,
        read_sli=sli,
        sleep=lambda _seconds: None,
        out=lines.append,
    )

    text = "\n".join(lines)
    assert rc == 0
    assert client.calls == [
        (ActionName.ROLLOUT_UNDO, {"service": "checkout-api", "to_revision": 15})
    ]
    assert len(sli.queries) == 2
    assert "outcome: recovered" in text


def test_abstain_escalates_and_never_touches_the_client() -> None:
    lines: list[str] = []
    client = SpyClient()
    sli = ScriptedSli([])

    rc = main(
        ["d5", "--approve", d5_hash()],
        backend=d5_backend(),
        client=client,
        read_sli=sli,
        sleep=lambda _seconds: None,
        out=lines.append,
    )

    text = "\n".join(lines)
    assert rc == 0
    assert "abstained=True" in text
    assert "action: escalate" in text
    assert "outcome: escalated" in text
    assert client.calls == []
    assert sli.queries == []


def test_no_backend_configured_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SHERLOG_MODEL_BASE_URL", raising=False)
    monkeypatch.delenv("SHERLOG_MODEL_NAME", raising=False)
    lines: list[str] = []

    rc = main(["f1"], out=lines.append)

    assert rc == 1
    assert "no model backend configured" in "\n".join(lines)


def test_an_unknown_fixture_fails_loudly() -> None:
    lines: list[str] = []

    rc = main(["nope"], backend=f1_backend(), out=lines.append)

    assert rc == 1
    assert "no recorded fixture" in "\n".join(lines)
