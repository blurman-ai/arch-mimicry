from __future__ import annotations

import csv
import json
import random
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fit_mimicry as fm  # noqa: E402
import mimicry_analysis as ma  # noqa: E402
import wave1_mimicry_report as report  # noqa: E402


def test_holm_adjust_orders_and_caps():
    adjusted = ma.holm_adjust({"a": 0.01, "b": 0.02, "c": 0.5}, m=3)
    assert adjusted["a"] == pytest.approx(0.03)
    assert adjusted["b"] == pytest.approx(0.04)
    assert adjusted["c"] == pytest.approx(0.5)
    with_missing = ma.holm_adjust({"a": 0.01, "b": None, "c": 0.5}, m=3)
    assert with_missing["b"] is None
    assert with_missing["c"] == pytest.approx(1.0)


def test_bootstrap_p_direction_uses_observed_sign():
    assert ma._bootstrap_p([-1.0, -0.5, 0.2], 0.7) == pytest.approx(2 / 3)
    assert ma._bootstrap_p([-0.2, 0.5, 1.0], -0.7) == pytest.approx(2 / 3)


def test_sparse_info_marks_small_outcomes_and_cells():
    rows = [
        {"repo_id": f"r{i}", "new_gross_swallowed_error": 1.0,
         "density_swallowed_error": 1.0, "density_deep_if": 0.0,
         "density_dep_cycle": 0.0}
        for i in range(3)
    ]
    result = ma.sparse_info(rows, "new_gross_swallowed_error")
    assert result["sparse"] is True
    assert result["event_repos"] == 3
    assert result["cells"]["deep_if"]["sparse"] is True


def test_ring_model_drops_only_structurally_zero_column(tmp_path: Path):
    rows = _synthetic_rows()
    fit, dropped = ma._fit_ring_model(rows, "swallowed_error")
    assert dropped == ["density_file_dep_cycle"]
    assert "density_file_dep_cycle" not in fit.names
    assert fit.converged


def _synthetic_rows() -> list[dict]:
    rng = random.Random(7)
    rows = []
    for index in range(120):
        repo_id = f"r{index % 12}"
        row = {
            "repo_id": repo_id, "lang_group": "python",
            "attribution_role": "direct_agent",
            "added_own_lines": float(20 + index % 50),
            "files_touched": float(1 + index % 4),
            "touched_loc": float(100 + index % 80),
        }
        for kind in fm.KINDS:
            row[f"new_gross_{kind}"] = float(rng.randrange(2) if rng.random() < 0.2 else 0)
            row[f"removed_{kind}"] = 0.0
            row[f"touched_existing_{kind}"] = 0.0
            row[f"flag_{kind}"] = 0.0
            row[f"density_{kind}"] = rng.random() * 2.0 if rng.random() < 0.5 else 0.0
            for ring in fm.RINGS:
                if ring == "file" and kind == "dep_cycle":
                    row[f"density_{ring}_{kind}"] = 0.0
                else:
                    row[f"density_{ring}_{kind}"] = rng.random() * 3.0 if rng.random() < 0.4 else 0.0
            row[f"density_invisible_{kind}"] = rng.random() * 2.0 if rng.random() < 0.5 else 0.0
        rows.append(row)
    return rows


def test_old_pilot_contrast_and_wave1_ratio(tmp_path: Path):
    pilot = tmp_path / "pilot.csv"
    with pilot.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=[
            "attribution_role", "added_own_lines", "local_swallowed_error",
            "local_deep_if", "local_dep_cycle", "new_swallowed", "new_deep_if",
            "new_cycle_imports",
        ])
        writer.writeheader()
        writer.writerow({"attribution_role": "direct_agent", "added_own_lines": "100",
                         "local_swallowed_error": "1", "local_deep_if": "0",
                         "local_dep_cycle": "0", "new_swallowed": "2",
                         "new_deep_if": "1", "new_cycle_imports": "0"})
        writer.writerow({"attribution_role": "direct_agent", "added_own_lines": "100",
                         "local_swallowed_error": "0", "local_deep_if": "0",
                         "local_dep_cycle": "0", "new_swallowed": "1",
                         "new_deep_if": "0", "new_cycle_imports": "0"})
    result = ma.old_pilot_contrast(pilot)
    assert result["rows"] == 2
    assert result["matrix"]["swallowed_error"]["new_swallowed"]["ratio"] == pytest.approx(2.0)


def test_bootstrap_is_reproducible_by_seed_and_workers():
    rows = _synthetic_rows()
    spec = {"mode": "common", "exposure": "density", "gap": 1.0}
    serial = ma._run_bootstrap(rows, spec, replicates=2, seed=11, workers=1)
    parallel = ma._run_bootstrap(rows, spec, replicates=2, seed=11, workers=2)
    other = ma._run_bootstrap(rows, spec, replicates=2, seed=12, workers=2)
    assert serial["ci"] == parallel["ci"]
    assert serial["values"] == parallel["values"]
    assert serial["ci"] != other["ci"]


def test_strip_boot_values_and_report_format_helpers():
    stripped = report._strip_boot_values({"a": {"values": [1, 2], "ci": {"lo": 1}}})
    assert stripped == {"a": {"ci": {"lo": 1}}}
    assert report.fnum(None) == "—"
    assert report.fnum(float("nan")) == "—"
    assert report.fci({"lo": 1.0, "hi": 2.0}) == "[1.00; 2.00]"
    assert report.verdict("growth") == "рост"
    assert report._monotone([3, 2, 2, 1])
    assert not report._monotone([3, 2, 1, 2])
    assert not report._monotone([3, None, 1, 0])
