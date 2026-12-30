import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import support  # noqa: E402

from riskgate.config import connect_redis  # noqa: E402


@pytest.fixture(scope="session")
def redis():
    assert support.GATEWAY.exists(), f"{support.GATEWAY} is missing: build the project first"
    client = connect_redis(support.REDIS_PORT)
    client.ping()  # fails, rather than skips, when scripts/dev_up.sh was not run
    return client


@pytest.fixture(scope="module")
def upstream():
    with support.echo_server() as server:
        yield server


@pytest.fixture
def relay():
    relay = support.RedisRelay()
    yield relay
    relay.close()
