"""Power simulation for the frozen mimicry analysis plan (#004).

Simulates pilot-scale datasets from empirical pilot distributions and fits
the models of scripts/fit_mimicry.py. Replicates are seeded independently of
worker scheduling, so the answer is reproducible from --seed and --workers.

Targets at power 0.8 (one-sided alpha=0.025, 95% CI above 1):
  common: RR between density quartiles = 1.5 (beta_D = log(1.5)/quartile gap);
  kind:   diagonal contrast RR = 1.5 (log 1.5 for self dose, 0 for others).

Usage:
  python scripts/power_sim.py --seed 20261219 --reps 200 \
      --grid 85,170,340,680 --workers 8
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import multiprocessing
import os
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable, Sequence

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fit_mimicry as fm  # noqa: E402

DEFAULT_SEED = 20261219
TARGET_RR = 1.5
TARGET_POWER = 0.8
Z_ALPHA = 1.959963984540054
DEFAULT_COMMON_GRID = (5, 10, 15, 20)
DEFAULT_KIND_GRID = (170, 680, 1360, 2720)
DEFAULT_REPS = 200
EMPIRICAL_QUARTILE_SEED = 20261219
EMPIRICAL_QUARTILE_COMMITS = 20000
DEFAULT_EXPORT = Path("data/catalog/exports/commit_samples.csv")
DEFAULT_REPOS = Path("data/catalog/exports/accepted_candidates.csv")
DEFAULT_MEASUREMENTS = Path("data/catalog/exports/measurements.jsonl")
KIND_LEGACY_OUTCOME = {
    "swallowed_error": "new_swallowed",
    "deep_if": "new_deep_if",
    "dep_cycle": "new_cycle_imports",
}
KIND_V2_OUTCOME = {
    "swallowed_error": "new_gross_swallowed",
    "deep_if": "new_gross_deep_if",
    "dep_cycle": "scc_new",
}
KIND_LEGACY_FLAG = {
    "swallowed_error": "local_swallowed_error",
    "deep_if": "local_deep_if",
    "dep_cycle": "local_dep_cycle",
}


class PowerError(RuntimeError):
    """Power simulation cannot be run on the given data."""


@dataclass(frozen=True)
class CommitProfile:
    added_own_lines: int
    flags: tuple[bool, ...]


@dataclass(frozen=True)
class RepoProfile:
    repo_id: str
    lang_group: str
    own_loc: float
    commits: tuple[CommitProfile, ...]


@dataclass(frozen=True)
class PilotEmpirics:
    repos: tuple[RepoProfile, ...]
    positive_density: dict[str, tuple[float, ...]]
    clean_rate: dict[str, float]
    theta: float
    sigma: float
    meta: dict[str, Any]


def _text(row: dict[str, Any], column: str) -> str:
    if column not in row:
        raise fm.SchemaError(f"missing column {column}")
    value = str(row[column]).strip()
    if value == "":
        raise fm.SchemaError(f"empty value in column {column}")
    return value


def _number(row: dict[str, Any], column: str) -> float:
    if column not in row:
        raise fm.SchemaError(f"missing column {column}")
    value = str(row[column]).strip()
    if value == "":
        raise fm.SchemaError(f"empty value in column {column}")
    try:
        number = float(value)
    except ValueError as exc:
        raise fm.SchemaError(f"not a number in column {column}: {value!r}") from exc
    if not math.isfinite(number):
        raise fm.SchemaError(f"non-finite value in column {column}")
    return number


def _read_accepted_repos(path: Path) -> dict[str, dict[str, Any]]:
    repos: dict[str, dict[str, Any]] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise fm.SchemaError(f"{path} has no header")
        for raw in reader:
            repo_id = _text(raw, "id")
            own_loc = _number(raw, "own_loc")
            if own_loc <= 0:
                raise fm.SchemaError(f"repo {repo_id} has non-positive own_loc")
            repos[repo_id] = {
                "id": repo_id,
                "lang_group": _text(raw, "lang_group"),
                "own_loc": own_loc,
            }
    if not repos:
        raise fm.SchemaError(f"{path} has no accepted repos")
    return repos


def _outcome_columns(fieldnames: Sequence[str], path: Path) -> tuple[dict[str, str], str]:
    if all(KIND_V2_OUTCOME[k] in fieldnames for k in fm.KINDS):
        return KIND_V2_OUTCOME, "v2_new_gross_scc_new"
    required = ["repo_id", "attribution_role", "added_own_lines"]
    required += [KIND_LEGACY_OUTCOME[k] for k in fm.KINDS]
    required += [KIND_LEGACY_FLAG[k] for k in fm.KINDS]
    missing = [column for column in required if column not in fieldnames]
    if missing:
        raise fm.SchemaError("pilot export lacks columns: " + ", ".join(missing))
    return KIND_LEGACY_OUTCOME, "legacy_pilot"


def _read_direct_rows(path: Path, accepted: dict[str, dict[str, Any]],
                      outcome_columns: dict[str, str] | None = None,
                      ) -> list[dict[str, Any]]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise fm.SchemaError(f"{path} has no header")
        if outcome_columns is None:
            outcome_columns, _ = _outcome_columns(reader.fieldnames, path)
        required = ["repo_id", "attribution_role", "added_own_lines"]
        required += [outcome_columns[k] for k in fm.KINDS]
        required += [KIND_LEGACY_FLAG[k] for k in fm.KINDS]
        missing = [column for column in required if column not in reader.fieldnames]
        if missing:
            raise fm.SchemaError("pilot export lacks columns: " + ", ".join(missing))
        rows: list[dict[str, Any]] = []
        for raw in reader:
            if _text(raw, "attribution_role") != "direct_agent":
                continue
            repo_id = _text(raw, "repo_id")
            if repo_id not in accepted:
                raise fm.SchemaError(f"direct_agent row for unknown repo {repo_id}")
            lines = _number(raw, "added_own_lines")
            if lines <= 0:
                raise fm.SchemaError("direct_agent row has non-positive added_own_lines")
            item: dict[str, Any] = {"repo_id": repo_id, "added_own_lines": int(lines)}
            for kind in fm.KINDS:
                item[KIND_LEGACY_OUTCOME[kind]] = _number(raw, outcome_columns[kind])
                item[KIND_LEGACY_FLAG[kind]] = (
                    1.0 if _number(raw, KIND_LEGACY_FLAG[kind]) > 0 else 0.0
                )
            rows.append(item)
    if not rows:
        raise fm.SchemaError("pilot export has no direct_agent rows")
    return rows


def _read_positive_densities(path: Path, accepted: dict[str, dict[str, Any]]
                             ) -> dict[str, tuple[float, ...]]:
    pools: dict[str, list[float]] = {kind: [] for kind in fm.KINDS}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            record = json.loads(line)
            if record["key"] != "screen_bundle" or record["status"] != "ok":
                continue
            repo_id = str(record["repo_id"])
            if repo_id not in accepted:
                continue
            value = record["value"]
            own_loc = _number(value, "own_loc")
            if own_loc <= 0:
                continue
            signals = value["signals"]
            for kind in fm.KINDS:
                signal = signals[kind]
                if kind == "dep_cycle":
                    occurrences = len(signal["cyclic_files"])
                else:
                    occurrences = int(signal["occurrences"])
                if occurrences > 0:
                    pools[kind].append(1000.0 * occurrences / own_loc)
    result: dict[str, tuple[float, ...]] = {}
    for kind in fm.KINDS:
        if not pools[kind]:
            raise PowerError(f"no positive density observations for {kind}")
        result[kind] = tuple(sorted(pools[kind]))
    return result


def _clean_rates(rows: Sequence[dict[str, Any]]) -> dict[str, float]:
    clean = [
        row for row in rows
        if all(row[KIND_LEGACY_FLAG[kind]] == 0.0 for kind in fm.KINDS)
    ]
    if not clean:
        raise PowerError("pilot has no clean direct_agent commits")
    lines = sum(float(row["added_own_lines"]) for row in clean)
    rates: dict[str, float] = {}
    for kind in fm.KINDS:
        events = sum(float(row[KIND_LEGACY_OUTCOME[kind]]) for row in clean)
        if events <= 0:
            raise PowerError(f"clean baseline rate is zero for {kind}")
        rates[kind] = events / lines
    return rates


def _row_total(row: dict[str, Any]) -> float:
    return sum(float(row[KIND_LEGACY_OUTCOME[kind]]) for kind in fm.KINDS)


def _calibrate_variance(rows: Sequence[dict[str, Any]]) -> tuple[float, float]:
    clean = [
        row for row in rows
        if all(row[KIND_LEGACY_FLAG[kind]] == 0.0 for kind in fm.KINDS)
    ]
    if not clean:
        raise PowerError("pilot has no clean direct_agent commits for calibration")
    lines = sum(float(row["added_own_lines"]) for row in clean)
    rate = sum(_row_total(row) for row in clean) / lines
    mus = [rate * float(row["added_own_lines"]) for row in clean]
    totals = [_row_total(row) for row in clean]
    numerator = sum((y - m) ** 2 - m for y, m in zip(totals, mus))
    denominator = sum(m * m for m in mus)
    theta = min(1e6, max(0.05, denominator / numerator)) if numerator > 1e-9 else 1e6
    by_repo: dict[str, list[float]] = {}
    for row, total in zip(clean, totals):
        item = by_repo.setdefault(row["repo_id"], [0.0, 0.0])
        item[0] += total
        item[1] += float(row["added_own_lines"])
    repo_num = 0.0
    repo_den = 0.0
    for events, repo_lines in by_repo.values():
        mu = rate * repo_lines
        repo_num += (events - mu) ** 2 - mu - mu * mu / theta
        repo_den += mu * mu
    sigma2 = max(0.0, repo_num / repo_den) if repo_den > 1e-12 else 0.0
    return theta, math.sqrt(sigma2)


def load_pilot_empirics(export_path: str | Path = DEFAULT_EXPORT,
                        repos_path: str | Path = DEFAULT_REPOS,
                        measurements_path: str | Path = DEFAULT_MEASUREMENTS,
                        *, calibrate: bool = True,
                        theta_override: float | None = None,
                        sigma_override: float | None = None) -> PilotEmpirics:
    export_path = Path(export_path)
    repos_path = Path(repos_path)
    measurements_path = Path(measurements_path)
    accepted = _read_accepted_repos(repos_path)
    with export_path.open(newline="", encoding="utf-8") as handle:
        header = next(csv.reader(handle), None)
    if not header:
        raise fm.SchemaError(f"{export_path} has no header")
    outcome_columns, outcome_source = _outcome_columns(header, export_path)
    rows = _read_direct_rows(export_path, accepted, outcome_columns)
    by_repo: dict[str, list[CommitProfile]] = {repo_id: [] for repo_id in accepted}
    for row in rows:
        flags = tuple(row[KIND_LEGACY_FLAG[kind]] > 0 for kind in fm.KINDS)
        by_repo[row["repo_id"]].append(
            CommitProfile(added_own_lines=int(row["added_own_lines"]), flags=flags))
    repo_profiles = tuple(
        RepoProfile(
            repo_id=repo_id,
            lang_group=accepted[repo_id]["lang_group"],
            own_loc=float(accepted[repo_id]["own_loc"]),
            commits=tuple(by_repo[repo_id]),
        )
        for repo_id in sorted(accepted, key=lambda value: accepted[value]["id"])
    )
    positive = _read_positive_densities(measurements_path, accepted)
    rates = _clean_rates(rows)
    if calibrate:
        theta_moment, sigma_moment = _calibrate_variance(rows)
    else:
        theta_moment, sigma_moment = 1.0, 0.0
    # Pilot NB dispersion is driven by an old-counter outlier commit; Poisson
    # counts are the default simulation distribution, theta can be overridden.
    theta = 1e6 if theta_override is None else theta_override
    sigma = (sigma_moment if calibrate else 0.0) if sigma_override is None else sigma_override
    if theta <= 0 or sigma < 0:
        raise PowerError("theta must be positive and sigma non-negative")
    repo_counts = [len(profile.commits) for profile in repo_profiles]
    mean_commits = sum(repo_counts) / len(repo_counts)
    meta = {
        "repos": len(repo_profiles),
        "direct_agent_commits": len(rows),
        "mean_commits_per_repo": mean_commits,
        "theta": theta,
        "sigma": sigma,
        "pilot_clean_theta_moment": theta_moment,
        "pilot_repo_sigma_moment": sigma_moment,
        "theta_source": "override" if theta_override is not None else "poisson_limit",
        "sigma_source": "override" if sigma_override is not None else "pilot_repo_moment",
        "outcome_source": outcome_source,
        "outcome_columns": {kind: outcome_columns[kind] for kind in fm.KINDS},
        "clean_rate_per_1000_lines": {kind: rates[kind] * 1000.0 for kind in fm.KINDS},
        "positive_density_median": {
            kind: positive[kind][len(positive[kind]) // 2] for kind in fm.KINDS
        },
    }
    empirics = PilotEmpirics(
        repos=repo_profiles,
        positive_density=positive,
        clean_rate=rates,
        theta=theta,
        sigma=sigma,
        meta=meta,
    )
    return attach_common_target(empirics)


def attach_common_target(empirics: PilotEmpirics) -> PilotEmpirics:
    if "common_target_beta" in empirics.meta:
        return empirics
    rng = random.Random(EMPIRICAL_QUARTILE_SEED)
    doses: list[float] = []
    while len(doses) < EMPIRICAL_QUARTILE_COMMITS:
        profile = empirics.repos[int(rng.random() * len(empirics.repos))]
        for commit in profile.commits:
            densities = []
            for kind_index, kind in enumerate(fm.KINDS):
                if commit.flags[kind_index]:
                    densities.append(_draw_density(rng, empirics.positive_density[kind]))
                else:
                    densities.append(0.0)
            doses.append(math.log1p(sum(densities)))
            if len(doses) >= EMPIRICAL_QUARTILE_COMMITS:
                break
    q1, q3 = fm.quartiles(doses)
    gap = q3 - q1
    if gap <= 0.0:
        raise PowerError("empirical common dose quartile gap is zero")
    beta = math.log(TARGET_RR) / gap
    meta = dict(empirics.meta)
    meta["common_quartile_q1"] = q1
    meta["common_quartile_q3"] = q3
    meta["common_quartile_gap"] = gap
    meta["common_target_beta"] = beta
    meta["common_quartile_sample_commits"] = len(doses)
    return replace(empirics, meta=meta)


def nb_count(rng: random.Random, mean: float, theta: float) -> int:
    if mean <= 0.0:
        return 0
    if theta > 1e5:
        lam = mean
    else:
        lam = rng.gammavariate(theta, mean / theta)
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


def derive_seed(base_seed: int, scenario: str, repos: int, replicate: int) -> int:
    payload = f"{base_seed}|{scenario}|{repos}|{replicate}".encode("utf-8")
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big")


def _draw_density(rng: random.Random, pool: Sequence[float]) -> float:
    return pool[int(rng.random() * len(pool))]


def simulate_covariates(empirics: PilotEmpirics, repo_count: int,
                        rng: random.Random) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    profiles = empirics.repos
    for repo_index in range(repo_count):
        profile = profiles[int(rng.random() * len(profiles))]
        effect = rng.gauss(0.0, empirics.sigma)
        for commit in profile.commits:
            densities: dict[str, float] = {}
            for kind_index, kind in enumerate(fm.KINDS):
                if commit.flags[kind_index]:
                    densities[kind] = _draw_density(rng, empirics.positive_density[kind])
                else:
                    densities[kind] = 0.0
            files_touched = 1 + int((rng.random() ** 2) * 6.0)
            touched_loc = max(10, int(profile.own_loc * (0.01 + 0.10 * rng.random())))
            row: dict[str, Any] = {
                "repo_id": str(repo_index),
                "lang_group": profile.lang_group,
                "attribution_role": "direct_agent",
                "added_own_lines": float(commit.added_own_lines),
                "files_touched": float(files_touched),
                "touched_loc": float(touched_loc),
                "_repo_effect": effect,
            }
            for kind in fm.KINDS:
                row[f"density_{kind}"] = densities[kind]
                row[f"flag_{kind}"] = 1.0 if densities[kind] > 0.0 else 0.0
            rows.append(row)
    return rows


def _simulate_outcomes(rows: Sequence[dict[str, Any]], rng: random.Random,
                       rates: dict[str, float], theta: float,
                       beta_by_outcome: dict[str, float],
                       dose_by_outcome: dict[str, str]) -> None:
    for row in rows:
        lines = float(row["added_own_lines"])
        effect = float(row["_repo_effect"])
        for kind in fm.KINDS:
            dose = float(row[dose_by_outcome[kind]])
            mean = lines * rates[kind] * math.exp(beta_by_outcome[kind] * dose + effect)
            row[f"new_gross_{kind}"] = float(nb_count(rng, mean, theta))


def common_doses(rows: Sequence[dict[str, Any]]) -> list[float]:
    return [math.log1p(sum(float(row[f"density_{kind}"]) for kind in fm.KINDS))
            for row in rows]


def run_common_replica(empirics: PilotEmpirics, repo_count: int, seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    rows = simulate_covariates(empirics, repo_count, rng)
    if len(rows) < 4:
        return {"failed": True, "reason": "too few commits"}
    doses = common_doses(rows)
    for row, dose in zip(rows, doses):
        row["dose_total"] = dose
    beta_true = float(empirics.meta["common_target_beta"])
    gap = float(empirics.meta["common_quartile_gap"])
    _simulate_outcomes(
        rows, rng, empirics.clean_rate, empirics.theta,
        {kind: beta_true for kind in fm.KINDS},
        {kind: "dose_total" for kind in fm.KINDS},
    )
    for row in rows:
        del row["dose_total"]
    try:
        fit = fm.fit_common(rows)
    except (fm.FitError, fm.SchemaError, ValueError) as exc:
        return {"failed": True, "reason": f"fit: {exc}"}
    beta = fit.coefficient("density_total")
    se = fit.se_cluster[fit.index("density_total")]
    return {
        "failed": False,
        "rejected": beta - Z_ALPHA * se > 0.0,
        "beta": beta,
        "beta_true": beta_true,
        "se": se,
        "converged": fit.converged,
        "events": fit.events,
        "n_commits": len(rows),
        "gap": gap,
    }


def run_kind_replica(empirics: PilotEmpirics, repo_count: int, seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    rows = simulate_covariates(empirics, repo_count, rng)
    if len(rows) < 4:
        return {"failed": True, "reason": "too few commits", "kinds": {}}
    for row in rows:
        for kind in fm.KINDS:
            row[f"dose_{kind}"] = math.log1p(float(row[f"density_{kind}"]))
    _simulate_outcomes(
        rows, rng, empirics.clean_rate, empirics.theta,
        {kind: math.log(TARGET_RR) for kind in fm.KINDS},
        {kind: f"dose_{kind}" for kind in fm.KINDS},
    )
    for row in rows:
        for kind in fm.KINDS:
            del row[f"dose_{kind}"]
    per_kind: dict[str, Any] = {}
    for kind in fm.KINDS:
        events = sum(float(row[f"new_gross_{kind}"]) for row in rows)
        if events <= 0.0:
            per_kind[kind] = {"failed": True, "reason": "no events"}
            continue
        try:
            fit = fm.fit_kind(rows, kind)
            contrast = fm.kind_contrast(fit, kind)
        except (fm.FitError, fm.SchemaError, ValueError) as exc:
            per_kind[kind] = {"failed": True, "reason": f"fit: {exc}"}
            continue
        se = contrast["se_cluster"]
        estimate = contrast["estimate"]
        per_kind[kind] = {
            "failed": False,
            "rejected": estimate - Z_ALPHA * se > 0.0,
            "estimate": estimate,
            "se": se,
            "converged": fit.converged,
            "events": events,
            "n_commits": len(rows),
        }
    return {"failed": False, "kinds": per_kind}


_WORKER_EMPIRICS: PilotEmpirics | None = None


def _init_worker(empirics: PilotEmpirics) -> None:
    global _WORKER_EMPIRICS
    _WORKER_EMPIRICS = empirics


def _run_task(task: tuple[str, int, int, int]) -> tuple[str, int, int, Any]:
    scenario, repo_count, replicate, base_seed = task
    if _WORKER_EMPIRICS is None:
        raise PowerError("worker empirics are not initialized")
    seed = derive_seed(base_seed, scenario, repo_count, replicate)
    if scenario == "common":
        result = run_common_replica(_WORKER_EMPIRICS, repo_count, seed)
    elif scenario == "kind":
        result = run_kind_replica(_WORKER_EMPIRICS, repo_count, seed)
    else:
        raise PowerError(f"unknown scenario {scenario!r}")
    return scenario, repo_count, replicate, result


def _aggregate_points(results: Sequence[dict[str, Any]], key: str | None = None
                      ) -> dict[str, Any]:
    valid = []
    failed = 0
    for result in results:
        if key is not None:
            if result["failed"]:
                failed += 1
                continue
            result = result["kinds"][key]
        if result["failed"]:
            failed += 1
            continue
        valid.append(result)
    total = len(results)
    if not valid:
        return {"power": None, "reps_valid": 0, "reps_total": total, "failures": failed}
    rejections = sum(1 for item in valid if item["rejected"])
    commits = sum(item["n_commits"] for item in valid) / len(valid)
    events = sum(item["events"] for item in valid) / len(valid)
    payload: dict[str, Any] = {
        "power": rejections / total,
        "reps_valid": len(valid),
        "reps_total": total,
        "failures": failed,
        "mean_commits": commits,
        "mean_events": events,
        "mean_converged_fraction": (
            sum(1 for item in valid if item["converged"]) / len(valid)
        ),
    }
    if key is None:
        payload["mean_beta"] = sum(item["beta"] for item in valid) / len(valid)
        payload["mean_beta_true"] = sum(item["beta_true"] for item in valid) / len(valid)
        payload["mean_se"] = sum(item["se"] for item in valid) / len(valid)
    else:
        payload["mean_estimate"] = sum(item["estimate"] for item in valid) / len(valid)
        payload["mean_se"] = sum(item["se"] for item in valid) / len(valid)
    return payload


def _needed(points: dict[int, dict[str, Any]], target: float,
            mean_commits: float) -> dict[str, Any]:
    grid = sorted(points)
    powers = [points[r]["power"] for r in grid]
    if any(power is None for power in powers):
        return {"status": "no_data"}
    if powers[0] >= target:
        repos = float(grid[0])
        return {"status": "ok", "repos": grid[0],
                "commits": int(math.ceil(repos * mean_commits)),
                "note": "power at smallest grid point already >= target"}
    for idx in range(1, len(grid)):
        lo_r, hi_r = grid[idx - 1], grid[idx]
        lo_p, hi_p = points[lo_r]["power"], points[hi_r]["power"]
        if lo_p < target <= hi_p:
            x0, x1 = math.log(lo_r), math.log(hi_r)
            fraction = (target - lo_p) / (hi_p - lo_p)
            repos = math.exp(x0 + fraction * (x1 - x0))
            return {
                "status": "ok",
                "repos": int(math.ceil(repos)),
                "commits": int(math.ceil(repos * mean_commits)),
                "bracket_repos": [lo_r, hi_r],
            }
    return {
        "status": "above_grid",
        "max_grid_repos": grid[-1],
        "max_grid_commits": int(math.ceil(grid[-1] * mean_commits)),
        "max_grid_power": points[grid[-1]]["power"],
    }


def run_power_sim(empirics: PilotEmpirics, *, grid: Sequence[int] | None = None,
                  kind_grid: Sequence[int] | None = None,
                  reps: int = DEFAULT_REPS, seed: int = DEFAULT_SEED,
                  scenarios: Sequence[str] = ("common", "kind"),
                  workers: int = 1) -> dict[str, Any]:
    if reps <= 0:
        raise PowerError("reps must be positive")
    empirics = attach_common_target(empirics)
    common_grid = tuple(DEFAULT_COMMON_GRID if grid is None else grid)
    kind_values = tuple(DEFAULT_KIND_GRID if kind_grid is None else kind_grid)
    if grid is not None and kind_grid is None:
        kind_values = common_grid
    for values in (common_grid, kind_values):
        if not values or any(int(r) <= 0 for r in values):
            raise PowerError("grids must contain positive repository counts")
    grids = {
        "common": tuple(sorted(set(int(r) for r in common_grid))),
        "kind": tuple(sorted(set(int(r) for r in kind_values))),
    }
    tasks = [
        (scenario, repo_count, replicate, seed)
        for scenario in scenarios
        for repo_count in grids[scenario]
        for replicate in range(reps)
    ]
    records: list[tuple[str, int, int, Any]] = []
    if workers > 1:
        context = multiprocessing.get_context("fork")
        with ProcessPoolExecutor(
            max_workers=workers, mp_context=context,
            initializer=_init_worker, initargs=(empirics,),
        ) as pool:
            records = list(pool.map(_run_task, tasks))
    else:
        _init_worker(empirics)
        records = [_run_task(task) for task in tasks]
    grouped: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for scenario, repo_count, replicate, result in records:
        del replicate
        grouped.setdefault((scenario, repo_count), []).append(result)
    output: dict[str, Any] = {
        "schema": "analysis_plan_2026-12-19",
        "seed": seed,
        "reps": reps,
        "grid_repos": {scenario: list(grids[scenario]) for scenario in scenarios},
        "target_rr": TARGET_RR,
        "target_power": TARGET_POWER,
        "alpha_one_sided": 0.025,
        "empirical": empirics.meta,
    }
    mean_commits = float(empirics.meta["mean_commits_per_repo"])
    if "common" in scenarios:
        points = {
            repo_count: _aggregate_points(grouped[("common", repo_count)])
            for repo_count in grids["common"]
        }
        output["common"] = {
            "points": {str(repo_count): point for repo_count, point in points.items()},
            "needed": _needed(points, TARGET_POWER, mean_commits),
        }
    if "kind" in scenarios:
        kind_output: dict[str, Any] = {}
        for kind in fm.KINDS:
            points = {
                repo_count: _aggregate_points(grouped[("kind", repo_count)], kind)
                for repo_count in grids["kind"]
            }
            kind_output[kind] = {
                "points": {str(repo_count): point for repo_count, point in points.items()},
                "needed": _needed(points, TARGET_POWER, mean_commits),
            }
        overall = {
            kind: entry["needed"] for kind, entry in kind_output.items()
        }
        output["kind"] = {
            "by_kind": kind_output,
            "needed": overall,
        }
    return output


def _parse_grid(text: str) -> tuple[int, ...]:
    values = [int(part.strip()) for part in text.split(",") if part.strip()]
    if not values or any(value <= 0 for value in values):
        raise argparse.ArgumentTypeError("grid must be comma-separated positive integers")
    return tuple(values)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, default=DEFAULT_EXPORT)
    parser.add_argument("--repos", type=Path, default=DEFAULT_REPOS)
    parser.add_argument("--measurements", type=Path, default=DEFAULT_MEASUREMENTS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--reps", type=int, default=DEFAULT_REPS)
    parser.add_argument("--grid", type=_parse_grid,
                        help="grid for both scenarios (defaults to separate grids)")
    parser.add_argument("--common-grid", type=_parse_grid)
    parser.add_argument("--kind-grid", type=_parse_grid)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--scenarios", default="common,kind")
    parser.add_argument("--theta", type=float)
    parser.add_argument("--sigma", type=float)
    parser.add_argument("--out", type=Path)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    scenarios = tuple(part.strip() for part in args.scenarios.split(",") if part.strip())
    unknown = [name for name in scenarios if name not in ("common", "kind")]
    if unknown:
        raise SystemExit(f"unknown scenario(s): {', '.join(unknown)}")
    empirics = load_pilot_empirics(
        args.export, args.repos, args.measurements,
        theta_override=args.theta, sigma_override=args.sigma,
    )
    workers = args.workers if args.workers > 0 else (os.cpu_count() or 1)
    common_grid = args.common_grid if args.common_grid is not None else args.grid
    kind_grid = args.kind_grid if args.kind_grid is not None else args.grid
    result = run_power_sim(
        empirics, grid=common_grid, kind_grid=kind_grid, reps=args.reps,
        seed=args.seed, scenarios=scenarios, workers=workers,
    )
    rendered = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
