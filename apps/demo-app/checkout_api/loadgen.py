"""Traffic generator. An SLI over zero requests is a division by zero, not a metric.

Runs as a sidecar Deployment in `platform/` so `sli.rps` is non-zero before any fault is
injected — otherwise "Grafana went red" could mean "traffic started" rather than "the
deploy broke something".

Stdlib only: the image that runs the victim must not need the agent's dependency tree.
"""

from __future__ import annotations

import json
import os
import random
import time
import urllib.error
import urllib.request

TARGET = os.environ.get("TARGET", "http://localhost:8000")
INTERVAL_S = float(os.environ.get("INTERVAL_S", "0.2"))

# Codes that exist, so a healthy run has a mixed 200/400 profile and *no* 5xx. The 400s
# matter: they prove the SLI does not treat every non-200 as an incident.
GOOD_PROMOS = ["SAVE10", "FREESHIP", ""]
BAD_PROMOS = ["EXPIRED2024", "SUMMER"]
ITEMS = ["sku-1", "sku-2", "sku-3"]


def _post(payload: dict[str, object]) -> int:
    body = json.dumps(payload).encode()
    request = urllib.request.Request(
        f"{TARGET}/checkout",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return exc.code
    except urllib.error.URLError:
        return 0


def main() -> None:
    while True:
        roll = random.random()
        if roll < 0.30:
            promo: str | None = random.choice(BAD_PROMOS)  # exercises the 400 path
        else:
            promo = random.choice(GOOD_PROMOS) or None
        status = _post({"item_id": random.choice(ITEMS), "qty": 1, "promo_code": promo})
        print(f"loadgen status={status}", flush=True)
        time.sleep(INTERVAL_S)


if __name__ == "__main__":
    main()
