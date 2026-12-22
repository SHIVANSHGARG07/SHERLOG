"""Postgres access, with the pool gauges the eval depends on.

`db_pool_checked_out` is F2's *only* signal (design §5, case F2), so the pool is
instrumented from W1 — before there is a leak to find. Keeping the gauge honest today
is what makes the W5 leak case gradeable instead of retro-fitted.

When `DATABASE_URL` is unset (unit tests, a laptop) a `NullPool` stands in: it still
moves the gauges, because the *borrowing* is real even without a server. `make gate-w1`
asserts the cluster run reports `db: up`, so a NullPool can never be mistaken for a
working database in the evidence.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from psycopg import Connection
from psycopg_pool import ConnectionPool

from checkout_api.faults import Fault, current_fault
from checkout_api.metrics import DB_POOL_CHECKED_OUT, DB_POOL_SIZE, SERVICE

DEFAULT_POOL_SIZE = 5


class Database:
    """Either a real pool or an obvious stand-in. Never a silent one."""

    def __init__(self, url: str | None, size: int = DEFAULT_POOL_SIZE) -> None:
        self._url = url
        self._size = size
        self._pool: ConnectionPool[Any] | None = None
        if url:
            self._pool = ConnectionPool(url, min_size=1, max_size=size, open=True)
        # F2: connections borrowed and never given back. Held only so the garbage collector
        # does not close them for us and hide the leak.
        self._leaked: list[Connection[Any]] = []
        DB_POOL_SIZE.labels(service=SERVICE).set(size)

    @classmethod
    def from_env(cls) -> Database:
        raw = os.environ.get("POOL_SIZE", str(DEFAULT_POOL_SIZE))
        return cls(os.environ.get("DATABASE_URL") or None, size=int(raw))

    @property
    def available(self) -> bool:
        return self._pool is not None

    @contextmanager
    def acquire(self) -> Iterator[Connection[Any] | None]:
        """Borrow a connection. The gauge moves whether or not a server is behind it."""
        gauge = DB_POOL_CHECKED_OUT.labels(service=SERVICE)
        if current_fault() is Fault.DB_LEAK:
            # F2: every request takes a connection and never returns it. checked_out climbs
            # to the ceiling and stays; once the pool is empty, borrows time out and the
            # request fails as a 500. That is the whole fault — no deploy, no new sha.
            gauge.inc()
            if self._pool is not None:
                self._leaked.append(self._pool.getconn())
            yield None
            return

        gauge.inc()
        try:
            if self._pool is None:
                yield None
            else:
                with self._pool.connection() as conn:
                    yield conn
        finally:
            gauge.dec()

    def close(self) -> None:
        if self._pool is not None:
            self._pool.close()
