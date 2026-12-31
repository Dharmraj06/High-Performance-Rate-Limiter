"""Checks downloaded recordings and writes their manifest for Git.

    gh run download RUN_ID --dir .scratch/download
    python -m riskgate.evaluation.collect --part train --download .scratch/download --run-url URL

Every recording of the part must be there, valid, undamaged and complete. Then
they are moved to data/raw/, and data/manifests/PART.json records checksums,
counts and the origin. The raw files are not committed.
"""

import argparse
import hashlib
import json
from pathlib import Path

from riskgate.evaluation.experiment import ROOT
from riskgate.evaluation.jobs import jobs
from riskgate.traffic.manifest import build_manifest

FILES = ("events.jsonl.gz", "labels.jsonl.gz", "manifest.json")


def check(directory: Path, job: dict) -> dict:
    """Raises ValueError unless this is the complete recording of the job."""
    summary = json.loads((directory / "summary.json").read_text())
    index, count = map(int, job["shard"].split("/"))
    expected = [e.as_dict() for e in build_manifest(job["split"], job["seed"])[index::count]]
    if not summary["valid"]:
        raise ValueError(f"not valid: {summary['checks']}")
    if (summary["seed"], summary["system"]) != (job["seed"], job["system"]):
        raise ValueError("it has another seed or system")
    if json.loads((directory / "manifest.json").read_text())["episodes"] != expected:
        raise ValueError("the clients differ from the plan")
    checksums = {name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in FILES}
    if (directory / "events.jsonl.gz.sha256").read_text().split()[0] != checksums["events.jsonl.gz"]:
        raise ValueError("the events are damaged")
    return {**job, "clients": len(expected), "requests": summary["requests"], "limits": summary["limits"],
            "git_commit": summary["git_commit"], "latency_ms": summary["latency_ms"],
            "scheduling_lag_ms": summary["scheduling_lag_ms"], "sha256": checksums}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--part", required=True)
    parser.add_argument("--download", type=Path, required=True)
    parser.add_argument("--run-url", required=True, help="the GitHub Actions run, for the record")
    args = parser.parse_args()

    found = {path.parent.name: path.parent for path in args.download.rglob("summary.json")
             if (path.parent / "events.jsonl.gz").exists()}
    recordings = []
    for job in jobs(args.part):
        if job["name"] not in found:
            raise SystemExit(f"{job['name']} is missing")
        if (ROOT / "data/raw" / job["name"]).exists():
            raise SystemExit(f"data/raw/{job['name']} exists already")
        try:
            recordings.append(check(found[job["name"]], job))
        except ValueError as error:
            raise SystemExit(f"{job['name']}: {error}") from error
    limits = {json.dumps(r["limits"]) for r in recordings}
    if len(limits) > 1 or len({r["git_commit"] for r in recordings}) > 1:
        raise SystemExit("The recordings were made with different limits or code")

    (ROOT / "data/raw").mkdir(parents=True, exist_ok=True)
    for recording in recordings:
        found[recording["name"]].rename(ROOT / "data/raw" / recording["name"])
    out = ROOT / "data/manifests" / f"{args.part}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"run": args.run_url, "recordings": recordings}, indent=1) + "\n")
    for r in recordings:
        print(f"{r['name']}: {r['clients']} clients, {r['requests']} requests, latency p99 {r['latency_ms']['p99']} ms, "
              f"generator lag p99 {r['scheduling_lag_ms']['p99']} ms")


if __name__ == "__main__":
    main()
