"""Which clients exist in each data split, and with which seeds."""

import hashlib
import random
from dataclasses import asdict, dataclass

KNOWN_LEGIT = ("N1", "N2", "N3", "N4", "N5", "N6")
KNOWN_ABUSE = ("A1", "A2", "A3", "A4", "A5")
# Held out. These must never appear in training, validation or threshold tuning.
TEST_B_LEGIT = ("N7", "N8", "N9")
TEST_B_ABUSE = ("B1", "B2", "B3", "B4")

ABUSIVE_AGENTS = KNOWN_ABUSE + TEST_B_ABUSE
ALL_AGENTS = KNOWN_LEGIT + TEST_B_LEGIT + ABUSIVE_AGENTS


@dataclass(frozen=True)
class Split:
    legit: int
    abusive: int
    legit_agents: tuple[str, ...]
    abusive_agents: tuple[str, ...]
    ip_block: int  # clients get addresses 10.<ip_block>.x.y
    seconds: float = 600


SPLITS = {
    "bootstrap": Split(120, 40, KNOWN_LEGIT, KNOWN_ABUSE, 10, seconds=180),
    "pilot": Split(150, 50, KNOWN_LEGIT, KNOWN_ABUSE, 20),
    "train": Split(900, 300, KNOWN_LEGIT, KNOWN_ABUSE, 30),
    "validation": Split(600, 200, KNOWN_LEGIT, KNOWN_ABUSE, 40),
    "test_a": Split(600, 200, KNOWN_LEGIT, KNOWN_ABUSE, 50),
    "test_b": Split(400, 200, TEST_B_LEGIT, TEST_B_ABUSE, 60),
    "closed_loop": Split(200, 100, KNOWN_LEGIT + TEST_B_LEGIT, KNOWN_ABUSE + TEST_B_ABUSE, 70),
}
MAY_USE_TEST_B_AGENTS = {"test_b", "closed_loop"}


@dataclass(frozen=True)
class Episode:
    """One client behaving in one way for a while."""

    id: str
    split: str
    agent: str
    seed: int
    ip: str
    seconds: float

    @property
    def abusive(self) -> bool:
        return self.agent in ABUSIVE_AGENTS

    def as_dict(self) -> dict:
        return asdict(self)


def _seed(*parts) -> int:
    text = ":".join(map(str, parts))
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")


def build_manifest(split: str, seed: int, *, legit: int | None = None, abusive: int | None = None,
                   seconds: float | None = None) -> list[Episode]:
    """Returns the episodes of a split in run order. Same arguments, same result."""
    spec = SPLITS[split]
    counts = (
        (spec.legit_agents, spec.legit if legit is None else legit),
        (spec.abusive_agents, spec.abusive if abusive is None else abusive),
    )
    agents = [group[i % len(group)] for group, count in counts for i in range(count)]
    if len(agents) > 250 * 250:
        raise ValueError("Too many episodes for one address block")
    random.Random(_seed("order", split, seed)).shuffle(agents)

    episodes = [
        Episode(
            id=f"{split}-{seed}-{i:05d}",
            split=split,
            agent=agent,
            seed=_seed("episode", split, seed, i, agent),
            ip=f"10.{spec.ip_block}.{i // 250}.{i % 250 + 1}",
            seconds=spec.seconds if seconds is None else seconds,
        )
        for i, agent in enumerate(agents)
    ]
    check_isolation(episodes)
    return episodes


def check_isolation(episodes: list[Episode]) -> None:
    for episode in episodes:
        held_out = episode.agent in TEST_B_LEGIT + TEST_B_ABUSE
        if held_out and episode.split not in MAY_USE_TEST_B_AGENTS:
            raise ValueError(f"Held-out agent {episode.agent} in split {episode.split}")
