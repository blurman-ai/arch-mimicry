#!/usr/bin/env python3
"""#022: cheap analysis of new catalog arrivals, without LLM or network.

Reads a catalog snapshot and frozen sample manifests, summarises arrivals since
wave 1 and produces a compact CSV with screening metrics for new repositories.
The `pick-sample` command selects a deterministic bounded subset of new
candidates in a copy of the catalog (sets queue_priority=-1 for them).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

FROZEN_MANIFESTS = ("pilot_manifest.csv", "wave1_manifest.csv", "wave1_holdout.csv")
KINDS = ("swallowed_error", "deep_if", "dep_cycle")
WAVE1_START = "2026-12-19T15:20:00Z"
DEFAULT_SNAPSHOT_AT = "2026-12-19T23:11:00Z"
RECOMMEND_TOP = 12

# Deterministic stratified sample of new candidates outside frozen waves:
# (lang_group, cohort, count, max_size_kb)
SAMPLE_PLAN: tuple[tuple[str, str, int, int], ...] = (
    ("python", "ai_native", 12, 15000),
    ("python", "vibe_small", 12, 15000),
    ("python", "mature_human", 4, 15000),
    ("python", "young_other", 2, 30000),
    ("ts_js", "ai_native", 10, 15000),
    ("ts_js", "vibe_small", 10, 15000),
    ("ts_js", "mature_human", 3, 15000),
    ("ts_js", "young_other", 1, 30000),
    ("cpp", "vibe_small", 5, 15000),
    ("cpp", "mature_human", 1, 15000),
)

CSV_COLUMNS = [
    "repo_id", "full_name", "language", "lang_group", "cohort", "status",
    "status_reason", "source", "discovered_at", "size_kb", "stars", "attempts",
    "own_loc", "own_files", "own_bytes", "direct_agent_commits",
    "inferred_agent_commits", "non_ai_automation_commits", "commits_in_year",
    "assistant_files", "assistant_files_names", "swallowed_error",
    "swallowed_error_occurrences", "deep_if", "deep_if_occurrences",
    "dep_cycle", "dep_cycle_cycles", "dep_cycle_cyclic_files",
    "test_files", "test_loc", "generated_files", "generated_loc",
    "vendor_files", "vendor_loc", "docs_files", "docs_loc", "example_files",
    "example_loc", "excluded_loc", "parse_errors", "syntactic_errors",
    "unresolved_imports", "checker_eslint", "checker_ruff",
    "checker_clang_tidy", "checker_ci_workflow", "decision_reason",
    "promise_score", "recommendation", "last_error",
]


def _parse_iso(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_frozen(samples_dir: Path) -> tuple[set[int], set[str]]:
    ids: set[int] = set()
    names: set[str] = set()
    for manifest in FROZEN_MANIFESTS:
        path = samples_dir / manifest
        with path.open(encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            fields = reader.fieldnames or []
            if "id" not in fields or "full_name" not in fields:
                raise SystemExit(f"{path}: expected columns id and full_name")
            for row in reader:
                if not row["id"].strip() or not row["full_name"].strip():
                    raise SystemExit(f"{path}: empty id or full_name")
                ids.add(int(row["id"]))
                names.add(row["full_name"].strip())
    return ids, names


def _connect_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _connect_rw(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _median(values: list[float]) -> float | int | None:
    if not values:
        return None
    value = statistics.median(values)
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _repo_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def _fetch_repos(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, full_name, language, lang_group, cohort, cohort_evidence,
               status, status_reason, attempts, next_attempt_at, last_error,
               size_kb, stars, archived, created_at, pushed_at, discovered_at,
               queue_priority, screened_at, inclusion_reason
          FROM repos ORDER BY id ASC
        """
    ).fetchall()
    return [_repo_dict(row) for row in rows]


def _fetch_bundles(conn: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    bundles: dict[int, dict[str, Any]] = {}
    rows = conn.execute(
        """
        SELECT repo_id, value_json FROM measurements
         WHERE key = 'screen_bundle' AND status = 'ok'
         ORDER BY repo_id ASC
        """
    ).fetchall()
    for row in rows:
        try:
            bundles[int(row["repo_id"])] = json.loads(row["value_json"])
        except json.JSONDecodeError as exc:
            raise SystemExit(
                f"bad screen_bundle JSON for repo {row['repo_id']}: {exc}"
            ) from exc
    return bundles


def _counter_dict(counter: Counter) -> dict[str, int]:
    return {str(key): int(counter[key]) for key in sorted(counter, key=lambda k: (-counter[k], str(k)))}


def _pair_counter(counter: Counter) -> dict[str, int]:
    return {
        f"{a or 'null'}|{b or 'null'}": int(count)
        for (a, b), count in sorted(counter.items(), key=lambda item: (str(item[0][0]), str(item[0][1])))
    }


def _exclusion_categories(bundle: dict[str, Any]) -> dict[str, dict[str, int]]:
    totals: dict[str, dict[str, int]] = defaultdict(lambda: {"files": 0, "loc": 0})
    excluded = bundle.get("excluded_by_reason") or {}
    if not isinstance(excluded, dict):
        return {}
    for key, value in excluded.items():
        category = str(key).split(":", 1)[0]
        if not isinstance(value, dict):
            continue
        totals[category]["files"] += int(value.get("files", 0) or 0)
        totals[category]["loc"] += int(value.get("loc", 0) or 0)
    return {key: dict(totals[key]) for key in sorted(totals)}


def _checker_present(bundle: dict[str, Any], name: str) -> int:
    checkers = bundle.get("checkers") or {}
    item = checkers.get(name) if isinstance(checkers, dict) else None
    if isinstance(item, dict):
        return int(bool(item.get("present")))
    return 0


def _signal_entry(bundle: dict[str, Any], kind: str) -> dict[str, Any]:
    signals = bundle.get("signals") or {}
    entry = signals.get(kind) if isinstance(signals, dict) else None
    return entry if isinstance(entry, dict) else {}


def _promise_score(row: dict[str, Any]) -> int:
    """Transparent heuristic for the short list of new screened codebases."""
    score = 0
    if row["cohort"] in ("ai_native", "ai_later"):
        score += 3
    if row["assistant_files"]:
        score += 2
    if row["dep_cycle"]:
        score += 2
    if row["swallowed_error"]:
        score += 1
    if row["deep_if"]:
        score += 1
    if row["direct_agent_commits"] >= 20:
        score += 1
    if row["direct_agent_commits"] >= 100:
        score += 1
    if 500 <= row["own_loc"] <= 100000:
        score += 1
    elif row["own_loc"] > 300000:
        score -= 2
    return score


def _row_from_bundle(
    repo: dict[str, Any],
    bundle: dict[str, Any],
    source: str,
) -> dict[str, Any]:
    agent = bundle.get("agent_commits") or {}
    if not isinstance(agent, dict):
        agent = {}
    signals = {kind: _signal_entry(bundle, kind) for kind in KINDS}
    excluded = _exclusion_categories(bundle)
    assistant = bundle.get("assistant_files") or []
    if not isinstance(assistant, list):
        assistant = []
    decision = bundle.get("decision") or {}
    decision_reason = decision.get("reason") if isinstance(decision, dict) else None
    decision_reason = decision_reason or repo["status_reason"]
    cycles = signals["dep_cycle"].get("cycles", 0)
    cyclic_files = signals["dep_cycle"].get("cyclic_files", [])
    row = {
        "repo_id": int(repo["id"]),
        "full_name": repo["full_name"],
        "language": repo["language"] or "",
        "lang_group": repo["lang_group"] or "",
        "cohort": repo["cohort"],
        "status": repo["status"],
        "status_reason": repo["status_reason"],
        "source": source,
        "discovered_at": repo["discovered_at"],
        "size_kb": repo["size_kb"],
        "stars": repo["stars"],
        "attempts": repo["attempts"],
        "own_loc": int(bundle.get("own_loc", 0) or 0),
        "own_files": int(bundle.get("own_files", 0) or 0),
        "own_bytes": int(bundle.get("own_bytes", 0) or 0),
        "direct_agent_commits": int(agent.get("direct", 0) or 0),
        "inferred_agent_commits": int(agent.get("inferred", 0) or 0),
        "non_ai_automation_commits": int(agent.get("non_ai", 0) or 0),
        "commits_in_year": int(agent.get("commits_in_year", 0) or 0),
        "assistant_files": len(assistant),
        "assistant_files_names": ";".join(str(item) for item in assistant[:10]),
        "swallowed_error": int(bool(signals["swallowed_error"].get("present"))),
        "swallowed_error_occurrences": int(signals["swallowed_error"].get("occurrences", 0) or 0),
        "deep_if": int(bool(signals["deep_if"].get("present"))),
        "deep_if_occurrences": int(signals["deep_if"].get("occurrences", 0) or 0),
        "dep_cycle": int(bool(signals["dep_cycle"].get("present"))),
        "dep_cycle_cycles": int(cycles or 0),
        "dep_cycle_cyclic_files": len(cyclic_files) if isinstance(cyclic_files, list) else 0,
        "test_files": excluded.get("test", {}).get("files", 0),
        "test_loc": excluded.get("test", {}).get("loc", 0),
        "generated_files": excluded.get("generated", {}).get("files", 0),
        "generated_loc": excluded.get("generated", {}).get("loc", 0),
        "vendor_files": excluded.get("vendor", {}).get("files", 0),
        "vendor_loc": excluded.get("vendor", {}).get("loc", 0),
        "docs_files": excluded.get("docs", {}).get("files", 0),
        "docs_loc": excluded.get("docs", {}).get("loc", 0),
        "example_files": excluded.get("example", {}).get("files", 0),
        "example_loc": excluded.get("example", {}).get("loc", 0),
        "excluded_loc": int(bundle.get("excluded_loc", 0) or 0),
        "parse_errors": int(bundle.get("parse_errors", 0) or 0),
        "syntactic_errors": int(bundle.get("syntactic_errors", 0) or 0),
        "unresolved_imports": int(bundle.get("unresolved_imports", 0) or 0),
        "checker_eslint": _checker_present(bundle, "eslint"),
        "checker_ruff": _checker_present(bundle, "ruff"),
        "checker_clang_tidy": _checker_present(bundle, "clang_tidy"),
        "checker_ci_workflow": _checker_present(bundle, "ci_workflow"),
        "decision_reason": decision_reason,
        "last_error": repo.get("last_error") or "",
    }
    row["promise_score"] = _promise_score(row)
    row["recommendation"] = "eligible_reserve" if repo["status"] == "screened" else "not_eligible"
    return row


def _failure_row(repo: dict[str, Any], source: str) -> dict[str, Any]:
    row = {column: 0 for column in CSV_COLUMNS}
    row.update({
        "repo_id": int(repo["id"]),
        "full_name": repo["full_name"],
        "language": repo["language"] or "",
        "lang_group": repo["lang_group"] or "",
        "cohort": repo["cohort"],
        "status": repo["status"],
        "status_reason": repo["status_reason"],
        "source": source,
        "discovered_at": repo["discovered_at"],
        "size_kb": repo["size_kb"],
        "stars": repo["stars"],
        "attempts": repo["attempts"],
        "last_error": repo.get("last_error") or "",
        "decision_reason": repo["status_reason"],
        "recommendation": "attempt_failed",
    })
    return row


def _aggregate_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"repos": 0}
    own_loc = [int(row["own_loc"]) for row in rows]
    own_files = [int(row["own_files"]) for row in rows]
    direct = [int(row["direct_agent_commits"]) for row in rows]
    inferred = [int(row["inferred_agent_commits"]) for row in rows]
    by_status = Counter(row["status"] for row in rows)
    by_reason = Counter(f"{row['status']}:{row['status_reason']}" for row in rows)
    signals = {}
    for kind in KINDS:
        present = sum(1 for row in rows if row[kind])
        if kind == "dep_cycle":
            signals[kind] = {
                "present_repos": present,
                "cycles_sum": sum(int(row["dep_cycle_cycles"]) for row in rows),
                "cyclic_files_sum": sum(int(row["dep_cycle_cyclic_files"]) for row in rows),
            }
        else:
            signals[kind] = {
                "present_repos": present,
                "occurrences_sum": sum(
                    int(row[f"{kind}_occurrences"]) for row in rows
                ),
            }
    excluded_totals: dict[str, dict[str, int]] = {}
    for category in ("test", "generated", "vendor", "docs", "example", "config"):
        files = sum(int(row[f"{category}_files"]) for row in rows) if f"{category}_files" in rows[0] else 0
        loc = sum(int(row[f"{category}_loc"]) for row in rows) if f"{category}_loc" in rows[0] else 0
        if files or loc:
            excluded_totals[category] = {"files": files, "loc": loc}
    return {
        "repos": len(rows),
        "by_status": _counter_dict(by_status),
        "by_status_reason": _counter_dict(by_reason),
        "by_lang_group": _counter_dict(Counter(row["lang_group"] for row in rows)),
        "by_cohort": _counter_dict(Counter(row["cohort"] for row in rows)),
        "own_loc": {
            "sum": sum(own_loc), "median": _median(own_loc),
            "min": min(own_loc), "max": max(own_loc),
        },
        "own_files": {"sum": sum(own_files), "median": _median(own_files)},
        "own_bytes_sum": sum(int(row["own_bytes"]) for row in rows),
        "excluded_loc_sum": sum(int(row["excluded_loc"]) for row in rows),
        "direct_agent_commits": {
            "sum": sum(direct), "median": _median(direct),
            "max": max(direct), "repos_ge_5": sum(1 for value in direct if value >= 5),
            "repos_gt_0": sum(1 for value in direct if value > 0),
        },
        "inferred_agent_commits": {
            "sum": sum(inferred), "median": _median(inferred),
            "max": max(inferred),
        },
        "non_ai_automation_commits_sum": sum(
            int(row["non_ai_automation_commits"]) for row in rows
        ),
        "assistant_files_repos": sum(1 for row in rows if row["assistant_files"]),
        "assistant_files_total": sum(int(row["assistant_files"]) for row in rows),
        "signals": signals,
        "excluded_by_category": excluded_totals,
        "parse_errors": {
            "repos": sum(1 for row in rows if int(row["parse_errors"]) > 0),
            "sum": sum(int(row["parse_errors"]) for row in rows),
        },
        "syntactic_errors": {
            "repos": sum(1 for row in rows if int(row["syntactic_errors"]) > 0),
            "sum": sum(int(row["syntactic_errors"]) for row in rows),
        },
        "unresolved_imports_sum": sum(int(row["unresolved_imports"]) for row in rows),
        "checkers_present": {
            name: sum(int(row[f"checker_{name}"]) for row in rows)
            for name in ("eslint", "ruff", "clang_tidy", "ci_workflow")
        },
        "decision_reasons": _counter_dict(Counter(
            str(row["decision_reason"]) for row in rows
        )),
    }


def _arrival_block(repos: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "count": len(repos),
        "min_discovered_at": min((row["discovered_at"] for row in repos), default=None),
        "max_discovered_at": max((row["discovered_at"] for row in repos), default=None),
        "by_status": _counter_dict(Counter(row["status"] for row in repos)),
        "by_status_reason": _counter_dict(Counter(
            f"{row['status']}:{row['status_reason']}" for row in repos
        )),
        "by_lang_group": _counter_dict(Counter(row["lang_group"] or "unknown" for row in repos)),
        "by_language": _counter_dict(Counter(row["language"] or "null" for row in repos)),
        "by_cohort": _counter_dict(Counter(row["cohort"] for row in repos)),
        "by_cohort_status": _pair_counter(Counter(
            (row["cohort"], row["status"]) for row in repos
        )),
    }


def _snapshot_block(repos: list[dict[str, Any]], snapshot_at: str) -> dict[str, Any]:
    candidates = [row for row in repos if row["status"] == "candidate"]
    eligible = [
        row for row in candidates
        if not row["next_attempt_at"] or row["next_attempt_at"] <= snapshot_at
    ]
    scheduled = [
        row for row in candidates
        if row["next_attempt_at"] and row["next_attempt_at"] > snapshot_at
    ]
    errors = [
        {
            "id": row["id"], "full_name": row["full_name"], "status": row["status"],
            "status_reason": row["status_reason"], "attempts": row["attempts"],
            "last_error": row["last_error"],
        }
        for row in repos if row["last_error"]
    ]
    return {
        "total_repos": len(repos),
        "by_status": _counter_dict(Counter(row["status"] for row in repos)),
        "by_status_reason": _counter_dict(Counter(
            f"{row['status']}:{row['status_reason']}" for row in repos
        )),
        "by_language": _counter_dict(Counter(row["language"] or "null" for row in repos)),
        "by_lang_group": _counter_dict(Counter(row["lang_group"] or "unknown" for row in repos)),
        "by_cohort": _counter_dict(Counter(row["cohort"] for row in repos)),
        "by_cohort_status": _pair_counter(Counter(
            (row["cohort"], row["status"]) for row in repos
        )),
        "queue": {
            "eligible_candidates": len(eligible),
            "scheduled_retries": len(scheduled),
            "screening_in_progress": sum(1 for row in repos if row["status"] == "screening"),
            "candidate_without_attempt": sum(
                1 for row in eligible if row["status_reason"] == "discovered"
            ),
        },
        "rejections": _counter_dict(Counter(
            row["status_reason"] for row in repos if row["status"] == "rejected"
        )),
        "failures": _counter_dict(Counter(
            row["status_reason"] for row in repos if row["status"] == "failed"
        )),
        "errors_with_last_error": errors,
    }


def _search_block(
    conn: sqlite3.Connection,
    repos: list[dict[str, Any]],
    wave1_start: str,
) -> dict[str, Any]:
    runs = [_repo_dict(row) for row in conn.execute("SELECT * FROM search_runs ORDER BY id")]
    windows = [_repo_dict(row) for row in conn.execute("SELECT * FROM search_windows ORDER BY id")]
    streams = [_repo_dict(row) for row in conn.execute("SELECT * FROM search_streams")]
    api = [_repo_dict(row) for row in conn.execute("SELECT * FROM api_usage ORDER BY id")]
    steps = [_repo_dict(row) for row in conn.execute("SELECT * FROM background_steps ORDER BY id")]
    history = [_repo_dict(row) for row in conn.execute("SELECT * FROM repo_history ORDER BY repo_id")]
    runs_by_status = Counter(row["status"] for row in runs)
    runs_by_status_error = _pair_counter(Counter((row["status"], row["error"] or "") for row in runs))
    initial_runs = [row for row in runs if row["started_at"] < wave1_start]
    background_runs = [row for row in runs if row["started_at"] >= wave1_start]
    windows_by_state = Counter(row["state"] for row in windows)
    windows_by_stream: dict[str, dict[str, int]] = defaultdict(
        lambda: {"windows": 0, "pages_fetched": 0, "hits": 0, "new_repos": 0, "rejected_new": 0}
    )
    for row in windows:
        key = f"{row['strategy_name']}:{row['date_field']}"
        windows_by_stream[key]["windows"] += 1
        for field in ("pages_fetched", "hits", "new_repos", "rejected_new"):
            windows_by_stream[key][field] += int(row[field] or 0)
    top_streams = sorted(
        (
            {"stream": key, **value}
            for key, value in windows_by_stream.items()
        ),
        key=lambda item: (-item["new_repos"], item["stream"]),
    )[:15]
    steps_by_kind_state = Counter(f"{row['kind']}:{row['state']}" for row in steps)
    failed_steps = [
        {
            "id": row["id"], "step_key": row["step_key"], "kind": row["kind"],
            "error_code": row["error_code"], "error": row["error"],
            "started_at": row["started_at"], "finished_at": row["finished_at"],
        }
        for row in steps if row["state"] == "failed"
    ]
    hit_rows = conn.execute(
        """
        SELECT COUNT(*) AS hits, COUNT(DISTINCT repo_id) AS repos
          FROM search_hits
        """
    ).fetchone()
    bg_hit_rows = conn.execute(
        """
        SELECT COUNT(*) AS hits, COUNT(DISTINCT h.repo_id) AS repos
          FROM search_hits h JOIN search_runs r ON r.id = h.run_id
         WHERE r.started_at >= ?
        """,
        (wave1_start,),
    ).fetchone()
    api_rows = _count_calls(api)
    api_errors = [row for row in api if row["status"] == 0 or row["status"] >= 400]
    by_date_field = Counter()
    for row in windows:
        if row["date_field"] == "pushed":
            by_date_field["pushed"] += int(row["new_repos"] or 0)
        elif row["date_field"] == "created":
            by_date_field["created"] += int(row["new_repos"] or 0)
        else:
            by_date_field[row["date_field"]] += int(row["new_repos"] or 0)
    return {
        "runs": {
            "total": len(runs),
            "by_status": _counter_dict(runs_by_status),
            "initial": len(initial_runs),
            "background": len(background_runs),
            "by_status_and_error": runs_by_status_error,
        },
        "search_hits": {
            "total": int(hit_rows["hits"]), "repos": int(hit_rows["repos"]),
            "background_hits": int(bg_hit_rows["hits"]),
            "background_repos": int(bg_hit_rows["repos"]),
        },
        "windows": {
            "count": len(windows),
            "by_state": _counter_dict(windows_by_state),
            "pages_fetched": sum(int(row["pages_fetched"] or 0) for row in windows),
            "hits": sum(int(row["hits"] or 0) for row in windows),
            "new_repos": sum(int(row["new_repos"] or 0) for row in windows),
            "rejected_new": sum(int(row["rejected_new"] or 0) for row in windows),
            "ranges": [
                {"window_start": row[0], "window_end": row[1], "windows": row[2]}
                for row in conn.execute(
                    "SELECT window_start, window_end, COUNT(*) FROM search_windows "
                    "GROUP BY 1, 2 ORDER BY 1"
                )
            ],
            "new_repos_by_date_field": _counter_dict(by_date_field),
            "top_streams": top_streams,
        },
        "streams": {
            "count": len(streams),
            "cursor_values": _counter_dict(Counter(row["cursor_at"] for row in streams)),
        },
        "api_usage": {
            "total": len(api),
            "by_resource_status": api_rows,
            "errors": len(api_errors),
            "error_rows": api_errors[:20],
        },
        "background_steps": {
            "total": len(steps),
            "by_kind_state": _counter_dict(steps_by_kind_state),
            "failed": failed_steps,
        },
        "repo_history": {
            "rows": len(history),
            "refresh_seq_sum": sum(int(row["refresh_seq"] or 0) for row in history),
            "new_commits_sum": sum(int(row["last_new_commits"] or 0) for row in history),
            "failure_rows": sum(int(row["refresh_failures"] or 0) for row in history),
            "last_refresh_max": max(
                (row["last_refresh_at"] for row in history if row["last_refresh_at"]),
                default=None,
            ),
        },
        "discovered_from_db": len(repos),
    }


def _count_calls(api: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts = Counter((row["resource"], row["status"]) for row in api)
    return [
        {"resource": resource, "status": status, "calls": count}
        for (resource, status), count in sorted(counts.items())
    ]


def collect_summary(
    db_path: Path,
    baseline_db_path: Path,
    samples_dir: Path,
    *,
    snapshot_at: str = DEFAULT_SNAPSHOT_AT,
    wave1_start: str = WAVE1_START,
    sample_ids: set[int] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    sample_ids = sample_ids or set()
    snapshot_dt = _parse_iso(snapshot_at)
    cutoff = _iso(snapshot_dt - timedelta(hours=24))
    frozen_ids, frozen_names = load_frozen(samples_dir)

    base_conn = _connect_ro(baseline_db_path)
    work_conn = _connect_ro(db_path)
    try:
        base_repos = _fetch_repos(base_conn)
        work_repos = {int(row["id"]): row for row in _fetch_repos(work_conn)}
        base_repos_by_id = {int(row["id"]): row for row in base_repos}
        base_bundles = _fetch_bundles(base_conn)
        work_bundles = _fetch_bundles(work_conn)
        search = _search_block(base_conn, base_repos, wave1_start)
    finally:
        base_conn.close()
        work_conn.close()

    def is_frozen(repo: dict[str, Any]) -> bool:
        return int(repo["id"]) in frozen_ids or repo["full_name"] in frozen_names

    arrivals = [row for row in base_repos if row["discovered_at"] >= wave1_start]
    arrivals_24h = [row for row in base_repos if row["discovered_at"] >= cutoff]
    live_frozen = [row for row in base_repos if int(row["id"]) in frozen_ids]
    live_frozen_by_name = [row for row in base_repos if row["full_name"] in frozen_names]
    frozen_arrivals = [row for row in arrivals if is_frozen(row)]
    new_outside = [row for row in arrivals if not is_frozen(row)]
    outside_all = [row for row in base_repos if not is_frozen(row)]

    rows: list[dict[str, Any]] = []
    for repo in new_outside:
        repo_id = int(repo["id"])
        if repo_id in base_bundles:
            rows.append(_row_from_bundle(repo, base_bundles[repo_id], "background"))
    # Background also screened 14 older candidates outside frozen manifests;
    # they are not "new arrivals" but are newly screened eligible codebases.
    for repo in base_repos:
        repo_id = int(repo["id"])
        if (
            not is_frozen(repo)
            and repo["discovered_at"] < wave1_start
            and repo["status"] == "screened"
            and repo_id in base_bundles
        ):
            rows.append(_row_from_bundle(repo, base_bundles[repo_id], "background_old"))
    sample_failure_rows: list[dict[str, Any]] = []
    for repo_id in sorted(sample_ids):
        repo = work_repos.get(repo_id)
        if repo is None:
            raise SystemExit(f"sample repo {repo_id} is missing from working database")
        if is_frozen(repo):
            raise SystemExit(f"sample repo {repo_id} is in frozen waves")
        if repo_id in base_bundles:
            raise SystemExit(f"sample repo {repo_id} already had a background bundle")
        if repo_id in work_bundles:
            rows.append(_row_from_bundle(repo, work_bundles[repo_id], "sample_022"))
        elif (
            repo["status"] != base_repos_by_id[repo_id]["status"]
            or int(repo["attempts"]) > int(base_repos_by_id[repo_id]["attempts"])
            or repo["last_error"]
        ):
            failure = _failure_row(repo, "sample_022")
            rows.append(failure)
            sample_failure_rows.append(failure)

    screened_rows = [row for row in rows if row["status"] == "screened"]
    if screened_rows:
        ranked = sorted(
            screened_rows,
            key=lambda row: (-row["promise_score"], row["own_loc"], row["repo_id"]),
        )
        for index, row in enumerate(ranked):
            row["recommendation"] = (
                "next_wave_candidate" if index < RECOMMEND_TOP else "eligible_reserve"
            )
    for row in rows:
        if row["status"] != "screened" and row["recommendation"] == "eligible_reserve":
            row["recommendation"] = "not_eligible"

    metric_rows = [row for row in rows if row["recommendation"] != "attempt_failed"]
    source_rows = {
        "background": [row for row in metric_rows if row["source"] == "background"],
        "background_old": [
            row for row in metric_rows if row["source"] == "background_old"
        ],
        "sample_022": [row for row in metric_rows if row["source"] == "sample_022"],
        "combined": metric_rows,
    }
    background_screened_all = [
        row for row in source_rows["background"] + source_rows["background_old"]
        if row["status"] == "screened"
    ]
    with_metrics = [row for row in metric_rows if row["status"] == "screened"]
    summary = {
        "task": "#022",
        "snapshot_at": snapshot_at,
        "last_24h_since": cutoff,
        "wave1_start": wave1_start,
        "frozen_manifests": list(FROZEN_MANIFESTS),
        "snapshot": _snapshot_block(base_repos, snapshot_at),
        "arrivals_since_wave1": _arrival_block(arrivals),
        "arrivals_last_24h": {
            "since": cutoff,
            **{key: value for key, value in _arrival_block(arrivals_24h).items() if key != "count"},
            "count": len(arrivals_24h),
        },
        "frozen_overlap": {
            "frozen_ids": len(frozen_ids),
            "frozen_names": len(frozen_names),
            "live_matching_frozen_ids": len(live_frozen),
            "live_matching_frozen_names": len(live_frozen_by_name),
            "live_matching_frozen_by_status": _counter_dict(Counter(
                row["status"] for row in live_frozen
            )),
            "live_outside_frozen_total": len(outside_all),
            "live_outside_frozen_by_status": _counter_dict(Counter(
                row["status"] for row in outside_all
            )),
            "arrivals_in_frozen": len(frozen_arrivals),
            "arrivals_in_frozen_by_status": _counter_dict(Counter(
                row["status"] for row in frozen_arrivals
            )),
            "arrivals_outside_frozen": len(new_outside),
            "arrivals_outside_frozen_by_status": _counter_dict(Counter(
                row["status"] for row in new_outside
            )),
            "arrivals_outside_frozen_by_status_reason": _counter_dict(Counter(
                f"{row['status']}:{row['status_reason']}" for row in new_outside
            )),
            "arrivals_outside_frozen_by_lang_group": _counter_dict(Counter(
                row["lang_group"] or "unknown" for row in new_outside
            )),
            "arrivals_outside_frozen_by_cohort": _counter_dict(Counter(
                row["cohort"] for row in new_outside
            )),
            "arrivals_outside_frozen_by_language": _counter_dict(Counter(
                row["language"] or "null" for row in new_outside
            )),
        },
        "search": search,
        "screening": {
            "sample_ids": sorted(sample_ids),
            "background": _aggregate_rows(source_rows["background"]),
            "background_old_screened": _aggregate_rows(source_rows["background_old"]),
            "sample_022": _aggregate_rows(source_rows["sample_022"]),
            "combined": _aggregate_rows(source_rows["combined"]),
            "screened_background_new_arrivals": _aggregate_rows([
                row for row in source_rows["background"] if row["status"] == "screened"
            ]),
            "screened_background_old": _aggregate_rows(source_rows["background_old"]),
            "screened_background": _aggregate_rows(background_screened_all),
            "screened_sample_022": _aggregate_rows([
                row for row in source_rows["sample_022"] if row["status"] == "screened"
            ]),
            "screened_combined": _aggregate_rows(screened_rows),
            "screened_by_lang_group": {
                key: _aggregate_rows([row for row in screened_rows if row["lang_group"] == key])
                for key in sorted({row["lang_group"] for row in screened_rows})
            },
            "screened_by_cohort": {
                key: _aggregate_rows([row for row in screened_rows if row["cohort"] == key])
                for key in sorted({row["cohort"] for row in screened_rows})
            },
            "sample_failures": [
                {
                    "repo_id": row["repo_id"], "full_name": row["full_name"],
                    "status": row["status"], "status_reason": row["status_reason"],
                    "attempts": row["attempts"], "last_error": row["last_error"],
                }
                for row in sample_failure_rows
            ],
            "rows_with_metrics": len(with_metrics),
        },
        "recommended": [
            {
                "repo_id": row["repo_id"],
                "full_name": row["full_name"],
                "language": row["language"],
                "lang_group": row["lang_group"],
                "cohort": row["cohort"],
                "source": row["source"],
                "own_loc": row["own_loc"],
                "own_files": row["own_files"],
                "direct_agent_commits": row["direct_agent_commits"],
                "inferred_agent_commits": row["inferred_agent_commits"],
                "swallowed_error_occurrences": row["swallowed_error_occurrences"],
                "deep_if_occurrences": row["deep_if_occurrences"],
                "dep_cycle_cycles": row["dep_cycle_cycles"],
                "assistant_files_names": row["assistant_files_names"],
                "promise_score": row["promise_score"],
                "reason": (
                    f"cohort={row['cohort']}; signals="
                    f"swallowed={row['swallowed_error']},deep_if={row['deep_if']},"
                    f"dep_cycle={row['dep_cycle']}; direct_agent_commits={row['direct_agent_commits']}; "
                    f"assistant_files={row['assistant_files']}"
                ),
            }
            for row in sorted(
                [row for row in screened_rows if row["recommendation"] == "next_wave_candidate"],
                key=lambda row: (-row["promise_score"], row["own_loc"], row["repo_id"]),
            )
        ],
    }
    rows_sorted = sorted(
        rows,
        key=lambda row: (
            0 if row["status"] == "screened" else 1 if row["recommendation"] == "attempt_failed" else 2,
            -int(row["promise_score"]),
            int(row["own_loc"]),
            int(row["repo_id"]),
        ),
    )
    return summary, rows_sorted


def write_csv(rows: list[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def pick_sample(
    db_path: Path,
    samples_dir: Path,
    out_path: Path,
    *,
    seed: str = "022",
    wave1_start: str = WAVE1_START,
    plan: tuple[tuple[str, str, int, int], ...] = SAMPLE_PLAN,
) -> dict[str, Any]:
    frozen_ids, frozen_names = load_frozen(samples_dir)
    conn = _connect_rw(db_path)
    selected: list[dict[str, Any]] = []
    shortfalls: list[dict[str, Any]] = []
    plan_rows: list[dict[str, Any]] = []
    try:
        for lang_group, cohort, count, max_size_kb in plan:
            candidates = [
                _repo_dict(row) for row in conn.execute(
                    """
                    SELECT id, full_name, lang_group, cohort, size_kb, stars,
                           discovered_at, queue_priority
                      FROM repos
                     WHERE status = 'candidate' AND lang_group = ? AND cohort = ?
                       AND discovered_at >= ? AND size_kb <= ?
                    """,
                    (lang_group, cohort, wave1_start, max_size_kb),
                )
                if int(row["id"]) not in frozen_ids and row["full_name"] not in frozen_names
            ]
            candidates.sort(key=lambda row: (
                hashlib.sha256(f"{seed}:{row['id']}".encode("utf-8")).hexdigest(),
                int(row["id"]),
            ))
            chosen = candidates[:count]
            if len(chosen) < count:
                shortfalls.append({
                    "lang_group": lang_group, "cohort": cohort,
                    "requested": count, "available": len(candidates),
                })
            plan_rows.append({
                "lang_group": lang_group, "cohort": cohort,
                "requested": count, "max_size_kb": max_size_kb,
                "available": len(candidates), "selected": len(chosen),
            })
            for row in chosen:
                selected.append({
                    "id": int(row["id"]),
                    "full_name": row["full_name"],
                    "lang_group": row["lang_group"],
                    "cohort": row["cohort"],
                    "size_kb": int(row["size_kb"]),
                    "stars": int(row["stars"]),
                    "discovered_at": row["discovered_at"],
                    "stratum": f"{lang_group}/{cohort}",
                    "hash_key": hashlib.sha256(
                        f"{seed}:{row['id']}".encode("utf-8")
                    ).hexdigest(),
                })
        selected.sort(key=lambda row: (row["lang_group"], row["cohort"], row["id"]))
        with conn:
            for row in selected:
                conn.execute(
                    "UPDATE repos SET queue_priority = -1 WHERE id = ?",
                    (row["id"],),
                )
    finally:
        conn.close()
    manifest = {
        "task": "#022",
        "seed": seed,
        "wave1_start": wave1_start,
        "rule": (
            "new candidates outside frozen manifests, status=candidate, "
            "deterministic order sha256(seed:repo_id) within lang_group/cohort/size stratum; "
            "chosen rows get queue_priority=-1 in the copy database"
        ),
        "count": len(selected),
        "plan": plan_rows,
        "shortfalls": shortfalls,
        "repos": selected,
        "ids": [row["id"] for row in selected],
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest


def _load_sample_ids(path: Path | None) -> set[int]:
    if path is None:
        return set()
    payload = json.loads(path.read_text(encoding="utf-8"))
    if "ids" in payload and isinstance(payload["ids"], list):
        return {int(value) for value in payload["ids"]}
    if "repos" in payload and isinstance(payload["repos"], list):
        return {int(item["id"]) for item in payload["repos"]}
    raise SystemExit(f"{path}: sample manifest has neither ids nor repos")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("pick-sample", help="select bounded new candidate sample in a DB copy")
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--samples-dir", type=Path, default=Path("data/samples"))
    p.add_argument("--seed", default="022")
    p.add_argument("--wave1-start", default=WAVE1_START)
    p.add_argument("--out", type=Path, required=True)

    p = sub.add_parser("summarize", help="summarize snapshot and export new codebases CSV")
    p.add_argument("--db", type=Path, required=True,
                   help="working DB copy after optional bounded screening")
    p.add_argument("--baseline-db", type=Path, required=True,
                   help="untouched snapshot DB for arrival and background metrics")
    p.add_argument("--samples-dir", type=Path, default=Path("data/samples"))
    p.add_argument("--snapshot-at", default=DEFAULT_SNAPSHOT_AT)
    p.add_argument("--wave1-start", default=WAVE1_START)
    p.add_argument("--sample-manifest", type=Path, default=None)
    p.add_argument("--out-csv", type=Path, required=True)
    p.add_argument("--out-summary", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "pick-sample":
        manifest = pick_sample(
            args.db, args.samples_dir, args.out,
            seed=args.seed, wave1_start=args.wave1_start,
        )
        print(json.dumps({
            "selected": manifest["count"],
            "shortfalls": manifest["shortfalls"],
            "stratified": {
                f"{row['lang_group']}/{row['cohort']}": row["selected"]
                for row in manifest["plan"]
            },
        }, ensure_ascii=False, sort_keys=True))
        return 0
    if args.command == "summarize":
        summary, rows = collect_summary(
            args.db, args.baseline_db, args.samples_dir,
            snapshot_at=args.snapshot_at,
            wave1_start=args.wave1_start,
            sample_ids=_load_sample_ids(args.sample_manifest),
        )
        write_csv(rows, args.out_csv)
        args.out_summary.parent.mkdir(parents=True, exist_ok=True)
        args.out_summary.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(json.dumps({
            "csv_rows": len(rows),
            "snapshot_total": summary["snapshot"]["total_repos"],
            "arrivals_since_wave1": summary["arrivals_since_wave1"]["count"],
            "arrivals_outside_frozen": summary["frozen_overlap"]["arrivals_outside_frozen"],
            "screened_combined": summary["screening"]["screened_combined"]["repos"],
        }, ensure_ascii=False, sort_keys=True))
        return 0
    raise AssertionError("unreachable")


if __name__ == "__main__":
    raise SystemExit(main())
