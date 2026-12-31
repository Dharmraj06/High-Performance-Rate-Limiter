"""Results per episode: the unit of every reported number.

The *episode score* is the highest THROTTLE threshold at which the tier policy
would still have tightened the client. So a client leaves NORMAL exactly if its
episode score reaches the threshold, and thresholds can be chosen by ranking.
"""

import math
from collections.abc import Callable

import numpy as np
import pandas as pd

from riskgate.policy import ClientState, Policy, Tier
from riskgate.traffic.manifest import ABUSIVE_AGENTS

BUDGET = 0.01  # share of legitimate episodes that may leave NORMAL
NEVER = -math.inf  # episode score of a client that was never scored often enough


def _episode_score(scores: list[float], totals: list[int], confirm: int) -> float:
    # Tightening needs scores over the threshold at every tick from i to j, with
    # at least `confirm` new requests between them.
    best, j = NEVER, 0
    for i, first in enumerate(scores):
        if first <= best:
            continue
        j = max(j, i + 1)
        while j < len(totals) and totals[j] - totals[i] < confirm:
            j += 1
        if j == len(totals):
            break
        best = max(best, min(scores[i:j + 1]))
    return best


def episode_scores(table: pd.DataFrame, scores: np.ndarray, episodes: pd.DataFrame) -> pd.DataFrame:
    """One row per episode of `episodes` (columns episode, agent), also for those without rows in `table`."""
    confirm = Policy(1, 1).confirm_requests
    values = {episode: _episode_score(scores[rows].tolist(), table["total_requests"].to_numpy()[rows].tolist(), confirm)
              for episode, rows in table.groupby("episode").indices.items()}
    result = episodes[["episode", "agent"]].copy()
    result["abusive"] = result["agent"].isin(ABUSIVE_AGENTS)
    result["score"] = result["episode"].map(values).fillna(NEVER)
    return result.sort_values("episode", ignore_index=True)


def lowest_threshold(legitimate: np.ndarray, budget: float = BUDGET) -> float:
    """The lowest positive threshold that at most this share of episode scores reaches."""
    allowed = math.floor(budget * len(legitimate) + 1e-9)
    highest_refused = np.sort(legitimate)[::-1][allowed]
    return float(np.nextafter(max(highest_refused, 0.0), math.inf))


def recall_at_budget(result: pd.DataFrame) -> float:
    threshold = lowest_threshold(result.loc[~result["abusive"], "score"].to_numpy())
    return float((result.loc[result["abusive"], "score"] >= threshold).mean())


def average_precision(result: pd.DataFrame) -> float:
    from sklearn.metrics import average_precision_score

    lowest = min(result["score"][np.isfinite(result["score"])], default=0) - 1
    return float(average_precision_score(result["abusive"], result["score"].clip(lower=lowest)))


def replay_policy(table: pd.DataFrame, scores: np.ndarray, policy: Policy) -> dict[str, dict]:
    """For each episode with rows: its agent, highest tier and seconds until THROTTLE."""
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


def bootstrap(groups: list[np.ndarray], statistic: Callable[..., np.ndarray], *, samples: int = 10_000,
              seed: int = 1) -> tuple[float, float]:
    """95% percentile interval. Each group is an array with one row per episode.

    Rows are drawn whole, so columns stay paired. `statistic` receives, per
    group, the column means of all samples: arrays of shape (samples, columns).
    """
    rng = np.random.default_rng(seed)
    means = []
    for group in groups:
        # How often each row is drawn, which is all that a mean depends on.
        counts = rng.multinomial(len(group), np.full(len(group), 1 / len(group)), size=samples)
        means.append(counts @ group.astype(float) / len(group))
    low, high = np.percentile(statistic(*means), [2.5, 97.5])
    return float(low), float(high)
