"""Finds out how many parallel clients a machine can handle without distorting timing.

    python -m riskgate.evaluation.pilot --clients 200 400 --out .scratch/pilot

Runs the whole system with the risk service in observe-only mode, so that its
load is included but no client is tightened. The output is a technical report,
not a dataset; the recorded traffic is deleted. Run scripts/check_clock.py
first. Exits with 1 if any limit is exceeded.
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path

from riskgate.evaluation.experiment import run_experiment, show
from riskgate.evaluation.processes import GATEWAY
from riskgate.traffic.manifest import build_manifest


def measure(clients: int, seconds: float, seed: int, work: Path) -> dict:
    episodes = build_manifest("bootstrap", seed, legit=clients - clients // 4, abusive=clients // 4, seconds=seconds)
    with tempfile.TemporaryDirectory(dir=work) as directory:
        return run_experiment(episodes, Path(directory), seed=seed, system="ml", observe_only=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--clients", type=int, nargs="+", default=[200, 400])
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--seed", type=int, default=100)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not GATEWAY.exists():
        sys.exit(f"{GATEWAY} is missing: build the project first")

    args.out.mkdir(parents=True, exist_ok=True)
    runs = [measure(clients, args.seconds, args.seed, args.out.resolve()) for clients in args.clients]
    (args.out / "pilot.json").write_text(json.dumps(runs, indent=1) + "\n")
    for clients, summary in zip(args.clients, runs):
        show(f"{clients} clients", summary)
    sys.exit(0 if all(summary["valid"] for summary in runs) else 1)


if __name__ == "__main__":
    main()
