"""Agents -> gateway -> demo API, with labels and recorded events compared."""

import asyncio
import gzip
import hashlib
import json
import threading

import support
from riskgate.traffic.manifest import build_manifest
from riskgate.traffic.runner import run
from riskgate.training.record import last_stream_id, record


def read_lines(path):
    with gzip.open(path, "rt") as file:
        return [json.loads(line) for line in file]


def test_labels_and_events_match(redis, tmp_path):
    # closed_loop contains every agent; 24 clients cover all 18 of them.
    episodes = build_manifest("closed_loop", 3, legit=12, abusive=12, seconds=20)
    stop = threading.Event()
    counted = []
    with support.demo_api() as api, support.gateway(api, TRUSTED_PROXIES="127.0.0.1", WORKER_THREADS=64) as gateway:
        after = last_stream_id(redis)
        events_file = tmp_path / "events.jsonl.gz"
        recorder = threading.Thread(target=lambda: counted.append(record(redis, events_file, stop, after=after)))
        recorder.start()
        try:
            summary = asyncio.run(run(episodes, f"http://127.0.0.1:{gateway.port}", tmp_path, 24, 3))
            support.wait_for(lambda: gateway.metrics()["gateway_events_published_total"] == summary["requests"],
                             message="all events to be published")
        finally:
            stop.set()
            recorder.join(10)
        assert gateway.metrics()["gateway_events_dropped_total"] == 0

    assert summary["without_response"] == summary["without_label"] == 0
    assert summary["requests"] > 200
    assert not {"500", "502", "504"} & set(summary["statuses"])
    assert {"200", "401", "404", "429"} <= set(summary["statuses"])

    labels = read_lines(tmp_path / "labels.jsonl.gz")
    by_rid = {label["rid"]: label for label in labels}
    assert len(by_rid) == len(labels) == summary["requests"]
    assert {label["agent"] for label in labels} == {e.agent for e in episodes}

    everything = read_lines(events_file)
    assert counted == [len(everything)]
    prefix = labels[0]["rid"][:16]  # other tests may be using the stream as well
    events = {e["rid"]: e for e in everything if e["rid"].startswith(prefix)}
    assert events.keys() == by_rid.keys()
    for rid, event in events.items():
        assert (event["ip"], int(event["status"])) == (by_rid[rid]["ip"], by_rid[rid]["status"])
        assert not {"agent", "abusive", "episode"} & event.keys()

    digest, name = (tmp_path / "events.jsonl.gz.sha256").read_text().split()
    assert (digest, name) == (hashlib.sha256(events_file.read_bytes()).hexdigest(), events_file.name)
