from __future__ import annotations

import csv
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fit_mimicry as fm  # noqa: E402
import go_java_mimicry_report as report  # noqa: E402

OUTCOME_FIELDS = (
    "new_gross_swallowed_error", "new_gross_deep_if", "new_gross_dep_cycle",
    "removed_swallowed_error", "removed_deep_if",
    "touched_existing_swallowed_error", "touched_existing_deep_if",
    "scc_grown", "edge_in_existing_scc",
)
FLAG_FIELDS = ("flag_swallowed_error", "flag_deep_if", "flag_dep_cycle")


def test_validation_matches_outcomes_and_flags(tmp_path: Path):
    canonical_row = {
        "repo_id": "1", "sha": "abc",
        **{field: "0" for field in OUTCOME_FIELDS},
        **{field: "0" for field in FLAG_FIELDS},
    }
    canonical_row["new_gross_swallowed_error"] = "2"
    canonical_row["flag_swallowed_error"] = "1"
    canonical = tmp_path / "canonical.csv"
    with canonical.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(canonical_row))
        writer.writeheader()
        writer.writerow(canonical_row)
    export_row = {
        "repo_id": "1", "sha": "abc", "attribution_role": "direct_agent",
        "new_gross_swallowed": "2", "new_gross_deep_if": "0", "scc_new": "0",
        "removed_swallowed": "0", "removed_deep_if": "0",
        "touched_existing_swallowed": "0", "touched_existing_deep_if": "0",
        "scc_grown": "0", "edge_in_existing_scc": "0",
        "local_swallowed_error": "1", "local_deep_if": "0", "local_dep_cycle": "0",
    }
    export = tmp_path / "export.csv"
    with export.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(export_row))
        writer.writeheader()
        writer.writerow(export_row)
    result = report._validation([canonical_row], export)
    assert result["ok"] is True
    assert result["missing_in_source"] == 0
    bad = dict(export_row, new_gross_swallowed="1")
    with export.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(export_row))
        writer.writeheader()
        writer.writerow(bad)
    result = report._validation([canonical_row], export)
    assert result["ok"] is False
    assert result["outcome_mismatches"]["new_gross_swallowed_error"] == 1


def test_common_brief_marks_invalid_ci():
    entry = {
        "available": True, "rr": 3.64, "ci": None, "verdict": None,
        "n_obs": 51, "n_repos": 7, "events": 40,
        "bootstrap": {"failures": 42, "replicates": 1000},
    }
    text = report._common_brief(entry)
    assert "ДИ недействителен" in text
    assert "42/1000" in text
    valid = dict(entry, ci={"lo": 2.49, "hi": 16.61}, verdict="growth")
    assert "рост" in report._common_brief(valid)


def test_sparse_csv_rows_cover_all_slices():
    summary = {
        "sparse": {
            lang: {
                kind: {
                    "total_events": 1, "event_repos": 1, "sparse": True,
                    "cells": {
                        ctx: {"events_in_exposed": 0, "repos_in_exposed": 0,
                              "sparse": True}
                        for ctx in fm.KINDS
                    },
                }
                for kind in fm.KINDS
            }
            for lang in ("go", "java", "all")
        }
    }
    rows = report._sparse_csv_rows(summary)
    assert len(rows) == 3 * len(fm.KINDS) * len(fm.KINDS)
    assert {row["lang"] for row in rows} == {"go", "java", "all"}


def test_validation_base_requires_source_rows_in_canonical(tmp_path: Path):
    canonical_row = {
        "repo_id": "1", "sha": "abc",
        **{field: "0" for field in OUTCOME_FIELDS},
        **{field: "0" for field in FLAG_FIELDS},
    }
    export_row = {
        "repo_id": "1", "sha": "abc", "attribution_role": "direct_agent",
        "new_gross_swallowed": "0", "new_gross_deep_if": "0", "scc_new": "0",
        "removed_swallowed": "0", "removed_deep_if": "0",
        "touched_existing_swallowed": "0", "touched_existing_deep_if": "0",
        "scc_grown": "0", "edge_in_existing_scc": "0",
        "local_swallowed_error": "0", "local_deep_if": "0", "local_dep_cycle": "0",
    }
    export = tmp_path / "base_export.csv"
    with export.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(export_row))
        writer.writeheader()
        writer.writerow(export_row)
    ok = report._validation(
        [canonical_row], export, repo_ids={"1"}, require_source_keys_present=True,
    )
    assert ok["ok"] is True
    assert ok["missing_from_canonical"] == 0
    missing = report._validation(
        [dict(canonical_row, repo_id="2")], export, repo_ids={"1"},
        require_source_keys_present=True,
    )
    assert missing["ok"] is False
    assert missing["missing_from_canonical"] == 1


def test_kind_no_verdict_reason_names_sparse_cell_and_invalid_ci():
    entry = {
        "available": True, "verdict_eligible": False, "ci": None,
        "bootstrap": {"failures": 40, "replicates": 1000},
        "sparse": {"cells": {
            "swallowed_error": {"sparse": False},
            "deep_if": {"sparse": False},
            "dep_cycle": {"sparse": True},
        }},
    }
    reason = report._kind_no_verdict_reason(entry)
    assert "dep_cycle" in reason
    assert "40/1000" in reason
    valid = {
        "available": True, "verdict_eligible": True,
        "ci": {"lo": 1.1, "hi": 2.0}, "bootstrap": {"failures": 0, "replicates": 1000},
        "sparse": {"cells": {}},
    }
    assert "не присвоен" in report._kind_no_verdict_reason(valid)
