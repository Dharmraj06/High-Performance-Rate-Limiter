"""The whole system in one run, with real processes and checked steps.

    python -m riskgate.evaluation.demo            # about 3 minutes, real settings
    python -m riskgate.evaluation.demo --quick    # about 1 minute, shorter times
    python -m riskgate.evaluation.demo --running  # steps 1 and 2 on a system that is already running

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

With --running it starts nothing. The gateway must accept X-Forwarded-For from
this computer (TRUSTED_PROXIES), and REDIS_HOST and REDIS_PORT must name its Redis.
"""

import argparse
import asyncio
import contextlib
import io
import random
import sys
import time
import uuid
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import aiohttp

from riskgate.config import BASE_RATE, REDIS_PREFIX, connect_redis
from riskgate.evaluation.experiment import SERVICE, SHOP
from riskgate.evaluation.processes import GATEWAY, REDIS_PORT, ROOT, RedisRelay, free_port, running
from riskgate.traffic.manifest import Episode
from riskgate.traffic.runner import IDLE_SECONDS, Recorder, run_episode
from riskgate.traffic.session import Reply, Request

# Seeds with a steady speed below the conventional limit.
CLIENTS = (("shopper", "N1", 2), ("partner sync", "N4", 10), ("order enumeration", "A3", 12),
           ("credential stuffing", "A1", 20))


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


class Story:
    """The four clients, and what happens to them on a running system."""

    def __init__(self, timing: Timing, gateway: str, service: str, redis_port: int | None, prefix: str, subnet: str):
        self.timing = timing
        self.gateway, self.risk_service, self.prefix = gateway, service, prefix
        self.redis = connect_redis(redis_port)
        self.clients = {f"{subnet}.{n}": client for n, client in enumerate(CLIENTS, 1)}
        self.legitimate, self.attackers = tuple(self.clients)[:2], tuple(self.clients)[2:]
        self.sent: Counter[str] = Counter()
        self.admitted: Counter[str] = Counter()
        self.failed: Counter[str] = Counter()  # no answer, or a server error
        self.started = time.monotonic()
        self.http: aiohttp.ClientSession
        self.traffic: asyncio.Task

    # What the clients do

    async def run_client(self, ip: str, recorder: Recorder) -> None:
        _, agent, seed = self.clients[ip]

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
        return {ip: (self.admitted[ip] - before[ip]) / (time.monotonic() - start) for ip in self.clients}

    # What is shown

    def say(self, text: str) -> None:
        print(f"\n[{time.monotonic() - self.started:5.0f} s] {text}", flush=True)

    def shown_tier(self, ip: str) -> str:
        return self.tier(ip)

    def tier(self, ip: str) -> str:
        return self.redis.get(f"{self.prefix}risk:{ip}") or "NORMAL"

    async def table(self, before: tuple[Counter, Counter], seconds: float) -> None:
        scored = {}
        with contextlib.suppress(aiohttp.ClientError):
            async with self.http.get(f"{self.risk_service}/clients") as response:
                scored = {c["client"]: c for c in (await response.json())["clients"]}
        print(f"  {'client':<21}{'sent/s':>7}{'admitted/s':>12}{'score':>7}  {'tier':<11}reasons")
        for ip, (name, _, _) in self.clients.items():
            view = scored.get(ip)
            score = f"{view['score']:.2f}" if view else "-"
            print(f"  {name:<21}{(self.sent[ip] - before[0][ip]) / seconds:>7.1f}"
                  f"{(self.admitted[ip] - before[1][ip]) / seconds:>12.1f}{score:>7}  {self.shown_tier(ip):<11}"
                  f"{', '.join(view['reasons']) if view and ip in self.attackers else ''}", flush=True)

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
        for ip in self.legitimate:
            self.check(self.sent[ip] > 0 and self.admitted[ip] == self.sent[ip] and not self.failed[ip],
                       f"{self.clients[ip][0]}: all {self.sent[ip]} requests so far were served")

    async def wait_for_tiers(self, tier: str, seconds: float) -> None:
        await self.watch(seconds, lambda: all(self.tier(ip) == tier for ip in self.attackers), f"attackers at {tier}")

    @property
    def settle(self) -> float:
        """The longest it may take until both attackers are restricted."""
        return 40 + self.timing.tier_ttl

    def check_restricted(self, rates: dict[str, float]) -> None:
        limit = 0.1 + 2 / self.timing.measure  # RESTRICT: 0.1/s after a burst of 2
        self.check(all(rates[ip] <= limit + 0.1 for ip in self.attackers),
                   "attackers get " + " and ".join(f"{rates[ip]:.2f}" for ip in self.attackers) + " requests/s")

    def introduce(self) -> None:
        self.say(f"1. Four clients, all under the conventional limit of {BASE_RATE:g} requests/s. "
                 "Only logins have a stricter one.")

    async def tightening(self) -> None:
        seen: dict[str, list[str]] = {ip: ["NORMAL"] for ip in self.attackers}

        def restricted() -> bool:
            for ip in self.attackers:
                if self.tier(ip) != seen[ip][-1]:
                    seen[ip].append(self.tier(ip))
            return all(tiers[-1] == "RESTRICT" for tiers in seen.values())

        self.check(all(self.tier(ip) == "NORMAL" for ip in self.clients), "every client starts at NORMAL")
        self.say("2. The risk service watches the event stream.")
        await self.watch(self.settle, restricted, "both attackers at RESTRICT")
        self.check(all(tiers == ["NORMAL", "THROTTLE", "RESTRICT"] for tiers in seen.values()),
                   "both attackers went NORMAL -> THROTTLE -> RESTRICT")
        self.check_restricted(await self.rates(self.timing.measure))
        self.check_legitimate()

    async def steps(self) -> None:
        self.introduce()
        await self.tightening()
        self.say("Both steps worked.")

    async def run(self) -> None:
        connector = aiohttp.TCPConnector(keepalive_timeout=IDLE_SECONDS)
        async with aiohttp.ClientSession(connector=connector) as self.http:
            recorder = Recorder(self.http, self.gateway, io.StringIO())
            self.traffic = asyncio.gather(*(self.run_client(ip, recorder) for ip in self.clients))
            try:
                await self.steps()
            finally:
                self.traffic.cancel()
                await asyncio.gather(self.traffic, return_exceptions=True)


class Demo(Story):
    """The same on a system of its own, parts of which are then broken."""

    def __init__(self, timing: Timing, logs: Path):
        self.logs = logs
        self.relay = RedisRelay()
        self.gateway_port, self.service_port = free_port(), free_port()
        super().__init__(timing, f"http://127.0.0.1:{self.gateway_port}", f"http://127.0.0.1:{self.service_port}",
                         REDIS_PORT, f"rg:demo-{uuid.uuid4().hex[:8]}:", "10.1.0")

    def shown_tier(self, ip: str) -> str:
        return "(no Redis)" if self.relay.mode == "closed" else self.tier(ip)

    async def gateway_metric(self, name: str) -> float:
        async with self.http.get(f"{self.gateway}/__gateway/metrics") as response:
            text = await response.text()
        return next(float(line.split()[1]) for line in text.splitlines() if line.startswith(f"{name} "))

    def service(self):
        env = {"RISK_PORT": str(self.service_port), "REDIS_PORT": str(self.relay.port), "REDIS_PREFIX": self.prefix,
               "TICK_SECONDS": str(self.timing.tick), "TIER_TTL_SECONDS": str(self.timing.tier_ttl)}
        return running(SERVICE, self.service_port, "/health/live", env, self.logs / "service.log")

    async def steps(self) -> None:
        timing = self.timing
        enumeration = self.attackers[0]
        self.introduce()
        with self.service() as process:
            await self.tightening()

            self.say(f"3. The risk service is killed. Tiers expire within {timing.tier_ttl:.0f} s.")
            process.kill()
            process.wait()
        await self.wait_for_tiers("NORMAL", timing.tier_ttl + 5)
        # A client that respects Retry-After may still be waiting, for up to 10 s.
        before = self.admitted[enumeration]
        await self.watch(15, lambda: self.admitted[enumeration] >= before + 3, "enumeration served again")
        rates = await self.rates(timing.measure)
        self.check(rates[enumeration] > 1.5,
                   f"only the conventional limit is left: enumeration gets {rates[enumeration]:.1f} requests/s")
        self.check_legitimate()

        self.say("4. The risk service starts again and replays the last 10 minutes.")
        with self.service():
            await self.wait_for_tiers("RESTRICT", self.settle)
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
            await self.wait_for_tiers("RESTRICT", self.settle)
            self.check_restricted(await self.rates(timing.measure))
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
                await super().run()
        finally:
            self.relay.close()
            for key in self.redis.scan_iter(f"{self.prefix}*"):
                self.redis.delete(key)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--quick", action="store_true", help="tiers expire after 5 s instead of 60 s")
    parser.add_argument("--running", action="store_true", help="use a running system instead of starting one")
    parser.add_argument("--gateway", default="http://127.0.0.1:8088", help="with --running")
    parser.add_argument("--risk-service", default="http://127.0.0.1:9100", help="with --running")
    args = parser.parse_args()
    if args.running and args.quick:
        parser.error("--quick changes the settings of the system, so it does not work with --running")
    if args.running:
        # New addresses every time: the clients of the last run may still be restricted.
        subnet = f"10.{random.randint(2, 250)}.{random.randint(0, 250)}"
        story = Story(REAL, args.gateway, args.risk_service, None, REDIS_PREFIX, subnet)
    elif GATEWAY.exists():
        logs = ROOT / ".scratch/demo"
        logs.mkdir(parents=True, exist_ok=True)
        story = Demo(QUICK if args.quick else REAL, logs)
    else:
        sys.exit(f"{GATEWAY} is missing: build the project first")
    try:
        asyncio.run(story.run())
    except StepFailed as error:
        sys.exit(f"\nThe demo failed. {error}")


if __name__ == "__main__":
    main()
