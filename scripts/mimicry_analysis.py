"""Analysis engine for the frozen #004 mimicry plan on a canonical export.

Uses scripts/fit_mimicry.py for the NB2 GEE point estimates and adds
deterministic repository-bootstrap, per-language, ring, invisible, flag,
secondary-outcome and placebo calculations.  All resampling is reproducible
from the seed: bootstrap draws are generated sequentially exactly like
fit_mimicry.bootstrap_repositories; placebo permutations derive one seed per
replicate from the base seed and run the same shuffle inside every repository.
"""
from __future__ import annotations

import csv
import hashlib
import math
import multiprocessing
import random
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fit_mimicry as fm  # noqa: E402

KINDS = fm.KINDS
RINGS = fm.RINGS
OUTCOME_COLUMNS = ("new_gross", "removed", "touched_existing")
NUMERIC_BASE = ("added_own_lines", "files_touched", "touched_loc")

_BOOT_ROWS_BY_REPO: dict[str, list[dict[str, Any]]] = {}
_BOOT_REPO_IDS: list[str] = []
_BOOT_SPEC: dict[str, Any] = {}
_PLACEBO_ROWS: list[dict[str, Any]] = []
_PLACEBO_BY_REPO: dict[str, list[int]] = {}
_PLACEBO_CONTEXT_COLUMNS: list[str] = []
_PLACEBO_GAP: float = 0.0


class AnalysisError(RuntimeError):
    """Required input or estimate is unavailable."""


def load_canonical(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise AnalysisError(f"{path}: empty header")
        fm.validate_header(reader.fieldnames)
        fields = list(reader.fieldnames)
        numeric = [c for c in fm.required_columns()
                   if c not in ("repo_id", "lang_group", "attribution_role")]
        rows: list[dict[str, Any]] = []
        for raw in reader:
            row: dict[str, Any] = {
                "repo_id": fm._text(raw, "repo_id"),
                "lang_group": fm._text(raw, "lang_group"),
                "attribution_role": fm._text(raw, "attribution_role"),
            }
            for column in numeric:
                row[column] = fm._number(raw, column)
            for column in fields:
                if column not in row:
                    row[column] = raw.get(column, "")
            rows.append(row)
    if not rows:
        raise AnalysisError(f"{path}: no rows")
    return rows, fields


def model_sample(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    # DECISION 2026-12-19: the frozen plan requires touched_loc > 0, so rows
    # whose only touched files are new in the parent are excluded from the NB
    # model and reported separately (owner not confirmed).
    selected = [row for row in rows if row["touched_loc"] > 0]
    if not selected:
        raise AnalysisError("no rows with touched_loc > 0")
    if any(row["files_touched"] <= 0 for row in selected):
        raise AnalysisError("files_touched must be positive")
    return selected


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _outcome_col(outcome: str, kind: str) -> str:
    return f"{outcome}_{kind}"


def _context_col(prefix: str, kind: str) -> str:
    return f"{prefix}_{kind}"


def sparse_info(rows: Sequence[dict[str, Any]], outcome_col: str,
                context_prefix: str = "density",
                kinds: Sequence[str] = KINDS) -> dict[str, Any]:
    total_events = sum(float(row[outcome_col]) for row in rows)
    event_repos = {row["repo_id"] for row in rows if float(row[outcome_col]) > 0}
    cells: dict[str, Any] = {}
    for kind in kinds:
        selected = [row for row in rows if float(row[context_prefix + "_" + kind]) > 0]
        events = sum(float(row[outcome_col]) for row in selected)
        repos = {row["repo_id"] for row in selected if float(row[outcome_col]) > 0}
        cells[kind] = {
            "events_in_exposed": int(events),
            "repos_in_exposed": len(repos),
            "sparse": not (events >= fm.SPARSE_CELL_EVENTS
                           and len(repos) >= fm.SPARSE_CELL_REPOS),
        }
    return {
        "total_events": int(total_events),
        "event_repos": len(event_repos),
        "sparse": not (total_events >= fm.SPARSE_OUTCOME_EVENTS
                       and len(event_repos) >= fm.SPARSE_OUTCOME_REPOS),
        "cells": cells,
    }


def _resample_rows(draw: int, chosen: Sequence[int]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for copy_idx, repo_index in enumerate(chosen):
        repo_id = _BOOT_REPO_IDS[repo_index]
        for row in _BOOT_ROWS_BY_REPO[repo_id]:
            item = dict(row)
            item["repo_id"] = f"{repo_id}#{draw}_{copy_idx}"
            result.append(item)
    return result


def _fit_stat(rows: Sequence[dict[str, Any]]) -> dict[str, float]:
    spec = _BOOT_SPEC
    mode = spec["mode"]
    if mode == "common":
        exposure = spec.get("exposure", "density")
        fit = fm.fit_common(rows, exposure=exposure)
        beta = fit.coefficient(f"{exposure}_total")
        gap = spec.get("gap", 1.0)
        return {"beta": beta, "rr": math.exp(beta * gap)}
    if mode == "kind":
        exposure = spec.get("exposure", "density")
        kind = spec["kind"]
        fit = fm.fit_kind(rows, kind, exposure=exposure, outcome=spec.get("outcome", "new_gross"))
        own = fit.coefficient(f"{exposure}_{kind}")
        share = 1.0 / (len(KINDS) - 1)
        delta = own - share * sum(fit.coefficient(f"{exposure}_{other}")
                                  for other in KINDS if other != kind)
        return {"delta": delta, "rr": math.exp(delta)}
    if mode == "kind_rings":
        kind = spec["kind"]
        fit = _fit_ring_model(rows, kind, outcome=spec.get("outcome", "new_gross"))[0]
        stats: dict[str, float] = {}
        for ctx in KINDS:
            values: dict[str, float] = {}
            for ring in RINGS:
                name = f"density_{ring}_{ctx}"
                if name in fit.names:
                    values[ring] = fit.coefficient(name)
                    stats[f"coef_{ring}_{ctx}"] = values[ring]
            if "func" in values and "repo" in values:
                stats[f"func_repo_{ctx}"] = values["func"] - values["repo"]
        return stats
    if mode == "common_rings":
        fit = _fit_ring_model(rows, None, outcome="new_gross")[0]
        values = {ring: fit.coefficient(f"density_{ring}_total")
                  for ring in RINGS if f"density_{ring}_total" in fit.names}
        stats = {f"coef_{ring}": value for ring, value in values.items()}
        if "func" in values and "repo" in values:
            stats["func_repo"] = values["func"] - values["repo"]
        return stats
    if mode == "invisible":
        kind = spec["kind"]
        fit = fm.fit_kind_invisible(rows, kind, outcome=spec.get("outcome", "new_gross"))
        stats = {}
        for ctx in KINDS:
            visible = fit.coefficient(f"density_{ctx}")
            invisible = fit.coefficient(f"density_invisible_{ctx}")
            stats[f"visible_{ctx}"] = visible
            stats[f"invisible_{ctx}"] = invisible
            stats[f"diff_{ctx}"] = visible - invisible
        return stats
    if mode == "net":
        kind = spec["kind"]
        lines = sum(float(row["added_own_lines"]) for row in rows)
        new_events = sum(float(row[_outcome_col("new_gross", kind)]) for row in rows)
        removed = sum(float(row[_outcome_col("removed", kind)]) for row in rows)
        if lines <= 0:
            raise AnalysisError("no added lines")
        return {
            "rate_new": 1000.0 * new_events / lines,
            "rate_removed": 1000.0 * removed / lines,
            "rate_net": 1000.0 * (new_events - removed) / lines,
        }
    raise AnalysisError(f"unknown bootstrap mode {mode!r}")


def _boot_worker(task: tuple[int, Sequence[int]]) -> tuple[int, dict[str, float] | None]:
    draw, chosen = task
    try:
        rows = _resample_rows(draw, chosen)
        return draw, _fit_stat(rows)
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError, OverflowError,
            AnalysisError, KeyError):
        return draw, None
    except Exception:  # a worker crash must be visible as a failed replicate
        return draw, None


def _aggregate_boot(replicates: int, results: Sequence[tuple[int, dict[str, float] | None]]
                    ) -> dict[str, Any]:
    failures = sum(1 for _, stats in results if stats is None)
    values: dict[str, list[float]] = defaultdict(list)
    for _, stats in results:
        if stats is None:
            continue
        for key, value in stats.items():
            if math.isfinite(value):
                values[key].append(value)
    ci: dict[str, Any] = {}
    if failures / replicates <= 0.025:
        for key, vals in values.items():
            lo, hi = fm.percentile_ci(vals)
            ci[key] = {"lo": lo, "hi": hi, "n": len(vals)}
    else:
        ci = {"invalid": {"failures": failures, "replicates": replicates}}
    return {"replicates": replicates, "failures": failures,
            "ci": ci, "values": dict(values)}


def _run_bootstrap(rows: Sequence[dict[str, Any]], spec: dict[str, Any],
                   *, replicates: int, seed: int, workers: int) -> dict[str, Any]:
    global _BOOT_ROWS_BY_REPO, _BOOT_REPO_IDS, _BOOT_SPEC
    by_repo: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_repo[row["repo_id"]].append(row)
    repo_ids = sorted(by_repo)
    if len(repo_ids) < 2:
        raise AnalysisError("bootstrap needs at least two repositories")
    rng = random.Random(seed)
    # Generate resampling indices with the same sequential RNG stream as
    # fit_mimicry.bootstrap_repositories.
    index = {repo_id: i for i, repo_id in enumerate(repo_ids)}
    chosen_tasks: list[tuple[int, list[int]]] = []
    for draw in range(replicates):
        chosen = [index[rng.choice(repo_ids)] for _ in repo_ids]
        chosen_tasks.append((draw, chosen))
    _BOOT_ROWS_BY_REPO = dict(by_repo)
    _BOOT_REPO_IDS = repo_ids
    _BOOT_SPEC = dict(spec)
    try:
        if workers <= 1:
            results = [_boot_worker(task) for task in chosen_tasks]
        else:
            context = multiprocessing.get_context("fork")
            with context.Pool(processes=workers) as pool:
                results = pool.map(_boot_worker, chosen_tasks, chunksize=4)
        return _aggregate_boot(replicates, results)
    finally:
        _BOOT_ROWS_BY_REPO = {}
        _BOOT_REPO_IDS = []
        _BOOT_SPEC = {}


def _point_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


def _verdict_from_ci(ci: dict[str, Any] | None) -> str | None:
    if not ci or "lo" not in ci or "hi" not in ci:
        return None
    return fm.effect_verdict(ci["lo"], ci["hi"])


def _boot_estimate(rows: Sequence[dict[str, Any]], spec: dict[str, Any],
                   point: dict[str, Any], *, boot: int, seed: int,
                   workers: int) -> dict[str, Any]:
    try:
        result = _run_bootstrap(rows, spec, replicates=boot, seed=seed, workers=workers)
    except AnalysisError as exc:
        return {**point, "bootstrap": None, "bootstrap_error": str(exc)}
    values = result.pop("values")
    keys = [key for key in values if key in point]
    return {**point, "bootstrap": {"replicates": result["replicates"],
                                   "failures": result["failures"],
                                   "ci": result["ci"]},
            "_values": values}


def analyze_common(rows: Sequence[dict[str, Any]], *, boot: int, seed: int,
                   workers: int, exposure: str = "density") -> dict[str, Any]:
    try:
        fit = fm.fit_common(rows, exposure=exposure)
        effect = fm.common_effect(fit, rows, exposure=exposure)
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError, AnalysisError) as exc:
        return {"available": False, "error": _point_error(exc)}
    point = {
        "available": True, "exposure": exposure,
        "n_obs": fit.n_obs, "n_repos": fit.n_repos, "events": int(fit.events),
        "theta": fit.theta, "converged": fit.converged,
        "q1": effect["q1"], "q3": effect["q3"], "gap": effect["gap"],
        "beta": effect["beta"], "rr": effect["rr"],
        "se_model": effect["se_model"], "se_cluster": effect["se_cluster"],
    }
    gap = effect["gap"]
    result = _boot_estimate(rows, {"mode": "common", "exposure": exposure, "gap": gap},
                            point, boot=boot, seed=seed, workers=workers)
    values = result.pop("_values", {})
    boot_info = result.get("bootstrap") or {}
    ci = (boot_info.get("ci") or {}).get("rr") if isinstance(boot_info.get("ci"), dict) else None
    result["ci"] = ci
    result["verdict"] = _verdict_from_ci(ci)
    if values.get("rr"):
        result["bootstrap_p_direction"] = _bootstrap_p(values["rr"], result["rr"])
    return result


def _bootstrap_p(values: Sequence[float], observed: float) -> float:
    if not values:
        return float("nan")
    if observed >= 0:
        return sum(1 for value in values if value <= 0.0) / len(values)
    return sum(1 for value in values if value >= 0.0) / len(values)


def _zero_context_columns(rows: Sequence[dict[str, Any]], exposure: str) -> list[str]:
    return [ctx for ctx in KINDS if all(float(row[f"{exposure}_{ctx}"]) == 0 for row in rows)]


def _kind_point(rows: Sequence[dict[str, Any]], kind: str, outcome: str,
                exposure: str) -> dict[str, Any]:
    sparse = sparse_info(rows, _outcome_col(outcome, kind))
    if sparse["sparse"]:
        return {"sparse": sparse, "sparse_outcome": True}
    zero_columns = _zero_context_columns(rows, exposure)
    if zero_columns:
        return {
            "sparse": sparse, "available": False,
            "error": "нулевые колонки контекста: " + ", ".join(
                f"{exposure}_{ctx}" for ctx in zero_columns
            ) + " (модель плана с тремя видами контекста неразрешима)",
        }
    try:
        fit = fm.fit_kind(rows, kind, exposure=exposure, outcome=outcome)
        contrast = fm.kind_contrast(fit, kind, exposure=exposure)
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError, AnalysisError) as exc:
        return {"sparse": sparse, "available": False, "error": _point_error(exc)}
    betas = {ctx: fit.coefficient(f"{exposure}_{ctx}") for ctx in KINDS}
    return {
        "sparse": sparse,
        "sparse_outcome": False,
        "available": True,
        "n_obs": fit.n_obs, "n_repos": fit.n_repos, "events": int(fit.events),
        "theta": fit.theta, "converged": fit.converged,
        "beta": betas, "delta": contrast["estimate"],
        "rr": contrast["rr_diag_vs_off"],
        "se_model": contrast["se_model"], "se_cluster": contrast["se_cluster"],
        "verdict_eligible": not any(cell["sparse"] for cell in sparse["cells"].values()),
    }


def analyze_kinds(rows: Sequence[dict[str, Any]], *, boot: int, seed: int,
                  workers: int, outcome: str = "new_gross",
                  exposure: str = "density") -> dict[str, Any]:
    output: dict[str, Any] = {}
    for kind in KINDS:
        point = _kind_point(rows, kind, outcome, exposure)
        if not point.get("available") or point.get("sparse_outcome"):
            if point.get("available") is False:
                point["bootstrap"] = None
            output[kind] = point
            continue
        boot_spec = {"mode": "kind", "kind": kind, "outcome": outcome, "exposure": exposure}
        result = _boot_estimate(rows, boot_spec, point, boot=boot, seed=seed, workers=workers)
        values = result.pop("_values", {})
        boot_info = result.get("bootstrap") or {}
        ci = (boot_info.get("ci") or {}).get("rr") if isinstance(boot_info.get("ci"), dict) else None
        result["ci"] = ci
        if result.get("verdict_eligible"):
            result["verdict"] = _verdict_from_ci(ci)
        else:
            result["verdict"] = None
        if values.get("delta"):
            result["bootstrap_p_direction"] = _bootstrap_p(values["delta"], result["delta"])
        output[kind] = result
    return output


# DECISION 2026-12-19: bootstrap p is directional (share of replicates on the
# other side of zero from the observed sign), as the plan wording allows; the
# three prespecified kind contrasts use Holm with m=3 and a missing p treated
# as 1 (owner not confirmed).
def holm_adjust(pvalues: dict[str, float | None], *, m: int | None = None) -> dict[str, float | None]:
    """Holm adjusted p-values; missing hypotheses count as p=1 (m=3 default)."""
    total = m if m is not None else len(pvalues)
    present = {k: (1.0 if v is None or not math.isfinite(v) else float(v))
               for k, v in pvalues.items()}
    if m is None:
        present = {k: v for k, v in present.items() if pvalues.get(k) is not None and math.isfinite(pvalues[k])}
        total = len(present)
    ordered = sorted(present.items(), key=lambda item: item[1])
    adjusted: dict[str, float | None] = {k: None for k in pvalues}
    running = 0.0
    for rank, (key, pval) in enumerate(ordered):
        candidate = min(1.0, max(0.0, (total - rank) * pval))
        running = max(running, candidate)
        if pvalues.get(key) is None or not math.isfinite(pvalues[key]):
            adjusted[key] = None
        else:
            adjusted[key] = min(1.0, running)
    return adjusted


def analyze_secondary(rows: Sequence[dict[str, Any]], *, boot: int, seed: int,
                      workers: int) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for outcome in ("touched_existing", "removed"):
        output[outcome] = analyze_kinds(rows, boot=boot, seed=seed, workers=workers,
                                        outcome=outcome, exposure="density")
    return output


def _fit_ring_model(rows: Sequence[dict[str, Any]], kind: str | None,
                    *, outcome: str = "new_gross"):
    """Fit the ring model, dropping only structurally all-zero columns.

    The frozen plan defines the nearest dep_cycle ring as the same file, which
    makes density_file_dep_cycle identically zero.  A zero design column does
    not change estimates of the remaining coefficients; it is reported as
    unidentified instead of making the whole model fail with a singular matrix.
    DECISION 2026-12-19: drop only all-zero ring columns for fitting (owner not
    confirmed); no nonzero column is removed or replaced.
    """
    if kind is None:
        feature_names = [f"density_{ring}_total" for ring in RINGS]
        outcome_cols = [_outcome_col("new_gross", k) for k in KINDS]
    else:
        feature_names = [f"density_{ring}_{ctx}" for ctx in KINDS for ring in RINGS]
        outcome_cols = [_outcome_col(outcome, kind)]
    specs = []
    dropped: list[str] = []
    for name, columns in fm._feature_specs(KINDS, feature_names):
        active = any(float(row[column]) > 0 for row in rows for column in columns)
        if active:
            specs.append((name, columns))
        else:
            dropped.append(name)
    y, x, names, offset, repos = fm._build_design(
        rows, outcome_cols, specs, include_covariates=True)
    fit = fm.fit_nb_mixed(y, x, names, offset, repos)
    return fit, dropped


def _common_rings_point(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    try:
        fit, dropped = _fit_ring_model(rows, None)
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError) as exc:
        return {"available": False, "error": _point_error(exc)}
    coefs: dict[str, float | None] = {}
    for ring in RINGS:
        name = f"density_{ring}_total"
        coefs[ring] = fit.coefficient(name) if name in fit.names else None
    contrast = None
    if coefs["func"] is not None and coefs["repo"] is not None:
        contrast = coefs["func"] - coefs["repo"]
    return {"available": True, "n_obs": fit.n_obs, "n_repos": fit.n_repos,
            "theta": fit.theta, "converged": fit.converged,
            "dropped_zero_columns": dropped, "coef": coefs, "func_repo": contrast}


def analyze_rings(rows: Sequence[dict[str, Any]], *, boot: int, seed: int,
                  workers: int) -> dict[str, Any]:
    common = _common_rings_point(rows)
    if common.get("available"):
        result = _boot_estimate(rows, {"mode": "common_rings"}, common,
                                boot=boot, seed=seed, workers=workers)
        values = result.pop("_values", {})
        _attach_boot_ci(result, values, keys=["func_repo"] + [f"coef_{r}" for r in RINGS])
        common = result
    kinds_out: dict[str, Any] = {}
    for kind in KINDS:
        point = _kind_rings_point(rows, kind)
        if not point.get("available"):
            kinds_out[kind] = point
            continue
        result = _boot_estimate(rows, {"mode": "kind_rings", "kind": kind}, point,
                                boot=boot, seed=seed, workers=workers)
        values = result.pop("_values", {})
        keys = [f"func_repo_{ctx}" for ctx in KINDS]
        keys += [f"coef_{ring}_{ctx}" for ctx in KINDS for ring in RINGS]
        _attach_boot_ci(result, values, keys=keys)
        kinds_out[kind] = result
    return {"common": common, "kinds": kinds_out}


def _kind_rings_point(rows: Sequence[dict[str, Any]], kind: str) -> dict[str, Any]:
    sparse = sparse_info(rows, _outcome_col("new_gross", kind))
    if sparse["sparse"]:
        return {"sparse": sparse, "sparse_outcome": True}
    try:
        fit, dropped = _fit_ring_model(rows, kind)
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError) as exc:
        return {"sparse": sparse, "available": False, "error": _point_error(exc)}
    coef: dict[str, dict[str, float | None]] = {}
    for ctx in KINDS:
        coef[ctx] = {}
        for ring in RINGS:
            name = f"density_{ring}_{ctx}"
            coef[ctx][ring] = fit.coefficient(name) if name in fit.names else None
    contrasts = {ctx: (coef[ctx]["func"] - coef[ctx]["repo"]
                       if coef[ctx]["func"] is not None and coef[ctx]["repo"] is not None
                       else None)
                 for ctx in KINDS}
    return {"sparse": sparse, "available": True, "n_obs": fit.n_obs,
            "n_repos": fit.n_repos, "theta": fit.theta, "converged": fit.converged,
            "dropped_zero_columns": dropped, "coef": coef, "func_repo": contrasts}


def _attach_boot_ci(result: dict[str, Any], values: dict[str, list[float]],
                    *, keys: Sequence[str]) -> None:
    boot_info = result.get("bootstrap") or {}
    ci_all = boot_info.get("ci") if isinstance(boot_info.get("ci"), dict) else {}
    result["ci"] = {key: ci_all.get(key) for key in keys if ci_all.get(key)}
    result["bootstrap"] = boot_info


def analyze_invisible(rows: Sequence[dict[str, Any]], *, boot: int, seed: int,
                      workers: int) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for kind in KINDS:
        sparse = sparse_info(rows, _outcome_col("new_gross", kind))
        if sparse["sparse"]:
            output[kind] = {"sparse": sparse, "sparse_outcome": True}
            continue
        try:
            fit = fm.fit_kind_invisible(rows, kind)
            visible = {ctx: fit.coefficient(f"density_{ctx}") for ctx in KINDS}
            invisible = {ctx: fit.coefficient(f"density_invisible_{ctx}") for ctx in KINDS}
            point = {
                "sparse": sparse, "available": True, "n_obs": fit.n_obs,
                "n_repos": fit.n_repos, "theta": fit.theta, "converged": fit.converged,
                "visible": visible, "invisible": invisible,
                "diff": {ctx: visible[ctx] - invisible[ctx] for ctx in KINDS},
            }
        except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError) as exc:
            output[kind] = {"sparse": sparse, "available": False, "error": _point_error(exc)}
            continue
        result = _boot_estimate(rows, {"mode": "invisible", "kind": kind}, point,
                                boot=boot, seed=seed, workers=workers)
        values = result.pop("_values", {})
        keys = [f"visible_{ctx}" for ctx in KINDS] + [f"invisible_{ctx}" for ctx in KINDS]
        keys += [f"diff_{ctx}" for ctx in KINDS]
        _attach_boot_ci(result, values, keys=keys)
        ci = result.get("ci", {})
        own_diff = ci.get(f"diff_{kind}")
        result["local_condition_met"] = bool(own_diff and own_diff["lo"] > 0.0)
        output[kind] = result
    return output


def analyze_net(rows: Sequence[dict[str, Any]], *, boot: int, seed: int,
                workers: int) -> dict[str, Any]:
    lines = sum(float(row["added_own_lines"]) for row in rows)
    output: dict[str, Any] = {}
    for kind in KINDS:
        new_events = sum(float(row[_outcome_col("new_gross", kind)]) for row in rows)
        removed = sum(float(row[_outcome_col("removed", kind)]) for row in rows)
        point = {
            "available": True, "defined": kind != "dep_cycle",
            "rate_new": 1000.0 * new_events / lines if lines else float("nan"),
            "rate_removed": 1000.0 * removed / lines if lines else float("nan"),
            "rate_net": 1000.0 * (new_events - removed) / lines if lines else float("nan"),
            "events_new": int(new_events), "events_removed": int(removed),
        }
        if kind == "dep_cycle":
            result = _boot_estimate(rows, {"mode": "net", "kind": kind}, point,
                                    boot=boot, seed=seed, workers=workers)
            values = result.pop("_values", {})
            _attach_boot_ci(result, values, keys=["rate_new", "rate_net"])
            output[kind] = result
            continue
        result = _boot_estimate(rows, {"mode": "net", "kind": kind}, point,
                                boot=boot, seed=seed, workers=workers)
        values = result.pop("_values", {})
        _attach_boot_ci(result, values, keys=["rate_new", "rate_removed", "rate_net"])
        output[kind] = result
    return output


# DECISION 2026-12-19: each placebo replicate derives its own RNG seed from the
# base seed so parallel scheduling cannot change permutations; the frozen seed
# 20261220 remains the base (owner not confirmed).
def _placebo_seed(base_seed: int, replicate: int) -> int:
    payload = f"{base_seed}|placebo|{replicate}".encode("utf-8")
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big")


def _placebo_rows(replicate: int, base_seed: int) -> list[dict[str, Any]]:
    rows = [dict(row) for row in _PLACEBO_ROWS]
    rng = random.Random(_placebo_seed(base_seed, replicate))
    for repo_id in sorted(_PLACEBO_BY_REPO):
        indices = _PLACEBO_BY_REPO[repo_id]
        order = list(indices)
        rng.shuffle(order)
        for target, source in zip(indices, order):
            for column in _PLACEBO_CONTEXT_COLUMNS:
                rows[target][column] = _PLACEBO_ROWS[source][column]
    return rows


def _placebo_worker(task: tuple[int, int]) -> dict[str, float | None]:
    replicate, base_seed = task
    rows = _placebo_rows(replicate, base_seed)
    result: dict[str, float | None] = {}
    try:
        fit = fm.fit_common(rows)
        beta = fit.coefficient("density_total")
        result["common_rr"] = math.exp(beta * _PLACEBO_GAP)
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError):
        result["common_rr"] = None
    for kind in KINDS:
        try:
            fit = fm.fit_kind(rows, kind)
            own = fit.coefficient(f"density_{kind}")
            share = 1.0 / (len(KINDS) - 1)
            delta = own - share * sum(fit.coefficient(f"density_{other}")
                                      for other in KINDS if other != kind)
            result[f"kind_{kind}_rr"] = math.exp(delta)
        except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError):
            result[f"kind_{kind}_rr"] = None
    return result


def _context_columns(rows: Sequence[dict[str, Any]]) -> list[str]:
    prefixes = ("density_",)
    return sorted({key for key in rows[0] if key.startswith(prefixes)})


def analyze_placebo(rows: Sequence[dict[str, Any]], *, gap: float, replicates: int,
                    seed: int, workers: int, observed: dict[str, float]) -> dict[str, Any]:
    global _PLACEBO_ROWS, _PLACEBO_BY_REPO, _PLACEBO_CONTEXT_COLUMNS, _PLACEBO_GAP
    _PLACEBO_ROWS = [dict(row) for row in rows]
    _PLACEBO_BY_REPO = defaultdict(list)
    for index, row in enumerate(rows):
        _PLACEBO_BY_REPO[row["repo_id"]].append(index)
    _PLACEBO_CONTEXT_COLUMNS = _context_columns(rows)
    _PLACEBO_GAP = gap
    tasks = [(replicate, seed) for replicate in range(replicates)]
    try:
        if workers <= 1:
            results = [_placebo_worker(task) for task in tasks]
        else:
            context = multiprocessing.get_context("fork")
            with context.Pool(processes=workers) as pool:
                results = pool.map(_placebo_worker, tasks, chunksize=2)
    finally:
        _PLACEBO_ROWS = []
        _PLACEBO_BY_REPO = {}
        _PLACEBO_CONTEXT_COLUMNS = []
    output: dict[str, Any] = {"replicates": replicates, "seed": seed}
    keys = ["common_rr"] + [f"kind_{kind}_rr" for kind in KINDS]
    for key in keys:
        values = [float(item[key]) for item in results if item.get(key) is not None]
        failures = replicates - len(values)
        if not values:
            output[key] = {"observed": observed.get(key), "failures": failures,
                           "valid": 0, "passed": False, "reason": "no valid permutations"}
            continue
        lo, hi = fm.percentile_ci(values)
        median = statistics.median(values)
        observed_value = observed.get(key)
        passed = None
        if observed_value is not None:
            median_ok = 0.90 <= median <= 1.10
            outside = observed_value < lo or observed_value > hi
            passed = bool(median_ok and outside)
            reason = "passed" if passed else (
                "median outside [0.90,1.10]" if not median_ok else "observed inside central 95%")
        else:
            reason = "observed unavailable"
        output[key] = {
            "observed": observed_value, "median": median, "lo": lo, "hi": hi,
            "failures": failures, "valid": len(values), "passed": passed,
            "reason": reason,
        }
    output["permuted_columns"] = sorted({key for key in rows[0] if key.startswith("density_")})
    return output


def old_pilot_contrast(pilot_export: Path) -> dict[str, Any]:
    with pilot_export.open(encoding="utf-8", newline="") as fh:
        rows = [row for row in csv.DictReader(fh)
                if row["attribution_role"] == "direct_agent"]
    contexts = ("swallowed_error", "deep_if", "dep_cycle")
    outcomes = ("new_swallowed", "new_deep_if", "new_cycle_imports")
    matrix = {}
    for ctx in contexts:
        matrix[ctx] = {}
        for outcome in outcomes:
            sub = [{"added_own_lines": float(row["added_own_lines"]),
                    "local": int(row[f"local_{ctx}"] == "1"),
                    "value": float(row[outcome])} for row in rows]
            dirty = [r for r in sub if r["local"] == 1]
            clean = [r for r in sub if r["local"] == 0]
            def rate(items: list[dict[str, float]]) -> float | None:
                lines = sum(r["added_own_lines"] for r in items)
                return 1000.0 * sum(r["value"] for r in items) / lines if lines else None
            d_rate, c_rate = rate(dirty), rate(clean)
            matrix[ctx][outcome] = {
                "dirty_rate": d_rate, "clean_rate": c_rate,
                "ratio": (d_rate / c_rate) if d_rate is not None and c_rate else None,
                "dirty_rows": len(dirty), "clean_rows": len(clean),
            }
    medians = {}
    for ctx in contexts:
        dirty = [float(row["added_own_lines"]) for row in rows if row[f"local_{ctx}"] == "1"]
        clean = [float(row["added_own_lines"]) for row in rows if row[f"local_{ctx}"] == "0"]
        medians[ctx] = {
            "dirty": statistics.median(dirty) if dirty else None,
            "clean": statistics.median(clean) if clean else None,
        }
    return {"rows": len(rows), "matrix": matrix, "median_lines": medians}


def wave1_old_new_ratio(wave1_export: Path) -> dict[str, Any]:
    with wave1_export.open(encoding="utf-8", newline="") as fh:
        rows = [row for row in csv.DictReader(fh)
                if row["attribution_role"] == "direct_agent"]
    contexts = ("swallowed_error", "deep_if", "dep_cycle")
    old_outcomes = {"swallowed_error": "new_swallowed", "deep_if": "new_deep_if",
                    "dep_cycle": "new_cycle_imports"}
    new_outcomes = {"swallowed_error": "new_gross_swallowed", "deep_if": "new_gross_deep_if",
                    "dep_cycle": "scc_new"}
    matrix = {}
    for ctx in contexts:
        matrix[ctx] = {}
        for outcome in contexts:
            def ratio_for(outcome_col: str) -> float | None:
                def rate(subset: list[dict[str, str]]) -> float | None:
                    lines = sum(float(r["added_own_lines"]) for r in subset)
                    if lines <= 0:
                        return None
                    return 1000.0 * sum(float(r[outcome_col]) for r in subset) / lines
                dirty = rate([r for r in rows if int(r[f"local_{ctx}"]) == 1])
                clean = rate([r for r in rows if int(r[f"local_{ctx}"]) == 0])
                if dirty is None or clean is None or clean == 0:
                    return None
                return dirty / clean
            matrix[ctx][outcome] = {
                "old_ratio": ratio_for(old_outcomes[outcome]),
                "new_ratio": ratio_for(new_outcomes[outcome]),
            }
    return {"rows": len(rows), "matrix": matrix}
