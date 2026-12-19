#!/usr/bin/env python3
"""Power and run-count estimate for the controlled clean/dirty experiment (#011).

Frozen empirical inputs come from wave 1 of the #003/#012 analysis (direct-agent
commits, clean context): ``new_gross`` rates per 1000 added own lines and NB2
overdispersion theta.  Design blocks are fixed (base, task, agent, repeat);
within a block clean and dirty runs are paired.  The planning scenarios span
RR=1.5..3.0 because the prior C++ observational work saw ~1.58x dirty/clean
(1.74x inherited) while wave 1 observed 2.81-3.86x observational contrasts.

Usage:
  python scripts/experiment_power.py --seed 20261219 --reps 200 \
      --out reports/experiments/power_2026-12-19.json
"""
from __future__ import annotations

import argparse
import json
import math
import random
from dataclasses import dataclass
from statistics import NormalDist
from typing import Any

KINDS = ("total", "swallowed_error", "deep_if", "dep_cycle")
FROZEN_WAVE1_RATES_PER_1000 = {
    "total": 1.9943867356121967,
    "swallowed_error": 0.7416983175460272,
    "deep_if": 1.2279015848319834,
    "dep_cycle": 0.024786833234186,
}
FROZEN_WAVE1_THETA_CLEAN = {
    "total": 0.29,
    "swallowed_error": 0.393,
    "deep_if": 0.145,
    "dep_cycle": 3.948,
}
DEFAULT_TASKS = 9          # 3 bases * 3 tasks in data/experiments/manifest.json
DEFAULT_AGENTS = 2
DEFAULT_CONDITIONS = 5
DEFAULT_REPEATS_GRID = (2, 3, 5, 10, 20)
DEFAULT_LINES_GRID = (50, 100, 200)
DEFAULT_RR_GRID = (1.5, 2.0, 3.0)
Z_ALPHA = 1.959963984540054  # 95% two-sided CI / one-sided 0.025 threshold
Z_POWER = 0.8416212335729143
UNFINISHED_FRACTION = 0.20


@dataclass(frozen=True)
class CountModel:
    rate_per_1000_lines: float
    theta: float

    def mean(self, lines: float) -> float:
        return self.rate_per_1000_lines * lines / 1000.0

    def variance(self, mean: float) -> float:
        if mean <= 0.0:
            return 0.0
        return mean + mean * mean / self.theta


def nb_count(rng: random.Random, mean: float, theta: float) -> int:
    if mean <= 0.0:
        return 0
    if theta > 1e5:
        lam = mean
    else:
        lam = rng.gammavariate(theta, mean / theta)
    # Knuth Poisson for small lam; normal approximation for large lam.
    if lam > 30.0:
        value = round(rng.gauss(lam, math.sqrt(lam)))
        return max(0, int(value))
    limit = math.exp(-lam)
    k = 0
    p = 1.0
    while True:
        k += 1
        p *= rng.random()
        if p <= limit:
            return k - 1


def paired_power(model: CountModel, rr: float, pairs: int, lines: float,
                 *, seed: int, reps: int, alpha: float = 0.025,
                 unfinished: float = 0.0) -> dict[str, Any]:
    """Monte-Carlo power of the paired difference-in-counts test (NB2 draws)."""
    rng = random.Random(seed)
    mu0 = model.mean(lines)
    mu1 = mu0 * rr
    rejections = 0
    valid = 0
    for _ in range(reps):
        differences = []
        for _pair in range(pairs):
            y0 = nb_count(rng, mu0, model.theta)
            y1 = nb_count(rng, mu1, model.theta)
            if unfinished > 0.0:
                if rng.random() < unfinished:
                    y0 = 0
                if rng.random() < unfinished:
                    y1 = 0
            differences.append(y1 - y0)
        mean_d = sum(differences) / pairs
        variance = sum((d - mean_d) ** 2 for d in differences) / max(1, pairs - 1)
        se = math.sqrt(variance / pairs)
        if se == 0.0:
            z = 0.0 if mean_d == 0.0 else (99.0 if mean_d > 0 else -99.0)
        else:
            z = mean_d / se
        valid += 1
        if z > Z_ALPHA:
            rejections += 1
    return {
        "pairs": pairs,
        "reps": reps,
        "power": round(rejections / reps, 3) if reps else None,
        "valid_reps": valid,
    }


def analytic_pairs(model: CountModel, rr: float, lines: float, *,
                   power: float = 0.8, alpha: float = 0.025,
                   unfinished: float = 0.0) -> int | None:
    """Approximate paired NB2 pairs needed for a two-sided/one-sided test."""
    mu0 = model.mean(lines)
    mu1 = mu0 * rr
    keep = 1.0 - unfinished
    if keep <= 0.0:
        return None
    m0, m1 = keep * mu0, keep * mu1
    # Mixture Var(B*Y) = (1-p)E[Y^2] - ((1-p)E[Y])^2
    v0 = keep * (mu0 + mu0 * mu0 / model.theta) - m0 * m0
    v1 = keep * (mu1 + mu1 * mu1 / model.theta) - m1 * m1
    delta = m1 - m0
    if delta <= 0.0:
        return None
    z_alpha = NormalDist().inv_cdf(1.0 - alpha)
    z_beta = NormalDist().inv_cdf(power)
    pairs = ((z_alpha + z_beta) ** 2 * (v0 + v1)) / (delta * delta)
    return int(math.ceil(pairs))


def required_runs(pairs: int, *, tasks: int, agents: int, conditions: int,
                  task_condition_cells: int | None = None) -> dict[str, Any]:
    repeats = int(math.ceil(pairs / (tasks * agents)))
    cells = tasks * conditions if task_condition_cells is None else task_condition_cells
    return {
        "required_pairs": pairs,
        "repeats_per_cell": repeats,
        "task_condition_cells": cells,
        "runs_full_design": cells * agents * repeats,
        "runs_clean_and_dirty_only": tasks * agents * 2 * repeats,
    }


def build_report(*, seed: int = 20261219, reps: int = 200,
                 lines_grid: tuple[float, ...] = DEFAULT_LINES_GRID,
                 repeats_grid: tuple[int, ...] = DEFAULT_REPEATS_GRID,
                 rr_grid: tuple[float, ...] = DEFAULT_RR_GRID,
                 tasks: int = DEFAULT_TASKS, agents: int = DEFAULT_AGENTS,
                 conditions: int = DEFAULT_CONDITIONS,
                 task_condition_cells: int | None = None,
                 unfinished_grid: tuple[float, ...] = (0.0, UNFINISHED_FRACTION),
                 pilot_measurements: dict[str, Any] | None = None,
                 schema: str = "experiment_power_2026-12-19") -> dict[str, Any]:
    models = {
        kind: CountModel(FROZEN_WAVE1_RATES_PER_1000[kind],
                         FROZEN_WAVE1_THETA_CLEAN[kind])
        for kind in KINDS
    }
    cells = tasks * conditions if task_condition_cells is None else task_condition_cells
    report: dict[str, Any] = {
        "schema": schema,
        "seed": seed,
        "reps": reps,
        "tasks": tasks,
        "agents": agents,
        "conditions": conditions,
        "task_condition_cells": cells,
        "frozen_wave1_rates_per_1000_lines": FROZEN_WAVE1_RATES_PER_1000,
        "frozen_wave1_theta_clean": FROZEN_WAVE1_THETA_CLEAN,
        "alpha_one_sided": 0.025,
        "unfinished_fraction_sensitivity": UNFINISHED_FRACTION,
        "unfinished_grid": list(unfinished_grid),
        "power_grid": [],
        "required_pairs_analytic": [],
    }
    if pilot_measurements is not None:
        report["pilot_measurements"] = pilot_measurements
    for lines in lines_grid:
        for rr in rr_grid:
            for kind in KINDS:
                model = models[kind]
                for repeats in repeats_grid:
                    pairs = tasks * agents * repeats
                    sim = paired_power(model, rr, pairs, lines, seed=seed + repeats,
                                       reps=reps)
                    report["power_grid"].append({
                        "kind": kind, "lines": lines, "rr": rr,
                        "repeats": repeats,
                        "runs_full_design": cells * agents * repeats,
                        **sim,
                    })
                for unfinished in unfinished_grid:
                    pairs = analytic_pairs(model, rr, lines, unfinished=unfinished)
                    if pairs is None:
                        continue
                    report["required_pairs_analytic"].append({
                        "kind": kind, "lines": lines, "rr": rr,
                        "unfinished_fraction": unfinished,
                        **required_runs(pairs, tasks=tasks, agents=agents,
                                        conditions=conditions,
                                        task_condition_cells=task_condition_cells),
                    })
    return report


def pilot_measurements_from_summary(summary: dict[str, Any]) -> dict[str, Any]:
    """Summarize the #011 pilot summary into per-run planning measurements."""
    runs = int(summary["runs"])
    lines = float(summary["added_own_lines"])
    tokens = float(summary["tokens"])
    duration = float(summary["duration_seconds"])
    return {
        "runs": runs,
        "unfinished": int(summary["unfinished"]),
        "unfinished_fraction": float(summary["unfinished_fraction"]),
        "added_own_lines_total": lines,
        "lines_per_run_mean": round(lines / runs, 4),
        "tokens_total": tokens,
        "tokens_per_run_mean": round(tokens / runs, 3),
        "duration_seconds_total": round(duration, 3),
        "duration_seconds_per_run_mean": round(duration / runs, 3),
        "cost_usd": float(summary.get("total_cost_usd", 0.0)),
        "billing_sources": summary.get("billing_sources", []),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261219)
    parser.add_argument("--reps", type=int, default=200)
    parser.add_argument("--lines", nargs="+", type=float, default=list(DEFAULT_LINES_GRID))
    parser.add_argument("--rr", nargs="+", type=float, default=list(DEFAULT_RR_GRID))
    parser.add_argument("--repeats", nargs="+", type=int, default=list(DEFAULT_REPEATS_GRID))
    parser.add_argument("--tasks", type=int, default=DEFAULT_TASKS)
    parser.add_argument("--agents", type=int, default=DEFAULT_AGENTS)
    parser.add_argument("--conditions", type=int, default=DEFAULT_CONDITIONS)
    parser.add_argument("--task-condition-cells", type=int, default=None)
    parser.add_argument("--unfinished", nargs="+", type=float, default=[0.0, UNFINISHED_FRACTION])
    parser.add_argument("--pilot-summary", default=None)
    parser.add_argument("--schema", default="experiment_power_2026-12-19")
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    pilot = None
    if args.pilot_summary:
        with open(args.pilot_summary, encoding="utf-8") as fh:
            pilot = pilot_measurements_from_summary(json.load(fh))
    report = build_report(seed=args.seed, reps=args.reps,
                          lines_grid=tuple(args.lines), repeats_grid=tuple(args.repeats),
                          rr_grid=tuple(args.rr), tasks=args.tasks, agents=args.agents,
                          conditions=args.conditions,
                          task_condition_cells=args.task_condition_cells,
                          unfinished_grid=tuple(args.unfinished),
                          pilot_measurements=pilot, schema=args.schema)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        from pathlib import Path
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
