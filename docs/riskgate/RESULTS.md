# RiskGate: evaluation results

31 December 2026. Procedure and success criteria were fixed in advance in [EVALUATION_PLAN.md](EVALUATION_PLAN.md)
(tag `agents-frozen-v1`). Models, features, policy and limits were frozen (tag `model-frozen-v1`) before any test
traffic was recorded. Every number comes from a file in [`results/`](../../results).

## Answers

| | Question | Answer |
|---|---|---|
| **H1** | Does ML detect **unseen** abuse better than tuned rules? | **No.** Recall 57.5% against 56.0%; the difference of +1.5 points has a 95% interval of −3.5 to +6.5 |
| **H2** | Does ML reduce the abuse that reaches the API, at almost no cost to legitimate clients? | **No, by the criterion set in advance.** It admitted 80% less abuse than conventional limits and 27% less than rules, but refused 0.66 points more legitimate requests than conventional limits; the limit was 0.5 |
| **H3** | Is the added latency small? | Not measured yet (phase 6) |

**What this means**

- Behaviour-based limiting works against the kinds of abuse it was built for, and ML acts faster and more completely
  than rules there.
- It does **not** generalise to new kinds of behaviour, good or bad. A legitimate app with many dead links looks like a
  path scan and was tightened every time, by rules and by ML.
- For detection of unseen abuse alone, rules are as good and easier to explain. ML's advantage is in the closed loop.

## Setup

| | |
|---|---|
| Machines | GitHub-hosted standard runners: 4 shared CPUs, 16 GB, Ubuntu 24.04. Clients, gateway, Redis, API and risk service on one machine |
| Recorded | 6,100 clients for 10 minutes each, 3.8 million requests, up to 400 parallel clients per machine; plus a pilot of 200 clients, recorded twice |
| Validity | All 20 recordings passed every check at the first attempt; none was repeated. Clock checks passed before and after each |
| Timing | Latency p99 at most 1.8 ms, generator lag p99 at most 1.9 ms |
| Limits | 20 tokens at 3/s; login 10 at 0.05/s. The strictest that would refuse at most 0.5% of legitimate pilot requests (`results/limits.json`) |

An abusive client is *detected* if it ever leaves NORMAL; a legitimate one that does is a *false positive*.

## Training and validation (`results/training.json`)

| | Rules | Logistic Regression | XGBoost |
|---|---:|---:|---:|
| Recall at 1% legitimate clients, cross-validation | 98.0% | 100% | 100% |
| Recall on validation | 97.5% | 100% | 100% |

- **Logistic Regression ships.** XGBoost gained nothing on validation; the plan required 5 points.
- **The known attacks are easy to find.** Half of all Logistic Regression trials reached 100%. No single feature is enough
  (the best has a ROC-AUC of 0.79).
- **Warning sign before the tests:** with one kind of attack left out of training, Logistic Regression found 0% of A1 and
  A3, 50% of A4, 48% of A5 and 100% of A2.

## Offline tests (`results/offline.json`)

Thresholds from validation, 95% intervals in brackets. Opened once.

| Test A: known behaviours, shifted ranges | Rules | **Logistic (shipped)** | XGBoost |
|---|---:|---:|---:|
| Recall | 92.0% (88.0–95.5) | **98.5%** (96.5–100) | 99.0% (97.5–100) |
| False-positive rate | 0.8% (0.2–1.7) | **2.2%** (1.0–3.3) | 6.0% (4.2–8.0) |
| Precision / F1 | 0.974 / 0.946 | **0.938 / 0.961** | 0.846 / 0.912 |
| PR-AUC | 0.970 | **0.992** | 0.992 |

| Test B: unseen behaviours | Rules | **Logistic (shipped)** | XGBoost |
|---|---:|---:|---:|
| Recall | 56.0% (49.0–63.0) | **57.5%** (50.5–64.5) | 60.0% (53.0–66.5) |
| False-positive rate | 33.5% (29.0–38.2) | **33.2%** (28.7–38.0) | 57.5% (52.8–62.3) |
| Precision / F1 | 0.455 / 0.502 | **0.464 / 0.513** | 0.343 / 0.436 |
| PR-AUC | 0.383 | **0.306** | 0.689 |

Clients tightened:

| Abusive | Rules | Logistic | XGBoost | | Legitimate | Rules | Logistic | XGBoost |
|---|---:|---:|---:|---|---|---:|---:|---:|
| A1 credential stuffing | 39/40 | 39/40 | 39/40 | | N1 shopper | 1/100 | 0/100 | 2/100 |
| A2 path scan | 40/40 | 40/40 | 40/40 | | N2 app polling | 0/100 | 0/100 | 0/100 |
| A3 sequential enumeration | 33/40 | 39/40 | 39/40 | | N3 forgotten password | 3/100 | 0/100 | 0/100 |
| A4 scraping | 38/40 | 39/40 | 40/40 | | N4 partner sync | 0/100 | **13/100** | **34/100** |
| A5 flood | 34/40 | 40/40 | 40/40 | | N5 power user | 1/100 | 0/100 | 0/100 |
| B1 slow password spraying | 50/50 | 50/50 | 50/50 | | N6 uptime monitor | 0/100 | 0/100 | 0/100 |
| **B2 coupon guessing** | **0/50** | **0/50** | 8/50 | | N7 office | 1/134 | 0/134 | 12/134 |
| B3 random enumeration | 45/50 | 50/50 | 50/50 | | **N8 dead links** | **133/133** | **133/133** | 100/133 |
| B4 mixed with browsing | 17/50 | 15/50 | 12/50 | | N9 bad network | 0/133 | 0/133 | **118/133** |

**If abuse is rare, most alarms are false.** With 1% abusive clients, precision would be 53% (rules) and 31% (ML) on
test A, and 2% for both on test B. With 0.1% it would be 10% and 4% on test A, and 0.2% on test B.

## Closed loop (`results/closed_loop.json`)

The same 200 legitimate and 100 abusive clients met each system; 3 seeds, all 18 behaviours.

| Total of 3 seeds | Conventional | Rules | **ML (shipped)** |
|---|---:|---:|---:|
| Abusive requests admitted | 176,534 | 49,237 | **35,872** |
| Legitimate requests refused | 0.17% | 0.87% | **0.83%** |
| Abusive clients never tightened | 100% | 21.7% | **18.3%** |
| Median time from first request to THROTTLE, if tightened | – | 70 s | **56 s** |
| Legitimate clients tightened | 0% | 12.2% | **11.2%** |
| … median time they spent tightened | – | 242 s | **247 s** |

| ML compared with | Admitted abuse | By seed | Legitimate requests refused | Criterion met |
|---|---:|---|---:|---|
| Conventional | **−79.7%** (−83.7 to −75.0) | −77%, −79%, −83% | +0.66 points (+0.48 to +0.86) | No: more than 0.5 |
| Rules | **−27.1%** (−34.8 to −19.9) | −31%, −18%, −31% | −0.04 points (−0.09 to 0.00) | Yes |

- **The cost falls on one group.** The outdated app with dead links (N8) accounts for practically the whole increase: 29%
  of its requests were refused. All other legitimate clients together were treated as with conventional limits.
- **ML's advantage over rules** comes from the flood (A5), random enumeration (B3) and sequential enumeration (A3),
  which it tightens more often and sooner.
- **Tightening does not reduce password attacks** (A1, B1): the login limit already holds them to about 40 attempts per
  client in 10 minutes, under every system.
- **Coupon guessing (B2) is not stopped at all.** It reaches the API as with conventional limits.

## Why the unseen behaviours fail

Examined after the tests; nothing was changed as a result.

- **N8:** 43% of its requests end in 404. The model's strongest signal is the share of 404s, and in training only path
  scans had many of them.
- **B2:** it sends only POST requests that fail with 400. In training, POST requests came mainly from shoppers filling a
  cart, so the model counts them as a sign of a legitimate client.

Both could be addressed (varied legitimate errors in training, a feature for repeated failures on one endpoint). But
these tests have now been seen, so any improvement needs **new** held-out behaviours to be measured fairly.

## Limits of these results

- All traffic is generated by one author. The results describe these agents, not production traffic.
- Test B contains 7 behaviours. The intervals cover the variation between clients, not between kinds of behaviour, so
  they understate the uncertainty about other new behaviours.
- An address is not a person, and attacks spread over many addresses are not detected.
- Offline times to THROTTLE count from the first scored moment, closed-loop times from the first request.

## Deviations from the plan

None. Three details that the plan left open: trials with equal recall were ranked by PR-AUC; training used additional
early windows in each client's first 30 seconds of scoring; Logistic Regression's two thresholds came out equal, so
RESTRICT follows THROTTLE as soon as it is confirmed again.

## Reproducing

`make train` repeats the training from the recordings and gives identical model files. The recordings are too large for
Git; their checksums are in `data/manifests/`, and [data/README.md](../../data/README.md) explains how to record them.

```bash
make data/features/test_a.csv.gz data/features/test_b.csv.gz
.venv/bin/python -m riskgate.evaluation.offline --test-a data/features/test_a.csv.gz \
    --test-b data/features/test_b.csv.gz --models models --out .scratch/offline.json
.venv/bin/python -m riskgate.evaluation.closed_loop --runs data/raw/closed_loop-* --out .scratch/closed_loop.json
```
