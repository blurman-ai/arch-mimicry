#!/usr/bin/env python3
"""Open the deferred 25% of wave 1 (#006) for independent confirmation (#013).

The frozen wave-1 workspace (`data/corpora/wave1`) and manifests are read-only.  This
script runs only on an explicitly copied workspace: it refuses when the config
database or clone cache equals the frozen source paths.  Every deferred repo is
sampled with the same sampling code, attribution rules, analyzer/sampling
versions and `--as-of` cutoff as main; the only difference is the explicit
`open_deferred=True` opt-in, which normal `archmimicry sample` never passes.

After sampling, it writes a holdout-only export (same columns as the wave-1
export) plus provenance JSON: when the holdout was opened, the frozen manifest
and report hashes, the base commit, source/copy DB hashes, the as-of timestamp
and sampling fingerprint.  Frozen `data/samples/wave1_holdout.json` keeps
`outcomes_opened: false`; it is never modified.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import multiprocessing
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS.parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from archmimicry import commits, db, export  # noqa: E402
from archmimicry.attribution import role_for_kind  # noqa: E402
from archmimicry.config import Config, load_config, resolve  # noqa: E402
from archmimicry.selection import PARTITION_MEASUREMENT_KEY  # noqa: E402


class HoldoutError(RuntimeError):
    """The copy workspace, manifest or frozen inputs are not safe to open."""


_WORK_CFG: Config | None = None
_WORK_AS_OF: Any = None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _base_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        )
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def load_holdout_manifest(path: Path) -> tuple[list[int], dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    repos = payload.get("repos")
    if not isinstance(repos, list) or not repos:
        raise HoldoutError(f"holdout manifest {path} has no repos list")
    ids = [int(item["id"]) for item in repos]
    if len(ids) != len(set(ids)):
        raise HoldoutError(f"holdout manifest {path} has duplicate repo ids")
    if payload.get("selected_count") != len(ids):
        raise HoldoutError(
            f"holdout manifest {path}: selected_count={payload.get('selected_count')} "
            f"!= repos {len(ids)}"
        )
    return ids, payload


def _validate_copy_workspace(cfg: Config, source_db: Path, source_cache: Path) -> None:
    work_db = resolve(cfg, cfg.paths.catalog_db).resolve()
    work_cache = resolve(cfg, cfg.paths.cache_dir).resolve()
    if work_db == source_db.resolve():
        raise HoldoutError("config catalog_db points at the frozen source database")
    if work_cache == source_cache.resolve():
        raise HoldoutError("config cache_dir points at the frozen source clone cache")
    if not work_db.exists():
        raise HoldoutError(f"copy database does not exist: {work_db}")


def _init_worker(config_path: str, as_of_text: str) -> None:
    global _WORK_CFG, _WORK_AS_OF
    _WORK_CFG = load_config(Path(config_path))
    _WORK_AS_OF = commits.parse_as_of(as_of_text)


def _sample_worker(repo_id: int) -> dict[str, Any]:
    assert _WORK_CFG is not None
    cfg = _WORK_CFG
    conn = db.connect(cfg)
    try:
        summary = commits.sample_repo_commits(
            conn, cfg, repo_id, as_of=_WORK_AS_OF, open_deferred=True,
        )
        return {"repo_id": repo_id, "summary": summary, "error": None}
    except Exception as exc:  # recorded per repo, run continues
        return {"repo_id": repo_id, "summary": None,
                "error": f"{type(exc).__name__}: {exc}"}
    finally:
        conn.close()


def _bundle_fields(conn: sqlite3.Connection, cfg: Config, repo_id: int,
                   item: dict[str, Any]) -> None:
    bundle = export._bundle_for(conn, repo_id, cfg)
    item["direct_agent_commits"] = bundle["agent_commits"]["direct"] if bundle else ""
    item["inferred_agent_commits"] = bundle["agent_commits"]["inferred"] if bundle else ""
    item["message_marker_commits"] = bundle["agent_commits"]["message_marker"] if bundle else ""
    item["non_ai_automation_commits"] = bundle["agent_commits"]["non_ai"] if bundle else ""
    item["own_loc"] = bundle["own_loc"] if bundle else ""
    item["own_files"] = bundle["own_files"] if bundle else ""
    item["parse_errors"] = bundle["parse_errors"] if bundle else ""
    item["unresolved_imports"] = bundle["unresolved_imports"] if bundle else ""
    for kind in export.KINDS:
        item[f"cell_{kind}"] = int(bool(bundle["signals"][kind]["present"])) if bundle else ""
    for checker in ("eslint", "ruff", "clang_tidy", "ci_workflow"):
        item[f"checker_{checker}"] = int(bool(bundle["checkers"][checker]["present"])) if bundle else ""
    item["bundle"] = bundle


def export_holdout(
    conn: sqlite3.Connection,
    cfg: Config,
    ids: list[int],
    out_dir: Path,
) -> dict[str, Any]:
    """Write holdout-only exports with the wave-1 export columns."""
    out_dir.mkdir(parents=True, exist_ok=True)
    placeholders = ",".join("?" for _ in ids)
    repos_rows = conn.execute(
        f"SELECT * FROM repos WHERE id IN ({placeholders}) ORDER BY id ASC", ids,
    ).fetchall()
    if len(repos_rows) != len(ids):
        raise HoldoutError(f"holdout export: found {len(repos_rows)} of {len(ids)} repos")
    repo_items: list[dict[str, Any]] = []
    for row in repos_rows:
        item = dict(row)
        _bundle_fields(conn, cfg, int(row["id"]), item)
        repo_items.append(item)

    accepted_columns = export.REPO_COLUMNS + [
        "commit_sampling_agent_sampled", "commit_sampling_human_sampled",
    ]
    accepted_csv = out_dir / "accepted_candidates.csv"
    with accepted_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=accepted_columns, extrasaction="ignore")
        writer.writeheader()
        for item in repo_items:
            record = dict(item)
            m = db.get_measurement(conn, int(item["id"]), "commit_sampling")
            if m is not None and m["status"] == "ok":
                summary = json.loads(m["value_json"])
                record["commit_sampling_agent_sampled"] = summary["agent_sampled"]
                record["commit_sampling_human_sampled"] = summary["human_sampled"]
            else:
                record["commit_sampling_agent_sampled"] = ""
                record["commit_sampling_human_sampled"] = ""
            writer.writerow(record)

    columns = [
        "repo_id", "full_name", "sha", "committed_at", "attribution_kind",
        "attribution_role", "evidence_json", "added_own_lines",
        "new_swallowed", "new_deep_if", "new_cycle_imports",
        "local_swallowed_error", "local_deep_if", "local_dep_cycle",
        *db.COUNTER_COLUMNS,
    ]
    sample_rows = conn.execute(
        f"""
        SELECT s.*, r.full_name FROM commit_samples s
          JOIN repos r ON r.id = s.repo_id
         WHERE s.repo_id IN ({placeholders})
         ORDER BY s.repo_id, s.committed_at, s.sha
        """,
        ids,
    ).fetchall()
    samples_csv = out_dir / "commit_samples.csv"
    with samples_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        for row in sample_rows:
            ctx = json.loads(row["local_context_json"])
            record = {
                "repo_id": row["repo_id"],
                "full_name": row["full_name"],
                "sha": row["sha"],
                "committed_at": row["committed_at"],
                "attribution_kind": row["attribution_kind"],
                "attribution_role": role_for_kind(
                    row["attribution_kind"], cfg.attribution.human_proxy_kind,
                ),
                "evidence_json": row["evidence_json"],
                "added_own_lines": row["added_own_lines"],
                "new_swallowed": row["new_swallowed"],
                "new_deep_if": row["new_deep_if"],
                "new_cycle_imports": row["new_cycle_imports"],
                "local_swallowed_error": int(ctx["swallowed_error"]),
                "local_deep_if": int(ctx["deep_if"]),
                "local_dep_cycle": int(ctx["dep_cycle"]),
            }
            for column in db.COUNTER_COLUMNS:
                record[column] = row[column]
            writer.writerow(record)

    repos_csv = out_dir / "repos.csv"
    with repos_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=export.REPO_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for item in repo_items:
            writer.writerow(item)

    return {
        "accepted_candidates": str(accepted_csv),
        "accepted_candidates_sha256": sha256_file(accepted_csv),
        "commit_samples": str(samples_csv),
        "commit_samples_sha256": sha256_file(samples_csv),
        "commit_sample_rows": len(sample_rows),
        "direct_agent_rows": sum(
            1 for row in sample_rows
            if role_for_kind(row["attribution_kind"], cfg.attribution.human_proxy_kind)
            == "direct_agent"
        ),
        "repos": str(repos_csv),
        "repos_sha256": sha256_file(repos_csv),
    }


def open_holdout(
    config_path: Path,
    manifest_path: Path,
    source_db: Path,
    source_cache: Path,
    *,
    frozen_report: Path | None = None,
    as_of_text: str = "2026-12-18T17:21:27Z",
    workers: int = 12,
    out_exports: Path | None = None,
    provenance_path: Path | None = None,
    base_commit: str | None = None,
) -> dict[str, Any]:
    cfg = load_config(config_path)
    if cfg.manifest.holdout_fraction <= 0.0:
        raise HoldoutError("holdout opening requires a wave config with holdout_fraction > 0")
    _validate_copy_workspace(cfg, source_db, source_cache)
    ids, manifest = load_holdout_manifest(manifest_path)
    as_of = commits.parse_as_of(as_of_text)
    opened_at = _now_utc()
    source_db_before = sha256_file(source_db)
    manifest_before = sha256_file(manifest_path)
    report_before = sha256_file(frozen_report) if frozen_report else None
    work_db = resolve(cfg, cfg.paths.catalog_db)
    work_cache = resolve(cfg, cfg.paths.cache_dir)
    copy_db_before = sha256_file(work_db)

    conn = db.connect(cfg)
    try:
        placeholders = ",".join("?" for _ in ids)
        rows = conn.execute(
            f"SELECT id, status FROM repos WHERE id IN ({placeholders})", ids,
        ).fetchall()
        by_id = {int(row["id"]): row for row in rows}
        if len(by_id) != len(ids):
            raise HoldoutError("holdout ids missing in catalog")
        not_accepted = [rid for rid in ids if by_id[rid]["status"] != "accepted"]
        if not_accepted:
            raise HoldoutError(f"holdout repos not accepted: {not_accepted[:10]}")
        for rid in ids:
            m = db.get_measurement(conn, rid, PARTITION_MEASUREMENT_KEY)
            if m is None or m["status"] != "ok":
                raise HoldoutError(f"repo {rid} has no selection_partition")
            if json.loads(m["value_json"])["partition"] != "deferred":
                raise HoldoutError(f"repo {rid} is not deferred")
            clone = commits.budget.repo_dir(cfg, rid)
            if not clone.exists():
                raise HoldoutError(f"missing clone for repo {rid}: {clone}")
        already_sampled = sum(
            1 for rid in ids
            if (m := db.get_measurement(conn, rid, "commit_sampling")) is not None
            and m["status"] == "ok"
        )
        conn.close()
        conn = None

        results: list[dict[str, Any]] = []
        if workers <= 1:
            _init_worker(str(config_path), as_of_text)
            results = [_sample_worker(rid) for rid in ids]
        else:
            context = multiprocessing.get_context("fork")
            with ProcessPoolExecutor(
                max_workers=workers, mp_context=context,
                initializer=_init_worker,
                initargs=(str(config_path), as_of_text),
            ) as pool:
                futures = [pool.submit(_sample_worker, rid) for rid in ids]
                for future in as_completed(futures):
                    results.append(future.result())
        results.sort(key=lambda item: item["repo_id"])
        errors = [
            {"repo_id": item["repo_id"], "error": item["error"]}
            for item in results if item["error"]
        ]
        cache_hits = sum(
            1 for item in results if item["summary"] and item["summary"].get("cache_hit")
        )
        sampled = len(results) - len(errors)

        conn = db.connect(cfg)
        export_info = export_holdout(conn, cfg, ids, out_exports or resolve(cfg, cfg.paths.exports_dir))
        summary_by_repo = {
            str(item["repo_id"]): item["summary"]
            for item in results if item["summary"]
        }
        summary_path = (
            provenance_path.parent / "holdout_sampling_summary.json"
            if provenance_path else None
        )
        if summary_path:
            summary_path.parent.mkdir(parents=True, exist_ok=True)
            summary_path.write_text(
                json.dumps({
                    "sampled": sampled, "errors": errors,
                    "cache_hits": cache_hits, "repos": summary_by_repo,
                    "export": export_info,
                }, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
    finally:
        if conn is not None:
            conn.close()

    source_db_after = sha256_file(source_db)
    manifest_after = sha256_file(manifest_path)
    report_after = sha256_file(frozen_report) if frozen_report else None
    copy_db_after = sha256_file(work_db)
    if source_db_after != source_db_before:
        raise HoldoutError("frozen source database changed during opening")
    if manifest_after != manifest_before:
        raise HoldoutError("holdout manifest changed during opening")
    if frozen_report and report_after != report_before:
        raise HoldoutError("frozen report changed during opening")

    provenance = {
        "task": "#013",
        "opened_at_utc": opened_at,
        "base_commit": base_commit or _base_commit(),
        "config": str(config_path.resolve()),
        "manifest": str(manifest_path.resolve()),
        "manifest_sha256": manifest_before,
        "manifest_selected_count": len(ids),
        "manifest_outcomes_opened_field": manifest.get("outcomes_opened"),
        "frozen_report": str(frozen_report.resolve()) if frozen_report else None,
        "frozen_report_sha256": report_before,
        "source_db": str(source_db.resolve()),
        "source_db_sha256_before": source_db_before,
        "source_db_sha256_after": source_db_after,
        "source_cache": str(source_cache.resolve()),
        "work_db": str(work_db.resolve()),
        "work_cache": str(work_cache.resolve()),
        "copy_db_sha256_before": copy_db_before,
        "copy_db_sha256_after": copy_db_after,
        "as_of": commits._as_of_label(as_of),
        "sampling_version": commits.SAMPLING_VERSION,
        "sampling_fingerprint": commits.sampling_fingerprint(cfg),
        "analyzer_version": cfg.limits.analyzer_version,
        "already_sampled_before_run": already_sampled,
        "sampled": sampled,
        "cache_hits": cache_hits,
        "errors": errors,
        "export": export_info,
    }
    if provenance_path:
        provenance_path.parent.mkdir(parents=True, exist_ok=True)
        provenance_path.write_text(
            json.dumps(provenance, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return provenance


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True,
                        help="config of the copied #013 workspace (not the frozen one)")
    parser.add_argument("--manifest", required=True,
                        help="frozen data/samples/wave1_holdout.json (read-only)")
    parser.add_argument("--source-db", required=True,
                        help="frozen catalog.sqlite path (must differ from config)")
    parser.add_argument("--source-cache", required=True,
                        help="frozen clone cache path (must differ from config)")
    parser.add_argument("--frozen-report", default=None,
                        help="frozen wave-1 report to hash for provenance")
    parser.add_argument("--as-of", default="2026-12-18T17:21:27Z")
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--out-exports", default=None)
    parser.add_argument("--provenance", required=True)
    parser.add_argument("--base-commit", default=None)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    provenance = open_holdout(
        Path(args.config), Path(args.manifest), Path(args.source_db),
        Path(args.source_cache),
        frozen_report=Path(args.frozen_report) if args.frozen_report else None,
        as_of_text=args.as_of, workers=args.workers,
        out_exports=Path(args.out_exports) if args.out_exports else None,
        provenance_path=Path(args.provenance),
        base_commit=args.base_commit,
    )
    print(json.dumps({
        "opened_at_utc": provenance["opened_at_utc"],
        "base_commit": provenance["base_commit"],
        "sampled": provenance["sampled"],
        "cache_hits": provenance["cache_hits"],
        "errors": provenance["errors"],
        "export": provenance["export"],
    }, ensure_ascii=False, sort_keys=True))
    return 0 if not provenance["errors"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
