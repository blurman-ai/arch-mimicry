"""SQLite catalog storage."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .lifecycle import INITIAL_STATE, Reason

SCHEMA = """
CREATE TABLE IF NOT EXISTS repos (
    id INTEGER PRIMARY KEY,
    full_name TEXT NOT NULL,
    owner TEXT NOT NULL,
    name TEXT NOT NULL,
    html_url TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    language TEXT,
    lang_group TEXT,
    default_branch TEXT,
    head_sha TEXT,
    created_at TEXT,
    pushed_at TEXT,
    gh_updated_at TEXT,
    archived INTEGER NOT NULL,
    is_fork INTEGER NOT NULL,
    is_template INTEGER NOT NULL,
    mirror_url TEXT,
    license TEXT,
    size_kb INTEGER NOT NULL,
    stars INTEGER NOT NULL,
    forks INTEGER NOT NULL,
    topics_json TEXT NOT NULL,
    cohort TEXT NOT NULL,
    cohort_evidence TEXT NOT NULL,
    inclusion_reason TEXT NOT NULL,
    queue_priority INTEGER NOT NULL,
    status TEXT NOT NULL,
    status_reason TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    next_attempt_at TEXT,
    last_error TEXT,
    screened_at TEXT,
    catalog_updated_at TEXT NOT NULL,
    discovered_at TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_repos_status ON repos(status, queue_priority, id);

CREATE TABLE IF NOT EXISTS repo_transitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id INTEGER NOT NULL REFERENCES repos(id),
    from_status TEXT NOT NULL,
    to_status TEXT NOT NULL,
    reason TEXT NOT NULL,
    changed_at TEXT NOT NULL,
    detail_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS search_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy TEXT NOT NULL,
    query TEXT NOT NULL,
    params_json TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    total_count INTEGER,
    pages_fetched INTEGER NOT NULL DEFAULT 0,
    error TEXT
);

CREATE TABLE IF NOT EXISTS search_hits (
    run_id INTEGER NOT NULL REFERENCES search_runs(id),
    repo_id INTEGER NOT NULL REFERENCES repos(id),
    position INTEGER NOT NULL,
    PRIMARY KEY (run_id, repo_id)
);

CREATE TABLE IF NOT EXISTS api_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    resource TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    status INTEGER NOT NULL,
    limit_value INTEGER,
    remaining INTEGER,
    cost INTEGER NOT NULL DEFAULT 1,
    error TEXT
);

CREATE TABLE IF NOT EXISTS measurements (
    repo_id INTEGER NOT NULL REFERENCES repos(id),
    key TEXT NOT NULL,
    cache_key TEXT NOT NULL,
    status TEXT NOT NULL,
    value_json TEXT NOT NULL,
    analyzer_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (repo_id, key)
);

CREATE TABLE IF NOT EXISTS file_classifications (
    repo_id INTEGER NOT NULL REFERENCES repos(id),
    sha TEXT NOT NULL,
    path TEXT NOT NULL,
    category TEXT NOT NULL,
    reason TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    loc INTEGER NOT NULL,
    PRIMARY KEY (repo_id, sha, path)
);

CREATE TABLE IF NOT EXISTS commit_samples (
    repo_id INTEGER NOT NULL REFERENCES repos(id),
    sha TEXT NOT NULL,
    committed_at TEXT NOT NULL,
    attribution_kind TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    added_own_lines INTEGER NOT NULL,
    new_swallowed INTEGER NOT NULL,
    new_deep_if INTEGER NOT NULL,
    new_cycle_imports INTEGER NOT NULL,
    local_context_json TEXT NOT NULL,
    diff_meta_json TEXT NOT NULL,
    new_gross_swallowed INTEGER NOT NULL DEFAULT 0,
    removed_swallowed INTEGER NOT NULL DEFAULT 0,
    net_swallowed INTEGER NOT NULL DEFAULT 0,
    touched_existing_swallowed INTEGER NOT NULL DEFAULT 0,
    new_gross_deep_if INTEGER NOT NULL DEFAULT 0,
    removed_deep_if INTEGER NOT NULL DEFAULT 0,
    net_deep_if INTEGER NOT NULL DEFAULT 0,
    touched_existing_deep_if INTEGER NOT NULL DEFAULT 0,
    scc_new INTEGER NOT NULL DEFAULT 0,
    scc_grown INTEGER NOT NULL DEFAULT 0,
    edge_in_existing_scc INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (repo_id, sha)
);

CREATE TABLE IF NOT EXISTS analysis_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    command TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    params_json TEXT NOT NULL,
    stats_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS search_streams (
    strategy_name TEXT NOT NULL,
    date_field TEXT NOT NULL,
    lang_group TEXT NOT NULL,
    base_query TEXT NOT NULL,
    cursor_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (strategy_name, date_field)
);

CREATE TABLE IF NOT EXISTS search_windows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_name TEXT NOT NULL,
    lang_group TEXT NOT NULL,
    date_field TEXT NOT NULL,
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    query TEXT NOT NULL,
    state TEXT NOT NULL,
    next_page INTEGER NOT NULL DEFAULT 1,
    pages_fetched INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    search_run_id INTEGER REFERENCES search_runs(id),
    total_count INTEGER,
    hits INTEGER NOT NULL DEFAULT 0,
    new_repos INTEGER NOT NULL DEFAULT 0,
    rejected_new INTEGER NOT NULL DEFAULT 0,
    error_code TEXT,
    error TEXT,
    next_attempt_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(strategy_name, date_field, window_start, window_end)
);
CREATE INDEX IF NOT EXISTS idx_search_windows_state
    ON search_windows(state, next_attempt_at, id);

CREATE TABLE IF NOT EXISTS background_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    step_key TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    state TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    error_code TEXT,
    error TEXT,
    summary_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_background_steps_state
    ON background_steps(state, id);

CREATE TABLE IF NOT EXISTS screening_plan (
    repo_id INTEGER PRIMARY KEY REFERENCES repos(id),
    plan TEXT NOT NULL,
    rank INTEGER NOT NULL,
    batch INTEGER NOT NULL,
    grp TEXT NOT NULL,
    stratum TEXT NOT NULL,
    agent_mark INTEGER NOT NULL,
    stratum_cohort TEXT NOT NULL,
    size_bin TEXT NOT NULL,
    activity TEXT NOT NULL,
    hash_rank TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_screening_plan_order
    ON screening_plan(plan, rank);

CREATE TABLE IF NOT EXISTS repo_history (
    repo_id INTEGER PRIMARY KEY REFERENCES repos(id),
    refresh_seq INTEGER NOT NULL DEFAULT 0,
    next_refresh_at TEXT NOT NULL,
    last_refresh_at TEXT,
    refresh_failures INTEGER NOT NULL DEFAULT 0,
    last_remote_sha TEXT,
    last_local_sha TEXT,
    last_new_commits INTEGER NOT NULL DEFAULT 0,
    last_error_code TEXT,
    last_error TEXT,
    deepen_applied INTEGER NOT NULL DEFAULT 0,
    deepen_seq INTEGER NOT NULL DEFAULT 0,
    deepen_failures INTEGER NOT NULL DEFAULT 0,
    deepen_next_at TEXT,
    history_complete INTEGER NOT NULL DEFAULT 0,
    last_deepen_at TEXT,
    last_deepen_error_code TEXT,
    last_deepen_error TEXT,
    updated_at TEXT NOT NULL
);
"""


COUNTER_COLUMNS = (
    "new_gross_swallowed",
    "removed_swallowed",
    "net_swallowed",
    "touched_existing_swallowed",
    "new_gross_deep_if",
    "removed_deep_if",
    "net_deep_if",
    "touched_existing_deep_if",
    "scc_new",
    "scc_grown",
    "edge_in_existing_scc",
)


def _migrate_commit_samples(conn: sqlite3.Connection) -> None:
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(commit_samples)")}
    missing = [column for column in COUNTER_COLUMNS if column not in existing]
    for column in missing:
        conn.execute(
            f"ALTER TABLE commit_samples ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0"
        )
    if missing:
        conn.commit()


def _migrate_repos_discovered_at(conn: sqlite3.Connection) -> None:
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(repos)")}
    if "discovered_at" in existing:
        return
    conn.execute("ALTER TABLE repos ADD COLUMN discovered_at TEXT NOT NULL DEFAULT ''")
    # One-time backfill for catalogs created before the column existed: the
    # discovery event was written once to repo_transitions at insert time.
    conn.execute(
        """
        UPDATE repos SET discovered_at = COALESCE(
            (SELECT MIN(rt.changed_at) FROM repo_transitions rt
              WHERE rt.repo_id = repos.id AND rt.from_status = ''
                AND rt.reason = 'discovered'),
            (SELECT MIN(rt.changed_at) FROM repo_transitions rt WHERE rt.repo_id = repos.id),
            status_changed_at)
         WHERE discovered_at = ''
        """
    )
    conn.commit()


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(cfg, readonly: bool = False) -> sqlite3.Connection:
    db_path = cfg.paths.catalog_db
    if not db_path.is_absolute():
        db_path = cfg.root / db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if readonly and not db_path.exists():
        raise FileNotFoundError(f"catalog database does not exist: {db_path}")
    if readonly:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
    else:
        conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if not readonly:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        _migrate_commit_samples(conn)
        _migrate_repos_discovered_at(conn)
    return conn


def insert_repo(
    conn: sqlite3.Connection,
    metadata: dict[str, Any],
    *,
    lang_group: str | None,
    cohort: str,
    cohort_evidence: str,
    inclusion_reason: str,
    queue_priority: int,
    now: str | None = None,
) -> tuple[int, bool]:
    """Insert once by stable GitHub id. Returns (repo_id, created)."""
    ts = now or utc_now()
    repo_id = int(metadata["id"])
    existing = conn.execute("SELECT id FROM repos WHERE id = ?", (repo_id,)).fetchone()
    if existing is not None:
        return repo_id, False
    topics = metadata["topics"]
    license_block = metadata["license"]
    conn.execute(
        """
        INSERT INTO repos(
            id, full_name, owner, name, html_url, description, language, lang_group,
            default_branch, created_at, pushed_at, gh_updated_at, archived, is_fork,
            is_template, mirror_url, license, size_kb, stars, forks, topics_json,
            cohort, cohort_evidence, inclusion_reason, queue_priority,
            status, status_reason, status_changed_at, attempts, catalog_updated_at,
            discovered_at, metadata_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
        """,
        (
            repo_id,
            metadata["full_name"],
            metadata["owner"]["login"],
            metadata["name"],
            metadata["html_url"],
            metadata["description"],
            metadata["language"],
            lang_group,
            metadata["default_branch"],
            metadata["created_at"],
            metadata["pushed_at"],
            metadata["updated_at"],
            1 if metadata["archived"] else 0,
            1 if metadata["fork"] else 0,
            1 if metadata["is_template"] else 0,
            metadata["mirror_url"],
            None if license_block is None else license_block["spdx_id"],
            metadata["size"],
            metadata["stargazers_count"],
            metadata["forks_count"],
            json.dumps(topics, ensure_ascii=False),
            cohort,
            cohort_evidence,
            inclusion_reason,
            queue_priority,
            INITIAL_STATE.value,
            Reason.DISCOVERED.value,
            ts,
            ts,
            ts,
            json.dumps(metadata, ensure_ascii=False, sort_keys=True),
        ),
    )
    conn.execute(
        """
        INSERT INTO repo_transitions(repo_id, from_status, to_status, reason, changed_at, detail_json)
        VALUES (?, '', ?, ?, ?, '{}')
        """,
        (repo_id, INITIAL_STATE.value, Reason.DISCOVERED.value, ts),
    )
    return repo_id, True


def record_api_usage(
    conn: sqlite3.Connection,
    *,
    resource: str,
    endpoint: str,
    status: int,
    limit_value: int | None,
    remaining: int | None,
    error: str | None = None,
    now: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO api_usage(ts, resource, endpoint, status, limit_value, remaining, error)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (now or utc_now(), resource, endpoint, status, limit_value, remaining, error),
    )


def get_measurement(conn: sqlite3.Connection, repo_id: int, key: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM measurements WHERE repo_id = ? AND key = ?", (repo_id, key)
    ).fetchone()


def put_measurement(
    conn: sqlite3.Connection,
    repo_id: int,
    key: str,
    cache_key: str,
    status: str,
    value: Any,
    analyzer_version: str,
    *,
    now: str | None = None,
) -> None:
    if status not in ("ok", "not_observable", "error"):
        raise ValueError(f"unknown measurement status: {status!r}")
    ts = now or utc_now()
    conn.execute(
        """
        INSERT INTO measurements(repo_id, key, cache_key, status, value_json,
                                 analyzer_version, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(repo_id, key) DO UPDATE SET
            cache_key = excluded.cache_key,
            status = excluded.status,
            value_json = excluded.value_json,
            analyzer_version = excluded.analyzer_version,
            updated_at = excluded.updated_at
        """,
        (repo_id, key, cache_key, status, json.dumps(value, ensure_ascii=False, sort_keys=True),
         analyzer_version, ts, ts),
    )


def start_run(conn: sqlite3.Connection, command: str, params: dict[str, Any]) -> int:
    cur = conn.execute(
        "INSERT INTO analysis_runs(command, started_at, params_json, stats_json) VALUES (?, ?, ?, '{}')",
        (command, utc_now(), json.dumps(params, ensure_ascii=False, sort_keys=True)),
    )
    conn.commit()
    return int(cur.lastrowid)


def finish_run(conn: sqlite3.Connection, run_id: int, stats: dict[str, Any]) -> None:
    conn.execute(
        "UPDATE analysis_runs SET finished_at = ?, stats_json = ? WHERE id = ?",
        (utc_now(), json.dumps(stats, ensure_ascii=False, sort_keys=True), run_id),
    )
    conn.commit()


def db_path_for(cfg) -> Path:
    p = cfg.paths.catalog_db
    return p if p.is_absolute() else cfg.root / p
