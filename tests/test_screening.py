from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from archmimicry import budget, db, discovery, screening
from archmimicry.lifecycle import Reason, RepoState

from .conftest import repo_metadata


def _git(repo: Path, args: list[str], env: dict[str, str] | None = None) -> str:
    full_env = dict(os.environ)
    full_env.update(env or {})
    out = subprocess.run(
        ["git", *args], cwd=repo, env=full_env, check=True,
        capture_output=True, text=True,
    )
    return out.stdout.strip()


def _make_repo(repo: Path, *, bot_commits: int) -> str:
    repo.mkdir(parents=True)
    _git(repo, ["init", "-q", "-b", "main"])
    _git(repo, ["config", "user.name", "Fixture"])
    _git(repo, ["config", "user.email", "fixture@example.com"])
    lines = ["import os", "import json", ""]
    for i in range(60):
        lines.append(f"def func_{i}(value):")
        lines.append("    if value:")
        lines.append("        if value > 1:")
        lines.append("            if value > 2:")
        lines.append("                return value")
        lines.append("    try:")
        lines.append("        return int(value)")
        lines.append("    except Exception:")
        lines.append("        pass")
        lines.append("")
    source = "\n".join(lines) + "\n"
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text(source, encoding="utf-8")
    ts = f"{int(time.time()) - 60} +0000"
    env = {"GIT_AUTHOR_DATE": ts, "GIT_COMMITTER_DATE": ts}
    _git(repo, ["add", "src/app.py"], env=env)
    _git(repo, ["commit", "-q", "-m", "initial human commit"], env=env)
    for i in range(bot_commits):
        with (repo / "src" / "app.py").open("a", encoding="utf-8") as fh:
            fh.write(f"\ndef bot_{i}(x):\n    return x\n")
        _git(repo, ["add", "src/app.py"], env=env)
        _git(repo, ["commit", "-q", "-m", f"feat: bot change {i}"], env={
            **env,
            "GIT_AUTHOR_NAME": "copilot-swe-agent[bot]",
            "GIT_AUTHOR_EMAIL": "copilot@users.noreply.github.com",
            "GIT_COMMITTER_NAME": "copilot-swe-agent[bot]",
            "GIT_COMMITTER_EMAIL": "copilot@users.noreply.github.com",
        })
    return _git(repo, ["rev-parse", "HEAD"])


def _wire(monkeypatch, cfg, repo_id: int, metadata: dict, head: str | None = None):
    conn = db.connect(cfg)
    db.insert_repo(
        conn, metadata, lang_group="python", cohort="ai_native",
        cohort_evidence="test", inclusion_reason="test", queue_priority=0,
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(screening.git_ops, "clone_shallow_blobless", lambda *a, **k: None)
    monkeypatch.setattr(screening.git_ops, "materialize_sparse", lambda *a, **k: None)
    monkeypatch.setattr(screening, "_remote_head", lambda *a, **k: head or "0" * 40)
    return repo_id


def test_tree_with_sizes_keeps_bad_and_git_env_disables_lazy_fetch(monkeypatch, tmp_path):
    from archmimicry import git_ops

    monkeypatch.setattr(
        screening.git_ops, "run_git_text",
        lambda *a, **k: (
            "100644 blob abc 17\tsrc/a.py\n"
            "100644 blob def BAD\tsrc/b.py\n"
        ),
    )
    assert screening._tree_with_sizes(tmp_path, "HEAD", 5) == {
        "src/a.py": 17, "src/b.py": None,
    }
    assert git_ops._git_env()["GIT_NO_LAZY_FETCH"] == "1"
    assert "GIT_NO_LAZY_FETCH" not in git_ops._git_env(lazy_fetch=True)


def test_screen_accepts_eligible_repo_and_caches(cfg, monkeypatch):
    repo_id = 701
    repo_dir = budget.repo_dir(cfg, repo_id)
    head = _make_repo(repo_dir, bot_commits=6)
    _wire(monkeypatch, cfg, repo_id, repo_metadata(repo_id, "acme/eligible"), head=head)
    conn = db.connect(cfg)
    claimed = screening.claim_next(conn, cfg, set())
    assert claimed == repo_id
    outcome = screening.screen_claimed(conn, cfg, repo_id)
    assert outcome.state == RepoState.SCREENED
    assert outcome.reason == Reason.SCREENED_ELIGIBLE
    assert outcome.cache_hit is False
    bundle = __import__("json").loads(db.get_measurement(conn, repo_id, "screen_bundle")["value_json"])
    assert bundle["agent_commits"]["direct"] == 6
    assert bundle["signals"]["swallowed_error"]["present"] is True
    assert bundle["signals"]["deep_if"]["present"] is True
    assert bundle["own_loc"] > 200

    lifecycle = __import__("archmimicry.lifecycle", fromlist=["x"])
    lifecycle.transition(conn, repo_id, RepoState.SCREENING, Reason.RESCREEN_REQUESTED)
    conn.commit()
    again = screening.screen_claimed(conn, cfg, repo_id)
    assert again.cache_hit is True
    assert again.state == RepoState.SCREENED
    conn.close()


def test_screen_rejects_without_agent_commits(cfg, monkeypatch):
    repo_id = 702
    repo_dir = budget.repo_dir(cfg, repo_id)
    head = _make_repo(repo_dir, bot_commits=0)
    _wire(monkeypatch, cfg, repo_id, repo_metadata(repo_id, "acme/no-agent"), head=head)
    conn = db.connect(cfg)
    assert screening.claim_next(conn, cfg, set()) == repo_id
    outcome = screening.screen_claimed(conn, cfg, repo_id)
    assert outcome.state == RepoState.REJECTED
    assert outcome.reason == Reason.INSUFFICIENT_AGENT_COMMITS
    assert not repo_dir.exists()
    conn.close()


def test_screen_refuses_clone_over_disk_budget(cfg, monkeypatch):
    cfg = __import__("dataclasses").replace(
        cfg, limits=__import__("dataclasses").replace(cfg.limits, disk_budget_bytes=100)
    )
    monkeypatch.setattr(budget, "dir_size_bytes", lambda path: 1000)
    repo_id = 703
    conn = db.connect(cfg)
    db.insert_repo(
        conn, repo_metadata(repo_id, "acme/too-big"), lang_group="python",
        cohort="ai_native", cohort_evidence="test", inclusion_reason="test", queue_priority=0,
    )
    conn.commit()
    assert screening.claim_next(conn, cfg, set()) == repo_id
    called = []
    monkeypatch.setattr(screening.git_ops, "clone_shallow_blobless",
                        lambda *a, **k: called.append(1))
    outcome = screening.screen_claimed(conn, cfg, repo_id)
    assert outcome.state == RepoState.FAILED
    assert outcome.reason == Reason.DISK_BUDGET_EXCEEDED
    assert called == []
    conn.close()


def test_claim_next_follows_pre_registered_plan_rank_not_queue_priority(cfg):
    conn = db.connect(cfg)
    for repo_id, priority in ((721, 0), (722, 0), (723, 9)):
        db.insert_repo(
            conn, repo_metadata(repo_id, f"acme/r{repo_id}"), lang_group="java",
            cohort="ai_native", cohort_evidence="x", inclusion_reason="x",
            queue_priority=priority,
        )
    conn.execute(
        "INSERT INTO screening_plan(repo_id, plan, rank, batch, grp, stratum, "
        "agent_mark, stratum_cohort, size_bin, activity, hash_rank, created_at) "
        "VALUES (723, 'p', 1, 1, 'target', 's', 1, 'ai_native', 'small', "
        "'recent', 'h3', '2026-12-20T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO screening_plan(repo_id, plan, rank, batch, grp, stratum, "
        "agent_mark, stratum_cohort, size_bin, activity, hash_rank, created_at) "
        "VALUES (722, 'p', 2, 1, 'target', 's', 1, 'ai_native', 'small', "
        "'recent', 'h2', '2026-12-20T00:00:00Z')"
    )
    conn.commit()
    assert screening.claim_next(conn, cfg, set(), plan="p") == 723
    assert screening.claim_next(conn, cfg, set(), plan="p") == 722
    assert screening.claim_next(conn, cfg, {723, 722}, plan="p") is None
    assert screening.claim_next(conn, cfg, {723, 722}) == 721
    conn.close()


def test_prune_deletes_rejected_and_failed_first(cfg):
    conn = db.connect(cfg)
    ids = [711, 712, 713]
    for repo_id in ids:
        db.insert_repo(
            conn, repo_metadata(repo_id, f"acme/r{repo_id}"), lang_group="python",
            cohort="ai_native", cohort_evidence="x", inclusion_reason="x", queue_priority=0,
        )
        p = budget.repo_dir(cfg, repo_id)
        p.mkdir(parents=True)
        (p / "blob").write_bytes(b"x" * 1000)
    conn.execute("UPDATE repos SET status='rejected', status_reason='low_own_loc' WHERE id=711")
    conn.execute("UPDATE repos SET status='failed', status_reason='clone_failed' WHERE id=712")
    conn.execute("UPDATE repos SET status='accepted', status_reason='selection_accepted' WHERE id=713")
    conn.commit()
    small = __import__("dataclasses").replace(
        cfg, limits=__import__("dataclasses").replace(cfg.limits, disk_budget_bytes=1500)
    )
    freed = budget.prune_cache(small, conn)
    assert freed >= 1000
    assert not budget.repo_dir(cfg, 711).exists() or not budget.repo_dir(cfg, 712).exists()
    assert budget.repo_dir(cfg, 713).exists()
    conn.close()


def test_budget_reservations_prevent_parallel_overshoot(cfg, monkeypatch):
    small = __import__("dataclasses").replace(
        cfg, limits=__import__("dataclasses").replace(cfg.limits, disk_budget_bytes=1000)
    )
    monkeypatch.setattr(budget, "dir_size_bytes", lambda path: 900)
    key1 = budget.reservation_key(small, 1)
    key2 = budget.reservation_key(small, 2)
    with pytest.raises(budget.BudgetExceeded):
        budget.reserve_budget(small, key1, 200)
    budget.reserve_budget(small, key1, 50)
    with pytest.raises(budget.BudgetExceeded):
        budget.reserve_budget(small, key2, 100)
    assert budget.reserved_bytes(small) == 50
    budget.release_reservation(key1)
    budget.reserve_budget(small, key2, 100)
    budget.release_reservation(key2)


def test_discovery_rejects_malformed_search_payload(cfg):
    class FakeClient:
        requests_made = 0

        def search_repositories(self, query, page, per_page):
            self.requests_made += 1
            return {"total_count": 1}

    conn = db.connect(cfg)
    stats = discovery.run_discovery(
        conn, cfg, strategy_names=[cfg.strategies[0].name], client=FakeClient(),
    )
    assert stats.new_repos == 0
    assert stats.errors
    run = conn.execute("SELECT status, error FROM search_runs ORDER BY id DESC LIMIT 1").fetchone()
    assert run["status"] == "error"
    assert "malformed search payload" in run["error"]
    conn.close()


def test_discovery_excludes_and_deduplicates(cfg):
    class FakeClient:
        requests_made = 0

        def search_repositories(self, query, page, per_page):
            self.requests_made += 1
            if page > 1:
                return {"total_count": 2, "items": []}
            return {
                "total_count": 4,
                "items": [
                    repo_metadata(801, "acme/good", description="billing web application"),
                    repo_metadata(801, "acme/good", description="billing web application"),
                    repo_metadata(802, "acme/fork", fork=True),
                    repo_metadata(803, "acme/huge", size=500000),
                ],
            }

    conn = db.connect(cfg)
    client = FakeClient()
    stats = discovery.run_discovery(
        conn, cfg, strategy_names=[cfg.strategies[0].name], client=client,
    )
    assert stats.hits == 4
    assert stats.new_repos == 3
    assert stats.rejected_new == 2
    rows = {row["id"]: row for row in conn.execute("SELECT * FROM repos")}
    assert rows[801]["status"] == "candidate"
    assert rows[802]["status_reason"] == "excluded_fork"
    assert rows[803]["status_reason"] == "excluded_size"
    assert conn.execute("SELECT COUNT(*) AS c FROM repos").fetchone()["c"] == 3
    second = discovery.run_discovery(
        conn, cfg, strategy_names=[cfg.strategies[0].name], client=client,
    )
    assert second.strategies_skipped == 1
    assert client.requests_made == 1
    conn.close()
