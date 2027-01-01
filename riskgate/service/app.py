"""HTTP interface of the risk service: health, metrics and explanations.

It binds to localhost by default, because it shows client addresses.
"""

import logging
import os
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, Response

from riskgate.config import connect_redis
from riskgate.features import FEATURE_NAMES
from riskgate.model_io import ModelError, load_model
from riskgate.policy import Policy, Tier
from riskgate.service.consumer import RiskLoop
from riskgate.service.engine import ClientView, Engine

log = logging.getLogger("riskgate")

ROOT = Path(__file__).resolve().parents[2]
MODELS = {"rules": ROOT / "models/rules", "ml": ROOT / "models/current"}


@dataclass(frozen=True)
class Settings:
    model_dir: Path = MODELS["ml"]
    write_tiers: bool = True
    tick_seconds: float = 2
    tier_ttl_seconds: float = 60
    release_seconds: float = 30

    @classmethod
    def from_environment(cls) -> "Settings":
        env = os.environ
        scorer = env.get("SCORER", "ml")
        if scorer not in MODELS:
            raise ValueError(f"SCORER must be one of {', '.join(MODELS)}, got {scorer!r}")
        write = env.get("WRITE_TIERS", "true").lower()
        if write not in ("true", "false"):
            raise ValueError(f"WRITE_TIERS must be true or false, got {write!r}")

        def seconds(name: str, default: float) -> float:
            value = float(env.get(name, default))
            if not 0.05 <= value <= 3600:
                raise ValueError(f"{name} must be from 0.05 to 3600 seconds, got {value}")
            return value

        settings = cls(Path(env.get("MODEL_DIR", MODELS[scorer])), write == "true", seconds("TICK_SECONDS", 2),
                       seconds("TIER_TTL_SECONDS", 60), seconds("RELEASE_SECONDS", 30))
        if settings.tier_ttl_seconds < 2 * settings.tick_seconds:
            raise ValueError("TIER_TTL_SECONDS must be at least twice TICK_SECONDS, or tiers expire between ticks")
        return settings


def _exit() -> None:
    """Ends the process, so that it can be restarted and replays the stream.

    Without its loop the service would keep answering but protect nobody. All
    state is in memory and in Redis, so there is nothing to save.
    """
    log.critical("Stopping, because tiers are no longer maintained")
    logging.shutdown()
    os._exit(1)


def create_app(settings: Settings) -> FastAPI:
    model = loop = None
    model_error = None
    try:
        model = load_model(settings.model_dir)
        policy = Policy(model.throttle_at, model.restrict_at, settings.release_seconds, settings.tier_ttl_seconds)
        loop = RiskLoop(connect_redis(timeout=2), Engine(model.scorer, policy), policy,
                        tick_seconds=settings.tick_seconds, write_tiers=settings.write_tiers, on_failure=_exit)
    except ModelError as error:
        # Keep running so that the reason can be seen, but never write a tier.
        model_error = str(error)
        log.error("%s", error)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if loop:
            loop.start()
        yield
        if loop:
            loop.stop()
            loop.join(5)

    app = FastAPI(title="RiskGate risk service", lifespan=lifespan)

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready(response: Response):
        problem = loop.problem() if loop else model_error
        if problem:
            response.status_code = 503
        return {"ready": problem is None, "problem": problem, "writes_tiers": settings.write_tiers,
                "model": model.metadata["kind"] if model else None}

    def describe(view: ClientView) -> dict:
        return {
            "requests_600s": view.requests, "score": view.score, "tier": view.tier.name,
            "reasons": [name for name, _ in model.scorer.reasons(np.array(view.features))],
        }

    @app.get("/clients")
    def clients(limit: int = 50):
        """Scored clients, riskiest first."""
        views = loop.latest.clients if loop else {}
        riskiest = sorted(views, key=lambda c: (-views[c].tier, -views[c].score))[: max(0, limit)]
        return {"scored": len(views), "clients": [{"client": c, **describe(views[c])} for c in riskiest]}

    @app.get("/clients/{client:path}")
    def client(client: str):
        # The tick may be replaced meanwhile, so take one consistent pair.
        latest, position = (loop.latest, loop.latest_position) if loop else (None, "")
        view = latest.clients.get(client) if latest else None
        if view is None:
            raise HTTPException(404, "Not scored: unknown, or too few requests in the last 600 seconds")
        return {"client": client, **describe(view), "features": dict(zip(FEATURE_NAMES, view.features)),
                "as_of": {"now_ms": latest.now_ms, "stream_id": position}}

    @app.get("/metrics")
    def metrics():
        lines = []

        def add(name: str, kind: str, text: str, *values: tuple[str, float]):
            lines.extend((f"# HELP riskgate_{name} {text}", f"# TYPE riskgate_{name} {kind}"))
            lines.extend(f"riskgate_{name}{labels} {value}" for labels, value in values)

        add("ready", "gauge", "1 if tiers are being maintained", ("", int(bool(loop) and loop.problem() is None)))
        if loop:
            stats, tiers = loop.stats, Counter(v.tier for v in loop.latest.clients.values())
            add("events_total", "counter", "Events processed", ("", stats.events))
            add("events_malformed_total", "counter", "Events that could not be read", ("", stats.malformed))
            add("ticks_total", "counter", "Completed ticks", ("", stats.ticks))
            add("last_tick_age_seconds", "gauge", "Time since the last tick", ("", loop.tick_age()))
            add("last_tick_duration_seconds", "gauge", "Duration of the last tick", ("", stats.tick_seconds))
            add("lag_seconds", "gauge", "How far behind the event stream", ("", stats.lag_seconds))
            add("scored_clients", "gauge", "Clients with enough requests, by tier",
                *((f'{{tier="{tier.name}"}}', tiers[tier]) for tier in Tier))
            add("clients_evicted_total", "counter", "Clients forgotten because there were too many",
                ("", loop.evicted))
            add("clients_failed_total", "counter", "Clients that could not be evaluated because of an error",
                ("", loop.failed))
            add("tier_changes_total", "counter", "Tier changes", ("", stats.tier_changes))
            add("redis_errors_total", "counter", "Failed Redis operations", ("", stats.redis_errors))
        return Response("\n".join(lines).replace(" inf", " +Inf") + "\n", media_type="text/plain; version=0.0.4")

    return app
