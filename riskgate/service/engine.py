"""Client windows, scores and tiers in memory. No Redis, threads or clocks."""

import logging
from collections import OrderedDict
from dataclasses import dataclass, field

import numpy as np

from riskgate.events import Event
from riskgate.features import MIN_REQUESTS, ClientWindow
from riskgate.policy import ClientState, Policy, Tier
from riskgate.scorers import Scorer

log = logging.getLogger("riskgate")


@dataclass(frozen=True)
class ClientView:
    """One scored client as of a tick."""

    requests: int
    features: list[float]
    score: float
    tier: Tier


@dataclass(frozen=True)
class TickResult:
    now_ms: int = 0
    clients: dict[str, ClientView] = field(default_factory=dict)  # those with enough requests
    released: list[str] = field(default_factory=list)  # back to NORMAL at this tick
    changes: list[tuple[str, Tier, Tier]] = field(default_factory=list)  # client, before, after


class _Client:
    __slots__ = ("window", "state")

    def __init__(self):
        self.window = ClientWindow()
        self.state = ClientState()


class Engine:
    def __init__(self, scorer: Scorer, policy: Policy, max_clients: int = 20_000):
        self._scorer = scorer
        self._policy = policy
        self._max_clients = max_clients
        self._clients: OrderedDict[str, _Client] = OrderedDict()  # least recently active first
        self.evicted = 0
        self.failed = 0  # clients whose window had to be discarded because of an error

    def __len__(self) -> int:
        return len(self._clients)

    def clients(self) -> list[str]:
        return list(self._clients)

    def add(self, event: Event) -> None:
        client = self._clients.get(event.client)
        if client is None:
            if len(self._clients) >= self._max_clients:
                self._clients.popitem(last=False)
                self.evicted += 1
            client = self._clients[event.client] = _Client()
        else:
            self._clients.move_to_end(event.client)
        client.window.add(event)

    def restore_tier(self, address: str, tier: Tier, now_ms: int) -> None:
        """After a restart: continues from the tier still stored in Redis."""
        if address in self._clients:
            state = self._clients[address].state
            state.tier, state.renewed_at = tier, now_ms / 1000

    def tick(self, now_ms: int) -> TickResult:
        now = now_ms / 1000
        scored: list[tuple[str, _Client]] = []
        rows: list[list[float]] = []
        for address, client in list(self._clients.items()):
            try:
                values = client.window.features(now_ms)
            except Exception:
                # A defect that one client triggers must not end the protection
                # from all others. It keeps its tier and collects new evidence.
                log.exception("Could not evaluate %s: its window is discarded", address)
                self.failed += 1
                client.window = ClientWindow(client.window.total_requests)
                continue
            if client.window.requests >= MIN_REQUESTS:
                scored.append((address, client))
                rows.append(values)
                continue
            client.state.expire(self._policy, now)
            if client.window.requests == 0 and client.state.tier == Tier.NORMAL:
                del self._clients[address]

        result = TickResult(now_ms)
        if not scored:
            return result
        scores = self._scorer.score(np.array(rows)).tolist()
        for (address, client), values, score in zip(scored, rows, scores):
            before = client.state.tier
            after = client.state.update(self._policy, score, client.window.total_requests, now)
            result.clients[address] = ClientView(client.window.requests, values, score, after)
            if after != before:
                result.changes.append((address, before, after))
                if after == Tier.NORMAL:
                    result.released.append(address)
        return result
