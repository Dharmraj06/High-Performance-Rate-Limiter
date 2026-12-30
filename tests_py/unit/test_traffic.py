"""Agents run against the real demo API on a virtual clock, without waiting."""

import asyncio
import collections

import httpx
import pytest

from riskgate.config import BASE_RATE
from riskgate.demo_api.app import app
from riskgate.traffic import manifest
from riskgate.traffic.agents_abuse import wordlist
from riskgate.traffic.manifest import Episode, build_manifest
from riskgate.traffic.runner import AGENTS, run_episode
from riskgate.traffic.session import Reply


class VirtualClockLoop(asyncio.SelectorEventLoop):
    """Jumps to the next timer instead of sleeping."""

    def __init__(self):
        super().__init__()
        self._now = 0.0

    def time(self):
        return self._now

    def _run_once(self):
        if not self._ready and self._scheduled:
            self._now = max(self._now, self._scheduled[0]._when)
        super()._run_once()


def play(agent, *, seed=1, seconds=300, split="closed_loop", refuse_every=0, api=True):
    """Returns [(time, request, reply)] of one episode.

    api=False answers everything with 200, for tests about timing only.
    """
    log = []

    async def main():
        loop = asyncio.get_running_loop()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://shop") as http:
            async def send(episode, request):
                now = loop.time()
                if refuse_every and len(log) % refuse_every == refuse_every - 1:
                    reply = Reply(429, {}, 3)
                elif not api:
                    reply = Reply(200, {"token": "t"})
                else:
                    headers = {"Authorization": f"Bearer {request.token}"} if request.token else {}
                    response = await http.request(request.method, request.target, data=request.form,
                                                  json=request.json, headers=headers)
                    reply = Reply(response.status_code, response.json())
                log.append((now, request, reply))
                return reply

            await run_episode(Episode("e", split, agent, seed, "10.0.0.1", seconds), send)
            assert loop.time() <= seconds + 1e-6
            assert len(asyncio.all_tasks()) == 1  # nobody keeps sending after the end

    with asyncio.Runner(loop_factory=VirtualClockLoop) as runner:
        runner.run(main())
    return log


@pytest.mark.parametrize("agent", AGENTS)
def test_agent_is_repeatable_and_labelled(agent):
    seconds = 30 if agent == "A5" else 180  # A5 sends up to 20 requests per second
    first = play(agent, seconds=seconds)
    assert first == play(agent, seconds=seconds)
    assert [r for _, r, _ in first] != [r for _, r, _ in play(agent, seconds=seconds, seed=2)]
    assert len(first) >= 5

    abusive = {request.abusive for _, request, _ in first}
    if agent == "B4":
        assert abusive == {True, False}
    else:
        assert abusive == {agent in manifest.ABUSIVE_AGENTS}


@pytest.mark.parametrize("agent, path, statuses, share", [
    ("A1", "/login", {401}, 0.9),
    ("A2", "/", {404}, 1.0),
    ("A3", "/orders/", {403, 404}, 0.9),
    ("A4", "/products", {200, 404}, 1.0),
    ("B1", "/login", {401}, 1.0),
    ("B2", "/coupons/apply", {400}, 0.9),
    ("B3", "/orders/", {403, 404}, 0.9),
    ("N2", "/", {200}, 0.8),
    ("N4", "/products", {200}, 1.0),
    ("N6", "/", {200}, 1.0),
    ("N8", "/", {404}, 0.2),
])
def test_agent_does_what_its_name_says(agent, path, statuses, share):
    log = [entry for seed in range(3) for entry in play(agent, seed=seed, seconds=120)]
    matching = [1 for _, request, reply in log if request.target.startswith(path) and reply.status in statuses]
    assert len(matching) / len(log) >= share


def test_sequential_and_random_enumeration_differ():
    def share_of_small_steps(agent):
        orders = [int(r.target.split("/")[-1]) for _, r, _ in play(agent, seconds=600, api=False) if "/orders/" in r.target]
        return sum(1 for a, b in zip(orders, orders[1:]) if 0 < b - a <= 3) / (len(orders) - 1)

    assert share_of_small_steps("A3") > 0.95
    assert share_of_small_steps("B3") < 0.1


def test_attack_speed_stays_in_its_range():
    rates = [len(play("A3", seed=seed, seconds=600, api=False)) / 600 for seed in range(30)]
    assert BASE_RATE / 64 * 0.7 <= min(rates) < BASE_RATE / 8
    assert BASE_RATE < max(rates) <= BASE_RATE * 4 * 1.1


def test_patient_clients_wait_and_impatient_ones_do_not():
    def waits(agent, seed):
        log = play(agent, seed=seed, refuse_every=5, api=False)
        return [b[0] - a[0] for a, b in zip(log, log[1:]) if a[2].status == 429]

    assert min(waits("N6", 1)) >= 3
    assert max(waits("A5", 1)) < 1
    assert len({min(waits("A1", seed)) >= 3 for seed in range(12)}) == 2  # attackers do both


def test_manifest_is_repeatable_and_complete():
    episodes = build_manifest("train", 7)
    assert episodes == build_manifest("train", 7)
    assert episodes != build_manifest("train", 8)
    assert len({e.ip for e in episodes}) == len({e.seed for e in episodes}) == len(episodes) == 1200
    counts = collections.Counter(e.agent for e in episodes)
    assert counts == {**{n: 150 for n in manifest.KNOWN_LEGIT}, **{a: 60 for a in manifest.KNOWN_ABUSE}}


def test_splits_do_not_share_clients():
    ips = [e.ip for split in manifest.SPLITS for e in build_manifest(split, 1)]
    assert len(set(ips)) == len(ips)


def test_held_out_agents_stay_out():
    held_out = set(manifest.TEST_B_LEGIT + manifest.TEST_B_ABUSE)
    for split in manifest.SPLITS:
        agents = {e.agent for e in build_manifest(split, 1)}
        if split == "test_b":
            assert agents == held_out
        elif split != "closed_loop":
            assert not agents & held_out
    with pytest.raises(ValueError, match="B1"):
        manifest.check_isolation([Episode("e", "train", "B1", 1, "10.0.0.1", 60)])


def test_wordlists_do_not_overlap():
    train, validation, test = (set(wordlist(s)) for s in ("train", "validation", "test_a"))
    assert min(map(len, (train, validation, test))) > 50
    assert not train & validation and not train & test and not validation & test
