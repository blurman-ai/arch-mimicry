from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import experiment_power as ep  # noqa: E402


def test_power_is_reproducible_by_seed_and_increases_with_pairs():
    model = ep.CountModel(2.0, 0.3)
    low = ep.paired_power(model, 3.0, 20, 100.0, seed=5, reps=80)
    same = ep.paired_power(model, 3.0, 20, 100.0, seed=5, reps=80)
    high = ep.paired_power(model, 3.0, 200, 100.0, seed=5, reps=80)
    assert low == same
    assert high["power"] > low["power"]


def test_required_pairs_shrink_with_effect_and_lines():
    model = ep.CountModel(2.0, 0.3)
    weak = ep.analytic_pairs(model, 1.5, 100.0)
    strong = ep.analytic_pairs(model, 3.0, 100.0)
    larger = ep.analytic_pairs(model, 3.0, 200.0)
    assert weak is not None and strong is not None and larger is not None
    assert strong < weak
    assert larger < strong
    assert ep.analytic_pairs(model, 3.0, 100.0, unfinished=1.0) is None


def test_report_has_grid_and_required_design_rows():
    report = ep.build_report(seed=1, reps=4, lines_grid=(100.0,),
                             repeats_grid=(2, 3), rr_grid=(2.0, 3.0),
                             tasks=3, agents=2, conditions=5)
    assert len(report["power_grid"]) == 1 * 2 * 2 * len(ep.KINDS)
    assert len(report["required_pairs_analytic"]) == 1 * 2 * 2 * len(ep.KINDS)
    row = report["power_grid"][0]
    assert {"kind", "lines", "rr", "repeats", "power", "pairs"} <= set(row)
    assert report["required_pairs_analytic"][0]["runs_full_design"] > 0


def test_task_condition_cells_and_pilot_measurements_are_reported():
    summary = {
        "runs": 24, "unfinished": 2, "unfinished_fraction": 2 / 24,
        "added_own_lines": 262, "tokens": 1597075,
        "duration_seconds": 4333.597, "total_cost_usd": 0.0,
        "billing_sources": ["opencode-go-subscription"],
    }
    pilot = ep.pilot_measurements_from_summary(summary)
    report = ep.build_report(
        seed=1, reps=2, lines_grid=(10.9167,), repeats_grid=(2,),
        rr_grid=(2.0,), tasks=15, agents=3, conditions=5,
        task_condition_cells=72, unfinished_grid=(0.0, 2 / 24),
        pilot_measurements=pilot, schema="experiment_power_2026-12-20",
    )
    assert pilot["lines_per_run_mean"] == 10.9167
    assert pilot["tokens_per_run_mean"] == 66544.792
    assert report["schema"] == "experiment_power_2026-12-20"
    assert report["pilot_measurements"]["unfinished_fraction"] == 2 / 24
    assert report["power_grid"][0]["runs_full_design"] == 72 * 3 * 2
    row = report["required_pairs_analytic"][0]
    assert row["task_condition_cells"] == 72
    assert len(report["required_pairs_analytic"]) == 2 * len(ep.KINDS)
