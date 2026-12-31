import json

import numpy as np
import pandas as pd
import pytest

from riskgate.features import FEATURE_NAMES
from riskgate.model_io import load_model
from riskgate.policy import Policy, Tier
from riskgate.service.app import MODELS
from riskgate.training.build_dataset import ABUSIVE, AMBIGUOUS, LEGITIMATE, build, client_rows
from riskgate.training.simulate import simulate
from riskgate.training import train as training
from riskgate.training.episodes import (NEVER, average_precision, bootstrap, episode_scores, lowest_threshold,
                                        recall_at_budget, replay_policy)
from riskgate.training.train import KINDS, choose_thresholds, draw, fit, folds, matrix, training_rows
from riskgate.traffic.manifest import build_manifest


@pytest.fixture(scope="module")
def table(tmp_path_factory):
    directory = tmp_path_factory.mktemp("simulated")
    simulate(build_manifest("bootstrap", 1, legit=24, abusive=20, seconds=80), directory, 1, workers=2)
    return build(directory)


def test_simulation_is_repeatable(tmp_path):
    episodes = build_manifest("bootstrap", 4, legit=6, abusive=5, seconds=30)
    for name in "ab":
        simulate(episodes, tmp_path / name, 4, workers=2)
    for file in ("events.jsonl.gz", "labels.jsonl.gz", "manifest.json"):
        assert (tmp_path / "a" / file).read_bytes() == (tmp_path / "b" / file).read_bytes()


@pytest.fixture(scope="module")
def episodes(table):
    listed = table[["episode", "agent"]].drop_duplicates()
    # One more client that never made enough requests to be scored.
    return pd.concat([listed, pd.DataFrame([("silent", "A1")], columns=listed.columns)], ignore_index=True)


def test_folds_divide_episodes_evenly(table, episodes):
    fold = folds(episodes)
    assert set(fold) == set(episodes["episode"]) and set(fold.values()) <= set(range(training.FOLDS))
    for _, group in episodes.groupby("agent"):
        sizes = np.bincount([fold[e] for e in group["episode"]], minlength=training.FOLDS)
        assert sizes.max() - sizes.min() <= 1


@pytest.mark.parametrize("kind", KINDS)
def test_training_is_repeatable_and_separates(table, episodes, kind):
    rows = training_rows(table)
    settings = draw(kind, 1, rows)
    assert settings == draw(kind, 1, rows) != draw(kind, 2, rows)
    scorer, content = fit(kind, settings, rows)
    assert content == fit(kind, settings, rows)[1]
    throttle, restrict = choose_thresholds(table, episodes, scorer)
    results = replay_policy(table, scorer.score(matrix(table)), Policy(throttle, restrict)).values()
    assert not [r for r in results if r["agent"].startswith("N") and r["highest"] > Tier.NORMAL]
    assert [r for r in results if r["agent"].startswith("A") and r["highest"] == Tier.RESTRICT]


def random_walks(count, seed):
    rng = np.random.default_rng(seed)
    rows = []
    for e in range(count):
        total = 20
        for i, score in enumerate(np.clip(0.5 + np.cumsum(rng.normal(0, 0.1, 40)), 0, 1).round(2)):
            total += int(rng.integers(0, 4))
            rows.append([f"e{e:03d}", "N1" if e % 2 else "A1", i * 2000, total, score])
    table = pd.DataFrame(rows, columns=["episode", "agent", "now", "total_requests", "score"])
    return table, table[["episode", "agent"]].drop_duplicates()


def test_episode_score_agrees_with_the_policy():
    table, episodes = random_walks(60, seed=1)
    scores = table["score"].to_numpy()
    result = episode_scores(table, scores, episodes).set_index("episode")["score"]
    assert result.nunique() > 20
    for threshold in (0.05, 0.3, 0.5, 0.52, 0.7, 0.9, 1.0):
        replayed = replay_policy(table, scores, Policy(threshold, 2))
        for episode, outcome in replayed.items():
            assert (outcome["highest"] > Tier.NORMAL) == (result[episode] >= threshold)


def test_restrict_threshold_is_the_lowest_possible():
    table, _ = random_walks(20, seed=2)
    scores = table["score"].to_numpy()
    restrict = training.choose_restrict(table, scores, 0.3)

    def restricted(threshold):
        return any(r["highest"] == Tier.RESTRICT for r in replay_policy(table, scores, Policy(0.3, threshold)).values())

    assert restrict > 0.3 and not restricted(restrict) and restricted(restrict - 0.001)


def test_threshold_uses_the_budget_exactly():
    scores = np.arange(200) / 200  # 1% of 200 is 2
    threshold = lowest_threshold(scores)
    assert (scores >= threshold).sum() == 2 and (scores >= np.nextafter(threshold, 0)).sum() == 3
    assert lowest_threshold(np.array([NEVER] * 50)) > 0


def test_measures_on_an_example_worked_out_by_hand():
    result = pd.DataFrame({"abusive": [True] * 4 + [False] * 4, "score": [0.9, 0.8, 0.3, NEVER, 0.5, 0.2, 0.1, NEVER]})
    assert recall_at_budget(result) == 0.5  # no legitimate client may pass, so the threshold is just over 0.5
    # Precision at each abusive client: 1/1, 2/2, 3/4, and 4/8 for the last, tied one
    assert average_precision(result) == pytest.approx((1 + 1 + 3 / 4 + 4 / 8) / 4)


def test_bootstrap_interval():
    group = np.column_stack([np.repeat([1, 0], [60, 40]), np.repeat([1, 0], [50, 50])])
    low, high = bootstrap([group], lambda m: m[:, 0])
    assert (low, high) == pytest.approx((0.6 - 1.96 * 0.049, 0.6 + 1.96 * 0.049), abs=0.015)
    low, high = bootstrap([group], lambda m: m[:, 0] - m[:, 1])  # paired, so the interval is narrow
    assert 0.04 <= low < 0.1 < high <= 0.17


def test_unscored_clients_count_as_not_detected(table, episodes):
    result = episode_scores(table, np.ones(len(table)), episodes)
    assert len(result) == len(episodes)
    assert result.set_index("episode")["score"]["silent"] == NEVER
    assert not (result["score"] >= 0.0001).all()


def test_labels_become_ambiguous_after_the_attack():
    def entry(seconds, abusive):
        fields = {"ts": str(seconds * 1000), "ip": "i", "method": "GET", "tpl": "/", "path_h": "x", "obj_id": "",
                  "status": "200", "decision": "allow"}
        return seconds * 1000, fields, abusive

    log = [entry(s, 0) for s in range(0, 40)] + [entry(s, 1) for s in range(40, 60)] + [entry(s, 0) for s in
                                                                                       range(60, 800)]
    labels = {row[0] // 1000: row[2] for row in client_rows(log, 800_000)}
    assert min(labels) == 20  # the first tick with 20 requests
    assert {labels[s] for s in range(20, 40, 2)} == {LEGITIMATE}
    assert {labels[s] for s in range(40, 118, 2)} == {ABUSIVE}
    assert {labels[s] for s in range(120, 658, 2)} == {AMBIGUOUS}
    assert {labels[s] for s in range(660, 800, 2)} == {LEGITIMATE}


@pytest.mark.parametrize("name", MODELS)
def test_committed_models_load(name):
    model = load_model(MODELS[name])
    training_report = json.loads((MODELS[name].parents[1] / "results/training.json").read_text())
    kind = training_report["shipped"] if name == "ml" else name
    assert model.metadata["kind"] == kind
    assert model.metadata["thresholds"] == training_report["kinds"][kind]["thresholds"]
    assert "uncommitted" not in model.metadata["training"]["git_commit"]
    assert json.dumps(model.metadata["features"]) == json.dumps(FEATURE_NAMES)
