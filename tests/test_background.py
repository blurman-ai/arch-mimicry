from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from archmimicry import background, budget, cli, db, git_ops, lifecycle, status
from archmimicry.config import ConfigError, Strategy, load_config
from archmimicry.gh import GitHubError
from archmimicry.lifecycle import Reason, RepoState

from .conftest import repo_metadata


class FakeClient:
    def __init__(self, pages=None, handler=None):
        self.pages = {} if pages is None else pages
        self.handler = handler
        self.calls = []
        self.requests_made = 0

    def search_repositories(self, query, page, per_page):
        self.calls.append((query, page, per_page))
        self.requests_made += 1
        if self.handler is not None:
            return self.handler(query, page, per_page)
        entry = self.pages[page] if page in self.pages else {"total_count": 0, "items": []}
        if isinstance(entry, Exception):
            raise entry
        return entry


def _search_cfg(cfg, **changes):
    limits = dataclasses.replace(
        cfg.limits,
        search_per_page=changes.pop("search_per_page", 2),
        search_pages_per_strategy=changes.pop("search_pages_per_strategy", 3),
        retry_backoff_seconds=changes.pop("retry_backoff_seconds", 1800),
    )
    bg = dataclasses.replace(
        cfg.background,
        window_hours=changes.pop("window_hours", 6),
        lookback_windows=changes.pop("lookback_windows", 1),
        window_fields=changes.pop("window_fields", ("created",)),
        history_refresh_interval_seconds=changes.pop(
            "history_refresh_interval_seconds", 3600
        ),
    )
    strategies = changes.pop("strategies", (cfg.strategies[0],))
    return dataclasses.replace(
        cfg, limits=limits, background=bg, strategies=strategies, **changes
    )


def _git(repo: Path, args: list[str], env: dict[str, str] | None = None) -> str:
    full_env = dict(os.environ)
    full_env.update(env or {})
    out = subprocess.run(
        ["git", *args], cwd=repo, env=full_env, check=True,
        capture_output=True, text=True,
    )
    return out.stdout.strip()


def _commit_env(day: int) -> dict[str, str]:
    ts = f"2025-01-{day:02d}T00:00:00Z"
    return {"GIT_AUTHOR_DATE": ts, "GIT_COMMITTER_DATE": ts}


def _make_remote(base: Path, commits: int) -> tuple[Path, Path]:
    remote = base / "remote.git"
    work = base / "work"
    base.mkdir(parents=True, exist_ok=True)
    _git(base, ["init", "-q", "--bare", "-b", "main", str(remote)])
    _git(base, ["clone", "-q", str(remote), str(work)])
    _git(work, ["config", "user.name", "Fixture"])
    _git(work, ["config", "user.email", "fixture@example.com"])
    for i in range(commits):
        _commit(work, f"c{i + 1}", _commit_env(i + 1))
    _git(work, ["push", "-q", "origin", "main"])
    return remote, work


def _commit(work: Path, text: str, env: dict[str, str]) -> None:
    with (work / "a.py").open("a", encoding="utf-8") as fh:
        fh.write(text + "\n")
    _git(work, ["add", "a.py"], env=env)
    _git(work, ["commit", "-q", "-m", text], env=env)


def _insert_repo(cfg, metadata: dict, *, status_value: str | None = None) -> None:
    conn = db.connect(cfg)
    db.insert_repo(
        conn, metadata, lang_group="python", cohort="ai_native",
        cohort_evidence="test", inclusion_reason="test", queue_priority=0,
    )
    if status_value == "accepted":
        repo_id = int(metadata["id"])
        lifecycle.transition(conn, repo_id, RepoState.SCREENING, Reason.SCREEN_CLAIM)
        lifecycle.transition(conn, repo_id, RepoState.SCREENED, Reason.SCREENED_ELIGIBLE)
        lifecycle.transition(conn, repo_id, RepoState.ACCEPTED, Reason.SELECTION_ACCEPTED)
    conn.commit()
    conn.close()


def test_cli_accepts_background_flags():
    args = cli.build_parser().parse_args([
        "run", "--background", "--once", "--max-steps", "3", "--deepen-history", "50",
    ])
    assert args.command == "run"
    assert args.background is True
    assert args.once is True
    assert args.max_steps == 3
    assert args.deepen_history == 50


def test_window_pages_resume_after_stop_without_duplicates(cfg):
    fixed = datetime(2026, 12, 19, 12, 15, tzinfo=timezone.utc)
    cfg = _search_cfg(cfg)
    pages = {
        1: {"total_count": 3, "items": [
            repo_metadata(9001, "acme/a", fork=True),
            repo_metadata(9002, "acme/b", fork=True),
        ]},
        2: {"total_count": 3, "items": [repo_metadata(9003, "acme/c", fork=True)]},
    }
    client = FakeClient(pages)
    conn = db.connect(cfg)
    first = background.run_background(
        conn, cfg, client=client, now_fn=lambda: fixed, max_steps=1, once=True,
    )
    assert first.steps_done == 1
    assert len(client.calls) == 1
    window = conn.execute("SELECT * FROM search_windows").fetchone()
    assert window["state"] == "running"
    assert window["next_page"] == 2
    assert window["query"] == (
        "language:TypeScript topic:nextjs is:public archived:false fork:false "
        "size:30..120000 created:2026-12-19T06:00:00Z..2026-12-19T11:59:59Z"
    )
    assert window["strategy_name"] == cfg.strategies[0].name
    row = conn.execute("SELECT cursor_at FROM search_streams").fetchone()
    assert row["cursor_at"] == "2026-12-19T12:00:00Z"
    assert conn.execute("SELECT COUNT(*) AS c FROM background_steps").fetchone()["c"] == 1
    conn.close()

    conn = db.connect(cfg)
    second = background.run_background(
        conn, cfg, client=client, now_fn=lambda: fixed, max_steps=1, once=True,
    )
    assert second.steps_done == 1
    assert [call[1] for call in client.calls] == [1, 2]
    done = conn.execute("SELECT * FROM search_windows").fetchone()
    assert done["state"] == "done"
    assert done["next_page"] == 3
    assert done["pages_fetched"] == 2
    assert conn.execute("SELECT COUNT(*) AS c FROM repos").fetchone()["c"] == 3
    assert conn.execute("SELECT COUNT(*) AS c FROM search_hits").fetchone()["c"] == 3
    assert conn.execute("SELECT COUNT(*) AS c FROM search_runs").fetchone()["c"] == 1
    run_row = conn.execute("SELECT status, pages_fetched, error FROM search_runs").fetchone()
    assert (run_row["status"], run_row["pages_fetched"], run_row["error"]) == ("ok", 2, None)
    keys = [r["step_key"] for r in conn.execute(
        "SELECT step_key FROM background_steps ORDER BY id"
    )]
    assert keys == [
        f"search:{done['id']}:page:1:attempt:0",
        f"search:{done['id']}:page:2:attempt:0",
    ]
    conn.close()

    conn = db.connect(cfg)
    idle = background.run_background(
        conn, cfg, client=client, now_fn=lambda: fixed, max_steps=1, once=True,
    )
    assert idle.steps_done == 0
    assert len(client.calls) == 2
    assert conn.execute("SELECT COUNT(*) AS c FROM repos").fetchone()["c"] == 3
    assert conn.execute("SELECT COUNT(*) AS c FROM background_steps").fetchone()["c"] == 2
    conn.close()


def test_sliding_windows_advance_cursor_when_time_moves(cfg):
    cfg = _search_cfg(cfg)
    first_now = datetime(2026, 12, 19, 12, 15, tzinfo=timezone.utc)
    client = FakeClient({1: {"total_count": 0, "items": []}})
    conn = db.connect(cfg)
    background.run_background(
        conn, cfg, client=client, now_fn=lambda: first_now, max_steps=1, once=True,
    )
    assert conn.execute(
        "SELECT COUNT(*) AS c FROM search_windows WHERE state = 'done'"
    ).fetchone()["c"] == 1
    assert conn.execute("SELECT cursor_at FROM search_streams").fetchone()[0] \
        == "2026-12-19T12:00:00Z"

    second_now = datetime(2026, 12, 19, 18, 15, tzinfo=timezone.utc)
    background.run_background(
        conn, cfg, client=client, now_fn=lambda: second_now, max_steps=1, once=True,
    )
    windows = [
        dict(row) for row in conn.execute(
            "SELECT window_start, window_end, query, state FROM search_windows ORDER BY id"
        )
    ]
    assert len(windows) == 2
    assert (windows[0]["window_start"], windows[0]["window_end"]) == (
        "2026-12-19T06:00:00Z", "2026-12-19T11:59:59Z",
    )
    assert (windows[1]["window_start"], windows[1]["window_end"]) == (
        "2026-12-19T12:00:00Z", "2026-12-19T17:59:59Z",
    )
    assert "created:2026-12-19T12:00:00Z..2026-12-19T17:59:59Z" in windows[1]["query"]
    assert all(window["state"] == "done" for window in windows)
    assert conn.execute("SELECT cursor_at FROM search_streams").fetchone()[0] \
        == "2026-12-19T18:00:00Z"
    assert len(client.calls) == 2
    assert client.calls[0][0] != client.calls[1][0]
    conn.close()


def test_signal_stop_during_step_finishes_step_then_exits(cfg):
    fixed = datetime(2026, 12, 19, 12, 15, tzinfo=timezone.utc)
    cfg = _search_cfg(cfg)
    stop = threading.Event()

    def handler(query, page, per_page):
        if page == 1:
            stop.set()
        return {
            "total_count": 3,
            "items": (
                [repo_metadata(9101, "acme/a", fork=True),
                 repo_metadata(9102, "acme/b", fork=True)]
                if page == 1 else [repo_metadata(9103, "acme/c", fork=True)]
            ),
        }

    client = FakeClient(handler=handler)
    conn = db.connect(cfg)
    stats = background.run_background(
        conn, cfg, client=client, stop_event=stop, now_fn=lambda: fixed,
    )
    assert stats.stopped is True
    assert stats.steps_done == 1
    assert len(client.calls) == 1
    step = conn.execute("SELECT state FROM background_steps").fetchone()
    assert step["state"] == "done"
    assert conn.execute("SELECT next_page FROM search_windows").fetchone()[0] == 2
    conn.close()

    conn = db.connect(cfg)
    stop2 = threading.Event()
    rest = background.run_background(
        conn, cfg, client=client, stop_event=stop2, now_fn=lambda: fixed,
        max_steps=1, once=True,
    )
    assert rest.steps_done == 1
    assert [call[1] for call in client.calls] == [1, 2]
    assert conn.execute("SELECT next_page FROM search_windows").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) AS c FROM background_steps").fetchone()["c"] == 2
    conn.close()


def test_failed_window_waits_backoff_and_retries_same_page(cfg):
    fixed = datetime(2026, 12, 19, 12, 15, tzinfo=timezone.utc)
    cfg = _search_cfg(cfg)
    calls = {"n": 0}

    def handler(query, page, per_page):
        calls["n"] += 1
        if calls["n"] == 1:
            raise GitHubError("HTTP 403: rate limit", status=403)
        return {"total_count": 1, "items": [repo_metadata(9201, "acme/x", fork=True)]}

    client = FakeClient(handler=handler)
    conn = db.connect(cfg)
    failed = background.run_background(
        conn, cfg, client=client, now_fn=lambda: fixed, max_steps=1, once=True,
    )
    assert failed.steps_failed == 1
    window = conn.execute("SELECT * FROM search_windows").fetchone()
    assert window["state"] == "failed"
    assert window["attempts"] == 1
    assert window["error_code"] == "api_error"
    assert window["next_attempt_at"] == "2026-12-19T12:45:00Z"
    step = conn.execute("SELECT * FROM background_steps").fetchone()
    assert step["state"] == "failed" and step["error_code"] == "api_error"
    run_row = conn.execute("SELECT status, error FROM search_runs").fetchone()
    assert run_row["status"] == "error" and "rate limit" in run_row["error"]

    later = background.run_background(
        conn, cfg, client=client, now_fn=lambda: fixed, max_steps=1, once=True,
    )
    assert later.steps_done + later.steps_failed == 0
    assert calls["n"] == 1

    after = fixed + timedelta(seconds=1801)
    retried = background.run_background(
        conn, cfg, client=client, now_fn=lambda: after, max_steps=1, once=True,
    )
    assert retried.steps_done == 1
    assert calls["n"] == 2
    window = conn.execute("SELECT * FROM search_windows").fetchone()
    assert window["state"] == "done"
    assert window["error_code"] is None
    assert conn.execute("SELECT status, error FROM search_runs").fetchone()[:] == ("ok", None)
    keys = [r["step_key"] for r in conn.execute(
        "SELECT step_key FROM background_steps ORDER BY id"
    )]
    assert keys == [
        f"search:{window['id']}:page:1:attempt:0",
        f"search:{window['id']}:page:1:attempt:1",
    ]
    assert conn.execute("SELECT COUNT(*) AS c FROM repos").fetchone()["c"] == 1
    conn.close()


def test_screen_resume_after_crash_keeps_single_claim(cfg, monkeypatch):
    cfg = _search_cfg(cfg, strategies=())
    _insert_repo(cfg, repo_metadata(9301, "acme/screen"))
    calls = []

    def crash(conn, cfg_arg, repo_id):
        calls.append(repo_id)
        raise KeyboardInterrupt("killed mid-step")

    monkeypatch.setattr(background.screening, "screen_claimed", crash)
    conn = db.connect(cfg)
    with pytest.raises(KeyboardInterrupt):
        background.run_background(
            conn, cfg, client=FakeClient(), max_steps=1, once=True,
        )
    row = conn.execute("SELECT status, attempts FROM repos WHERE id = 9301").fetchone()
    assert (row["status"], row["attempts"]) == ("screening", 1)
    step = conn.execute("SELECT * FROM background_steps").fetchone()
    assert step["state"] == "running"
    assert step["step_key"] == "screen:9301:attempt:1"
    claims = conn.execute(
        "SELECT COUNT(*) AS c FROM repo_transitions WHERE repo_id = 9301 "
        "AND to_status = 'screening' AND reason = 'screen_claim'"
    ).fetchone()["c"]
    assert claims == 1
    conn.close()

    def finish(conn_arg, cfg_arg, repo_id):
        calls.append(repo_id)
        lifecycle.transition(conn_arg, repo_id, RepoState.SCREENED, Reason.SCREENED_ELIGIBLE)
        conn_arg.commit()
        return background.screening.ScreenOutcome(
            repo_id, RepoState.SCREENED, Reason.SCREENED_ELIGIBLE, False,
        )

    monkeypatch.setattr(background.screening, "screen_claimed", finish)
    conn = db.connect(cfg)
    stats = background.run_background(
        conn, cfg, client=FakeClient(), max_steps=1, once=True,
    )
    assert stats.steps_done == 1
    assert calls == [9301, 9301]
    row = conn.execute("SELECT status, attempts FROM repos WHERE id = 9301").fetchone()
    assert (row["status"], row["attempts"]) == ("screened", 1)
    assert conn.execute("SELECT COUNT(*) AS c FROM background_steps").fetchone()["c"] == 1
    step = conn.execute("SELECT state FROM background_steps").fetchone()
    assert step["state"] == "done"
    claims = conn.execute(
        "SELECT COUNT(*) AS c FROM repo_transitions WHERE repo_id = 9301 "
        "AND to_status = 'screening' AND reason = 'screen_claim'"
    ).fetchone()["c"]
    assert claims == 1
    conn.close()


def test_screen_restart_moves_to_next_repo_not_first(cfg, monkeypatch):
    cfg = _search_cfg(cfg, strategies=())
    _insert_repo(cfg, repo_metadata(9311, "acme/one"))
    _insert_repo(cfg, repo_metadata(9312, "acme/two"))
    seen = []

    def finish(conn_arg, cfg_arg, repo_id):
        seen.append(repo_id)
        lifecycle.transition(conn_arg, repo_id, RepoState.SCREENED, Reason.SCREENED_ELIGIBLE)
        conn_arg.commit()
        return background.screening.ScreenOutcome(
            repo_id, RepoState.SCREENED, Reason.SCREENED_ELIGIBLE, False,
        )

    monkeypatch.setattr(background.screening, "screen_claimed", finish)
    conn = db.connect(cfg)
    first = background.run_background(
        conn, cfg, client=FakeClient(), max_steps=1, once=True,
    )
    assert first.steps_done == 1 and seen == [9311]
    conn.close()
    conn = db.connect(cfg)
    second = background.run_background(
        conn, cfg, client=FakeClient(), max_steps=1, once=True,
    )
    assert second.steps_done == 1 and seen == [9311, 9312]
    assert conn.execute(
        "SELECT COUNT(*) AS c FROM background_steps WHERE state = 'done'"
    ).fetchone()["c"] == 2
    assert conn.execute(
        "SELECT SUM(attempts) AS c FROM repos WHERE id IN (9311, 9312)"
    ).fetchone()["c"] == 2
    conn.close()


def test_refresh_history_fetches_new_commit_once_and_schedules_next(cfg, tmp_path):
    remote, work = _make_remote(tmp_path / "git", 5)
    repo_id = 9401
    repo_dir = budget.repo_dir(cfg, repo_id)
    git_ops.clone_shallow_blobless(
        f"file://{remote}", repo_dir, "2025-01-03T00:00:00Z", 30,
    )
    old_head = git_ops.head_sha(repo_dir, 30)
    _commit(work, "c6", {
        "GIT_AUTHOR_DATE": "2026-12-19T00:00:00Z",
        "GIT_COMMITTER_DATE": "2026-12-19T00:00:00Z",
    })
    _git(work, ["push", "-q", "origin", "main"])
    new_head = _git(work, ["rev-parse", "HEAD"])
    fixed = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    cfg = _search_cfg(
        cfg, strategies=(), history_refresh_interval_seconds=3600,
    )
    _insert_repo(cfg, repo_metadata(repo_id, "acme/history"), status_value="accepted")
    conn = db.connect(cfg)
    first = background.run_background(
        conn, cfg, client=FakeClient(), now_fn=lambda: fixed, max_steps=1, once=True,
    )
    assert first.refreshed == 1 and first.steps_done == 1
    history = conn.execute("SELECT * FROM repo_history WHERE repo_id = ?", (repo_id,)).fetchone()
    assert history["refresh_seq"] == 1
    assert history["last_remote_sha"] == new_head
    assert history["last_local_sha"] == new_head
    assert history["last_new_commits"] == 1
    assert history["next_refresh_at"] == "2026-12-19T13:00:00Z"
    assert git_ops.head_sha(repo_dir, 30) == new_head
    assert new_head != old_head
    step = conn.execute("SELECT kind, state, summary_json FROM background_steps").fetchone()
    assert (step["kind"], step["state"]) == ("refresh_repo", "done")
    assert json.loads(step["summary_json"])["new_commits"] == 1
    conn.close()

    conn = db.connect(cfg)
    idle = background.run_background(
        conn, cfg, client=FakeClient(), now_fn=lambda: fixed, max_steps=1, once=True,
    )
    assert idle.steps_done == 0
    assert conn.execute("SELECT COUNT(*) AS c FROM background_steps").fetchone()["c"] == 1
    history = conn.execute("SELECT refresh_seq FROM repo_history WHERE repo_id = ?", (repo_id,)).fetchone()
    assert history["refresh_seq"] == 1
    conn.close()


def test_fetch_helpers_request_blobless_fetch_without_checkout(monkeypatch, tmp_path):
    calls = []

    def fake_run_git(args, cwd, timeout, *, lazy_fetch=False, input_data=None):
        calls.append((list(args), lazy_fetch))
        if args[:2] == ["check-ref-format", "--branch"]:
            return (args[2] + "\n").encode()
        if args[0] == "rev-parse" and args[1] == "HEAD":
            return (b"a" * 40 + b"\n")
        if args[0] == "rev-parse":
            return (b"b" * 40 + b"\n")
        return b""

    monkeypatch.setattr(git_ops, "run_git", fake_run_git)
    git_ops.fetch_branch_blobless(tmp_path, "main", 5)
    fetch = [args for args, _ in calls if args[0] == "fetch"][0]
    assert "--filter=blob:none" in fetch
    assert "--no-tags" in fetch
    assert "+refs/heads/main:refs/remotes/origin/main" in fetch
    assert not any("checkout" in arg for arg in fetch)
    calls.clear()
    git_ops.deepen_history_blobless(tmp_path, "main", 7, 5)
    fetch = [args for args, _ in calls if args[0] == "fetch"][0]
    assert "--deepen=7" in fetch
    assert "--filter=blob:none" in fetch
    assert not any("checkout" in arg for arg in fetch)


def test_deepen_history_blobless_advances_without_content_and_is_idempotent(cfg, tmp_path):
    remote, work = _make_remote(tmp_path / "git", 12)
    repo_id = 9501
    repo_dir = budget.repo_dir(cfg, repo_id)
    git_ops.clone_shallow_blobless(
        f"file://{remote}", repo_dir, "2025-01-09T00:00:00Z", 30,
    )
    before = int(git_ops.run_git_text(["rev-list", "--count", "HEAD"], repo_dir, 30))
    files_before = sorted(
        p.relative_to(repo_dir).as_posix()
        for p in repo_dir.rglob("*") if ".git" not in p.parts and p.is_file()
    )
    fixed = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    cfg = _search_cfg(cfg, strategies=(), history_refresh_interval_seconds=3600)
    _insert_repo(cfg, repo_metadata(repo_id, "acme/deepen"), status_value="accepted")
    conn = db.connect(cfg)
    conn.execute(
        "INSERT INTO repo_history(repo_id, next_refresh_at, updated_at) VALUES (?, ?, ?)",
        (repo_id, "2027-01-01T00:00:00Z", "2026-12-19T12:00:00Z"),
    )
    conn.commit()
    first = background.run_background(
        conn, cfg, client=FakeClient(), now_fn=lambda: fixed, max_steps=1,
        once=True, deepen_history=2,
    )
    assert first.deepened == 1 and first.steps_done == 1
    after = int(git_ops.run_git_text(["rev-list", "--count", "HEAD"], repo_dir, 30))
    assert after > before
    files_after = sorted(
        p.relative_to(repo_dir).as_posix()
        for p in repo_dir.rglob("*") if ".git" not in p.parts and p.is_file()
    )
    assert files_after == files_before
    history = conn.execute("SELECT * FROM repo_history WHERE repo_id = ?", (repo_id,)).fetchone()
    assert history["deepen_applied"] == 2
    step = conn.execute("SELECT kind, state, summary_json FROM background_steps").fetchone()
    assert (step["kind"], step["state"]) == ("deepen_repo", "done")
    assert json.loads(step["summary_json"])["deepen_applied"] == 2
    assert history["history_complete"] in (0, 1)
    was_shallow = not bool(history["history_complete"])
    conn.close()

    conn = db.connect(cfg)
    idle = background.run_background(
        conn, cfg, client=FakeClient(), now_fn=lambda: fixed, max_steps=1,
        once=True, deepen_history=2,
    )
    assert idle.steps_done == 0
    assert conn.execute("SELECT COUNT(*) AS c FROM background_steps").fetchone()["c"] == 1
    if was_shallow:
        more = background.run_background(
            conn, cfg, client=FakeClient(), now_fn=lambda: fixed, max_steps=1,
            once=True, deepen_history=4,
        )
        assert more.deepened == 1
        history = conn.execute(
            "SELECT deepen_applied, deepen_seq FROM repo_history WHERE repo_id = ?",
            (repo_id,),
        ).fetchone()
        assert history["deepen_applied"] == 4
        assert history["deepen_seq"] == 2
    conn.close()


def test_background_config_rejects_unknown_window_field(tmp_path):
    text = (Path(__file__).resolve().parents[1] / "configs" / "pilot.yaml").read_text()
    text = text.replace("    - pushed\n", "    - stars\n", 1)
    bad = tmp_path / "configs" / "pilot.yaml"
    bad.parent.mkdir(parents=True)
    bad.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match="window_fields supports only created and pushed"):
        load_config(bad)


def test_refresh_respects_disk_budget(cfg, monkeypatch):
    fixed = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    cfg = _search_cfg(cfg, strategies=(), history_refresh_interval_seconds=3600)
    cfg = dataclasses.replace(
        cfg, limits=dataclasses.replace(cfg.limits, disk_budget_bytes=100)
    )
    _insert_repo(cfg, repo_metadata(9651, "acme/budget"), status_value="accepted")
    budget.repo_dir(cfg, 9651).mkdir(parents=True)
    monkeypatch.setattr(budget, "dir_size_bytes", lambda path: 1000)
    called = []
    monkeypatch.setattr(
        background.git_ops, "fetch_branch_blobless",
        lambda *args, **kwargs: called.append(1),
    )
    conn = db.connect(cfg)
    stats = background.run_background(
        conn, cfg, client=FakeClient(), now_fn=lambda: fixed, max_steps=1, once=True,
    )
    assert stats.steps_failed == 1
    assert called == []
    step = conn.execute("SELECT error_code FROM background_steps").fetchone()
    assert step["error_code"] == "disk_budget_exceeded"
    conn.close()


def test_refresh_and_deepen_missing_cache_record_failure_code(cfg):
    fixed = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    cfg = _search_cfg(cfg, strategies=(), history_refresh_interval_seconds=3600)
    _insert_repo(cfg, repo_metadata(9601, "acme/missing"), status_value="accepted")
    conn = db.connect(cfg)
    stats = background.run_background(
        conn, cfg, client=FakeClient(), now_fn=lambda: fixed, max_steps=1,
        once=True, deepen_history=2,
    )
    assert stats.steps_failed == 1 and stats.steps_done == 0
    step = conn.execute("SELECT * FROM background_steps").fetchone()
    assert step["kind"] == "refresh_repo"
    assert step["state"] == "failed" and step["error_code"] == "cache_missing"
    history = conn.execute("SELECT * FROM repo_history WHERE repo_id = 9601").fetchone()
    assert history["last_error_code"] == "cache_missing"
    assert history["refresh_failures"] == 1
    assert history["next_refresh_at"] > "2026-12-19T12:00:00Z"
    conn.close()


def test_background_leaves_frozen_files_untouched(cfg, tmp_path):
    cfg = _search_cfg(cfg)
    frozen_dir = tmp_path / "samples"
    frozen_dir.mkdir(parents=True)
    manifest = frozen_dir / "pilot_manifest.json"
    manifest.write_text('{"frozen": true}\n', encoding="utf-8")
    before = hashlib.sha256(manifest.read_bytes()).hexdigest()
    fixed = datetime(2026, 12, 19, 12, 15, tzinfo=timezone.utc)
    client = FakeClient({
        1: {"total_count": 1, "items": [repo_metadata(9701, "acme/new", fork=True)]},
    })
    conn = db.connect(cfg)
    background.run_background(
        conn, cfg, client=client, now_fn=lambda: fixed, max_steps=2, once=True,
    )
    conn.close()
    assert hashlib.sha256(manifest.read_bytes()).hexdigest() == before


def test_status_reports_last_24h_queue_errors_disk_and_api(cfg, monkeypatch, capsys):
    fixed_iso = "2026-12-19T12:00:00Z"
    monkeypatch.setattr(status.db, "utc_now", lambda: fixed_iso)
    conn = db.connect(cfg)
    for repo_id, name, now in (
        (9801, "acme/old", "2026-12-17T12:00:00Z"),
        (9802, "acme/new", "2026-12-19T11:00:00Z"),
    ):
        db.insert_repo(
            conn, repo_metadata(repo_id, name), lang_group="python",
            cohort="ai_native", cohort_evidence="x", inclusion_reason="x",
            queue_priority=0, now=now,
        )
        conn.commit()
    db.record_api_usage(
        conn, resource="search", endpoint="/search/repositories", status=200,
        limit_value=30, remaining=29, now="2026-12-17T12:00:00Z",
    )
    db.record_api_usage(
        conn, resource="search", endpoint="/search/repositories", status=503,
        limit_value=30, remaining=0, error="server", now="2026-12-19T11:30:00Z",
    )
    conn.commit()
    now = "2026-12-19T12:00:00Z"
    step_id = background.create_step(
        conn, "search:1:page:1:attempt:0", background.StepKind.SEARCH_PAGE,
        {"window_id": 1, "page": 1, "attempt": 0}, now=now,
    )
    background.transition_step(
        conn, step_id, background.StepState.FAILED, background.StepReason.ERROR,
        now=now, error_code=background.FailureCode.API_ERROR, error="HTTP 503",
        summary={},
    )
    conn.commit()
    state = status.collect_status(conn, cfg)
    assert state["last_24h"]["arrived_repos"] == 1
    assert state["last_24h"]["arrived_by_status"] == {"candidate": 1}
    assert state["last_24h"]["api_requests"] == 1
    assert state["last_24h"]["api_errors"] == 1
    assert state["last_24h"]["background_steps"] == {"failed": 1}
    assert state["background"]["steps"] == {"failed": 1}
    assert state["background"]["failed_steps_recent"][0]["step_key"] == "search:1:page:1:attempt:0"
    assert state["queue"]["eligible_candidates"] == 2
    assert state["disk"]["limit_bytes"] == cfg.limits.disk_budget_bytes
    assert state["api"]["total_requests"] == 2
    status.print_status(state)
    out = capsys.readouterr().out
    assert "last_24h: arrived=1" in out
    assert "background: windows=" in out
    assert "background_failed_steps:" in out
    conn.close()


def test_window_and_step_transitions_reject_undeclared(cfg):
    fixed = datetime(2026, 12, 19, 12, 15, tzinfo=timezone.utc)
    cfg = _search_cfg(cfg)
    conn = db.connect(cfg)
    background.sync_windows(conn, cfg, fixed)
    window = conn.execute("SELECT id, state FROM search_windows").fetchone()
    assert window["state"] == "pending"
    with pytest.raises(ValueError):
        background.transition_window(
            conn, int(window["id"]), background.WindowState.DONE,
            background.WindowReason.COMPLETE, now="2026-12-19T12:15:00Z",
        )
    for (from_state, to_state), reasons in background.WINDOW_TRANSITIONS.items():
        conn.execute("UPDATE search_windows SET state = ? WHERE id = ?",
                     (from_state.value, int(window["id"])))
        for reason in reasons:
            conn.execute("UPDATE search_windows SET state = ? WHERE id = ?",
                         (from_state.value, int(window["id"])))
            background.transition_window(
                conn, int(window["id"]), to_state, reason,
                now="2026-12-19T12:15:00Z",
            )
            saved = conn.execute("SELECT state FROM search_windows WHERE id = ?",
                                 (int(window["id"]),)).fetchone()["state"]
            assert saved == to_state.value
    conn.rollback()
    for (from_state, to_state), reasons in background.STEP_TRANSITIONS.items():
        for reason in reasons:
            step_key = f"step:{from_state.value}:{to_state.value}:{reason.value}"
            step_id = background.create_step(
                conn, step_key, background.StepKind.SCREEN_REPO, {"repo_id": 1},
                now="2026-12-19T12:15:00Z",
            )
            conn.commit()
            conn.execute("UPDATE background_steps SET state = ? WHERE id = ?",
                         (from_state.value, step_id))
            conn.commit()
            background.transition_step(
                conn, step_id, to_state, reason, now="2026-12-19T12:15:00Z", summary={},
            )
            conn.commit()
            saved = conn.execute(
                "SELECT state FROM background_steps WHERE id = ?", (step_id,)
            ).fetchone()["state"]
            assert saved == to_state.value
    done_id = background.create_step(
        conn, "step:done:guard", background.StepKind.SCREEN_REPO, {"repo_id": 1},
        now="2026-12-19T12:15:00Z",
    )
    background.transition_step(
        conn, done_id, background.StepState.DONE, background.StepReason.COMPLETE,
        now="2026-12-19T12:15:00Z", summary={},
    )
    conn.commit()
    with pytest.raises(ValueError):
        background.transition_step(
            conn, done_id, background.StepState.FAILED, background.StepReason.ERROR,
            now="2026-12-19T12:15:00Z",
        )
    conn.close()
