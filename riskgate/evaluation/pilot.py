"""Finds out how many parallel clients a machine can handle without distorting timing.

    python -m riskgate.evaluation.pilot --clients 200 400 --out .scratch/pilot

Runs the whole system: shop, gateway, recorder, traffic, and the risk service in
observe-only mode, so that its load is included but no client is tightened. The
output is a technical report, not a dataset; the recorded traffic is deleted.
Run scripts/check_clock.py first. Exits with 1 if any limit is exceeded.
"""

import argparse
import asyncio
import json
import os
import platform
import sys
import tempfile
import threading
import urllib.request
import uuid
from pathlib import Path

from riskgate.config import connect_redis
from riskgate.evaluation.demo import SERVICE, SHOP
from riskgate.evaluation.processes import GATEWAY, REDIS_PORT, free_port, running, wait_for
from riskgate.traffic.manifest import build_manifest
from riskgate.traffic.runner import run
from riskgate.training import record as recorder

# From the roadmap, task E2. The latency is measured by the clients, so it also
# contains the shop and the traffic generator.
MAX_LATENCY_P99_MS = 50
MAX_LAG_P99_MS = 100
MAX_TICK_SECONDS = 0.5


def metrics(port: int, path: str) -> dict[str, float]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as response:
        lines = response.read().decode().splitlines()
    return {name: float(value) for name, value in (line.rsplit(" ", 1) for line in lines if line[0] != "#")}


def measure(clients: int, seconds: float, seed: int, logs: Path) -> dict:
    prefix = f"rg:pilot-{uuid.uuid4().hex[:8]}:"
    redis = connect_redis(REDIS_PORT)
    recorder.STREAM_KEY = f"{prefix}events"
    shop, gateway, service = free_port(), free_port(), free_port()
    common = {"REDIS_PORT": str(REDIS_PORT), "REDIS_PREFIX": prefix}
    episodes = build_manifest("bootstrap", seed, legit=clients - clients // 4, abusive=clients // 4, seconds=seconds)
    stop = threading.Event()
    recorded: list[int] = []

    try:
        with (tempfile.TemporaryDirectory(dir=logs) as directory,
              running([*SHOP, shop], shop, "/status", log=logs / "shop.log"),
              running([GATEWAY], gateway, "/__gateway/health", {
                  **common, "GATEWAY_PORT": str(gateway), "UPSTREAM_PORT": str(shop), "TRUSTED_PROXIES": "127.0.0.1",
                  "GATEWAY_MODE": "adaptive"}, logs / "gateway.log"),
              running(SERVICE, service, "/health/live", {**common, "RISK_PORT": str(service), "WRITE_TIERS": "false"},
                      logs / "service.log")):
            out = Path(directory)
            thread = threading.Thread(target=lambda: recorded.append(
                recorder.record(redis, out / "events.jsonl.gz", stop, after="0-0")))
            thread.start()
            try:
                summary = asyncio.run(run(episodes, f"http://127.0.0.1:{gateway}", out, clients, seed))
                wait_for(lambda: metrics(gateway, "/__gateway/metrics")["gateway_event_queue_size"] == 0, 30,
                         "the event queue to empty")
                wait_for(lambda: metrics(service, "/metrics")["riskgate_events_total"] >= summary["requests"], 30,
                         "the risk service to catch up")
            finally:
                stop.set()
                thread.join(30)
            gate, risk = metrics(gateway, "/__gateway/metrics"), metrics(service, "/metrics")
    finally:
        for key in redis.scan_iter(f"{prefix}*"):
            redis.delete(key)

    checks = {
        "no wall clock steps": not summary["wall_clock_steps_s"],
        "every request answered and labelled": not summary["without_response"] and not summary["without_label"],
        "every request recorded": recorded == [summary["requests"]],
        "no dropped events": gate["gateway_events_dropped_total"] == 0,
        "no Redis fallback": gate["gateway_limiter_fallback_total"] == 0,
        "no upstream errors": gate["gateway_upstream_errors_total"] == 0,
        f"latency p99 below {MAX_LATENCY_P99_MS} ms": summary["latency_ms"]["p99"] < MAX_LATENCY_P99_MS,
        f"generator lag p99 below {MAX_LAG_P99_MS} ms": summary["scheduling_lag_ms"]["p99"] < MAX_LAG_P99_MS,
        f"tick below {MAX_TICK_SECONDS} s": risk["riskgate_last_tick_duration_seconds"] < MAX_TICK_SECONDS,
    }
    return {"clients": clients, "passed": all(checks.values()), "checks": checks, "traffic": summary,
            "last_tick_seconds": risk["riskgate_last_tick_duration_seconds"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--clients", type=int, nargs="+", default=[200, 400])
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--seed", type=int, default=100)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not GATEWAY.exists():
        sys.exit(f"{GATEWAY} is missing: build the project first")

    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out.resolve()
    report = {"machine": {"kernel": platform.release(), "cpus": os.cpu_count(), "python": platform.python_version()},
              "runs": [measure(clients, args.seconds, args.seed, out) for clients in args.clients]}
    (out / "pilot.json").write_text(json.dumps(report, indent=1) + "\n")
    for result in report["runs"]:
        traffic = result["traffic"]
        print(f"\n{result['clients']} clients: {'OK' if result['passed'] else 'NOT OK'}, "
              f"{traffic['requests_per_second']} requests/s, latency p99 {traffic['latency_ms']['p99']} ms, "
              f"generator lag p99 {traffic['scheduling_lag_ms']['p99']} ms")
        for text, passed in result["checks"].items():
            print(f"  {'ok    ' if passed else 'FAILED'} {text}")
    sys.exit(0 if all(r["passed"] for r in report["runs"]) else 1)


if __name__ == "__main__":
    main()
