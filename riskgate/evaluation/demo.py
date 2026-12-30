"""The whole system in one run, with real processes and checked steps.

    python -m riskgate.evaluation.demo            # about 3 minutes, real settings
    python -m riskgate.evaluation.demo --quick    # about 1 minute, shorter times

Two legitimate and two abusive clients use the demo shop through the gateway:

1. All start with conventional limits. The login limit slows the password
   attack, but nothing slows order enumeration.
2. The risk service tightens the attackers step by step. Nobody else notices.
3. The risk service is killed. Tiers expire and conventional limits remain.
4. It is started again, replays recent events and tightens the attackers again.
5. The connection to Redis is cut. The gateway keeps serving and limiting.
6. Redis is back, and so are the tiers.

It uses its own ports and Redis keys, so it can run next to other instances.
Redis itself is never stopped: a relay in front of it is closed instead.
Exits with an error if any step does not happen.
"""

import argparse
import asyncio
import contextlib
import io
import sys
import time
import uuid
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import aiohttp

from riskgate.config import connect_redis
from riskgate.evaluation.processes import GATEWAY, REDIS_PORT, ROOT, RedisRelay, free_port, running
from riskgate.traffic.manifest import Episode
from riskgate.traffic.runner import IDLE_SECONDS, Recorder, run_episode
from riskgate.traffic.session import Reply, Request

SERVICE = [sys.executable, "-m", "riskgate.service"]
SHOP = [sys.executable, "-m", "uvicorn", "riskgate.demo_api.app:app", "--no-access-log", "--log-level", "warning",
        "--timeout-keep-alive", "75", "--port"]

# Seeds with a steady speed below the conventional limit of 5 requests/s.
CLIENTS = {
    "10.1.0.1": ("shopper", "N1", 2),
    "10.1.0.2": ("partner sync", "N4", 10),
    "10.1.0.3": ("order enumeration", "A3", 12),
    "10.1.0.4": ("credential stuffing", "A1", 20),
}
LEGITIMATE = ("10.1.0.1", "10.1.0.2")
ENUMERATION = "10.1.0.3"
ATTACKERS = (ENUMERATION, "10.1.0.4")


class StepFailed(Exception):
    pass


@dataclass(frozen=True)
class Timing:
    tier_ttl: float
    tick: float
    measure: float  # seconds over which rates are measured
    show: float  # seconds between tables


REAL = Timing(tier_ttl=60, tick=2, measure=15, show=5)
QUICK = Timing(tier_ttl=5, tick=0.5, measure=5, show=2.5)


class Demo:
    def __init__(self, timing: Timing, logs: Path):
        self.timing = timing
        self.logs = logs
        self.prefix = f"rg:demo-{uuid.uuid4().hex[:8]}:"
        self.redis = connect_redis(REDIS_PORT)
        self.sent: Counter[str] = Counter()
        self.admitted: Counter[str] = Counter()
        self.failed: Counter[str] = Counter()  # no answer, or a server error
        self.started = time.monotonic()
        self.gateway_port, self.service_port = free_port(), free_port()
        self.relay = RedisRelay()
        self.http: aiohttp.ClientSession
        self.traffic: asyncio.Task

    # What the clients do

    async def run_client(self, ip: str, recorder: Recorder) -> None:
        _, agent, seed = CLIENTS[ip]

        async def send(episode: Episode, request: Request) -> Reply:
            reply = await recorder.send(episode, request)
            self.sent[ip] += 1
            self.admitted[ip] += reply.status != 429
            self.failed[ip] += reply.status == 0 or reply.status >= 500
            return reply

        await run_episode(Episode(f"demo-{agent}", "bootstrap", agent, seed, ip, 3600), send)

    async def rates(self, seconds: float) -> dict[str, float]:
        """Admitted requests per second of each client from now on."""
        before, start = Counter(self.admitted), time.monotonic()
        await self.watch(seconds)
        return {ip: (self.admitted[ip] - before[ip]) / (time.monotonic() - start) for ip in CLIENTS}

    # What is shown

    def say(self, text: str) -> None:
        print(f"\n[{time.monotonic() - self.started:5.0f} s] {text}", flush=True)

    def shown_tier(self, ip: str) -> str:
        return "(no Redis)" if self.relay.mode == "closed" else self.tier(ip)

    def tier(self, ip: str) -> str:
        return self.redis.get(f"{self.prefix}risk:{ip}") or "NORMAL"

    async def table(self, before: tuple[Counter, Counter], seconds: float) -> None:
        scored = {}
        with contextlib.suppress(aiohttp.ClientError):
            async with self.http.get(f"http://127.0.0.1:{self.service_port}/clients") as response:
                scored = {c["client"]: c for c in (await response.json())["clients"]}
        print(f"  {'client':<21}{'sent/s':>7}{'admitted/s':>12}{'score':>7}  {'tier':<11}reasons")
        for ip, (name, _, _) in CLIENTS.items():
            view = scored.get(ip)
            score = f"{view['score']:.2f}" if view else "-"
            print(f"  {name:<21}{(self.sent[ip] - before[0][ip]) / seconds:>7.1f}"
                  f"{(self.admitted[ip] - before[1][ip]) / seconds:>12.1f}{score:>7}  {self.shown_tier(ip):<11}"
                  f"{', '.join(view['reasons']) if view and ip in ATTACKERS else ''}", flush=True)

    # Steps

    async def watch(self, seconds: float, until=None, what: str = "") -> None:
        """Shows tables for `seconds`, or until the condition holds."""
        start = shown = time.monotonic()
        counts = Counter(self.sent), Counter(self.admitted)
        while True:
            await asyncio.sleep(0.05)
            if self.traffic.done():
                self.traffic.result()
                raise StepFailed("The traffic stopped")
            now = time.monotonic()
            done = until() if until else now - start >= seconds
            if done or now - shown >= self.timing.show:
                if now - shown > 1:
                    await self.table(counts, now - shown)
                counts, shown = (Counter(self.sent), Counter(self.admitted)), now
            if done:
                return
            if until and now - start >= seconds:
                raise StepFailed(f"Not within {seconds:.0f} s: {what}")

    def check(self, condition: bool, text: str) -> None:
        if not condition:
            raise StepFailed(f"Not true: {text}")
        print(f"  ok: {text}", flush=True)

    def check_legitimate(self) -> None:
        for ip in LEGITIMATE:
            self.check(self.sent[ip] > 0 and self.admitted[ip] == self.sent[ip] and not self.failed[ip],
                       f"{CLIENTS[ip][0]}: all {self.sent[ip]} requests so far were served")

    async def wait_for_tiers(self, tier: str, seconds: float) -> None:
        await self.watch(seconds, lambda: all(self.tier(ip) == tier for ip in ATTACKERS), f"attackers at {tier}")

    async def gateway_metric(self, name: str) -> float:
        async with self.http.get(f"http://127.0.0.1:{self.gateway_port}/__gateway/metrics") as response:
            text = await response.text()
        return next(float(line.split()[1]) for line in text.splitlines() if line.startswith(f"{name} "))

    def service(self):
        env = {"RISK_PORT": str(self.service_port), "REDIS_PORT": str(self.relay.port), "REDIS_PREFIX": self.prefix,
               "TICK_SECONDS": str(self.timing.tick), "TIER_TTL_SECONDS": str(self.timing.tier_ttl)}
        return running(SERVICE, self.service_port, "/health/live", env, self.logs / "service.log")

    async def steps(self) -> None:
        timing = self.timing
        settle = 40 + timing.tier_ttl

        self.say("1. Four clients, all under the conventional limit of 5 requests/s. Only logins have a stricter one.")
        seen: dict[str, list[str]] = {ip: ["NORMAL"] for ip in ATTACKERS}

        def restricted() -> bool:
            for ip in ATTACKERS:
                if self.tier(ip) != seen[ip][-1]:
                    seen[ip].append(self.tier(ip))
            return all(tiers[-1] == "RESTRICT" for tiers in seen.values())

        with self.service() as process:
            self.check(all(self.tier(ip) == "NORMAL" for ip in CLIENTS), "every client starts at NORMAL")
            self.say("2. The risk service watches the event stream.")
            await self.watch(settle, restricted, "both attackers at RESTRICT")
            self.check(all(tiers == ["NORMAL", "THROTTLE", "RESTRICT"] for tiers in seen.values()),
                       "both attackers went NORMAL -> THROTTLE -> RESTRICT")
            rates = await self.rates(timing.measure)
            limit = 0.1 + 2 / timing.measure  # RESTRICT: 0.1/s after a burst of 2
            self.check(all(rates[ip] <= limit + 0.1 for ip in ATTACKERS),
                       "attackers get " + " and ".join(f"{rates[ip]:.2f}" for ip in ATTACKERS) + " requests/s")
            self.check_legitimate()

            self.say(f"3. The risk service is killed. Tiers expire within {timing.tier_ttl:.0f} s.")
            process.kill()
            process.wait()
        await self.wait_for_tiers("NORMAL", timing.tier_ttl + 5)
        # A client that respects Retry-After may still be waiting, for up to 10 s.
        before = self.admitted[ENUMERATION]
        await self.watch(15, lambda: self.admitted[ENUMERATION] >= before + 3, "enumeration served again")
        rates = await self.rates(timing.measure)
        self.check(rates[ENUMERATION] > 1.5,
                   f"only the conventional limit is left: enumeration gets {rates[ENUMERATION]:.1f} requests/s")
        self.check_legitimate()

        self.say("4. The risk service starts again and replays the last 10 minutes.")
        with self.service():
            await self.wait_for_tiers("RESTRICT", settle)
            self.check(True, "both attackers are at RESTRICT again")
            self.check_legitimate()

            self.say("5. The connection to Redis is cut.")
            fallbacks = await self.gateway_metric("gateway_limiter_fallback_total")
            self.relay.set("closed")
            await self.rates(timing.measure)
            used = await self.gateway_metric("gateway_limiter_fallback_total") - fallbacks
            self.check(used > 0, f"the gateway decided {used:.0f} requests with its in-memory limits")
            self.check(not any(self.failed.values()), "no request failed")
            self.check_legitimate()

            self.say("6. Redis is reachable again.")
            self.relay.set("up")
            await self.wait_for_tiers("RESTRICT", settle)
            rates = await self.rates(timing.measure)
            self.check(all(rates[ip] <= limit + 0.1 for ip in ATTACKERS), "the attackers are limited again")
            self.check_legitimate()
        self.say("All steps worked.")

    async def run(self) -> None:
        print(f"Process logs: {self.logs}\nGateway :{self.gateway_port}, risk service :{self.service_port}/clients")
        shop_port = free_port()
        env = {"GATEWAY_PORT": str(self.gateway_port), "UPSTREAM_PORT": str(shop_port), "TRUSTED_PROXIES": "127.0.0.1",
               "REDIS_PORT": str(self.relay.port), "REDIS_PREFIX": self.prefix, "GATEWAY_MODE": "adaptive"}
        try:
            with (running([*SHOP, shop_port], shop_port, "/status", log=self.logs / "shop.log"),
                  running([GATEWAY], self.gateway_port, "/__gateway/health", env, self.logs / "gateway.log")):
                connector = aiohttp.TCPConnector(keepalive_timeout=IDLE_SECONDS)
                async with aiohttp.ClientSession(connector=connector) as self.http:
                    recorder = Recorder(self.http, f"http://127.0.0.1:{self.gateway_port}", io.StringIO())
                    self.traffic = asyncio.gather(*(self.run_client(ip, recorder) for ip in CLIENTS))
                    try:
                        await self.steps()
                    finally:
                        self.traffic.cancel()
                        await asyncio.gather(self.traffic, return_exceptions=True)
        finally:
            self.relay.close()
            for key in self.redis.scan_iter(f"{self.prefix}*"):
                self.redis.delete(key)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--quick", action="store_true", help="tiers expire after 5 s instead of 60 s")
    args = parser.parse_args()
    if not GATEWAY.exists():
        sys.exit(f"{GATEWAY} is missing: build the project first")
    logs = ROOT / ".scratch/demo"
    logs.mkdir(parents=True, exist_ok=True)
    try:
        asyncio.run(Demo(QUICK if args.quick else REAL, logs).run())
    except StepFailed as error:
        sys.exit(f"\nThe demo failed. {error}")


if __name__ == "__main__":
    main()
