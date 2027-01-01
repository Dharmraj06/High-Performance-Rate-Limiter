"""The background loop: stream in, tiers out."""

import logging
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import redis

from riskgate.config import REDIS_PREFIX
from riskgate.events import STREAM_KEY, id_milliseconds, parse_event
from riskgate.policy import Policy, Tier
from riskgate.service.engine import Engine, TickResult

log = logging.getLogger("riskgate")

TIER_KEY = f"{REDIS_PREFIX}risk:"
REPLAY_MS = 600_000
READ_COUNT = 2000
PAUSE_LAG = 10.0  # seconds behind the stream at which tier changes stop
RESUME_LAG = 2.0


@dataclass
class Stats:
    events: int = 0
    malformed: int = 0
    ticks: int = 0
    tick_seconds: float = 0
    lag_seconds: float = 0
    tier_changes: int = 0
    redis_errors: int = 0


class RiskLoop(threading.Thread):
    """Reads events and, every `tick_seconds`, scores clients and writes tiers.

    There is no consumer group: the windows are in memory, so after a restart
    already processed events must be read again anyway.
    """

    def __init__(self, client: redis.Redis, engine: Engine, policy: Policy, *, tick_seconds: float = 2,
                 write_tiers: bool = True, on_failure: Callable[[], None] | None = None):
        super().__init__(name="risk-loop", daemon=True)
        self._redis = client
        self._engine = engine
        self._ttl_ms = round(policy.tier_ttl_seconds * 1000)
        self._tick_seconds = tick_seconds
        self._write_tiers = write_tiers
        self._on_failure = on_failure  # called if the loop ends because of an unexpected error
        self._stopping = threading.Event()
        self._position = ""  # ID of the last event read
        self._replayed = False
        self._next_tick = 0.0
        self._last_tick: float | None = None

        # Read by the HTTP endpoints. `latest` is replaced, never modified.
        self.stats = Stats()
        self.latest = TickResult()
        self.latest_position = ""
        self.redis_available = False
        self.caught_up = False

    def stop(self) -> None:
        self._stopping.set()

    @property
    def evicted(self) -> int:
        return self._engine.evicted

    @property
    def failed(self) -> int:
        return self._engine.failed

    def tick_age(self) -> float:
        return math.inf if self._last_tick is None else time.monotonic() - self._last_tick

    def problem(self) -> str | None:
        """Why tiers are not being maintained right now, or None."""
        if not self.is_alive():
            return "the background loop has stopped"
        if not self.redis_available:
            return "Redis is not available"
        if not self.caught_up:
            return f"{self.stats.lag_seconds:.1f} s behind the event stream"
        if self.tick_age() > 5 * self._tick_seconds + 5:
            return "no recent tick"
        return None

    def run(self) -> None:
        try:
            self._run()
        except Exception:
            log.exception("The background loop failed")
            if self._on_failure:
                self._on_failure()

    def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                if not self._replayed:
                    self._replay()
                self._read()
                if time.monotonic() >= self._next_tick:
                    self._next_tick = time.monotonic() + self._tick_seconds
                    self._update_lag()
                    if self.caught_up:
                        self._tick()
            except redis.RedisError as error:
                if self.redis_available:
                    log.warning("Redis failed: %s", error)
                self.redis_available = False
                self.stats.redis_errors += 1
                self._stopping.wait(0.5)

    def _newest_id(self) -> str:
        newest = self._redis.xrevrange(STREAM_KEY, count=1)
        return newest[0][0] if newest else ""

    def _replay(self) -> None:
        """Rebuilds the windows from the last 600 seconds of the stream."""
        if not self._position:
            seconds, _ = self._redis.time()
            self._position = f"{max(0, seconds * 1000 - REPLAY_MS)}-0"
        target = self._newest_id()
        self.redis_available = True
        while target and _order(self._position) < _order(target) and not self._stopping.is_set():
            if not self._read(wait=False):
                break
        now_ms = time.time_ns() // 1_000_000
        known = self._engine.clients()
        for address, tier in zip(known, self._redis.mget([TIER_KEY + c for c in known]) if known else []):
            if tier in Tier.__members__:
                self._engine.restore_tier(address, Tier[tier], now_ms)
        self._replayed = True
        log.info("Replayed %d events of %d clients", self.stats.events, len(known))

    def _read(self, wait: bool = True) -> int:
        remaining = self._next_tick - time.monotonic()
        block = max(1, min(200, round(remaining * 1000))) if wait else None
        batches = self._redis.xread({STREAM_KEY: self._position}, count=READ_COUNT, block=block)
        self.redis_available = True
        entries = batches[0][1] if batches else []
        for entry_id, fields in entries:
            self._position = entry_id
            try:
                self._engine.add(parse_event(fields))
                self.stats.events += 1
            except (KeyError, ValueError) as error:
                if not self.stats.malformed:
                    log.warning("Malformed event %s: %r (further ones are only counted)", entry_id, error)
                self.stats.malformed += 1
        return len(entries)

    def _update_lag(self) -> None:
        """The lag is the age of the oldest event that was not read yet."""
        newest = self._newest_id()
        if newest and _order(newest) < _order(self._position):
            # Only possible if the stream was emptied and the clock stepped back.
            self._position = "0-0"
        unread = self._redis.xrange(STREAM_KEY, min=f"({self._position}", count=1)
        lag_ms = 0
        if unread:
            seconds, microseconds = self._redis.time()
            lag_ms = seconds * 1000 + microseconds // 1000 - id_milliseconds(unread[0][0])
        self.stats.lag_seconds = max(0, lag_ms) / 1000
        if self.stats.lag_seconds > PAUSE_LAG and self.caught_up:
            log.warning("%.1f s behind the stream: tiers are not updated", self.stats.lag_seconds)
        self.caught_up = self.stats.lag_seconds < (PAUSE_LAG if self.caught_up else RESUME_LAG)

    def _tick(self) -> None:
        started = time.perf_counter()
        result = self._engine.tick(time.time_ns() // 1_000_000)
        if self._write_tiers:
            tightened = {a: c.tier for a, c in result.clients.items() if c.tier != Tier.NORMAL}
            if tightened or result.released:
                with self._redis.pipeline(transaction=False) as pipe:
                    for address, tier in tightened.items():
                        pipe.set(TIER_KEY + address, tier.name, px=self._ttl_ms)
                    for address in result.released:
                        pipe.delete(TIER_KEY + address)
                    pipe.execute()
        for address, before, after in result.changes:
            log.info("%s: %s -> %s (score %.2f)", address, before.name, after.name, result.clients[address].score)
        self.stats.tier_changes += len(result.changes)
        self.stats.ticks += 1
        self.stats.tick_seconds = time.perf_counter() - started
        self.latest, self.latest_position = result, self._position
        self._last_tick = time.monotonic()


def _order(stream_id: str) -> tuple[int, int]:
    milliseconds, _, sequence = stream_id.partition("-")
    return int(milliseconds), int(sequence or 0)
