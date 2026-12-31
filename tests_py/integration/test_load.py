import pytest

from riskgate.evaluation import load_test
from riskgate.evaluation.load_test import SYSTEMS, find_maximum, h3, measure, summarise, sustained


def test_every_request_is_measured_and_recorded(redis, tmp_path):
    result = measure("ml", 300, 1, tmp_path)
    assert result["requests"] == 300 and result["statuses"] == {"200": 300}
    assert result["gateway_events_published_total"] == 300
    assert result["gateway_events_dropped_total"] == result["gateway_limiter_fallback_total"] == 0
    assert 0 < result["latency_ms"]["p50"] <= result["latency_ms"]["p99"] <= result["latency_ms"]["max"]
    assert not list(redis.scan_iter("rg:load-*"))


def run(rate=1000, sent=1000, success=1, p99=2.0, **more):
    return {"rate": rate, "rate_sent": sent, "success": success, "latency_ms": {"p50": 1.0, "p95": 1.5, "p99": p99}, **more}


@pytest.mark.parametrize("changes, expected", [({}, True), ({"sent": 970}, False), ({"success": 0.999}, False),
                                               ({"p99": 51}, False)])
def test_what_counts_as_sustained(changes, expected):
    assert sustained(run(**changes)) is expected


@pytest.mark.parametrize("limit", [700, 5300, 40_000])
def test_search_finds_the_maximum(monkeypatch, limit):
    monkeypatch.setattr(load_test, "attack", lambda _, rate, __: run(rate, min(rate, limit)))
    maximum, runs = find_maximum(0, 1)
    assert 0.9 * limit <= maximum <= limit / 0.98 and len(runs) < 15


@pytest.mark.parametrize("p50, p99, stable, supported", [(1.9, 6.9, True, True), (2.1, 3.0, True, False),
                                                         (1.1, 7.1, True, False), (1.1, 3.0, False, False)])
def test_h3_uses_medians_at_half_load(p50, p99, stable, supported):
    runs = []
    for share in (0.5, 0.7):
        for name in SYSTEMS:
            for repeat in range(3):
                latency = {"p50": 1.0, "p95": 1.5, "p99": 2.0}
                if name == "ml":
                    # One bad repeat does not matter, and neither does the higher load.
                    latency = {"p50": p50, "p95": 5, "p99": p99} if share == 0.5 and repeat else {
                        "p50": 99, "p95": 99, "p99": 99}
                runs.append({"share": share, "system": name, "latency_ms": latency,
                             "sustained": stable or name != "ml" or repeat > 0})
    summary = summarise(runs)
    assert summary["0.5"]["ml"]["p50"]["range"] == [p50, 99]
    result = h3(summary)
    assert result["added_ms"]["p50"] == pytest.approx(p50 - 1) and result["supported"] is supported
