"""Turns scores into tiers. Pure logic: time is an argument."""

from dataclasses import dataclass
from enum import IntEnum

EXIT_FACTOR = 0.8


class Tier(IntEnum):
    NORMAL = 0
    THROTTLE = 1
    RESTRICT = 2


@dataclass(frozen=True)
class Policy:
    throttle_at: float  # score that leads from NORMAL to THROTTLE
    restrict_at: float  # score that leads from THROTTLE to RESTRICT
    release_seconds: float = 30
    tier_ttl_seconds: float = 60  # an unrenewed tier expires in Redis after this
    confirm_requests: int = 5

    def __post_init__(self):
        if not 0 < self.throttle_at <= self.restrict_at:
            raise ValueError(f"Need 0 < throttle ({self.throttle_at}) <= restrict ({self.restrict_at})")

    @property
    def exit_below(self) -> float:
        return EXIT_FACTOR * self.throttle_at


@dataclass
class ClientState:
    tier: Tier = Tier.NORMAL
    renewed_at: float = 0
    over_since_request: int | None = None  # request count when the score first was over
    calm_since: float | None = None

    def update(self, policy: Policy, score: float, total_requests: int, now: float) -> Tier:
        """One tick for a client with enough requests to be scored."""
        self.expire(policy, now)
        self.renewed_at = now

        # Tightening: over the threshold on two ticks with new requests between
        # them, because neighbouring windows are nearly identical.
        threshold = {Tier.NORMAL: policy.throttle_at, Tier.THROTTLE: policy.restrict_at}.get(self.tier)
        if threshold is None or score < threshold:
            self.over_since_request = None
        elif self.over_since_request is None:
            self.over_since_request = total_requests
        elif total_requests - self.over_since_request >= policy.confirm_requests:
            self.tier = Tier(self.tier + 1)
            self.over_since_request = None

        # Release: one tier after a continuous calm period.
        if self.tier == Tier.NORMAL or score >= policy.exit_below:
            self.calm_since = None
        elif self.calm_since is None:
            self.calm_since = now
        elif now - self.calm_since >= policy.release_seconds:
            self.tier = Tier(self.tier - 1)
            self.calm_since = now
        return self.tier

    def expire(self, policy: Policy, now: float) -> None:
        """Mirrors the expiry in Redis for a client that was not renewed.

        Call this instead of update() while a client has too few requests.
        """
        if self.tier != Tier.NORMAL and now - self.renewed_at >= policy.tier_ttl_seconds:
            self.tier = Tier.NORMAL
            self.over_since_request = self.calm_since = None
