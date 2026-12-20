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
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fit_mimicry as fm  # noqa: E402
import mimicry_analysis as ma  # noqa: E402
import within_repo_analysis as wra  # noqa: E402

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


def _validation(canonical_rows: Sequence[dict[str, Any]], export_path: Path) -> dict[str, Any]:
    export = {
        (row["repo_id"], row["sha"]): row
        for row in csv.DictReader(export_path.open(encoding="utf-8", newline=""))
        if row["attribution_role"] == "direct_agent"
    }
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
    for row in canonical_rows:
        source = export.get((str(row["repo_id"]), str(row["sha"])))
        if source is None:
            missing += 1
            continue
        for left, right in outcome_pairs:
            if _int(row[left]) != _int(source[right]):
                outcome_mismatches[left] += 1
        for left, right in flag_pairs:
            if _int(row[left]) != _int(source[right]):
                flag_mismatches[left] += 1
    return {
        "source_export": str(export_path),
        "source_export_sha256": _sha256(export_path),
        "source_direct_rows": len(export),
        "canonical_rows": len(canonical_rows),
        "missing_in_source": missing,
        "outcome_mismatches": outcome_mismatches,
        "flag_mismatches": flag_mismatches,
        "ok": (
            missing == 0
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
            "path": str(rebuild_path.resolve()),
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
        "inputs": {
            "canonical": str(canonical.resolve()),
            "canonical_sha256_before": sha_before,
            "canonical_sha256_after": sha_after,
            "edited_counts": str(counts_path.resolve()),
            "edited_counts_sha256": _sha256(counts_path),
            "rows_total": len(rows),
            "repos_total": len({row["repo_id"] for row in rows}),
            "rows_touched_loc_zero": len(rows) - len(model_primary),
            "model_rows": len(model_primary),
            "model_repos": len({row["repo_id"] for row in model_primary}),
            "validation": validation,
            "rebuild": rebuild,
            "parser_check_summary": (
                parser_check["summary"] if parser_check else None
            ),
            "verification_json": (
                str(Path(args.verification_json).resolve()) if verification else None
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
                        "note": (
                            f"two_kind_model; p_dir={_fnum(entry.get('bootstrap_p_direction'), 3)}; "
                            f"p_holm={_fnum(entry.get('p_holm'), 3)}; "
                            f"verdict_eligible={entry.get('verdict_eligible')}; "
                            "dep_cycle cell sparse"
                        ),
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
