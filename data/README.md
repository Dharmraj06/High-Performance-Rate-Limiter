# Data

| Path | In Git | Content |
|---|---|---|
| `manifests/PART.json` | yes | For every recording: seed, clients, requests, limits, code version, timing, checksums, GitHub Actions run |
| `raw/NAME/` | no | `events.jsonl.gz` (what the gateway published), `labels.jsonl.gz` (ground truth), `manifest.json` (clients), `summary.json` (validity checks) |
| `features/SPLIT.csv.gz` | no | One row per client and two-second tick, built from `raw/` by `make train` |

All traffic is generated; there is no personal data. The design is described in `docs/riskgate/EVALUATION_PLAN.md`.

**Recording:** start the workflow *Record* on GitHub (`.github/workflows/record.yml`) for one part (`pilot`, `train`,
`test` or `closed_loop`), then:

```bash
gh run download RUN_ID --dir .scratch/download
.venv/bin/python -m riskgate.evaluation.collect --part train --download .scratch/download --run-url URL
```

GitHub keeps the recordings for 14 days. A new recording uses the same clients with the same seeds and is close to the
original, but not identical, because the clients react to real response times.
