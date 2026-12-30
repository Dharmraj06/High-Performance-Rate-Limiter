import json

import pandas as pd
import pytest

from riskgate.features import FEATURE_NAMES
from riskgate.model_io import load_model
from riskgate.policy import Policy, Tier
from riskgate.scorers import LogisticScorer
from riskgate.service.app import MODELS
from riskgate.training.build_dataset import ABUSIVE, AMBIGUOUS, LEGITIMATE, build, client_rows
from riskgate.training.simulate import simulate
from riskgate.training.train import choose_thresholds, fit_logistic, replay_policy, split_episodes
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


def test_episodes_are_not_shared_between_parts(table):
    train, validation = split_episodes(table, 1)
    assert not set(train["episode"]) & set(validation["episode"])
    assert len(train) + len(validation) == len(table)
    episodes = table.groupby("agent")["episode"].nunique()
    assert set(validation["agent"]) >= set(episodes[episodes >= 2].index)
    assert set(train["agent"]) == set(episodes.index)


def test_training_is_repeatable_and_separates(table):
    train, validation = split_episodes(table, 1)
    parameters = fit_logistic(train)
    assert parameters == fit_logistic(train)
    scorer = LogisticScorer(**parameters)
    throttle, restrict = choose_thresholds(validation, scorer, "logistic")
    results = replay_policy(validation, scorer.score(validation[list(FEATURE_NAMES)].to_numpy()),
                            Policy(throttle, restrict)).values()
    assert not [r for r in results if r["agent"].startswith("N") and r["highest"] > Tier.NORMAL]
    assert [r for r in results if r["agent"].startswith("A") and r["highest"] == Tier.RESTRICT]


def test_thresholds_respect_legitimate_clients():
    """A legitimate client that scores 0.9 must push both thresholds above it."""
    class FirstFeature:
        def score(self, matrix):
            return matrix[:, 0]

    rows = [["e", "N1", i * 2000, 20 + 10 * i, 0, 0.9, *[0.0] * (len(FEATURE_NAMES) - 1)] for i in range(10)]
    columns = ["episode", "agent", "now", "total_requests", "label", *FEATURE_NAMES]
    throttle, restrict = choose_thresholds(pd.DataFrame(rows, columns=columns), FirstFeature(), "logistic")
    assert 0.9 < throttle <= restrict < 0.91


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
    assert "not evaluated" in model.metadata["training"]["note"].lower()
    assert json.dumps(model.metadata["features"]) == json.dumps(FEATURE_NAMES)
