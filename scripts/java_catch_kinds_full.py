#!/usr/bin/env python3
"""Full #028 recalc of Java catch kinds on the #026 model sample.

Subcommands:
  analyze      compute doses, new_gross, edited_in_place flags, old-column checks
               and Jev candidate pools on 1238 model rows / 140 repositories;
  models       fit #018/#026 FE, Mundlak and placebo models for the two new
               kinds and their common part (primary and without edited_in_place);
  jev-build    build the Jev sheet and exact prompts (seed 20261228);
  jev-label    label the sheet with jev-1.16 through OpenCode Go (cached);
  jev-summary  summarize Jev agreement and controls into JSON.

The clone cache and catalog are read-only; git runs with lazy fetch disabled.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import statistics
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
SRC = ROOT / "src"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import edited_in_place as ed  # noqa: E402
import fit_mimicry as fm  # noqa: E402
import java_catch_kinds as jck  # noqa: E402
import jev_prefilter as jp  # noqa: E402
import mimicry_analysis as ma  # noqa: E402
import precedent_similarity as ps  # noqa: E402
import wave1_canonical as wc  # noqa: E402
import within_repo_analysis as wra  # noqa: E402
from archmimicry.commits import RevFiles  # noqa: E402
from archmimicry.config import load_config  # noqa: E402
from archmimicry.owncode import non_code_segments_for_diff  # noqa: E402

TASK = "028"
NEW_KINDS = ("caught_not_rethrown", "broad_catch")
OLD_KINDS = ("swallowed_error", "deep_if")
ALL_KINDS = OLD_KINDS + NEW_KINDS
KIND_ATTR = {
    "swallowed_error": "swallowed",
    "deep_if": "deep_if",
    "caught_not_rethrown": "caught_not_rethrown",
    "broad_catch": "broad_catch",
}
SEED = 20261228
EXPECTED_ROWS = 1238
EXPECTED_REPOS = 140
DEFAULT_PREFIX = "data/mimicry/java_catch_kinds_full_2026-12-20"
DEFAULT_WORK = "tmp/wave9_028"
DEFAULT_CACHE = "/home/localadm/projects/arch-mimicry/tmp/wave7_026/cache/repos"
DEFAULT_CATALOG = "/home/localadm/projects/arch-mimicry/tmp/wave7_026/catalog.sqlite"
DEFAULT_CANONICAL = (
    "data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv"
)
DEFAULT_OLD_SUMMARY = (
    "data/mimicry/java_random_extended_2026-12-20_summary.json"
)
DEFAULT_CONFIG = "configs/java_random_026.yaml"
DEFAULT_CARDS = ROOT / "docs" / "research" / "jev_kind_cards_java_027.md"

ROW_COLUMNS = [
    "repo_id", "full_name", "sha", "committed_at", "added_own_lines",
    "files_touched", "touched_loc", "touched_parent_loc",
    "density_caught_not_rethrown", "density_broad_catch",
    "flag_caught_not_rethrown", "flag_broad_catch",
    "new_gross_caught_not_rethrown", "new_gross_broad_catch",
    "edited_in_place_caught_not_rethrown", "edited_in_place_broad_catch",
    "new_gross_without_edited_caught_not_rethrown",
    "new_gross_without_edited_broad_catch",
    "check_new_gross_swallowed_error", "check_new_gross_deep_if",
]
EDIT_COLUMNS = [
    "repo_id", "sha",
    "new_occurrences_caught_not_rethrown", "new_occurrences_broad_catch",
    "edited_in_place_caught_not_rethrown", "edited_in_place_broad_catch",
]
SHEET_COLUMNS = jck.SHEET_COLUMNS
MODEL_COLUMNS = [
    "sensitivity", "section", "estimate", "beta", "rr", "ci_lo", "ci_hi",
    "verdict", "events", "n_obs", "n_repos", "effective_repos",
    "bootstrap_failures", "placebo_median", "placebo_lo", "placebo_hi",
    "placebo_passed", "p_holm", "note",
]
NUMERIC_COLUMNS = (
    "added_own_lines", "files_touched", "touched_loc", "touched_parent_loc",
    "density_caught_not_rethrown", "density_broad_catch",
    "flag_caught_not_rethrown", "flag_broad_catch",
    "new_gross_caught_not_rethrown", "new_gross_broad_catch",
    "edited_in_place_caught_not_rethrown", "edited_in_place_broad_catch",
    "new_gross_without_edited_caught_not_rethrown",
    "new_gross_without_edited_broad_catch",
    "check_new_gross_swallowed_error", "check_new_gross_deep_if",
)


class FullError(RuntimeError):
    """Input data or frozen rule does not allow the #028 step."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _write_csv(path: Path, columns: Sequence[str],
               rows: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(columns), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row.get(column, "") for column in columns})


# ------------------------------------------------------------- Repo analysis

class RepoAnalyzer:
    """Own-code Java occurrences and counters for one repository (read-only)."""

    def __init__(self, repo_dir: Path, cfg: Any, full_name: str, timeout: int):
        self.repo_dir = repo_dir
        self.cfg = cfg
        self.full_name = full_name
        self.timeout = timeout
        self.revfiles = RevFiles(
            repo_dir, cfg, full_name, "java", timeout,
            non_code_segments_for_diff(), lazy_fetch=False,
        )
        self.shapes: dict[str, str] = {}
        self.tokens_by_fp: dict[str, tuple[str, ...]] = {}
        self.patterns: dict[str, ed._MyersPattern] = {}
        self._cache: dict[str, dict[str, Any]] = {}

    def analyze(self, rev: str) -> dict[str, Any]:
        if rev in self._cache:
            return self._cache[rev]
        blobs = self.revfiles.own_blobs(rev)
        self.revfiles.ensure_contents(list(blobs.values()))
        counters = {kind: Counter() for kind in ALL_KINDS}
        occurrences: dict[str, list[dict[str, Any]]] = {
            kind: [] for kind in NEW_KINDS
        }
        missing_blobs = 0
        for path in sorted(blobs):
            parsed = self.revfiles.parsed_blob(path, blobs[path])
            if parsed is None:
                missing_blobs += 1
                continue
            for kind in ALL_KINDS:
                for occ in getattr(parsed, KIND_ATTR[kind]):
                    counters[kind][occ.fingerprint] += 1
                    if kind in NEW_KINDS:
                        occurrences[kind].append({
                            "path": path,
                            "language": parsed.language,
                            "end_line": occ.end_line,
                            "line": occ.line,
                            "block_line": occ.block_line,
                            "block_end_line": occ.block_end_line,
                            "detail": occ.detail,
                            "fingerprint": occ.fingerprint,
                            "shape": occ.shape,
                        })
        result = {
            "counters": counters,
            "occurrences": occurrences,
            "blobs": blobs,
            "missing_blobs": missing_blobs,
        }
        self._cache[rev] = result
        return result

    def to_ps_occ(self, occ: dict[str, Any]) -> ps.Occ:
        tokens = ps._register_shape(
            occ["fingerprint"], occ["shape"], self.shapes, self.tokens_by_fp,
        )
        return ps.Occ(
            path=occ["path"], language=occ["language"], line=int(occ["line"]),
            block_line=int(occ["block_line"]),
            block_end_line=int(occ["block_end_line"]),
            detail=occ["detail"], fingerprint=occ["fingerprint"],
            size=len(tokens),
        )


def _touched_files_from_catalog(catalog: Path, repo_id: str,
                                sha: str) -> list[str]:
    return jck._touched_files_from_catalog(catalog, repo_id, sha)


def _added_from_hunks(hunks: Sequence[Any]) -> dict[str, set[int]]:
    added: dict[str, set[int]] = {}
    for path, path_hunks in hunks.items():
        lines = {
            line
            for hunk in path_hunks
            if hunk.new_count > 0
            for line in range(hunk.new_start, hunk.new_start + hunk.new_count)
        }
        if lines:
            added[path] = lines
    return added


def _edited_flags(analyzer: RepoAnalyzer, kind: str,
                  selected: list[dict[str, Any]],
                  pre_occ: list[dict[str, Any]],
                  hunks: dict[str, list[Any]]) -> list[int]:
    if not selected:
        return []
    parent_by_language: dict[str, list[ps.Occ]] = defaultdict(list)
    for occ in pre_occ:
        parent_occ = analyzer.to_ps_occ(occ)
        parent_by_language[parent_occ.language].append(parent_occ)
    flags: list[int] = []
    for occ in selected:
        query = analyzer.to_ps_occ(occ)
        nearest = ed._nearest_for_query_fast(
            kind, query, parent_by_language, analyzer.tokens_by_fp,
            analyzer.patterns,
        )
        edited, _mapped = ed._is_edited_in_place(
            nearest, query.path, query.block_line, query.block_end_line, hunks,
        )
        flags.append(1 if edited else 0)
    return flags


def _candidate(kind: str, row: dict[str, Any], parent: str,
               occ: dict[str, Any], ordinal: int) -> dict[str, Any]:
    candidate = {
        "stratum": kind,
        "kind": kind,
        "repo_id": row["repo_id"],
        "full_name": row["full_name"],
        "sha": row["sha"],
        "parent_sha": parent,
        "committed_at": row["committed_at"],
        "attribution_role": row["attribution_role"],
        "path": occ["path"],
        "language": occ["language"],
        "line": occ["line"],
        "block_line": occ["block_line"],
        "block_end_line": occ["block_end_line"],
        "detail": occ["detail"],
        "fingerprint": occ["fingerprint"],
    }
    candidate["key"] = jck._candidate_key(candidate, ordinal)
    return candidate


_GLOBALS: dict[str, Any] = {}


def _init_worker(config_path: str, timeout: int) -> None:
    _GLOBALS["config_path"] = config_path
    _GLOBALS["timeout"] = timeout
    _GLOBALS["cfg"] = load_config(Path(config_path))


def _analyze_row(row: dict[str, Any], analyzer: RepoAnalyzer,
                 repo_dir: Path, catalog: Path,
                 pools: dict[str, list[dict[str, Any]]],
                 validation: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    timeout = analyzer.timeout
    repo_id = str(row["repo_id"])
    sha = row["sha"]
    parent = wc._first_parent(repo_dir, sha, timeout)
    pre = analyzer.analyze(parent)
    post = analyzer.analyze(sha)
    hunks = ed._diff_hunks_readonly(repo_dir, sha, "java", timeout)
    added_by_file = _added_from_hunks(hunks)
    touched = _touched_files_from_catalog(catalog, repo_id, sha)
    own_parent = analyzer.revfiles.own_blobs(parent)
    touched_parent: set[str] = set()
    touched_parent_loc = 0
    for path in touched:
        if path not in own_parent:
            continue
        parent_text = analyzer.revfiles.content(parent, path)
        if parent_text is None:
            continue
        touched_parent.add(path)
        touched_parent_loc += jck._nonempty_lines(parent_text)
    touched_loc = int(float(row["touched_loc"]))
    if touched_parent_loc != touched_loc:
        validation["touched_loc_mismatches"].append({
            "repo_id": repo_id, "sha": sha,
            "computed": touched_parent_loc, "csv": touched_loc,
        })
    densities: dict[str, float] = {}
    new_gross: dict[str, int] = {}
    edited_counts: dict[str, int] = {}
    for kind in NEW_KINDS:
        pre_counter = pre["counters"][kind]
        post_counter = post["counters"][kind]
        diff_counts = post_counter - pre_counter
        new_count = sum(diff_counts.values())
        new_gross[kind] = new_count
        occ_touched = sum(
            1 for occ in pre["occurrences"][kind] if occ["path"] in touched_parent
        )
        densities[kind] = (
            1000.0 * occ_touched / touched_loc if touched_loc > 0 else 0.0
        )
        selected = jck._select_new_occurrences(
            kind, post["occurrences"][kind], pre_counter, post_counter,
            added_by_file,
        )
        if len(selected) != new_count:
            raise FullError(f"candidate count mismatch {repo_id}/{sha}/{kind}")
        flags = _edited_flags(
            analyzer, kind, selected, pre["occurrences"][kind], hunks,
        )
        edited_counts[kind] = sum(flags)
        for ordinal, occ in enumerate(selected):
            pools[kind].append(_candidate(kind, row, parent, occ, ordinal))
    old_sw = sum((post["counters"]["swallowed_error"]
                  - pre["counters"]["swallowed_error"]).values())
    old_deep = sum((post["counters"]["deep_if"]
                    - pre["counters"]["deep_if"]).values())
    if old_sw != int(float(row["new_gross_swallowed_error"])) or \
            old_deep != int(float(row["new_gross_deep_if"])):
        validation["old_new_gross_mismatches"].append({
            "repo_id": repo_id, "sha": sha,
            "computed": [old_sw, old_deep],
            "csv": [int(float(row["new_gross_swallowed_error"])),
                    int(float(row["new_gross_deep_if"]))],
        })
    if pre["missing_blobs"] or post["missing_blobs"]:
        validation["missing_own_blobs"].append({
            "repo_id": repo_id, "sha": sha,
            "parent": pre["missing_blobs"], "post": post["missing_blobs"],
        })
    controls = jck._control_catches(analyzer, sha, added_by_file)
    for ordinal, occ in enumerate(controls):
        pools["control"].append(_candidate("control", row, parent, occ, ordinal))
    return {
        "repo_id": repo_id,
        "full_name": row["full_name"],
        "sha": sha,
        "committed_at": row["committed_at"],
        "added_own_lines": int(float(row["added_own_lines"])),
        "files_touched": int(float(row["files_touched"])),
        "touched_loc": touched_loc,
        "touched_parent_loc": touched_parent_loc,
        "density_caught_not_rethrown": densities["caught_not_rethrown"],
        "density_broad_catch": densities["broad_catch"],
        "flag_caught_not_rethrown": int(densities["caught_not_rethrown"] > 0),
        "flag_broad_catch": int(densities["broad_catch"] > 0),
        "new_gross_caught_not_rethrown": new_gross["caught_not_rethrown"],
        "new_gross_broad_catch": new_gross["broad_catch"],
        "edited_in_place_caught_not_rethrown": edited_counts["caught_not_rethrown"],
        "edited_in_place_broad_catch": edited_counts["broad_catch"],
        "new_gross_without_edited_caught_not_rethrown": (
            new_gross["caught_not_rethrown"]
            - edited_counts["caught_not_rethrown"]),
        "new_gross_without_edited_broad_catch": (
            new_gross["broad_catch"] - edited_counts["broad_catch"]),
        "check_new_gross_swallowed_error": old_sw,
        "check_new_gross_deep_if": old_deep,
    }


def _analyze_repo(job: dict[str, Any]) -> dict[str, Any]:
    cfg = _GLOBALS["cfg"]
    timeout = _GLOBALS["timeout"]
    repo_dir = Path(job["cache"]) / job["repo_id"]
    analyzer = RepoAnalyzer(repo_dir, cfg, job["full_name"], timeout)
    pools: dict[str, list[dict[str, Any]]] = {
        **{kind: [] for kind in NEW_KINDS}, "control": [],
    }
    validation: dict[str, list[dict[str, Any]]] = {
        "touched_loc_mismatches": [],
        "old_new_gross_mismatches": [],
        "missing_own_blobs": [],
    }
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    for row in job["rows"]:
        try:
            rows.append(_analyze_row(
                row, analyzer, repo_dir, Path(job["catalog"]), pools,
                validation,
            ))
        except Exception as exc:  # recorded per row; non-zero exit on any error
            errors.append(
                f"repo {job['repo_id']} {row['sha']}: {type(exc).__name__}: {exc}"
            )
    return {
        "repo_id": job["repo_id"],
        "rows": rows,
        "pools": pools,
        "validation": validation,
        "errors": errors,
    }


def _rate(rows: Sequence[dict[str, Any]], ev_key: str) -> dict[str, Any]:
    events = sum(int(r[ev_key]) for r in rows)
    lines = sum(int(r["added_own_lines"]) for r in rows)
    return {
        "rows": len(rows), "events": events, "added_own_lines": lines,
        "events_per_1000_added": 1000.0 * events / lines if lines else 0.0,
    }


def _by_kind_descriptive(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    repo_ids = sorted({r["repo_id"] for r in rows}, key=int)
    for kind in NEW_KINDS:
        dens_key = f"density_{kind}"
        ev_key = f"new_gross_{kind}"
        ed_key = f"edited_in_place_{kind}"
        dense = [r for r in rows if float(r[dens_key]) > 0]
        ranges = []
        for repo_id in repo_ids:
            subset = [r for r in rows if r["repo_id"] == repo_id]
            values = [float(r[dens_key]) for r in subset]
            ranges.append({
                "repo_id": repo_id, "rows": len(subset),
                "min": min(values), "max": max(values),
                "range": max(values) - min(values),
                "rows_gt_zero": sum(1 for v in values if v > 0),
            })
        pos = _rate(dense, ev_key)
        zero = _rate([r for r in rows if float(r[dens_key]) == 0], ev_key)
        new_total = sum(int(r[ev_key]) for r in rows)
        edited_total = sum(int(r[ed_key]) for r in rows)
        output[kind] = {
            "rows": {
                "density_gt_zero_rows": len(dense),
                "density_gt_zero_share": len(dense) / len(rows),
                "new_gross_events": new_total,
                "event_rows": sum(1 for r in rows if int(r[ev_key]) > 0),
                "event_repos": len({r["repo_id"] for r in rows
                                    if int(r[ev_key]) > 0}),
                "edited_in_place": edited_total,
                "edited_share": edited_total / new_total if new_total else None,
                "edited_repos": len({r["repo_id"] for r in rows
                                     if int(r[ed_key]) > 0}),
            },
            "range": {
                "repos_with_range_gt_zero": sum(
                    1 for item in ranges if item["range"] > 0),
                "max_range": max((item["range"] for item in ranges), default=0.0),
                "by_repo": ranges,
            },
            "raw_contrast": {
                "exposed": pos, "unexposed": zero,
                "raw_rate_ratio": (
                    pos["events_per_1000_added"] / zero["events_per_1000_added"]
                    if zero["events_per_1000_added"] > 0 else None),
            },
        }
    return output


def cmd_analyze(args: argparse.Namespace) -> int:
    canonical_path = Path(args.canonical)
    canonical_rows = _read_csv(canonical_path)
    model_rows = [
        row for row in canonical_rows
        if row["attribution_role"] == "direct_agent"
        and int(float(row["touched_loc"])) > 0
    ]
    model_rows.sort(
        key=lambda r: (int(r["repo_id"]), r["committed_at"], r["sha"]),
    )
    repo_ids = sorted({r["repo_id"] for r in model_rows}, key=int)
    if len(model_rows) != EXPECTED_ROWS or len(repo_ids) != EXPECTED_REPOS:
        raise FullError(
            f"model rows {len(model_rows)} / repos {len(repo_ids)} != "
            f"{EXPECTED_ROWS} / {EXPECTED_REPOS}",
        )
    cache = Path(args.cache)
    for repo_id in repo_ids:
        if not (cache / repo_id).is_dir():
            raise FullError(f"clone missing: {cache / repo_id}")
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in model_rows:
        grouped[row["repo_id"]].append(row)
    jobs = [{
        "repo_id": repo_id,
        "full_name": grouped[repo_id][0]["full_name"],
        "rows": grouped[repo_id],
        "cache": str(cache),
        "catalog": str(Path(args.catalog)),
    } for repo_id in repo_ids]
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    config_resolved = str(Path(args.config).resolve())
    timeout = load_config(Path(args.config)).limits.git_timeout_seconds
    if args.workers <= 1:
        _init_worker(config_resolved, timeout)
        results = [_analyze_repo(job) for job in jobs]
    else:
        import multiprocessing

        context = multiprocessing.get_context("fork")
        with ProcessPoolExecutor(
            max_workers=args.workers, mp_context=context,
            initializer=_init_worker,
            initargs=(config_resolved, timeout),
        ) as pool:
            futures = [pool.submit(_analyze_repo, job) for job in jobs]
            for future in as_completed(futures):
                results.append(future.result())
    errors = sorted(
        f"repo {res['repo_id']}: {error}"
        for res in results for error in res["errors"]
    )
    row_by_key = {
        (str(r["repo_id"]), r["sha"]): r
        for res in results for r in res["rows"]
    }
    rows_out = [row_by_key[(row["repo_id"], row["sha"])] for row in model_rows]
    validation = {
        "touched_loc_mismatches": [],
        "old_new_gross_mismatches": [],
        "missing_own_blobs": [],
    }
    pools: dict[str, list[dict[str, Any]]] = {
        **{kind: [] for kind in NEW_KINDS}, "control": [],
    }
    for res in results:
        for key in validation:
            validation[key].extend(res["validation"][key])
        for key in pools:
            pools[key].extend(res["pools"][key])
    for key in pools:
        pools[key].sort(key=lambda item: (
            item["key"], item["path"], int(item["line"]),
        ))
    edited_rows = [{
        "repo_id": r["repo_id"],
        "sha": r["sha"],
        "new_occurrences_caught_not_rethrown": r["new_gross_caught_not_rethrown"],
        "new_occurrences_broad_catch": r["new_gross_broad_catch"],
        "edited_in_place_caught_not_rethrown": (
            r["edited_in_place_caught_not_rethrown"]),
        "edited_in_place_broad_catch": r["edited_in_place_broad_catch"],
    } for r in rows_out]
    prefix = Path(args.prefix)
    _write_csv(prefix.with_name(prefix.name + "_rows.csv"), ROW_COLUMNS, rows_out)
    _write_csv(
        prefix.with_name(prefix.name + "_edited_in_place.csv"),
        EDIT_COLUMNS, edited_rows,
    )
    summary: dict[str, Any] = {
        "task": TASK,
        "seed": SEED,
        "inputs": {
            "canonical": str(canonical_path),
            "canonical_sha256": _sha256(canonical_path),
            "catalog": str(Path(args.catalog)),
            "cache": str(cache),
            "config": str(Path(args.config).resolve()),
            "model_rows_expected": EXPECTED_ROWS,
            "model_repos_expected": EXPECTED_REPOS,
        },
        "sample": {
            "rows": len(rows_out),
            "repos": len(repo_ids),
            "added_own_lines": sum(int(r["added_own_lines"]) for r in rows_out),
            "touched_loc": sum(int(r["touched_loc"]) for r in rows_out),
            "density_common_gt_zero_rows": sum(
                1 for r in rows_out
                if sum(float(r[f"density_{k}"]) for k in NEW_KINDS) > 0),
        },
        "validation": validation,
        "errors": errors,
        "pools": {kind: len(items) for kind, items in pools.items()},
        "by_kind": _by_kind_descriptive(rows_out),
        "common": {
            "new_gross_events": sum(
                int(r[f"new_gross_{k}"]) for r in rows_out for k in NEW_KINDS),
            "edited_in_place": sum(
                int(r[f"edited_in_place_{k}"]) for r in rows_out
                for k in NEW_KINDS),
            "event_rows": sum(
                1 for r in rows_out
                if sum(int(r[f"new_gross_{k}"]) for k in NEW_KINDS) > 0),
            "event_repos": len({
                r["repo_id"] for r in rows_out
                if sum(int(r[f"new_gross_{k}"]) for k in NEW_KINDS) > 0
            }),
        },
    }
    summary_path = prefix.with_name(prefix.name + "_summary.json")
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (work / "candidates.json").write_text(
        json.dumps(pools, ensure_ascii=False, sort_keys=True), encoding="utf-8",
    )
    print(json.dumps({
        "rows": len(rows_out),
        "repos": len(repo_ids),
        "pools": summary["pools"],
        "validation": {
            "touched_loc_mismatches": len(validation["touched_loc_mismatches"]),
            "old_new_gross_mismatches": len(validation["old_new_gross_mismatches"]),
            "missing_own_blobs": len(validation["missing_own_blobs"]),
            "errors": len(errors),
        },
        "by_kind": {
            kind: {
                "density_gt_zero_rows": summary["by_kind"][kind]["rows"][
                    "density_gt_zero_rows"],
                "new_gross_events": summary["by_kind"][kind]["rows"][
                    "new_gross_events"],
                "edited_in_place": summary["by_kind"][kind]["rows"][
                    "edited_in_place"],
            } for kind in NEW_KINDS
        },
    }, ensure_ascii=False, indent=2, sort_keys=True))
    hard = (
        validation["touched_loc_mismatches"]
        or validation["old_new_gross_mismatches"]
        or validation["missing_own_blobs"]
        or errors
    )
    return 2 if hard else 0


# ------------------------------------------------------------------ Models

def _load_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in _read_csv(path):
        row: dict[str, Any] = dict(raw)
        for column in NUMERIC_COLUMNS:
            if column in row and row[column] != "":
                row[column] = float(row[column])
        rows.append(row)
    return rows


def _without_edited(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    output = []
    for row in rows:
        item = dict(row)
        for kind in NEW_KINDS:
            new = float(row[f"new_gross_{kind}"])
            edited = float(row[f"edited_in_place_{kind}"])
            if edited < 0 or new < 0 or edited > new:
                raise FullError(
                    f"edited_in_place exceeds new_gross for {row['repo_id']}/"
                    f"{row['sha']}/{kind}: {edited} > {new}",
                )
            item[f"new_gross_{kind}"] = new - edited
        output.append(item)
    return output


_PLACEBO_DATA: dict[str, Any] = {}


def _placebo_worker(task: tuple[int, int]) -> dict[str, float | None]:
    replicate, base_seed = task
    data = _PLACEBO_DATA
    kinds = tuple(data["kinds"])
    rng = random.Random(ma._placebo_seed(base_seed, replicate))
    n_rows = data["n_rows"]
    permuted = [None] * n_rows
    for repo_indices in data["repo_blocks"]:
        order = list(repo_indices)
        rng.shuffle(order)
        for target, source in zip(repo_indices, order):
            permuted[target] = data["raw_density"][source]
    x_common = []
    x_kind = []
    kind_index = {kind: index for index, kind in enumerate(kinds)}
    for index in range(n_rows):
        raw = permuted[index]
        covs = data["covariates"][index]
        x_common.append([math.log1p(sum(raw))] + covs)
        x_kind.append([
            math.log1p(raw[kind_index[kind]]) for kind in kinds
        ] + covs)
    result: dict[str, float | None] = {}
    common_names = ("density_total", "log_files_touched", "log_touched_loc")
    kind_names = tuple(f"density_{k}" for k in kinds) + (
        "log_files_touched", "log_touched_loc")
    try:
        fit = wra.fit_conditional_poisson_design(
            data["y_common"], x_common, common_names, data["offset"],
            data["repos"],
        )
        beta = fit.coefficient("density_total")
        result["common_rr"] = math.exp(beta * data["gap"])
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError,
            OverflowError, KeyError):
        result["common_rr"] = None
    for kind in kinds:
        try:
            fit = wra.fit_conditional_poisson_design(
                data["y_kind"][kind], x_kind, kind_names, data["offset"],
                data["repos"],
            )
            own = fit.coefficient(f"density_{kind}")
            share = 1.0 / (len(kinds) - 1)
            delta = own - share * sum(
                fit.coefficient(f"density_{other}")
                for other in kinds if other != kind
            )
            result[f"kind_{kind}_rr"] = math.exp(delta)
        except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError,
                OverflowError, KeyError):
            result[f"kind_{kind}_rr"] = None
    return result


def _placebo_aggregate(replicates: int, results: Sequence[dict[str, Any]],
                       observed: dict[str, float | None],
                       kinds: Sequence[str]) -> dict[str, Any]:
    output: dict[str, Any] = {
        "replicates": replicates,
        "keys": ["common_rr"] + [f"kind_{kind}_rr" for kind in kinds],
    }
    for key in output["keys"]:
        values = [float(item[key]) for item in results
                  if item.get(key) is not None]
        failures = replicates - len(values)
        observed_value = observed.get(key)
        if not values:
            output[key] = {
                "observed": observed_value, "failures": failures,
                "valid": 0, "passed": False, "reason": "no valid permutations",
            }
            continue
        lo, hi = fm.percentile_ci(values)
        median = statistics.median(values)
        passed = None
        if observed_value is not None:
            median_ok = 0.90 <= median <= 1.10
            outside = observed_value < lo or observed_value > hi
            passed = bool(median_ok and outside)
            reason = "passed" if passed else (
                "median outside [0.90,1.10]"
                if not median_ok else "observed inside central 95%")
        else:
            reason = "observed unavailable"
        output[key] = {
            "observed": observed_value, "median": median, "lo": lo, "hi": hi,
            "failures": failures, "valid": len(values), "passed": passed,
            "reason": reason,
        }
    return output


def _analyze_placebo(rows: Sequence[dict[str, Any]], *, gap: float,
                     observed: dict[str, float | None], replicates: int,
                     seed: int, workers: int,
                     kinds: Sequence[str] = NEW_KINDS) -> dict[str, Any]:
    global _PLACEBO_DATA
    kinds = tuple(kinds)
    repo_indices: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        repo_indices[str(row["repo_id"])].append(index)
    data = {
        "n_rows": len(rows),
        "kinds": kinds,
        "repo_blocks": [
            repo_indices[repo] for repo in sorted(repo_indices)
        ],
        "raw_density": [
            tuple(float(row[f"density_{kind}"]) for kind in kinds)
            for row in rows
        ],
        "covariates": [
            [math.log(float(row["files_touched"])),
             math.log(float(row["touched_loc"]))] for row in rows
        ],
        "offset": [math.log(float(row["added_own_lines"])) for row in rows],
        "repos": [str(row["repo_id"]) for row in rows],
        "y_common": [
            sum(float(row[f"new_gross_{kind}"]) for kind in kinds)
            for row in rows
        ],
        "y_kind": {
            kind: [float(row[f"new_gross_{kind}"]) for row in rows]
            for kind in kinds
        },
        "gap": gap,
    }
    _PLACEBO_DATA = data
    tasks = [(replicate, seed) for replicate in range(replicates)]
    try:
        if workers <= 1:
            results = [_placebo_worker(task) for task in tasks]
        else:
            import multiprocessing

            context = multiprocessing.get_context("fork")
            with context.Pool(processes=workers) as pool:
                results = pool.map(_placebo_worker, tasks, chunksize=2)
    finally:
        _PLACEBO_DATA = {}
    return _placebo_aggregate(replicates, results, observed, kinds)


def _holm_for_kind(entry: dict[str, Any], kind: str) -> float | None:
    pvals: dict[str, float | None] = {k: None for k in NEW_KINDS}
    pvals[kind] = entry.get("bootstrap_p_direction")
    return ma.holm_adjust(pvals, m=len(NEW_KINDS)).get(kind)


def _analyze_new(rows: Sequence[dict[str, Any]], *, gap: float, boot: int,
                 placebo_replicates: int, seed: int, placebo_seed: int,
                 workers: int) -> dict[str, Any]:
    common = wra.analyze_fe_common(
        rows, gap=gap, boot=boot, seed=seed, workers=workers,
        kinds=NEW_KINDS,
    )
    if common.get("available"):
        common["gap"] = gap
        if gap == 0:
            common["verdict_ci"] = common.get("verdict")
            common["verdict"] = None
            common["gap_zero"] = True
    mundlak_common = wra.analyze_mundlak_common(
        rows, gap=gap, boot=boot, seed=seed, workers=workers,
        kinds=NEW_KINDS,
    )
    kinds: dict[str, Any] = {}
    mundlak_kinds: dict[str, Any] = {}
    observed: dict[str, float | None] = {
        "common_rr": common.get("rr") if common.get("available") else None,
    }
    for kind in NEW_KINDS:
        kinds[kind] = wra.analyze_fe_kind(
            rows, kind, boot=boot, seed=seed, workers=workers,
            kinds=NEW_KINDS, sparse_kinds=NEW_KINDS,
        )
        mundlak_kinds[kind] = wra.analyze_mundlak_kind(
            rows, kind, boot=boot, seed=seed, workers=workers,
            kinds=NEW_KINDS, sparse_kinds=NEW_KINDS,
        )
        if kinds[kind].get("available"):
            observed[f"kind_{kind}_rr"] = kinds[kind]["rr"]
            kinds[kind]["p_holm"] = _holm_for_kind(kinds[kind], kind)
    placebo = _analyze_placebo(
        rows, gap=gap, observed=observed,
        replicates=placebo_replicates, seed=placebo_seed, workers=workers,
        kinds=NEW_KINDS,
    )
    return {
        "gap": gap,
        "common": common,
        "mundlak_common": mundlak_common,
        "kinds": kinds,
        "mundlak_kinds": mundlak_kinds,
        "placebo": placebo,
    }


def _slim_old_entry(entry: dict[str, Any] | None) -> dict[str, Any] | None:
    if not entry:
        return None
    keys = (
        "available", "error", "n_obs", "n_repos", "effective_repos", "events",
        "beta", "delta", "rr", "ci", "verdict", "verdict_eligible",
        "sparse_outcome", "sparse", "bootstrap_p_direction", "p_holm",
        "needs_verdict", "gap_zero",
    )
    output = {key: entry[key] for key in keys if key in entry}
    if isinstance(entry.get("bootstrap"), dict):
        output["bootstrap"] = {
            key: entry["bootstrap"].get(key)
            for key in ("replicates", "failures")
        }
    return output


def _old_026_comparison(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    combined = payload["subsets"]["combined"]
    models = combined["models"]
    return {
        "path": str(path),
        "sha256": _sha256(path),
        "settings": payload.get("settings"),
        "sample": combined.get("sample"),
        "q1": combined.get("q1"),
        "q3": combined.get("q3"),
        "gap": combined.get("gap"),
        "models": {
            sensitivity: {
                "common": _slim_old_entry(models[sensitivity].get("common")),
                "kinds": {
                    kind: _slim_old_entry(
                        (models[sensitivity].get("kinds") or {}).get(kind))
                    for kind in OLD_KINDS
                },
                "mundlak_common": _slim_old_entry(
                    models[sensitivity].get("mundlak_common")),
                "placebo": {
                    key: value for key, value in
                    (models[sensitivity].get("placebo") or {}).items()
                    if key in ("common_rr", "kind_swallowed_error_rr",
                               "kind_deep_if_rr")
                },
            }
            for sensitivity in ("primary", "without_edited")
        },
    }


def _edited_summary(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for kind in NEW_KINDS:
        new_total = sum(int(r[f"new_gross_{kind}"]) for r in rows)
        edited = sum(int(r[f"edited_in_place_{kind}"]) for r in rows)
        output[kind] = {
            "new_occurrences": new_total,
            "edited_in_place": edited,
            "share": edited / new_total if new_total else None,
            "repos": len({r["repo_id"] for r in rows
                          if int(r[f"edited_in_place_{kind}"]) > 0}),
        }
    new_common = sum(int(r[f"new_gross_{k}"]) for r in rows for k in NEW_KINDS)
    edited_common = sum(
        int(r[f"edited_in_place_{k}"]) for r in rows for k in NEW_KINDS)
    output["common"] = {
        "new_occurrences": new_common,
        "edited_in_place": edited_common,
        "share": edited_common / new_common if new_common else None,
        "repos": len({
            r["repo_id"] for r in rows
            if any(int(r[f"edited_in_place_{k}"]) > 0 for k in NEW_KINDS)
        }),
    }
    return output


def _model_rows_csv(summary: dict[str, Any]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    sensitivity_labels = {
        "primary": "primary", "without_edited": "without_edited",
    }
    for sensitivity in ("primary", "without_edited"):
        block = summary["models"][sensitivity]
        label = sensitivity_labels[sensitivity]
        common = block["common"]
        placebo = (block.get("placebo") or {}).get("common_rr", {})
        output.append({
            "sensitivity": label, "section": "common",
            "estimate": "density_total",
            "beta": common.get("beta"), "rr": common.get("rr"),
            "ci_lo": (common.get("ci") or {}).get("lo"), "ci_hi": (common.get("ci") or {}).get("hi"),
            "verdict": common.get("verdict"), "events": common.get("events"),
            "n_obs": common.get("n_obs"), "n_repos": common.get("n_repos"),
            "effective_repos": common.get("effective_repos"),
            "bootstrap_failures": (
                (common.get("bootstrap") or {}).get("failures")),
            "placebo_median": placebo.get("median"),
            "placebo_lo": placebo.get("lo"), "placebo_hi": placebo.get("hi"),
            "placebo_passed": placebo.get("passed"),
            "p_holm": None,
            "note": "Q3-Q1=0" if common.get("gap_zero") else "",
        })
        for kind in NEW_KINDS:
            entry = block["kinds"].get(kind, {})
            if entry.get("sparse_outcome") or not entry.get("available"):
                output.append({
                    "sensitivity": label, "section": "kind",
                    "estimate": kind,
                    "verdict": "sparse" if entry.get("sparse_outcome") else "unavailable",
                    "note": str(entry.get("error", "")),
                })
                continue
            placebo = (
                (block.get("placebo") or {}).get(f"kind_{kind}_rr", {})
            )
            ci = entry.get("ci") or {}
            output.append({
                "sensitivity": label, "section": "kind",
                "estimate": kind,
                "beta": entry.get("delta"), "rr": entry.get("rr"),
                "ci_lo": ci.get("lo"), "ci_hi": ci.get("hi"),
                "verdict": entry.get("verdict"), "events": entry.get("events"),
                "n_obs": entry.get("n_obs"), "n_repos": entry.get("n_repos"),
                "effective_repos": entry.get("effective_repos"),
                "bootstrap_failures": (
                    (entry.get("bootstrap") or {}).get("failures")),
                "placebo_median": placebo.get("median"),
                "placebo_lo": placebo.get("lo"),
                "placebo_hi": placebo.get("hi"),
                "placebo_passed": placebo.get("passed"),
                "p_holm": entry.get("p_holm"),
                "note": f"eligible={entry.get('verdict_eligible')}",
            })
    return output


def cmd_models(args: argparse.Namespace) -> int:
    rows = _load_rows(Path(args.rows))
    if len(rows) != EXPECTED_ROWS or len({r["repo_id"] for r in rows}) != EXPECTED_REPOS:
        raise FullError(
            f"rows {len(rows)} / repos {len({r['repo_id'] for r in rows})} "
            f"!= {EXPECTED_ROWS} / {EXPECTED_REPOS}",
        )
    rows_without = _without_edited(rows)
    q1, q3 = fm.quartiles(fm.common_exposure(rows, kinds=NEW_KINDS))
    gap = q3 - q1
    primary = _analyze_new(
        rows, gap=gap, boot=args.boot,
        placebo_replicates=args.placebo_replicates,
        seed=args.seed, placebo_seed=args.placebo_seed, workers=args.workers,
    )
    without = _analyze_new(
        rows_without, gap=gap, boot=args.boot,
        placebo_replicates=args.placebo_replicates,
        seed=args.seed, placebo_seed=args.placebo_seed, workers=args.workers,
    )
    summary_path = Path(args.summary)
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    summary["settings"] = {
        "boot": args.boot,
        "placebo_replicates": args.placebo_replicates,
        "seed": args.seed,
        "placebo_seed": args.placebo_seed,
        "workers": args.workers,
        "kinds": list(NEW_KINDS),
        "equivalence_band": list(fm.EQUIVALENCE_BAND),
        "sparse_outcome_events": fm.SPARSE_OUTCOME_EVENTS,
        "sparse_outcome_repos": fm.SPARSE_OUTCOME_REPOS,
        "sparse_cell_events": fm.SPARSE_CELL_EVENTS,
        "sparse_cell_repos": fm.SPARSE_CELL_REPOS,
        "seed_jev": SEED,
    }
    summary["gap"] = {"q1": q1, "q3": q3, "gap": gap}
    summary["models"] = {
        "primary": primary,
        "without_edited": without,
    }
    summary["edited_in_place"] = _edited_summary(rows)
    summary["sparse"] = {
        "primary": {
            kind: ma.sparse_info(
                rows, f"new_gross_{kind}", kinds=NEW_KINDS)
            for kind in NEW_KINDS
        },
        "without_edited": {
            kind: ma.sparse_info(
                rows_without, f"new_gross_{kind}", kinds=NEW_KINDS)
            for kind in NEW_KINDS
        },
    }
    if args.old_summary:
        summary["old_026"] = _old_026_comparison(Path(args.old_summary))
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    prefix = Path(args.prefix)
    _write_csv(
        prefix.with_name(prefix.name + "_models.csv"),
        MODEL_COLUMNS, _model_rows_csv(summary),
    )
    print(json.dumps({
        "gap": summary["gap"],
        "models": {
            sensitivity: {
                "common": {
                    key: summary["models"][sensitivity]["common"].get(key)
                    for key in ("available", "n_obs", "n_repos", "events",
                                "beta", "rr", "ci", "verdict",
                                "verdict_eligible")
                },
                "kinds": {
                    kind: {
                        key: summary["models"][sensitivity]["kinds"][kind].get(key)
                        for key in ("available", "sparse_outcome", "events",
                                    "delta", "rr", "ci", "verdict",
                                    "verdict_eligible", "p_holm")
                    }
                    for kind in NEW_KINDS
                },
            }
            for sensitivity in ("primary", "without_edited")
        },
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


# ---------------------------------------------------------------- Jev build

def _sample_candidates(pools: dict[str, list[dict[str, Any]]],
                       seed: int = SEED, per_kind: int = 20,
                       controls: int = 10) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for kind in NEW_KINDS:
        pool = sorted(
            pools.get(kind, []),
            key=lambda item: (
                hashlib.sha256(f"{seed}:{kind}:{item['key']}".encode("utf-8")).hexdigest(),
                item["key"],
            ),
        )
        selected.extend(pool[:per_kind])
    controls_sorted = sorted(
        pools.get("control", []),
        key=lambda item: (
            hashlib.sha256(f"{seed}:control:{item['key']}".encode("utf-8")).hexdigest(),
            item["key"],
        ),
    )
    selected.extend(controls_sorted[:controls])
    return selected


def _material_for(repo_dir: Path, parent: str, sha: str,
                  candidate: dict[str, Any], timeout: int) -> jp.Material:
    return jck._material_for(repo_dir, parent, sha, candidate, timeout)


def cmd_jev_build(args: argparse.Namespace) -> int:
    work = Path(args.work)
    pools = json.loads((work / "candidates.json").read_text(encoding="utf-8"))
    selected = _sample_candidates(pools, seed=SEED)
    cards = jck.load_java_cards(Path(args.cards))
    cfg = load_config(Path(args.config))
    timeout = cfg.limits.git_timeout_seconds
    cache = Path(args.cache)
    sheet_rows: list[dict[str, str]] = []
    prompt_records: list[dict[str, Any]] = []
    index = 0
    for candidate in selected:
        if candidate["stratum"] == "control":
            card_kinds = list(NEW_KINDS)
        else:
            card_kinds = [candidate["stratum"]]
        material = _material_for(
            cache / candidate["repo_id"], candidate["parent_sha"],
            candidate["sha"], candidate, timeout,
        )
        for kind in card_kinds:
            index += 1
            annotation_id = f"jcatchfull-{index:03d}"
            prompt = jp.build_kind_prompt(cards, kind, material)
            prompt_sha = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
            sheet_rows.append({
                "annotation_id": annotation_id,
                "stratum": candidate["stratum"],
                "kind": kind,
                "seed": str(SEED),
                "repo_id": candidate["repo_id"],
                "full_name": candidate["full_name"],
                "sha": candidate["sha"],
                "parent_sha": candidate["parent_sha"],
                "committed_at": candidate["committed_at"],
                "attribution_role": candidate["attribution_role"],
                "language": candidate["language"],
                "path": candidate["path"],
                "line": str(candidate["line"]),
                "block_line": str(candidate["block_line"]),
                "block_end_line": str(candidate["block_end_line"]),
                "detail": candidate["detail"],
                "fingerprint": candidate["fingerprint"],
                "model_provider": "opencode-go-1.16",
                "model_name": "jev-1.16",
                "model_label": "",
                "model_score": "",
                "model_p_clean": "",
                "model_p_unclear": "",
                "prompt_sha256": prompt_sha,
                "comment": "",
            })
            prompt_records.append({
                "annotation_id": annotation_id,
                "stratum": candidate["stratum"],
                "kind": kind,
                "repo_id": candidate["repo_id"],
                "sha": candidate["sha"],
                "prompt_version": "jev-java-catch-prompt-v1",
                "cards_sha": cards.sha,
                "prompt": prompt,
                "prompt_sha256": prompt_sha,
                "chars": len(prompt),
            })
    _write_csv(Path(args.out_sheet), SHEET_COLUMNS, sheet_rows)
    prompts_path = work / "jev_prompts.jsonl"
    prompts_path.parent.mkdir(parents=True, exist_ok=True)
    with prompts_path.open("w", encoding="utf-8") as fh:
        for record in prompt_records:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    counts = Counter((row["stratum"], row["kind"]) for row in sheet_rows)
    print(json.dumps({
        "sheet": str(args.out_sheet),
        "rows": len(sheet_rows),
        "cards_sha": cards.sha,
        "counts": {f"{s}/{k}": v for (s, k), v in sorted(counts.items())},
        "prompt_chars_total": sum(int(r["chars"]) for r in prompt_records),
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_jev_label(args: argparse.Namespace) -> int:
    sheet_path = Path(args.sheet)
    rows = _read_csv(sheet_path)
    prompts_path = Path(args.prompts)
    prompts: dict[str, dict[str, Any]] = {}
    for line in prompts_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            prompts[record["annotation_id"]] = record
    missing = [row["annotation_id"] for row in rows
               if row["annotation_id"] not in prompts]
    if missing:
        raise FullError(f"missing prompts for rows: {missing[:3]}")
    if args.dry_run:
        print(json.dumps({
            "dry_run": True,
            "rows": len(rows),
            "provider": args.provider,
            "model": jp.jev_judge.PROVIDERS[args.provider]["model"],
        }, ensure_ascii=False))
        return 0
    client = jp.JevClient(
        args.provider, cache_dir=Path(args.cache_dir),
        key_file=Path(args.key_file), timeout=args.timeout,
        max_attempts=args.max_attempts,
    )
    processed = 0
    for row in rows:
        record = prompts[row["annotation_id"]]
        answer = client.ask(record["prompt"])
        if answer is None:
            break
        probs = answer["probabilities"]
        row["model_label"] = answer["choice"]
        row["model_score"] = f"{float(probs.get('dirty', 0.0)):.4f}"
        row["model_p_clean"] = f"{float(probs.get('clean', 0.0)):.4f}"
        row["model_p_unclear"] = f"{float(probs.get('unclear', 0.0)):.4f}"
        row["model_provider"] = str(answer.get("provider", args.provider))
        row["model_name"] = str(answer.get("model", "jev-1.16"))
        processed += 1
    _write_csv(sheet_path, SHEET_COLUMNS, rows)
    print(json.dumps({
        "labeled": processed,
        "rows": len(rows),
        "summary": client.stats_summary(),
        "stop_reason": client.stop_reason,
    }, ensure_ascii=False, sort_keys=True))
    return 1 if client.stop_reason else 0


def cmd_jev_summary(args: argparse.Namespace) -> int:
    rows = _read_csv(Path(args.sheet))
    summary = jck.summarize_jev(rows)
    path = Path(args.out_json)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


# ------------------------------------------------------------------- CLI

def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    analyze = sub.add_parser("analyze")
    analyze.add_argument("--config", default=DEFAULT_CONFIG)
    analyze.add_argument("--cache", default=DEFAULT_CACHE)
    analyze.add_argument("--catalog", default=DEFAULT_CATALOG)
    analyze.add_argument("--canonical", default=DEFAULT_CANONICAL)
    analyze.add_argument("--prefix", default=DEFAULT_PREFIX)
    analyze.add_argument("--work", default=DEFAULT_WORK)
    analyze.add_argument("--workers", type=int, default=10)
    analyze.set_defaults(func=cmd_analyze)

    models = sub.add_parser("models")
    models.add_argument("--rows", default=DEFAULT_PREFIX + "_rows.csv")
    models.add_argument("--summary", default=DEFAULT_PREFIX + "_summary.json")
    models.add_argument("--prefix", default=DEFAULT_PREFIX)
    models.add_argument("--old-summary", default=DEFAULT_OLD_SUMMARY)
    models.add_argument("--boot", type=int, default=1000)
    models.add_argument("--placebo-replicates", type=int, default=1000)
    models.add_argument("--seed", type=int, default=20261219)
    models.add_argument("--placebo-seed", type=int, default=20261220)
    models.add_argument("--workers", type=int, default=10)
    models.set_defaults(func=cmd_models)

    build = sub.add_parser("jev-build")
    build.add_argument("--work", default=DEFAULT_WORK)
    build.add_argument("--config", default=DEFAULT_CONFIG)
    build.add_argument("--cache", default=DEFAULT_CACHE)
    build.add_argument("--cards", default=str(DEFAULT_CARDS))
    build.add_argument("--out-sheet", default=DEFAULT_PREFIX + "_jev.csv")
    build.set_defaults(func=cmd_jev_build)

    label = sub.add_parser("jev-label")
    label.add_argument("--sheet", default=DEFAULT_PREFIX + "_jev.csv")
    label.add_argument("--prompts", default=DEFAULT_WORK + "/jev_prompts.jsonl")
    label.add_argument("--cache-dir", default=DEFAULT_WORK + "/jev")
    label.add_argument("--provider", default="opencode-go-1.16")
    label.add_argument("--key-file", default=str(Path.home() / ".config/jev/jev.env"))
    label.add_argument("--timeout", type=float, default=120.0)
    label.add_argument("--max-attempts", type=int, default=1)
    label.add_argument("--dry-run", action="store_true")
    label.set_defaults(func=cmd_jev_label)

    summary = sub.add_parser("jev-summary")
    summary.add_argument("--sheet", default=DEFAULT_PREFIX + "_jev.csv")
    summary.add_argument("--out-json", default=DEFAULT_PREFIX + "_jev_summary.json")
    summary.set_defaults(func=cmd_jev_summary)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
