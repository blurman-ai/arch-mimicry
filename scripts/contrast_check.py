"""Quick robustness check of the pilot contrast from the frozen export.

Reads data/catalog/exports/commit_samples.csv and prints:
  1. cross-kind matrix: dirty/clean rate ratio for every (context kind, outcome kind) pair;
  2. median added own lines in dirty vs clean commits (size confound);
  3. agent/human ratio of rate ratios with a repository-cluster bootstrap CI.

No network, no LLM, no clones. Usage:
  python scripts/contrast_check.py [path/to/commit_samples.csv] [--boot 1000] [--seed 1]
"""
from __future__ import annotations

import argparse
import csv
import random
import statistics
from collections import defaultdict

KINDS = (
    ("swallowed_error", "new_swallowed"),
    ("deep_if", "new_deep_if"),
    ("dep_cycle", "new_cycle_imports"),
)
ROLES = ("direct_agent", "inferred_agent", "human_proxy")


def rate(rows: list[dict], outcome: str) -> float | None:
    lines = sum(int(r["added_own_lines"]) for r in rows)
    if lines == 0:
        return None
    return 1000.0 * sum(int(r[outcome]) for r in rows) / lines


def ratio(rows: list[dict], context: str, outcome: str) -> float | None:
    dirty = rate([r for r in rows if r["local_" + context] == "1"], outcome)
    clean = rate([r for r in rows if r["local_" + context] == "0"], outcome)
    if dirty is None or clean is None or clean == 0:
        return None
    return dirty / clean


def fmt(x: float | None) -> str:
    return "   n/a" if x is None else f"{x:6.1f}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", nargs="?", default="data/catalog/exports/commit_samples.csv")
    ap.add_argument("--boot", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()
    rows = list(csv.DictReader(open(args.csv, encoding="utf-8")))

    print("1. dirty/clean rate ratio; rows = context kind, columns = outcome kind")
    print("   " + " " * 26 + "".join(f"{k[:8]:>9}" for k, _ in KINDS))
    for role in ROLES:
        rs = [r for r in rows if r["attribution_role"] == role]
        print(f"  {role}")
        for ctx, _ in KINDS:
            cells = "".join(f"   {fmt(ratio(rs, ctx, oc))}" for _, oc in KINDS)
            print(f"    ctx {ctx:20s}{cells}")

    print("\n2. median added own lines per commit, dirty vs clean")
    for role in ROLES:
        rs = [r for r in rows if r["attribution_role"] == role]
        for ctx, _ in KINDS:
            d = [int(r["added_own_lines"]) for r in rs if r["local_" + ctx] == "1"]
            c = [int(r["added_own_lines"]) for r in rs if r["local_" + ctx] == "0"]
            print(f"  {role:15s} {ctx:16s} dirty {statistics.median(d):7.1f}  clean {statistics.median(c):7.1f}")

    print("\n3. agent/human ratio of rate ratios, repository-cluster bootstrap")
    by_repo: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_repo[r["repo_id"]].append(r)
    repos = sorted(by_repo)
    rng = random.Random(args.seed)

    def ror(sample: list[str], ctx: str, oc: str) -> float | None:
        rs = [r for rid in sample for r in by_repo[rid]]
        a = ratio([r for r in rs if r["attribution_role"] == "direct_agent"], ctx, oc)
        h = ratio([r for r in rs if r["attribution_role"] == "human_proxy"], ctx, oc)
        if a is None or h is None or h == 0:
            return None
        return a / h

    for ctx, oc in KINDS:
        point = ror(repos, ctx, oc)
        boot = []
        undefined = 0
        for _ in range(args.boot):
            v = ror([rng.choice(repos) for _ in repos], ctx, oc)
            if v is None or v == 0:
                undefined += 1
            else:
                boot.append(v)
        boot.sort()
        n = len(boot)
        lo, hi = boot[int(0.025 * n)], boot[int(0.975 * n) - 1]
        print(f"  {ctx:16s} point {fmt(point)}  CI95 [{lo:.2f}, {hi:.2f}]  undefined resamples {undefined}/{args.boot}")


if __name__ == "__main__":
    main()
