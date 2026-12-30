"""Generates training data on a virtual clock instead of recording it.

    python -m riskgate.training.simulate --split bootstrap --seed 1 --out data/raw/bootstrap

Runs the same agents against the same demo API, but in-process, and with a
Python copy of the gateway's conventional limits. An hour of traffic takes
seconds and does not depend on the machine's clocks. The output has the same
files as a recorded run (runner.py plus record.py).

What it does not reproduce: network and scheduling delays, and requests of one
client overtaking each other. Models for evaluation need recorded data.
"""

import argparse
import asyncio
import gzip
import hashlib
import json
import math
import os
import random
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from urllib.parse import unquote

from riskgate.config import BASE_RATE
from riskgate.events import EVENT_FIELDS
from riskgate.traffic.manifest import Episode, build_manifest
from riskgate.traffic.runner import run_episode
from riskgate.traffic.session import Reply

START_MS = 1_800_000_000_000  # arbitrary; no feature depends on the date
LATENCY_SECONDS = 0.003

# Defaults of gateway/include/config.h
BASE_LIMIT = (float(os.environ.get("BASE_CAPACITY", "20")), BASE_RATE)
LOGIN_LIMIT = (float(os.environ.get("LOGIN_CAPACITY", "10")), float(os.environ.get("LOGIN_RATE", "0.2")))


class VirtualClockLoop(asyncio.SelectorEventLoop):
    """An event loop that jumps to the next timer instead of sleeping."""

    def __init__(self):
        super().__init__()
        self._now = 0.0

    def time(self) -> float:
        return self._now

    def _run_once(self):
        if not self._ready and self._scheduled:
            self._now = max(self._now, self._scheduled[0]._when)
        super()._run_once()


class Bucket:
    """The conventional part of gateway/lua/risk_token_bucket.lua."""

    def __init__(self, limit: tuple[float, float]):
        self.capacity, self.rate = limit
        self.tokens = self.capacity
        self._last = 0.0

    def wait(self, now: float) -> int:
        """Refills; returns 0 if a token is available, else seconds to wait."""
        self.tokens = min(self.capacity, self.tokens + (now - self._last) * self.rate)
        self._last = now
        return 0 if self.tokens >= 1 - 1e-9 else math.ceil((1 - self.tokens) / self.rate - 1e-9)


_ID = re.compile(r"[0-9]+|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|[0-9a-fA-F]{16,}")


def describe_path(target: str) -> tuple[str, str, str]:
    """Python copy of describePath() in gateway/src/requestIdentity.cpp."""
    segments = [s for s in unquote(target.split("?")[0]).split("/") if s]
    numbers = [s for s in segments if re.fullmatch("[0-9]+", s)]
    template = "/" + "/".join(
        "{id}" if _ID.fullmatch(s) else re.sub(rb"[^!-~]", b"?", s.encode()).decode() for s in segments)
    digest = 14695981039346656037
    for byte in ("/" + "/".join(segments)).encode():
        digest = (digest ^ byte) * 1099511628211 % 2**64
    return template[:128], numbers[-1] if numbers and len(numbers[-1]) <= 18 else "", f"{digest:016x}"


def simulate_episode(job: tuple[int, float, Episode]) -> list[tuple[int, dict, dict]]:
    """Returns (arrival in the stream in ms, event, label) for every request."""
    import httpx

    from riskgate.demo_api.app import app

    index, delay, episode = job
    log: list[tuple[int, dict, dict]] = []
    base, login = Bucket(BASE_LIMIT), Bucket(LOGIN_LIMIT)

    async def main():
        loop = asyncio.get_running_loop()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://shop") as http:
            async def send(_, request):
                now = loop.time()
                arrived = START_MS + int(now * 1000)
                template, object_id, path_hash = describe_path(request.target)
                buckets = [base, login] if (request.method, template) == ("POST", "/login") else [base]
                wait = max(bucket.wait(now) for bucket in buckets)
                if wait:
                    reply = Reply(429, {}, wait)
                else:
                    for bucket in buckets:
                        bucket.tokens -= 1
                    headers = {"Authorization": f"Bearer {request.token}"} if request.token else {}
                    response = await http.request(request.method, request.target, data=request.form,
                                                  json=request.json, headers=headers)
                    reply = Reply(response.status_code, response.json())
                rid = f"sim-{index:05d}-{len(log):06d}"
                values = (rid, str(arrived), episode.ip, request.method, template, path_hash, object_id,
                          str(reply.status), "deny" if wait else "allow", "NORMAL", str(int(LATENCY_SECONDS * 1e6)))
                label = {"rid": rid, "episode": episode.id, "ip": episode.ip, "agent": episode.agent,
                         "abusive": int(request.abusive), "status": reply.status}
                log.append((arrived + int(LATENCY_SECONDS * 1000), dict(zip(EVENT_FIELDS, values)), label))
                await asyncio.sleep(LATENCY_SECONDS)
                return reply

            await asyncio.sleep(delay)
            await run_episode(episode, send)

    with asyncio.Runner(loop_factory=VirtualClockLoop) as runner:
        runner.run(main())
    return log


def _write(path: Path, records: list[dict]) -> None:
    with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as file:
        for record in records:
            file.write((json.dumps(record, separators=(",", ":")) + "\n").encode())


def simulate(episodes: list[Episode], out: Path, seed: int, workers: int) -> int:
    starts = random.Random(seed)
    jobs = [(i, starts.uniform(0, 10), episode) for i, episode in enumerate(episodes)]
    with ProcessPoolExecutor(workers) as pool:
        log = [entry for part in pool.map(simulate_episode, jobs, chunksize=2) for entry in part]
    log.sort(key=lambda entry: (entry[0], entry[1]["rid"]))

    out.mkdir(parents=True, exist_ok=True)
    manifest = {"source": "simulated", "seed": seed, "base_rate": BASE_RATE,
                "episodes": [e.as_dict() for e in episodes]}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    _write(out / "labels.jsonl.gz", [label for _, _, label in log])
    _write(out / "events.jsonl.gz", [{"id": f"{ms}-{i}", **event} for i, (ms, event, _) in enumerate(log)])
    digest = hashlib.sha256((out / "events.jsonl.gz").read_bytes()).hexdigest()
    (out / "events.jsonl.gz.sha256").write_text(f"{digest}  events.jsonl.gz\n")
    return len(log)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", choices=("bootstrap", "pilot"), required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--legit", type=int, help="number of legitimate clients (default: as defined by the split)")
    parser.add_argument("--abusive", type=int, help="number of abusive clients")
    parser.add_argument("--seconds", type=float, help="length of an episode")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) * 2 // 3))
    args = parser.parse_args()
    episodes = build_manifest(args.split, args.seed, legit=args.legit, abusive=args.abusive, seconds=args.seconds)
    print(f"Simulated {simulate(episodes, args.out, args.seed, args.workers)} requests by {len(episodes)} clients")


if __name__ == "__main__":
    main()
