from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from archmimicry import git_ops

ROOT = Path(__file__).resolve().parents[1]


def _load_script():
    path = ROOT / "scripts" / "edited_in_place.py"
    spec = importlib.util.spec_from_file_location("edited_in_place", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


SCRIPT = _load_script()


def test_map_parent_interval_identity_and_shift():
    assert SCRIPT.map_parent_interval(4, 6, []) == [(4, 6)]
    hunks = [git_ops.DiffHunk(old_start=3, old_count=0, new_start=4, new_count=2)]
    assert SCRIPT.map_parent_interval(1, 2, hunks) == [(1, 2)]
    assert SCRIPT.map_parent_interval(3, 5, hunks) == [(3, 3), (6, 7)]
    assert SCRIPT.map_parent_interval(2, 4, hunks) == [(2, 3), (6, 6)]


def test_map_parent_interval_replacement_and_deletion():
    replace = [git_ops.DiffHunk(old_start=4, old_count=2, new_start=4, new_count=3)]
    assert SCRIPT.map_parent_interval(1, 3, replace) == [(1, 3)]
    assert SCRIPT.map_parent_interval(4, 4, replace) == [(4, 6)]
    assert SCRIPT.map_parent_interval(6, 6, replace) == [(7, 7)]
    delete = [git_ops.DiffHunk(old_start=4, old_count=2, new_start=4, new_count=0)]
    assert SCRIPT.map_parent_interval(4, 5, delete) == []
    assert SCRIPT.map_parent_interval(3, 6, delete) == [(3, 3), (4, 4)]


def test_is_edited_in_place_requires_same_file_and_overlap_after_diff():
    hunks = {"pkg/mod.py": [
        git_ops.DiffHunk(old_start=10, old_count=0, new_start=11, new_count=2),
    ]}
    nearest = {
        "nearest_path": "pkg/mod.py",
        "nearest_block_line": 20,
        "nearest_block_end_line": 25,
    }
    edited, mapped = SCRIPT._is_edited_in_place(
        nearest, "pkg/mod.py", 23, 27, hunks,
    )
    assert mapped == [(22, 27)]
    assert edited is True
    edited, _ = SCRIPT._is_edited_in_place(
        nearest, "pkg/other.py", 23, 27, hunks,
    )
    assert edited is False
    edited, _ = SCRIPT._is_edited_in_place(
        {**nearest, "nearest_block_line": 1, "nearest_block_end_line": 3},
        "pkg/mod.py", 23, 27, hunks,
    )
    assert edited is False
