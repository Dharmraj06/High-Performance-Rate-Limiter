"""Abusive clients. Each pursues a goal; none of them knows about features.

They only ever run against the local demo API.
"""

import hashlib
from collections.abc import Callable

from riskgate.demo_api import data
from riskgate.traffic.agents_legit import browse_once
from riskgate.traffic.session import Session

_DIRECTORIES = (
    "admin", "backup", "config", "test", "old", "dev", "api", "private", "db", "logs", "tmp", "uploads", "server",
    "internal", "console", "manager", "portal", "secure", "staging", "data", "export", "hidden", "root", "setup",
)
_FILES = (
    "", "/index.php", "/.env", "/config.json", "/users", "/login.php", "/dump.sql", "/.git/config", "/debug",
    "/backup.zip", "/info", "/settings",
)


def wordlist(split: str) -> list[str]:
    """Paths to probe. Training, validation and test use separate lists."""
    group = {"bootstrap": 0, "pilot": 0, "train": 0, "validation": 1}.get(split, 2)
    paths = [f"/{directory}{file}" for directory in _DIRECTORIES for file in _FILES]
    return [p for p in paths if hashlib.sha256(p.encode()).digest()[0] % 3 == group]


def pacing(s: Session, rate: float) -> Callable[[], float]:
    """Chooses how an attacker spaces its requests; returns the next gap."""
    style = s.rng.choice(("steady", "jitter", "random", "bursts"))
    if style == "steady":
        return lambda: 1 / rate
    if style == "jitter":
        return lambda: s.rng.uniform(0.4, 1.6) / rate
    if style == "random":
        return lambda: s.rng.expovariate(rate)

    size = s.rng.randint(3, 10)
    position = 0

    def burst_gap() -> float:
        nonlocal position
        position = (position + 1) % size
        return (0.2 if position else size - 0.2 * (size - 1)) / rate

    return burst_gap


def _prepare(s: Session) -> None:
    s.patient = s.rng.random() < 0.5


async def try_login(s: Session, password: str | None = None) -> None:
    user = s.rng.choice(data.USERS) if s.rng.random() < 0.7 else f"guest{s.rng.randrange(10_000)}"
    if password is None:
        leaked = user in data.PASSWORDS and s.rng.random() < 0.02
        password = data.PASSWORDS[user] if leaked else f"pw-{s.rng.randrange(16**8):08x}"
    await s.request("POST", "/login", form={"username": user, "password": password}, abusive=True)


async def try_coupon(s: Session) -> None:
    await s.request("POST", "/coupons/apply", json={"code": f"SAVE{s.rng.randrange(10_000):04d}"}, abusive=True)


async def try_order(s: Session, order: int) -> None:
    await s.get(f"/orders/{order}", abusive=True)


async def a1_credential_stuffing(s: Session) -> None:
    """One address trying leaked passwords for many accounts."""
    _prepare(s)
    gap = pacing(s, s.speed(1 / 64, 4))
    while True:
        await try_login(s)
        await s.sleep(gap())


async def a2_path_scan(s: Session) -> None:
    """Looks for hidden files with a word list."""
    _prepare(s)
    gap = pacing(s, s.speed(1 / 64, 4))
    paths = wordlist(s.episode.split)
    while True:
        s.rng.shuffle(paths)
        for path in paths:
            await s.get(path, abusive=True)
            await s.sleep(gap())


async def a3_order_enumeration(s: Session) -> None:
    """Walks through order numbers in sequence."""
    _prepare(s)
    gap = pacing(s, s.speed(1 / 64, 4))
    await s.login_as_someone(abusive=True)
    order = s.rng.randint(data.FIRST_ORDER_ID, data.LAST_ORDER_ID)
    step = s.rng.choice((1, 1, 1, 2, 3))
    while True:
        await try_order(s, order)
        order = order + step if order + step <= data.LAST_ORDER_ID else data.FIRST_ORDER_ID
        await s.sleep(gap())


async def a4_scraping(s: Session) -> None:
    """Copies the catalogue by guessing product numbers."""
    _prepare(s)
    gap = pacing(s, s.speed(1 / 64, 4))
    ids = list(range(1, data.MAX_PRODUCT_ID + 50))
    in_order = s.rng.random() < 0.5
    start = s.rng.randrange(len(ids))
    while True:
        if in_order:
            ids = ids[start:] + ids[:start]
        else:
            s.rng.shuffle(ids)
        for product in ids:
            if s.rng.random() < 0.08:
                await s.get(f"/products?page={s.rng.randint(1, data.PAGE_COUNT)}", abusive=True)
            else:
                await s.get(f"/products/{product}", abusive=True)
            await s.sleep(gap())


async def a5_flood(s: Session) -> None:
    """Sends far more than the limit. A conventional limiter handles this."""
    _prepare(s)
    s.patient = False
    gap = 1 / s.speed(2, 4)
    targets = s.rng.sample(("/products", "/search?q=lamp", "/status", "/products/7", "/search?q=red"), 2)
    while True:
        await s.get(s.rng.choice(targets), abusive=True)
        await s.sleep(gap)


async def b1_slow_spray(s: Session) -> None:
    """A few common passwords against many accounts, slowly and irregularly."""
    _prepare(s)
    rate = s.speed(1 / 64, 1 / 8)
    passwords = s.rng.sample(("123456", "password", "qwerty", "summer2026", "letmein", "welcome1"), 3)
    while True:
        await try_login(s, s.rng.choice(passwords))
        await s.sleep(s.rng.expovariate(rate))


async def b2_coupon_guessing(s: Session) -> None:
    """Guesses discount codes."""
    _prepare(s)
    gap = pacing(s, s.speed(1 / 32, 1))
    while True:
        await try_coupon(s)
        await s.sleep(gap())


async def b3_random_enumeration(s: Session) -> None:
    """Reads order numbers in random order, so that no sequence is visible."""
    _prepare(s)
    gap = pacing(s, s.speed(1 / 64, 2))
    await s.login_as_someone(abusive=True)
    orders = list(range(data.FIRST_ORDER_ID, data.LAST_ORDER_ID + 1))
    s.rng.shuffle(orders)
    while True:
        for order in orders:
            await try_order(s, order)
            await s.sleep(gap())


async def b4_hidden_in_browsing(s: Session) -> None:
    """An attack mixed with normal browsing at a human pace."""
    _prepare(s)
    goal = s.rng.choice(("login", "orders", "coupons"))
    attack_share = s.draw(0.3, 0.7)
    order = s.rng.randint(data.FIRST_ORDER_ID, data.LAST_ORDER_ID - 2000)
    while True:
        if s.rng.random() >= attack_share:
            await browse_once(s)
        elif goal == "login":
            await try_login(s)
        elif goal == "orders":
            await try_order(s, order)
            order += 1
        else:
            await try_coupon(s)
        await s.sleep(s.draw(0.5, 5))


ABUSE_AGENTS = {
    "A1": a1_credential_stuffing, "A2": a2_path_scan, "A3": a3_order_enumeration, "A4": a4_scraping, "A5": a5_flood,
    "B1": b1_slow_spray, "B2": b2_coupon_guessing, "B3": b3_random_enumeration, "B4": b4_hidden_in_browsing,
}
