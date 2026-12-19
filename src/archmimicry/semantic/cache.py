"""Idempotent call cache with full key, stored call state and single writer."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from .contract import MODEL_REFUSAL_REASONS, RefusalReason, canonical_json
from .redact import redact_secrets


class CacheError(RuntimeError):
    pass


class CallState(str, Enum):
    PENDING = "pending"
    IN_FLIGHT = "in_flight"
    RETRY = "retry"
    SUCCESS = "success"
    REFUSED = "refused"
    TIMEOUT = "timeout"
    FAILED = "failed"


class TransitionCause(str, Enum):
    START = "start"
    ANSWER = "answer"
    MODEL_REFUSAL = "model_refusal"
    INVALID_ANSWER = "invalid_answer"
    TRANSIENT_ERROR = "transient_error"
    TIMEOUT = "timeout"
    PERMANENT_ERROR = "permanent_error"
    RETRIES_EXHAUSTED = "retries_exhausted"
    INTERRUPTED = "interrupted"
    MANUAL_RETRY = "manual_retry"


class ErrorCode(str, Enum):
    TIMEOUT = "timeout"
    RATE_LIMITED = "rate_limited"
    PROVIDER_ERROR = "provider_error"
    NETWORK_ERROR = "network_error"
    INTERRUPTED = "interrupted"
    BUDGET_EXCEEDED = "budget_exceeded"
    CLIENT_ERROR = "client_error"


class NextAction(str, Enum):
    START = "start"
    AWAIT_PROVIDER = "await_provider"
    RETRY = "retry"
    MANUAL_RETRY = "manual_retry"
    DONE = "done"


TERMINAL_STATES = frozenset({CallState.SUCCESS, CallState.REFUSED, CallState.TIMEOUT, CallState.FAILED})
ATTEMPT_STATES = (
    CallState.SUCCESS, CallState.REFUSED, CallState.RETRY, CallState.TIMEOUT, CallState.FAILED,
)

TRANSITIONS: dict[tuple[CallState, CallState], frozenset[TransitionCause]] = {
    (CallState.PENDING, CallState.IN_FLIGHT): frozenset({TransitionCause.START}),
    (CallState.IN_FLIGHT, CallState.SUCCESS): frozenset({TransitionCause.ANSWER}),
    (CallState.IN_FLIGHT, CallState.REFUSED): frozenset({
        TransitionCause.MODEL_REFUSAL, TransitionCause.INVALID_ANSWER,
    }),
    (CallState.IN_FLIGHT, CallState.RETRY): frozenset({
        TransitionCause.TRANSIENT_ERROR, TransitionCause.TIMEOUT, TransitionCause.INTERRUPTED,
    }),
    (CallState.IN_FLIGHT, CallState.TIMEOUT): frozenset({TransitionCause.TIMEOUT}),
    (CallState.IN_FLIGHT, CallState.FAILED): frozenset({
        TransitionCause.PERMANENT_ERROR, TransitionCause.RETRIES_EXHAUSTED,
    }),
    (CallState.RETRY, CallState.IN_FLIGHT): frozenset({TransitionCause.START}),
    (CallState.TIMEOUT, CallState.RETRY): frozenset({TransitionCause.MANUAL_RETRY}),
    (CallState.FAILED, CallState.RETRY): frozenset({TransitionCause.MANUAL_RETRY}),
}


def _check_values(enum_type: type[Enum]) -> str:
    return ", ".join(f"'{member.value}'" for member in enum_type)


def _schema_sql() -> str:
    state_values = _check_values(CallState)
    action_values = _check_values(NextAction)
    attempt_values = ", ".join(f"'{state.value}'" for state in ATTEMPT_STATES)
    cause_values = _check_values(TransitionCause)
    reason_values = _check_values(RefusalReason)
    error_values = _check_values(ErrorCode)
    return f"""
CREATE TABLE IF NOT EXISTS semantic_calls (
    cache_key TEXT PRIMARY KEY,
    client_kind TEXT NOT NULL,
    repo_id INTEGER NOT NULL,
    full_name TEXT NOT NULL,
    sha TEXT NOT NULL,
    attribution_role TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    analyzer_version TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    context_hash TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ({state_values})),
    next_action TEXT NOT NULL CHECK (next_action IN ({action_values})),
    attempt INTEGER NOT NULL,
    cycle INTEGER NOT NULL,
    max_attempts INTEGER NOT NULL,
    refusal_reason TEXT CHECK (refusal_reason IS NULL OR refusal_reason IN ({reason_values})),
    error_code TEXT CHECK (error_code IS NULL OR error_code IN ({error_values})),
    error_message TEXT,
    next_attempt_at TEXT,
    response_json TEXT,
    evidence_json TEXT,
    usage_json TEXT,
    cost_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE TABLE IF NOT EXISTS semantic_call_attempts (
    cache_key TEXT NOT NULL,
    cycle INTEGER NOT NULL,
    attempt_no INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ({attempt_values})),
    cause TEXT NOT NULL CHECK (cause IN ({cause_values})),
    refusal_reason TEXT CHECK (refusal_reason IS NULL OR refusal_reason IN ({reason_values})),
    error_code TEXT CHECK (error_code IS NULL OR error_code IN ({error_values})),
    error_message TEXT,
    usage_json TEXT,
    cost_json TEXT,
    finished_at TEXT NOT NULL,
    PRIMARY KEY (cache_key, cycle, attempt_no)
);
"""


@dataclass(frozen=True)
class SemanticCallRecord:
    cache_key: str
    client_kind: str
    repo_id: int
    full_name: str
    sha: str
    attribution_role: str
    schema_version: str
    analyzer_version: str
    model: str
    prompt_version: str
    context_hash: str
    state: CallState
    next_action: NextAction
    attempt: int
    cycle: int
    max_attempts: int
    refusal_reason: RefusalReason | None
    error_code: ErrorCode | None
    error_message: str | None
    next_attempt_at: str | None
    response_json: str | None
    evidence_json: str | None
    usage_json: str | None
    cost_json: str | None
    created_at: str
    updated_at: str
    completed_at: str | None


def connect_cache(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(_schema_sql())
    return conn


def compute_cache_key(
    *,
    sha: str,
    schema_version: str,
    analyzer_version: str,
    model: str,
    prompt_version: str,
    context_hash: str,
    attribution_role: str,
) -> str:
    components = {
        "sha": sha,
        "schema_version": schema_version,
        "analyzer_version": analyzer_version,
        "model": model,
        "prompt_version": prompt_version,
        "context_hash": context_hash,
        "attribution_role": attribution_role,
    }
    for name, value in components.items():
        if not isinstance(value, str) or not value.strip():
            raise CacheError(f"cache key component {name!r} must be a non-empty string")
    return hashlib.sha256(canonical_json(components).encode("utf-8")).hexdigest()


def _parse_state(raw: str) -> CallState:
    try:
        return CallState(raw)
    except ValueError as exc:
        raise CacheError(f"stored unknown call state {raw!r}") from exc


def _parse_action(raw: str) -> NextAction:
    try:
        return NextAction(raw)
    except ValueError as exc:
        raise CacheError(f"stored unknown next_action {raw!r}") from exc


def _parse_reason(raw: str | None) -> RefusalReason | None:
    if raw is None:
        return None
    try:
        return RefusalReason(raw)
    except ValueError as exc:
        raise CacheError(f"stored unknown refusal_reason {raw!r}") from exc


def _parse_error(raw: str | None) -> ErrorCode | None:
    if raw is None:
        return None
    try:
        return ErrorCode(raw)
    except ValueError as exc:
        raise CacheError(f"stored unknown error_code {raw!r}") from exc


def _record_from_row(row: sqlite3.Row) -> SemanticCallRecord:
    return SemanticCallRecord(
        cache_key=row["cache_key"],
        client_kind=row["client_kind"],
        repo_id=int(row["repo_id"]),
        full_name=row["full_name"],
        sha=row["sha"],
        attribution_role=row["attribution_role"],
        schema_version=row["schema_version"],
        analyzer_version=row["analyzer_version"],
        model=row["model"],
        prompt_version=row["prompt_version"],
        context_hash=row["context_hash"],
        state=_parse_state(row["state"]),
        next_action=_parse_action(row["next_action"]),
        attempt=int(row["attempt"]),
        cycle=int(row["cycle"]),
        max_attempts=int(row["max_attempts"]),
        refusal_reason=_parse_reason(row["refusal_reason"]),
        error_code=_parse_error(row["error_code"]),
        error_message=row["error_message"],
        next_attempt_at=row["next_attempt_at"],
        response_json=row["response_json"],
        evidence_json=row["evidence_json"],
        usage_json=row["usage_json"],
        cost_json=row["cost_json"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        completed_at=row["completed_at"],
    )


def get_call(conn: sqlite3.Connection, cache_key: str) -> SemanticCallRecord | None:
    row = conn.execute(
        "SELECT * FROM semantic_calls WHERE cache_key = ?", (cache_key,),
    ).fetchone()
    if row is None:
        return None
    return _record_from_row(row)


def create_call(
    conn: sqlite3.Connection,
    *,
    cache_key: str,
    client_kind: str,
    repo_id: int,
    full_name: str,
    sha: str,
    attribution_role: str,
    schema_version: str,
    analyzer_version: str,
    model: str,
    prompt_version: str,
    context_hash: str,
    max_attempts: int,
    now: str,
) -> SemanticCallRecord:
    for name, value in (
        ("cache_key", cache_key), ("client_kind", client_kind),
        ("full_name", full_name), ("sha", sha), ("attribution_role", attribution_role),
        ("schema_version", schema_version), ("analyzer_version", analyzer_version),
        ("model", model), ("prompt_version", prompt_version),
        ("context_hash", context_hash), ("now", now),
    ):
        if not isinstance(value, str) or not value.strip():
            raise CacheError(f"create_call field {name!r} must be a non-empty string")
    if max_attempts <= 0:
        raise CacheError("max_attempts must be positive")
    with conn:
        conn.execute(
            """
            INSERT INTO semantic_calls (
                cache_key, client_kind, repo_id, full_name, sha, attribution_role,
                schema_version, analyzer_version, model, prompt_version, context_hash,
                state, next_action, attempt, cycle, max_attempts,
                refusal_reason, error_code, error_message, next_attempt_at,
                response_json, evidence_json, usage_json, cost_json,
                created_at, updated_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cache_key, client_kind, int(repo_id), full_name, sha, attribution_role,
                schema_version, analyzer_version, model, prompt_version, context_hash,
                CallState.PENDING.value, NextAction.START.value, 0, 0, int(max_attempts),
                None, None, None, None, None, None, None, None, now, now, None,
            ),
        )
    record = get_call(conn, cache_key)
    if record is None:
        raise CacheError("inserted call is not readable")
    return record


def _required_json(value: Any, where: str) -> str:
    if value is None:
        raise CacheError(f"{where} is required for this transition")
    return canonical_json(value)


def _attempt_fields(
    *,
    usage: dict[str, Any] | None,
    cost: dict[str, Any] | None,
) -> tuple[str | None, str | None]:
    return (
        None if usage is None else canonical_json(usage),
        None if cost is None else canonical_json(cost),
    )


def transition_call(
    conn: sqlite3.Connection,
    cache_key: str,
    to_state: CallState,
    cause: TransitionCause,
    *,
    now: str,
    error_code: ErrorCode | None = None,
    error_message: str | None = None,
    refusal_reason: RefusalReason | None = None,
    next_attempt_at: str | None = None,
    response: dict[str, Any] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    usage: dict[str, Any] | None = None,
    cost: dict[str, Any] | None = None,
) -> SemanticCallRecord:
    """Single writer for semantic_calls.state; validates table and data atomically."""
    if not isinstance(to_state, CallState):
        raise CacheError(f"target state is not declared: {to_state!r}")
    if not isinstance(cause, TransitionCause):
        raise CacheError(f"transition cause is not declared: {cause!r}")
    if not isinstance(now, str) or not now.strip():
        raise CacheError("now must be a non-empty string")
    with conn:
        row = conn.execute(
            "SELECT * FROM semantic_calls WHERE cache_key = ?", (cache_key,),
        ).fetchone()
        if row is None:
            raise CacheError(f"call {cache_key} is not in the cache")
        current = _record_from_row(row)
        pair = (current.state, to_state)
        if pair not in TRANSITIONS or cause not in TRANSITIONS[pair]:
            raise CacheError(
                f"undeclared transition {current.state.value} -> {to_state.value} "
                f"with cause {cause.value}"
            )
        error_message = None if error_message is None else redact_secrets(error_message)[:500]
        values = _transition_values(
            current, to_state, cause, now=now,
            error_code=error_code, error_message=error_message,
            refusal_reason=refusal_reason, next_attempt_at=next_attempt_at,
            response=response, evidence=evidence, usage=usage, cost=cost,
        )
        if current.state == CallState.IN_FLIGHT:
            attempt_usage, attempt_cost = _attempt_fields(usage=usage, cost=cost)
            conn.execute(
                """
                INSERT INTO semantic_call_attempts (
                    cache_key, cycle, attempt_no, state, cause, refusal_reason,
                    error_code, error_message, usage_json, cost_json, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cache_key, current.cycle, current.attempt, to_state.value, cause.value,
                    values["refusal_reason"], values["error_code"], values["error_message"],
                    attempt_usage, attempt_cost, now,
                ),
            )
        cur = conn.execute(
            """
            UPDATE semantic_calls
               SET state = ?, next_action = ?, attempt = ?, cycle = ?,
                   refusal_reason = ?, error_code = ?, error_message = ?,
                   next_attempt_at = ?, response_json = ?, evidence_json = ?,
                   usage_json = ?, cost_json = ?, updated_at = ?, completed_at = ?
             WHERE cache_key = ? AND state = ?
            """,
            (
                to_state.value, values["next_action"], values["attempt"], values["cycle"],
                values["refusal_reason"], values["error_code"], values["error_message"],
                values["next_attempt_at"], values["response_json"], values["evidence_json"],
                values["usage_json"], values["cost_json"], now, values["completed_at"],
                cache_key, current.state.value,
            ),
        )
        if cur.rowcount != 1:
            raise CacheError(f"call {cache_key} changed concurrently")
    record = get_call(conn, cache_key)
    if record is None:
        raise CacheError(f"call {cache_key} disappeared")
    return record


def _transition_values(
    current: SemanticCallRecord,
    to_state: CallState,
    cause: TransitionCause,
    *,
    now: str,
    error_code: ErrorCode | None,
    error_message: str | None,
    refusal_reason: RefusalReason | None,
    next_attempt_at: str | None,
    response: dict[str, Any] | None,
    evidence: list[dict[str, Any]] | None,
    usage: dict[str, Any] | None,
    cost: dict[str, Any] | None,
) -> dict[str, Any]:
    if to_state == CallState.IN_FLIGHT:
        attempt = 1 if current.state == CallState.PENDING else current.attempt + 1
        if attempt > current.max_attempts:
            raise CacheError(
                f"attempt {attempt} exceeds max_attempts {current.max_attempts}"
            )
        return {
            "next_action": NextAction.AWAIT_PROVIDER.value,
            "attempt": attempt, "cycle": current.cycle,
            "refusal_reason": None, "error_code": None, "error_message": None,
            "next_attempt_at": None, "response_json": None, "evidence_json": None,
            "usage_json": None, "cost_json": None, "completed_at": None,
        }
    if to_state == CallState.SUCCESS:
        if error_code is not None or refusal_reason is not None or error_message is not None:
            raise CacheError("success must not carry error or refusal fields")
        if next_attempt_at is not None:
            raise CacheError("success must not carry next_attempt_at")
        return {
            "next_action": NextAction.DONE.value,
            "attempt": current.attempt, "cycle": current.cycle,
            "refusal_reason": None, "error_code": None, "error_message": None,
            "next_attempt_at": None,
            "response_json": _required_json(response, "response"),
            "evidence_json": _required_json(evidence, "evidence"),
            "usage_json": _required_json(usage, "usage"),
            "cost_json": _required_json(cost, "cost"),
            "completed_at": now,
        }
    if to_state == CallState.REFUSED:
        if refusal_reason is None:
            raise CacheError("refused state requires refusal_reason")
        if cause == TransitionCause.MODEL_REFUSAL:
            if refusal_reason not in MODEL_REFUSAL_REASONS:
                raise CacheError("model_refusal requires a model refusal reason")
            if response is None or "status" not in response or response["status"] != "refused":
                raise CacheError("model_refusal requires a refused response payload")
            if error_code is not None:
                raise CacheError("model_refusal must not carry error_code")
            response_json: str | None = canonical_json(response)
        else:
            if refusal_reason != RefusalReason.INVALID_RESPONSE:
                raise CacheError("invalid_answer requires refusal_reason=invalid_response")
            if response is not None:
                raise CacheError("invalid_answer must not store a response payload")
            response_json = None
        return {
            "next_action": NextAction.DONE.value,
            "attempt": current.attempt, "cycle": current.cycle,
            "refusal_reason": refusal_reason.value,
            "error_code": None if error_code is None else error_code.value,
            "error_message": error_message,
            "next_attempt_at": None,
            "response_json": response_json,
            "evidence_json": None,
            "usage_json": None if usage is None else canonical_json(usage),
            "cost_json": None if cost is None else canonical_json(cost),
            "completed_at": now,
        }
    if to_state == CallState.RETRY and current.state in (CallState.TIMEOUT, CallState.FAILED):
        if cause != TransitionCause.MANUAL_RETRY:
            raise CacheError("manual retry transition requires cause manual_retry")
        if error_code is not None or refusal_reason is not None or error_message is not None:
            raise CacheError("manual retry must not carry error or refusal fields")
        if response is not None or evidence is not None or usage is not None or cost is not None:
            raise CacheError("manual retry must not carry call payload")
        return {
            "next_action": NextAction.RETRY.value,
            "attempt": 0, "cycle": current.cycle + 1,
            "refusal_reason": None, "error_code": None, "error_message": None,
            "next_attempt_at": now,
            "response_json": None, "evidence_json": None,
            "usage_json": None, "cost_json": None, "completed_at": None,
        }
    if to_state == CallState.RETRY:
        if error_code is None:
            raise CacheError("retry state requires error_code")
        if cause == TransitionCause.TIMEOUT and error_code != ErrorCode.TIMEOUT:
            raise CacheError("timeout cause requires error_code=timeout")
        if cause == TransitionCause.INTERRUPTED and error_code != ErrorCode.INTERRUPTED:
            raise CacheError("interrupted cause requires error_code=interrupted")
        if cause == TransitionCause.TRANSIENT_ERROR and error_code == ErrorCode.TIMEOUT:
            raise CacheError("transient_error must use a non-timeout error_code")
        if not isinstance(next_attempt_at, str) or not next_attempt_at.strip():
            raise CacheError("retry state requires next_attempt_at")
        if response is not None or evidence is not None:
            raise CacheError("retry state must not carry response or evidence")
        return {
            "next_action": NextAction.RETRY.value,
            "attempt": current.attempt, "cycle": current.cycle,
            "refusal_reason": None,
            "error_code": error_code.value,
            "error_message": error_message,
            "next_attempt_at": next_attempt_at,
            "response_json": None, "evidence_json": None,
            "usage_json": None, "cost_json": None, "completed_at": None,
        }
    if to_state == CallState.TIMEOUT:
        if error_code != ErrorCode.TIMEOUT:
            raise CacheError("timeout state requires error_code=timeout")
        if response is not None or evidence is not None or refusal_reason is not None:
            raise CacheError("timeout state must not carry answer or refusal payload")
        return {
            "next_action": NextAction.MANUAL_RETRY.value,
            "attempt": current.attempt, "cycle": current.cycle,
            "refusal_reason": None, "error_code": error_code.value,
            "error_message": error_message, "next_attempt_at": None,
            "response_json": None, "evidence_json": None,
            "usage_json": None if usage is None else canonical_json(usage),
            "cost_json": None if cost is None else canonical_json(cost),
            "completed_at": now,
        }
    if to_state == CallState.FAILED:
        if error_code is None:
            raise CacheError("failed state requires error_code")
        if response is not None or evidence is not None or refusal_reason is not None:
            raise CacheError("failed state must not carry answer or refusal payload")
        return {
            "next_action": NextAction.MANUAL_RETRY.value,
            "attempt": current.attempt, "cycle": current.cycle,
            "refusal_reason": None, "error_code": error_code.value,
            "error_message": error_message, "next_attempt_at": None,
            "response_json": None, "evidence_json": None,
            "usage_json": None if usage is None else canonical_json(usage),
            "cost_json": None if cost is None else canonical_json(cost),
            "completed_at": now,
        }
    raise CacheError(f"unsupported target state {to_state.value}")


def list_attempts(conn: sqlite3.Connection, cache_key: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT cache_key, cycle, attempt_no, state, cause, refusal_reason,
               error_code, error_message, usage_json, cost_json, finished_at
          FROM semantic_call_attempts
         WHERE cache_key = ?
         ORDER BY cycle ASC, attempt_no ASC
        """,
        (cache_key,),
    ).fetchall()
    attempts: list[dict[str, Any]] = []
    for row in rows:
        attempts.append({
            "cache_key": row["cache_key"],
            "cycle": int(row["cycle"]),
            "attempt_no": int(row["attempt_no"]),
            "state": _parse_state(row["state"]).value,
            "cause": row["cause"],
            "refusal_reason": _parse_reason(row["refusal_reason"]).value
            if row["refusal_reason"] is not None else None,
            "error_code": _parse_error(row["error_code"]).value
            if row["error_code"] is not None else None,
            "error_message": row["error_message"],
            "usage_json": row["usage_json"],
            "cost_json": row["cost_json"],
            "finished_at": row["finished_at"],
        })
    return attempts


def count_attempts(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) AS c FROM semantic_call_attempts").fetchone()
    return int(row["c"])


def count_in_flight(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM semantic_calls WHERE state = ?",
        (CallState.IN_FLIGHT.value,),
    ).fetchone()
    return int(row["c"])


def sum_cost_micros(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        "SELECT cost_json FROM semantic_call_attempts WHERE cost_json IS NOT NULL"
    ).fetchall()
    total = 0
    unreported = 0
    for row in rows:
        data = json.loads(row["cost_json"])
        if "amount_micros" not in data:
            raise CacheError("stored cost_json has no amount_micros field")
        amount = data["amount_micros"]
        if amount is None:
            unreported += 1
            continue
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            raise CacheError(f"stored cost amount_micros is invalid: {amount!r}")
        total += amount
    return {"total_micros": total, "unreported_attempts": unreported}
