"""Recount main comparisons from the frozen clean export. Run from repo root."""
import gzip
import json
from collections import Counter

with gzip.open("data/experiments/063/corpus.jsonl.gz") as stream:
    repos = [json.loads(line)["files"] for line in stream]

print(len(repos), sum(map(bool, repos)))
print(Counter((f["lang"], f["author"]) for files in repos for f in files))
for smell in ("unused_import", "broad_catch"):
    for group in ("all", "marked_agent", "python", "ts", "positive_places", "python_places"):
        counts = Counter()
        for files in repos:
            sides = set()
            for f in files:
                if group in ("positive_places", "python_places"):
                    if group == "python_places" and f["lang"] != "python":
                        continue
                    if smell not in f["places"] or not f["places"][smell]:
                        continue
                elif group not in ("all", f["lang"], f["author"]):
                    continue
                total = f["ndir"] + f["nrole"]
                hits = sum(f[k][smell] for k in ("dir", "role") if smell in f[k])
                if not total or 0 < hits * 2 <= total:
                    continue
                side = "dirty" if hits else "clean"
                sides.add(side)
                counts[side] += 1
                counts[side + "_hits"] += smell in f["own"]
            counts["both"] += len(sides) == 2
            counts["dirty_repos"] += "dirty" in sides
        print(smell, group, dict(counts))
