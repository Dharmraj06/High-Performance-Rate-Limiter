# RiskGate: evaluation plan

Written and pushed before any training, validation or test data was recorded. The tag `agents-frozen-v1` marks this
state. Later deviations are listed at the end, with date and reason, and are repeated in the results.

## Questions

| | Hypothesis | Supported if |
|---|---|---|
| **H1** | The ML scorer detects **unseen** kinds of abuse (test B) better than tuned rules | On test B, the 95% interval of the difference in recall (ML − rules) is above zero, **and** ML's false-positive rate is at most 1 percentage point higher |
| **H2** | Better detection reduces the abuse that reaches the API | In the closed loop, ML admits fewer abusive requests than conventional limits **and** than rules: in all 3 seeds, with a pooled 95% interval that excludes zero, and with at most 0.5 percentage points more legitimate requests refused |
| **H3** | The added latency is small | At 50% of the maximum load, the adaptive gateway adds at most 1 ms to p50 and 5 ms to p99, compared with conventional limits (phase 6) |

"Not supported" is a result and will be reported as such. If rules are as good as ML, the report recommends rules.

## Data

One episode is one client address behaving in one way for 10 minutes. Splits never share an episode or a seed.

| Split | Seed | Legitimate | Abusive | Behaviours | Limits | Recorded |
|---|---:|---:|---:|---|---|---|
| Pilot | 101 | 150 | 50 | N1–N6, A1–A5 | none, and conventional | after `agents-frozen-v1` |
| Train | 11 | 900 | 300 | N1–N6, A1–A5 | conventional | after the limits are chosen |
| Validation | 12 | 600 | 200 | N1–N6, A1–A5 | conventional | after the limits are chosen |
| Test A | 13 | 600 | 200 | N1–N6, A1–A5, shifted ranges | conventional | **after `model-frozen-v1`** |
| Test B | 14 | 400 | 200 | **N7–N9, B1–B4 only** | conventional | **after `model-frozen-v1`** |
| Closed loop | 21, 22, 23 | 200 | 100 | all | each system | **after `model-frozen-v1`** |

- **Where:** standard GitHub-hosted runners (4 shared CPUs), at most 400 parallel clients per machine. A pilot on three
  of them passed every timing check at 400 clients.
- **Validity:** a recording counts only if the clock check passes before and after it, and there were no clock steps,
  lost requests, dropped events, Redis fallbacks or upstream errors, with latency p99 < 50 ms and generator lag p99
  < 100 ms. An invalid recording is repeated as a whole with the same seed. Repeats are reported.
- **Enforced in code** (`riskgate/evaluation/experiment.py`): recording stops if the agents differ from
  `agents-frozen-v1`. Test and closed-loop recordings also stop if models, features, policy or limits differ from
  `model-frozen-v1`.

## Procedure

1. **Conventional limits (E2).** From unlimited pilot traffic: the lowest rate, then the smallest capacity, that would
   refuse at most 0.5% of legitimate requests. The same for the login limit. All systems use these limits. Attack
   speeds are defined relative to the base rate and move with it.
2. **Candidates (E4).** Rules, Logistic Regression and XGBoost each get 30 random trials. The training split is divided
   into 5 folds by episode. A trial is judged by its recall at 1% legitimate episodes, over all folds together.
3. **Thresholds (E4).** On validation, through the real tier policy: THROTTLE is the lowest score at which at most 1% of
   legitimate episodes ever leave NORMAL; RESTRICT is the lowest at which none is restricted.
4. **Shipped model (E4).** Logistic Regression, unless XGBoost's recall on validation is at least 5 percentage points
   higher and the 95% interval of the difference excludes zero.
5. **Freeze.** Tag and push `model-frozen-v1`. Then record tests A and B and evaluate them **once**.
6. **Closed loop (E6).** The same clients meet conventional limits, rules and ML.

## Measures

- **Unit: the episode**, not the window or request. An abusive episode is *detected* if the client ever leaves NORMAL. A
  legitimate one that does is a *false positive*. Clients that never have 20 requests in 10 minutes count as not detected.
- **Offline:** recall, false-positive rate, precision, F1, PR-AUC; recall for each attack and false positives for each
  legitimate behaviour; precision if only 1% or 0.1% of clients were abusive. PR-AUC uses the *episode score*: the
  highest threshold at which the policy would still have tightened the client. Accuracy is not reported.
- **Closed loop:** abusive requests admitted, legitimate requests refused, time to THROTTLE **together with the share
  never detected**, legitimate clients tightened and how long.
- **Intervals:** 95% percentile bootstrap with 10,000 samples of whole episodes, separately for legitimate and abusive
  ones. Comparisons are paired by episode; in the closed loop, by client within each seed.
- If one feature alone exceeds 0.98 ROC-AUC, the report says that the task is easy.

## Known limits, stated in advance

- All traffic is generated, by the same author who chose the features and rules. Test B contains behaviours that were
  never used for training or tuning, but their code was known when the features were designed.
- An address is not a person. Attacks spread over many addresses are not detected by design.
- Results describe these controlled tests, not production traffic.
- Models trained on earlier simulated traffic exist (`models/`). They are replaced in E4 and play no part here.

## Additions and deviations

**31 December, before the first load test on GitHub (H3).** The plan left the method open:

- `riskgate/evaluation/load_test.py`: 1,000 client addresses, 48 connections, 64 gateway threads. *Maximum load* is the
  highest rate at which conventional limits answer every request with a p99 of at most 50 ms.
- Each system runs 3 times for 30 seconds at 50% and at 70% of the maximum, in shuffled order. The medians are compared.
- Three shared GitHub runners measure independently. **H3 is supported only if it holds on all three.** A machine counts
  if its clock check passes before and after.
- The base limit is raised so that all requests are admitted, and the risk service only observes. Otherwise refused
  requests, which are cheaper, would make the gateway look faster.
- The API behind the gateway is a minimal server (`benchmarks/loadTestUpstream.cpp`) instead of the existing
  `/unlimited`, whose 8 threads cannot serve the gateway's 64 connections.

**1 January 2027, after an audit.** The first published results left out two things this plan promises: the recommendation
(Questions) and how long legitimate clients were tightened (Measures). Both were added to [RESULTS.md](RESULTS.md). The
comparison with better rules there is an explanation made after the tests, not part of this plan.

**1 January 2027, frozen files.** Defects in the gateway and the risk service were repaired after all measurements. The tags
stay where they are and mark the measured version; the recorder refuses test recordings with the changed one.
