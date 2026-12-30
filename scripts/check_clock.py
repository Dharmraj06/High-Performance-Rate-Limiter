#!/usr/bin/env python3
"""Checks that this machine's clocks are good enough for timed experiments.

Run it before generating datasets, load tests or closed-loop runs. It fails if
the wall clock is stepped (Redis TIME and event timestamps use it) or if the
steady clock runs at the wrong speed (latency and throughput use it). The speed
is compared with the Date header of a public web server. Takes about a minute.
"""
import email.utils
import http.client
import sys
import threading
import time

SECONDS = 50
MAX_STEP_MS = 20
MAX_RATE_ERROR = 0.01
HOST, PATH = "www.google.com", "/generate_204"


def watch_steps(stop, steps):
    last = time.time() - time.monotonic()
    while not stop.is_set():
        offset = time.time() - time.monotonic()
        if abs(offset - last) * 1000 > MAX_STEP_MS:
            steps.append(round((offset - last) * 1000))
        last = offset
        time.sleep(0.005)


def next_second(conn):
    """Waits for the server's clock to tick; returns (server time, steady time)."""
    def server_time():
        conn.request("HEAD", PATH)
        response = conn.getresponse()
        response.read()
        return email.utils.parsedate_to_datetime(response.getheader("Date")).timestamp()

    first = server_time()
    while True:
        before = time.monotonic()
        now = server_time()
        after = time.monotonic()
        if now != first:
            return now, (before + after) / 2
        time.sleep(0.02)


def main():
    stop, steps = threading.Event(), []
    watcher = threading.Thread(target=watch_steps, args=(stop, steps))
    watcher.start()
    try:
        conn = http.client.HTTPSConnection(HOST, timeout=10)
        server_start, steady_start = next_second(conn)
        time.sleep(SECONDS)
        server_end, steady_end = next_second(conn)
    finally:
        stop.set()
        watcher.join()

    error = (steady_end - steady_start) / (server_end - server_start) - 1
    print(f"Wall clock steps over {MAX_STEP_MS} ms: {steps or 'none'} (milliseconds)")
    print(f"Steady clock speed error: {error * 100:+.1f}% (limit {MAX_RATE_ERROR * 100:.0f}%)")
    if steps or abs(error) > MAX_RATE_ERROR:
        print("NOT OK: do not record timed results on this machine until this is fixed.")
        return 1
    print("OK: clocks are suitable for timed experiments.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
