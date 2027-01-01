import math
import random
import time

import pytest

from riskgate.events import EVENT_FIELDS, Event, parse_event
from riskgate.features import FEATURE_NAMES, MAX_PATHS, MAX_TEMPLATES, ClientWindow

T0 = 1_800_000_000_000  # start of a slot


def event(seconds, template="/products", *, path=None, obj=None, status=200, admitted=True, method="GET"):
    return Event(T0 + round(seconds * 1000), "10.0.0.1", method, template, path or f"{template}#{obj}", obj, status,
                 admitted)


def window_of(events):
    window = ClientWindow()
    for e in events:
        window.add(e)
    return window


def features(events, at):
    return dict(zip(FEATURE_NAMES, window_of(events).features(T0 + round(at * 1000))))


def test_all_features_by_hand():
    # Ten requests in 50 s: slots 0-10 s, 10-20 s and 40-50 s are active.
    log = [
        event(0, "/login", method="POST", status=401),
        event(2, "/login", method="POST", status=401),
        event(4, "/login", method="POST"),
        event(6, "/orders/{id}", obj=10),
        event(8, "/orders/{id}", obj=11, status=403),
        event(12, "/orders/{id}", obj=13, status=404),
        event(14, "/orders/{id}", obj=99),
        event(16, "/orders/{id}", obj=99, status=429, admitted=False),
        event(18, "/cart", method="POST", status=422),
        event(48, "/products"),
    ]
    got = features(log, at=50)
    gaps = [2, 2, 2, 2, 4, 2, 2, 2, 30]
    mean = sum(gaps) / 9
    cv = math.sqrt(sum(g * g for g in gaps) / 9 - mean**2) / mean
    shares = [0.3, 0.5, 0.1, 0.1]
    assert got == pytest.approx({
        "rate_60": math.log1p(12),  # 10 requests in 50 s
        "rate_600": math.log1p(12),
        "burst_ratio": math.log(5 / (10 / 6)),  # slot 50-60 s has begun and is empty
        "active_fraction_600": 3 / 6,
        "iat_cv_600": cv,
        "template_diversity_600": 4 / 10,
        "path_diversity_600": 7 / 10,  # login, 10, 11, 13, 99, cart, products
        "template_entropy_600": -sum(s * math.log2(s) for s in shares),
        "top_template_share_600": 0.5,
        "sequential_id_ratio_600": 2 / (4 + 5),  # 10-11 and 11-13, of four pairs
        "auth_fail_ratio_600": 2 / (9 + 5),
        "not_found_ratio_600": 1 / (9 + 5),
        "client_error_ratio_600": 2 / (9 + 5),  # 403 and 422; the 429 is no outcome
        "login_share_600": 0.3,
        "write_share_600": 0.4,
    })


def test_short_and_long_rates_differ():
    log = [event(s) for s in range(0, 500, 10)] + [event(550 + s) for s in range(50)]
    got = features(log, at=600)
    # At 600 s a new slot begins: the short window starts at 550 s, the long one at 10 s.
    assert math.expm1(got["rate_60"]) == pytest.approx(60 * 50 / 50)
    assert math.expm1(got["rate_600"]) == pytest.approx(60 * 99 / 590)


def random_log(seed, count=1500, seconds=1500):
    rng = random.Random(seed)
    times = sorted(rng.uniform(0, seconds) for _ in range(count))
    log = []
    for t in times:
        template = rng.choice(["/a", "/b/{id}", "/c/{id}", f"/x{rng.randrange(400)}"])
        obj = rng.randrange(30) if "{id}" in template else None
        log.append(event(t + rng.uniform(-3, 3) * (rng.random() < 0.1), template, obj=obj,
                         status=rng.choice([200, 401, 403, 404]), admitted=rng.random() < 0.9))
    return log


def test_expired_slots_leave_no_trace():
    """Running totals must equal a window that never saw the old events."""
    log = sorted(random_log(1), key=lambda e: e.ts)
    now = T0 + 1_500_000
    start = now // 10_000 * 10_000 - 590_000
    fresh = window_of([e for e in log if e.ts >= start])
    old = window_of(log)
    a, b = (dict(zip(FEATURE_NAMES, w.features(now))) for w in (old, fresh))
    # One gap and at most one ID pair per template reach back over the edge.
    for name in ("iat_cv_600", "sequential_id_ratio_600", "burst_ratio", "rate_600"):
        assert a.pop(name) == pytest.approx(b.pop(name), abs=0.02)
    assert a == b
    assert old.requests == fresh.requests


def test_future_events_change_nothing():
    """No leakage: features at a tick equal those of a log that ends there."""
    log = random_log(2)
    for cut in (30, 400, 900, 1499):
        whole, truncated = ClientWindow(), window_of(log[:cut])
        for e in log[:cut]:
            whole.add(e)
        now = max(e.ts for e in log[:cut]) + 500
        at_tick = whole.features(now)
        for e in log[cut:]:
            whole.add(e)
        assert at_tick == truncated.features(now)


def test_an_empty_window_forgets_everything():
    window = window_of(random_log(3, count=100, seconds=50))
    now = T0 + 5_000_000
    assert window.features(now) == [0.0] * len(FEATURE_NAMES)
    assert window.requests == 0 and window.total_requests == 100
    later = [event(6000 + s, "/a") for s in range(25)]
    for e in later:
        window.add(e)
    assert window.features(T0 + 6_030_000) == window_of(later).features(T0 + 6_030_000)


def test_refused_requests():
    log = random_log(4, count=300, seconds=200)
    changed = [e if e.admitted else e._replace(status=404) for e in log]
    assert window_of(log).features(T0 + 200_000) == window_of(changed).features(T0 + 200_000)
    # They still count as volume.
    fewer = [e for e in log if e.admitted]
    assert features(log, 200)["rate_600"] > features(fewer, 200)["rate_600"]


def test_clock_stepping_back():
    log = [event(s) for s in range(100, 160)] + [event(s) for s in range(157, 200)]
    got = window_of(log).features(T0 + 197_000)  # the tick itself is also behind
    assert all(map(math.isfinite, got))
    assert window_of(log).requests == len(log)


def test_only_untracked_requests_remain():
    """A scan that stops: the tracked templates leave the window before the others."""
    log = [event(i / 3, f"/missing/{i}", status=404) for i in range(MAX_TEMPLATES + 44)]
    window = window_of(log)
    for at in range(100, 720, 2):
        values = dict(zip(FEATURE_NAMES, window.features(T0 + at * 1000)))
        assert all(math.isfinite(value) for value in values.values())
        if window.requests and not window._templates:
            break
    else:
        pytest.fail("the case was not reached")
    assert values["template_diversity_600"] == values["top_template_share_600"] == values["template_entropy_600"] == 0
    assert values["not_found_ratio_600"] > 0.5  # still visible


def test_only_untracked_paths_remain():
    log = [event(0, path=f"/{i}") for i in range(MAX_PATHS)] + [event(30, path="/new")]
    values = features(log, at=605)
    assert values["path_diversity_600"] == 0 and values["template_diversity_600"] == 1


def test_late_event_in_an_older_slot():
    """The same path in two slots, of which the newer was seen first."""
    window = window_of([event(11), event(9), event(300, "/other")])
    values = dict(zip(FEATURE_NAMES, window.features(T0 + 620_000)))  # both slots expire at once
    assert window.requests == 1
    assert values["path_diversity_600"] == values["template_diversity_600"] == 1


def test_memory_is_bounded():
    window = window_of(event(i / 100, f"/scan{i}") for i in range(MAX_PATHS + 2000))
    assert len(window._templates) == MAX_TEMPLATES
    assert len(window._path_slot) == MAX_PATHS
    got = dict(zip(FEATURE_NAMES, window.features(T0 + 70_000)))
    assert got["path_diversity_600"] == got["template_diversity_600"] == 1  # still looks like a scan


def test_a_thousand_active_clients_are_fast():
    logs = [random_log(seed, count=600, seconds=600) for seed in range(20)]
    windows = [window_of(logs[i % 20]) for i in range(1000)]
    best = math.inf
    for _ in range(3):  # other programs can only make it slower
        start = time.perf_counter()
        for window in windows:
            window.features(T0 + 600_000)
        best = min(best, time.perf_counter() - start)
    assert best < 0.3


def test_parsing():
    fields = dict(zip(EVENT_FIELDS, ("r", "5", "10.0.0.1", "GET", "/", "ab", "", "200", "allow", "NORMAL", "9")))
    assert parse_event(fields) == Event(5, "10.0.0.1", "GET", "/", "ab", None, 200, True)
    assert parse_event({**fields, "obj_id": "7", "decision": "deny"})[5:] == (7, 200, False)
    for bad in ({"ts": "x"}, {"decision": "maybe"}):
        with pytest.raises(ValueError):
            parse_event({**fields, **bad})
