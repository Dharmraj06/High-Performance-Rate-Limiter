"""Measures the latency the gateway adds (hypothesis H3) and the capacity of the background.

    python -m riskgate.evaluation.load_test --out results/load/machine.json [--quick]

Vegeta sends GET requests at a constant rate from 1,000 client addresses over at
most 48 connections. Compared are:

    direct        vegeta to the API, without a gateway
    passthrough   gateway without limits, events recorded
    conventional  one token bucket per client in Redis
    rules, ml     also reads the tier; the risk service scores all clients

First the highest rate that conventional limits sustain is searched. Then every
system runs at 50% and 70% of it, in shuffled order, several times.

The base limit is raised so that every request is admitted, and the risk service
only observes: 1,000 clients sending the same request look abusive, and refused
requests would be faster than admitted ones. The work per request is the same.

Everything runs on one machine and competes for its processors. Run
scripts/check_clock.py first, and nothing else at the same time.
"""

import argparse
import contextlib
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from riskgate.config import connect_redis
from riskgate.evaluation.experiment import SERVICE, metrics
from riskgate.evaluation.processes import GATEWAY, REDIS_PORT, ROOT, free_port, running, wait_for

VEGETA = ROOT / ".tools/vegeta"
UPSTREAM = GATEWAY.with_name("load_test_upstream")
SYSTEMS = ("direct", "passthrough", "conventional", "rules", "ml")
CLIENTS = 1000
CONNECTIONS = 48  # below the gateway's 64 worker threads
GATEWAY_THREADS = 64
SHARES = (0.5, 0.7)

# A rate is sustained if vegeta kept it up, every request succeeded, and:
MAX_P99_MS = 50
MIN_RATE_KEPT = 0.98

# H3: added by the adaptive gateway (ml) to conventional limits, at 50% of the maximum
H3_MAX_ADDED_MS = {"p50": 1, "p99": 5}


@contextlib.contextmanager
def system(name: str, logs: Path):
    """Starts a system; yields the port to load and a function that reads its counters."""
    prefix = f"rg:load-{uuid.uuid4().hex[:8]}:"
    redis = connect_redis(REDIS_PORT)
    upstream, gateway, service = free_port(), free_port(), free_port()
    common = {"REDIS_PORT": str(REDIS_PORT), "REDIS_PREFIX": prefix}
    scored = name in ("rules", "ml")

    def counters() -> dict[str, float]:
        if name == "direct":
            return {}
        return metrics(gateway, "/__gateway/metrics") | (metrics(service, "/metrics") if scored else {})

    try:
        with contextlib.ExitStack() as processes:
            processes.enter_context(running([UPSTREAM, upstream], upstream, "/", log=logs / "upstream.log"))
            if name != "direct":
                processes.enter_context(running([GATEWAY], gateway, "/__gateway/health", {
                    **common, "GATEWAY_PORT": str(gateway), "UPSTREAM_PORT": str(upstream),
                    "TRUSTED_PROXIES": "127.0.0.1", "WORKER_THREADS": str(GATEWAY_THREADS),
                    "GATEWAY_MODE": "adaptive" if scored else name, "BASE_CAPACITY": "100000", "BASE_RATE": "100000",
                }, logs / "gateway.log"))
            if scored:
                processes.enter_context(running(SERVICE, service, "/health/ready", {
                    **common, "RISK_PORT": str(service), "SCORER": name, "WRITE_TIERS": "false"},
                    logs / "service.log"))
            yield upstream if name == "direct" else gateway, counters
    finally:
        for key in redis.scan_iter(f"{prefix}*", count=1000):
            redis.delete(key)


def attack(port: int, rate: int, seconds: float) -> dict:
    """One vegeta run. Latencies in ms, as seen by the client."""
    targets = "".join(f"GET http://127.0.0.1:{port}/products/{i % 200 + 1}\nX-Forwarded-For: 10.1.{i // 250}.{i % 250 + 1}\n\n"
                      for i in range(CLIENTS))
    result = subprocess.run(
        [VEGETA, "attack", f"-rate={rate}", f"-duration={seconds}s", f"-connections={CONNECTIONS}",
         f"-workers={CONNECTIONS}", f"-max-workers={CONNECTIONS}", "-timeout=5s", "-max-body=0"],
        input=targets.encode(), capture_output=True, check=True)
    report = json.loads(subprocess.run([VEGETA, "report", "-type=json"], input=result.stdout, capture_output=True,
                                       check=True).stdout)
    return {
        "rate": rate, "rate_sent": round(report["rate"], 1), "requests": report["requests"], "success": report["success"],
        "statuses": report["status_codes"],
        "latency_ms": {name: round(report["latencies"][key] / 1e6, 3)
                       for name, key in (("p50", "50th"), ("p95", "95th"), ("p99", "99th"), ("max", "max"))},
    }


def sustained(run: dict) -> bool:
    return (run["success"] == 1 and run["rate_sent"] >= MIN_RATE_KEPT * run["rate"]
            and run["latency_ms"]["p99"] <= MAX_P99_MS)


def find_maximum(port: int, seconds: float, start: int = 1000) -> tuple[int, list[dict]]:
    """Doubles the rate until it fails, then narrows the limit down to about 5%."""
    runs = []

    def works(rate: int) -> bool:
        runs.append(attack(port, rate, seconds))
        return sustained(runs[-1])

    low, high = 0, start
    while works(high):
        low, high = high, high * 2
    while high - low > 0.05 * high:
        middle = (low + high) // 2 // 50 * 50
        if middle == low:
            break
        low, high = (middle, high) if works(middle) else (low, middle)
    return low, runs


def settled(counters) -> dict[str, float]:
    """The counters once every request has its event, sent or dropped."""
    def complete():
        values = counters()
        events = values.get("gateway_events_published_total", 0) + values.get("gateway_events_dropped_total", 0)
        return (values or {"none": 0}) if events == values.get("gateway_requests_allowed_total", 0) else None

    return wait_for(complete, 10, "every event to be sent")


def measure(name: str, rate: int, seconds: float, logs: Path) -> dict:
    with system(name, logs) as (port, counters):
        attack(port, max(100, rate // 4), 2)  # opens connections, loads the script, meets every client
        before, lags, done = settled(counters), [], threading.Event()

        def watch() -> None:
            while not done.wait(1):
                lags.append(counters().get("riskgate_lag_seconds", 0.0))

        watcher = threading.Thread(target=watch)
        if name in ("rules", "ml"):
            watcher.start()
        run = attack(port, rate, seconds)
        done.set()
        if watcher.ident:
            watcher.join()
        after = settled(counters)
    changes = {key: after[key] - before[key] for key in (
        "gateway_events_published_total", "gateway_events_dropped_total", "gateway_limiter_fallback_total") if key in after}
    if lags:
        changes |= {"risk_service_max_lag_seconds": max(lags),
                    "risk_service_tick_seconds": after["riskgate_last_tick_duration_seconds"]}
    return {"system": name, **run, "sustained": sustained(run), **changes}


def summarise(runs: list[dict]) -> dict:
    """Median, lowest and highest over the repeats."""
    summary: dict = {}
    for share in SHARES:
        for name in SYSTEMS:
            group = [r for r in runs if r["share"] == share and r["system"] == name]
            summary.setdefault(str(share), {})[name] = {
                "sustained": sum(r["sustained"] for r in group), "repeats": len(group),
                **{p: {"median": statistics.median(values), "range": [min(values), max(values)]}
                   for p in ("p50", "p95", "p99") if (values := [r["latency_ms"][p] for r in group])}}
    return summary


def h3(summary: dict) -> dict:
    half = summary[str(SHARES[0])]
    added = {p: round(half["ml"][p]["median"] - half["conventional"][p]["median"], 3) for p in H3_MAX_ADDED_MS}
    stable = all(half[name]["sustained"] == half[name]["repeats"] for name in ("ml", "conventional"))
    return {"added_ms": added, "supported": stable and all(added[p] <= limit for p, limit in H3_MAX_ADDED_MS.items())}


def background_capacity(quick: bool) -> dict:
    """Time of one scoring tick by number of clients, and events read per second."""
    from riskgate.events import Event
    from riskgate.model_io import load_model
    from riskgate.policy import Policy
    from riskgate.service.engine import Engine

    model = load_model(ROOT / "models/current")
    ticks = {}
    now = 1_800_000_000_000
    events_per_second = 0.0
    for clients in (100, 1000) if quick else (100, 1000, 10_000):
        engine = Engine(model.scorer, Policy(model.throttle_at, model.restrict_at))
        log = [Event(now + 300 * i, f"c{c}", "GET", "/products/{id}", f"{(c * i) % 97:x}", i, 200, True)
               for i in range(30) for c in range(clients)]
        started = time.perf_counter()
        for event in log:
            engine.add(event)
        events_per_second = len(log) / (time.perf_counter() - started)
        times = []
        for i in range(5):
            started = time.perf_counter()
            result = engine.tick(now + 10_000 + 2000 * i)
            times.append(time.perf_counter() - started)
        if len(result.clients) != clients:
            raise RuntimeError("Not every client was scored")
        ticks[str(clients)] = round(statistics.median(times), 4)
    return {"tick_seconds_by_clients": ticks, "events_added_per_second": round(events_per_second)}


def machine() -> dict:
    model = next((line.split(":")[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                  if line.startswith("model name")), "unknown")
    memory = int(Path("/proc/meminfo").read_text().split()[1]) / 2**20
    return {"processor": model, "cpus": os.cpu_count(), "memory_gb": round(memory, 1), "kernel": platform.release(),
            "shared_github_runner": os.environ.get("GITHUB_ACTIONS") == "true"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--quick", action="store_true", help="about a minute; only to check that it works")
    args = parser.parse_args()
    for file in (VEGETA, UPSTREAM, GATEWAY):
        if not file.exists():
            sys.exit(f"{file} is missing: run scripts/setup.sh and build the project")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    logs = args.out.with_suffix(".logs")
    logs.mkdir(exist_ok=True)
    seconds, repeats, search_seconds = (2, 1, 1) if args.quick else (30, 3, 8)

    with system("conventional", logs) as (port, _):
        attack(port, 500, 2)
        maximum, search = find_maximum(port, search_seconds)
    print(f"Conventional limits sustain {maximum} requests/s")
    if not maximum:
        sys.exit("Not even the lowest rate was sustained")

    order = [(repeat, share, name) for repeat in range(repeats) for share in SHARES for name in SYSTEMS]
    random.Random(1).shuffle(order)
    runs = []
    for repeat, share, name in order:
        runs.append({"share": share, "repeat": repeat, **measure(name, round(share * maximum), seconds, logs)})
    summary = summarise(runs)
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    report = {
        "git_commit": commit, "quick": args.quick, "machine": machine(),
        "setup": {"connections": CONNECTIONS, "gateway_threads": GATEWAY_THREADS, "clients": CLIENTS,
                  "seconds": seconds, "repeats": repeats, "response_bytes": 100},
        "maximum_conventional": maximum, "summary": summary, "h3": h3(summary),
        "background": background_capacity(args.quick), "runs": runs, "search": search,
    }
    args.out.write_text(json.dumps(report, indent=1) + "\n")
    for share, systems in summary.items():
        print(f"\nAt {float(share):.0%} of the maximum: median ms (sustained runs)")
        for name, s in systems.items():
            print(f"  {name:13} p50 {s['p50']['median']:7.3f}  p95 {s['p95']['median']:7.3f}  p99 {s['p99']['median']:7.3f}"
                  f"  ({s['sustained']}/{s['repeats']})")
    dropped = sum(r.get("gateway_events_dropped_total", 0) for r in runs)
    print(f"\nEvents dropped: {dropped:.0f}\nBackground: {report['background']}\nH3: {report['h3']}")


if __name__ == "__main__":
    main()
