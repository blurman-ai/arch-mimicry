from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import wave1_canonical as wc  # noqa: E402
from archmimicry import git_ops  # noqa: E402
from archmimicry.config import load_config  # noqa: E402

from .conftest import REPO_ROOT
from .test_screening import _git


def test_merge_intervals_and_span_selection_choose_innermost():
    assert wc._merge_intervals([(1, 3), (4, 6), (10, 12)]) == [(1, 6), (10, 12)]
    spans = ((1, 20), (3, 8), (10, 14))
    info = wc.TouchedFile(
        loc=20, swallowed=(5,), deep_if=(11,), spans=spans,
        nonempty=tuple(range(1, 21)), cyclic=False,
    )
    selected = wc._select_spans(info, {5, 12})
    assert selected == [(3, 8), (10, 14)]
    assert wc._inside(5, selected) and not wc._inside(9, selected)
    assert wc._func_loc(info, selected) == 11


def test_changed_parent_lines_handle_replacement_and_insertion():
    hunks = [
        git_ops.DiffHunk(old_start=4, old_count=2, new_start=4, new_count=3),
        git_ops.DiffHunk(old_start=9, old_count=0, new_start=10, new_count=1),
    ]
    assert wc._changed_parent_lines(hunks) == {4, 5, 9}


def test_densities_and_zero_loc_are_declared():
    assert wc._densities({"swallowed_error": 2, "deep_if": 1, "dep_cycle": 0}, 200) == {
        "swallowed_error": 10.0, "deep_if": 5.0, "dep_cycle": 0.0,
    }
    assert wc._densities({"swallowed_error": 0, "deep_if": 0, "dep_cycle": 0}, 0) == {
        "swallowed_error": 0.0, "deep_if": 0.0, "dep_cycle": 0.0,
    }


def test_commit_features_split_func_file_dir_repo(tmp_path: Path):
    cfg = load_config(REPO_ROOT / "configs" / "pilot.yaml")
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, ["init", "-q", "-b", "main"])
    _git(repo, ["config", "user.name", "Human"])
    _git(repo, ["config", "user.email", "human@example.com"])
    base = (
        "def target(x):\n"
        "    if x:\n"
        "        if x > 1:\n"
        "            if x > 2:\n"
        "                return x\n"
        "    return 0\n"
        "\n"
        "def other(y):\n"
        "    try:\n"
        "        return int(y)\n"
        "    except Exception:\n"
        "        pass\n"
    )
    sibling = (
        "def sibling(x):\n"
        "    if x:\n"
        "        if x > 1:\n"
        "            if x > 2:\n"
        "                return x\n"
    )
    root = "def root_cycle():\n    return 0\n"
    paths = {"pkg/mod.py": base, "pkg/sibling.py": sibling, "root.py": root}
    for rel, text in paths.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, ["add", "-A"])
    _git(repo, ["commit", "-q", "-m", "initial"])
    parent = _git(repo, ["rev-parse", "HEAD"])
    modified = base.replace("    return 0\n", "    if x > 3:\n        return 1\n    return 0\n")
    (repo / "pkg/mod.py").write_text(modified, encoding="utf-8")
    _git(repo, ["add", "-A"])
    _git(repo, ["commit", "-q", "-m", "change"])
    sha = _git(repo, ["rev-parse", "HEAD"])
    hunks = wc._diff_hunks(repo, sha, "python", 60)
    view = wc._revision_view(
        repo, parent, {"pkg/mod.py"}, {"pkg"}, {}, {}, {}, cfg,
        "acme/demo", "python", 60,
    )
    feature = wc._commit_features(
        "1", "python", sha, 2, ["pkg/mod.py"], hunks, view,
    )
    assert feature.files_touched == 1
    assert feature.touched_loc == 11
    assert feature.counts_touched["deep_if"] == 1
    assert feature.counts_touched["swallowed_error"] == 1
    assert feature.func_counts["deep_if"] == 1
    assert feature.dir_counts["deep_if"] == 1
    assert feature.repo_counts["deep_if"] == 0
    row = wc._row_from_feature(feature, {
        "full_name": "acme/demo", "committed_at": "2026-01-01T00:00:00Z",
        "attribution_kind": "direct_bot_author",
        "new_gross_swallowed": "0", "removed_swallowed": "0",
        "touched_existing_swallowed": "0", "new_gross_deep_if": "0",
        "removed_deep_if": "0", "touched_existing_deep_if": "0",
        "scc_new": "0", "scc_grown": "0", "edge_in_existing_scc": "0",
    })
    assert row["flag_deep_if"] == 1
    assert row["density_func_deep_if"] > 0.0
    assert row["density_invisible_deep_if"] == row["density_dir_deep_if"]
    assert row["new_gross_dep_cycle"] == 0
    assert row["removed_dep_cycle"] == 0


def test_output_columns_cover_plan_contract():
    assert set(wc.fm.required_columns()) <= set(wc.OUTPUT_COLUMNS)
    assert "touched_loc_zero" in wc.OUTPUT_COLUMNS
    assert "sha" in wc.OUTPUT_COLUMNS


def test_overrides_recompute_touches_only_own_files(tmp_path: Path):
    import dataclasses

    cfg = load_config(REPO_ROOT / "configs" / "wave1.yaml")
    rules = [
        {"glob": ".map/**", "category": "generated", "reason": "installed copy"},
        {"glob": "*_unittest.*", "category": "test", "reason": "unit test"},
    ]
    cfg_override = dataclasses.replace(cfg, overrides={"acme/demo": rules})
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, ["init", "-q", "-b", "main"])
    _git(repo, ["config", "user.name", "Fixture"])
    _git(repo, ["config", "user.email", "fixture@example.com"])
    base = "def run(x):\n    if x:\n        if x > 1:\n            if x > 2:\n                return x\n    return 0\n"
    block = (
        "\ndef new_fn(y):\n"
        "    try:\n"
        "        return int(y)\n"
        "    except Exception:\n"
        "        pass\n"
    )
    paths = [
        "src/mapify_cli/templates/map/scripts/tool.py",
        ".map/scripts/tool.py",
        "mod/tool_unittest.py",
    ]
    for rel in paths:
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(base, encoding="utf-8")
    _git(repo, ["add", "-A"])
    _git(repo, ["commit", "-q", "-m", "initial"])
    for rel in paths:
        (repo / rel).write_text(base + block, encoding="utf-8")
    _git(repo, ["add", "-A"])
    _git(repo, ["commit", "-q", "-m", "add swallowed"])
    sha = _git(repo, ["rev-parse", "HEAD"])
    from archmimicry.commits import RevFiles
    from archmimicry.owncode import non_code_segments_for_diff

    def run(c):
        rev = RevFiles(repo, c, "acme/demo", "python", 60,
                       non_code_segments_for_diff(), lazy_fetch=False)
        return wc.recompute_commit_for_overrides(rev, repo, sha, c, "acme/demo", "python", 60)

    plain = run(cfg_override)
    assert plain is not None
    assert plain["touched_files"] == ["src/mapify_cli/templates/map/scripts/tool.py"]
    assert plain["new_gross_swallowed"] == 1
    assert plain["added_own_lines"] == sum(
        1 for line in block.splitlines() if line.strip()
    )
