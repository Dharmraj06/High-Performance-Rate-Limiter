import json
import re
from pathlib import Path

from riskgate import config

ROOT = Path(__file__).resolve().parents[2]
HEADER = (ROOT / "gateway/include/config.h").read_text()


def test_python_and_gateway_have_the_same_default_limits():
    def limit(name):
        return tuple(map(float, re.search(rf"TierLimit {name}\{{([\d.]+), ([\d.]+)\}}", HEADER).groups()))

    assert limit("normal") == (config.BASE_CAPACITY, config.BASE_RATE)
    assert limit("login") == (config.LOGIN_CAPACITY, config.LOGIN_RATE)
    assert limit("throttle")[1] == config.BASE_RATE / 4


def test_default_limits_are_the_chosen_ones():
    chosen = json.loads((ROOT / "results/limits.json").read_text())
    assert (chosen["base"]["capacity"], chosen["base"]["rate"]) == (config.BASE_CAPACITY, config.BASE_RATE)
    assert (chosen["login"]["capacity"], chosen["login"]["rate"]) == (config.LOGIN_CAPACITY, config.LOGIN_RATE)
