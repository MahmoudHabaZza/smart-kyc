"""Concurrent mock-AI verification load check against the running Compose API."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from redis import Redis

from app.core.config import get_settings


def failure_detail(completed: subprocess.CompletedProcess[str]) -> dict[str, str]:
    """Reduce child output to safe diagnostic categories, never raw text."""
    output = f"{completed.stdout}\n{completed.stderr}"
    lines = output.splitlines()
    stage_line = next((line for line in reversed(lines) if line.startswith("load_stage=")), "")
    exception_line = next(
        (line.strip() for line in reversed(lines) if re.search(r"\b[A-Za-z]+Error:\s*", line)),
        "",
    )
    match = re.search(r"\b([A-Za-z][A-Za-z0-9_]*(?:Error|Exception)):\s*(.*)", exception_line)
    exception_class = match.group(1) if match else "ChildProcessFailure"
    message = match.group(2) if match else ""
    stage_match = re.search(r"waiting for ([a-zA-Z0-9 _-]{1,64})", message, re.IGNORECASE)
    stage = stage_match.group(1).strip() if stage_match else stage_line.removeprefix("load_stage=")
    if not stage:
        stage = "flow_or_setup"
    status_match = re.search(r"failed: (\d{3})", message)
    if status_match is None:
        status_match = re.search(r":http=(\d{3})", stage_line)
    code_match = re.search(r'"code"\s*:\s*"([A-Z][A-Z0-9_]{1,63})"', message)
    return {
        "exception_class": exception_class,
        "stage": stage,
        "http_status": status_match.group(1) if status_match else "none",
        "error_code": code_match.group(1) if code_match else "none",
    }


def flow(index: int) -> dict[str, Any]:
    env = dict(os.environ)
    env["SMOKE_API_BASE_URL"] = "http://api:8000"
    env["SMOKE_MOCK_BANK_URL"] = "http://mock_bank:9000"
    env["LOAD_CHECK"] = "1"
    # Each full flow needs a distinct fake identity so the legitimate
    # per-national-ID abuse counter does not reject concurrent load fixtures.
    env["SMOKE_NATIONAL_ID"] = f"295050101{index:03d}10"
    started = time.perf_counter()
    command = [
        sys.executable,
        "-c",
        "import logging,runpy,sys; logging.getLogger('sqlalchemy.engine').disabled=True; "
        "sys.argv=['scripts/smoke_flow.py','happy']; "
        "runpy.run_path('scripts/smoke_flow.py',run_name='__main__')",
    ]
    child = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env
    )
    try:
        stdout, stderr = child.communicate(timeout=120)
    except subprocess.TimeoutExpired as exc:
        child.kill()
        stdout, stderr = child.communicate()
        partial_stdout = exc.stdout or ""
        partial_stderr = exc.stderr or ""
        if isinstance(partial_stdout, bytes):
            partial_stdout = partial_stdout.decode(errors="replace")
        if isinstance(partial_stderr, bytes):
            partial_stderr = partial_stderr.decode(errors="replace")
        completed = subprocess.CompletedProcess(
            command,
            child.returncode,
            stdout=partial_stdout + stdout,
            stderr=partial_stderr + stderr,
        )
        return {
            "flow": index,
            "seconds": round(time.perf_counter() - started, 3),
            "status": "failed",
            "failure": failure_detail(completed),
        }
    completed = subprocess.CompletedProcess(command, child.returncode, stdout, stderr)
    elapsed = time.perf_counter() - started
    if completed.returncode:
        return {
            "flow": index,
            "seconds": round(elapsed, 3),
            "status": "failed",
            "failure": failure_detail(completed),
        }
    try:
        result = json.loads(completed.stdout.strip().splitlines()[-1])
        return {
            "flow": index,
            "seconds": round(elapsed, 3),
            "status": result.get("outcome", "unknown"),
        }
    except (IndexError, json.JSONDecodeError):
        return {
            "flow": index,
            "seconds": round(elapsed, 3),
            "status": "failed",
            "failure": {
                "exception_class": "InvalidChildOutput",
                "stage": "flow_output",
                "http_status": "none",
                "error_code": "none",
            },
        }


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
    failure_counts: dict[str, int] = {}
    for row in results:
        if row["status"] != "verified":
            failure = row.get("failure", {})
            category = (
                f"{failure.get('stage', 'unknown')}:{failure.get('exception_class', 'unknown')}"
            )
            failure_counts[category] = failure_counts.get(category, 0) + 1
    first_failure = next(
        (
            row
            for row in sorted(results, key=lambda item: item["flow"])
            if row["status"] != "verified"
        ),
        None,
    )
    print(
        json.dumps(
            {
                "flows": sorted(results, key=lambda row: row["flow"]),
                "n": args.n,
                "elapsed_seconds": round(elapsed, 3),
                "p50_seconds": round(p50, 3),
                "p95_seconds": round(p95, 3),
                "failures": failures,
                "failure_breakdown": failure_counts,
                "first_failure": first_failure,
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
