"""Fit the frozen mimicry analysis models from task #004.

Primary model (docs/research/analysis_plan.md, 19.12.2026): NB2 log-link GLM
with offset log(added_own_lines), random repository intercept, language fixed
effect, size covariates and context densities.

Input is a canonical export CSV with all columns listed in REQUIRED_COLUMNS.
The old pilot export lacks density/size/locality columns; --pilot-legacy is an
explicit smoke-check adapter and its output is not an estimate of the plan.

Usage:
  python scripts/fit_mimicry.py --csv data/catalog/exports/commit_samples.csv \
      --repos data/catalog/exports/accepted_candidates.csv --pilot-legacy
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

KINDS: tuple[str, ...] = ("swallowed_error", "deep_if", "dep_cycle")
OUTCOME_SUFFIXES = ("new_gross", "removed", "touched_existing")
CONTEXT_COLUMNS = ("density", "flag", "density_func", "density_file",
                   "density_dir", "density_repo", "density_invisible")
BASE_COLUMNS = ("repo_id", "lang_group", "attribution_role", "added_own_lines",
                "files_touched", "touched_loc")
BOOTSTRAP_SEED = 20261219
EQUIVALENCE_BAND = (0.80, 1.25)
SPARSE_OUTCOME_EVENTS = 20
SPARSE_OUTCOME_REPOS = 10
SPARSE_CELL_EVENTS = 10
SPARSE_CELL_REPOS = 5


class SchemaError(ValueError):
    """Required column or value is absent or invalid."""


class FitError(RuntimeError):
    """Model did not converge or cannot be estimated."""


@dataclass(frozen=True)
class FitResult:
    names: tuple[str, ...]
    beta: tuple[float, ...]
    se_model: tuple[float, ...]
    se_cluster: tuple[float, ...]
    cov_model: tuple[tuple[float, ...], ...]
    cov_cluster: tuple[tuple[float, ...], ...]
    theta: float
    sigma2: float
    iterations: int
    converged: bool
    n_obs: int
    n_repos: int
    events: float

    def index(self, name: str) -> int:
        try:
            return self.names.index(name)
        except ValueError as exc:
            raise FitError(f"unknown coefficient {name!r}") from exc

    def coefficient(self, name: str) -> float:
        return self.beta[self.index(name)]

    def contrast(self, weights: Sequence[float]) -> dict[str, float]:
        if len(weights) != len(self.names):
            raise FitError("contrast length does not match coefficients")
        estimate = sum(w * b for w, b in zip(weights, self.beta))
        var_model = _quadratic(self.cov_model, weights)
        var_cluster = _quadratic(self.cov_cluster, weights)
        return {
            "estimate": estimate,
            "se_model": math.sqrt(max(var_model, 0.0)),
            "se_cluster": math.sqrt(max(var_cluster, 0.0)),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "names": list(self.names),
            "beta": list(self.beta),
            "se_model": list(self.se_model),
            "se_cluster": list(self.se_cluster),
            "theta": self.theta,
            "sigma2": self.sigma2,
            "iterations": self.iterations,
            "converged": self.converged,
            "n_obs": self.n_obs,
            "n_repos": self.n_repos,
            "events": self.events,
        }


def _quadratic(matrix: Sequence[Sequence[float]], vector: Sequence[float]) -> float:
    total = 0.0
    for i, vi in enumerate(vector):
        if vi == 0.0:
            continue
        row = matrix[i]
        total += vi * sum(row[j] * vector[j] for j in range(len(vector)))
    return total


def _solve_linear(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    n = len(rhs)
    a = [list(row) + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-12:
            raise FitError("singular normal equations")
        a[col], a[pivot] = a[pivot], a[col]
        inv = 1.0 / a[col][col]
        for j in range(col, n + 1):
            a[col][j] *= inv
        for r in range(n):
            if r == col:
                continue
            factor = a[r][col]
            if factor == 0.0:
                continue
            for j in range(col, n + 1):
                a[r][j] -= factor * a[col][j]
    return [a[i][n] for i in range(n)]


def _invert(matrix: list[list[float]]) -> list[list[float]]:
    n = len(matrix)
    columns = []
    for j in range(n):
        unit = [1.0 if i == j else 0.0 for i in range(n)]
        columns.append(_solve_linear(matrix, unit))
    return [[columns[j][i] for j in range(n)] for i in range(n)]


def _initial_beta(y: Sequence[float], offset: Sequence[float],
                  names: Sequence[str]) -> list[float]:
    beta = [0.0] * len(names)
    if names and names[0] == "intercept":
        exposure = sum(math.exp(o) for o in offset)
        beta[0] = math.log(max(sum(y), 0.5) / max(exposure, 1e-12))
    return beta


def _initial_theta(y: Sequence[float], mu: Sequence[float]) -> float:
    numerator = sum((yi - mi) ** 2 - mi for yi, mi in zip(y, mu))
    denominator = sum(mi * mi for mi in mu)
    if numerator <= 1e-9 or denominator <= 1e-12:
        return 1e6
    return min(1e6, max(0.05, denominator / numerator))


def _eta_weights(y: Sequence[float], offset: Sequence[float],
                 x: Sequence[Sequence[float]], beta: Sequence[float],
                 b: Sequence[float], rid: Sequence[int],
                 theta: float) -> tuple[list[float], list[float], list[float]]:
    mu: list[float] = []
    w: list[float] = []
    ystar: list[float] = []
    for i, yi in enumerate(y):
        eta = offset[i] + sum(xij * bj for xij, bj in zip(x[i], beta)) + b[rid[i]]
        eta = max(-30.0, min(30.0, eta))
        m = math.exp(eta)
        weight = m / (1.0 + m / theta)
        resid = (yi - m) / m
        mu.append(m)
        w.append(weight)
        ystar.append(eta - offset[i] + resid)
    return mu, w, ystar


def _normal_equations(x: Sequence[Sequence[float]], w: Sequence[float],
                      ystar: Sequence[float], rid: Sequence[int],
                      rg: int, sigma2: float):
    p = len(x[0])
    xtwx = [[0.0] * p for _ in range(p)]
    xtwy = [0.0] * p
    s = [0.0] * rg
    xr = [[0.0] * p for _ in range(rg)]
    yr = [0.0] * rg
    for row, wi, ys, r in zip(x, w, ystar, rid):
        if wi == 0.0:
            continue
        for j in range(p):
            xj = row[j]
            if xj == 0.0:
                continue
            wxj = wi * xj
            xtwy[j] += wxj * ys
            xr[r][j] += wxj
            wrow = xtwx[j]
            for k in range(j, p):
                wrow[k] += wxj * row[k]
        s[r] += wi
        yr[r] += wi * ys
    for j in range(p):
        for k in range(j):
            xtwx[j][k] = xtwx[k][j]
    penalized_a = [list(row) for row in xtwx]
    rhs = list(xtwy)
    inv_sigma = 1.0 / sigma2
    for r in range(rg):
        denom = s[r] + inv_sigma
        if denom <= 1e-15:
            raise FitError("empty repository cluster")
        x_row = xr[r]
        span = yr[r] / denom
        for j in range(p):
            rhs[j] -= x_row[j] * span
            for k in range(j, p):
                penalized_a[j][k] -= x_row[j] * x_row[k] / denom
        for j in range(p):
            for k in range(j):
                penalized_a[j][k] = penalized_a[k][j]
    return penalized_a, rhs, s, xr, yr


def _run_inner(x, y, offset, beta, b, rid, rg, theta, sigma2):
    p = len(beta)
    for _ in range(15):
        mu, w, ystar = _eta_weights(y, offset, x, beta, b, rid, theta)
        a, rhs, s, xr, yr = _normal_equations(x, w, ystar, rid, rg, sigma2)
        beta_new = _solve_linear(a, rhs)
        inv_sigma = 1.0 / sigma2
        b_new = [
            (yr[r] - sum(xr[r][j] * beta_new[j] for j in range(p))) / (s[r] + inv_sigma)
            for r in range(rg)
        ]
        diff = max(
            max((abs(u - v) for u, v in zip(beta_new, beta)), default=0.0),
            max((abs(u - v) for u, v in zip(b_new, b)), default=0.0),
        )
        beta, b = beta_new, b_new
        if diff < 1e-4:
            mu, w, _ = _eta_weights(y, offset, x, beta, b, rid, theta)
            return beta, b, mu, w
    mu, w, _ = _eta_weights(y, offset, x, beta, b, rid, theta)
    return beta, b, mu, w


def fit_nb_mixed(y: Sequence[float], x: Sequence[Sequence[float]],
                 names: Sequence[str], offset: Sequence[float],
                 clusters: Sequence[Any], *, max_outer: int = 12) -> FitResult:
    if not y or len(y) != len(x) or len(y) != len(offset) or len(y) != len(clusters):
        raise FitError("input lengths differ or are empty")
    if any(value < 0 for value in y):
        raise FitError("outcome counts must be non-negative")
    if sum(y) <= 0:
        raise FitError("outcome has no events")
    if any(not math.isfinite(value) for value in offset):
        raise FitError("offset is invalid")
    p = len(names)
    if p == 0 or any(len(row) != p for row in x):
        raise FitError("design matrix does not match names")
    cluster_names = sorted(set(clusters), key=lambda value: (str(type(value)), value))
    cluster_map = {value: idx for idx, value in enumerate(cluster_names)}
    rid = [cluster_map[value] for value in clusters]
    rg = len(cluster_names)
    if rg == 0:
        raise FitError("no repositories")
    beta = _initial_beta(y, offset, names)
    b = [0.0] * rg
    _mu0, _w0, _ = _eta_weights(y, offset, x, beta, b, rid, 10.0)
    theta = _initial_theta(y, _mu0)
    sigma2 = 0.25
    converged = False
    iterations = 0
    mu = _mu0
    w = _w0
    for iterations in range(1, max_outer + 1):
        beta_prev = beta
        beta, b, mu, w = _run_inner(x, y, offset, beta, b, rid, rg, theta, sigma2)
        _, _, ystar = _eta_weights(y, offset, x, beta, b, rid, theta)
        _a, _rhs, s, _xr, _yr = _normal_equations(x, w, ystar, rid, rg, sigma2)
        sigma2_new = sum(
            b[r] * b[r] + 1.0 / (s[r] + 1.0 / sigma2) for r in range(rg)
        ) / rg
        sigma2_new = min(25.0, max(1e-6, sigma2_new))
        numerator = sum((yi - mi) ** 2 - mi for yi, mi in zip(y, mu))
        denominator = sum(mi * mi for mi in mu)
        if numerator > 1e-9 and denominator > 1e-12:
            theta_new = denominator / numerator
        else:
            theta_new = min(1e6, theta * 2.0)
        theta_new = min(1e6, max(0.05, theta_new))
        delta_theta = abs(theta_new - theta) / max(theta, 1e-12)
        delta_sigma = abs(sigma2_new - sigma2) / max(sigma2, 1e-12)
        delta_beta = max((abs(u - v) for u, v in zip(beta, beta_prev)), default=0.0)
        theta, sigma2 = theta_new, sigma2_new
        if iterations >= 3 and delta_beta < 1e-4 and delta_theta < 0.05 and delta_sigma < 0.05:
            converged = True
            break
    beta, b, mu, w = _run_inner(x, y, offset, beta, b, rid, rg, theta, sigma2)
    _, _, ystar = _eta_weights(y, offset, x, beta, b, rid, theta)
    a, _rhs, s, _xr, _yr = _normal_equations(x, w, ystar, rid, rg, sigma2)
    cov_model = _invert(a)
    scores = [[0.0] * p for _ in range(rg)]
    for i, yi in enumerate(y):
        factor = (yi - mu[i]) / (1.0 + mu[i] / theta)
        for j, xij in enumerate(x[i]):
            if xij != 0.0:
                scores[rid[i]][j] += factor * xij
    meat = [[0.0] * p for _ in range(p)]
    for score in scores:
        for j in range(p):
            if score[j] == 0.0:
                continue
            for k in range(p):
                meat[j][k] += score[j] * score[k]
    inv_a = cov_model
    tmp = [[sum(inv_a[i][k] * meat[k][j] for k in range(p)) for j in range(p)]
           for i in range(p)]
    cov_cluster = [[sum(tmp[i][k] * inv_a[k][j] for k in range(p)) for j in range(p)]
                   for i in range(p)]
    se_model = tuple(math.sqrt(max(cov_model[i][i], 0.0)) for i in range(p))
    se_cluster = tuple(math.sqrt(max(cov_cluster[i][i], 0.0)) for i in range(p))
    return FitResult(
        names=tuple(names),
        beta=tuple(beta),
        se_model=se_model,
        se_cluster=se_cluster,
        cov_model=tuple(tuple(row) for row in cov_model),
        cov_cluster=tuple(tuple(row) for row in cov_cluster),
        theta=theta,
        sigma2=sigma2,
        iterations=iterations,
        converged=converged,
        n_obs=len(y),
        n_repos=rg,
        events=float(sum(y)),
    )


def _number(row: dict[str, Any], column: str) -> float:
    if column not in row:
        raise SchemaError(f"missing column {column}")
    value = row[column]
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip()
        if text == "":
            raise SchemaError(f"empty value in column {column}")
        try:
            number = float(text)
        except ValueError as exc:
            raise SchemaError(f"not a number in column {column}: {text!r}") from exc
    if not math.isfinite(number):
        raise SchemaError(f"non-finite value in column {column}")
    return number


def _text(row: dict[str, Any], column: str) -> str:
    if column not in row:
        raise SchemaError(f"missing column {column}")
    value = str(row[column]).strip()
    if value == "":
        raise SchemaError(f"empty text in column {column}")
    return value


def _columns_for(kinds: Iterable[str], suffix: str) -> list[str]:
    return [f"{suffix}_{kind}" for kind in kinds]


def required_columns(kinds: Iterable[str] = KINDS) -> list[str]:
    kinds = tuple(kinds)
    columns = list(BASE_COLUMNS)
    for suffix in OUTCOME_SUFFIXES:
        columns.extend(_columns_for(kinds, suffix))
    for prefix in CONTEXT_COLUMNS:
        columns.extend(_columns_for(kinds, prefix))
    return columns


def validate_header(header: Sequence[str], kinds: Iterable[str] = KINDS) -> None:
    missing = [column for column in required_columns(kinds) if column not in header]
    if missing:
        raise SchemaError("missing required columns: " + ", ".join(missing))


def load_canonical_csv(path: str | Path, kinds: Iterable[str] = KINDS) -> list[dict[str, Any]]:
    kinds = tuple(kinds)
    with Path(path).open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise SchemaError(f"{path} has no header")
        validate_header(reader.fieldnames, kinds)
        rows: list[dict[str, Any]] = []
        for raw in reader:
            row: dict[str, Any] = {
                "repo_id": _text(raw, "repo_id"),
                "lang_group": _text(raw, "lang_group"),
                "attribution_role": _text(raw, "attribution_role"),
                "added_own_lines": _number(raw, "added_own_lines"),
                "files_touched": _number(raw, "files_touched"),
                "touched_loc": _number(raw, "touched_loc"),
            }
            for suffix in OUTCOME_SUFFIXES:
                for column in _columns_for(kinds, suffix):
                    row[column] = _number(raw, column)
            for prefix in CONTEXT_COLUMNS:
                for column in _columns_for(kinds, prefix):
                    row[column] = _number(raw, column)
            rows.append(row)
    return rows


def filter_role(rows: Sequence[dict[str, Any]], role: str) -> list[dict[str, Any]]:
    selected = [row for row in rows if _text(row, "attribution_role") == role]
    if not selected:
        raise SchemaError(f"no rows for attribution_role {role!r}")
    return selected


def _feature_specs(kinds: tuple[str, ...], feature_names: Sequence[str]) -> list[tuple[str, tuple[str, ...]]]:
    specs: list[tuple[str, tuple[str, ...]]] = []
    for name in feature_names:
        if name.endswith("_total"):
            base = name[:-len("_total")]
            specs.append((name, tuple(_columns_for(kinds, base))))
        else:
            specs.append((name, (name,)))
    return specs


def _build_design(rows: Sequence[dict[str, Any]],
                  y_cols: Sequence[str],
                  feature_specs: Sequence[tuple[str, tuple[str, ...]]],
                  *, include_covariates: bool) -> tuple[
                      list[float], list[list[float]], list[str], list[float], list[str]]:
    y: list[float] = []
    offset: list[float] = []
    features: list[list[float]] = []
    languages: list[str] = []
    repos: list[str] = []
    for row in rows:
        y.append(sum(_number(row, column) for column in y_cols))
        lines = _number(row, "added_own_lines")
        if lines <= 0:
            raise SchemaError("added_own_lines must be positive")
        offset.append(math.log(lines))
        values: list[float] = []
        for name, cols in feature_specs:
            total = sum(_number(row, column) for column in cols)
            if name == "flag_total":
                total = 1.0 if total > 0.0 else 0.0
            elif name.startswith("density"):
                total = math.log1p(total)
            values.append(total)
        features.append(values)
        languages.append(_text(row, "lang_group"))
        repos.append(_text(row, "repo_id"))
    if include_covariates:
        for row, values in zip(rows, features):
            files = _number(row, "files_touched")
            loc = _number(row, "touched_loc")
            if files <= 0 or loc <= 0:
                raise SchemaError("files_touched and touched_loc must be positive")
            values.append(math.log(files))
            values.append(math.log(loc))
    language_levels = sorted(set(languages))
    dummies = language_levels[1:]
    names = ["intercept"] + [name for name, _ in feature_specs]
    if include_covariates:
        names += ["log_files_touched", "log_touched_loc"]
    names += [f"lang_{lang}" for lang in dummies]
    x: list[list[float]] = []
    for values, lang in zip(features, languages):
        row_values = [1.0] + values
        row_values.extend(1.0 if lang == level else 0.0 for level in dummies)
        x.append(row_values)
    return y, x, names, offset, repos


def _fit_rows(rows: Sequence[dict[str, Any]], outcome_cols: Sequence[str],
              features: Sequence[str], kinds: tuple[str, ...],
              *, include_covariates: bool = True) -> FitResult:
    if not rows:
        raise SchemaError("no rows")
    specs = _feature_specs(kinds, features)
    y, x, names, offset, repos = _build_design(
        rows, outcome_cols, specs, include_covariates=include_covariates)
    return fit_nb_mixed(y, x, names, offset, repos)


def fit_common(rows: Sequence[dict[str, Any]], kinds: Iterable[str] = KINDS,
               *, exposure: str = "density",
               include_covariates: bool = True) -> FitResult:
    if exposure not in ("density", "flag"):
        raise SchemaError(f"unknown exposure {exposure!r}")
    kinds = tuple(kinds)
    outcome_cols = _columns_for(kinds, "new_gross")
    feature = f"{exposure}_total"
    return _fit_rows(rows, outcome_cols, [feature], kinds,
                     include_covariates=include_covariates)


def fit_kind(rows: Sequence[dict[str, Any]], outcome_kind: str,
             kinds: Iterable[str] = KINDS, *, outcome: str = "new_gross",
             exposure: str = "density",
             include_covariates: bool = True) -> FitResult:
    kinds = tuple(kinds)
    if outcome_kind not in kinds:
        raise SchemaError(f"unknown outcome kind {outcome_kind!r}")
    features = _columns_for(kinds, exposure)
    return _fit_rows(rows, [f"{outcome}_{outcome_kind}"], features, kinds,
                     include_covariates=include_covariates)


RINGS: tuple[str, ...] = ("func", "file", "dir", "repo")


def fit_common_rings(rows: Sequence[dict[str, Any]], kinds: Iterable[str] = KINDS,
                     *, include_covariates: bool = True) -> FitResult:
    kinds = tuple(kinds)
    feature_names = [f"density_{ring}_total" for ring in RINGS]
    return _fit_rows(rows, _columns_for(kinds, "new_gross"), feature_names, kinds,
                     include_covariates=include_covariates)


def fit_kind_rings(rows: Sequence[dict[str, Any]], outcome_kind: str,
                   kinds: Iterable[str] = KINDS, *, outcome: str = "new_gross",
                   include_covariates: bool = True) -> FitResult:
    kinds = tuple(kinds)
    if outcome_kind not in kinds:
        raise SchemaError(f"unknown outcome kind {outcome_kind!r}")
    feature_names = [f"density_{ring}_{kind}" for kind in kinds for ring in RINGS]
    return _fit_rows(rows, [f"{outcome}_{outcome_kind}"], feature_names, kinds,
                     include_covariates=include_covariates)


def fit_kind_invisible(rows: Sequence[dict[str, Any]], outcome_kind: str,
                       kinds: Iterable[str] = KINDS, *, outcome: str = "new_gross",
                       include_covariates: bool = True) -> FitResult:
    kinds = tuple(kinds)
    if outcome_kind not in kinds:
        raise SchemaError(f"unknown outcome kind {outcome_kind!r}")
    visible = _columns_for(kinds, "density")
    invisible = [f"density_invisible_{kind}" for kind in kinds]
    return _fit_rows(rows, [f"{outcome}_{outcome_kind}"], visible + invisible, kinds,
                     include_covariates=include_covariates)


def common_exposure(rows: Sequence[dict[str, Any]], kinds: Iterable[str] = KINDS,
                    *, exposure: str = "density") -> list[float]:
    if exposure not in ("density", "flag"):
        raise SchemaError(f"unknown exposure {exposure!r}")
    kinds = tuple(kinds)
    columns = _columns_for(kinds, exposure)
    if exposure == "flag":
        return [1.0 if any(_number(row, column) > 0.0 for column in columns) else 0.0
                for row in rows]
    return [math.log1p(sum(_number(row, column) for column in columns))
            for row in rows]


def quartiles(values: Sequence[float]) -> tuple[float, float]:
    if len(values) < 4:
        raise FitError("quartiles need at least four observations")
    q = statistics.quantiles(values, n=4, method="inclusive")
    return q[0], q[2]


def common_effect(fit: FitResult, rows: Sequence[dict[str, Any]],
                  kinds: Iterable[str] = KINDS, *,
                  exposure: str = "density") -> dict[str, float]:
    name = f"{exposure}_total"
    idx = fit.index(name)
    if exposure == "flag":
        q1, q3, gap = 0.0, 1.0, 1.0
    else:
        q1, q3 = quartiles(common_exposure(rows, kinds, exposure=exposure))
        gap = q3 - q1
    beta = fit.beta[idx]
    return {
        "q1": q1, "q3": q3, "gap": gap,
        "beta": beta,
        "rr": math.exp(beta * gap),
        "se_model": fit.se_model[idx] * abs(gap),
        "se_cluster": fit.se_cluster[idx] * abs(gap),
    }


def kind_contrast(fit: FitResult, outcome_kind: str, kinds: Iterable[str] = KINDS,
                  *, exposure: str = "density") -> dict[str, float]:
    kinds = tuple(kinds)
    if outcome_kind not in kinds:
        raise SchemaError(f"unknown outcome kind {outcome_kind!r}")
    if len(kinds) < 2:
        raise FitError("kind contrast needs at least two kinds")
    own = f"{exposure}_{outcome_kind}"
    weight = [0.0] * len(fit.names)
    weight[fit.index(own)] = 1.0
    share = 1.0 / (len(kinds) - 1)
    for kind in kinds:
        if kind != outcome_kind:
            weight[fit.index(f"{exposure}_{kind}")] = -share
    result = fit.contrast(weight)
    result["rr_diag_vs_off"] = math.exp(result["estimate"])
    return result


def sparse_rule(rows: Sequence[dict[str, Any]], outcome_kind: str,
                kinds: Iterable[str] = KINDS) -> dict[str, Any]:
    kinds = tuple(kinds)
    outcome_col = f"new_gross_{outcome_kind}"
    total_events = sum(_number(row, outcome_col) for row in rows)
    event_repos = {_text(row, "repo_id") for row in rows if _number(row, outcome_col) > 0}
    cells: dict[str, Any] = {}
    for kind in kinds:
        density_col = f"density_{kind}"
        selected = [row for row in rows if _number(row, density_col) > 0]
        events = sum(_number(row, outcome_col) for row in selected)
        repos = {_text(row, "repo_id") for row in selected if _number(row, outcome_col) > 0}
        cells[kind] = {
            "events_in_exposed": int(events),
            "repos_in_exposed": len(repos),
            "sparse": not (events >= SPARSE_CELL_EVENTS and len(repos) >= SPARSE_CELL_REPOS),
        }
    sparse = not (total_events >= SPARSE_OUTCOME_EVENTS
                  and len(event_repos) >= SPARSE_OUTCOME_REPOS)
    return {
        "total_events": int(total_events),
        "event_repos": len(event_repos),
        "sparse": sparse,
        "cells": cells,
    }


def effect_verdict(lo: float, hi: float) -> str:
    if lo >= EQUIVALENCE_BAND[0] and hi <= EQUIVALENCE_BAND[1]:
        return "no_effect"
    if lo > 1.0:
        return "growth"
    if hi < 1.0:
        return "negative"
    return "inconclusive"


def percentile_ci(values: Sequence[float], level: float = 0.95) -> tuple[float, float]:
    if not values:
        raise FitError("no bootstrap replicates")
    ordered = sorted(values)
    alpha = (1.0 - level) / 2.0
    lo_idx = max(0, int(math.floor(alpha * len(ordered))))
    hi_idx = min(len(ordered) - 1, int(math.ceil((1.0 - alpha) * len(ordered))) - 1)
    return ordered[lo_idx], ordered[hi_idx]


def bootstrap_repositories(rows: Sequence[dict[str, Any]],
                           statistic: Callable[[list[dict[str, Any]]], dict[str, float]],
                           *, replicates: int, seed: int) -> dict[str, Any]:
    if replicates <= 0:
        raise ValueError("replicates must be positive")
    by_repo: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_repo.setdefault(_text(row, "repo_id"), []).append(row)
    repo_ids = sorted(by_repo)
    if len(repo_ids) < 2:
        raise FitError("bootstrap needs at least two repositories")
    rng = random.Random(seed)
    samples: dict[str, list[float]] = {}
    failures = 0
    for draw in range(replicates):
        chosen = [rng.choice(repo_ids) for _ in repo_ids]
        resampled: list[dict[str, Any]] = []
        for copy_idx, repo_id in enumerate(chosen):
            for row in by_repo[repo_id]:
                item = dict(row)
                item["repo_id"] = f"{repo_id}#{draw}_{copy_idx}"
                resampled.append(item)
        try:
            stats = statistic(resampled)
        except (FitError, SchemaError, ValueError, ZeroDivisionError):
            failures += 1
            continue
        for key, value in stats.items():
            samples.setdefault(key, []).append(value)
    ci: dict[str, Any] = {}
    if failures / replicates <= 0.025:
        for key, values in samples.items():
            if values:
                lo, hi = percentile_ci(values)
                ci[key] = {"lo": lo, "hi": hi, "n": len(values)}
    else:
        ci = {"invalid": {"failures": failures, "replicates": replicates}}
    return {"ci": ci, "failures": failures, "replicates": replicates}


def load_pilot_legacy(csv_path: str | Path, repos_path: str | Path,
                       kinds: Iterable[str] = KINDS) -> list[dict[str, Any]]:
    kinds = tuple(kinds)
    legacy_outcomes = {
        "swallowed_error": "new_swallowed",
        "deep_if": "new_deep_if",
        "dep_cycle": "new_cycle_imports",
    }
    legacy_context = {
        "swallowed_error": "local_swallowed_error",
        "deep_if": "local_deep_if",
        "dep_cycle": "local_dep_cycle",
    }
    languages: dict[str, str] = {}
    with Path(repos_path).open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for raw in reader:
            languages[_text(raw, "id")] = _text(raw, "lang_group")
    with Path(csv_path).open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise SchemaError(f"{csv_path} has no header")
        needed = ["repo_id", "attribution_role", "added_own_lines"] + [
            legacy_outcomes[kind] for kind in kinds] + [legacy_context[kind] for kind in kinds]
        missing = [column for column in needed if column not in reader.fieldnames]
        if missing:
            raise SchemaError("pilot export lacks columns: " + ", ".join(missing))
        rows: list[dict[str, Any]] = []
        for raw in reader:
            role = _text(raw, "attribution_role")
            if role != "direct_agent":
                continue
            repo_id = _text(raw, "repo_id")
            if repo_id not in languages:
                raise SchemaError(f"repo_id {repo_id} is absent from repos metadata")
            row: dict[str, Any] = {
                "repo_id": repo_id,
                "lang_group": languages[repo_id],
                "attribution_role": role,
                "added_own_lines": _number(raw, "added_own_lines"),
            }
            for kind in kinds:
                outcome = _number(raw, legacy_outcomes[kind])
                density = _number(raw, legacy_context[kind])
                row[f"new_gross_{kind}"] = outcome
                row[f"density_{kind}"] = density
                row[f"flag_{kind}"] = 1.0 if density > 0 else 0.0
            rows.append(row)
    if not rows:
        raise SchemaError("pilot export has no direct_agent rows")
    return rows


def run_analysis(rows: Sequence[dict[str, Any]], kinds: Iterable[str] = KINDS, *,
                 role: str = "direct_agent", exposure: str = "density",
                 boot: int = 1000, seed: int = BOOTSTRAP_SEED,
                 include_covariates: bool = True) -> dict[str, Any]:
    kinds = tuple(kinds)
    selected = filter_role(rows, role) if role else list(rows)
    common_fit = fit_common(selected, kinds, exposure=exposure,
                            include_covariates=include_covariates)
    effect = common_effect(common_fit, selected, kinds, exposure=exposure)
    fixed_gap = effect["gap"]

    def common_stat(sample: list[dict[str, Any]]) -> dict[str, float]:
        fit = fit_common(sample, kinds, exposure=exposure,
                         include_covariates=include_covariates)
        beta = fit.coefficient(f"{exposure}_total")
        return {"rr": math.exp(beta * fixed_gap), "beta": beta}

    common_boot = (bootstrap_repositories(selected, common_stat, replicates=boot, seed=seed)
                   if boot > 0 else {"ci": {}, "failures": 0, "replicates": 0})
    common_ci = common_boot["ci"].get("rr")
    common_verdict = (
        effect_verdict(common_ci["lo"], common_ci["hi"]) if common_ci else None
    )
    kind_results: dict[str, Any] = {}
    for kind in kinds:
        sparse = sparse_rule(selected, kind, kinds)
        if sparse["sparse"]:
            kind_results[kind] = {"sparse": sparse, "fit": None, "contrast": None,
                                  "bootstrap": None, "verdict_eligible": False}
            continue
        fit = fit_kind(selected, kind, kinds, exposure=exposure,
                       include_covariates=include_covariates)
        contrast = kind_contrast(fit, kind, kinds, exposure=exposure)
        if boot > 0:
            def kind_stat(sample: list[dict[str, Any]], _kind: str = kind) -> dict[str, float]:
                sub = fit_kind(sample, _kind, kinds, exposure=exposure,
                               include_covariates=include_covariates)
                return {"rr_diag_vs_off": kind_contrast(
                    sub, _kind, kinds, exposure=exposure)["rr_diag_vs_off"]}
            boot_res = bootstrap_repositories(selected, kind_stat, replicates=boot, seed=seed)
        else:
            boot_res = {"ci": {}, "failures": 0, "replicates": 0}
        eligible = not any(cell["sparse"] for cell in sparse["cells"].values())
        kind_ci = boot_res["ci"].get("rr_diag_vs_off")
        verdict = None
        if eligible and kind_ci:
            verdict = effect_verdict(kind_ci["lo"], kind_ci["hi"])
        kind_results[kind] = {
            "sparse": sparse,
            "fit": fit.to_dict(),
            "contrast": contrast,
            "bootstrap": boot_res,
            "verdict_eligible": eligible,
            "verdict": verdict,
        }
    return {
        "schema": "analysis_plan_2026-12-19",
        "exposure": exposure,
        "kinds": list(kinds),
        "n_obs": len(selected),
        "n_repos": len({_text(row, "repo_id") for row in selected}),
        "include_covariates": include_covariates,
        "common": {
            "fit": common_fit.to_dict(),
            "effect": effect,
            "bootstrap": common_boot,
            "verdict": common_verdict,
            "events": int(sum(sum(_number(row, f"new_gross_{kind}") for kind in kinds)
                              for row in selected)),
        },
        "kind": kind_results,
    }


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", required=True, help="commit-level export CSV")
    parser.add_argument("--repos", help="repos metadata CSV (needed for --pilot-legacy)")
    parser.add_argument("--pilot-legacy", action="store_true",
                        help="explicit smoke-check adapter for the old pilot export")
    parser.add_argument("--role", default="direct_agent",
                        help="attribution_role of the primary slice")
    parser.add_argument("--exposure", choices=("density", "flag"), default="density",
                        help="primary dose measure or pilot flag sensitivity")
    parser.add_argument("--boot", type=int, default=1000,
                        help="repository bootstrap replicates (0 disables)")
    parser.add_argument("--seed", type=int, default=BOOTSTRAP_SEED)
    parser.add_argument("--out", help="write JSON here in addition to stdout")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.pilot_legacy:
        if not args.repos:
            raise SystemExit("--pilot-legacy requires --repos")
        rows = load_pilot_legacy(args.csv, args.repos)
        result = run_analysis(rows, KINDS, role=args.role, exposure=args.exposure,
                              boot=args.boot, seed=args.seed,
                              include_covariates=False)
        result["input_mode"] = "legacy_pilot_smoke"
        result["note"] = (
            "Pilot export lacks density/ring/size columns; this run checks code "
            "only and is not an estimate under the frozen plan."
        )
    else:
        rows = load_canonical_csv(args.csv)
        result = run_analysis(rows, KINDS, role=args.role, exposure=args.exposure,
                              boot=args.boot, seed=args.seed, include_covariates=True)
        result["input_mode"] = "canonical"
    rendered = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)
    if args.out:
        Path(args.out).write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
