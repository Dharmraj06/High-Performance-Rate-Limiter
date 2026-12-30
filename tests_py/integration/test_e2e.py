"""The complete loop with the committed model. The demo checks its own steps."""

import asyncio

from riskgate.evaluation.demo import QUICK, Demo


def test_demo(redis, tmp_path, capsys):
    demo = Demo(QUICK, tmp_path)
    asyncio.run(demo.run())
    output = capsys.readouterr().out
    assert "All steps worked." in output
    assert "NORMAL -> THROTTLE -> RESTRICT" in output
    assert not list(redis.scan_iter(f"{demo.prefix}*"))  # cleaned up
