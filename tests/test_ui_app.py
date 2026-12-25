"""W6 Streamlit approval screen — renders the frozen payload, refuses a wrong hash."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest

from sherlog.graph.nodes import HypothesisBatch
from sherlog.llm.base import ScriptedBackend
from sherlog.pipeline import investigate
from sherlog.schemas import Category, HypothesisDraft

APP = str(Path(__file__).resolve().parents[1] / "ui" / "approval_app.py")

DRAFTS = {
    "drafts": [
        {"statement": "the last deploy broke the promo code path", "category": "bad_deploy"},
        {"statement": "the connection pool is exhausted by a leak", "category": "resource_leak"},
        {"statement": "the database is unreachable from the app", "category": "dependency"},
    ]
}


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        payload: dict[str, Any] = {
            "choices": [{"message": {"content": json.dumps(DRAFTS)}}],
            "usage": {"total_tokens": 100},
        }
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: Any) -> None:
        return


@pytest.fixture
def model_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    monkeypatch.setenv("SHERLOG_MODEL_BASE_URL", f"http://127.0.0.1:{port}/v1")
    monkeypatch.setenv("SHERLOG_MODEL_API_KEY", "test-key")
    monkeypatch.setenv("SHERLOG_MODEL_NAME", "fake-model")
    yield
    server.shutdown()


def expected_f1_hash() -> str:
    backend = ScriptedBackend(
        [
            HypothesisBatch(
                drafts=[
                    HypothesisDraft(
                        statement="the last deploy broke the promo code path",
                        category=Category.BAD_DEPLOY,
                    ),
                    HypothesisDraft(
                        statement="the connection pool is exhausted by a leak",
                        category=Category.RESOURCE_LEAK,
                    ),
                    HypothesisDraft(
                        statement="the database is unreachable from the app",
                        category=Category.DEPENDENCY,
                    ),
                ]
            )
        ]
    )
    return investigate("f1", backend).plan.payload_hash()


def test_the_screen_starts_with_a_fixture_picker() -> None:
    at = AppTest.from_file(APP).run()

    assert not at.exception
    assert at.title[0].value == "Sherlog — approval gate"
    assert at.selectbox(key="fixture").value == "f1"


def test_without_a_model_backend_it_shows_a_loud_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SHERLOG_MODEL_BASE_URL", raising=False)
    monkeypatch.delenv("SHERLOG_MODEL_NAME", raising=False)
    at = AppTest.from_file(APP).run()

    at.button(key="investigate").click().run()

    assert any("no model backend configured" in e.value for e in at.error)


@pytest.mark.usefixtures("model_server")
def test_it_renders_the_frozen_payload_and_refuses_a_wrong_hash() -> None:
    at = AppTest.from_file(APP).run()

    at.button(key="investigate").click().run()

    assert not at.exception
    assert at.code[0].value == expected_f1_hash()
    assert any("rollout_undo" in m.value for m in at.markdown)

    at.text_input(key="approved_hash").set_value("wrong-hash")
    at.button(key="approve").click().run()

    assert any("hash does not match the frozen payload" in e.value for e in at.error)
