"""Chooses the conventional limits from unlimited pilot traffic.

    python -m riskgate.training.tune_limits --data data/raw/pilot --check data/raw/pilot-limited --out results/limits.json

Replays every client through token buckets with a grid of limits. Chosen is the
strictest setting that would refuse at most 0.5% of legitimate requests: the
lowest rate, then the smallest capacity. The login bucket is chosen in the same
way from login requests. All compared systems use the same limits.

The replay uses the Python copy of the token bucket. --check takes a run in
conventional mode and verifies that the copy decides like the gateway.
"""

import argparse
import gzip
import json
from collections import defaultdict
from pathlib import Path

from riskgate.traffic.manifest import ABUSIVE_AGENTS
from riskgate.training.simulate import Bucket

BUDGET = 0.005
RATES = (2, 2.5, 3, 3.5, 4, 5, 6, 8)
CAPACITIES = (10, 15, 20, 30, 40)
LOGIN_RATES = (0.05, 0.1, 0.2, 0.3, 0.5)
LOGIN_CAPACITIES = (5, 10, 15, 20)
MIN_AGREEMENT = 0.995


def read_lines(path: Path):
    with gzip.open(path, "rt") as file:
        for line in file:
            yield json.loads(line)


def is_login(event: dict) -> bool:
    return event["method"] == "POST" and event["tpl"] == "/login"


def refused(times: list[float], limit: tuple[float, float]) -> int:
    bucket = Bucket(limit)
    bucket._last = times[0]
    count = 0
    for time in times:
        if bucket.wait(time):
            count += 1
        else:
            bucket.tokens -= 1
    return count


def choose(clients: dict[str, list[float]], rates, capacities) -> tuple[dict, list[dict]]:
    total = sum(map(len, clients.values()))
    grid = []
    for rate in rates:
        for capacity in capacities:
            share = sum(refused(times, (capacity, rate)) for times in clients.values()) / total
            grid.append({"capacity": capacity, "rate": rate, "legitimate_refused": round(share, 5)})
    chosen = next((g for g in grid if g["legitimate_refused"] <= BUDGET), None)
    if chosen is None:
        raise SystemExit("No limit in the grid keeps the budget")
    return chosen, grid


def agreement(directory: Path) -> tuple[float, int]:
    """Share of the gateway's decisions that the Python copy repeats."""
    summary = json.loads((directory / "summary.json").read_text())
    base, login = (tuple(summary["limits"][name]) for name in ("base", "login"))
    clients = defaultdict(list)
    for event in read_lines(directory / "events.jsonl.gz"):
        clients[event["ip"]].append((int(event["ts"]) / 1000, is_login(event), event["decision"] == "allow"))
    same = total = 0
    for events in clients.values():
        events.sort(key=lambda e: e[0])
        buckets = Bucket(base), Bucket(login)
        for bucket in buckets:
            bucket._last = events[0][0]
        for time, uses_login, allowed in events:
            used = buckets if uses_login else buckets[:1]
            decision = not max(bucket.wait(time) for bucket in used)
            # Continue from the real decision, so that one difference stays one.
            for bucket in used:
                bucket.tokens = max(0.0, bucket.tokens - allowed)
            same += decision == allowed
            total += 1
    return same / total, total


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, required=True, help="a run of the pilot split in passthrough mode")
    parser.add_argument("--check", type=Path, required=True, help="a run in conventional mode")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    share, decisions = agreement(args.check)
    print(f"The Python bucket repeats {share:.3%} of {decisions} gateway decisions")
    if share < MIN_AGREEMENT:
        raise SystemExit("The Python bucket differs from the gateway; do not tune with it")

    manifest = json.loads((args.data / "manifest.json").read_text())
    legitimate = {e["ip"] for e in manifest["episodes"] if e["agent"] not in ABUSIVE_AGENTS}
    requests, logins = defaultdict(list), defaultdict(list)
    for event in read_lines(args.data / "events.jsonl.gz"):
        if event["ip"] in legitimate:
            time = int(event["ts"]) / 1000
            requests[event["ip"]].append(time)
            if is_login(event):
                logins[event["ip"]].append(time)
    for times in (*requests.values(), *logins.values()):
        times.sort()
    base, base_grid = choose(requests, RATES, CAPACITIES)
    login, login_grid = choose(logins, LOGIN_RATES, LOGIN_CAPACITIES)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({
        "budget": BUDGET, "base": base, "login": login, "seed": manifest["seed"],
        "legitimate": {"clients": len(requests), "requests": sum(map(len, requests.values())),
                       "logins": sum(map(len, logins.values()))},
        "python_bucket_agreement": {"share": round(share, 5), "decisions": decisions},
        "base_grid": base_grid, "login_grid": login_grid}, indent=1) + "\n")
    print(f"Base limit: {base}\nLogin limit: {login}")


if __name__ == "__main__":
    main()
