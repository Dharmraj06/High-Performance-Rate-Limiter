import re
from pathlib import Path

from riskgate import config

HEADER = (Path(__file__).resolve().parents[2] / "gateway/include/config.h").read_text()


def test_python_and_gateway_have_the_same_default_limits():
    def limit(name):
        return tuple(map(float, re.search(rf"TierLimit {name}\{{([\d.]+), ([\d.]+)\}}", HEADER).groups()))

    assert limit("normal") == (config.BASE_CAPACITY, config.BASE_RATE)
    assert limit("login") == (config.LOGIN_CAPACITY, config.LOGIN_RATE)
    assert limit("throttle")[1] == config.BASE_RATE / 4
