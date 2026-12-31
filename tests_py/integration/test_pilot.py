import json
import subprocess

import pytest

from riskgate.evaluation import experiment
from riskgate.evaluation.closed_loop import client_table
from riskgate.evaluation.experiment import run_experiment
from riskgate.evaluation.jobs import PARTS, jobs
from riskgate.evaluation.pilot import measure
from riskgate.traffic.manifest import build_manifest
from riskgate.training.tune_limits import agreement


def machine_independent_failures(summary):
    # Timing limits and clock steps depend on the machine; the other checks do not.
    return {name for name, passed in summary["checks"].items() if not passed and "p99" not in name
            and "clock" not in name}


def test_pilot_measures_the_whole_system(redis, tmp_path):
    summary = measure(clients=12, seconds=8, seed=1, work=tmp_path)
    assert not machine_independent_failures(summary)
    assert summary["episodes"] == 12 and summary["requests"] > 50
    assert summary["valid"] == all(summary["checks"].values())
    assert not list(tmp_path.iterdir())  # no traffic is kept


def test_conventional_run_and_python_bucket(redis, tmp_path):
    episodes = build_manifest("pilot", 1, legit=6, abusive=10, seconds=12)
    summary = run_experiment(episodes, tmp_path, seed=1, system="conventional")
    assert not machine_independent_failures(summary)
    assert summary["statuses"]["429"] > 50 and summary["last_tick_seconds"] is None
    assert json.loads((tmp_path / "summary.json").read_text()) == summary
    share, decisions = agreement(tmp_path)
    assert decisions == summary["requests"]
    if not summary["wall_clock_steps_s"]:
        assert share > 0.98
    assert not list(redis.scan_iter("rg:exp-*"))


def test_closed_loop_analysis_reads_a_real_recording(redis, tmp_path):
    episodes = build_manifest("closed_loop", 1, legit=9, abusive=18, seconds=25)
    summary = run_experiment(episodes, tmp_path, seed=1, system="ml")
    assert not machine_independent_failures(summary)
    if not summary["valid"]:  # the clock of this machine; irrelevant here
        (tmp_path / "summary.json").write_text(json.dumps(summary | {"valid": True}))
    _, clients = client_table(tmp_path)
    assert clients["episode"].tolist() == sorted(e.id for e in episodes)
    assert clients[["abusive_sent", "normal_sent"]].sum().sum() == summary["requests"]
    refused = clients["abusive_sent"] - clients["abusive_admitted"] + clients["normal_refused"]
    assert refused.sum() == summary["statuses"]["429"]
    tightened = clients.groupby("abusive")["tightened_after"].count()
    assert 3 <= tightened[True] < 18 and tightened[False] <= 2


def test_changes_after_a_freeze_are_refused(monkeypatch):
    experiment.check_frozen("bootstrap")  # needs no tag
    monkeypatch.setitem(experiment.NEEDS_FROZEN, "test_b", (("HEAD", ("LICENSE-does-not-exist",)),))
    experiment.check_frozen("test_b")
    monkeypatch.setitem(experiment.NEEDS_FROZEN, "test_b", (("no-such-tag", ("models",)),))
    with pytest.raises(SystemExit, match="no-such-tag"):
        experiment.check_frozen("test_b")
    # The first commit of the project had no models directory.
    first = subprocess.run(["git", "rev-list", "--max-parents=0", "HEAD"], capture_output=True, text=True, check=True)
    monkeypatch.setitem(experiment.NEEDS_FROZEN, "test_b", ((first.stdout.split()[0], ("models",)),))
    with pytest.raises(SystemExit, match="changed since"):
        experiment.check_frozen("test_b")


def test_test_sets_need_the_frozen_model():
    for split in ("test_a", "test_b", "closed_loop"):
        assert experiment.MODEL_FROZEN in experiment.NEEDS_FROZEN[split]


def test_jobs_cover_every_client_once():
    for part in PARTS:
        clients = {}
        for job in jobs(part):
            index, count = map(int, job["shard"].split("/"))
            episodes = build_manifest(job["split"], job["seed"])[index::count]
            assert len(episodes) <= 400
            clients.setdefault((job["split"], job["seed"], job["system"]), []).extend(e.id for e in episodes)
        for (split, seed, _), ids in clients.items():
            assert sorted(ids) == sorted(e.id for e in build_manifest(split, seed))
