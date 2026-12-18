from __future__ import annotations

import sqlite3

import pytest

from archmimicry import db, lifecycle
from archmimicry.lifecycle import Reason, RepoState, TRANSITIONS, UnknownTransition

from .conftest import repo_metadata


def _insert(cfg, repo_id: int = 1) -> int:
    conn = db.connect(cfg)
    try:
        rid, created = db.insert_repo(
            conn, repo_metadata(repo_id, f"acme/repo{repo_id}"),
            lang_group="ts_js", cohort="ai_native", cohort_evidence="test",
            inclusion_reason="test:query", queue_priority=0,
        )
        assert created
        conn.commit()
        return rid
    finally:
        conn.close()


def test_unknown_reason_and_state_are_rejected(cfg):
    conn = db.connect(cfg)
    rid = _insert(cfg)
    with pytest.raises(UnknownTransition):
        lifecycle.transition(conn, rid, RepoState.SCREENING, Reason.SCREENED_ELIGIBLE)
    with pytest.raises(UnknownTransition):
        lifecycle.transition(conn, rid, RepoState.SCREENED, Reason.SCREEN_CLAIM)
    conn.close()


def test_every_declared_transition_is_accepted_and_audited(cfg):
    conn = db.connect(cfg)
    for (from_state, to_state), reasons in sorted(
        TRANSITIONS.items(), key=lambda item: (item[0][0].value, item[0][1].value)
    ):
        for reason in sorted(reasons, key=lambda r: r.value):
            rid = _insert(cfg, repo_id=hash((from_state.value, to_state.value, reason.value)) % 900000 + 1000)
            conn.execute(
                "UPDATE repos SET status = ?, status_reason = 'discovered' WHERE id = ?",
                (from_state.value, rid),
            )
            conn.commit()
            before = conn.execute("SELECT COUNT(*) AS c FROM repo_transitions").fetchone()["c"]
            lifecycle.transition(conn, rid, to_state, reason, detail={"test": True})
            row = conn.execute("SELECT status, status_reason FROM repos WHERE id = ?", (rid,)).fetchone()
            assert row["status"] == to_state.value
            assert row["status_reason"] == reason.value
            after = conn.execute("SELECT COUNT(*) AS c FROM repo_transitions").fetchone()["c"]
            assert after == before + 1
            conn.commit()
    conn.close()


def test_undeclared_pair_is_rejected_and_absent_from_table(cfg):
    assert (RepoState.FAILED, RepoState.SCREENING) not in TRANSITIONS
    conn = db.connect(cfg)
    rid = _insert(cfg, repo_id=900)
    conn.execute(
        "UPDATE repos SET status = 'failed', status_reason = 'clone_failed' WHERE id = ?", (rid,)
    )
    with pytest.raises(UnknownTransition):
        lifecycle.transition(conn, rid, RepoState.SCREENING, Reason.RESCREEN_REQUESTED)
    conn.close()


def test_attempts_bump_and_screened_at_are_set_once(cfg):
    conn = db.connect(cfg)
    rid = _insert(cfg, repo_id=901)
    lifecycle.transition(conn, rid, RepoState.SCREENING, Reason.SCREEN_CLAIM, bump_attempts=True)
    lifecycle.transition(conn, rid, RepoState.SCREENED, Reason.SCREENED_ELIGIBLE)
    row = conn.execute("SELECT attempts, screened_at FROM repos WHERE id = ?", (rid,)).fetchone()
    assert row["attempts"] == 1
    assert row["screened_at"] is not None
    with pytest.raises(UnknownTransition):
        lifecycle.transition(conn, rid, RepoState.ACCEPTED, Reason.SCREENED_ELIGIBLE)
    conn.close()


def test_optimistic_write_detects_concurrent_change(cfg):
    conn = db.connect(cfg)
    rid = _insert(cfg, repo_id=902)
    conn.execute("UPDATE repos SET status = 'rejected' WHERE id = ?", (rid,))
    with pytest.raises(UnknownTransition):
        lifecycle.transition(conn, rid, RepoState.SCREENING, Reason.SCREEN_CLAIM)
    conn.close()


def test_repo_insert_is_idempotent(cfg):
    conn = db.connect(cfg)
    first = repo_metadata(903, "acme/only-once")
    rid1, created1 = db.insert_repo(
        conn, first, lang_group="python", cohort="ai_native", cohort_evidence="x",
        inclusion_reason="x", queue_priority=0,
    )
    rid2, created2 = db.insert_repo(
        conn, repo_metadata(903, "acme/only-once"), lang_group="python",
        cohort="ai_native", cohort_evidence="x", inclusion_reason="x", queue_priority=0,
    )
    assert (rid1, created1) == (903, True)
    assert (rid2, created2) == (903, False)
    assert conn.execute("SELECT COUNT(*) AS c FROM repos WHERE id = 903").fetchone()["c"] == 1
    conn.close()


def test_measurement_upsert_by_cache_key(cfg):
    conn = db.connect(cfg)
    rid = _insert(cfg, repo_id=904)
    db.put_measurement(conn, rid, "screen_bundle", "a", "ok", {"v": 1}, "1")
    db.put_measurement(conn, rid, "screen_bundle", "b", "ok", {"v": 2}, "1")
    row = db.get_measurement(conn, rid, "screen_bundle")
    assert row["cache_key"] == "b"
    assert row["value_json"] == '{"v": 2}'
    assert conn.execute("SELECT COUNT(*) AS c FROM measurements WHERE repo_id = 904").fetchone()["c"] == 1
    with pytest.raises(ValueError):
        db.put_measurement(conn, rid, "x", "c", "silent", {}, "1")
    conn.close()


def test_schema_is_reopenable(cfg):
    conn = db.connect(cfg)
    conn.close()
    conn = db.connect(cfg, readonly=True)
    assert conn.execute("SELECT COUNT(*) AS c FROM repos").fetchone()["c"] == 0
    conn.close()
