"""Turns events and labels into a table of features.

    python -m riskgate.training.build_dataset --data data/raw/bootstrap --out data/features/bootstrap.csv.gz

Replays each client's events through the live feature module. Every two
seconds, as in the live service, a client with enough requests gives one row,
computed only from events that had reached the stream by then.
"""

import argparse
import collections
import gzip
import json
from pathlib import Path

import pandas as pd

from riskgate.events import id_milliseconds, parse_event
from riskgate.features import FEATURE_NAMES, MIN_REQUESTS, ClientWindow

TICK_MS = 2000
LABEL_MS = 60_000
WINDOW_MS = 600_000

ABUSIVE, LEGITIMATE, AMBIGUOUS = 1, 0, -1


def _lines(path: Path) -> list[dict]:
    with gzip.open(path, "rt") as file:
        return [json.loads(line) for line in file]


def client_rows(entries: list[tuple[int, dict, int]], end_ms: int) -> list[list]:
    """Rows of one client. `entries` are (arrival ms, event fields, abusive), in stream order."""
    rows = []
    window = ClientWindow()
    abusive_times: list[int] = []
    position = 0
    first_tick = -(-entries[0][0] // TICK_MS) * TICK_MS
    for now in range(first_tick, end_ms + 1, TICK_MS):
        while position < len(entries) and entries[position][0] <= now:
            _, fields, abusive = entries[position]
            event = parse_event(fields)
            window.add(event)
            if abusive:
                abusive_times.append(event.ts)
            position += 1
        values = window.features(now)
        if window.requests < MIN_REQUESTS:
            continue
        latest = max(abusive_times, default=None)
        # Abuse that ended more than a minute ago is still in the window, but
        # calling the client either name would be arbitrary.
        if latest is None or latest <= now - WINDOW_MS:
            label = LEGITIMATE
        else:
            label = ABUSIVE if latest > now - LABEL_MS else AMBIGUOUS
        rows.append([now, window.total_requests, label, *values])
    return rows


def build(directory: Path) -> pd.DataFrame:
    episodes = {e["id"]: e for e in json.loads((directory / "manifest.json").read_text())["episodes"]}
    labels = {label["rid"]: label for label in _lines(directory / "labels.jsonl.gz")}
    clients: dict[str, list] = collections.defaultdict(list)
    for fields in _lines(directory / "events.jsonl.gz"):
        label = labels[fields["rid"]]  # an event without a label is an error
        clients[label["episode"]].append((id_milliseconds(fields["id"]), fields, label["abusive"]))

    tables = []
    for episode_id, entries in clients.items():
        rows = client_rows(entries, end_ms=entries[-1][0] + TICK_MS)
        if not rows:
            continue  # never had enough requests; an empty table would also spoil the column types
        table = pd.DataFrame(rows, columns=["now", "total_requests", "label", *FEATURE_NAMES])
        table.insert(0, "agent", episodes[episode_id]["agent"])
        table.insert(0, "episode", episode_id)
        tables.append(table)
    return pd.concat(tables, ignore_index=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, required=True, help="directory with events, labels and manifest")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    table = build(args.data)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(args.out, index=False, compression={"method": "gzip", "mtime": 0})
    print(f"{len(table)} rows from {table['episode'].nunique()} episodes in {args.out}")


if __name__ == "__main__":
    main()
