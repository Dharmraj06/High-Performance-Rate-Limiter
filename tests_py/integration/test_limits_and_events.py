"""Limits, risk tiers, the event stream, and what happens without Redis."""

import random
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import support
from riskgate.events import EVENT_FIELDS, STREAM_KEY

# A slow refill makes the number of allowed requests exact.
SLOW = {"BASE_CAPACITY": 8, "BASE_RATE": 0.5, "LOGIN_CAPACITY": 3, "LOGIN_RATE": 0.05}


@pytest.fixture(scope="module")
def limited(redis, upstream):
    with support.gateway(upstream.server_port, TRUSTED_PROXIES="127.0.0.1", **SLOW) as gateway:
        yield gateway


def events_of(redis, request_ids, seconds=5.0):
    """Waits for the events of these requests."""
    wanted = set(request_ids)

    def find():
        found = {f["rid"]: f for _, f in redis.xrevrange(STREAM_KEY, count=20_000) if f["rid"] in wanted}
        return found if len(found) == len(wanted) else None

    return support.wait_for(find, seconds, f"{len(wanted)} events")


def statuses(client, ip, count, path="/products/1"):
    return [client.get(path, ip).status for _ in range(count)]


def test_each_client_has_its_own_limit(limited):
    client = limited.client()
    first, second = support.new_ip(), support.new_ip()
    assert statuses(client, first, 10) == [200] * 8 + [429] * 2
    assert statuses(client, second, 8) == [200] * 8
    refused = client.get("/", first)
    assert 1 <= int(refused.headers["Retry-After"]) <= 2
    assert refused.json() == {"error": "rate_limited"}
    client.close()


def test_forged_address_does_not_help(redis, upstream):
    source = f"127.{random.randrange(1, 255)}.{random.randrange(256)}.{random.randrange(1, 255)}"
    with support.gateway(upstream.server_port, **SLOW) as gateway:  # trusts nobody
        client = gateway.client(source)
        assert [client.get("/", support.new_ip()).status for _ in range(10)] == [200] * 8 + [429] * 2
        client.close()


def test_tier_is_enforced_and_released(limited, redis):
    client = limited.client()
    ip, other = support.new_ip(), support.new_ip()
    assert statuses(client, ip, 1) == [200]
    redis.set(f"rg:risk:{ip}", "RESTRICT", px=1500)
    assert statuses(client, ip, 5) == [200] * 2 + [429] * 3
    refused = client.get("/", ip)
    assert 9 <= int(refused.headers["Retry-After"]) <= 10
    assert events_of(redis, [refused.headers["X-Request-Id"]]).popitem()[1]["tier"] == "RESTRICT"
    assert statuses(client, other, 8) == [200] * 8  # nobody else is affected

    support.wait_for(lambda: not redis.exists(f"rg:risk:{ip}"), message="the tier to expire")
    after = client.get("/", ip)
    assert events_of(redis, [after.headers["X-Request-Id"]]).popitem()[1]["tier"] == "NORMAL"
    client.close()


def test_login_limit(limited):
    client = limited.client()
    ip = support.new_ip()

    def login():
        return client.send("POST", "/login", b"username=u&password=p", {
            "X-Forwarded-For": ip, "Content-Type": "application/x-www-form-urlencoded"}).status

    assert [login() for _ in range(5)] == [200] * 3 + [429] * 2
    assert statuses(client, ip, 6) == [200] * 5 + [429]
    client.close()


@pytest.mark.parametrize("target", ["/LOGIN", "/./login", "/x/../login", "/%6Cogin", "/login%00", "/login;v=1",
                                    "http://a/login"])
def test_login_limit_covers_other_spellings(limited, redis, target):
    client = limited.client()
    ip = support.new_ip()
    replies = [client.send("POST", target, b"x", {"X-Forwarded-For": ip}) for _ in range(5)]
    client.close()
    assert [r.status for r in replies] == [200] * 3 + [429] * 2
    assert replies[0].json()["target"] == target  # the API still gets what was sent
    events = events_of(redis, [r.headers["X-Request-Id"] for r in replies])
    assert {e["tpl"] for e in events.values()} == {"/login"}  # so the risk service sees logins too


def test_event_contents(limited, redis):
    client = limited.client()
    ip = support.new_ip()
    before = time.time() * 1000
    reply = client.send("POST", "/users/7/orders/42?coupon=SECRETQUERY", b"SECRETBODY",
                        {"X-Forwarded-For": ip, "Authorization": "Bearer SECRETTOKEN"})
    rid = reply.headers["X-Request-Id"]
    event = events_of(redis, [rid])[rid]
    assert tuple(event) == EVENT_FIELDS
    assert abs(int(event.pop("ts")) - before) < 6000  # allows for a wall clock step
    assert 0 < int(event.pop("lat_us")) < 5_000_000
    assert len(event.pop("path_h")) == 16
    assert event == {"rid": rid, "ip": ip, "method": "POST", "tpl": "/users/{id}/orders/{id}", "obj_id": "42",
                     "status": "200", "decision": "allow", "tier": "NORMAL"}
    client.close()


def test_every_kind_of_answer_is_recorded(limited, redis):
    client = limited.client()
    ip = support.new_ip()
    replies = [client.get("/missing", ip), client.get("/" + "x" * 3000, ip),
               client.send("HEAD", "/", headers={"X-Forwarded-For": ip}),
               client.send("POST", "/", b"z" * 2_000_000, {"X-Forwarded-For": ip})]
    client.close()
    events = events_of(redis, [r.headers["X-Request-Id"] for r in replies])
    assert [int(events[r.headers["X-Request-Id"]]["status"]) for r in replies] == [404, 414, 200, 413]


def test_a_thousand_requests_give_a_thousand_events(redis, upstream):
    with support.gateway(upstream.server_port, TRUSTED_PROXIES="127.0.0.1") as gateway:
        def send(count):
            client = gateway.client()
            ip = support.new_ip()
            replies = [client.get("/products/1", ip) for _ in range(count)]
            client.close()
            return [(r.headers["X-Request-Id"], r.status) for r in replies]

        with ThreadPoolExecutor(8) as pool:
            sent = dict(pair for part in pool.map(send, [125] * 8) for pair in part)
        # Stop at once: whatever is still queued must be sent before the exit.
        assert gateway.stop() == 0
    prefix = next(iter(sent))[:16]
    recorded = [f for _, f in redis.xrevrange(STREAM_KEY, count=20_000) if f["rid"].startswith(prefix)]
    assert len(recorded) == len(sent) == 1000
    assert {f["rid"]: int(f["status"]) for f in recorded} == sent
    assert {"200", "429"} == {f["status"] for f in recorded}


@pytest.mark.parametrize("failure", ["stalled", "closed"])
def test_redis_outage(redis, upstream, relay, failure):
    with support.gateway(upstream.server_port, TRUSTED_PROXIES="127.0.0.1", REDIS_PORT=relay.port,
                         REDIS_TIMEOUT_MS=50, REDIS_RETRY_MS=300, EVENT_QUEUE_CAPACITY=20, **SLOW) as gateway:
        client = gateway.client()
        # Real 50 ms timeout: a busy machine may need a second attempt here.
        support.wait_for(lambda: client.get("/", support.new_ip()).status == 200
                         and gateway.metrics()["gateway_redis_available"] == 1, message="Redis in use")

        relay.set(failure)
        ip = support.new_ip()
        times = []
        answers = []
        for _ in range(60):
            start = time.monotonic()
            answers.append(client.get("/products/1", ip).status)
            times.append(time.monotonic() - start)
        assert set(answers) == {200, 429}  # still serving, and still limiting
        assert 8 <= answers.count(200) <= 10
        assert max(times) < 0.3
        assert sorted(times)[30] < 0.02  # most requests do not wait for Redis at all
        metrics = gateway.metrics()
        assert metrics["gateway_redis_available"] == 0
        assert metrics["gateway_limiter_fallback_total"] >= 58
        support.wait_for(lambda: gateway.metrics()["gateway_events_dropped_total"] > 0, message="dropped events")
        assert gateway.metrics()["gateway_event_queue_size"] <= 20

        relay.set("up")
        relay.close_connections()

        def recovered():
            client.get("/", support.new_ip())
            return gateway.metrics()["gateway_redis_available"] == 1

        support.wait_for(recovered, message="Redis to be used again")
        reply = client.get("/", support.new_ip())
        events_of(redis, [reply.headers["X-Request-Id"]])
        client.close()


def test_closed_idle_connections_are_replaced(redis, upstream, relay):
    """After a quick Redis restart, no request should need the fallback."""
    with support.gateway(upstream.server_port, TRUSTED_PROXIES="127.0.0.1", REDIS_PORT=relay.port,
                         **SLOW) as gateway:
        client = gateway.client()
        ip = support.new_ip()
        assert statuses(client, ip, 3) == [200] * 3
        relay.close_connections()
        time.sleep(0.05)
        assert statuses(client, ip, 7) == [200] * 5 + [429] * 2
        assert gateway.metrics()["gateway_limiter_fallback_total"] == 0
        client.close()


def test_start_and_stop_without_redis(upstream):
    with support.gateway(upstream.server_port, TRUSTED_PROXIES="127.0.0.1", REDIS_PORT=support.free_port(),
                         **SLOW) as gateway:
        client = gateway.client()
        assert statuses(client, support.new_ip(), 10) == [200] * 8 + [429] * 2
        client.close()
        assert gateway.stop() == 0


def test_conventional_mode_ignores_tiers(redis, upstream):
    with support.gateway(upstream.server_port, GATEWAY_MODE="conventional", TRUSTED_PROXIES="127.0.0.1",
                         **SLOW) as gateway:
        client = gateway.client()
        ip = support.new_ip()
        redis.set(f"rg:risk:{ip}", "RESTRICT", ex=20)
        assert statuses(client, ip, 10) == [200] * 8 + [429] * 2
        client.close()
