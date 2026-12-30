"""Copies the event stream to a compressed file, in stream order.

    python -m riskgate.training.record --out data/raw/bootstrap/events.jsonl.gz

Records events that arrive after it starts, until it is interrupted (Ctrl+C or
SIGTERM). It then reads what is still in the stream, and writes a checksum
file next to the output.
"""

import argparse
import gzip
import hashlib
import json
import signal
import threading
from pathlib import Path

import redis

from riskgate.config import connect_redis
from riskgate.events import EVENT_FIELDS, STREAM_KEY


def last_stream_id(client: redis.Redis) -> str:
    newest = client.xrevrange(STREAM_KEY, count=1)
    return newest[0][0] if newest else "0-0"


def record(client: redis.Redis, out: Path, stop: threading.Event, *, after: str) -> int:
    """Writes all events after the given stream ID. Returns how many."""
    count = 0
    out.parent.mkdir(parents=True, exist_ok=True)
    # mtime=0: the same events always give the same file and checksum.
    with open(out, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as file:
        while True:
            stopping = stop.is_set()  # read once more after being asked to stop
            batches = client.xread({STREAM_KEY: after}, count=5000, block=None if stopping else 200)
            entries = batches[0][1] if batches else []
            for entry_id, fields in entries:
                if tuple(fields) != EVENT_FIELDS:
                    raise ValueError(f"Unexpected fields in event {entry_id}: {list(fields)}")
                file.write((json.dumps({"id": entry_id, **fields}, separators=(",", ":")) + "\n").encode())
                after = entry_id
            count += len(entries)
            if stopping and not entries:
                break
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    out.with_name(out.name + ".sha256").write_text(f"{digest}  {out.name}\n")
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    stop = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stop.set())
    client = connect_redis()
    after = last_stream_id(client)
    print("Recording. Interrupt to finish.", flush=True)
    print(f"Recorded {record(client, args.out, stop, after=after)} events in {args.out}")


if __name__ == "__main__":
    main()
