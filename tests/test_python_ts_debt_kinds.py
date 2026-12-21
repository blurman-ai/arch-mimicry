from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


PTK = _load("python_ts_debt_kinds", ROOT / "scripts" / "python_ts_debt_kinds.py")


def _support_row(repo_id: str, sha: str, *,
                 target_events: float, rare_events: float = 0.0,
                 target_density: float = 1.0, rare_density: float = 1.0,
                 deep_density: float = 1.0) -> dict[str, float | str]:
    return {
        "repo_id": repo_id,
        "sha": sha,
        "new_gross_target": target_events,
        "density_target": target_density,
        "density_rare": rare_density,
        "density_deep_if": deep_density,
    }


def test_design_plan_drops_context_below_frozen_cell_support():
    rows = []
    for index in range(5):
        rows.append(_support_row(
            str(index + 1), "a", target_events=2.0, target_density=1.0,
            rare_density=0.0, deep_density=1.0,
        ))
    for index in range(5, 10):
        rows.append(_support_row(
            str(index + 1), "r", target_events=0.0, target_density=0.0,
            rare_density=1.0, deep_density=0.0,
        ))
    plan = PTK.build_design_plan(
        rows, new_kinds=("target",),
        feature_kinds=("target", "rare", "deep_if"),
    )
    entry = plan["target"]
    assert entry["status"] == "ok"
    assert entry["design_kinds"] == ["target", "deep_if"]
    assert entry["dropped_sparse_cells"] == ["rare"]
    assert entry["support"]["target"]["events_in_exposed"] == 10
    assert entry["support"]["target"]["repos_in_exposed"] == 5
    assert entry["support"]["rare"]["events_in_exposed"] == 0


def test_design_plan_refuses_target_below_frozen_cell_support():
    rows = [
        _support_row("1", "a", target_events=2.0),
        _support_row("2", "b", target_events=2.0),
    ]
    plan = PTK.build_design_plan(
        rows, new_kinds=("target",), feature_kinds=("target", "deep_if"),
    )
    assert plan["target"]["status"] == "target_cell_sparse"


def test_without_edited_subtracts_new_and_old_deep_if():
    row: dict[str, float | str] = {
        "repo_id": "1", "sha": "abc", "lang_group": "python",
        "new_gross_deep_if": 4.0,
    }
    for kind in PTK.NEW_KINDS_BY_LANG["python"]:
        row[f"new_gross_{kind}"] = 3.0
        row[f"edited_in_place_{kind}"] = 1.0
    adjusted = PTK._without_edited(
        [row], {("1", "abc"): {"new_deep_if": 4, "edited_deep_if": 2}},
    )
    assert adjusted[0]["new_gross_deep_if"] == 2.0
    assert adjusted[0]["new_gross_broad_except_silent"] == 2.0
    assert row["new_gross_broad_except_silent"] == 3.0


def test_without_edited_refuses_bad_old_or_negative_counts():
    row: dict[str, float | str] = {
        "repo_id": "1", "sha": "abc", "lang_group": "python",
        "new_gross_deep_if": 4.0,
    }
    for kind in PTK.NEW_KINDS_BY_LANG["python"]:
        row[f"new_gross_{kind}"] = 3.0
        row[f"edited_in_place_{kind}"] = 1.0
    try:
        PTK._without_edited(
            [row], {("1", "abc"): {"new_deep_if": 3, "edited_deep_if": 2}},
        )
    except PTK.DebtKindsError:
        pass
    else:
        raise AssertionError("expected DebtKindsError for canonical mismatch")
    bad = dict(row)
    bad["edited_in_place_read_default"] = 4.0
    try:
        PTK._without_edited(
            [bad], {("1", "abc"): {"new_deep_if": 4, "edited_deep_if": 2}},
        )
    except PTK.DebtKindsError:
        return
    raise AssertionError("expected DebtKindsError for edited > new_gross")
