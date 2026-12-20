from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import java_random_extended_mimicry_report as ext  # noqa: E402


def test_plan_ids_reads_repo_ids_and_rejects_missing_column(tmp_path):
    path = tmp_path / "plan.csv"
    path.write_text("rank,repo_id\n1,101\n2,202\n", encoding="utf-8")
    assert ext._plan_ids(path) == {"101", "202"}
    bad = tmp_path / "bad.csv"
    bad.write_text("rank,name\n1,x\n", encoding="utf-8")
    with pytest.raises(Exception):
        ext._plan_ids(bad)


def test_parser_subset_filters_detail_and_mismatches():
    parser = {
        "repos": [
            {"repo_id": 1, "own_files": 3, "own_loc": 100, "bundle_match": True,
             "parse_errors": 0, "syntactic_errors": 1, "swallowed_occurrences": 2,
             "deep_if_occurrences": 1, "dep_cycle_cycles": 0, "unresolved_imports": 0,
             "external_imports": 4, "missing_blobs": 0, "error": None},
            {"repo_id": 2, "own_files": 5, "own_loc": 200, "bundle_match": False,
             "parse_errors": 1, "syntactic_errors": 0, "swallowed_occurrences": 1,
             "deep_if_occurrences": 0, "dep_cycle_cycles": 1, "unresolved_imports": 1,
             "external_imports": 2, "missing_blobs": 0, "error": "boom"},
        ],
        "summary": {
            "mismatches": [
                {"repo_id": 1, "full_name": "a/a", "fields": {}},
                {"repo_id": 2, "full_name": "b/b", "fields": {"own_loc": {}}},
            ],
        },
    }
    subset = ext._parser_subset(parser, {"2"}, accepted=1)
    summary = subset["summary"]
    assert summary["accepted_repos"] == 1
    assert summary["repos_checked"] == 1
    assert summary["repos_bundle_match"] == 0
    assert summary["repos_with_errors"] == [2]
    assert summary["by_lang"]["java"]["own_files"] == 5
    assert summary["by_lang"]["java"]["dep_cycle_cycles"] == 1
    assert len(summary["mismatches"]) == 1
    assert summary["mismatches"][0]["full_name"] == "b/b"


def test_comparison_common_fmt_marks_degenerate_gap_zero():
    entry = {"available": True, "rr": 1.0, "ci": {"lo": 1.0, "hi": 1.0}, "verdict": None}
    text, verdict = ext._comparison_common_fmt(entry, gap_zero=True)
    assert "вырожден" in text
    assert verdict == "не оценивается (Q3−Q1=0)"
    text2, verdict2 = ext._comparison_common_fmt(
        {"available": True, "rr": 2.38, "ci": {"lo": 1.91, "hi": 3.06}, "verdict": "growth"},
        gap_zero=False,
    )
    assert "2.38" in text2 and "[1.91; 3.06]" in text2
    assert verdict2 == "рост"
