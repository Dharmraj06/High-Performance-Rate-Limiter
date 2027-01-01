"""Clients that attack the gateway itself: slow connections, hidden requests and forged addresses."""

import contextlib
import json
import re
import socket
import threading
import time

import pytest

import support

UPGRADE = (b"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
           b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n")
PROXY = "127.9.9.9"  # trusted
ATTACKER = "127.0.0.66"


@contextlib.contextmanager
def connect(port, source="127.0.0.1"):
    with socket.create_connection(("127.0.0.1", port), timeout=10, source_address=(source, 0)) as connection:
        yield connection


def read_all(connection) -> bytes:
    """Everything until the gateway closes the connection."""
    data = b""
    with contextlib.suppress(ConnectionResetError):
        while part := connection.recv(65536):
            data += part
    return data


def statuses(data: bytes) -> list[int]:
    return [int(s) for s in re.findall(rb"HTTP/1\.1 (\d{3}) ", data)]


@pytest.fixture(scope="module")
def gateway(redis, upstream):
    with support.gateway(upstream.server_port, GATEWAY_MODE="passthrough", TRUSTED_PROXIES=PROXY, WORKER_THREADS=8,
                         REQUEST_TIMEOUT_MS=1000, UPSTREAM_TIMEOUT_MS=1000) as gateway:
        yield gateway


@pytest.mark.parametrize("start", [
    b"GET / HTTP/1.1\r\nX-Slow: ",
    b"POST / HTTP/1.1\r\nContent-Length: 1000\r\n\r\n",
    b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3e8\r\n",
], ids=["headers", "body", "chunked"])
def test_slow_request_is_ended(gateway, start):
    """One byte every 0.1 s: httplib's own timeout of 5 s would never be reached."""
    with connect(gateway.port) as slow:
        slow.sendall(start)
        began = time.monotonic()
        slow.settimeout(0.1)
        while time.monotonic() - began < 5:
            try:
                if not slow.recv(1000):
                    break
            except TimeoutError:
                pass
            except ConnectionResetError:
                break
            with contextlib.suppress(OSError):
                slow.sendall(b"a")
        assert 0.8 < time.monotonic() - began < 2


def test_one_address_cannot_occupy_all_threads(gateway):
    before = gateway.metrics()["gateway_connections_refused_total"]
    with contextlib.ExitStack() as stack:
        held = [stack.enter_context(connect(gateway.port, ATTACKER)) for _ in range(4)]
        for connection in held:
            connection.sendall(b"GET / HTTP/1.1\r\nX-Slow: ")
        time.sleep(0.2)
        # More from the same address are refused at once ...
        for _ in range(20):
            began = time.monotonic()
            with connect(gateway.port, ATTACKER) as further:
                assert statuses(read_all(further)) == [503]
            assert time.monotonic() - began < 0.5
        # ... while others are served.
        client = gateway.client()
        began = time.monotonic()
        assert client.get("/").status == 200
        assert time.monotonic() - began < 0.5
        client.close()
    assert gateway.metrics()["gateway_connections_refused_total"] == before + 20

    def served():
        client = gateway.client(ATTACKER)
        with contextlib.suppress(OSError):
            return client.get("/").status == 200
    support.wait_for(served, 5, "the closed connections to be given back")


def test_trusted_proxies_may_hold_many_connections(gateway):
    clients = [gateway.client(PROXY) for _ in range(7)]
    assert [c.get("/", ip="10.1.1.1").status for c in clients] == [200] * 7
    for client in clients:
        client.close()


def test_request_hidden_in_an_upgrade_request(gateway, upstream):
    """The body of an upgrade request is never read, so it must not be executed."""
    hidden = b"GET /hidden HTTP/1.1\r\nHost: a\r\nX-Forwarded-For: 10.0.0.99\r\n\r\n"
    before = upstream.count
    for path in (b"/ws", b"/__gateway/health"):
        with connect(gateway.port, PROXY) as connection:
            connection.sendall(b"GET " + path + b" HTTP/1.1\r\nHost: a\r\n" + UPGRADE +
                               b"Content-Length: %d\r\n\r\n" % len(hidden))
            time.sleep(0.2)
            with contextlib.suppress(OSError):
                connection.sendall(hidden)
            assert len(statuses(read_all(connection))) == 1
    assert upstream.count == before


@pytest.mark.parametrize("broken", [
    b"GET / HTTP/1.1\r\nHost: a\r\nBad Header: x\r\n\r\n",
    b"GET / HTTP/9.9 ?\r\n\r\n",
    b"POST / HTTP/1.1\r\nHost: a\r\nTransfer-Encoding: chunked\r\n\r\nxyz\r\n",
], ids=["header", "request line", "chunk"])
def test_connection_ends_after_a_broken_request(gateway, upstream, broken):
    before = upstream.count
    with connect(gateway.port, PROXY) as connection:
        connection.sendall(broken)
        time.sleep(0.2)
        with contextlib.suppress(OSError):
            connection.sendall(b"0\r\n\r\nGET /hidden HTTP/1.1\r\nHost: a\r\n\r\n")
        assert statuses(read_all(connection)) == [400]
    assert upstream.count == before


@pytest.mark.parametrize("method", [b"POST", b"GET", b"DELETE"])
@pytest.mark.parametrize("length", [b"+%d", b"-%d", b"0x%x", b"%d, 31", b"%d x", b""])
def test_request_hidden_behind_an_invalid_length(gateway, upstream, method, length):
    hidden = b"GET /hidden HTTP/1.1\r\nHost: a\r\n\r\n"
    before = upstream.count
    with connect(gateway.port, PROXY) as connection:
        value = length % len(hidden) if length else b""
        connection.sendall(method + b" / HTTP/1.1\r\nHost: a\r\nContent-Length: " + value + b"\r\n\r\n")
        time.sleep(0.1)
        with contextlib.suppress(OSError):
            connection.sendall(hidden)
        assert statuses(read_all(connection)) == [400]
    assert upstream.count == before


def test_unread_body_of_an_ordinary_refusal_is_skipped(gateway):
    """These connections stay open; the next answer belongs to the next request."""
    client = gateway.client()
    assert client.send("POST", "/x", b"GET /hidden HTTP/1.1\r\n\r\n",
                       {"Content-Type": "multipart/form-data; boundary=b"}).status == 415
    port = client.connection.sock.getsockname()[1]
    assert client.get("/next").json()["target"] == "/next"
    assert client.connection.sock.getsockname()[1] == port
    client.close()


def exchange(gateway, source, headers) -> dict[str, str]:
    """The headers the API received."""
    with connect(gateway.port, source) as connection:
        connection.sendall(b"GET / HTTP/1.1\r\nHost: a\r\nConnection: close\r\n" + headers + b"\r\n")
        return dict((n.lower(), v) for n, v in json.loads(read_all(connection).split(b"\r\n\r\n", 1)[1])["headers"])


@pytest.mark.parametrize("lines, client", [
    (["6.6.6.6", "9.9.9.9"], "9.9.9.9"),
    (["127.0.0.1", "9.9.9.9"], "9.9.9.9"),
    (["6.6.6.6, 9.9.9.9"], "9.9.9.9"),
    (["6.6.6.6", f"9.9.9.9, {PROXY}"], "9.9.9.9"),
    (["6.6.6.6", "7.7.7.7", "9.9.9.9"], "9.9.9.9"),
    ([], PROXY),
])
def test_every_forwarded_for_line_counts(gateway, lines, client):
    headers = "".join(f"X-Forwarded-For: {line}\r\n" for line in lines).encode()
    assert exchange(gateway, PROXY, headers)["x-forwarded-for"] == client


def test_metrics_stay_private_with_two_lines(gateway):
    with connect(gateway.port, PROXY) as connection:
        connection.sendall(b"GET /__gateway/metrics HTTP/1.1\r\nConnection: close\r\n"
                           b"X-Forwarded-For: 127.0.0.1\r\nX-Forwarded-For: 9.9.9.9\r\n\r\n")
        assert statuses(read_all(connection)) == [404]


@pytest.mark.parametrize("source", ["127.0.0.1", PROXY])
def test_other_address_headers_are_removed(gateway, source):
    names = ("X-Real-IP", "Forwarded", "X-Client-IP", "True-Client-IP", "CF-Connecting-IP")
    seen = exchange(gateway, source, "".join(f"{n}: 6.6.6.6\r\n" for n in names).encode() + b"X-Kept: yes\r\n")
    assert not {n.lower() for n in names} & set(seen)
    assert seen["x-forwarded-for"] == source and seen["x-kept"] == "yes"


def test_dripping_upstream_is_ended(redis):
    """An API that sends a byte every 0.1 s and never finishes."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        def drip():
            with contextlib.suppress(OSError):
                while True:
                    connection, _ = server.accept()
                    threading.Thread(target=answer, args=(connection,), daemon=True).start()

        def answer(connection):
            with connection, contextlib.suppress(OSError):
                connection.recv(65536)
                connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n")
                while True:
                    connection.sendall(b"x")
                    time.sleep(0.1)

        threading.Thread(target=drip, daemon=True).start()
        with support.gateway(server.getsockname()[1], GATEWAY_MODE="passthrough", UPSTREAM_TIMEOUT_MS=500) as gateway:
            client = gateway.client()
            for method in ("GET", "POST"):
                began = time.monotonic()
                assert client.send(method, "/stream").status == 504
                assert 0.4 < time.monotonic() - began < 1.5
            client.close()
