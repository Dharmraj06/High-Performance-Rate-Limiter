"""Opens a test set: rules and models at their frozen thresholds.

    python -m riskgate.evaluation.offline --test-a data/features/test_a.csv.gz \
        --test-b data/features/test_b.csv.gz --models models --out results/offline.json

Definitions and hypothesis H1: docs/riskgate/EVALUATION_PLAN.md. The tests are
opened once, so the program refuses to replace an existing result.
"""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from riskgate.model_io import Model, load_model
from riskgate.policy import Policy
from riskgate.training.build_dataset import load_table
from riskgate.training.episodes import average_precision, bootstrap, episode_scores
from riskgate.training.train import by_agent, git_commit, matrix

KINDS = ("rules", "logistic", "xgboost")
MAX_EXTRA_FALSE_POSITIVES = 0.01


def rate(values: np.ndarray) -> dict:
    low, high = bootstrap([values.reshape(-1, 1)], lambda m: m[:, 0])
    return {"value": float(values.mean()), "interval": [low, high]}


def difference(first: np.ndarray, second: np.ndarray) -> dict:
    low, high = bootstrap([np.column_stack([first, second])], lambda m: m[:, 0] - m[:, 1])
    return {"value": float(first.mean() - second.mean()), "interval": [low, high]}


def measures(recall: float, false_positive_rate: float, abusive_share: float) -> tuple[float | None, float | None]:
    """Precision and F1 if this share of the clients were abusive."""
    found, wrong = recall * abusive_share, false_positive_rate * (1 - abusive_share)
    if found + wrong == 0:
        return None, None
    precision = found / (found + wrong)
    return precision, 2 * precision * recall / (precision + recall) if recall else 0.0


def evaluate(table: pd.DataFrame, episodes: pd.DataFrame, models: dict[str, Model], shipped: str) -> dict:
    detected, results = {}, {}
    for kind, model in models.items():
        result = episode_scores(table, model.scorer.score(matrix(table)), episodes)
        abusive = result["abusive"].to_numpy()
        hit = (result["score"] >= model.throttle_at).to_numpy()
        detected[kind] = hit[abusive], hit[~abusive]
        recall, false_positives = rate(hit[abusive]), rate(hit[~abusive])
        precision, f1 = measures(recall["value"], false_positives["value"], abusive.mean())
        results[kind] = {
            "recall": recall, "false_positive_rate": false_positives, "precision": precision, "f1": f1,
            "average_precision": average_precision(result),
            "precision_if_abusive_share_is": {
                str(share): measures(recall["value"], false_positives["value"], share)[0] for share in (0.01, 0.001)},
            "by_agent": by_agent(table, episodes, model.scorer, Policy(model.throttle_at, model.restrict_at)),
        }
    return {
        "episodes": {"legitimate": int((~abusive).sum()), "abusive": int(abusive.sum()),
                     "never_scored": int(len(episodes) - table["episode"].nunique())},
        "shipped": shipped, "results": results,
        "shipped_minus_rules": {"recall": difference(detected[shipped][0], detected["rules"][0]),
                                "false_positive_rate": difference(detected[shipped][1], detected["rules"][1])},
    }


def h1_supported(test_b: dict) -> bool:
    gain = test_b["shipped_minus_rules"]
    return gain["recall"]["interval"][0] > 0 and gain["false_positive_rate"]["value"] <= MAX_EXTRA_FALSE_POSITIVES


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--test-a", type=Path, required=True)
    parser.add_argument("--test-b", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        raise SystemExit(f"{args.out} exists: the tests are opened only once")

    models = {kind: load_model(args.models / kind) for kind in KINDS}
    shipped = load_model(args.models / "current").metadata["kind"]
    report = {"git_commit": git_commit()}
    for name, path in (("test_a", args.test_a), ("test_b", args.test_b)):
        report[name] = evaluate(*load_table(path), models, shipped)
    report["h1_supported"] = h1_supported(report["test_b"])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1) + "\n")

    for name in ("test_a", "test_b"):
        part = report[name]
        print(f"\n{name}: {part['episodes']}")
        print(pd.DataFrame({kind: {
            "recall": r["recall"]["value"], "false positives": r["false_positive_rate"]["value"],
            "precision": r["precision"], "F1": r["f1"], "PR-AUC": r["average_precision"],
        } for kind, r in part["results"].items()}).round(3).to_string())
        print(pd.DataFrame({kind: {agent: f"{a['throttled']}/{a['episodes']}" for agent, a in r["by_agent"].items()}
                            for kind, r in part["results"].items()}).to_string())
        print(f"{part['shipped']} - rules: {part['shipped_minus_rules']}")
    print(f"\nH1 supported: {report['h1_supported']}")


if __name__ == "__main__":
    main()
