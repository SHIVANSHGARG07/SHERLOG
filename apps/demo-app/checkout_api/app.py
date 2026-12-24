"""checkout-api — the victim. Deliberately boring, deliberately instrumented.

It exists to be *broken* by W1's fault injector and then diagnosed by the agent, so its
job is to produce four independent, honest signals: RED metrics (Prometheus), JSON logs
with a stable fingerprint (Loki), pod/deploy state (Kubernetes), and a git sha
annotation tying a rollout to a behaviour change.

One middleware owns both outputs so a request can never appear in one and not the other.
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from psycopg import Connection
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from checkout_api import logs
from checkout_api.db import Database
from checkout_api.faults import UnknownPromo, maybe_ambiguous_failure, price_with_promo
from checkout_api.metrics import record_request

ITEMS: dict[str, int] = {"sku-1": 1999, "sku-2": 4999, "sku-3": 999}

# Route templates, not raw paths. High-cardinality labels are how a metrics backend dies,
# and `sli.error_rate` has to stay computable for a year.
ROUTE_LABELS: frozenset[str] = frozenset({"/checkout", "/healthz", "/items", "/metrics"})
UNMATCHED = "unmatched"


class CheckoutRequest(BaseModel):
    item_id: str = Field(min_length=1)
    qty: int = Field(default=1, ge=1, le=10)
    promo_code: str | None = None


class TelemetryMiddleware(BaseHTTPMiddleware):
    """Every request becomes one metric sample and one log line — including the 500s."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path == "/metrics":
            return await call_next(request)

        started = time.perf_counter()
        route = _route_of(request)

        try:
            response = await call_next(request)
        except Exception as exc:
            # Re-raised on purpose: FastAPI still has to turn this into a 500. We only
            # take the opportunity to record it while the traceback is alive.
            duration_ms = (time.perf_counter() - started) * 1000
            record_request(route, request.method, 500, duration_ms / 1000)
            logs.failure(route, request.method, duration_ms, exc)
            raise

        duration_ms = (time.perf_counter() - started) * 1000
        record_request(route, request.method, response.status_code, duration_ms / 1000)
        logs.access(route, request.method, response.status_code, duration_ms)
        return response


def _route_of(request: Request) -> str:
    path = request.url.path
    return path if path in ROUTE_LABELS else UNMATCHED


def _persist(conn: Connection[Any] | None, payload: CheckoutRequest, total: int) -> None:
    """One insert per order — the work that makes the pool observable."""
    if conn is None:
        return
    conn.execute(
        "INSERT INTO orders (item_id, qty, total_cents) VALUES (%s, %s, %s)",
        (payload.item_id, payload.qty, total),
    )


def create_app() -> FastAPI:
    app = FastAPI(title="checkout-api", version="0.1.0")
    database = Database.from_env()
    app.state.database = database
    app.add_middleware(TelemetryMiddleware)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        """`db` is asserted by `make gate-w1`: a NullPool must never pass as a database."""
        return {"status": "ok", "db": "up" if database.available else "absent"}

    @app.get("/items")
    def items() -> dict[str, int]:
        return ITEMS

    @app.post("/checkout")
    def checkout(payload: CheckoutRequest) -> dict[str, Any]:
        unit_price = ITEMS.get(payload.item_id)
        if unit_price is None:
            raise HTTPException(status_code=404, detail="unknown item")
        total = unit_price * payload.qty
        try:
            total, applied = price_with_promo(total, payload.promo_code)
        except UnknownPromo as exc:
            # 400, not 500: a client typo is not an incident, and F1 must be the *only*
            # thing that makes this service return 5xx.
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        maybe_ambiguous_failure()
        with database.acquire() as conn:
            _persist(conn, payload, total)
        return {
            "item_id": payload.item_id,
            "qty": payload.qty,
            "total_cents": total,
            "promo": applied,
        }

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(content=generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})

    return app


app = create_app()
