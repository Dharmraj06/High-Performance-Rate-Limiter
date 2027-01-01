"""How good could simple rules have been? An explanation made after the tests were opened.

    python -m riskgate.evaluation.rules_check --out results/rules_check.json

The tuning in riskgate/training/train.py drew the rule conditions at random, and
the winner has none for client errors other than 401 and 404. This evaluates it
with the project's own limit for them added (RULE_LIMITS), and the hand-written
limits without any tuning. Thresholds are chosen on validation, as for every
model. It is not a new test: tests A and B were known when the question was asked.
Needs the tables in data/features (`make train` and data/README.md).
"""

import argparse
import json
from pathlib import Path

from riskgate.evaluation.experiment import ROOT
from riskgate.evaluation.offline import rate
from riskgate.model_io import load_model
from riskgate.policy import Policy
from riskgate.scorers import RulesScorer
from riskgate.training.build_dataset import load_table
from riskgate.training.episodes import episode_scores
from riskgate.training.train import RULE_LIMITS, by_agent, choose_thresholds, matrix

ADDED = "client_error_ratio_600"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    tables = {name: load_table(ROOT / f"data/features/{name}.csv.gz") for name in ("validation", "test_a", "test_b")}
    published = load_model(ROOT / "models/rules")
    tuned = published.metadata["training"]["settings"]
    variants = {"published": tuned, "published_with_client_errors": {**tuned, ADDED: RULE_LIMITS[ADDED]},
                "hand_written": RULE_LIMITS}
    report = {}
    for name, limits in variants.items():
        scorer = RulesScorer(limits)
        throttle, restrict = choose_thresholds(*tables["validation"], scorer)
        if name == "published" and (throttle, restrict) != (published.throttle_at, published.restrict_at):
            raise SystemExit("The published thresholds were not reproduced, so the comparison would not be fair")
        report[name] = {"limits": limits, "thresholds": {"throttle": throttle, "restrict": restrict}}
        for split, (table, episodes) in tables.items():
            result = episode_scores(table, scorer.score(matrix(table)), episodes)
            abusive, hit = result["abusive"].to_numpy(), (result["score"] >= throttle).to_numpy()
            report[name][split] = {
                "recall": rate(hit[abusive]), "false_positive_rate": rate(hit[~abusive]),
                "throttled": {agent: f"{a['throttled']} of {a['episodes']}" for agent, a in
                              by_agent(table, episodes, scorer, Policy(throttle, restrict)).items()}}
    args.out.write_text(json.dumps(report, indent=1) + "\n")
    for name, result in report.items():
        print(name, {split: (round(result[split]["recall"]["value"], 3),
                             round(result[split]["false_positive_rate"]["value"], 3)) for split in tables})
        print("  test B:", result["test_b"]["throttled"])


if __name__ == "__main__":
    main()
