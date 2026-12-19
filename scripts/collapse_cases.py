"""Per-month timelines and key events for architectural-collapse cases.

Reuses the signal definitions of collapse_candidates.py (same attribution,
own-code filter, shallow-boundary handling, fix/repeat-fix rules) and pins
every repository to the frozen ``head_sha`` from repos.csv. Clones can be
fast-forwarded by background refresh after the catalog export; pinning keeps
the monthly series reproducible.

Usage:
  PYTHONPATH=src python scripts/collapse_cases.py \
    --cache /home/localadm/projects/arch-mimicry/data/cache/repos \
    --exports /home/localadm/projects/arch-mimicry/data/catalog/exports \
    --out tmp/collapse_cases_2026-12-19.json
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import collapse_candidates as cc
from archmimicry.attribution import AttributionClassifier
from archmimicry.config import load_config
from archmimicry.git_ops import GitCommit
from archmimicry.owncode import LANG_EXTENSIONS, Category, classify_file

DEFAULT_REPOS = (
    "onlook-dev/onlook",
    "nottelabs/notte",
    "genesis-ai-dev/codex-editor",
    "authenticfake/clike",
    "Notipus/Notipus",
    "jurczykpawel/sellf",
    "Soju06/codex-lb",
    "haris-musa/excel-mcp-server",
)
UTC = timezone.utc


def utc_month(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m")


def utc_date(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d")


def subject_of(c: dict) -> str:
    lines = c["body"].splitlines()
    return lines[0].strip() if lines else ""


def classify_detailed(nonmerge: list[dict], cfg) -> tuple[dict[str, str], dict, Counter, Counter]:
    classifier = AttributionClassifier(cfg.attribution)
    roles: dict[str, str] = {}
    counts = {"direct": 0, "inferred": 0, "non_ai": 0, "unmarked": 0}
    kinds: Counter = Counter()
    evidence: Counter = Counter()
    for c in nonmerge:
        commit = GitCommit(c["sha"], tuple(c["parents"]), c["ts"], c["an"], c["ae"], c["body"])
        result = classifier.classify(commit)
        if result.is_direct_agent:
            kind = "direct"
            kinds[result.kind.value] += 1
            for key in {f"{item.get('method')}:{item.get('match', '')[:80]}"
                        for item in result.evidence}:
                evidence[key] += 1
        elif result.is_inferred_agent:
            kind = "inferred"
        elif result.is_non_ai_automation:
            kind = "non_ai"
        else:
            kind = "unmarked"
        roles[c["sha"]] = kind
        counts[kind] += 1
    return roles, counts, kinds, evidence


def own_changes_for(c: dict, boundaries: set[str], is_own) -> list[tuple[str, str]]:
    if c["sha"] in boundaries:
        return []
    return [(st, p) for st, p in c["changes"] if is_own(p)]


def deletion_candidates(dev: list[dict], boundaries: set[str], is_own) -> list[dict]:
    events = []
    for c in dev:
        own = own_changes_for(c, boundaries, is_own)
        dels = [p for st, p in own if st == "D"]
        if not dels:
            continue
        adds = [p for st, p in own if st == "A"]
        del_b = Counter(PurePosixPath(p).name for p in dels)
        add_b = Counter(PurePosixPath(p).name for p in adds)
        rename_like = sum(min(del_b[b], add_b[b]) for b in del_b)
        unmatched = len(dels) - rename_like
        events.append({
            "commit": c, "deleted": len(dels), "added": len(adds),
            "rename_like": rename_like, "unmatched": unmatched,
        })
    return events


def top_deletion_events(repo_dir: Path, events: list[dict], is_own, limit: int = 10) -> list[dict]:
    ordered = sorted(events, key=lambda e: (e["unmatched"], e["deleted"], e["commit"]["sha"]), reverse=True)
    out = []
    for e in ordered[:limit]:
        c = e["commit"]
        before = None
        if c["parents"]:
            try:
                before = cc.own_count_at(repo_dir, c["parents"][0], is_own)
            except RuntimeError:
                before = None
        out.append({
            "sha": c["sha"], "date": utc_date(c["ts"]), "subject": subject_of(c)[:160],
            "deleted_own": e["deleted"], "added_own": e["added"],
            "rename_like_basename": e["rename_like"], "unmatched_deleted": e["unmatched"],
            "own_files_before": before,
            "deletion_share": (e["unmatched"] / before) if before else None,
        })
    return out


def top_change_events(dev: list[dict], boundaries: set[str], is_own, limit: int = 10) -> list[dict]:
    rows = []
    for c in dev:
        own = own_changes_for(c, boundaries, is_own)
        if not own:
            continue
        a = sum(1 for st, _ in own if st == "A")
        m = sum(1 for st, _ in own if st == "M")
        d = sum(1 for st, _ in own if st == "D")
        rows.append((a + m + d, c["sha"], c, a, m, d))
    rows.sort(reverse=True)
    return [{
        "sha": c["sha"], "date": utc_date(c["ts"]), "subject": subject_of(c)[:160],
        "added_own": a, "modified_own": m, "deleted_own": d, "own_changes": total,
    } for total, _, c, a, m, d in rows[:limit]]


def monthly_rows(repo_dir: Path, commits: list[dict], dev_events: list[tuple[dict, list]],
                 roles: dict[str, str], is_own) -> tuple[list[dict], Counter, Counter]:
    buckets: dict[str, Counter] = defaultdict(Counter)
    touches_by_month: dict[str, Counter] = defaultdict(Counter)
    authors_by_month: dict[str, set[str]] = defaultdict(set)
    fix_files: Counter = Counter()
    repeat_files: Counter = Counter()
    last_fix_ts: dict[str, int] = {}

    for c in commits:
        if len(c["parents"]) <= 1:
            m = utc_month(c["ts"])
            buckets[m]["commits"] += 1
            authors_by_month[m].add(c["an"])

    for c, own in dev_events:
        m = utc_month(c["ts"])
        x = buckets[m]
        x["dev_commits"] += 1
        if roles[c["sha"]] == "direct":
            x["direct_commits"] += 1
        if not own:
            continue
        subject = subject_of(c)
        x["code_commits"] += 1
        if roles[c["sha"]] == "direct":
            x["direct_code_commits"] += 1
        a = sum(1 for st, _ in own if st == "A")
        mod = sum(1 for st, _ in own if st == "M")
        d = sum(1 for st, _ in own if st == "D")
        x["new_touches"] += a
        x["old_touches"] += mod
        x["deleted_touches"] += d
        for st, path in own:
            if st in ("A", "M"):
                touches_by_month[m][path] += 1
        x["max_commit_touches"] = max(x["max_commit_touches"], a + mod + d)
        x["max_commit_deleted"] = max(x["max_commit_deleted"], d)
        if cc.REVERT_RE.search(subject) or "this reverts commit" in c["body"].lower():
            x["revert_count"] += 1
        if cc.FIX_RE.search(subject):
            x["fix_count"] += 1
            files = sorted({p for st, p in own if st in ("A", "M")})
            repeated = any(p in last_fix_ts and c["ts"] - last_fix_ts[p] <= 14 * 86400 for p in files)
            if repeated:
                x["repeat_fix_count"] += 1
            for p in files:
                fix_files[p] += 1
                if p in last_fix_ts and c["ts"] - last_fix_ts[p] <= 14 * 86400:
                    repeat_files[p] += 1
                last_fix_ts[p] = c["ts"]

    rows = []
    last_sha_by_month: dict[str, str] = {}
    for c in commits:
        m = utc_month(c["ts"])
        last_sha_by_month[m] = c["sha"]
    for m in sorted(buckets):
        x = buckets[m]
        snap = cc.snapshot_at(repo_dir, last_sha_by_month[m], is_own)
        old_total = x["old_touches"] + x["new_touches"]
        touch_values = sorted(touches_by_month[m].values(), reverse=True)
        touch_total = sum(touch_values)
        k10 = max(1, math.ceil(len(touch_values) * 0.10)) if touch_values else 0
        top10 = (sum(touch_values[:k10]) / touch_total) if touch_total else None
        rows.append({
            "month": m,
            "commits": x["commits"],
            "dev_commits": x["dev_commits"],
            "code_commits": x["code_commits"],
            "direct_commits": x["direct_commits"],
            "direct_code_commits": x["direct_code_commits"],
            "fix_count": x["fix_count"],
            "repeat_fix_count": x["repeat_fix_count"],
            "revert_count": x["revert_count"],
            "new_touches": x["new_touches"],
            "old_touches": x["old_touches"],
            "deleted_touches": x["deleted_touches"],
            "old_share": (x["old_touches"] / old_total) if old_total else None,
            "fix_share": (x["fix_count"] / x["code_commits"]) if x["code_commits"] else None,
            "max_commit_touches": x["max_commit_touches"],
            "max_commit_deleted": x["max_commit_deleted"],
            "top10_touch_share": top10,
            "authors": len(authors_by_month[m]),
            "snapshot_sha": snap["sha"] if snap else None,
            "snapshot_own_files": snap["own_files"] if snap else None,
            "snapshot_top_dirs": snap["top_dirs"] if snap else None,
            "snapshot_hhi_top": snap["hhi_top"] if snap else None,
        })
    return rows, fix_files, repeat_files


def keyword_hits(dev_events: list[tuple[dict, list]]) -> tuple[list[dict], list[dict]]:
    strong, task = [], []
    for c, _ in dev_events:
        subject = subject_of(c)
        m = cc.STRONG_KW_RE.search(c["body"])
        if m:
            strong.append({
                "sha": c["sha"], "date": utc_date(c["ts"]),
                "match": m.group(0).strip()[:80], "subject": subject[:160],
            })
        m = cc.TASK_KW_RE.search(c["body"])
        if m:
            task.append({
                "sha": c["sha"], "date": utc_date(c["ts"]),
                "match": m.group(0).lower(), "subject": subject[:160],
            })
    return strong, task


def top_fix_files(fix_files: Counter, repeat_files: Counter, limit: int = 10) -> dict:
    total_fix = sum(fix_files.values())
    top = sorted(fix_files.items(), key=lambda kv: (kv[1], kv[0]), reverse=True)[:limit]
    top_repeat = sorted(repeat_files.items(), key=lambda kv: (kv[1], kv[0]), reverse=True)[:limit]
    return {
        "fix_touch_total": total_fix,
        "repeat_touch_total": sum(repeat_files.values()),
        "top_fix_files": [
            {"path": p, "fix_touches": n, "repeat_touches": repeat_files.get(p, 0)} for p, n in top
        ],
        "top_repeat_files": [
            {"path": p, "repeat_touches": n, "fix_touches": fix_files.get(p, 0)} for p, n in top_repeat
        ],
    }


def collect_case(meta: dict, cfg) -> dict:
    repo_id = meta["id"]
    repo_dir = Path(meta["_cache_dir"]) / repo_id
    full_name = meta["full_name"]
    lang = meta["lang_group"]
    frozen_head = meta["head_sha"]
    if not frozen_head:
        raise RuntimeError(f"frozen head_sha missing for {full_name}")
    is_own = cc.make_own_filter(lang, full_name, cfg)
    commits = cc.parse_log(repo_dir, frozen_head)
    boundaries = cc.shallow_shas(repo_dir)
    nonmerge = [c for c in commits if len(c["parents"]) <= 1]
    roles, role_counts, kinds, evidence = classify_detailed(nonmerge, cfg)
    dev = [c for c in nonmerge if roles[c["sha"]] != "non_ai"]
    dev_events = [(c, own_changes_for(c, boundaries, is_own)) for c in dev]

    monthly, fix_files, repeat_files = monthly_rows(
        repo_dir, commits, dev_events, roles, is_own,
    )
    deletions = top_deletion_events(
        repo_dir, deletion_candidates(dev, boundaries, is_own), is_own,
    )
    largest = top_change_events(dev, boundaries, is_own)
    strong, task = keyword_hits(dev_events)
    merges = [c for c in commits if len(c["parents"]) > 1]
    return {
        "id": repo_id, "full_name": full_name, "lang_group": lang,
        "cohort": meta["cohort"], "frozen_head_sha": frozen_head,
        "commits_log": len(commits), "nonmerge_log": len(nonmerge),
        "shallow_boundaries": len(boundaries), "merge_count": len(merges),
        "first_commit": datetime.fromtimestamp(commits[0]["ts"], tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "last_commit": datetime.fromtimestamp(commits[-1]["ts"], tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "role_counts": role_counts, "direct_kinds": dict(kinds),
        "direct_evidence_top": evidence.most_common(8),
        "monthly": monthly,
        "deletion_events": deletions,
        "largest_commits": largest,
        "fix_file_concentration": top_fix_files(fix_files, repeat_files),
        "strong_hit_count": len(strong), "strong_hits": strong[:20],
        "task_hit_count": len(task), "task_hits": task[:20],
        "recent_merges": [
            {"sha": c["sha"], "date": utc_date(c["ts"]), "subject": subject_of(c)[:160]}
            for c in merges[-25:]
        ],
    }


def load_metas(cache_dir: Path, exports_dir: Path, wanted: list[str]) -> list[dict]:
    rows = [
        r for r in csv.DictReader(open(exports_dir / "repos.csv", encoding="utf-8"))
        if r["status"] == "accepted"
    ]
    by_key = {}
    for r in rows:
        by_key[r["full_name"]] = r
        by_key[r["id"]] = r
    selected = []
    for name in wanted:
        if name not in by_key:
            raise KeyError(f"accepted repository not found in repos.csv: {name}")
        row = dict(by_key[name])
        row["_cache_dir"] = str(cache_dir)
        selected.append(row)
    return selected


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path, default=Path("data/cache/repos"))
    parser.add_argument("--exports", type=Path, default=Path("data/catalog/exports"))
    parser.add_argument("--out", type=Path, default=Path("tmp/collapse_cases_2026-12-19.json"))
    parser.add_argument("--repo", action="append", default=None,
                        help="full_name or id; repeatable (default: wave-2 checked set)")
    args = parser.parse_args()
    wanted = args.repo or list(DEFAULT_REPOS)
    cfg = load_config(Path(__file__).resolve().parents[1] / "configs" / "pilot.yaml")
    metas = load_metas(args.cache, args.exports, wanted)
    cases = [collect_case(m, cfg) for m in metas]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"cases": cases}, ensure_ascii=False, indent=1, sort_keys=True))
    print(json.dumps({
        "cases": len(cases),
        "repos": [c["full_name"] for c in cases],
        "out": str(args.out),
    }, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
