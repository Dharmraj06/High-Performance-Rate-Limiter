"""Explains the results after the tests were opened. Changes no model.

    python -m riskgate.evaluation.diagnose --out results/diagnostics.json

For every behaviour in training and test B: what its requests looked like, and
which features pushed the shipped model's score up or down on average. For the
closed loop: abuse admitted by known and unseen attacks, and which clients
reached RESTRICT. Needs the recordings in data/raw and tables in data/features.
"""

import argparse
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from riskgate.evaluation.experiment import ROOT
from riskgate.features import FEATURE_NAMES
from riskgate.model_io import load_model
from riskgate.training.build_dataset import load_table
from riskgate.training.train import matrix


def traffic(directories: list[Path]) -> dict[str, dict]:
    """Per behaviour: requests, and the kinds that matter for the explanations."""
    counts: dict[str, Counter] = defaultdict(Counter)
    for directory in directories:
        episodes = json.loads((directory / "manifest.json").read_text())["episodes"]
        agents = {e["ip"]: e["agent"] for e in episodes}
        with gzip.open(directory / "events.jsonl.gz", "rt") as file:
            for event in map(json.loads, file):
                count = counts[agents[event["ip"]]]
                count["requests"] += 1
                if event["method"] == "POST":
                    count["post_login" if event["tpl"] == "/login" else "post_other"] += 1
                if event["decision"] == "allow":
                    count["admitted"] += 1
                    count[f"status_{event['status']}"] += 1
    return {agent: {
        "requests": c["requests"], "admitted": c["admitted"], "post_login": c["post_login"],
        "post_other": c["post_other"], "share_404_of_admitted": c["status_404"] / c["admitted"],
        "share_400_of_admitted": c["status_400"] / c["admitted"],
    } for agent, c in sorted(counts.items())}


def restricted(directories: list[Path]) -> dict[str, dict[str, int]]:
    """Per system and behaviour: clients that had a request at tier RESTRICT."""
    result: dict[str, dict[str, int]] = {}
    for directory in directories:
        system = json.loads((directory / "summary.json").read_text())["system"]
        episodes = json.loads((directory / "manifest.json").read_text())["episodes"]
        with gzip.open(directory / "events.jsonl.gz", "rt") as file:
            clients = {event["ip"] for event in map(json.loads, file) if event["tier"] == "RESTRICT"}
        counts = result.setdefault(system, {})
        for episode in episodes:
            counts[episode["agent"]] = counts.get(episode["agent"], 0) + (episode["ip"] in clients)
    return {system: dict(sorted(counts.items())) for system, counts in result.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    model = load_model(ROOT / "models/logistic").scorer
    report = {}
    for split in ("train", "test_b"):
        report[split] = traffic(sorted((ROOT / "data/raw").glob(f"{split}-[0-9]*")))
        table, _ = load_table(ROOT / f"data/features/{split}.csv.gz")
        for agent, rows in table.groupby("agent"):
            contributions = model._contributions(matrix(rows)).mean(axis=0)
            order = np.argsort(-np.abs(contributions))[:4]
            report[split][agent]["mean_contributions"] = {FEATURE_NAMES[i]: round(float(contributions[i]), 2)
                                                          for i in order}
    closed = json.loads((ROOT / "results/closed_loop.json").read_text())["systems"]
    report["closed_loop_abuse_admitted"] = {
        system: {name: sum(a["abusive_admitted"] for agent, a in result["by_agent"].items() if agent[0] == letter)
                 for name, letter in (("known", "A"), ("unseen", "B"))}
        for system, result in closed.items()}
    report["closed_loop_clients_restricted"] = restricted(sorted((ROOT / "data/raw").glob("closed_loop-*")))
    args.out.write_text(json.dumps(report, indent=1) + "\n")


if __name__ == "__main__":
    main()
