"""Within-repository and Mundlak estimates for #018.

Primary estimator is a conditional Poisson model with repository fixed effects
(likelihood conditioned on each repository's total events), with the same
offset, covariates, log1p dose and contrasts as the #004 plan.  Mundlak's check
uses the #004 marginal NB2 GEE with within-repository deviations and repository
means; its deviation coefficient is the within effect and the mean coefficient
the between-repository effect.  CIs are percentile repository bootstraps and
the placebo permutes context vectors within each repository.  All decisions
are registered in docs/research/analysis_plan.md, section "Отступления".
"""
from __future__ import annotations

import csv
import hashlib
import math
import multiprocessing
import random
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fit_mimicry as fm  # noqa: E402
import mimicry_analysis as ma  # noqa: E402

KINDS = fm.KINDS
BOOTSTRAP_SEED = fm.BOOTSTRAP_SEED
PLACEBO_SEED = fm.PERMUTATION_SEED
LANGUAGES = ("cpp", "python", "ts_js", "go", "java")
EDIT_COLUMNS = (
    "repo_id", "sha",
    "new_occurrences_swallowed_error", "new_occurrences_deep_if",
    "edited_in_place_swallowed_error", "edited_in_place_deep_if",
)


class AnalysisError(RuntimeError):
    """Required #018 input or analysis output is unavailable."""


@dataclass(frozen=True)
class ConditionalPoissonFit:
    names: tuple[str, ...]
    beta: tuple[float, ...]
    converged: bool
    iterations: int
    loglik: float
    n_obs: int
    n_effective_repos: int
    events: float

    def coefficient(self, name: str) -> float:
        try:
            return self.beta[self.names.index(name)]
        except ValueError as exc:
            raise fm.FitError(f"unknown coefficient {name!r}") from exc


def _prepare_groups(y: Sequence[float], x: Sequence[Sequence[float]],
                    offset: Sequence[float], repos: Sequence[str]
                    ) -> list[tuple[list[float], list[list[float]], list[float]]]:
    grouped: dict[str, list[int]] = defaultdict(list)
    for index, repo in enumerate(repos):
        grouped[repo].append(index)
    groups = []
    for repo in sorted(grouped):
        indices = grouped[repo]
        groups.append((
            [float(y[i]) for i in indices],
            [x[i] for i in indices],
            [float(offset[i]) for i in indices],
        ))
    return groups


def _cond_derivatives(groups, beta: Sequence[float]):
    p = len(beta)
    grad = [0.0] * p
    info = [[0.0] * p for _ in range(p)]
    loglik = 0.0
    for ys, xs, offs in groups:
        total = sum(ys)
        if total <= 0.0:
            continue
        etas = [
            offs[k] + sum(row[j] * beta[j] for j in range(p))
            for k, row in enumerate(xs)
        ]
        top = max(etas)
        exps = [math.exp(value - top) for value in etas]
        denom = sum(exps)
        probs = [value / denom for value in exps]
        loglik += (
            sum(ys[k] * etas[k] for k in range(len(ys)))
            - total * (top + math.log(denom))
        )
        mu = [0.0] * p
        second = [[0.0] * p for _ in range(p)]
        for k, row in enumerate(xs):
            prob = probs[k]
            residual = ys[k] - total * prob
            if residual != 0.0:
                for j in range(p):
                    if row[j] != 0.0:
                        grad[j] += residual * row[j]
            if prob == 0.0:
                continue
            for j in range(p):
                xj = row[j]
                if xj == 0.0:
                    continue
                weighted = prob * xj
                mu[j] += weighted
                mrow = second[j]
                for l in range(p):
                    if row[l] != 0.0:
                        mrow[l] += weighted * row[l]
        for j in range(p):
            sj = second[j]
            mj = mu[j]
            irow = info[j]
            for l in range(p):
                irow[l] += total * (sj[l] - mj * mu[l])
    return loglik, grad, info


def _cond_loglik(groups, beta: Sequence[float]) -> float:
    p = len(beta)
    loglik = 0.0
    for ys, xs, offs in groups:
        total = sum(ys)
        if total <= 0.0:
            continue
        etas = [
            offs[k] + sum(row[j] * beta[j] for j in range(p))
            for k, row in enumerate(xs)
        ]
        top = max(etas)
        denom = sum(math.exp(value - top) for value in etas)
        loglik += (
            sum(ys[k] * etas[k] for k in range(len(ys)))
            - total * (top + math.log(denom))
        )
    return loglik


def fit_conditional_poisson_design(y: Sequence[float], x: Sequence[Sequence[float]],
                                   names: Sequence[str], offset: Sequence[float],
                                   repos: Sequence[str], *,
                                   max_iter: int = 50) -> ConditionalPoissonFit:
    """Fit conditional Poisson with repository fixed effects by Newton-Raphson."""
    if not y or len(y) != len(x) or len(y) != len(offset) or len(y) != len(repos):
        raise fm.FitError("conditional Poisson input lengths differ or are empty")
    if any(value < 0 for value in y):
        raise fm.FitError("conditional Poisson counts must be non-negative")
    if sum(y) <= 0:
        raise fm.FitError("outcome has no events")
    if any(not math.isfinite(value) for value in offset):
        raise fm.FitError("offset is invalid")
    p = len(names)
    if p == 0 or any(len(row) != p for row in x):
        raise fm.FitError("conditional Poisson design does not match names")
    groups = _prepare_groups(y, x, offset, repos)
    effective_repos = sum(1 for ys, _, _ in groups if sum(ys) > 0.0)
    if effective_repos == 0:
        raise fm.FitError("no repository has events")
    beta = [0.0] * p
    loglik, grad, info = _cond_derivatives(groups, beta)
    converged = False
    iterations = 0
    for iterations in range(1, max_iter + 1):
        delta = fm._solve_linear(info, grad)
        if any(not math.isfinite(value) or abs(value) > 1e6 for value in delta):
            raise fm.FitError("conditional Poisson diverged")
        candidate = [beta[j] + delta[j] for j in range(p)]
        if any(abs(value) > 50.0 for value in candidate):
            raise fm.FitError("conditional Poisson separated or diverged")
        new_loglik, new_grad, new_info = _cond_derivatives(groups, candidate)
        step = 1.0
        while new_loglik + 1e-10 < loglik and step > 1e-8:
            step *= 0.5
            candidate = [beta[j] + step * delta[j] for j in range(p)]
            new_loglik = _cond_loglik(groups, candidate)
        if new_loglik + 1e-10 < loglik:
            raise fm.FitError("conditional Poisson line search failed")
        max_step = max(abs(candidate[j] - beta[j]) for j in range(p))
        beta = candidate
        loglik = new_loglik
        grad = new_grad
        info = new_info
        if step < 1.0:
            _, grad, info = _cond_derivatives(groups, beta)
        if max_step < 1e-8 or max(abs(value) for value in grad) < 1e-9:
            converged = True
            break
    if not converged:
        raise fm.FitError("conditional Poisson did not converge")
    return ConditionalPoissonFit(
        names=tuple(names), beta=tuple(beta), converged=converged,
        iterations=iterations, loglik=loglik, n_obs=len(y),
        n_effective_repos=effective_repos, events=float(sum(y)),
    )


def _feature_specs(kind: str | None,
                   kinds: Sequence[str] = KINDS) -> list[tuple[str, tuple[str, ...]]]:
    if kind is None:
        return [("density_total", tuple(f"density_{k}" for k in kinds))]
    return [(f"density_{k}", (f"density_{k}",)) for k in kinds]


def _outcome_cols(kind: str | None,
                  kinds: Sequence[str] = KINDS) -> list[str]:
    if kind is None:
        return [f"new_gross_{k}" for k in kinds]
    return [f"new_gross_{kind}"]


def _base_design(rows: Sequence[dict[str, Any]], kind: str | None,
                 kinds: Sequence[str] = KINDS):
    if kind is not None and kind not in kinds:
        raise AnalysisError(f"outcome kind {kind!r} is not in kinds {tuple(kinds)!r}")
    return fm._build_design(
        rows, _outcome_cols(kind, kinds), _feature_specs(kind, kinds),
        include_covariates=True,
    )


def build_fe_design(rows: Sequence[dict[str, Any]], kind: str | None,
                    kinds: Sequence[str] = KINDS):
    y, x, names, offset, repos = _base_design(rows, kind, kinds)
    if not names or names[0] != "intercept":
        raise AnalysisError("design builder did not produce an intercept")
    return y, [row[1:] for row in x], tuple(names[1:]), offset, repos


def build_mundlak_design(rows: Sequence[dict[str, Any]], kind: str | None,
                         kinds: Sequence[str] = KINDS):
    y, x, names, offset, repos = _base_design(rows, kind, kinds)
    n_features = 1 if kind is None else len(kinds)
    grouped: dict[str, list[int]] = defaultdict(list)
    for index, repo in enumerate(repos):
        grouped[repo].append(index)
    means = {}
    for j in range(1, 1 + n_features):
        means[j] = {
            repo: sum(x[i][j] for i in indices) / len(indices)
            for repo, indices in grouped.items()
        }
    transformed = []
    for index, row in enumerate(x):
        new_row = [row[0]]
        repo = repos[index]
        for j in range(1, 1 + n_features):
            mean = means[j][repo]
            new_row.append(row[j] - mean)
            new_row.append(mean)
        new_row.extend(row[1 + n_features:])
        transformed.append(new_row)
    new_names = ["intercept"]
    for j in range(1, 1 + n_features):
        new_names.extend([f"{names[j]}_within", f"{names[j]}_between"])
    new_names.extend(names[1 + n_features:])
    return y, transformed, tuple(new_names), offset, repos


def _fe_stats(fit, kind: str | None, gap: float,
              kinds: Sequence[str] = KINDS) -> dict[str, float]:
    if kind is None:
        beta = fit.coefficient("density_total")
        return {"beta": beta, "rr": math.exp(beta * gap)}
    if len(kinds) < 2:
        raise AnalysisError("kind contrast needs at least two kinds")
    betas = {ctx: fit.coefficient(f"density_{ctx}") for ctx in kinds}
    delta = betas[kind] - sum(betas[ctx] for ctx in kinds if ctx != kind) / (len(kinds) - 1)
    stats = {f"beta_{ctx}": betas[ctx] for ctx in kinds}
    stats.update({"delta": delta, "rr": math.exp(delta)})
    return stats


def _mundlak_stats(fit, kind: str | None, gap: float,
                   kinds: Sequence[str] = KINDS) -> dict[str, float]:
    if kind is None:
        within = fit.coefficient("density_total_within")
        between = fit.coefficient("density_total_between")
        return {
            "beta_within": within, "rr_within": math.exp(within * gap),
            "beta_between": between, "rr_between": math.exp(between * gap),
        }
    if len(kinds) < 2:
        raise AnalysisError("kind contrast needs at least two kinds")
    within = {ctx: fit.coefficient(f"density_{ctx}_within") for ctx in kinds}
    between = {ctx: fit.coefficient(f"density_{ctx}_between") for ctx in kinds}
    share = len(kinds) - 1
    delta_within = within[kind] - sum(within[c] for c in kinds if c != kind) / share
    delta_between = between[kind] - sum(between[c] for c in kinds if c != kind) / share
    stats = {f"beta_within_{ctx}": within[ctx] for ctx in kinds}
    stats.update({f"beta_between_{ctx}": between[ctx] for ctx in kinds})
    stats.update({
        "delta_within": delta_within, "rr_within": math.exp(delta_within),
        "delta_between": delta_between, "rr_between": math.exp(delta_between),
    })
    return stats


def _percentile_ci(values: Sequence[float]) -> dict[str, float]:
    lo, hi = fm.percentile_ci(values)
    return {"lo": lo, "hi": hi, "n": len(values)}


def _aggregate_boot(replicates: int, results) -> dict[str, Any]:
    failures = sum(1 for _, stats in results if stats is None)
    values: dict[str, list[float]] = defaultdict(list)
    for _, stats in results:
        if stats is None:
            continue
        for key, value in stats.items():
            if math.isfinite(value):
                values[key].append(value)
    if failures / replicates <= 0.025:
        ci = {key: _percentile_ci(vals) for key, vals in values.items()}
    else:
        ci = {"invalid": {"failures": failures, "replicates": replicates}}
    return {"replicates": replicates, "failures": failures,
            "ci": ci, "values": dict(values)}


_BOOT_BLOCKS: list[tuple[str, list[float], list[list[float]], list[float]]] = []
_BOOT_CONFIG: dict[str, Any] = {}


def _make_blocks(y, x, offset, repos):
    grouped: dict[str, list[int]] = defaultdict(list)
    for index, repo in enumerate(repos):
        grouped[repo].append(index)
    blocks = []
    for repo in sorted(grouped):
        indices = grouped[repo]
        blocks.append((
            repo,
            [float(y[i]) for i in indices],
            [x[i] for i in indices],
            [float(offset[i]) for i in indices],
        ))
    return blocks


def _resample_blocks(draw: int, chosen: Sequence[int]):
    ys: list[float] = []
    xs: list[list[float]] = []
    offs: list[float] = []
    reps: list[str] = []
    for copy_idx, block_idx in enumerate(chosen):
        repo_id, by, bx, bo = _BOOT_BLOCKS[block_idx]
        new_id = f"{repo_id}#{draw}_{copy_idx}"
        ys.extend(by)
        xs.extend(bx)
        offs.extend(bo)
        reps.extend([new_id] * len(by))
    return ys, xs, offs, reps


def _boot_worker(task: tuple[int, Sequence[int]]):
    draw, chosen = task
    cfg = _BOOT_CONFIG
    try:
        ys, xs, offs, reps = _resample_blocks(draw, chosen)
        if cfg["fit"] == "fe":
            fit = fit_conditional_poisson_design(ys, xs, cfg["names"], offs, reps)
            return draw, _fe_stats(fit, cfg["kind"], cfg["gap"], cfg["kinds"])
        if cfg["fit"] == "mundlak":
            fit = fm.fit_nb_mixed(ys, xs, cfg["names"], offs, reps)
            return draw, _mundlak_stats(fit, cfg["kind"], cfg["gap"], cfg["kinds"])
        raise AnalysisError(f"unknown bootstrap fit {cfg['fit']!r}")
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError,
            OverflowError, AnalysisError, KeyError):
        return draw, None
    except Exception:
        return draw, None


def bootstrap_design(design, *, fit: str, kind: str | None, gap: float,
                     replicates: int, seed: int, workers: int,
                     kinds: Sequence[str] = KINDS) -> dict[str, Any]:
    global _BOOT_BLOCKS, _BOOT_CONFIG
    if replicates <= 0:
        raise AnalysisError("bootstrap replicates must be positive")
    y, x, names, offset, repos = design
    blocks = _make_blocks(y, x, offset, repos)
    if len(blocks) < 2:
        raise AnalysisError("bootstrap needs at least two repositories")
    index = list(range(len(blocks)))
    rng = random.Random(seed)
    tasks = [
        (draw, [rng.choice(index) for _ in blocks])
        for draw in range(replicates)
    ]
    _BOOT_BLOCKS = blocks
    _BOOT_CONFIG = {"fit": fit, "kind": kind, "gap": gap, "names": names,
                    "kinds": tuple(kinds)}
    try:
        if workers <= 1:
            results = [_boot_worker(task) for task in tasks]
        else:
            context = multiprocessing.get_context("fork")
            with context.Pool(processes=workers) as pool:
                results = pool.map(_boot_worker, tasks, chunksize=4)
        return _aggregate_boot(replicates, results)
    finally:
        _BOOT_BLOCKS = []
        _BOOT_CONFIG = {}


def _verdict(ci: dict[str, Any] | None) -> str | None:
    if not ci or "lo" not in ci or "hi" not in ci:
        return None
    return fm.effect_verdict(ci["lo"], ci["hi"])


def _attach_boot(result: dict[str, Any], boot: dict[str, Any],
                 observed_delta: float | None, *, sparse: dict[str, Any] | None) -> None:
    values = boot.pop("values", {})
    result["bootstrap"] = boot
    ci = boot.get("ci", {})
    if isinstance(ci, dict) and "invalid" in ci:
        result["ci"] = None
    else:
        result["ci"] = ci.get("rr")
    eligible = True
    if sparse is not None:
        eligible = not any(cell["sparse"] for cell in sparse["cells"].values())
    result["verdict_eligible"] = eligible
    result["verdict"] = _verdict(result["ci"]) if eligible else None
    if observed_delta is not None and values.get("delta"):
        result["bootstrap_p_direction"] = ma._bootstrap_p(values["delta"], observed_delta)
    if isinstance(ci, dict) and "invalid" not in ci:
        for key, value in ci.items():
            result.setdefault("ci_all", {})[key] = value


def analyze_fe_common(rows, *, gap: float, boot: int, seed: int, workers: int,
                      kinds: Sequence[str] = KINDS) -> dict[str, Any]:
    try:
        design = build_fe_design(rows, None, kinds)
        y, x, names, offset, repos = design
        fit = fit_conditional_poisson_design(y, x, names, offset, repos)
        stats = _fe_stats(fit, None, gap, kinds)
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError, AnalysisError) as exc:
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}
    result = {
        "available": True, "n_obs": fit.n_obs, "n_repos": len(set(repos)),
        "effective_repos": fit.n_effective_repos, "events": int(fit.events),
        "q1": None, "q3": None, "gap": gap,
        "beta": stats["beta"], "rr": stats["rr"], "converged": fit.converged,
    }
    boot_res = bootstrap_design(
        design, fit="fe", kind=None, gap=gap,
        replicates=boot, seed=seed, workers=workers, kinds=kinds,
    )
    _attach_boot(result, boot_res, None, sparse=None)
    return result


def analyze_fe_kind(rows, kind: str, *, boot: int, seed: int, workers: int,
                    kinds: Sequence[str] = KINDS,
                    sparse_kinds: Sequence[str] | None = None) -> dict[str, Any]:
    kinds = tuple(kinds)
    sparse = ma.sparse_info(rows, f"new_gross_{kind}",
                            kinds=sparse_kinds if sparse_kinds is not None else kinds)
    if sparse["sparse"]:
        return {"sparse": sparse, "sparse_outcome": True}
    try:
        design = build_fe_design(rows, kind, kinds)
        y, x, names, offset, repos = design
        fit = fit_conditional_poisson_design(y, x, names, offset, repos)
        stats = _fe_stats(fit, kind, 1.0, kinds)
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError, AnalysisError) as exc:
        return {"sparse": sparse, "available": False,
                "error": f"{type(exc).__name__}: {exc}"}
    betas = {ctx: stats[f"beta_{ctx}"] for ctx in kinds}
    result = {
        "sparse": sparse, "sparse_outcome": False, "available": True,
        "n_obs": fit.n_obs, "n_repos": len(set(repos)),
        "effective_repos": fit.n_effective_repos, "events": int(fit.events),
        "beta": betas, "delta": stats["delta"], "rr": stats["rr"],
        "converged": fit.converged,
    }
    boot_res = bootstrap_design(
        design, fit="fe", kind=kind, gap=1.0,
        replicates=boot, seed=seed, workers=workers, kinds=kinds,
    )
    _attach_boot(result, boot_res, result["delta"], sparse=sparse)
    return result


def analyze_mundlak_common(rows, *, gap: float, boot: int, seed: int,
                           workers: int, kinds: Sequence[str] = KINDS) -> dict[str, Any]:
    try:
        design = build_mundlak_design(rows, None, kinds)
        y, x, names, offset, repos = design
        fit = fm.fit_nb_mixed(y, x, names, offset, repos)
        stats = _mundlak_stats(fit, None, gap, kinds)
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError, AnalysisError) as exc:
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}
    result = {
        "available": True, "n_obs": fit.n_obs, "n_repos": fit.n_repos,
        "events": int(fit.events), "theta": fit.theta, "gap": gap,
        "beta_within": stats["beta_within"], "rr_within": stats["rr_within"],
        "beta_between": stats["beta_between"], "rr_between": stats["rr_between"],
        "converged": fit.converged,
    }
    boot_res = bootstrap_design(
        design, fit="mundlak", kind=None, gap=gap,
        replicates=boot, seed=seed, workers=workers, kinds=kinds,
    )
    values = boot_res.pop("values", {})
    result["bootstrap"] = boot_res
    ci_all = boot_res.get("ci", {})
    if isinstance(ci_all, dict) and "invalid" not in ci_all:
        result["ci_within"] = ci_all.get("rr_within")
        result["ci_between"] = ci_all.get("rr_between")
        result["ci_all"] = ci_all
    else:
        result["ci_within"] = None
        result["ci_between"] = None
    result["verdict_within"] = _verdict(result["ci_within"])
    result["verdict_between"] = _verdict(result["ci_between"])
    result["bootstrap_p_direction_within"] = (
        ma._bootstrap_p(values["beta_within"], result["beta_within"])
        if values.get("beta_within") else None
    )
    return result


def analyze_mundlak_kind(rows, kind: str, *, boot: int, seed: int,
                         workers: int, kinds: Sequence[str] = KINDS,
                         sparse_kinds: Sequence[str] | None = None) -> dict[str, Any]:
    kinds = tuple(kinds)
    sparse = ma.sparse_info(rows, f"new_gross_{kind}",
                            kinds=sparse_kinds if sparse_kinds is not None else kinds)
    if sparse["sparse"]:
        return {"sparse": sparse, "sparse_outcome": True}
    try:
        design = build_mundlak_design(rows, kind, kinds)
        y, x, names, offset, repos = design
        fit = fm.fit_nb_mixed(y, x, names, offset, repos)
        stats = _mundlak_stats(fit, kind, 1.0, kinds)
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError, AnalysisError) as exc:
        return {"sparse": sparse, "available": False,
                "error": f"{type(exc).__name__}: {exc}"}
    result = {
        "sparse": sparse, "sparse_outcome": False, "available": True,
        "n_obs": fit.n_obs, "n_repos": fit.n_repos, "events": int(fit.events),
        "theta": fit.theta, "converged": fit.converged,
        "beta_within": {ctx: stats[f"beta_within_{ctx}"] for ctx in kinds},
        "beta_between": {ctx: stats[f"beta_between_{ctx}"] for ctx in kinds},
        "delta_within": stats["delta_within"], "rr_within": stats["rr_within"],
        "delta_between": stats["delta_between"], "rr_between": stats["rr_between"],
    }
    boot_res = bootstrap_design(
        design, fit="mundlak", kind=kind, gap=1.0,
        replicates=boot, seed=seed, workers=workers, kinds=kinds,
    )
    values = boot_res.pop("values", {})
    result["bootstrap"] = boot_res
    ci_all = boot_res.get("ci", {})
    if isinstance(ci_all, dict) and "invalid" not in ci_all:
        result["ci_within"] = ci_all.get("rr_within")
        result["ci_between"] = ci_all.get("rr_between")
        result["ci_all"] = ci_all
    else:
        result["ci_within"] = None
        result["ci_between"] = None
    eligible = not any(cell["sparse"] for cell in sparse["cells"].values())
    result["verdict_eligible"] = eligible
    result["verdict_within"] = _verdict(result["ci_within"]) if eligible else None
    result["verdict_between"] = _verdict(result["ci_between"]) if eligible else None
    if values.get("delta_within"):
        result["bootstrap_p_direction_within"] = ma._bootstrap_p(
            values["delta_within"], result["delta_within"],
        )
    return result


def load_edited_counts(path: Path) -> dict[tuple[str, str], dict[str, int]]:
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None or any(c not in reader.fieldnames for c in EDIT_COLUMNS):
            raise AnalysisError(f"{path}: missing edited_in_place columns")
        result = {}
        for row in reader:
            key = (row["repo_id"], row["sha"])
            if key in result:
                raise AnalysisError(f"{path}: duplicate row {key}")
            result[key] = {
                "new_swallowed_error": int(row["new_occurrences_swallowed_error"]),
                "new_deep_if": int(row["new_occurrences_deep_if"]),
                "edited_swallowed_error": int(row["edited_in_place_swallowed_error"]),
                "edited_deep_if": int(row["edited_in_place_deep_if"]),
            }
    return result


def subtract_edited_in_place(rows: Sequence[dict[str, Any]],
                             counts: dict[tuple[str, str], dict[str, int]]
                             ) -> list[dict[str, Any]]:
    """Return rows with edited_in_place occurrences removed from new_gross.

    Validates that extracted new occurrence counts equal the canonical
    new_gross columns for swallowed_error and deep_if, and that edited counts
    do not exceed them.  dep_cycle has no occurrence-level extraction in #008
    and is left unchanged (registered in analysis_plan.md).
    """
    output: list[dict[str, Any]] = []
    for row in rows:
        key = (str(row["repo_id"]), str(row["sha"]))
        entry = counts.get(key)
        if entry is None:
            raise AnalysisError(f"missing edited_in_place counts for {key}")
        for kind in ("swallowed_error", "deep_if"):
            expected = int(round(float(row[f"new_gross_{kind}"])))
            if entry[f"new_{kind}"] != expected:
                raise AnalysisError(
                    f"{key} {kind}: extracted new occurrences {entry[f'new_{kind}']} "
                    f"!= canonical new_gross {expected}"
                )
            if entry[f"edited_{kind}"] > expected:
                raise AnalysisError(f"{key} {kind}: edited count exceeds new_gross")
        item = dict(row)
        item["new_gross_swallowed_error"] = (
            float(row["new_gross_swallowed_error"]) - entry["edited_swallowed_error"]
        )
        item["new_gross_deep_if"] = (
            float(row["new_gross_deep_if"]) - entry["edited_deep_if"]
        )
        output.append(item)
    return output


def summarize_edited(rows: Sequence[dict[str, Any]],
                     counts: dict[tuple[str, str], dict[str, int]]) -> dict[str, Any]:
    totals = {}
    for kind, short in (("swallowed_error", "swallowed_error"), ("deep_if", "deep_if")):
        edited = sum(entry[f"edited_{kind}"] for entry in counts.values())
        new_total = sum(entry[f"new_{kind}"] for entry in counts.values())
        repos = {
            key[0] for key, entry in counts.items()
            if entry[f"edited_{kind}"] > 0
        }
        totals[kind] = {
            "new_occurrences": new_total,
            "edited_in_place": edited,
            "share": (edited / new_total) if new_total else None,
            "repos": len(repos),
        }
    return totals


_PLACEBO_DATA: dict[str, Any] = {}


def _placebo_worker(task: tuple[int, int]) -> dict[str, float | None]:
    replicate, base_seed = task
    data = _PLACEBO_DATA
    kinds = tuple(data.get("kinds", KINDS))
    rng = random.Random(ma._placebo_seed(base_seed, replicate))
    n_rows = data["n_rows"]
    permuted_density = [None] * n_rows
    for repo_indices in data["repo_blocks"]:
        order = list(repo_indices)
        rng.shuffle(order)
        for target, source in zip(repo_indices, order):
            permuted_density[target] = data["raw_density"][source]
    kind_index = {kind: index for index, kind in enumerate(KINDS)}
    x_common = []
    x_kind = []
    for index in range(n_rows):
        raw = permuted_density[index]
        covs = data["covariates"][index]
        x_common.append([math.log1p(sum(raw))] + covs)
        x_kind.append([math.log1p(raw[kind_index[kind]]) for kind in kinds] + covs)
    result: dict[str, float | None] = {}
    common_names = ("density_total", "log_files_touched", "log_touched_loc")
    kind_names = tuple(f"density_{k}" for k in kinds) + (
        "log_files_touched", "log_touched_loc",
    )
    try:
        fit = fit_conditional_poisson_design(
            data["y_common"], x_common, common_names,
            data["offset"], data["repos"],
        )
        beta = fit.coefficient("density_total")
        result["common_rr"] = math.exp(beta * data["gap"])
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError,
            OverflowError, KeyError):
        result["common_rr"] = None
    for kind in kinds:
        try:
            fit = fit_conditional_poisson_design(
                data["y_kind"][kind], x_kind, kind_names,
                data["offset"], data["repos"],
            )
            own = fit.coefficient(f"density_{kind}")
            share = 1.0 / (len(kinds) - 1)
            delta = own - share * sum(
                fit.coefficient(f"density_{other}")
                for other in kinds if other != kind
            )
            result[f"kind_{kind}_rr"] = math.exp(delta)
        except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError,
                OverflowError, KeyError):
            result[f"kind_{kind}_rr"] = None
    return result


def analyze_placebo(rows: Sequence[dict[str, Any]], *, gap: float, observed: dict[str, float | None],
                    replicates: int, seed: int, workers: int,
                    kinds: Sequence[str] = KINDS) -> dict[str, Any]:
    global _PLACEBO_DATA
    kinds = tuple(kinds)
    repo_indices: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        repo_indices[str(row["repo_id"])].append(index)
    data = {
        "n_rows": len(rows),
        "kinds": kinds,
        "repo_blocks": [repo_indices[repo] for repo in sorted(repo_indices)],
        "raw_density": [
            tuple(float(row[f"density_{kind}"]) for kind in KINDS)
            for row in rows
        ],
        "covariates": [
            [math.log(float(row["files_touched"])), math.log(float(row["touched_loc"]))]
            for row in rows
        ],
        "offset": [math.log(float(row["added_own_lines"])) for row in rows],
        "repos": [str(row["repo_id"]) for row in rows],
        "y_common": [
            sum(float(row[f"new_gross_{kind}"]) for kind in KINDS)
            for row in rows
        ],
        "y_kind": {
            kind: [float(row[f"new_gross_{kind}"]) for row in rows]
            for kind in KINDS
        },
        "gap": gap,
    }
    _PLACEBO_DATA = data
    tasks = [(replicate, seed) for replicate in range(replicates)]
    try:
        if workers <= 1:
            results = [_placebo_worker(task) for task in tasks]
        else:
            context = multiprocessing.get_context("fork")
            with context.Pool(processes=workers) as pool:
                results = pool.map(_placebo_worker, tasks, chunksize=2)
    finally:
        _PLACEBO_DATA = {}
    output: dict[str, Any] = {"replicates": replicates, "seed": seed}
    keys = ["common_rr"] + [f"kind_{kind}_rr" for kind in kinds]
    for key in keys:
        values = [float(item[key]) for item in results if item.get(key) is not None]
        failures = replicates - len(values)
        observed_value = observed.get(key)
        if not values:
            output[key] = {
                "observed": observed_value, "failures": failures,
                "valid": 0, "passed": None, "reason": "no valid permutations",
            }
            continue
        lo, hi = fm.percentile_ci(values)
        median = statistics.median(values)
        if observed_value is not None:
            median_ok = 0.90 <= median <= 1.10
            outside = observed_value < lo or observed_value > hi
            passed = bool(median_ok and outside)
            reason = "passed" if passed else (
                "median outside [0.90,1.10]" if not median_ok
                else "observed inside central 95%"
            )
        else:
            passed = None
            reason = "observed unavailable"
        output[key] = {
            "observed": observed_value, "median": median, "lo": lo, "hi": hi,
            "failures": failures, "valid": len(values), "passed": passed,
            "reason": reason,
        }
    return output


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
