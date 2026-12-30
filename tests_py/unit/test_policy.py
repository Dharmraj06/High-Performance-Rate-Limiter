import pytest

from riskgate.policy import ClientState, Policy, Tier

POLICY = Policy(throttle_at=0.5, restrict_at=0.9)
N, T, R = Tier


def run(scores, *, requests_per_tick=10, state=None, start=0, step=2):
    state = state or ClientState()
    return [state.update(POLICY, score, (start // step + i + 1) * requests_per_tick, start + i * step)
            for i, score in enumerate(scores)]


def test_one_high_score_changes_nothing():
    assert run([0.1, 1.0, 0.1, 1.0, 0.1, 1.0]) == [N] * 6


def test_tightens_one_tier_at_a_time_and_confirms_each():
    assert run([1.0] * 6) == [N, T, T, R, R, R]
    assert run([0.7] * 6) == [N, T, T, T, T, T]  # not enough for RESTRICT


def test_confirmation_needs_new_requests():
    assert run([1.0] * 6, requests_per_tick=0) == [N] * 6
    assert run([1.0] * 7, requests_per_tick=2) == [N, N, N, T, T, T, T]  # 6 new requests by the fourth tick


def test_release_is_slow_and_stepwise():
    state = ClientState()
    run([1.0] * 4, state=state)
    tiers = run([0.1] * 40, state=state, start=8)
    assert tiers == [R] * 15 + [T] * 15 + [N] * 10  # 30 s each


def test_scores_between_the_thresholds_keep_the_tier():
    state = ClientState()
    run([1.0] * 2, state=state)
    assert run([0.45] * 60, state=state, start=4) == [T] * 60  # below 0.5, but not below 0.4
    assert run(([0.1] * 10 + [0.45]) * 5, state=state, start=124) == [T] * 55  # calm is interrupted


def test_quiet_client_expires_with_its_redis_key():
    state = ClientState()
    run([1.0] * 4, state=state)  # last renewed at 6 s
    state.expire(POLICY, 65.9)
    assert state.tier == R
    state.expire(POLICY, 66)
    assert state.tier == N
    assert run([1.0] * 2, state=state, start=100) == [N, T]


def test_thresholds_are_checked():
    for wrong in ((0.9, 0.5), (0, 1), (float("nan"), 1)):
        with pytest.raises(ValueError):
            Policy(*wrong)
