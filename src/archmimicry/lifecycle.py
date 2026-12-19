"""Repository lifecycle states, transitions and the single writer.

State is a stored column; every change goes through ``transition()`` which
checks the declared (from, to, reason) table and writes the state together with
its transition data in one transaction.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class RepoState(str, Enum):
    CANDIDATE = "candidate"
    SCREENING = "screening"
    SCREENED = "screened"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    FAILED = "failed"


class Reason(str, Enum):
    DISCOVERED = "discovered"
    EXCLUDED_FORK = "excluded_fork"
    EXCLUDED_TEMPLATE = "excluded_template"
    EXCLUDED_MIRROR = "excluded_mirror"
    EXCLUDED_DUPLICATE = "excluded_duplicate"
    EXCLUDED_SIZE = "excluded_size"
    EXCLUDED_LIBRARY_LIKE = "excluded_library_like"
    SCREEN_CLAIM = "screen_claim"
    SCREENED_ELIGIBLE = "screened_eligible"
    INSUFFICIENT_AGENT_COMMITS = "insufficient_agent_commits"
    NOT_APPLICATION = "not_application"
    LOW_OWN_LOC = "low_own_loc"
    UNSUPPORTED_LANGUAGE = "unsupported_language"
    CLONE_TIMEOUT = "clone_timeout"
    CLONE_FAILED = "clone_failed"
    CHECKOUT_FAILED = "checkout_failed"
    ANALYSIS_ERROR = "analysis_error"
    DISK_BUDGET_EXCEEDED = "disk_budget_exceeded"
    SELECTION_ACCEPTED = "selection_accepted"
    SELECTION_NOT_SELECTED = "selection_not_selected"
    RESCREEN_REQUESTED = "rescreen_requested"
    MANUAL_REQUEUE = "manual_requeue"


TRANSITIONS: dict[tuple[RepoState, RepoState], frozenset[Reason]] = {
    (RepoState.CANDIDATE, RepoState.SCREENING): frozenset({Reason.SCREEN_CLAIM}),
    (RepoState.CANDIDATE, RepoState.REJECTED): frozenset({
        Reason.EXCLUDED_FORK,
        Reason.EXCLUDED_TEMPLATE,
        Reason.EXCLUDED_MIRROR,
        Reason.EXCLUDED_DUPLICATE,
        Reason.EXCLUDED_SIZE,
        Reason.EXCLUDED_LIBRARY_LIKE,
    }),
    (RepoState.SCREENING, RepoState.SCREENED): frozenset({Reason.SCREENED_ELIGIBLE}),
    (RepoState.SCREENING, RepoState.REJECTED): frozenset({
        Reason.INSUFFICIENT_AGENT_COMMITS,
        Reason.NOT_APPLICATION,
        Reason.LOW_OWN_LOC,
        Reason.UNSUPPORTED_LANGUAGE,
    }),
    (RepoState.SCREENING, RepoState.CANDIDATE): frozenset({
        Reason.CLONE_TIMEOUT,
        Reason.CLONE_FAILED,
        Reason.CHECKOUT_FAILED,
        Reason.ANALYSIS_ERROR,
        Reason.MANUAL_REQUEUE,
    }),
    (RepoState.SCREENING, RepoState.FAILED): frozenset({
        Reason.CLONE_TIMEOUT,
        Reason.CLONE_FAILED,
        Reason.CHECKOUT_FAILED,
        Reason.ANALYSIS_ERROR,
        Reason.DISK_BUDGET_EXCEEDED,
    }),
    (RepoState.SCREENED, RepoState.ACCEPTED): frozenset({Reason.SELECTION_ACCEPTED}),
    (RepoState.SCREENED, RepoState.REJECTED): frozenset({Reason.SELECTION_NOT_SELECTED}),
    (RepoState.SCREENED, RepoState.SCREENING): frozenset({Reason.RESCREEN_REQUESTED}),
    (RepoState.ACCEPTED, RepoState.SCREENING): frozenset({Reason.RESCREEN_REQUESTED}),
    (RepoState.ACCEPTED, RepoState.REJECTED): frozenset({Reason.SELECTION_NOT_SELECTED}),
    (RepoState.REJECTED, RepoState.SCREENING): frozenset({Reason.RESCREEN_REQUESTED}),
    (RepoState.FAILED, RepoState.CANDIDATE): frozenset({Reason.MANUAL_REQUEUE}),
}

INITIAL_STATE = RepoState.CANDIDATE


class UnknownState(ValueError):
    pass


class UnknownTransition(ValueError):
    pass


def _now(now: str | None) -> str:
    if now is not None:
        return now
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def state_from_db(raw: str) -> RepoState:
    try:
        return RepoState(raw)
    except ValueError as exc:
        raise UnknownState(f"stored state is not declared: {raw!r}") from exc


def transition(
    conn: sqlite3.Connection,
    repo_id: int,
    to_state: RepoState,
    reason: Reason,
    *,
    error_detail: str | None = None,
    next_attempt_at: str | None = None,
    bump_attempts: bool = False,
    detail: dict[str, Any] | None = None,
    now: str | None = None,
) -> RepoState:
    """Single writer for ``repos.status``. Returns the previous state."""
    if not isinstance(to_state, RepoState):
        raise UnknownState(f"target state is not declared: {to_state!r}")
    if not isinstance(reason, Reason):
        raise UnknownTransition(f"reason is not declared: {reason!r}")
    ts = _now(now)
    row = conn.execute("SELECT status, attempts FROM repos WHERE id = ?", (repo_id,)).fetchone()
    if row is None:
        raise UnknownTransition(f"repo {repo_id} is not in the catalog")
    from_state = state_from_db(row["status"])
    allowed = TRANSITIONS.get((from_state, to_state))
    if allowed is None or reason not in allowed:
        raise UnknownTransition(f"{from_state.value} -> {to_state.value} with {reason.value}")
    attempts = int(row["attempts"]) + (1 if bump_attempts else 0)
    cur = conn.execute(
        """
        UPDATE repos
           SET status = ?, status_reason = ?, status_changed_at = ?,
               last_error = COALESCE(?, last_error),
               next_attempt_at = ?,
               attempts = ?,
               screened_at = CASE WHEN ? = 'screened' THEN ? ELSE screened_at END
         WHERE id = ? AND status = ?
        """,
        (
            to_state.value, reason.value, ts, error_detail, next_attempt_at,
            attempts, to_state.value, ts, repo_id, from_state.value,
        ),
    )
    if cur.rowcount != 1:
        raise UnknownTransition(f"repo {repo_id} changed concurrently")
    conn.execute(
        """
        INSERT INTO repo_transitions(repo_id, from_status, to_status, reason, changed_at, detail_json)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (repo_id, from_state.value, to_state.value, reason.value, ts,
         json.dumps({} if detail is None else detail, ensure_ascii=False, sort_keys=True)),
    )
    return from_state
