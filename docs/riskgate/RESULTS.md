# RiskGate: evaluation results

31 December 2026. All traffic is generated. The questions and pass marks were published before any of it was recorded
([EVALUATION_PLAN.md](EVALUATION_PLAN.md)), and the models were frozen before the test traffic was. The results describe
the code at the tag `model-frozen-v1`; [later changes](#changes-since-the-measurements) were not measured again.

## In short

| Question | Answer |
|---|---|
| **H1.** Does ML detect **unseen** kinds of abuse better than tuned rules? | **No.** It caught 57.5% of the abusive clients, rules 56.0%. The difference is within chance, and [slightly better rules](#better-rules) would have caught 95% |
| **H2.** Does ML reduce abuse at almost no cost to legitimate clients? | **No.** It let through 80% less abuse than conventional limits, but refused 0.66 percentage points more legitimate requests. The pass mark was 0.5 |
| **H3.** Is the added latency small? | **Yes.** At half of the maximum load, about 0.02 ms on the median and at most 1.4 ms on p99 **more than conventional limits**, on three shared machines. Compared with no gateway: 0.12 to 0.17 ms and 1.3 to 1.8 ms ([PERFORMANCE.md](PERFORMANCE.md)) |

- **It works for abuse it was trained on**, where ML let through 91% less than conventional limits. For unseen kinds the
  figure is 46%.
- **It fails on unfamiliar behaviour, good or bad.** Both ML and rules slowed down every client of a legitimate app with
  dead links, and neither noticed coupon guessing.
- **ML let through 27% less abuse than rules**, but these rules were a weak opponent. Found after the tests: with one
  obvious condition more, rules are clearly better than ML at unseen abuse ([Better rules](#better-rules)).

**Recommendation.** The plan promised to recommend rules if they are as good as ML. For abuse that nobody has seen before,
they are: use rules, including a condition for client errors. ML was better only at the kinds of abuse it was trained on.
It remains the default of this project because it is the version that was measured live, not because it is the better
choice for unknown attacks. The better rules are not in `models/rules` and were not tested live.

## Who took part

| | Known: used for training and test A | Unseen: only in test B and the closed loop |
|---|---|---|
| **Legitimate** | N1 shopper, N2 app polling, N3 forgotten password, N4 partner sync, N5 power user, N6 uptime monitor | N7 office behind one address, N8 outdated app with dead links, N9 phone on a bad network |
| **Abusive** | A1 credential stuffing, A2 path scan, A3 enumeration in order, A4 scraping, A5 flood | B1 slow password spraying, B2 coupon guessing, B3 enumeration in random order, B4 abuse mixed with browsing |

The gateway *tightens* a suspicious client's limit in two steps, THROTTLE and then RESTRICT. An abusive client counts as
**caught** if it is ever tightened. A legitimate one that is tightened is a **false alarm**.

## Live comparison

The same 200 legitimate and 100 abusive clients met each system, in three rounds with different clients. This is the most
realistic test, because clients react to being limited. (`results/closed_loop.json`)

| All three rounds | Conventional limits | Rules | **ML (shipped)** |
|---|---:|---:|---:|
| Abusive requests let through | 176,534 | 49,237 | **35,872** |
| … by known kinds of abuse | 133,459 | 20,430 | **12,631** |
| … by unseen kinds of abuse | 43,075 | 28,807 | **23,241** |
| Abusive clients never tightened | 100% | 21.7% | **18.3%** |
| Median time until tightened, if ever | – | 70 s | **56 s** |
| Legitimate requests refused | 0.17% | 0.87% | **0.83%** |
| Legitimate clients tightened | 0% | 12.2% | **11.2%** |
| … for how long, median | – | 242 s | **247 s** |

| ML against | Abuse let through (95% interval) | In each round | Legitimate requests refused | Passed |
|---|---|---|---|---|
| Conventional limits | **−80%** (−84 to −75) | −77%, −79%, −83% | +0.66 points (+0.48 to +0.86) | **No**, over 0.5 |
| Rules | **−27%** (−35 to −20) | −31%, −18%, −31% | −0.04 points (−0.09 to 0.00) | Yes |

- **One app pays almost the whole price.** All 66 clients with dead links (N8) reached RESTRICT, and 29% of their requests
  were refused. Other legitimate clients fared as with conventional limits.
- **Coupon guessing (B2) is the largest leak:** 48% of all abuse that ML let through. No system slowed it down.
- **Wrong tightening lasts for minutes**, about 4 of the 10 minutes of a recording.
- **Why ML beat the rules:** mostly on floods (A5) and enumeration (A3, B3). Rules throttled every flood client almost as
  fast, but moved only 17 of 33 on to RESTRICT; ML moved all 33. Enumeration was also caught more often and sooner.
  Those 17 had an accidental sign: one of the five addresses a flood can choose, `/products/7`, does not exist in the shop.
  All 404s of floods come from it, and both scorers use 404s. Real floods may be harder to recognise.
- **Password attacks (A1, B1) gain nothing.** The login limit alone already holds them to about 40 attempts per client in
  10 minutes.

## Tests on recorded traffic

Both test sets were evaluated once, with thresholds fixed in advance. Brackets: 95% intervals. (`results/offline.json`)

| | Rules | **Logistic Regression (shipped)** | XGBoost |
|---|---:|---:|---:|
| **Test A: known behaviours, shifted settings** | | | |
| Abusive clients caught | 92.0% (88.0–95.5) | **98.5%** (96.5–100) | 99.0% (97.5–100) |
| False alarms | 0.8% (0.2–1.7) | **2.2%** (1.0–3.3) | 6.0% (4.2–8.0) |
| Precision / F1 / PR-AUC | 0.97 / 0.95 / 0.97 | **0.94 / 0.96 / 0.99** | 0.85 / 0.91 / 0.99 |
| **Test B: unseen behaviours** | | | |
| Abusive clients caught | 56.0% (49.0–63.0) | **57.5%** (50.5–64.5) | 60.0% (53.0–66.5) |
| False alarms | 33.5% (29.0–38.2) | **33.2%** (28.7–38.0) | 57.5% (52.8–62.3) |
| Precision / F1 / PR-AUC | 0.46 / 0.50 / 0.38 | **0.46 / 0.51 / 0.31** | 0.34 / 0.44 / 0.69 |

**The averages of test B hide all-or-nothing results**, so read it by behaviour:

| Test B, clients tightened | Rules | **Logistic (shipped)** | XGBoost |
|---|---:|---:|---:|
| B1 slow password spraying | 50 of 50 | **50 of 50** | 50 of 50 |
| B2 coupon guessing | 0 of 50 | **0 of 50** | 8 of 50 |
| B3 enumeration in random order | 45 of 50 | **50 of 50** | 50 of 50 |
| B4 abuse mixed with browsing | 17 of 50 | **15 of 50** | 12 of 50 |
| N7 office (*false alarms*) | 1 of 134 | **0 of 134** | 12 of 134 |
| N8 dead links (*false alarms*) | 133 of 133 | **133 of 133** | 100 of 133 |
| N9 bad network (*false alarms*) | 0 of 133 | **0 of 133** | 118 of 133 |

- **The shipped model's 33% false alarms are N8 and nothing else.** The figure is so high because N8 was made a third of
  the legitimate clients in this test; it is not an estimate for real traffic.
- **The shipped model ranks unseen clients worst** (PR-AUC 0.31; rules 0.38, XGBoost 0.69). XGBoost's better ranking did
  not help at its fixed threshold, where it raised the most false alarms.
- In test A, all 13 false alarms of the shipped model were partner syncs (N4), out of 100. The budget was 1%; it got 2.2%.

**If abuse is rare, most alarms are false.** Share of tightened clients that would really be abusive:

| | Rules, test A | ML, test A | Rules, test B | ML, test B |
|---|---:|---:|---:|---:|
| 1% of clients abusive | 53% | 31% | 1.7% | 1.7% |
| 0.1% of clients abusive | 10% | 4% | 0.2% | 0.2% |

## Better rules

Examined after the tests, so this explains the result but is **not a new test**. (`results/rules_check.json`)

Each tuning attempt dropped some conditions at random. The winner happened to lose the one for client errors other than
401 and 404, for which the project itself had a starting value of 40%. With that condition added, and thresholds chosen on
validation in the same way:

| Abusive clients caught / false alarms | Test A, known | Test B, unseen |
|---|---:|---:|
| Published rules | 92.0% / 0.8% | 56.0% / 33.5% |
| **The same with the client error condition** | 95.0% / 0.8% | **95.0% / 33.5%** |
| The starting values, without tuning | 74.0% / 1.5% | 82.0% / 9.5% |
| ML (shipped) | 98.5% / 2.2% | 57.5% / 33.2% |

- **Coupon guessing is not hidden.** These rules catch all 50, and 40 instead of 17 of the 50 that mix abuse with browsing.
- **The dead links (N8) remain the problem:** all 133 are still false alarms. The untuned rules tighten only 38 of them.
- How much abuse these rules would let through live, compared with ML, is unknown.

## Why the unfamiliar behaviours fail

Examined after the tests; no model was changed. (`results/diagnostics.json`)

- **Dead links (N8) look like an attack.** 49% of its admitted requests ended in 404. In training, no legitimate behaviour
  exceeded 2.1%, while path scans had 100%, scrapers 21% and floods 17% (see above). So the model learned that many 404s mean abuse.
- **Coupon guessing (B2) looks like shopping.** It sends only POST requests other than logins. In training, every such
  request came from a legitimate client, so the model counts them as a good sign, which outweighs the errors they cause.

There was a warning before the tests: with one kind of attack left out of training, the shipped type of model caught none
of the credential stuffing (A1) or ordered enumeration (A3), and about half of the scraping (A4) and floods (A5). Only path
scans (A2) were still all caught.

Both failures look fixable, with more varied legitimate errors in training and a feature for repeated failures on one
endpoint. These tests have now been seen, though, so an improved model needs **new** unseen behaviours to be judged fairly.

## Caveats

- **The rules were a weak opponent.** They got the same 30 tuning attempts as the models, but only one did well: 98% in
  cross-validation, then 89%, with a median of 40%. The winner has three conditions (request rate, failed logins, 404s) and
  none for enumeration. One condition more [changes the picture](#better-rules).
- **Part of ML's lead may come from its thresholds.** The tuning gave the shipped model the same threshold for THROTTLE and
  RESTRICT, so it reaches RESTRICT easily. This comparison cannot separate that from better detection.
- **Known abuse was easy to find.** Half of the Logistic Regression attempts caught 100% in cross-validation, although no
  single feature is enough (best ROC-AUC 0.79).
- **Seven unseen behaviours are few.** The intervals cover differences between clients, not between kinds of behaviour, so
  the real uncertainty about new behaviour is larger.
- **One author** wrote the attacks, the legitimate clients, the features and the rules. Production traffic will differ.
- **An address is not a person**, and attacks spread over many addresses are not detected.

## How it was done

| | |
|---|---|
| Recorded | 6,100 clients for 10 minutes each, 3.8 million requests; plus a pilot of 200 clients, recorded twice |
| Machines | GitHub's standard runners: 4 shared CPUs, 16 GB. Everything ran on one machine, with up to 400 clients at once |
| Validity | All 20 recordings passed every check, including the clocks, at the first attempt. Latency p99 at most 1.8 ms (`data/manifests/`) |
| Conventional limits | 20 tokens at 3/s; login 10 at 0.05/s. The strictest that would refuse at most 0.5% of legitimate pilot requests (`results/limits.json`) |
| Choice of model | Logistic Regression and XGBoost both caught 100% on validation, rules 97.5%. XGBoost would have needed a lead of 5 points to be shipped (`results/training.json`) |

**Deviations from the plan:** two things it promised were missing in the first version, the recommendation and how long
legitimate clients were tightened. Both were added on 1 January 2027. The plan left two details open: attempts with equal recall were ranked by PR-AUC, and
training used extra samples from the first 30 seconds in which a client is scored.

**Corrected after publication:** the first version explained the N8, B2 and flood results partly wrongly and left out the
first two caveats. On 1 January 2027, after an audit, the better rules, the recommendation, the missing measure, the
address `/products/7` and the reference of the latency were added. No measured result changed.

## Changes since the measurements

On 1 January 2027, files that had been frozen for the evaluation were changed to repair defects:

- **Gateway:** limits for slow and numerous connections, a total time limit for the API, all `X-Forwarded-For` lines,
  hidden second requests, other spellings of the login path, forged address headers.
- **Risk service:** two calculation errors that could stop it, and how it handles errors.

Models, thresholds, the tier policy and the definitions of the features are the same. Features are unchanged wherever they
could be computed before. `make train` uses the same definitions, but the measurements were **not** repeated with this
version. To get exactly the measured one, use the tag `model-frozen-v1`. The recorder refuses further test recordings with
a changed version, on purpose.

## Reproducing

`make train` repeats the training and gives identical model files. The recordings are too large for Git: see
[data/README.md](../../data/README.md). The commands below recompute the published results; they are not a new test.

```bash
make data/features/test_a.csv.gz data/features/test_b.csv.gz
.venv/bin/python -m riskgate.evaluation.offline --test-a data/features/test_a.csv.gz \
    --test-b data/features/test_b.csv.gz --models models --out .scratch/offline.json
.venv/bin/python -m riskgate.evaluation.closed_loop --runs data/raw/closed_loop-* --out .scratch/closed_loop.json
.venv/bin/python -m riskgate.evaluation.diagnose --out .scratch/diagnostics.json
.venv/bin/python -m riskgate.evaluation.rules_check --out .scratch/rules_check.json      # also needs validation.csv.gz
```
