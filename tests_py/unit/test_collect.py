import hashlib
import json

import pytest

from riskgate.evaluation import collect
from riskgate.evaluation.jobs import jobs
from riskgate.traffic.manifest import build_manifest


@pytest.fixture
def download(tmp_path, monkeypatch):
    """Recordings of the pilot as GitHub delivers them, and a project directory to move them to."""
    for job in jobs("pilot"):
        directory = tmp_path / "download" / job["name"] / job["name"]
        directory.mkdir(parents=True)
        for name in ("events.jsonl.gz", "labels.jsonl.gz"):
            (directory / name).write_bytes(name.encode())
        digest = hashlib.sha256(b"events.jsonl.gz").hexdigest()
        (directory / "events.jsonl.gz.sha256").write_text(f"{digest}  events.jsonl.gz\n")
        episodes = [e.as_dict() for e in build_manifest(job["split"], job["seed"])]
        (directory / "manifest.json").write_text(json.dumps({"episodes": episodes}))
        (directory / "summary.json").write_text(json.dumps({
            "valid": True, "checks": {}, "seed": job["seed"], "system": job["system"], "requests": 5, "limits": {},
            "git_commit": "c", "latency_ms": {"p99": 1}, "scheduling_lag_ms": {"p99": 1}}))
    monkeypatch.setattr(collect, "ROOT", tmp_path / "project")
    monkeypatch.setattr("sys.argv", ["collect", "--part", "pilot", "--download", str(tmp_path / "download"),
                                     "--run-url", "url"])
    return tmp_path


def change(download, file, **values):
    path = download / "download" / "pilot-101-passthrough-0" / "pilot-101-passthrough-0" / file
    path.write_text(json.dumps(json.loads(path.read_text()) | values))


def test_complete_recordings_are_accepted_once(download):
    collect.main()
    manifest = json.loads((download / "project/data/manifests/pilot.json").read_text())
    assert [r["clients"] for r in manifest["recordings"]] == [200, 200]
    assert (download / "project/data/raw/pilot-101-conventional-0/events.jsonl.gz").exists()
    with pytest.raises(SystemExit, match="missing"):
        collect.main()


@pytest.mark.parametrize("file, values, message", [
    ("summary.json", {"valid": False}, "not valid"),
    ("summary.json", {"system": "ml"}, "another seed or system"),
    ("summary.json", {"git_commit": "d"}, "different limits or code"),
    ("manifest.json", {"episodes": []}, "clients differ"),
])
def test_wrong_recordings_are_refused(download, file, values, message):
    change(download, file, **values)
    with pytest.raises(SystemExit, match=message):
        collect.main()
    assert not (download / "project").exists()


def test_damaged_events_are_refused(download):
    path = download / "download" / "pilot-101-conventional-0" / "pilot-101-conventional-0" / "events.jsonl.gz"
    path.write_bytes(b"other")
    with pytest.raises(SystemExit, match="damaged"):
        collect.main()
