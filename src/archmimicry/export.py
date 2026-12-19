"""Exports of catalog, measurements and frozen sample manifests to CSV/JSONL."""
from __future__ import annotations

import csv
import json
import sqlite3
from typing import Any

from . import db
from .attribution import attribution_fingerprint, role_for_kind
from .commits import SAMPLING_VERSION
from .config import Config, resolve
from .screening import config_fingerprint
from .selection import KINDS, PARTITION_MEASUREMENT_KEY, load_pilot_ids

REPO_COLUMNS = [
    "id", "full_name", "language", "lang_group", "cohort", "cohort_evidence",
    "status", "status_reason", "attempts", "size_kb", "stars", "archived", "head_sha",
    "inclusion_reason", "created_at", "pushed_at", "screened_at", "status_changed_at",
    "direct_agent_commits", "inferred_agent_commits", "message_marker_commits",
    "non_ai_automation_commits", "own_loc", "own_files", "parse_errors",
    "unresolved_imports", "cell_swallowed_error", "cell_deep_if", "cell_dep_cycle",
    "checker_eslint", "checker_ruff", "checker_clang_tidy", "checker_ci_workflow",
]


def _bundle_for(conn: sqlite3.Connection, repo_id: int, cfg: Config) -> dict[str, Any] | None:
    row = db.get_measurement(conn, repo_id, "screen_bundle")
    if row is None or row["status"] != "ok":
        return None
    if row["analyzer_version"] != cfg.limits.analyzer_version:
        return None
    bundle = json.loads(row["value_json"])
    if bundle["analyzer_version"] != cfg.limits.analyzer_version:
        return None
    if bundle["config_fingerprint"] != config_fingerprint(cfg):
        return None
    return bundle


def _repo_rows(conn: sqlite3.Connection, cfg: Config) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM repos ORDER BY id ASC").fetchall()
    output: list[dict[str, Any]] = []
    for row in rows:
        bundle = _bundle_for(conn, int(row["id"]), cfg)
        item: dict[str, Any] = dict(row)
        item["direct_agent_commits"] = bundle["agent_commits"]["direct"] if bundle else ""
        item["inferred_agent_commits"] = bundle["agent_commits"]["inferred"] if bundle else ""
        item["message_marker_commits"] = bundle["agent_commits"]["message_marker"] if bundle else ""
        item["non_ai_automation_commits"] = bundle["agent_commits"]["non_ai"] if bundle else ""
        item["own_loc"] = bundle["own_loc"] if bundle else ""
        item["own_files"] = bundle["own_files"] if bundle else ""
        item["parse_errors"] = bundle["parse_errors"] if bundle else ""
        item["unresolved_imports"] = bundle["unresolved_imports"] if bundle else ""
        for kind in KINDS:
            item[f"cell_{kind}"] = (
                int(bool(bundle["signals"][kind]["present"])) if bundle else ""
            )
        for checker in ("eslint", "ruff", "clang_tidy", "ci_workflow"):
            item[f"checker_{checker}"] = (
                int(bool(bundle["checkers"][checker]["present"])) if bundle else ""
            )
        item["bundle"] = bundle
        output.append(item)
    return output


def _is_wave_config(cfg: Config) -> bool:
    return cfg.manifest.name != "pilot" or cfg.manifest.holdout_fraction > 0.0


def _sampling_as_of(conn: sqlite3.Connection, accepted: list[dict[str, Any]]) -> Any:
    values: set[str] = set()
    for item in accepted:
        m = db.get_measurement(conn, int(item["id"]), "commit_sampling")
        if m is not None and m["status"] == "ok":
            summary = json.loads(m["value_json"])
            if "as_of" in summary:
                values.add(str(summary["as_of"]))
    if not values:
        return None
    if len(values) == 1:
        return next(iter(values))
    return sorted(values)


def _split_accepted(
    conn: sqlite3.Connection,
    cfg: Config,
    accepted: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not _is_wave_config(cfg):
        return accepted, []
    main: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    for item in accepted:
        repo_id = int(item["id"])
        m = db.get_measurement(conn, repo_id, PARTITION_MEASUREMENT_KEY)
        if m is None or m["status"] != "ok":
            raise ValueError(f"accepted repo {repo_id} has no selection_partition")
        value = json.loads(m["value_json"])
        if value["partition"] == "main":
            main.append(item)
        elif value["partition"] == "deferred":
            deferred.append(item)
        else:
            raise ValueError(f"repo {repo_id} has unknown partition {value['partition']!r}")
    deferred_ids = {int(item["id"]) for item in deferred}
    for repo_id in sorted(deferred_ids):
        sampling = db.get_measurement(conn, repo_id, "commit_sampling")
        if sampling is not None and sampling["status"] == "ok":
            raise ValueError(f"deferred repo {repo_id} has commit_sampling outcomes")
        rows = conn.execute(
            "SELECT COUNT(*) AS c FROM commit_samples WHERE repo_id = ?", (repo_id,)
        ).fetchone()
        if int(rows["c"]) > 0:
            raise ValueError(f"deferred repo {repo_id} has commit_samples outcomes")
    return main, deferred


def _manifest_entry(
    item: dict[str, Any],
    *,
    origin: str | None = None,
    partition: str | None = None,
) -> dict[str, Any]:
    entry = {
        "id": item["id"],
        "full_name": item["full_name"],
        "language": item["language"],
        "lang_group": item["lang_group"],
        "cohort": item["cohort"],
        "head_sha": item["head_sha"],
        "cells": {kind: bool(item[f"cell_{kind}"]) for kind in KINDS},
        "checkers": {
            "eslint": bool(item["checker_eslint"]),
            "ruff": bool(item["checker_ruff"]),
            "clang_tidy": bool(item["checker_clang_tidy"]),
            "ci_workflow": bool(item["checker_ci_workflow"]),
        },
        "own_loc": item["own_loc"],
        "direct_agent_commits": item["direct_agent_commits"],
        "inferred_agent_commits": item["inferred_agent_commits"],
        "non_ai_automation_commits": item["non_ai_automation_commits"],
    }
    if origin is not None:
        entry["origin"] = origin
    if partition is not None:
        entry["partition"] = partition
    return entry


def _selection_stats(conn: sqlite3.Connection, wave: bool) -> dict[str, Any] | None:
    select_row = conn.execute(
        "SELECT stats_json FROM analysis_runs WHERE command = 'select' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if select_row is None:
        return None
    raw_select = json.loads(select_row["stats_json"])
    if not wave:
        return {
            "selected": raw_select["selected"],
            "lang_counts": raw_select["lang_counts"],
            "cell_counts": raw_select["cell_counts"],
            "gaps": raw_select["gaps"],
        }
    keys = (
        "selected", "main_selected", "deferred", "lang_counts", "deferred_lang_counts",
        "total_lang_counts", "cell_counts", "gaps",
    )
    return {key: raw_select[key] for key in keys if key in raw_select}


def _write_manifest(
    conn: sqlite3.Connection,
    cfg: Config,
    samples_dir,
    main_accepted: list[dict[str, Any]],
    deferred_accepted: list[dict[str, Any]],
) -> list[str]:
    wave = _is_wave_config(cfg)
    manifest_name = cfg.manifest.name
    rule = (
        "deterministic greedy: repeatedly fill the scarcest under-quota cell with a "
        "candidate covering the most under-quota cells (priority tie-break "
        "queue_priority, lang_group, repo_id), then language caps"
    )
    holdout_rule = (
        "new non-pilot selected repos are ordered by sha256(seed:repo_id) within each "
        "language; the first floor(holdout_fraction * n_lang) are frozen as deferred for "
        "#013 and their commit outcomes are not sampled or exported"
    )
    if wave:
        rule = rule + "; " + holdout_rule
    pilot_ids = load_pilot_ids(cfg) if wave else set()
    entry_extra = {
        int(item["id"]): (
            "pilot" if int(item["id"]) in pilot_ids else "new",
            "main",
        )
        for item in main_accepted
    }
    for item in deferred_accepted:
        entry_extra[int(item["id"])] = ("new", "deferred")
    main_repos = [
        _manifest_entry(item, origin=entry_extra[int(item["id"])][0],
                        partition=entry_extra[int(item["id"])][1])
        for item in main_accepted
    ]
    deferred_repos = [
        _manifest_entry(item, origin="new", partition="deferred")
        for item in deferred_accepted
    ]
    select_stats = _selection_stats(conn, wave)
    manifest: dict[str, Any] = {
        "rule_version": cfg.limits.selection_version,
        "rule": rule,
        "seed": cfg.manifest.seed if wave else None,
        "randomized": bool(wave and cfg.manifest.seed is not None
                           and cfg.manifest.holdout_fraction > 0.0),
        "analyzer_version": cfg.limits.analyzer_version,
        "sampling_version": SAMPLING_VERSION,
        "attribution_rules": attribution_fingerprint(cfg.attribution),
        "target_repos": cfg.limits.target_repos,
        "target_by_lang": cfg.limits.target_by_lang,
        "min_cell_repos": cfg.limits.min_cell_repos,
        "selected_count": len(main_accepted),
        "selection_stats": select_stats,
        "repos": main_repos,
    }
    if wave:
        manifest.update({
            "manifest": manifest_name,
            "holdout_fraction": cfg.manifest.holdout_fraction,
            "holdout_seed": cfg.manifest.seed,
            "holdout_rule": holdout_rule,
            "target_agent_commits": cfg.manifest.target_agent_commits,
            "sampling": {
                "sampling_version": SAMPLING_VERSION,
                "max_agent_commits_per_repo": cfg.limits.max_agent_commits_sample,
                "max_human_commits_per_repo": cfg.limits.max_human_commits_sample,
                "human_size_band_factor": cfg.limits.human_size_band_factor,
            },
            "sampling_as_of": _sampling_as_of(conn, main_accepted),
            "deferred_count": len(deferred_accepted),
            "deferred": {
                "fraction": cfg.manifest.holdout_fraction,
                "seed": cfg.manifest.seed,
                "rule": holdout_rule,
                "count": len(deferred_accepted),
                "manifest_json": f"{manifest_name}_holdout.json",
                "manifest_csv": f"{manifest_name}_holdout.csv",
                "repo_ids": [int(item["id"]) for item in deferred_accepted],
            },
        })
    manifest_json = samples_dir / f"{manifest_name}_manifest.json"
    manifest_json.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    manifest_csv = samples_dir / f"{manifest_name}_manifest.csv"
    cols = ["id", "full_name", "language", "lang_group", "cohort", "own_loc",
            "direct_agent_commits", "inferred_agent_commits", "non_ai_automation_commits"] + [
                f"cell_{k}" for k in KINDS] + [
                "checker_eslint", "checker_ruff", "checker_clang_tidy", "checker_ci_workflow"]
    if wave:
        cols += ["partition", "origin"]
    with manifest_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        for item in main_accepted:
            row = dict(item)
            row["partition"], row["origin"] = entry_extra[int(item["id"])][1], \
                entry_extra[int(item["id"])][0]
            writer.writerow(row)
    files = [str(manifest_json), str(manifest_csv)]
    if wave:
        holdout = {
            "manifest": f"{manifest_name}_holdout",
            "parent_manifest": manifest_name,
            "rule_version": cfg.limits.selection_version,
            "rule": rule,
            "seed": cfg.manifest.seed,
            "randomized": bool(cfg.manifest.seed is not None),
            "holdout_fraction": cfg.manifest.holdout_fraction,
            "holdout_rule": holdout_rule,
            "analyzer_version": cfg.limits.analyzer_version,
            "sampling_version": SAMPLING_VERSION,
            "attribution_rules": attribution_fingerprint(cfg.attribution),
            "target_repos": cfg.limits.target_repos,
            "target_by_lang": cfg.limits.target_by_lang,
            "min_cell_repos": cfg.limits.min_cell_repos,
            "selected_count": len(deferred_accepted),
            "outcomes_opened": False,
            "repos": deferred_repos,
        }
        holdout_json = samples_dir / f"{manifest_name}_holdout.json"
        holdout_json.write_text(
            json.dumps(holdout, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        holdout_csv = samples_dir / f"{manifest_name}_holdout.csv"
        with holdout_csv.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            writer.writeheader()
            for item in deferred_accepted:
                row = dict(item)
                row["partition"], row["origin"] = "deferred", "new"
                writer.writerow(row)
        files.extend([str(holdout_json), str(holdout_csv)])
    return files


def export_all(conn: sqlite3.Connection, cfg: Config) -> dict[str, Any]:
    exports_dir = resolve(cfg, cfg.paths.exports_dir)
    samples_dir = resolve(cfg, cfg.paths.samples_dir)
    exports_dir.mkdir(parents=True, exist_ok=True)
    samples_dir.mkdir(parents=True, exist_ok=True)
    repos = _repo_rows(conn, cfg)

    repos_csv = exports_dir / "repos.csv"
    with repos_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=REPO_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for item in repos:
            writer.writerow(item)

    all_accepted = [item for item in repos if item["status"] == "accepted"]
    main_accepted, deferred_accepted = _split_accepted(conn, cfg, all_accepted)
    accepted_columns = REPO_COLUMNS + ["commit_sampling_agent_sampled", "commit_sampling_human_sampled"]
    candidates_csv = exports_dir / "accepted_candidates.csv"
    with candidates_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=accepted_columns, extrasaction="ignore")
        writer.writeheader()
        for item in main_accepted:
            item = dict(item)
            m = db.get_measurement(conn, int(item["id"]), "commit_sampling")
            if m is not None and m["status"] == "ok":
                summary = json.loads(m["value_json"])
                item["commit_sampling_agent_sampled"] = summary["agent_sampled"]
                item["commit_sampling_human_sampled"] = summary["human_sampled"]
            else:
                item["commit_sampling_agent_sampled"] = ""
                item["commit_sampling_human_sampled"] = ""
            writer.writerow(item)

    samples_csv = exports_dir / "commit_samples.csv"
    columns = [
        "repo_id", "full_name", "sha", "committed_at", "attribution_kind",
        "attribution_role", "evidence_json", "added_own_lines",
        "new_swallowed", "new_deep_if", "new_cycle_imports",
        "local_swallowed_error", "local_deep_if", "local_dep_cycle",
        *db.COUNTER_COLUMNS,
    ]
    sample_rows = conn.execute(
        """
        SELECT s.*, r.full_name FROM commit_samples s
          JOIN repos r ON r.id = s.repo_id
         ORDER BY s.repo_id, s.committed_at, s.sha
        """
    ).fetchall()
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

    measurements_jsonl = exports_dir / "measurements.jsonl"
    with measurements_jsonl.open("w", encoding="utf-8") as fh:
        rows = conn.execute(
            "SELECT * FROM measurements ORDER BY repo_id ASC, key ASC"
        ).fetchall()
        for row in rows:
            fh.write(json.dumps({
                "repo_id": row["repo_id"],
                "key": row["key"],
                "cache_key": row["cache_key"],
                "status": row["status"],
                "analyzer_version": row["analyzer_version"],
                "value": json.loads(row["value_json"]),
            }, ensure_ascii=False, sort_keys=True) + "\n")

    classifications_csv = exports_dir / "file_classifications.csv"
    main_ids = {int(item["id"]) for item in main_accepted}
    with classifications_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["repo_id", "sha", "path", "category", "reason", "bytes", "loc"])
        rows = conn.execute(
            """
            SELECT fc.* FROM file_classifications fc
              JOIN repos r ON r.id = fc.repo_id
             WHERE r.status = 'accepted'
             ORDER BY fc.repo_id, fc.path
            """
        ).fetchall()
        for row in rows:
            if _is_wave_config(cfg) and int(row["repo_id"]) not in main_ids:
                continue
            writer.writerow(list(row))

    manifest_files = _write_manifest(
        conn, cfg, samples_dir, main_accepted, deferred_accepted,
    )
    return {
        "repos": len(repos),
        "accepted": len(main_accepted),
        "deferred": len(deferred_accepted),
        "commit_samples": len(sample_rows),
        "files": [str(repos_csv), str(candidates_csv), str(samples_csv),
                  str(measurements_jsonl), str(classifications_csv), *manifest_files],
    }
