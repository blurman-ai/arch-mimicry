from __future__ import annotations

import json
import time
from pathlib import Path

from archmimicry import commits, db
from archmimicry.lifecycle import Reason, RepoState, transition

from .conftest import repo_metadata
from .test_screening import _git


def _commit(repo: Path, message: str, *, author: str | None = None) -> str:
    ts = f"{int(time.time())} +0000"
    env = {"GIT_AUTHOR_DATE": ts, "GIT_COMMITTER_DATE": ts}
    if author is not None:
        env.update({
            "GIT_AUTHOR_NAME": author,
            "GIT_AUTHOR_EMAIL": "copilot@users.noreply.github.com",
            "GIT_COMMITTER_NAME": author,
            "GIT_COMMITTER_EMAIL": "copilot@users.noreply.github.com",
        })
    _git(repo, ["add", "-A"], env=env)
    _git(repo, ["commit", "-q", "-m", message], env=env)
    return _git(repo, ["rev-parse", "HEAD"])


def test_commit_sampling_counts_new_debt_and_local_context(cfg):
    repo_id = 601
    repo = cfg.paths.cache_dir / "repos" / str(repo_id)
    repo.mkdir(parents=True)
    _git(repo, ["init", "-q", "-b", "main"])
    _git(repo, ["config", "user.name", "Human"])
    _git(repo, ["config", "user.email", "human@example.com"])
    (repo / "app.py").write_text("def base(x):\n    return x\n", encoding="utf-8")
    (repo / "a.py").write_text("from b import thing\n\ndef use(x):\n    return thing(x)\n",
                               encoding="utf-8")
    (repo / "b.py").write_text("def thing(x):\n    return x\n", encoding="utf-8")
    _commit(repo, "initial")

    (repo / "b.py").write_text("from a import use\n\ndef thing(x):\n    return use(x)\n",
                               encoding="utf-8")
    cyc_sha = _commit(repo, "bot: cycle", author="copilot-swe-agent[bot]")

    with (repo / "app.py").open("a", encoding="utf-8") as fh:
        fh.write(
            "\ndef swallow():\n"
            "    try:\n"
            "        return base(1)\n"
            "    except Exception:\n"
            "        pass\n"
        )
    swallow_sha = _commit(repo, "bot: swallow", author="copilot-swe-agent[bot]")

    with (repo / "app.py").open("a", encoding="utf-8") as fh:
        fh.write(
            "\ndef deep(x):\n"
            "    if x:\n"
            "        if x > 1:\n"
            "            if x > 2:\n"
            "                return x\n"
        )
    deep_sha = _commit(repo, "bot: deep", author="copilot-swe-agent[bot]")

    with (repo / "app.py").open("a", encoding="utf-8") as fh:
        fh.write(
            "\ndef swallow_again():\n"
            "    try:\n"
            "        return base(2)\n"
            "    except ValueError:\n"
            "        pass\n"
        )
    dirty_sha = _commit(repo, "bot: swallow again", author="copilot-swe-agent[bot]")

    with (repo / "app.py").open("a", encoding="utf-8") as fh:
        fh.write(
            "\ndef inferred_shape(x):\n"
            "    return x + 2\n"
        )
    inferred_body = "feat: add helper\n\n" + "\n".join(
        f"- action {i}: " + "details " * 20 for i in range(4)
    )
    inferred_sha = _commit(repo, inferred_body)

    with (repo / "app.py").open("a", encoding="utf-8") as fh:
        fh.write(
            "\ndef human_added(x):\n"
            "    y = x + 1\n"
            "    z = y * 2\n"
            "    return z\n"
        )
    human_sha = _commit(repo, "human: helper")

    with (repo / "app.py").open("a", encoding="utf-8") as fh:
        fh.write("\ndef dep_bump(x):\n    return x\n")
    dep_sha = _commit(repo, "chore(deps): bump", author="dependabot[bot]")

    head = _git(repo, ["rev-parse", "HEAD"])
    conn = db.connect(cfg)
    rid, created = db.insert_repo(
        conn, repo_metadata(repo_id, "acme/sample"), lang_group="python",
        cohort="ai_native", cohort_evidence="test", inclusion_reason="test", queue_priority=0,
    )
    assert created and rid == repo_id
    conn.execute("UPDATE repos SET head_sha = ? WHERE id = ?", (head, repo_id))
    transition(conn, repo_id, RepoState.SCREENING, Reason.SCREEN_CLAIM, bump_attempts=True)
    transition(conn, repo_id, RepoState.SCREENED, Reason.SCREENED_ELIGIBLE)
    transition(conn, repo_id, RepoState.ACCEPTED, Reason.SELECTION_ACCEPTED)
    conn.commit()

    summary = commits.sample_repo_commits(conn, cfg, repo_id)
    assert summary["agent_sampled"] == 5
    assert summary["inferred_sampled"] == 1
    assert summary["human_sampled"] == 1
    assert summary["non_ai_commits_total"] == 1
    assert summary["cache_hit"] is False
    rows = {row["sha"]: row for row in conn.execute(
        "SELECT * FROM commit_samples WHERE repo_id = ?", (repo_id,)
    )}
    assert set(rows) == {
        cyc_sha, swallow_sha, deep_sha, dirty_sha, inferred_sha, human_sha,
    }
    assert dep_sha not in rows
    assert rows[cyc_sha]["new_cycle_imports"] == 1
    assert rows[swallow_sha]["new_swallowed"] == 1
    assert json.loads(rows[swallow_sha]["local_context_json"])["swallowed_error"] is False
    assert rows[deep_sha]["new_deep_if"] == 1
    assert rows[dirty_sha]["new_swallowed"] == 1
    assert json.loads(rows[dirty_sha]["local_context_json"])["swallowed_error"] is True
    assert rows[inferred_sha]["attribution_kind"] == "inferred_agent_heuristic"
    inferred_evidence = json.loads(rows[inferred_sha]["evidence_json"])[0]
    assert inferred_evidence["method"] == "inferred_message_shape"
    assert inferred_evidence["confidence"] == "medium"
    assert rows[human_sha]["attribution_kind"] == "no_agent_marker"
    assert rows[human_sha]["added_own_lines"] == 4

    cached = commits.sample_repo_commits(conn, cfg, repo_id)
    assert cached["cache_hit"] is True
    again = commits.sample_accepted(conn, cfg, workers=1)
    assert again["sampled"] == 1
    assert again["cache_hits"] == 1
    assert conn.execute("SELECT COUNT(*) AS c FROM commit_samples WHERE repo_id = ?",
                        (repo_id,)).fetchone()["c"] == 6
    conn.close()
