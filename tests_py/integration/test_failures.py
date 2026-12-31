"""The whole system during failures: the gateway must keep serving legitimate clients.

One test per failure of the roadmap's list. Gateway, risk service, Redis and
upstream are real processes; details of each part are tested in the other files.
"""

import contextlib
import json
import signal
import sys
import threading
import time

import pytest

import support
from riskgate.model_io import save_model

ATTACKER, NEIGHBOUR = "10.9.0.1", "10.9.0.2"
SETTINGS = {"BASE_CAPACITY": 20, "BASE_RATE": 3, "REDIS_TIMEOUT_MS": 200, "REDIS_RETRY_MS": 200}


@pytest.fixture(scope="module")
def model(tmp_path_factory):
    directory = tmp_path_factory.mktemp("model")
    save_model(directory, "rules", json.dumps({"not_found_ratio_600": 0.3}).encode(), throttle_at=1.0,
               restrict_at=1.0, training={})
    return directory


class Neighbour(threading.Thread):
    """A legitimate client that sends two requests per second, whatever happens."""

    def __init__(self, gateway):
        super().__init__(daemon=True)
        self._client = gateway.client()
        self._stopping = threading.Event()
        self.answers: list[tuple[float, int, float]] = []  # time, status (0: none), seconds

    def run(self):
        while not self._stopping.wait(0.5):
            started = time.monotonic()
            try:
                status = self._client.get("/products/1", NEIGHBOUR).status
            except OSError:
                status = 0
            self.answers.append((started, status, time.monotonic() - started))

    def stop(self):
        self._stopping.set()
        self.join(15)

    def assert_served(self, expected=(200,)):
        assert len(self.answers) >= 3
        assert {status for _, status, _ in self.answers} <= set(expected)
        assert max(seconds for *_, seconds in self.answers) < 1


@contextlib.contextmanager
def risk_service(prefix, model, redis_port=support.REDIS_PORT):
    port = support.free_port()
    env = {"RISK_PORT": str(port), "REDIS_PORT": str(redis_port), "REDIS_PREFIX": prefix, "MODEL_DIR": str(model),
           "TICK_SECONDS": "0.2", "TIER_TTL_SECONDS": "2"}
    with support.running([sys.executable, "-m", "riskgate.service"], port, "/health/live", env) as process:
        process.http_port = port
        yield process


@contextlib.contextmanager
def system(upstream_port, prefix, **settings):
    with support.gateway(upstream_port, TRUSTED_PROXIES="127.0.0.1", REDIS_PREFIX=prefix,
                         **{**SETTINGS, **settings}) as gateway:
        neighbour = Neighbour(gateway)
        neighbour.start()
        try:
            yield gateway, neighbour
        finally:
            neighbour.stop()


def tier(redis, prefix):
    return redis.get(f"{prefix}risk:{ATTACKER}")


def attack(gateway, seconds=0.0, requests=1):
    """Sends scans for missing pages; returns how many were admitted."""
    client = gateway.client()
    admitted, deadline = 0, time.monotonic() + seconds
    while requests > 0 or time.monotonic() < deadline:
        admitted += client.get(f"/missing?{time.monotonic_ns()}", ATTACKER).status == 404
        requests -= 1
        time.sleep(0.02)
    client.close()
    return admitted


def wait_until_restricted(gateway, redis, prefix):
    def restricted():
        attack(gateway, requests=10)
        return tier(redis, prefix) == "RESTRICT"

    support.wait_for(restricted, 20, "the attacker to be restricted")


def test_risk_service_stops(redis, prefix, model, upstream):
    with system(upstream.server_port, prefix) as (gateway, neighbour), risk_service(prefix, model) as service:
        wait_until_restricted(gateway, redis, prefix)
        assert attack(gateway, requests=50) <= 3
        service.kill()
        support.wait_for(lambda: tier(redis, prefix) is None, 5, "the tier to expire")
        time.sleep(1)  # refills a few tokens at the conventional rate
        admitted = attack(gateway, seconds=3)
        assert 4 <= admitted <= 25  # only the conventional limit is left: 3 per second
    neighbour.assert_served()


def test_risk_service_restarts(redis, prefix, model, upstream):
    with system(upstream.server_port, prefix) as (gateway, neighbour):
        with risk_service(prefix, model) as service:
            wait_until_restricted(gateway, redis, prefix)
            service.kill()
        with risk_service(prefix, model):
            # It knows the attacker from the stream; five more requests confirm it.
            support.wait_for(lambda: attack(gateway) + 1 and tier(redis, prefix) == "RESTRICT", 10,
                             "the attacker to be restricted again")
    neighbour.assert_served()


def test_risk_service_without_a_model(redis, prefix, tmp_path, upstream):
    with system(upstream.server_port, prefix) as (gateway, neighbour), risk_service(prefix, tmp_path) as service:
        admitted = attack(gateway, seconds=2, requests=60)
        assert 20 <= admitted <= 35 and tier(redis, prefix) is None  # conventional limits work
        health = support.Client(service.http_port)
        assert health.get("/health/ready").status == 503
        health.close()
    neighbour.assert_served()


def test_consumer_falls_behind(redis, prefix, model, upstream):
    with system(upstream.server_port, prefix) as (gateway, neighbour), risk_service(prefix, model) as service:
        wait_until_restricted(gateway, redis, prefix)
        service.send_signal(signal.SIGSTOP)
        try:
            support.wait_for(lambda: tier(redis, prefix) is None, 5, "the tier to expire")
            attack(gateway, seconds=1)
            published = gateway.metrics()["gateway_events_published_total"]
            assert published > 0 and gateway.metrics()["gateway_events_dropped_total"] == 0
        finally:
            service.send_signal(signal.SIGCONT)
        wait_until_restricted(gateway, redis, prefix)
    neighbour.assert_served()


def test_event_queue_overflows(redis, prefix, upstream):
    with system(upstream.server_port, prefix, EVENT_QUEUE_CAPACITY=3, BASE_CAPACITY=5000) as (gateway, neighbour):
        client = gateway.client()

        def overflow():
            statuses = {client.get("/products/1", support.new_ip()).status for _ in range(200)}
            assert statuses == {200}  # a lost event never costs a request
            return gateway.metrics()["gateway_events_dropped_total"] > 0

        support.wait_for(overflow, message="dropped events")
        client.close()
        metrics = gateway.metrics()
        assert metrics["gateway_redis_available"] == 1 and metrics["gateway_event_queue_size"] <= 3
        support.wait_for(lambda: len(neighbour.answers) >= 3, message="the neighbour")
    neighbour.assert_served()


@pytest.mark.parametrize("failure", ["closed", "stalled"])
def test_redis_fails(redis, prefix, model, upstream, relay, failure):
    with system(upstream.server_port, prefix, REDIS_PORT=relay.port) as (gateway, neighbour), \
            risk_service(prefix, model, relay.port):
        wait_until_restricted(gateway, redis, prefix)
        relay.set(failure)
        support.wait_for(lambda: attack(gateway) + 1 and gateway.metrics()["gateway_redis_available"] == 0,
                         message="the fallback")
        admitted = attack(gateway, seconds=3, requests=60)
        assert 5 <= admitted <= 40  # the in-memory limit still applies
        relay.set("up")
        relay.close_connections()
        support.wait_for(lambda: attack(gateway) + 1 and gateway.metrics()["gateway_redis_available"] == 1,
                         message="Redis to be used again")
        wait_until_restricted(gateway, redis, prefix)
    neighbour.assert_served()


def test_upstream_stops(redis, prefix, model):
    command = [sys.executable, "-m", "uvicorn", "riskgate.demo_api.app:app", "--no-access-log", "--port"]
    port = support.free_port()
    with system(port, prefix) as (gateway, neighbour), risk_service(prefix, model):
        with support.running([*command, port], port, "/status"):
            time.sleep(1.2)
            up = len(neighbour.answers)
            assert neighbour.answers[-1][1] == 200
        time.sleep(1.2)
        assert neighbour.answers[-1][1] == 502
        client = gateway.client()
        assert client.get("/__gateway/health").status == 200
        # Limits do not depend on the upstream.
        statuses = [client.get("/products/1", support.new_ip(100) if i == 0 else ATTACKER).status for i in range(40)]
        assert statuses[0] == 502 and statuses[-1] == 429
        client.close()
        with support.running([*command, port], port, "/status"):
            support.wait_for(lambda: neighbour.answers[-1][1] == 200, message="recovery")
        assert up >= 1 and gateway.metrics()["gateway_upstream_errors_total"] > 0
    neighbour.assert_served(expected=(200, 502))
