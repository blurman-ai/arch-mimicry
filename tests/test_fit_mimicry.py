from __future__ import annotations

import csv
import math
import random
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fit_mimicry as fm  # noqa: E402

TRUE_KIND_LOG_RR = math.log(1.5)


def nb_count(rng: random.Random, mean: float, theta: float) -> int:
    if mean <= 0.0:
        return 0
    lam = mean if theta > 1e5 else rng.gammavariate(theta, mean / theta)
    if lam <= 0.0:
        return 0
    if lam >= 30.0:
        return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))
    threshold = math.exp(-lam)
    count = 0
    product = 1.0
    while True:
        count += 1
        product *= rng.random()
        if product <= threshold:
            return count - 1


def synthetic_rows(*, seed: int, common: float, kind: float,
                   repos: int = 60, per_repo: int = 40,
                   theta: float = 5.0, sigma: float = 0.5,
                   base_rate: float = 0.002) -> list[dict]:
    rng = random.Random(seed)
    kinds = fm.KINDS
    repo_effects = [rng.gauss(0.0, sigma) for _ in range(repos)]
    pools = {
        "swallowed_error": (0.3, 0.7, 1.2),
        "deep_if": (0.3, 0.7, 1.2),
        "dep_cycle": (0.3, 0.7, 1.2),
    }
    rows: list[dict] = []
    for repo in range(repos):
        for _ in range(per_repo):
            lines = max(10, int(math.exp(rng.gauss(math.log(150.0), 0.7))))
            density = {
                k: (rng.choice(pools[k]) if rng.random() < 0.4 else 0.0)
                for k in kinds
            }
            total = sum(density.values())
            row = {
                "repo_id": str(repo),
                "lang_group": "all",
                "attribution_role": "direct_agent",
                "added_own_lines": lines,
                "files_touched": 1 + rng.randrange(4),
                "touched_loc": 200 + rng.randrange(600),
            }
            for k in kinds:
                mean = lines * base_rate * math.exp(
                    common * math.log1p(total)
                    + kind * math.log1p(density[k]) + repo_effects[repo])
                row[f"new_gross_{k}"] = nb_count(rng, mean, theta)
                row[f"density_{k}"] = density[k]
                row[f"flag_{k}"] = 1.0 if density[k] > 0 else 0.0
            rows.append(row)
    return rows


@pytest.fixture(scope="module")
def common_rows() -> list[dict]:
    return synthetic_rows(seed=17, common=0.30, kind=0.0)


@pytest.fixture(scope="module")
def kind_rows() -> list[dict]:
    return synthetic_rows(seed=17, common=0.0, kind=TRUE_KIND_LOG_RR)


@pytest.fixture(scope="module")
def both_rows() -> list[dict]:
    return synthetic_rows(seed=17, common=0.25, kind=TRUE_KIND_LOG_RR)


def test_common_effect_recovers_and_does_not_become_kind_contrast(common_rows):
    fit = fm.fit_common(common_rows)
    effect = fm.common_effect(fit, common_rows)
    assert fit.converged
    assert abs(effect["beta"] - 0.30) < 0.12
    assert effect["rr"] > 1.10
    for kind in fm.KINDS:
        kind_fit = fm.fit_kind(common_rows, kind)
        contrast = fm.kind_contrast(kind_fit, kind)
        assert abs(contrast["estimate"]) < 0.18
        assert 0.82 < contrast["rr_diag_vs_off"] < 1.22


def test_kind_effect_recovers_diagonal_and_not_off_diagonal(kind_rows):
    for kind in fm.KINDS:
        fit = fm.fit_kind(kind_rows, kind)
        contrast = fm.kind_contrast(fit, kind)
        self_beta = fit.coefficient(f"density_{kind}")
        others = [fit.coefficient(f"density_{other}")
                  for other in fm.KINDS if other != kind]
        assert fit.converged
        assert abs(self_beta - TRUE_KIND_LOG_RR) < 0.15
        assert all(abs(value) < 0.22 for value in others)
        assert abs(contrast["estimate"] - TRUE_KIND_LOG_RR) < 0.18
        assert 1.25 < contrast["rr_diag_vs_off"] < 1.75
        assert contrast["estimate"] > 1.96 * contrast["se_cluster"]


def test_both_effects_are_recovered_separately(both_rows):
    common_fit = fm.fit_common(both_rows)
    common_effect = fm.common_effect(common_fit, both_rows)
    assert common_fit.converged
    assert abs(common_effect["beta"] - (0.25 + TRUE_KIND_LOG_RR / 3.0)) < 0.15
    assert common_effect["rr"] > 1.10
    for kind in fm.KINDS:
        fit = fm.fit_kind(both_rows, kind)
        contrast = fm.kind_contrast(fit, kind)
        self_beta = fit.coefficient(f"density_{kind}")
        others = [fit.coefficient(f"density_{other}")
                  for other in fm.KINDS if other != kind]
        assert self_beta > max(others) + 0.20
        assert abs(contrast["estimate"] - TRUE_KIND_LOG_RR) < 0.18
        assert 1.25 < contrast["rr_diag_vs_off"] < 1.75


def test_flag_sensitivity_uses_any_kind_indicator(common_rows):
    flagged = []
    for row in common_rows:
        item = dict(row)
        item["flag_swallowed_error"] = 1.0 if row["density_swallowed_error"] > 0 else 0.0
        item["flag_deep_if"] = 1.0 if row["density_deep_if"] > 0 else 0.0
        item["flag_dep_cycle"] = 1.0 if row["density_dep_cycle"] > 0 else 0.0
        flagged.append(item)
    exposure = fm.common_exposure(flagged, exposure="flag")
    assert set(exposure) <= {0.0, 1.0}
    fit = fm.fit_common(flagged, exposure="flag")
    effect = fm.common_effect(fit, flagged, exposure="flag")
    assert fit.converged
    assert effect["gap"] == 1.0
    assert effect["rr"] > 1.0


def _canonical_header(kinds=fm.KINDS) -> list[str]:
    return fm.required_columns(kinds)


def test_canonical_loader_refuses_missing_column(tmp_path: Path):
    header = _canonical_header()
    header = [column for column in header if column != "density_deep_if"]
    path = tmp_path / "missing.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=header)
        writer.writeheader()
    with pytest.raises(fm.SchemaError, match="density_deep_if"):
        fm.load_canonical_csv(path)


def test_canonical_loader_refuses_empty_value(tmp_path: Path):
    header = _canonical_header()
    path = tmp_path / "empty.csv"
    row = {column: "1" for column in header}
    row["repo_id"] = "r1"
    row["lang_group"] = "python"
    row["attribution_role"] = "direct_agent"
    row["touched_loc"] = ""
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=header)
        writer.writeheader()
        writer.writerow(row)
    with pytest.raises(fm.SchemaError, match="touched_loc"):
        fm.load_canonical_csv(path)


def test_bootstrap_is_reproducible_by_seed():
    rows = [{"repo_id": f"r{i % 5}", "value": float(i)} for i in range(25)]

    def statistic(sample: list[dict]) -> dict[str, float]:
        return {"mean": sum(item["value"] for item in sample) / len(sample)}

    first = fm.bootstrap_repositories(rows, statistic, replicates=40, seed=123)
    second = fm.bootstrap_repositories(rows, statistic, replicates=40, seed=123)
    other = fm.bootstrap_repositories(rows, statistic, replicates=40, seed=124)
    assert first["ci"] == second["ci"]
    assert first["ci"]["mean"]["n"] == 40
    assert first["ci"] != other["ci"]


def test_permutation_keeps_outcomes_and_repo_multisets():
    rows = [
        {"repo_id": f"r{i % 2}", "outcome": float(i), "density_a": float(i),
         "density_b": float(10 * i)}
        for i in range(8)
    ]
    first = fm.permute_context_within_repo(
        rows, ("density_a", "density_b"), seed=7)
    second = fm.permute_context_within_repo(
        rows, ("density_a", "density_b"), seed=7)
    assert first == second
    for repo in ("r0", "r1"):
        original = sorted((r["density_a"], r["density_b"])
                          for r in rows if r["repo_id"] == repo)
        permuted = sorted((r["density_a"], r["density_b"])
                          for r in first if r["repo_id"] == repo)
        assert permuted == original
    for before, after in zip(rows, first):
        assert before["outcome"] == after["outcome"]
        assert before["repo_id"] == after["repo_id"]


def test_sparse_rule_marks_small_outcome_and_cell():
    rows = [
        {"repo_id": f"r{i}", "new_gross_swallowed_error": 1.0,
         "density_swallowed_error": 1.0, "density_deep_if": 0.0,
         "density_dep_cycle": 0.0}
        for i in range(3)
    ]
    result = fm.sparse_rule(rows, "swallowed_error")
    assert result["sparse"] is True
    assert result["total_events"] == 3
    assert result["cells"]["swallowed_error"]["sparse"] is True
