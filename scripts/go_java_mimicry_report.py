#!/usr/bin/env python3
"""Analyze and render the #023 Go/Java mimicry search report.

Primary slice: direct_agent commits with touched_loc > 0 from the #021 Go/Java
pilot (13 Go/Java repositories accepted; 184 direct_agent rows, 175 in model
after excluding touched_loc=0).  Models reuse the registered #018 estimators
(conditional-Poisson FE, Mundlak NB2 GEE, repository bootstrap and
within-repository placebo) with one explicit adaptation for Go/Java: the kind
model uses two context kinds (swallowed_error, deep_if), because dep_cycle is
not built for Go and has zero direct_agent events in Java.  Sparse eligibility
is still evaluated against the three prespecified contexts, so a contrast gets
no verdict while any context cell (including dep_cycle) is sparse.
"""
from __future__ import annotations

import argparse
import csv
import dataclasses
import hashlib
import json
import math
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
import mimicry_analysis as ma  # noqa: E402
import within_repo_analysis as wra  # noqa: E402
from archmimicry import budget as budget_mod  # noqa: E402
from archmimicry.config import load_config  # noqa: E402

KINDS = fm.KINDS
KIND_MODEL = ("swallowed_error", "deep_if")
LANGUAGES = ("go", "java")
VERDICT_RU = {
    "growth": "рост",
    "no_effect": "эффекта нет",
    "negative": "обратный эффект",
    "inconclusive": "не различается",
    None: "—",
}
MODEL_COLUMNS = [
    "sensitivity", "lang", "section", "estimate", "beta", "rr",
    "ci_lo", "ci_hi", "verdict", "events", "n_obs", "n_repos",
    "effective_repos", "bootstrap_failures", "placebo_median",
    "placebo_lo", "placebo_hi", "placebo_passed", "note",
]
SPARSE_COLUMNS = [
    "lang", "outcome_kind", "total_events", "event_repos", "outcome_sparse",
    "context_kind", "events_in_exposed", "repos_in_exposed", "cell_sparse",
]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _int(value: Any) -> int:
    return int(round(float(value)))


def _fnum(value: Any, digits: int = 2) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, int):
        return str(value)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(number):
        return "—"
    return f"{number:.{digits}f}"


def _ci_text(ci: dict[str, Any] | None, digits: int = 2) -> str:
    if not ci or "lo" not in ci or "hi" not in ci:
        return "—"
    return f"[{_fnum(ci['lo'], digits)}; {_fnum(ci['hi'], digits)}]"


def _verdict(value: str | None) -> str:
    return VERDICT_RU.get(value, "—")


def _placebo_text(entry: dict[str, Any] | None) -> str:
    if not entry or entry.get("median") is None:
        return "—"
    passed = "да" if entry.get("passed") is True else (
        "нет" if entry.get("passed") is False else "—"
    )
    return (
        f"{_fnum(entry.get('median'))} "
        f"[{_fnum(entry.get('lo'))}; {_fnum(entry.get('hi'))}], проходит: {passed}; "
        f"неудач {entry.get('failures', '—')}"
    )


def _validation(canonical_rows: Sequence[dict[str, Any]], export_path: Path,
                *, repo_ids: set[str] | None = None,
                require_source_keys_present: bool = False) -> dict[str, Any]:
    export = {
        (row["repo_id"], row["sha"]): row
        for row in csv.DictReader(export_path.open(encoding="utf-8", newline=""))
        if row["attribution_role"] == "direct_agent"
    }
    if repo_ids is not None:
        canonical_rows = [
            row for row in canonical_rows if str(row["repo_id"]) in repo_ids
        ]
    outcome_pairs = (
        ("new_gross_swallowed_error", "new_gross_swallowed"),
        ("new_gross_deep_if", "new_gross_deep_if"),
        ("new_gross_dep_cycle", "scc_new"),
        ("removed_swallowed_error", "removed_swallowed"),
        ("removed_deep_if", "removed_deep_if"),
        ("touched_existing_swallowed_error", "touched_existing_swallowed"),
        ("touched_existing_deep_if", "touched_existing_deep_if"),
        ("scc_grown", "scc_grown"),
        ("edge_in_existing_scc", "edge_in_existing_scc"),
    )
    flag_pairs = (
        ("flag_swallowed_error", "local_swallowed_error"),
        ("flag_deep_if", "local_deep_if"),
        ("flag_dep_cycle", "local_dep_cycle"),
    )
    missing = 0
    outcome_mismatches = {left: 0 for left, _ in outcome_pairs}
    flag_mismatches = {left: 0 for left, _ in flag_pairs}
    canonical_keys = set()
    for row in canonical_rows:
        key = (str(row["repo_id"]), str(row["sha"]))
        canonical_keys.add(key)
        source = export.get(key)
        if source is None:
            missing += 1
            continue
        for left, right in outcome_pairs:
            if _int(row[left]) != _int(source[right]):
                outcome_mismatches[left] += 1
        for left, right in flag_pairs:
            if _int(row[left]) != _int(source[right]):
                flag_mismatches[left] += 1
    missing_from_canonical = 0
    if require_source_keys_present:
        missing_from_canonical = sum(1 for key in export if key not in canonical_keys)
    return {
        "source_export": str(export_path),
        "source_export_sha256": _sha256(export_path),
        "source_direct_rows": len(export),
        "canonical_rows": len(canonical_rows),
        "missing_in_source": missing,
        "missing_from_canonical": missing_from_canonical,
        "outcome_mismatches": outcome_mismatches,
        "flag_mismatches": flag_mismatches,
        "ok": (
            missing == 0
            and missing_from_canonical == 0
            and not any(outcome_mismatches.values())
            and not any(flag_mismatches.values())
        ),
    }


def _sample_block(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for lang in ("go", "java", "all"):
        subset = list(rows) if lang == "all" else [
            row for row in rows if row["lang_group"] == lang
        ]
        model = [row for row in subset if float(row["touched_loc"]) > 0]
        outcomes: dict[str, Any] = {}
        for prefix in ("new_gross", "removed", "touched_existing"):
            for kind in KINDS:
                column = f"{prefix}_{kind}"
                outcomes[column] = {
                    "events": _int(sum(float(row[column]) for row in subset)),
                    "model_events": _int(sum(float(row[column]) for row in model)),
                    "repos": len({
                        row["repo_id"] for row in subset if float(row[column]) > 0
                    }),
                    "model_repos": len({
                        row["repo_id"] for row in model if float(row[column]) > 0
                    }),
                }
        for column in ("scc_grown", "edge_in_existing_scc"):
            outcomes[column] = {
                "events": _int(sum(float(row.get(column, 0)) for row in subset)),
                "model_events": _int(sum(float(row.get(column, 0)) for row in model)),
            }
        densities_nonzero = {}
        for kind in KINDS:
            for prefix in ("density", "density_func", "density_file",
                           "density_dir", "density_repo", "density_invisible"):
                column = f"{prefix}_{kind}"
                densities_nonzero[column] = sum(
                    1 for row in model if float(row[column]) > 0
                )
        output[lang] = {
            "rows": len(subset),
            "repos": len({row["repo_id"] for row in subset}),
            "added_own_lines": _int(sum(float(row["added_own_lines"]) for row in subset)),
            "model_rows": len(model),
            "model_repos": len({row["repo_id"] for row in model}),
            "touched_loc_zero": len(subset) - len(model),
            "outcomes": outcomes,
            "densities_nonzero_rows": densities_nonzero,
        }
    return output


def _edited_block(rows: Sequence[dict[str, Any]],
                  counts: dict[tuple[str, str], dict[str, int]]) -> dict[str, Any]:
    all_rows = []
    for lang in ("go", "java", "all"):
        subset = list(rows) if lang == "all" else [
            row for row in rows if row["lang_group"] == lang
        ]
        for kind in ("swallowed_error", "deep_if"):
            new_total = sum(
                counts[(str(row["repo_id"]), str(row["sha"]))][f"new_{kind}"]
                for row in subset
            )
            edited = sum(
                counts[(str(row["repo_id"]), str(row["sha"]))][f"edited_{kind}"]
                for row in subset
            )
            repos = len({
                row["repo_id"] for row in subset
                if counts[(str(row["repo_id"]), str(row["sha"]))][f"edited_{kind}"] > 0
            })
            all_rows.append({
                "lang": lang, "kind": kind,
                "new_occurrences": new_total,
                "edited_in_place": edited,
                "share": (edited / new_total) if new_total else None,
                "repos": repos,
            })
    return {
        "all_rows": all_rows,
        "rule": "nearest parent precedent #008 in same file + diff-mapped line overlap; dep_cycle unchanged",
    }


def _sparse_block(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for lang in ("go", "java", "all"):
        subset = list(rows) if lang == "all" else [
            row for row in rows if row["lang_group"] == lang
        ]
        output[lang] = {
            kind: ma.sparse_info(subset, f"new_gross_{kind}", kinds=KINDS)
            for kind in KINDS
        }
    return output


def _read_accepted_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _accepted_block(canonical_rows: Sequence[dict[str, Any]], path: str | None,
                    accepted_rows: list[dict[str, str]] | None) -> dict[str, Any] | None:
    if path is None or accepted_rows is None:
        return None
    direct_ids = {str(row["repo_id"]) for row in canonical_rows}
    by_lang: dict[str, int] = {}
    by_lang_cohort: dict[str, dict[str, int]] = {}
    by_cohort: dict[str, int] = {}
    missing: list[dict[str, Any]] = []
    accepted_by_id: dict[str, dict[str, str]] = {}
    for row in accepted_rows:
        repo_id = str(row["id"])
        if repo_id in accepted_by_id:
            raise wra.AnalysisError(f"duplicate accepted repo_id {repo_id}")
        accepted_by_id[repo_id] = row
        lang = row["lang_group"]
        cohort = row["cohort"]
        by_lang[lang] = by_lang.get(lang, 0) + 1
        by_lang_cohort.setdefault(lang, {})[cohort] = (
            by_lang_cohort.setdefault(lang, {}).get(cohort, 0) + 1
        )
        by_cohort[cohort] = by_cohort.get(cohort, 0) + 1
        if repo_id not in direct_ids:
            raw_direct = str(row.get("direct_agent_commits", ""))
            missing.append({
                "repo_id": int(repo_id),
                "full_name": row["full_name"],
                "lang_group": lang,
                "cohort": cohort,
                "direct_agent_commits_screening": (
                    int(float(raw_direct)) if raw_direct not in ("", None) else None
                ),
            })
    missing_by_lang: dict[str, int] = {}
    for item in missing:
        lang = item["lang_group"]
        missing_by_lang[lang] = missing_by_lang.get(lang, 0) + 1
    return {
        "path": path,
        "total": len(accepted_rows),
        "by_lang": dict(sorted(by_lang.items())),
        "by_lang_cohort": {lang: dict(sorted(counts.items()))
                           for lang, counts in sorted(by_lang_cohort.items())},
        "by_cohort": dict(sorted(by_cohort.items())),
        "without_direct_agent_rows": missing,
        "without_direct_agent_rows_by_lang": missing_by_lang,
    }


def _screening_block(args: argparse.Namespace,
                     accepted_block: dict[str, Any] | None) -> dict[str, Any] | None:
    if not args.catalog_db:
        return None
    db_path = Path(args.catalog_db)
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        status_rows = conn.execute(
            "SELECT lang_group, status, COUNT(*) AS c FROM repos GROUP BY 1,2 ORDER BY 1,2"
        ).fetchall()
        status_counts: dict[str, dict[str, int]] = {}
        for row in status_rows:
            status_counts.setdefault(row["lang_group"], {})[row["status"]] = int(row["c"])
        rejected_rows = conn.execute(
            "SELECT lang_group, status_reason, COUNT(*) AS c FROM repos "
            "WHERE status = 'rejected' AND status_reason NOT LIKE 'excluded_%' "
            "GROUP BY 1,2 ORDER BY 1,2"
        ).fetchall()
        screening_rejected: dict[str, dict[str, int]] = {}
        for row in rejected_rows:
            screening_rejected.setdefault(row["lang_group"], {})[row["status_reason"]] = int(row["c"])
        attempted_rows = conn.execute(
            "SELECT lang_group, COUNT(*) AS c FROM repos "
            "WHERE status = 'accepted' "
            "   OR (status = 'rejected' AND status_reason NOT LIKE 'excluded_%') "
            "   OR attempts > 0 GROUP BY 1 ORDER BY 1"
        ).fetchall()
        attempted_by_lang = {row["lang_group"]: int(row["c"]) for row in attempted_rows}
        clone_rows = conn.execute(
            "SELECT id, full_name, lang_group, cohort, attempts, next_attempt_at, last_error "
            "FROM repos WHERE status = 'candidate' AND attempts > 0 ORDER BY id"
        ).fetchall()
        clone_failed = [dict(row) for row in clone_rows]
        api_current = int(conn.execute("SELECT COUNT(*) FROM api_usage").fetchone()[0])
        new_runs = conn.execute(
            "SELECT id, params_json, stats_json, started_at FROM analysis_runs "
            "WHERE command = 'screen' AND started_at >= ? ORDER BY id",
            (f"{args.date}T00:00:00Z",),
        ).fetchall()
        new_screen_runs = []
        for row in new_runs:
            stats = json.loads(row["stats_json"] or "{}")
            new_screen_runs.append({
                "id": int(row["id"]),
                "started_at": row["started_at"],
                "params": json.loads(row["params_json"] or "{}"),
                "processed": int(stats.get("processed", 0)),
            })
        base = None
        if args.base_summary:
            base_payload = json.loads(Path(args.base_summary).read_text(encoding="utf-8"))
            base_screen = base_payload.get("screen", {})
            base = {
                "source": args.base_summary,
                "discovered_total": int(base_payload.get("discovered_total", 0)),
                "processed": int(sum(int(v.get("processed", 0)) for v in base_screen.values())),
                "accepted": int(sum(int(v.get("screened_accepted", 0)) for v in base_screen.values())),
                "screening_rejected": int(sum(
                    int(value) for stats in base_screen.values()
                    for key, value in stats.items() if key.startswith("rejected_")
                )),
                "clone_failed": int(sum(
                    int(v.get("clone_failed_retried", 0)) for v in base_screen.values()
                )),
                "api_requests": int(sum(
                    int(req.get("c", 0)) for req in base_payload.get("api_requests", [])
                )),
            }
        selection = None
        if args.manifest:
            manifest_payload = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
            select_row = conn.execute(
                "SELECT stats_json FROM analysis_runs WHERE command = 'select' "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()
            select_run_stats = (
                json.loads(select_row["stats_json"] or "{}") if select_row else {}
            )
            selection = {
                "manifest": args.manifest,
                "selected_count": manifest_payload.get("selected_count"),
                "target_by_lang": manifest_payload.get("target_by_lang"),
                "min_cell_repos": manifest_payload.get("min_cell_repos"),
                "rule_version": manifest_payload.get("rule_version"),
                "selection_stats": manifest_payload.get("selection_stats"),
                "run_stats": select_run_stats,
            }
        base_accepted_present = None
        base_manifest_total = None
        if args.base_manifest:
            base_manifest = json.loads(Path(args.base_manifest).read_text(encoding="utf-8"))
            base_ids = [str(item["id"]) for item in base_manifest.get("repos", [])]
            base_manifest_total = len(base_ids)
            present = set()
            for chunk_start in range(0, len(base_ids), 500):
                chunk = base_ids[chunk_start:chunk_start + 500]
                placeholders = ",".join("?" for _ in chunk)
                present.update(str(row["id"]) for row in conn.execute(
                    f"SELECT id FROM repos WHERE status = 'accepted' AND id IN ({placeholders})",
                    chunk,
                ))
            base_accepted_present = len(present)
        accepted_total = sum(
            values.get("accepted", 0) for values in status_counts.values()
        )
        if accepted_block is not None and accepted_block["total"] != accepted_total:
            raise wra.AnalysisError(
                f"accepted CSV rows {accepted_block['total']} != DB accepted {accepted_total}"
            )
        attempted_total = sum(attempted_by_lang.values())
        rejected_total = sum(sum(v.values()) for v in screening_rejected.values())
        screening_rejected_total_by_lang = {
            lang: sum(reasons.values()) for lang, reasons in screening_rejected.items()
        }
        incremental = None
        if base is not None:
            incremental = {
                "attempted_new_unique": attempted_total - base["processed"],
                "processed_calls": int(sum(item["processed"] for item in new_screen_runs)),
                "accepted": accepted_total - base["accepted"],
                "screening_rejected": rejected_total - base["screening_rejected"],
                "clone_failed_new": len(clone_failed) - base["clone_failed"],
                "api_requests": api_current - base["api_requests"],
            }
        return {
            "catalog_db": args.catalog_db,
            "status_counts": dict(sorted(status_counts.items())),
            "accepted_total": accepted_total,
            "accepted_by_lang": {
                lang: values.get("accepted", 0)
                for lang, values in sorted(status_counts.items())
            },
            "attempted_total": attempted_total,
            "attempted_by_lang": dict(sorted(attempted_by_lang.items())),
            "screening_rejected_total": rejected_total,
            "screening_rejected_by_lang": dict(sorted(screening_rejected_total_by_lang.items())),
            "screening_rejected_by_lang_reason": {
                lang: dict(sorted(reasons.items()))
                for lang, reasons in sorted(screening_rejected.items())
            },
            "clone_failed_candidates": clone_failed,
            "clone_failed_by_lang": {
                lang: sum(1 for item in clone_failed if item["lang_group"] == lang)
                for lang in ("go", "java")
            },
            "new_screen_runs": new_screen_runs,
            "base": base,
            "incremental": incremental,
            "base_accepted_present": base_accepted_present,
            "base_manifest_total": base_manifest_total,
            "selection": selection,
            "api_usage": {
                "current_rows": api_current,
                "base_requests": base["api_requests"] if base is not None else None,
                "new_requests": (
                    api_current - base["api_requests"] if base is not None else None
                ),
            },
        }
    finally:
        conn.close()


def _role_block(source_export: str | None,
                accepted_rows: list[dict[str, str]] | None,
                canonical_rows: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    if not source_export:
        return None
    lang_by_repo: dict[str, str] = {}
    if accepted_rows is not None:
        for row in accepted_rows:
            lang_by_repo[str(row["id"])] = row["lang_group"]
    else:
        for row in canonical_rows:
            lang_by_repo[str(row["repo_id"])] = row["lang_group"]
    export_path = Path(source_export)
    with export_path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        required = ("repo_id", "attribution_role", "added_own_lines",
                    "new_gross_swallowed", "new_gross_deep_if", "scc_new")
        if reader.fieldnames is None or any(col not in reader.fieldnames for col in required):
            raise wra.AnalysisError(f"{source_export}: missing required export columns")
        grouped: dict[str, dict[str, dict[str, Any]]] = {}
        sample_rows = 0
        for row in reader:
            sample_rows += 1
            repo_id = str(row["repo_id"])
            if repo_id not in lang_by_repo:
                raise wra.AnalysisError(f"{source_export}: repo {repo_id} not in accepted set")
            lang = lang_by_repo[repo_id]
            role = row["attribution_role"]
            bucket = grouped.setdefault(lang, {}).setdefault(role, {
                "rows": 0, "repos": set(), "added_own_lines": 0,
                "new_gross_swallowed": 0, "new_gross_deep_if": 0, "scc_new": 0,
            })
            bucket["rows"] += 1
            bucket["repos"].add(repo_id)
            bucket["added_own_lines"] += _int(float(row["added_own_lines"]))
            bucket["new_gross_swallowed"] += _int(float(row["new_gross_swallowed"]))
            bucket["new_gross_deep_if"] += _int(float(row["new_gross_deep_if"]))
            bucket["scc_new"] += _int(float(row["scc_new"]))
    output: dict[str, Any] = {"source_export": source_export, "sample_rows": sample_rows,
                              "by_lang": {}}
    for lang in LANGUAGES:
        output["by_lang"][lang] = {}
        for role in ("direct_agent", "inferred_agent", "human_proxy"):
            bucket = grouped.get(lang, {}).get(role)
            if bucket is None:
                output["by_lang"][lang][role] = {
                    "rows": 0, "repos": 0, "added_own_lines": 0,
                    "new_gross_swallowed": 0, "new_gross_deep_if": 0, "scc_new": 0,
                }
            else:
                output["by_lang"][lang][role] = {
                    "rows": bucket["rows"],
                    "repos": len(bucket["repos"]),
                    "added_own_lines": bucket["added_own_lines"],
                    "new_gross_swallowed": bucket["new_gross_swallowed"],
                    "new_gross_deep_if": bucket["new_gross_deep_if"],
                    "scc_new": bucket["scc_new"],
                }
    return output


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
    base_copy_bytes = breakdown.get("tmp/wave4_021")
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
        "base_copy_bytes": base_copy_bytes,
        "delta_bytes": (
            raw_bytes - base_copy_bytes if base_copy_bytes is not None else None
        ),
    }


def _analyze_dataset(rows: Sequence[dict[str, Any]], *, gaps: dict[str, float],
                     boot: int, placebo_replicates: int, seed: int,
                     placebo_seed: int, workers: int) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for lang in ("go", "java", "all"):
        subset = list(rows) if lang == "all" else [
            row for row in rows if row["lang_group"] == lang
        ]
        gap = gaps[lang]
        common = wra.analyze_fe_common(
            subset, gap=gap, boot=boot, seed=seed, workers=workers,
        )
        if common.get("available"):
            common["gap"] = gap
        mundlak_common = wra.analyze_mundlak_common(
            subset, gap=gap, boot=boot, seed=seed, workers=workers,
        )
        kinds: dict[str, Any] = {}
        mundlak_kinds: dict[str, Any] = {}
        observed: dict[str, float | None] = {
            "common_rr": common.get("rr") if common.get("available") else None,
        }
        for kind in KIND_MODEL:
            kinds[kind] = wra.analyze_fe_kind(
                subset, kind, boot=boot, seed=seed, workers=workers,
                kinds=KIND_MODEL, sparse_kinds=KINDS,
            )
            mundlak_kinds[kind] = wra.analyze_mundlak_kind(
                subset, kind, boot=boot, seed=seed, workers=workers,
                kinds=KIND_MODEL, sparse_kinds=KINDS,
            )
            if kinds[kind].get("available"):
                observed[f"kind_{kind}_rr"] = kinds[kind]["rr"]
        placebo = wra.analyze_placebo(
            subset, gap=gap, observed=observed,
            replicates=placebo_replicates, seed=placebo_seed, workers=workers,
            kinds=KIND_MODEL,
        )
        output[lang] = {
            "gap": gap,
            "common": common,
            "mundlak_common": mundlak_common,
            "kinds": kinds,
            "mundlak_kinds": mundlak_kinds,
            "placebo": placebo,
        }
    return output


def compute_summary(args: argparse.Namespace) -> dict[str, Any]:
    canonical = Path(args.canonical)
    counts_path = Path(args.edited_counts)
    edition = getattr(args, "edition", "023")

    def _disp(raw: str | None) -> str | None:
        if raw is None:
            return None
        path = Path(raw)
        return str(path.resolve()) if edition == "023" else path.as_posix()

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
    counts = wra.load_edited_counts(counts_path)
    adjusted = wra.subtract_edited_in_place(rows, counts)
    model_primary = ma.model_sample(rows)
    model_without = ma.model_sample(adjusted)
    by_lang_info: dict[str, Any] = {}
    for lang in LANGUAGES:
        subset = [row for row in rows if row["lang_group"] == lang]
        subset_model = [row for row in model_primary if row["lang_group"] == lang]
        by_lang_info[lang] = {
            "direct_rows": len(subset),
            "direct_repos": len({str(row["repo_id"]) for row in subset}),
            "model_rows": len(subset_model),
            "model_repos": len({str(row["repo_id"]) for row in subset_model}),
        }
    rows_by_repo: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        rows_by_repo.setdefault(str(row["repo_id"]), []).append(row)
    model_repo_ids = {str(row["repo_id"]) for row in model_primary}
    only_zero_repos = []
    for repo_id in sorted(set(rows_by_repo) - model_repo_ids, key=int):
        subset = rows_by_repo[repo_id]
        only_zero_repos.append({
            "repo_id": int(repo_id),
            "full_name": subset[0]["full_name"],
            "lang_group": subset[0]["lang_group"],
            "rows": len(subset),
        })
    if [(r["repo_id"], r["sha"]) for r in model_primary] != [
        (r["repo_id"], r["sha"]) for r in model_without
    ]:
        raise wra.AnalysisError("model sample keys changed after edited adjustment")
    gaps = {}
    q1s = {}
    q3s = {}
    for lang in ("go", "java", "all"):
        subset = model_primary if lang == "all" else [
            row for row in model_primary if row["lang_group"] == lang
        ]
        q1, q3 = fm.quartiles(fm.common_exposure(subset))
        q1s[lang] = q1
        q3s[lang] = q3
        gaps[lang] = q3 - q1
    primary = _analyze_dataset(
        model_primary, gaps=gaps, boot=args.boot,
        placebo_replicates=args.placebo_replicates,
        seed=args.seed, placebo_seed=args.placebo_seed, workers=args.workers,
    )
    without = _analyze_dataset(
        model_without, gaps=gaps, boot=args.boot,
        placebo_replicates=args.placebo_replicates,
        seed=args.seed, placebo_seed=args.placebo_seed, workers=args.workers,
    )
    for kind in KIND_MODEL:
        for sensitivity, block in (("primary", primary), ("without_edited", without)):
            for lang in ("go", "java", "all"):
                entry = block[lang]["kinds"][kind]
                if entry.get("available"):
                    pvals = {k: None for k in KINDS}
                    pvals[kind] = entry.get("bootstrap_p_direction")
                    entry["p_holm"] = ma.holm_adjust(pvals, m=len(KINDS)).get(kind)
    # Per-language edited counts for model rows only.
    model_keys = {(str(row["repo_id"]), str(row["sha"])) for row in model_primary}
    counts_model = {key: value for key, value in counts.items() if key in model_keys}
    edited = _edited_block(rows, counts)
    edited_model_rows = []
    for lang in ("go", "java", "all"):
        subset = model_primary if lang == "all" else [
            row for row in model_primary if row["lang_group"] == lang
        ]
        for kind in ("swallowed_error", "deep_if"):
            new_total = sum(
                counts_model[(str(row["repo_id"]), str(row["sha"]))][f"new_{kind}"]
                for row in subset
            )
            edited_count = sum(
                counts_model[(str(row["repo_id"]), str(row["sha"]))][f"edited_{kind}"]
                for row in subset
            )
            repos = len({
                row["repo_id"] for row in subset
                if counts_model[(str(row["repo_id"]), str(row["sha"]))][f"edited_{kind}"] > 0
            })
            edited_model_rows.append({
                "lang": lang, "kind": kind,
                "new_occurrences": new_total,
                "edited_in_place": edited_count,
                "share": (edited_count / new_total) if new_total else None,
                "repos": repos,
            })
    edited["model_rows"] = edited_model_rows
    validation = None
    if args.source_export:
        validation = _validation(rows, Path(args.source_export))
        if not validation["ok"]:
            raise wra.AnalysisError(f"canonical export validation failed: {validation}")
    base_validation = None
    if getattr(args, "base_export", None):
        base_ids: set[str] = set()
        with Path(args.base_export).open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                if row["attribution_role"] == "direct_agent":
                    base_ids.add(str(row["repo_id"]))
        base_validation = _validation(
            rows, Path(args.base_export), repo_ids=base_ids,
            require_source_keys_present=True,
        )
        if not base_validation["ok"]:
            raise wra.AnalysisError(
                f"base canonical export validation failed: {base_validation}"
            )
    accepted_rows = None
    if getattr(args, "accepted_candidates", None):
        accepted_rows = _read_accepted_rows(Path(args.accepted_candidates))
    accepted_block = _accepted_block(
        rows, getattr(args, "accepted_candidates", None), accepted_rows,
    )
    screening = _screening_block(args, accepted_block)
    role_descriptive = None
    if edition != "023":
        role_descriptive = _role_block(args.source_export, accepted_rows, rows)
    disk = _disk_block(args) if edition != "023" else None
    sha_after = _sha256(canonical)
    if sha_after != sha_before:
        raise wra.AnalysisError(
            f"canonical export changed during run: {sha_before} -> {sha_after}"
        )
    rebuild = None
    if args.rebuild_canonical:
        rebuild_path = Path(args.rebuild_canonical)
        rebuild_sha = _sha256(rebuild_path)
        rebuild = {
            "path": _disp(args.rebuild_canonical),
            "sha256": rebuild_sha,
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
    discovery = None
    if args.discovery_summary:
        discovery = json.loads(Path(args.discovery_summary).read_text(encoding="utf-8"))
    return {
        "date": args.date,
        "meta": {
            "edition": edition,
            "title": getattr(args, "report_title", None),
            "edition_tag": getattr(args, "edition_tag", "#023"),
            "workdir": getattr(args, "workdir", None),
            "source_label": getattr(args, "source_label", "#021"),
        },
        "paths": {
            "canonical": _disp(args.canonical),
            "edited_counts": _disp(args.edited_counts),
            "source_export": (
                _disp(args.source_export) if args.source_export else None
            ),
            "rebuild_canonical": _disp(args.rebuild_canonical),
            "parser_check_json": _disp(args.parser_check_json),
            "verification_json": _disp(args.verification_json),
            "catalog_db": _disp(getattr(args, "catalog_db", None)),
            "accepted_candidates": _disp(getattr(args, "accepted_candidates", None)),
            "base_summary": _disp(getattr(args, "base_summary", None)),
            "base_export": _disp(getattr(args, "base_export", None)),
            "base_manifest": _disp(getattr(args, "base_manifest", None)),
            "manifest": _disp(getattr(args, "manifest", None)),
            "config": _disp(getattr(args, "config", None)),
            "project_root": getattr(args, "project_root", None),
            "summary_json": _disp(getattr(args, "summary_json", None)),
            "models_csv": _disp(getattr(args, "models_csv", None)),
            "sparse_csv": _disp(getattr(args, "sparse_csv", None)),
            "out_md": _disp(getattr(args, "out_md", None)),
        },
        "inputs": {
            "canonical": _disp(args.canonical),
            "canonical_sha256_before": sha_before,
            "canonical_sha256_after": sha_after,
            "edited_counts": _disp(args.edited_counts),
            "edited_counts_sha256": _sha256(counts_path),
            "rows_total": len(rows),
            "repos_total": len({row["repo_id"] for row in rows}),
            "rows_touched_loc_zero": len(rows) - len(model_primary),
            "model_rows": len(model_primary),
            "model_repos": len({row["repo_id"] for row in model_primary}),
            "by_lang": by_lang_info,
            "only_touched_loc_zero_repos": only_zero_repos,
            "validation": validation,
            "base_validation": base_validation,
            "rebuild": rebuild,
            "parser_check_summary": (
                parser_check["summary"] if parser_check else None
            ),
            "verification_json": (
                _disp(args.verification_json) if verification else None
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
        "sample": _sample_block(rows),
        "edited_in_place": edited,
        "sparse": _sparse_block(model_primary),
        "models": {
            "primary": primary,
            "without_edited": without,
        },
        "discovery_descriptive": (
            {
                lang: {
                    role: discovery["by_lang"][lang]["by_role"][role]
                    for role in ("direct_agent", "inferred_agent", "human_proxy")
                }
                for lang in LANGUAGES
            } if discovery else None
        ),
        "accepted": accepted_block,
        "screening": screening,
        "role_descriptive": role_descriptive,
        "disk": disk,
        "verification": (
            verification["models"] if verification else None
        ),
        "parser_check": parser_check,
    }


def _model_csv_rows(summary: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for sensitivity in ("primary", "without_edited"):
        for lang in ("go", "java", "all"):
            block = summary["models"][sensitivity][lang]
            common = block["common"]
            placebo_common = (block.get("placebo") or {}).get("common_rr", {})
            if common.get("available"):
                rows.append({
                    "sensitivity": sensitivity, "lang": lang,
                    "section": "common_fe", "estimate": "RR_общ",
                    "beta": common.get("beta"), "rr": common.get("rr"),
                    "ci_lo": (common.get("ci") or {}).get("lo"),
                    "ci_hi": (common.get("ci") or {}).get("hi"),
                    "verdict": common.get("verdict"),
                    "events": common.get("events"), "n_obs": common.get("n_obs"),
                    "n_repos": common.get("n_repos"),
                    "effective_repos": common.get("effective_repos"),
                    "bootstrap_failures": (common.get("bootstrap") or {}).get("failures"),
                    "placebo_median": placebo_common.get("median"),
                    "placebo_lo": placebo_common.get("lo"),
                    "placebo_hi": placebo_common.get("hi"),
                    "placebo_passed": placebo_common.get("passed"),
                    "note": "",
                })
            else:
                rows.append({
                    "sensitivity": sensitivity, "lang": lang,
                    "section": "common_fe", "estimate": "RR_общ",
                    "note": common.get("error", "unavailable"),
                })
            mundlak = block["mundlak_common"]
            if mundlak.get("available"):
                rows.append({
                    "sensitivity": sensitivity, "lang": lang,
                    "section": "common_mundlak_within", "estimate": "RR_внутри",
                    "beta": mundlak.get("beta_within"),
                    "rr": mundlak.get("rr_within"),
                    "ci_lo": (mundlak.get("ci_within") or {}).get("lo"),
                    "ci_hi": (mundlak.get("ci_within") or {}).get("hi"),
                    "verdict": mundlak.get("verdict_within"),
                    "events": mundlak.get("events"), "n_obs": mundlak.get("n_obs"),
                    "n_repos": mundlak.get("n_repos"),
                    "bootstrap_failures": (mundlak.get("bootstrap") or {}).get("failures"),
                    "note": f"theta={_fnum(mundlak.get('theta'), 3)}",
                })
                rows.append({
                    "sensitivity": sensitivity, "lang": lang,
                    "section": "common_mundlak_between", "estimate": "RR_между",
                    "beta": mundlak.get("beta_between"),
                    "rr": mundlak.get("rr_between"),
                    "ci_lo": (mundlak.get("ci_between") or {}).get("lo"),
                    "ci_hi": (mundlak.get("ci_between") or {}).get("hi"),
                    "verdict": mundlak.get("verdict_between"),
                    "events": mundlak.get("events"), "n_obs": mundlak.get("n_obs"),
                    "n_repos": mundlak.get("n_repos"),
                    "bootstrap_failures": (mundlak.get("bootstrap") or {}).get("failures"),
                    "note": f"theta={_fnum(mundlak.get('theta'), 3)}",
                })
            for kind in KIND_MODEL:
                entry = block["kinds"][kind]
                placebo_kind = (block.get("placebo") or {}).get(f"kind_{kind}_rr", {})
                if entry.get("sparse_outcome"):
                    rows.append({
                        "sensitivity": sensitivity, "lang": lang,
                        "section": f"kind_{kind}", "estimate": "sparse_outcome",
                        "events": entry["sparse"]["total_events"],
                        "n_repos": entry["sparse"]["event_repos"],
                        "note": "outcome sparse: <20 events or <10 repos",
                    })
                elif not entry.get("available"):
                    rows.append({
                        "sensitivity": sensitivity, "lang": lang,
                        "section": f"kind_{kind}", "estimate": "unavailable",
                        "note": entry.get("error", ""),
                    })
                else:
                    edition = (summary.get("meta") or {}).get("edition", "023")
                    if edition == "024":
                        sparse_cells = _sparse_cell_names(entry)
                        note = (
                            f"two_kind_model; p_dir={_fnum(entry.get('bootstrap_p_direction'), 3)}; "
                            f"p_holm={_fnum(entry.get('p_holm'), 3)}; "
                            f"verdict_eligible={entry.get('verdict_eligible')}; "
                            f"sparse_cells={','.join(sparse_cells) if sparse_cells else 'none'}"
                        )
                    else:
                        note = (
                            f"two_kind_model; p_dir={_fnum(entry.get('bootstrap_p_direction'), 3)}; "
                            f"p_holm={_fnum(entry.get('p_holm'), 3)}; "
                            f"verdict_eligible={entry.get('verdict_eligible')}; "
                            "dep_cycle cell sparse"
                        )
                    rows.append({
                        "sensitivity": sensitivity, "lang": lang,
                        "section": f"kind_{kind}", "estimate": f"RR_{kind}",
                        "beta": entry.get("delta"), "rr": entry.get("rr"),
                        "ci_lo": (entry.get("ci") or {}).get("lo"),
                        "ci_hi": (entry.get("ci") or {}).get("hi"),
                        "verdict": entry.get("verdict"),
                        "events": entry.get("events"), "n_obs": entry.get("n_obs"),
                        "n_repos": entry.get("n_repos"),
                        "effective_repos": entry.get("effective_repos"),
                        "bootstrap_failures": (entry.get("bootstrap") or {}).get("failures"),
                        "placebo_median": placebo_kind.get("median"),
                        "placebo_lo": placebo_kind.get("lo"),
                        "placebo_hi": placebo_kind.get("hi"),
                        "placebo_passed": placebo_kind.get("passed"),
                        "note": note,
                    })
                mundlak_kind = block["mundlak_kinds"][kind]
                if mundlak_kind.get("available"):
                    rows.append({
                        "sensitivity": sensitivity, "lang": lang,
                        "section": f"mundlak_{kind}_within", "estimate": "RR_внутри",
                        "beta": mundlak_kind.get("delta_within"),
                        "rr": mundlak_kind.get("rr_within"),
                        "ci_lo": (mundlak_kind.get("ci_within") or {}).get("lo"),
                        "ci_hi": (mundlak_kind.get("ci_within") or {}).get("hi"),
                        "verdict": mundlak_kind.get("verdict_within"),
                        "events": mundlak_kind.get("events"),
                        "n_obs": mundlak_kind.get("n_obs"),
                        "n_repos": mundlak_kind.get("n_repos"),
                        "bootstrap_failures": (mundlak_kind.get("bootstrap") or {}).get("failures"),
                        "note": f"theta={_fnum(mundlak_kind.get('theta'), 3)}",
                    })
                    rows.append({
                        "sensitivity": sensitivity, "lang": lang,
                        "section": f"mundlak_{kind}_between", "estimate": "RR_между",
                        "beta": mundlak_kind.get("delta_between"),
                        "rr": mundlak_kind.get("rr_between"),
                        "ci_lo": (mundlak_kind.get("ci_between") or {}).get("lo"),
                        "ci_hi": (mundlak_kind.get("ci_between") or {}).get("hi"),
                        "verdict": mundlak_kind.get("verdict_between"),
                        "events": mundlak_kind.get("events"),
                        "n_obs": mundlak_kind.get("n_obs"),
                        "n_repos": mundlak_kind.get("n_repos"),
                        "bootstrap_failures": (mundlak_kind.get("bootstrap") or {}).get("failures"),
                        "note": f"theta={_fnum(mundlak_kind.get('theta'), 3)}",
                    })
            if (summary.get("meta") or {}).get("edition") == "024":
                sparse_dep = summary["sparse"][lang]["dep_cycle"]
                rows.append({
                    "sensitivity": sensitivity, "lang": lang,
                    "section": "kind_dep_cycle", "estimate": "sparse_outcome",
                    "events": sparse_dep["total_events"],
                    "n_repos": sparse_dep["event_repos"],
                    "note": "dep_cycle outcome sparse: <20 events or <10 repos",
                })
    return rows


def _sparse_csv_rows(summary: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for lang in ("go", "java", "all"):
        for kind in KINDS:
            sparse = summary["sparse"][lang][kind]
            for context, cell in sparse["cells"].items():
                rows.append({
                    "lang": lang, "outcome_kind": kind,
                    "total_events": sparse["total_events"],
                    "event_repos": sparse["event_repos"],
                    "outcome_sparse": sparse["sparse"],
                    "context_kind": context,
                    "events_in_exposed": cell["events_in_exposed"],
                    "repos_in_exposed": cell["repos_in_exposed"],
                    "cell_sparse": cell["sparse"],
                })
    return rows


def _write_csv(path: Path, columns: Sequence[str], rows: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(columns))
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row.get(column) for column in columns})


def _render_sample_table(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| Язык | Строк direct | Репоз. | Строк в модели | Репоз. в модели | `touched_loc=0` | Своих строк |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for lang in ("go", "java", "all"):
        item = summary["sample"][lang]
        lines.append(
            f"| {lang} | {item['rows']} | {item['repos']} | {item['model_rows']} | "
            f"{item['model_repos']} | {item['touched_loc_zero']} | {item['added_own_lines']} |"
        )
    return lines


def _render_outcomes_table(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| Язык | `new_gross` swallowed | `new_gross` deep_if | `scc_new` | "
        "`removed` swallowed | `removed` deep_if | `touched_existing` swallowed | "
        "`touched_existing` deep_if |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for lang in ("go", "java", "all"):
        outcomes = summary["sample"][lang]["outcomes"]
        def cell(column: str) -> str:
            entry = outcomes[column]
            return f"{entry['events']} / {entry['repos']} репоз."
        lines.append(
            f"| {lang} | {cell('new_gross_swallowed_error')} | "
            f"{cell('new_gross_deep_if')} | {cell('new_gross_dep_cycle')} | "
            f"{cell('removed_swallowed_error')} | {cell('removed_deep_if')} | "
            f"{cell('touched_existing_swallowed_error')} | "
            f"{cell('touched_existing_deep_if')} |"
        )
    return lines


def _render_editorial_table(entries: Sequence[dict[str, Any]], *, title: str) -> list[str]:
    lines = [
        f"| {title} | Вид | Новых вхождений | `edited_in_place` | Доля | Репозиториев |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for entry in entries:
        share = entry["share"] * 100 if entry["share"] is not None else None
        lines.append(
            f"| {entry['lang']} | `{entry['kind']}` | {entry['new_occurrences']} | "
            f"{entry['edited_in_place']} | {_fnum(share, 1)}% | {entry['repos']} |"
        )
    return lines


def _render_sparse_table(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| Язык | Исход A | Событий | Репоз. | Sparse исход | Клетка B→A: событий / репоз. | Sparse клетки |",
        "|---|---|---:|---:|---|---|---|",
    ]
    for lang in ("go", "java", "all"):
        for kind in KINDS:
            sparse = summary["sparse"][lang][kind]
            cells = "; ".join(
                f"`{context}` {cell['events_in_exposed']} / {cell['repos_in_exposed']}"
                for context, cell in sparse["cells"].items()
            )
            sparse_cells = [
                context for context, cell in sparse["cells"].items() if cell["sparse"]
            ]
            lines.append(
                f"| {lang} | `{kind}` | {sparse['total_events']} | "
                f"{sparse['event_repos']} | "
                f"{'да' if sparse['sparse'] else 'нет'} | {cells} | "
                f"{', '.join(f'`{c}`' for c in sparse_cells) if sparse_cells else 'нет'} |"
            )
    return lines


def _render_common_models(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| Срез | Язык | n | Репоз. | Эффективных репоз. | Событий | Q1(D) | Q3(D) | Q3−Q1 | "
        "β_D | RR [95% ДИ] | Вердикт | Неудач бутстрепа | Плацебо: медиана [95% интервал], проходит |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|---|",
    ]
    for label, sensitivity in (("основная", "primary"), ("без правок на месте", "without_edited")):
        for lang in ("go", "java", "all"):
            block = summary["models"][sensitivity][lang]
            c = block["common"]
            if not c.get("available"):
                lines.append(
                    f"| {label} | {lang} | — | — | — | — | — | — | — | — | "
                    f"недоступно: {c.get('error', '—')} | — | — | — |"
                )
                continue
            placebo = (block.get("placebo") or {}).get("common_rr", {})
            q1 = summary["settings"]["q1"][lang]
            q3 = summary["settings"]["q3"][lang]
            lines.append(
                f"| {label} | {lang} | {c['n_obs']} | {c['n_repos']} | "
                f"{c.get('effective_repos')} | {c['events']} | "
                f"{_fnum(q1, 3)} | {_fnum(q3, 3)} | "
                f"{_fnum(block['gap'], 3)} | {_fnum(c.get('beta'), 3)} | "
                f"{_fnum(c.get('rr'))} {_ci_text(c.get('ci'))} | "
                f"{_verdict(c.get('verdict'))} | "
                f"{(c.get('bootstrap') or {}).get('failures', '—')} | "
                f"{_placebo_text(placebo)} |"
            )
    return lines


def _render_mundlak_common(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| Срез | Язык | β внутри | RR_внутри [95% ДИ] | Вердикт | β между | RR_между [95% ДИ] | Вердикт | θ | Неудач |",
        "|---|---|---:|---|---:|---:|---|---:|---:|---:|",
    ]
    for label, sensitivity in (("основная", "primary"), ("без правок на месте", "without_edited")):
        for lang in ("go", "java", "all"):
            m = summary["models"][sensitivity][lang]["mundlak_common"]
            if not m.get("available"):
                lines.append(
                    f"| {label} | {lang} | — | недоступно: {m.get('error', '—')} | — | — | — | — | — | — |"
                )
                continue
            lines.append(
                f"| {label} | {lang} | {_fnum(m.get('beta_within'), 3)} | "
                f"{_fnum(m.get('rr_within'))} {_ci_text(m.get('ci_within'))} | "
                f"{_verdict(m.get('verdict_within'))} | {_fnum(m.get('beta_between'), 3)} | "
                f"{_fnum(m.get('rr_between'))} {_ci_text(m.get('ci_between'))} | "
                f"{_verdict(m.get('verdict_between'))} | {_fnum(m.get('theta'))} | "
                f"{(m.get('bootstrap') or {}).get('failures', '—')} |"
            )
    return lines


def _render_kind_section(summary: dict[str, Any]) -> list[str]:
    lines = ["### Видовая часть (двухвидовая модель `swallowed_error` + `deep_if`; `dep_cycle` не входит)", ""]
    lines.append(
        "По правилу #004/#018 `swallowed_error` sparse как исход: 53 события из 9 "
        "репозиториев (<10 репозиториев), Go 33/4, Java 20/5; модель не оценивается, "
        "публикуются счётчики. `dep_cycle`: Go не строится (#020), Java `scc_new=0` "
        "в `direct_agent` (density>0 только у 1 строки), sparse. Единственная "
        "оцениваемая видовая оценка — `deep_if` в объединённом срезе (71 событие, "
        "13 репозиториев с событиями), и она описательная: клетка `dep_cycle→deep_if` "
        "sparse (0 событий), поэтому по трёхвидовому правилу вердикт не присваивается; "
        "кроме того, плацебо не проходит."
    )
    lines.append("")
    lines.append(
        "| Срез | Язык | Вид A | Событий | β→A swallowed | β→A deep_if | Δ_A | "
        "RR_A [95% ДИ] | p напр. | p Holm | Вердикт | Клетки sparse | Плацебо: медиана [95% интервал], проходит |"
    )
    lines.append("|---|---|---|---:|---:|---:|---:|---|---:|---:|---|---|---|")
    for label, sensitivity in (("основная", "primary"), ("без правок на месте", "without_edited")):
        for lang in ("go", "java", "all"):
            block = summary["models"][sensitivity][lang]
            for kind in KIND_MODEL:
                entry = block["kinds"][kind]
                if entry.get("sparse_outcome"):
                    sparse = entry["sparse"]
                    lines.append(
                        f"| {label} | {lang} | `{kind}` | {sparse['total_events']} | — | — | — | — | — | — | "
                        f"sparse: {sparse['event_repos']} репоз. | — | — |"
                    )
                elif not entry.get("available"):
                    lines.append(
                        f"| {label} | {lang} | `{kind}` | — | — | — | — | — | — | — | "
                        f"недоступно: {entry.get('error', '—')} | — | — |"
                    )
                else:
                    sparse_cells = [
                        context for context, cell in entry["sparse"]["cells"].items()
                        if cell["sparse"]
                    ]
                    placebo = (block.get("placebo") or {}).get(f"kind_{kind}_rr", {})
                    betas = entry.get("beta", {})
                    lines.append(
                        f"| {label} | {lang} | `{kind}` | {entry.get('events')} | "
                        f"{_fnum(betas.get('swallowed_error'), 3)} | "
                        f"{_fnum(betas.get('deep_if'), 3)} | {_fnum(entry.get('delta'), 3)} | "
                        f"{_fnum(entry.get('rr'))} {_ci_text(entry.get('ci'))} | "
                        f"{_fnum(entry.get('bootstrap_p_direction'), 3)} | "
                        f"{_fnum(entry.get('p_holm'), 3)} | "
                        f"{_verdict(entry.get('verdict'))} (eligible={entry.get('verdict_eligible')}) | "
                        f"{', '.join(f'`{c}`' for c in sparse_cells) if sparse_cells else 'нет'} | "
                        f"{_placebo_text(placebo)} |"
                    )
    lines.append("")
    lines.append("#### Мундлак для `deep_if` (двухвидовая модель, описательно)")
    lines.append("")
    lines.append(
        "| Срез | Язык | beta внутри swallowed | beta внутри deep_if | Δ внутри | RR внутри [95% ДИ] | "
        "beta между swallowed | beta между deep_if | Δ между | RR между [95% ДИ] | θ | Неудач |"
    )
    lines.append("|---|---|---:|---:|---:|---|---:|---:|---:|---|---:|---:|")
    for label, sensitivity in (("основная", "primary"), ("без правок на месте", "without_edited")):
        for lang in ("go", "java", "all"):
            m = summary["models"][sensitivity][lang]["mundlak_kinds"]["deep_if"]
            if not m.get("available"):
                lines.append(
                    f"| {label} | {lang} | — | — | — | недоступно | — | — | — | — | — | — |"
                )
                continue
            bw = m.get("beta_within", {})
            bb = m.get("beta_between", {})
            lines.append(
                f"| {label} | {lang} | {_fnum(bw.get('swallowed_error'), 3)} | "
                f"{_fnum(bw.get('deep_if'), 3)} | {_fnum(m.get('delta_within'), 3)} | "
                f"{_fnum(m.get('rr_within'))} {_ci_text(m.get('ci_within'))} | "
                f"{_fnum(bb.get('swallowed_error'), 3)} | {_fnum(bb.get('deep_if'), 3)} | "
                f"{_fnum(m.get('delta_between'), 3)} | "
                f"{_fnum(m.get('rr_between'))} {_ci_text(m.get('ci_between'))} | "
                f"{_fnum(m.get('theta'))} | "
                f"{(m.get('bootstrap') or {}).get('failures', '—')} |"
            )
    return lines


def _render_parser_check(summary: dict[str, Any]) -> list[str]:
    parser = summary.get("parser_check")
    if not parser:
        return ["Проверка парсера/`owncode` в этот прогон не передавалась.", ""]
    out = parser["summary"]
    lines = [
        f"Проверено {out['repos_checked']} из {out['accepted_repos']} принятых "
        f"репозиториев; сверка с `screen_bundle` #021: совпало "
        f"{out['repos_bundle_match']}/{out['repos_checked']} (расхождений "
        f"{len(out['mismatches'])}); ошибок: {len(out['repos_with_errors'])}; "
        f"пропавших blob-ов: {out['missing_blobs']}.",
        "",
        "| Язык | Репоз. | Своих файлов | Своих строк | parse_errors | syntactic_errors | swallowed | deep_if | циклы | внешние импорты | совпало с bundle |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for lang in LANGUAGES:
        item = out["by_lang"][lang]
        lines.append(
            f"| {lang} | {item['repos']} | {item['own_files']} | {item['own_loc']} | "
            f"{item['parse_errors']} | {item['syntactic_errors']} | "
            f"{item['swallowed_occurrences']} | {item['deep_if_occurrences']} | "
            f"{item['dep_cycle_cycles']} | {item['external_imports']} | "
            f"{item['bundle_match_repos']}/{item['repos']} |"
        )
    lines.append("")
    return lines


def _render_verification(summary: dict[str, Any]) -> list[str]:
    verification = summary.get("verification")
    if not verification:
        return ["Независимая сверка в этот прогон не передавалась.", ""]
    lines = [
        "| Срез | Язык | Основной RR [95% ДИ] (неудач) | Независимый RR [95% ДИ] (неудач, seed 20261220) | Точечное совпадение |",
        "|---|---|---|---|---|",
    ]
    labels = {
        "common": "общая часть",
        "deep_if": "`deep_if` (2 вида, описательно)",
    }
    sensitivity_labels = {
        "primary": "основная",
        "without_edited": "без правок на месте",
    }
    for sensitivity in ("primary", "without_edited"):
        for lang in ("all", "go", "java"):
            main = summary["models"][sensitivity][lang]
            verify = verification[sensitivity][lang]
            for key, label in labels.items():
                if key == "common":
                    entry = main["common"]
                    ci = entry.get("ci")
                    if not entry.get("available"):
                        continue
                    main_fail = (entry.get("bootstrap") or {}).get("failures")
                    main_text = f"{_fnum(entry.get('rr'))} {_ci_text(ci)} (неудач {main_fail})"
                else:
                    entry = main["kinds"].get("deep_if", {})
                    if not entry.get("available"):
                        continue
                    if lang != "all":
                        continue
                    ci = entry.get("ci")
                    main_fail = (entry.get("bootstrap") or {}).get("failures")
                    main_text = f"{_fnum(entry.get('rr'))} {_ci_text(ci)} (неудач {main_fail})"
                vci = verify["bootstrap"]["ci"].get(f"{key}_rr")
                vpoint = verify["point"].get(f"{key}_rr")
                vfail = verify["bootstrap"]["failures"]
                same = "да" if (
                    vpoint is not None and entry.get("rr") is not None
                    and abs(vpoint - entry["rr"]) < 1e-9
                ) else "—"
                lines.append(
                    f"| {sensitivity_labels[sensitivity]} | {lang} | {label}: {main_text} | "
                    f"{_fnum(vpoint)} {_ci_text(vci)} (неудач {vfail}) | {same} |"
                )
    lines.append("")
    return lines


def _render_commands(summary: dict[str, Any]) -> list[str]:
    settings = summary["settings"]
    inputs = summary["inputs"]
    lines = [
        "```bash",
        "cd /home/localadm/projects/arch-mimicry/tmp/worktrees/023",
        "PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python",
        "export PYTHONPATH=src",
        "# 1. Канонический экспорт Go/Java direct_agent из данных #021 (компактно в data/mimicry, summary в tmp)",
        "$PY scripts/wave1_canonical.py \\",
        "  --export /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/commit_samples.csv \\",
        "  --db /home/localadm/projects/arch-mimicry/tmp/wave4_021/catalog.sqlite \\",
        "  --cache /home/localadm/projects/arch-mimicry/tmp/wave4_021/cache/repos \\",
        "  --manifest data/discovery/go_java_2026-12-20/go_java_manifest.json \\",
        "  --repos /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/accepted_candidates.csv \\",
        "  --config configs/go_java.yaml --workers 8 \\",
        "  --out data/mimicry/go_java_2026-12-20_commit_samples_canonical.csv \\",
        "  --summary /home/localadm/projects/arch-mimicry/tmp/wave5_023/canonical_build_summary.json",
        "# 1b. Повторная сборка для детерминизма (сравнить sha256 с data/mimicry/...)",
        "$PY scripts/wave1_canonical.py \\",
        "  --export /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/commit_samples.csv \\",
        "  --db /home/localadm/projects/arch-mimicry/tmp/wave4_021/catalog.sqlite \\",
        "  --cache /home/localadm/projects/arch-mimicry/tmp/wave4_021/cache/repos \\",
        "  --manifest data/discovery/go_java_2026-12-20/go_java_manifest.json \\",
        "  --repos /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/accepted_candidates.csv \\",
        "  --config configs/go_java.yaml --workers 8 \\",
        "  --out /home/localadm/projects/arch-mimicry/tmp/wave5_023/repeat_commit_samples_canonical.csv \\",
        "  --summary /home/localadm/projects/arch-mimicry/tmp/wave5_023/repeat_canonical_build_summary.json && \\",
        "  sha256sum data/mimicry/go_java_2026-12-20_commit_samples_canonical.csv \\",
        "  /home/localadm/projects/arch-mimicry/tmp/wave5_023/repeat_commit_samples_canonical.csv",
        "# 2. edited_in_place по правилу #018",
        "$PY scripts/edited_in_place.py \\",
        "  --canonical data/mimicry/go_java_2026-12-20_commit_samples_canonical.csv \\",
        "  --repos /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/accepted_candidates.csv \\",
        "  --cache /home/localadm/projects/arch-mimicry/tmp/wave4_021/cache/repos \\",
        "  --config configs/go_java.yaml \\",
        "  --out-dir /home/localadm/projects/arch-mimicry/tmp/wave5_023/edited_in_place \\",
        "  --out-counts data/mimicry/go_java_2026-12-20_edited_in_place.csv --workers 8",
        "# 3. Проверка парсера/owncode на 21 репозитории",
        "$PY scripts/go_java_parser_check.py \\",
        "  --db /home/localadm/projects/arch-mimicry/tmp/wave4_021/catalog.sqlite \\",
        "  --cache /home/localadm/projects/arch-mimicry/tmp/wave4_021/cache/repos \\",
        "  --repos /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/accepted_candidates.csv \\",
        "  --config configs/go_java.yaml --workers 4 \\",
        "  --out-json data/mimicry/go_java_2026-12-20_parser_check.json \\",
        "  --out-csv data/mimicry/go_java_2026-12-20_parser_check.csv",
        "# 4. Независимый пересчёт (системный python3 с numpy)",
        "python3 scripts/verify_go_java_mimicry.py \\",
        "  --canonical data/mimicry/go_java_2026-12-20_commit_samples_canonical.csv \\",
        "  --edited-counts data/mimicry/go_java_2026-12-20_edited_in_place.csv \\",
        "  --boot 1000 --seed 20261220 \\",
        "  --out-json data/mimicry/go_java_2026-12-20_verify.json",
        "# 5. Основной расчёт и отчёт",
        "$PY scripts/go_java_mimicry_report.py \\",
        "  --canonical data/mimicry/go_java_2026-12-20_commit_samples_canonical.csv \\",
        "  --edited-counts data/mimicry/go_java_2026-12-20_edited_in_place.csv \\",
        "  --rebuild-canonical /home/localadm/projects/arch-mimicry/tmp/wave5_023/repeat_commit_samples_canonical.csv \\",
        "  --source-export /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/commit_samples.csv \\",
        "  --parser-check-json data/mimicry/go_java_2026-12-20_parser_check.json \\",
        "  --verification-json data/mimicry/go_java_2026-12-20_verify.json \\",
        "  --discovery-summary data/discovery/go_java_2026-12-20/summary.json \\",
        f"  --date {summary['date']} --boot {settings['boot']} "
        f"--placebo-replicates {settings['placebo_replicates']} \\",
        f"  --seed {settings['seed']} --placebo-seed {settings['placebo_seed']} "
        f"--workers {settings['workers']} \\",
        f"  --expected-sha {inputs['canonical_sha256_before']} \\",
        f"  --expected-counts-sha {inputs['edited_counts_sha256']} \\",
        "  --summary-json data/mimicry/go_java_2026-12-20_summary.json \\",
        "  --models-csv data/mimicry/go_java_2026-12-20_models.csv \\",
        "  --sparse-csv data/mimicry/go_java_2026-12-20_sparse_cells.csv \\",
        "  --out-md reports/mimicry/go_java_mimicry_2026-12-20.md",
        "TMPDIR=/home/localadm/projects/arch-mimicry/tmp/023_pytest_tmp $PY -m pytest -q",
        "```",
    ]
    return lines


def _common_brief(entry: dict[str, Any]) -> str:
    if not entry.get("available"):
        return f"недоступно: {entry.get('error', '—')}"
    stats = (
        f"n={entry.get('n_obs')}, репозиториев {entry.get('n_repos')}, "
        f"событий {entry.get('events')}"
    )
    ci = entry.get("ci")
    if ci and "lo" in ci and "hi" in ci:
        return (
            f"RR {_fnum(entry.get('rr'))} {_ci_text(ci)} "
            f"({_verdict(entry.get('verdict'))}; {stats})"
        )
    failures = (entry.get("bootstrap") or {}).get("failures")
    replicates = (entry.get("bootstrap") or {}).get("replicates")
    return (
        f"RR {_fnum(entry.get('rr'))}, ДИ недействителен "
        f"(неудач {failures}/{replicates} > 2,5 %), вердикт — ({stats})"
    )


def render_report(summary: dict[str, Any]) -> str:
    inputs = summary["inputs"]
    validation = inputs.get("validation") or {}
    lines: list[str] = []
    lines.append(
        "**Противоречие постановки и данных.** Принято 21 репозиторий, но строки "
        "`direct_agent` в выборке есть только у 18 из них (11 Go, 7 Java); у "
        "`Chat2AnyLLM/code-agent-manager` (11 строк: 6 `human_proxy`, 5 "
        "`inferred_agent`), `MLG-SERBUR/matrix-robobot` (20 `human_proxy` и 20 "
        "`inferred_agent`) и `ratek-20/factorial-mcp-server` (20 `human_proxy`) "
        "строк `direct_agent` "
        "в выборке нет. "
        f"В каноническом экспорте {inputs['rows_total']} строк `direct_agent` в "
        f"{inputs['repos_total']} репозиториях; после исключения {inputs['rows_touched_loc_zero']} "
        f"строк с `touched_loc=0` в модели {inputs['model_rows']} строк в "
        f"{inputs['model_repos']} репозиториях. У Go `dep_cycle` не строится (#020); "
        "у Java `dep_cycle` в `direct_agent` имеет 0 новых SCC (`scc_new=0`), "
        "`density_dep_cycle>0` только у 1 строки. Поэтому трёхвидовая модель неоценима: "
        "`swallowed_error` sparse как исход (53 события, 9 репозиториев), `dep_cycle` "
        "sparse (0 событий); видовые оценки считаются только для `deep_if` в "
        "двухвидовой модели (`swallowed_error`, `deep_if`) и помечаются описательными."
    )
    lines.append("")
    lines.append(f"# Поиск мимикрии на новых Go/Java репозиториях — {summary['date']} (#023)")
    lines.append("")
    lines.append("## Коротко")
    lines.append("")
    primary = summary["models"]["primary"]
    without = summary["models"]["without_edited"]
    common_all = primary["all"]["common"]
    common_go = primary["go"]["common"]
    common_java = primary["java"]["common"]
    common_all_wo = without["all"]["common"]
    common_go_wo = without["go"]["common"]
    deep_all = primary["all"]["kinds"]["deep_if"]
    deep_wo = without["all"]["kinds"]["deep_if"]
    lines.append(
        "- Общая часть внутри репозитория (FE, `direct_agent`, `touched_loc>0`): "
        f"все — {_common_brief(common_all)}; Go — {_common_brief(common_go)}; "
        f"Java — {_common_brief(common_java)}."
    )
    lines.append(
        f"- Без правок на месте: все — {_common_brief(common_all_wo)}; "
        f"Go — {_common_brief(common_go_wo)}; "
        f"Java — {_common_brief(without['java']['common'])}."
    )
    lines.append(
        f"- Виды: `swallowed_error` sparse (53 события / 9 репоз. в модели; Go 33/4, "
        "Java 20/5) — модель не оценивается; `deep_if` в двухвидовой модели — "
        f"RR {_fnum(deep_all.get('rr'))} {_ci_text(deep_all.get('ci'))}, "
        f"p={_fnum(deep_all.get('bootstrap_p_direction'), 3)}, p Holm="
        f"{_fnum(deep_all.get('p_holm'), 3)}; без правок на месте — "
        f"{_fnum(deep_wo.get('rr'))} {_ci_text(deep_wo.get('ci'))}; "
        "вердикт не присваивается: клетка `dep_cycle→deep_if` sparse (0 событий), "
        "плацебо не проходит; `dep_cycle` sparse (0 событий; у Go не строится)."
    )
    lines.append(
        "- Плацебо общей части: медиана перестановок "
        f"{_placebo_text((primary['all'].get('placebo') or {}).get('common_rr', {}))} "
        f"(все, основная); {_placebo_text((primary['go'].get('placebo') or {}).get('common_rr', {}))} "
        f"(Go); {_placebo_text((primary['java'].get('placebo') or {}).get('common_rr', {}))} "
        "(Java). У Java основная оценка не получает ДИ: bootstrap failures "
        f"{(common_java.get('bootstrap') or {}).get('failures', '—')}/"
        f"{summary['settings']['boot']} > 2,5 %; независимый пересчёт с другим seed "
        "даёт 24/1000 и тот же точечный RR."
    )
    lines.append(
        "- Ответ: **на новых Go/Java репозиториях видна описательная ассоциация по "
        "общей части (точечные RR > 1, правило #018 формально даёт «рост», плацебо "
        "проходит для объединённого среза и Go; без правок вердикт сохраняется), "
        "но подтверждением это не является** — 18 репозиториев и 124 события, неслучайная выборка "
        "первых 20 кандидатов `ai_native` на язык, широкие ДИ, Go даёт 124 из 175 "
        "строк модели и 84 из 124 событий, Java-ДИ недействителен, видовая часть "
        "sparse/описательна и без вердикта; для видовой мимикрии данных мало."
    )
    lines.append("")
    lines.append("## Входные данные, канонический экспорт и проверки")
    lines.append("")
    lines.append(
        f"- Канонический экспорт: `{inputs['canonical']}`, sha256 до/после "
        f"`{inputs['canonical_sha256_before']}` / `{inputs['canonical_sha256_after']}`. "
        f"Строк: {inputs['rows_total']} (`direct_agent`), репозиториев: "
        f"{inputs['repos_total']}; исключено `touched_loc=0`: "
        f"{inputs['rows_touched_loc_zero']}; в модели: {inputs['model_rows']} строк "
        f"в {inputs['model_repos']} репозиториях. Языки: Go 131 строка / 11 репоз. "
        "(124 / 11 в модели), Java 53 / 7 (51 / 7 в модели)."
    )
    lines.append(
        f"- Счётчики `edited_in_place`: `{inputs['edited_counts']}`, sha256 "
        f"`{inputs['edited_counts_sha256']}`. Правило #018 (ближайший прецедент #008 "
        "в том же файле + diff-сопоставление строк) применимо и к Go/Java: "
        "извлечённые `new_gross` совпали с каноническим экспортом по всем строкам "
        "(`new_occurrences` swallowed 53, deep_if 72); `dep_cycle` разбором по строкам "
        "не покрыт и в чувствительности не меняется."
    )
    if validation:
        lines.append(
            f"- Сверка с экспортом #021 `commit_samples.csv` (sha256 "
            f"`{validation['source_export_sha256']}`, direct_agent строк "
            f"{validation['source_direct_rows']}): отсутствующих строк "
            f"{validation['missing_in_source']}, расхождений исходов "
            f"{sum(validation['outcome_mismatches'].values())}, расхождений флагов "
            f"{sum(validation['flag_mismatches'].values())}; сверка пройдена."
        )
    if inputs.get("rebuild"):
        rebuild = inputs["rebuild"]
        lines.append(
            f"- Детерминизм: повторная сборка `{rebuild['path']}` дала sha256 "
            f"`{rebuild['sha256']}`, совпадает с каноническим экспортом: "
            f"{'да' if rebuild['matches'] else 'нет'}."
        )
    lines.append(
        "- Канонический экспорт повторяет определения #004/#018: offset "
        "`log(added_own_lines)`, ковариаты `log(files_touched)` и `log(touched_loc)`, "
        "дозы `log1p` плотностей (`density_*`, `flag_*`, кольца `density_func/file/dir/repo_*`, "
        "`density_invisible_*`), исходы `new_gross_*`, `removed_*`, "
        "`touched_existing_*`, `scc_new`; у Go `dep_cycle` структурно 0, у Java циклы "
        "пакетов считаются как в #020 (см. проверку парсера ниже)."
    )
    lines.append("")
    lines.append("### Проверка парсера и `owncode` на 21 принятом репозитории")
    lines.append("")
    lines += _render_parser_check(summary)
    lines.append("### Выборка и счётчики")
    lines.append("")
    lines += _render_sample_table(summary)
    lines.append("")
    lines += _render_outcomes_table(summary)
    lines.append("")
    if summary.get("discovery_descriptive"):
        lines.append(
            "### Описательно: все 598 строк #021 по ролям (без плотностей и моделей)"
        )
        lines.append("")
        lines.append(
            "| Язык | Роль | Строк | Репоз. | Своих строк | new_gross swallowed | new_gross deep_if | scc_new |"
        )
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|")
        for lang in LANGUAGES:
            for role in ("direct_agent", "inferred_agent", "human_proxy"):
                item = summary["discovery_descriptive"][lang][role]
                lines.append(
                    f"| {lang} | {role} | {item['rows']} | {item['repos']} | "
                    f"{item['added_own_lines']} | {item['new_gross_swallowed']} | "
                    f"{item['new_gross_deep_if']} | {item['scc_new']} |"
                )
        lines.append("")
        lines.append(
            "Эти строки не входят в канонический экспорт и модели #018: основной срез — "
            "только `direct_agent`; `inferred_agent` и `human_proxy` не смешиваются с ним."
        )
        lines.append("")
    lines.append("### Правки на месте (`edited_in_place`)")
    lines.append("")
    lines += _render_editorial_table(summary["edited_in_place"]["all_rows"], title="Все строки")
    lines.append("")
    lines += _render_editorial_table(summary["edited_in_place"]["model_rows"], title="Строки модели")
    lines.append("")
    lines.append(
        "Доля `edited_in_place` у `swallowed_error` высокая (25/53 = 47,2 % в модели; "
        "Go 20/33, Java 5/20), у `deep_if` — 2/71 = 2,8 % в модели (2/72 во всех строках; "
        "только Go 2/51 в модели). Правило "
        "механическое, ручной разметки для Go/Java нет; `dep_cycle` не покрыт."
    )
    lines.append("")
    lines.append("### Sparse-клетки и исходы (основная модель)")
    lines.append("")
    lines += _render_sparse_table(summary)
    lines.append("")
    lines.append("## Оценки")
    lines.append("")
    lines.append(
        "Модели: условная пуассоновская FE внутри репозитория (#018; условие по сумме "
        "событий репозитория), offset и ковариаты как выше, доза `log1p`; "
        "проверка Мундлака — NB2 GEE #004 с отклонением и средней репозитория; "
        "бутстреп по репозиториям B="
        f"{summary['settings']['boot']}, seed={summary['settings']['seed']}; плацебо — "
        "перестановка контекста внутри репозитория, B="
        f"{summary['settings']['placebo_replicates']}, seed={summary['settings']['placebo_seed']}. "
        "Квартили `D` — внутри среза; для объединённого среза Q1=0,000, Q3="
        f"{_fnum(summary['settings']['q3']['all'], 3)}."
    )
    lines.append("")
    lines.append("### Общая часть: FE и плацебо")
    lines.append("")
    lines += _render_common_models(summary)
    lines.append("")
    lines.append("Замечание по таблице: Q1(D)=0,000 для объединённого среза и Go, "
                 "Q1(D)=0,861 для Java; Q3−Q1 указан в столбце размаха. У Java ДИ не публикуется: "
                 f"{(summary['models']['primary']['java']['common'].get('bootstrap') or {}).get('failures', '—')}/"
                 f"{summary['settings']['boot']} неудачных подгонок > 2,5 %; "
                 f"у Java без правок — "
                 f"{(summary['models']['without_edited']['java']['common'].get('bootstrap') or {}).get('failures', '—')}/"
                 f"{summary['settings']['boot']}.")
    lines.append("")
    lines.append("### Общая часть: проверка Мундлака")
    lines.append("")
    lines += _render_mundlak_common(summary)
    lines.append("")
    lines.append(
        "При доле неудачных подгонок > 2,5 % ДИ не публикуется; в таблице видны "
        "неудачные бутстрепы по срезам (Java — 151/1000 основной; без правок — "
        "41/1000 объединённый, 46/1000 Go, 129/1000 Java; поэтому соответствующие "
        "клетки без ДИ и без вердикта)."
    )
    lines.append("")
    lines += _render_kind_section(summary)
    lines.append("")
    lines.append("## Независимая сверка")
    lines.append("")
    lines += _render_verification(summary)
    lines.append(
        "Точечные оценки независимой реализации (numpy, профилирование перехватов "
        "репозиториев, другой seed бутстрепа 20261220) совпали с основным расчётом "
        "точно; ДИ близки по нижней границе и отличаются в верхней (широкий хвост "
        "при 18 репозиториях, другой seed и генератор ресэмплинга; для Java основной "
        "ДИ недействителен, у независимой 24/1000 неудач против 42/1000 у основной — "
        "порог 2,5 % рядом)."
        if summary.get("verification") else
        "Независимая сверка в этом прогоне не передавалась."
    )
    lines.append("")
    lines.append("## Ограничения")
    lines.append("")
    lines.append(
        "- Объём: 21 принятый репозиторий, но `direct_agent` только в 18 (11 Go, 7 Java); "
        "в модели 175 строк / 18 репозиториев / 124 события; Go даёт 124 строки и 84 "
        "события, Java — 51 строку и 40 событий при 7 репозиториях. Выборка #021 — "
        "первые 20 кандидатов `ai_native` на язык по `queue_priority, id`, не случайная; "
        "репозитории с большим `own_loc` доминируют в сумме строк. Это пилотный анализ, "
        "а не подтверждающая выборка; выводы описательные."
    )
    lines.append(
        "- Видовая часть: `swallowed_error` sparse по исходу (9 репозиториев < 10), "
        "`dep_cycle` — 0 событий (`scc_new=0` в `direct_agent` Java; Go не строится). "
        "`deep_if` оценена только в двухвидовой модели (исключён `dep_cycle`, у которого "
        "нет вариации исхода и лишь 1 строка с density>0); по трёхвидовому правилу "
        "клетка `dep_cycle→deep_if` sparse, вердикт не присваивается, плацебо не проходит. "
        "Кольца локальности и невидимый долг в модели не включались из-за разреженности "
        "(в экспорте колонки есть; ненулевые клетки — в summary JSON)."
    )
    lines.append(
        "- `edited_in_place` — механическое правило #018; для Go/Java ручной разметки "
        "нет. Оно снимает 25/53 `swallowed_error` и 2/71 `deep_if` в модели; "
        "чувствительность без правок снижает общую часть с 5,90 до 3,40 (Go с 7,63 до "
        "4,23), вердикт «рост» и плацебо для объединённого среза/Go сохраняются, но "
        "величина зависимости от размера правок большая. Для Java без правок оценка "
        "остаётся недействительной по ДИ (129–151 неудач Мундлака, bootstrap 42/1000)."
    )
    lines.append(
        "- Парсер/owncode: все 21 принятый репозиторий разобран без `parse_errors` "
        "(5 синтаксических ошибок Go, 24 Java — совпадают с #021), 0 пропавших blob-ов; "
        "сверка с `screen_bundle` #021 — 21/21. Это проверка извлечения, а не "
        "семантической точности видов долга; человеческой разметки для Go/Java нет."
    )
    lines.append(
        "- Платные вызовы/LLM не использовались; сеть не использовалась; клоны и БД #021 "
        "не изменялись, сырьё и промежуточные результаты — в `tmp/wave5_023/`."
    )
    lines.append("")
    lines.append("## Команды повтора")
    lines.append("")
    lines += _render_commands(summary)
    lines.append("")
    lines.append(
        f"Входные sha256: исходный экспорт #021 `{validation.get('source_export_sha256', '—') if validation else '—'}`; "
        f"канонический экспорт `{inputs['canonical_sha256_before']}`; счётчики "
        f"`edited_in_place` `{inputs['edited_counts_sha256']}`."
    )
    lines.append("")
    return "\n".join(lines)


def _gib(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value / 1024**3:.3f}"


def _sparse_cell_names(entry: dict[str, Any]) -> list[str]:
    cells = ((entry.get("sparse") or {}).get("cells") or {})
    return [context for context, cell in cells.items() if cell.get("sparse")]


def _kind_no_verdict_reason(entry: dict[str, Any]) -> str:
    reasons: list[str] = []
    if not entry.get("verdict_eligible"):
        sparse = _sparse_cell_names(entry)
        if sparse:
            reasons.append("клетки sparse: " + ", ".join(f"`{c}`" for c in sparse))
        else:
            reasons.append("eligible=False")
    if entry.get("available") and entry.get("ci") is None:
        boot = entry.get("bootstrap") or {}
        reasons.append(
            f"ДИ недействителен (неудач {boot.get('failures', '—')}/"
            f"{boot.get('replicates', '—')})"
        )
    if not reasons:
        reasons.append("вердикт не присвоен")
    return "; ".join(reasons)


def _kind_brief(entry: dict[str, Any]) -> str:
    if entry.get("sparse_outcome"):
        sparse = entry.get("sparse") or {}
        return (
            f"sparse исход ({sparse.get('total_events')} соб. / "
            f"{sparse.get('event_repos')} репоз.); модель не оценивается"
        )
    if not entry.get("available"):
        return f"недоступно: {entry.get('error', '—')}"
    boot = entry.get("bootstrap") or {}
    ci = entry.get("ci")
    if ci and "lo" in ci and "hi" in ci:
        ci_text = _ci_text(ci)
    else:
        ci_text = (
            f"ДИ недействителен (неудач {boot.get('failures', '—')}/"
            f"{boot.get('replicates', '—')})"
        )
    if entry.get("verdict") is not None:
        verdict_text = f"{_verdict(entry.get('verdict'))} (eligible={entry.get('verdict_eligible')})"
    else:
        verdict_text = f"— ({_kind_no_verdict_reason(entry)})"
    return (
        f"RR {_fnum(entry.get('rr'))} {ci_text}, p={_fnum(entry.get('bootstrap_p_direction'), 3)}, "
        f"p Holm={_fnum(entry.get('p_holm'), 3)}, вердикт {verdict_text}; "
        f"событий {entry.get('events')}, репоз. {entry.get('n_repos')}, "
        f"эффективных {entry.get('effective_repos')}, неудач {boot.get('failures', '—')}"
    )


def _mundlak_brief(entry: dict[str, Any]) -> str:
    if not entry.get("available"):
        return f"недоступно: {entry.get('error', '—')}"
    boot = entry.get("bootstrap") or {}
    return (
        f"внутри RR {_fnum(entry.get('rr_within'))} {_ci_text(entry.get('ci_within'))} "
        f"({_verdict(entry.get('verdict_within'))}), между RR "
        f"{_fnum(entry.get('rr_between'))} {_ci_text(entry.get('ci_between'))} "
        f"({_verdict(entry.get('verdict_between'))}), θ={_fnum(entry.get('theta'))}, "
        f"неудач {boot.get('failures', '—')}"
    )


def _kind_phrase(entry: dict[str, Any], block: dict[str, Any], kind: str) -> str:
    if entry.get("sparse_outcome"):
        sparse = entry.get("sparse") or {}
        return (
            f"sparse исход ({sparse.get('total_events')} соб. / "
            f"{sparse.get('event_repos')} репоз.)"
        )
    if not entry.get("available"):
        return f"недоступно: {entry.get('error', '—')}"
    placebo = (block.get("placebo") or {}).get(f"kind_{kind}_rr", {})
    passed = placebo.get("passed")
    passed_text = "да" if passed is True else ("нет" if passed is False else "—")
    if entry.get("verdict") is not None:
        verdict_text = f"вердикт {_verdict(entry.get('verdict'))}"
    else:
        verdict_text = (
            f"вердикт не присваивается ({_kind_no_verdict_reason(entry)})"
        )
    return (
        f"RR {_fnum(entry.get('rr'))} {_ci_text(entry.get('ci'))}, p Holm "
        f"{_fnum(entry.get('p_holm'), 3)}, {verdict_text}, плацебо {passed_text}"
    )


def _placebo_passed_text(entry: dict[str, Any] | None) -> str:
    if not entry or entry.get("median") is None:
        return "—"
    passed = entry.get("passed")
    passed_text = "да" if passed is True else ("нет" if passed is False else "—")
    return f"{passed_text} (медиана {_fnum(entry.get('median'))} [{_fnum(entry.get('lo'))}; {_fnum(entry.get('hi'))}])"


def _render_expanded_parser_check(summary: dict[str, Any]) -> list[str]:
    parser = summary.get("parser_check")
    if not parser:
        return ["Проверка парсера/`owncode` в этот прогон не передавалась.", ""]
    out = parser["summary"]
    lines = [
        f"Проверено {out['repos_checked']} из {out['accepted_repos']} принятых "
        f"репозиториев; сверка с `screen_bundle` (копия #021 + скрининг #024): совпало "
        f"{out['repos_bundle_match']}/{out['repos_checked']} (расхождений "
        f"{len(out['mismatches'])}); ошибок: {len(out['repos_with_errors'])}; "
        f"пропавших blob-ов: {out['missing_blobs']}.",
        "",
        "| Язык | Репоз. | Своих файлов | Своих строк | parse_errors | syntactic_errors | swallowed | deep_if | циклы | внешние импорты | совпало с bundle |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for lang in LANGUAGES:
        item = out["by_lang"][lang]
        lines.append(
            f"| {lang} | {item['repos']} | {item['own_files']} | {item['own_loc']} | "
            f"{item['parse_errors']} | {item['syntactic_errors']} | "
            f"{item['swallowed_occurrences']} | {item['deep_if_occurrences']} | "
            f"{item['dep_cycle_cycles']} | {item['external_imports']} | "
            f"{item['bundle_match_repos']}/{item['repos']} |"
        )
    lines.append("")
    if out["mismatches"]:
        parts = []
        for mismatch in out["mismatches"]:
            fields = ", ".join(
                f"{field}: проверка {detail['check']} против bundle {detail['bundle']}"
                for field, detail in sorted(mismatch["fields"].items())
            )
            parts.append(
                f"`{mismatch['full_name']}` ({mismatch['lang_group']}; {fields})"
            )
        lines.append("Расхождения `screen_bundle` и проверки: " + "; ".join(parts) + ".")
        lines.append(
            "Причина — разное поведение на файлах с NUL-байтом в первых 4096 байтах: "
            "`screening._read_text` возвращает `None`, и файл классифицируется по пути "
            "как `own` с 0 строк, а проверка читает blob через git и `classify_file` "
            "относит его к `binary/nul_byte`. В полях расхождений `own_loc` совпадает "
            "(`own_files` отличается на 1), поэтому на плотности канонического экспорта "
            "это не влияет; у репозиториев с расхождением `external_imports` отсутствующий "
            "в `ModuleIndex` проверки путь больше не резолвит импорты в него."
        )
        lines.append("")
    return lines


def _render_expanded_role_table(summary: dict[str, Any]) -> list[str]:
    role_block = summary.get("role_descriptive")
    if not role_block:
        return []
    tag = (summary.get("meta") or {}).get("edition_tag") or "#024"
    lines = [
        f"### Описательно: все {role_block['sample_rows']} строк экспорта {tag} по ролям (без плотностей и моделей)",
        "",
        "| Язык | Роль | Строк | Репоз. | Своих строк | new_gross swallowed | new_gross deep_if | scc_new |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for lang in LANGUAGES:
        for role in ("direct_agent", "inferred_agent", "human_proxy"):
            item = role_block["by_lang"][lang][role]
            lines.append(
                f"| {lang} | {role} | {item['rows']} | {item['repos']} | "
                f"{item['added_own_lines']} | {item['new_gross_swallowed']} | "
                f"{item['new_gross_deep_if']} | {item['scc_new']} |"
            )
    lines.append("")
    lines.append(
        "Эти строки не входят в канонический экспорт и модели #018: основной срез — "
        "только `direct_agent`; `inferred_agent` и `human_proxy` не смешиваются с ним."
    )
    lines.append("")
    return lines


def _render_expanded_kind_section(summary: dict[str, Any]) -> list[str]:
    sample = summary["sample"]
    sparse = summary["sparse"]
    primary = summary["models"]["primary"]
    without = summary["models"]["without_edited"]
    lines = ["### Видовая часть (двухвидовая модель `swallowed_error` + `deep_if`; `dep_cycle` не входит)", ""]
    dep_all = sample["all"]["outcomes"]["new_gross_dep_cycle"]
    dep_java = sample["java"]["outcomes"]["new_gross_dep_cycle"]
    dep_go = sample["go"]["outcomes"]["new_gross_dep_cycle"]
    sw_all = sample["all"]["outcomes"]["new_gross_swallowed_error"]
    sw_go = sample["go"]["outcomes"]["new_gross_swallowed_error"]
    sw_java = sample["java"]["outcomes"]["new_gross_swallowed_error"]
    dp_all = sample["all"]["outcomes"]["new_gross_deep_if"]
    dp_go = sample["go"]["outcomes"]["new_gross_deep_if"]
    dp_java = sample["java"]["outcomes"]["new_gross_deep_if"]
    dep_sw_cell = (primary["all"]["kinds"]["swallowed_error"].get("sparse") or {}).get("cells", {}).get("dep_cycle")
    dep_sw_cell_text = (
        f" Клетка `dep_cycle→swallowed_error` в объединённом срезе: "
        f"{dep_sw_cell['events_in_exposed']} событий / {dep_sw_cell['repos_in_exposed']} репоз."
        if dep_sw_cell else ""
    )
    lines.append(
        f"Правило #004/#018: исход sparse при <{fm.SPARSE_OUTCOME_EVENTS} событиях или "
        f"<{fm.SPARSE_OUTCOME_REPOS} репозиториях; клетка (контекст B, исход A) sparse при "
        f"<{fm.SPARSE_CELL_EVENTS} событиях A у коммитов с `d_iB>0` или "
        f"<{fm.SPARSE_CELL_REPOS} репозиториях. `swallowed_error` как исход не sparse: "
        f"{sw_all['model_events']} событий / {sw_all['model_repos']} репоз. в модели "
        f"(Go {sw_go['model_events']}/{sw_go['model_repos']}, Java "
        f"{sw_java['model_events']}/{sw_java['model_repos']}); `deep_if`: "
        f"{dp_all['model_events']}/{dp_all['model_repos']} "
        f"(Go {dp_go['model_events']}/{dp_go['model_repos']}, Java "
        f"{dp_java['model_events']}/{dp_java['model_repos']}). `dep_cycle` sparse: "
        f"{dep_all['model_events']} событий / {dep_all['model_repos']} репоз. "
        f"(Go {dep_go['model_events']}/{dep_go['model_repos']}, у Go не строится по #020; "
        f"Java {dep_java['model_events']}/{dep_java['model_repos']}, `density_dep_cycle>0` "
        f"у {sample['java']['densities_nonzero_rows']['density_dep_cycle']} строк модели) — "
        "модель для исхода `dep_cycle` не оценивается. Двухвидовая модель (контексты "
        "`swallowed_error`, `deep_if`) оценена для обоих видов; контраст Δ_A — диагональ "
        "против единственного соседа `deep_if`, а не среднего двух соседей; eligibility "
        f"вердикта проверяется по трём предзаданным контекстам (#023/#004).{dep_sw_cell_text}"
    )
    lines.append("")
    lines.append(
        "| Срез | Язык | Вид A | Событий | β→A swallowed | β→A deep_if | Δ_A | "
        "RR_A [95% ДИ] | p напр. | p Holm | Вердикт | Клетки sparse | Плацебо: медиана [95% интервал], проходит |"
    )
    lines.append("|---|---|---|---:|---:|---:|---:|---|---:|---:|---|---|---|")
    for label, sensitivity in (("основная", "primary"), ("без правок на месте", "without_edited")):
        for lang in ("go", "java", "all"):
            block = summary["models"][sensitivity][lang]
            for kind in KIND_MODEL:
                entry = block["kinds"][kind]
                if entry.get("sparse_outcome"):
                    sp = entry["sparse"]
                    lines.append(
                        f"| {label} | {lang} | `{kind}` | {sp['total_events']} | — | — | — | — | — | — | "
                        f"sparse: {sp['event_repos']} репоз. | — | — |"
                    )
                elif not entry.get("available"):
                    lines.append(
                        f"| {label} | {lang} | `{kind}` | — | — | — | — | — | — | — | "
                        f"недоступно: {entry.get('error', '—')} | — | — |"
                    )
                else:
                    sparse_cells = _sparse_cell_names(entry)
                    placebo = (block.get("placebo") or {}).get(f"kind_{kind}_rr", {})
                    betas = entry.get("beta", {})
                    if entry.get("verdict") is not None:
                        verdict_text = (
                            f"{_verdict(entry.get('verdict'))} "
                            f"(eligible={entry.get('verdict_eligible')})"
                        )
                    else:
                        verdict_text = (
                            f"— ({_kind_no_verdict_reason(entry)})"
                        )
                    lines.append(
                        f"| {label} | {lang} | `{kind}` | {entry.get('events')} | "
                        f"{_fnum(betas.get('swallowed_error'), 3)} | "
                        f"{_fnum(betas.get('deep_if'), 3)} | {_fnum(entry.get('delta'), 3)} | "
                        f"{_fnum(entry.get('rr'))} {_ci_text(entry.get('ci'))} | "
                        f"{_fnum(entry.get('bootstrap_p_direction'), 3)} | "
                        f"{_fnum(entry.get('p_holm'), 3)} | "
                        f"{verdict_text} | "
                        f"{', '.join(f'`{c}`' for c in sparse_cells) if sparse_cells else 'нет'} | "
                        f"{_placebo_text(placebo)} |"
                    )
    lines.append("")
    lines.append("#### Мундлак по видам (двухвидовая модель, описательно)")
    lines.append("")
    lines.append(
        "| Срез | Язык | Вид A | beta внутри swallowed | beta внутри deep_if | Δ внутри | RR внутри [95% ДИ] | "
        "beta между swallowed | beta между deep_if | Δ между | RR между [95% ДИ] | θ | Неудач |"
    )
    lines.append("|---|---|---|---:|---:|---:|---|---:|---:|---:|---|---:|---:|")
    for label, sensitivity in (("основная", "primary"), ("без правок на месте", "without_edited")):
        for lang in ("go", "java", "all"):
            for kind in KIND_MODEL:
                entry = summary["models"][sensitivity][lang]["kinds"][kind]
                if entry.get("sparse_outcome"):
                    lines.append(
                        f"| {label} | {lang} | `{kind}` | — | — | — | sparse исход | — | — | — | — | — | — |"
                    )
                    continue
                m = summary["models"][sensitivity][lang]["mundlak_kinds"][kind]
                if not m.get("available"):
                    lines.append(
                        f"| {label} | {lang} | `{kind}` | — | — | — | недоступно: {m.get('error', '—')} | — | — | — | — | — | — |"
                    )
                    continue
                bw = m.get("beta_within", {})
                bb = m.get("beta_between", {})
                lines.append(
                    f"| {label} | {lang} | `{kind}` | "
                    f"{_fnum(bw.get('swallowed_error'), 3)} | "
                    f"{_fnum(bw.get('deep_if'), 3)} | {_fnum(m.get('delta_within'), 3)} | "
                    f"{_fnum(m.get('rr_within'))} {_ci_text(m.get('ci_within'))} | "
                    f"{_fnum(bb.get('swallowed_error'), 3)} | {_fnum(bb.get('deep_if'), 3)} | "
                    f"{_fnum(m.get('delta_between'), 3)} | "
                    f"{_fnum(m.get('rr_between'))} {_ci_text(m.get('ci_between'))} | "
                    f"{_fnum(m.get('theta'))} | "
                    f"{(m.get('bootstrap') or {}).get('failures', '—')} |"
                )
    invalid_mundlak_kinds = []
    for sensitivity, label in (("primary", "основная"), ("without_edited", "без правок на месте")):
        for lang in ("go", "java", "all"):
            for kind in KIND_MODEL:
                m = summary["models"][sensitivity][lang]["mundlak_kinds"][kind]
                if not m.get("available"):
                    continue
                boot = m.get("bootstrap") or {}
                if m.get("ci_within") is None or m.get("ci_between") is None:
                    invalid_mundlak_kinds.append(
                        f"{label}/{lang}/{kind}: неудач {boot.get('failures', '—')}/"
                        f"{boot.get('replicates', '—')}"
                    )
    if invalid_mundlak_kinds:
        lines.append(
            "ДИ Мундлака по видам не публикуются при >2,5 % неудачных подгонок: "
            + "; ".join(invalid_mundlak_kinds) + "."
        )
        lines.append("")
    return lines


def _render_expanded_verification(summary: dict[str, Any]) -> list[str]:
    verification = summary.get("verification")
    if not verification:
        return ["Независимая сверка в этот прогон не передавалась.", ""]
    lines = [
        "| Срез | Язык | Оценка | Основной RR [95% ДИ] (неудач) | Независимый RR [95% ДИ] (неудач, seed 20261220) | Точечное совпадение |",
        "|---|---|---|---|---|---|",
    ]
    labels = {
        "common_rr": "общая часть",
        "swallowed_error_rr": "`swallowed_error` (2 вида, описательно)",
        "deep_if_rr": "`deep_if` (2 вида, описательно)",
    }
    sensitivity_labels = {
        "primary": "основная",
        "without_edited": "без правок на месте",
    }
    total = 0
    matched = 0
    for sensitivity in ("primary", "without_edited"):
        for lang in ("all", "go", "java"):
            verify = verification[sensitivity][lang]
            for key, label in labels.items():
                if key not in verify.get("point", {}):
                    continue
                total += 1
                if key == "common_rr":
                    entry = summary["models"][sensitivity][lang]["common"]
                else:
                    kind = key[:-3]
                    entry = summary["models"][sensitivity][lang]["kinds"].get(kind, {})
                if not entry.get("available"):
                    main_text = f"недоступно: {entry.get('error', '—')}"
                    main_rr = None
                    main_fail = None
                else:
                    main_rr = entry.get("rr")
                    main_fail = (entry.get("bootstrap") or {}).get("failures")
                    main_text = f"{_fnum(main_rr)} {_ci_text(entry.get('ci'))} (неудач {main_fail})"
                vci = verify["bootstrap"]["ci"].get(key)
                vpoint = verify["point"].get(key)
                vfail = verify["bootstrap"]["failures"]
                same = (
                    vpoint is not None and main_rr is not None
                    and abs(vpoint - main_rr) < 1e-9
                )
                if same:
                    matched += 1
                lines.append(
                    f"| {sensitivity_labels[sensitivity]} | {lang} | {label}: {main_text} | "
                    f"{_fnum(vpoint)} {_ci_text(vci)} (неудач {vfail}) | "
                    f"{'да' if same else '—'} |"
                )
    lines.append("")
    lines.append(
        f"Точечные оценки независимой реализации (numpy, профилирование перехватов "
        f"репозиториев, seed бутстрепа 20261220) совпали с основным расчётом: "
        f"{matched} из {total}. ДИ отличаются из-за другого seed и генератора ресэмплинга."
    )
    return lines


def _render_expanded_limits(summary: dict[str, Any]) -> list[str]:
    inputs = summary["inputs"]
    sample = summary["sample"]
    accepted = summary.get("accepted")
    screening = summary.get("screening")
    edited = summary["edited_in_place"]
    primary = summary["models"]["primary"]
    without = summary["models"]["without_edited"]
    by_lang = inputs["by_lang"]
    lines = []
    cohort_text = ""
    if accepted:
        cohort_parts = []
        for lang in LANGUAGES:
            counts = accepted["by_lang_cohort"].get(lang, {})
            inner = ", ".join(f"{cohort} {count}" for cohort, count in counts.items())
            cohort_parts.append(f"{lang}: {inner}")
        cohort_text = " Когорты принятых: " + "; ".join(cohort_parts) + "."
    screening_text = ""
    if screening and screening.get("incremental"):
        inc = screening["incremental"]
        screening_text = (
            f" В #024 вызовов `screen`: {inc['processed_calls']} "
            f"({inc['attempted_new_unique']} новых уникальных репозиториев и повторы "
            f"старых `clone_failed`), прошли {inc['accepted']}, отклонены "
            f"{inc['screening_rejected']}."
        )
    lines.append(
        f"- Объём: принято {accepted['total'] if accepted else '—'} репозиториев "
        f"({accepted['by_lang'].get('go', 0) if accepted else '—'} Go, "
        f"{accepted['by_lang'].get('java', 0) if accepted else '—'} Java), но строки "
        f"`direct_agent` в выборке есть у {inputs['repos_total']} из них "
        f"({by_lang['go']['direct_repos']} Go, {by_lang['java']['direct_repos']} Java); "
        f"в модели {inputs['model_rows']} строк / {inputs['model_repos']} репозиториев / "
        f"{sample['all']['outcomes']['new_gross_swallowed_error']['model_events'] + sample['all']['outcomes']['new_gross_deep_if']['model_events'] + sample['all']['outcomes']['new_gross_dep_cycle']['model_events']} событий. "
        f"Go даёт {by_lang['go']['model_rows']} строк и "
        f"{sample['go']['outcomes']['new_gross_swallowed_error']['model_events'] + sample['go']['outcomes']['new_gross_deep_if']['model_events'] + sample['go']['outcomes']['new_gross_dep_cycle']['model_events']} "
        f"событий, Java — {by_lang['java']['model_rows']} и "
        f"{sample['java']['outcomes']['new_gross_swallowed_error']['model_events'] + sample['java']['outcomes']['new_gross_deep_if']['model_events'] + sample['java']['outcomes']['new_gross_dep_cycle']['model_events']}. "
        "Выборка не случайная: скрининг брал первых по `queue_priority, id` кандидатов "
        "в выбранных когортах, пока пул не дошёл до квоты; репозитории с большим `own_loc` "
        "доминируют в сумме строк. Это описательный анализ, а не подтверждающая выборка."
        + cohort_text + screening_text
    )
    java_dep_events = sample["java"]["outcomes"]["new_gross_dep_cycle"]["model_events"]
    java_dep_repos = sample["java"]["outcomes"]["new_gross_dep_cycle"]["model_repos"]
    java_model_repos = sample["java"]["model_repos"]
    if java_dep_events and java_model_repos:
        need_events_repos = math.ceil(fm.SPARSE_OUTCOME_EVENTS * java_model_repos / java_dep_events)
        need_event_repos_repos = math.ceil(fm.SPARSE_OUTCOME_REPOS * java_model_repos / java_dep_repos) if java_dep_repos else None
        volume_text = (
            f" Для исхода `dep_cycle` порог #004 — ≥{fm.SPARSE_OUTCOME_EVENTS} событий и "
            f"≥{fm.SPARSE_OUTCOME_REPOS} репозиториев с событиями; сейчас в Java "
            f"{java_dep_events} событий в {java_dep_repos} репозиториях при "
            f"{java_model_repos} репозиториях модели. При том же темпе нужно ~"
            f"{need_events_repos} Java-репозиториев модели (≈{need_events_repos / java_model_repos:.1f}× текущего) "
            f"для ≥{fm.SPARSE_OUTCOME_EVENTS} событий"
            + (f" и ~{need_event_repos_repos} для ≥{fm.SPARSE_OUTCOME_REPOS} репозиториев с событиями" if need_event_repos_repos else "")
            + "; Go `dep_cycle` не строится, поэтому квота Go объём не даёт."
        )
    else:
        volume_text = " Для `dep_cycle` событий в Java нет; Go `dep_cycle` не строится."
    dp_cells = (primary["all"]["kinds"]["deep_if"].get("sparse") or {}).get("cells", {})
    if dp_cells:
        dep_cell = dp_cells.get("dep_cycle")
        if dep_cell and dep_cell.get("sparse"):
            volume_text += (
                f" Клетка `dep_cycle→deep_if` в объединённом срезе: "
                f"{dep_cell['events_in_exposed']} событий / {dep_cell['repos_in_exposed']} репоз. "
                f"(порог {fm.SPARSE_CELL_REPOS} репоз.) — sparse."
            )
    lines.append(
        "- Видовая часть: двухвидовая модель (`swallowed_error`, `deep_if`) исключает "
        "`dep_cycle` из контекстов (у Go он не строится, у Java исход sparse), а контраст "
        "Δ_A — диагональ против единственного соседа `deep_if`; вердикты проверяются по "
        "трём предзаданным контекстам, поэтому у Go клетка `dep_cycle` пуста, у `deep_if` "
        "клетка `dep_cycle` sparse, а `swallowed_error` без правок теряет eligibility "
        "из-за sparse-клетки. `swallowed_error` как исход больше не sparse, `deep_if` — "
        "тоже." + volume_text
    )
    edited_rows = edited["model_rows"]
    edits = {
        (row["lang"], row["kind"]): row for row in edited_rows
    }
    sw_all = edits.get(("all", "swallowed_error"))
    dp_all = edits.get(("all", "deep_if"))
    common_primary = primary["all"]["common"].get("rr")
    common_without = without["all"]["common"].get("rr")
    go_primary = primary["go"]["common"].get("rr")
    go_without = without["go"]["common"].get("rr")
    java_primary = primary["java"]["common"].get("rr")
    java_without = without["java"]["common"].get("rr")
    lines.append(
        "- `edited_in_place` — механическое правило #018; для Go/Java ручной разметки "
        f"нет. В модели оно снимает {sw_all['edited_in_place']}/{sw_all['new_occurrences']} "
        f"`swallowed_error` ({_fnum(100 * sw_all['share'], 1)}%) и "
        f"{dp_all['edited_in_place']}/{dp_all['new_occurrences']} `deep_if` "
        f"({_fnum(100 * dp_all['share'], 1)}%). Чувствительность без правок снижает "
        f"общую часть: все с {_fnum(common_primary)} до {_fnum(common_without)}, Go с "
        f"{_fnum(go_primary)} до {_fnum(go_without)}, Java с {_fnum(java_primary)} до "
        f"{_fnum(java_without)}; `dep_cycle` правилом не покрыт и в чувствительности "
        "не меняется."
    )
    parser_out = (summary.get("parser_check") or {}).get("summary")
    if parser_out:
        mismatch_text = ""
        if parser_out["mismatches"]:
            mismatch_text = (
                f" Расхождений с `screen_bundle`: {len(parser_out['mismatches'])} "
                "(файлы с NUL-байтом, разное поведение `screening._read_text` и "
                "`classify_file`; `own_loc` совпадает, на плотности не влияет)."
            )
        lines.append(
            f"- Парсер/`owncode`: проверено {parser_out['repos_checked']} из "
            f"{parser_out['accepted_repos']} принятых репозиториев, ошибок "
            f"{len(parser_out['repos_with_errors'])}, пропавших blob-ов "
            f"{parser_out['missing_blobs']}; `parse_errors` 0 у Go "
            f"{parser_out['by_lang']['go']['parse_errors']} / Java "
            f"{parser_out['by_lang']['java']['parse_errors']}, `syntactic_errors` "
            f"Go {parser_out['by_lang']['go']['syntactic_errors']} / Java "
            f"{parser_out['by_lang']['java']['syntactic_errors']}. "
            f"Сверка с bundle: {parser_out['repos_bundle_match']}/"
            f"{parser_out['repos_checked']}.{mismatch_text} Это проверка извлечения, а не "
            "семантической точности видов долга; человеческой разметки для Go/Java нет."
        )
    disk = summary.get("disk")
    api = (screening or {}).get("api_usage") or {}
    disk_text = ""
    if disk:
        disk_text = (
            f" `tmp/wave4_021` {_gib(disk.get('base_copy_bytes'))} GiB → "
            f"`{disk.get('raw_dir_label')}` {_gib(disk.get('raw_dir_bytes'))} GiB "
            f"(+{_gib(disk.get('delta_bytes'))} GiB); общий бюджет "
            f"{_gib(disk.get('used_bytes'))} / {_gib(disk.get('limit_bytes'))} GiB."
        )
    lines.append(
        f"- Сеть/API/диск: платные вызовы и LLM не использовались; сеть — только git "
        f"для клонов и blobless-истории; новых GitHub API запросов "
        f"{api.get('new_requests', '—')} (в копии БД остаются "
        f"{api.get('base_requests', '—')} записей #021).{disk_text} Сырьё и промежуточные "
        "результаты — в `tmp/wave5_024/`; клоны и БД #021/#023 не изменялись."
    )
    return lines


def _render_expanded_commands(summary: dict[str, Any]) -> list[str]:
    settings = summary["settings"]
    inputs = summary["inputs"]
    paths = summary["paths"]
    meta = summary["meta"]
    screening = summary.get("screening") or {}
    workdir = meta.get("workdir") or "/home/localadm/projects/arch-mimicry"
    raw_dir = str(Path(paths["catalog_db"]).parent) if paths.get("catalog_db") else "/home/localadm/projects/arch-mimicry/tmp/wave5_024"
    raw_export = str(Path(raw_dir) / "exports/commit_samples.csv")
    raw_repos = str(Path(raw_dir) / "exports/accepted_candidates.csv")
    raw_db = str(Path(raw_dir) / "catalog.sqlite")
    raw_cache = str(Path(raw_dir) / "cache/repos")
    raw_repeat = str(Path(raw_dir) / "repeat_commit_samples_canonical.csv")
    raw_edited_dir = str(Path(raw_dir) / "edited_in_place")
    py = "/home/localadm/projects/arch-mimicry/tmp/venv/bin/python"
    config = paths.get("config") or "configs/go_java_expanded_2026-12-20.yaml"
    manifest = paths.get("manifest") or "data/discovery/go_java_expanded_2026-12-20/go_java_manifest.json"
    lines = [
        "```bash",
        f"cd {workdir}",
        f"PY={py}",
        "export PYTHONPATH=src",
        "# 0. Копия каталога #021 в tmp/wave5_024 (сырьё вне git; на чистой копии)",
        "test ! -e /home/localadm/projects/arch-mimicry/tmp/wave5_024 && "
        "cp -a /home/localadm/projects/arch-mimicry/tmp/wave4_021 "
        "/home/localadm/projects/arch-mimicry/tmp/wave5_024",
        "# 1. Скрининг #024 (в worktree root конфига заменялся основным клоном, как в #021);",
        "#    те же параметры, что в analysis_runs копии:",
    ]
    for run in screening.get("new_screen_runs", []):
        params = run.get("params", {})
        parts = [f"$PY -m archmimicry --config {config} screen"]
        if params.get("langs"):
            parts += ["--langs", ",".join(params["langs"])]
        if params.get("cohorts"):
            parts += ["--cohorts", ",".join(params["cohorts"])]
        if params.get("limit") is not None:
            parts += ["--limit", str(params["limit"])]
        if params.get("workers") is not None:
            parts += ["--workers", str(params["workers"])]
        lines.append(" ".join(parts))
    lines += [
        f"$PY -m archmimicry --config {config} select",
        f"$PY -m archmimicry --config {config} sample --workers 8",
        f"$PY -m archmimicry --config {config} export",
        "# 2. Канонический экспорт Go/Java direct_agent из данных #024",
        "$PY scripts/wave1_canonical.py \\",
        f"  --export {raw_export} \\",
        f"  --db {raw_db} \\",
        f"  --cache {raw_cache} \\",
        f"  --manifest {manifest} \\",
        f"  --repos {raw_repos} \\",
        f"  --config {config} --workers 10 \\",
        f"  --out {paths['canonical']} \\",
        f"  --summary {raw_dir}/canonical_build_summary.json",
        "# 2b. Повторная сборка для детерминизма (сравнить sha256 с каноническим экспортом)",
        "$PY scripts/wave1_canonical.py \\",
        f"  --export {raw_export} \\",
        f"  --db {raw_db} \\",
        f"  --cache {raw_cache} \\",
        f"  --manifest {manifest} \\",
        f"  --repos {raw_repos} \\",
        f"  --config {config} --workers 10 \\",
        f"  --out {raw_repeat} \\",
        f"  --summary {raw_dir}/repeat_canonical_build_summary.json && \\",
        f"  sha256sum {paths['canonical']} {raw_repeat}",
        "# 3. edited_in_place по правилу #018",
        "$PY scripts/edited_in_place.py \\",
        f"  --canonical {paths['canonical']} \\",
        f"  --repos {raw_repos} \\",
        f"  --cache {raw_cache} \\",
        f"  --config {config} \\",
        f"  --out-dir {raw_edited_dir} \\",
        f"  --out-counts {paths['edited_counts']} --workers 10",
        f"# 4. Проверка парсера/owncode на {(summary.get('parser_check') or {}).get('summary', {}).get('accepted_repos', '—')} принятых репозиториях",
        "$PY scripts/go_java_parser_check.py \\",
        f"  --db {raw_db} \\",
        f"  --cache {raw_cache} \\",
        f"  --repos {raw_repos} \\",
        f"  --config {config} --workers 10 \\",
        f"  --out-json {paths['parser_check_json']} \\",
        f"  --out-csv {Path(paths['parser_check_json']).with_suffix('.csv')}",
        "# 5. Независимый пересчёт (системный python3 с numpy)",
        "python3 scripts/verify_go_java_mimicry.py \\",
        f"  --canonical {paths['canonical']} \\",
        f"  --edited-counts {paths['edited_counts']} \\",
        f"  --boot {settings['boot']} --seed 20261220 \\",
        f"  --out-json {paths['verification_json']}",
        "# 6. Основной расчёт и отчёт",
        "$PY scripts/go_java_mimicry_report.py \\",
        f"  --edition {meta['edition']} --edition-tag '{meta['edition_tag']}' \\",
        f"  --report-title '{meta.get('title') or ''}' \\",
        f"  --source-label '{meta.get('source_label', '#021')}' \\",
        f"  --canonical {paths['canonical']} \\",
        f"  --edited-counts {paths['edited_counts']} \\",
        f"  --rebuild-canonical {paths['rebuild_canonical']} \\",
        f"  --source-export {paths['source_export']} \\",
    ]
    if paths.get("base_export"):
        lines.append(f"  --base-export {paths['base_export']} \\")
    if paths.get("base_summary"):
        lines.append(f"  --base-summary {paths['base_summary']} \\")
    if paths.get("base_manifest"):
        lines.append(f"  --base-manifest {paths['base_manifest']} \\")
    if paths.get("manifest"):
        lines.append(f"  --manifest {paths['manifest']} \\")
    if paths.get("catalog_db"):
        lines.append(f"  --catalog-db {paths['catalog_db']} \\")
    if paths.get("accepted_candidates"):
        lines.append(f"  --accepted-candidates {paths['accepted_candidates']} \\")
    if paths.get("config"):
        lines.append(f"  --config {paths['config']} \\")
    if paths.get("project_root"):
        lines.append(f"  --project-root {paths['project_root']} \\")
    lines += [
        f"  --parser-check-json {paths['parser_check_json']} \\",
        f"  --verification-json {paths['verification_json']} \\",
        f"  --date {summary['date']} --boot {settings['boot']} "
        f"--placebo-replicates {settings['placebo_replicates']} \\",
        f"  --seed {settings['seed']} --placebo-seed {settings['placebo_seed']} "
        f"--workers {settings['workers']} \\",
        f"  --expected-sha {inputs['canonical_sha256_before']} \\",
        f"  --expected-counts-sha {inputs['edited_counts_sha256']} \\",
        f"  --summary-json {paths['summary_json']} \\",
        f"  --models-csv {paths['models_csv']} \\",
        f"  --sparse-csv {paths['sparse_csv']} \\",
        f"  --out-md {paths['out_md']}",
        f"TMPDIR=/home/localadm/projects/arch-mimicry/tmp/024_pytest_tmp $PY -m pytest -q",
        "```",
    ]
    return lines


def render_report_expanded(summary: dict[str, Any]) -> str:
    inputs = summary["inputs"]
    sample = summary["sample"]
    sparse = summary["sparse"]
    settings = summary["settings"]
    meta = summary["meta"]
    accepted = summary.get("accepted")
    screening = summary.get("screening")
    validation = inputs.get("validation") or {}
    base_validation = inputs.get("base_validation") or {}
    by_lang = inputs["by_lang"]
    lines: list[str] = []
    missing = (accepted or {}).get("without_direct_agent_rows", [])
    missing_by_lang = (accepted or {}).get("without_direct_agent_rows_by_lang", {})
    only_zero = inputs.get("only_touched_loc_zero_repos", [])
    direct_counts = [item.get("direct_agent_commits_screening") for item in missing
                     if item.get("direct_agent_commits_screening") is not None]
    missing_range = (
        f"от {min(direct_counts)} до {max(direct_counts)}" if direct_counts else "—"
    )
    zero_text = ""
    if only_zero:
        z = only_zero[0]
        zero_text = (
            f" Ещё {len(only_zero)} репозиторий с direct_agent-строками "
            f"(`{z['full_name']}`, {z['rows']} строк) целиком выпадает из модели: "
            "все строки с `touched_loc=0`."
        )
    dep_all = sample["all"]["outcomes"]["new_gross_dep_cycle"]
    dep_java = sample["java"]["outcomes"]["new_gross_dep_cycle"]
    dep_go = sample["go"]["outcomes"]["new_gross_dep_cycle"]
    sw_all = sample["all"]["outcomes"]["new_gross_swallowed_error"]
    sw_go = sample["go"]["outcomes"]["new_gross_swallowed_error"]
    sw_java = sample["java"]["outcomes"]["new_gross_swallowed_error"]
    dp_all = sample["all"]["outcomes"]["new_gross_deep_if"]
    dp_go = sample["go"]["outcomes"]["new_gross_deep_if"]
    dp_java = sample["java"]["outcomes"]["new_gross_deep_if"]
    sw_sparse = sparse["all"]["swallowed_error"]["sparse"]
    dp_sparse = sparse["all"]["deep_if"]["sparse"]
    lines.append(
        f"**Противоречие постановки и данных.** Принято "
        f"{accepted['total'] if accepted else '—'} репозиториев "
        f"({accepted['by_lang'].get('go', 0) if accepted else '—'} Go, "
        f"{accepted['by_lang'].get('java', 0) if accepted else '—'} Java), но строки "
        f"`direct_agent` в выборке есть только у {inputs['repos_total']} из них "
        f"({by_lang['go']['direct_repos']} Go, {by_lang['java']['direct_repos']} Java); "
        f"у {len(missing)} принятых репозиториев "
        f"({missing_by_lang.get('go', 0)} Go, {missing_by_lang.get('java', 0)} Java) "
        f"строк `direct_agent` в выборке нет (в скрининге direct-коммиты есть: "
        f"{missing_range}). В каноническом экспорте строк `direct_agent`: "
        f"{inputs['rows_total']} в {inputs['repos_total']} репозиториях; после исключения "
        f"{inputs['rows_touched_loc_zero']} строк с `touched_loc=0` в модели "
        f"{inputs['model_rows']} строк в {inputs['model_repos']} репозиториях."
        + zero_text
        + f" У Go `dep_cycle` не строится (#020); у Java `dep_cycle` в `direct_agent` "
        f"имеет {dep_java['model_events']} новых SCC в {dep_java['model_repos']} "
        f"репозиториях (`density_dep_cycle>0` у "
        f"{sample['java']['densities_nonzero_rows']['density_dep_cycle']} строк модели) — "
        f"sparse. `swallowed_error` "
        f"{'sparse' if sw_sparse else 'не sparse'} ({sw_all['model_events']} событий / "
        f"{sw_all['model_repos']} репоз. в модели; Go {sw_go['model_events']}/{sw_go['model_repos']}, "
        f"Java {sw_java['model_events']}/{sw_java['model_repos']}), `deep_if` "
        f"{'sparse' if dp_sparse else 'не sparse'} ({dp_all['model_events']}/"
        f"{dp_all['model_repos']}; Go {dp_go['model_events']}/{dp_go['model_repos']}, "
        f"Java {dp_java['model_events']}/{dp_java['model_repos']}). Видовые оценки "
        "считаются в двухвидовой модели (`swallowed_error`, `deep_if`) и помечаются "
        "описательными; `dep_cycle` как исход sparse."
    )
    lines.append("")
    title = meta.get("title") or "Поиск мимикрии на новых Go/Java репозиториях"
    lines.append(f"# {title} — {summary['date']} ({meta.get('edition_tag', '')})".strip())
    lines.append("")
    lines.append("## Коротко")
    lines.append("")
    primary = summary["models"]["primary"]
    without = summary["models"]["without_edited"]
    for label, block in (("Общая часть внутри репозитория (FE, `direct_agent`, `touched_loc>0`)", primary),
                         ("Без правок на месте", without)):
        lines.append(
            f"- {label}: все — {_common_brief(block['all']['common'])}; "
            f"Go — {_common_brief(block['go']['common'])}; "
            f"Java — {_common_brief(block['java']['common'])}."
        )
    for kind in KIND_MODEL:
        parts_primary = []
        parts_without = []
        for lang in ("all", "go", "java"):
            parts_primary.append(
                f"{lang} — {_kind_brief(primary[lang]['kinds'][kind])}"
            )
            parts_without.append(
                f"{lang} — {_kind_brief(without[lang]['kinds'][kind])}"
            )
        lines.append(
            f"- `{kind}` (двухвидовая модель, описательно): " + "; ".join(parts_primary) + "."
        )
        lines.append(
            f"  Без правок на месте: " + "; ".join(parts_without) + "."
        )
    lines.append(
        "- `dep_cycle`: Go не строится (#020); у Java "
        f"{dep_java['model_events']} событий / {dep_java['model_repos']} репоз. в модели "
        "(sparse <20 событий / <10 репозиториев); модель не оценивается."
    )
    lines.append(
        "- Плацебо общей части (проходит: медиана в [0.90; 1.10] и наблюдённая оценка "
        "вне центрального 95 % интервала перестановок): "
        + "; ".join(
            f"{label} {lang} — "
            + _placebo_passed_text(((block[lang].get('placebo') or {}).get('common_rr') or {}))
            for label, block in (("основная", primary), ("без правок", without))
            for lang in ("all", "go", "java")
        )
        + "."
    )
    # Answer paragraph, composed from data.
    all_common = primary["all"]["common"]
    go_common = primary["go"]["common"]
    java_common = primary["java"]["common"]
    all_without = without["all"]["common"]
    go_without = without["go"]["common"]
    java_without = without["java"]["common"]
    answer_parts = []
    for lang_label, entry, entry_wo in (
        ("все", all_common, all_without),
        ("Go", go_common, go_without),
        ("Java", java_common, java_without),
    ):
        answer_parts.append(
            f"{lang_label}: {_fnum(entry.get('rr'))} {_ci_text(entry.get('ci'))} "
            f"({_verdict(entry.get('verdict'))}), без правок "
            f"{_fnum(entry_wo.get('rr'))} {_ci_text(entry_wo.get('ci'))} "
            f"({_verdict(entry_wo.get('verdict'))})"
        )
    sw_kind_all = primary["all"]["kinds"]["swallowed_error"]
    sw_kind_wo = without["all"]["kinds"]["swallowed_error"]
    dp_kind_all = primary["all"]["kinds"]["deep_if"]
    dp_kind_wo = without["all"]["kinds"]["deep_if"]
    java_mundlak = primary["java"]["mundlak_common"]
    placebo_flags = []
    for label, block in (("основная", primary), ("без правок", without)):
        for lang in ("all", "go", "java"):
            passed = ((block[lang].get("placebo") or {}).get("common_rr") or {}).get("passed")
            placebo_flags.append(
                f"{label}/{lang}: " + ("да" if passed is True else "нет" if passed is False else "—")
            )
    dep_sw_cell = (sparse["all"]["swallowed_error"]["cells"] or {}).get("dep_cycle")
    nuance_text = ""
    if dep_sw_cell:
        nuance_text = (
            " Вердикт `swallowed_error` в объединённом срезе формальный: двухвидовая "
            "модель сравнивает диагональ только с `deep_if`, а клетка "
            f"`dep_cycle→swallowed_error` ({dep_sw_cell['events_in_exposed']} событий / "
            f"{dep_sw_cell['repos_in_exposed']} репоз.) проходит порог клетки, но "
            "`dep_cycle` как исход остаётся sparse."
        )
    lines.append(
        "- Ответ: на расширенной выборке новых Go/Java репозиториев внутрирепозиторная "
        "FE-ассоциация по общей части: " + "; ".join(answer_parts) + ". "
        "Плацебо общей части: " + "; ".join(placebo_flags) + ". "
        f"У Java связь между репозиториями по Мундлаку положительная (RR_между "
        f"{_fnum(java_mundlak.get('rr_between'))} {_ci_text(java_mundlak.get('ci_between'))}, "
        f"{_verdict(java_mundlak.get('verdict_between'))}), но внутри репозитория "
        f"RR_внутри {_fnum(java_mundlak.get('rr_within'))} "
        f"{_ci_text(java_mundlak.get('ci_within'))} "
        f"({_verdict(java_mundlak.get('verdict_within'))}). "
        "По видам: `swallowed_error` (объединённый срез) — "
        f"{_kind_phrase(sw_kind_all, primary['all'], 'swallowed_error')}; без правок — "
        f"{_kind_phrase(sw_kind_wo, without['all'], 'swallowed_error')}; Go — "
        f"{_kind_phrase(primary['go']['kinds']['swallowed_error'], primary['go'], 'swallowed_error')}; "
        f"Java — {_kind_phrase(primary['java']['kinds']['swallowed_error'], primary['java'], 'swallowed_error')}. "
        f"`deep_if` — {_kind_phrase(dp_kind_all, primary['all'], 'deep_if')}; без правок — "
        f"{_kind_phrase(dp_kind_wo, without['all'], 'deep_if')}. "
        f"`dep_cycle` остаётся sparse ({dep_java['model_events']} событий / "
        f"{dep_java['model_repos']} репоз. Java, у Go не строится)." + nuance_text + " "
        f"Выборка неслучайная ({inputs['model_repos']} репозиториев / "
        f"{inputs['model_rows']} строк модели), вердикты — по формальному правилу #018; "
        "подтверждающим вывод не является."
    )
    lines.append("")
    lines.append("## Входные данные, скрининг и канонический экспорт")
    lines.append("")
    disk = summary.get("disk")
    if disk:
        target = disk.get("target_by_lang") or {}
        lines.append(
            f"- Конфиг `{disk.get('config')}`: квоты `go: {target.get('go')}`, "
            f"`java: {target.get('java')}`, `target_repos: {disk.get('target_repos')}`, "
            f"`min_cell_repos: {disk.get('min_cell_repos')}`; discovery не запускался, "
            "новых GitHub API запросов нет; `tmp/wave4_021` скопирован в "
            f"`{disk.get('raw_dir_label')}` и изменялся только в копии."
        )
    if screening:
        base = screening.get("base") or {}
        inc = screening.get("incremental") or {}
        clone_failed = screening.get("clone_failed_candidates", [])
        attempts2 = sum(1 for item in clone_failed if int(item["attempts"]) >= 2)
        lines.append(
            "- Скрининг: в #021 обработано "
            f"{base.get('processed', '—')} (принято {base.get('accepted', '—')}, отклонено "
            f"{base.get('screening_rejected', '—')}, `clone_failed` {base.get('clone_failed', '—')}); "
            f"в #024 — вызовов `screen`: {inc.get('processed_calls', '—')} в "
            f"{len(screening.get('new_screen_runs', []))} запусках "
            f"({inc.get('attempted_new_unique', '—')} новых уникальных репозиториев + "
            f"{(inc.get('processed_calls') or 0) - (inc.get('attempted_new_unique') or 0)} "
            "повторных попыток `clone_failed`), прошли "
            f"{inc.get('accepted', '—')}, отклонены {inc.get('screening_rejected', '—')}, "
            f"новых `clone_failed` {inc.get('clone_failed_new', '—')}. Всего в копии: "
            f"уникальных попыток {screening.get('attempted_total')} (Go "
            f"{screening.get('attempted_by_lang', {}).get('go', '—')}, Java "
            f"{screening.get('attempted_by_lang', {}).get('java', '—')}), прошли "
            f"{screening.get('accepted_total')} "
            f"({screening.get('accepted_by_lang', {}).get('go', 0)} Go, "
            f"{screening.get('accepted_by_lang', {}).get('java', 0)} Java), отклонены "
            f"{screening.get('screening_rejected_total')} "
            f"(Go {screening.get('screening_rejected_by_lang', {}).get('go', 0)}, Java "
            f"{screening.get('screening_rejected_by_lang', {}).get('java', 0)}), "
            f"осталось `clone_failed` кандидатов {len(clone_failed)} (из них с attempts≥2: "
            f"{attempts2}; backoff). Причины отклонений: "
            + ", ".join(
                f"{lang} " + ", ".join(f"{reason} {count}" for reason, count in reasons.items())
                for lang, reasons in screening.get("screening_rejected_by_lang_reason", {}).items()
            )
            + "."
        )
        if clone_failed:
            lines.append(
                "  Клоны с ошибкой: "
                + "; ".join(
                    f"`{item['full_name']}` (`attempts` {item['attempts']}: "
                    f"{item['last_error'] or '—'})"
                    for item in clone_failed
                )
                + "."
            )
        selection = screening.get("selection") or {}
        stats = selection.get("selection_stats") or {}
        run_stats = selection.get("run_stats") or {}
        lines.append(
            f"- Отбор: `select` выбрал {stats.get('selected', selection.get('selected_count', '—'))} "
            f"репозиториев (Go {stats.get('lang_counts', {}).get('go', '—')}, Java "
            f"{stats.get('lang_counts', {}).get('java', 0)}; отклонено отбором "
            f"{run_stats.get('rejected', '—')}), дыры квот: {stats.get('gaps', []) or 'нет'}; "
            f"клетки `min_cell_repos={disk.get('min_cell_repos') if disk else '—'}`: "
            + ", ".join(
                f"`{kind}` present "
                f"{counts.get('present', 0)} / absent {counts.get('absent', 0)}"
                for kind, counts in (stats.get('cell_counts') or {}).items()
            )
            + "; `base accepted` из #021 сохранились: "
            f"{screening.get('base_accepted_present', '—')}/"
            f"{screening.get('base_manifest_total', '—')}."
        )
        api = screening.get("api_usage") or {}
        lines.append(
            f"- Диск и API: `tmp/wave4_021` {_gib(disk.get('base_copy_bytes') if disk else None)} GiB → "
            f"`{disk.get('raw_dir_label') if disk else 'tmp/wave5_024'}` "
            f"{_gib(disk.get('raw_dir_bytes') if disk else None)} GiB "
            f"(+{_gib(disk.get('delta_bytes') if disk else None)} GiB); общий бюджет "
            f"{_gib(disk.get('used_bytes') if disk else None)} / "
            f"{_gib(disk.get('limit_bytes') if disk else None)} GiB. Новых GitHub API "
            f"запросов: {api.get('new_requests', '—')} (в копии БД {api.get('current_rows', '—')} "
            f"старых записей #021); платных вызовов и LLM нет; клоны blobless/sparse."
        )
    lines.append(
        f"- Канонический экспорт: `{paths_display(summary, 'canonical')}`, sha256 до/после "
        f"`{inputs['canonical_sha256_before']}` / `{inputs['canonical_sha256_after']}`. "
        f"Строк: {inputs['rows_total']} (`direct_agent`), репозиториев: "
        f"{inputs['repos_total']}; исключено `touched_loc=0`: {inputs['rows_touched_loc_zero']}; "
        f"в модели: {inputs['model_rows']} строк в {inputs['model_repos']} репозиториях. "
        f"Языки: Go {by_lang['go']['direct_rows']} / {by_lang['go']['direct_repos']} "
        f"({by_lang['go']['model_rows']} / {by_lang['go']['model_repos']} в модели), "
        f"Java {by_lang['java']['direct_rows']} / {by_lang['java']['direct_repos']} "
        f"({by_lang['java']['model_rows']} / {by_lang['java']['model_repos']} в модели)."
    )
    lines.append(
        f"- Счётчики `edited_in_place`: `{paths_display(summary, 'edited_counts')}`, sha256 "
        f"`{inputs['edited_counts_sha256']}`. Правило #018 (ближайший прецедент #008 "
        "в том же файле + diff-сопоставление строк) применимо и к Go/Java: "
        f"извлечённые `new_gross` совпали с каноническим экспортом по всем строкам "
        f"(`new_occurrences` swallowed {sum(r['new_occurrences'] for r in summary['edited_in_place']['all_rows'] if r['kind'] == 'swallowed_error' and r['lang'] == 'all')}, "
        f"deep_if {sum(r['new_occurrences'] for r in summary['edited_in_place']['all_rows'] if r['kind'] == 'deep_if' and r['lang'] == 'all')}); "
        "`dep_cycle` разбором по строкам не покрыт и в чувствительности не меняется."
    )
    if validation:
        lines.append(
            f"- Сверка с экспортом {meta.get('source_label', '#021')} "
            f"`{paths_display(summary, 'source_export')}` (sha256 "
            f"`{validation['source_export_sha256']}`, direct_agent строк "
            f"{validation['source_direct_rows']}): отсутствующих строк "
            f"{validation['missing_in_source']}, расхождений исходов "
            f"{sum(validation['outcome_mismatches'].values())}, расхождений флагов "
            f"{sum(validation['flag_mismatches'].values())}; сверка пройдена."
        )
    if base_validation:
        lines.append(
            f"- Сверка с экспортом #021 `{paths_display(summary, 'base_export')}` "
            f"(sha256 `{base_validation['source_export_sha256']}`, direct_agent строк "
            f"{base_validation['source_direct_rows']} в репозиториях с direct-строками): "
            f"в каноническом экспорте для тех же репозиториев "
            f"{base_validation['canonical_rows']} строк, отсутствующих в источнике "
            f"{base_validation['missing_in_source']}, отсутствующих в каноническом "
            f"экспорте {base_validation['missing_from_canonical']}, расхождений исходов "
            f"{sum(base_validation['outcome_mismatches'].values())}, расхождений флагов "
            f"{sum(base_validation['flag_mismatches'].values())}; сверка пройдена."
        )
    if inputs.get("rebuild"):
        rebuild = inputs["rebuild"]
        lines.append(
            f"- Детерминизм: повторная сборка `{rebuild['path']}` дала sha256 "
            f"`{rebuild['sha256']}`, совпадает с каноническим экспортом: "
            f"{'да' if rebuild['matches'] else 'нет'}."
        )
    lines.append(
        "- Канонический экспорт повторяет определения #004/#018: offset "
        "`log(added_own_lines)`, ковариаты `log(files_touched)` и `log(touched_loc)`, "
        "дозы `log1p` плотностей (`density_*`, `flag_*`, кольца `density_func/file/dir/repo_*`, "
        "`density_invisible_*`), исходы `new_gross_*`, `removed_*`, "
        "`touched_existing_*`, `scc_new`; у Go `dep_cycle` структурно 0, у Java циклы "
        "пакетов считаются как в #020 (см. проверку парсера ниже)."
    )
    lines.append("")
    parser_out = (summary.get("parser_check") or {}).get("summary")
    checked = parser_out["repos_checked"] if parser_out else "—"
    lines.append(f"### Проверка парсера и `owncode` на {checked} принятых репозиториях")
    lines.append("")
    lines += _render_expanded_parser_check(summary)
    lines.append("### Выборка и счётчики")
    lines.append("")
    lines += _render_sample_table(summary)
    lines.append("")
    lines += _render_outcomes_table(summary)
    lines.append("")
    if accepted and accepted.get("without_direct_agent_rows"):
        entries = "; ".join(
            f"`{item['full_name']}` ({item['lang_group']}, {item['cohort']}, "
            f"{item['direct_agent_commits_screening']} direct-коммитов в скрининге)"
            for item in accepted["without_direct_agent_rows"]
        )
        lines.append(
            f"Принятые репозитории без строк `direct_agent` в выборке "
            f"({len(accepted['without_direct_agent_rows'])}): {entries}."
        )
        lines.append("")
    lines += _render_expanded_role_table(summary)
    lines.append("### Правки на месте (`edited_in_place`)")
    lines.append("")
    lines += _render_editorial_table(summary["edited_in_place"]["all_rows"], title="Все строки")
    lines.append("")
    lines += _render_editorial_table(summary["edited_in_place"]["model_rows"], title="Строки модели")
    lines.append("")
    edited = summary["edited_in_place"]["model_rows"]
    edited_text = "; ".join(
        f"{row['lang']} `{row['kind']}` {row['edited_in_place']}/{row['new_occurrences']} "
        f"= {_fnum(100 * row['share'], 1) if row['share'] is not None else '—'}% "
        f"({row['repos']} репоз.)"
        for row in edited
    )
    lines.append(
        "Доля `edited_in_place` в модели: " + edited_text + ". Правило механическое, "
        "ручной разметки для Go/Java нет; `dep_cycle` не покрыт."
    )
    lines.append("")
    lines.append("### Sparse-клетки и исходы (основная модель)")
    lines.append("")
    lines += _render_sparse_table(summary)
    lines.append("")
    lines.append("## Оценки")
    lines.append("")
    q1_parts = ", ".join(f"{lang} {_fnum(settings['q1'][lang], 3)}" for lang in ("go", "java", "all"))
    q3_parts = ", ".join(f"{lang} {_fnum(settings['q3'][lang], 3)}" for lang in ("go", "java", "all"))
    lines.append(
        "Модели: условная пуассоновская FE внутри репозитория (#018; условие по сумме "
        "событий репозитория), offset и ковариаты как выше, доза `log1p`; "
        "проверка Мундлака — NB2 GEE #004 с отклонением и средней репозитория; "
        f"бутстреп по репозиториям B={settings['boot']}, seed={settings['seed']}; "
        "плацебо — перестановка контекста внутри репозитория, B="
        f"{settings['placebo_replicates']}, seed={settings['placebo_seed']}. "
        f"Квартили `D` — внутри среза: Q1(D) {q1_parts}; Q3(D) {q3_parts}."
    )
    lines.append("")
    lines.append("### Общая часть: FE и плацебо")
    lines.append("")
    lines += _render_common_models(summary)
    lines.append("")
    invalid_common = []
    for label, sensitivity in (("основная", "primary"), ("без правок на месте", "without_edited")):
        for lang in ("go", "java", "all"):
            entry = summary["models"][sensitivity][lang]["common"]
            if not entry.get("available"):
                invalid_common.append(f"{label}/{lang}: недоступно ({entry.get('error', '—')})")
                continue
            boot = entry.get("bootstrap") or {}
            if entry.get("ci") is None:
                invalid_common.append(
                    f"{label}/{lang}: ДИ недействителен (неудач {boot.get('failures', '—')}/"
                    f"{boot.get('replicates', '—')})"
                )
    lines.append(
        "Недействительные ДИ общей части: "
        + ("; ".join(invalid_common) if invalid_common else "нет (во всех срезах ДИ получены).")
    )
    lines.append("")
    lines.append("### Общая часть: проверка Мундлака")
    lines.append("")
    lines += _render_mundlak_common(summary)
    lines.append("")
    invalid_mundlak = []
    for sensitivity, label in (("primary", "основная"), ("without_edited", "без правок на месте")):
        for lang in ("go", "java", "all"):
            m = summary["models"][sensitivity][lang]["mundlak_common"]
            if not m.get("available"):
                invalid_mundlak.append(f"{label}/{lang}: недоступно ({m.get('error', '—')})")
                continue
            boot = m.get("bootstrap") or {}
            if m.get("ci_within") is None or m.get("ci_between") is None:
                invalid_mundlak.append(
                    f"{label}/{lang}: ДИ недействителен (неудач {boot.get('failures', '—')}/"
                    f"{boot.get('replicates', '—')})"
                )
    lines.append(
        "При доле неудачных подгонок > 2,5 % ДИ не публикуется; недействительные клетки "
        "Мундлака по общей части: "
        + ("; ".join(invalid_mundlak) if invalid_mundlak else "нет.")
    )
    lines.append("")
    lines += _render_expanded_kind_section(summary)
    lines.append("")
    lines.append("## Независимая сверка")
    lines.append("")
    lines += _render_expanded_verification(summary)
    lines.append("")
    lines.append("## Ограничения")
    lines.append("")
    lines += _render_expanded_limits(summary)
    lines.append("")
    lines.append("## Команды повтора")
    lines.append("")
    lines += _render_expanded_commands(summary)
    lines.append("")
    lines.append(
        "В работе шаги конвейера (`screen`, `select`, `sample`, `export`) запускались из "
        "worktree `tmp/worktrees/024` драйвером, заменявшим `cfg.root` на "
        "`/home/localadm/projects/arch-mimicry` (как в #021); команды выше — эквивалент "
        "из основного клона после слияния. Входные sha256: "
        f"экспорт #024 `{validation.get('source_export_sha256', '—') if validation else '—'}`; "
        f"канонический экспорт `{inputs['canonical_sha256_before']}`; счётчики "
        f"`edited_in_place` `{inputs['edited_counts_sha256']}`."
    )
    lines.append("")
    return "\n".join(lines)


def paths_display(summary: dict[str, Any], key: str) -> str:
    value = (summary.get("paths") or {}).get(key)
    return str(value) if value else "—"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--canonical", required=True)
    parser.add_argument("--edited-counts", required=True)
    parser.add_argument("--source-export", default=None)
    parser.add_argument("--rebuild-canonical", default=None)
    parser.add_argument("--discovery-summary", default=None)
    parser.add_argument("--parser-check-json", default=None)
    parser.add_argument("--verification-json", default=None)
    parser.add_argument("--date", default="2026-12-20")
    parser.add_argument("--boot", type=int, default=1000)
    parser.add_argument("--placebo-replicates", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=wra.BOOTSTRAP_SEED)
    parser.add_argument("--placebo-seed", type=int, default=wra.PLACEBO_SEED)
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--expected-sha", default=None)
    parser.add_argument("--expected-counts-sha", default=None)
    parser.add_argument("--edition", choices=("023", "024"), default="023")
    parser.add_argument("--report-title", default=None)
    parser.add_argument("--edition-tag", default="#023")
    parser.add_argument("--source-label", default="#021")
    parser.add_argument("--workdir", default="/home/localadm/projects/arch-mimicry")
    parser.add_argument("--config", default=None)
    parser.add_argument("--project-root", default=None)
    parser.add_argument("--catalog-db", default=None)
    parser.add_argument("--accepted-candidates", default=None)
    parser.add_argument("--manifest", default=None)
    parser.add_argument("--base-summary", default=None)
    parser.add_argument("--base-export", default=None)
    parser.add_argument("--base-manifest", default=None)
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
        _write_csv(Path(args.models_csv), MODEL_COLUMNS, _model_csv_rows(summary))
    if args.sparse_csv:
        _write_csv(Path(args.sparse_csv), SPARSE_COLUMNS, _sparse_csv_rows(summary))
    out_path = Path(args.out_md)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if args.edition == "024":
        rendered = render_report_expanded(summary)
    else:
        rendered = render_report(summary)
    out_path.write_text(rendered, encoding="utf-8")
    print(json.dumps({
        "rows": summary["inputs"]["model_rows"],
        "repos": summary["inputs"]["model_repos"],
        "summary": str(summary_path),
        "report": str(out_path),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
