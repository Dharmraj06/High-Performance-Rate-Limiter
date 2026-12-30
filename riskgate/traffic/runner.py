"""Runs the clients of a split against the gateway and records the labels.

    python -m riskgate.traffic.runner --split bootstrap --seed 1 --out data/raw/bootstrap

Each client has its own address, sent as X-Forwarded-For, so the gateway must
trust the machine this runs on (TRUSTED_PROXIES=127.0.0.1). Labels are written
to a separate file, keyed by the X-Request-Id the gateway returns. They never
reach the gateway or the event stream.
"""

import argparse
import asyncio
import collections
import gzip
import json
import math
import random
import time
from pathlib import Path

import aiohttp
from yarl import URL

from riskgate.config import BASE_RATE
from riskgate.traffic.agents_abuse import ABUSE_AGENTS
from riskgate.traffic.agents_legit import LEGIT_AGENTS
from riskgate.traffic.manifest import SPLITS, Episode, build_manifest
from riskgate.traffic.session import EpisodeOver, OnWake, Reply, Request, Send, Session

AGENTS = LEGIT_AGENTS | ABUSE_AGENTS

# Connections are shared by all clients. Each one occupies a gateway worker
# thread (64 by default), so there must be fewer of them than threads.
MAX_CONNECTIONS = 48
IDLE_SECONDS = 1.0  # shorter than the gateway's 2 s, so it never closes first


async def run_episode(episode: Episode, send: Send, on_wake: OnWake | None = None) -> None:
    session = Session(episode, send, on_wake)
    try:
        await AGENTS[episode.agent](session)
    except EpisodeOver:
        pass


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)] if ordered else 0.0


class Recorder:
    """Sends requests over HTTP and writes one label per request."""

    def __init__(self, http: aiohttp.ClientSession, target: str, labels):
        self._http = http
        self._target = target
        self._labels = labels
        self.statuses: collections.Counter = collections.Counter()
        self.unlabelled = 0
        self.latencies: list[float] = []
        self.lags: list[float] = []

    async def send(self, episode: Episode, request: Request) -> Reply:
        headers = {"X-Forwarded-For": episode.ip}
        if request.token:
            headers["Authorization"] = f"Bearer {request.token}"
        started = time.monotonic()
        rid, reply = None, Reply(0)
        try:
            async with self._http.request(
                request.method, URL(self._target + request.target, encoded=True), headers=headers,
                data=request.form, json=request.json, allow_redirects=False,
            ) as response:
                rid = response.headers.get("X-Request-Id")
                body = await response.json() if response.content_type == "application/json" else {}
                reply = Reply(response.status, body if isinstance(body, dict) else {},
                              float(response.headers.get("Retry-After", 0)))
                self.latencies.append(time.monotonic() - started)
        except (aiohttp.ClientError, TimeoutError):
            pass  # counted below as status 0
        self.statuses[reply.status] += 1
        self.unlabelled += rid is None
        self._labels.write(json.dumps({
            "rid": rid, "episode": episode.id, "ip": episode.ip, "agent": episode.agent,
            "abusive": int(request.abusive), "status": reply.status,
        }) + "\n")
        return reply


async def watch_clock(steps: list[float]) -> None:
    """Notices wall clock jumps, which would corrupt timestamps and refills."""
    last = time.time() - time.monotonic()
    while True:
        await asyncio.sleep(0.05)
        offset = time.time() - time.monotonic()
        if abs(offset - last) > 0.02:
            steps.append(round(offset - last, 3))
        last = offset


async def run(episodes: list[Episode], target: str, out: Path, parallel: int, seed: int) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"seed": seed, "base_rate": BASE_RATE, "episodes": [e.as_dict() for e in episodes]}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")

    slots = asyncio.Semaphore(parallel)
    starts = random.Random(seed)
    clock_steps: list[float] = []
    started = time.monotonic()
    connector = aiohttp.TCPConnector(limit=MAX_CONNECTIONS, keepalive_timeout=IDLE_SECONDS)
    async with aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=15)) as http:
        with gzip.open(out / "labels.jsonl.gz", "wt") as labels:
            recorder = Recorder(http, target, labels)

            async def one(episode: Episode, delay: float) -> None:
                async with slots:
                    await asyncio.sleep(delay)  # so that clients do not start together
                    await run_episode(episode, recorder.send, recorder.lags.append)

            watcher = asyncio.create_task(watch_clock(clock_steps))
            async with asyncio.TaskGroup() as group:  # an error in any agent stops the run
                for episode in episodes:
                    group.create_task(one(episode, starts.uniform(0, min(10, episode.seconds / 10))))
            watcher.cancel()

    seconds = time.monotonic() - started
    summary = {
        "episodes": len(episodes),
        "requests": sum(recorder.statuses.values()),
        "requests_per_second": round(sum(recorder.statuses.values()) / seconds, 1),
        "seconds": round(seconds, 1),
        "statuses": {str(k): v for k, v in sorted(recorder.statuses.items())},
        "without_response": recorder.statuses[0],
        "without_label": recorder.unlabelled,
        "latency_ms": {f"p{p}": round(1000 * percentile(recorder.latencies, p / 100), 2) for p in (50, 95, 99)},
        "scheduling_lag_ms": {f"p{p}": round(1000 * percentile(recorder.lags, p / 100), 2) for p in (50, 99)},
        "wall_clock_steps_s": clock_steps,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", required=True, choices=SPLITS)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--target", default="http://127.0.0.1:8088")
    parser.add_argument("--parallel", type=int, default=400, help="clients active at the same time")
    parser.add_argument("--legit", type=int, help="number of legitimate clients (default: as defined by the split)")
    parser.add_argument("--abusive", type=int, help="number of abusive clients")
    parser.add_argument("--seconds", type=float, help="length of an episode")
    args = parser.parse_args()

    episodes = build_manifest(args.split, args.seed, legit=args.legit, abusive=args.abusive, seconds=args.seconds)
    print(json.dumps(asyncio.run(run(episodes, args.target, args.out, args.parallel, args.seed)), indent=1))


if __name__ == "__main__":
    main()
