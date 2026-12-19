"""Probe: after the first direct agent marker in a repository, do unmarked commits
look like the marked agent commits or like the unmarked commits before the marker?

Exploratory, git only, no network, no LLM. Uses the cached pilot clones (one-year history).

For every repository with at least MIN commits in each group:
  U_pre  - unmarked (human_proxy role) commits before the first direct_agent commit
  M      - direct_agent commits
  U_post - unmarked commits after the first direct_agent commit
Per-commit features (log scale), all available from trees and messages of the blobless
clones without network: files changed, subject chars, body chars (trailers dropped),
minutes since the same author's previous commit (gap < 8 h). Line counts need blobs that
the clones do not hold, so they are not used. Override with PROBE_FEATURES=files,gap,...
Nearest-centroid within the repository, trained on U_pre vs M (standardised on the pair):
  share of U_post classified agent-like, against the false-positive rate of
  leave-one-out U_pre and the recall of leave-one-out M.

Placebo: PROBE_PLACEBO=1 puts a pseudo-event in the middle of U_pre (early half vs late
half). A real adoption effect should be much larger than the placebo shift.

Usage: PYTHONPATH=src python scripts/unmarked_after_adoption_probe.py [--min 5]
"""
from __future__ import annotations

import argparse
import math
import statistics
import subprocess
from pathlib import Path

from archmimicry.attribution import AttributionClassifier, role_for_kind
from archmimicry.config import load_config
from archmimicry.git_ops import log_commits

import os
FEATURES = tuple(os.environ.get("PROBE_FEATURES", "files,subj,body,gap").split(","))


def numstat(repo: Path) -> dict[str, tuple[int, int]]:
    """Files changed per commit from trees (name-only); added lines are not available."""
    out = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "log", "--no-merges", "--no-renames", "--name-only", "--format=@@%H"],
        cwd=repo, capture_output=True, text=True, timeout=600,
        env={"GIT_NO_LAZY_FETCH": "1", "PATH": "/usr/bin:/bin"},
    ).stdout
    res: dict[str, tuple[int, int]] = {}
    sha, added, files = None, 0, 0
    for line in out.splitlines():
        if line.startswith("@@"):
            if sha:
                res[sha] = (added, files)
            sha, added, files = line[2:], 0, 0
        elif line.strip():
            files += 1
    if sha:
        res[sha] = (added, files)
    return res


def body_chars(msg: str) -> int:
    lines = msg.strip().splitlines()[1:]
    lines = [l for l in lines if not (":" in l and l.split(":", 1)[0].replace("-", "").isalpha()
                                      and len(l.split(":", 1)[0]) < 30)]
    return len("".join(lines).strip())


def vec(row: dict) -> list[float]:
    return [math.log1p(row[f]) if row[f] is not None else float("nan") for f in FEATURES]


def nearest_centroid(train_a: list[list[float]], train_b: list[list[float]], x: list[float]) -> bool:
    """True if x is closer to b (agent) than to a, standardised per feature, NaN features skipped."""
    da = db = 0.0
    for i in range(len(FEATURES)):
        col = [v[i] for v in train_a + train_b if not math.isnan(v[i])]
        if len(col) < 4 or math.isnan(x[i]):
            continue
        sd = statistics.pstdev(col) or 1.0
        ca = [v[i] for v in train_a if not math.isnan(v[i])]
        cb = [v[i] for v in train_b if not math.isnan(v[i])]
        if not ca or not cb:
            continue
        da += ((x[i] - statistics.median(ca)) / sd) ** 2
        db += ((x[i] - statistics.median(cb)) / sd) ** 2
    return db < da


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="configs/pilot.yaml")
    ap.add_argument("--cache", default="data/cache/repos")
    ap.add_argument("--min", type=int, default=5)
    args = ap.parse_args()
    cfg = load_config(Path(args.config))
    clf = AttributionClassifier(cfg.attribution)
    human_kind = "no_agent_marker"

    totals = {"repos": 0, "eligible": 0}
    agg = {"fp": [0, 0], "recall": [0, 0], "post": [0, 0]}
    per_repo = []
    medians = {g: {f: [] for f in FEATURES} for g in ("U_pre", "M", "U_post")}
    same_author_post = [0, 0]
    for repo in sorted(Path(args.cache).iterdir()):
        if not (repo / ".git").exists() and not (repo / "HEAD").exists():
            continue
        totals["repos"] += 1
        try:
            commits = [c for c in log_commits(repo, 600) if len(c.parents) == 1]
            stats = numstat(repo)
        except Exception:
            continue
        commits.sort(key=lambda c: c.timestamp)
        rows, last_by_author = [], {}
        for c in commits:
            kind = clf.classify(c).kind.value
            try:
                role = role_for_kind(kind, human_kind)
            except ValueError:
                role = "automation"
            added, files = stats.get(c.sha, (0, 0))
            prev = last_by_author.get(c.author_email)
            gap_min = (c.timestamp - prev) / 60 if prev else None
            last_by_author[c.author_email] = c.timestamp
            gap = gap_min if gap_min is not None and gap_min < 480 else None
            subj = len(c.body.strip().splitlines()[0]) if c.body.strip() else 0
            rows.append({"t": c.timestamp, "role": role, "author": c.author_email,
                         "files": files, "subj": subj, "body": body_chars(c.body), "gap": gap})
        agent = [r for r in rows if r["role"] == "direct_agent"]
        if not agent:
            continue
        t0 = agent[0]["t"]
        groups = {
            "U_pre": [r for r in rows if r["role"] == "human_proxy" and r["t"] < t0],
            "M": agent,
            "U_post": [r for r in rows if r["role"] == "human_proxy" and r["t"] > t0],
        }
        if os.environ.get("PROBE_PLACEBO"):
            # pseudo-event in the middle of the pre-marker period: early half vs late half
            pre = groups["U_pre"]
            half = len(pre) // 2
            groups = {"U_pre": pre[:half], "M": agent, "U_post": pre[half:]}
        if min(len(g) for g in groups.values()) < args.min:
            continue
        totals["eligible"] += 1
        for g, rs in groups.items():
            for f in FEATURES:
                vals = [r[f] for r in rs if r[f] is not None]
                if vals:
                    medians[g][f].append(statistics.median(vals))
        A = [vec(r) for r in groups["U_pre"]]
        B = [vec(r) for r in groups["M"]]
        fp = sum(nearest_centroid(A[:i] + A[i + 1:], B, A[i]) for i in range(len(A)))
        rc = sum(nearest_centroid(A, B[:i] + B[i + 1:], B[i]) for i in range(len(B)))
        post = sum(nearest_centroid(A, B, vec(r)) for r in groups["U_post"])
        agg["fp"][0] += fp; agg["fp"][1] += len(A)
        agg["recall"][0] += rc; agg["recall"][1] += len(B)
        agg["post"][0] += post; agg["post"][1] += len(groups["U_post"])
        pre_authors = {r["author"] for r in groups["U_pre"]}
        same_author_post[0] += sum(r["author"] in pre_authors for r in groups["U_post"])
        same_author_post[1] += len(groups["U_post"])
        per_repo.append((repo.name, len(A), len(B), len(groups["U_post"]),
                         fp / len(A), rc / len(B), post / len(groups["U_post"])))

    print(f"repos scanned {totals['repos']}, eligible (>= {args.min} in U_pre, M, U_post): {totals['eligible']}")
    print("\nmedian of per-repo medians")
    print(f"  {'group':7s}" + "".join(f"{f:>10s}" for f in FEATURES))
    for g in ("U_pre", "M", "U_post"):
        print(f"  {g:7s}" + "".join(
            f"{statistics.median(medians[g][f]) if medians[g][f] else float('nan'):10.1f}" for f in FEATURES))
    print("\nnearest-centroid, pooled over eligible repos")
    for k, label in (("fp", "U_pre classified agent-like (false positive, LOO)"),
                     ("recall", "M classified agent-like (recall, LOO)"),
                     ("post", "U_post classified agent-like")):
        a, n = agg[k]
        print(f"  {label:50s} {a:5d}/{n:<5d} = {a / n if n else float('nan'):.2f}")
    a, n = same_author_post
    print(f"\nU_post commits by an author already active in U_pre: {a}/{n}")
    fp, rc, post = (agg[k][0] / agg[k][1] for k in ("fp", "recall", "post"))
    if rc - fp > 0.05:
        pi = (post - fp) / (rc - fp)
        print(f"mixture estimate of agent share in U_post: (post - fp) / (recall - fp) = {pi:.2f}")
    print("\nper repo: name, n_pre, n_M, n_post, fp, recall, post")
    for row in per_repo:
        print("  %s %d %d %d %.2f %.2f %.2f" % row)


if __name__ == "__main__":
    main()
