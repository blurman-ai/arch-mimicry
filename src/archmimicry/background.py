"""Resumable background catalog refresh: windows, screening, history, journal."""
# DECISION 2026-12-19 (владельцем не подтверждено): шаги идут последовательно
# по одному journal-row, окна выровнены по UTC и имеют фиксированную длину из
# config.background, а --deepen-history N задаёт итоговое число дополнительных
# коммитов на принятый репозиторий (повтор с тем же N ничего не делает).
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Callable

from . import budget, db, discovery, git_ops, lifecycle, screening
from .config import Config, Strategy
from .gh import GitHubClient, GitHubError
from .git_ops import GitError
from .lifecycle import Reason, RepoState

ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
DATE_QUALIFIER_RE = re.compile(r"(?:^|\s)(?:pushed|created):\S+")
MAX_BACKOFF_SECONDS = 24 * 3600


class WindowState(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class WindowReason(str, Enum):
    CLAIM = "claim"
    RETRY = "retry"
    COMPLETE = "complete"
    ERROR = "error"


WINDOW_TRANSITIONS: dict[tuple[WindowState, WindowState], frozenset[WindowReason]] = {
    (WindowState.PENDING, WindowState.RUNNING): frozenset({WindowReason.CLAIM}),
    (WindowState.RUNNING, WindowState.DONE): frozenset({WindowReason.COMPLETE}),
    (WindowState.RUNNING, WindowState.FAILED): frozenset({WindowReason.ERROR}),
    (WindowState.FAILED, WindowState.RUNNING): frozenset({WindowReason.RETRY}),
}

WINDOW_DATA_FIELDS = frozenset({
    "next_page", "pages_fetched", "attempts", "search_run_id", "total_count",
    "hits", "new_repos", "rejected_new", "error_code", "error", "next_attempt_at",
})


class StepState(str, Enum):
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class StepReason(str, Enum):
    COMPLETE = "complete"
    ERROR = "error"


STEP_TRANSITIONS: dict[tuple[StepState, StepState], frozenset[StepReason]] = {
    (StepState.RUNNING, StepState.DONE): frozenset({StepReason.COMPLETE}),
    (StepState.RUNNING, StepState.FAILED): frozenset({StepReason.ERROR}),
}


class StepKind(str, Enum):
    SEARCH_PAGE = "search_page"
    SCREEN_REPO = "screen_repo"
    REFRESH_REPO = "refresh_repo"
    DEEPEN_REPO = "deepen_repo"


STEP_KINDS = (
    StepKind.SEARCH_PAGE,
    StepKind.SCREEN_REPO,
    StepKind.REFRESH_REPO,
    StepKind.DEEPEN_REPO,
)


class FailureCode(str, Enum):
    API_ERROR = "api_error"
    MALFORMED_PAYLOAD = "malformed_payload"
    INTERNAL_ERROR = "internal_error"
    GIT_TIMEOUT = "git_timeout"
    GIT_FAILED = "git_failed"
    CACHE_MISSING = "cache_missing"
    INVALID_STATE = "invalid_state"
    DISK_BUDGET_EXCEEDED = "disk_budget_exceeded"


class SearchPayloadError(Exception):
    pass


@dataclass(frozen=True)
class WorkSpec:
    step_id: int
    step_key: str
    kind: StepKind
    payload: dict[str, Any]


@dataclass
class BackgroundStats:
    steps_done: int = 0
    steps_failed: int = 0
    search_pages: int = 0
    windows_done: int = 0
    screened: int = 0
    refreshed: int = 0
    deepened: int = 0
    stopped: bool = False


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime(ISO_FORMAT)


def _parse_iso(raw: str) -> datetime:
    return datetime.strptime(raw, ISO_FORMAT).replace(tzinfo=timezone.utc)


def _from_ts(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime(ISO_FORMAT)


def _window_seconds(cfg: Config) -> int:
    return cfg.background.window_hours * 3600


def _base_query(strategy: Strategy) -> str | None:
    if DATE_QUALIFIER_RE.search(strategy.query) is None:
        return None
    stripped = DATE_QUALIFIER_RE.sub(" ", strategy.query)
    base = " ".join(stripped.split())
    return base or None


def _window_query(base: str, field: str, start: str, end: str) -> str:
    return f"{base} {field}:{start}..{end}"


def _params_json(cfg: Config) -> str:
    return json.dumps({
        "per_page": cfg.limits.search_per_page,
        "pages": cfg.limits.search_pages_per_strategy,
        "sort": "updated",
        "order": "desc",
        "background_window": True,
    }, sort_keys=True)


def sync_windows(conn: sqlite3.Connection, cfg: Config, now: datetime) -> int:
    """Create completed sliding windows for every stream and advance cursors."""
    conn.commit()
    now_ts = int(now.timestamp())
    now_iso = _iso(now)
    window_s = _window_seconds(cfg)
    created = 0
    for strategy in cfg.strategies:
        base = _base_query(strategy)
        if base is None:
            continue
        for field in cfg.background.window_fields:
            cursor_ts = _sync_stream(conn, cfg, strategy, base, field, now_ts, window_s, now_iso)
            while cursor_ts + window_s <= now_ts:
                start = _from_ts(cursor_ts)
                end = _from_ts(cursor_ts + window_s - 1)
                query = _window_query(base, field, start, end)
                with conn:
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO search_windows(
                            strategy_name, lang_group, date_field, window_start,
                            window_end, query, state, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (strategy.name, strategy.lang_group, field, start, end, query,
                         WindowState.PENDING.value, now_iso, now_iso),
                    )
                    conn.execute(
                        """
                        UPDATE search_streams
                           SET cursor_at = ?, base_query = ?, updated_at = ?
                         WHERE strategy_name = ? AND date_field = ?
                        """,
                        (_from_ts(cursor_ts + window_s), base, now_iso,
                         strategy.name, field),
                    )
                created += int(cur.rowcount)
                cursor_ts += window_s
    return created


def _sync_stream(
    conn: sqlite3.Connection,
    cfg: Config,
    strategy: Strategy,
    base: str,
    field: str,
    now_ts: int,
    window_s: int,
    now_iso: str,
) -> int:
    row = conn.execute(
        "SELECT cursor_at, base_query FROM search_streams WHERE strategy_name = ? AND date_field = ?",
        (strategy.name, field),
    ).fetchone()
    if row is not None:
        if row["base_query"] != base:
            with conn:
                conn.execute(
                    "UPDATE search_streams SET base_query = ?, updated_at = ? "
                    "WHERE strategy_name = ? AND date_field = ?",
                    (base, now_iso, strategy.name, field),
                )
        return int(_parse_iso(row["cursor_at"]).timestamp())
    completed_start = (now_ts // window_s) * window_s
    cursor_ts = completed_start - cfg.background.lookback_windows * window_s
    with conn:
        conn.execute(
            """
            INSERT INTO search_streams(
                strategy_name, date_field, lang_group, base_query, cursor_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (strategy.name, field, strategy.lang_group, base, _from_ts(cursor_ts), now_iso),
        )
    return cursor_ts


def transition_window(
    conn: sqlite3.Connection,
    window_id: int,
    to_state: WindowState,
    reason: WindowReason,
    *,
    now: str,
    **fields: Any,
) -> WindowState:
    if not isinstance(to_state, WindowState):
        raise ValueError(f"unknown window state: {to_state!r}")
    if not isinstance(reason, WindowReason):
        raise ValueError(f"unknown window reason: {reason!r}")
    unknown = set(fields) - WINDOW_DATA_FIELDS
    if unknown:
        raise ValueError(f"unknown window fields: {sorted(unknown)}")
    row = conn.execute("SELECT state FROM search_windows WHERE id = ?", (window_id,)).fetchone()
    if row is None:
        raise ValueError(f"window {window_id} does not exist")
    from_state = WindowState(row["state"])
    allowed = WINDOW_TRANSITIONS.get((from_state, to_state))
    if allowed is None or reason not in allowed:
        raise ValueError(f"{from_state.value} -> {to_state.value} with {reason.value}")
    columns = ["state = ?", "updated_at = ?"] + [f"{name} = ?" for name in sorted(fields)]
    params: list[Any] = [to_state.value, now, *[fields[name] for name in sorted(fields)]]
    params.extend([window_id, from_state.value])
    cur = conn.execute(
        f"UPDATE search_windows SET {', '.join(columns)} WHERE id = ? AND state = ?",
        params,
    )
    if cur.rowcount != 1:
        raise ValueError(f"window {window_id} changed concurrently")
    return from_state


def _update_window_progress(
    conn: sqlite3.Connection, window_id: int, *, now: str, **fields: Any
) -> None:
    unknown = set(fields) - WINDOW_DATA_FIELDS
    if unknown:
        raise ValueError(f"unknown window fields: {sorted(unknown)}")
    columns = ["updated_at = ?"] + [f"{name} = ?" for name in sorted(fields)]
    params: list[Any] = [now, *[fields[name] for name in sorted(fields)]]
    params.extend([window_id, WindowState.RUNNING.value])
    cur = conn.execute(
        f"UPDATE search_windows SET {', '.join(columns)} WHERE id = ? AND state = ?",
        params,
    )
    if cur.rowcount != 1:
        raise ValueError(f"window {window_id} is not running")


def create_step(
    conn: sqlite3.Connection,
    step_key: str,
    kind: StepKind,
    payload: dict[str, Any],
    *,
    now: str,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO background_steps(step_key, kind, state, payload_json, started_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (step_key, kind.value, StepState.RUNNING.value,
         json.dumps(payload, ensure_ascii=False, sort_keys=True), now),
    )
    return int(cur.lastrowid)


def transition_step(
    conn: sqlite3.Connection,
    step_id: int,
    to_state: StepState,
    reason: StepReason,
    *,
    now: str,
    error_code: FailureCode | None = None,
    error: str | None = None,
    summary: dict[str, Any] | None = None,
) -> StepState:
    if not isinstance(to_state, StepState):
        raise ValueError(f"unknown step state: {to_state!r}")
    if not isinstance(reason, StepReason):
        raise ValueError(f"unknown step reason: {reason!r}")
    row = conn.execute("SELECT state FROM background_steps WHERE id = ?", (step_id,)).fetchone()
    if row is None:
        raise ValueError(f"step {step_id} does not exist")
    from_state = StepState(row["state"])
    allowed = STEP_TRANSITIONS.get((from_state, to_state))
    if allowed is None or reason not in allowed:
        raise ValueError(f"{from_state.value} -> {to_state.value} with {reason.value}")
    cur = conn.execute(
        """
        UPDATE background_steps
           SET state = ?, finished_at = ?, error_code = ?, error = ?, summary_json = ?
         WHERE id = ? AND state = ?
        """,
        (to_state.value, now, error_code.value if error_code else None,
         error[:800] if error else None,
         json.dumps({} if summary is None else summary, ensure_ascii=False, sort_keys=True),
         step_id, from_state.value),
    )
    if cur.rowcount != 1:
        raise ValueError(f"step {step_id} changed concurrently")
    return from_state


def _spec(step_id: int, step_key: str, kind: StepKind, payload: dict[str, Any]) -> WorkSpec:
    return WorkSpec(step_id=step_id, step_key=step_key, kind=kind, payload=payload)


def _load_running_spec(conn: sqlite3.Connection) -> WorkSpec | None:
    row = conn.execute(
        "SELECT id, step_key, kind, payload_json FROM background_steps "
        "WHERE state = ? ORDER BY id ASC LIMIT 1",
        (StepState.RUNNING.value,),
    ).fetchone()
    if row is None:
        return None
    return _spec(
        int(row["id"]), row["step_key"], StepKind(row["kind"]),
        json.loads(row["payload_json"]),
    )


def _claim_search_window(conn: sqlite3.Connection, cfg: Config, now_iso: str) -> WorkSpec | None:
    conn.commit()
    with conn:
        row = conn.execute(
            "SELECT * FROM search_windows WHERE state = ? ORDER BY id ASC LIMIT 1",
            (WindowState.RUNNING.value,),
        ).fetchone()
        transition: WindowReason | None = None
        if row is None:
            row = conn.execute(
                "SELECT * FROM search_windows WHERE state = ? ORDER BY id ASC LIMIT 1",
                (WindowState.PENDING.value,),
            ).fetchone()
            transition = WindowReason.CLAIM
        if row is None:
            row = conn.execute(
                """
                SELECT * FROM search_windows
                 WHERE state = ? AND attempts < ?
                   AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
                 ORDER BY next_attempt_at ASC, id ASC LIMIT 1
                """,
                (WindowState.FAILED.value, cfg.limits.max_attempts, now_iso),
            ).fetchone()
            transition = WindowReason.RETRY
        if row is None:
            return None
        window_id = int(row["id"])
        run_id = _ensure_window_run(conn, cfg, row, transition, now_iso)
        if transition is not None:
            transition_window(
                conn, window_id, WindowState.RUNNING, transition, now=now_iso,
                search_run_id=run_id, error_code=None, error=None, next_attempt_at=None,
            )
        window = conn.execute(
            "SELECT next_page, attempts, search_run_id FROM search_windows WHERE id = ?",
            (window_id,),
        ).fetchone()
        page = int(window["next_page"])
        attempt = int(window["attempts"])
        payload = {"window_id": window_id, "page": page, "attempt": attempt}
        step_key = f"search:{window_id}:page:{page}:attempt:{attempt}"
        step_id = create_step(conn, step_key, StepKind.SEARCH_PAGE, payload, now=now_iso)
        return _spec(step_id, step_key, StepKind.SEARCH_PAGE, payload)


def _ensure_window_run(
    conn: sqlite3.Connection,
    cfg: Config,
    row: sqlite3.Row,
    transition: WindowReason | None,
    now_iso: str,
) -> int:
    if row["search_run_id"] is not None:
        run_id = int(row["search_run_id"])
        if transition == WindowReason.RETRY:
            conn.execute(
                "UPDATE search_runs SET status = 'running', error = NULL, finished_at = NULL "
                "WHERE id = ?",
                (run_id,),
            )
        return run_id
    cur = conn.execute(
        "INSERT INTO search_runs(strategy, query, params_json, started_at, status) "
        "VALUES (?, ?, ?, ?, 'running')",
        (f"{row['strategy_name']}:{row['date_field']}", row["query"],
         _params_json(cfg), now_iso),
    )
    return int(cur.lastrowid)


def _claim_screen_repo(conn: sqlite3.Connection, now_iso: str) -> WorkSpec | None:
    conn.commit()
    with conn:
        row = conn.execute(
            """
            SELECT id, attempts FROM repos
             WHERE status = 'candidate'
               AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
             ORDER BY queue_priority ASC, id ASC LIMIT 1
            """,
            (now_iso,),
        ).fetchone()
        if row is None:
            return None
        repo_id = int(row["id"])
        attempts = int(row["attempts"]) + 1
        lifecycle.transition(
            conn, repo_id, RepoState.SCREENING, Reason.SCREEN_CLAIM,
            bump_attempts=True, detail={"claimed_at": now_iso, "background": True},
            now=now_iso,
        )
        payload = {"repo_id": repo_id, "attempt": attempts}
        step_key = f"screen:{repo_id}:attempt:{attempts}"
        step_id = create_step(conn, step_key, StepKind.SCREEN_REPO, payload, now=now_iso)
        return _spec(step_id, step_key, StepKind.SCREEN_REPO, payload)


def _ensure_history_rows(conn: sqlite3.Connection, now_iso: str) -> None:
    # DECISION 2026-12-19 (владельцем не подтверждено): принятые репозитории без
    # записи истории считаются готовыми к первому refresh сразу, а не через интервал.
    conn.commit()
    with conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO repo_history(repo_id, next_refresh_at, updated_at)
            SELECT id, ?, ? FROM repos WHERE status = 'accepted'
            """,
            (now_iso, now_iso),
        )


def _claim_refresh_repo(conn: sqlite3.Connection, now_iso: str) -> WorkSpec | None:
    _ensure_history_rows(conn, now_iso)
    with conn:
        row = conn.execute(
            """
            SELECT r.id, h.refresh_seq
              FROM repos r JOIN repo_history h ON h.repo_id = r.id
             WHERE r.status = 'accepted' AND h.next_refresh_at <= ?
             ORDER BY h.next_refresh_at ASC, r.id ASC LIMIT 1
            """,
            (now_iso,),
        ).fetchone()
        if row is None:
            return None
        repo_id = int(row["id"])
        seq = int(row["refresh_seq"]) + 1
        conn.execute(
            "UPDATE repo_history SET refresh_seq = ?, updated_at = ? WHERE repo_id = ?",
            (seq, now_iso, repo_id),
        )
        payload = {"repo_id": repo_id, "seq": seq}
        step_key = f"refresh:{repo_id}:seq:{seq}"
        step_id = create_step(conn, step_key, StepKind.REFRESH_REPO, payload, now=now_iso)
        return _spec(step_id, step_key, StepKind.REFRESH_REPO, payload)


def _claim_deepen_repo(
    conn: sqlite3.Connection, now_iso: str, target: int
) -> WorkSpec | None:
    _ensure_history_rows(conn, now_iso)
    with conn:
        row = conn.execute(
            """
            SELECT r.id, h.deepen_applied, h.deepen_seq
              FROM repos r JOIN repo_history h ON h.repo_id = r.id
             WHERE r.status = 'accepted' AND h.history_complete = 0
               AND h.deepen_applied < ?
               AND (h.deepen_next_at IS NULL OR h.deepen_next_at <= ?)
             ORDER BY r.id ASC LIMIT 1
            """,
            (target, now_iso),
        ).fetchone()
        if row is None:
            return None
        repo_id = int(row["id"])
        seq = int(row["deepen_seq"]) + 1
        conn.execute(
            "UPDATE repo_history SET deepen_seq = ?, updated_at = ? WHERE repo_id = ?",
            (seq, now_iso, repo_id),
        )
        payload = {"repo_id": repo_id, "seq": seq, "target": target}
        step_key = f"deepen:{repo_id}:seq:{seq}"
        step_id = create_step(conn, step_key, StepKind.DEEPEN_REPO, payload, now=now_iso)
        return _spec(step_id, step_key, StepKind.DEEPEN_REPO, payload)


def _claim_next(
    conn: sqlite3.Connection,
    cfg: Config,
    now_iso: str,
    rotation: int,
    deepen_target: int | None,
) -> tuple[WorkSpec | None, int]:
    running = _load_running_spec(conn)
    if running is not None:
        return running, rotation
    start = rotation % len(STEP_KINDS)
    for offset in range(len(STEP_KINDS)):
        index = (start + offset) % len(STEP_KINDS)
        kind = STEP_KINDS[index]
        if kind == StepKind.SEARCH_PAGE:
            spec = _claim_search_window(conn, cfg, now_iso)
        elif kind == StepKind.SCREEN_REPO:
            spec = _claim_screen_repo(conn, now_iso)
        elif kind == StepKind.REFRESH_REPO:
            spec = _claim_refresh_repo(conn, now_iso)
        else:
            if deepen_target is None:
                continue
            spec = _claim_deepen_repo(conn, now_iso, deepen_target)
        if spec is not None:
            return spec, (index + 1) % len(STEP_KINDS)
    return None, start


def _disk_headroom_error(conn: sqlite3.Connection, cfg: Config) -> tuple[FailureCode, str] | None:
    used = budget.dir_size_bytes(budget.cache_dir(cfg))
    limit = cfg.limits.disk_budget_bytes
    if used < limit:
        return None
    budget.prune_cache(cfg, conn)
    used = budget.dir_size_bytes(budget.cache_dir(cfg))
    if used < limit:
        return None
    return FailureCode.DISK_BUDGET_EXCEEDED, f"disk budget exhausted: used={used} limit={limit}"


def _validate_search_payload(payload: Any) -> None:
    if not isinstance(payload, dict) or "items" not in payload or "total_count" not in payload:
        raise SearchPayloadError("malformed search payload: missing total_count or items")
    if not isinstance(payload["items"], list):
        raise SearchPayloadError("malformed search payload: items is not a list")
    if not isinstance(payload["total_count"], int):
        raise SearchPayloadError("malformed search payload: total_count is not an integer")


def _execute_search_page(
    conn: sqlite3.Connection,
    cfg: Config,
    client: GitHubClient,
    spec: WorkSpec,
    now_iso: str,
) -> tuple[StepState, dict[str, Any]]:
    window_id = int(spec.payload["window_id"])
    page = int(spec.payload["page"])
    window = conn.execute("SELECT * FROM search_windows WHERE id = ?", (window_id,)).fetchone()
    if window is None or window["state"] != WindowState.RUNNING.value \
            or int(window["next_page"]) != page:
        return _fail_search(
            conn, cfg, spec, window, now_iso, FailureCode.INVALID_STATE,
            f"window {window_id} is not running at page {page}",
        )
    try:
        payload = client.search_repositories(window["query"], page, cfg.limits.search_per_page)
        _validate_search_payload(payload)
    except SearchPayloadError as exc:
        return _fail_search(conn, cfg, spec, window, now_iso,
                            FailureCode.MALFORMED_PAYLOAD, str(exc))
    except GitHubError as exc:
        return _fail_search(conn, cfg, spec, window, now_iso,
                            FailureCode.API_ERROR, str(exc))
    except Exception as exc:
        return _fail_search(conn, cfg, spec, window, now_iso,
                            FailureCode.INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")
    try:
        return _persist_search_page(conn, cfg, spec, window, payload, page, now_iso)
    except SearchPayloadError as exc:
        conn.rollback()
        return _fail_search(conn, cfg, spec, window, now_iso,
                            FailureCode.MALFORMED_PAYLOAD, str(exc))
    except GitHubError as exc:
        conn.rollback()
        return _fail_search(conn, cfg, spec, window, now_iso,
                            FailureCode.MALFORMED_PAYLOAD, str(exc))
    except Exception as exc:
        conn.rollback()
        return _fail_search(conn, cfg, spec, window, now_iso,
                            FailureCode.INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")


def _persist_search_page(
    conn: sqlite3.Connection,
    cfg: Config,
    spec: WorkSpec,
    window: sqlite3.Row,
    payload: dict[str, Any],
    page: int,
    now_iso: str,
) -> tuple[StepState, dict[str, Any]]:
    items = payload["items"]
    total_count = int(payload["total_count"])
    window_id = int(window["id"])
    run_id = int(window["search_run_id"])
    strategy = Strategy(
        name=window["strategy_name"], lang_group=window["lang_group"], query=window["query"],
    )
    position_base = (page - 1) * cfg.limits.search_per_page
    hits = new_repos = rejected = 0
    with conn:
        for offset, item in enumerate(items):
            created, rejected_new = discovery._ingest_item(
                conn, cfg, item, strategy, run_id, position_base + offset,
            )
            hits += 1
            new_repos += int(created)
            rejected += int(rejected_new)
        last_page = (
            len(items) == 0
            or len(items) < cfg.limits.search_per_page
            or page >= cfg.limits.search_pages_per_strategy
        )
        fields = {
            "next_page": page + 1,
            "pages_fetched": int(window["pages_fetched"]) + 1,
            "total_count": total_count,
            "hits": int(window["hits"]) + hits,
            "new_repos": int(window["new_repos"]) + new_repos,
            "rejected_new": int(window["rejected_new"]) + rejected,
        }
        if last_page:
            transition_window(
                conn, window_id, WindowState.DONE, WindowReason.COMPLETE, now=now_iso,
                **fields, error_code=None, error=None, next_attempt_at=None,
            )
            conn.execute(
                "UPDATE search_runs SET finished_at = ?, status = 'ok', total_count = ?, "
                "pages_fetched = ?, error = NULL WHERE id = ?",
                (now_iso, total_count, fields["pages_fetched"], run_id),
            )
        else:
            _update_window_progress(conn, window_id, now=now_iso, **fields)
            conn.execute(
                "UPDATE search_runs SET total_count = ?, pages_fetched = ? WHERE id = ?",
                (total_count, fields["pages_fetched"], run_id),
            )
        summary = {
            "window_id": window_id,
            "page": page,
            "window_done": last_page,
            "hits": hits,
            "new_repos": new_repos,
            "rejected_new": rejected,
            "total_count": total_count,
        }
        transition_step(conn, spec.step_id, StepState.DONE, StepReason.COMPLETE,
                        now=now_iso, summary=summary)
    return StepState.DONE, summary


def _fail_search(
    conn: sqlite3.Connection,
    cfg: Config,
    spec: WorkSpec,
    window: sqlite3.Row | None,
    now_iso: str,
    code: FailureCode,
    detail: str,
) -> tuple[StepState, dict[str, Any]]:
    conn.rollback()
    if window is None or window["state"] != WindowState.RUNNING.value:
        summary = {"error_code": code.value, "error": detail[:800]}
        with conn:
            transition_step(conn, spec.step_id, StepState.FAILED, StepReason.ERROR,
                            now=now_iso, error_code=code, error=detail, summary=summary)
        return StepState.FAILED, summary
    attempts = int(window["attempts"]) + 1
    next_at = None
    if attempts < cfg.limits.max_attempts:
        due = _parse_iso(now_iso) + timedelta(
            seconds=cfg.limits.retry_backoff_seconds * attempts
        )
        next_at = _iso(due)
    with conn:
        transition_window(
            conn, int(window["id"]), WindowState.FAILED, WindowReason.ERROR,
            now=now_iso, attempts=attempts, error_code=code.value,
            error=detail[:800], next_attempt_at=next_at,
        )
        if window["search_run_id"] is not None:
            conn.execute(
                "UPDATE search_runs SET finished_at = ?, status = 'error', "
                "total_count = ?, pages_fetched = ?, error = ? WHERE id = ?",
                (now_iso, window["total_count"], window["pages_fetched"],
                 detail[:800], int(window["search_run_id"])),
            )
        summary = {
            "window_id": int(window["id"]),
            "page": int(window["next_page"]),
            "attempts": attempts,
            "error_code": code.value,
        }
        transition_step(conn, spec.step_id, StepState.FAILED, StepReason.ERROR,
                        now=now_iso, error_code=code, error=detail, summary=summary)
    return StepState.FAILED, summary


def _execute_screen_repo(
    conn: sqlite3.Connection,
    cfg: Config,
    spec: WorkSpec,
    now_iso: str,
) -> tuple[StepState, dict[str, Any]]:
    repo_id = int(spec.payload["repo_id"])
    try:
        outcome = screening.screen_claimed(conn, cfg, repo_id)
    except Exception as exc:  # pragma: no cover - screen_claimed handles analysis errors
        conn.rollback()
        detail = f"{type(exc).__name__}: {exc}"
        screening._record_worker_crash(cfg, repo_id, detail)
        with conn:
            summary = {"repo_id": repo_id, "error_code": FailureCode.INTERNAL_ERROR.value}
            transition_step(conn, spec.step_id, StepState.FAILED, StepReason.ERROR,
                            now=now_iso, error_code=FailureCode.INTERNAL_ERROR,
                            error=detail, summary=summary)
        return StepState.FAILED, summary
    summary = {
        "repo_id": repo_id,
        "state": outcome.state.value,
        "reason": outcome.reason.value,
        "cache_hit": outcome.cache_hit,
        "error": outcome.error,
    }
    with conn:
        transition_step(conn, spec.step_id, StepState.DONE, StepReason.COMPLETE,
                        now=now_iso, summary=summary)
    return StepState.DONE, summary


def _fail_refresh(
    conn: sqlite3.Connection,
    cfg: Config,
    spec: WorkSpec,
    repo_id: int,
    now_iso: str,
    code: FailureCode,
    detail: str,
) -> tuple[StepState, dict[str, Any]]:
    conn.rollback()
    row = conn.execute(
        "SELECT refresh_failures FROM repo_history WHERE repo_id = ?", (repo_id,)
    ).fetchone()
    if row is None:
        return _fail_step_missing_history(conn, spec, now_iso, code, detail, "refresh")
    failures = int(row["refresh_failures"]) + 1
    delay = min(cfg.limits.retry_backoff_seconds * failures, MAX_BACKOFF_SECONDS)
    next_at = _iso(_parse_iso(now_iso) + timedelta(seconds=delay))
    with conn:
        conn.execute(
            """
            UPDATE repo_history
               SET refresh_failures = ?, next_refresh_at = ?,
                   last_error_code = ?, last_error = ?, updated_at = ?
             WHERE repo_id = ?
            """,
            (failures, next_at, code.value, detail[:800], now_iso, repo_id),
        )
        summary = {"repo_id": repo_id, "error_code": code.value, "failures": failures}
        transition_step(conn, spec.step_id, StepState.FAILED, StepReason.ERROR,
                        now=now_iso, error_code=code, error=detail, summary=summary)
    return StepState.FAILED, summary


def _fail_step_missing_history(
    conn: sqlite3.Connection,
    spec: WorkSpec,
    now_iso: str,
    code: FailureCode,
    detail: str,
    kind: str,
) -> tuple[StepState, dict[str, Any]]:
    with conn:
        summary = {"error_code": code.value, "kind": kind}
        transition_step(conn, spec.step_id, StepState.FAILED, StepReason.ERROR,
                        now=now_iso, error_code=code, error=detail, summary=summary)
    return StepState.FAILED, summary


def _execute_refresh_repo(
    conn: sqlite3.Connection,
    cfg: Config,
    spec: WorkSpec,
    now_iso: str,
) -> tuple[StepState, dict[str, Any]]:
    repo_id = int(spec.payload["repo_id"])
    row = conn.execute(
        "SELECT full_name, default_branch FROM repos WHERE id = ? AND status = 'accepted'",
        (repo_id,),
    ).fetchone()
    if row is None:
        return _fail_refresh(conn, cfg, spec, repo_id, now_iso,
                             FailureCode.INVALID_STATE, f"accepted repo {repo_id} not found")
    repo_dir = budget.repo_dir(cfg, repo_id)
    if not repo_dir.exists():
        return _fail_refresh(conn, cfg, spec, repo_id, now_iso,
                             FailureCode.CACHE_MISSING, f"cache missing: {repo_dir}")
    branch = row["default_branch"]
    if not isinstance(branch, str) or not branch:
        return _fail_refresh(conn, cfg, spec, repo_id, now_iso,
                             FailureCode.INVALID_STATE, f"repo {repo_id} has no default_branch")
    disk_error = _disk_headroom_error(conn, cfg)
    if disk_error is not None:
        return _fail_refresh(conn, cfg, spec, repo_id, now_iso, disk_error[0], disk_error[1])
    timeout = cfg.limits.git_timeout_seconds
    try:
        old_sha, new_sha = git_ops.fetch_branch_blobless(repo_dir, branch, timeout)
        new_commits = git_ops.count_commits_between(repo_dir, old_sha, new_sha, timeout)
    except GitError as exc:
        code = FailureCode.GIT_TIMEOUT if exc.code == "timeout" else FailureCode.GIT_FAILED
        return _fail_refresh(conn, cfg, spec, repo_id, now_iso, code, exc.detail)
    except Exception as exc:
        return _fail_refresh(conn, cfg, spec, repo_id, now_iso,
                             FailureCode.GIT_FAILED, f"{type(exc).__name__}: {exc}")
    next_at = _iso(_parse_iso(now_iso) + timedelta(
        seconds=cfg.background.history_refresh_interval_seconds
    ))
    summary = {
        "repo_id": repo_id,
        "full_name": row["full_name"],
        "old_sha": old_sha,
        "new_sha": new_sha,
        "new_commits": new_commits,
    }
    with conn:
        conn.execute(
            """
            UPDATE repo_history
               SET last_refresh_at = ?, next_refresh_at = ?, refresh_failures = 0,
                   last_remote_sha = ?, last_local_sha = ?, last_new_commits = ?,
                   last_error_code = NULL, last_error = NULL, updated_at = ?
             WHERE repo_id = ?
            """,
            (now_iso, next_at, new_sha, new_sha, new_commits, now_iso, repo_id),
        )
        transition_step(conn, spec.step_id, StepState.DONE, StepReason.COMPLETE,
                        now=now_iso, summary=summary)
    return StepState.DONE, summary


def _fail_deepen(
    conn: sqlite3.Connection,
    cfg: Config,
    spec: WorkSpec,
    repo_id: int,
    now_iso: str,
    code: FailureCode,
    detail: str,
) -> tuple[StepState, dict[str, Any]]:
    conn.rollback()
    row = conn.execute(
        "SELECT deepen_failures FROM repo_history WHERE repo_id = ?", (repo_id,)
    ).fetchone()
    if row is None:
        return _fail_step_missing_history(conn, spec, now_iso, code, detail, "deepen")
    failures = int(row["deepen_failures"]) + 1
    delay = min(cfg.limits.retry_backoff_seconds * failures, MAX_BACKOFF_SECONDS)
    next_at = _iso(_parse_iso(now_iso) + timedelta(seconds=delay))
    with conn:
        conn.execute(
            """
            UPDATE repo_history
               SET deepen_failures = ?, deepen_next_at = ?,
                   last_deepen_error_code = ?, last_deepen_error = ?, updated_at = ?
             WHERE repo_id = ?
            """,
            (failures, next_at, code.value, detail[:800], now_iso, repo_id),
        )
        summary = {"repo_id": repo_id, "error_code": code.value, "failures": failures}
        transition_step(conn, spec.step_id, StepState.FAILED, StepReason.ERROR,
                        now=now_iso, error_code=code, error=detail, summary=summary)
    return StepState.FAILED, summary


def _execute_deepen_repo(
    conn: sqlite3.Connection,
    cfg: Config,
    spec: WorkSpec,
    now_iso: str,
) -> tuple[StepState, dict[str, Any]]:
    repo_id = int(spec.payload["repo_id"])
    target = int(spec.payload["target"])
    row = conn.execute(
        """
        SELECT r.full_name, r.default_branch, h.deepen_applied, h.history_complete
          FROM repos r JOIN repo_history h ON h.repo_id = r.id
         WHERE r.id = ? AND r.status = 'accepted'
        """,
        (repo_id,),
    ).fetchone()
    if row is None:
        return _fail_deepen(conn, cfg, spec, repo_id, now_iso,
                            FailureCode.INVALID_STATE, f"accepted repo {repo_id} not found")
    repo_dir = budget.repo_dir(cfg, repo_id)
    if not repo_dir.exists():
        return _fail_deepen(conn, cfg, spec, repo_id, now_iso,
                            FailureCode.CACHE_MISSING, f"cache missing: {repo_dir}")
    branch = row["default_branch"]
    if not isinstance(branch, str) or not branch:
        return _fail_deepen(conn, cfg, spec, repo_id, now_iso,
                            FailureCode.INVALID_STATE, f"repo {repo_id} has no default_branch")
    timeout = cfg.limits.git_timeout_seconds
    applied = int(row["deepen_applied"])
    complete = bool(row["history_complete"])
    old_sha = new_sha = None
    if not complete:
        disk_error = _disk_headroom_error(conn, cfg)
        if disk_error is not None:
            return _fail_deepen(conn, cfg, spec, repo_id, now_iso, disk_error[0], disk_error[1])
        try:
            shallow = git_ops.is_shallow_repository(repo_dir, timeout)
            if shallow:
                delta = target - applied
                if delta <= 0:
                    shallow = False
                else:
                    old_sha, new_sha = git_ops.deepen_history_blobless(
                        repo_dir, branch, delta, timeout,
                    )
                    shallow = git_ops.is_shallow_repository(repo_dir, timeout)
            complete = not shallow
        except GitError as exc:
            code = FailureCode.GIT_TIMEOUT if exc.code == "timeout" else FailureCode.GIT_FAILED
            return _fail_deepen(conn, cfg, spec, repo_id, now_iso, code, exc.detail)
        except Exception as exc:
            return _fail_deepen(conn, cfg, spec, repo_id, now_iso,
                                FailureCode.GIT_FAILED, f"{type(exc).__name__}: {exc}")
    summary = {
        "repo_id": repo_id,
        "target": target,
        "deepen_applied": target,
        "history_complete": complete,
        "old_sha": old_sha,
        "new_sha": new_sha,
        "skipped": old_sha is None,
    }
    with conn:
        conn.execute(
            """
            UPDATE repo_history
               SET deepen_applied = ?, deepen_failures = 0, deepen_next_at = NULL,
                   history_complete = ?, last_deepen_at = ?,
                   last_deepen_error_code = NULL, last_deepen_error = NULL, updated_at = ?
             WHERE repo_id = ?
            """,
            (target, 1 if complete else 0, now_iso, now_iso, repo_id),
        )
        transition_step(conn, spec.step_id, StepState.DONE, StepReason.COMPLETE,
                        now=now_iso, summary=summary)
    return StepState.DONE, summary


def _execute_spec(
    conn: sqlite3.Connection,
    cfg: Config,
    client: GitHubClient,
    spec: WorkSpec,
    now_iso: str,
) -> tuple[StepState, dict[str, Any]]:
    if spec.kind == StepKind.SEARCH_PAGE:
        return _execute_search_page(conn, cfg, client, spec, now_iso)
    if spec.kind == StepKind.SCREEN_REPO:
        return _execute_screen_repo(conn, cfg, spec, now_iso)
    if spec.kind == StepKind.REFRESH_REPO:
        return _execute_refresh_repo(conn, cfg, spec, now_iso)
    return _execute_deepen_repo(conn, cfg, spec, now_iso)


def _apply_stats(
    stats: BackgroundStats, kind: StepKind, state: StepState, summary: dict[str, Any]
) -> None:
    if state == StepState.DONE:
        stats.steps_done += 1
    else:
        stats.steps_failed += 1
    if kind == StepKind.SEARCH_PAGE:
        stats.search_pages += 1
        if state == StepState.DONE and summary["window_done"] is True:
            stats.windows_done += 1
    elif kind == StepKind.SCREEN_REPO and state == StepState.DONE:
        stats.screened += 1
    elif kind == StepKind.REFRESH_REPO and state == StepState.DONE:
        stats.refreshed += 1
    elif kind == StepKind.DEEPEN_REPO and state == StepState.DONE:
        stats.deepened += 1


def _wait_for_stop(stop: threading.Event, seconds: float) -> bool:
    deadline = time.monotonic() + max(0.0, seconds)
    while not stop.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        stop.wait(min(remaining, 0.2))
    return True


def run_background(
    conn: sqlite3.Connection,
    cfg: Config,
    *,
    client: GitHubClient | None = None,
    stop_event: threading.Event | None = None,
    max_steps: int | None = None,
    now_fn: Callable[[], datetime] | None = None,
    once: bool = False,
    interval_seconds: float = 60.0,
    deepen_history: int | None = None,
    log: Callable[[dict[str, Any]], None] | None = None,
) -> BackgroundStats:
    """Run journaled refresh steps; stops between steps on stop_event."""
    if max_steps is not None and max_steps < 0:
        raise ValueError("max_steps must be non-negative")
    if deepen_history is not None and deepen_history <= 0:
        raise ValueError("deepen_history must be positive")
    stop = stop_event if stop_event is not None else threading.Event()
    clock = now_fn if now_fn is not None else (lambda: datetime.now(timezone.utc))
    gh = client if client is not None else GitHubClient(conn, cfg.limits)
    stats = BackgroundStats()
    rotation = 0
    while not stop.is_set():
        if max_steps is not None and stats.steps_done + stats.steps_failed >= max_steps:
            break
        now = clock()
        now_iso = _iso(now)
        sync_windows(conn, cfg, now)
        spec, rotation = _claim_next(conn, cfg, now_iso, rotation, deepen_history)
        if spec is None:
            if once:
                break
            if _wait_for_stop(stop, interval_seconds):
                break
            continue
        state, summary = _execute_spec(conn, cfg, gh, spec, now_iso)
        finish_iso = _iso(clock())
        with conn:
            conn.execute(
                "UPDATE background_steps SET finished_at = ? WHERE id = ? AND state IN (?, ?)",
                (finish_iso, spec.step_id, StepState.DONE.value, StepState.FAILED.value),
            )
        _apply_stats(stats, spec.kind, state, summary)
        if log is not None:
            log({
                "ts": finish_iso,
                "started_at": now_iso,
                "finished_at": finish_iso,
                "step_id": spec.step_id,
                "step_key": spec.step_key,
                "kind": spec.kind.value,
                "state": state.value,
                "summary": summary,
            })
    stats.stopped = stop.is_set()
    return stats
