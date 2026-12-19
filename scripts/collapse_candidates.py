"""Cheap architectural-collapse candidate signals over the frozen #001 pilot.

Reads the 85 accepted repositories from repos.csv, their read-only clones in the
main worktree cache, and screen_bundle measurements from catalog.sqlite. Computes
only git/tree/message signals (no LLM), scores repositories within language,
selects top candidates and 1:1 matched contrasts on agent intensity, size and age.

Usage:
  PYTHONPATH=src python scripts/collapse_candidates.py \
    --cache /home/localadm/projects/arch-mimicry/data/cache/repos \
    --exports /home/localadm/projects/arch-mimicry/data/catalog/exports \
    --db /home/localadm/projects/arch-mimicry/data/catalog/catalog.sqlite \
    --out tmp/collapse_signals_2026-12-19.json \
    --csv tmp/collapse_signals_2026-12-19.csv \
    [--fetch-issues --issues-cache tmp/collapse_issues_2026-12-19.json]

The script never writes to the cache; git runs read-only with hooks disabled and
lazy fetching disabled. All commit dates are read from the shallow clones.
History is pinned to the frozen ``head_sha`` from repos.csv: background refresh
may fast-forward a clone after the catalog export, and an unpinned ``git log
HEAD`` would silently change the measured window.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sqlite3
import subprocess
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from archmimicry.attribution import AttributionClassifier
from archmimicry.config import load_config
from archmimicry.git_ops import GitCommit
from archmimicry.owncode import LANG_EXTENSIONS, Category, classify_file

CUTOFF = datetime(2026, 12, 18, 18, 0, tzinfo=timezone.utc)
FROZEN_DATE = "2026-12-19"
QUOTAS = {"ts_js": 12, "python": 12, "cpp": 2}
GIT_ENV = {
    **os.environ,
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_LFS_SKIP_SMUDGE": "1",
}
REVERT_RE = re.compile(r"(?i)^revert\b|this reverts commit")
FIX_RE = re.compile(r"(?i)^(?:fix|fixes|fixed|bugfix|hotfix)(?:\([^)]*\))?!?(?::|\s|$)")
CONV_RE = re.compile(
    r"(?i)^(feat|fix|refactor|chore|docs|test|perf|style|build|ci|revert)"
    r"(?:\([^)]*\))?!?(?::|\s|$)"
)
TASK_KW_RE = re.compile(
    r"(?i)\b(?:rewrite|rewriting|rewritten|unmaintainable|starting over|"
    r"technical debt|tech debt)\b"
)
STRONG_KW_RE = re.compile(
    r"(?i)(?:\bunmaintainable\b|\bstarting over\b|"
    r"\bstart(?:ing)?\s+(?:the\s+)?(?:project|codebase|app)\s+over\b|"
    r"\btechnical debt\b|\btech debt\b|\bspaghetti\b|\btangled\b|"
    r"\bbeyond repair\b|\bclean slate\b|"
    r"\b(?:complete|full|total|from[- ]scratch|architectural|massive|huge|big)\s+rewrite\b|"
    r"\brewrite\s+(?:the\s+)?(?:whole|entire|all|everything|codebase|project|app|architecture)\b|"
    r"\brewriting\s+(?:the\s+)?(?:whole|entire|codebase|project|app)\b|"
    r"\brewrite\b[^\n]{0,60}\bfrom scratch\b|\bfrom scratch\b[^\n]{0,60}\brewrite\b|"
    r"\brip out\b|\barchitectural collapse\b|\brewrite (?:everything|all)\b)"
)
WEAK_KW_RE = re.compile(
    r"(?i)\b(?:deprecat\w*|legacy|refactor\w*|migrat\w*|regression|hotfix|broken)\b"
)
ISSUE_URL = "https://api.github.com/repos/{full_name}/issues?state=all&per_page=100&sort=created&direction=desc"


def git(repo_dir: Path, args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo_dir), "-c", "core.hooksPath=/dev/null", *args],
        capture_output=True, text=True, env=GIT_ENV,
    )


def parse_log(repo_dir: Path, rev: str) -> list[dict]:
    fmt = "%x1e%H%x1f%P%x1f%ct%x1f%cI%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%B%x1d"
    proc = git(repo_dir, ["log", rev, f"--format={fmt}", "--name-status", "--no-renames"])
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-500:])
    commits: list[dict] = []
    for record in proc.stdout.split("\x1e"):
        if not record.strip():
            continue
        if "\x1d" not in record:
            raise RuntimeError("log record has no field separator")
        header, tail = record.split("\x1d", 1)
        parts = header.split("\x1f")
        if len(parts) < 9:
            raise RuntimeError(f"log record has {len(parts)} fields")
        sha, parents_s, ts_s, date_s, an, ae, cn, ce = parts[:8]
        body = "\x1f".join(parts[8:])
        changes: list[tuple[str, str]] = []
        for line in tail.splitlines():
            line = line.strip()
            if not line:
                continue
            cols = line.split("\t")
            if len(cols) >= 2 and cols[0] in ("A", "M", "D", "T", "U", "X"):
                changes.append((cols[0], cols[1]))
            elif len(cols) >= 3 and cols[0].startswith(("R", "C")):
                changes.append((cols[0][0], cols[2]))
        commits.append({
            "sha": sha, "parents": parents_s.split(), "ts": int(ts_s), "date": date_s,
            "an": an, "ae": ae, "cn": cn, "ce": ce, "body": body, "changes": changes,
        })
    commits.sort(key=lambda c: (c["ts"], c["sha"]))
    return commits


def shallow_shas(repo_dir: Path) -> set[str]:
    proc = git(repo_dir, ["rev-parse", "--git-path", "shallow"])
    if proc.returncode != 0:
        return set()
    rel = proc.stdout.strip()
    path = Path(rel) if os.path.isabs(rel) else repo_dir / rel
    if not path.exists():
        return set()
    return set(path.read_text().split())


def classify_roles(nonmerge: list[dict], cfg) -> tuple[dict[str, str], dict[str, int]]:
    classifier = AttributionClassifier(cfg.attribution)
    roles: dict[str, str] = {}
    counts = {"direct": 0, "inferred": 0, "non_ai": 0, "unmarked": 0}
    for c in nonmerge:
        commit = GitCommit(c["sha"], tuple(c["parents"]), c["ts"], c["an"], c["ae"], c["body"])
        result = classifier.classify(commit)
        if result.is_direct_agent:
            kind = "direct"
        elif result.is_inferred_agent:
            kind = "inferred"
        elif result.is_non_ai_automation:
            kind = "non_ai"
        else:
            kind = "unmarked"
        roles[c["sha"]] = kind
        counts[kind] += 1
    return roles, counts


def make_own_filter(lang_group: str, full_name: str, cfg):
    exts = set(LANG_EXTENSIONS[lang_group])

    def is_own(path: str) -> bool:
        if PurePosixPath(path).suffix.lower() not in exts:
            return False
        return classify_file(cfg, full_name, path).category == Category.OWN.value

    return is_own


def own_count_at(repo_dir: Path, rev: str, is_own) -> int:
    proc = git(repo_dir, ["ls-tree", "-r", "--name-only", rev])
    if proc.returncode != 0:
        raise RuntimeError(f"ls-tree failed for {rev}: {proc.stderr[-200:]}")
    return sum(1 for line in proc.stdout.splitlines() if line and is_own(line))


def deletion_metrics(repo_dir: Path, deletion_events: list[dict], is_own) -> dict:
    if not deletion_events:
        return {
            "max_del": None, "deletion_share": 0.0, "unmatched_deleted": 0,
            "deletion_events": 0,
        }
    best = None
    for c, dels, adds in deletion_events:
        del_b = Counter(PurePosixPath(p).name for p in dels)
        add_b = Counter(PurePosixPath(p).name for p in adds)
        rename_like = sum(min(del_b[b], add_b[b]) for b in del_b)
        unmatched = len(dels) - rename_like
        key = (unmatched, len(dels), c["sha"])
        if best is None or key > best[0]:
            best = (key, c, dels, adds, rename_like, unmatched)
    _, c, dels, adds, rename_like, unmatched = best
    before = own_count_at(repo_dir, c["parents"][0], is_own) if c["parents"] else 0
    if before == 0:
        raise RuntimeError(f"no own files before deletion commit {c['sha']}")
    subject = c["body"].splitlines()[0].strip() if c["body"].splitlines() else ""
    return {
        "max_del": {
            "sha": c["sha"], "date": c["date"][:10], "deleted": len(dels),
            "added": len(adds), "rename_like_basename": rename_like,
            "unmatched_deleted": unmatched, "own_files_before": before,
            "share": unmatched / before, "subject": subject[:140],
        },
        "deletion_share": unmatched / before,
        "unmatched_deleted": unmatched,
        "deletion_events": len(deletion_events),
    }


def snapshot_at(repo_dir: Path, sha: str, is_own) -> dict | None:
    proc = git(repo_dir, ["ls-tree", "-r", "--name-only", sha])
    if proc.returncode != 0:
        return None
    paths = [p for p in proc.stdout.splitlines() if p]
    own = [p for p in paths if is_own(p)]
    if not own:
        return None
    top = Counter(p.split("/", 1)[0] if "/" in p else "." for p in own)
    n = len(own)
    return {
        "sha": sha[:12], "own_files": n, "top_dirs": len(top),
        "hhi_top": sum((v / n) ** 2 for v in top.values()),
        "largest_top_share": max(top.values()) / n,
        "largest_top": top.most_common(1)[0][0],
    }


def concentration_metrics(repo_dir: Path, commits: list[dict], is_own, head_sha: str) -> dict:
    first_idx = 0
    first_snap = None
    for i, c in enumerate(commits):
        snap = snapshot_at(repo_dir, c["sha"], is_own)
        if snap is not None:
            first_idx, first_snap = i, snap
            break
    if first_snap is None:
        raise RuntimeError(f"no own files in any snapshot for {repo_dir}")
    mid_idx = first_idx + (len(commits) - 1 - first_idx) // 2
    mid_snap = snapshot_at(repo_dir, commits[mid_idx]["sha"], is_own)
    head_snap = snapshot_at(repo_dir, head_sha, is_own)
    if mid_snap is None or head_snap is None:
        raise RuntimeError(f"empty snapshot for {repo_dir}")
    delta = head_snap["hhi_top"] - first_snap["hhi_top"]
    return {
        "first": first_snap, "mid": mid_snap, "head": head_snap,
        "delta_hhi_top": delta,
        "head_own_files_path": head_snap["own_files"],
    }


def activity_metrics(code_commits: list[dict]) -> dict:
    ts = sorted(c["ts"] for c in code_commits)
    if not ts:
        raise RuntimeError("no own-code commits in window")
    peak30 = 0
    peak_end = 0
    left = 0
    for right, t in enumerate(ts):
        while ts[left] < t - 30 * 86400:
            left += 1
        count = right - left + 1
        if count > peak30:
            peak30, peak_end = count, t
    cutoff_ts = int(CUTOFF.timestamp())
    last30 = sum(1 for t in ts if cutoff_ts - 30 * 86400 <= t < cutoff_ts)
    prev30 = sum(1 for t in ts if cutoff_ts - 60 * 86400 <= t < cutoff_ts - 30 * 86400)
    drop = 1.0 - last30 / peak30
    weighted = drop * min(1.0, peak30 / 20.0)
    return {
        "peak30": peak30, "last30": last30, "prev30": prev30,
        "peak_end": datetime.fromtimestamp(peak_end, tz=timezone.utc).strftime("%Y-%m-%d"),
        "activity_drop": drop, "activity_drop_weighted": weighted,
    }


def rework_metrics(dev_events: list[tuple[dict, list]], code_commits: list[dict]) -> dict:
    fix_count = revert_count = 0
    fix_events: list[tuple[dict, list]] = []
    for c, own_changes in dev_events:
        if not own_changes:
            continue
        lines = c["body"].splitlines()
        subject = lines[0].strip() if lines else ""
        if REVERT_RE.search(subject) or "this reverts commit" in c["body"].lower():
            revert_count += 1
        if FIX_RE.search(subject):
            fix_count += 1
            fix_events.append((c, own_changes))
    last_fix_ts: dict[str, int] = {}
    revisit = 0
    for c, own_changes in fix_events:
        files = sorted({p for st, p in own_changes if st in ("A", "M")})
        if any(p in last_fix_ts and c["ts"] - last_fix_ts[p] <= 14 * 86400 for p in files):
            revisit += 1
        for p in files:
            last_fix_ts[p] = c["ts"]
    return {
        "fix_count": fix_count, "revert_count": revert_count,
        "repeat_fix_count": revisit,
        "repeat_fix_share": (revisit / fix_count) if fix_count else None,
        "cascade_rate": revisit / (fix_count + 1),
        "revert_rate": revert_count / (len(code_commits) + 1),
    }


def old_code_metrics(dev_events: list[tuple[dict, list]]) -> dict:
    events: list[tuple[int, int]] = []
    new_touches = old_touches = del_touches = 0
    for _, own_changes in dev_events:
        old_n = sum(1 for st, _ in own_changes if st == "M")
        new_n = sum(1 for st, _ in own_changes if st == "A")
        del_n = sum(1 for st, _ in own_changes if st == "D")
        new_touches += new_n
        old_touches += old_n
        del_touches += del_n
        if old_n + new_n > 0:
            events.append((old_n, new_n))
    if len(events) < 2:
        raise RuntimeError("fewer than 2 own-code edit commits")

    def smoothed(seg: list[tuple[int, int]]) -> float:
        old = sum(x[0] for x in seg)
        new = sum(x[1] for x in seg)
        return (old + 1) / (old + new + 2)

    mid = len(events) // 2
    first, second = events[:mid], events[mid:]
    level = (old_touches + 1) / (old_touches + new_touches + 2)
    return {
        "old_touches": old_touches, "new_touches": new_touches,
        "del_touches": del_touches, "edit_commits": len(events),
        "old_share_all": old_touches / (old_touches + new_touches),
        "old_level_smoothed": level,
        "old_share_first": smoothed(first), "old_share_second": smoothed(second),
        "old_share_delta_smoothed": smoothed(second) - smoothed(first),
    }


def collect_repo(meta: dict, cfg) -> dict:
    repo_id = meta["id"]
    repo_dir = Path(meta["_cache_dir"]) / repo_id
    full_name = meta["full_name"]
    lang = meta["lang_group"]
    is_own = make_own_filter(lang, full_name, cfg)
    frozen_head = meta.get("head_sha")
    if not frozen_head:
        raise RuntimeError(f"frozen head_sha missing in repos.csv for {full_name}")
    commits = parse_log(repo_dir, frozen_head)
    boundaries = shallow_shas(repo_dir)
    nonmerge = [c for c in commits if len(c["parents"]) <= 1]
    roles, role_counts = classify_roles(nonmerge, cfg)
    dev = [c for c in nonmerge if roles[c["sha"]] != "non_ai"]
    dev_events: list[tuple[dict, list]] = []
    for c in dev:
        if c["sha"] in boundaries:
            own = []
        else:
            own = [(st, p) for st, p in c["changes"] if is_own(p)]
        dev_events.append((c, own))
    code_commits = [c for c, own in dev_events if own]
    code_events = [(c, own) for c, own in dev_events if own]

    touches: Counter[str] = Counter()
    deletion_events: list[dict] = []
    strong_hits: list[dict] = []
    task_hits: list[dict] = []
    weak_commit_count = 0
    for c, own in dev_events:
        for st, path in own:
            if st in ("A", "M"):
                touches[path] += 1
        dels = [p for st, p in own if st == "D"]
        adds = [p for st, p in own if st == "A"]
        if dels:
            deletion_events.append((c, dels, adds))
        lines = c["body"].splitlines()
        subject = lines[0].strip() if lines else ""
        match = STRONG_KW_RE.search(c["body"])
        if match:
            strong_hits.append({
                "sha": c["sha"][:12], "date": c["date"][:10],
                "match": match.group(0).strip()[:80], "subject": subject[:140],
            })
        match = TASK_KW_RE.search(c["body"])
        if match:
            task_hits.append({
                "sha": c["sha"][:12], "date": c["date"][:10],
                "match": match.group(0).lower(), "subject": subject[:140],
            })
        if WEAK_KW_RE.search(c["body"]):
            weak_commit_count += 1

    total_touches = sum(touches.values())
    top10 = sorted(touches.values(), reverse=True)
    k10 = max(1, math.ceil(len(top10) * 0.10)) if top10 else 0
    top10_share = sum(top10[:k10]) / total_touches if total_touches else None
    multi_touch_share = sum(1 for v in touches.values() if v >= 3) / len(touches) if touches else None
    old = old_code_metrics(dev_events)
    rework = rework_metrics(dev_events, code_commits)
    deletion = deletion_metrics(repo_dir, deletion_events, is_own)
    activity = activity_metrics(code_commits)
    concentration = concentration_metrics(repo_dir, commits, is_own, frozen_head)
    subject_lines = [c["body"].splitlines()[0].strip() if c["body"].splitlines() else "" for c in dev]
    conv = Counter()
    for subject in subject_lines:
        m = CONV_RE.search(subject)
        if m:
            conv[m.group(1).lower()] += 1
    windows = [c["date"] for c in commits]
    return {
        "id": repo_id, "full_name": full_name, "lang_group": lang, "cohort": meta["cohort"],
        "created_at": meta["created_at"], "pushed_at": meta["pushed_at"],
        "size_kb": int(meta["size_kb"]), "stars": int(meta["stars"]),
        "direct_agent_commits": int(meta["direct_agent_commits"]),
        "inferred_agent_commits": int(meta["inferred_agent_commits"]),
        "non_ai_commits": int(meta["non_ai_automation_commits"]),
        "own_loc": int(meta["own_loc"]), "own_files_bundle": int(meta["own_files"]),
        "head_sha": frozen_head,
        "commits_log": len(commits), "nonmerge_log": len(nonmerge),
        "shallow_boundaries": len(boundaries),
        "first_commit": min(windows), "last_commit": max(windows),
        "role_counts": role_counts, "code_commits": len(code_commits),
        "deletion_events": deletion["deletion_events"],
        "max_del": deletion["max_del"],
        "deletion_share": deletion["deletion_share"],
        "unmatched_deleted": deletion["unmatched_deleted"],
        "top10_touch_share": top10_share, "multi_touch_share": multi_touch_share,
        "strong_hits": strong_hits[:20], "strong_count": len(strong_hits),
        "task_hits": task_hits[:20], "task_count": len(task_hits),
        "weak_commit_count": weak_commit_count,
        "conv_counts": dict(conv),
        **old, **rework, **activity,
        "snapshots": concentration,
        "delta_hhi_top": concentration["delta_hhi_top"],
        "head_own_files_path": concentration["head_own_files_path"],
    }


def pct_rank(values: dict[int, float]) -> dict[int, float]:
    ordered = sorted(values.items(), key=lambda kv: (kv[1], kv[0]))
    n = len(ordered)
    if n == 1:
        return {ordered[0][0]: 0.5}
    ranks: dict[int, float] = {}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and ordered[j + 1][1] == ordered[i][1]:
            j += 1
        avg_pos = (i + j) / 2.0
        for k in range(i, j + 1):
            ranks[ordered[k][0]] = avg_pos / (n - 1)
        i = j + 1
    return ranks


def score_repos(repos: list[dict]) -> None:
    for lang in sorted({r["lang_group"] for r in repos}):
        sub = [r for r in repos if r["lang_group"] == lang]
        ids = [r["id"] for r in sub]
        by_id = {r["id"]: r for r in sub}
        p_cascade = pct_rank({i: by_id[i]["cascade_rate"] for i in ids})
        p_revert = pct_rank({i: by_id[i]["revert_rate"] for i in ids})
        p_old_level = pct_rank({i: by_id[i]["old_level_smoothed"] for i in ids})
        p_old_delta = pct_rank({i: by_id[i]["old_share_delta_smoothed"] for i in ids})
        p_del_share = pct_rank({i: by_id[i]["deletion_share"] for i in ids})
        p_del_volume = pct_rank({i: math.log1p(by_id[i]["unmatched_deleted"]) for i in ids})
        p_activity = pct_rank({i: by_id[i]["activity_drop_weighted"] for i in ids})
        p_struct = pct_rank({i: by_id[i]["delta_hhi_top"] for i in ids})
        p_touch = pct_rank({i: by_id[i]["top10_touch_share"] for i in ids})
        for i in ids:
            r = by_id[i]
            comp = {
                "rework": (p_cascade[i] + p_revert[i]) / 2,
                "old_code": (p_old_level[i] + p_old_delta[i]) / 2,
                "deletion": (p_del_share[i] + p_del_volume[i]) / 2,
                "activity": p_activity[i],
                "struct_conc": p_struct[i],
                "change_conc": p_touch[i],
            }
            r["components"] = comp
            r["score"] = sum(comp.values()) / len(comp)


def age_days(created_at: str) -> float:
    dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    return (CUTOFF - dt).total_seconds() / 86400.0


def match_contrasts(repos: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    selected_candidates: list[dict] = []
    selected_contrasts: list[dict] = []
    pairs: list[dict] = []
    for lang, quota in QUOTAS.items():
        pool = sorted(
            [r for r in repos if r["lang_group"] == lang],
            key=lambda r: (-r["score"], r["id"]),
        )
        if len(pool) < quota * 2:
            raise RuntimeError(f"not enough repos for {lang}: {len(pool)} < {quota * 2}")
        candidates = pool[:quota]
        remaining = pool[quota:]
        selected_candidates.extend(candidates)
        # standardize matching variables over the whole pool of this language
        feats = {
            r["id"]: (
                math.log1p(r["direct_agent_commits"]),
                math.log1p(r["own_loc"]),
                math.log1p(age_days(r["created_at"])),
            )
            for r in pool
        }
        means = [sum(feats[r["id"]][k] for r in pool) / len(pool) for k in range(3)]
        stds = []
        for k in range(3):
            var = sum((feats[r["id"]][k] - means[k]) ** 2 for r in pool) / len(pool)
            stds.append(math.sqrt(var) if var > 0 else 1.0)

        def vec(r_id: int) -> tuple[float, float, float]:
            return tuple((feats[r_id][k] - means[k]) / stds[k] for k in range(3))

        import itertools

        def dist(a: int, b: int) -> float:
            return math.sqrt(sum((x - y) ** 2 for x, y in zip(vec(a), vec(b))))

        assigned: dict[int, int] = {}
        used: set[int] = set()
        for cand in candidates:
            best = min(
                (r for r in remaining if r["id"] not in used),
                key=lambda r: (dist(cand["id"], r["id"]), r["id"]),
            )
            assigned[cand["id"]] = best["id"]
            used.add(best["id"])
        # deterministic 2-opt swaps between assigned contrasts
        improved = True
        while improved:
            improved = False
            for a, b in itertools.combinations(candidates, 2):
                ca, cb = a["id"], b["id"]
                da, db = assigned[ca], assigned[cb]
                if dist(ca, db) + dist(cb, da) + 1e-12 < dist(ca, da) + dist(cb, db):
                    assigned[ca], assigned[cb] = db, da
                    improved = True
        by_id = {r["id"]: r for r in pool}
        for pair_no, cand in enumerate(candidates, start=1):
            contrast = by_id[assigned[cand["id"]]]
            selected_contrasts.append(contrast)
            pairs.append({
                "pair": f"{lang}:{pair_no:02d}",
                "candidate_id": cand["id"], "contrast_id": contrast["id"],
                "distance": dist(cand["id"], contrast["id"]),
                "d_agent_z": abs(vec(cand["id"])[0] - vec(contrast["id"])[0]),
                "d_size_z": abs(vec(cand["id"])[1] - vec(contrast["id"])[1]),
                "d_age_z": abs(vec(cand["id"])[2] - vec(contrast["id"])[2]),
            })
    return selected_candidates, selected_contrasts, pairs


def fetch_issues(repos: list[dict], cache_path: Path, fetch: bool) -> dict[str, dict]:
    cache: dict[str, dict] = (
        json.loads(cache_path.read_text()) if cache_path.exists() else {}
    )
    if not fetch:
        return cache
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    for r in sorted(repos, key=lambda x: x["id"]):
        name = r["full_name"]
        if name in cache and cache[name].get("status") == "ok":
            continue
        url = ISSUE_URL.format(full_name=name)
        req = urllib.request.Request(url, headers={
            "User-Agent": "arch-mimicry-collapse-research/0.1",
            "Accept": "application/vnd.github+json",
        })
        record: dict
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                items = json.loads(resp.read().decode("utf-8"))
                link = resp.headers.get("Link", "")
                has_more = 'rel="next"' in link
            count = 0
            marker_items = []
            for item in items:
                title = item.get("title") or ""
                body = item.get("body") or ""
                text = title + "\n" + body
                if TASK_KW_RE.search(text) or STRONG_KW_RE.search(text):
                    count += 1
                    if len(marker_items) < 5:
                        m = TASK_KW_RE.search(text) or STRONG_KW_RE.search(text)
                        marker_items.append({
                            "url": item.get("html_url"),
                            "number": item.get("number"),
                            "is_pr": "pull_request" in item,
                            "state": item.get("state"),
                            "created_at": item.get("created_at"),
                            "match": m.group(0).lower() if m else "",
                            "title": title[:160],
                        })
            record = {
                "status": "ok", "url": url, "returned": len(items),
                "has_more": has_more, "marker_count": count,
                "marker_items": marker_items,
                "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        except urllib.error.HTTPError as exc:
            record = {
                "status": "error", "url": url, "http_status": exc.code,
                "error": exc.read().decode("utf-8", errors="replace")[:300],
                "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        except Exception as exc:  # network error: recorded, not treated as zero
            record = {
                "status": "error", "url": url,
                "error": f"{type(exc).__name__}: {exc}"[:300],
                "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        cache[name] = record
        cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=1))
    return cache


def load_inputs(cache_dir: Path, exports_dir: Path, db_path: Path) -> list[dict]:
    rows = [
        r for r in csv.DictReader(open(exports_dir / "repos.csv", encoding="utf-8"))
        if r["status"] == "accepted"
    ]
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    for r in rows:
        r["_cache_dir"] = str(cache_dir)
        row = conn.execute(
            "SELECT value_json FROM measurements WHERE repo_id=? AND key='screen_bundle'",
            (int(r["id"]),),
        ).fetchone()
        if row is None:
            raise RuntimeError(f"screen_bundle missing for {r['full_name']}")
        bundle = json.loads(row[0])
        r["_screen_bundle"] = bundle
    conn.close()
    return rows


def write_outputs(repos: list[dict], pairs: list[dict], out_json: Path, out_csv: Path) -> None:
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps({
        "frozen_date": FROZEN_DATE,
        "cutoff_utc": CUTOFF.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "quotas": QUOTAS,
        "pairs": pairs,
        "repos": repos,
    }, ensure_ascii=False, indent=1))
    fields = [
        "id", "full_name", "lang_group", "cohort", "created_at", "pushed_at",
        "direct_agent_commits", "own_loc", "own_files_bundle", "head_sha",
        "score", "selected", "pair", "components", "code_commits", "fix_count",
        "repeat_fix_count", "repeat_fix_share", "revert_count", "cascade_rate",
        "revert_rate", "old_touches", "new_touches", "old_share_all",
        "old_level_smoothed", "old_share_delta_smoothed", "deletion_share",
        "unmatched_deleted", "max_del", "peak30", "last30", "prev30",
        "peak_end", "activity_drop", "activity_drop_weighted",
        "delta_hhi_top", "snapshots", "top10_touch_share", "multi_touch_share",
        "strong_count", "task_count", "weak_commit_count", "strong_hits",
        "task_hits", "conv_counts", "shallow_boundaries", "commits_log",
        "nonmerge_log", "first_commit", "last_commit", "role_counts", "issue",
    ]
    with open(out_csv, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for r in repos:
            row = {}
            for field in fields:
                value = r.get(field)
                if isinstance(value, (dict, list)):
                    value = json.dumps(value, ensure_ascii=False, sort_keys=True)
                row[field] = value
            writer.writerow(row)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path, default=Path("data/cache/repos"))
    parser.add_argument("--exports", type=Path, default=Path("data/catalog/exports"))
    parser.add_argument("--db", type=Path, default=Path("data/catalog/catalog.sqlite"))
    parser.add_argument("--out", type=Path, default=Path("tmp/collapse_signals_2026-12-19.json"))
    parser.add_argument("--csv", type=Path, default=Path("tmp/collapse_signals_2026-12-19.csv"))
    parser.add_argument("--fetch-issues", action="store_true")
    parser.add_argument("--issues-cache", type=Path, default=Path("tmp/collapse_issues_2026-12-19.json"))
    args = parser.parse_args()

    cfg = load_config(Path(__file__).resolve().parents[1] / "configs" / "pilot.yaml")
    raw_rows = load_inputs(args.cache, args.exports, args.db)
    with ThreadPoolExecutor(max_workers=8) as pool:
        repos = list(pool.map(lambda row: collect_repo(row, cfg), raw_rows))
    score_repos(repos)
    candidates, contrasts, pairs = match_contrasts(repos)
    cand_ids = {r["id"] for r in candidates}
    contrast_ids = {r["id"] for r in contrasts}
    pair_by_cand = {p["candidate_id"]: p["pair"] for p in pairs}
    pair_by_contrast = {p["contrast_id"]: p["pair"] for p in pairs}
    for r in repos:
        if r["id"] in cand_ids:
            r["selected"], r["pair"] = "candidate", pair_by_cand[r["id"]]
        elif r["id"] in contrast_ids:
            r["selected"], r["pair"] = "contrast", pair_by_contrast[r["id"]]
        else:
            r["selected"], r["pair"] = None, None
    selected = [r for r in repos if r["selected"] is not None]
    issues = fetch_issues(selected, args.issues_cache, args.fetch_issues)
    for r in repos:
        r["issue"] = issues.get(r["full_name"])
    repos.sort(key=lambda r: (-r["score"], r["id"]))
    write_outputs(repos, pairs, args.out, args.csv)
    print(json.dumps({
        "repos": len(repos), "candidates": len(candidates), "contrasts": len(contrasts),
        "pairs": len(pairs),
        "pair_max_distance": max(p["distance"] for p in pairs),
        "pair_median_distance": sorted(p["distance"] for p in pairs)[len(pairs) // 2],
        "issue_status": Counter(
            r["issue"].get("status") if r["issue"] else "missing" for r in selected
        ),
        "out": str(args.out), "csv": str(args.csv),
    }, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
