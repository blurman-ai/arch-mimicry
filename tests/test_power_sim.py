from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fit_mimicry as fm  # noqa: E402
import power_sim as ps  # noqa: E402


def small_empirics() -> ps.PilotEmpirics:
    commits: list[ps.CommitProfile] = []
    for _ in range(8):
        commits.append(ps.CommitProfile(100, (True, False, False)))
        commits.append(ps.CommitProfile(100, (False, True, False)))
        commits.append(ps.CommitProfile(100, (False, False, True)))
        commits.append(ps.CommitProfile(100, (False, False, False)))
    profile = tuple(commits)
    repos = tuple(
        ps.RepoProfile(str(index), "all", 10000.0, profile) for index in range(8)
    )
    return ps.PilotEmpirics(
        repos=repos,
        positive_density={kind: (0.5, 1.0) for kind in fm.KINDS},
        clean_rate={kind: 0.01 for kind in fm.KINDS},
        theta=1e6,
        sigma=0.0,
        meta={"mean_commits_per_repo": float(len(commits))},
    )


def test_power_sim_is_reproducible_by_seed_and_workers():
    empirics = small_empirics()
    kwargs = {"grid": (8,), "reps": 2, "scenarios": ("common", "kind")}
    first = ps.run_power_sim(empirics, seed=11, workers=1, **kwargs)
    second = ps.run_power_sim(empirics, seed=11, workers=1, **kwargs)
    parallel = ps.run_power_sim(empirics, seed=11, workers=2, **kwargs)
    other = ps.run_power_sim(empirics, seed=12, workers=1, **kwargs)
    assert first == second
    assert first == parallel
    assert first["common"]["points"] != other["common"]["points"]
    assert "needed" in first["common"]
    assert set(first["kind"]["by_kind"]) == set(fm.KINDS)


def test_derive_seed_distinguishes_replicas():
    values = {
        ps.derive_seed(20261219, "common", 85, 0),
        ps.derive_seed(20261219, "kind", 85, 0),
        ps.derive_seed(20261219, "common", 85, 1),
        ps.derive_seed(20261220, "common", 85, 0),
    }
    assert len(values) == 4


def test_outcome_columns_detect_v2_and_legacy(tmp_path):
    v2 = ["repo_id", "attribution_role", "added_own_lines",
          "new_gross_swallowed", "new_gross_deep_if", "scc_new",
          "local_swallowed_error", "local_deep_if", "local_dep_cycle"]
    assert ps._outcome_columns(v2, tmp_path / "v2.csv") == (
        ps.KIND_V2_OUTCOME, "v2_new_gross_scc_new",
    )
    legacy = ["repo_id", "attribution_role", "added_own_lines",
              "new_swallowed", "new_deep_if", "new_cycle_imports",
              "local_swallowed_error", "local_deep_if", "local_dep_cycle"]
    assert ps._outcome_columns(legacy, tmp_path / "legacy.csv") == (
        ps.KIND_LEGACY_OUTCOME, "legacy_pilot",
    )
