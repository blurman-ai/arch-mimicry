from __future__ import annotations

import csv
import time
from pathlib import Path

from archmimicry import commits, db, export
from archmimicry.lifecycle import Reason, RepoState, transition
from archmimicry.parsing import parse_file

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


def _bot_change(
    cfg,
    repo_id: int,
    base_files: dict[str, str],
    new_files: dict[str, str],
    deleted: list[str] | None = None,
):
    repo = cfg.paths.cache_dir / "repos" / str(repo_id)
    repo.mkdir(parents=True)
    _git(repo, ["init", "-q", "-b", "main"])
    _git(repo, ["config", "user.name", "Human"])
    _git(repo, ["config", "user.email", "human@example.com"])
    for rel, text in base_files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    _commit(repo, "initial")
    for rel in (deleted or []):
        (repo / rel).unlink()
    for rel, text in new_files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    sha = _commit(repo, "bot: change", author="copilot-swe-agent[bot]")
    head = _git(repo, ["rev-parse", "HEAD"])
    conn = db.connect(cfg)
    rid, created = db.insert_repo(
        conn, repo_metadata(repo_id, f"acme/counter{repo_id}"), lang_group="python",
        cohort="ai_native", cohort_evidence="test", inclusion_reason="test", queue_priority=0,
    )
    assert created and rid == repo_id
    conn.execute("UPDATE repos SET head_sha = ? WHERE id = ?", (head, repo_id))
    transition(conn, repo_id, RepoState.SCREENING, Reason.SCREEN_CLAIM, bump_attempts=True)
    transition(conn, repo_id, RepoState.SCREENED, Reason.SCREENED_ELIGIBLE)
    transition(conn, repo_id, RepoState.ACCEPTED, Reason.SELECTION_ACCEPTED)
    conn.commit()
    commits.sample_repo_commits(conn, cfg, repo_id)
    row = conn.execute(
        "SELECT * FROM commit_samples WHERE repo_id = ? AND sha = ?", (repo_id, sha)
    ).fetchone()
    assert row is not None
    return conn, row


DEEP_FUNCTION = (
    "def helper(value):\n"
    "    if value:\n"
    "        if value > 1:\n"
    "            if value > 2:\n"
    "                return value\n"
)


def test_moved_function_is_not_new(cfg):
    conn, row = _bot_change(
        cfg,
        901,
        {
            "a.py": DEEP_FUNCTION + "\ndef other():\n    return 1\n",
            "b.py": "def placeholder():\n    return 0\n",
        },
        {
            "a.py": "def other():\n    return 1\n",
            "b.py": "def placeholder():\n    return 0\n\n" + DEEP_FUNCTION,
        },
    )
    assert row["new_deep_if"] == 1
    assert row["new_gross_deep_if"] == 0
    assert row["removed_deep_if"] == 0
    assert row["net_deep_if"] == 0
    conn.close()


def test_renamed_function_is_not_new(cfg):
    renamed = (
        "def renamed(item):\n"
        "    if item:\n"
        "        if item > 1:\n"
        "            if item > 2:\n"
        "                return item\n"
    )
    conn, row = _bot_change(
        cfg,
        902,
        {"app.py": DEEP_FUNCTION},
        {"app.py": renamed},
    )
    assert row["new_deep_if"] == 1
    assert row["new_gross_deep_if"] == 0
    assert row["removed_deep_if"] == 0
    conn.close()


def test_edit_inside_old_block_is_touched_not_new(cfg):
    base = (
        "def swallow(x):\n"
        "    try:\n"
        "        return int(x)\n"
        "    except Exception:\n"
        "        pass\n"
    )
    edited = base.replace("except Exception:", "except ValueError:")
    conn, row = _bot_change(
        cfg,
        903,
        {"app.py": base},
        {"app.py": edited},
    )
    assert row["new_swallowed"] == 1
    assert row["new_gross_swallowed"] == 0
    assert row["removed_swallowed"] == 0
    assert row["touched_existing_swallowed"] == 1
    conn.close()


def test_copy_of_old_block_is_one_new(cfg):
    second = (
        "\ndef second(y):\n"
        "    try:\n"
        "        return int(y)\n"
        "    except Exception:\n"
        "        pass\n"
    )
    base = (
        "def first(x):\n"
        "    try:\n"
        "        return int(x)\n"
        "    except Exception:\n"
        "        pass\n"
    )
    conn, row = _bot_change(
        cfg,
        904,
        {"app.py": base},
        {"app.py": base + second},
    )
    assert row["new_swallowed"] == 1
    assert row["new_gross_swallowed"] == 1
    assert row["removed_swallowed"] == 0
    assert row["touched_existing_swallowed"] == 0
    conn.close()


def test_deleted_occurrence_is_removed(cfg):
    base = (
        "def keep(x):\n"
        "    return x\n"
        "\n"
        "def doomed(x):\n"
        "    try:\n"
        "        return int(x)\n"
        "    except Exception:\n"
        "        pass\n"
    )
    after = (
        "def keep(x):\n"
        "    return x\n"
        "\n"
        "def added():\n"
        "    return 2\n"
    )
    conn, row = _bot_change(
        cfg,
        905,
        {"app.py": base},
        {"app.py": after},
    )
    assert row["new_gross_swallowed"] == 0
    assert row["removed_swallowed"] == 1
    assert row["net_swallowed"] == -1
    conn.close()


def test_edge_inside_existing_scc_is_not_new_component(cfg):
    base = {
        "a.py": "from b import thing\n\ndef use(x):\n    return thing(x)\n",
        "b.py": "from c import mid\n\ndef thing(x):\n    return mid(x)\n",
        "c.py": "from a import use\n\ndef mid(x):\n    return use(x)\n",
    }
    after = {
        **base,
        "a.py": "from c import mid\nfrom b import thing\n\ndef use(x):\n    return thing(x)\n",
    }
    conn, row = _bot_change(cfg, 906, base, after)
    assert row["new_cycle_imports"] == 1
    assert row["scc_new"] == 0
    assert row["scc_grown"] == 0
    assert row["edge_in_existing_scc"] == 1
    conn.close()


def test_new_cycle_component_and_grown_component(cfg):
    base = {
        "a.py": "from b import thing\n\ndef use(x):\n    return thing(x)\n",
        "b.py": "from a import use\n\ndef thing(x):\n    return use(x)\n",
        "d.py": "from e import helper\n\ndef start(x):\n    return helper(x)\n",
        "e.py": "def helper(x):\n    return x\n",
    }
    after = {
        **base,
        "d.py": "from e import helper\n\ndef start(x):\n    return helper(x)\n",
        "e.py": "from d import start\n\ndef helper(x):\n    return start(x)\n",
    }
    conn, first = _bot_change(cfg, 907, base, after)
    assert first["scc_new"] == 1
    assert first["edge_in_existing_scc"] == 0
    conn.close()

    grown_base = {
        "a.py": "from b import thing\n\ndef use(x):\n    return thing(x)\n",
        "b.py": "from a import use\n\ndef thing(x):\n    return use(x)\n",
    }
    grown_after = {
        "a.py": "from b import thing\nfrom c import extra\n\ndef use(x):\n    return thing(x)\n",
        "b.py": grown_base["b.py"],
        "c.py": "from a import use\n\ndef extra(x):\n    return use(x)\n",
    }
    conn2, grown = _bot_change(cfg, 908, grown_base, grown_after)
    assert grown["scc_grown"] == 1
    assert grown["scc_new"] == 0
    assert grown["edge_in_existing_scc"] == 0
    conn2.close()


def test_fingerprint_erases_names_literals_and_comments():
    py_a = parse_file("a.py", (
        "def f(x):\n"
        "    try:\n"
        "        return g(x, 1, 'a')\n"
        "    except Exception:\n"
        "        pass\n"
    ))
    py_b = parse_file("b.py", (
        "def renamed(y):\n"
        "    try:\n"
        "        return h(y, 2, 'b')\n"
        "    except ValueError:\n"
        "        pass\n"
    ))
    assert py_a.swallowed[0].fingerprint == py_b.swallowed[0].fingerprint
    assert py_a.swallowed[0].block_line == 2
    assert py_a.swallowed[0].block_end_line == 5

    ts_a = parse_file("a.ts", (
        "export function f(x: number) {\n"
        "  if (x) {\n"
        "    if (x > 1) {\n"
        "      if (x > 2) {\n"
        "        return x;\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "}\n"
    ))
    ts_b = parse_file("b.ts", (
        "export function g(y: number) {\n"
        "  // comment does not change the shape\n"
        "  if (y) {\n"
        "    if (y > 10) {\n"
        "      if (y > 20) {\n"
        "        return y;\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "}\n"
    ))
    assert ts_a.deep_if[0].fingerprint == ts_b.deep_if[0].fingerprint
    assert ts_a.deep_if[0].block_line < ts_a.deep_if[0].block_end_line


def test_export_appends_counter_columns_without_rewriting_old(cfg):
    conn, row = _bot_change(
        cfg,
        909,
        {"app.py": "def f(x):\n    return x\n"},
        {"app.py": "def f(x):\n    try:\n        return x\n    except Exception:\n        pass\n"},
    )
    assert row["new_swallowed"] == 1
    assert row["new_gross_swallowed"] == 1
    export.export_all(conn, cfg)
    path = cfg.paths.exports_dir / "commit_samples.csv"
    with path.open(encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        header = reader.fieldnames
        rows = list(reader)
    assert header[:14] == [
        "repo_id", "full_name", "sha", "committed_at", "attribution_kind",
        "attribution_role", "evidence_json", "added_own_lines",
        "new_swallowed", "new_deep_if", "new_cycle_imports",
        "local_swallowed_error", "local_deep_if", "local_dep_cycle",
    ]
    assert header[14:] == list(db.COUNTER_COLUMNS)
    assert len(rows) == 1
    assert rows[0]["new_gross_swallowed"] == "1"
    assert rows[0]["new_swallowed"] == "1"
    conn.close()
