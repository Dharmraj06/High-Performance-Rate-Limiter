# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

The repository is a C++23 rate limiter that is being extended into **RiskGate**: behaviour-based API abuse detection with adaptive rate limiting. Section 1 holds the owner's standing safety rules. They override convenience, speed and any older plan that conflicts with them.

---

## 1. Safety rules (mandatory)

Sessions may run with permission prompts bypassed. That is not permission to take risks: the checks below apply even when no dialog appears. If an operation could cause irreversible damage, affect data outside the project, incur costs or break a rule here, **do not run it**. Find a safe alternative or document the blocker.

### 1.1 Redis: port 6379 is off-limits

| Port | Owner | Rule |
|---|---|---|
| **6379** | Another project, holds live data | **Never** connect, read, write, inspect keys, flush, stop, restart or reconfigure |
| **6390** | RiskGate | The only port for development, tests and benchmarks |

- Verify the target port explicitly before any Redis command. If it cannot be verified, do not run the command. Always pass `-p 6390`: a bare `redis-cli` goes to 6379.
- Never run `FLUSHALL` or `FLUSHDB`, even on 6390. Use project-specific keys and delete them individually.

- `rate_limiter`, `redis_token_bucket_test` and `final_benchmark` read `REDIS_PORT` and default to 6390 (`include/redisPort.h`). Never set it to 6379.
- **The library default is still 6379:** `redisTokenBucketLimiter(..., port = 6379)`, repeated in `HttpServer`. Always pass the port explicitly in new code. The original Redis image also listens on 6379 inside its container, so start it with `--port 6390` in Compose and do not publish it.

### 1.2 Project boundary

- `/home/dharmraj/projects/rate-limiter` is the absolute boundary. Do not navigate to, inspect, create, modify or delete anything outside it: no other projects, personal directories, system configuration or unrelated repositories.
- No parent-directory operations, and no global system configuration changes.
- Datasets, models, logs, build output, downloaded tools and temporary files all stay inside the project. Use a git-ignored directory such as `.scratch/` instead of `/tmp`.
- Docker is shared with other projects. Touch only RiskGate's own containers, images and volumes, and never run a `prune` command.

### 1.3 Destructive operations

Before anything destructive or irreversible (deleting, overwriting source, removing dependencies or configuration, changing Git history, cleanup scripts, Redis operations, replacing implementations, changing build or deployment configuration):

1. Identify exactly which files, services or resources are affected.
2. Inspect their contents and dependencies.
3. Verify the operation is necessary.
4. Check for damage to working functionality or unrelated data.
5. Prefer a reversible alternative.
6. Stop if the scope or consequences are uncertain.

Before deleting or substantially rewriting a file, confirm its contents are obsolete or preserved elsewhere. Do not use broad commands such as unrestricted `rm -rf`, `git clean -fd` or `git reset --hard` without first establishing exact scope and necessity. Prefer targeted operations.

### 1.4 No costs

- Nothing that can cost money or consume paid credits: cloud resources, paid APIs or AI model APIs, paid datasets, hosted services, paid deployment, domains, trials, subscriptions or upgrades. Do not use Claude or other AI credits unnecessarily.
- A free tier is not proof that something is free. Verify that it cannot generate charges first.
- If a component needs something paid, stop that component and document the limitation. Never substitute a paid service silently.

### 1.5 Git

- Work on `main`. No pull requests and no unnecessary branches unless the owner says otherwise.
- Commit at logical milestones, after inspecting `git status` and running the relevant tests.
- Never force-push, rewrite shared history, overwrite uncommitted user changes, or discard changes just to get a clean tree.
- Never commit secrets, private data or generated clutter.
- Do not push if authentication, remote state or conflicts are uncertain. Stop and report.

---

## 2. Working agreement

- **Work autonomously.** Make ordinary engineering decisions, implement, test, debug and document without asking for approval of each step.
- **Preserve what works.** RiskGate extends the existing limiter. Before changing a component, understand its role, inspect its callers, identify regressions, keep compatibility where practical, and run regression tests afterwards. Do not rewrite code just to make it cleaner.
- **No false claims.** A feature is done when its behaviour has been verified, not when its files exist. No placeholder logic, mocked integration presented as real, silently skipped tests, swallowed errors, misleading benchmarks or unsupported ML claims. Document limitations.
- **Correctness over estimates.** Correctness, completeness and reproducibility outrank time estimates.
- **The behaviour that must be proven end to end:** abusive traffic is detected, risk is evaluated, the tier reaches the C++ gateway, the gateway enforces it, and legitimate traffic keeps working.

---

## 3. Commands

```bash
scripts/setup.sh            # .venv from requirements.lock, vegeta in .tools/; no sudo, caches stay in .scratch/
scripts/dev_up.sh           # RiskGate's Redis on 6390, no persistence; dev_down.sh stops only that one

# Build. The first configure downloads hiredis and Google Benchmark from GitHub.
cmake -S . -B build-release -DCMAKE_BUILD_TYPE=Release      # -DRL_BUILD_BENCHMARKS=OFF skips the benchmarks
cmake --build build-release -j8

# Tests. redis_token_bucket_test fails (it does not skip) when Redis is not running.
ctest --test-dir build-release -j8 --output-on-failure
ctest --test-dir build-release -R token_bucket_test --output-on-failure     # by name pattern

make demo                           # the whole system, ~3 min; ARGS=--quick for ~1 min
docker compose up --build --wait    # the same system in containers; then: docker compose run --rm traffic
scripts/compose_smoke.sh            # checks it from outside, ~2 min; needs ports 8088 and 9100 free
scripts/fetch_data.sh               # recordings from the GitHub release into data/raw, only if it is missing
make train                          # tune and train models/ from the recordings in data/raw (data/README.md), ~2 min

# Python tests, ~1.5 min. They need Redis on 6390 and build-release/riskgate_gateway (or RISKGATE_BUILD_DIR).
.venv/bin/pytest -n 6 --dist loadfile
.venv/bin/pytest tests_py/integration/test_proxy.py -k head

# Gateway with demo shop and simulated clients, each in its own terminal
.venv/bin/python -m uvicorn riskgate.demo_api.app:app --port 9000 --no-access-log --timeout-keep-alive 75
TRUSTED_PROXIES=127.0.0.1 ./build-release/riskgate_gateway      # settings: gateway/src/config.cpp
SCORER=ml .venv/bin/python -m riskgate.service                  # or rules; settings: riskgate/service/app.py
.venv/bin/python -m riskgate.training.record --out .scratch/run/events.jsonl.gz     # Ctrl+C to finish
.venv/bin/python -m riskgate.traffic.runner --split bootstrap --seed 1 --seconds 45 --out .scratch/run

python3 scripts/check_clock.py      # ~1 min; must pass before any timed experiment (section 5)

# Benchmarks. final_benchmark writes final.json to the current directory.
./build-release/rate_limiter_benchmark
(cd .scratch && ../build-release/final_benchmark)

# HTTP load test, 20 min (--quick: 1 min). Real measurements: workflow load-test.yml on GitHub
.venv/bin/python -m riskgate.evaluation.load_test --quick --out .scratch/load/local.json

# Website, each in its own terminal
(cd website/frontend && npm run dev)        # also: npm run build, npm run lint (oxlint)
(cd website/backend && ./venv/bin/uvicorn main:app --reload --port 8000)
```

- Register new C++ tests with `rl_add_test` in `CMakeLists.txt`. It re-enables `assert`, which Release builds otherwise remove.
- `build/` is an older Debug build. Use `build-release/`.
- When adding Python packages, set `PIP_CACHE_DIR` and `TMPDIR` as `setup.sh` does, then update `requirements.lock`.
- **Every push to `main` creates a Vercel production deployment of the website**, even when `website/` is unchanged.

---

## 4. Architecture

### Existing code

- **Four in-memory limiters** (`fixedWindow`, `slidingWindow`, `slidingWindowCounter`, `tokenBucket`) share one design: 64 shards, each with a mutex and a client map, selected by `hash(clientId) % 64`. There is no cleanup thread; expired clients are removed inside `allow()` while the shard is locked.
- **Time is injected:** `allow(clientId, currTime)` takes the time as an argument, so tests simulate time without sleeping. Keep this property.
- **`redisTokenBucketLimiter` is different:** `allow(clientId)` takes no time, because an atomic Lua script reads the Redis clock. Keys are `ratelimit:tb:<client>`.
- All limiters return `RateLimitResult {allowed, remaining, retryAfter}`.
- **`HttpServer` uses only the Redis limiter.** The in-memory limiters are reached only from tests and benchmarks. It serves three demo routes on 8080 and is not a proxy.
- **`website/` is separate.** It shows recorded benchmark JSON and never calls the C++ code. `website/backend/data/*.json` are copies of `benchmark_results/*.json`, so update both together (`final_benchmark` does neither). The deployment guide in `website/README.md` uses Vercel and Render.

Limits of `redisTokenBucketLimiter` that rule it out for the RiskGate request path: one connection behind one mutex, the full script sent with `EVAL` on every call, no command timeout, and every request rejected when Redis is down.

### RiskGate

**Implemented:** everything in the diagram below, plus traffic agents, recorder, simulator, training, demo and the evaluation (phase 5). Results: `docs/riskgate/RESULTS.md`. Neither H1 nor H2 was supported; do not present them more favourably. Failure tests and load tests: `docs/riskgate/PERFORMANCE.md` (H3 supported, on shared GitHub runners; say so with every number). All planned phases are done; what was checked for the release is in `ROADMAP.md`. Optional and not started: E7, X1.

- **Frozen:** the files listed in `riskgate/evaluation/experiment.py` must equal the tags `agents-frozen-v1` and `model-frozen-v1`, or no evaluation data can be recorded. Never move these tags. Since 1 January 2027 the gateway and the risk service differ from `model-frozen-v1` (audit repairs, approved by the owner), so the published results describe the tag, not the current code. Say so when quoting them.
- **Rules against ML:** with a `client_error` condition, rules catch 95% of unseen abuse, ML 57.5% (`results/rules_check.json`, found after the tests). The documents recommend rules for unknown abuse; ML stays the default because it is what was measured live. Tests A and B have been opened, so an improved model needs new held-out behaviours, not these.
- Timed recordings run on GitHub with `.github/workflows/record.yml`, standard runners only. `ci.yml` runs all tests and
  the Compose check on every push.
- `compose.yaml` gives Redis and the shop fixed addresses, because the gateway's timeouts do not cover name lookups.

- `gatewayServer.cpp` is the request path: `beforeRouting` identifies and limits, `forward` proxies, `afterResponse` queues the event. httplib runs these on one thread, which is why a `thread_local` context links them.
- `boundedServer.cpp` subclasses httplib's server and copies its connection loop: total time per request, connections per address, all `X-Forwarded-For` lines, and closing after requests whose end is uncertain. Compare it with `process_and_close_socket()` after updating `external/httplib.h`.
- An unexpected error in the risk loop ends the process on purpose (`_exit` in `service/app.py`), so that it is restarted. An error in one client's features only discards that client's window.
- `riskLimiter.cpp` borrows a Redis connection per call. `gateway/lua/risk_token_bucket.lua` is compiled into the binary, so rebuild after editing it.
- The event fields are defined twice and must match: `eventPublisher.cpp` and `riskgate/events.py`.
- `features.py` is the only feature code. After changing a definition, increase `FEATURE_VERSION` and run `make train`; models trained with other definitions are refused.
- `service/engine.py` holds all state and is free of Redis, threads and clocks. `service/consumer.py` is the single thread that feeds it, ticks and writes tiers; the HTTP endpoints only read its last result.
- `training/simulate.py` contains Python copies of the token bucket and of `describePath()`. Change them together with the C++ and Lua code.
- Everything that runs a risk service in a test needs its own `REDIS_PREFIX` (fixture `prefix`), or it tightens the clients of other tests.
- An agent (`riskgate/traffic/agents_*.py`) acts only through its `Session`. Using the clock or global `random` directly would break repeatability.
- Outage tests use `RedisRelay` in `tests_py/integration/support.py`. Never stop Redis for a test.
- Requests that httplib itself rejects (malformed, or a URI over 8 KB) get no event and no limit; they never reach the upstream.
- A POST is never sent twice, so it gets a 502 if the upstream closes an idle connection at that moment. Keep the upstream's keep-alive timeout long.

```
client -> C++ gateway :8088 -> demo API :9000
             |  one EVALSHA: read tier, refill, take token
             v
           Redis :6390   rg:tb:{ip}  rg:tb:login:{ip}  rg:risk:{ip}  rg:events (stream)
             ^  XREAD events, SETEX tiers
             |
           Python risk service :9100   windows -> features -> scorer -> tier policy
```

Design decisions that must hold:

- **The request path never waits for Python.** Events go through a bounded queue that drops and counts when full.
- **Clients are scored, not requests.** Every 2 s, over 60 s and 600 s windows, and only with at least 20 requests.
- **Tiers:** NORMAL; THROTTLE (capacity 5, 0.25 × base rate); RESTRICT (capacity 2, 0.1/s). No permanent bans.
- **Tightening:** the score must be over the threshold on two ticks **with at least 5 new requests between them**, because neighbouring windows are nearly identical. One tier at a time.
- **Release:** one tier down after the score stays below 0.8 × the throttle threshold for 30 s. A client with fewer than 20 requests in the window is not renewed, so its tier expires.
- **Fail back to conventional limiting.** Tiers expire after 60 s. If Redis fails or exceeds 50 ms, the gateway uses the in-memory `tokenBucketLimiter`.
- **Bucket expiry must come from the active tier's capacity and rate.** Otherwise a throttled client can pause and get a full bucket back.
- **One feature module** for training and live inference. IP, User-Agent, raw path, time of day and current tier are never model inputs.
- **Refused requests (429):** volume features count every attempt, including refused ones. Outcome features (401, 404 and other error ratios) use admitted requests only, and the 429 status itself is never a feature. Do not drop refused events, or a throttled attacker would appear to slow down and be released.
- **Split data by complete episode.** Test sets are opened once, after the model is frozen. Behaviours marked "test B only" must never appear in training, validation or threshold tuning:

  | | Train, validation, test A | Test B only |
  |---|---|---|
  | Legitimate | N1 shopper, N2 app polling, N3 forgotten password, N4 partner product sync, N5 power user, N6 uptime monitor | N7 office with many users behind one IP, N8 outdated app with dead links, N9 phone on a bad network |
  | Abusive | A1 credential stuffing, A2 path scan, A3 sequential ID enumeration, A4 catalogue scraping, A5 flood | B1 slow password spraying, B2 coupon guessing, B3 random-order enumeration, B4 any attack mixed with normal browsing |

- **`XREAD` without a consumer group:** window state is in memory, so a restart must re-read old events.
- **Compare against tuned rules, not only against no detection.** "Rules were enough" is an acceptable result.
- Stack: scikit-learn, XGBoost, FastAPI, pytest, Docker Compose. No Kafka, Kubernetes, TensorFlow or PyTorch.

Task list, acceptance criteria and order of work: `docs/riskgate/ROADMAP.md`. Planned locations: `gateway/` (C++), `riskgate/` (one Python package), `tests_py/`, `models/`, `data/`, `results/`, `docs/riskgate/`, `docker/`, `scripts/`.

### Conventions

- Existing C++ uses camelCase types and files, and puts `using namespace std` in headers. Match it when editing those files, but keep `using namespace` out of new headers.
- Tests are plain executables with `main()`, not GoogleTest. They must return non-zero on failure.
- Never compare in-memory limiter throughput (tens of millions of ops/s) with HTTP throughput. State hardware, thread and connection counts with every benchmark.

---

## 5. Known problems

| Problem | Consequence |
|---|---|
| **The clocks of the WSL2 machine are unreliable** (measured 30 Dec 2026): the wall clock jumped back about 2.5 s every ~27 s, and the steady clock ran about 9.4% fast | Redis `TIME`, event timestamps, latency and throughput are all affected. Run `scripts/check_clock.py` first, and record no dataset, benchmark or evaluation while it fails. Tests that depend on the wall clock must detect a step and repeat, never skip |
| `slidingWindowCounterLimiter`: after a long idle period `winStart` advances only one window, and `retryAfter` divides by zero when `prevCount` is 0. Both reproduced in the audit, not fixed | Extra requests can pass; RiskGate does not use this class |
| Benchmark numbers in `benchmark_results/` were recorded before the clock problem was found; whether they are affected is unknown. `avg_latency_ns` of multi-threaded cases is total time divided by all operations, not a latency; baseline and final come from different programs | Do not extend or compare them without a re-run, and claim no speedup |
| Findings of `docs/riskgate/FINAL_AUDIT_REPORT.md` that are still open (section J) | Most are described in `LIMITATIONS.md` |
