"""Command line entry point for the arch-mimicry cheap discovery collector."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import budget, commits, db, discovery, export, report, screening, selection, status
from .config import ConfigError, load_config


def _cfg(args):
    path = Path(args.config).resolve()
    return load_config(path)


def _ids(text: str) -> list[int]:
    return [int(part) for part in text.split(",") if part.strip()]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="archmimicry", description=__doc__)
    parser.add_argument("--config", default="configs/pilot.yaml", help="path to pilot config")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("discover", help="run reproducible repository discovery")
    p.add_argument("--strategies", default=None, help="comma-separated strategy names")
    p.add_argument("--force", action="store_true", help="repeat completed search runs")

    p = sub.add_parser("screen", help="screen queued candidates")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--workers", type=int, default=None)

    sub.add_parser("select", help="deterministic quota selection from screened pool")

    p = sub.add_parser("sample", help="sample commit diffs for accepted repositories")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--workers", type=int, default=None)
    p.add_argument("--as-of", default=None,
                   help="UTC ISO timestamp for the history cutoff (reproducible sampling)")

    p = sub.add_parser("rescreen", help="move repositories back to screening")
    p.add_argument("--ids", required=True)

    p = sub.add_parser("requeue", help="move failed repositories back to candidate")
    p.add_argument("--ids", required=True)

    sub.add_parser("prune", help="delete rejected/failed clone caches until within budget")
    sub.add_parser("status", help="print current catalog, queue, disk and API status")
    sub.add_parser("export", help="export catalog tables and frozen manifest")

    p = sub.add_parser("report", help="generate pilot report markdown")
    p.add_argument("--date", required=True)

    p = sub.add_parser("pilot", help="run the full cheap cycle")
    p.add_argument("--screen-limit", type=int, default=None)
    p.add_argument("--workers", type=int, default=None)
    p.add_argument("--date", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        cfg = _cfg(args)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    conn = db.connect(cfg)
    try:
        if args.command == "discover":
            names = args.strategies.split(",") if args.strategies else None
            result = discovery.run_discovery(conn, cfg, strategy_names=names, force=args.force)
            print(json.dumps(result.__dict__, ensure_ascii=False, sort_keys=True))
        elif args.command == "screen":
            result = screening.screen_pending(
                conn, cfg, limit=args.limit, workers=args.workers,
            )
            print(json.dumps(result.__dict__, ensure_ascii=False, sort_keys=True))
        elif args.command == "select":
            result = selection.select_deterministic(conn, cfg)
            print(json.dumps({
                "selected": len(result.selected),
                "rejected_count": result.rejected_count,
                "lang_counts": result.lang_counts,
                "cell_counts": result.cell_counts,
                "gaps": result.gaps,
            }, ensure_ascii=False, sort_keys=True))
        elif args.command == "sample":
            try:
                as_of = None if args.as_of is None else commits.parse_as_of(args.as_of)
            except ValueError as exc:
                print(f"as-of error: {exc}", file=sys.stderr)
                return 2
            result = commits.sample_accepted(
                conn, cfg, limit=args.limit, workers=args.workers, as_of=as_of,
            )
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        elif args.command == "rescreen":
            count = screening.request_rescreen(conn, cfg, _ids(args.ids))
            print(json.dumps({"rescreen_requested": count}, ensure_ascii=False))
        elif args.command == "requeue":
            for repo_id in _ids(args.ids):
                screening.requeue_failed(conn, repo_id)
            print(json.dumps({"requeued": len(_ids(args.ids))}, ensure_ascii=False))
        elif args.command == "prune":
            freed = budget.prune_cache(cfg, conn)
            print(json.dumps({"freed_bytes": freed}, ensure_ascii=False))
        elif args.command == "status":
            state = status.collect_status(conn, cfg)
            status.print_status(state)
        elif args.command == "export":
            result = export.export_all(conn, cfg)
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        elif args.command == "report":
            path = report.generate_report(conn, cfg, date_label=args.date)
            print(str(path))
        elif args.command == "pilot":
            steps = {}
            steps["discover"] = discovery.run_discovery(conn, cfg).__dict__
            steps["screen"] = screening.screen_pending(
                conn, cfg, limit=args.screen_limit, workers=args.workers,
            ).__dict__
            sel = selection.select_deterministic(conn, cfg)
            steps["select"] = {
                "selected": len(sel.selected), "rejected": sel.rejected_count,
                "lang_counts": sel.lang_counts, "cell_counts": sel.cell_counts,
                "gaps": sel.gaps,
            }
            steps["sample"] = commits.sample_accepted(
                conn, cfg, workers=args.workers,
            )
            steps["export"] = export.export_all(conn, cfg)
            report_path = report.generate_report(conn, cfg, date_label=args.date)
            steps["report"] = str(report_path)
            print(json.dumps(steps, ensure_ascii=False, sort_keys=True))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
