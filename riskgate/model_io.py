"""Model directories: metadata.json plus model.json. No pickle.

A model is refused unless its file is intact and it was trained with the
feature definitions of this version of the code.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from riskgate.features import FEATURE_NAMES, feature_hash
from riskgate.policy import Policy
from riskgate.scorers import LogisticScorer, RulesScorer, Scorer, XGBoostScorer

KINDS = ("rules", "logistic", "xgboost")


class ModelError(Exception):
    """The model is missing, damaged or does not fit this version of the code."""


@dataclass(frozen=True)
class Model:
    scorer: Scorer
    throttle_at: float
    restrict_at: float
    metadata: dict


def save_model(directory: Path, kind: str, content: bytes, *, throttle_at: float, restrict_at: float,
               training: dict) -> None:
    """Writes a model. `content` is model.json; `training` documents its origin."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "model.json").write_bytes(content)
    metadata = {
        "kind": kind,
        "sha256": hashlib.sha256(content).hexdigest(),
        "feature_hash": feature_hash(),
        "features": list(FEATURE_NAMES),
        "thresholds": {"throttle": throttle_at, "restrict": restrict_at},
        "training": training,
    }
    (directory / "metadata.json").write_text(json.dumps(metadata, indent=1) + "\n")
    load_model(directory)  # never leave a model behind that cannot be loaded


def _load_scorer(kind: str, content: bytes) -> Scorer:
    if kind == "xgboost":
        import xgboost

        booster = xgboost.Booster()
        booster.load_model(bytearray(content))
        return XGBoostScorer(booster)
    parameters = json.loads(content)
    if kind == "logistic":
        return LogisticScorer(**parameters)
    if kind == "rules":
        return RulesScorer(parameters)
    raise ValueError(f"Unknown kind {kind!r}")


def load_model(directory: Path) -> Model:
    try:
        metadata = json.loads((directory / "metadata.json").read_text())
        content = (directory / "model.json").read_bytes()
        if hashlib.sha256(content).hexdigest() != metadata["sha256"]:
            raise ValueError("model.json does not match its checksum")
        if metadata["feature_hash"] != feature_hash():
            raise ValueError("it was trained with other feature definitions; train it again")
        thresholds = metadata["thresholds"]
        Policy(thresholds["throttle"], thresholds["restrict"])  # checks the order
        scorer = _load_scorer(metadata["kind"], content)
    except Exception as error:  # XGBoost raises its own types for damaged files
        raise ModelError(f"Cannot use the model in {directory}: {error}") from error
    return Model(scorer, float(thresholds["throttle"]), float(thresholds["restrict"]), metadata)
