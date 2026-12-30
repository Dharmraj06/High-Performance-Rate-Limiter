"""Settings shared by the Python programs."""

import os

import redis

# Conventional per-client refill rate in requests per second. The gateway reads
# the same variable with the same default; attack speeds are relative to it.
BASE_RATE = float(os.environ.get("BASE_RATE", "5"))


# Of all keys; the gateway reads the same variable.
REDIS_PREFIX = os.environ.get("REDIS_PREFIX", "rg:")


def connect_redis(port: int | None = None, timeout: float = 10) -> redis.Redis:
    """Connects to RiskGate's Redis: REDIS_HOST and REDIS_PORT, default 6390."""
    return redis.Redis(
        host=os.environ.get("REDIS_HOST", "127.0.0.1"),
        port=port if port is not None else int(os.environ.get("REDIS_PORT", "6390")),
        socket_connect_timeout=2,
        socket_timeout=timeout,
        decode_responses=True,
    )
