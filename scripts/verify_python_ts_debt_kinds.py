"""Independent NumPy point-estimate check for the frozen #031 FE designs.

This is deliberately small and separate from scripts/within_repo_analysis.py:
the implementation uses explicit Poisson fixed-effect profiling with NumPy and
prints point estimates for the frozen outcome-specific diagonal designs.  It
checks point estimates only; percentile bootstrap intervals are produced by the
main #031 model command.
"""
from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path
from typing import Sequence

import numpy as np

PYTHON_COMMON = (
    "bare_except", "broad_except_silent", "deep_if", "dep_cycle",
    "read_default", "call_without_deadline", "env_in_rule",
)
TS_COMMON = (
    "caught_hidden", "deep_if", "dep_cycle", "read_default",
    "call_without_deadline", "env_in_rule",
)
PYTHON_BASE = (
    "bare_except", "broad_except_silent", "deep_if", "dep_cycle",
    "read_default", "env_in_rule", "untyped_public",
)
TS_BASE = (
    "caught_hidden", "deep_if", "dep_cycle", "read_default",
    "call_without_deadline", "env_in_rule", "explicit_any",
    "as_on_external", "non_null_assertion",
)
PYTHON_TARGETS = {
    "broad_except_silent": PYTHON_BASE,
    "read_default": (
        "bare_except", "broad_except_silent", "deep_if", "dep_cycle",
        "read_default", "env_in_rule", "mutable_default", "untyped_public",
    ),
    "env_in_rule": PYTHON_BASE,
    "untyped_public": (
        "broad_except_silent", "deep_if", "dep_cycle", "read_default",
        "env_in_rule", "untyped_public",
    ),
}
TS_TARGETS = {
    kind: TS_BASE
    for kind in (
        "caught_hidden", "explicit_any", "as_on_external",
        "non_null_assertion", "call_without_deadline", "env_in_rule",
    )
}
TS_TARGETS["read_default"] = TS_BASE + ("ts_ignore",)
NEW_KINDS = {
    "python": (
        "bare_except", "broad_except_silent", "mutable_default",
        "untyped_public", "read_default", "call_without_deadline", "env_in_rule",
    ),
    "ts_js": (
        "caught_hidden", "explicit_any", "as_on_external", "non_null_assertion",
        "ts_ignore", "read_default", "call_without_deadline", "env_in_rule",
    ),
}


def load_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def load_old_edited(path: Path) -> dict[tuple[str, str], int]:
    output: dict[tuple[str, str], int] = {}
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            output[(row["repo_id"], row["sha"])] = int(row["edited_in_place_deep_if"])
    return output


def without_edited(rows: list[dict[str, str]], old_edited: dict[tuple[str, str], int],
                   lang: str) -> list[dict[str, str]]:
    output = []
    for row in rows:
        item = dict(row)
        key = (row["repo_id"], row["sha"])
        item["new_gross_deep_if"] = str(float(row["new_gross_deep_if"]) - old_edited[key])
        for kind in NEW_KINDS[lang]:
            item[f"new_gross_{kind}"] = str(
                float(row[f"new_gross_{kind}"]) - float(row[f"edited_in_place_{kind}"])
            )
        output.append(item)
    return output


def fit_fe_poisson(y: np.ndarray, x: np.ndarray, groups: np.ndarray,
                   offset: np.ndarray) -> np.ndarray:
    count = x.shape[1]
    beta = np.zeros(count)
    for _iteration in range(100):
        eta = x @ beta + offset
        group_count = groups.max() + 1
        sum_y = np.bincount(groups, y, group_count)
        sum_exp = np.bincount(groups, np.exp(eta), group_count)
        alpha = np.full(group_count, -50.0)
        nonzero = sum_y > 0
        alpha[nonzero] = np.log(sum_y[nonzero]) - np.log(sum_exp[nonzero])
        eta = eta + alpha[groups]
        mu = np.exp(np.clip(eta, -50, 50))
        grad = x.T @ (y - mu)
        sum_w = np.bincount(groups, mu, group_count)
        xw = np.column_stack([
            np.bincount(groups, x[:, j] * mu, group_count)
            for j in range(x.shape[1])
        ])
        hessian = x.T @ (x * mu[:, None]) - (
            xw / np.maximum(sum_w, 1e-300)[:, None]
        ).T @ xw
        step = np.linalg.solve(hessian + 1e-10 * np.eye(hessian.shape[0]), grad)
        largest = np.max(np.abs(step))
        if largest > 2:
            step = step * 2 / largest
        beta = beta + step
        if not np.all(np.isfinite(beta)) or np.max(np.abs(beta)) > 40:
            raise FloatingPointError("diverged")
        if np.max(np.abs(step)) < 1e-10:
            break
    return beta[:count]


def arrays(rows: Sequence[dict[str, str]]):
    repos = sorted({row["repo_id"] for row in rows}, key=int)
    repo_index = {repo: index for index, repo in enumerate(repos)}
    groups = np.array([repo_index[row["repo_id"]] for row in rows])
    offset = np.array([math.log(float(row["added_own_lines"])) for row in rows])
    covariates = np.array([
        [math.log(float(row["files_touched"])), math.log(float(row["touched_loc"]))]
        for row in rows
    ])
    return groups, offset, covariates


def check_language(rows: list[dict[str, str]], lang: str) -> None:
    common = PYTHON_COMMON if lang == "python" else TS_COMMON
    targets = PYTHON_TARGETS if lang == "python" else TS_TARGETS
    groups, offset, covariates = arrays(rows)
    dose = np.log1p(np.array([
        sum(float(row[f"density_{kind}"]) for kind in common)
        for row in rows
    ]))
    outcome = np.array([
        sum(float(row[f"new_gross_{kind}"]) for kind in common)
        for row in rows
    ])
    q1, q3 = np.percentile(dose, 25), np.percentile(dose, 75)
    beta = fit_fe_poisson(outcome, np.column_stack([dose, covariates]), groups, offset)
    print(f"{lang} common {math.exp(beta[0] * (q3 - q1)):.12f} gap {q3 - q1:.12f}")
    for target, kinds in targets.items():
        densities = np.column_stack([
            [math.log1p(float(row[f"density_{kind}"])) for row in rows]
            for kind in kinds
        ])
        y = np.array([float(row[f"new_gross_{target}"]) for row in rows])
        event_repos = len({
            row["repo_id"] for row in rows if float(row[f"new_gross_{target}"]) > 0
        })
        if y.sum() < 20 or event_repos < 10:
            print(f"{lang} {target} sparse {int(y.sum())}/{event_repos}")
            continue
        beta = fit_fe_poisson(y, np.column_stack([densities, covariates]), groups, offset)
        own = kinds.index(target)
        delta = beta[own] - sum(
            beta[index] for index in range(len(kinds)) if index != own
        ) / (len(kinds) - 1)
        print(f"{lang} {target} {math.exp(delta):.12f} delta {delta:.12f}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("language", choices=("python", "ts_js"))
    parser.add_argument("--rows", default="data/mimicry/python_ts_debt_kinds_2026-12-20_rows.csv")
    parser.add_argument("--old-edited", default="data/mimicry/wave1_main_edited_in_place_overrides_2026-12-20.csv")
    parser.add_argument("--without-edited", action="store_true")
    parser.add_argument(
        "--drop-repo", action="append", default=[],
        help="exclude repo_id; repeatable, for post hoc sensitivity checks",
    )
    args = parser.parse_args()
    dropped = set(args.drop_repo)
    rows = [
        row for row in load_rows(Path(args.rows))
        if row["lang_group"] == args.language and row["repo_id"] not in dropped
    ]
    if args.without_edited:
        rows = without_edited(rows, load_old_edited(Path(args.old_edited)), args.language)
    check_language(rows, args.language)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
