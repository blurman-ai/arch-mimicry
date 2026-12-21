"""Diagnostics for #031 follow-up tasks.

Reproduces the numbers behind the task list in
reports/mimicry/python_ts_debt_kinds_full_2026-12-20.md:
  * within/between variance share of log1p dose and concentration for
    TypeScript/JS kinds (the explicit_any placebo diagnosis);
  * dose side and post-edit event mass of untyped_public inside its target
    population (requires_typed repositories).

Reads only committed artifacts plus the inventory rules JSON produced by
scripts/python_ts_debt_inventory.py (tmp/031_inventory/rules_python.json).
Writes data/mimicry/python_ts_debt_kinds_2026-12-20_diagnostics.json.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path

TS_KINDS = [
    "caught_hidden", "explicit_any", "as_on_external", "non_null_assertion",
    "ts_ignore", "read_default", "call_without_deadline", "env_in_rule",
]

ROWS = Path("data/mimicry/python_ts_debt_kinds_2026-12-20_rows.csv")
MODELS = Path("data/mimicry/python_ts_debt_kinds_2026-12-20_model_summary.json")
OUT = Path("data/mimicry/python_ts_debt_kinds_2026-12-20_diagnostics.json")


def _f(row: dict[str, str], key: str) -> float:
    value = row.get(key, "")
    return float(value) if value not in ("", "None") else 0.0


def _ts_diagnostics(rows: list[dict[str, str]], models: dict) -> dict:
    ts = [r for r in rows if r["lang_group"] == "ts_js"]
    result: dict[str, dict] = {}
    for kind in TS_KINDS:
        xs = [math.log1p(_f(r, f"density_{kind}")) for r in ts]
        ys = [_f(r, f"new_gross_{kind}") for r in ts]
        by_repo: dict[str, list[float]] = defaultdict(list)
        for r, x in zip(ts, xs):
            by_repo[r["repo_id"]].append(x)
        mean = sum(xs) / len(xs)
        total = sum((x - mean) ** 2 for x in xs)
        within = 0.0
        for values in by_repo.values():
            m = sum(values) / len(values)
            within += sum((x - m) ** 2 for x in values)
        densities = sorted((_f(r, f"density_{kind}") for r in ts), reverse=True)
        dose_sum = sum(densities)
        events_by_repo: dict[str, float] = defaultdict(float)
        for r, y in zip(ts, ys):
            if y:
                events_by_repo[r["repo_id"]] += y
        events = sum(ys)
        kind_out = {
            "rows_dose_positive": sum(1 for x in densities if x > 0),
            "rows_total": len(ts),
            "events": int(events),
            "event_repos": len(events_by_repo),
            "within_variance_share_log1p_dose": (
                within / total if total else 0.0
            ),
            "top3_rows_dose_share": (
                sum(densities[:3]) / dose_sum if dose_sum else 0.0
            ),
            "top1_repo_event_share": (
                max(events_by_repo.values()) / events if events else 0.0
            ),
            "placebo": {},
        }
        for slice_name in ("primary", "without_edited"):
            block = models["languages"]["ts_js"][slice_name]
            placebo = block["placebo"].get(f"kind_{kind}_rr")
            observed = block["kinds"].get(kind, {}).get("rr")
            if placebo and "lo" in placebo:
                kind_out["placebo"][slice_name] = {
                    "observed_rr": observed,
                    "perm_lo": placebo["lo"],
                    "perm_hi": placebo["hi"],
                    "perm_median": placebo["median"],
                    "perm_width": placebo["hi"] - placebo["lo"],
                }
        result[kind] = kind_out
    return result


def _untyped_diagnostics(rows: list[dict[str, str]], requires_typed: set[str]) -> dict:
    py = [
        r for r in rows
        if r["lang_group"] == "python" and r["repo_id"] in requires_typed
    ]
    dose_positive = [r for r in py if _f(r, "density_untyped_public") > 0]
    by_repo: dict[str, list[float]] = defaultdict(list)
    for r in py:
        by_repo[r["repo_id"]].append(_f(r, "density_untyped_public"))
    events_by_repo: dict[str, dict[str, float]] = defaultdict(
        lambda: {"gross": 0.0, "without_edited": 0.0}
    )
    for r in py:
        events_by_repo[r["repo_id"]]["gross"] += _f(r, "new_gross_untyped_public")
        events_by_repo[r["repo_id"]]["without_edited"] += _f(
            r, "new_gross_without_edited_untyped_public"
        )
    we_by_repo = {
        repo: int(v["without_edited"])
        for repo, v in events_by_repo.items() if v["without_edited"] > 0
    }
    return {
        "requires_typed_repos": len(requires_typed),
        "rows": len(py),
        "rows_dose_positive": len(dose_positive),
        "repos_dose_positive": len({r["repo_id"] for r in dose_positive}),
        "repos_within_dose_range_positive": sum(
            1 for values in by_repo.values() if max(values) - min(values) > 0
        ),
        "events_gross": int(sum(v["gross"] for v in events_by_repo.values())),
        "events_without_edited": int(sum(we_by_repo.values())),
        "repos_with_without_edited_events": len(we_by_repo),
        "without_edited_events_by_repo": dict(
            sorted(we_by_repo.items(), key=lambda item: -item[1])
        ),
        "sparse_outcome_rule": {
            "min_events": 20, "min_event_repos": 10,
            "passes": len(we_by_repo) >= 10
            and sum(we_by_repo.values()) >= 20,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules", type=Path,
                        default=Path("tmp/031_inventory/rules_python.json"))
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    rows = list(csv.DictReader(ROWS.open()))
    models = json.loads(MODELS.read_text())
    rules = json.loads(args.rules.read_text())
    requires_typed = {
        item["repo_id"] for item in rules
        if item.get("typed_defs") or item.get("selects_ann")
    }
    output = {
        "inputs": {
            "rows": str(ROWS), "models": str(MODELS), "rules": str(args.rules),
        },
        "ts_js": _ts_diagnostics(rows, models),
        "untyped_public_target_population": _untyped_diagnostics(rows, requires_typed),
    }
    args.out.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n")
    print(f"wrote {args.out}")
    for kind in TS_KINDS:
        item = output["ts_js"][kind]
        pl = item["placebo"].get("primary", {})
        print(
            f"{kind:24s} within {100*item['within_variance_share_log1p_dose']:5.1f}%"
            f" dose>0 {item['rows_dose_positive']:5d}"
            f" perm width {pl.get('perm_width', float('nan')):6.3f}"
        )
    untyped = output["untyped_public_target_population"]
    print(
        "untyped_public target population:"
        f" rows {untyped['rows']}, dose>0 rows {untyped['rows_dose_positive']},"
        f" within-range repos {untyped['repos_within_dose_range_positive']},"
        f" without-edited events {untyped['events_without_edited']}"
        f" in {untyped['repos_with_without_edited_events']} repos"
    )


if __name__ == "__main__":
    main()
