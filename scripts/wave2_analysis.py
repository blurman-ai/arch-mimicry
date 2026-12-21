#!/usr/bin/env python3
"""#032 registered analyses for the frozen wave-2 complex_condition scan.

Implements exactly the analyses pre-registered in the freeze card
(docs/research/jev_kind_card_complex_condition_w2_032.md), nothing else:

  1. conditional Poisson with repository FE per language;
  2. species-specificity delta (own minus mean of other-kind coefficients);
  3. cluster bootstrap over repositories (200 replicates);
  4. within-repo placebo permutation of exposure (100 replicates);
  5. new/existing file split of the outcome;
  6. positive control: explicit_any in TS/JS through the same machinery
     (from the frozen #031 rows).
"""
from __future__ import annotations

import csv
import json
import math
import multiprocessing
import random
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
SRC = ROOT / "src"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import fit_mimicry as fm  # noqa: E402
import mimicry_analysis as ma  # noqa: E402
import within_repo_analysis as wra  # noqa: E402

KIND = "complex_condition"
CONTROL_KINDS = ("swallowed_error", "deep_if")
SEED = 20261221
BOOT_REPLICATES = 200
PLACEBO_REPLICATES = 100

TEXT_COLUMNS = {"repo_id", "lang_group", "sha", "full_name", "committed_at"}


def _read_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", newline="") as fh:
        for raw in csv.DictReader(fh):
            row: dict[str, Any] = {}
            for key, value in raw.items():
                if key in TEXT_COLUMNS or value == "":
                    row[key] = value
                    continue
                try:
                    row[key] = float(value)
                except ValueError:
                    row[key] = value
            rows.append(row)
    return rows


def _design(rows: Sequence[dict[str, Any]], outcome_col: str,
            density_cols: Sequence[str]) -> dict[str, Any]:
    y = [float(row[outcome_col]) for row in rows]
    x = [
        [math.log1p(float(row[col])) for col in density_cols]
        + [math.log(float(row["files_touched"])), math.log(float(row["touched_loc"]))]
        for row in rows
    ]
    names = tuple(f"density_{col}" for col in density_cols) + (
        "log_files_touched", "log_touched_loc",
    )
    offset = [math.log(max(float(row["added_own_lines"]), 1.0)) for row in rows]
    repos = [str(row["repo_id"]) for row in rows]
    return {"y": y, "x": x, "names": names, "offset": offset, "repos": repos}


def _fit_design(design: dict[str, Any]) -> wra.ConditionalPoissonFit:
    return wra.fit_conditional_poisson_design(
        design["y"], design["x"], design["names"], design["offset"], design["repos"],
    )


def _summarize_fit(fit: wra.ConditionalPoissonFit, own_name: str,
                   other_names: Sequence[str]) -> dict[str, Any]:
    own = fit.coefficient(own_name)
    others = [fit.coefficient(name) for name in other_names]
    delta = own - sum(others) / len(others) if others else own
    return {
        "beta_own": own,
        "beta_others": dict(zip(other_names, others)),
        "delta_species": delta,
        "events": fit.events,
        "n_obs": fit.n_obs,
        "n_effective_repos": fit.n_effective_repos,
        "converged": fit.converged,
    }


# --------------------------------------------------------------- bootstrap

def _boot_worker(task: tuple[int, list[dict[str, Any]], str, str]) -> dict[str, float | None]:
    replicate, rows, outcome_col, own_col = task
    rng = random.Random(SEED * 1000 + replicate)
    by_repo: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_repo[str(row["repo_id"])].append(row)
    repo_ids = sorted(by_repo)
    sampled = [rng.choice(repo_ids) for _ in repo_ids]
    boot_rows: list[dict[str, Any]] = []
    for draw, repo_id in enumerate(sampled):
        for row in by_repo[repo_id]:
            item = dict(row)
            item["repo_id"] = f"{repo_id}#{draw}"
            boot_rows.append(item)
    density_cols = [f"density_{KIND}"] + [f"density_{k}" for k in CONTROL_KINDS]
    design = _design(boot_rows, outcome_col, density_cols)
    try:
        fit = _fit_design(design)
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError, OverflowError):
        return {"beta": None, "delta": None}
    own = fit.coefficient(f"density_density_{KIND}")
    others = [fit.coefficient(f"density_density_{k}") for k in CONTROL_KINDS]
    return {"beta": own, "delta": own - sum(others) / len(others)}


def run_bootstrap(rows: list[dict[str, Any]], outcome_col: str,
                  workers: int) -> dict[str, Any]:
    tasks = [(rep, rows, outcome_col, KIND) for rep in range(BOOT_REPLICATES)]
    if workers <= 1:
        results = [_boot_worker(task) for task in tasks]
    else:
        context = multiprocessing.get_context("fork")
        with context.Pool(processes=workers) as pool:
            results = pool.map(_boot_worker, tasks, chunksize=1)
    betas = sorted(r["beta"] for r in results if r["beta"] is not None)
    deltas = sorted(r["delta"] for r in results if r["delta"] is not None)

    def stats(values: list[float]) -> dict[str, Any]:
        if len(values) < 10:
            return {"replicates_ok": len(values)}
        n = len(values)
        mean = sum(values) / n
        sd = (sum((v - mean) ** 2 for v in values) / (n - 1)) ** 0.5
        return {
            "replicates_ok": n,
            "mean": mean,
            "sd": sd,
            "ci_lo": values[int(0.025 * n)],
            "ci_hi": values[min(int(0.975 * n), n - 1)],
            "share_positive": sum(1 for v in values if v > 0) / n,
        }

    return {"beta": stats(betas), "delta": stats(deltas)}


# ---------------------------------------------------------------- placebo

def run_placebo(rows: list[dict[str, Any]], outcome_col: str,
                observed_beta: float) -> dict[str, Any]:
    density_cols = [f"density_{KIND}"] + [f"density_{k}" for k in CONTROL_KINDS]
    by_repo: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        by_repo[str(row["repo_id"])].append(index)
    repo_blocks = [by_repo[repo] for repo in sorted(by_repo)]
    rng = random.Random(SEED)
    permuted_betas: list[float] = []
    failures = 0
    for replicate in range(PLACEBO_REPLICATES):
        perm_rows = [dict(row) for row in rows]
        for block in repo_blocks:
            order = list(block)
            rng.shuffle(order)
            for target, source in zip(block, order):
                for col in density_cols:
                    perm_rows[target][col] = rows[source][col]
        design = _design(perm_rows, outcome_col, density_cols)
        try:
            fit = _fit_design(design)
            permuted_betas.append(fit.coefficient(f"density_density_{KIND}"))
        except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError, OverflowError):
            failures += 1
    exceeded = sum(1 for beta in permuted_betas if beta >= observed_beta)
    return {
        "replicates": len(permuted_betas),
        "failures": failures,
        "mean": sum(permuted_betas) / len(permuted_betas) if permuted_betas else None,
        "max": max(permuted_betas) if permuted_betas else None,
        "observed": observed_beta,
        "exceeded": exceeded,
        "passed": exceeded <= 2,
    }


# ------------------------------------------------------------------ driver

def analyze_language(rows: list[dict[str, Any]], lang: str, workers: int) -> dict[str, Any]:
    outcome = f"new_gross_without_edited_{KIND}"
    density_cols = [f"density_{KIND}"] + [f"density_{k}" for k in CONTROL_KINDS]
    design = _design(rows, outcome, density_cols)
    result: dict[str, Any] = {"language": lang, "rows": len(rows),
                              "repos": len({str(r["repo_id"]) for r in rows})}
    try:
        fit = _fit_design(design)
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError, OverflowError) as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result
    own_name = f"density_density_{KIND}"
    other_names = [f"density_density_{k}" for k in CONTROL_KINDS]
    result["main"] = _summarize_fit(fit, own_name, other_names)
    observed_beta = result["main"]["beta_own"]
    # file split outcomes
    for split, col in (("new_file", f"new_file_{KIND}"),
                       ("existing_file", None)):
        if col is None:
            continue
        split_design = _design(rows, col, density_cols)
        try:
            split_fit = _fit_design(split_design)
            result[f"split_{split}"] = _summarize_fit(split_fit, own_name, other_names)
        except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError, OverflowError) as exc:
            result[f"split_{split}"] = {"error": f"{type(exc).__name__}: {exc}"}
    # existing-file net outcome: gross minus new-file minus edited, synthesized
    for row in rows:
        row["_existing_net"] = max(
            float(row[f"new_gross_{KIND}"]) - float(row[f"new_file_{KIND}"])
            - float(row[f"edited_in_place_{KIND}"]),
            0.0,
        )
    existing_design = _design(rows, "_existing_net", density_cols)
    try:
        existing_fit = _fit_design(existing_design)
        result["split_existing_file"] = _summarize_fit(existing_fit, own_name, other_names)
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError, OverflowError) as exc:
        result["split_existing_file"] = {"error": f"{type(exc).__name__}: {exc}"}
    print(f"{lang}: main fit done, bootstrap...", flush=True)
    result["bootstrap"] = run_bootstrap(rows, outcome, workers)
    print(f"{lang}: bootstrap done, placebo...", flush=True)
    result["placebo"] = run_placebo(rows, outcome, observed_beta)
    return result


def positive_control(workers: int) -> dict[str, Any]:
    """explicit_any in TS/JS through the same conditional-Poisson machinery."""
    rows_path = Path(
        "/home/localadm/projects/arch-mimicry/tmp/worktrees/031/data/mimicry/"
        "python_ts_debt_kinds_2026-12-20_rows.csv"
    )
    if not rows_path.exists():
        return {"error": f"#031 rows not found: {rows_path}"}
    rows = [
        row for row in _read_rows(rows_path)
        if row.get("lang_group") == "ts_js"
    ]
    for row in rows:
        try:
            row["new_gross_without_edited_explicit_any"] = (
                float(row["new_gross_explicit_any"]) - float(row["edited_in_place_explicit_any"])
            )
        except (KeyError, ValueError):
            pass
    density_cols = ["density_explicit_any", "density_swallowed_error", "density_deep_if"]
    design = _design(rows, "new_gross_without_edited_explicit_any", density_cols)
    try:
        fit = _fit_design(design)
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError, OverflowError) as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    own = fit.coefficient("density_density_explicit_any")
    others = [
        fit.coefficient("density_density_swallowed_error"),
        fit.coefficient("density_density_deep_if"),
    ]
    return {
        "beta_own": own,
        "delta_species": own - sum(others) / len(others),
        "events": fit.events,
        "n_obs": fit.n_obs,
        "rows": len(rows),
        "note": "positive control: instrument must see the known explicit_any effect",
    }


def main() -> int:
    rows_path = ROOT / "data" / "mimicry" / "wave2_complex_condition_032_rows.csv"
    rows = _read_rows(rows_path)
    workers = 12
    output: dict[str, Any] = {
        "task": "032", "seed": SEED,
        "boot_replicates": BOOT_REPLICATES,
        "placebo_replicates": PLACEBO_REPLICATES,
        "by_language": {},
    }
    for lang in ("python", "ts_js", "java"):
        subset = [row for row in rows if row.get("lang_group") == lang]
        if not subset:
            output["by_language"][lang] = {"error": "no rows"}
            continue
        print(f"{lang}: {len(subset)} rows", flush=True)
        output["by_language"][lang] = analyze_language(subset, lang, workers)
        print(f"{lang}: done", flush=True)
    output["positive_control_explicit_any"] = positive_control(workers)
    out_path = ROOT / "data" / "mimicry" / "wave2_complex_condition_032_analysis.json"
    out_path.write_text(
        json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        lang: {
            "beta": res.get("main", {}).get("beta_own"),
            "delta": res.get("main", {}).get("delta_species"),
            "boot_ci": [
                res.get("bootstrap", {}).get("beta", {}).get("ci_lo"),
                res.get("bootstrap", {}).get("beta", {}).get("ci_hi"),
            ],
            "placebo_exceeded": res.get("placebo", {}).get("exceeded"),
        }
        for lang, res in output["by_language"].items()
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
