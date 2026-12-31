import gzip
import json

import numpy as np
import pandas as pd
import pytest

from riskgate.evaluation import closed_loop, diagnose, offline
from riskgate.features import FEATURE_NAMES
from riskgate.model_io import Model


class FirstFeature:
    def score(self, matrix):
        return matrix[:, 0]


def test_offline_measures_on_a_small_example():
    rows, episodes = [], []
    # Scores of the clients; the threshold is 0.5. A2 is never scored.
    for name, agent, score in (("a", "B1", 0.9), ("b", "B1", 0.4), ("c", "N7", 0.6), ("d", "N7", 0.1), ("e", "N8", 0.2),
                               ("f", "N8", 0.3), ("g", "B2", None)):
        episodes.append((name, agent))
        if score is not None:
            rows += [[name, agent, i * 2000, 20 + 10 * i, 0, score, *[0.0] * (len(FEATURE_NAMES) - 1)] for i in range(3)]
    table = pd.DataFrame(rows, columns=["episode", "agent", "now", "total_requests", "label", *FEATURE_NAMES])
    models = {"rules": Model(FirstFeature(), 0.7, 0.8, {}), "logistic": Model(FirstFeature(), 0.5, 0.8, {})}
    report = offline.evaluate(table, pd.DataFrame(episodes, columns=["episode", "agent"]), models, "logistic")
    assert report["episodes"] == {"legitimate": 4, "abusive": 3, "never_scored": 1}
    result = report["results"]["logistic"]
    assert result["recall"]["value"] == pytest.approx(1 / 3) and result["false_positive_rate"]["value"] == 0.25
    assert result["precision"] == pytest.approx(0.5) and result["f1"] == pytest.approx(0.4)
    assert result["precision_if_abusive_share_is"]["0.01"] == pytest.approx((0.01 / 3) / (0.01 / 3 + 0.25 * 0.99))
    assert result["by_agent"]["B1"] == {"episodes": 2, "throttled": 1, "restricted": 0, "median_seconds_to_throttle": 2}
    assert report["shipped_minus_rules"]["recall"]["value"] == 0
    assert report["shipped_minus_rules"]["false_positive_rate"]["value"] == 0.25
    assert not offline.h1_supported(report)


@pytest.mark.parametrize("recall_low, extra, expected", [(0.01, 0.01, True), (0.0, 0.0, False), (0.2, 0.011, False)])
def test_h1_needs_recall_without_false_positives(recall_low, extra, expected):
    gain = {"recall": {"interval": [recall_low, 0.5]}, "false_positive_rate": {"value": extra}}
    assert offline.h1_supported({"shipped_minus_rules": gain}) is expected


def write_run(directory, seed, system, admitted, *, valid=True):
    """One attacker with ten attempts and one legitimate client with one refused request of four."""
    directory.mkdir()
    episodes = [{"id": f"{seed}-0", "agent": "A5", "ip": "1"}, {"id": f"{seed}-1", "agent": "N1", "ip": "2"}]
    events = [("1", second, 1, second < admitted, "NORMAL" if second < admitted else "THROTTLE") for second in range(10)]
    events += [("2", second, 0, second != 2, "NORMAL") for second in range(4)]
    (directory / "summary.json").write_text(json.dumps(
        {"valid": valid, "seed": seed, "system": system, "git_commit": "c"}))
    (directory / "manifest.json").write_text(json.dumps({"episodes": episodes}))
    with gzip.open(directory / "labels.jsonl.gz", "wt") as labels, gzip.open(directory / "events.jsonl.gz", "wt") as log:
        for i, (ip, second, abusive, allowed, tier) in enumerate(events):
            labels.write(json.dumps({"rid": i, "abusive": abusive}) + "\n")
            log.write(json.dumps({"rid": i, "ip": ip, "ts": str(1000 * second), "tier": tier,
                                  "decision": "allow" if allowed else "deny"}) + "\n")
    return directory


def test_closed_loop_measures(tmp_path, monkeypatch):
    runs = [write_run(tmp_path / f"{seed}-{system}", seed, system, admitted)
            for seed in (1, 2) for system, admitted in (("conventional", 10), ("rules", 5), ("ml", 2))]
    out = tmp_path / "result.json"
    monkeypatch.setattr("sys.argv", ["closed_loop", "--runs", *map(str, runs), "--out", str(out)])
    closed_loop.main()
    report = json.loads(out.read_text())
    ml = report["systems"]["ml"]
    assert (ml["abusive_requests_sent"], ml["abusive_requests_admitted"]) == (20, 4)
    assert ml["legitimate_refused_share"] == 0.25 and ml["abusive_clients_never_tightened"] == 0
    assert ml["median_seconds_to_tighten"] == 2 and report["systems"]["conventional"]["median_seconds_to_tighten"] is None
    assert ml["by_agent"]["A5"]["abusive_admitted"] == 4
    assert report["ml_against"]["conventional"]["reduction_of_admitted_abuse"]["value"] == pytest.approx(0.8)
    assert report["ml_against"]["rules"]["reduction_of_admitted_abuse"]["by_seed"] == {"1": 0.6, "2": 0.6}
    assert report["ml_against"]["rules"]["extra_legitimate_refused_share"]["value"] == 0
    assert report["h2_supported"]

    monkeypatch.setattr("sys.argv", ["closed_loop", "--runs", *map(str, runs[:-1]), "--out", str(out)])
    with pytest.raises(SystemExit, match="exactly one run"):
        closed_loop.main()
    with pytest.raises(SystemExit, match="not a valid recording"):
        closed_loop.client_table(write_run(tmp_path / "bad", 1, "ml", 2, valid=False))


def test_time_at_a_stricter_tier(tmp_path):
    _, clients = closed_loop.client_table(write_run(tmp_path / "run", 1, "ml", 4))
    attacker = clients.set_index("agent").loc["A5"]
    assert attacker["tightened_after"] == 4 and attacker["tightened_seconds"] == 5  # from second 4 to the last, 9
    assert np.isnan(clients.set_index("agent").loc["N1", "tightened_after"])


def test_diagnostics_count_by_behaviour(tmp_path):
    (tmp_path / "summary.json").write_text(json.dumps({"system": "ml"}))
    (tmp_path / "manifest.json").write_text(json.dumps({"episodes": [
        {"agent": "A1", "ip": "1"}, {"agent": "N1", "ip": "2"}, {"agent": "N1", "ip": "3"}]}))
    with gzip.open(tmp_path / "events.jsonl.gz", "wt") as log:
        for ip, method, template, status, tier in (
                ("1", "POST", "/login", "401", "NORMAL"), ("1", "POST", "/login", "429", "RESTRICT"),
                ("2", "POST", "/cart", "400", "NORMAL"), ("2", "GET", "/x", "404", "THROTTLE"),
                ("3", "GET", "/x", "404", "NORMAL"), ("3", "GET", "/", "200", "NORMAL")):
            log.write(json.dumps({"ip": ip, "method": method, "tpl": template, "status": status, "tier": tier,
                                  "decision": "deny" if status == "429" else "allow"}) + "\n")
    counts = diagnose.traffic([tmp_path])
    assert counts["A1"] == {"requests": 2, "admitted": 1, "post_login": 2, "post_other": 0,
                            "share_404_of_admitted": 0, "share_400_of_admitted": 0}
    assert counts["N1"] == {"requests": 4, "admitted": 4, "post_login": 0, "post_other": 1,
                            "share_404_of_admitted": 0.5, "share_400_of_admitted": 0.25}
    assert diagnose.restricted([tmp_path]) == {"ml": {"A1": 1, "N1": 0}}
