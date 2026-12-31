"""Runs clients against the complete system and keeps the run only if it is valid.

    python -m riskgate.evaluation.experiment --split train --seed 11 --shard 0/3 --system conventional --out DIR

Systems:

    passthrough   no limits
    conventional  base and login limits (S1)
    rules         limits follow the tiers set by the tuned rules (S2)
    ml            limits follow the tiers set by the model (S3)

The output directory receives the manifest, labels, events with checksum, and
summary.json. The program exits with 1 if a check fails; such a run must not be
used. Run scripts/check_clock.py before and after.
"""

import argparse
import asyncio
import json
import os
import platform
import subprocess
import sys
import threading
import urllib.request
import uuid
from contextlib import ExitStack
from pathlib import Path

from riskgate.config import BASE_CAPACITY, BASE_RATE, LOGIN_CAPACITY, LOGIN_RATE, connect_redis
from riskgate.evaluation.processes import GATEWAY, REDIS_PORT, ROOT, free_port, running, wait_for
from riskgate.traffic.manifest import SPLITS, Episode, build_manifest
from riskgate.traffic.runner import run
from riskgate.training import record as recorder

SERVICE = [sys.executable, "-m", "riskgate.service"]
SHOP = [sys.executable, "-m", "uvicorn", "riskgate.demo_api.app:app", "--no-access-log", "--log-level", "warning",
        "--timeout-keep-alive", "75", "--port"]
SYSTEMS = ("passthrough", "conventional", "rules", "ml")

# From the roadmap, task E2. The latency is measured by the clients, so it also
# contains the shop and the traffic generator.
MAX_LATENCY_P99_MS = 50
MAX_LAG_P99_MS = 100
MAX_TICK_SECONDS = 0.5

# What must not change any more once a tag exists (docs/riskgate/EVALUATION_PLAN.md)
AGENTS_FROZEN = ("agents-frozen-v1", (
    "riskgate/demo_api", "riskgate/traffic/agents_legit.py", "riskgate/traffic/agents_abuse.py",
    "riskgate/traffic/session.py", "riskgate/traffic/manifest.py"))
MODEL_FROZEN = ("model-frozen-v1", (
    "models", "riskgate/config.py", "riskgate/events.py", "riskgate/features.py", "riskgate/policy.py",
    "riskgate/scorers.py", "riskgate/service", "gateway/include", "gateway/src", "gateway/lua"))
NEEDS_FROZEN = {
    "pilot": (AGENTS_FROZEN,), "train": (AGENTS_FROZEN,), "validation": (AGENTS_FROZEN,),
    "test_a": (AGENTS_FROZEN, MODEL_FROZEN), "test_b": (AGENTS_FROZEN, MODEL_FROZEN),
    "closed_loop": (AGENTS_FROZEN, MODEL_FROZEN),
}


def check_frozen(split: str) -> None:
    for tag, files in NEEDS_FROZEN.get(split, ()):
        if subprocess.run(["git", "diff", "--quiet", tag, "--", *files], cwd=ROOT).returncode:
            sys.exit(f"The tag {tag} is missing, or one of these changed since: {', '.join(files)}")


def metrics(port: int, path: str) -> dict[str, float]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as response:
        lines = response.read().decode().splitlines()
    return {name: float(value) for name, value in (line.rsplit(" ", 1) for line in lines if line[0] != "#")}


def run_experiment(episodes: list[Episode], out: Path, *, seed: int, system: str, observe_only: bool = False) -> dict:
    """Returns the summary, which is also written to summary.json."""
    out = out.resolve()
    logs = out / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    prefix = f"rg:exp-{uuid.uuid4().hex[:8]}:"
    redis = connect_redis(REDIS_PORT)
    recorder.STREAM_KEY = f"{prefix}events"
    shop, gateway, service = free_port(), free_port(), free_port()
    common = {"REDIS_PORT": str(REDIS_PORT), "REDIS_PREFIX": prefix}
    scored = system in ("rules", "ml")
    stop = threading.Event()
    recorded: list[int] = []

    try:
        with ExitStack() as processes:
            processes.enter_context(running([*SHOP, shop], shop, "/status", log=logs / "shop.log"))
            processes.enter_context(running([GATEWAY], gateway, "/__gateway/health", {
                **common, "GATEWAY_PORT": str(gateway), "UPSTREAM_PORT": str(shop), "TRUSTED_PROXIES": "127.0.0.1",
                "GATEWAY_MODE": "adaptive" if scored else system, "BASE_CAPACITY": str(BASE_CAPACITY),
                "BASE_RATE": str(BASE_RATE), "LOGIN_CAPACITY": str(LOGIN_CAPACITY), "LOGIN_RATE": str(LOGIN_RATE),
            }, logs / "gateway.log"))
            if scored:
                processes.enter_context(running(SERVICE, service, "/health/ready", {
                    **common, "RISK_PORT": str(service), "SCORER": system,
                    "WRITE_TIERS": "false" if observe_only else "true"}, logs / "service.log"))
            thread = threading.Thread(target=lambda: recorded.append(
                recorder.record(redis, out / "events.jsonl.gz", stop, after="0-0")))
            thread.start()
            try:
                summary = asyncio.run(run(episodes, f"http://127.0.0.1:{gateway}", out, len(episodes), seed))
                wait_for(lambda: metrics(gateway, "/__gateway/metrics")["gateway_event_queue_size"] == 0, 30,
                         "the event queue to empty")
                if scored:
                    wait_for(lambda: metrics(service, "/metrics")["riskgate_events_total"] >= summary["requests"], 30,
                             "the risk service to catch up")
            finally:
                stop.set()
                thread.join(30)
            gate = metrics(gateway, "/__gateway/metrics")
            risk = metrics(service, "/metrics") if scored else {}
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
    }
    if scored:
        checks |= {
            f"tick below {MAX_TICK_SECONDS} s": risk["riskgate_last_tick_duration_seconds"] < MAX_TICK_SECONDS,
            "no malformed events or Redis errors": not (risk["riskgate_events_malformed_total"]
                                                        or risk["riskgate_redis_errors_total"]),
        }
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    summary = {
        "valid": all(checks.values()), "checks": checks, "system": system, "seed": seed, "git_commit": commit,
        "limits": {"base": [BASE_CAPACITY, BASE_RATE], "login": [LOGIN_CAPACITY, LOGIN_RATE]},
        "machine": {"kernel": platform.release(), "cpus": os.cpu_count(), "python": platform.python_version()},
        **summary,
        "last_tick_seconds": risk.get("riskgate_last_tick_duration_seconds"),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    return summary


def show(title: str, summary: dict) -> None:
    print(f"\n{title}: {'OK' if summary['valid'] else 'NOT OK'}, {summary['requests']} requests, "
          f"{summary['requests_per_second']}/s, latency p99 {summary['latency_ms']['p99']} ms, "
          f"generator lag p99 {summary['scheduling_lag_ms']['p99']} ms")
    for text, passed in summary["checks"].items():
        print(f"  {'ok    ' if passed else 'FAILED'} {text}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", choices=SPLITS, required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--shard", default="0/1", help="i/n: every n-th client, starting with client i")
    parser.add_argument("--system", choices=SYSTEMS, required=True)
    parser.add_argument("--seconds", type=float, help="length of an episode (default: as defined by the split)")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not GATEWAY.exists():
        sys.exit(f"{GATEWAY} is missing: build the project first")
    check_frozen(args.split)
    index, count = map(int, args.shard.split("/"))
    if not 0 <= index < count:
        parser.error("--shard must be i/n with 0 <= i < n")
    episodes = build_manifest(args.split, args.seed, seconds=args.seconds)[index::count]
    summary = run_experiment(episodes, args.out, seed=args.seed, system=args.system)
    show(f"{args.split} {args.shard}, {args.system}, {len(episodes)} clients", summary)
    sys.exit(0 if summary["valid"] else 1)


if __name__ == "__main__":
    main()
