#!/usr/bin/env python3
"""Analyze and render the #026 extended random-sample Java mimicry report.

Primary analysis: combined random sample #025 + #026 (same frame, seed, strata and
hash order; #026 adds the next 1200 pre-registered slots of the #025 plan).  New
part sensitivity: repositories accepted from the #026 plan only.  Models reuse the
registered #018/#004/#023/#024/#025 estimators: conditional Poisson FE within
repository, Mundlak NB2 GEE, repository bootstrap, within-repository placebo,
two-kind model (swallowed_error + deep_if; dep_cycle as #020 and sparse rules).
"""
from __future__ import annotations

import argparse
import csv
import dataclasses
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
SRC = SCRIPTS.parent / "src"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import fit_mimicry as fm  # noqa: E402
import go_java_mimicry_report as gj  # noqa: E402
import java_random_mimicry_report as jr  # noqa: E402
import mimicry_analysis as ma  # noqa: E402
import within_repo_analysis as wra  # noqa: E402
from archmimicry import budget as budget_mod  # noqa: E402
from archmimicry.config import load_config  # noqa: E402

KINDS = fm.KINDS
KIND_MODEL = ("swallowed_error", "deep_if")
SUBSET_LABELS = {
    "combined": "объединённая #025+#026",
    "new": "новая часть #026",
}
SENSITIVITY_LABELS = {
    "primary": "основная",
    "without_edited": "без правок на месте",
}
EXT_MODEL_COLUMNS = ["subset"] + list(gj.MODEL_COLUMNS)
EXT_SPARSE_COLUMNS = ["subset"] + list(gj.SPARSE_COLUMNS)
MAIN_ROOT_PREFIX = "/home/localadm/projects/arch-mimicry/"


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _rel(text: str | None) -> str:
    if text is None:
        return ""
    value = str(text)
    if value.startswith(MAIN_ROOT_PREFIX):
        return value[len(MAIN_ROOT_PREFIX):]
    return value


def _plan_ids(path: Path) -> set[str]:
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None or "repo_id" not in reader.fieldnames:
            raise wra.AnalysisError(f"{path}: plan CSV has no repo_id column")
        ids = {str(row["repo_id"]) for row in reader if row.get("repo_id")}
    if not ids:
        raise wra.AnalysisError(f"{path}: plan CSV has no repository ids")
    return ids


def _analyze_subset(
    rows: Sequence[dict[str, Any]],
    counts: dict[tuple[str, str], dict[str, int]],
    *,
    label: str,
    boot: int,
    placebo_replicates: int,
    seed: int,
    placebo_seed: int,
    workers: int,
) -> dict[str, Any]:
    if not rows:
        raise wra.AnalysisError(f"subset {label!r} has no rows")
    adjusted = wra.subtract_edited_in_place(rows, counts)
    model_primary = ma.model_sample(rows)
    model_without = ma.model_sample(adjusted)
    if [(r["repo_id"], r["sha"]) for r in model_primary] != [
        (r["repo_id"], r["sha"]) for r in model_without
    ]:
        raise wra.AnalysisError(f"{label}: model sample keys changed after edited adjustment")
    q1, q3 = fm.quartiles(fm.common_exposure(model_primary))
    gap = q3 - q1
    primary = jr._analyze_java(
        model_primary, gap=gap, boot=boot,
        placebo_replicates=placebo_replicates,
        seed=seed, placebo_seed=placebo_seed, workers=workers,
    )
    without = jr._analyze_java(
        model_without, gap=gap, boot=boot,
        placebo_replicates=placebo_replicates,
        seed=seed, placebo_seed=placebo_seed, workers=workers,
    )
    sample_block = gj._sample_block(rows)["java"]
    common_nonzero = sum(
        1 for row in model_primary
        if any(float(row[f"density_{kind}"]) > 0 for kind in KINDS)
    )
    sample_block["common_density_nonzero_rows"] = common_nonzero
    sample_block["common_rows"] = len(model_primary)
    sample_block["common_density_zero_rows"] = len(model_primary) - common_nonzero
    rows_by_repo: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        rows_by_repo.setdefault(str(row["repo_id"]), []).append(row)
    model_repo_ids = {str(row["repo_id"]) for row in model_primary}
    only_zero_repos = []
    for repo_id in sorted(set(rows_by_repo) - model_repo_ids, key=int):
        subset = rows_by_repo[repo_id]
        only_zero_repos.append({
            "repo_id": int(repo_id), "full_name": subset[0]["full_name"],
            "rows": len(subset),
        })
    sparse = {
        kind: ma.sparse_info(rows, f"new_gross_{kind}", kinds=KINDS)
        for kind in KINDS
    }
    model_keys = {(str(r["repo_id"]), str(r["sha"])) for r in model_primary}
    edited_model_counts = {
        key: value for key, value in counts.items() if key in model_keys
    }
    return {
        "label": label,
        "rows_total": len(rows),
        "repos_total": len({row["repo_id"] for row in rows}),
        "model_rows": len(model_primary),
        "model_repos": len({row["repo_id"] for row in model_primary}),
        "rows_touched_loc_zero": len(rows) - len(model_primary),
        "only_touched_loc_zero_repos": only_zero_repos,
        "q1": q1,
        "q3": q3,
        "gap": gap,
        "sample": sample_block,
        "sparse": sparse,
        "edited_in_place": {
            "rows": jr._edited_java(rows, counts),
            "model_rows": jr._edited_java(model_primary, edited_model_counts),
        },
        "models": {
            "primary": primary,
            "without_edited": without,
        },
    }


def _parser_subset(parser: dict[str, Any], ids: set[str], accepted: int) -> dict[str, Any]:
    detail = [
        item for item in parser.get("repos", [])
        if str(item.get("repo_id")) in ids
    ]
    mismatches = [
        item for item in (parser.get("summary", {}).get("mismatches") or [])
        if str(item.get("repo_id")) in ids
    ]

    def total(field: str) -> int:
        return sum(int(item.get(field) or 0) for item in detail)

    java_fields = (
        "own_files", "own_loc", "parse_errors", "syntactic_errors",
        "swallowed_occurrences", "deep_if_occurrences", "dep_cycle_cycles",
        "unresolved_imports", "external_imports", "missing_blobs",
    )
    by_java: dict[str, int] = {field: total(field) for field in java_fields}
    by_java["repos"] = len(detail)
    by_java["bundle_match_repos"] = sum(1 for item in detail if item.get("bundle_match"))
    return {
        "summary": {
            "accepted_repos": accepted,
            "repos_checked": len(detail),
            "repos_bundle_match": by_java["bundle_match_repos"],
            "repos_with_errors": [
                item.get("repo_id") for item in detail if item.get("error")
            ],
            "missing_blobs": total("missing_blobs"),
            "by_lang": {"java": by_java},
            "mismatches": mismatches,
        },
        "repos": detail,
    }


def _screening_block(
    db_path: Path,
    plan_025: dict[str, Any] | None,
    plan_026: dict[str, Any] | None,
) -> dict[str, Any]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    plan_names = {"java_random_025": plan_025, "java_random_026": plan_026}
    plans: dict[str, Any] = {}
    try:
        for plan_name in sorted(plan_names):
            batches = []
            for row in conn.execute(
                """
                SELECT sp.batch AS batch, COUNT(*) AS planned,
                  SUM(CASE WHEN r.attempts > 0 THEN 1 ELSE 0 END) AS attempted,
                  SUM(CASE WHEN r.status = 'accepted' THEN 1 ELSE 0 END) AS accepted,
                  SUM(CASE WHEN r.status = 'rejected'
                            AND r.status_reason NOT LIKE 'excluded_%'
                           THEN 1 ELSE 0 END) AS rejected,
                  SUM(CASE WHEN r.status = 'candidate' AND r.attempts > 0
                           THEN 1 ELSE 0 END) AS clone_failed
                FROM screening_plan sp JOIN repos r ON r.id = sp.repo_id
                WHERE sp.plan = ? GROUP BY sp.batch ORDER BY sp.batch
                """,
                (plan_name,),
            ):
                batches.append({
                    "plan": plan_name,
                    "batch": int(row["batch"]),
                    "planned": int(row["planned"]),
                    "attempted": int(row["attempted"] or 0),
                    "accepted": int(row["accepted"] or 0),
                    "rejected": int(row["rejected"] or 0),
                    "clone_failed": int(row["clone_failed"] or 0),
                })
            rejected_by_reason: dict[str, int] = {}
            for row in conn.execute(
                """
                SELECT r.status_reason AS reason, COUNT(*) AS c
                FROM screening_plan sp JOIN repos r ON r.id = sp.repo_id
                WHERE sp.plan = ? AND r.status = 'rejected'
                  AND r.status_reason NOT LIKE 'excluded_%'
                GROUP BY r.status_reason ORDER BY r.status_reason
                """,
                (plan_name,),
            ):
                rejected_by_reason[row["reason"]] = int(row["c"])
            clone_failed = [
                dict(row) for row in conn.execute(
                    """
                    SELECT r.id, r.full_name, r.cohort, r.attempts,
                           r.next_attempt_at, r.last_error
                    FROM screening_plan sp JOIN repos r ON r.id = sp.repo_id
                    WHERE sp.plan = ? AND r.status = 'candidate' AND r.attempts > 0
                    ORDER BY r.id
                    """,
                    (plan_name,),
                )
            ]
            by_cohort = []
            for row in conn.execute(
                """
                SELECT r.cohort AS cohort, COUNT(*) AS attempted,
                  SUM(CASE WHEN r.status = 'accepted' THEN 1 ELSE 0 END) AS accepted,
                  SUM(CASE WHEN r.status = 'rejected'
                            AND r.status_reason NOT LIKE 'excluded_%'
                           THEN 1 ELSE 0 END) AS rejected,
                  SUM(CASE WHEN r.status = 'candidate' AND r.attempts > 0
                           THEN 1 ELSE 0 END) AS clone_failed
                FROM screening_plan sp JOIN repos r ON r.id = sp.repo_id
                WHERE sp.plan = ? AND (r.attempts > 0 OR r.status = 'accepted')
                GROUP BY r.cohort ORDER BY r.cohort
                """,
                (plan_name,),
            ):
                by_cohort.append({
                    "cohort": row["cohort"],
                    "attempted": int(row["attempted"] or 0),
                    "accepted": int(row["accepted"] or 0),
                    "rejected": int(row["rejected"] or 0),
                    "clone_failed": int(row["clone_failed"] or 0),
                })
            summary = plan_names[plan_name] or {}
            attempted = sum(item["attempted"] for item in batches)
            accepted = sum(item["accepted"] for item in batches)
            rejected = sum(item["rejected"] for item in batches)
            clone_failed_n = sum(item["clone_failed"] for item in batches)
            planned = sum(item["planned"] for item in batches)
            plans[plan_name] = {
                "plan_name": plan_name,
                "plan_size": summary.get("plan_size", planned),
                "batches_planned": summary.get("batches_planned", len(batches)),
                "batches_attempted": sum(1 for item in batches if item["attempted"] > 0),
                "attempted_total": attempted,
                "accepted_total": accepted,
                "screening_rejected_total": rejected,
                "screening_rejected_by_reason": dict(sorted(rejected_by_reason.items())),
                "clone_failed_total": clone_failed_n,
                "clone_failed_candidates": clone_failed,
                "by_cohort": by_cohort,
                "batches": batches,
                "target_accepted": summary.get("target_accepted"),
                "max_attempts": summary.get("max_attempts"),
                "total_group_counts": summary.get("total_group_counts"),
                "cumulative_plan_size": summary.get("cumulative_plan_size"),
            }
        runs = []
        for row in conn.execute(
            "SELECT id, params_json, stats_json, started_at, finished_at "
            "FROM analysis_runs WHERE command = 'screen' ORDER BY id"
        ):
            params = json.loads(row["params_json"] or "{}")
            stats = json.loads(row["stats_json"] or "{}")
            runs.append({
                "id": int(row["id"]),
                "plan": params.get("plan"),
                "limit": params.get("limit"),
                "workers": params.get("workers"),
                "started_at": row["started_at"],
                "finished_at": row["finished_at"],
                "processed": int(stats.get("processed", 0)),
                "screened": int(stats.get("screened", 0)),
                "rejected": int(stats.get("rejected", 0)),
                "retried": int(stats.get("retried", 0)),
                "failed": int(stats.get("failed", 0)),
                "cache_hits": int(stats.get("cache_hits", 0)),
            })
        api_rows = int(conn.execute("SELECT COUNT(*) FROM api_usage").fetchone()[0])
    finally:
        conn.close()

    def combine(field: str) -> int:
        return sum(plans[name][field] for name in plans)

    rejected_combined: dict[str, int] = {}
    for name in plans:
        for reason, count in plans[name]["screening_rejected_by_reason"].items():
            rejected_combined[reason] = rejected_combined.get(reason, 0) + count
    runs_by_plan: dict[str, Any] = {}
    for name in sorted(plans):
        subset = [run for run in runs if run["plan"] == name]
        runs_by_plan[name] = {
            "calls": len(subset),
            "processed": sum(item["processed"] for item in subset),
        }
    return {
        "plans": plans,
        "plan_batches": [item for name in sorted(plans) for item in plans[name]["batches"]],
        "attempted_total": combine("attempted_total"),
        "accepted_total": combine("accepted_total"),
        "screening_rejected_total": combine("screening_rejected_total"),
        "screening_rejected_by_reason": dict(sorted(rejected_combined.items())),
        "clone_failed_total": combine("clone_failed_total"),
        "screen_runs": runs,
        "runs_by_plan": runs_by_plan,
        "screen_calls_processed": sum(item["processed"] for item in runs),
        "api_usage_rows": api_rows,
    }


def _comparison_block(args: argparse.Namespace) -> dict[str, Any] | None:
    comparison = jr._comparison_block(args) or {}
    old = None
    old_path = getattr(args, "old_summary", None)
    if old_path:
        payload = json.loads(Path(old_path).read_text(encoding="utf-8"))
        metrics = {}
        for sensitivity in ("primary", "without_edited"):
            block = payload["models"][sensitivity]["java"]
            kinds = dict(block.get("kinds") or {})
            if "dep_cycle" not in kinds:
                sparse_dep = (payload.get("sparse") or {}).get("java", {}).get("dep_cycle")
                if sparse_dep is not None:
                    kinds["dep_cycle"] = {
                        "sparse_outcome": bool(sparse_dep.get("sparse")),
                        "sparse": sparse_dep,
                    }
            metrics[sensitivity] = {
                "common": block["common"],
                "mundlak_common": block["mundlak_common"],
                "kinds": kinds,
                "placebo": block["placebo"],
            }
        old = {
            "path": old_path,
            "meta": payload.get("meta"),
            "settings": payload.get("settings"),
            "metrics": metrics,
            "sample": payload.get("sample"),
            "inputs": payload.get("inputs"),
            "sparse": payload.get("sparse"),
            "plan": payload.get("plan"),
        }
    if old is not None:
        comparison["old_025"] = old
    return comparison or None


def compute_summary(args: argparse.Namespace) -> dict[str, Any]:
    canonical = Path(args.canonical)
    counts_path = Path(args.edited_counts)
    new_plan_csv = Path(args.new_plan_csv)
    sha_before = _sha256(canonical)
    if args.expected_sha and sha_before != args.expected_sha:
        raise wra.AnalysisError(
            f"canonical sha256 {sha_before} != expected {args.expected_sha}"
        )
    if args.expected_counts_sha and _sha256(counts_path) != args.expected_counts_sha:
        raise wra.AnalysisError("edited_counts sha256 does not match expected")
    rows_all, _fields = ma.load_canonical(canonical)
    if any(row["attribution_role"] != "direct_agent" for row in rows_all):
        raise wra.AnalysisError("canonical export contains non-direct_agent rows")
    if any(row["lang_group"] != "java" for row in rows_all):
        raise wra.AnalysisError("canonical export contains non-java rows")
    counts = wra.load_edited_counts(counts_path)
    new_ids = _plan_ids(new_plan_csv)
    new_rows = [row for row in rows_all if str(row["repo_id"]) in new_ids]
    if not new_rows:
        raise wra.AnalysisError("new plan has no canonical rows")
    validation = None
    if args.source_export:
        validation = gj._validation(rows_all, Path(args.source_export))
        if not validation["ok"]:
            raise wra.AnalysisError(f"canonical export validation failed: {validation}")
    rebuild = None
    if args.rebuild_canonical:
        rebuild_path = Path(args.rebuild_canonical)
        rebuild_sha = _sha256(rebuild_path)
        rebuild = {
            "path": _rel(args.rebuild_canonical), "sha256": rebuild_sha,
            "matches": rebuild_sha == sha_before,
        }
        if rebuild_sha != sha_before:
            raise wra.AnalysisError(
                f"deterministic rebuild sha256 {rebuild_sha} != canonical {sha_before}"
            )
    subsets = {
        "combined": _analyze_subset(
            rows_all, counts, label=SUBSET_LABELS["combined"],
            boot=args.boot, placebo_replicates=args.placebo_replicates,
            seed=args.seed, placebo_seed=args.placebo_seed, workers=args.workers,
        ),
        "new": _analyze_subset(
            new_rows, counts, label=SUBSET_LABELS["new"],
            boot=args.boot, placebo_replicates=args.placebo_replicates,
            seed=args.seed, placebo_seed=args.placebo_seed, workers=args.workers,
        ),
    }
    accepted_rows = None
    if getattr(args, "accepted_candidates", None):
        accepted_rows = gj._read_accepted_rows(Path(args.accepted_candidates))
    accepted_combined = gj._accepted_block(rows_all, getattr(args, "accepted_candidates", None),
                                           accepted_rows)
    new_accepted_rows = None
    if accepted_rows is not None:
        new_accepted_rows = [row for row in accepted_rows if str(row["id"]) in new_ids]
    accepted_new = gj._accepted_block(new_rows, getattr(args, "accepted_candidates", None),
                                      new_accepted_rows)
    new_accepted_count = len(new_accepted_rows) if new_accepted_rows is not None else 0
    role_descriptive = None
    if args.source_export:
        role_descriptive = gj._role_block(args.source_export, accepted_rows, rows_all)
    frame_summary = None
    if getattr(args, "frame_summary", None):
        frame_summary = json.loads(
            Path(args.frame_summary).read_text(encoding="utf-8")
        )
    plan_025 = None
    if getattr(args, "plan_summary_025", None):
        plan_025 = json.loads(
            Path(args.plan_summary_025).read_text(encoding="utf-8")
        )
    plan_026 = None
    if getattr(args, "plan_summary_026", None):
        plan_026 = json.loads(
            Path(args.plan_summary_026).read_text(encoding="utf-8")
        )
    screening = _screening_block(Path(args.catalog_db), plan_025, plan_026) \
        if args.catalog_db else None
    stop_info = None
    if screening is not None:
        p25 = screening["plans"]["java_random_025"]
        p26 = screening["plans"]["java_random_026"]
        cumulative_accepted = p25["accepted_total"] + p26["accepted_total"]
        cumulative_attempts = p25["attempted_total"] + p26["attempted_total"]
        target = (plan_026 or {}).get("target_accepted") or 150
        if p26["attempted_total"] >= p26["plan_size"]:
            reason = "пройти все 1200 новых слотов (2000 попыток суммарно)"
        elif cumulative_accepted >= target:
            reason = f"остановка после завершённого батча: суммарно принято >= {target}"
        else:
            reason = "скрининг остановлен до исчерпания плана по правилу"
        stop_info = {
            "cumulative_attempts": cumulative_attempts,
            "cumulative_accepted": cumulative_accepted,
            "target_upper": target,
            "new_slots_attempted": p26["attempted_total"],
            "new_slots_planned": p26["plan_size"],
            "reason": reason,
        }
    disk = None
    if args.config:
        cfg = load_config(Path(args.config))
        if args.project_root:
            cfg = dataclasses.replace(cfg, root=Path(args.project_root))
        breakdown = {
            label: budget_mod.dir_size_bytes(path)
            for label, path in budget_mod.corpus_paths(cfg)
        }
        raw_dir = Path(cfg.paths.catalog_db).parent
        raw_path = raw_dir if raw_dir.is_absolute() else cfg.root / raw_dir
        disk = {
            "config": args.config,
            "root": str(cfg.root),
            "target_by_lang": dict(cfg.limits.target_by_lang),
            "target_repos": cfg.limits.target_repos,
            "min_cell_repos": cfg.limits.min_cell_repos,
            "used_bytes": budget_mod.used_bytes(cfg),
            "limit_bytes": cfg.limits.disk_budget_bytes,
            "breakdown": breakdown,
            "raw_dir_label": budget_mod._relative_label(cfg, raw_path),
            "raw_dir_bytes": budget_mod.dir_size_bytes(raw_path),
        }
    parser_check = None
    parser_check_new = None
    if args.parser_check_json:
        parser_check = json.loads(
            Path(args.parser_check_json).read_text(encoding="utf-8")
        )
        parser_check_new = _parser_subset(parser_check, new_ids, new_accepted_count)
    verification = None
    if args.verification_json:
        verification = json.loads(
            Path(args.verification_json).read_text(encoding="utf-8")
        )
    verification_new = None
    if getattr(args, "new_verification_json", None):
        verification_new = json.loads(
            Path(args.new_verification_json).read_text(encoding="utf-8")
        )
    sha_after = _sha256(canonical)
    if sha_after != sha_before:
        raise wra.AnalysisError(
            f"canonical export changed during run: {sha_before} -> {sha_after}"
        )
    comparison = _comparison_block(args)
    return {
        "date": args.date,
        "meta": {
            "edition": "026",
            "title": args.report_title,
            "edition_tag": "#026",
            "source_label": args.source_label,
            "workdir": args.workdir,
        },
        "paths": {
            "canonical": _rel(args.canonical),
            "edited_counts": _rel(args.edited_counts),
            "source_export": _rel(args.source_export),
            "rebuild_canonical": _rel(args.rebuild_canonical),
            "parser_check_json": _rel(args.parser_check_json),
            "parser_check_csv": _rel(args.parser_check_csv),
            "verification_json": _rel(args.verification_json),
            "new_verification_json": _rel(args.new_verification_json),
            "old_summary": _rel(args.old_summary),
            "frame_summary": _rel(args.frame_summary),
            "plan_summary_025": _rel(args.plan_summary_025),
            "plan_summary_026": _rel(args.plan_summary_026),
            "new_plan_csv": _rel(args.new_plan_csv),
            "manifest": _rel(args.manifest),
            "config": _rel(args.config),
            "project_root": args.project_root,
            "catalog_db": _rel(args.catalog_db),
            "accepted_candidates": _rel(args.accepted_candidates),
            "base_summary": _rel(args.base_summary),
            "wave1_summary": _rel(args.wave1_summary),
            "wave1_holdout_summary": _rel(args.wave1_holdout_summary),
            "summary_json": _rel(args.summary_json),
            "models_csv": _rel(args.models_csv),
            "sparse_csv": _rel(args.sparse_csv),
            "out_md": _rel(args.out_md),
        },
        "inputs": {
            "canonical": _rel(args.canonical),
            "canonical_sha256_before": sha_before,
            "canonical_sha256_after": sha_after,
            "edited_counts": _rel(args.edited_counts),
            "edited_counts_sha256": _sha256(counts_path),
            "rows_total": len(rows_all),
            "repos_total": len({row["repo_id"] for row in rows_all}),
            "rows_touched_loc_zero": len(rows_all) - subsets["combined"]["model_rows"],
            "model_rows": subsets["combined"]["model_rows"],
            "model_repos": subsets["combined"]["model_repos"],
            "new_plan_repo_ids": len(new_ids),
            "new_rows_total": subsets["new"]["rows_total"],
            "new_repos_total": subsets["new"]["repos_total"],
            "new_model_rows": subsets["new"]["model_rows"],
            "new_model_repos": subsets["new"]["model_repos"],
            "validation": validation,
            "rebuild": rebuild,
            "parser_check_summary": parser_check["summary"] if parser_check else None,
            "parser_check_new_summary": (
                parser_check_new["summary"] if parser_check_new else None
            ),
        },
        "settings": {
            "boot": args.boot,
            "placebo_replicates": args.placebo_replicates,
            "seed": args.seed,
            "placebo_seed": args.placebo_seed,
            "workers": args.workers,
            "kinds": list(KINDS),
            "kind_model": list(KIND_MODEL),
            "omitted_kind": "dep_cycle",
            "gaps": {key: subsets[key]["gap"] for key in ("combined", "new")},
            "q1": {key: subsets[key]["q1"] for key in ("combined", "new")},
            "q3": {key: subsets[key]["q3"] for key in ("combined", "new")},
        },
        "subsets": subsets,
        "frame": frame_summary,
        "plans": {"java_random_025": plan_025, "java_random_026": plan_026},
        "screening": screening,
        "stop": stop_info,
        "accepted": accepted_combined,
        "accepted_new": accepted_new,
        "role_descriptive": role_descriptive,
        "disk": disk,
        "verification": verification["models"] if verification else None,
        "verification_new": verification_new["models"] if verification_new else None,
        "parser_check": parser_check,
        "parser_check_new": parser_check_new,
        "comparison": comparison,
    }


# ---------------------------------------------------------------- rendering


def _fmt_common_row(subset: str, sensitivity: str, summary: dict[str, Any]) -> list[str]:
    block = summary["subsets"][subset]
    models = block["models"][sensitivity]
    c = models["common"]
    q1 = block["q1"]
    q3 = block["q3"]
    label = f"{SUBSET_LABELS[subset]}, {SENSITIVITY_LABELS[sensitivity]}"
    if not c.get("available"):
        return [
            f"| {label} | — | — | — | — | — | — | — | — | — | недоступно: {c.get('error', '—')} | — | — |"
        ]
    placebo = (models.get("placebo") or {}).get("common_rr", {})
    verdict_text = (
        "не оценивается (Q3−Q1=0)"
        if block["gap"] == 0 else gj._verdict(c.get("verdict"))
    )
    return [
        f"| {label} | {c['n_obs']} | {c['n_repos']} | {c.get('effective_repos')} | "
        f"{c['events']} | {gj._fnum(q1, 3)} | {gj._fnum(q3, 3)} | "
        f"{gj._fnum(block['gap'], 3)} | {gj._fnum(c.get('beta'), 3)} | "
        f"{gj._fnum(c.get('rr'))} {gj._ci_text(c.get('ci'))} | "
        f"{verdict_text} | {(c.get('bootstrap') or {}).get('failures', '—')} | "
        f"{gj._placebo_text(placebo)} |"
    ]


def _render_common_models(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| Срез | n | Репоз. | Эффективных репоз. | Событий | Q1(D) | Q3(D) | Q3−Q1 | "
        "β_D | RR [95% ДИ] | Вердикт | Неудач бутстрепа | Плацебо: медиана [95% интервал], проходит |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|",
    ]
    for subset in ("combined", "new"):
        for sensitivity in ("primary", "without_edited"):
            lines += _fmt_common_row(subset, sensitivity, summary)
    return lines


def _render_mundlak_common(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| Срез | β внутри | RR_внутри [95% ДИ] | Вердикт | β между | RR_между [95% ДИ] | "
        "Вердикт | θ | Неудач |",
        "|---|---:|---|---:|---:|---|---:|---:|---:|",
    ]
    for subset in ("combined", "new"):
        for sensitivity in ("primary", "without_edited"):
            m = summary["subsets"][subset]["models"][sensitivity]["mundlak_common"]
            label = f"{SUBSET_LABELS[subset]}, {SENSITIVITY_LABELS[sensitivity]}"
            if not m.get("available"):
                lines.append(
                    f"| {label} | — | недоступно: {m.get('error', '—')} | — | — | — | — | — | — |"
                )
                continue
            lines.append(
                f"| {label} | {gj._fnum(m.get('beta_within'), 3)} | "
                f"{gj._fnum(m.get('rr_within'))} {gj._ci_text(m.get('ci_within'))} | "
                f"{gj._verdict(m.get('verdict_within'))} | {gj._fnum(m.get('beta_between'), 3)} | "
                f"{gj._fnum(m.get('rr_between'))} {gj._ci_text(m.get('ci_between'))} | "
                f"{gj._verdict(m.get('verdict_between'))} | {gj._fnum(m.get('theta'))} | "
                f"{(m.get('bootstrap') or {}).get('failures', '—')} |"
            )
    return lines


def _kind_entry(summary: dict[str, Any], subset: str, sensitivity: str, kind: str):
    return summary["subsets"][subset]["models"][sensitivity]["kinds"][kind]


def _render_kind_section(summary: dict[str, Any]) -> list[str]:
    lines = [
        "### Видовая часть (двухвидовая модель `swallowed_error` + `deep_if`; `dep_cycle` не входит)",
        "",
    ]
    for subset in ("combined", "new"):
        sparse = summary["subsets"][subset]["sparse"]
        sample = summary["subsets"][subset]["sample"]
        lines.append(
            f"{SUBSET_LABELS[subset]}: `swallowed_error` "
            f"{sparse['swallowed_error']['total_events']} событий / "
            f"{sparse['swallowed_error']['event_repos']} репоз."
            f"{' (sparse)' if sparse['swallowed_error']['sparse'] else ''}; `deep_if` "
            f"{sparse['deep_if']['total_events']} / {sparse['deep_if']['event_repos']}"
            f"{' (sparse)' if sparse['deep_if']['sparse'] else ''}; `dep_cycle` "
            f"{sparse['dep_cycle']['total_events']} / {sparse['dep_cycle']['event_repos']}"
            f" (density_dep_cycle>0 у "
            f"{sample['densities_nonzero_rows']['density_dep_cycle']} строк модели; "
            "Java-циклы пакетов считаются как в #020, для Go не строятся)."
        )
    lines.append("")
    lines.append(
        f"Правило #004/#018: исход sparse при <{fm.SPARSE_OUTCOME_EVENTS} событиях или "
        f"<{fm.SPARSE_OUTCOME_REPOS} репозиториях; клетка (контекст B, исход A) sparse при "
        f"<{fm.SPARSE_CELL_EVENTS} событиях A у коммитов с `d_iB>0` или "
        f"<{fm.SPARSE_CELL_REPOS} репозиториях. Двухвидовая модель оценена для обоих видов; "
        "контраст Δ_A — диагональ против единственного соседа `deep_if`; eligibility "
        "вердикта проверяется по трём предзаданным контекстам."
    )
    lines.append("")
    lines.append(
        "| Срез | Вид A | Событий | β→A swallowed | β→A deep_if | Δ_A | RR_A [95% ДИ] | "
        "p напр. | p Holm | Вердикт | Клетки sparse | Плацебо: медиана [95% интервал], проходит |"
    )
    lines.append("|---|---|---:|---:|---:|---:|---|---:|---:|---|---|---|")
    for subset in ("combined", "new"):
        for sensitivity in ("primary", "without_edited"):
            label = f"{SUBSET_LABELS[subset]}, {SENSITIVITY_LABELS[sensitivity]}"
            block = summary["subsets"][subset]["models"][sensitivity]
            for kind in KIND_MODEL:
                entry = block["kinds"][kind]
                if entry.get("sparse_outcome"):
                    lines.append(
                        f"| {label} | `{kind}` | {entry['sparse']['total_events']} | — | — | — | — | — | — | "
                        f"sparse: {entry['sparse']['event_repos']} репоз. | — | — |"
                    )
                elif not entry.get("available"):
                    lines.append(
                        f"| {label} | `{kind}` | — | — | — | — | — | — | — | недоступно: {entry.get('error', '—')} | — | — |"
                    )
                else:
                    sparse_cells = gj._sparse_cell_names(entry)
                    placebo = (block.get("placebo") or {}).get(f"kind_{kind}_rr", {})
                    betas = entry.get("beta", {})
                    verdict = (
                        f"{gj._verdict(entry.get('verdict'))} (eligible={entry.get('verdict_eligible')})"
                        if entry.get("verdict") is not None
                        else f"— ({gj._kind_no_verdict_reason(entry)})"
                    )
                    lines.append(
                        f"| {label} | `{kind}` | {entry.get('events')} | "
                        f"{gj._fnum(betas.get('swallowed_error'), 3)} | "
                        f"{gj._fnum(betas.get('deep_if'), 3)} | "
                        f"{gj._fnum(entry.get('delta'), 3)} | "
                        f"{gj._fnum(entry.get('rr'))} {gj._ci_text(entry.get('ci'))} | "
                        f"{gj._fnum(entry.get('bootstrap_p_direction'), 3)} | "
                        f"{gj._fnum(entry.get('p_holm'), 3)} | {verdict} | "
                        f"{', '.join(f'`{c}`' for c in sparse_cells) if sparse_cells else 'нет'} | "
                        f"{gj._placebo_text(placebo)} |"
                    )
    lines.append("")
    for subset in ("combined", "new"):
        for sensitivity in ("primary", "without_edited"):
            label = f"{SUBSET_LABELS[subset]}, {SENSITIVITY_LABELS[sensitivity]}"
            block = summary["subsets"][subset]["models"][sensitivity]
            for kind in KIND_MODEL:
                entry = block["kinds"][kind]
                if entry.get("available") and entry.get("verdict") is not None:
                    p_holm = entry.get("p_holm")
                    if (p_holm is not None and p_holm > 0.05
                            and entry.get("verdict") in ("growth", "negative")):
                        lines.append(
                            f"`{kind}` ({label}): формальный вердикт "
                            f"«{gj._verdict(entry.get('verdict'))}» по 95% ДИ и eligibility, "
                            f"но p Holm={gj._fnum(p_holm, 3)} > 0,05 — по Holm-поправке "
                            "контраст не значим."
                        )
    lines.append("")
    lines.append("#### Мундлак по видам (двухвидовая модель, описательно)")
    lines.append("")
    lines.append(
        "| Срез | Вид A | beta внутри swallowed | beta внутри deep_if | Δ внутри | RR внутри [95% ДИ] | "
        "beta между swallowed | beta между deep_if | Δ между | RR между [95% ДИ] | θ | Неудач |"
    )
    lines.append("|---|---|---|---:|---:|---:|---|---:|---:|---:|---|---:|---:|")
    for subset in ("combined", "new"):
        for sensitivity in ("primary", "without_edited"):
            label = f"{SUBSET_LABELS[subset]}, {SENSITIVITY_LABELS[sensitivity]}"
            block = summary["subsets"][subset]["models"][sensitivity]
            for kind in KIND_MODEL:
                entry = block["kinds"][kind]
                if entry.get("sparse_outcome"):
                    lines.append(f"| {label} | `{kind}` | — | — | — | sparse исход | — | — | — | — | — | — |")
                    continue
                m = block["mundlak_kinds"][kind]
                if not m.get("available"):
                    lines.append(
                        f"| {label} | `{kind}` | — | — | — | недоступно: {m.get('error', '—')} | — | — | — | — | — | — |"
                    )
                    continue
                bw, bb = m.get("beta_within", {}), m.get("beta_between", {})
                lines.append(
                    f"| {label} | `{kind}` | {gj._fnum(bw.get('swallowed_error'), 3)} | "
                    f"{gj._fnum(bw.get('deep_if'), 3)} | {gj._fnum(m.get('delta_within'), 3)} | "
                    f"{gj._fnum(m.get('rr_within'))} {gj._ci_text(m.get('ci_within'))} | "
                    f"{gj._fnum(bb.get('swallowed_error'), 3)} | {gj._fnum(bb.get('deep_if'), 3)} | "
                    f"{gj._fnum(m.get('delta_between'), 3)} | "
                    f"{gj._fnum(m.get('rr_between'))} {gj._ci_text(m.get('ci_between'))} | "
                    f"{gj._fnum(m.get('theta'))} | {(m.get('bootstrap') or {}).get('failures', '—')} |"
                )
    lines.append("")
    return lines


def _render_sample_tables(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| Срез | Строк direct | Репоз. | Строк в модели | Репоз. в модели | `touched_loc=0` | Своих строк |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for subset in ("combined", "new"):
        item = summary["subsets"][subset]["sample"]
        lines.append(
            f"| {SUBSET_LABELS[subset]} | {item['rows']} | {item['repos']} | "
            f"{item['model_rows']} | {item['model_repos']} | {item['touched_loc_zero']} | "
            f"{item['added_own_lines']} |"
        )
    lines += [
        "",
        "| Срез | `new_gross` swallowed | `new_gross` deep_if | `scc_new` | `removed` swallowed | "
        "`removed` deep_if | `touched_existing` swallowed | `touched_existing` deep_if |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]

    def cell(outcomes: dict[str, Any], name: str) -> str:
        entry = outcomes[name]
        return f"{entry['events']} / {entry['repos']} репоз."

    for subset in ("combined", "new"):
        outcomes = summary["subsets"][subset]["sample"]["outcomes"]
        lines.append(
            f"| {SUBSET_LABELS[subset]} | {cell(outcomes, 'new_gross_swallowed_error')} | "
            f"{cell(outcomes, 'new_gross_deep_if')} | {cell(outcomes, 'new_gross_dep_cycle')} | "
            f"{cell(outcomes, 'removed_swallowed_error')} | {cell(outcomes, 'removed_deep_if')} | "
            f"{cell(outcomes, 'touched_existing_swallowed_error')} | "
            f"{cell(outcomes, 'touched_existing_deep_if')} |"
        )
    return lines


def _render_edited_tables(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| Срез | Строки | Вид | Новых вхождений | `edited_in_place` | Доля | Репозиториев |",
        "|---|---|---|---:|---:|---:|---:|",
    ]
    for subset in ("combined", "new"):
        for scope_label, key in (("все строки", "rows"), ("строки модели", "model_rows")):
            for row in summary["subsets"][subset]["edited_in_place"][key]:
                share = row["share"] * 100 if row["share"] is not None else None
                lines.append(
                    f"| {SUBSET_LABELS[subset]} | {scope_label} | `{row['kind']}` | "
                    f"{row['new_occurrences']} | {row['edited_in_place']} | "
                    f"{gj._fnum(share, 1)}% | {row['repos']} |"
                )
    return lines


def _render_sparse_table(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| Срез | Исход A | Событий | Репоз. | Sparse исход | Клетка B→A: событий / репоз. | Sparse клетки |",
        "|---|---|---:|---:|---|---|---|",
    ]
    for subset in ("combined", "new"):
        for kind in KINDS:
            sparse = summary["subsets"][subset]["sparse"][kind]
            cells = "; ".join(
                f"`{context}` {cell['events_in_exposed']} / {cell['repos_in_exposed']}"
                for context, cell in sparse["cells"].items()
            )
            sparse_cells = [
                context for context, cell in sparse["cells"].items() if cell["sparse"]
            ]
            lines.append(
                f"| {SUBSET_LABELS[subset]} | `{kind}` | {sparse['total_events']} | "
                f"{sparse['event_repos']} | {'да' if sparse['sparse'] else 'нет'} | {cells} | "
                f"{', '.join(f'`{c}`' for c in sparse_cells) if sparse_cells else 'нет'} |"
            )
    return lines


def _parser_row(label: str, summary_block: dict[str, Any]) -> list[str]:
    out = summary_block["summary"]
    item = out["by_lang"]["java"]
    return [
        f"| {label} | {out['repos_checked']}/{out['accepted_repos']} | {item['repos']} | "
        f"{item['own_files']} | {item['own_loc']} | {item['parse_errors']} | "
        f"{item['syntactic_errors']} | {item['swallowed_occurrences']} | "
        f"{item['deep_if_occurrences']} | {item['dep_cycle_cycles']} | "
        f"{item['external_imports']} | {item['bundle_match_repos']}/{item['repos']} |"
    ]


def _render_parser_check(summary: dict[str, Any]) -> list[str]:
    parser = summary.get("parser_check")
    if not parser:
        return ["Проверка парсера/`owncode` в этот прогон не передавалась.", ""]
    lines = [
        "| Срез | Проверено/принято | Репоз. | Своих файлов | Своих строк | parse_errors | "
        "syntactic_errors | swallowed | deep_if | циклы | внешние импорты | совпало с bundle |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        *_parser_row(SUBSET_LABELS["combined"], parser),
    ]
    if summary.get("parser_check_new"):
        lines += _parser_row(SUBSET_LABELS["new"], summary["parser_check_new"])
    out = parser["summary"]
    mismatches = out.get("mismatches") or []
    lines += [
        "",
        f"Объединённая выборка: ошибок {len(out.get('repos_with_errors', []))}, "
        f"пропавших blob-ов {out.get('missing_blobs', 0)}, расхождений с `screen_bundle` "
        f"{len(mismatches)}. Это проверка извлечения, а не семантической точности видов долга.",
    ]
    if mismatches:
        parts = []
        for mismatch in mismatches:
            fields = ", ".join(
                f"{field}: проверка {detail['check']} против bundle {detail['bundle']}"
                for field, detail in sorted(mismatch["fields"].items())
            )
            parts.append(f"`{mismatch['full_name']}` ({fields})")
        lines.append("Расхождения `screen_bundle` и проверки: " + "; ".join(parts) + ".")
        lines.append(
            "Причина расхождения: классификация файла по содержимому в проверке "
            "(NUL-байт в первых 4096 байтах или маркер сгенерированного файла) против "
            "классификации по пути, когда скрининг не прочитал содержимое; канонический "
            "экспорт и модели используют классификацию по пути (как `RevFiles`)."
        )
    return lines


def _render_verification(summary: dict[str, Any]) -> list[str]:
    verification = summary.get("verification")
    if not verification:
        return ["Независимая сверка в этот прогон не передавалась.", ""]
    new_verification = summary.get("verification_new")
    lines = [
        "| Срез | Оценка | Основной RR [95% ДИ] (неудач) | Независимый RR [95% ДИ] (неудач, seed 20261220) | Точечное совпадение |",
        "|---|---|---|---|---|",
    ]
    labels = {
        "common_rr": "общая часть",
        "swallowed_error_rr": "`swallowed_error` (2 вида, описательно)",
        "deep_if_rr": "`deep_if` (2 вида, описательно)",
    }
    matched_by_subset = {"combined": 0, "new": 0}
    total_by_subset = {"combined": 0, "new": 0}
    for subset in ("combined", "new"):
        verify_models = verification if subset == "combined" else new_verification
        if not verify_models:
            continue
        block = summary["subsets"][subset]
        for sensitivity, sensitivity_label in (
            ("primary", "основная"), ("without_edited", "без правок на месте"),
        ):
            verify = (verify_models.get(sensitivity) or {}).get("java")
            if not verify:
                continue
            for key, label in labels.items():
                if key not in verify.get("point", {}):
                    continue
                total_by_subset[subset] += 1
                if key == "common_rr":
                    entry = block["models"][sensitivity]["common"]
                else:
                    entry = block["models"][sensitivity]["kinds"].get(key[:-3], {})
                if entry.get("available"):
                    main_rr = entry.get("rr")
                    main_fail = (entry.get("bootstrap") or {}).get("failures")
                    main_text = (
                        f"{gj._fnum(main_rr)} {gj._ci_text(entry.get('ci'))} "
                        f"(неудач {main_fail})"
                    )
                else:
                    main_rr = None
                    main_text = f"недоступно: {entry.get('error', '—')}"
                vpoint = verify["point"].get(key)
                vci = ((verify.get("bootstrap") or {}).get("ci") or {}).get(key)
                vfail = (verify.get("bootstrap") or {}).get("failures")
                same = vpoint is not None and main_rr is not None and abs(vpoint - main_rr) < 1e-9
                if same:
                    matched_by_subset[subset] += 1
                lines.append(
                    f"| {SUBSET_LABELS[subset]}, {sensitivity_label} | {label}: {main_text} | "
                    f"{gj._fnum(vpoint)} {gj._ci_text(vci)} (неудач {vfail}) | "
                    f"{'да' if same else '—'} |"
                )
    lines += [
        "",
        f"Точечные оценки независимой реализации (numpy, профилирование перехватов "
        f"репозиториев, seed бутстрепа 20261220) совпали с основным расчётом: "
        f"объединённая — {matched_by_subset['combined']} из {total_by_subset['combined']}; "
        f"новая часть — {matched_by_subset['new']} из {total_by_subset['new']}. "
        "ДИ отличаются из-за другого seed и генератора ресэмплинга.",
    ]
    for subset in ("combined", "new"):
        if summary["subsets"][subset]["gap"] == 0:
            lines.append(
                f"Для общей части ({SUBSET_LABELS[subset]}) совпадение точек 1.00 относится "
                "к вырожденному gap=0 (Q3−Q1=0), а не к оценке эффекта."
            )
    return lines


def _comparison_kind_fmt(block: dict[str, Any], kind: str) -> str:
    entry = (block.get("kinds") or {}).get(kind)
    if not entry:
        return "—"
    if entry.get("sparse_outcome"):
        sp = entry.get("sparse") or {}
        return f"sparse ({sp.get('total_events')} соб./{sp.get('event_repos')} реп.)"
    if not entry.get("available"):
        return "—"
    return f"{gj._fnum(entry.get('rr'))} {gj._ci_text(entry.get('ci'))}"


def _comparison_common_fmt(entry: Any, *, gap_zero: bool = False) -> tuple[str, str]:
    if entry and entry.get("available"):
        text = f"{gj._fnum(entry.get('rr'))} {gj._ci_text(entry.get('ci'))}"
        verdict = gj._verdict(entry.get("verdict"))
        if gap_zero:
            return text + " (вырожден)", "не оценивается (Q3−Q1=0)"
        return text, verdict
    if gap_zero:
        return "1.00 [1.00; 1.00] (вырожден)", "не оценивается (Q3−Q1=0)"
    return "—", "—"


def _render_comparison(summary: dict[str, Any]) -> list[str]:
    comp = summary.get("comparison") or {}
    lines = [
        "| Выборка | Срез | Общая часть RR [95% ДИ] | Вердикт | `swallowed_error` RR [95% ДИ] | `deep_if` RR [95% ДИ] | `dep_cycle` |",
        "|---|---|---|---|---|---|---|",
    ]

    def add_row(name: str, label: str, block: dict[str, Any], *, gap_zero: bool) -> None:
        common = block.get("common") or {}
        common_text, common_verdict = _comparison_common_fmt(common, gap_zero=gap_zero)
        lines.append(
            f"| {name} | {label} | {common_text} | {common_verdict} | "
            f"{_comparison_kind_fmt(block, 'swallowed_error')} | "
            f"{_comparison_kind_fmt(block, 'deep_if')} | "
            f"{_comparison_kind_fmt(block, 'dep_cycle')} |"
        )

    base = comp.get("base_024")
    if base:
        for sensitivity, label in (("primary", "основная"), ("without_edited", "без правок на месте")):
            block = base["metrics"][sensitivity]
            common = block["common"]
            add_row(
                f"#024 Java (n={common.get('n_obs')}, репоз. {common.get('n_repos')}, соб. {common.get('events')})",
                label, block,
                gap_zero=bool(abs(float((base.get("settings") or {}).get("gaps", {}).get("java", 1.0))) < 1e-15),
            )
    old = comp.get("old_025")
    if old:
        old_gap = (old.get("settings") or {}).get("gaps", {}).get("java")
        for sensitivity, label in (("primary", "основная"), ("without_edited", "без правок на месте")):
            block = old["metrics"][sensitivity]
            common = block["common"]
            add_row(
                f"#025 Java (n={common.get('n_obs')}, репоз. {common.get('n_repos')}, соб. {common.get('events')})",
                label, block, gap_zero=(old_gap == 0),
            )
    for subset in ("combined", "new"):
        dep_sparse = summary["subsets"][subset]["sparse"]["dep_cycle"]
        for sensitivity, label in (("primary", "основная"), ("without_edited", "без правок на месте")):
            block = summary["subsets"][subset]["models"][sensitivity]
            display = dict(block)
            kinds = dict(block.get("kinds") or {})
            kinds["dep_cycle"] = {
                "sparse_outcome": bool(dep_sparse["sparse"]),
                "sparse": dep_sparse,
            }
            display["kinds"] = kinds
            common = block["common"]
            add_row(
                f"**#026 {SUBSET_LABELS[subset]}** (n={common.get('n_obs')}, репоз. {common.get('n_repos')}, соб. {common.get('events')})",
                label, display, gap_zero=(summary["subsets"][subset]["gap"] == 0),
            )
    wave1 = comp.get("wave1_main")
    if wave1:
        for sensitivity, label in (("primary", "основная"), ("without_edited", "без правок на месте")):
            block = wave1["metrics"][sensitivity]
            common = block["common"]
            add_row(
                f"Волна 1 main, все языки (n={common.get('n_obs')}, репоз. {common.get('n_repos')}, соб. {common.get('events')})",
                label, block,
                gap_zero=bool(abs(float((wave1.get("settings") or {}).get("gap", 1.0))) < 1e-15),
            )
    holdout = comp.get("wave1_holdout")
    if holdout:
        for sensitivity, label in (("primary", "основная"), ("without_edited", "без правок на месте")):
            block = holdout["metrics"][sensitivity]
            common = block["common"]
            add_row(
                f"Волна 1 holdout, все языки (n={common.get('n_obs')}, репоз. {common.get('n_repos')}, соб. {common.get('events')})",
                label, block,
                gap_zero=bool(abs(float((holdout.get("settings") or {}).get("gap", 1.0))) < 1e-15),
            )
    lines.append("")
    return lines


def _entry_text(entry: Any) -> str:
    if not entry or not entry.get("available"):
        return "недоступно"
    return (
        f"RR {gj._fnum(entry.get('rr'))} {gj._ci_text(entry.get('ci'))} "
        f"({gj._verdict(entry.get('verdict'))}, p={gj._fnum(entry.get('bootstrap_p_direction'), 3)})"
    )


def _comparison_notes(summary: dict[str, Any]) -> list[str]:
    comp = summary.get("comparison") or {}
    if not comp:
        return []
    notes: list[str] = []
    base = comp.get("base_024")
    old = comp.get("old_025")
    wave1 = comp.get("wave1_main")
    for label, sensitivity in (("основная", "primary"), ("без правок на месте", "without_edited")):
        parts = []
        if base:
            b = base["metrics"][sensitivity]["common"]
            parts.append(f"#024 Java {_entry_text(b)}")
        if old:
            o = old["metrics"][sensitivity]["common"]
            og = (old.get("settings") or {}).get("gaps", {}).get("java")
            if og == 0:
                parts.append("#025 Java RR 1.00 [1.00; 1.00] (не оценивается: Q3−Q1=0)")
            else:
                parts.append(f"#025 Java {_entry_text(o)}")
        for subset in ("combined", "new"):
            block = summary["subsets"][subset]["models"][sensitivity]
            if summary["subsets"][subset]["gap"] == 0:
                parts.append(
                    f"#026 {SUBSET_LABELS[subset]} RR 1.00 [1.00; 1.00] "
                    "(не оценивается: Q3−Q1=0)"
                )
            else:
                c = block["common"]
                placebo = (block.get("placebo") or {}).get("common_rr", {})
                passed = placebo.get("passed")
                parts.append(
                    f"#026 {SUBSET_LABELS[subset]} {_entry_text(c)}, плацебо "
                    f"{'проходит' if passed is True else 'не проходит' if passed is False else '—'}"
                )
        if wave1:
            w = wave1["metrics"][sensitivity]["common"]
            parts.append(f"волна 1 (все языки) {_entry_text(w)}")
        notes.append(f"- Общая часть ({label}): " + "; ".join(parts) + ".")
    for subset in ("combined", "new"):
        block = summary["subsets"][subset]["models"]["primary"]
        mc = block["mundlak_common"]
        if mc.get("available"):
            notes.append(
                f"- Мундлак по общей части ({SUBSET_LABELS[subset]}, основная): внутри "
                f"{gj._fnum(mc.get('rr_within'))} {gj._ci_text(mc.get('ci_within'))} "
                f"({gj._verdict(mc.get('verdict_within'))}), между "
                f"{gj._fnum(mc.get('rr_between'))} {gj._ci_text(mc.get('ci_between'))} "
                f"({gj._verdict(mc.get('verdict_between'))}), θ={gj._fnum(mc.get('theta'))}."
            )
    for kind in KIND_MODEL:
        pieces = []
        if base:
            be = (base["metrics"]["primary"].get("kinds") or {}).get(kind)
            if be and be.get("sparse_outcome"):
                pieces.append("#024 Java sparse")
            elif be and be.get("available"):
                pieces.append(f"#024 Java {_entry_text(be)}")
        if old:
            oe = old["metrics"]["primary"]["kinds"].get(kind)
            if oe and oe.get("sparse_outcome"):
                pieces.append("#025 Java sparse")
            elif oe and oe.get("available"):
                pieces.append(f"#025 Java {_entry_text(oe)}")
        for subset in ("combined", "new"):
            for sensitivity, sens_label in (("primary", "основная"), ("without_edited", "без правок")):
                entry = summary["subsets"][subset]["models"][sensitivity]["kinds"][kind]
                if entry.get("sparse_outcome"):
                    sp = entry.get("sparse") or {}
                    pieces.append(
                        f"#026 {SUBSET_LABELS[subset]} {sens_label}: sparse "
                        f"({sp.get('total_events')}/{sp.get('event_repos')})"
                    )
                elif entry.get("available"):
                    pieces.append(
                        f"#026 {SUBSET_LABELS[subset]} {sens_label}: {_entry_text(entry)}"
                    )
                else:
                    pieces.append(f"#026 {SUBSET_LABELS[subset]} {sens_label}: недоступно")
        if wave1:
            we = (wave1["metrics"]["primary"].get("kinds") or {}).get(kind)
            if we and we.get("available"):
                pieces.append(f"волна 1 {_entry_text(we)}")
        notes.append(f"- `{kind}`: " + "; ".join(pieces) + ".")
    for subset in ("combined", "new"):
        dep = summary["subsets"][subset]["sparse"]["dep_cycle"]
        notes.append(
            f"- `dep_cycle` ({SUBSET_LABELS[subset]}): {dep['total_events']} событий / "
            f"{dep['event_repos']} репоз. в модели "
            f"({'sparse' if dep['sparse'] else 'не sparse'} при порогах "
            f">={fm.SPARSE_OUTCOME_EVENTS} событий и >={fm.SPARSE_OUTCOME_REPOS} репозиториев); "
            "у Go не строится (#020); модель исхода не оценивается."
        )
    stop = summary.get("stop") or {}
    if stop:
        notes.append(
            f"- Объём: суммарно принято {stop.get('cumulative_accepted')} репозиториев "
            f"при {stop.get('cumulative_attempts')} попытках; новых слотов пройдено "
            f"{stop.get('new_slots_attempted')} из {stop.get('new_slots_planned')} "
            f"(правило остановки: {stop.get('reason')}). В модели "
            f"{summary['inputs']['model_repos']} репозиториев (новая часть — "
            f"{summary['inputs']['new_model_repos']})."
        )
    return notes


def _first_paragraph(summary: dict[str, Any]) -> str:
    inp = summary["inputs"]
    combined = summary["subsets"]["combined"]
    new = summary["subsets"]["new"]
    stop = summary.get("stop") or {}
    gap_combined_zero = combined["gap"] == 0
    gap_new_zero = new["gap"] == 0
    parts = [
        "**Противоречие постановки и данных.**",
        f"В объединённом каноническом экспорте {inp['rows_total']} строк `direct_agent` "
        f"в {inp['repos_total']} репозиториях; после исключения {inp['rows_touched_loc_zero']} "
        f"строк с `touched_loc=0` в модели {inp['model_rows']} строк в "
        f"{inp['model_repos']} репозиториях. Новая часть #026: {inp['new_rows_total']} "
        f"строк в {inp['new_repos_total']} репозиториях, в модели {inp['new_model_rows']} "
        f"строк в {inp['new_model_repos']} репозиториях.",
    ]
    if stop:
        parts.append(
            f"Принято по #025+#026 {stop.get('cumulative_accepted')} репозиториев при "
            f"{stop.get('cumulative_attempts')} попытках (новых слотов "
            f"{stop.get('new_slots_attempted')}/{stop.get('new_slots_planned')}, правило "
            f"остановки: {stop.get('reason')})."
        )
        target_upper = int(stop.get("target_upper") or 150)
        accepted_n = int(stop.get("cumulative_accepted") or 0)
        if accepted_n > target_upper:
            parts.append(
                f"Ориентир 130–150 принятых превышен на {accepted_n - target_upper} "
                f"репозиториев: план пройден целиком (1200 новых слотов, 2000 попыток). "
                "Ранняя остановка при 150 не сработала, поскольку цикл скрининга считал "
                "только `status='accepted'` (как записано в дизайне), а новые принятые до "
                "`select` имеют `status='screened'`; ручного добора и отбора по исходам "
                "не было."
            )
        elif accepted_n < 130:
            parts.append(
                f"Ориентир 130–150 принятых не достигнут: принято {accepted_n} при "
                f"{stop.get('cumulative_attempts')} попытках; ручного добора не было."
            )
    if gap_combined_zero:
        parts.append(
            f"Общая часть объединённой выборки вырождена: Q1(D)=Q3(D)=0 "
            f"(плотность долга >0 у {combined['sample'].get('common_density_nonzero_rows', '—')} "
            f"из {combined['model_rows']} строк модели); доза log1p(D) между квартилями не "
            "варьирует, RR 1.00 [1.00; 1.00] — не оценка эффекта, плацебо также вырождено."
        )
    else:
        c = combined["models"]["primary"]["common"]
        parts.append(
            f"Общая часть объединённой выборки оценивается: Q1(D)={gj._fnum(combined['q1'], 3)}, "
            f"Q3(D)={gj._fnum(combined['q3'], 3)}, Q3−Q1={gj._fnum(combined['gap'], 3)}, "
            f"RR {gj._fnum(c.get('rr'))} {gj._ci_text(c.get('ci'))} "
            f"({gj._verdict(c.get('verdict'))})."
        )
    if gap_new_zero:
        parts.append(
            f"В новой части #026 Q1(D)=Q3(D)=0 (плотность >0 у "
            f"{new['sample'].get('common_density_nonzero_rows', '—')} из {new['model_rows']} "
            "строк модели), поэтому её общая часть не оценивается; это чувствительность, "
            "а не замена объединённому анализу."
        )
    else:
        cnew = new["models"]["primary"]["common"]
        parts.append(
            f"В новой части #026 Q1(D)={gj._fnum(new['q1'], 3)}, Q3(D)={gj._fnum(new['q3'], 3)}, "
            f"RR {gj._fnum(cnew.get('rr'))} {gj._ci_text(cnew.get('ci'))} "
            f"({gj._verdict(cnew.get('verdict'))})."
        )
    records = []
    for subset in ("combined", "new"):
        sp = summary["subsets"][subset]["sparse"]
        records.append(
            f"{SUBSET_LABELS[subset]}: `swallowed_error` "
            f"{'sparse' if sp['swallowed_error']['sparse'] else 'не sparse'} "
            f"({sp['swallowed_error']['total_events']}/{sp['swallowed_error']['event_repos']}), "
            f"`deep_if` {'sparse' if sp['deep_if']['sparse'] else 'не sparse'} "
            f"({sp['deep_if']['total_events']}/{sp['deep_if']['event_repos']}), `dep_cycle` "
            f"{'sparse' if sp['dep_cycle']['sparse'] else 'не sparse'} "
            f"({sp['dep_cycle']['total_events']}/{sp['dep_cycle']['event_repos']})"
        )
    parts.append("Sparse-клетки: " + "; ".join(records) + ".")
    return " ".join(parts)


def _render_short(summary: dict[str, Any]) -> list[str]:
    lines = []
    combined = summary["subsets"]["combined"]
    new = summary["subsets"]["new"]
    lines.append(
        f"- **Основной анализ — объединённая выборка #025+#026.** Общая часть внутри "
        f"репозитория (FE, `direct_agent`, `touched_loc>0`): "
        f"{jr._common_brief_java(combined['models']['primary']['common'])}; без правок на месте: "
        f"{jr._common_brief_java(combined['models']['without_edited']['common'])}."
    )
    for kind in KIND_MODEL:
        lines.append(
            f"  - `{kind}` (двухвидовая модель, описательно): "
            f"{gj._kind_brief(combined['models']['primary']['kinds'][kind])}. Без правок: "
            f"{gj._kind_brief(combined['models']['without_edited']['kinds'][kind])}."
        )
    dep_c = combined["sparse"]["dep_cycle"]
    lines.append(
        f"  - `dep_cycle`: {dep_c['total_events']} событий / {dep_c['event_repos']} репоз. "
        f"({'sparse' if dep_c['sparse'] else 'не sparse'}); модель исхода не оценивается."
    )
    lines.append(
        "- **Чувствительность — новая часть #026.** Общая часть: "
        f"{jr._common_brief_java(new['models']['primary']['common'])}; без правок: "
        f"{jr._common_brief_java(new['models']['without_edited']['common'])}."
    )
    for kind in KIND_MODEL:
        lines.append(
            f"  - `{kind}`: {gj._kind_brief(new['models']['primary']['kinds'][kind])}. Без правок: "
            f"{gj._kind_brief(new['models']['without_edited']['kinds'][kind])}."
        )
    dep_n = new["sparse"]["dep_cycle"]
    lines.append(
        f"  - `dep_cycle`: {dep_n['total_events']} событий / {dep_n['event_repos']} репоз. "
        f"({'sparse' if dep_n['sparse'] else 'не sparse'})."
    )
    screening = summary.get("screening")
    plan_026 = (summary.get("plans") or {}).get("java_random_026") or {}
    frame = summary.get("frame") or {}
    if screening:
        lines.append(
            f"- Рамка и план: {frame.get('frame_size')} Java-репозиториев (та же рамка #025, "
            f"seed {frame.get('seed')}); план #026 — {plan_026.get('plan_size')} новых слотов "
            f"(ранги {plan_026.get('plan_rank_min')}..{plan_026.get('plan_rank_max')}, "
            f"батчи {plan_026.get('plan_batch_min')}..{plan_026.get('plan_batch_max')}); "
            f"пройдено {screening['plans']['java_random_026']['attempted_total']} новых слотов."
        )
        lines.append(
            f"- Скрининг суммарно: попыток {screening['attempted_total']}, принято "
            f"{screening['accepted_total']} (из них новых "
            f"{screening['plans']['java_random_026']['accepted_total']}), отклонено "
            f"{screening['screening_rejected_total']} "
            f"({', '.join(f'{k} {v}' for k, v in screening['screening_rejected_by_reason'].items())}); "
            f"`clone_failed` {screening['clone_failed_total']}; вызовов `screen`: "
            f"{sum(v['calls'] for v in screening['runs_by_plan'].values())}."
        )
    lines.append(
        "- Плацебо общей части (проходит: медиана в [0.90; 1.10] и наблюдённая оценка вне "
        "центрального 95 % интервала перестановок; при Q3−Q1=0 не интерпретируется): "
        f"объединённая основная — "
        f"{gj._placebo_passed_text((combined['models']['primary'].get('placebo') or {}).get('common_rr'))}; "
        f"новая часть основная — "
        f"{gj._placebo_passed_text((new['models']['primary'].get('placebo') or {}).get('common_rr'))}."
    )
    if combined["gap"] == 0:
        answer = (
            "- **Ответ.** Общая часть внутри репозитория на объединённой выборке не оценивается: "
            "Q1(D)=Q3(D)=0, доза `log1p(D)` не варьирует, RR 1.00 вырожден; это не отсутствие "
            "эффекта. По видам описательно: "
            f"`swallowed_error` — {gj._kind_brief(combined['models']['primary']['kinds']['swallowed_error'])}; "
            f"`deep_if` — {gj._kind_brief(combined['models']['primary']['kinds']['deep_if'])}. "
            f"Объём — {summary['inputs']['model_repos']} модельных репозиториев, `dep_cycle` "
            "sparse; чувствительность новой части #026 — в разделе оценок."
        )
    else:
        c = combined["models"]["primary"]["common"]
        mc = combined["models"]["primary"]["mundlak_common"]
        answer = (
            "- **Ответ.** На объединённой случайной выборке Java-репозиториев внутрирепозиторная "
            f"FE-ассоциация по общей части — {jr._common_brief_java(c)}; без правок — "
            f"{jr._common_brief_java(combined['models']['without_edited']['common'])}; "
            f"по Мундлаку внутри {gj._fnum(mc.get('rr_within'))} "
            f"{gj._ci_text(mc.get('ci_within'))} ({gj._verdict(mc.get('verdict_within'))}), "
            f"между {gj._fnum(mc.get('rr_between'))} {gj._ci_text(mc.get('ci_between'))} "
            f"({gj._verdict(mc.get('verdict_between'))}) — ДИ Мундлака не публикуются при "
            f">2,5 % неудач бутстрепа ({(mc.get('bootstrap') or {}).get('failures', '—')}/"
            f"{(mc.get('bootstrap') or {}).get('replicates', '—')}). По видам описательно: "
            f"`swallowed_error` — {gj._kind_brief(combined['models']['primary']['kinds']['swallowed_error'])}; "
            f"`deep_if` — {gj._kind_brief(combined['models']['primary']['kinds']['deep_if'])}. "
            f"Объём — {summary['inputs']['model_repos']} модельных репозиториев; `dep_cycle` "
            f"{'sparse' if dep_c['sparse'] else 'не sparse'}."
        )
    lines.append(answer)
    return lines


def _render_limits(summary: dict[str, Any]) -> list[str]:
    inp = summary["inputs"]
    combined = summary["subsets"]["combined"]
    new = summary["subsets"]["new"]
    screening = summary.get("screening")
    stop = summary.get("stop")
    lines = []
    accepted_text = ""
    if summary.get("accepted"):
        accepted = summary["accepted"]
        by_cohort = accepted.get("by_lang_cohort", {}).get("java", {})
        accepted_text = " Когорты всех принятых: " + ", ".join(
            f"{cohort} {count}" for cohort, count in by_cohort.items()
        ) + "."
    screening_text = ""
    if screening:
        screening_text = (
            f" Попыток скрининга {screening['attempted_total']}, принято "
            f"{screening['accepted_total']}, отклонено {screening['screening_rejected_total']}"
            f" ({', '.join(f'{k} {v}' for k, v in screening['screening_rejected_by_reason'].items())}), "
            f"clone_failed {screening['clone_failed_total']}."
        )
    lines.append(
        f"- Объём: в объединённом каноническом экспорте {inp['rows_total']} строк "
        f"`direct_agent` в {inp['repos_total']} репозиториях; после исключения "
        f"{inp['rows_touched_loc_zero']} строк с `touched_loc=0` в модели "
        f"{inp['model_rows']} строк / {inp['model_repos']} репозиториев / "
        f"{combined['models']['primary']['common'].get('events', '—')} событий общей части. "
        f"Новая часть #026: {inp['new_rows_total']} строк в {inp['new_repos_total']} "
        f"репозиториях, в модели {inp['new_model_rows']} строк / {inp['new_model_repos']} "
        f"репозиториев / {new['models']['primary']['common'].get('events', '—')} событий. "
        + accepted_text + screening_text
    )
    if stop:
        extra = ""
        accepted_n = int(stop.get("cumulative_accepted") or 0)
        target_upper = int(stop.get("target_upper") or 150)
        if accepted_n > target_upper:
            extra = (
                f" Ориентир 130–150 превышен на {accepted_n - target_upper}: ранняя "
                "остановка при 150 не сработала, поскольку цикл считал только "
                "`status='accepted'` до `select` (новые принятые имеют `status='screened'`); "
                "план пройден целиком, все принятые из завершённых батчей вошли в выборку."
            )
        elif accepted_n < 130:
            extra = " Ориентир 130–150 не достигнут; ручного добора не было."
        lines.append(
            f"- Правило остановки: {stop.get('reason')}; суммарно принято "
            f"{accepted_n} при {stop.get('cumulative_attempts')} попытках "
            f"(новых слотов {stop.get('new_slots_attempted')}/{stop.get('new_slots_planned')}); "
            "ручного добора не было." + extra
        )
    for subset, name in (("combined", "объединённая #025+#026"), ("new", "новая часть #026")):
        block = summary["subsets"][subset]
        if block["gap"] == 0:
            sample_j = block["sample"]
            lines.append(
                f"- Общая часть ({name}): Q1(D)=Q3(D)=0; плотность долга >0 у "
                f"{sample_j.get('common_density_nonzero_rows', '—')} из {block['model_rows']} "
                f"строк модели (D=0 у {sample_j.get('common_density_zero_rows', '—')} строк), "
                "поэтому квартильная доза не варьирует и RR общей части 1.00 вырождены — "
                "это не оценка отсутствия эффекта. Видовые оценки не зависят от этого "
                "вырождения (своя доза `density_<вид>` с log1p)."
            )
        else:
            c = block["models"]["primary"]["common"]
            placebo = (block["models"]["primary"].get("placebo") or {}).get("common_rr", {})
            lines.append(
                f"- Общая часть ({name}): Q1(D)={gj._fnum(block['q1'], 3)}, "
                f"Q3(D)={gj._fnum(block['q3'], 3)}, Q3−Q1={gj._fnum(block['gap'], 3)}; "
                f"RR {gj._fnum(c.get('rr'))} {gj._ci_text(c.get('ci'))}; плацебо "
                f"{'проходит' if placebo.get('passed') is True else 'не проходит' if placebo.get('passed') is False else '—'}."
            )
    for subset, name in (("combined", "объединённая #025+#026"), ("new", "новая часть #026")):
        dep = summary["subsets"][subset]["sparse"]["dep_cycle"]
        lines.append(
            f"- Видовая часть ({name}): `dep_cycle` — {dep['total_events']} событий / "
            f"{dep['event_repos']} репоз. ({'sparse' if dep['sparse'] else 'не sparse'}); "
            "двухвидовая модель сравнивает диагональ только с `deep_if`; клетки `dep_cycle` "
            "остаются sparse при порогах #004. Для Java циклы пакетов считаются как в #020."
        )
    for subset, name in (("combined", "объединённая"), ("new", "новая часть")):
        block = summary["subsets"][subset]
        ed_rows = {row["kind"]: row for row in block["edited_in_place"]["model_rows"]}
        lines.append(
            f"- `edited_in_place` ({name}) — механическое правило #018, ручной разметки для Java "
            f"нет; в модели снято `swallowed_error` {ed_rows['swallowed_error']['edited_in_place']}/"
            f"{ed_rows['swallowed_error']['new_occurrences']}, `deep_if` "
            f"{ed_rows['deep_if']['edited_in_place']}/{ed_rows['deep_if']['new_occurrences']}; "
            "`dep_cycle` правилом не покрыт и в чувствительности не меняется."
        )
    parser = summary.get("parser_check")
    if parser:
        out = parser["summary"]
        j = out["by_lang"]["java"]
        new_summary = (summary.get("parser_check_new") or {}).get("summary")
        new_text = ""
        if new_summary:
            jn = new_summary["by_lang"]["java"]
            new_text = (
                f" Новая часть: проверено {new_summary['repos_checked']} из "
                f"{new_summary['accepted_repos']}, сверка с `screen_bundle` "
                f"{jn['bundle_match_repos']}/{jn['repos']}, `parse_errors` "
                f"{jn['parse_errors']}, `syntactic_errors` {jn['syntactic_errors']}."
            )
        lines.append(
            f"- Парсер/owncode: объединённая выборка — проверено {out['repos_checked']} из "
            f"{out['accepted_repos']} принятых, `parse_errors` {j['parse_errors']}, "
            f"`syntactic_errors` {j['syntactic_errors']}, пропавших blob-ов "
            f"{out['missing_blobs']}, сверка с `screen_bundle` "
            f"{j['bundle_match_repos']}/{j['repos']}.{new_text} Это проверка извлечения, "
            "а не семантической точности видов долга; человеческой разметки для Java нет."
        )
    disk = summary.get("disk")
    if disk:
        lines.append(
            f"- Диск: `{disk.get('raw_dir_label')}` {gj._gib(disk.get('raw_dir_bytes'))} GiB; "
            f"общий бюджет {gj._gib(disk.get('used_bytes'))} / {gj._gib(disk.get('limit_bytes'))} GiB. "
            "Платные вызовы и LLM не использовались; сеть — только git для клонов; "
            "`data/annotations/*`, `data/corpora/wave1`, `data/catalog`, `data/cache`, "
            "`tmp/wave4_021`, `tmp/wave5_024`, `tmp/wave5_023`, `tmp/wave6_025` не изменялись."
        )
    return lines


def _render_commands(summary: dict[str, Any]) -> list[str]:
    s = summary["settings"]
    inp = summary["inputs"]
    paths = summary["paths"]
    cfg = paths.get("config") or "configs/java_random_026.yaml"
    raw = "tmp/wave7_026"
    lines = [
        "```bash",
        "cd /home/localadm/projects/arch-mimicry",
        "PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python",
        "export PYTHONPATH=src",
        "# 0. Копия каталога и клонов #025 (клоны #025 читаются только из копии)",
        f"cp -a tmp/wave6_025 {raw}",
        "# 1. План java_random_026: следующие 1200 слотов плана #025 (ранги 801..2000, батчи 9..20)",
        "$PY scripts/java_random_sample.py plan --config configs/java_random_026.yaml \\",
        "  --project-root /home/localadm/projects/arch-mimicry \\",
        "  --frame tmp/wave7_026/frame/frame_repos.csv \\",
        "  --expected-frame-sha256 46b097dc9b3a76ebfbf2204932465fa05ea86299fc8276cdafca9ec7b255d1c5 \\",
        "  --existing-plan-csv tmp/wave6_025/plan/screening_plan.csv \\",
        "  --expected-existing-plan-sha256 6932ead4790b34e2392622b38a8c40a479aa0f30f2af4102c0045c28c9bb71ad \\",
        "  --continued-from-plan java_random_025 --plan-name java_random_026 --task 026 \\",
        "  --batches 12 --batch-size 100 --target-slots 90 --general-slots 10 \\",
        "  --target-accepted 150 --max-attempts 2000 \\",
        "  --out-dir tmp/wave7_026/plan_026 --compact-dir data/discovery/java_random_extended_2026-12-20",
        "# 2. Скрининг новых слотов батчами по 100 (остановка после батча при сумме принятых >= 150)",
    ]
    runs = [
        run for run in ((summary.get("screening") or {}).get("screen_runs") or [])
        if run.get("plan") == "java_random_026"
    ]
    if not runs:
        runs = [{"limit": 100, "workers": 16}]
    for run in runs:
        lines.append(
            f"$PY -m archmimicry --config {cfg} screen --limit {run.get('limit', 100)} "
            f"--workers {run.get('workers', 16)} --plan java_random_026"
        )
    lines += [
        f"$PY -m archmimicry --config {cfg} select",
        f"$PY -m archmimicry --config {cfg} sample --workers 10",
        f"$PY -m archmimicry --config {cfg} export",
        "cp tmp/wave7_026/samples/java_random_026_manifest.json \\",
        "  data/discovery/java_random_extended_2026-12-20/java_random_026_manifest.json",
        "# 3. Канонический экспорт объединённой выборки #025+#026",
        "$PY scripts/wave1_canonical.py \\",
        "  --export tmp/wave7_026/exports/commit_samples.csv \\",
        "  --db tmp/wave7_026/catalog.sqlite \\",
        "  --cache tmp/wave7_026/cache/repos \\",
        "  --manifest data/discovery/java_random_extended_2026-12-20/java_random_026_manifest.json \\",
        "  --repos tmp/wave7_026/exports/accepted_candidates.csv \\",
        f"  --config {cfg} --workers 10 \\",
        "  --out data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv \\",
        "  --summary tmp/wave7_026/canonical_build_summary.json",
        "# 3b. Повторная сборка для детерминизма",
        "$PY scripts/wave1_canonical.py \\",
        "  --export tmp/wave7_026/exports/commit_samples.csv --db tmp/wave7_026/catalog.sqlite \\",
        "  --cache tmp/wave7_026/cache/repos \\",
        "  --manifest data/discovery/java_random_extended_2026-12-20/java_random_026_manifest.json \\",
        "  --repos tmp/wave7_026/exports/accepted_candidates.csv --config configs/java_random_026.yaml \\",
        "  --workers 10 --out tmp/wave7_026/repeat_commit_samples_canonical.csv \\",
        "  --summary tmp/wave7_026/repeat_canonical_build_summary.json && \\",
        "  sha256sum data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv \\",
        "  tmp/wave7_026/repeat_commit_samples_canonical.csv",
        "# 4. edited_in_place по правилу #018",
        "$PY scripts/edited_in_place.py \\",
        "  --canonical data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv \\",
        "  --repos tmp/wave7_026/exports/accepted_candidates.csv \\",
        "  --cache tmp/wave7_026/cache/repos --config configs/java_random_026.yaml \\",
        "  --out-dir tmp/wave7_026/edited_in_place \\",
        "  --out-counts data/mimicry/java_random_extended_2026-12-20_edited_in_place.csv --workers 10",
        "# 5. Проверка парсера/owncode",
        "$PY scripts/go_java_parser_check.py \\",
        "  --db tmp/wave7_026/catalog.sqlite --cache tmp/wave7_026/cache/repos \\",
        "  --repos tmp/wave7_026/exports/accepted_candidates.csv \\",
        "  --config configs/java_random_026.yaml --workers 10 \\",
        "  --out-json data/mimicry/java_random_extended_2026-12-20_parser_check.json \\",
        "  --out-csv data/mimicry/java_random_extended_2026-12-20_parser_check.csv",
        "# 6. Независимый пересчёт: объединённая выборка и новая часть #026",
        "python3 scripts/verify_go_java_mimicry.py \\",
        "  --canonical data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv \\",
        "  --edited-counts data/mimicry/java_random_extended_2026-12-20_edited_in_place.csv \\",
        f"  --boot {s['boot']} --seed 20261220 \\",
        "  --out-json data/mimicry/java_random_extended_2026-12-20_verify.json",
        "python3 scripts/verify_go_java_mimicry.py \\",
        "  --canonical data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv \\",
        "  --edited-counts data/mimicry/java_random_extended_2026-12-20_edited_in_place.csv \\",
        "  --plan-csv data/discovery/java_random_extended_2026-12-20/screening_plan.csv \\",
        f"  --boot {s['boot']} --seed 20261220 \\",
        "  --out-json data/mimicry/java_random_extended_2026-12-20_verify_new.json",
        "# 7. Основной расчёт и отчёт (объединённая выборка и чувствительность новой части)",
        "$PY scripts/java_random_extended_mimicry_report.py \\",
        "  --canonical data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv \\",
        "  --edited-counts data/mimicry/java_random_extended_2026-12-20_edited_in_place.csv \\",
        "  --new-plan-csv data/discovery/java_random_extended_2026-12-20/screening_plan.csv \\",
        "  --rebuild-canonical tmp/wave7_026/repeat_commit_samples_canonical.csv \\",
        "  --source-export tmp/wave7_026/exports/commit_samples.csv \\",
        "  --frame-summary data/discovery/java_random_2026-12-20/frame_summary.json \\",
        "  --plan-summary-025 data/discovery/java_random_2026-12-20/plan_summary.json \\",
        "  --plan-summary-026 data/discovery/java_random_extended_2026-12-20/plan_summary.json \\",
        "  --parser-check-json data/mimicry/java_random_extended_2026-12-20_parser_check.json \\",
        "  --parser-check-csv data/mimicry/java_random_extended_2026-12-20_parser_check.csv \\",
        "  --verification-json data/mimicry/java_random_extended_2026-12-20_verify.json \\",
        "  --new-verification-json data/mimicry/java_random_extended_2026-12-20_verify_new.json \\",
        "  --old-summary data/mimicry/java_random_2026-12-20_summary.json \\",
        "  --base-summary data/mimicry/go_java_expanded_2026-12-20_summary.json \\",
        "  --wave1-summary data/mimicry/within_repo_2026-12-20_main_summary_overrides.json \\",
        "  --wave1-holdout-summary data/mimicry/within_repo_2026-12-20_holdout_summary.json \\",
        "  --config configs/java_random_026.yaml --project-root /home/localadm/projects/arch-mimicry \\",
        "  --catalog-db tmp/wave7_026/catalog.sqlite \\",
        "  --accepted-candidates tmp/wave7_026/exports/accepted_candidates.csv \\",
        "  --manifest data/discovery/java_random_extended_2026-12-20/java_random_026_manifest.json \\",
        f"  --date {summary['date']} --boot {s['boot']} --placebo-replicates {s['placebo_replicates']} \\",
        f"  --seed {s['seed']} --placebo-seed {s['placebo_seed']} --workers {s['workers']} \\",
        f"  --expected-sha {inp['canonical_sha256_before']} \\",
        f"  --expected-counts-sha {inp['edited_counts_sha256']} \\",
        "  --summary-json data/mimicry/java_random_extended_2026-12-20_summary.json \\",
        "  --models-csv data/mimicry/java_random_extended_2026-12-20_models.csv \\",
        "  --sparse-csv data/mimicry/java_random_extended_2026-12-20_sparse_cells.csv \\",
        "  --out-md reports/mimicry/java_random_sample_mimicry_extended_2026-12-20.md",
        "TMPDIR=/home/localadm/projects/arch-mimicry/tmp/026_pytest_tmp $PY -m pytest -q",
        "```",
    ]
    return lines


def render_report(summary: dict[str, Any]) -> str:
    inp = summary["inputs"]
    meta = summary["meta"]
    settings = summary["settings"]
    frame = summary.get("frame")
    plan_025 = (summary.get("plans") or {}).get("java_random_025") or {}
    plan_026 = (summary.get("plans") or {}).get("java_random_026") or {}
    screening = summary.get("screening")
    disk = summary.get("disk")
    lines: list[str] = [_first_paragraph(summary), ""]
    lines.append(
        f"# {meta.get('title') or 'Поиск мимикрии на расширенной случайной выборке Java-репозиториев'} "
        f"— {summary['date']} (#026)"
    )
    lines.append("")
    lines.append("## Коротко")
    lines.append("")
    lines += _render_short(summary)
    lines.append("")
    lines.append("## Рамка, план и скрининг")
    lines.append("")
    if frame:
        lines.append(
            f"- Рамка #025 используется без изменений: `{summary['paths'].get('frame_summary')}`; "
            f"{frame.get('frame_size')} репозиториев (target {frame.get('by_group', {}).get('target')}, "
            f"general {frame.get('by_group', {}).get('general')}); {frame.get('strategy_count')} "
            f"стратегий, {frame.get('search_run_status_counts')}, {frame.get('search_pages_fetched_sum')} "
            f"страниц, сумма `total_count` {frame.get('search_total_count_sum')}; исключено "
            f"пересечение с #021/#024 {frame.get('overlap_candidates_excluded')} кандидатов "
            f"(id из каталогов {frame.get('exclude_db_ids')}). Seed `{frame.get('seed')}`; порядок "
            "`sha256(seed:repo_id)`, страты и группы — как в #025."
        )
    if plan_025:
        lines.append(
            f"- План #025: `{summary['paths'].get('plan_summary_025')}`; "
            f"{plan_025.get('plan_size')} слотов (ранги {plan_025.get('plan_rank_min', 1)}.."
            f"{plan_025.get('plan_rank_max', plan_025.get('plan_size'))}, батчи "
            f"{plan_025.get('plan_batch_min', 1)}..{plan_025.get('plan_batch_max', plan_025.get('batches_planned'))}); "
            f"{plan_025.get('total_group_counts', {}).get('target')} target, "
            f"{plan_025.get('total_group_counts', {}).get('general')} general."
        )
    if plan_026:
        lines.append(
            f"- План #026: `{summary['paths'].get('plan_summary_026')}`; "
            f"{plan_026.get('plan_size')} новых слотов (ранги {plan_026.get('plan_rank_min')}.."
            f"{plan_026.get('plan_rank_max')}, батчи {plan_026.get('plan_batch_min')}.."
            f"{plan_026.get('plan_batch_max')}); {plan_026.get('total_group_counts', {}).get('target')} "
            f"target, {plan_026.get('total_group_counts', {}).get('general')} general; пересечение "
            f"с id плана #025 — 0; sha256 плана `{plan_026.get('plan_csv_sha256')}`. Правило "
            "остановки — `reports/mimicry/java_random_sample_design_extended_2026-12-20.md` "
            f"(цель суммарно 130–150 принятых, максимум {plan_026.get('max_attempts')} попыток)."
        )
    if screening:
        for plan_name in ("java_random_025", "java_random_026"):
            plan = screening["plans"][plan_name]
            target = plan.get("target_accepted")
            lines.append(
                f"- Скрининг `{plan_name}` (в копии `{summary['paths'].get('catalog_db')}`): "
                f"попыток {plan['attempted_total']} из плана {plan['plan_size']}, принято "
                f"{plan['accepted_total']}, отклонено {plan['screening_rejected_total']} "
                f"({', '.join(f'{k} {v}' for k, v in plan['screening_rejected_by_reason'].items()) or '—'}), "
                f"`clone_failed` {plan['clone_failed_total']}, батчей пройдено "
                f"{plan['batches_attempted']}/{plan['batches_planned']}. По батчам "
                "(план/попыток/принято/отклонено): "
                + "; ".join(
                    f"b{item['batch']} {item['planned']}/{item['attempted']}/{item['accepted']}/{item['rejected']}"
                    for item in plan["batches"]
                ) + "."
            )
            if plan.get("by_cohort"):
                lines.append(
                    "  По когортам (попыток/принято/отклонено/clone_failed): "
                    + "; ".join(
                        f"{item['cohort']} {item['attempted']}/{item['accepted']}/"
                        f"{item['rejected']}/{item['clone_failed']}"
                        for item in plan["by_cohort"]
                    ) + "."
                )
            if plan.get("clone_failed_candidates"):
                lines.append(
                    "  Клоны с ошибкой: " + "; ".join(
                        f"`{item['full_name']}` (attempts {item['attempts']}: "
                        f"{item.get('last_error') or '—'})"
                        for item in plan["clone_failed_candidates"]
                    ) + "."
                )
        stop = summary.get("stop") or {}
        lines.append(
            f"- Итог скрининга: суммарно попыток {screening['attempted_total']}, принято "
            f"{screening['accepted_total']} (цель 130–150), новых слотов "
            f"{stop.get('new_slots_attempted')}/{stop.get('new_slots_planned')}; правило "
            f"остановки — {stop.get('reason')}. Вызовов `screen`: "
            f"{sum(item['calls'] for item in screening['runs_by_plan'].values())} "
            f"(#025 {screening['runs_by_plan'].get('java_random_025', {}).get('calls', 0)}, "
            f"#026 {screening['runs_by_plan'].get('java_random_026', {}).get('calls', 0)}), "
            f"обработано по статистике запусков {screening['screen_calls_processed']}, "
            f"уникальных попыток {screening['attempted_total']}; GitHub API записей в каталоге: "
            f"{screening['api_usage_rows']} (discovery в #026 не повторялся)."
        )
    if disk:
        lines.append(
            f"- Диск и API: `{disk.get('raw_dir_label')}` {gj._gib(disk.get('raw_dir_bytes'))} GiB; "
            f"общий бюджет {gj._gib(disk.get('used_bytes'))} / {gj._gib(disk.get('limit_bytes'))} GiB; "
            f"квота select `java: {disk.get('target_by_lang', {}).get('java')}` "
            f"(`target_repos: {disk.get('target_repos')}`, верхняя граница, не цель отбора); "
            "платных вызовов и LLM нет; клоны blobless/sparse."
        )
    lines.append("")
    lines.append("## Входные данные, канонический экспорт и проверки")
    lines.append("")
    lines.append(
        f"- Канонический экспорт (объединённая выборка): `{summary['paths']['canonical']}`, "
        f"sha256 до/после `{inp['canonical_sha256_before']}` / `{inp['canonical_sha256_after']}`. "
        f"Строк: {inp['rows_total']} (`direct_agent`), репозиториев: {inp['repos_total']}; "
        f"исключено `touched_loc=0`: {inp['rows_touched_loc_zero']}; в модели: "
        f"{inp['model_rows']} строк в {inp['model_repos']} репозиториях. Языки: Java "
        f"{inp['rows_total']} / {inp['repos_total']} ({inp['model_rows']} / {inp['model_repos']} "
        f"в модели). Новая часть #026: {inp['new_rows_total']} строк в {inp['new_repos_total']} "
        f"репозиториях, в модели {inp['new_model_rows']} строк / {inp['new_model_repos']} репозиториев."
    )
    lines.append(
        f"- Счётчики `edited_in_place`: `{summary['paths']['edited_counts']}`, sha256 "
        f"`{inp['edited_counts_sha256']}`. Правило #018 (ближайший прецедент #008 в том же файле "
        "+ diff-сопоставление строк); извлечённые `new_gross` совпали с каноническим экспортом "
        "по всем строкам (`new_occurrences` swallowed "
        f"{sum(r['new_occurrences'] for r in summary['subsets']['combined']['edited_in_place']['rows'] if r['kind'] == 'swallowed_error')}, "
        f"deep_if {sum(r['new_occurrences'] for r in summary['subsets']['combined']['edited_in_place']['rows'] if r['kind'] == 'deep_if')}); "
        "`dep_cycle` разбором по строкам не покрыт и в чувствительности не меняется."
    )
    validation = inp.get("validation")
    if validation:
        lines.append(
            f"- Сверка с экспортом {meta.get('source_label', '#026')} "
            f"`{summary['paths'].get('source_export')}` (sha256 `{validation['source_export_sha256']}`, "
            f"direct_agent строк {validation['source_direct_rows']}): отсутствующих строк "
            f"{validation['missing_in_source']}, расхождений исходов "
            f"{sum(validation['outcome_mismatches'].values())}, расхождений флагов "
            f"{sum(validation['flag_mismatches'].values())}; сверка пройдена."
        )
    if inp.get("rebuild"):
        rb = inp["rebuild"]
        lines.append(
            f"- Детерминизм: повторная сборка `{rb['path']}` дала sha256 `{rb['sha256']}`, "
            f"совпадает с каноническим экспортом: {'да' if rb['matches'] else 'нет'}."
        )
    lines.append(
        "- Канонический экспорт повторяет определения #004/#018: offset `log(added_own_lines)`, "
        "ковариаты `log(files_touched)` и `log(touched_loc)`, дозы `log1p` плотностей (`density_*`, "
        "`flag_*`, кольца `density_func/file/dir/repo_*`, `density_invisible_*`), исходы "
        "`new_gross_*`, `removed_*`, `touched_existing_*`, `scc_new`; Java-циклы пакетов "
        "считаются как в #020."
    )
    lines.append("")
    parser_sum = (summary.get("parser_check") or {}).get("summary")
    lines.append(
        f"### Проверка парсера и `owncode` на {parser_sum['repos_checked'] if parser_sum else '—'} "
        f"принятых репозиториях"
    )
    lines.append("")
    lines += _render_parser_check(summary)
    lines.append("")
    lines.append("### Выборка и счётчики (объединённая выборка и новая часть)")
    lines.append("")
    lines += _render_sample_tables(summary)
    lines.append("")
    for subset in ("combined", "new"):
        accepted = summary.get("accepted") if subset == "combined" else summary.get("accepted_new")
        if accepted and accepted.get("without_direct_agent_rows"):
            entries = "; ".join(
                f"`{item['full_name']}` ({item['cohort']}, "
                f"{item['direct_agent_commits_screening']} direct-коммитов в скрининге)"
                for item in accepted["without_direct_agent_rows"]
            )
            lines.append(
                f"Принятые репозитории {SUBSET_LABELS[subset]} без строк `direct_agent` "
                f"в выборке ({len(accepted['without_direct_agent_rows'])}): {entries}."
            )
            lines.append("")
    role = summary.get("role_descriptive")
    if role:
        lines.append(
            f"### Описательно: все {role['sample_rows']} строк экспорта по ролям (без плотностей и моделей)"
        )
        lines.append("")
        lines.append(
            "| Язык | Роль | Строк | Репоз. | Своих строк | new_gross swallowed | "
            "new_gross deep_if | scc_new |"
        )
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|")
        for role_name in ("direct_agent", "inferred_agent", "human_proxy"):
            item = role["by_lang"]["java"][role_name]
            lines.append(
                f"| java | {role_name} | {item['rows']} | {item['repos']} | "
                f"{item['added_own_lines']} | {item['new_gross_swallowed']} | "
                f"{item['new_gross_deep_if']} | {item['scc_new']} |"
            )
        lines.append("")
        lines.append(
            "Эти строки не входят в канонический экспорт и модели #018: основной срез — только "
            "`direct_agent`; `inferred_agent` и `human_proxy` не смешиваются с ним."
        )
        lines.append("")
    lines.append("### Правки на месте (`edited_in_place`)")
    lines.append("")
    lines += _render_edited_tables(summary)
    lines.append("")
    lines.append("Правило механическое, ручной разметки для Java нет; `dep_cycle` не покрыт.")
    lines.append("")
    lines.append("### Sparse-клетки и исходы")
    lines.append("")
    lines += _render_sparse_table(summary)
    lines.append("")
    lines.append("## Оценки")
    lines.append("")
    lines.append(
        "Модели: условная пуассоновская FE внутри репозитория (#018; условие по сумме событий "
        "репозитория), offset и ковариаты как выше, доза `log1p`; проверка Мундлака — NB2 GEE #004 "
        "с отклонением и средней репозитория; бутстреп по репозиториям B="
        f"{settings['boot']}, seed={settings['seed']}; плацебо — перестановка контекста внутри "
        f"репозитория, B={settings['placebo_replicates']}, seed={settings['placebo_seed']}. "
        "Основной анализ — объединённая выборка #025+#026; новая часть #026 — отдельная "
        "предзарегистрированная чувствительность (квартили дозы считаются внутри каждого среза). "
        "Квартили `D`: объединённая Q1(D) "
        f"{gj._fnum(settings['q1']['combined'], 3)}, Q3(D) {gj._fnum(settings['q3']['combined'], 3)}; "
        f"новая часть Q1(D) {gj._fnum(settings['q1']['new'], 3)}, Q3(D) "
        f"{gj._fnum(settings['q3']['new'], 3)}."
    )
    lines.append("")
    lines.append("### Общая часть: FE и плацебо")
    lines.append("")
    lines += _render_common_models(summary)
    lines.append("")
    for subset in ("combined", "new"):
        block = summary["subsets"][subset]
        if block["gap"] == 0:
            lines.append(
                f"Q1(D)=Q3(D)=0 ({SUBSET_LABELS[subset]}): у "
                f"{block['sample'].get('common_density_nonzero_rows', '—')} из "
                f"{block['model_rows']} строк модели плотность хотя бы одного вида >0; "
                "квартильная разность дозы равна нулю, поэтому `exp(beta_D * 0)=1.00 [1.00; 1.00]` "
                "— вырожденный результат, а не оценка «эффекта нет». Плацебо при этом также "
                "вырождено (наблюдённая оценка 1.00 внутри интервала [1.00; 1.00])."
            )
            lines.append("")
    lines.append("### Общая часть: проверка Мундлака")
    lines.append("")
    lines += _render_mundlak_common(summary)
    lines.append("")
    for subset in ("combined", "new"):
        block = summary["subsets"][subset]
        if block["gap"] == 0:
            primary = block["models"]["primary"]
            without = block["models"]["without_edited"]
            lines.append(
                f"Мундлак при Q3−Q1=0 ({SUBSET_LABELS[subset]}) также даёт вырожденные RR 1.00 "
                "для внутри- и межрепозиторной частей; ДИ не публикуются из-за >2,5 % неудачных "
                f"подгонок бутстрепа ({(primary['mundlak_common'].get('bootstrap') or {}).get('failures', '—')}/"
                f"{(primary['mundlak_common'].get('bootstrap') or {}).get('replicates', '—')} основная, "
                f"{(without['mundlak_common'].get('bootstrap') or {}).get('failures', '—')}/"
                f"{(without['mundlak_common'].get('bootstrap') or {}).get('replicates', '—')} без правок)."
            )
            lines.append("")
        else:
            for sensitivity, sens_label in (("primary", "основная"), ("without_edited", "без правок на месте")):
                m = block["models"][sensitivity]["mundlak_common"]
                boot = m.get("bootstrap") or {}
                fails = boot.get("failures")
                reps = boot.get("replicates")
                if fails is not None and reps and fails / reps > 0.025:
                    lines.append(
                        f"Мундлак ({SUBSET_LABELS[subset]}, {sens_label}): {fails}/{reps} "
                        "неудачных подгонок бутстрепа > 2,5 %, поэтому ДИ и вердикты "
                        "не публикуются; точечные RR приведены."
                    )
                    lines.append("")
    for subset in ("combined", "new"):
        block = summary["subsets"][subset]
        if block["gap"] > 0:
            c = block["models"]["primary"]["common"]
            ci = c.get("ci") or {}
            if c.get("verdict") == "no_effect" and ci.get("lo") is not None and ci["lo"] > 1.0:
                lines.append(
                    f"Формальный вердикт «эффекта нет» ({SUBSET_LABELS[subset]}, основная): "
                    f"95% ДИ {gj._ci_text(ci)} целиком внутри полосы эквивалентности [0.80; 1.25], "
                    "поэтому код `fit_mimicry.effect_verdict` отдаёт `no_effect` приоритетно, "
                    "хотя нижняя граница выше 1; это малый эффект в пределах полосы, а не "
                    "подтверждение роста."
                )
                lines.append("")
    lines += _render_kind_section(summary)
    lines.append("")
    lines.append("## Сравнение с #024, #025 и волной 1")
    lines.append("")
    lines += _render_comparison(summary)
    lines.append("")
    lines += _comparison_notes(summary)
    lines.append("")
    lines.append("## Независимая сверка")
    lines.append("")
    lines += _render_verification(summary)
    lines.append("")
    lines.append("## Ограничения")
    lines.append("")
    lines += _render_limits(summary)
    lines.append("")
    lines.append("## Команды повтора")
    lines.append("")
    lines += _render_commands(summary)
    lines.append("")
    lines.append(
        "В работе шаги конвейера запускались из worktree драйвером, заменявшим `cfg.root` на "
        "`/home/localadm/projects/arch-mimicry`, как в #021/#024/#025; команды выше — эквивалент "
        "из основного клона после слияния. Входные sha256: канонический экспорт "
        f"`{inp['canonical_sha256_before']}`; счётчики `edited_in_place` `{inp['edited_counts_sha256']}`."
    )
    lines.append("")
    return "\n".join(lines)


def _model_csv_rows(summary: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for subset in ("combined", "new"):
        for sensitivity in ("primary", "without_edited"):
            block = summary["subsets"][subset]["models"][sensitivity]
            common = block["common"]
            placebo_common = (block.get("placebo") or {}).get("common_rr", {})
            rows.append({
                "subset": subset, "sensitivity": sensitivity, "lang": "java",
                "section": "common_fe", "estimate": "RR_общ", "beta": common.get("beta"),
                "rr": common.get("rr"), "ci_lo": (common.get("ci") or {}).get("lo"),
                "ci_hi": (common.get("ci") or {}).get("hi"),
                "verdict": common.get("verdict"), "events": common.get("events"),
                "n_obs": common.get("n_obs"), "n_repos": common.get("n_repos"),
                "effective_repos": common.get("effective_repos"),
                "bootstrap_failures": (common.get("bootstrap") or {}).get("failures"),
                "placebo_median": placebo_common.get("median"),
                "placebo_lo": placebo_common.get("lo"),
                "placebo_hi": placebo_common.get("hi"),
                "placebo_passed": placebo_common.get("passed"), "note": "",
            })
            mundlak = block["mundlak_common"]
            if mundlak.get("available"):
                for section, estimate, beta_key, rr_key, ci_key, verdict_key in (
                    ("common_mundlak_within", "RR_внутри", "beta_within", "rr_within",
                     "ci_within", "verdict_within"),
                    ("common_mundlak_between", "RR_между", "beta_between", "rr_between",
                     "ci_between", "verdict_between"),
                ):
                    rows.append({
                        "subset": subset, "sensitivity": sensitivity, "lang": "java",
                        "section": section, "estimate": estimate,
                        "beta": mundlak.get(beta_key), "rr": mundlak.get(rr_key),
                        "ci_lo": (mundlak.get(ci_key) or {}).get("lo"),
                        "ci_hi": (mundlak.get(ci_key) or {}).get("hi"),
                        "verdict": mundlak.get(verdict_key),
                        "events": mundlak.get("events"), "n_obs": mundlak.get("n_obs"),
                        "n_repos": mundlak.get("n_repos"),
                        "bootstrap_failures": (mundlak.get("bootstrap") or {}).get("failures"),
                        "note": f"theta={gj._fnum(mundlak.get('theta'), 3)}",
                    })
            for kind in KIND_MODEL:
                entry = block["kinds"][kind]
                placebo_kind = (block.get("placebo") or {}).get(f"kind_{kind}_rr", {})
                if entry.get("sparse_outcome"):
                    rows.append({
                        "subset": subset, "sensitivity": sensitivity, "lang": "java",
                        "section": f"kind_{kind}", "estimate": "sparse_outcome",
                        "events": entry["sparse"]["total_events"],
                        "n_repos": entry["sparse"]["event_repos"],
                        "note": "outcome sparse: <20 events or <10 repos",
                    })
                elif not entry.get("available"):
                    rows.append({
                        "subset": subset, "sensitivity": sensitivity, "lang": "java",
                        "section": f"kind_{kind}", "estimate": "unavailable",
                        "note": entry.get("error", ""),
                    })
                else:
                    sparse_cells = gj._sparse_cell_names(entry)
                    rows.append({
                        "subset": subset, "sensitivity": sensitivity, "lang": "java",
                        "section": f"kind_{kind}", "estimate": f"RR_{kind}",
                        "beta": entry.get("delta"), "rr": entry.get("rr"),
                        "ci_lo": (entry.get("ci") or {}).get("lo"),
                        "ci_hi": (entry.get("ci") or {}).get("hi"),
                        "verdict": entry.get("verdict"), "events": entry.get("events"),
                        "n_obs": entry.get("n_obs"), "n_repos": entry.get("n_repos"),
                        "effective_repos": entry.get("effective_repos"),
                        "bootstrap_failures": (entry.get("bootstrap") or {}).get("failures"),
                        "placebo_median": placebo_kind.get("median"),
                        "placebo_lo": placebo_kind.get("lo"),
                        "placebo_hi": placebo_kind.get("hi"),
                        "placebo_passed": placebo_kind.get("passed"),
                        "note": (
                            "two_kind_model; "
                            f"p_dir={gj._fnum(entry.get('bootstrap_p_direction'), 3)}; "
                            f"p_holm={gj._fnum(entry.get('p_holm'), 3)}; "
                            f"verdict_eligible={entry.get('verdict_eligible')}; "
                            f"sparse_cells={','.join(sparse_cells) if sparse_cells else 'none'}"
                        ),
                    })
                m = block["mundlak_kinds"][kind]
                if m.get("available"):
                    for section, b_key, rr_key, ci_key, verdict_key in (
                        ("mundlak_kind_within", "delta_within", "rr_within", "ci_within",
                         "verdict_within"),
                        ("mundlak_kind_between", "delta_between", "rr_between", "ci_between",
                         "verdict_between"),
                    ):
                        rows.append({
                            "subset": subset, "sensitivity": sensitivity, "lang": "java",
                            "section": f"{section}_{kind}",
                            "estimate": "RR_внутри" if "within" in section else "RR_между",
                            "beta": m.get(b_key), "rr": m.get(rr_key),
                            "ci_lo": (m.get(ci_key) or {}).get("lo"),
                            "ci_hi": (m.get(ci_key) or {}).get("hi"),
                            "verdict": m.get(verdict_key), "events": m.get("events"),
                            "n_obs": m.get("n_obs"), "n_repos": m.get("n_repos"),
                            "bootstrap_failures": (m.get("bootstrap") or {}).get("failures"),
                            "note": f"theta={gj._fnum(m.get('theta'), 3)}",
                        })
            sparse_dep = summary["subsets"][subset]["sparse"]["dep_cycle"]
            rows.append({
                "subset": subset, "sensitivity": sensitivity, "lang": "java",
                "section": "kind_dep_cycle", "estimate": "sparse_outcome",
                "events": sparse_dep["total_events"], "n_repos": sparse_dep["event_repos"],
                "note": "dep_cycle outcome sparse: <20 events or <10 repos",
            })
    return rows


def _sparse_csv_rows(summary: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for subset in ("combined", "new"):
        for kind in KINDS:
            sparse = summary["subsets"][subset]["sparse"][kind]
            for context, cell in sparse["cells"].items():
                rows.append({
                    "subset": subset, "lang": "java", "outcome_kind": kind,
                    "total_events": sparse["total_events"],
                    "event_repos": sparse["event_repos"],
                    "outcome_sparse": sparse["sparse"], "context_kind": context,
                    "events_in_exposed": cell["events_in_exposed"],
                    "repos_in_exposed": cell["repos_in_exposed"],
                    "cell_sparse": cell["sparse"],
                })
    return rows


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--canonical", required=True)
    parser.add_argument("--edited-counts", required=True)
    parser.add_argument("--new-plan-csv", required=True)
    parser.add_argument("--source-export", default=None)
    parser.add_argument("--rebuild-canonical", default=None)
    parser.add_argument("--parser-check-json", default=None)
    parser.add_argument("--parser-check-csv", default=None)
    parser.add_argument("--verification-json", default=None)
    parser.add_argument("--new-verification-json", default=None)
    parser.add_argument("--old-summary", default=None)
    parser.add_argument("--frame-summary", default=None)
    parser.add_argument("--plan-summary-025", default=None)
    parser.add_argument("--plan-summary-026", default=None)
    parser.add_argument("--base-summary", default=None)
    parser.add_argument("--wave1-summary", default=None)
    parser.add_argument("--wave1-holdout-summary", default=None)
    parser.add_argument("--manifest", default=None)
    parser.add_argument("--date", default="2026-12-20")
    parser.add_argument("--boot", type=int, default=1000)
    parser.add_argument("--placebo-replicates", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=wra.BOOTSTRAP_SEED)
    parser.add_argument("--placebo-seed", type=int, default=wra.PLACEBO_SEED)
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--expected-sha", default=None)
    parser.add_argument("--expected-counts-sha", default=None)
    parser.add_argument("--report-title",
                        default="Поиск мимикрии на расширенной случайной выборке Java-репозиториев")
    parser.add_argument("--source-label", default="#026")
    parser.add_argument("--workdir", default="/home/localadm/projects/arch-mimicry")
    parser.add_argument("--config", default=None)
    parser.add_argument("--project-root", default=None)
    parser.add_argument("--catalog-db", default=None)
    parser.add_argument("--accepted-candidates", default=None)
    parser.add_argument("--summary-json", required=True)
    parser.add_argument("--models-csv", default=None)
    parser.add_argument("--sparse-csv", default=None)
    parser.add_argument("--out-md", required=True)
    args = parser.parse_args(argv)
    summary = compute_summary(args)
    summary_path = Path(args.summary_json)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if args.models_csv:
        gj._write_csv(Path(args.models_csv), EXT_MODEL_COLUMNS, _model_csv_rows(summary))
    if args.sparse_csv:
        gj._write_csv(Path(args.sparse_csv), EXT_SPARSE_COLUMNS, _sparse_csv_rows(summary))
    out_path = Path(args.out_md)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_report(summary), encoding="utf-8")
    print(json.dumps({
        "rows": summary["inputs"]["model_rows"],
        "repos": summary["inputs"]["model_repos"],
        "new_rows": summary["inputs"]["new_model_rows"],
        "new_repos": summary["inputs"]["new_model_repos"],
        "summary": str(summary_path),
        "report": str(out_path),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
