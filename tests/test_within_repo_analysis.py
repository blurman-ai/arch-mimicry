from __future__ import annotations

import math
import random
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fit_mimicry as fm  # noqa: E402
import mimicry_analysis as ma  # noqa: E402
import within_repo_analysis as wra  # noqa: E402


def poisson(rng: random.Random, mean: float) -> int:
    if mean <= 0.0:
        return 0
    threshold = math.exp(-mean)
    product = 1.0
    count = 0
    while True:
        count += 1
        product *= rng.random()
        if product <= threshold:
            return count - 1


def _base_row(repo_id: str, *, lines: int, files: int, loc: int) -> dict:
    row = {
        "repo_id": repo_id,
        "lang_group": "python",
        "attribution_role": "direct_agent",
        "added_own_lines": float(lines),
        "files_touched": float(files),
        "touched_loc": float(loc),
    }
    for kind in fm.KINDS:
        row[f"new_gross_{kind}"] = 0.0
        row[f"removed_{kind}"] = 0.0
        row[f"touched_existing_{kind}"] = 0.0
        row[f"flag_{kind}"] = 0.0
        row[f"density_{kind}"] = 0.0
        for ring in fm.RINGS:
            row[f"density_{ring}_{kind}"] = 0.0
        row[f"density_invisible_{kind}"] = 0.0
    return row


def _common_rows(*, reps: int = 40, per_repo: int = 25, within: float = 0.7,
                 between: float = 0.0, seed: int = 5) -> list[dict]:
    rng = random.Random(seed)
    rows = []
    for repo in range(reps):
        repo_base = rng.uniform(1.0, 3.0)
        repo_effect = 0.5 * rng.gauss(0.0, 1.0)
        deviations = [rng.uniform(-0.4, 0.4) for _ in range(per_repo)]
        center = sum(deviations) / len(deviations)
        deviations = [value - center for value in deviations]
        for index, deviation in enumerate(deviations):
            dose_target = repo_base + deviation
            raw = math.exp(dose_target) - 1.0
            row = _base_row(str(repo), lines=5, files=1 + index % 3,
                            loc=200 + index * 7)
            row["density_deep_if"] = raw
            row["flag_deep_if"] = 1.0 if raw > 0 else 0.0
            dose = math.log1p(raw)
            offset = math.log(row["added_own_lines"])
            eta = (repo_effect + offset + within * deviation
                   + between * repo_base
                   + 0.1 * math.log(row["files_touched"])
                   + 0.05 * math.log(row["touched_loc"]))
            outcome = poisson(rng, math.exp(eta))
            row["new_gross_deep_if"] = float(outcome)
            rows.append(row)
    return rows


def test_conditional_poisson_recovers_within_effect_with_repo_effects():
    rows = _common_rows(within=0.7)
    design = wra.build_fe_design(rows, None)
    y, x, names, offset, repos = design
    fit = wra.fit_conditional_poisson_design(y, x, names, offset, repos)
    assert fit.converged
    assert fit.coefficient("density_total") == pytest.approx(0.7, abs=0.25)


def test_mundlak_design_has_zero_within_means_and_recovers_two_coefficients():
    rows = _common_rows(reps=60, per_repo=30, within=0.6, between=0.8, seed=9)
    y, x, names, offset, repos = wra.build_mundlak_design(rows, None)
    assert names[:3] == (
        "intercept", "density_total_within", "density_total_between",
    )
    within_idx = names.index("density_total_within")
    between_idx = names.index("density_total_between")
    by_repo: dict[str, list[int]] = {}
    for index, repo in enumerate(repos):
        by_repo.setdefault(repo, []).append(index)
    for indices in by_repo.values():
        assert sum(x[i][within_idx] for i in indices) == pytest.approx(0.0, abs=1e-9)
        values = {round(x[i][between_idx], 9) for i in indices}
        assert len(values) == 1
    fit = fm.fit_nb_mixed(y, x, names, offset, repos)
    assert fit.converged
    assert fit.coefficient("density_total_within") == pytest.approx(0.6, abs=0.35)
    assert fit.coefficient("density_total_between") == pytest.approx(0.8, abs=0.5)


def test_fe_kind_stats_uses_diagonal_minus_mean_off_diagonal():
    fit = wra.ConditionalPoissonFit(
        names=("density_swallowed_error", "density_deep_if", "density_dep_cycle"),
        beta=(1.2, -0.1, 0.2), converged=True, iterations=2, loglik=0.0,
        n_obs=10, n_effective_repos=2, events=5.0,
    )
    stats = wra._fe_stats(fit, "swallowed_error", 1.0)
    assert stats["delta"] == pytest.approx(1.2 - (-0.1 + 0.2) / 2)
    assert stats["rr"] == pytest.approx(math.exp(stats["delta"]))


def test_languages_include_go_and_java():
    assert "go" in wra.LANGUAGES
    assert "java" in wra.LANGUAGES
    assert wra.LANGUAGES == ("cpp", "python", "ts_js", "go", "java")


def test_two_kind_design_and_stats_exclude_absent_dep_cycle():
    rows = _common_rows(reps=8, per_repo=5, within=0.5, seed=3)
    for index, row in enumerate(rows):
        row["density_swallowed_error"] = 0.2 * (index % 3)
    y, x, names, offset, repos = wra.build_fe_design(
        rows, "deep_if", kinds=("swallowed_error", "deep_if"),
    )
    assert names == (
        "density_swallowed_error", "density_deep_if",
        "log_files_touched", "log_touched_loc",
    )
    assert y and x and offset and repos
    fit = wra.ConditionalPoissonFit(
        names=names, beta=(0.2, 1.0, 0.0, 0.0), converged=True, iterations=1,
        loglik=0.0, n_obs=len(rows), n_effective_repos=8, events=float(sum(y)),
    )
    stats = wra._fe_stats(
        fit, "deep_if", 1.0, kinds=("swallowed_error", "deep_if"),
    )
    assert stats["delta"] == pytest.approx(0.8)
    assert stats["rr"] == pytest.approx(math.exp(0.8))


def test_sparse_info_accepts_kind_subset():
    rows = [
        {"repo_id": f"r{i}", "new_gross_deep_if": 1.0,
         "density_swallowed_error": 1.0, "density_deep_if": 0.0,
         "density_dep_cycle": 1.0}
        for i in range(3)
    ]
    result = ma.sparse_info(
        rows, "new_gross_deep_if", kinds=("swallowed_error", "deep_if"),
    )
    assert set(result["cells"]) == {"swallowed_error", "deep_if"}
    assert result["sparse"] is True
    all_kinds = ma.sparse_info(rows, "new_gross_deep_if")
    assert set(all_kinds["cells"]) == set(fm.KINDS)


def test_subtract_edited_in_place_validates_and_keeps_dep_cycle():
    row = _base_row("1", lines=50, files=1, loc=100)
    row["sha"] = "abc"
    row["new_gross_swallowed_error"] = 2.0
    row["new_gross_deep_if"] = 1.0
    row["new_gross_dep_cycle"] = 3.0
    counts = {("1", "abc"): {
        "new_swallowed_error": 2, "new_deep_if": 1,
        "edited_swallowed_error": 1, "edited_deep_if": 1,
    }}
    adjusted = wra.subtract_edited_in_place([row], counts)
    assert adjusted[0]["new_gross_swallowed_error"] == 1.0
    assert adjusted[0]["new_gross_deep_if"] == 0.0
    assert adjusted[0]["new_gross_dep_cycle"] == 3.0
    bad = {("1", "abc"): {**counts[("1", "abc")], "new_deep_if": 2}}
    with pytest.raises(wra.AnalysisError):
        wra.subtract_edited_in_place([row], bad)
    with pytest.raises(wra.AnalysisError):
        wra.subtract_edited_in_place([row], {})


def test_bootstrap_reproducible_by_seed_and_workers():
    rows = _common_rows(reps=12, per_repo=10, within=0.5, seed=3)
    gap = 1.0
    one = wra.analyze_fe_common(rows, gap=gap, boot=8, seed=17, workers=1)
    two = wra.analyze_fe_common(rows, gap=gap, boot=8, seed=17, workers=2)
    other = wra.analyze_fe_common(rows, gap=gap, boot=8, seed=18, workers=2)
    assert one["available"] and two["available"]
    assert one["bootstrap"]["ci"] == two["bootstrap"]["ci"]
    assert one["ci"] == two["ci"]
    assert one["bootstrap"]["ci"] != other["bootstrap"]["ci"]


def test_placebo_is_reproducible_and_detects_permutation_median():
    rows = _common_rows(reps=10, per_repo=8, within=0.0, seed=4)
    observed = {"common_rr": 1.0, "kind_swallowed_error_rr": None,
                "kind_deep_if_rr": None, "kind_dep_cycle_rr": None}
    first = wra.analyze_placebo(rows, gap=1.0, observed=observed,
                                replicates=4, seed=11, workers=1)
    second = wra.analyze_placebo(rows, gap=1.0, observed=observed,
                                 replicates=4, seed=11, workers=2)
    assert first["common_rr"]["valid"] == second["common_rr"]["valid"]
    if first["common_rr"].get("valid"):
        assert first["common_rr"]["median"] == pytest.approx(
            second["common_rr"]["median"],
        )
