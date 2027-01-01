"""Settings shared by the Python programs."""

import os

import redis

# Conventional limits per client: tokens, and tokens per second. Chosen from pilot
# traffic by riskgate.training.tune_limits (results/limits.json). The gateway reads
# the same variables; the defaults must equal those in gateway/include/config.h.
# Attack speeds are relative to BASE_RATE.
BASE_CAPACITY = float(os.environ.get("BASE_CAPACITY", "20"))
BASE_RATE = float(os.environ.get("BASE_RATE", "3"))
LOGIN_CAPACITY = float(os.environ.get("LOGIN_CAPACITY", "10"))
LOGIN_RATE = float(os.environ.get("LOGIN_RATE", "0.05"))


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
        encoding_errors="replace",  # one entry with damaged text must not stop the reader
    )
