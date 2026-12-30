"""Trains a scorer and chooses its thresholds.

    python -m riskgate.training.train --features data/features/bootstrap.csv.gz --kind logistic --out models/current

Episodes, not rows, are divided into a training and a validation part, because
neighbouring windows of one client are nearly identical. Thresholds come from
replaying the real tier policy on the validation part:

    throttle: lowest value at which at most 1% of legitimate episodes leave NORMAL
    restrict: lowest value at which no legitimate episode is restricted
"""

import argparse
import hashlib
import importlib.metadata
import json
import random
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd

from riskgate.features import FEATURE_NAMES
from riskgate.model_io import save_model
from riskgate.policy import ClientState, Policy, Tier
from riskgate.scorers import LogisticScorer, RulesScorer, Scorer
from riskgate.traffic.manifest import ABUSIVE_AGENTS

VALIDATION_SHARE = 0.3
SAMPLE_MS = 30_000  # one training row per episode and 30 seconds
THROTTLE_BUDGET = 0.01

# Chosen by hand; to be tuned like the model hyperparameters in phase 5.
RULE_LIMITS = {
    "rate_60": float(np.log1p(240)),  # 4 requests per second
    "sequential_id_ratio_600": 0.7,
    "auth_fail_ratio_600": 0.5,
    "not_found_ratio_600": 0.4,
    "client_error_ratio_600": 0.4,
    "login_share_600": 0.8,
}

# Lowest allowed thresholds. With few validation episodes the budgets alone
# would accept thresholds that are too sensitive. For rules, one condition must
# be met to throttle and two to restrict.
FLOORS = {"logistic": (0.5, 0.8), "rules": (1.0, 2.0)}
HIGHEST = {"logistic": 1.0, "rules": len(RULE_LIMITS) + 1.0}


def split_episodes(table: pd.DataFrame, seed: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Divides the episodes of every agent in the same proportion."""
    rng = random.Random(seed)
    validation: set[str] = set()
    for _, group in table.groupby("agent"):
        episodes = sorted(group["episode"].unique())
        validation.update(rng.sample(episodes, round(VALIDATION_SHARE * len(episodes))))
    chosen = table["episode"].isin(validation)
    return table[~chosen], table[chosen]


def fit_logistic(train: pd.DataFrame) -> dict:
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler

    rows = train[(train["now"] % SAMPLE_MS == 0) & (train["label"] >= 0)]
    scaler = StandardScaler().fit(rows[list(FEATURE_NAMES)].to_numpy())
    model = LogisticRegression(alpha=10, class_weight="balanced", max_iter=5000)
    model.fit(scaler.transform(rows[list(FEATURE_NAMES)].to_numpy()), rows["label"])
    return {"mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
            "coefficients": model.coef_[0].tolist(), "intercept": float(model.intercept_[0])}


def replay_policy(table: pd.DataFrame, scores: np.ndarray, policy: Policy) -> dict[str, dict]:
    """For each episode: its agent, highest tier and seconds until THROTTLE."""
    results: dict[str, dict] = {}
    columns = (table["episode"], table["agent"], table["now"], table["total_requests"])
    states: dict[str, ClientState] = {}
    for episode, agent, now, total, score in zip(*(c.tolist() for c in columns), scores.tolist()):
        if episode not in states:
            states[episode] = ClientState()
            results[episode] = {"agent": agent, "highest": Tier.NORMAL, "started": now, "throttled_after": None}
        tier = states[episode].update(policy, score, total, now / 1000)
        result = results[episode]
        if tier > Tier.NORMAL and result["throttled_after"] is None:
            result["throttled_after"] = (now - result["started"]) / 1000
        result["highest"] = max(result["highest"], tier)
    return results


def choose_thresholds(table: pd.DataFrame, scorer: Scorer, kind: str) -> tuple[float, float]:
    legitimate = table[~table["agent"].isin(ABUSIVE_AGENTS)]
    scores = scorer.score(legitimate[list(FEATURE_NAMES)].to_numpy())
    episodes = legitimate["episode"].nunique()

    def share_reaching(tier: Tier, policy: Policy) -> float:
        results = replay_policy(legitimate, scores, policy).values()
        return sum(r["highest"] >= tier for r in results) / episodes

    def lowest(floor: float, acceptable) -> float:
        # A higher threshold never makes more clients reach a tier, so bisect.
        values = np.linspace(floor, HIGHEST[kind], 201)
        low, high = 0, len(values) - 1
        while low < high:
            middle = (low + high) // 2
            low, high = (low, middle) if acceptable(values[middle]) else (middle + 1, high)
        return round(float(values[low]), 6)

    throttle = lowest(FLOORS[kind][0],
                      lambda t: share_reaching(Tier.THROTTLE, Policy(t, HIGHEST[kind])) <= THROTTLE_BUDGET)
    restrict = lowest(max(throttle, FLOORS[kind][1]),
                      lambda t: share_reaching(Tier.RESTRICT, Policy(throttle, t)) == 0)
    return throttle, restrict


def report(table: pd.DataFrame, scorer: Scorer, policy: Policy) -> dict[str, dict]:
    results = replay_policy(table, scorer.score(table[list(FEATURE_NAMES)].to_numpy()), policy).values()
    summary = {}
    for agent in sorted({r["agent"] for r in results}):
        group = [r for r in results if r["agent"] == agent]
        delays = [r["throttled_after"] for r in group if r["throttled_after"] is not None]
        summary[agent] = {
            "episodes": len(group),
            "throttled": sum(r["highest"] >= Tier.THROTTLE for r in group),
            "restricted": sum(r["highest"] == Tier.RESTRICT for r in group),
            "median_seconds_to_throttle": float(np.median(delays)) if delays else None,
        }
    return summary


def git_commit() -> str:
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    changed = subprocess.run(["git", "status", "--porcelain", "riskgate"], capture_output=True, text=True).stdout
    return (commit or "unknown") + (" with uncommitted changes" if changed else "")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--features", type=Path, required=True)
    parser.add_argument("--kind", choices=FLOORS, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--note", default="", help="stored in the metadata, for example the purpose of the model")
    args = parser.parse_args()

    train, validation = split_episodes(pd.read_csv(args.features), args.seed)
    if args.kind == "logistic":
        parameters = fit_logistic(train)
        scorer: Scorer = LogisticScorer(**parameters)
    else:
        parameters = RULE_LIMITS
        scorer = RulesScorer(parameters)
    throttle, restrict = choose_thresholds(validation, scorer, args.kind)
    summary = report(validation, scorer, Policy(throttle, restrict))

    save_model(args.out, args.kind, (json.dumps(parameters, indent=1) + "\n").encode(),
               throttle_at=throttle, restrict_at=restrict, training={
                   "note": args.note,
                   "git_commit": git_commit(),
                   "features_file": args.features.name,
                   "features_sha256": hashlib.sha256(args.features.read_bytes()).hexdigest(),
                   "seed": args.seed,
                   "episodes": {"train": train["episode"].nunique(), "validation": validation["episode"].nunique()},
                   "versions": {p: importlib.metadata.version(p) for p in ("numpy", "pandas", "scikit-learn")},
                   "validation_by_agent": summary,
               })
    print(f"{args.kind}: throttle at {throttle}, restrict at {restrict}")
    print(pd.DataFrame(summary).T.to_string())


if __name__ == "__main__":
    main()
