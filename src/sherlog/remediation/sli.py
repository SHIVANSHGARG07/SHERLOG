"""Read the verify SLI from Prometheus for the post-execution check (R11).

A reader returns a float or raises `SliReadError`. An empty result set, a malformed
payload or a non-finite value is an error — not zero and not a pass: defaulting would
let "Prometheus had nothing to say" clear the verify threshold as if the incident had
recovered.
"""

from __future__ import annotations

import math
from typing import Any

import httpx

DEFAULT_PROM_URL = "http://127.0.0.1:9090"
DEFAULT_TIMEOUT_S = 10.0


class SliReadError(RuntimeError):
    """Prometheus could not answer the verify query."""


def _instant_query(base_url: str, query: str, timeout_s: float) -> Any:
    try:
        response = httpx.get(
            f"{base_url.rstrip('/')}/api/v1/query",
            params={"query": query},
            timeout=timeout_s,
        )
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise SliReadError(f"query {query!r} failed: {exc}") from exc


class PrometheusSliReader:
    """`SliReader` backed by Prometheus' instant query API."""

    def __init__(
        self,
        base_url: str = DEFAULT_PROM_URL,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self._base_url = base_url
        self._timeout_s = timeout_s

    def __call__(self, query: str) -> float:
        payload = _instant_query(self._base_url, query, self._timeout_s)
        try:
            raw = payload["data"]["result"][0]["value"][1]
            value = float(raw)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise SliReadError(f"query {query!r} returned no usable series: {exc}") from exc
        if not math.isfinite(value):
            raise SliReadError(f"query {query!r} returned a non-finite value {raw!r}")
        return value
