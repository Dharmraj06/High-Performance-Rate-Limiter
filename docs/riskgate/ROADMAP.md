# RiskGate roadmap

Condensed from the roadmap approved on 30 December 2026. Deadline: **3 January 2027**.
The safety rules and the design decisions that must hold are in [CLAUDE.md](../../CLAUDE.md).

**Levels:** L1 must work, L2 should work, L3 optional. L3 never delays L1.

## Status

| Phase | State |
|---|---|
| 0. Repository preparation | Done |
| 1. C++ gateway (G1 to G4) | Done |
| 2. Demo API and traffic (D1 to D3) | Done |
| 3. Features, policy, scorers (F1 to F4) | Done |
| 4. Live loop and demo (R1, R2) | Done |
| 5. Dataset and evaluation (E1 to E6) | Done, see [RESULTS.md](RESULTS.md). E7 (optional) not started |
| 6. Robustness and performance (Q1, Q2) | Done, see [PERFORMANCE.md](PERFORMANCE.md) |
| 7. Delivery (C1 to C4) | Done, see [below](#release-check). X1 (optional) not started |

## Tasks

### Phase 1: C++ gateway (`gateway/`)
| ID | Level | Task | Accepted when |
|---|---|---|---|
| G1 | L1 | Configuration, route template, client key | Invalid configuration or a tier that is not stricter stops startup; `/orders/1042` becomes `/orders/{id}`; IPv6 grouped by `/64` |
| G2 | L1 | Risk-aware token bucket: Lua script, one connection per concurrent call, `EVALSHA`, 50 ms timeouts, breaker, local fallback | 8 threads never exceed one bucket; pausing does not reset a restricted client; a stalled Redis falls back within about 50 ms |
| G3 | L1 | Reverse proxy, `X-Request-Id`, health and metrics | Responses match a direct upstream call; 429 has `Retry-After`; 502 or 504 when the upstream fails; a forged `X-Forwarded-For` is ignored |
| G4 | L1 | Event publisher: bounded queue, batched `XADD` | 1,000 requests give 1,000 events; an outage drops and counts events without affecting requests |

Event fields: `rid ts ip method tpl path_h obj_id status decision tier lat_us`. Never bodies, tokens, query values or labels.

### Phase 2: Demo API and traffic (`riskgate/demo_api`, `riskgate/traffic`)
| ID | Level | Task | Accepted when |
|---|---|---|---|
| D1 | L1 | Demo shop: login, products, search, orders, cart, coupons, status | Every documented error status is reachable |
| D2 | L1 | Agents N1 to N9, A1 to A5, B1 to B4, with a separate ground-truth file | Same seed gives the same plan; every request has one label; test-B agents cannot enter other splits |
| D3 | L1 | Event recorder | Recorded count equals published count |

### Phase 3: Features, policy, scorers (`riskgate/`)
| ID | Level | Task | Accepted when |
|---|---|---|---|
| F1 | L1 | One module for the 15 features | Matches hand-calculated values; truncating the log at a tick changes nothing at that tick; 1,000 clients in under 300 ms |
| F2 | L1 | Tier policy with injected time | One high score never changes a tier |
| F3 | L1 | Rules, Logistic Regression (JSON), XGBoost (native JSON, L2) | JSON scores equal scikit-learn within 1e-9; incompatible models are refused |
| F4 | L1 | Bootstrap dataset and first model | One command from events to `models/current/`; replaced in E4 |

Features: `rate_60`, `rate_600`, `burst_ratio`, `active_fraction_600`, `iat_cv_600`, `template_diversity_600`,
`path_diversity_600`, `template_entropy_600`, `top_template_share_600`, `sequential_id_ratio_600`,
`auth_fail_ratio_600`, `not_found_ratio_600`, `client_error_ratio_600`, `login_share_600`, `write_share_600`.

### Phase 4: Live loop (`riskgate/service`)
| ID | Level | Task | Accepted when |
|---|---|---|---|
| R1 | L1 | Risk service: consumer, 2 s tick, tier writes, lag guard, health, metrics | Live features equal offline features on the same log; missing model gives 503 and writes no tiers |
| R2 | L1 | End-to-end demo and test | Attacker reaches THROTTLE then RESTRICT, shopper is unaffected, both fallbacks work |

**Milestone: Level 1.** Tag `riskgate-l1`.

### Phase 5: Dataset and evaluation
| ID | Level | Task | Accepted when |
|---|---|---|---|
| E1 | L2 | `EVALUATION_PLAN.md` with hypotheses, budgets and metrics; tag `agents-frozen-v1` | Pushed before any test data exists |
| E2 | L2 | Pilot (200 episodes); tune base and login limits | Strictest setting with at most 0.5% legitimate rejections; 400 parallel clients shown to be safe, otherwise 200 |
| E3 | L2 | Dataset: train 900+300, validation 600+200, test A 600+200, test B 400+200 (legitimate + abusive) | Counts match, no dropped events, checksums committed, tests unopened |
| E4 | L2 | Train and tune; choose thresholds; tag `model-frozen-v1` | Reproducible with one command. Logistic Regression ships unless XGBoost gains at least 5 recall points at the same budget and the 95% interval excludes zero |
| E5 | L2 | Open tests A and B once | Written answer: does ML detect unseen abuse better than rules? |
| E6 | L2 | Closed loop: conventional, rules, ML; 3 seeds; 200+100 clients | Written answer: does better detection reduce abusive requests admitted? |
| E7 | L3 | Isolation Forest, ablations, slowdown sweep | |

Threshold budget: at most 1% of legitimate validation episodes ever leave NORMAL.

### Phase 6: Robustness and performance
| ID | Level | Task | Accepted when |
|---|---|---|---|
| Q1 | L2 | One test per failure below | The gateway serves throughout |
| Q2 | L2 | Load tests with vegeta | p50, p95 and p99 at 50% and 70% of maximum, with hardware, threads and connections stated |

Failures to cover: risk service stopped, restarted or without a model; consumer lagging; event queue full; Redis stopped or stalled; demo API stopped.

### Phase 7: Delivery
| ID | Level | Task | Accepted when |
|---|---|---|---|
| C1 | L2 | Docker Compose | One command starts a healthy system; only the traffic container may set the client IP |
| C2 | L2 | GitHub Actions, if verified as free of charges | Green on `main` |
| C3 | L2 | README, results, model card, limitations, demo guide | A reader can go from clone to demo |
| C4 | L1 | Release check from a fresh clone | Every deliverable checked against evidence |
| X1 | L3 | `slidingWindowCounterLimiter` fix, third-party attack tool, override endpoint | |

## Critical path

`G1 → G2 → G3 → G4 → D3 → F4 → R1 → R2 → E1 → E2 → E3 → E4 → E5 → E6 → C3 → C4`

Do not run load tests in parallel with anything, or heavy builds during E3 and E6.

## If time runs short, cut in this order

1. Level 3. 2. Quick load tests only. 3. One closed-loop seed. 4. Half the dataset. 5. XGBoost. 6. CI Compose job.

**Never cut:** the rules baseline, test B, the failure fallback, the limitations page, the Level 1 demo.

## Changes since approval

- **Redis:** nothing uses port 6379. Existing programs default to 6390.
- **Temporary work**, including the fresh-clone check, stays inside the project.
- **Clock gate (new):** `scripts/check_clock.py` must pass before E2, E3, E6 and Q2. On 30 December it failed on the
  development machine: the wall clock jumped back about 2.5 s every 27 s and the steady clock ran about 9.4% fast.
- **Outage tests** stall a relay in front of Redis on 6390 instead of stopping or duplicating Redis.
- **Bootstrap data is simulated** (`riskgate/training/simulate.py`), because the clock check fails: the same agents
  and demo API on a virtual clock. In one comparison of 160 clients it led to the same number of throttled clients per
  behaviour as recorded traffic. It is not a substitute for the recorded dataset of E3.
- **For E4:** clients are hardest to judge in their first minute, above all the partner sync (N4). Training must
  include early windows, and thresholds need many validation clients. With 36 of them, 7 of 20 partner clients were
  wrongly throttled in a live run.
- **`REDIS_PREFIX`** (default `rg:`) separates the keys of tests and demos from a running system.
- **Timed work runs on GitHub runners:** the clock check still fails here after a WSL update, so E2, E3 and E6 run on
  standard GitHub-hosted runners, which are free for public repositories (`.github/workflows/record.yml`). A pilot on
  three of them (31 December) passed every check: clock error below 0.05%, no steps, and at 400 parallel clients
  latency p99 1.4 ms and generator lag p99 1.1 ms. Never use larger runners; those are charged. Load tests on a shared
  runner must be labelled as such.
- **Test sets are recorded only after the model is frozen**, not merely left unopened. The recorder enforces it.
- **Pushes:** each push to `main` deploys the website on Vercel, so commits are pushed in batches.

## Release check

31 December 2026, in a fresh clone from GitHub, following the README. Tag `riskgate-v1.0`.

| # | Deliverable | Checked by |
|---|---|---|
| 1 | Working RiskGate | `make demo`: all six steps, in the clone |
| 2 | C++ gateway and Python service together | The same, and `scripts/compose_smoke.sh` |
| 3 | Events through Redis | 1,000 requests give 1,000 events (`test_limits_and_events.py`); none lost in the load test |
| 4 | Model and repeatable training | `make train` in the clone gave identical `model.json` files, all four |
| 5 | Traffic generator | Same seed, same plan (`test_traffic.py`) |
| 6 | Evaluation with honest limits | [RESULTS.md](RESULTS.md), [LIMITATIONS.md](LIMITATIONS.md). H1 and H2 not supported |
| 7 | Automated tests | 210 Python and 10 C++ tests, in the clone and in CI |
| 8 | Docker Compose | `scripts/compose_smoke.sh`, here and in CI |
| 9 | README | Its commands were run in the clone, except the benchmarks |
| 10 | Architecture diagram | [ARCHITECTURE.md](ARCHITECTURE.md) |
| 11 | Performance and evaluation report | [PERFORMANCE.md](PERFORMANCE.md), [RESULTS.md](RESULTS.md) |
| 12 | Demo instructions | [DEMO.md](DEMO.md), both variants |

**Not perfect:**

- `make train` needs the recordings, which are not in Git but attached to the release: `scripts/fetch_data.sh` (121 MB).
- `test_load.py` failed once in the clone while a training started at the same time. It passed in all 16 repetitions, 13 of
  them under load. The cause was not found; a server that needed over 20 s to start is likely.

### Repeated after the audit repairs

1 January 2027, in a fresh clone of commit `d19b142`, before it was pushed. What was repaired:
[FINAL_AUDIT_REPORT.md](FINAL_AUDIT_REPORT.md#j-after-the-audit).

| Checked | Result |
|---|---|
| `scripts/setup.sh`, build without warnings from RiskGate's code | Yes |
| All tests | 261 Python and 10 C++ tests passed, none skipped |
| `make demo` | All steps worked |
| `scripts/fetch_data.sh`, then `make train` | All four `model.json` files identical, so the repairs did not change the features of the recordings |
| Website: `npm ci`, lint, build | Worked, one lint warning in `Benchmarks.jsx` that existed before |
| `scripts/compose_smoke.sh` | All checks passed, in the working copy with the same code |
