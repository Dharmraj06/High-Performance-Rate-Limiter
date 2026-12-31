"""Compares conventional limits, rules and ML on the same clients (hypothesis H2).

    python -m riskgate.evaluation.closed_loop --runs data/raw/closed_loop-* --out results/closed_loop.json

Reads the runs recorded by riskgate.evaluation.experiment. Definitions:
docs/riskgate/EVALUATION_PLAN.md.
"""

import argparse
import gzip
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from riskgate.policy import Tier
from riskgate.training.episodes import bootstrap
from riskgate.traffic.manifest import ABUSIVE_AGENTS

SYSTEMS = ("conventional", "rules", "ml")
MAX_EXTRA_REFUSALS = 0.005


def _lines(path: Path):
    with gzip.open(path, "rt") as file:
        for line in file:
            yield json.loads(line)


def client_table(directory: Path) -> tuple[dict, pd.DataFrame]:
    """The summary of a run and one row per client."""
    summary = json.loads((directory / "summary.json").read_text())
    if not summary["valid"]:
        raise SystemExit(f"{directory} is not a valid recording")
    abusive = {label["rid"]: label["abusive"] for label in _lines(directory / "labels.jsonl.gz")}
    events = defaultdict(list)
    for event in _lines(directory / "events.jsonl.gz"):
        events[event["ip"]].append((int(event["ts"]) / 1000, abusive[event["rid"]], event["decision"] == "allow",
                                    Tier[event["tier"]] > Tier.NORMAL))
    rows = []
    for episode in json.loads((directory / "manifest.json").read_text())["episodes"]:
        log = sorted(events.get(episode["ip"], []), key=lambda e: e[0])
        tightened = [time for time, _, _, tight in log if tight]
        rows.append({
            # The same client has the same ID in every system.
            "episode": episode["id"], "agent": episode["agent"], "abusive": episode["agent"] in ABUSIVE_AGENTS,
            "abusive_sent": sum(bad for _, bad, _, _ in log),
            "abusive_admitted": sum(bad and allowed for _, bad, allowed, _ in log),
            "normal_sent": sum(not bad for _, bad, _, _ in log),
            "normal_refused": sum(not bad and not allowed for _, bad, allowed, _ in log),
            "tightened_after": tightened[0] - log[0][0] if tightened else np.nan,
            # From a request at a stricter tier until the client's next request
            "tightened_seconds": sum(after[0] - before[0] for before, after in zip(log, log[1:]) if before[3]),
        })
    return summary, pd.DataFrame(rows).sort_values("episode", ignore_index=True)


def describe(clients: pd.DataFrame) -> dict:
    bad, good = clients[clients["abusive"]], clients[~clients["abusive"]]

    def found(group: pd.DataFrame) -> dict:
        after = group["tightened_after"].dropna()
        return {"clients": len(group), "tightened": len(after),
                "median_seconds_to_tighten": float(after.median()) if len(after) else None,
                "abusive_sent": int(group["abusive_sent"].sum()),
                "abusive_admitted": int(group["abusive_admitted"].sum()),
                "normal_refused": int(group["normal_refused"].sum()), "normal_sent": int(group["normal_sent"].sum())}

    wrongly = good.loc[good["tightened_after"].notna(), "tightened_seconds"]
    return {
        "abusive_requests_sent": int(bad["abusive_sent"].sum()),
        "abusive_requests_admitted": int(bad["abusive_admitted"].sum()),
        "legitimate_refused_share": float(good["normal_refused"].sum() / good["normal_sent"].sum()),
        "abusive_clients_never_tightened": float(bad["tightened_after"].isna().mean()),
        "median_seconds_to_tighten": found(bad)["median_seconds_to_tighten"],
        "legitimate_clients_tightened": float(good["tightened_after"].notna().mean()),
        "median_seconds_tightened_wrongly": float(wrongly.median()) if len(wrongly) else None,
        "by_agent": {agent: found(group) for agent, group in clients.groupby("agent")},
    }


def compare(runs: dict[tuple[int, str], pd.DataFrame], other: str) -> dict:
    """ML against another system, paired by client."""
    seeds = sorted({seed for seed, _ in runs})
    admitted, refusals, per_seed = [], [], {}
    for seed in seeds:
        ml, base = runs[seed, "ml"], runs[seed, other]
        if ml["episode"].tolist() != base["episode"].tolist():
            raise SystemExit(f"Seed {seed}: the systems did not meet the same clients")
        bad = ml["abusive"].to_numpy()
        admitted.append(np.column_stack([ml["abusive_admitted"], base["abusive_admitted"]])[bad])
        refusals.append(np.column_stack([ml["normal_refused"], ml["normal_sent"], base["normal_refused"],
                                         base["normal_sent"]])[~bad])
        per_seed[seed] = float(1 - admitted[-1][:, 0].sum() / admitted[-1][:, 1].sum())

    def reduction(*means):
        total = sum(means)  # every seed has the same number of clients
        return 1 - total[:, 0] / total[:, 1]

    def extra(*means):
        total = sum(means)
        return total[:, 0] / total[:, 1] - total[:, 2] / total[:, 3]

    def point(statistic, groups):
        return float(statistic(*(g.mean(axis=0, keepdims=True) for g in groups))[0])

    result = {
        "reduction_of_admitted_abuse": {"value": point(reduction, admitted), "interval": bootstrap(admitted, reduction),
                                        "by_seed": per_seed},
        "extra_legitimate_refused_share": {"value": point(extra, refusals), "interval": bootstrap(refusals, extra)},
    }
    abuse = result["reduction_of_admitted_abuse"]
    result["better"] = (min(per_seed.values()) > 0 and abuse["interval"][0] > 0
                        and result["extra_legitimate_refused_share"]["value"] <= MAX_EXTRA_REFUSALS)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    runs, commits = {}, set()
    for directory in args.runs:
        summary, clients = client_table(directory)
        runs[summary["seed"], summary["system"]] = clients
        commits.add(summary["git_commit"])
    seeds = sorted({seed for seed, _ in runs})
    if set(runs) != {(seed, system) for seed in seeds for system in SYSTEMS} or len(runs) != len(args.runs):
        raise SystemExit("Every seed needs exactly one run of each system")

    report = {
        "git_commits": sorted(commits), "seeds": seeds,
        "systems": {system: describe(pd.concat([runs[seed, system] for seed in seeds])) for system in SYSTEMS},
        "ml_against": {other: compare(runs, other) for other in ("conventional", "rules")},
    }
    report["h2_supported"] = all(c["better"] for c in report["ml_against"].values())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1) + "\n")
    print(pd.DataFrame({name: {k: v for k, v in s.items() if k != "by_agent"}
                        for name, s in report["systems"].items()}).to_string())
    print(pd.DataFrame({name: {agent: f"{a['tightened']}/{a['clients']} {a['abusive_admitted']}"
                               for agent, a in s["by_agent"].items()}
                        for name, s in report["systems"].items()}).to_string())
    print(json.dumps(report["ml_against"], indent=1), f"\nH2 supported: {report['h2_supported']}")


if __name__ == "__main__":
    main()
