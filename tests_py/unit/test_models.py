import json

import numpy as np
import pytest
import xgboost
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from riskgate import model_io
from riskgate.features import FEATURE_NAMES
from riskgate.model_io import ModelError, load_model, save_model
from riskgate.scorers import LogisticScorer, RulesScorer

RNG = np.random.default_rng(1)
X = RNG.normal(size=(400, len(FEATURE_NAMES))) * RNG.uniform(0.1, 5, len(FEATURE_NAMES))
Y = (X[:, 0] + X[:, 3] + RNG.normal(size=400) > 0).astype(int)


def row(**values):
    return np.array([[values.get(name, 0.0) for name in FEATURE_NAMES]])


def save(directory, kind, content):
    save_model(directory, kind, content, throttle_at=0.5, restrict_at=0.9, training={"note": "test"})
    return load_model(directory)


def test_logistic_equals_scikit_learn(tmp_path):
    scaler = StandardScaler().fit(X)
    reference = LogisticRegression().fit(scaler.transform(X), Y)
    content = json.dumps({"mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
                          "coefficients": reference.coef_[0].tolist(), "intercept": reference.intercept_[0]})
    model = save(tmp_path, "logistic", content.encode())
    expected = reference.predict_proba(scaler.transform(X))[:, 1]
    assert np.abs(model.scorer.score(X) - expected).max() < 1e-9
    assert (model.throttle_at, model.restrict_at) == (0.5, 0.9)


def test_xgboost_round_trip(tmp_path):
    booster = xgboost.train({"objective": "binary:logistic", "max_depth": 3}, xgboost.DMatrix(X, Y), 10)
    model = save(tmp_path, "xgboost", bytes(booster.save_raw("json")))
    assert np.allclose(model.scorer.score(X), booster.predict(xgboost.DMatrix(X)), atol=1e-6)
    assert model.scorer.reasons(X[np.argmax(X[:, 0] + X[:, 3])])


def test_rules_by_hand():
    rules = RulesScorer({"auth_fail_ratio_600": 0.4, "rate_60": 5.0})
    assert rules.score(row(auth_fail_ratio_600=0.39, rate_60=4))[0] == 0
    assert rules.score(row(auth_fail_ratio_600=0.6))[0] == pytest.approx(1 + 0.5 / 2)
    assert rules.score(row(auth_fail_ratio_600=99, rate_60=5))[0] == pytest.approx(2 + 0.999 / 2)
    assert rules.reasons(row(auth_fail_ratio_600=0.6)[0]) == [("auth_fail_ratio_600", pytest.approx(1.5))]
    with pytest.raises(ValueError):
        RulesScorer({"ip": 1})


def test_reasons_name_the_strongest_feature():
    ones = np.ones(len(FEATURE_NAMES))
    scorer = LogisticScorer(0 * ones, ones, ones, 0)
    assert [name for name, _ in scorer.reasons(row(login_share_600=3, rate_60=1, iat_cv_600=-2)[0])] == [
        "login_share_600", "rate_60"]


def test_unusable_models_are_refused(tmp_path, monkeypatch):
    rules = json.dumps({"rate_60": 5}).encode()
    with pytest.raises(ModelError, match="missing"):
        load_model(tmp_path / "missing")

    save(tmp_path, "rules", rules)
    (tmp_path / "model.json").write_bytes(rules + b" ")
    with pytest.raises(ModelError, match="checksum"):
        load_model(tmp_path)

    for content, kind in ((b"{", "rules"), (b"broken", "xgboost"), (b'{"mean": [1]}', "logistic"), (rules, "magic")):
        with pytest.raises(ModelError):
            save(tmp_path, kind, content)

    save(tmp_path, "rules", rules)
    monkeypatch.setattr(model_io, "feature_hash", lambda: "different")
    with pytest.raises(ModelError, match="feature definitions"):
        load_model(tmp_path)
