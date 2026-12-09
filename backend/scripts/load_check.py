"""Concurrent mock-AI verification load check against the running Compose API."""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from redis import Redis

from app.core.config import get_settings


def flow(index: int) -> dict[str, Any]:
    env = dict(os.environ)
    env["SMOKE_API_BASE_URL"] = "http://api:8000"
    env["SMOKE_MOCK_BANK_URL"] = "http://mock_bank:9000"
    started = time.perf_counter()
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            "import logging,runpy,sys; logging.getLogger('sqlalchemy.engine').disabled=True; "
            "sys.argv=['scripts/smoke_flow.py','happy']; "
            "runpy.run_path('scripts/smoke_flow.py',run_name='__main__')",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
        check=False,
    )
    elapsed = time.perf_counter() - started
    if completed.returncode:
        return {"flow": index, "seconds": round(elapsed, 3), "status": "failed"}
    try:
        result = json.loads(completed.stdout.strip().splitlines()[-1])
        return {
            "flow": index,
            "seconds": round(elapsed, 3),
            "status": result.get("outcome", "unknown"),
        }
    except (IndexError, json.JSONDecodeError):
        return {"flow": index, "seconds": round(elapsed, 3), "status": "invalid_output"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n", type=int, default=10, choices=range(1, 51))
    args = parser.parse_args()
    settings = get_settings()
    client = Redis.from_url(settings.redis_url)
    # Reset only the disposable loopback redemption limiter counters. This
    # leaves all application defaults intact and isolates this run from prior
    # local smoke failures.
    stale_limits = list(client.scan_iter("rate:launch-redeem:*"))
    if stale_limits:
        client.delete(*stale_limits)
    queue_names = ("ai", "default", "celery")
    before = {name: int(client.llen(name)) for name in queue_names}
    started = time.perf_counter()
    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.n) as pool:
        futures = [pool.submit(flow, i + 1) for i in range(args.n)]
        for future in as_completed(futures):
            results.append(future.result())
    elapsed = time.perf_counter() - started
    after = {name: int(client.llen(name)) for name in queue_names}
    client.close()
    times = sorted(float(row["seconds"]) for row in results)
    p50 = statistics.median(times) if times else 0.0
    p95 = times[min(len(times) - 1, max(0, math.ceil(len(times) * 0.95) - 1))] if times else 0.0
    failures = sum(row["status"] != "verified" for row in results)
    print(
        json.dumps(
            {
                "flows": sorted(results, key=lambda row: row["flow"]),
                "n": args.n,
                "elapsed_seconds": round(elapsed, 3),
                "p50_seconds": round(p50, 3),
                "p95_seconds": round(p95, 3),
                "failures": failures,
                "target_under_60_seconds_met": failures == 0 and p95 < 60.0,
                "celery_queue_lengths_before": before,
                "celery_queue_lengths_after": after,
                "model_performance": "mock AI only; this is not a real-model benchmark",
            },
            sort_keys=True,
        )
    )
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
