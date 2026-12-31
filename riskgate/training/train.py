"""Tunes rules, Logistic Regression and XGBoost and chooses the shipped model.

    python -m riskgate.training.train --train data/features/train.csv.gz \
        --validation data/features/validation.csv.gz --out models --report results/training.json

Follows docs/riskgate/EVALUATION_PLAN.md: every kind gets 30 random trials,
judged by recall at 1% legitimate episodes in 5-fold cross-validation over
episodes of the training split. Thresholds come from the validation split.
Writes rules, logistic, xgboost, and `current`, a copy of the shipped model.
"""

import argparse
import hashlib
import importlib.metadata
import json
import math
import random
import subprocess
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from riskgate.features import FEATURE_NAMES
from riskgate.model_io import load_model, save_model
from riskgate.policy import Policy, Tier
from riskgate.scorers import LogisticScorer, RulesScorer, Scorer, XGBoostScorer
from riskgate.training.build_dataset import load_table
from riskgate.training.episodes import (BUDGET, average_precision, bootstrap, episode_scores, lowest_threshold,
                                        recall_at_budget, replay_policy)

KINDS = ("rules", "logistic", "xgboost")
TRIALS = 30
FOLDS = 5
MIN_GAIN = 0.05  # recall XGBoost must gain over Logistic Regression to be shipped

# The first trial of the rules; the others vary these conditions.
RULE_LIMITS = {
    "rate_60": float(np.log1p(240)),  # 4 requests per second
    "sequential_id_ratio_600": 0.7,
    "auth_fail_ratio_600": 0.5,
    "not_found_ratio_600": 0.4,
    "client_error_ratio_600": 0.4,
    "login_share_600": 0.8,
}


def matrix(table: pd.DataFrame) -> np.ndarray:
    return table[list(FEATURE_NAMES)].to_numpy()


def training_rows(table: pd.DataFrame) -> pd.DataFrame:
    """One row per 30 seconds, and per 10 in a client's first 30, when it is hardest to judge."""
    tick = table.groupby("episode").cumcount()
    return table[((tick % 15 == 0) | ((tick < 15) & (tick % 5 == 0))) & (table["label"] >= 0)]


def draw(kind: str, trial: int, rows: pd.DataFrame) -> dict:
    """The settings of one trial."""
    rng = random.Random(f"{kind}:{trial}")

    def log_uniform(low: float, high: float) -> float:
        return low * (high / low) ** rng.random()

    if kind == "rules":
        if trial == 0:
            return RULE_LIMITS
        # Each limit is a value that few legitimate windows exceed.
        legitimate = rows[rows["label"] == 0]
        names = [name for name in RULE_LIMITS if rng.random() < 0.8] or list(RULE_LIMITS)
        limits = {name: float(legitimate[name].quantile(1 - log_uniform(0.0005, 0.2))) for name in names}
        return {name: max(limit, 0.01) for name, limit in limits.items()}
    if kind == "logistic":
        return {"alpha": log_uniform(1e-3, 1e3), "class_weight": rng.choice(["balanced", None])}
    return {
        "max_depth": rng.randint(2, 6), "learning_rate": log_uniform(0.02, 0.3), "n_estimators": rng.randint(50, 400),
        "min_child_weight": log_uniform(1, 30), "subsample": rng.uniform(0.5, 1), "colsample_bytree": rng.uniform(0.5, 1),
        "reg_lambda": log_uniform(0.1, 30), "balanced": rng.random() < 0.5,
    }


def fit(kind: str, settings: dict, rows: pd.DataFrame) -> tuple[Scorer, bytes]:
    """The scorer and the content of its model.json."""
    if kind == "rules":
        return RulesScorer(settings), (json.dumps(settings, indent=1) + "\n").encode()
    labels = rows["label"].to_numpy()
    if kind == "logistic":
        from sklearn.linear_model import LogisticRegression
        from sklearn.preprocessing import StandardScaler

        scaler = StandardScaler().fit(matrix(rows))
        model = LogisticRegression(**settings, max_iter=5000).fit(scaler.transform(matrix(rows)), labels)
        parameters = {"mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
                      "coefficients": model.coef_[0].tolist(), "intercept": float(model.intercept_[0])}
        return LogisticScorer(**parameters), (json.dumps(parameters, indent=1) + "\n").encode()

    import xgboost

    settings = dict(settings)
    weight = (labels == 0).sum() / (labels == 1).sum() if settings.pop("balanced") else 1.0
    rounds = settings.pop("n_estimators")
    booster = xgboost.train(
        {**settings, "objective": "binary:logistic", "tree_method": "hist", "scale_pos_weight": weight, "seed": 1,
         "nthread": 1}, xgboost.DMatrix(matrix(rows), label=labels), rounds)
    return XGBoostScorer(booster), bytes(booster.save_raw("json"))


def folds(episodes: pd.DataFrame) -> dict[str, int]:
    """The fold of each episode; every agent is spread evenly."""
    rng = random.Random(1)
    result = {}
    for _, group in episodes.groupby("agent"):
        names = sorted(group["episode"])
        rng.shuffle(names)
        result.update({name: i % FOLDS for i, name in enumerate(names)})
    return result


_data: tuple[pd.DataFrame, pd.DataFrame] | None = None  # set in every worker process


def _load(path: Path) -> None:
    global _data
    _data = load_table(path)


def run_trial(kind: str, trial: int) -> dict:
    table, episodes = _data
    fold = table["episode"].map(folds(episodes)).to_numpy()
    rows = training_rows(table)
    settings = draw(kind, trial, rows)
    scores = np.zeros(len(table))
    for i in range(FOLDS):
        scorer, _ = fit(kind, settings, rows[fold[rows.index] != i])
        scores[fold == i] = scorer.score(matrix(table[fold == i]))
    result = episode_scores(table, scores, episodes)
    return {"kind": kind, "trial": trial, "settings": settings, "recall": recall_at_budget(result),
            "average_precision": average_precision(result)}


def choose_restrict(table: pd.DataFrame, scores: np.ndarray, throttle: float) -> float:
    """The lowest threshold, at least `throttle`, at which no legitimate episode is restricted."""
    values = np.unique(scores[scores >= throttle])
    candidates = np.concatenate(([throttle], np.nextafter(values, math.inf)))

    def restricted(threshold: float) -> bool:
        results = replay_policy(table, scores, Policy(throttle, threshold)).values()
        return any(r["highest"] == Tier.RESTRICT for r in results)

    # A higher threshold never makes more clients reach RESTRICT, so bisect.
    low, high = 0, len(candidates) - 1
    while low < high:
        middle = (low + high) // 2
        low, high = (middle + 1, high) if restricted(candidates[middle]) else (low, middle)
    return float(candidates[low])


def choose_thresholds(table: pd.DataFrame, episodes: pd.DataFrame, scorer: Scorer) -> tuple[float, float]:
    result = episode_scores(table, scorer.score(matrix(table)), episodes)
    legitimate = result[~result["abusive"]]
    throttle = lowest_threshold(legitimate["score"].to_numpy())
    tightened = set(legitimate.loc[legitimate["score"] >= throttle, "episode"])
    part = table[table["episode"].isin(tightened)]
    return throttle, choose_restrict(part, scorer.score(matrix(part)), throttle) if len(part) else throttle


def by_agent(table: pd.DataFrame, episodes: pd.DataFrame, scorer: Scorer, policy: Policy) -> dict[str, dict]:
    results = replay_policy(table, scorer.score(matrix(table)), policy)
    summary = {}
    for agent, group in episodes.groupby("agent"):
        found = [results[e] for e in group["episode"] if e in results]
        delays = [r["throttled_after"] for r in found if r["throttled_after"] is not None]
        summary[agent] = {
            "episodes": len(group),
            "throttled": sum(r["highest"] >= Tier.THROTTLE for r in found),
            "restricted": sum(r["highest"] == Tier.RESTRICT for r in found),
            "median_seconds_to_throttle": float(np.median(delays)) if delays else None,
        }
    return summary


def compare(detected: dict[str, np.ndarray], better: str, base: str) -> dict:
    """Difference in recall with its paired 95% interval."""
    pairs = np.column_stack([detected[better], detected[base]])
    low, high = bootstrap([pairs], lambda m: m[:, 0] - m[:, 1])
    return {"difference": float(pairs[:, 0].mean() - pairs[:, 1].mean()), "interval": [low, high]}


def git_commit() -> str:
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    changed = subprocess.run(["git", "status", "--porcelain", "riskgate"], capture_output=True, text=True).stdout
    return (commit or "unknown") + (" with uncommitted changes" if changed else "")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--train", type=Path, required=True)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--note", default="", help="stored in the metadata")
    parser.add_argument("--trials", type=int, default=TRIALS)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()

    with ProcessPoolExecutor(args.workers, initializer=_load, initargs=(args.train,)) as pool:
        jobs = [(kind, trial) for kind in KINDS for trial in range(args.trials)]
        trials = list(pool.map(run_trial, *zip(*jobs)))
    train, _ = load_table(args.train)
    table, episodes = load_table(args.validation)
    rows = training_rows(train)
    abusive = episode_scores(table, np.zeros(len(table)), episodes)["abusive"].to_numpy()

    origin = {
        "note": args.note, "git_commit": git_commit(),
        "data_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (args.train, args.validation)},
        "versions": {p: importlib.metadata.version(p) for p in ("numpy", "pandas", "scikit-learn", "xgboost-cpu")},
    }
    chosen, detected, summary = {}, {}, {}
    for kind in KINDS:
        best = max((t for t in trials if t["kind"] == kind), key=lambda t: (t["recall"], t["average_precision"]))
        scorer, content = fit(kind, best["settings"], rows)
        throttle, restrict = choose_thresholds(table, episodes, scorer)
        result = episode_scores(table, scorer.score(matrix(table)), episodes)
        detected[kind] = (result["score"] >= throttle).to_numpy()[abusive]
        summary[kind] = {
            "settings": best["settings"], "cross_validation_recall": best["recall"],
            "validation_recall": float(detected[kind].mean()),
            "validation_average_precision": average_precision(result),
            "thresholds": {"throttle": throttle, "restrict": restrict},
            "validation_by_agent": by_agent(table, episodes, scorer, Policy(throttle, restrict)),
        }
        chosen[kind] = {"throttle_at": throttle, "restrict_at": restrict, "content": content,
                        "training": {**origin, **summary[kind]}}
        save_model(args.out / kind, kind, content, throttle_at=throttle, restrict_at=restrict,
                   training=chosen[kind]["training"])

    gain = compare(detected, "xgboost", "logistic")
    shipped = "xgboost" if gain["difference"] >= MIN_GAIN and gain["interval"][0] > 0 else "logistic"
    save_model(args.out / "current", shipped, chosen[shipped]["content"], throttle_at=chosen[shipped]["throttle_at"],
               restrict_at=chosen[shipped]["restrict_at"], training=chosen[shipped]["training"])
    load_model(args.out / "current")

    # Leave one attack out: how well is an attack found that training never saw?
    unseen = {}
    for kind in ("logistic", "xgboost"):
        for agent in sorted(set(episodes.loc[episodes["episode"].isin(table["episode"]), "agent"])):
            if not agent.startswith("A"):
                continue
            scorer, _ = fit(kind, summary[kind]["settings"], rows[rows["agent"] != agent])
            result = episode_scores(table, scorer.score(matrix(table)), episodes)
            threshold = lowest_threshold(result.loc[~result["abusive"], "score"].to_numpy())
            unseen.setdefault(agent, {})[kind] = float((result.loc[result["agent"] == agent, "score"] >= threshold).mean())
        unseen.setdefault("budget", BUDGET)

    from sklearn.metrics import roc_auc_score

    single = {name: max(auc := roc_auc_score(rows["label"], rows[name]), 1 - auc) for name in FEATURE_NAMES}
    report = {**origin, "shipped": shipped, "xgboost_minus_logistic": gain,
              "best_rules_minus_logistic": compare(detected, "rules", "logistic"), "kinds": summary,
              "recall_of_attack_left_out": unseen, "single_feature_roc_auc": single, "trials": trials}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=1) + "\n")

    for kind in KINDS:
        s = summary[kind]
        print(f"\n{kind}: cross-validation recall {s['cross_validation_recall']:.3f}, validation recall "
              f"{s['validation_recall']:.3f}, thresholds {s['thresholds']}")
        print(pd.DataFrame(s["validation_by_agent"]).T.to_string())
    print(f"\nXGBoost - Logistic: {gain}\nShipped: {shipped}")


if __name__ == "__main__":
    main()
