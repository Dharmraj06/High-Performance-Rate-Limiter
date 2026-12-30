"""Scorers: feature matrix in, one score per client out. Higher is riskier."""

from typing import Protocol

import numpy as np

from riskgate.features import FEATURE_NAMES


class Scorer(Protocol):
    def score(self, matrix: np.ndarray) -> np.ndarray:
        """Scores for a matrix with one row per client, columns as FEATURE_NAMES."""

    def reasons(self, row: np.ndarray) -> list[tuple[str, float]]:
        """The features that raised this client's score, strongest first."""


def _strongest(contributions) -> list[tuple[str, float]]:
    pairs = [(name, float(value)) for name, value in contributions if value > 0]
    return sorted(pairs, key=lambda pair: -pair[1])[:3]


class RulesScorer:
    """Counts exceeded limits, plus how far they are exceeded on average.

    The whole part of a score is the number of conditions met.
    """

    def __init__(self, limits: dict[str, float]):
        unknown = set(limits) - set(FEATURE_NAMES)
        if unknown or not limits or min(limits.values()) <= 0:
            raise ValueError(f"Rules need positive limits for known features, got {limits}")
        self.names = list(limits)
        self._columns = [FEATURE_NAMES.index(name) for name in limits]
        self._limits = np.array(list(limits.values()), dtype=float)

    def _excess(self, matrix: np.ndarray) -> np.ndarray:
        return matrix[:, self._columns] / self._limits - 1

    def score(self, matrix: np.ndarray) -> np.ndarray:
        excess = self._excess(matrix)
        met = excess >= 0
        return met.sum(axis=1) + np.where(met, np.minimum(excess, 0.999), 0).mean(axis=1)

    def reasons(self, row: np.ndarray) -> list[tuple[str, float]]:
        excess = self._excess(row.reshape(1, -1))[0]
        return _strongest((name, 1 + value) for name, value in zip(self.names, excess) if value >= 0)


class LogisticScorer:
    """Logistic Regression from plain coefficients; needs no scikit-learn."""

    def __init__(self, mean, scale, coefficients, intercept: float):
        self._mean, self._scale, self._coefficients = (
            np.asarray(values, dtype=float) for values in (mean, scale, coefficients))
        self._intercept = float(intercept)
        for values in (self._mean, self._scale, self._coefficients):
            if values.shape != (len(FEATURE_NAMES),) or not np.isfinite(values).all():
                raise ValueError("Each parameter needs one finite value per feature")
        if not (self._scale > 0).all() or not np.isfinite(self._intercept):
            raise ValueError("Scales must be positive and the intercept finite")

    def _contributions(self, matrix: np.ndarray) -> np.ndarray:
        return (matrix - self._mean) / self._scale * self._coefficients

    def score(self, matrix: np.ndarray) -> np.ndarray:
        logits = self._contributions(matrix).sum(axis=1) + self._intercept
        return 1 / (1 + np.exp(-np.clip(logits, -500, 500)))

    def reasons(self, row: np.ndarray) -> list[tuple[str, float]]:
        return _strongest(zip(FEATURE_NAMES, self._contributions(row.reshape(1, -1))[0]))


class XGBoostScorer:
    def __init__(self, booster):
        if booster.num_features() != len(FEATURE_NAMES):
            raise ValueError("The model was trained with another number of features")
        self._booster = booster
        booster.set_param({"nthread": 1})  # small batches; do not compete with the gateway

    def score(self, matrix: np.ndarray) -> np.ndarray:
        return self._booster.inplace_predict(matrix).astype(float)

    def reasons(self, row: np.ndarray) -> list[tuple[str, float]]:
        import xgboost

        contributions = self._booster.predict(xgboost.DMatrix(row.reshape(1, -1)), pred_contribs=True)[0]
        return _strongest(zip(FEATURE_NAMES, contributions))
