"""In its own file so that it can run at the same time as test_e2e.py."""

import asyncio

import pytest

from riskgate.evaluation.demo import QUICK, Demo, StepFailed


def test_demo_fails_when_a_step_does_not_happen(redis, tmp_path, monkeypatch, capsys):
    """Without a usable model nobody is tightened; the demo must notice."""
    monkeypatch.setenv("MODEL_DIR", str(tmp_path / "missing"))
    monkeypatch.setattr(Demo, "watch", short_watch(Demo.watch))
    with pytest.raises(StepFailed, match="RESTRICT"):
        asyncio.run(Demo(QUICK, tmp_path).run())


def short_watch(watch):
    return lambda self, seconds, *args: watch(self, min(seconds, 12), *args)
