from __future__ import annotations

import importlib.util
import sys
from collections import Counter
from pathlib import Path

import pytest

from archmimicry.similarity import tokenize_shape

ROOT = Path(__file__).resolve().parents[1]


def _load_script():
    path = ROOT / "scripts" / "precedent_similarity.py"
    spec = importlib.util.spec_from_file_location("precedent_similarity", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


SCRIPT = _load_script()


def _occ(path: str, line: int, fingerprint: str, *, size: int = 3) -> object:
    return SCRIPT.Occ(
        path=path, language="python", line=line, block_line=line,
        block_end_line=line + 2, detail="empty_except",
        fingerprint=fingerprint, size=size,
    )


def test_select_new_occurrences_prefers_diff_touched_copy():
    old = _occ("src/a.py", 2, "old")
    untouched_copy = _occ("src/b.py", 5, "dup")
    touched_copy = _occ("src/a.py", 10, "dup")
    pre = [old, untouched_copy]
    post = [old, untouched_copy, touched_copy]
    pre_counter = Counter(occ.fingerprint for occ in pre)
    post_counter = Counter(occ.fingerprint for occ in post)
    selected = SCRIPT.select_new_occurrences(
        "swallowed_error", post, pre_counter, post_counter, 1,
        {"src/a.py": {11}},
    )
    assert [occ.path for occ in selected] == ["src/a.py"]

    with pytest.raises(ValueError):
        SCRIPT.select_new_occurrences(
            "swallowed_error", post, pre_counter, post_counter, 2,
            {"src/a.py": {11}},
        )


def test_nearest_for_query_scopes_and_exact_copy():
    shape_a = "(try_statement (try_clause (pass)))"
    shape_b = "(try_statement (try_clause (return_statement)))"
    shape_c = "(try_statement (try_clause (call_expression)))"
    shape_new = "(try_statement (try_clause (pass) (pass)))"
    tokens_by_fp = {
        fp: tokenize_shape(shape)
        for fp, shape in (
            ("a", shape_a), ("b", shape_b), ("c", shape_c), ("new", shape_new),
        )
    }
    parent_by_language = {
        "python": [
            _occ("src/a.py", 2, "a", size=len(tokens_by_fp["a"])),
            _occ("src/b.py", 2, "b", size=len(tokens_by_fp["b"])),
            _occ("lib/c.py", 2, "c", size=len(tokens_by_fp["c"])),
        ],
    }
    query = _occ("src/a.py", 20, "new", size=len(tokens_by_fp["new"]))
    nearest = SCRIPT._nearest_for_query("deep_if", query, parent_by_language, tokens_by_fp)
    assert nearest["nearest_scope"] == "file"
    assert nearest["nearest_path"] == "src/a.py"
    assert nearest["parent_count_file"] == 1
    assert nearest["parent_count_dir"] == 2
    assert nearest["parent_count_repo"] == 3
    assert nearest["local_file_distance"] == nearest["local_repo_distance"]

    exact = _occ("src/a.py", 30, "b", size=len(tokens_by_fp["b"]))
    copied = SCRIPT._nearest_for_query("deep_if", exact, parent_by_language, tokens_by_fp)
    assert copied["local_repo_distance"] == 0.0
    assert copied["nearest_scope"] == "dir"
    assert copied["nearest_path"] == "src/b.py"
    assert copied["local_file_distance"] > 0.0

    alone = _occ("other/x.py", 1, "new", size=len(tokens_by_fp["new"]))
    missing = SCRIPT._nearest_for_query("deep_if", alone, {}, tokens_by_fp)
    assert missing["local_repo_distance"] is None
    assert missing["nearest_scope"] == ""
