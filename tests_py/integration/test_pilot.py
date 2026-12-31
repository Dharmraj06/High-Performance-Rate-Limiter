from riskgate.evaluation.pilot import measure


def test_pilot_measures_the_whole_system(redis, tmp_path):
    result = measure(clients=12, seconds=8, seed=1, logs=tmp_path)
    # Timing limits and clock steps depend on the machine; these do not.
    failed = {name for name, passed in result["checks"].items() if not passed}
    assert not {name for name in failed if "p99" not in name and "clock" not in name}
    assert result["traffic"]["episodes"] == 12 and result["traffic"]["requests"] > 50
    assert result["passed"] == (not failed)
    assert not list(tmp_path.glob("**/*.gz"))  # no traffic is kept
    assert not list(redis.scan_iter("rg:pilot-*"))
