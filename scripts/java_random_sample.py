#!/usr/bin/env python3
"""Build and freeze the #025 pre-registered Java random sampling frame and plan.

Two subcommands:
  frame  read the discovery catalog (read-only), exclude #021/#024 ids, compute
         strata and sha256(seed:repo_id) ranks, write the full frame and summary.
  plan   read the frozen frame CSV, allocate deterministic batches (90 target /
         10 general by default) by largest-remainder within strata, write the
         ordered screening plan and insert it into the catalog screening_plan table.

The selection rule is fixed in reports/mimicry/java_random_sample_design_2026-12-20.md
and depends neither on queue_priority nor on screening/analysis outcomes.
"""
from __future__ import annotations

import argparse
import csv
import dataclasses
import gzip
import hashlib
import json
import math
import shutil
import sqlite3
import sys
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
SRC = SCRIPTS.parent / "src"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from archmimicry import db, discovery  # noqa: E402
from archmimicry.config import Config, load_config, resolve  # noqa: E402

SEED = 20261225
REFERENCE_DATE = "2026-12-20"
ACTIVITY_CUTOFF = "2026-09-21T00:00:00Z"
TARGET_COHORTS = ("ai_native", "ai_later", "vibe_small")
GENERAL_COHORTS = ("young_other", "mature_human")
TARGET_GROUP = "target"
GENERAL_GROUP = "general"
AGENT_STRATEGY_PREFIX = "java_r025_agent_"
TARGET_ACCEPTED = 130
MAX_ATTEMPTS = 800
BATCHES = 8
BATCH_SIZE = 100
TARGET_SLOTS = 90
GENERAL_SLOTS = 10
PLAN_NAME = "java_random_025"
FRAME_COLUMNS = [
    "repo_id", "full_name", "cohort", "agent_mark", "size_bin", "activity",
    "group", "stratum", "hash_rank", "size_kb", "stars", "created_at",
    "pushed_at", "inclusion_strategy", "inclusion_reason",
]
PLAN_COLUMNS = [
    "rank", "batch", "group", "stratum", "agent_mark", "cohort", "size_bin",
    "activity", "hash_rank", "repo_id", "full_name", "inclusion_strategy",
]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_cfg(config_path: str, project_root: str | None) -> Config:
    cfg = load_config(Path(config_path))
    if project_root:
        cfg = dataclasses.replace(cfg, root=Path(project_root))
    return cfg


def _abs(cfg: Config, path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else resolve(cfg, p)


def _read_ids(path: Path) -> set[int]:
    if not path.exists():
        raise FileNotFoundError(f"exclude catalog does not exist: {path}")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return {int(row[0]) for row in conn.execute("SELECT id FROM repos")}
    finally:
        conn.close()


def _parse_ts(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing {field} timestamp: {value!r}")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _size_bin(size_kb: int) -> str:
    if size_kb < 2000:
        return "small"
    if size_kb < 20000:
        return "medium"
    return "large"


def _agent_marker(metadata: dict[str, Any], strategy: str) -> int:
    description = metadata.get("description") or ""
    topics = metadata.get("topics") or []
    text = " ".join([str(description), *[str(topic) for topic in topics]])
    return 1 if (
        discovery.AI_KEYWORD_RE.search(text)
        or strategy.startswith(AGENT_STRATEGY_PREFIX)
    ) else 0


def _write_csv(path: Path, columns: Sequence[str], rows: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(columns))
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row.get(column, "") for column in columns})


def build_frame(args: argparse.Namespace) -> dict[str, Any]:
    cfg = _load_cfg(args.config, args.project_root)
    db_path = _abs(cfg, cfg.paths.catalog_db)
    if not db_path.exists():
        raise FileNotFoundError(f"catalog database does not exist: {db_path}")
    seed = int(args.seed)
    ref_date = args.reference_date
    cutoff = _parse_ts(args.activity_cutoff, "activity_cutoff")
    exclude_paths = [_abs(cfg, p) for p in args.exclude_db]
    excluded_ids: set[int] = set()
    for path in exclude_paths:
        excluded_ids |= _read_ids(path)
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        repo_rows = [dict(row) for row in conn.execute(
            "SELECT id, full_name, cohort, status, status_reason, language, "
            "lang_group, size_kb, stars, created_at, pushed_at, inclusion_reason, "
            "metadata_json FROM repos WHERE lang_group = 'java' ORDER BY id ASC"
        )]
        run_rows = [dict(row) for row in conn.execute(
            "SELECT id, strategy, query, params_json, started_at, finished_at, "
            "status, total_count, pages_fetched, error FROM search_runs ORDER BY id ASC"
        )]
        hit_counts = {
            int(row["run_id"]): (int(row["hits"]), int(row["unique_repos"]))
            for row in conn.execute(
                "SELECT run_id, COUNT(*) AS hits, COUNT(DISTINCT repo_id) AS unique_repos "
                "FROM search_hits GROUP BY run_id"
            )
        }
        hit_rows = [
            {"run_id": int(row["run_id"]), "repo_id": int(row["repo_id"]),
             "position": int(row["position"])}
            for row in conn.execute(
                "SELECT run_id, repo_id, position FROM search_hits ORDER BY run_id, position"
            )
        ]
        status_counts: dict[str, dict[str, int]] = {}
        for row in repo_rows:
            key = f"{row['status']}:{row['status_reason']}"
            status_counts[key] = status_counts.get(key, 0) + 1
    finally:
        conn.close()
    frame_rows: list[dict[str, Any]] = []
    overlap_candidates = 0
    for row in repo_rows:
        if row["status"] != "candidate" or row["status_reason"] != "discovered":
            continue
        repo_id = int(row["id"])
        if repo_id in excluded_ids:
            overlap_candidates += 1
            continue
        metadata = json.loads(row["metadata_json"] or "{}")
        inclusion_reason = str(row["inclusion_reason"] or "")
        strategy = inclusion_reason.split(":", 1)[0] if ":" in inclusion_reason else inclusion_reason
        cohort = str(row["cohort"])
        if cohort not in TARGET_COHORTS + GENERAL_COHORTS:
            raise ValueError(f"repo {repo_id} has unexpected cohort {cohort!r}")
        marker = _agent_marker(metadata, strategy)
        size_bin = _size_bin(int(row["size_kb"]))
        pushed_at = row["pushed_at"]
        activity = "recent" if _parse_ts(pushed_at, "pushed_at") >= cutoff else "earlier"
        group = TARGET_GROUP if cohort in TARGET_COHORTS else GENERAL_GROUP
        stratum = f"mark={marker}|cohort={cohort}|size={size_bin}|activity={activity}"
        hash_rank = hashlib.sha256(f"{seed}:{repo_id}".encode("utf-8")).hexdigest()
        frame_rows.append({
            "repo_id": repo_id,
            "full_name": row["full_name"],
            "cohort": cohort,
            "agent_mark": marker,
            "size_bin": size_bin,
            "activity": activity,
            "group": group,
            "stratum": stratum,
            "hash_rank": hash_rank,
            "size_kb": int(row["size_kb"]),
            "stars": int(row["stars"]),
            "created_at": row["created_at"],
            "pushed_at": pushed_at,
            "inclusion_strategy": strategy,
            "inclusion_reason": inclusion_reason,
        })
    frame_rows.sort(key=lambda item: (item["group"], item["stratum"], item["hash_rank"], item["repo_id"]))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    frame_csv = out_dir / "frame_repos.csv"
    _write_csv(frame_csv, FRAME_COLUMNS, frame_rows)
    query_rows = []
    over_limit = []
    total_hits = 0
    for run in run_rows:
        hits, unique_hits = hit_counts.get(int(run["id"]), (0, 0))
        total_hits += hits
        if run["total_count"] is not None and int(run["total_count"]) > 1000:
            over_limit.append({"strategy": run["strategy"], "total_count": int(run["total_count"])})
        query_rows.append({
            "run_id": run["id"],
            "strategy": run["strategy"],
            "query": run["query"],
            "params_json": run["params_json"],
            "status": run["status"],
            "total_count": run["total_count"],
            "pages_fetched": run["pages_fetched"],
            "started_at": run["started_at"],
            "finished_at": run["finished_at"],
            "error": run["error"] or "",
            "hits": hits,
            "unique_hits": unique_hits,
        })
    queries_csv = out_dir / "queries.csv"
    _write_csv(queries_csv, list(query_rows[0].keys()) if query_rows else [
        "run_id", "strategy", "query", "params_json", "status", "total_count",
        "pages_fetched", "started_at", "finished_at", "error", "hits", "unique_hits",
    ], query_rows)
    strata_counts: dict[str, int] = {}
    for row in frame_rows:
        strata_counts[row["stratum"]] = strata_counts.get(row["stratum"], 0) + 1
    by_cohort: dict[str, int] = {}
    by_group: dict[str, int] = {}
    by_marker: dict[str, int] = {}
    by_size: dict[str, int] = {}
    by_activity: dict[str, int] = {}
    for row in frame_rows:
        for mapping, key in (
            (by_cohort, row["cohort"]),
            (by_group, row["group"]),
            (by_marker, str(row["agent_mark"])),
            (by_size, row["size_bin"]),
            (by_activity, row["activity"]),
        ):
            mapping[key] = mapping.get(key, 0) + 1
    summary = {
        "task": "025",
        "seed": seed,
        "reference_date": ref_date,
        "activity_cutoff": args.activity_cutoff,
        "rule": {
            "frame": "java_r025 strategies from configs/java_random_025.yaml; full page "
                     "enumeration per strategy; candidate after discovery exclusions; "
                     "exclude ids present in #021/#024 catalogs",
            "strata": "mark={0|1}|cohort=<cohort>|size=<small|medium|large>|activity=<recent|earlier>",
            "size_bins_kb": {"small": "<2000", "medium": "2000..19999", "large": ">=20000"},
            "sampling_order": f"sha256(f'{{seed}}:{{repo_id}}') ascending per stratum; seed={seed}",
            "groups": {"target": list(TARGET_COHORTS), "general": list(GENERAL_COHORTS)},
        },
        "catalog_db": str(db_path),
        "exclude_dbs": [str(path) for path in exclude_paths],
        "exclude_db_ids": len(excluded_ids),
        "overlap_candidates_excluded": overlap_candidates,
        "strategy_count": len(run_rows),
        "search_run_status_counts": {
            status: sum(1 for run in run_rows if run["status"] == status)
            for status in sorted({str(run["status"]) for run in run_rows})
        },
        "search_total_count_sum": sum(int(run["total_count"] or 0) for run in run_rows),
        "search_pages_fetched_sum": sum(int(run["pages_fetched"] or 0) for run in run_rows),
        "search_hits_sum": total_hits,
        "windows_over_1000": over_limit,
        "java_discovery_status_counts": dict(sorted(status_counts.items())),
        "frame_size": len(frame_rows),
        "frame_repos_csv": str(frame_csv),
        "frame_repos_sha256": _sha256(frame_csv),
        "queries_csv": str(queries_csv),
        "queries_sha256": _sha256(queries_csv),
        "by_group": dict(sorted(by_group.items())),
        "by_marker": dict(sorted(by_marker.items())),
        "by_cohort": dict(sorted(by_cohort.items())),
        "by_size_bin": dict(sorted(by_size.items())),
        "by_activity": dict(sorted(by_activity.items())),
        "strata_counts": dict(sorted(strata_counts.items())),
    }
    hits_path = out_dir / "search_hits.csv.gz"
    with gzip.open(hits_path, "wt", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["run_id", "repo_id", "position"])
        writer.writeheader()
        writer.writerows(hit_rows)
    summary["search_hits_csv_gz"] = str(hits_path)
    summary["search_hits_sha256"] = _sha256(hits_path)
    summary_path = out_dir / "frame_summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if args.compact_dir:
        compact = Path(args.compact_dir)
        compact.mkdir(parents=True, exist_ok=True)
        shutil.copy2(summary_path, compact / "frame_summary.json")
        shutil.copy2(queries_csv, compact / "queries.csv")
        shutil.copy2(hits_path, compact / "search_hits.csv.gz")
        with frame_csv.open("rb") as src, gzip.open(compact / "frame_repos.csv.gz", "wb") as dst:
            shutil.copyfileobj(src, dst)
    print(json.dumps({
        "frame_size": summary["frame_size"],
        "by_group": summary["by_group"],
        "by_cohort": summary["by_cohort"],
        "by_activity": summary["by_activity"],
        "by_size_bin": summary["by_size_bin"],
        "overlap_candidates_excluded": overlap_candidates,
        "windows_over_1000": over_limit,
        "frame_repos_sha256": summary["frame_repos_sha256"],
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return summary


def _allocate(remaining: dict[str, int], stratum_group: dict[str, str], group: str,
              slots: int) -> dict[str, int]:
    strata = sorted(
        stratum for stratum, count in remaining.items()
        if count > 0 and stratum_group[stratum] == group
    )
    total = sum(remaining[stratum] for stratum in strata)
    if slots <= 0 or total <= 0:
        return {}
    n = min(slots, total)
    quotas: dict[str, int] = {}
    remainders: list[tuple[float, str]] = []
    for stratum in strata:
        exact = n * remaining[stratum] / total
        floor = int(math.floor(exact))
        quotas[stratum] = floor
        remainders.append((exact - floor, stratum))
    assigned = sum(quotas.values())
    while assigned < n:
        progressed = False
        for _frac, stratum in sorted(remainders, key=lambda item: (-item[0], item[1])):
            if assigned >= n:
                break
            if quotas[stratum] < remaining[stratum]:
                quotas[stratum] += 1
                assigned += 1
                progressed = True
        if not progressed:
            raise ValueError("largest remainder allocation could not fill slots")
    return {stratum: count for stratum, count in quotas.items() if count > 0}


def _validate_existing_plan(
    frame_rows: list[dict[str, str]],
    existing_rows: list[dict[str, str]],
) -> tuple[set[str], dict[str, Any] | None]:
    """Validate a previously frozen plan CSV against the same frame."""
    if not existing_rows:
        return set(), None
    frame_by_id = {str(int(row["repo_id"])): row for row in frame_rows}
    required = ("rank", "batch", "repo_id", "stratum", "group", "hash_rank")
    seen: set[str] = set()
    ranks: list[int] = []
    batches: list[int] = []
    for row in existing_rows:
        missing = [column for column in required if column not in row or row[column] == ""]
        if missing:
            raise ValueError(f"existing plan row missing columns: {missing}")
        repo_id = str(int(row["repo_id"]))
        if repo_id in seen:
            raise ValueError(f"existing plan has duplicate repo_id {repo_id}")
        if repo_id not in frame_by_id:
            raise ValueError(f"existing plan repo_id {repo_id} is not in frame")
        frame_row = frame_by_id[repo_id]
        for column in ("stratum", "group", "hash_rank"):
            if row[column] != frame_row[column]:
                raise ValueError(
                    f"existing plan repo_id {repo_id}: {column} differs from frame"
                )
        seen.add(repo_id)
        ranks.append(int(row["rank"]))
        batches.append(int(row["batch"]))
    return seen, {
        "size": len(existing_rows),
        "rank_min": min(ranks),
        "rank_max": max(ranks),
        "batch_min": min(batches),
        "batch_max": max(batches),
    }


def _allocate_plan_rows(
    frame_rows: list[dict[str, str]],
    existing_ids: set[str],
    *,
    seed: int,
    batches: int,
    batch_size: int,
    target_slots: int,
    general_slots: int,
    start_rank: int,
    start_batch: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    """Allocate plan batches from the first unused hash-ranked rows per stratum."""
    stratum_rows: dict[str, list[dict[str, str]]] = {}
    stratum_group: dict[str, str] = {}
    for row in frame_rows:
        stratum = row["stratum"]
        group = row["group"]
        if stratum in stratum_group and stratum_group[stratum] != group:
            raise ValueError(f"stratum {stratum} spans groups")
        stratum_group[stratum] = group
        stratum_rows.setdefault(stratum, []).append(row)
    queues: dict[str, deque[dict[str, str]]] = {}
    remaining: dict[str, int] = {}
    for stratum, rows in stratum_rows.items():
        rows.sort(key=lambda item: (item["hash_rank"], int(item["repo_id"])))
        unused = [
            row for row in rows
            if str(int(row["repo_id"])) not in existing_ids
        ]
        queues[stratum] = deque(unused)
        remaining[stratum] = len(unused)
    plan_rows: list[dict[str, Any]] = []
    batch_summaries: list[dict[str, Any]] = []
    rank = start_rank
    for offset in range(1, int(batches) + 1):
        batch_idx = start_batch + offset
        rem_target = sum(count for stratum, count in remaining.items()
                         if stratum_group[stratum] == TARGET_GROUP)
        rem_general = sum(count for stratum, count in remaining.items()
                          if stratum_group[stratum] == GENERAL_GROUP)
        if rem_target + rem_general == 0:
            break
        t_slots = min(int(target_slots), rem_target)
        g_slots = min(int(general_slots), rem_general)
        leftover = int(batch_size) - t_slots - g_slots
        if leftover > 0:
            add = min(leftover, rem_target - t_slots)
            t_slots += add
            leftover -= add
        if leftover > 0:
            add = min(leftover, rem_general - g_slots)
            g_slots += add
            leftover -= add
        target_quotas = _allocate(remaining, stratum_group, TARGET_GROUP, t_slots)
        general_quotas = _allocate(remaining, stratum_group, GENERAL_GROUP, g_slots)
        picks: dict[str, list[dict[str, str]]] = {}
        for stratum, quota in sorted({**target_quotas, **general_quotas}.items()):
            picks[stratum] = [queues[stratum].popleft() for _ in range(quota)]
            remaining[stratum] -= quota
        batch_rows: list[dict[str, str]] = []
        while any(picks.values()):
            for stratum in sorted(picks):
                if picks[stratum]:
                    batch_rows.append(picks[stratum].pop(0))
        batch_group_counts = {TARGET_GROUP: 0, GENERAL_GROUP: 0}
        batch_stratum_counts: dict[str, int] = {}
        for row in batch_rows:
            rank += 1
            group = row["group"]
            batch_group_counts[group] += 1
            stratum = row["stratum"]
            batch_stratum_counts[stratum] = batch_stratum_counts.get(stratum, 0) + 1
            plan_rows.append({
                "rank": rank,
                "batch": batch_idx,
                "group": group,
                "stratum": stratum,
                "agent_mark": int(row["agent_mark"]),
                "cohort": row["cohort"],
                "size_bin": row["size_bin"],
                "activity": row["activity"],
                "hash_rank": row["hash_rank"],
                "repo_id": int(row["repo_id"]),
                "full_name": row["full_name"],
                "inclusion_strategy": row["inclusion_strategy"],
            })
        batch_summaries.append({
            "batch": batch_idx,
            "size": len(batch_rows),
            "group_counts": batch_group_counts,
            "stratum_counts": dict(sorted(batch_stratum_counts.items())),
        })
    return plan_rows, batch_summaries, remaining


def build_plan(args: argparse.Namespace) -> dict[str, Any]:
    cfg = _load_cfg(args.config, args.project_root)
    frame_path = Path(args.frame)
    frame_sha = _sha256(frame_path)
    if args.expected_frame_sha256 and frame_sha != args.expected_frame_sha256:
        raise ValueError(
            f"frame sha256 {frame_sha} != expected {args.expected_frame_sha256}"
        )
    with frame_path.open(encoding="utf-8", newline="") as fh:
        frame_rows = list(csv.DictReader(fh))
    if not frame_rows:
        raise ValueError("frame is empty")
    seed = int(args.seed)
    if seed != SEED:
        raise ValueError(f"pre-registered seed is {SEED}, got {seed}")
    # Validate that frame hashes match the registered seed: sha256(seed:repo_id).
    for row in frame_rows:
        expected = hashlib.sha256(f"{seed}:{row['repo_id']}".encode("utf-8")).hexdigest()
        if row["hash_rank"] != expected:
            raise ValueError(f"repo {row['repo_id']} hash_rank does not match seed")
    existing_rows: list[dict[str, str]] = []
    existing_path: Path | None = None
    if args.existing_plan_csv:
        existing_path = Path(args.existing_plan_csv)
        with existing_path.open(encoding="utf-8", newline="") as fh:
            existing_rows = list(csv.DictReader(fh))
    existing_ids, existing_info = _validate_existing_plan(frame_rows, existing_rows)
    if args.expected_existing_plan_sha256 and existing_path is not None:
        actual = _sha256(existing_path)
        if actual != args.expected_existing_plan_sha256:
            raise ValueError(
                f"existing plan sha256 {actual} != expected {args.expected_existing_plan_sha256}"
            )
    start_rank = int(existing_info["rank_max"]) if existing_info else 0
    start_batch = int(existing_info["batch_max"]) if existing_info else 0
    plan_rows, batch_summaries, remaining = _allocate_plan_rows(
        frame_rows, existing_ids,
        seed=seed,
        batches=int(args.batches),
        batch_size=int(args.batch_size),
        target_slots=int(args.target_slots),
        general_slots=int(args.general_slots),
        start_rank=start_rank,
        start_batch=start_batch,
    )
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    plan_csv = out_dir / "screening_plan.csv"
    _write_csv(plan_csv, PLAN_COLUMNS, plan_rows)
    plan_name = args.plan_name
    timestamp = args.timestamp
    conn = db.connect(cfg)
    try:
        conn.execute("DELETE FROM screening_plan WHERE plan = ?", (plan_name,))
        conn.executemany(
            """
            INSERT INTO screening_plan(
                repo_id, plan, rank, batch, grp, stratum, agent_mark,
                stratum_cohort, size_bin, activity, hash_rank, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    row["repo_id"], plan_name, row["rank"], row["batch"],
                    row["group"], row["stratum"], row["agent_mark"], row["cohort"],
                    row["size_bin"], row["activity"], row["hash_rank"], timestamp,
                )
                for row in plan_rows
            ],
        )
        conn.commit()
    finally:
        conn.close()
    total_group_counts = {TARGET_GROUP: 0, GENERAL_GROUP: 0}
    total_stratum_counts: dict[str, int] = {}
    for row in plan_rows:
        total_group_counts[row["group"]] += 1
        total_stratum_counts[row["stratum"]] = total_stratum_counts.get(row["stratum"], 0) + 1
    rule = {
        "order": f"sha256(seed:repo_id) ascending per stratum, seed={seed}",
        "batch_allocation": "90 target / 10 general by largest remainder proportional "
                            "to remaining stratum counts; leftover shifts to other group; "
                            "round-robin across strata inside a batch",
        "reserve": "later pre-shuffled batches; stop after a batch when accepted >= "
                   "target_accepted; include all accepted from completed batches",
        "groups": {"target": list(TARGET_COHORTS), "general": list(GENERAL_COHORTS)},
    }
    if existing_info is not None:
        rule["reserve"] = (
            "continue the #025 pre-shuffled plan from the first unused hash-ranked rows "
            "per stratum; process batches in order; stop after a completed batch when "
            f"cumulative accepted >= {int(args.target_accepted)} or after "
            f"{len(plan_rows)} new slots ({int(args.max_attempts)} cumulative attempts); "
            "include all accepted from completed batches; no manual top-up"
        )
    summary: dict[str, Any] = {
        "task": args.task,
        "plan_name": plan_name,
        "seed": seed,
        "frame_path": str(frame_path),
        "frame_sha256": frame_sha,
        "frame_size": len(frame_rows),
        "plan_size": len(plan_rows),
        "batches_planned": len(batch_summaries),
        "batch_size": int(args.batch_size),
        "target_slots": int(args.target_slots),
        "general_slots": int(args.general_slots),
        "target_accepted": int(args.target_accepted),
        "max_attempts": int(args.max_attempts),
        "rule": rule,
        "plan_csv": str(plan_csv),
        "plan_csv_sha256": _sha256(plan_csv),
        "total_group_counts": total_group_counts,
        "total_stratum_counts": dict(sorted(total_stratum_counts.items())),
        "remaining_after_plan": {
            stratum: count for stratum, count in sorted(remaining.items()) if count > 0
        },
        "batches": batch_summaries,
    }
    if existing_info is not None:
        summary["continued_from"] = {
            **({"plan": args.continued_from_plan} if args.continued_from_plan else {}),
            "plan_csv": str(existing_path),
            "plan_csv_sha256": _sha256(existing_path),
            **existing_info,
        }
        summary["cumulative_plan_size"] = len(existing_rows) + len(plan_rows)
        summary["plan_rank_min"] = min(row["rank"] for row in plan_rows) if plan_rows else None
        summary["plan_rank_max"] = max(row["rank"] for row in plan_rows) if plan_rows else None
        summary["plan_batch_min"] = min(row["batch"] for row in plan_rows) if plan_rows else None
        summary["plan_batch_max"] = max(row["batch"] for row in plan_rows) if plan_rows else None
    summary_path = out_dir / "plan_summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if args.compact_dir:
        compact = Path(args.compact_dir)
        compact.mkdir(parents=True, exist_ok=True)
        shutil.copy2(summary_path, compact / "plan_summary.json")
        shutil.copy2(plan_csv, compact / "screening_plan.csv")
    print(json.dumps({
        "plan_name": plan_name,
        "plan_size": len(plan_rows),
        "batches": len(batch_summaries),
        "total_group_counts": total_group_counts,
        "target_accepted": int(args.target_accepted),
        "plan_csv_sha256": summary["plan_csv_sha256"],
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return summary


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("frame")
    p.add_argument("--config", required=True)
    p.add_argument("--project-root", default=None)
    p.add_argument("--seed", type=int, default=SEED)
    p.add_argument("--reference-date", default=REFERENCE_DATE)
    p.add_argument("--activity-cutoff", default=ACTIVITY_CUTOFF)
    p.add_argument("--exclude-db", action="append", default=[])
    p.add_argument("--out-dir", required=True)
    p.add_argument("--compact-dir", default=None)
    p = sub.add_parser("plan")
    p.add_argument("--config", required=True)
    p.add_argument("--project-root", default=None)
    p.add_argument("--frame", required=True)
    p.add_argument("--expected-frame-sha256", default=None)
    p.add_argument("--seed", type=int, default=SEED)
    p.add_argument("--plan-name", default=PLAN_NAME)
    p.add_argument("--existing-plan-csv", default=None,
                   help="prior frozen plan CSV to continue from (skips used repo ids)")
    p.add_argument("--expected-existing-plan-sha256", default=None)
    p.add_argument("--continued-from-plan", default=None,
                   help="label of the prior plan recorded in summary")
    p.add_argument("--task", default="025")
    p.add_argument("--batches", type=int, default=BATCHES)
    p.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    p.add_argument("--target-slots", type=int, default=TARGET_SLOTS)
    p.add_argument("--general-slots", type=int, default=GENERAL_SLOTS)
    p.add_argument("--target-accepted", type=int, default=TARGET_ACCEPTED)
    p.add_argument("--max-attempts", type=int, default=MAX_ATTEMPTS)
    p.add_argument("--timestamp", default=f"{REFERENCE_DATE}T00:00:00Z")
    p.add_argument("--out-dir", required=True)
    p.add_argument("--compact-dir", default=None)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.command == "frame":
        build_frame(args)
    elif args.command == "plan":
        build_plan(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
