# Data

| Path | In Git | Content |
|---|---|---|
| `manifests/PART.json` | yes | For every recording: seed, clients, requests, limits, code version, timing, checksums, GitHub Actions run |
| `raw/NAME/` | no | `events.jsonl.gz` (what the gateway published), `labels.jsonl.gz` (ground truth), `manifest.json` (clients), `summary.json` (validity checks) |
| `features/SPLIT.csv.gz` | no | One row per client and two-second tick, built from `raw/` by `make train` |

All traffic is generated; there is no personal data. The design is described in `docs/riskgate/EVALUATION_PLAN.md`.

**Getting the recordings:** they are attached to the release
[`riskgate-v1.0`](https://github.com/Dharmraj06/High-Performance-Rate-Limiter/releases/tag/riskgate-v1.0) (121 MB). This
downloads them into `raw/` and checks them. After that, `make train` gives the committed models again.

```bash
scripts/fetch_data.sh
```

The archive also holds `raw/bootstrap`, simulated traffic for an early model that is no longer used.

**Making new recordings:** start the workflow *Record* on GitHub (`.github/workflows/record.yml`) for one part (`pilot`, `train`,
`test` or `closed_loop`), then:

```bash
gh run download RUN_ID --dir .scratch/download
.venv/bin/python -m riskgate.evaluation.collect --part train --download .scratch/download --run-url URL
```

GitHub deletes these copies after 14 days. A new recording uses the same clients with the same seeds and is close to the
original, but not identical, because the clients react to real response times.
