"""Lists the recordings of docs/riskgate/EVALUATION_PLAN.md as a GitHub Actions matrix.

    python3 -m riskgate.evaluation.jobs train

Large splits are divided into shards of at most 400 clients, one per machine.
"""

import argparse
import json

# part: (split, seed, shards, system)
PARTS = {
    "pilot": [("pilot", 101, 1, "passthrough"), ("pilot", 101, 1, "conventional")],
    "train": [("train", 11, 3, "conventional"), ("validation", 12, 2, "conventional")],
    "test": [("test_a", 13, 2, "conventional"), ("test_b", 14, 2, "conventional")],
    "closed_loop": [("closed_loop", seed, 1, system)
                    for seed in (21, 22, 23) for system in ("conventional", "rules", "ml")],
}


def jobs(part: str) -> list[dict]:
    return [{"name": f"{split}-{seed}-{system}-{index}", "split": split, "seed": seed, "shard": f"{index}/{shards}",
             "system": system}
            for split, seed, shards, system in PARTS[part] for index in range(shards)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("part", choices=PARTS)
    print(json.dumps(jobs(parser.parse_args().part)))
