"""Real processes and small servers for the integration tests.

Redis is always RiskGate's instance on 6390. Outages are simulated by a relay
in front of it, so that tests can run in parallel and nothing is stopped.
"""

import contextlib
import gzip
import http.client
import json
import os
import random
import selectors
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATEWAY = ROOT / os.environ.get("RISKGATE_BUILD_DIR", "build-release") / "riskgate_gateway"
REDIS_PORT = 6390


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def new_ip(block: int = 200) -> str:
    """An address no other test uses."""
    return f"10.{block + random.randrange(50)}.{random.randrange(256)}.{random.randrange(1, 255)}"


def wait_for(condition, seconds=10.0, message="condition"):
    deadline = time.monotonic() + seconds
    while True:
        value = condition()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {message}")
        time.sleep(0.02)


class Reply:
    def __init__(self, response: http.client.HTTPResponse):
        self.status = response.status
        self.headers = response.headers
        self.body = response.read()

    def json(self):
        return json.loads(self.body)


class Client:
    """Keeps one connection open and sends targets exactly as given."""

    def __init__(self, port: int, source: str | None = None):
        self.connection = http.client.HTTPConnection(
            "127.0.0.1", port, timeout=10, source_address=(source, 0) if source else None)

    def send(self, method: str, target: str, body: bytes | None = None, headers: dict | None = None) -> Reply:
        self.connection.request(method, target, body, headers or {})
        return Reply(self.connection.getresponse())

    def get(self, target: str, ip: str | None = None) -> Reply:
        return self.send("GET", target, headers={"X-Forwarded-For": ip} if ip else None)

    def close(self):
        self.connection.close()


class Gateway:
    def __init__(self, port: int, process: subprocess.Popen):
        self.port = port
        self.process = process

    def client(self, source: str | None = None) -> Client:
        return Client(self.port, source)

    def metrics(self) -> dict[str, float]:
        client = self.client()
        text = client.get("/__gateway/metrics").body.decode()
        client.close()
        return {name: float(value) for name, value in
                (line.rsplit(" ", 1) for line in text.splitlines() if not line.startswith("#"))}

    def stop(self) -> int:
        self.process.send_signal(signal.SIGTERM)
        return self.process.wait(10)


@contextlib.contextmanager
def running(command: list, port: int, path: str, env: dict | None = None):
    """Starts a server, waits until it answers, and stops it afterwards."""
    process = subprocess.Popen([str(c) for c in command], cwd=ROOT, env={**os.environ, **(env or {})},
                               stdout=subprocess.DEVNULL)
    try:
        def ready():
            assert process.poll() is None, f"{command[0]} exited with {process.returncode}"
            with contextlib.suppress(OSError):
                client = Client(port)
                try:
                    return client.get(path).status == 200
                finally:
                    client.close()

        wait_for(ready, 15, f"{command[0]} on port {port}")
        yield process
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


@contextlib.contextmanager
def gateway(upstream_port: int, **settings):
    port = free_port()
    env = {"GATEWAY_PORT": str(port), "UPSTREAM_PORT": str(upstream_port), "REDIS_PORT": str(REDIS_PORT),
           "REDIS_TIMEOUT_MS": "1000", "WORKER_THREADS": "16", **{k: str(v) for k, v in settings.items()}}
    with running([GATEWAY], port, "/__gateway/health", env) as process:
        yield Gateway(port, process)


@contextlib.contextmanager
def demo_api():
    port = free_port()
    with running([sys.executable, "-m", "uvicorn", "riskgate.demo_api.app:app", "--port", port,
                  "--no-access-log", "--log-level", "warning", "--timeout-keep-alive", "75"], port, "/status"):
        yield port


class _EchoHandler(BaseHTTPRequestHandler):
    """Answers with the request it received."""

    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def handle_any(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        self.server.count += 1
        status = 200
        extra = [("X-Upstream", "yes"), ("Set-Cookie", "a=1"), ("Set-Cookie", "b=2"), ("X-Request-Id", "upstream")]
        content = json.dumps({"method": self.command, "target": self.requestline.split(" ")[1], "headers": self.headers.items(),
                              "body": body.decode("latin-1"), "connection": self.client_address[1]}).encode()
        path = self.path.split("?")[0]
        if path == "/drop-first" and self.path not in self.server.dropped:
            self.server.dropped.add(self.path)
            self.close_connection = True  # without any answer
            return
        if path == "/slow":
            time.sleep(1)
        elif path == "/redirect":
            status, extra = 302, [("Location", "/elsewhere")]
        elif path == "/gzip":
            content = gzip.compress(b"compressed text", mtime=0)
            extra = [("Content-Encoding", "gzip")]
        elif path == "/missing":
            status = 404
        elif path == "/empty":
            status, content = 204, b""
        elif path == "/hangup":
            self.close_connection = True  # without telling the client
        self.send_response(status)
        for name, value in extra:
            self.send_header(name, value)
        if status != 204:
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = handle_any


@contextlib.contextmanager
def echo_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _EchoHandler)
    server.daemon_threads = True
    server.count = 0
    server.dropped = set()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


class RedisRelay:
    """Forwards to Redis; can stop answering or refuse connections on demand."""

    def __init__(self):
        self.mode = "up"
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port = self._listener.getsockname()[1]
        self._pairs: list[tuple[socket.socket, socket.socket]] = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                near, _ = self._listener.accept()
            except OSError:
                return
            if self.mode == "closed":
                near.close()
                continue
            far = socket.create_connection(("127.0.0.1", REDIS_PORT))
            self._pairs.append((near, far))
            threading.Thread(target=self._forward, args=(near, far), daemon=True).start()

    def _forward(self, near, far):
        selector = selectors.DefaultSelector()
        selector.register(near, selectors.EVENT_READ, far)
        selector.register(far, selectors.EVENT_READ, near)
        with contextlib.suppress(OSError), near, far:
            while True:
                for key, _ in selector.select():
                    data = key.fileobj.recv(65536)
                    if not data:
                        return
                    while self.mode == "stalled":
                        time.sleep(0.01)
                    key.data.sendall(data)

    def close_connections(self):
        for pair in self._pairs:
            for s in pair:
                with contextlib.suppress(OSError):
                    s.shutdown(socket.SHUT_RDWR)
        self._pairs.clear()

    def set(self, mode: str):
        self.mode = mode
        if mode == "closed":
            self.close_connections()

    def close(self):
        self.set("closed")
        self._listener.close()
