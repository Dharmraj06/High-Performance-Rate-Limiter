"""What an agent uses to act: requests, pauses and seeded randomness.

An agent never decides by the clock or by global randomness, so the same
episode and the same responses always give the same requests.
"""

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from riskgate.config import BASE_RATE
from riskgate.demo_api import data
from riskgate.traffic.manifest import Episode


class EpisodeOver(Exception):
    """Raised inside an agent when its time is up."""


@dataclass(frozen=True)
class Request:
    method: str
    target: str  # path and query, sent as it is
    form: dict | None = None
    json: dict | None = None
    token: str | None = None
    abusive: bool = False


@dataclass(frozen=True)
class Reply:
    status: int  # 0 if no response arrived
    body: dict = field(default_factory=dict)
    retry_after: float = 0


Send = Callable[[Episode, Request], Awaitable[Reply]]
OnWake = Callable[[float], None]


class Session:
    def __init__(self, episode: Episode, send: Send, on_wake: OnWake | None = None, *,
                 rng: random.Random | None = None, deadline: float | None = None):
        self.episode = episode
        self.rng = rng or random.Random(episode.seed)
        self._send = send
        self._on_wake = on_wake
        self._loop = asyncio.get_running_loop()
        self._deadline = deadline if deadline is not None else self._loop.time() + episode.seconds
        self.patient = True  # whether a 429 is respected
        self.token: str | None = None
        self.user: str | None = None

    def child(self) -> "Session":
        """Another person behind the same address, with separate randomness."""
        return Session(self.episode, self._send, self._on_wake,
                       rng=random.Random(self.rng.getrandbits(64)), deadline=self._deadline)

    def end_after(self, fraction: float) -> None:
        """Leaves early, after this fraction of the remaining time."""
        now = self._loop.time()
        self._deadline = now + (self._deadline - now) * fraction

    # Test A uses the same behaviours with shifted parameter ranges.

    def draw(self, low: float, high: float) -> float:
        shift = 0.25 * (high - low) if self.episode.split == "test_a" else 0
        return self.rng.uniform(low + shift, high + shift)

    def speed(self, low: float, high: float) -> float:
        """Requests per second, log-uniform between fractions of the base limit."""
        factor = low * (high / low) ** self.rng.random()
        return BASE_RATE * factor * (0.8 if self.episode.split == "test_a" else 1)

    async def sleep(self, seconds: float) -> None:
        wake = self._loop.time() + max(0, seconds)
        if wake >= self._deadline:
            await asyncio.sleep(max(0, self._deadline - self._loop.time()))
            raise EpisodeOver
        await asyncio.sleep(wake - self._loop.time())
        if self._on_wake:
            self._on_wake(self._loop.time() - wake)

    async def request(self, method: str, target: str, *, form: dict | None = None, json: dict | None = None,
                      abusive: bool = False) -> Reply:
        if self._loop.time() >= self._deadline:
            raise EpisodeOver
        request = Request(method, target, form, json, self.token, abusive)
        reply = await self._send(self.episode, request)
        if reply.status == 429 and self.patient:
            await self.sleep(reply.retry_after + self.rng.uniform(0, 0.5))
            reply = await self._send(self.episode, request)
        return reply

    async def get(self, target: str, *, abusive: bool = False) -> Reply:
        return await self.request("GET", target, abusive=abusive)

    async def login(self, user: str, password: str, *, abusive: bool = False) -> bool:
        reply = await self.request("POST", "/login", form={"username": user, "password": password}, abusive=abusive)
        if reply.status == 200:
            self.user, self.token = user, reply.body["token"]
        return reply.status == 200

    async def login_as_someone(self, *, abusive: bool = False) -> bool:
        user = self.rng.choice(data.USERS)
        return await self.login(user, data.PASSWORDS[user], abusive=abusive)
