"""The app's public metric surface — design §8.2, frozen before W1 code existed.

Every name here is referenced by a Prometheus query, an eval case, or a W2 MCP tool.
Renaming one is a design change, not a refactor, which is why the names live in one
module and `tests/test_demo_app.py` fails if one disappears.

What this app deliberately does *not* emit: cpu, memory, pod state, deploy history.
Those come from cAdvisor, kube-state-metrics and the Kubernetes API — an app that
reports its own CPU is an app guessing.
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

SERVICE = "checkout-api"

# Low-cardinality only. Prometheus attaches pod, namespace and version at scrape time
# (design §8.2 rule 2), so the app must not label by them.
REQUESTS_TOTAL = Counter(
    "http_requests_total",
    "HTTP requests by route template, method and status. Feeds sli.error_rate and sli.rps.",
    ["service", "route", "method", "status"],
)

REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "Request latency by route template. Feeds sli.latency_p99_ms.",
    ["service", "route"],
)

DB_POOL_CHECKED_OUT = Gauge(
    "db_pool_checked_out",
    "Connections currently borrowed from the pool. F2's only signal, so it ships in W1.",
    ["service"],
)

DB_POOL_SIZE = Gauge(
    "db_pool_size",
    "Configured pool ceiling. Paired with db_pool_checked_out for saturation.",
    ["service"],
)


def record_request(route: str, method: str, status: int, duration_s: float) -> None:
    """One place that writes the request metrics, so route/status labels cannot drift."""
    REQUESTS_TOTAL.labels(service=SERVICE, route=route, method=method, status=str(status)).inc()
    REQUEST_DURATION.labels(service=SERVICE, route=route).observe(duration_s)


# The contract as data. Tests assert these are actually emitted; `make gate-w1` asserts
# they are actually scrapeable from outside the pod.
CONTRACT_METRICS: frozenset[str] = frozenset(
    {
        "http_requests_total",
        "http_request_duration_seconds",
        "db_pool_checked_out",
        "db_pool_size",
    }
)
