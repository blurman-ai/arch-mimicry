"""Current catalog status: queue, decisions, cohorts, disk and API usage."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from . import budget, db
from .config import Config


def collect_status(conn: sqlite3.Connection, cfg: Config) -> dict[str, Any]:
    repos_total = conn.execute("SELECT COUNT(*) AS c FROM repos").fetchone()["c"]
    by_status: dict[str, int] = {}
    for row in conn.execute("SELECT status, COUNT(*) AS c FROM repos GROUP BY status ORDER BY status"):
        by_status[row["status"]] = int(row["c"])
    by_lang: dict[str, dict[str, int]] = {}
    for row in conn.execute(
        "SELECT COALESCE(lang_group, 'unknown') AS g, status, COUNT(*) AS c FROM repos GROUP BY g, status"
    ):
        by_lang.setdefault(row["g"], {})[row["status"]] = int(row["c"])
    by_cohort: dict[str, int] = {}
    for row in conn.execute(
        """
        SELECT cohort, COUNT(*) AS c FROM repos
         WHERE status IN ('screened', 'accepted', 'rejected')
           AND status_reason NOT LIKE 'excluded%'
         GROUP BY cohort ORDER BY cohort
        """
    ):
        by_cohort[row["cohort"]] = int(row["c"])
    cohorted_total: dict[str, int] = {}
    for row in conn.execute("SELECT cohort, COUNT(*) AS c FROM repos GROUP BY cohort ORDER BY cohort"):
        cohorted_total[row["cohort"]] = int(row["c"])

    now = db.utc_now()
    now_dt = datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    cutoff = (now_dt - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    eligible = conn.execute(
        """
        SELECT COUNT(*) AS c FROM repos
         WHERE status = 'candidate' AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
        """,
        (now,),
    ).fetchone()["c"]
    scheduled = conn.execute(
        "SELECT COUNT(*) AS c FROM repos WHERE status = 'candidate' AND next_attempt_at > ?",
        (now,),
    ).fetchone()["c"]
    screening_now = conn.execute(
        "SELECT COUNT(*) AS c FROM repos WHERE status = 'screening'"
    ).fetchone()["c"]

    rejections: dict[str, int] = {}
    for row in conn.execute(
        "SELECT status_reason, COUNT(*) AS c FROM repos WHERE status = 'rejected' GROUP BY status_reason"
    ):
        rejections[row["status_reason"]] = int(row["c"])
    failures: dict[str, int] = {}
    for row in conn.execute(
        "SELECT status_reason, COUNT(*) AS c FROM repos WHERE status = 'failed' GROUP BY status_reason"
    ):
        failures[row["status_reason"]] = int(row["c"])
    recent_errors = [
        {
            "id": row["id"], "full_name": row["full_name"], "status": row["status"],
            "reason": row["status_reason"], "last_error": row["last_error"],
            "attempts": row["attempts"],
        }
        for row in conn.execute(
            """
            SELECT id, full_name, status, status_reason, last_error, attempts
              FROM repos WHERE last_error IS NOT NULL
             ORDER BY status_changed_at DESC, id DESC LIMIT 10
            """
        )
    ]

    cells: dict[str, dict[str, int]] = {}
    for kind in ("swallowed_error", "deep_if", "dep_cycle"):
        present = absent = 0
        for row in conn.execute(
            """
            SELECT m.value_json FROM measurements m JOIN repos r ON r.id = m.repo_id
             WHERE m.key = 'screen_bundle' AND m.status = 'ok' AND r.status = 'accepted'
            """
        ):
            bundle = json.loads(row["value_json"])
            if bundle["signals"][kind]["present"]:
                present += 1
            else:
                absent += 1
        cells[kind] = {"present": present, "absent": absent}

    api: dict[str, Any] = {"total_requests": conn.execute(
        "SELECT COUNT(*) AS c FROM api_usage").fetchone()["c"]}
    api["by_resource_status"] = [
        {"resource": row["resource"], "status": row["status"], "calls": int(row["c"])}
        for row in conn.execute(
            "SELECT resource, status, COUNT(*) AS c FROM api_usage GROUP BY resource, status ORDER BY resource, status"
        )
    ]
    last = conn.execute(
        "SELECT ts, endpoint, status, remaining FROM api_usage ORDER BY id DESC LIMIT 1"
    ).fetchone()
    api["last_request"] = dict(last) if last else None

    search_runs: dict[str, int] = {}
    for row in conn.execute("SELECT status, COUNT(*) AS c FROM search_runs GROUP BY status"):
        search_runs[row["status"]] = int(row["c"])
    last_select = conn.execute(
        "SELECT stats_json FROM analysis_runs WHERE command = 'select' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    select_stats = json.loads(last_select["stats_json"]) if last_select else None
    last_run = conn.execute(
        "SELECT command, started_at, finished_at, stats_json FROM analysis_runs ORDER BY id DESC LIMIT 1"
    ).fetchone()
    samples = {
        "commit_rows": conn.execute("SELECT COUNT(*) AS c FROM commit_samples").fetchone()["c"],
        "repos_sampled": conn.execute(
            "SELECT COUNT(DISTINCT repo_id) AS c FROM commit_samples").fetchone()["c"],
        "measurements": conn.execute("SELECT COUNT(*) AS c FROM measurements").fetchone()["c"],
    }

    arrived_by_status: dict[str, int] = {}
    for row in conn.execute(
        "SELECT status, COUNT(*) AS c FROM repos WHERE discovered_at >= ? "
        "GROUP BY status ORDER BY status",
        (cutoff,),
    ):
        arrived_by_status[row["status"]] = int(row["c"])
    arrived_by_cohort: dict[str, int] = {}
    for row in conn.execute(
        "SELECT cohort, COUNT(*) AS c FROM repos WHERE discovered_at >= ? "
        "GROUP BY cohort ORDER BY cohort",
        (cutoff,),
    ):
        arrived_by_cohort[row["cohort"]] = int(row["c"])
    arrived_repos = conn.execute(
        "SELECT COUNT(*) AS c FROM repos WHERE discovered_at >= ?", (cutoff,)
    ).fetchone()["c"]
    api_24h = conn.execute(
        "SELECT COUNT(*) AS c FROM api_usage WHERE ts >= ?", (cutoff,)
    ).fetchone()["c"]
    api_24h_errors = conn.execute(
        "SELECT COUNT(*) AS c FROM api_usage WHERE ts >= ? "
        "AND (status = 0 OR status >= 400)",
        (cutoff,),
    ).fetchone()["c"]
    api_24h_rows = [
        {"resource": row["resource"], "status": row["status"], "calls": int(row["c"])}
        for row in conn.execute(
            "SELECT resource, status, COUNT(*) AS c FROM api_usage WHERE ts >= ? "
            "GROUP BY resource, status ORDER BY resource, status",
            (cutoff,),
        )
    ]
    step_24h: dict[str, int] = {}
    for row in conn.execute(
        "SELECT state, COUNT(*) AS c FROM background_steps WHERE started_at >= ? "
        "GROUP BY state ORDER BY state",
        (cutoff,),
    ):
        step_24h[row["state"]] = int(row["c"])
    window_states: dict[str, int] = {}
    for row in conn.execute(
        "SELECT state, COUNT(*) AS c FROM search_windows GROUP BY state ORDER BY state"
    ):
        window_states[row["state"]] = int(row["c"])
    step_states: dict[str, int] = {}
    for row in conn.execute(
        "SELECT state, COUNT(*) AS c FROM background_steps GROUP BY state ORDER BY state"
    ):
        step_states[row["state"]] = int(row["c"])
    refresh_due = conn.execute(
        """
        SELECT COUNT(*) AS c FROM repos r
          LEFT JOIN repo_history h ON h.repo_id = r.id
         WHERE r.status = 'accepted'
           AND (h.repo_id IS NULL OR h.next_refresh_at <= ?)
        """,
        (now,),
    ).fetchone()["c"]
    failed_steps = [
        {
            "id": row["id"], "step_key": row["step_key"], "kind": row["kind"],
            "error_code": row["error_code"], "error": row["error"],
            "started_at": row["started_at"], "finished_at": row["finished_at"],
        }
        for row in conn.execute(
            "SELECT id, step_key, kind, error_code, error, started_at, finished_at "
            "FROM background_steps WHERE state = 'failed' "
            "ORDER BY id DESC LIMIT 10"
        )
    ]
    return {
        "repos_total": int(repos_total),
        "by_status": by_status,
        "by_language": by_lang,
        "by_cohort": cohorted_total,
        "screened_by_cohort": by_cohort,
        "queue": {
            "eligible_candidates": int(eligible),
            "scheduled_retries": int(scheduled),
            "screening_in_progress": int(screening_now),
        },
        "rejections": rejections,
        "failures": failures,
        "recent_errors": recent_errors,
        "accepted_cells": cells,
        "selection": select_stats,
        "search_runs": search_runs,
        "samples": samples,
        "api": api,
        "disk": budget.disk_status(cfg, conn),
        "last_24h": {
            "since": cutoff,
            "arrived_repos": int(arrived_repos),
            "arrived_by_status": arrived_by_status,
            "arrived_by_cohort": arrived_by_cohort,
            "api_requests": int(api_24h),
            "api_errors": int(api_24h_errors),
            "api_by_resource_status": api_24h_rows,
            "background_steps": step_24h,
        },
        "background": {
            "windows": window_states,
            "steps": step_states,
            "refresh_due": int(refresh_due),
            "failed_steps_recent": failed_steps,
        },
        "last_run": {
            "command": last_run["command"],
            "started_at": last_run["started_at"],
            "finished_at": last_run["finished_at"],
            "stats": json.loads(last_run["stats_json"]),
        } if last_run else None,
    }


def print_status(status: dict[str, Any]) -> None:
    disk = status["disk"]
    disk_pct = (disk["used_bytes"] / disk["limit_bytes"] * 100) if disk["limit_bytes"] else 0
    last_24h = status["last_24h"]
    background = status["background"]
    print(f"repos: {status['repos_total']}  statuses: {status['by_status']}")
    print(f"last_24h: arrived={last_24h['arrived_repos']} "
          f"statuses={last_24h['arrived_by_status']} "
          f"api_requests={last_24h['api_requests']} api_errors={last_24h['api_errors']} "
          f"steps={last_24h['background_steps']}")
    print(f"queue: {status['queue']}")
    print(f"background: windows={background['windows']} steps={background['steps']} "
          f"refresh_due={background['refresh_due']}")
    print(f"by_language: {json.dumps(status['by_language'], ensure_ascii=False, sort_keys=True)}")
    print(f"by_cohort: {json.dumps(status['by_cohort'], ensure_ascii=False, sort_keys=True)}")
    print(f"rejections: {json.dumps(status['rejections'], ensure_ascii=False, sort_keys=True)}")
    print(f"failures: {json.dumps(status['failures'], ensure_ascii=False, sort_keys=True)}")
    print(f"accepted_cells: {json.dumps(status['accepted_cells'], ensure_ascii=False, sort_keys=True)}")
    if status["selection"]:
        print(f"selection: {json.dumps(status['selection'], ensure_ascii=False, sort_keys=True)}")
    print(f"search_runs: {status['search_runs']}  samples: {status['samples']}")
    print(f"api_requests: {status['api']['total_requests']}  "
          f"by_resource_status: {status['api']['by_resource_status']}")
    print(f"disk: {disk['used_bytes'] / (1024 ** 3):.3f} GiB / "
          f"{disk['limit_bytes'] / (1024 ** 3):.1f} GiB ({disk_pct:.2f}%), "
          f"caches: {disk['repo_count']}")
    for corpus in disk.get("breakdown", []):
        print(f"  corpus {corpus['bytes'] / (1024 ** 3):9.3f} GiB  {corpus['name']}")
    for item in disk["top_repos"][:5]:
        print(f"  {item['bytes'] / (1024 ** 2):8.2f} MiB  {item['full_name']}  [{item['status']}]")
    if status["recent_errors"]:
        print("recent_errors:")
        for item in status["recent_errors"][:5]:
            print(f"  #{item['id']} {item['full_name']} {item['reason']}: {item['last_error']}")
    if background["failed_steps_recent"]:
        print("background_failed_steps:")
        for item in background["failed_steps_recent"][:5]:
            print(f"  {item['step_key']} {item['kind']} "
                  f"{item['error_code']}: {item['error']}")
