# RiskGate: failures and performance

31 December 2026, phase 6. Results: [`results/load/`](../../results/load), one file per machine. Measured before the
[repairs of 1 January](RESULTS.md#changes-since-the-measurements); not repeated since.

## In short

- **H3 is supported: the added latency is small.** At half of the maximum load, adaptive limiting with ML adds about
  0.02 ms to the median request and at most 1.4 ms to p99, compared with conventional limits. Allowed were 1 ms and 5 ms.
- **Compared with no gateway at all**, it adds 0.12 to 0.17 ms to the median and 1.3 to 1.8 ms to p99. At 70% load these
  are 0.43 to 0.47 ms and 2.3 to 2.8 ms.
- **The gateway keeps serving** in every failure on the roadmap's list.
- **These are numbers from shared machines**, on which the load generator also ran. They show what the gateway adds, not
  what it could reach on hardware of its own.

## Latency

How H3 would be judged was [published before the first run](EVALUATION_PLAN.md#additions-and-deviations).

| Adaptive (ML) minus conventional, at 50% load | Allowed | Machine 1 | Machine 2 | Machine 3 |
|---|---:|---:|---:|---:|
| Median (p50) | 1 ms | +0.01 ms | +0.02 ms | +0.02 ms |
| p99 | 5 ms | +0.86 ms | +1.39 ms | +0.95 ms |

### At 50% of the maximum load

| p50 / p95 / p99 in ms | Machine 1 | Machine 2 | Machine 3 |
|---|---:|---:|---:|
| No gateway | 0.08 / 0.22 / 0.60 | 0.12 / 0.24 / 0.63 | 0.12 / 0.24 / 0.52 |
| Gateway without limits | 0.10 / 0.19 / 0.60 | 0.17 / 0.24 / 0.62 | 0.16 / 0.22 / 0.47 |
| Conventional limits | 0.19 / 0.59 / 1.24 | 0.27 / 0.56 / 1.02 | 0.28 / 0.55 / 0.87 |
| Adaptive, rules | 0.20 / 1.08 / 2.38 | 0.29 / 1.11 / 2.43 | 0.29 / 0.96 / 1.88 |
| **Adaptive, ML (shipped)** | 0.20 / 0.99 / 2.11 | 0.29 / 1.09 / 2.40 | 0.29 / 0.95 / 1.82 |

### At 70% of the maximum load

| p50 / p95 / p99 in ms | Machine 1 | Machine 2 | Machine 3 |
|---|---:|---:|---:|
| No gateway | 0.09 / 0.30 / 0.82 | 0.10 / 0.31 / 0.71 | 0.09 / 0.28 / 0.55 |
| Gateway without limits | 0.11 / 0.28 / 0.69 | 0.18 / 0.40 / 0.99 | 0.17 / 0.35 / 0.80 |
| Conventional limits | 0.25 / 1.16 / 2.20 | 0.37 / 1.12 / 1.84 | 0.38 / 0.98 / 1.52 |
| Adaptive, rules | 0.48 / 2.07 / 3.22 | 0.57 / 2.28 / 3.58 | 0.53 / 1.83 / 2.84 |
| **Adaptive, ML (shipped)** | 0.56 / 2.40 / 3.62 | 0.54 / 2.09 / 3.31 | 0.52 / 1.83 / 2.85 |

Medians of three 30-second runs, as seen by the client. All 90 runs answered every one of their 31 million requests.

- **Most of the median cost is the Redis call** for conventional limits. Reading the tier happens in the same call and
  adds almost nothing.
- **In relative terms the slowest requests suffer clearly:** p99 roughly doubles with the risk service running (+0.9 to
  +1.4 ms at 50% load). It is not in the request path, so the likely reason is that it competes for the same 4
  processors. Rules and ML cost about the same.
- **At 70% load the median rises too,** by 0.14 to 0.31 ms; on machine 1 it more than doubles, from 0.25 to 0.56 ms. The
  margin shrinks as the machine fills up.

### Maximum

| | Machine 1 | Machine 2 | Machine 3 |
|---|---:|---:|---:|
| Highest rate with conventional limits | 24,000/s | 16,000/s | 18,000/s |
| Processor | EPYC 9V45 96-Core | EPYC 9V74 80-Core | EPYC 9V74 80-Core |

This is what the whole machine could do, shared by the load generator, gateway, Redis and API. Beyond it, the generator's 48
connections were all busy and it could not send faster. It is a reference point for the 50% and 70%, not the gateway's
limit. Never compare it with the in-memory limiter benchmarks of this repository.

## Background processing

| | Three machines |
|---|---|
| Events lost during all load runs | 0 |
| Largest lag of the risk service | 8 ms, at up to 16,800 events per second |
| Scoring all clients once (every 2 s): 100 clients | 0.7 to 0.9 ms |
| … 1,000 clients | 4.8 to 7.0 ms |
| … 10,000 clients | 67.1 to 85.0 ms |
| Adding events to the windows, without Redis and parsing | 175,000 to 266,000 per second |

## Setup

| | |
|---|---|
| Machines | Three **shared** GitHub-hosted standard runners: 4 virtual CPUs, 16 GB, Ubuntu 24.04. Clock checks passed before and after |
| Load | vegeta 12.13.0, constant rate, 48 connections, GET requests from 1,000 client addresses |
| Gateway | Release build, 64 threads. Redis 7 on the same machine |
| API | Minimal C++ server with a 100-byte answer (`benchmarks/loadTestUpstream.cpp`) |

**Waiting time is understated.** When all 48 connections are busy, the generator sends later than planned and does not
count the delay. The slowest requests were therefore somewhat slower than shown, most of all at 70% load. H3 has a wide
margin, so its answer is unlikely to change.

**Not covered:** the base limit was raised so that every request was admitted, and the risk service only observed. Large
bodies, slow APIs, networks between the parts, runs longer than 30 seconds and several gateways were not measured.

## Failures

`tests_py/integration/test_failures.py` runs the gateway with a legitimate client that sends two requests per second
throughout; the risk service is a real process too. It must always be answered, within a second.

| Failure | What happens |
|---|---|
| Risk service stops | The attacker's tier expires; conventional limits remain |
| Risk service restarts | It reads the recorded events again and restricts the attacker again |
| No usable model | It reports 503 and sets no tiers; conventional limits remain |
| Risk service falls behind (process frozen) | Tiers expire, no event is lost; it catches up and restricts the attacker again |
| Event queue full | Events are dropped and counted; every request is served |
| Redis refuses connections, or hangs | The gateway limits from memory and returns to Redis by itself. Tiers do not apply meanwhile |
| API stops | Clients get 502, limits still apply, and it recovers by itself |

Tiers expire after 2 s in these tests instead of 60 s. That the normal 60 s are set is checked in `test_service.py`.
Redis failures are simulated by a relay in front of it.

`test_hostile_clients.py` attacks the gateway itself: slow requests, too many connections from one address, an API that
never finishes its answer, second requests hidden in a first one, and forged addresses.

## Reproducing

On GitHub, start the workflow *Load test*. Locally, with nothing else running:

```bash
scripts/setup.sh && scripts/dev_up.sh
python3 scripts/check_clock.py
.venv/bin/python -m riskgate.evaluation.load_test --out .scratch/load/local.json     # 20 minutes; --quick takes one
.venv/bin/pytest tests_py/integration/test_failures.py
```
