"""Legitimate clients. Several of them deliberately look like attackers."""

import asyncio

from riskgate.demo_api import data
from riskgate.traffic.session import EpisodeOver, Session


async def browse_once(s: Session) -> None:
    """One step of ordinary shopping, including ordinary mistakes."""
    r = s.rng
    action = r.choices(
        ("page", "product", "search", "cart", "order", "coupon", "mistake"),
        (20, 42, 14, 9, 8, 2, 5),
    )[0]
    if action == "page":
        await s.get(f"/products?page={min(data.PAGE_COUNT, 1 + int(r.expovariate(0.6)))}")
    elif action == "product":
        await s.get(f"/products/{r.choice(data.PRODUCT_IDS)}")
    elif action == "search":
        await s.get(f"/search?q={r.choice(data.SEARCH_TERMS)}")
    elif action == "cart":
        await s.request("POST", "/cart", json={"product_id": r.choice(data.PRODUCT_IDS), "quantity": r.randint(1, 3)})
    elif action == "order":
        if s.user and data.ORDERS_OF[s.user]:
            await s.get(f"/orders/{r.choice(data.ORDERS_OF[s.user])}")
        else:
            await s.login_as_someone()
    elif action == "coupon":
        valid = r.random() < 0.6
        code = r.choice(sorted(data.COUPONS)) if valid else f"SAVE{r.randrange(10_000):04d}"
        await s.request("POST", "/coupons/apply", json={"code": code})
    else:
        await s.get(r.choice(("/search?q=", f"/products/{r.randint(1, data.MAX_PRODUCT_ID + 40)}", "/favicon.ico")))


async def browse(s: Session, shortest: float, longest: float) -> None:
    while True:
        await browse_once(s)
        await s.sleep(s.draw(shortest, longest))


async def n1_shopper(s: Session) -> None:
    """Shopper browsing with pauses. The easy case."""
    s.patient = s.rng.random() < 0.8
    s.end_after(s.draw(0.5, 0.8))
    shortest = s.draw(1, 4)
    await browse(s, shortest, shortest + s.draw(3, 14))


async def n2_app_polling(s: Session) -> None:
    """Mobile app that polls. Regular timing, like a bot."""
    await s.login_as_someone()
    period = s.draw(3, 15)
    orders = data.ORDERS_OF[s.user] if s.user else []
    screens = ["/status", "/products?page=1"] + [f"/orders/{o}" for o in orders[:2]]
    while True:
        await s.get(s.rng.choice(screens))
        if s.rng.random() < 0.1:
            await browse_once(s)
        await s.sleep(period * s.rng.uniform(0.98, 1.02))


async def n3_forgotten_password(s: Session) -> None:
    """User who forgot a password. Repeated 401s, then normal use."""
    s.end_after(s.draw(0.5, 0.8))
    user = s.rng.choice(data.USERS)
    pause = s.draw(2, 8)
    while True:
        for _ in range(s.rng.randint(3, 9)):
            await s.login(user, f"guess{s.rng.randrange(1000)}")
            await s.sleep(pause * s.rng.uniform(0.6, 1.6))
        await s.login(user, data.PASSWORDS[user])
        for _ in range(s.rng.randint(15, 60)):
            await s.sleep(s.draw(1, 9))
            await browse_once(s)


async def n4_partner_sync(s: Session) -> None:
    """Partner system copying the catalogue. High volume and sequential."""
    gap = 1 / s.draw(1, 3.5)
    page = s.rng.randint(1, data.PAGE_COUNT)
    while True:
        for _ in range(s.rng.randint(4, data.PAGE_COUNT)):
            listing = await s.get(f"/products?page={page}")
            for item in listing.body.get("items", []):
                await s.sleep(gap * s.rng.uniform(0.9, 1.1))
                await s.get(f"/products/{item['id']}")
            page = page % data.PAGE_COUNT + 1
            await s.sleep(gap)
        await s.sleep(s.draw(10, 60))


async def n5_power_user(s: Session) -> None:
    """Fast user with many tabs. High rate and many different pages."""
    s.patient = s.rng.random() < 0.8
    s.end_after(s.draw(0.5, 0.8))
    await s.login_as_someone()
    await browse(s, 0.15, s.draw(0.6, 2))


async def n6_uptime_monitor(s: Session) -> None:
    """Uptime monitor. Perfectly regular."""
    targets = ["/status"] if s.rng.random() < 0.6 else ["/status", "/products"]
    period = s.draw(1, 10)
    while True:
        for target in targets:
            await s.get(target)
        await s.sleep(period)


async def n7_office(s: Session) -> None:
    """5 to 20 shoppers behind one address. Looks like one very busy client."""
    async def person(p: Session) -> None:
        try:
            await p.sleep(p.rng.uniform(0, 30))
            shortest = p.draw(1, 4)
            await browse(p, shortest, shortest + p.draw(3, 14))
        except EpisodeOver:
            pass  # the episode ends when everybody has finished their last request

    people = [s.child() for _ in range(s.rng.randint(5, 20))]
    await asyncio.gather(*(person(p) for p in people))


async def n8_outdated_app(s: Session) -> None:
    """Outdated app or bookmarks. Many 404s without any scanning."""
    s.end_after(s.draw(0.5, 0.8))
    dead = [f"/products/{s.rng.randint(data.MAX_PRODUCT_ID + 1, 900)}" for _ in range(12)]
    dead += [f"/promo/{term}" for term in s.rng.sample(data.SEARCH_TERMS, 4)] + ["/api/v1/products", "/api/v1/offers"]
    dead_share = s.draw(0.3, 0.7)
    while True:
        if s.rng.random() < dead_share:
            await s.get(s.rng.choice(dead))
        else:
            await browse_once(s)
        await s.sleep(s.draw(1, 9))


async def n9_bad_network(s: Session) -> None:
    """Phone on a bad network. Bursts of repeated requests, then silence."""
    s.patient = False
    s.end_after(s.draw(0.5, 0.8))
    repeat_share = s.draw(0.3, 0.6)
    while True:
        if s.rng.random() < repeat_share:
            target = f"/products/{s.rng.choice(data.PRODUCT_IDS)}"
            for _ in range(s.rng.randint(2, 6)):
                await s.get(target)
                await s.sleep(s.rng.uniform(0.05, 0.5))
        else:
            await browse_once(s)
        await s.sleep(s.draw(8, 25) if s.rng.random() < 0.15 else s.draw(1, 7))


LEGIT_AGENTS = {
    "N1": n1_shopper, "N2": n2_app_polling, "N3": n3_forgotten_password, "N4": n4_partner_sync,
    "N5": n5_power_user, "N6": n6_uptime_monitor, "N7": n7_office, "N8": n8_outdated_app, "N9": n9_bad_network,
}
