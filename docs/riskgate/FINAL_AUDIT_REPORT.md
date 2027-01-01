# RiskGate: final audit report

31 December 2026, commit `0a8b87f`. The audit was read-only: apart from this report, no project file was changed. It
describes the state **before any fix**. What was found and repaired afterwards is in [section J](#j-after-the-audit).

**How it was done.** Five independent reviewers (gateway, machine learning, Redis, tests and performance, security and
documentation) each examined one area. The main reviewer read the critical path, repeated the important findings and removed
duplicates. No Redis was started and port 6379 was never contacted. Integration evidence comes from the CI run of exactly
this commit ([run 53014871152](https://github.com/Dharmraj06/RiskGate/actions/runs/53014871152)), which uses a real Redis.

**Limits of the audit.** The original specification (a PDF) is not in the repository, so the acceptance criteria are those
of [ROADMAP.md](ROADMAP.md) and of the plan approved on 30 December. The reviewers use the same AI model that wrote the
code, so they may share its blind spots. No vulnerability database was consulted. No coverage tool is set up, so no coverage
figure is given.

The column *Evidence* in this report means:

| Word | Meaning |
|---|---|
| **Confirmed** | Reproduced or recomputed by the main reviewer |
| **Reproduced** | Reproduced or recomputed by one of the five reviewers |
| **Read** | Found by reading the code, not executed |

---

## A. Executive summary

**Decision: READY WITH MINOR FIXES** for a demonstration. It is not ready for production, and the documentation says so.

| Question | Answer |
|---|---|
| Is the project complete? | Every mandatory task is implemented. Six of 27 are not fully met or not independently verified (section B) |
| Does the end-to-end architecture work? | **Yes.** In CI, the shipped ML model moved real attackers from NORMAL to THROTTLE to RESTRICT, and the gateway cut them down to 0 to 0.2 requests per second while normal clients were served |
| Is it ready to be demonstrated? | Yes, after the text corrections in section I. An examiner could currently disprove some statements |
| Can the published detection results be trusted? | The numbers yes: all recomputed values match. One important conclusion no (AUD-H1) |

**Findings: 0 critical, 4 high, 18 medium, 25 low, 7 informational.**

The most important weaknesses:

1. **The comparison of ML with rules is misleading.** The rules lost one obvious condition by chance during tuning. With
   it, rules catch 95% of unseen abuse, ML 57.5%, at the same false-alarm rate (AUD-H1).
2. **One computer with 64 slow connections stops the gateway for everybody**, and no limit applies to it (AUD-H2).
3. **Behind some reverse proxies a client can choose its own address** and so avoid every limit (AUD-H3).
4. **The headline of the original benchmark is not valid**: "31.5 ns latency" is not a latency, and "8.8x" compares
   two different programs (AUD-H4).
5. **A client stays limited for about 10 minutes** after it starts to behave well. The model card suggests about a minute
   (AUD-M05).

---

## B. Roadmap compliance

| ID | Requirement | Where | Evidence and tests | Status | Remaining |
|---|---|---|---|---|---|
| P0.1 | Environment, own Redis on 6390 | `scripts/setup.sh`, `dev_up.sh` | Used by CI | VERIFIED COMPLETE | L13 |
| P0.2 | Clean build, CTest, active assertions | `CMakeLists.txt` | 10 of 10 in CI, Release with `-UNDEBUG` | VERIFIED COMPLETE | |
| G1 | Configuration, templates, client key | `gateway/src/config.cpp`, `requestIdentity.cpp` | `gateway_unit_test`, `test_bad_configuration` | VERIFIED COMPLETE | M09 |
| G2 | Limiter with tiers, breaker, fallback | `riskLimiter.cpp`, `risk_token_bucket.lua` | `risk_limiter_test`, `test_redis_outage` | VERIFIED COMPLETE | M04, L01, L02 |
| G3 | Proxy; forged address ignored; answers equal a direct call | `gatewayServer.cpp` | `test_proxy.py` | **PARTIALLY IMPLEMENTED** | A forged address works with two header lines (H3). No test compares with a direct call, and small differences exist (L06, L08) |
| G4 | Event publisher | `eventPublisher.cpp` | 1,000 requests give 1,000 events | VERIFIED COMPLETE | |
| D1 | Demo shop | `riskgate/demo_api` | `test_demo_api.py` | VERIFIED COMPLETE | |
| D2 | Agents, labels, isolated splits | `riskgate/traffic` | `test_traffic.py`; no overlap found in the data | VERIFIED COMPLETE | M13 |
| D3 | Recorder | `riskgate/training/record.py` | `test_traffic_run.py` | VERIFIED COMPLETE | |
| F1 | 15 features, one module | `riskgate/features.py` | An independent implementation agrees on 1,696 rows (largest difference 6e-13) | VERIFIED COMPLETE | M03 |
| F2 | Tier policy | `riskgate/policy.py` | `test_policy.py` | VERIFIED COMPLETE | M05 |
| F3 | Scorers, model files | `scorers.py`, `model_io.py` | `test_models.py` | VERIFIED COMPLETE | L18 |
| F4 | One command to a model | `Makefile`, `training/` | Refitting gives byte-identical models | VERIFIED COMPLETE | M14 |
| R1 | Risk service | `riskgate/service` | `test_service.py`; replays reproduce 412 of 412 logged tier changes | VERIFIED COMPLETE | M03, M06, M07 |
| R2 | End-to-end demo and test | `evaluation/demo.py` | `test_e2e.py`, Compose run in CI | VERIFIED COMPLETE | The promised tag `riskgate-l1` does not exist (L24) |
| E1 | Plan published before the data | `EVALUATION_PLAN.md` | Tag 12:21, first recording 12:23 | VERIFIED COMPLETE | The time of the push cannot be proven |
| E2 | Pilot, conventional limits | `results/limits.json` | 0.35% of legitimate requests refused | VERIFIED COMPLETE | |
| E3 | Dataset | `data/manifests` | Counts and checksums match | VERIFIED COMPLETE | |
| E4 | Tuning, frozen model | `models/`, `results/training.json` | Recomputed; the shipping rule was followed | VERIFIED COMPLETE | |
| E5 | Tests A and B, written answer | `results/offline.json`, `RESULTS.md` | All values recomputed and equal | **PARTIALLY IMPLEMENTED** | The recommendation promised in the plan is missing (M11). The comparison with rules misleads (H1) |
| E6 | Closed loop, written answer | `results/closed_loop.json` | Recomputed from raw events | **PARTIALLY IMPLEMENTED** | One planned measure is computed but not reported (M11) |
| E7 | Diagnostics | | | OPTIONAL | Not started |
| Q1 | One test per failure | `test_failures.py` | Passed in CI | **PARTIALLY IMPLEMENTED** | The restart test proves less than it says (M16) |
| Q2 | Load tests | `results/load` | Every published number recomputed | VERIFIED COMPLETE | M12, M18 |
| C1 | Docker Compose | `compose.yaml`, `docker/` | `compose_smoke.sh` in CI | VERIFIED COMPLETE | L14 |
| C2 | CI | `.github/workflows/ci.yml` | Green on `main` | VERIFIED COMPLETE | |
| C3 | Documentation | `README.md`, `docs/riskgate` | Links and numbers checked | **PARTIALLY IMPLEMENTED** | H1, H4, M05, M11, M12, M17 |
| C4 | Release check from a fresh clone | ROADMAP | Only described in text | **IMPLEMENTED BUT NOT VERIFIED** | The README changed after the check; repeat it at the end |
| X1 | Extras | | | OPTIONAL | Not started. Both bugs it names are now reproduced (M15) |

---

## C. Findings

### High

#### AUD-H1. The rules baseline makes ML look better than it is
- **Component:** training and results. `riskgate/training/train.py:41-49, 76-83`; `RESULTS.md:18, 116-118`;
  `LIMITATIONS.md:20`; `MODEL_CARD.md`
- **Problem:** each tuning attempt removed rule conditions at random. The winner kept three and lost
  `client_error_ratio_600`, for which the project's own default limit is 0.4.
- **Evidence: Confirmed.** Thresholds were chosen on validation data with the project's own procedure:

| | Validation: caught | Test A: caught / false alarms | Test B: caught / false alarms |
|---|---:|---:|---:|
| Published rules | 97.5% | 92.0% / 0.8% | 56.0% / 33.5% |
| **The same plus the project's own `client_error` limit** | 100% | 95.0% / 0.8% | **95.0% / 33.5%** |
| The project's hand-written rules, not tuned | 74.0% | 74.0% / 1.5% | 82.0% / 9.5% |
| Shipped ML | 100% | 98.5% / 2.2% | 57.5% / 33.2% |

- **Why it matters:** "Better rules might close the gap to ML" is far too weak. For unseen abuse, simple rules are clearly
  better. Coupon guessing is not undetectable: all 50 are caught. "27% less abuse than rules" is true only for this
  weak set. It is also the first thing a critical examiner will ask about.
- **Caution:** this was found after the tests had been opened. It is an explanation, not a new confirmed result, and it was
  not repeated in the live comparison.
- **Fix:** report it as a finding made afterwards, in the results, limitations, model card, demo guide and website. In a new
  round, keep all conditions and tune only their limits.

#### AUD-H2. 64 slow connections stop the gateway
- **Component:** gateway. `gateway/src/gatewayServer.cpp:95-98`
- **Problem:** each connection holds one of 64 workers. The limiter runs only after all headers have arrived. The 5 s
  timeout restarts with every byte, and there is no limit on connections per address.
- **Evidence: Confirmed.** 64 connections each sent one byte every 2.5 s for 12 s. A normal request was answered after
  12.2 s, when they had ended. Two reviewers saw the same, also for the health check.
- **Why it matters:** the component that should stop abuse is stopped by about 25 bytes per second. No event is recorded.
  `LIMITATIONS.md` does not mention it.
- **Fix:** a total deadline for headers and body, and a maximum number of connections per address. Until then, document it and
  recommend a buffering proxy in front.

#### AUD-H3. With two `X-Forwarded-For` lines a client chooses its own address
- **Component:** gateway. `external/httplib.h:13434`, used at `gatewayServer.cpp:156, 175, 247`
- **Problem:** only the first line is read. A trusted proxy that adds its own line, instead of extending the existing one,
  leaves the attacker's line first. HAProxy is believed to do this; it was not tested.
- **Evidence: Confirmed.** The lines `6.6.6.6` and `9.9.9.9` gave the client `6.6.6.6`. With `127.0.0.1` in the first line,
  the private metrics page answered 200 instead of 404.
- **Why it matters:** an attacker gets a new limit for each request, or gets someone else's address restricted. The shipped
  Compose system is not affected, but `LIMITATIONS.md` tells readers to put a proxy in front.
- **Fix:** join all lines before evaluating them; add a test.

#### AUD-H4. The headline of the original benchmark is not valid
- **Component:** original limiter documentation. `README.md:79-80, 181, 247-268`; `benchmarks/final_benchmark.cpp:220`;
  `website/frontend/src/pages/Benchmarks.jsx`
- **Problem and evidence: Confirmed.**
  - "Minimum latency 31.5 ns" is total time divided by the operations of 8 threads. One thread needs 311 ns per call in the
    same file.
  - "8.8x" compares Google Benchmark with a different, unwarmed program that ran once for 63 ms. In the same two files,
    Fixed Window became **slower** with one thread (67 to 311 ns) and with one shared client (233 to 666 ns). The README
    shows only the case that improved.
  - The numbers are labelled "Release Build, -O3". The build directory committed with them says `Debug`. This is a strong
    hint, not proof.
- **Why it matters:** an interviewer can disprove it in minutes, which damages trust in the good results.
- **Fix:** remove the ratio and the word latency, or measure both versions again with one program.

### Medium

| ID | Component, place | Problem and consequence | Evidence | Fix |
|---|---|---|---|---|
| **M01** | Gateway, `gatewayServer.cpp:120-126` | **Hidden second request.** After a refused WebSocket request with a body, the connection stays open and the body is executed as a new request, with an address chosen by the attacker. The same happens after `Content-Length: +64`. Relevant behind a trusted proxy | Confirmed | Keep `Connection: close` when a body was not read |
| **M02** | Gateway, `gatewayServer.cpp:178` | **The login limit can be avoided** with `http://a/login`, `/./login`, `/x/../login`, `/LOGIN` or `/login%00`: 13 of 13 passed instead of 10. The demo shop answers 404 to all of these (confirmed), so only other APIs are at risk | Confirmed | Resolve or refuse such targets; document that the path must match exactly |
| **M03** | Risk service, `features.py:82-92`, `consumer.py:86-102`, `config.py:28` | **The background loop can die for good.** (a) Events out of order across a 10 s boundary, followed by a gap without ticks, raise a `KeyError`. (b) One entry with invalid UTF-8 does the same. Only Redis errors are caught. The service then reports 503 but keeps running, so nothing restarts it | (a) Confirmed, (b) Reproduced | Remove slots in time order; end the process on an unexpected error |
| **M04** | Gateway, `riskLimiter.cpp:181-231` | **One slow Redis call releases every restricted client.** For at least 500 ms, all clients get full, fresh conventional limits. A restricted client got 20 requests through instead of 1 | Reproduced | Remember the last tiers in the gateway, or document it |
| **M05** | Policy, `engine.py:78-97`, `policy.py:47-72`, `MODEL_CARD.md:11, 33` | **Recovery takes about 10 minutes.** After 300 s of bad and then perfect behaviour, NORMAL came back after another 650 s. A client that goes silent is renewed for up to 578 s more. The model card says "for a short time", "60 s" and "30 s" | Confirmed | Correct the text; later, do not renew without new requests |
| **M06** | Stream, `config.h:48`, `consumer.py:21, 143-157` | **Above about 333 events/s, a restart does not see 10 minutes.** The stream keeps about 200,000 events. Trimmed events are also invisible to the lag check | Reproduced | Trim by time, detect gaps, document |
| **M07** | Features, `consumer.py:118, 161`, `features.py:78-163` | **Different clocks silently disable detection.** If the service is 620 s ahead of the gateway, nobody is scored and it still looks healthy. No problem on one computer without clock jumps | Reproduced | Use the Redis clock; report the difference |
| **M08** | Gateway, `gatewayServer.cpp:225-228` | **A dripping API blocks workers** far longer than the 5 s timeout, which applies to each read | Reproduced | Total timeout |
| **M09** | Configuration, `config.cpp:134-147, 173`, `features.py:39` | **Wrong settings are accepted silently.** `TRUSTED_PROXIES=127.0.0.0/8` never matches, so all clients share one limit. `LOGIN_PATH=/login/` switches the login limit off. With another login path, the shipped model missed 150 failed logins | Confirmed for the model, reproduced for the rest | Refuse at startup; share the login path |
| **M10** | Detection concept | **A foreign web page can get its visitor restricted** by embedding missing addresses of the API. One 404 per second led to RESTRICT after 34 s | Reproduced without a browser | Document |
| **M11** | `EVALUATION_PLAN.md:14, 60, 87`, `RESULTS.md:138` | **The plan was not fully followed, but the results say "Deviations: none".** (a) "If rules are as good as ML, the report recommends rules": no document gives a recommendation. (b) How long legitimate clients were tightened is missing: 247 s with ML, 242 s with rules (median) | Confirmed | Add both and list them as corrections |
| **M12** | `README.md:54`, `DEMO.md:85`, `RESULTS.md:12` | **The latency claim lacks its reference.** "0.02 ms and at most 1.4 ms" compares with conventional limits, not with having no gateway. Compared with no gateway, ML adds 0.12 to 0.18 ms (median) and 1.3 to 1.8 ms (p99) at 50% load, and up to 2.8 ms (p99) at 70% | Confirmed | Name the reference and add these numbers |
| **M13** | `agents_abuse.py:130`, `RESULTS.md` | **Floods request a product that does not exist** (`/products/7`). All flood 404s come from it, and it explains why rules restricted 17 of 33 floods | Confirmed that it is missing, rest recomputed by a reviewer | Disclose; correct only in a new round |
| **M14** | `Makefile:28-29` | **`make train` can use old features.** The tables are not rebuilt after a change to `features.py`, but the model is stamped as current | Confirmed | Add the dependencies |
| **M15** | `src/slidingWindowCounterLimiter.cpp:62-84` | **Two real bugs in the original library.** The first refusal of a new client returns `retryAfter = -2147483648`. After a period of slow use, 92 requests passed at once with a limit of 3. RiskGate does not use this class | Confirmed | Fix both, with tests |
| **M16** | `test_failures.py:117-125`, `tests/` | **Some tests prove less than they claim.** The restart test may see the tier from before the restart. No test takes `slidingWindowCounterLimiter` past its first window. `concurrencyTest.cpp:41` also passes if nothing is allowed. The Redis test "TTL automatic expiration" checks no expiry | Read | Strengthen them |
| **M17** | `LIMITATIONS.md` | **Missing limits:** H2, H3, M02, M04 to M09; compressed and multipart bodies are refused (415); paths over 2,048 characters are refused; answers are held in memory completely | Confirmed by reading | Add them |
| **M18** | `load_test.py:95-97`, `PERFORMANCE.md` | **The load generator hides waiting time** when all 48 connections are busy. Slow answers are somewhat understated. H3 has a wide margin and probably still holds | Recomputed | Document |

### Low

| ID | Place | Problem | Evidence |
|---|---|---|---|
| L01 | `riskLimiter.cpp:186-199` | Without Redis, a refused login still costs a normal token; with Redis it does not | Reproduced |
| L02 | `riskLimiter.cpp:72-139` | The 50 ms limit applies to each step. One decision took 146 ms | Reproduced |
| L03 | `consumer.py:161-170` | If deleting a tier fails once, it is not repeated. The client waits up to 60 s longer | Reproduced |
| L04 | `config.py:20-29` | A hanging Redis blocks the service about 25 s per call, because of the library's hidden retries | Reproduced |
| L05 | `consumer.py:143-148` | After a Redis restart with a small step back in time, some events are skipped | Reproduced |
| L06 | `gatewayServer.cpp:52-79, 242-276` | `X-Real-IP` and `Forwarded` from clients reach the API. The API does not get the gateway's request ID. Headers named in `Connection` are not removed | Reproduced |
| L07 | `main.cpp:42-54` | A slow client delays a clean stop | Reproduced |
| L08 | `gatewayServer.cpp:224-279` | Small changes to messages: 204 with `Content-Length`, an added `User-Agent`, 416 although the code says ranges are ignored; large answers use much memory | Reproduced |
| L09 | httplib | Some malformed headers get 400 or 416 before the limiter, without an event. Of two requests in one packet, only the first is answered | Reproduced |
| L10 | `requestIdentity.cpp:113`, `ARCHITECTURE.md:55` | Secrets or e-mail addresses in a *path* reach the event stream; the document says "never tokens" | Reproduced |
| L11 | `engine.py:41-57` | With many IPv6 networks an attacker can push its restricted address out of memory | Reproduced |
| L12 | `service/app.py` | The risk service checks neither user nor `Host`. A web page could read client addresses by DNS rebinding | Reproduced in part |
| L13 | `setup.sh:14-15`, Dockerfiles, lock file | `get-pip.py` is executed without a checksum. Packages have no hashes; base images and C++ libraries are referenced by tag | Read |
| L14 | `compose.yaml` | No memory or process limits | Read |
| L15 | `tokenBucketLimiter.cpp:9, 18` | Overflow with extreme settings that the gateway accepts | Reproduced |
| L16 | `fixedWindowLimiter.cpp`, `slidingWindowLimiter.cpp`, `tokenBucketLimiter.cpp` | `retryAfter` can be 0 although the client is still refused. A limit of 0 lets one request through. A clock step back removes tokens | Reproduced |
| L17 | `README.md:92-96, 142-145` | Old claims that go too far: "eliminate" contention, "deterministically", "prevent system crashes", "~32 bytes", "100% Exact" | Read |
| L18 | `features.py:43-46` | The model check does not notice a changed formula if nobody increases the version | Read |
| L19 | `RESULTS.md` | "6,100 clients" are 4,300 different ones. A tree with three levels separates the training data 99.1% correctly, a clearer sign of an easy task than the one given. Rule limits were taken from all training folds | Recomputed |
| L20 | `experiment.py:48-56` | The freeze list omits `runner.py` and `model_io.py`. Neither changed | Read |
| L21 | `PERFORMANCE.md` | Scoring 1,000 clients took up to 87 ms under load, not only 4.8 to 7.0 ms. The lag figure excludes the gateway's queue. All machines used the same order | Recomputed |
| L22 | `test_load.py`, `test_pilot.py`, `support.py` | Some tests need Redis within 50 ms and may fail on a busy computer; a likely but unproven cause of the known failure. Some keys remain after tests | Read |
| L23 | README, ARCHITECTURE, PERFORMANCE | Not stated: x86-64 only, the needed Docker version, `RISK_HOST` and `RISK_PORT`, and the build step before a local load test | Read |
| L24 | ROADMAP | The tag `riskgate-l1` is missing. The original specification and what was cut from it are not in the repository | Confirmed |
| L25 | `ARCHITECTURE.md:63`, website | Rules scores go up to almost 4, not 1. Small inaccuracies in the benchmark text | Read |

### Informational

| ID | Observation |
|---|---|
| I01 | The health check has no limit and no event |
| I02 | After a timeout, events may be counted as lost although Redis stored them |
| I03 | If the gateway and the service use different prefixes, both look healthy |
| I04 | `benchmark_results/baseline.json:4` publishes a computer name; the website backend shows a file path in one error |
| I05 | An old, tiny `dump.rdb` is in the Git history. No credentials were seen in it |
| I06 | CI runs neither sanitizers nor the full demo, training or website build |
| I07 | Two risk services would overwrite each other. Documented as unsupported |

---

## D. The path from request to enforcement

| # | Step | Works | Evidence | Weakness |
|---|---|---|---|---|
| 1 | A client sends a request | Yes | `test_proxy.py`; 4,032 mixed requests under ThreadSanitizer without a report | H2 |
| 2 | The gateway identifies the client | Yes, directly or behind a proxy that extends the line | `test_forged_address_does_not_help` | H3, M09 |
| 3 | Template, route, login limit | Yes for normal spellings | `gateway_unit_test` | M02 |
| 4 | An event is sent | Yes | 1,000 of 1,000; none lost in 31 million requests | |
| 5 | Python reads it | Yes | `test_service.py` | M03, M06 |
| 6 | Features are correct and equal to training | Yes | Independent implementation and replay agree | M07 |
| 7 | The model gives a score | Yes, the shipped model | Logistic Regression, scores of 1.00 in the Compose run | H1 |
| 8 | A tier is chosen | Yes | Two confirmations, one step at a time | M05 |
| 9 | The tier is stored in Redis | Yes | `SET rg:risk:<ip> RESTRICT PX 60000` observed | L03 |
| 10 | The gateway reads it | Yes | Same key, prefix and text on both sides, IPv4 and IPv6 | |
| 11 | The limit is enforced | Yes | 1 of 40 requests admitted at RESTRICT | M04 |
| 12 | Normal clients keep working | Mostly | All demo clients were served | An app with dead links was tightened every time, for minutes |

The tier is neither hard-coded nor demo-only: without a usable model, no client is tightened and the demo fails
(`test_e2e_failure.py`).

---

## E. Tests and benchmarks

| | Result |
|---|---|
| **Passed in this audit** | 115 Python unit tests; all 8 C++ programs that need no Redis |
| **Passed in CI at this commit** | 210 of 210 Python tests, 10 of 10 C++ tests, the Compose check. None skipped |
| **Failed** | None. `test_load.py` failed once on 31 December for an unknown reason (ROADMAP, L22) |
| **Not run in this audit** | 95 integration tests, 2 C++ tests, demo, Compose and benchmarks: they need a running service, which the audit rules did not allow |

**Behaviour that remains unverified:** a real reverse proxy in front; several gateways or computers; real clock differences;
load while Redis is down; latency with tiers enforced; runs longer than 30 seconds; memory use over hours; any real traffic.

**Quality of the tests:** assertions are active in Release builds, failures give a non-zero exit code, and a missing Redis is
a failure, not a skipped test. The failure tests use real processes. The weak tests are listed in M16.

**Benchmarks.** The HTTP load test measures the real system, on shared machines, and its numbers are correct. H3 follows from
its published rule on all three machines. The in-memory benchmark measures isolated components only, and its headline is not
valid (H4). The two must not be compared.

**Machine learning.** Recall, false alarms, precision, F1, PR-AUC, precision for rare abuse, all counts per behaviour and all
closed-loop numbers were recomputed and match. No test data was used for tuning, and no address or seed is shared between
splits. "H1 and H2 not supported" is correct. All of this describes generated traffic from one author. It is **no evidence
for real traffic**.

---

## F. Security and reliability

| If this fails | What happens | Safe? |
|---|---|---|
| Risk service | Tiers expire, conventional limits stay | Yes |
| Risk service has an internal error | The same, but it does not restart by itself (M03) | Yes, but detection stays off |
| Redis | Conventional limits from memory; never unlimited | Yes, but restricted clients are released (M04) |
| API | 502 or 504, limits still apply | Yes, unless it answers very slowly (M08) |
| Many slow clients | Everything stops (H2) | **No** |

**Checked and found in order:** ambiguous body lengths are refused; no data races, memory errors or undefined behaviour were
found in the gateway in instrumented runs; no pickle and no commands built from input; no secrets in files or history;
containers run without root and with a read-only file system; ports are bound to this computer only; GitHub Actions are pinned
and have read-only rights.

---

## G. Documentation and reproducibility

**Can another developer reproduce the project? Yes, on 64-bit x86 Linux with free tools.** CI does it from an empty machine
on every push: build, all tests and Compose. Training is repeatable to the byte, and the recordings can be downloaded. Not
covered: other processors, and the README's own path from clone to demo since its last change (C4).

**Statements that need correction:** H1, H4, M05, M11, M12, L10, L17, L19, L21 and L25. All other checked numbers in
`RESULTS.md`, `PERFORMANCE.md`, the model card and the README match the result files.

---

## H. Final decision

**READY WITH MINOR FIXES.**

- **Why not "ready":** four statements or omissions would not survive a critical examiner: the comparison with rules, the
  original benchmark, the recovery time, and the missing denial-of-service limit. The plan's promised recommendation is
  missing too.
- **Why not "not ready":** the complete chain works with the shipped model and is tested with real processes. Failures lead
  to conventional limits, never to unlimited access. The published measurements are correct, and the negative results are
  reported. No critical finding was made.
- **What the decision does not mean:** it is not a release for production.

---

## I. Remediation plan

Nothing here has been started. **Frozen files:** the published results describe the code at the tag `model-frozen-v1`.
Changing the gateway, `riskgate/service`, `features.py`, `policy.py`, `config.py` or `models/` breaks no test, but the
recorder will then refuse further recordings of tests A and B and the closed loop. These tests have been used already, so
little is lost. The tags must stay where they are, and the documents must say that later versions differ from the measured
one.

### Mandatory before the demonstration

| # | Fix | Findings | Frozen files |
|---|---|---|---|
| 1 | Correct the comparison with rules, and add the recommendation and the missing measure | H1, M11, M13 | No |
| 2 | Correct the original benchmark claims in the README and on the website | H4, L17 | No |
| 3 | State the recovery time, the reference of the latency, and all missing limits | M05, M12, M17, M18 | No |
| 4 | Stop the attack with slow connections | H2, M08 | Gateway |
| 5 | Read all `X-Forwarded-For` lines; close connections with unread bodies | H3, M01 | Gateway |
| 6 | Keep the background loop alive, or end the process | M03 | Service, `features.py` |
| 7 | Repeat the release check from a fresh clone | C4 | No |

### Recommended

| # | Fix | Findings | Frozen files |
|---|---|---|---|
| 8 | Fix `slidingWindowCounterLimiter`, with tests | M15, part of M16 | No |
| 9 | Make `make train` rebuild outdated tables | M14 | No |
| 10 | Refuse wrong settings; handle other spellings of the login path | M02, M09 | Gateway |
| 11 | Remember tiers during short Redis failures | M04, L01 | Gateway |
| 12 | Strengthen the weak tests | M16, L22 | No |
| 13 | Correct the remaining small text errors | L10, L19, L21, L23 to L25 | No |

### Optional

M06, M07, M10 and the other low findings. A faster release (M05) and better rules or a better model (H1) change what was
measured. They need a new evaluation with **new** unseen behaviours, so they belong in a new round.

### Decisions for the owner

1. May the frozen gateway and service files be changed for 4, 5, 6, 10 and 11?
2. Which scorer should be recommended or used by default? The plan's own sentence points to rules for unseen abuse; ML was
   better for known abuse. The default should not change without a decision.
3. Should the original benchmark be measured again, or should its claims only be corrected?

---

## J. After the audit

Sections A to I describe commit `0a8b87f` and were not rewritten. This section was added on 1 January 2027.

### Found in a second look

| ID | Component, place | Problem | Evidence |
|---|---|---|---|
| **AUD-H5** | Risk service, `features.py:189-190` | **One client could stop the detection for everybody** without exceeding a limit: a scan of about 300 missing paths that then stops led to a division by zero about 10 minutes after its start. The background loop ended | Confirmed in the real loop |
| **AUD-M19** | `DEMO.md`, comparison | A setting given only to `docker compose up` is lost when `docker compose run` restarts the services, so the audience would see the normal system | Confirmed with containers |

Two further variants of M01 were found while it was repaired: a second request could also follow a broken header or request
line.

### Repaired

The owner approved the fixes needed for the demonstration, including changes to frozen files.

| Finding | What was done | Checked by |
|---|---|---|
| H1, M11, M13 | Better rules reported as a later finding with their own script; recommendation, missing measure and the flood address added; default unchanged | `results/rules_check.json` gives the audit's numbers |
| H2 | A request must arrive within 15 s; one address may hold at most half of the threads. **Two or more addresses can still block the gateway**, which is documented | `test_hostile_clients.py` |
| H3 | All `X-Forwarded-For` lines are read | same |
| H4, L17 | Wrong claims removed from the README; nothing measured again. **Still open on the website:** its Benchmarks page was restored to the earlier version on the owner's request and shows the comparison with 8.8× again | Read |
| H5, M03 | No division by zero; slots removed in order; damaged text is counted. An error caused by one client costs only its window, any other ends the process so that it can be restarted | `test_features.py`, `test_engine.py`, `test_service.py` |
| M01 | The connection is closed after an upgrade request, an unclear length or a broken request | `test_hostile_clients.py` |
| M02 | Other spellings of the login path count as logins | `test_limits_and_events.py`, `gateway_unit_test` |
| M05, M12, M17, M18, L10 | Texts corrected, limits added | Read |
| M08 | The API has a total time limit | `test_hostile_clients.py` |
| M19 | Demo guide gives the setting to both commands | The same test with containers; the setting stays |
| C4 (task) | The release check was repeated from a fresh clone | [ROADMAP.md](ROADMAP.md#repeated-after-the-audit-repairs) |
| L06 | Forged address headers are removed. The other two points of L06 are open | `test_hostile_clients.py` |

The new and extended tests were also run against the code before the repairs: 46 test cases fail there. With the thread,
address and undefined-behaviour sanitizers, the gateway passes its 97 integration tests without a report.

### Still open

M04 (a slow Redis call frees restricted clients), M06, M07, M09, M10 and M14 to M16, and the low findings not named above.
M04, M06, M07, M09 and M10 are described in [LIMITATIONS.md](LIMITATIONS.md). The latency of the repaired gateway was not
measured on GitHub again.
