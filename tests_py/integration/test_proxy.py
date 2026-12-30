"""The gateway as a reverse proxy: what arrives upstream and what comes back."""

import gzip
import os
import socket
import subprocess
import time

import pytest

import support
from riskgate.events import STREAM_KEY
from riskgate.training.simulate import describe_path


@pytest.fixture(scope="module")
def proxy(redis, upstream):
    with support.gateway(upstream.server_port, GATEWAY_MODE="passthrough", UPSTREAM_TIMEOUT_MS=400,
                         TRUSTED_PROXIES="127.9.9.9") as gateway:
        yield gateway


@pytest.fixture
def client(proxy):
    client = proxy.client()
    yield client
    client.close()


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
def test_methods(client, method):
    body = b'{"a": 1}' if method in ("POST", "PUT", "PATCH") else None
    reply = client.send(method, "/things/7?x=1", body)
    assert reply.status == 200
    assert reply.json()["method"] == method
    assert reply.json()["body"].encode() == (body or b"")


@pytest.mark.parametrize("target", [
    "/a%2Fb/%E2%82%AC/c%20d?q=a+b%26c&x=%0A&empty=&flag",
    "/line%0Abreak",
    "/dots/../up/./here",
    "//double//slash/",
    "/semi;v=1/@:$!*'(),",
    "/" + "x" * 2047,
])
def test_target_is_not_changed(client, target):
    assert client.send("GET", target).json()["target"] == target


def test_question_mark_without_query_is_dropped(client):
    assert client.send("GET", "/a?").json()["target"] == "/a"  # done by httplib


def test_head(client):
    direct = client.send("GET", "/gzip")
    head = client.send("HEAD", "/gzip")
    assert head.status == 200 and head.body == b""
    assert head.headers["Content-Length"] == str(len(direct.body))
    assert client.send("GET", "/next").status == 200  # the connection is still in step


def test_forms_and_large_bodies(client, upstream):
    form = b"username=a%26b&password=" + b"p" * 100_000
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    assert client.send("POST", "/login", form, headers).json()["body"].encode() == form
    assert client.send("POST", "/x", b"z" * 1024 * 1024).status == 200

    before = upstream.count
    assert client.send("POST", "/x", b"z" * (1024 * 1024 + 1)).status == 413
    assert upstream.count == before
    client.close()
    multipart = {"Content-Type": "multipart/form-data; boundary=b"}
    assert client.send("POST", "/x", b"--b--\r\n", multipart).status == 415
    assert upstream.count == before


def test_request_headers(client):
    reply = client.send("GET", "/", headers={
        "Host": "shop.example", "X-Custom": "kept", "Authorization": "Bearer t", "Accept-Encoding": "br",
        "Connection": "keep-alive", "TE": "trailers", "X-Forwarded-For": "1.2.3.4"})
    seen = {name.lower(): value for name, value in reply.json()["headers"]}
    assert seen["host"] == "shop.example"
    assert seen["x-custom"] == "kept"
    assert seen["authorization"] == "Bearer t"
    assert seen["accept-encoding"] == "br"
    assert seen["x-forwarded-for"] == "127.0.0.1"  # the forged address is replaced
    assert "te" not in seen


def test_response_headers(client):
    replies = [client.send("GET", "/") for _ in range(3)]
    assert replies[0].headers["X-Upstream"] == "yes"
    assert replies[0].headers.get_all("Set-Cookie") == ["a=1", "b=2"]
    ids = [r.headers.get_all("X-Request-Id") for r in replies]
    assert all(len(i) == 1 and i[0] != "upstream" for i in ids)
    assert len({i[0] for i in ids}) == 3


def test_responses_are_not_interpreted(client):
    redirect = client.send("GET", "/redirect")
    assert (redirect.status, redirect.headers["Location"]) == (302, "/elsewhere")
    compressed = client.send("GET", "/gzip")
    assert compressed.headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(compressed.body) == b"compressed text"
    assert client.send("GET", "/empty").status == 204
    ranged = client.send("GET", "/", headers={"Range": "bytes=0-3"})
    assert ranged.status == 200 and ranged.json()["method"] == "GET"


def test_connection_survives_client_errors(client):
    assert client.send("GET", "/missing").status == 404
    port = client.connection.sock.getsockname()[1]
    assert client.send("GET", "/").status == 200
    assert client.connection.sock.getsockname()[1] == port


def test_upstream_closing_its_connection(client):
    for _ in range(20):
        assert client.send("GET", "/hangup").status == 200
    time.sleep(0.2)  # a closed connection is noticed before it is used for a POST
    assert client.send("POST", "/x", b"1").status == 200


def test_only_safe_requests_are_repeated(client, upstream):
    before = upstream.count
    assert client.send("GET", "/drop-first?get").status == 200
    assert upstream.count == before + 2
    # A repeated POST could place an order twice, so the client gets an error.
    assert client.send("POST", "/drop-first?post", b"1").status == 502
    assert upstream.count == before + 3


def test_slow_upstream(client):
    start = time.monotonic()
    assert client.send("GET", "/slow").status == 504
    assert time.monotonic() - start < 0.8  # not tried twice
    assert client.send("GET", "/").status == 200


def test_dead_upstream(redis):
    with support.gateway(support.free_port(), GATEWAY_MODE="passthrough") as gateway:
        client = gateway.client()
        assert client.send("GET", "/").status == 502
        assert client.send("POST", "/", b"x").status == 502
        assert gateway.metrics()["gateway_upstream_errors_total"] == 2
        client.close()


def test_unsupported_requests(client, upstream):
    before = upstream.count
    assert client.send("GET", "/" + "x" * 2048).status == 414
    assert client.send("GET", "/", headers={"Upgrade": "websocket", "Connection": "Upgrade"}).status == 501
    assert upstream.count == before


def test_metrics_are_private(proxy):
    trusted = proxy.client("127.9.9.9")
    assert trusted.get("/__gateway/metrics", ip="10.1.1.1").status == 404
    assert trusted.get("/__gateway/health", ip="10.1.1.1").status == 200
    trusted.close()
    assert "gateway_requests_allowed_total" in proxy.metrics()


@pytest.mark.parametrize("name, value", [("GATEWAY_PORT", "abc"), ("BASE_CAPACITY", "3"), ("GATEWAY_MODE", "off")])
def test_bad_configuration(name, value):
    result = subprocess.run([support.GATEWAY], env={**os.environ, name: value}, capture_output=True, text=True,
                            timeout=5)
    assert result.returncode == 2
    assert result.stderr.startswith("Configuration error: ")


def test_port_in_use():
    with socket.create_server(("127.0.0.1", 0)) as taken:
        port = str(taken.getsockname()[1])
        result = subprocess.run([support.GATEWAY], env={**os.environ, "GATEWAY_PORT": port}, capture_output=True,
                                text=True, timeout=5)
    assert result.returncode == 1
    assert port in result.stderr


@pytest.mark.parametrize("target", [
    "/", "//login/", "/orders/1042?x=1", "/users/7/orders/42/", "/a%2Fb/%E2%82%AC%20", "/f/0123456789abcdef0", "/f/abcdef",
    "/items/123e4567-e89b-12d3-a456-426614174000", "/orders/99999999999999999999", "/.git/config", "/" + "y" * 300,
])
def test_simulator_describes_paths_like_the_gateway(client, redis, target):
    rid = client.send("GET", target).headers["X-Request-Id"]
    event = support.wait_for(lambda: next((f for _, f in redis.xrevrange(STREAM_KEY, count=5000) if f["rid"] == rid),
                                          None), message="the event")
    assert describe_path(target) == (event["tpl"], event["obj_id"], event["path_h"])
