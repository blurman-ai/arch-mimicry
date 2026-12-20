#!/usr/bin/env python3
"""Analyze and render the #025 random-sample Java mimicry report.

Primary slice: direct_agent commits with touched_loc > 0 from the #025 stratified
random Java sample. Models reuse the registered #018/#004 estimators (conditional
Poisson FE, Mundlak NB2 GEE, repository bootstrap, within-repository placebo)
with the #024 two-kind adaptation (contexts swallowed_error, deep_if; dep_cycle
excluded from the kind model and kept sparse per #020). The report compares the
new Java results with #024 Java and wave 1.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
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
import mimicry_analysis as ma  # noqa: E402
import within_repo_analysis as wra  # noqa: E402
from archmimicry import budget as budget_mod  # noqa: E402
from archmimicry.config import load_config  # noqa: E402

KINDS = fm.KINDS
KIND_MODEL = ("swallowed_error", "deep_if")
FINAL_ROLE_LABELS = {"direct_agent": "direct_agent", "inferred_agent": "inferred_agent",
                     "human_proxy": "human_proxy"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _analyze_java(rows: Sequence[dict[str, Any]], *, gap: float, boot: int,
                  placebo_replicates: int, seed: int, placebo_seed: int,
                  workers: int) -> dict[str, Any]:
    common = wra.analyze_fe_common(rows, gap=gap, boot=boot, seed=seed, workers=workers)
    if common.get("available"):
        common["gap"] = gap
    mundlak_common = wra.analyze_mundlak_common(
        rows, gap=gap, boot=boot, seed=seed, workers=workers,
    )
    kinds: dict[str, Any] = {}
    mundlak_kinds: dict[str, Any] = {}
    observed: dict[str, float | None] = {
        "common_rr": common.get("rr") if common.get("available") else None,
    }
    for kind in KIND_MODEL:
        kinds[kind] = wra.analyze_fe_kind(
            rows, kind, boot=boot, seed=seed, workers=workers,
            kinds=KIND_MODEL, sparse_kinds=KINDS,
        )
        mundlak_kinds[kind] = wra.analyze_mundlak_kind(
            rows, kind, boot=boot, seed=seed, workers=workers,
            kinds=KIND_MODEL, sparse_kinds=KINDS,
        )
        if kinds[kind].get("available"):
            observed[f"kind_{kind}_rr"] = kinds[kind]["rr"]
        if kinds[kind].get("available"):
            pvals = {k: None for k in KINDS}
            pvals[kind] = kinds[kind].get("bootstrap_p_direction")
            kinds[kind]["p_holm"] = ma.holm_adjust(pvals, m=len(KINDS)).get(kind)
    placebo = wra.analyze_placebo(
        rows, gap=gap, observed=observed,
        replicates=placebo_replicates, seed=placebo_seed, workers=workers,
        kinds=KIND_MODEL,
    )
    return {
        "gap": gap,
        "common": common,
        "mundlak_common": mundlak_common,
        "kinds": kinds,
        "mundlak_kinds": mundlak_kinds,
        "placebo": placebo,
    }


def _edited_java(rows: Sequence[dict[str, Any]],
                 counts: dict[tuple[str, str], dict[str, int]]) -> list[dict[str, Any]]:
    output = []
    for kind in ("swallowed_error", "deep_if"):
        new_total = sum(counts[(str(row["repo_id"]), str(row["sha"]))][f"new_{kind}"]
                        for row in rows)
        edited = sum(counts[(str(row["repo_id"]), str(row["sha"]))][f"edited_{kind}"]
                     for row in rows)
        repos = len({
            row["repo_id"] for row in rows
            if counts[(str(row["repo_id"]), str(row["sha"]))][f"edited_{kind}"] > 0
        })
        output.append({
            "lang": "java", "kind": kind,
            "new_occurrences": new_total, "edited_in_place": edited,
            "share": (edited / new_total) if new_total else None,
            "repos": repos,
        })
    return output


def _screening_block(args: argparse.Namespace, accepted_block: dict[str, Any] | None,
                     plan_summary: dict[str, Any] | None) -> dict[str, Any] | None:
    if not args.catalog_db:
        return None
    db_path = Path(args.catalog_db)
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        status_counts: dict[str, int] = {}
        for row in conn.execute(
            "SELECT status, status_reason, COUNT(*) AS c FROM repos GROUP BY 1,2"
        ):
            key = f"{row['status']}:{row['status_reason']}"
            status_counts[key] = int(row["c"])
        rejected_rows = conn.execute(
            "SELECT status_reason, COUNT(*) AS c FROM repos "
            "WHERE status = 'rejected' AND status_reason NOT LIKE 'excluded_%' "
            "GROUP BY 1 ORDER BY 1"
        ).fetchall()
        rejected_by_reason = {row["status_reason"]: int(row["c"]) for row in rejected_rows}
        attempted = int(conn.execute(
            "SELECT COUNT(*) FROM repos WHERE status = 'accepted' "
            "OR (status = 'rejected' AND status_reason NOT LIKE 'excluded_%') "
            "OR attempts > 0"
        ).fetchone()[0])
        accepted = int(conn.execute(
            "SELECT COUNT(*) FROM repos WHERE status = 'accepted'"
        ).fetchone()[0])
        rejected_total = sum(rejected_by_reason.values())
        clone_rows = conn.execute(
            "SELECT id, full_name, cohort, attempts, next_attempt_at, last_error "
            "FROM repos WHERE status = 'candidate' AND attempts > 0 ORDER BY id"
        ).fetchall()
        clone_failed = [dict(row) for row in clone_rows]
        screen_runs = []
        for row in conn.execute(
            "SELECT id, params_json, stats_json, started_at, finished_at FROM analysis_runs "
            "WHERE command = 'screen' ORDER BY id"
        ):
            stats = json.loads(row["stats_json"] or "{}")
            screen_runs.append({
                "id": int(row["id"]),
                "started_at": row["started_at"],
                "finished_at": row["finished_at"],
                "params": json.loads(row["params_json"] or "{}"),
                "processed": int(stats.get("processed", 0)),
                "screened": int(stats.get("screened", 0)),
                "rejected": int(stats.get("rejected", 0)),
                "retried": int(stats.get("retried", 0)),
                "failed": int(stats.get("failed", 0)),
                "cache_hits": int(stats.get("cache_hits", 0)),
            })
        plan_name = (plan_summary or {}).get("plan_name") or "java_random_025"
        plan_batches = []
        for row in conn.execute(
            "SELECT sp.batch AS batch, COUNT(*) AS planned, "
            "SUM(CASE WHEN r.attempts > 0 THEN 1 ELSE 0 END) AS attempted, "
            "SUM(CASE WHEN r.status = 'accepted' THEN 1 ELSE 0 END) AS accepted, "
            "SUM(CASE WHEN r.status = 'rejected' AND r.status_reason NOT LIKE 'excluded_%' "
            "THEN 1 ELSE 0 END) AS rejected, "
            "SUM(CASE WHEN r.status = 'candidate' AND r.attempts > 0 THEN 1 ELSE 0 END) AS clone_failed "
            "FROM screening_plan sp JOIN repos r ON r.id = sp.repo_id "
            "WHERE sp.plan = ? GROUP BY sp.batch ORDER BY sp.batch",
            (plan_name,),
        ):
            plan_batches.append({
                "batch": int(row["batch"]),
                "planned": int(row["planned"]),
                "attempted": int(row["attempted"] or 0),
                "accepted": int(row["accepted"] or 0),
                "rejected": int(row["rejected"] or 0),
                "clone_failed": int(row["clone_failed"] or 0),
            })
        plan_by_stratum = []
        for row in conn.execute(
            "SELECT sp.stratum AS stratum, sp.grp AS grp, sp.stratum_cohort AS cohort, "
            "sp.agent_mark AS agent_mark, COUNT(*) AS planned, "
            "SUM(CASE WHEN r.attempts > 0 THEN 1 ELSE 0 END) AS attempted, "
            "SUM(CASE WHEN r.status = 'accepted' THEN 1 ELSE 0 END) AS accepted, "
            "SUM(CASE WHEN r.status = 'rejected' AND r.status_reason NOT LIKE 'excluded_%' "
            "THEN 1 ELSE 0 END) AS rejected, "
            "SUM(CASE WHEN r.status = 'candidate' AND r.attempts > 0 THEN 1 ELSE 0 END) AS clone_failed "
            "FROM screening_plan sp JOIN repos r ON r.id = sp.repo_id "
            "WHERE sp.plan = ? GROUP BY sp.stratum, sp.grp, sp.stratum_cohort, sp.agent_mark "
            "ORDER BY sp.grp, sp.stratum",
            (plan_name,),
        ):
            plan_by_stratum.append(dict(row))
        by_cohort = []
        for row in conn.execute(
            "SELECT cohort, COUNT(*) AS attempted, "
            "SUM(CASE WHEN status = 'accepted' THEN 1 ELSE 0 END) AS accepted, "
            "SUM(CASE WHEN status = 'rejected' AND status_reason NOT LIKE 'excluded_%' "
            "THEN 1 ELSE 0 END) AS rejected, "
            "SUM(CASE WHEN status = 'candidate' AND attempts > 0 THEN 1 ELSE 0 END) AS clone_failed "
            "FROM repos WHERE status = 'accepted' "
            "OR (status = 'rejected' AND status_reason NOT LIKE 'excluded_%') "
            "OR attempts > 0 GROUP BY cohort ORDER BY cohort"
        ):
            by_cohort.append(dict(row))
        api_rows = int(conn.execute("SELECT COUNT(*) FROM api_usage").fetchone()[0])
        search_runs = []
        for row in conn.execute(
            "SELECT strategy, query, total_count, pages_fetched, status, error "
            "FROM search_runs ORDER BY id"
        ):
            search_runs.append(dict(row))
        return {
            "catalog_db": args.catalog_db,
            "status_counts": dict(sorted(status_counts.items())),
            "attempted_total": attempted,
            "accepted_total": accepted,
            "screening_rejected_total": rejected_total,
            "screening_rejected_by_reason": dict(sorted(rejected_by_reason.items())),
            "clone_failed_candidates": clone_failed,
            "clone_failed_total": len(clone_failed),
            "screen_runs": screen_runs,
            "screen_calls_processed": sum(item["processed"] for item in screen_runs),
            "plan_batches": plan_batches,
            "plan_by_stratum": plan_by_stratum,
            "by_cohort": by_cohort,
            "api_usage_rows": api_rows,
            "search_runs": search_runs,
        }
    finally:
        conn.close()


def _disk_block(args: argparse.Namespace) -> dict[str, Any] | None:
    if not args.config:
        return None
    cfg = load_config(Path(args.config))
    if args.project_root:
        cfg = dataclasses.replace(cfg, root=Path(args.project_root))
    breakdown = {
        label: budget_mod.dir_size_bytes(path)
        for label, path in budget_mod.corpus_paths(cfg)
    }
    used = budget_mod.used_bytes(cfg)
    raw_dir = Path(cfg.paths.catalog_db).parent
    raw_path = raw_dir if raw_dir.is_absolute() else cfg.root / raw_dir
    raw_label = budget_mod._relative_label(cfg, raw_path)
    raw_bytes = budget_mod.dir_size_bytes(raw_path)
    return {
        "config": args.config,
        "root": str(cfg.root),
        "target_by_lang": dict(cfg.limits.target_by_lang),
        "target_repos": cfg.limits.target_repos,
        "min_cell_repos": cfg.limits.min_cell_repos,
        "used_bytes": used,
        "limit_bytes": cfg.limits.disk_budget_bytes,
        "breakdown": breakdown,
        "raw_dir_label": raw_label,
        "raw_dir_bytes": raw_bytes,
    }


def _comparison_block(args: argparse.Namespace) -> dict[str, Any] | None:
    base = None
    base_path = getattr(args, "base_summary", None)
    if base_path:
        payload = json.loads(Path(base_path).read_text(encoding="utf-8"))
        metrics = {}
        for sensitivity in ("primary", "without_edited"):
            block = payload["models"][sensitivity]["java"]
            kinds = dict(block["kinds"])
            if "dep_cycle" not in kinds:
                sparse_dep = (
                    (payload.get("sparse") or {}).get("java", {}).get("dep_cycle")
                )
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
        base = {
            "path": base_path,
            "meta": payload.get("meta"),
            "settings": payload.get("settings"),
            "metrics": metrics,
            "sample": payload.get("sample"),
            "inputs": payload.get("inputs"),
            "sparse": payload.get("sparse"),
        }
    wave1 = None
    wave1_path = getattr(args, "wave1_summary", None)
    if wave1_path:
        payload = json.loads(Path(wave1_path).read_text(encoding="utf-8"))
        wave1 = {
            "path": wave1_path,
            "date": payload.get("date"),
            "metrics": {
                "primary": payload["models"]["primary"],
                "without_edited": payload["models"]["without_edited"],
            },
            "settings": payload.get("settings"),
            "inputs": payload.get("inputs"),
        }
    holdout = None
    holdout_path = getattr(args, "wave1_holdout_summary", None)
    if holdout_path:
        payload = json.loads(Path(holdout_path).read_text(encoding="utf-8"))
        holdout = {
            "path": holdout_path,
            "date": payload.get("date"),
            "metrics": {
                "primary": payload["models"]["primary"],
                "without_edited": payload["models"]["without_edited"],
            },
            "settings": payload.get("settings"),
            "inputs": payload.get("inputs"),
        }
    if base is None and wave1 is None and holdout is None:
        return None
    return {"base_024": base, "wave1_main": wave1, "wave1_holdout": holdout}


def compute_summary(args: argparse.Namespace) -> dict[str, Any]:
    canonical = Path(args.canonical)
    counts_path = Path(args.edited_counts)
    sha_before = _sha256(canonical)
    if args.expected_sha and sha_before != args.expected_sha:
        raise wra.AnalysisError(
            f"canonical sha256 {sha_before} != expected {args.expected_sha}"
        )
    if args.expected_counts_sha and _sha256(counts_path) != args.expected_counts_sha:
        raise wra.AnalysisError("edited_counts sha256 does not match expected")
    rows, _fields = ma.load_canonical(canonical)
    if any(row["attribution_role"] != "direct_agent" for row in rows):
        raise wra.AnalysisError("canonical export contains non-direct_agent rows")
    if any(row["lang_group"] != "java" for row in rows):
        raise wra.AnalysisError("canonical export contains non-java rows")
    counts = wra.load_edited_counts(counts_path)
    adjusted = wra.subtract_edited_in_place(rows, counts)
    model_primary = ma.model_sample(rows)
    model_without = ma.model_sample(adjusted)
    if [(r["repo_id"], r["sha"]) for r in model_primary] != [
        (r["repo_id"], r["sha"]) for r in model_without
    ]:
        raise wra.AnalysisError("model sample keys changed after edited adjustment")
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
    q1, q3 = fm.quartiles(fm.common_exposure(model_primary))
    gap = q3 - q1
    gaps = {"java": gap, "all": gap}
    q1s = {"java": q1, "all": q1}
    q3s = {"java": q3, "all": q3}
    primary = _analyze_java(
        model_primary, gap=gap, boot=args.boot,
        placebo_replicates=args.placebo_replicates,
        seed=args.seed, placebo_seed=args.placebo_seed, workers=args.workers,
    )
    without = _analyze_java(
        model_without, gap=gap, boot=args.boot,
        placebo_replicates=args.placebo_replicates,
        seed=args.seed, placebo_seed=args.placebo_seed, workers=args.workers,
    )
    validation = None
    if args.source_export:
        validation = gj._validation(rows, Path(args.source_export))
        if not validation["ok"]:
            raise wra.AnalysisError(f"canonical export validation failed: {validation}")
    accepted_rows = None
    if getattr(args, "accepted_candidates", None):
        accepted_rows = gj._read_accepted_rows(Path(args.accepted_candidates))
    accepted_block = gj._accepted_block(
        rows, getattr(args, "accepted_candidates", None), accepted_rows,
    )
    role_descriptive = None
    if args.source_export:
        role_descriptive = gj._role_block(args.source_export, accepted_rows, rows)
    frame_summary = None
    if getattr(args, "frame_summary", None):
        frame_summary = json.loads(Path(args.frame_summary).read_text(encoding="utf-8"))
    plan_summary = None
    if getattr(args, "plan_summary", None):
        plan_summary = json.loads(Path(args.plan_summary).read_text(encoding="utf-8"))
    screening = _screening_block(args, accepted_block, plan_summary)
    disk = _disk_block(args)
    rebuild = None
    if args.rebuild_canonical:
        rebuild_path = Path(args.rebuild_canonical)
        rebuild_sha = _sha256(rebuild_path)
        rebuild = {
            "path": args.rebuild_canonical, "sha256": rebuild_sha,
            "matches": rebuild_sha == sha_before,
        }
        if rebuild_sha != sha_before:
            raise wra.AnalysisError(
                f"deterministic rebuild sha256 {rebuild_sha} != canonical {sha_before}"
            )
    parser_check = None
    if args.parser_check_json:
        parser_check = json.loads(Path(args.parser_check_json).read_text(encoding="utf-8"))
    verification = None
    if args.verification_json:
        verification = json.loads(Path(args.verification_json).read_text(encoding="utf-8"))
    sha_after = _sha256(canonical)
    if sha_after != sha_before:
        raise wra.AnalysisError(
            f"canonical export changed during run: {sha_before} -> {sha_after}"
        )
    sample_block = gj._sample_block(rows)
    common_nonzero = sum(
        1 for row in model_primary
        if any(float(row[f"density_{kind}"]) > 0 for kind in KINDS)
    )
    sample_block["java"]["common_density_nonzero_rows"] = common_nonzero
    sample_block["java"]["common_rows"] = len(model_primary)
    sample_block["java"]["common_density_zero_rows"] = len(model_primary) - common_nonzero
    return {
        "date": args.date,
        "meta": {
            "edition": "025",
            "title": args.report_title,
            "edition_tag": args.edition_tag,
            "source_label": args.source_label,
            "workdir": args.workdir,
        },
        "paths": {
            "canonical": str(Path(args.canonical).as_posix()),
            "edited_counts": str(Path(args.edited_counts).as_posix()),
            "source_export": args.source_export,
            "rebuild_canonical": args.rebuild_canonical,
            "parser_check_json": args.parser_check_json,
            "verification_json": args.verification_json,
            "catalog_db": args.catalog_db,
            "accepted_candidates": args.accepted_candidates,
            "frame_summary": getattr(args, "frame_summary", None),
            "plan_summary": getattr(args, "plan_summary", None),
            "manifest": getattr(args, "manifest", None),
            "config": args.config,
            "project_root": args.project_root,
            "summary_json": args.summary_json,
            "models_csv": args.models_csv,
            "sparse_csv": args.sparse_csv,
            "out_md": args.out_md,
            "base_summary": getattr(args, "base_summary", None),
            "wave1_summary": getattr(args, "wave1_summary", None),
            "wave1_holdout_summary": getattr(args, "wave1_holdout_summary", None),
        },
        "inputs": {
            "canonical": str(Path(args.canonical).as_posix()),
            "canonical_sha256_before": sha_before,
            "canonical_sha256_after": sha_after,
            "edited_counts": str(Path(args.edited_counts).as_posix()),
            "edited_counts_sha256": _sha256(counts_path),
            "rows_total": len(rows),
            "repos_total": len({row["repo_id"] for row in rows}),
            "rows_touched_loc_zero": len(rows) - len(model_primary),
            "model_rows": len(model_primary),
            "model_repos": len({row["repo_id"] for row in model_primary}),
            "by_lang": {
                "java": {
                    "direct_rows": len(rows),
                    "direct_repos": len({row["repo_id"] for row in rows}),
                    "model_rows": len(model_primary),
                    "model_repos": len({row["repo_id"] for row in model_primary}),
                }
            },
            "only_touched_loc_zero_repos": only_zero_repos,
            "validation": validation,
            "rebuild": rebuild,
            "parser_check_summary": (
                parser_check["summary"] if parser_check else None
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
            "gaps": gaps,
            "q1": q1s,
            "q3": q3s,
        },
        "sample": sample_block,
        "edited_in_place": {
            "rows": _edited_java(rows, counts),
            "model_rows": _edited_java(model_primary, {
                key: value for key, value in counts.items()
                if (key[0], key[1]) in {(str(r["repo_id"]), str(r["sha"])) for r in model_primary}
            }),
        },
        "sparse": {
            lang: {
                kind: ma.sparse_info(rows if lang == "all" else rows, f"new_gross_{kind}", kinds=KINDS)
                for kind in KINDS
            } for lang in ("java", "all")
        },
        "models": {
            "primary": {"java": primary, "all": primary},
            "without_edited": {"java": without, "all": without},
        },
        "frame": frame_summary,
        "plan": plan_summary,
        "screening": screening,
        "accepted": accepted_block,
        "role_descriptive": role_descriptive,
        "disk": disk,
        "verification": verification["models"] if verification else None,
        "parser_check": parser_check,
        "comparison": _comparison_block(args),
    }


def _render_sample_table(summary: dict[str, Any]) -> list[str]:
    item = summary["sample"]["java"]
    lines = [
        "| Строк direct | Репоз. | Строк в модели | Репоз. в модели | `touched_loc=0` | Своих строк |",
        "|---:|---:|---:|---:|---:|---:|",
        f"| {item['rows']} | {item['repos']} | {item['model_rows']} | "
        f"{item['model_repos']} | {item['touched_loc_zero']} | {item['added_own_lines']} |",
    ]
    return lines


def _render_outcomes_table(summary: dict[str, Any]) -> list[str]:
    outcomes = summary["sample"]["java"]["outcomes"]
    lines = [
        "| `new_gross` swallowed | `new_gross` deep_if | `scc_new` | `removed` swallowed | "
        "`removed` deep_if | `touched_existing` swallowed | `touched_existing` deep_if |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    def cell(name: str) -> str:
        entry = outcomes[name]
        return f"{entry['events']} / {entry['repos']} репоз."
    lines.append(
        f"| {cell('new_gross_swallowed_error')} | {cell('new_gross_deep_if')} | "
        f"{cell('new_gross_dep_cycle')} | {cell('removed_swallowed_error')} | "
        f"{cell('removed_deep_if')} | {cell('touched_existing_swallowed_error')} | "
        f"{cell('touched_existing_deep_if')} |"
    )
    return lines


def _render_edited_table(rows: Sequence[dict[str, Any]], title: str) -> list[str]:
    lines = [
        f"| {title} | Вид | Новых вхождений | `edited_in_place` | Доля | Репозиториев |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for row in rows:
        share = row["share"] * 100 if row["share"] is not None else None
        lines.append(
            f"| {row['lang']} | `{row['kind']}` | {row['new_occurrences']} | "
            f"{row['edited_in_place']} | {gj._fnum(share, 1)}% | {row['repos']} |"
        )
    return lines


def _render_sparse_table(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| Исход A | Событий | Репоз. | Sparse исход | Клетка B→A: событий / репоз. | Sparse клетки |",
        "|---|---:|---:|---|---|---|",
    ]
    for kind in KINDS:
        sparse = summary["sparse"]["java"][kind]
        cells = "; ".join(
            f"`{context}` {cell['events_in_exposed']} / {cell['repos_in_exposed']}"
            for context, cell in sparse["cells"].items()
        )
        sparse_cells = [context for context, cell in sparse["cells"].items() if cell["sparse"]]
        lines.append(
            f"| `{kind}` | {sparse['total_events']} | {sparse['event_repos']} | "
            f"{'да' if sparse['sparse'] else 'нет'} | {cells} | "
            f"{', '.join(f'`{c}`' for c in sparse_cells) if sparse_cells else 'нет'} |"
        )
    return lines


def _common_brief_java(entry: dict[str, Any]) -> str:
    if not entry.get("available"):
        return f"недоступно: {entry.get('error', '—')}"
    stats = (
        f"n={entry.get('n_obs')}, репозиториев {entry.get('n_repos')}, "
        f"событий {entry.get('events')}"
    )
    if entry.get("gap") == 0:
        return (
            f"не оценивается: Q3−Q1=0, доза `log1p(D)` не варьирует между квартилями "
            f"(β_D={gj._fnum(entry.get('beta'), 3)}, RR 1.00 [1.00; 1.00] вырожден; {stats})"
        )
    ci = entry.get("ci")
    if ci and "lo" in ci and "hi" in ci:
        return (
            f"RR {gj._fnum(entry.get('rr'))} {gj._ci_text(ci)} "
            f"({gj._verdict(entry.get('verdict'))}; {stats})"
        )
    failures = (entry.get("bootstrap") or {}).get("failures")
    replicates = (entry.get("bootstrap") or {}).get("replicates")
    return (
        f"RR {gj._fnum(entry.get('rr'))}, ДИ недействителен "
        f"(неудач {failures}/{replicates} > 2,5 %), вердикт — ({stats})"
    )


def _gap_zero(summary: dict[str, Any], sensitivity: str) -> bool:
    block = summary["models"][sensitivity]["java"]
    return block.get("gap") == 0 or summary["settings"]["gaps"].get("java") == 0


def _render_common_models(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| Срез | n | Репоз. | Эффективных репоз. | Событий | Q1(D) | Q3(D) | Q3−Q1 | "
        "β_D | RR [95% ДИ] | Вердикт | Неудач бутстрепа | Плацебо: медиана [95% интервал], проходит |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|",
    ]
    for label, sensitivity in (("основная", "primary"), ("без правок на месте", "without_edited")):
        block = summary["models"][sensitivity]["java"]
        c = block["common"]
        q1 = summary["settings"]["q1"]["java"]
        q3 = summary["settings"]["q3"]["java"]
        if not c.get("available"):
            lines.append(
                f"| {label} | — | — | — | — | — | — | — | — | недоступно: {c.get('error', '—')} | — | — | — |"
            )
            continue
        placebo = (block.get("placebo") or {}).get("common_rr", {})
        verdict_text = (
            "не оценивается (Q3−Q1=0)"
            if _gap_zero(summary, sensitivity)
            else gj._verdict(c.get("verdict"))
        )
        lines.append(
            f"| {label} | {c['n_obs']} | {c['n_repos']} | {c.get('effective_repos')} | "
            f"{c['events']} | {gj._fnum(q1, 3)} | {gj._fnum(q3, 3)} | "
            f"{gj._fnum(block['gap'], 3)} | {gj._fnum(c.get('beta'), 3)} | "
            f"{gj._fnum(c.get('rr'))} {gj._ci_text(c.get('ci'))} | "
            f"{verdict_text} | "
            f"{(c.get('bootstrap') or {}).get('failures', '—')} | "
            f"{gj._placebo_text(placebo)} |"
        )
    return lines


def _render_mundlak_common(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| Срез | β внутри | RR_внутри [95% ДИ] | Вердикт | β между | RR_между [95% ДИ] | Вердикт | θ | Неудач |",
        "|---|---:|---|---:|---:|---|---:|---:|---:|",
    ]
    for label, sensitivity in (("основная", "primary"), ("без правок на месте", "without_edited")):
        m = summary["models"][sensitivity]["java"]["mundlak_common"]
        if not m.get("available"):
            lines.append(f"| {label} | — | недоступно: {m.get('error', '—')} | — | — | — | — | — | — |")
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


def _render_kind_section(summary: dict[str, Any]) -> list[str]:
    lines = [
        "### Видовая часть (двухвидовая модель `swallowed_error` + `deep_if`; `dep_cycle` не входит)",
        "",
    ]
    sparse = summary["sparse"]["java"]
    sample = summary["sample"]["java"]
    lines.append(
        f"Правило #004/#018: исход sparse при <{fm.SPARSE_OUTCOME_EVENTS} событиях или "
        f"<{fm.SPARSE_OUTCOME_REPOS} репозиториях; клетка (контекст B, исход A) sparse при "
        f"<{fm.SPARSE_CELL_EVENTS} событиях A у коммитов с `d_iB>0` или "
        f"<{fm.SPARSE_CELL_REPOS} репозиториях. `swallowed_error`: "
        f"{sparse['swallowed_error']['total_events']} событий / "
        f"{sparse['swallowed_error']['event_repos']} репоз."
        f"{' (sparse)' if sparse['swallowed_error']['sparse'] else ''}; `deep_if`: "
        f"{sparse['deep_if']['total_events']} / {sparse['deep_if']['event_repos']}"
        f"{' (sparse)' if sparse['deep_if']['sparse'] else ''}; `dep_cycle`: "
        f"{sparse['dep_cycle']['total_events']} / {sparse['dep_cycle']['event_repos']}"
        f" (density_dep_cycle>0 у {sample['densities_nonzero_rows']['density_dep_cycle']} строк модели; "
        "Java-циклы пакетов считаются как в #020, для Go не строятся). Двухвидовая модель "
        "оценена для обоих видов; контраст Δ_A — диагональ против единственного соседа "
        "`deep_if`; eligibility вердикта проверяется по трём предзаданным контекстам."
    )
    lines.append("")
    lines.append(
        "| Срез | Вид A | Событий | β→A swallowed | β→A deep_if | Δ_A | RR_A [95% ДИ] | "
        "p напр. | p Holm | Вердикт | Клетки sparse | Плацебо: медиана [95% интервал], проходит |"
    )
    lines.append("|---|---|---:|---:|---:|---:|---|---:|---:|---|---|---|")
    for label, sensitivity in (("основная", "primary"), ("без правок на месте", "without_edited")):
        block = summary["models"][sensitivity]["java"]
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
                    f"{gj._fnum(betas.get('deep_if'), 3)} | {gj._fnum(entry.get('delta'), 3)} | "
                    f"{gj._fnum(entry.get('rr'))} {gj._ci_text(entry.get('ci'))} | "
                    f"{gj._fnum(entry.get('bootstrap_p_direction'), 3)} | "
                    f"{gj._fnum(entry.get('p_holm'), 3)} | {verdict} | "
                    f"{', '.join(f'`{c}`' for c in sparse_cells) if sparse_cells else 'нет'} | "
                    f"{gj._placebo_text(placebo)} |"
                )
    lines.append("")
    lines.append("#### Мундлак по видам (двухвидовая модель, описательно)")
    lines.append("")
    lines.append(
        "| Срез | Вид A | beta внутри swallowed | beta внутри deep_if | Δ внутри | RR внутри [95% ДИ] | "
        "beta между swallowed | beta между deep_if | Δ между | RR между [95% ДИ] | θ | Неудач |"
    )
    lines.append("|---|---|---|---:|---:|---:|---|---:|---:|---:|---|---:|---:|")
    for label, sensitivity in (("основная", "primary"), ("без правок на месте", "without_edited")):
        for kind in KIND_MODEL:
            entry = summary["models"][sensitivity]["java"]["kinds"][kind]
            if entry.get("sparse_outcome"):
                lines.append(f"| {label} | `{kind}` | — | — | — | sparse исход | — | — | — | — | — | — |")
                continue
            m = summary["models"][sensitivity]["java"]["mundlak_kinds"][kind]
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


def _render_parser_check(summary: dict[str, Any]) -> list[str]:
    parser = summary.get("parser_check")
    if not parser:
        return ["Проверка парсера/`owncode` в этот прогон не передавалась.", ""]
    out = parser["summary"]
    item = out["by_lang"]["java"]
    lines = [
        f"Проверено {out['repos_checked']} из {out['accepted_repos']} принятых "
        f"репозиториев; сверка с `screen_bundle`: совпало {item['bundle_match_repos']}/"
        f"{item['repos']} (расхождений {len([m for m in out['mismatches'] if m['lang_group'] == 'java'])}); "
        f"ошибок: {len(out['repos_with_errors'])}; пропавших blob-ов: {out['missing_blobs']}.",
        "",
        "| Язык | Репоз. | Своих файлов | Своих строк | parse_errors | syntactic_errors | swallowed | deep_if | циклы | внешние импорты | совпало с bundle |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        f"| java | {item['repos']} | {item['own_files']} | {item['own_loc']} | "
        f"{item['parse_errors']} | {item['syntactic_errors']} | "
        f"{item['swallowed_occurrences']} | {item['deep_if_occurrences']} | "
        f"{item['dep_cycle_cycles']} | {item['external_imports']} | "
        f"{item['bundle_match_repos']}/{item['repos']} |",
    ]
    mismatches = [m for m in out["mismatches"] if m["lang_group"] == "java"]
    lines.append("")
    if mismatches:
        parts = []
        for mismatch in mismatches:
            fields = ", ".join(
                f"{field}: проверка {detail['check']} против bundle {detail['bundle']}"
                for field, detail in sorted(mismatch["fields"].items())
            )
            parts.append(f"`{mismatch['full_name']}` ({fields})")
        lines.append("Расхождения `screen_bundle` и проверки: " + "; ".join(parts) + ".")
        lines.append("")
    return lines


def _render_verification(summary: dict[str, Any]) -> list[str]:
    verification = summary.get("verification")
    if not verification:
        return ["Независимая сверка в этот прогон не передавалась.", ""]
    lines = [
        "| Срез | Оценка | Основной RR [95% ДИ] (неудач) | Независимый RR [95% ДИ] (неудач, seed 20261220) | Точечное совпадение |",
        "|---|---|---|---|---|",
    ]
    labels = {
        "common_rr": "общая часть",
        "swallowed_error_rr": "`swallowed_error` (2 вида, описательно)",
        "deep_if_rr": "`deep_if` (2 вида, описательно)",
    }
    total = matched = 0
    for sensitivity, sensitivity_label in (("primary", "основная"), ("without_edited", "без правок на месте")):
        verify = verification[sensitivity].get("java")
        if not verify:
            continue
        for key, label in labels.items():
            if key not in verify.get("point", {}):
                continue
            total += 1
            if key == "common_rr":
                entry = summary["models"][sensitivity]["java"]["common"]
            else:
                entry = summary["models"][sensitivity]["java"]["kinds"].get(key[:-3], {})
            if entry.get("available"):
                main_rr = entry.get("rr")
                main_fail = (entry.get("bootstrap") or {}).get("failures")
                main_text = f"{gj._fnum(main_rr)} {gj._ci_text(entry.get('ci'))} (неудач {main_fail})"
            else:
                main_rr = None
                main_text = f"недоступно: {entry.get('error', '—')}"
            vpoint = verify["point"].get(key)
            vci = (verify.get("bootstrap", {}).get("ci") or {}).get(key)
            vfail = (verify.get("bootstrap") or {}).get("failures")
            same = vpoint is not None and main_rr is not None and abs(vpoint - main_rr) < 1e-9
            if same:
                matched += 1
            lines.append(
                f"| {sensitivity_label} | {label}: {main_text} | "
                f"{gj._fnum(vpoint)} {gj._ci_text(vci)} (неудач {vfail}) | "
                f"{'да' if same else '—'} |"
            )
    lines.append("")
    lines.append(
        f"Точечные оценки независимой реализации (numpy, профилирование перехватов "
        f"репозиториев, seed бутстрепа 20261220) совпали с основным расчётом: {matched} из {total}. "
        "ДИ отличаются из-за другого seed и генератора ресэмплинга."
    )
    if summary["settings"]["gaps"].get("java") == 0:
        lines.append(
            "Для общей части совпадение точек 1.00 относится к вырожденному gap=0 "
            "(Q3−Q1=0), а не к оценке эффекта; виды совпали по точкам."
        )
    return lines


def _render_comparison(summary: dict[str, Any]) -> list[str]:
    comp = summary.get("comparison")
    if not comp:
        return ["Сравнение с #024 и волной 1 в этот прогон не передавалось.", ""]
    lines = [
        "| Выборка | Срез | Общая часть RR [95% ДИ] | Вердикт | `swallowed_error` RR [95% ДИ] | `deep_if` RR [95% ДИ] | `dep_cycle` |",
        "|---|---|---|---|---|---|---|",
    ]
    def fmt(entry: Any) -> str:
        if not entry or not entry.get("available"):
            return "—"
        return f"{gj._fnum(entry.get('rr'))} {gj._ci_text(entry.get('ci'))}"
    def verdict(entry: Any) -> str:
        if not entry or not entry.get("available"):
            return "—"
        return gj._verdict(entry.get("verdict"))
    def kind_fmt(block: dict[str, Any], kind: str) -> str:
        entry = (block.get("kinds") or {}).get(kind)
        if not entry:
            return "—"
        if entry.get("sparse_outcome"):
            sp = entry.get("sparse") or {}
            return f"sparse ({sp.get('total_events')} соб./{sp.get('event_repos')} реп.)"
        if not entry.get("available"):
            return "—"
        return f"{gj._fnum(entry.get('rr'))} {gj._ci_text(entry.get('ci'))}"
    base = comp.get("base_024")
    if base:
        for sensitivity, label in (("primary", "основная"), ("without_edited", "без правок на месте")):
            block = base["metrics"][sensitivity]
            common = block["common"]
            lines.append(
                f"| #024 Java (n={common.get('n_obs')}, репоз. {common.get('n_repos')}, соб. {common.get('events')}) "
                f"| {label} | {fmt(common)} | {verdict(common)} | "
                f"{kind_fmt(block, 'swallowed_error')} | {kind_fmt(block, 'deep_if')} | "
                f"{kind_fmt(block, 'dep_cycle')} |"
            )
    wave1 = comp.get("wave1_main")
    if wave1:
        for sensitivity, label in (("primary", "основная"), ("without_edited", "без правок на месте")):
            block = wave1["metrics"][sensitivity]
            common = block["common"]
            kinds = block.get("kinds") or {}
            lines.append(
                f"| Волна 1 main, все языки (n={common.get('n_obs')}, репоз. {common.get('n_repos')}, соб. {common.get('events')}) "
                f"| {label} | {fmt(common)} | {verdict(common)} | "
                f"{kind_fmt({'kinds': kinds}, 'swallowed_error')} | "
                f"{kind_fmt({'kinds': kinds}, 'deep_if')} | "
                f"{kind_fmt({'kinds': kinds}, 'dep_cycle')} |"
            )
    holdout = comp.get("wave1_holdout")
    if holdout:
        for sensitivity, label in (("primary", "основная"), ("without_edited", "без правок на месте")):
            block = holdout["metrics"][sensitivity]
            common = block["common"]
            lines.append(
                f"| Волна 1 holdout, все языки (n={common.get('n_obs')}, репоз. {common.get('n_repos')}, соб. {common.get('events')}) "
                f"| {label} | {fmt(common)} | {verdict(common)} | — | — | — |"
            )
    for sensitivity, label in (("primary", "основная"), ("without_edited", "без правок на месте")):
        block = summary["models"][sensitivity]["java"]
        common = block["common"]
        common_text = fmt(common)
        common_verdict = verdict(common)
        if block.get("gap") == 0:
            common_text = fmt(common) + " (вырожден)"
            common_verdict = "не оценивается (Q3−Q1=0)"
        lines.append(
            f"| **#025 Java** (n={common.get('n_obs')}, репоз. {common.get('n_repos')}, соб. {common.get('events')}) "
            f"| {label} | {common_text} | {common_verdict} | "
            f"{kind_fmt(block, 'swallowed_error')} | {kind_fmt(block, 'deep_if')} | "
            f"{kind_fmt(block, 'dep_cycle')} |"
        )
    lines.append("")
    return lines


def _comparison_notes(summary: dict[str, Any]) -> list[str]:
    comp = summary.get("comparison")
    if not comp:
        return []
    base = comp.get("base_024")
    wave1 = comp.get("wave1_main")
    primary = summary["models"]["primary"]["java"]
    without = summary["models"]["without_edited"]["java"]
    notes: list[str] = []

    def entry_text(entry: Any) -> str:
        if not entry or not entry.get("available"):
            return "недоступно"
        return (
            f"RR {gj._fnum(entry.get('rr'))} {gj._ci_text(entry.get('ci'))} "
            f"({gj._verdict(entry.get('verdict'))}, p={gj._fnum(entry.get('bootstrap_p_direction'), 3)})"
        )

    for label, sensitivity, new_block in (
        ("основная", "primary", primary),
        ("без правок на месте", "without_edited", without),
    ):
        new_common = new_block["common"]
        base_common = base["metrics"][sensitivity]["common"] if base else None
        if base_common:
            new_common_text = (
                "RR 1.00 [1.00; 1.00] (не оценивается: Q3−Q1=0)"
                if new_block.get("gap") == 0 else entry_text(new_common)
            )
            verdict = new_common.get("verdict")
            if new_block.get("gap") == 0:
                conclusion = (
                    "общая часть в #025 не оценивается: Q3(D)−Q1(D)=0, доза log1p(D) не "
                    "варьирует, RR 1.00 вырожден; сравнение с #024 по общей части невозможно"
                )
            elif verdict == "growth":
                conclusion = "в #025 внутрирепозиторная связь положительная и отличается от 1"
            elif verdict == "negative":
                conclusion = "в #025 внутрирепозиторная связь отрицательная"
            else:
                conclusion = "в #025 связь внутри репозитория не различается — эффект не подтверждается"
            placebo_new = (new_block.get("placebo") or {}).get("common_rr", {})
            passed = placebo_new.get("passed")
            passed_text = (
                "не интерпретируется (Q3−Q1=0)" if new_block.get("gap") == 0
                else "проходит" if passed is True else "не проходит" if passed is False else "—"
            )
            notes.append(
                f"- Общая часть ({label}): #024 Java {entry_text(base_common)}; "
                f"#025 Java {new_common_text}; {conclusion}; плацебо #025 {passed_text}."
            )
    if base:
        new_m = primary["mundlak_common"]
        base_m = base["metrics"]["primary"]["mundlak_common"]
        notes.append(
            f"- Мундлак по общей части (основная): #024 Java внутри {entry_text({'available': base_m.get('available'), 'rr': base_m.get('rr_within'), 'ci': base_m.get('ci_within'), 'verdict': base_m.get('verdict_within'), 'bootstrap_p_direction': None})}, "
            f"между {entry_text({'available': base_m.get('available'), 'rr': base_m.get('rr_between'), 'ci': base_m.get('ci_between'), 'verdict': base_m.get('verdict_between'), 'bootstrap_p_direction': None})}; "
            f"#025 Java внутри {entry_text({'available': new_m.get('available'), 'rr': new_m.get('rr_within'), 'ci': new_m.get('ci_within'), 'verdict': new_m.get('verdict_within'), 'bootstrap_p_direction': None})}, "
            f"между {entry_text({'available': new_m.get('available'), 'rr': new_m.get('rr_between'), 'ci': new_m.get('ci_between'), 'verdict': new_m.get('verdict_between'), 'bootstrap_p_direction': None})}; "
            f"Q3−Q1={gj._fnum(primary.get('gap'), 3)}, поэтому RR 1.00 вырождены, а ДИ недействительны "
            f"({(new_m.get('bootstrap') or {}).get('failures', '—')} неудач бутстрепа)."
        )
    for kind in KIND_MODEL:
        base_entry = base["metrics"]["primary"]["kinds"].get(kind) if base else None
        new_entry = primary["kinds"].get(kind, {})
        new_wo = without["kinds"].get(kind, {})
        base_text = entry_text(base_entry) if base_entry and not base_entry.get("sparse_outcome") else (
            "sparse" if base_entry and base_entry.get("sparse_outcome") else "нет данных"
        )
        wave_text = "—"
        if wave1:
            w = (wave1["metrics"]["primary"].get("kinds") or {}).get(kind)
            if w and w.get("available"):
                wave_text = entry_text(w)
            elif w and w.get("sparse_outcome"):
                wave_text = "sparse"
        notes.append(
            f"- `{kind}`: #024 Java {base_text}; #025 Java основная {entry_text(new_entry)}, "
            f"без правок {entry_text(new_wo)}; волна 1 (все языки) {wave_text}."
        )
    dep = (summary.get("sparse") or {}).get("java", {}).get("dep_cycle")
    if dep:
        notes.append(
            f"- `dep_cycle`: #025 Java {dep['total_events']} событий / {dep['event_repos']} репоз. "
            f"в модели ({'sparse' if dep['sparse'] else 'не sparse'}; порог "
            f">={fm.SPARSE_OUTCOME_EVENTS} событий и >={fm.SPARSE_OUTCOME_REPOS} репозиториев); "
            "у Go не строится (#020); модель исхода не оценивается."
        )
    if wave1:
        w_common = wave1["metrics"]["primary"]["common"]
        new_common = primary["common"]
        if primary.get("gap") == 0:
            wave_note = (
                "сравнить общую часть нельзя: в #025 Java Q3−Q1=0, доза не варьирует, "
                "RR 1.00 вырожден"
            )
        elif new_common.get("verdict") == "growth":
            wave_note = "направление общей части волны 1 на Java #025 согласуется (оба вердикта — рост)"
        else:
            wave_note = "положительный эффект общей части волны 1 (все языки) на Java #025 не воспроизводится"
        new_wave_text = (
            "RR 1.00 [1.00; 1.00] (не оценивается: Q3−Q1=0)"
            if primary.get("gap") == 0 else entry_text(new_common)
        )
        notes.append(
            f"- Волна 1 (все языки, main) {entry_text(w_common)} против #025 Java "
            f"{new_wave_text}: {wave_note}."
        )
    inp = summary["inputs"]
    plan = summary.get("plan") or {}
    target = plan.get("target_accepted")
    model_repos = inp.get("model_repos", 0)
    if target:
        if model_repos < 88:
            notes.append(
                f"- Цель объёма 88–150 модельных репозиториев не достигнута: в модели "
                f"{model_repos} репозиториев при цели плана {target} прошедших скрининг "
                "репозиториев; доля отсева и фактические причины — в разделе рамки/ограничений; "
                "ручного добора не было."
            )
        elif model_repos <= 150:
            notes.append(
                f"- Цель объёма 88–150 модельных репозиториев достигнута: в модели {model_repos}."
            )
        else:
            notes.append(
                f"- В модели {model_repos} репозиториев — выше ориентира 88–150."
            )
    return notes


def _render_commands(summary: dict[str, Any]) -> list[str]:
    s = summary["settings"]
    inp = summary["inputs"]
    paths = summary["paths"]
    cfg = paths.get("config") or "configs/java_random_025.yaml"
    raw = Path(paths.get("catalog_db") or "tmp/wave6_025/catalog.sqlite").parent.as_posix()
    manifest = paths.get("manifest") or "data/discovery/java_random_2026-12-20/java_random_025_manifest.json"
    frame = paths.get("frame_summary") or "data/discovery/java_random_2026-12-20/frame_summary.json"
    plan = paths.get("plan_summary") or "data/discovery/java_random_2026-12-20/plan_summary.json"
    lines = [
        "```bash",
        "cd /home/localadm/projects/arch-mimicry",
        "PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python",
        "export PYTHONPATH=src",
        "# 0. Пустой каталог tmp/wave6_025; discovery по 64 стратегиям (5 тем x 12 окон + 4 агентские темы)",
        f"$PY -m archmimicry --config {cfg} discover",
        "# 1. Рамка и замороженный план (исключены 1202 id каталогов #021/#024):",
        f"$PY scripts/java_random_sample.py frame --config {cfg} --project-root /home/localadm/projects/arch-mimicry \\",
        "  --exclude-db tmp/wave4_021/catalog.sqlite --exclude-db tmp/wave5_024/catalog.sqlite \\",
        f"  --out-dir {raw}/frame --compact-dir data/discovery/java_random_2026-12-20",
        f"$PY scripts/java_random_sample.py plan --config {cfg} --project-root /home/localadm/projects/arch-mimicry \\",
        f"  --frame {raw}/frame/frame_repos.csv --out-dir {raw}/plan \\",
        "  --compact-dir data/discovery/java_random_2026-12-20",
        "# 2. Скрининг батчами по 100 в порядке плана (остановка после батча с accepted >= 130):",
    ]
    screen_runs = (summary.get("screening") or {}).get("screen_runs") or []
    if not screen_runs:
        screen_runs = [{"params": {"limit": 100, "workers": 10}} for _ in range(5)]
    for run in screen_runs:
        params = run.get("params") or {}
        lines.append(
            f"$PY -m archmimicry --config {cfg} screen --limit {params.get('limit', 100)} "
            f"--workers {params.get('workers', 10)} --plan java_random_025"
        )
    lines += [
        "$PY -m archmimicry --config configs/java_random_025.yaml select",
        "$PY -m archmimicry --config configs/java_random_025.yaml sample --workers 10",
        "$PY -m archmimicry --config configs/java_random_025.yaml export",
        "# 3. Канонический экспорт Java direct_agent",
        "$PY scripts/wave1_canonical.py \\",
        f"  --export {raw}/exports/commit_samples.csv \\",
        f"  --db {raw}/catalog.sqlite \\",
        f"  --cache {raw}/cache/repos \\",
        f"  --manifest {manifest} \\",
        f"  --repos {raw}/exports/accepted_candidates.csv \\",
        f"  --config {cfg} --workers 10 \\",
        "  --out data/mimicry/java_random_2026-12-20_commit_samples_canonical.csv \\",
        f"  --summary {raw}/canonical_build_summary.json",
        "# 3b. Повторная сборка для детерминизма",
        "$PY scripts/wave1_canonical.py \\",
        f"  --export {raw}/exports/commit_samples.csv --db {raw}/catalog.sqlite \\",
        f"  --cache {raw}/cache/repos --manifest {manifest} \\",
        f"  --repos {raw}/exports/accepted_candidates.csv --config {cfg} --workers 10 \\",
        f"  --out {raw}/repeat_commit_samples_canonical.csv \\",
        f"  --summary {raw}/repeat_canonical_build_summary.json && \\",
        "  sha256sum data/mimicry/java_random_2026-12-20_commit_samples_canonical.csv \\",
        f"  {raw}/repeat_commit_samples_canonical.csv",
        "# 4. edited_in_place по правилу #018",
        "$PY scripts/edited_in_place.py \\",
        "  --canonical data/mimicry/java_random_2026-12-20_commit_samples_canonical.csv \\",
        f"  --repos {raw}/exports/accepted_candidates.csv --cache {raw}/cache/repos \\",
        f"  --config {cfg} --out-dir {raw}/edited_in_place \\",
        "  --out-counts data/mimicry/java_random_2026-12-20_edited_in_place.csv --workers 10",
        "# 5. Проверка парсера/owncode",
        "$PY scripts/go_java_parser_check.py \\",
        f"  --db {raw}/catalog.sqlite --cache {raw}/cache/repos \\",
        f"  --repos {raw}/exports/accepted_candidates.csv --config {cfg} --workers 10 \\",
        "  --out-json data/mimicry/java_random_2026-12-20_parser_check.json \\",
        "  --out-csv data/mimicry/java_random_2026-12-20_parser_check.csv",
        "# 6. Независимый пересчёт",
        "python3 scripts/verify_go_java_mimicry.py \\",
        "  --canonical data/mimicry/java_random_2026-12-20_commit_samples_canonical.csv \\",
        "  --edited-counts data/mimicry/java_random_2026-12-20_edited_in_place.csv \\",
        f"  --boot {s['boot']} --seed 20261220 \\",
        "  --out-json data/mimicry/java_random_2026-12-20_verify.json",
        "# 7. Основной расчёт и отчёт",
        "$PY scripts/java_random_mimicry_report.py \\",
        "  --canonical data/mimicry/java_random_2026-12-20_commit_samples_canonical.csv \\",
        "  --edited-counts data/mimicry/java_random_2026-12-20_edited_in_place.csv \\",
        f"  --rebuild-canonical {raw}/repeat_commit_samples_canonical.csv \\",
        f"  --source-export {raw}/exports/commit_samples.csv \\",
        f"  --frame-summary {frame} --plan-summary {plan} \\",
        "  --parser-check-json data/mimicry/java_random_2026-12-20_parser_check.json \\",
        "  --verification-json data/mimicry/java_random_2026-12-20_verify.json \\",
        f"  --base-summary data/mimicry/go_java_expanded_2026-12-20_summary.json \\",
        "  --wave1-summary data/mimicry/within_repo_2026-12-20_main_summary_overrides.json \\",
        "  --wave1-holdout-summary data/mimicry/within_repo_2026-12-20_holdout_summary.json \\",
        f"  --config {cfg} --project-root /home/localadm/projects/arch-mimicry \\",
        f"  --catalog-db {raw}/catalog.sqlite \\",
        f"  --accepted-candidates {raw}/exports/accepted_candidates.csv \\",
        f"  --manifest {manifest} \\",
        f"  --date {summary['date']} --boot {s['boot']} --placebo-replicates {s['placebo_replicates']} \\",
        f"  --seed {s['seed']} --placebo-seed {s['placebo_seed']} --workers {s['workers']} \\",
        f"  --expected-sha {inp['canonical_sha256_before']} \\",
        f"  --expected-counts-sha {inp['edited_counts_sha256']} \\",
        "  --summary-json data/mimicry/java_random_2026-12-20_summary.json \\",
        "  --models-csv data/mimicry/java_random_2026-12-20_models.csv \\",
        "  --sparse-csv data/mimicry/java_random_2026-12-20_sparse_cells.csv \\",
        "  --out-md reports/mimicry/java_random_sample_mimicry_2026-12-20.md",
        "TMPDIR=/home/localadm/projects/arch-mimicry/tmp/025_pytest_tmp $PY -m pytest -q",
        "```",
    ]
    return lines


def _render_limits(summary: dict[str, Any]) -> list[str]:
    inp = summary["inputs"]
    sample = summary["sample"]["java"]
    accepted = summary.get("accepted")
    screening = summary.get("screening")
    primary = summary["models"]["primary"]["java"]
    without = summary["models"]["without_edited"]["java"]
    lines = []
    accepted_text = ""
    if accepted:
        by_cohort = accepted.get("by_lang_cohort", {}).get("java", {})
        accepted_text = " Когорты принятых: " + ", ".join(
            f"{cohort} {count}" for cohort, count in by_cohort.items()
        ) + "."
    screening_text = ""
    if screening:
        screening_text = (
            f" Попыток скрининга {screening['attempted_total']}, принято "
            f"{screening['accepted_total']}, отклонено {screening['screening_rejected_total']}"
            f" ({', '.join(f'{k} {v}' for k, v in screening['screening_rejected_by_reason'].items())}), "
            f"clone_failed {screening['clone_failed_total']}; вызовов screen "
            f"{len(screening['screen_runs'])}."
        )
    dep = summary["sparse"]["java"]["dep_cycle"]
    lines.append(
        f"- Объём: принято {accepted['total'] if accepted else '—'} репозиториев, строки "
        f"`direct_agent` в выборке есть у {inp['repos_total']}; в каноническом экспорте "
        f"{inp['rows_total']} строк в {inp['repos_total']} репозиториях; после исключения "
        f"{inp['rows_touched_loc_zero']} строк с `touched_loc=0` в модели {inp['model_rows']} "
        f"строк / {inp['model_repos']} репозиториев / "
        f"{sample['outcomes']['new_gross_swallowed_error']['model_events'] + sample['outcomes']['new_gross_deep_if']['model_events'] + sample['outcomes']['new_gross_dep_cycle']['model_events']} событий."
        + accepted_text + screening_text
    )
    plan = summary.get("plan") or {}
    if screening and plan:
        attempts = screening["attempted_total"]
        accepted_total = screening["accepted_total"]
        target = plan.get("target_accepted")
        share = (accepted_total / attempts) if attempts else None
        cohort_parts = []
        for item in screening.get("by_cohort", []):
            c_attempts = int(item.get("attempted", 0))
            c_accepted = int(item.get("accepted", 0))
            c_share = 100 * c_accepted / c_attempts if c_attempts else None
            cohort_parts.append(
                f"{item['cohort']} {c_accepted}/{c_attempts} "
                f"({gj._fnum(c_share, 1) if c_share is not None else '—'}%)"
            )
        target_text = (
            f"- Цель плана {target} прошедших скрининг репозиториев "
            + ("достигнута" if target is not None and accepted_total >= target else "не достигнута")
            + f": прошли скрининг {accepted_total} из {attempts} попыток "
            f"({gj._fnum(100 * share, 1) if share is not None else '—'}% принятия), "
            "ранний остановленный отбор не применялся; ручного добора не было. "
            "Принятие по когортам: " + "; ".join(cohort_parts) + "."
        )
        if inp["model_repos"] < 88:
            target_text += (
                f" В модели {inp['model_repos']} репозиториев — ниже ориентира 88–150; "
                "вывод об эффекте на Java остаётся ограниченным объёмом рамки и долей отсева."
            )
        lines.append(target_text)
    if summary["settings"]["gaps"].get("java") == 0:
        sample_j = summary["sample"]["java"]
        lines.append(
            f"- Общая часть: Q1(D)=Q3(D)=0; плотность долга >0 у "
            f"{sample_j.get('common_density_nonzero_rows', '—')} из {inp['model_rows']} строк модели "
            f"(D=0 у {sample_j.get('common_density_zero_rows', '—')} строк), поэтому квартильная "
            "доза не варьирует и все RR общей части (1.00) вырождены. Оценки видов не зависят от "
            "этого вырождения (доза по видам `density_<вид>` с log1p в модели вида); их вердикты "
            "не присваиваются из-за sparse-клетки `dep_cycle` и не прошедшего плацебо."
        )
    lines.append(
        f"- Видовая часть: `dep_cycle` — {dep['total_events']} событий / {dep['event_repos']} репоз. "
        f"({ 'sparse' if dep['sparse'] else 'не sparse' }); двухвидовая модель сравнивает "
        "диагональ только с `deep_if`; клетки `dep_cycle` остаются sparse при порогах #004. "
        "Для Java циклы пакетов считаются как в #020; для Go `dep_cycle` не строится."
    )
    ed = {row["kind"]: row for row in summary["edited_in_place"]["model_rows"]}
    lines.append(
        "- `edited_in_place` — механическое правило #018, ручной разметки для Java нет; в модели "
        f"снято `swallowed_error` {ed['swallowed_error']['edited_in_place']}/"
        f"{ed['swallowed_error']['new_occurrences']}, `deep_if` "
        f"{ed['deep_if']['edited_in_place']}/{ed['deep_if']['new_occurrences']}. Чувствительность "
        "без правок снижает/меняет общую часть: "
        f"RR {gj._fnum(primary['common'].get('rr'))} → {gj._fnum(without['common'].get('rr'))}; "
        "`dep_cycle` правилом не покрыт и в чувствительности не меняется."
    )
    parser = (summary.get("parser_check") or {}).get("summary")
    if parser:
        j = parser["by_lang"]["java"]
        lines.append(
            f"- Парсер/owncode: проверено {parser['repos_checked']} из {parser['accepted_repos']} "
            f"принятых, `parse_errors` {j['parse_errors']}, `syntactic_errors` "
            f"{j['syntactic_errors']}, пропавших blob-ов {parser['missing_blobs']}, сверка с "
            f"`screen_bundle` {j['bundle_match_repos']}/{j['repos']}. Это проверка извлечения, "
            "а не семантической точности видов долга; человеческой разметки для Java нет."
        )
    disk = summary.get("disk")
    if disk:
        lines.append(
            f"- Диск: `{disk.get('raw_dir_label')}` {gj._gib(disk.get('raw_dir_bytes'))} GiB; "
            f"общий бюджет {gj._gib(disk.get('used_bytes'))} / {gj._gib(disk.get('limit_bytes'))} GiB. "
            "Платные вызовы и LLM не использовались; сеть — только GitHub API/git для discovery и клонов; "
            "`data/annotations/*`, `data/corpora/wave1`, живые `data/catalog` и `data/cache` не изменялись."
        )
    return lines


def _first_paragraph(summary: dict[str, Any]) -> str:
    inp = summary["inputs"]
    accepted = summary.get("accepted")
    missing = accepted.get("without_direct_agent_rows", []) if accepted else []
    only_zero = inp.get("only_touched_loc_zero_repos", [])
    sw = summary["sparse"]["java"]["swallowed_error"]
    dp = summary["sparse"]["java"]["deep_if"]
    dep = summary["sparse"]["java"]["dep_cycle"]
    missing_text = ""
    if missing:
        entries = "; ".join(
            f"`{item['full_name']}` ({item['direct_agent_commits_screening']} direct-коммитов в скрининге)"
            for item in missing
        )
        missing_text = (
            f" Строк `direct_agent` в выборке нет у {len(missing)} принятых: {entries}."
        )
    zero_text = ""
    if only_zero:
        zero_text = (
            f" Ещё {len(only_zero)} репозитория с direct_agent-строками целиком выпадают из модели "
            f"(`{only_zero[0]['full_name']}`, {only_zero[0]['rows']} строк): все строки с `touched_loc=0`."
        )
    sample = summary["sample"]["java"]
    gap_zero_text = ""
    if summary["settings"]["gaps"].get("java") == 0:
        gap_zero_text = (
            f" Общая часть: Q1(D)=Q3(D)=0 (плотность долга >0 у "
            f"{sample.get('common_density_nonzero_rows', '—')} из {inp['model_rows']} строк модели), "
            "поэтому доза log1p(D) между квартилями не варьирует и RR 1.00 [1.00; 1.00] "
            "вырожден — это не оценка эффекта; плацебо также вырождено."
        )
    target_text = ""
    plan = summary.get("plan") or {}
    if plan.get("target_accepted"):
        model_repos = inp["model_repos"]
        if model_repos < 88:
            target_text = (
                f" Цель 88–150 модельных репозиториев не достигнута: в модели {model_repos} "
                f"при цели плана {plan.get('target_accepted')} принятых."
            )
    return (
        "**Противоречие постановки и данных.** "
        f"В каноническом экспорте {inp['rows_total']} строк `direct_agent` в {inp['repos_total']} "
        f"репозиториях; после исключения {inp['rows_touched_loc_zero']} строк с `touched_loc=0` "
        f"в модели {inp['model_rows']} строк в {inp['model_repos']} репозиториях."
        + missing_text + zero_text + gap_zero_text
        + f" `swallowed_error` {'sparse' if sw['sparse'] else 'не sparse'} "
        f"({sw['total_events']} событий / {sw['event_repos']} репоз.), `deep_if` "
        f"{'sparse' if dp['sparse'] else 'не sparse'} ({dp['total_events']}/{dp['event_repos']}), "
        f"`dep_cycle` {'sparse' if dep['sparse'] else 'не sparse'} "
        f"({dep['total_events']}/{dep['event_repos']})."
        + target_text
    )


def render_report(summary: dict[str, Any]) -> str:
    inp = summary["inputs"]
    meta = summary["meta"]
    settings = summary["settings"]
    primary = summary["models"]["primary"]["java"]
    without = summary["models"]["without_edited"]["java"]
    sample = summary["sample"]["java"]
    accepted = summary.get("accepted")
    screening = summary.get("screening")
    frame = summary.get("frame")
    plan = summary.get("plan")
    disk = summary.get("disk")
    sparse = summary["sparse"]["java"]
    validation = inp.get("validation")
    lines: list[str] = [_first_paragraph(summary), ""]
    lines.append(f"# {meta.get('title') or 'Поиск мимикрии на случайной выборке Java-репозиториев'} — {summary['date']} (#025)")
    lines.append("")
    lines.append("## Коротко")
    lines.append("")
    lines.append(
        f"- Общая часть внутри репозитория (FE, `direct_agent`, `touched_loc>0`): "
        f"{_common_brief_java(primary['common'])}."
    )
    lines.append(f"- Без правок на месте: {_common_brief_java(without['common'])}.")
    for kind in KIND_MODEL:
        lines.append(
            f"- `{kind}` (двухвидовая модель, описательно): "
            f"{gj._kind_brief(primary['kinds'][kind])}."
        )
        lines.append(f"  Без правок на месте: {gj._kind_brief(without['kinds'][kind])}.")
    dep = sparse["dep_cycle"]
    lines.append(
        f"- `dep_cycle`: {dep['total_events']} событий / {dep['event_repos']} репоз. в модели "
        f"({'sparse' if dep['sparse'] else 'не sparse'} при порогах <20 событий / <10 репозиториев); "
        "у Go не строится; модель для исхода `dep_cycle` не оценивается."
    )
    if frame:
        lines.append(
            f"- Рамка: {frame.get('frame_size')} Java-репозиториев по {frame.get('strategy_count')} "
            f"стратегиям (исключено пересечение с #021/#024: {frame.get('overlap_candidates_excluded')}); "
            f"план {plan.get('plan_size') if plan else '—'} попыток в "
            f"{plan.get('batches_planned') if plan else '—'} батчах, цель {plan.get('target_accepted') if plan else '—'} принятых; "
            f"фактически принято {accepted['total'] if accepted else '—'}."
        )
    if screening:
        lines.append(
            f"- Скрининг: попыток {screening['attempted_total']}, принято {screening['accepted_total']}, "
            f"отклонено {screening['screening_rejected_total']} "
            f"({', '.join(f'{k} {v}' for k, v in screening['screening_rejected_by_reason'].items())}); "
            f"clone_failed {screening['clone_failed_total']}; вызовов screen "
            f"{len(screening['screen_runs'])}."
        )
    lines.append(
        "- Плацебо общей части (проходит: медиана в [0.90; 1.10] и наблюдённая оценка вне "
        "центрального 95 % интервала перестановок; при Q3−Q1=0 не интерпретируется): "
        f"основная — {gj._placebo_passed_text((primary.get('placebo') or {}).get('common_rr'))}; "
        f"без правок — {gj._placebo_passed_text((without.get('placebo') or {}).get('common_rr'))}."
    )
    if _gap_zero(summary, "primary"):
        attempts = (screening or {}).get("attempted_total", 0)
        accepted_n = (screening or {}).get("accepted_total", 0)
        share = (100 * accepted_n / attempts) if attempts else None
        lines.append(
            "- Ответ: общая часть внутри репозитория на этой выборке не оценивается "
            "(Q1(D)=Q3(D)=0, доза `log1p(D)` не варьирует; RR 1.00 [1.00; 1.00] вырожден, "
            "плацебо также вырождено). По видам описательно: "
            f"`swallowed_error` — {gj._kind_brief(primary['kinds']['swallowed_error'])}; "
            f"`deep_if` — {gj._kind_brief(primary['kinds']['deep_if'])}. "
            f"Объём выборки ({inp['model_repos']} модельных репозиториев при цели 88–150) и "
            f"высокая доля отсева рамки ({accepted_n}/{attempts} = "
            f"{gj._fnum(share, 1) if share is not None else '—'}%) ограничивают выводы; "
            "`dep_cycle` sparse; сравнение с #024 по общей части невозможно из-за Q3−Q1=0."
        )
    else:
        lines.append(
            "- Ответ: на стратифицированной случайной выборке Java-репозиториев внутрирепозиторная "
            f"FE-ассоциация по общей части — {_common_brief_java(primary['common'])}"
            f"; без правок — {_common_brief_java(without['common'])}"
            f"; по Мундлаку внутри {gj._fnum(primary['mundlak_common'].get('rr_within'))} "
            f"{gj._ci_text(primary['mundlak_common'].get('ci_within'))} "
            f"({gj._verdict(primary['mundlak_common'].get('verdict_within'))}), между "
            f"{gj._fnum(primary['mundlak_common'].get('rr_between'))} "
            f"{gj._ci_text(primary['mundlak_common'].get('ci_between'))} "
            f"({gj._verdict(primary['mundlak_common'].get('verdict_between'))})."
        )
    lines.append("")
    lines.append("## Рамка, план и скрининг")
    lines.append("")
    if frame:
        lines.append(
            f"- Рамка зафиксирована до скрининга: `{summary['paths'].get('frame_summary') or 'data/discovery/java_random_2026-12-20/frame_summary.json'}`; "
            f"{frame.get('frame_size')} репозиториев (target {frame.get('by_group', {}).get('target')}, "
            f"general {frame.get('by_group', {}).get('general')}); поиск — {frame.get('strategy_count')} "
            f"стратегий, {frame.get('search_run_status_counts')}, "
            f"{frame.get('search_pages_fetched_sum')} страниц, сумма `total_count` "
            f"{frame.get('search_total_count_sum')}, окон >1000: "
            f"{len(frame.get('windows_over_1000', []))}; исключено пересечение с #021/#024 "
            f"{frame.get('overlap_candidates_excluded')} кандидатов (id из каталогов "
            f"{frame.get('exclude_db_ids')})."
        )
        lines.append(
            "  Страты рамки: `agent_mark="
            + ", ".join(f"{k}:{v}" for k, v in frame.get("by_marker", {}).items())
            + "`; когорты "
            + ", ".join(f"{k}:{v}" for k, v in frame.get("by_cohort", {}).items())
            + "; размер "
            + ", ".join(f"{k}:{v}" for k, v in frame.get("by_size_bin", {}).items())
            + "; активность "
            + ", ".join(f"{k}:{v}" for k, v in frame.get("by_activity", {}).items())
            + f". Seed `{frame.get('seed')}`; порядок `sha256(seed:repo_id)`, правило — "
            "`reports/mimicry/java_random_sample_design_2026-12-20.md`."
        )
    if plan:
        lines.append(
            f"- План: `{summary['paths'].get('plan_summary') or 'data/discovery/java_random_2026-12-20/plan_summary.json'}`; "
            f"{plan.get('plan_size')} слотов ({plan.get('total_group_counts', {}).get('target')} target, "
            f"{plan.get('total_group_counts', {}).get('general')} general), батчей "
            f"{plan.get('batches_planned')}; цель {plan.get('target_accepted')} принятых, "
            f"максимум {plan.get('max_attempts')} попыток. Отбор не зависит от `queue_priority` и исходов."
        )
    if screening:
        lines.append(
            f"- Скрининг `{screening.get('catalog_db')}`: попыток {screening['attempted_total']}, "
            f"принято {screening['accepted_total']}, отклонено {screening['screening_rejected_total']}"
            f" ({', '.join(f'{k} {v}' for k, v in screening['screening_rejected_by_reason'].items())}), "
            f"`clone_failed` {screening['clone_failed_total']}. По батчам плана (план/попыток/принято/отклонено): "
            + "; ".join(
                f"b{item['batch']} {item['planned']}/{item['attempted']}/{item['accepted']}/{item['rejected']}"
                for item in screening.get("plan_batches", [])
            )
            + "."
        )
        if screening.get("by_cohort"):
            lines.append(
                "  По когортам (попыток/принято/отклонено/clone_failed): "
                + "; ".join(
                    f"{item['cohort']} {item['attempted']}/{item['accepted']}/{item['rejected']}/{item['clone_failed']}"
                    for item in screening["by_cohort"]
                ) + "."
            )
        if screening.get("clone_failed_candidates"):
            lines.append(
                "  Клоны с ошибкой: " + "; ".join(
                    f"`{item['full_name']}` (attempts {item['attempts']}: {item.get('last_error') or '—'})"
                    for item in screening["clone_failed_candidates"]
                ) + "."
            )
        lines.append(
            f"  Вызовов `screen`: {len(screening['screen_runs'])}, обработано по статистике запусков "
            f"{screening['screen_calls_processed']}, уникальных попыток {screening['attempted_total']}. "
            f"GitHub API записей в каталоге: {screening['api_usage_rows']}."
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
        f"- Канонический экспорт: `{summary['paths']['canonical']}`, sha256 до/после "
        f"`{inp['canonical_sha256_before']}` / `{inp['canonical_sha256_after']}`. Строк: "
        f"{inp['rows_total']} (`direct_agent`), репозиториев: {inp['repos_total']}; исключено "
        f"`touched_loc=0`: {inp['rows_touched_loc_zero']}; в модели: {inp['model_rows']} строк в "
        f"{inp['model_repos']} репозиториях. Языки: Java {inp['by_lang']['java']['direct_rows']} / "
        f"{inp['by_lang']['java']['direct_repos']} ({inp['by_lang']['java']['model_rows']} / "
        f"{inp['by_lang']['java']['model_repos']} в модели)."
    )
    lines.append(
        f"- Счётчики `edited_in_place`: `{summary['paths']['edited_counts']}`, sha256 "
        f"`{inp['edited_counts_sha256']}`. Правило #018 (ближайший прецедент #008 в том же файле "
        "+ diff-сопоставление строк); извлечённые `new_gross` совпали с каноническим экспортом по "
        f"всем строкам (`new_occurrences` swallowed "
        f"{sum(r['new_occurrences'] for r in summary['edited_in_place']['rows'] if r['kind'] == 'swallowed_error')}, "
        f"deep_if {sum(r['new_occurrences'] for r in summary['edited_in_place']['rows'] if r['kind'] == 'deep_if')}); "
        "`dep_cycle` разбором по строкам не покрыт и в чувствительности не меняется."
    )
    if validation:
        lines.append(
            f"- Сверка с экспортом {meta.get('source_label', '#025')} "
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
        f"### Проверка парсера и `owncode` на {parser_sum['repos_checked'] if parser_sum else '—'} принятых репозиториях"
    )
    lines.append("")
    lines += _render_parser_check(summary)
    lines.append("### Выборка и счётчики")
    lines.append("")
    lines += _render_sample_table(summary)
    lines.append("")
    lines += _render_outcomes_table(summary)
    lines.append("")
    if accepted and accepted.get("without_direct_agent_rows"):
        entries = "; ".join(
            f"`{item['full_name']}` ({item['cohort']}, {item['direct_agent_commits_screening']} "
            "direct-коммитов в скрининге)"
            for item in accepted["without_direct_agent_rows"]
        )
        lines.append(
            f"Принятые репозитории без строк `direct_agent` в выборке "
            f"({len(accepted['without_direct_agent_rows'])}): {entries}."
        )
        lines.append("")
    role = summary.get("role_descriptive")
    if role:
        lines.append(
            f"### Описательно: все {role['sample_rows']} строк экспорта по ролям (без плотностей и моделей)"
        )
        lines.append("")
        lines.append("| Язык | Роль | Строк | Репоз. | Своих строк | new_gross swallowed | new_gross deep_if | scc_new |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|")
        for role_name in ("direct_agent", "inferred_agent", "human_proxy"):
            item = role["by_lang"]["java"][role_name]
            lines.append(
                f"| java | {role_name} | {item['rows']} | {item['repos']} | {item['added_own_lines']} | "
                f"{item['new_gross_swallowed']} | {item['new_gross_deep_if']} | {item['scc_new']} |"
            )
        lines.append("")
        lines.append(
            "Эти строки не входят в канонический экспорт и модели #018: основной срез — только "
            "`direct_agent`; `inferred_agent` и `human_proxy` не смешиваются с ним."
        )
        lines.append("")
    lines.append("### Правки на месте (`edited_in_place`)")
    lines.append("")
    lines += _render_edited_table(summary["edited_in_place"]["rows"], "Все строки")
    lines.append("")
    lines += _render_edited_table(summary["edited_in_place"]["model_rows"], "Строки модели")
    lines.append("")
    lines.append("Правило механическое, ручной разметки для Java нет; `dep_cycle` не покрыт.")
    lines.append("")
    lines.append("### Sparse-клетки и исходы (основная модель)")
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
        f"Квартили `D` — внутри среза: Q1(D) {gj._fnum(settings['q1']['java'], 3)}, "
        f"Q3(D) {gj._fnum(settings['q3']['java'], 3)}."
    )
    lines.append("")
    lines.append("### Общая часть: FE и плацебо")
    lines.append("")
    lines += _render_common_models(summary)
    lines.append("")
    if _gap_zero(summary, "primary"):
        lines.append(
            "Q1(D)=Q3(D)=0: у "
            f"{sample.get('common_density_nonzero_rows', '—')} из {inp['model_rows']} строк модели "
            "плотность хотя бы одного вида >0; квартильная разность дозы равна нулю, поэтому "
            "`exp(beta_D * 0)=1.00 [1.00; 1.00]` — вырожденный результат, а не оценка "
            "«эффекта нет». Плацебо при этом тоже вырождено (наблюдённая оценка 1.00 внутри "
            "интервала [1.00; 1.00])."
        )
        lines.append("")
    lines.append("### Общая часть: проверка Мундлака")
    lines.append("")
    lines += _render_mundlak_common(summary)
    lines.append("")
    if _gap_zero(summary, "primary"):
        lines.append(
            "Мундлак при Q3−Q1=0 также даёт вырожденные RR 1.00 для внутри- и межрепозиторной "
            "частей; ДИ не публикуются из-за >2,5 % неудачных подгонок бутстрепа "
            f"({(primary['mundlak_common'].get('bootstrap') or {}).get('failures', '—')}/"
            f"{(primary['mundlak_common'].get('bootstrap') or {}).get('replicates', '—')} основная, "
            f"{(without['mundlak_common'].get('bootstrap') or {}).get('failures', '—')}/"
            f"{(without['mundlak_common'].get('bootstrap') or {}).get('replicates', '—')} без правок)."
        )
        lines.append("")
    lines += _render_kind_section(summary)
    lines.append("")
    lines.append("## Сравнение с #024 и волной 1")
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
        "`/home/localadm/projects/arch-mimicry`, как в #021/#024; команды выше — эквивалент из "
        "основного клона после слияния. Входные sha256: канонический экспорт "
        f"`{inp['canonical_sha256_before']}`; счётчики `edited_in_place` `{inp['edited_counts_sha256']}`."
    )
    lines.append("")
    return "\n".join(lines)


def _model_csv_rows(summary: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for sensitivity in ("primary", "without_edited"):
        block = summary["models"][sensitivity]["java"]
        common = block["common"]
        placebo_common = (block.get("placebo") or {}).get("common_rr", {})
        rows.append({
            "sensitivity": sensitivity, "lang": "java", "section": "common_fe",
            "estimate": "RR_общ", "beta": common.get("beta"), "rr": common.get("rr"),
            "ci_lo": (common.get("ci") or {}).get("lo"),
            "ci_hi": (common.get("ci") or {}).get("hi"),
            "verdict": common.get("verdict"), "events": common.get("events"),
            "n_obs": common.get("n_obs"), "n_repos": common.get("n_repos"),
            "effective_repos": common.get("effective_repos"),
            "bootstrap_failures": (common.get("bootstrap") or {}).get("failures"),
            "placebo_median": placebo_common.get("median"),
            "placebo_lo": placebo_common.get("lo"), "placebo_hi": placebo_common.get("hi"),
            "placebo_passed": placebo_common.get("passed"), "note": "",
        })
        mundlak = block["mundlak_common"]
        if mundlak.get("available"):
            for section, estimate, beta_key, rr_key, ci_key, verdict_key, note in (
                ("common_mundlak_within", "RR_внутри", "beta_within", "rr_within",
                 "ci_within", "verdict_within", f"theta={gj._fnum(mundlak.get('theta'), 3)}"),
                ("common_mundlak_between", "RR_между", "beta_between", "rr_between",
                 "ci_between", "verdict_between", f"theta={gj._fnum(mundlak.get('theta'), 3)}"),
            ):
                rows.append({
                    "sensitivity": sensitivity, "lang": "java", "section": section,
                    "estimate": estimate, "beta": mundlak.get(beta_key),
                    "rr": mundlak.get(rr_key),
                    "ci_lo": (mundlak.get(ci_key) or {}).get("lo"),
                    "ci_hi": (mundlak.get(ci_key) or {}).get("hi"),
                    "verdict": mundlak.get(verdict_key), "events": mundlak.get("events"),
                    "n_obs": mundlak.get("n_obs"), "n_repos": mundlak.get("n_repos"),
                    "bootstrap_failures": (mundlak.get("bootstrap") or {}).get("failures"),
                    "note": note,
                })
        for kind in KIND_MODEL:
            entry = block["kinds"][kind]
            placebo_kind = (block.get("placebo") or {}).get(f"kind_{kind}_rr", {})
            if entry.get("sparse_outcome"):
                rows.append({
                    "sensitivity": sensitivity, "lang": "java", "section": f"kind_{kind}",
                    "estimate": "sparse_outcome", "events": entry["sparse"]["total_events"],
                    "n_repos": entry["sparse"]["event_repos"],
                    "note": "outcome sparse: <20 events or <10 repos",
                })
            elif not entry.get("available"):
                rows.append({
                    "sensitivity": sensitivity, "lang": "java", "section": f"kind_{kind}",
                    "estimate": "unavailable", "note": entry.get("error", ""),
                })
            else:
                sparse_cells = gj._sparse_cell_names(entry)
                rows.append({
                    "sensitivity": sensitivity, "lang": "java", "section": f"kind_{kind}",
                    "estimate": f"RR_{kind}", "beta": entry.get("delta"), "rr": entry.get("rr"),
                    "ci_lo": (entry.get("ci") or {}).get("lo"),
                    "ci_hi": (entry.get("ci") or {}).get("hi"),
                    "verdict": entry.get("verdict"), "events": entry.get("events"),
                    "n_obs": entry.get("n_obs"), "n_repos": entry.get("n_repos"),
                    "effective_repos": entry.get("effective_repos"),
                    "bootstrap_failures": (entry.get("bootstrap") or {}).get("failures"),
                    "placebo_median": placebo_kind.get("median"),
                    "placebo_lo": placebo_kind.get("lo"), "placebo_hi": placebo_kind.get("hi"),
                    "placebo_passed": placebo_kind.get("passed"),
                    "note": (
                        f"two_kind_model; p_dir={gj._fnum(entry.get('bootstrap_p_direction'), 3)}; "
                        f"p_holm={gj._fnum(entry.get('p_holm'), 3)}; "
                        f"verdict_eligible={entry.get('verdict_eligible')}; "
                        f"sparse_cells={','.join(sparse_cells) if sparse_cells else 'none'}"
                    ),
                })
            m = block["mundlak_kinds"][kind]
            if m.get("available"):
                for section, β_key, rr_key, ci_key, verdict_key in (
                    ("mundlak_kind_within", "delta_within", "rr_within", "ci_within", "verdict_within"),
                    ("mundlak_kind_between", "delta_between", "rr_between", "ci_between", "verdict_between"),
                ):
                    rows.append({
                        "sensitivity": sensitivity, "lang": "java", "section": f"{section}_{kind}",
                        "estimate": "RR_внутри" if "within" in section else "RR_между",
                        "beta": m.get(β_key), "rr": m.get(rr_key),
                        "ci_lo": (m.get(ci_key) or {}).get("lo"),
                        "ci_hi": (m.get(ci_key) or {}).get("hi"),
                        "verdict": m.get(verdict_key), "events": m.get("events"),
                        "n_obs": m.get("n_obs"), "n_repos": m.get("n_repos"),
                        "bootstrap_failures": (m.get("bootstrap") or {}).get("failures"),
                        "note": f"theta={gj._fnum(m.get('theta'), 3)}",
                    })
        sparse_dep = summary["sparse"]["java"]["dep_cycle"]
        rows.append({
            "sensitivity": sensitivity, "lang": "java", "section": "kind_dep_cycle",
            "estimate": "sparse_outcome", "events": sparse_dep["total_events"],
            "n_repos": sparse_dep["event_repos"],
            "note": "dep_cycle outcome sparse: <20 events or <10 repos",
        })
    return rows


def _sparse_csv_rows(summary: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for lang in ("java", "all"):
        for kind in KINDS:
            sparse = summary["sparse"][lang][kind]
            for context, cell in sparse["cells"].items():
                rows.append({
                    "lang": lang, "outcome_kind": kind,
                    "total_events": sparse["total_events"], "event_repos": sparse["event_repos"],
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
    parser.add_argument("--source-export", default=None)
    parser.add_argument("--rebuild-canonical", default=None)
    parser.add_argument("--parser-check-json", default=None)
    parser.add_argument("--verification-json", default=None)
    parser.add_argument("--frame-summary", default=None)
    parser.add_argument("--plan-summary", default=None)
    parser.add_argument("--base-summary", default=None)
    parser.add_argument("--wave1-summary", default=None)
    parser.add_argument("--wave1-holdout-summary", default=None)
    parser.add_argument("--manifest", default=None)
    parser.add_argument("--date", default="2026-12-20")
    parser.add_argument("--boot", type=int, default=1000)
    parser.add_argument("--placebo-replicates", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=wra.BOOTSTRAP_SEED)
    parser.add_argument("--placebo-seed", type=int, default=wra.PLACEBO_SEED)
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--expected-sha", default=None)
    parser.add_argument("--expected-counts-sha", default=None)
    parser.add_argument("--edition-tag", default="#025")
    parser.add_argument("--report-title", default="Поиск мимикрии на случайной выборке Java-репозиториев")
    parser.add_argument("--source-label", default="#025")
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
        gj._write_csv(Path(args.models_csv), gj.MODEL_COLUMNS, _model_csv_rows(summary))
    if args.sparse_csv:
        gj._write_csv(Path(args.sparse_csv), gj.SPARSE_COLUMNS, _sparse_csv_rows(summary))
    out_path = Path(args.out_md)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_report(summary), encoding="utf-8")
    print(json.dumps({
        "rows": summary["inputs"]["model_rows"],
        "repos": summary["inputs"]["model_repos"],
        "summary": str(summary_path),
        "report": str(out_path),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
