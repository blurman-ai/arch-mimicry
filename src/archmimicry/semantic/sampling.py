"""Deterministic frozen subsample selection and manual calibration sheet helpers."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from .config import SemanticConfig, load_semantic_config
from .context import validate_context_document


class SamplingError(RuntimeError):
    pass


STRATUM_PREDICATES = (
    "new_swallowed",
    "new_deep_if",
    "removed",
    "touched_existing_only",
    "cycle",
    "control",
)
STRATUM_COLUMNS = (
    "repo_id", "full_name", "sha", "committed_at", "lang_group", "attribution_role",
    "added_own_lines", "files_touched", "touched_loc",
    "new_gross_swallowed_error", "new_gross_deep_if", "new_gross_dep_cycle",
    "removed_swallowed_error", "removed_deep_if",
    "touched_existing_swallowed_error", "touched_existing_deep_if",
    "scc_grown", "edge_in_existing_scc",
    "density_swallowed_error", "density_deep_if", "density_dep_cycle",
)
MANIFEST_KEYS = frozenset({
    "manifest", "selection_version", "seed", "rule", "per_stratum", "strata",
    "strata_counts", "lang_counts", "rows", "sources", "human_labeled", "sheet",
    "contexts_file",
})
CONTEXT_ENTRY_KEYS = frozenset({
    "annotation_id", "repo_id", "full_name", "sha", "attribution_role", "context",
})
SHEET_COLUMNS = (
    "annotation_id", "claim", "allowed_values", "stratum", "seed", "selection_version",
    "repo_id", "full_name", "sha", "parent_sha", "committed_at", "lang_group",
    "attribution_role", "context_hash", "source_canonical_sha256",
    "human_label", "human_comment",
)
CALIBRATION_CLAIMS = {
    "created_debt": ("yes", "no", "uncertain"),
    "removed_debt": ("yes", "no", "uncertain"),
    "precedent_present": ("yes", "no", "uncertain"),
    "precedent_similarity": ("copy", "pattern", "unrelated", "uncertain"),
}


def _require_str(mapping: dict[str, Any], key: str, where: str) -> str:
    if key not in mapping:
        raise SamplingError(f"{where}: missing key {key!r}")
    value = mapping[key]
    if not isinstance(value, str) or not value:
        raise SamplingError(f"{where}.{key}: expected a non-empty string")
    return value


def _row_int(row: dict[str, str], key: str) -> int:
    if key not in row:
        raise SamplingError(f"row is missing required column {key!r}")
    try:
        return int(row[key])
    except ValueError as exc:
        raise SamplingError(f"row column {key!r} is not an integer: {row[key]!r}") from exc


def _row_str(row: dict[str, str], key: str) -> str:
    if key not in row:
        raise SamplingError(f"row is missing required column {key!r}")
    value = row[key]
    if not isinstance(value, str) or not value:
        raise SamplingError(f"row column {key!r} must be a non-empty string")
    return value


def stratum_for_row(row: dict[str, str]) -> str | None:
    """Assign one priority stratum; rows with touched_loc=0 have no parent context."""
    if _row_int(row, "touched_loc") <= 0:
        return None
    if _row_int(row, "new_gross_swallowed_error") > 0:
        return "new_swallowed"
    if _row_int(row, "new_gross_deep_if") > 0:
        return "new_deep_if"
    if _row_int(row, "removed_swallowed_error") + _row_int(row, "removed_deep_if") > 0:
        return "removed"
    if (_row_int(row, "touched_existing_swallowed_error")
            + _row_int(row, "touched_existing_deep_if")) > 0:
        return "touched_existing_only"
    if (_row_int(row, "new_gross_dep_cycle") + _row_int(row, "scc_grown")
            + _row_int(row, "edge_in_existing_scc")) > 0:
        return "cycle"
    return "control"


def selection_hash(seed: int, stratum: str, repo_id: str, sha: str) -> str:
    payload = f"{seed}:{stratum}:{repo_id}:{sha}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def select_subsample(
    rows: list[dict[str, str]],
    *,
    seed: int,
    per_stratum: int,
    strata: tuple[str, ...],
    main_repo_ids: set[int],
    holdout_repo_ids: set[int],
) -> list[dict[str, str]]:
    if not strata:
        raise SamplingError("strata list must not be empty")
    unknown = sorted(set(strata) - set(STRATUM_PREDICATES))
    if unknown:
        raise SamplingError(f"unknown strata: {', '.join(unknown)}")
    if per_stratum <= 0:
        raise SamplingError("per_stratum must be positive")
    if main_repo_ids & holdout_repo_ids:
        raise SamplingError("main and holdout repository sets overlap")
    pools: dict[str, list[dict[str, str]]] = {stratum: [] for stratum in strata}
    for row in rows:
        _validate_selection_row(row)
        if _row_str(row, "attribution_role") != "direct_agent":
            continue
        repo_id = _row_int(row, "repo_id")
        if repo_id in holdout_repo_ids:
            raise SamplingError(f"row repo {repo_id} belongs to the frozen holdout")
        if repo_id not in main_repo_ids:
            raise SamplingError(f"row repo {repo_id} is not in the wave-1 main manifest")
        stratum = stratum_for_row(row)
        if stratum is None or stratum not in pools:
            continue
        pools[stratum].append(row)
    selected: list[dict[str, str]] = []
    for stratum in strata:
        ordered = sorted(
            pools[stratum],
            key=lambda row: (
                selection_hash(seed, stratum, row["repo_id"], row["sha"]),
                _row_int(row, "repo_id"),
                row["sha"],
            ),
        )
        if len(ordered) < per_stratum:
            raise SamplingError(
                f"stratum {stratum!r} has {len(ordered)} candidates, need {per_stratum}"
            )
        for row in ordered[:per_stratum]:
            selected.append({
                **row,
                "annotation_id": "",
                "stratum": stratum,
                "selection_hash": selection_hash(seed, stratum, row["repo_id"], row["sha"]),
            })
    selected.sort(key=lambda row: (
        strata.index(row["stratum"]), row["selection_hash"],
        _row_int(row, "repo_id"), row["sha"],
    ))
    for index, row in enumerate(selected, start=1):
        row["annotation_id"] = f"S{index:03d}"
    return selected


def _validate_selection_row(row: dict[str, str]) -> None:
    int_columns = {
        "repo_id", "added_own_lines", "files_touched", "touched_loc",
        "new_gross_swallowed_error", "new_gross_deep_if", "new_gross_dep_cycle",
        "removed_swallowed_error", "removed_deep_if",
        "touched_existing_swallowed_error", "touched_existing_deep_if",
        "scc_grown", "edge_in_existing_scc",
    }
    for column in STRATUM_COLUMNS:
        if column in int_columns:
            _row_int(row, column)
        else:
            _row_str(row, column)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_canonical_csv(path: Path) -> tuple[list[dict[str, str]], str]:
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise SamplingError(f"{path}: empty CSV")
        missing = [column for column in STRATUM_COLUMNS if column not in reader.fieldnames]
        if missing:
            raise SamplingError(f"{path}: missing columns: {', '.join(missing)}")
        rows = list(reader)
    return rows, _sha256_file(path)


def read_wave1_ids(
    manifest_path: Path, holdout_path: Path,
) -> tuple[set[int], set[int], str, str]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    holdout = json.loads(holdout_path.read_text(encoding="utf-8"))
    main_ids: set[int] = set()
    for repo in manifest["repos"]:
        if repo["partition"] != "main":
            raise SamplingError(f"wave1 manifest repo {repo['id']} is not main")
        main_ids.add(int(repo["id"]))
    holdout_ids: set[int] = set()
    for repo in holdout["repos"]:
        if repo["partition"] != "deferred":
            raise SamplingError(f"wave1 holdout repo {repo['id']} is not deferred")
        holdout_ids.add(int(repo["id"]))
    return (
        main_ids, holdout_ids, _sha256_file(manifest_path), _sha256_file(holdout_path),
    )


def enrich_selected_rows(
    selected: list[dict[str, str]],
    *,
    context_builder: Callable[[dict[str, str]], dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    manifest_rows: list[dict[str, Any]] = []
    context_entries: list[dict[str, Any]] = []
    for row in selected:
        document = context_builder(row)
        manifest_rows.append({
            "annotation_id": row["annotation_id"],
            "stratum": row["stratum"],
            "selection_hash": row["selection_hash"],
            "repo_id": int(row["repo_id"]),
            "full_name": row["full_name"],
            "sha": row["sha"],
            "parent_sha": document["parent_sha"],
            "committed_at": row["committed_at"],
            "lang_group": row["lang_group"],
            "attribution_role": row["attribution_role"],
            "added_own_lines": int(row["added_own_lines"]),
            "files_touched": int(row["files_touched"]),
            "touched_loc": int(row["touched_loc"]),
            "new_gross_swallowed_error": int(row["new_gross_swallowed_error"]),
            "new_gross_deep_if": int(row["new_gross_deep_if"]),
            "new_gross_dep_cycle": int(row["new_gross_dep_cycle"]),
            "removed_swallowed_error": int(row["removed_swallowed_error"]),
            "removed_deep_if": int(row["removed_deep_if"]),
            "touched_existing_swallowed_error": int(row["touched_existing_swallowed_error"]),
            "touched_existing_deep_if": int(row["touched_existing_deep_if"]),
            "scc_grown": int(row["scc_grown"]),
            "edge_in_existing_scc": int(row["edge_in_existing_scc"]),
            "context_hash": document["context_hash"],
            "context_chars": document["total_chars"],
            "context_estimated_tokens": document["estimated_tokens"],
        })
        context_entries.append({
            "annotation_id": row["annotation_id"],
            "repo_id": int(row["repo_id"]),
            "full_name": row["full_name"],
            "sha": row["sha"],
            "attribution_role": row["attribution_role"],
            "context": document,
        })
    return manifest_rows, context_entries


def build_manifest_document(
    *,
    cfg: SemanticConfig,
    manifest_rows: list[dict[str, Any]],
    canonical_sha256: str,
    canonical_rows_total: int,
    wave1_manifest_sha256: str,
    wave1_holdout_sha256: str,
    main_repo_count: int,
    holdout_repo_count: int,
    strata_counts: dict[str, int],
) -> dict[str, Any]:
    strata = list(cfg.subsample.strata)
    from collections import Counter
    lang_counts: Counter[str] = Counter()
    for row in manifest_rows:
        lang_counts[row["lang_group"]] += 1
    rule = (
        "direct_agent rows of the frozen #003/#006/#012 wave-1 canonical export with "
        "touched_loc>0 and repo in wave1 main manifest (deferred holdout excluded); "
        "rows are assigned by priority to strata new_swallowed, new_deep_if, removed, "
        "touched_existing_only, cycle, control; within each stratum order by "
        "sha256(seed:stratum:repo_id:sha) and take per_stratum rows"
    )
    sources = {
        "canonical_export": "data/corpora/wave1/canonical_012/commit_samples_canonical.csv",
        "canonical_sha256": canonical_sha256,
        "canonical_rows_total": canonical_rows_total,
        "wave1_manifest": "data/samples/wave1_manifest.json",
        "wave1_manifest_sha256": wave1_manifest_sha256,
        "wave1_main_repo_count": main_repo_count,
        "wave1_holdout_manifest": "data/samples/wave1_holdout.json",
        "wave1_holdout_sha256": wave1_holdout_sha256,
        "wave1_holdout_repo_count": holdout_repo_count,
        "wave1_holdout_rows_used": 0,
        "pilot_artifacts_modified": False,
    }
    return {
        "manifest": "semantic_calibration",
        "selection_version": cfg.subsample.version,
        "seed": cfg.subsample.seed,
        "rule": rule,
        "per_stratum": cfg.subsample.per_stratum,
        "strata": strata,
        "strata_counts": strata_counts,
        "lang_counts": {key: lang_counts[key] for key in sorted(lang_counts)},
        "rows": manifest_rows,
        "sources": sources,
        "human_labeled": 0,
        "sheet": "calibration_sheet.csv",
        "contexts_file": "contexts.jsonl",
    }


def write_manifest(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def load_manifest(path: Path) -> dict[str, Any]:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or set(document) != MANIFEST_KEYS:
        raise SamplingError(f"{path}: manifest has missing or unknown keys")
    if not isinstance(document["rows"], list) or not document["rows"]:
        raise SamplingError(f"{path}: manifest rows must be a non-empty list")
    seen: set[str] = set()
    for row in document["rows"]:
        annotation_id = _require_str(row, "annotation_id", "manifest.rows[]")
        if annotation_id in seen:
            raise SamplingError(f"{path}: duplicate annotation_id {annotation_id}")
        seen.add(annotation_id)
        for key in (
            "stratum", "selection_hash", "full_name", "sha", "parent_sha",
            "committed_at", "lang_group", "attribution_role", "context_hash",
        ):
            _require_str(row, key, f"manifest.{annotation_id}")
        for key in ("repo_id", "added_own_lines", "files_touched", "touched_loc",
                    "context_chars", "context_estimated_tokens"):
            if not isinstance(row[key], int) or isinstance(row[key], bool):
                raise SamplingError(f"manifest.{annotation_id}.{key}: expected int")
    return document


def write_contexts_jsonl(path: Path, entries: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        for entry in entries
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_contexts_jsonl(path: Path) -> dict[str, dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {}
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            raise SamplingError(f"{path}:{line_no}: empty line")
        entry = json.loads(line)
        if not isinstance(entry, dict) or set(entry) != CONTEXT_ENTRY_KEYS:
            raise SamplingError(f"{path}:{line_no}: unexpected context entry keys")
        annotation_id = _require_str(entry, "annotation_id", f"{path}:{line_no}")
        if annotation_id in entries:
            raise SamplingError(f"{path}:{line_no}: duplicate annotation_id {annotation_id}")
        validate_context_document(entry["context"])
        entries[annotation_id] = entry
    return entries


def build_sheet_rows(
    manifest: dict[str, Any],
    *,
    source_canonical_sha256: str,
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for item in manifest["rows"]:
        for claim, allowed in CALIBRATION_CLAIMS.items():
            rows.append({
                "annotation_id": item["annotation_id"],
                "claim": claim,
                "allowed_values": "|".join(allowed),
                "stratum": item["stratum"],
                "seed": str(manifest["seed"]),
                "selection_version": manifest["selection_version"],
                "repo_id": str(item["repo_id"]),
                "full_name": item["full_name"],
                "sha": item["sha"],
                "parent_sha": item["parent_sha"],
                "committed_at": item["committed_at"],
                "lang_group": item["lang_group"],
                "attribution_role": item["attribution_role"],
                "context_hash": item["context_hash"],
                "source_canonical_sha256": source_canonical_sha256,
                "human_label": "",
                "human_comment": "",
            })
    return rows


def guard_existing_sheet(path: Path, force: bool) -> None:
    if force or not path.exists():
        return
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if any((row["human_label"] or "").strip() or (row["human_comment"] or "").strip()
           for row in rows):
        raise SamplingError(
            f"refusing to overwrite human annotations in {path}; use --force"
        )


def write_sheet(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(SHEET_COLUMNS))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def write_freeze_artifacts(
    *,
    out_dir: Path,
    cfg: SemanticConfig,
    canonical_path: Path,
    wave1_manifest_path: Path,
    wave1_holdout_path: Path,
    context_builder: Callable[[dict[str, str]], dict[str, Any]],
    force: bool = False,
) -> dict[str, Any]:
    sheet_path = out_dir / "calibration_sheet.csv"
    guard_existing_sheet(sheet_path, force)
    rows, canonical_sha = read_canonical_csv(canonical_path)
    main_ids, holdout_ids, manifest_sha, holdout_sha = read_wave1_ids(
        wave1_manifest_path, wave1_holdout_path,
    )
    selected = select_subsample(
        rows,
        seed=cfg.subsample.seed,
        per_stratum=cfg.subsample.per_stratum,
        strata=cfg.subsample.strata,
        main_repo_ids=main_ids,
        holdout_repo_ids=holdout_ids,
    )
    strata_counts = {
        stratum: sum(
            1 for row in rows
            if _row_str(row, "attribution_role") == "direct_agent"
            and stratum_for_row(row) == stratum
        )
        for stratum in cfg.subsample.strata
    }
    manifest_rows, context_entries = enrich_selected_rows(
        selected, context_builder=context_builder,
    )
    manifest = build_manifest_document(
        cfg=cfg,
        manifest_rows=manifest_rows,
        canonical_sha256=canonical_sha,
        canonical_rows_total=len(rows),
        wave1_manifest_sha256=manifest_sha,
        wave1_holdout_sha256=holdout_sha,
        main_repo_count=len(main_ids),
        holdout_repo_count=len(holdout_ids),
        strata_counts=strata_counts,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    write_manifest(out_dir / "subsample_manifest.json", manifest)
    write_contexts_jsonl(out_dir / "contexts.jsonl", context_entries)
    write_sheet(sheet_path, build_sheet_rows(manifest, source_canonical_sha256=canonical_sha))
    return manifest
