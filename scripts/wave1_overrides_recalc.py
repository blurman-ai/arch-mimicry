#!/usr/bin/env python3
"""Recalculate the canonical wave-1 export for project-specific overrides (#019).

The frozen #006 export and catalog remain as historical artifacts.  For the
repositories named in ``cfg.overrides`` this script re-derives, from the
read-only clone cache and snapshots, every per-commit value that depends on
file classification (added own lines, touched files/LOC, densities/rings and
counter outcomes), using the same code path as commit sampling.  Rows whose
incoming diff only touches files now classified as non-own are dropped from the
recalculated sample (sampling requires added_own_lines > 0).

All git calls disable lazy fetch: the clone cache is read-only.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import wave1_canonical as wc  # noqa: E402
from archmimicry.commits import RevFiles  # noqa: E402
from archmimicry.config import load_config  # noqa: E402
from archmimicry.owncode import non_code_segments_for_diff  # noqa: E402

KINDS = wc.KINDS


class OverridesRecalcError(RuntimeError):
    """Inputs do not allow applying overrides to the frozen canonical export."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise OverridesRecalcError(f"{path}: empty CSV")
        return list(reader.fieldnames), list(reader)


def _write_csv(path: Path, columns: Sequence[str], rows: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(columns))
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row[column] for column in columns})


def _outcome_totals(rows: Sequence[dict[str, Any]], keys: Sequence[str]) -> dict[str, int]:
    totals = {}
    for kind in KINDS:
        totals[f"new_gross_{kind}"] = int(sum(float(r[f"new_gross_{kind}"]) for r in rows))
        totals[f"removed_{kind}"] = int(sum(float(r[f"removed_{kind}"]) for r in rows))
        totals[f"touched_existing_{kind}"] = int(
            sum(float(r[f"touched_existing_{kind}"]) for r in rows)
        )
    return totals


def recalc(args: argparse.Namespace) -> dict[str, Any]:
    canonical_path = Path(args.canonical)
    columns, raw_rows = _read_csv(canonical_path)
    if columns != wc.OUTPUT_COLUMNS:
        # Accept the frozen export order but require all planned columns.
        missing = set(wc.OUTPUT_COLUMNS) - set(columns)
        if missing:
            raise OverridesRecalcError(f"canonical export misses columns: {sorted(missing)}")
    cfg = load_config(Path(args.config))
    override_repos = set(cfg.overrides)
    if not override_repos:
        raise OverridesRecalcError(f"{args.config} has no overrides")
    repos: dict[str, dict[str, str]] = {}
    with Path(args.repos).open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            repos[row["id"]] = row
    by_repo: dict[str, list[dict[str, Any]]] = {}
    for row in raw_rows:
        if row["full_name"] in override_repos:
            by_repo.setdefault(row["repo_id"], []).append(row)
    unknown = override_repos - {row["full_name"] for row in raw_rows}
    if unknown:
        raise OverridesRecalcError(f"override repos not present in canonical: {sorted(unknown)}")
    timeout = args.timeout
    cache = Path(args.cache)
    replacements: dict[tuple[str, str], dict[str, Any]] = {}
    dropped: set[tuple[str, str]] = set()
    repo_summaries: list[dict[str, Any]] = []
    for repo_id in sorted(by_repo, key=int):
        old_rows = by_repo[repo_id]
        full_name = old_rows[0]["full_name"]
        meta = repos.get(repo_id)
        if meta is None:
            raise OverridesRecalcError(f"repo {repo_id} missing in repos file")
        lang_group = meta["lang_group"]
        repo_dir = cache / repo_id
        if not repo_dir.exists():
            raise OverridesRecalcError(f"clone cache missing for repo {repo_id}: {repo_dir}")
        revfiles = RevFiles(
            repo_dir, cfg, full_name, lang_group, timeout,
            non_code_segments_for_diff(), lazy_fetch=False,
        )
        stats_cache: dict[tuple[str, str], wc.FileStats] = {}
        spans_cache: dict[tuple[str, str], tuple[tuple[int, int], ...]] = {}
        tree_cache: dict[str, dict[str, str]] = {}
        new_rows: list[dict[str, Any]] = []
        changed_rows = 0
        field_changes: Counter[str] = Counter()
        dropped_rows: list[str] = []
        for old in old_rows:
            sha = old["sha"]
            recomputed = wc.recompute_commit_for_overrides(
                revfiles, repo_dir, sha, cfg, full_name, lang_group, timeout,
            )
            if recomputed is None or recomputed["added_own_lines"] <= 0:
                dropped.add((repo_id, sha))
                dropped_rows.append(sha)
                continue
            touched = recomputed["touched_files"]
            touched_dirs = {p.rsplit("/", 1)[0] if "/" in p else "." for p in touched}
            view = wc._revision_view(
                repo_dir, recomputed["parent_sha"], set(touched), touched_dirs,
                stats_cache, spans_cache, tree_cache, cfg, full_name, lang_group, timeout,
            )
            hunks = wc._diff_hunks(repo_dir, sha, lang_group, timeout)
            feature = wc._commit_features(
                repo_id, lang_group, sha, recomputed["added_own_lines"],
                touched, hunks, view,
            )
            meta_row = {
                "full_name": old["full_name"],
                "committed_at": old["committed_at"],
                "attribution_kind": old["attribution_kind"],
                **{key: recomputed[key] for key in (
                    "new_gross_swallowed", "removed_swallowed",
                    "touched_existing_swallowed", "new_gross_deep_if",
                    "removed_deep_if", "touched_existing_deep_if",
                    "scc_new", "scc_grown", "edge_in_existing_scc",
                )},
            }
            row = wc._row_from_feature(feature, meta_row)
            row = {column: row[column] for column in wc.OUTPUT_COLUMNS}
            old_cmp = {column: old[column] for column in wc.OUTPUT_COLUMNS}
            new_cmp = {column: row[column] for column in wc.OUTPUT_COLUMNS}
            if any(str(old_cmp[c]) != str(new_cmp[c]) for c in wc.OUTPUT_COLUMNS):
                changed_rows += 1
                for c in wc.OUTPUT_COLUMNS:
                    if str(old_cmp[c]) != str(new_cmp[c]):
                        field_changes[c] += 1
            replacements[(repo_id, sha)] = row
            new_rows.append(row)
        before_totals = _outcome_totals(old_rows, wc.OUTPUT_COLUMNS)
        after_totals = _outcome_totals(new_rows, wc.OUTPUT_COLUMNS)
        repo_summaries.append({
            "repo_id": repo_id,
            "full_name": full_name,
            "rows_before": len(old_rows),
            "rows_after": len(new_rows),
            "rows_dropped": len(dropped_rows),
            "dropped_shas": dropped_rows,
            "rows_changed": changed_rows,
            "fields_changed": dict(sorted(field_changes.items())),
            "added_own_lines_before": int(sum(float(r["added_own_lines"]) for r in old_rows)),
            "added_own_lines_after": int(sum(float(r["added_own_lines"]) for r in new_rows)),
            "model_rows_before": sum(1 for r in old_rows if float(r["touched_loc"]) > 0),
            "model_rows_after": sum(1 for r in new_rows if float(r["touched_loc"]) > 0),
            "touched_loc_zero_before": sum(1 for r in old_rows if float(r["touched_loc"]) == 0),
            "touched_loc_zero_after": sum(1 for r in new_rows if float(r["touched_loc"]) == 0),
            "outcomes_before": before_totals,
            "outcomes_after": after_totals,
        })
    merged: list[dict[str, Any]] = []
    for old in raw_rows:
        key = (old["repo_id"], old["sha"])
        if key in dropped:
            continue
        if key in replacements:
            merged.append({c: str(replacements[key][c]) for c in columns})
        else:
            merged.append(old)
    merged.sort(key=lambda r: (int(r["repo_id"]), r["committed_at"], r["sha"]))
    out_path = Path(args.out)
    _write_csv(out_path, columns, merged)
    model_before = [r for r in raw_rows if float(r["touched_loc"]) > 0]
    model_after = [r for r in merged if float(r["touched_loc"]) > 0]
    summary = {
        "task": "#019",
        "date": args.date,
        "frozen_canonical": str(canonical_path.resolve()),
        "frozen_canonical_sha256": _sha256(canonical_path),
        "export": str(Path(args.export).resolve()),
        "export_sha256": _sha256(Path(args.export)),
        "config": str(Path(args.config).resolve()),
        "config_sha256": _sha256(Path(args.config)),
        "overrides": cfg.overrides,
        "repos": repo_summaries,
        "totals": {
            "rows_before": len(raw_rows),
            "rows_after": len(merged),
            "rows_dropped": len(dropped),
            "rows_changed": sum(r["rows_changed"] for r in repo_summaries),
            "model_rows_before": len(model_before),
            "model_rows_after": len(model_after),
            "model_repos_before": len({r["repo_id"] for r in model_before}),
            "model_repos_after": len({r["repo_id"] for r in model_after}),
            "added_own_lines_before": int(sum(float(r["added_own_lines"]) for r in raw_rows)),
            "added_own_lines_after": int(sum(float(r["added_own_lines"]) for r in merged)),
            "outcomes_before": _outcome_totals(raw_rows, wc.OUTPUT_COLUMNS),
            "outcomes_after": _outcome_totals(merged, wc.OUTPUT_COLUMNS),
        },
        "output": str(out_path.resolve()),
        "output_sha256": _sha256(out_path),
    }
    if args.summary:
        Path(args.summary).parent.mkdir(parents=True, exist_ok=True)
        Path(args.summary).write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return summary


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--canonical", required=True)
    parser.add_argument("--export", required=True)
    parser.add_argument("--repos", required=True)
    parser.add_argument("--cache", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--summary", default=None)
    parser.add_argument("--date", default="2026-12-20")
    parser.add_argument("--timeout", type=int, default=180)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    recalc(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
