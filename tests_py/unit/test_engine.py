import time

import numpy as np

from riskgate.events import EVENT_FIELDS, id_milliseconds, parse_event
from riskgate.features import FEATURE_NAMES, ClientWindow
from riskgate.policy import Policy, Tier
from riskgate.scorers import RulesScorer
from riskgate.service.engine import Engine
from riskgate.traffic.manifest import Episode
from riskgate.training.build_dataset import client_rows
from riskgate.training.simulate import simulate_episode

RULES = RulesScorer({"client_error_ratio_600": 0.4, "auth_fail_ratio_600": 0.4})
POLICY = Policy(1.0, 1.05)


def log_of(agent, seed=5, seconds=200, ip="10.0.0.1"):
    return simulate_episode((0, 0.0, Episode("e", "bootstrap", agent, seed, ip, seconds)))


def test_live_and_offline_features_are_equal():
    """The same log and ticks through both paths; clients mixed as in a stream."""
    logs = {f"10.0.0.{i}": log_of(agent, ip=f"10.0.0.{i}") for i, agent in enumerate(("N1", "N4", "A1", "A3"))}
    stream = sorted((entry for log in logs.values() for entry in log), key=lambda entry: entry[0])
    end = stream[-1][0] + 2000
    offline = {}
    for ip, log in logs.items():
        for now, total, _, *values in client_rows([(ms, f, l["abusive"]) for ms, f, l in log], end):
            offline[ip, now] = values
    assert len(offline) > 200

    engine = Engine(RULES, POLICY)
    live = {}
    position = 0
    for now in range(stream[0][0] // 2000 * 2000 + 2000, end + 1, 2000):
        while position < len(stream) and stream[position][0] <= now:
            engine.add(parse_event(stream[position][1]))
            position += 1
        for ip, view in engine.tick(now).clients.items():
            live[ip, now] = view.features
    assert live == offline


def test_attacker_is_tightened_and_shopper_is_not():
    engine = Engine(RULES, POLICY)
    entries = sorted(log_of("A3", ip="10.0.0.1") + log_of("N1", ip="10.0.0.2"), key=lambda entry: entry[0])
    changes = []
    now = entries[0][0]
    for ms, fields, _ in entries:
        while ms > now:
            changes += engine.tick(now).changes
            now += 2000
        engine.add(parse_event(fields))
    assert changes == [("10.0.0.1", Tier.NORMAL, Tier.THROTTLE), ("10.0.0.1", Tier.THROTTLE, Tier.RESTRICT)]


def events(count, ip="10.0.0.1", start_ms=1_800_000_000_000, status="403"):
    return [parse_event(dict(zip(EVENT_FIELDS, ("r", str(start_ms + i * 100), ip, "GET", "/orders/{id}", str(i),
                                                str(i), status, "allow", "NORMAL", "1")))) for i in range(count)]


def test_few_requests_are_never_scored():
    engine = Engine(RULES, POLICY)
    for e in events(19):
        engine.add(e)
    assert engine.tick(1_800_000_002_000).clients == {}
    engine.add(events(20)[-1])
    assert list(engine.tick(1_800_000_004_000).clients) == ["10.0.0.1"]


def test_restored_tier_continues_and_is_released_after_silence():
    engine = Engine(RULES, POLICY)
    for e in events(30):
        engine.add(e)
    now = 1_800_000_003_000
    engine.restore_tier("10.0.0.1", Tier.RESTRICT, now)
    engine.restore_tier("10.9.9.9", Tier.RESTRICT, now)  # unknown client: ignored
    assert engine.tick(now).clients["10.0.0.1"].tier == Tier.RESTRICT
    assert engine.tick(now + 700_000).clients == {} and len(engine) == 0  # quiet clients are forgotten


def test_an_error_in_one_client_does_not_affect_others(monkeypatch):
    engine = Engine(RULES, POLICY)
    for e in events(30) + events(30, ip="10.0.0.2"):
        engine.add(e)
    broken = engine._clients["10.0.0.1"].window
    monkeypatch.setattr(ClientWindow, "features", lambda self, now, original=ClientWindow.features:
                        1 / 0 if self is broken else original(self, now))
    now = 1_800_000_003_000
    assert list(engine.tick(now).clients) == ["10.0.0.2"] and engine.failed == 1
    # The client collects new evidence and is scored again.
    for e in events(30, start_ms=now):
        engine.add(e)
    assert set(engine.tick(now + 3000).clients) == {"10.0.0.1", "10.0.0.2"} and engine.failed == 1


def test_client_limit():
    engine = Engine(RULES, POLICY, max_clients=3)
    for i in (1, 2, 3, 1, 4):
        engine.add(events(1, ip=f"10.0.0.{i}")[0])
    assert engine.clients() == ["10.0.0.3", "10.0.0.1", "10.0.0.4"] and engine.evicted == 1


def test_a_tick_with_a_thousand_clients_is_fast():
    engine = Engine(RULES, POLICY)
    for i in range(1000):
        for e in events(60, ip=f"10.1.{i // 250}.{i % 250}"):
            engine.add(e)
    durations = []
    for i in range(3):
        start = time.perf_counter()
        assert len(engine.tick(1_800_000_006_000 + i).clients) == 1000
        durations.append(time.perf_counter() - start)
    assert min(durations) < 0.5


def test_simulated_events_have_the_stream_format():
    log = log_of("A1", seconds=60)
    assert all(tuple(f) == EVENT_FIELDS and f["rid"] == label["rid"] for _, f, label in log)
    assert [entry[0] for entry in log] == sorted(entry[0] for entry in log)
    assert id_milliseconds("12-3") == 12
    refused = [f for _, f, _ in log_of("A5", seconds=60) if f["decision"] == "deny"]
    assert refused and {f["status"] for f in refused} == {"429"}
    assert len(FEATURE_NAMES) == np.array(engine_row()).size


def engine_row():
    engine = Engine(RULES, POLICY)
    for e in events(25):
        engine.add(e)
    return engine.tick(1_800_000_003_000).clients["10.0.0.1"].features
