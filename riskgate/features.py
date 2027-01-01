"""The behavioural features. Training and the live service both use this module.

A ClientWindow holds the last 60 or 600 seconds of one client in slots of ten
seconds with running totals, so the cost of a score does not grow with the
number of requests. All state is integers, so removing a slot is exact.

Never inputs: the address, User-Agent, raw path, time of day, current tier, and
the 429 status. Volume, navigation and mix features count every attempt,
including refused ones; otherwise a throttled attacker would appear to calm
down. Outcome features use admitted requests only, because a refused request
has no outcome.
"""

import hashlib
import math
from collections import Counter

from riskgate.events import Event

FEATURE_NAMES = (
    "rate_60", "rate_600", "burst_ratio", "active_fraction_600",
    "iat_cv_600",
    "template_diversity_600", "path_diversity_600", "template_entropy_600", "top_template_share_600",
    "sequential_id_ratio_600",
    "auth_fail_ratio_600", "not_found_ratio_600", "client_error_ratio_600",
    "login_share_600", "write_share_600",
)
FEATURE_VERSION = 1  # increase whenever a definition below changes

MIN_REQUESTS = 20  # clients with fewer requests in 600 s are not scored

SLOT_MS = 10_000
LONG_SLOTS = 60
SHORT_SLOTS = 6
SMOOTHING = 5  # added to denominators, so that few observations give low ratios
MAX_CV = 5.0
MAX_TEMPLATES = 256  # tracked per client; further ones only count as volume
MAX_PATHS = 5000
LOGIN_TEMPLATE = "/login"
WRITE_METHODS = frozenset(("POST", "PUT", "PATCH", "DELETE"))


def feature_hash() -> str:
    """Identifies the feature definitions a model was trained with."""
    text = f"{FEATURE_VERSION}:{','.join(FEATURE_NAMES)}"
    return hashlib.sha256(text.encode()).hexdigest()[:16]


class _Slot:
    __slots__ = ("counts", "templates", "paths")

    def __init__(self):
        self.counts: Counter[str] = Counter()
        self.templates: Counter[str] = Counter()
        self.paths: set[str] = set()


class ClientWindow:
    def __init__(self, total_requests: int = 0):
        self.total_requests = total_requests  # since the client appeared; never decreases
        self._clear()

    def _clear(self):
        self._slots: dict[int, _Slot] = {}
        self._newest = -1  # newest slot index seen, by an event or by time
        self._totals: Counter[str] = Counter()
        self._templates: Counter[str] = Counter()
        self._path_slot: dict[str, int] = {}  # path -> newest slot containing it
        self._last_object: dict[str, int] = {}  # template -> last object number
        self._first_ts = 0
        self._last_ts: int | None = None

    @property
    def requests(self) -> int:
        """Attempts in the last 600 seconds, as of the latest event or tick."""
        return self._totals["requests"]

    def _advance(self, slot: int) -> None:
        if slot <= self._newest:
            return
        self._newest = slot
        # Oldest first: events can arrive out of order, and a path is forgotten
        # together with the newest slot that contains it.
        for index in sorted(i for i in self._slots if i <= slot - LONG_SLOTS):
            old = self._slots.pop(index)
            self._totals.subtract(old.counts)
            for template, count in old.templates.items():
                self._templates[template] -= count
                if not self._templates[template]:
                    del self._templates[template]
                    self._last_object.pop(template, None)
            for path in old.paths:
                if self._path_slot[path] == index:
                    del self._path_slot[path]
        if not self._slots:
            newest = self._newest
            self._clear()
            self._newest = newest

    def add(self, event: Event) -> None:
        self.total_requests += 1
        index = event.ts // SLOT_MS
        self._advance(index)
        if index <= self._newest - LONG_SLOTS:
            return  # older than the window
        slot = self._slots.get(index)
        if slot is None:
            slot = self._slots[index] = _Slot()

        counts: list[tuple[str, int]] = [("requests", 1)]
        if event.method in WRITE_METHODS:
            counts.append(("writes", 1))
            if event.method == "POST" and event.template == LOGIN_TEMPLATE:
                counts.append(("logins", 1))

        if event.admitted:
            counts.append(("admitted", 1))
            if event.status == 401:
                counts.append(("auth_fail", 1))
            elif event.status == 404:
                counts.append(("not_found", 1))
            elif 400 <= event.status < 500 and event.status != 429:
                counts.append(("client_error", 1))

        # Events arrive in order of completion and the clock can be stepped
        # back, so a timestamp can be older than the previous one.
        if self._last_ts is None:
            self._first_ts = self._last_ts = event.ts
        else:
            gap = max(0, event.ts - self._last_ts)
            counts += (("gaps", 1), ("gap_sum", gap), ("gap_squares", gap * gap))
            self._first_ts = min(self._first_ts, event.ts)
            self._last_ts = max(self._last_ts, event.ts)

        if event.template in self._templates or len(self._templates) < MAX_TEMPLATES:
            self._templates[event.template] += 1
            slot.templates[event.template] += 1
            counts.append(("template_requests", 1))
            if event.object_id is not None:
                previous = self._last_object.get(event.template)
                if previous is not None:
                    counts.append(("id_pairs", 1))
                    if 1 <= event.object_id - previous <= 3:
                        counts.append(("sequential", 1))
                self._last_object[event.template] = event.object_id

        if event.path_hash in self._path_slot or len(self._path_slot) < MAX_PATHS:
            self._path_slot[event.path_hash] = max(index, self._path_slot.get(event.path_hash, 0))
            slot.paths.add(event.path_hash)
            counts.append(("path_requests", 1))

        for name, amount in counts:
            slot.counts[name] += amount
            self._totals[name] += amount

    def features(self, now_ms: int) -> list[float]:
        """The feature values at this time, in the order of FEATURE_NAMES."""
        self._advance(now_ms // SLOT_MS)
        total = self._totals
        n = total["requests"]
        if n == 0:
            return [0.0] * len(FEATURE_NAMES)
        now_ms = max(now_ms, self._last_ts)

        # Requests per minute over the time the client could be observed. The
        # current slot is incomplete, so the span ends now, not at its end.
        def log_rate(requests: int, slots: int) -> float:
            start = max(self._first_ts, (self._newest - slots + 1) * SLOT_MS)
            return math.log1p(60_000 * requests / max(SLOT_MS, now_ms - start))

        recent = sum(s.counts["requests"] for i, s in self._slots.items() if i > self._newest - SHORT_SLOTS)
        observed_slots = self._newest - max(self._first_ts // SLOT_MS, self._newest - LONG_SLOTS + 1) + 1
        largest_slot = max(s.counts["requests"] for s in self._slots.values())

        variation = 0.0
        if total["gap_sum"]:
            mean = total["gap_sum"] / total["gaps"]
            variance = max(0.0, total["gap_squares"] / total["gaps"] - mean * mean)
            variation = min(MAX_CV, math.sqrt(variance) / mean)

        # Both can be 0 although there are requests: those over MAX_TEMPLATES or
        # MAX_PATHS are not tracked, and can outlive the tracked ones.
        template_requests = total["template_requests"]
        path_requests = total["path_requests"]
        shares = [count / template_requests for count in self._templates.values()]
        admitted = total["admitted"] + SMOOTHING

        return [
            log_rate(recent, SHORT_SLOTS),
            log_rate(n, LONG_SLOTS),
            math.log(largest_slot * observed_slots / n),
            len(self._slots) / observed_slots,
            variation,
            len(self._templates) / template_requests if template_requests else 0.0,
            len(self._path_slot) / path_requests if path_requests else 0.0,
            max(0.0, -sum(share * math.log2(share) for share in sorted(shares))),
            max(shares, default=0.0),
            total["sequential"] / (total["id_pairs"] + SMOOTHING),
            total["auth_fail"] / admitted,
            total["not_found"] / admitted,
            total["client_error"] / admitted,
            total["logins"] / n,
            total["writes"] / n,
        ]
