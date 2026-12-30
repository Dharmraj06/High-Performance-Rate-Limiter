"""Starts and stops real processes, for the demo and the integration tests."""

import contextlib
import http.client
import os
import selectors
import socket
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATEWAY = ROOT / os.environ.get("RISKGATE_BUILD_DIR", "build-release") / "riskgate_gateway"
REDIS_PORT = 6390


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(condition, seconds=10.0, message="condition"):
    deadline = time.monotonic() + seconds
    while True:
        value = condition()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {message}")
        time.sleep(0.02)


@contextlib.contextmanager
def running(command: list, port: int, path: str, env: dict | None = None, log: Path | None = None):
    """Starts a server, waits until `path` answers 200, and stops it afterwards."""
    output = open(log, "ab") if log else subprocess.DEVNULL
    try:
        process = subprocess.Popen([str(c) for c in command], cwd=ROOT, env={**os.environ, **(env or {})},
                                   stdout=output, stderr=output if log else None)
    finally:
        if log:
            output.close()
    try:
        def ready():
            assert process.poll() is None, f"{command[0]} exited with {process.returncode}"
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                connection.request("GET", path)
                return connection.getresponse().status == 200
            except OSError:
                return False
            finally:
                connection.close()

        wait_for(ready, 20, f"{command[0]} on port {port}")
        yield process
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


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
