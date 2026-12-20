#!/usr/bin/env python3
"""Independent numpy check of #023 Go/Java conditional-Poisson FE estimates.

Separate implementation from scripts/within_repo_analysis.py: repository fixed
effects are profiled out in closed form (alpha_g = log(sum y_g) - log(sum w_g))
and beta is solved by Newton with a different bootstrap seed (20261220).

Reported estimates:
- common part: log1p(sum of all three raw densities), RR per Q3-Q1 within slice;
- two-kind model (contexts swallowed_error and deep_if): contrast for
  swallowed_error delta = beta_swallowed - beta_deep and for deep_if
  delta = beta_deep - beta_swallowed (the only neighbour in a two-kind model).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np

KINDS = ("swallowed_error", "deep_if", "dep_cycle")
TWO_KINDS = ("swallowed_error", "deep_if")
BOOTSTRAP_SEED = 20261220


def _load(canonical: Path, edited_counts: Path | None):
    rows = [
        row for row in csv.DictReader(canonical.open(encoding="utf-8", newline=""))
        if row["attribution_role"] == "direct_agent" and float(row["touched_loc"]) > 0
    ]
    if edited_counts is None:
        return rows, None
    counts = {
        (row["repo_id"], row["sha"]): row
        for row in csv.DictReader(edited_counts.open(encoding="utf-8", newline=""))
    }
    adjusted = []
    for row in rows:
        entry = counts.get((row["repo_id"], row["sha"]))
        if entry is None:
            raise SystemExit(f"missing edited_in_place row for {row['repo_id']} {row['sha']}")
        for kind in ("swallowed_error", "deep_if"):
            new = int(float(row[f"new_gross_{kind}"]))
            if int(entry[f"new_occurrences_{kind}"]) != new:
                raise SystemExit(
                    f"new occurrence mismatch {row['repo_id']} {row['sha']} {kind}"
                )
        item = dict(row)
        item["new_gross_swallowed_error"] = str(
            float(row["new_gross_swallowed_error"])
            - int(entry["edited_in_place_swallowed_error"])
        )
        item["new_gross_deep_if"] = str(
            float(row["new_gross_deep_if"])
            - int(entry["edited_in_place_deep_if"])
        )
        adjusted.append(item)
    return rows, adjusted


def _fit_fe(y: np.ndarray, X: np.ndarray, group: np.ndarray, offset: np.ndarray,
            max_iter: int = 100) -> np.ndarray:
    """Conditional Poisson FE by closed-form profiling of repository intercepts."""
    k = X.shape[1]
    beta = np.zeros(k)
    ng = int(group.max()) + 1
    for _ in range(max_iter):
        eta = X @ beta + offset
        sum_y = np.bincount(group, y, ng)
        sum_exp = np.bincount(group, np.exp(eta), ng)
        alpha = np.full(ng, -50.0)
        mask = sum_y > 0
        alpha[mask] = np.log(sum_y[mask]) - np.log(sum_exp[mask])
        eta = eta + alpha[group]
        mu = np.exp(np.clip(eta, -50.0, 50.0))
        grad = X.T @ (y - mu)
        sum_w = np.bincount(group, mu, ng)
        xw = np.column_stack([
            np.bincount(group, X[:, j] * mu, ng) for j in range(k)
        ])
        hessian = (
            X.T @ (X * mu[:, None])
            - (xw / np.maximum(sum_w, 1e-300)[:, None]).T @ xw
        )
        try:
            step = np.linalg.solve(hessian + 1e-10 * np.eye(k), grad)
        except np.linalg.LinAlgError as exc:
            raise FloatingPointError("singular Hessian") from exc
        largest = float(np.max(np.abs(step)))
        if largest > 2.0:
            step = step * (2.0 / largest)
        beta = beta + step
        if (not np.all(np.isfinite(beta))) or float(np.max(np.abs(beta))) > 40.0:
            raise FloatingPointError("diverged")
        if float(np.max(np.abs(step))) < 1e-10:
            break
    return beta


def _quantiles(values: list[float]) -> tuple[float, float]:
    ordered = sorted(values)
    n = len(ordered)
    def quantile(p: float) -> float:
        # statistics.quantiles(..., n=4, method="inclusive") interpolation.
        index = p * (n - 1)
        lo = int(math.floor(index))
        hi = int(math.ceil(index))
        if lo == hi:
            return ordered[lo]
        return ordered[lo] * (hi - index) + ordered[hi] * (index - lo)
    return quantile(0.25), quantile(0.75)


def _slice_stats(rows: list[dict[str, Any]], index: np.ndarray,
                 group: np.ndarray, y_common: np.ndarray, y_deep: np.ndarray,
                 y_swallowed: np.ndarray,
                 offset: np.ndarray, cov: np.ndarray, x_common: np.ndarray,
                 x_deep: np.ndarray, gap: float) -> dict[str, float | None]:
    def safe(func):
        try:
            return float(func())
        except (FloatingPointError, OverflowError, np.linalg.LinAlgError, ZeroDivisionError):
            return None
    common_rr = safe(lambda: math.exp(
        _fit_fe(y_common[index], np.column_stack([x_common[index], cov[index]]),
                group, offset[index])[0] * gap
    ))
    design = np.column_stack([x_deep[index, 0], x_deep[index, 1], cov[index]])

    def deep_rr():
        beta = _fit_fe(y_deep[index], design, group, offset[index])
        return math.exp(beta[1] - beta[0])

    def swallowed_rr():
        beta = _fit_fe(y_swallowed[index], design, group, offset[index])
        return math.exp(beta[0] - beta[1])

    return {
        "common_rr": common_rr,
        "swallowed_error_rr": safe(swallowed_rr),
        "deep_if_rr": safe(deep_rr),
    }


def _analyze(rows: list[dict[str, Any]], *, label: str, boot: int,
             seed: int) -> dict[str, Any]:
    n = len(rows)
    repos = sorted({row["repo_id"] for row in rows})
    repo_map = {repo: i for i, repo in enumerate(repos)}
    group = np.array([repo_map[row["repo_id"]] for row in rows], dtype=int)
    offset = np.array([math.log(float(row["added_own_lines"])) for row in rows])
    cov = np.array([
        [math.log(float(row["files_touched"])), math.log(float(row["touched_loc"]))]
        for row in rows
    ])
    raw = {kind: np.array([float(row[f"density_{kind}"]) for row in rows]) for kind in KINDS}
    x_common = np.log1p(sum(raw.values()))
    x_deep = np.column_stack([np.log1p(raw[kind]) for kind in TWO_KINDS])
    y_common = np.array([
        sum(float(row[f"new_gross_{kind}"]) for kind in KINDS) for row in rows
    ])
    y_deep = np.array([float(row["new_gross_deep_if"]) for row in rows])
    y_swallowed = np.array([float(row["new_gross_swallowed_error"]) for row in rows])
    q1, q3 = _quantiles(list(x_common))
    gap = q3 - q1
    all_index = np.arange(n)
    point = _slice_stats(
        rows, all_index, group, y_common, y_deep, y_swallowed, offset, cov,
        x_common, x_deep, gap,
    )
    blocks = [np.where(group == i)[0] for i in range(len(repos))]
    rng = np.random.default_rng(seed)
    samples: dict[str, list[float]] = {
        "common_rr": [], "swallowed_error_rr": [], "deep_if_rr": [],
    }
    failures = 0
    for _ in range(boot):
        pick = rng.integers(0, len(repos), len(repos))
        index = np.concatenate([blocks[p] for p in pick])
        new_group = np.concatenate([
            np.full(len(blocks[p]), j) for j, p in enumerate(pick)
        ])
        replicate = _slice_stats(
            rows, index, new_group, y_common, y_deep, y_swallowed, offset, cov,
            x_common, x_deep, gap,
        )
        if replicate["common_rr"] is None:
            failures += 1
        for key, value in replicate.items():
            if value is not None and math.isfinite(value):
                samples[key].append(value)
    ci: dict[str, Any] = {}
    if boot == 0:
        ci = {"invalid": {"failures": 0, "replicates": 0}}
    elif failures / boot <= 0.025:
        for key, values in samples.items():
            if values:
                ordered = sorted(values)
                m = len(ordered)
                lo_idx = max(0, int(math.floor(0.025 * m)))
                hi_idx = min(m - 1, int(math.ceil(0.975 * m)) - 1)
                ci[key] = {"lo": ordered[lo_idx], "hi": ordered[hi_idx], "n": m}
    else:
        ci = {"invalid": {"failures": failures, "replicates": boot}}
    return {
        "label": label,
        "n_obs": n,
        "n_repos": len(repos),
        "q1": q1,
        "q3": q3,
        "gap": gap,
        "point": point,
        "bootstrap": {"replicates": boot, "seed": seed, "failures": failures, "ci": ci},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--canonical", required=True)
    parser.add_argument("--edited-counts", default=None)
    parser.add_argument("--plan-csv", default=None,
                        help="optional plan CSV; restrict rows to its repo_id set")
    parser.add_argument("--boot", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=BOOTSTRAP_SEED)
    parser.add_argument("--out-json", required=True)
    args = parser.parse_args(argv)
    canonical = Path(args.canonical)
    rows, adjusted = _load(canonical, Path(args.edited_counts) if args.edited_counts else None)
    plan_ids = None
    if args.plan_csv:
        with Path(args.plan_csv).open(encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames is None or "repo_id" not in reader.fieldnames:
                raise SystemExit(f"{args.plan_csv}: plan CSV has no repo_id column")
            plan_ids = {str(row["repo_id"]) for row in reader if row.get("repo_id")}
        rows = [row for row in rows if str(row["repo_id"]) in plan_ids]
        if adjusted is not None:
            adjusted = [row for row in adjusted if str(row["repo_id"]) in plan_ids]
    output: dict[str, Any] = {
        "canonical": args.canonical,
        "plan_csv": args.plan_csv,
        "seed": args.seed,
        "boot": args.boot,
        "models": {},
    }
    for sensitivity, data in (("primary", rows),
                              ("without_edited", adjusted)):
        if data is None:
            continue
        output["models"][sensitivity] = {}
        present = {row["lang_group"] for row in data}
        languages = ["all"] + [lang for lang in ("go", "java") if lang in present]
        for lang in languages:
            subset = data if lang == "all" else [
                row for row in data if row["lang_group"] == lang
            ]
            output["models"][sensitivity][lang] = _analyze(
                subset, label=f"{sensitivity}:{lang}", boot=args.boot, seed=args.seed,
            )
    out_path = Path(args.out_json)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        key: {
            lang: {
                "common": model["point"]["common_rr"],
                "swallowed_error": model["point"]["swallowed_error_rr"],
                "deep_if": model["point"]["deep_if_rr"],
                "failures": model["bootstrap"]["failures"],
            } for lang, model in slice_map.items()
        } for key, slice_map in output["models"].items()
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
