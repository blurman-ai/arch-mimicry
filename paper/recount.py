"""PYTHONPATH=src:scripts python paper/recount.py tmp/049_mult/extract/rows.jsonl.gz

Use the existing extract from feat/049-dirt-multiplication-history.
"""
import gzip
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import smell_059_stats as stats


def language_tables():
    records = stats._load(Path("data/experiments/063/corpus.jsonl.gz"))
    groups = {"Python": {"py"}, "TypeScript": {"ts", "tsx"},
              "JavaScript": {"js", "jsx", "mjs", "cjs"}}
    rules = ("unused_import", "broad_catch", "empty_catch", "http_without_timeout",
             "non_null_assertion", "var_declaration", "loose_equality", "open_without_encoding")
    for language, suffixes in groups.items():
        rows = stats._rows([
            dict(r, files=[f for f in r["files"] if f["path"].split(".")[-1] in suffixes])
            for r in records
        ])
        for rule in rules:
            for subset in ("all", "opportunities"):
                items = rows[rule]
                if subset == "opportunities":
                    items = [r for r in items if r["places"] > 0]
                if not items:
                    continue
                cells = stats._cells(items)
                _, draws = stats._bootstrap(items, np.random.default_rng(stats.SEED),
                                             stats.BOOTSTRAP)
                yield dict(language=language, rule=rule, subset=subset, cells=cells,
                           adjusted=stats._adjusted(items), interval=stats._interval(draws),
                           valid=sum(v is not None for v in draws))


def chronology(path):
    """Match multiplication_049._chronology, then restrict to handlers and switchers."""
    histories = defaultdict(list)
    with gzip.open(path) as stream:
        for line in stream:
            row = json.loads(line)
            for kind, data in row["kinds"].items():
                for event in data["events"]:
                    env = event["env_same_file"]
                    if env["status"] == "ok":
                        key = row["repo_id"], event["path"], kind
                        histories[key].append((row["committed_at"], row["sha"],
                                               event["anchor_line"], env["dirty"] > 0,
                                               event["detector_dirty"]))
    totals = {name: dict(histories=0, hits=[0, 0], sites=[0, 0])
              for name in ("pooled", "handlers", "handlers_both_states")}
    for (_, _, kind), events in histories.items():
        events.sort()
        if events[0][3] or len({e[1] for e in events}) < 2:
            continue
        names = ["pooled"]
        if kind == "swallowed_error":
            names.append("handlers")
            if any(e[3] for e in events):
                names.append("handlers_both_states")
        for name in names:
            totals[name]["histories"] += 1
            for _, _, _, after, hit in events:
                totals[name]["sites"][after] += 1
                totals[name]["hits"][after] += int(hit)
    if totals["pooled"] != dict(histories=1060, hits=[558, 194], sites=[9618, 1539]):
        raise ValueError("Chronology does not reproduce the frozen pooled report")
    return totals


if __name__ == "__main__":
    source = Path(sys.argv[1])
    output = dict(extract_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                  chronology=chronology(source), estimates=list(language_tables()))
    Path(__file__).with_suffix(".json").write_text(json.dumps(output, indent=2) + "\n")
