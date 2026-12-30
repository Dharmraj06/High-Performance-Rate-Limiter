"""Real processes and small servers for the integration tests.

Redis is always RiskGate's instance on 6390. Outages are simulated by a relay
in front of it, so that tests can run in parallel and nothing is stopped. Tests
that run the risk service use a Redis prefix of their own (`prefix` fixture);
otherwise it would also tighten the clients of other tests.
"""

import contextlib
import gzip
import http.client
import json
import random
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from riskgate.evaluation.processes import GATEWAY, REDIS_PORT, ROOT, RedisRelay, free_port, running, wait_for  # noqa: F401


def new_ip(block: int = 200) -> str:
    """An address no other test uses."""
    return f"10.{block + random.randrange(50)}.{random.randrange(256)}.{random.randrange(1, 255)}"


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
