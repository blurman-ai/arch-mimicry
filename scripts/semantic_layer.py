#!/usr/bin/env python3
"""Semantic layer #002: freeze subsample, fake dry run, calibration report.

Commands:
  freeze     select frozen calibration subsample from #003/#006/#012 artifacts,
             build bounded contexts from the read-only repo cache and write
             manifest, contexts and an empty human-label sheet.
  dry-run    run the adapter with the deterministic fake client (two passes,
             second pass must be cache hits only) and write a summary.
  calibrate  compare filled human_label cells with cached model claims.
  report     render reports/mimicry/semantic_layer_<date>.md from artifacts.

No paid or live provider calls are made by any command; live provider mode is
rejected by build_client.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from archmimicry.config import load_config
from archmimicry.semantic import calibration as calibration_mod
from archmimicry.semantic import cache as cache_mod
from archmimicry.semantic import runner as runner_mod
from archmimicry.semantic import sampling as sampling_mod
from archmimicry.semantic.config import (
    load_prompt, load_semantic_config, resolve_path,
)
from archmimicry.semantic.context import build_context_for_row


def _cmd_freeze(args: argparse.Namespace) -> int:
    cfg = load_semantic_config(Path(args.config))
    pilot_cfg = load_config(resolve_path(cfg, cfg.paths.pilot_config))
    repo_cache = Path(args.repo_cache)
    if not repo_cache.is_dir():
        raise SystemExit(f"repo cache directory does not exist: {repo_cache}")

    def context_builder(row: dict[str, str]) -> dict:
        return build_context_for_row(cfg, pilot_cfg, repo_cache, row)

    manifest = sampling_mod.write_freeze_artifacts(
        out_dir=Path(args.out_dir),
        cfg=cfg,
        canonical_path=Path(args.canonical_csv),
        wave1_manifest_path=Path(args.wave1_manifest),
        wave1_holdout_path=Path(args.wave1_holdout),
        context_builder=context_builder,
        force=args.force,
    )
    summary = {
        "manifest": str(Path(args.out_dir) / "subsample_manifest.json"),
        "rows": len(manifest["rows"]),
        "strata_counts": manifest["strata_counts"],
        "lang_counts": manifest["lang_counts"],
        "selection_version": manifest["selection_version"],
        "seed": manifest["seed"],
    }
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


def _cmd_dry_run(args: argparse.Namespace) -> int:
    cfg = load_semantic_config(Path(args.config))
    load_prompt(cfg)
    summary = runner_mod.run_dry_run(
        cfg,
        manifest_path=Path(args.manifest),
        contexts_path=Path(args.contexts),
        cache_db=Path(args.cache_db),
        log_file=Path(args.log_file),
        passes=2,
    )
    out = Path(args.summary_out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "summary": str(out),
        "passes": [
            {
                "pass": item["pass"],
                "client_calls": item["client_calls"],
                "cache_hits": item["cache_hits"],
                "states": item["states"],
            }
            for item in summary["passes"]
        ],
    }, ensure_ascii=False, sort_keys=True))
    return 0


def _cmd_calibrate(args: argparse.Namespace) -> int:
    cfg = load_semantic_config(Path(args.config))
    manifest = sampling_mod.load_manifest(Path(args.manifest))
    sheet_rows = calibration_mod.read_sheet(Path(args.sheet))
    conn = cache_mod.connect_cache(Path(args.cache_db))
    try:
        answers = calibration_mod.answers_from_cache(conn, cfg, manifest)
    finally:
        conn.close()
    result = calibration_mod.compare_claims(sheet_rows, answers)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "summary": str(out),
        "totals": result["totals"],
    }, ensure_ascii=False, sort_keys=True))
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    cfg = load_semantic_config(Path(args.config))
    manifest = sampling_mod.load_manifest(Path(args.manifest))
    contexts = sampling_mod.load_contexts_jsonl(Path(args.contexts))
    sheet_rows = calibration_mod.read_sheet(Path(args.sheet))
    summary = json.loads(Path(args.summary).read_text(encoding="utf-8"))
    calibration = None
    if args.calibration is not None:
        calibration = json.loads(Path(args.calibration).read_text(encoding="utf-8"))
    text = runner_mod.render_report(
        cfg=cfg,
        manifest=manifest,
        contexts=contexts,
        sheet_rows=sheet_rows,
        summary=summary,
        calibration=calibration,
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text.rstrip("\n") + "\n", encoding="utf-8")
    print(str(out))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    freeze = sub.add_parser("freeze", help="freeze subsample, contexts and empty sheet")
    freeze.add_argument("--config", default="configs/semantic.yaml")
    freeze.add_argument("--canonical-csv", required=True)
    freeze.add_argument("--wave1-manifest", required=True)
    freeze.add_argument("--wave1-holdout", required=True)
    freeze.add_argument("--repo-cache", required=True)
    freeze.add_argument("--out-dir", required=True)
    freeze.add_argument("--force", action="store_true")
    freeze.set_defaults(func=_cmd_freeze)

    dry = sub.add_parser("dry-run", help="run two fake passes and write summary")
    dry.add_argument("--config", default="configs/semantic.yaml")
    dry.add_argument("--manifest", required=True)
    dry.add_argument("--contexts", required=True)
    dry.add_argument("--cache-db", required=True)
    dry.add_argument("--log-file", required=True)
    dry.add_argument("--summary-out", required=True)
    dry.set_defaults(func=_cmd_dry_run)

    calibrate = sub.add_parser("calibrate", help="compare human labels with cached claims")
    calibrate.add_argument("--config", default="configs/semantic.yaml")
    calibrate.add_argument("--manifest", required=True)
    calibrate.add_argument("--sheet", required=True)
    calibrate.add_argument("--cache-db", required=True)
    calibrate.add_argument("--out", required=True)
    calibrate.set_defaults(func=_cmd_calibrate)

    report = sub.add_parser("report", help="render the markdown report")
    report.add_argument("--config", default="configs/semantic.yaml")
    report.add_argument("--manifest", required=True)
    report.add_argument("--contexts", required=True)
    report.add_argument("--sheet", required=True)
    report.add_argument("--summary", required=True)
    report.add_argument("--calibration")
    report.add_argument("--out", required=True)
    report.set_defaults(func=_cmd_report)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
