"""The risk service as a real process, fed directly through the event stream."""

import contextlib
import http.client
import json
import os
import subprocess
import sys
import time

import pytest

import support
from riskgate.events import EVENT_FIELDS, parse_event
from riskgate.features import FEATURE_NAMES, ClientWindow
from riskgate.model_io import save_model
from riskgate.policy import Policy
from riskgate.scorers import RulesScorer
from riskgate.service import consumer
from riskgate.service.consumer import RiskLoop
from riskgate.service.engine import Engine

FAST = {"TICK_SECONDS": "0.2", "TIER_TTL_SECONDS": "60"}


class Service:
    def __init__(self, port, process):
        self.port, self.process = port, process

    def get(self, path):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read().decode()
        connection.close()
        is_json = response.headers["Content-Type"] == "application/json"
        return response.status, json.loads(body) if is_json else body

    def ready(self):
        return self.get("/health/ready")[0] == 200

    def metric(self, name):
        return next(float(line.split()[-1]) for line in self.get("/metrics")[1].splitlines()
                    if line.startswith(f"riskgate_{name} "))


@pytest.fixture(scope="module")
def model(tmp_path_factory):
    directory = tmp_path_factory.mktemp("model")
    save_model(directory, "rules", json.dumps({"client_error_ratio_600": 0.4}).encode(), throttle_at=1.0,
               restrict_at=1.05, training={})
    return directory


@contextlib.contextmanager
def service(prefix, model, port=support.REDIS_PORT, **settings):
    http_port = support.free_port()
    env = {"RISK_PORT": str(http_port), "REDIS_PORT": str(port), "REDIS_PREFIX": prefix, "MODEL_DIR": str(model),
           **FAST, **settings}
    with support.running([sys.executable, "-m", "riskgate.service"], http_port, "/health/live", env) as process:
        yield Service(http_port, process)


def publish(redis, prefix, ip, count, status="200", seconds=20.0):
    """Adds requests that were spread over the last `seconds`."""
    now = time.time() * 1000
    with redis.pipeline(transaction=False) as pipe:
        for i in range(count):
            ts = round(now - seconds * 1000 * (count - i) / count)
            pipe.xadd(f"{prefix}events", dict(zip(EVENT_FIELDS, (
                f"r{i}", ts, ip, "GET", "/orders/{id}", f"{i:x}", i, status, "allow", "NORMAL", 900))))
        pipe.execute()


def tighten(redis, prefix, ip):
    """Publishes abuse until the service has restricted the client."""
    def restricted():
        publish(redis, prefix, ip, 6, "403", seconds=0.1)
        time.sleep(0.2)
        return redis.get(f"{prefix}risk:{ip}") == "RESTRICT"

    publish(redis, prefix, ip, 30, "403")
    support.wait_for(restricted, message=f"{ip} to be restricted")


def test_tiers_and_live_features(redis, prefix, model):
    with service(prefix, model) as s:
        support.wait_for(s.ready, message="readiness")
        publish(redis, prefix, "10.0.0.2", 40)
        publish(redis, prefix, "10.0.0.3", 10, "403")
        tighten(redis, prefix, "10.0.0.1")
        assert not redis.exists(f"{prefix}risk:10.0.0.2", f"{prefix}risk:10.0.0.3")
        assert 50_000 < redis.pttl(f"{prefix}risk:10.0.0.1") <= 60_000

        # Live equals offline: recompute from the stream what the service used.
        for ip in ("10.0.0.1", "10.0.0.2"):
            status, live = s.get(f"/clients/{ip}")
            assert status == 200
            window = ClientWindow()
            for _, fields in redis.xrange(f"{prefix}events", max=live["as_of"]["stream_id"]):
                if fields["ip"] == ip:
                    window.add(parse_event(fields))
            offline = window.features(live["as_of"]["now_ms"])
            assert live["features"] == dict(zip(FEATURE_NAMES, offline))
            assert live["requests_600s"] == window.requests
        assert s.get("/clients/10.0.0.1")[1]["reasons"] == ["client_error_ratio_600"]
        assert s.get("/clients/10.0.0.3")[0] == 404  # too few requests
        overview = s.get("/clients?limit=1")[1]
        assert overview["scored"] == 2 and overview["clients"][0]["client"] == "10.0.0.1"

        redis.xadd(f"{prefix}events", {"unexpected": "fields"})
        redis.xadd(f"{prefix}events", {"unexpected": b"\xff"})  # not UTF-8
        support.wait_for(lambda: s.metric("events_malformed_total") == 2, message="the malformed events")
        assert s.ready() and s.metric("tier_changes_total") == 2


def test_restart_replays_and_keeps_tiers(redis, prefix, model):
    ip = "10.0.0.1"
    with service(prefix, model) as s:
        tighten(redis, prefix, ip)
        s.process.kill()
        s.process.wait()
    assert redis.get(f"{prefix}risk:{ip}") == "RESTRICT"
    redis.pexpire(f"{prefix}risk:{ip}", 30_000)
    with service(prefix, model) as s:
        support.wait_for(lambda: s.ready() and s.metric("ticks_total") > 0, message="the first tick")
        assert s.metric("events_total") == redis.xlen(f"{prefix}events")
        assert s.get(f"/clients/{ip}")[1]["tier"] == "RESTRICT"
        assert s.metric("tier_changes_total") == 0  # never released in between
        assert redis.pttl(f"{prefix}risk:{ip}") > 50_000  # renewed


def test_tiers_expire_when_the_service_dies(redis, prefix, model):
    with service(prefix, model, TIER_TTL_SECONDS="1") as s:
        tighten(redis, prefix, "10.0.0.1")
        time.sleep(1.5)
        assert redis.exists(f"{prefix}risk:10.0.0.1")  # renewed while it runs
        s.process.kill()
        support.wait_for(lambda: not redis.exists(f"{prefix}risk:10.0.0.1"), 5, "the tier to expire")


@pytest.mark.parametrize("damage", ["missing", "damaged"])
def test_unusable_model(redis, prefix, tmp_path, damage):
    if damage == "damaged":
        save_model(tmp_path, "rules", b'{"rate_60": 5}', throttle_at=1.0, restrict_at=1.0, training={})
        (tmp_path / "model.json").write_text('{"rate_60": 1}')
    with service(prefix, tmp_path) as s:
        publish(redis, prefix, "10.0.0.1", 100, "403")
        time.sleep(1)
        assert s.get("/health/live")[0] == 200
        status, body = s.get("/health/ready")
        assert status == 503 and "Cannot use the model" in body["problem"]
        assert s.metric("ready") == 0
        assert s.get("/clients")[1] == {"scored": 0, "clients": []}
        assert not redis.exists(f"{prefix}risk:10.0.0.1")


def test_observe_only(redis, prefix, model):
    with service(prefix, model, WRITE_TIERS="false") as s:
        publish(redis, prefix, "10.0.0.1", 30, "403")
        support.wait_for(s.ready, message="readiness")

        def restricted():
            publish(redis, prefix, "10.0.0.1", 6, "403", seconds=0.1)
            time.sleep(0.2)
            return s.get("/clients/10.0.0.1")[1].get("tier") == "RESTRICT"

        support.wait_for(restricted, message="the decision")
        assert not redis.exists(f"{prefix}risk:10.0.0.1")


@pytest.mark.parametrize("failure", ["closed", "stalled"])
def test_redis_outage(redis, prefix, model, relay, failure):
    with service(prefix, model, port=relay.port) as s:
        tighten(redis, prefix, "10.0.0.1")
        relay.set(failure)
        support.wait_for(lambda: not s.ready(), 20, "the outage to be noticed")
        assert s.get("/health/live")[0] == 200
        redis.delete(f"{prefix}risk:10.0.0.1")
        relay.set("up")
        relay.close_connections()
        support.wait_for(s.ready, 15, "recovery")
        support.wait_for(lambda: redis.get(f"{prefix}risk:10.0.0.1") == "RESTRICT", message="the tier to be back")


def test_lag_guard(redis, prefix, monkeypatch):
    """Behind by more than 10 s: no ticks until the lag is below 2 s."""
    monkeypatch.setattr(consumer, "STREAM_KEY", f"{prefix}events")
    policy = Policy(1.0, 1.0)
    loop = RiskLoop(redis, Engine(RulesScorer({"rate_60": 5}), policy), policy)
    seconds, _ = redis.time()

    def add_event(age):
        return redis.xadd(f"{prefix}events", {"rid": "r"}, id=f"{(seconds - age) * 1000}-*")

    loop._position = add_event(100)
    loop._update_lag()
    assert loop.caught_up and loop.stats.lag_seconds == 0  # nothing unread, however old

    add_event(6)
    loop._update_lag()
    assert loop.caught_up and 5 < loop.stats.lag_seconds < 10
    loop._position = f"{(seconds - 100) * 1000}-5"
    redis.delete(f"{prefix}events")
    add_event(30)
    loop._update_lag()
    assert not loop.caught_up
    loop._position = add_event(5)
    add_event(4)
    loop._update_lag()
    assert not loop.caught_up  # 4 s is still too much to resume
    loop._position = add_event(1)
    loop._update_lag()
    assert loop.caught_up


def test_a_scan_that_stops_does_not_end_the_service(redis, prefix, model):
    """300 missing paths over 100 s, long enough ago that only the last ones are in the window."""
    now = time.time() * 1000
    with redis.pipeline(transaction=False) as pipe:
        for i in range(300):
            pipe.xadd(f"{prefix}events", dict(zip(EVENT_FIELDS, (
                f"r{i}", round(now - 680_000 + i * 333), "10.0.0.9", "GET", f"/missing/{i}", f"{i:x}", "", "404",
                "allow", "NORMAL", 900))))
        pipe.execute()
    with service(prefix, model) as s:
        support.wait_for(s.ready, message="readiness")
        assert s.get("/clients/10.0.0.9")[0] == 200 or s.metric("ticks_total") == 0
        ticks = s.metric("ticks_total")
        support.wait_for(lambda: s.metric("ticks_total") > ticks + 5, message="further ticks")
        assert s.get("/clients/10.0.0.9")[1]["features"]["template_diversity_600"] == 0
        assert s.ready() and s.metric("clients_failed_total") == 0
        tighten(redis, prefix, "10.0.0.1")  # the others are still protected


def test_unexpected_error_ends_the_process(redis, prefix, model):
    """Otherwise it would keep running without protecting anybody."""
    code = ("import riskgate.service.engine as e, riskgate.service.__main__ as m\n"
            "def tick(self, now): raise KeyError('unexpected')\n"
            "e.Engine.tick = tick\n"
            "m.main()")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30, cwd=support.ROOT,
                            env={**os.environ, "RISK_PORT": str(support.free_port()), "REDIS_PREFIX": prefix,
                                 "REDIS_PORT": str(support.REDIS_PORT), "MODEL_DIR": str(model), **FAST})
    assert result.returncode == 1
    assert "KeyError: 'unexpected'" in result.stderr and "no longer maintained" in result.stderr


def test_no_ticks_while_behind(redis, prefix, monkeypatch):
    monkeypatch.setattr(consumer, "STREAM_KEY", f"{prefix}events")
    policy = Policy(1.0, 1.0)
    loop = RiskLoop(redis, Engine(RulesScorer({"rate_60": 5}), policy), policy, tick_seconds=0.05)
    read = loop._read
    monkeypatch.setattr(loop, "_read", lambda **_: time.sleep(0.01))  # a consumer that is too slow
    redis.xadd(f"{prefix}events", {"rid": "r"}, id=f"{(redis.time()[0] - 30) * 1000}-0")
    loop.start()
    try:
        support.wait_for(lambda: loop.stats.lag_seconds > 20, message="the lag to be measured")
        time.sleep(0.3)
        assert loop.stats.ticks == 0 and "behind" in loop.problem()
        monkeypatch.setattr(loop, "_read", read)
        support.wait_for(lambda: loop.stats.ticks > 0 and loop.problem() is None, message="ticks after catching up")
    finally:
        loop.stop()
        loop.join(5)


@pytest.mark.parametrize("name, value", [("SCORER", "magic"), ("WRITE_TIERS", "maybe"), ("TICK_SECONDS", "x"),
                                         ("TIER_TTL_SECONDS", "1")])
def test_bad_configuration(name, value):
    result = subprocess.run([sys.executable, "-m", "riskgate.service"], env={**os.environ, name: value},
                            capture_output=True, text=True, timeout=30, cwd=support.ROOT)
    assert result.returncode == 1 and result.stderr.startswith("Configuration error: ")
