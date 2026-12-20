#!/usr/bin/env python3
"""Post hoc #031 sensitivity: TypeScript read_default without ts_ignore context.

The frozen #031 design keeps ts_ignore in the read_default diagonal because its
outcome cell passes exactly at the small-cell threshold (24 events, 5 repos).
This script reproduces the registered post hoc check reported alongside the
frozen result.  It does not replace the frozen design and computes no Holm or
placebo family decision.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import python_ts_debt_kinds as dk  # noqa: E402
import within_repo_analysis as wra  # noqa: E402


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def without_ts_ignore_design(rows, lang: str):
    plan = dk.build_design_plan(
        rows,
        new_kinds=dk.NEW_KINDS_BY_LANG[lang],
        feature_kinds=dk.FEATURE_KINDS_BY_LANG[lang],
    )
    entry = dict(plan["read_default"])
    design = tuple(kind for kind in entry["design_kinds"] if kind != "ts_ignore")
    if design == tuple(entry["design_kinds"]):
        raise dk.DebtKindsError("ts_ignore is absent from the frozen read_default design")
    entry["design_kinds"] = list(design)
    entry["posthoc_excluded"] = ["ts_ignore"]
    entry["design_status"] = "posthoc_without_ts_ignore"
    return entry


def fit_block(rows, design: tuple[str, ...], *, boot: int, seed: int, workers: int):
    result = wra.analyze_fe_kind(
        rows, "read_default", boot=boot, seed=seed, workers=workers,
        kinds=design, sparse_kinds=design,
    )
    result["design_kinds"] = list(design)
    result["design_status"] = "posthoc_without_ts_ignore"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", default="data/mimicry/python_ts_debt_kinds_2026-12-20_rows.csv")
    parser.add_argument("--old-edited", default=dk.DEFAULT_OLD_EDITED)
    parser.add_argument("--output", default="data/mimicry/python_ts_debt_kinds_2026-12-20_read_default_no_ts_ignore.json")
    parser.add_argument("--boot", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=20261219)
    parser.add_argument("--workers", type=int, default=18)
    args = parser.parse_args()

    rows_path = Path(args.rows)
    rows = [
        row for row in dk._load_numeric_rows(rows_path)
        if row["lang_group"] == "ts_js"
    ]
    plan_entry = without_ts_ignore_design(rows, "ts_js")
    design = tuple(plan_entry["design_kinds"])
    edited_old = wra.load_edited_counts(Path(args.old_edited))
    rows_without = [
        row for row in dk._without_edited(dk._load_numeric_rows(rows_path), edited_old)
        if row["lang_group"] == "ts_js"
    ]
    output = {
        "task": dk.TASK,
        "status": "posthoc_sensitivity_not_frozen_design",
        "inputs": {
            "rows": str(rows_path), "rows_sha256": sha256(rows_path),
            "old_edited": str(Path(args.old_edited)),
            "old_edited_sha256": sha256(Path(args.old_edited)),
        },
        "settings": {"boot": args.boot, "seed": args.seed, "workers": args.workers},
        "frozen_support_ts_ignore": dk.build_design_plan(
            rows, new_kinds=dk.NEW_KINDS_BY_LANG["ts_js"],
            feature_kinds=dk.FEATURE_KINDS_BY_LANG["ts_js"],
        )["read_default"]["support"]["ts_ignore"],
        "primary": fit_block(rows, design, boot=args.boot, seed=args.seed, workers=args.workers),
        "without_edited": fit_block(rows_without, design, boot=args.boot, seed=args.seed, workers=args.workers),
    }
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "primary_rr": output["primary"].get("rr"),
        "primary_ci": output["primary"].get("ci"),
        "without_edited_rr": output["without_edited"].get("rr"),
        "without_edited_ci": output["without_edited"].get("ci"),
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
