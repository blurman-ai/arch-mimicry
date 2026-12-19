from __future__ import annotations

import csv
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import confirmation_report as cr  # noqa: E402


def test_strip_values_removes_bootstrap_lists_recursively():
    data = {
        "a": {"values": [1, 2, 3], "ci": {"lo": 1, "hi": 2}},
        "b": [{"values": [4], "x": 1}, 2],
        "c": 3,
    }
    assert cr.strip_values(data) == {
        "a": {"ci": {"lo": 1, "hi": 2}},
        "b": [{"x": 1}, 2],
        "c": 3,
    }


def test_validate_flags_detects_mismatch_and_missing(tmp_path: Path):
    export = tmp_path / "commit_samples.csv"
    with export.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=[
            "repo_id", "sha", "attribution_role",
            "local_swallowed_error", "local_deep_if", "local_dep_cycle",
        ])
        writer.writeheader()
        writer.writerow({
            "repo_id": "1", "sha": "aaa", "attribution_role": "direct_agent",
            "local_swallowed_error": "1", "local_deep_if": "0", "local_dep_cycle": "1",
        })
    rows = [
        {"repo_id": "1", "sha": "aaa", "flag_swallowed_error": 1,
         "flag_deep_if": 1, "flag_dep_cycle": 1},
        {"repo_id": "1", "sha": "bbb", "flag_swallowed_error": 0,
         "flag_deep_if": 0, "flag_dep_cycle": 0},
    ]
    result = cr.validate_flags(rows, export)
    assert result["flag_mismatch"] == {"deep_if": 1}
    assert result["rows_missing_in_export"] == 1
    assert result["export_direct_rows"] == 1


def test_ratio_and_placebo_helpers():
    assert cr._fmt_ratio(1.25, {"lo": 0.85, "hi": 1.78}) == "1.25 [0.85; 1.78]"
    assert cr._fmt_ratio(None, None) == "—"
    assert cr._ratio_status(1.25, {"lo": 0.85, "hi": 1.78}) == "не различается"
    assert cr._ratio_status(1.64, {"lo": 1.01, "hi": 2.64}) == "рост"
    w = {"common_rr": {"passed": False}, "kind_swallowed_error_rr": {"passed": False},
         "kind_deep_if_rr": {"passed": False}, "kind_dep_cycle_rr": {"passed": False}}
    h = {"common_rr": {"passed": False}, "kind_swallowed_error_rr": {"passed": False},
         "kind_deep_if_rr": {"passed": False}, "kind_dep_cycle_rr": {"passed": None}}
    text = cr._placebo_discrepancy_text(w, h)
    assert "Волна 1: не прошло" in text
    assert "RR_dep_cycle" in text and "sparse" in text
    assert "20.12.2026" in text and "локальный эффект" in text
    placebo = {
        "replicates": 1000, "seed": 20261220, "permuted_columns": ["density_total"],
        "common_rr": {"observed": 5.44, "median": 2.35, "lo": 1.97, "hi": 2.84,
                      "valid": 1000, "passed": False, "failures": 0,
                      "reason": "median outside [0.90,1.10]"},
        "kind_swallowed_error_rr": {"observed": 2.88, "median": 1.60, "lo": 1.30, "hi": 2.14,
                                     "valid": 1000, "passed": False, "failures": 0,
                                     "reason": "median outside [0.90,1.10]"},
        "kind_deep_if_rr": {"observed": 2.43, "median": 1.62, "lo": 1.23, "hi": 2.11,
                            "valid": 1000, "passed": False, "failures": 0,
                            "reason": "median outside [0.90,1.10]"},
        "kind_dep_cycle_rr": {"observed": None, "median": 2.55, "lo": 0.45, "hi": 10.47,
                              "valid": 709, "passed": None, "failures": 291,
                              "reason": "observed unavailable"},
    }
    rendered = "\n".join(cr._render_holdout_placebo(placebo))
    assert "поправке 20.12.2026" in rendered
    assert "межрепозиторной" in rendered
    assert "| RR_общ | 5.44 | 2.35 | 1.97–2.84 | 1000 | нет |" in rendered
