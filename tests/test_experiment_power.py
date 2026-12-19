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
