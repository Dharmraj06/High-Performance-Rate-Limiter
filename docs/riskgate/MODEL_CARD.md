# Model card: RiskGate scorer

| | |
|---|---|
| **Model** | Logistic Regression on 15 standardised behavioural features; plain JSON coefficients, no pickle (`models/current`) |
| **Version** | Tag `model-frozen-v1`, 31 December 2026 |
| **Input** | One client's requests of the last 60 and 600 seconds; at least 20 requests. Never the address, User-Agent, raw path, time of day or current tier |
| **Output** | Score from 0 to 1. THROTTLE and RESTRICT at 0.544, each confirmed on two ticks |
| **Alternatives** | `models/rules` (three tuned conditions, `SCORER=rules`), `models/xgboost` (not shipped) |

**Intended use:** tightening the rate limit of suspicious clients for some minutes, in this demonstration system. **Not
intended** for blocking, for decisions about people, or for production traffic without new training and evaluation.

**Training data:** 1,200 generated clients (900 legitimate, 300 abusive), thresholds from 800 others. Behaviours N1–N6 and
A1–A5 only.

**Performance** ([RESULTS.md](RESULTS.md)):

| | Recall | False-positive rate |
|---|---:|---:|
| Known behaviours, shifted ranges | 98.5% | 2.2% |
| Unseen behaviours | 57.5% | 33.2% |

**Known failures**

- Tightens legitimate clients that receive many 404s, such as an outdated app with dead links (133 of 133).
- Tightens some partner systems that read the catalogue in order (13 of 100 with shifted ranges).
- Does not detect coupon guessing (0 of 50), and only 15 of 50 attackers that mix abuse with normal browsing.
- Detection of unseen abuse is not better than that of the rules. With one obvious condition more, rules catch 95% of it
  ([RESULTS.md](RESULTS.md#better-rules)); they are recommended for unknown kinds of abuse.
- **Recovery is slow.** The features look back 10 minutes, so a client that starts to behave well stays tightened for about
  that long. In one simulated case it took 650 s.
- If only 1% of clients were abusive, about two of three tightened clients would be legitimate, even for known
  behaviours.

**Safeguards:** no permanent bans; the conventional limits remain if the risk service or Redis fails. A tier is released
step by step after 30 s below the exit score, and expires 60 s after its last renewal. Renewal only ends when fewer than 20
requests are left in the 10-minute window, so neither means that a client is free after a minute.
