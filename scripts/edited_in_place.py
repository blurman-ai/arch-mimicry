#!/usr/bin/env python3
"""Flag new_gross occurrences that edit an existing occurrence in place (#018).

Reuses the #008 extraction and nearest-precedent code: occurrences are
re-extracted from the frozen parent/commit snapshots, the fingerprint multiset
difference is reconciled with the export, and each new occurrence gets its
nearest parent precedent of the same kind and parse language.  An occurrence is
`edited_in_place` when that nearest precedent is in the same file and its parent
line range, mapped through the commit diff hunks, intersects the new occurrence
line range in the commit.

The clone cache is read-only: lazy fetch is disabled and missing blobs are
reported as errors instead of triggering network calls.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import precedent_similarity as ps  # noqa: E402
from archmimicry import git_ops  # noqa: E402
from archmimicry.commits import RevFiles  # noqa: E402
from archmimicry.config import load_config  # noqa: E402
from archmimicry.owncode import LANG_EXTENSIONS, non_code_segments_for_diff  # noqa: E402

KINDS = ("swallowed_error", "deep_if")
COUNT_COLUMNS = [
    "repo_id", "sha",
    "new_occurrences_swallowed_error", "new_occurrences_deep_if",
    "edited_in_place_swallowed_error", "edited_in_place_deep_if",
]
OCCURRENCE_COLUMNS = [
    "repo_id", "full_name", "sha", "parent_sha", "kind", "language",
    "path", "line", "block_line", "block_end_line", "fingerprint",
    "nearest_scope", "nearest_path", "nearest_line",
    "nearest_block_line", "nearest_block_end_line", "nearest_fingerprint",
    "local_file_distance", "local_dir_distance", "local_repo_distance",
    "mapped_parent_spans", "edited_in_place",
]
_GLOBALS: dict[str, Any] = {}


def _init_worker(config_path: str, timeout: int) -> None:
    _GLOBALS["config_path"] = config_path
    _GLOBALS["timeout"] = timeout


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise ValueError(f"{path}: empty CSV header")
        return list(reader)


def _write_csv(path: Path, columns: Sequence[str], rows: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(columns))
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in columns})


def _new_count(row: dict[str, str], kind: str) -> int:
    return int(float(row[f"new_gross_{kind}"]))


def _load_inputs(canonical: Path, repos_path: Path) -> tuple[list[dict[str, str]], dict[str, dict[str, str]]]:
    rows = [
        row for row in _read_csv(canonical)
        if row["attribution_role"] == "direct_agent"
    ]
    if not rows:
        raise ValueError(f"{canonical}: no direct_agent rows")
    repos = ps._load_repos(repos_path)
    for row in rows:
        repo = repos.get(row["repo_id"])
        if repo is None:
            raise ValueError(f"repo_id {row['repo_id']} is not an accepted repository")
        if repo["full_name"] != row["full_name"]:
            raise ValueError(f"repo {row['repo_id']}: full_name mismatch")
    return rows, repos


def _map_unchanged(old_start: int, old_end: int, new_start: int,
                   query_start: int, query_end: int) -> list[tuple[int, int]]:
    lo = max(query_start, old_start)
    hi = min(query_end, old_end)
    if lo > hi:
        return []
    shift = new_start - old_start
    return [(lo + shift, hi + shift)]


def map_parent_interval(old_start: int, old_end: int,
                        hunks: Sequence[git_ops.DiffHunk]) -> list[tuple[int, int]]:
    """Map a parent file line interval to commit line intervals through diff hunks."""
    if old_start > old_end or old_end < 1:
        return []
    ordered = sorted(hunks, key=lambda h: (h.old_start, h.new_start))
    spans: list[tuple[int, int]] = []
    prev_old_end = 0
    prev_new_end = 0
    for hunk in ordered:
        if hunk.old_count == 0:
            # Insertion after old line old_start (0 means before the first line).
            boundary = hunk.old_start
            if boundary >= prev_old_end + 1:
                spans.extend(_map_unchanged(
                    prev_old_end + 1, boundary, prev_new_end + 1,
                    old_start, old_end,
                ))
            prev_old_end = max(prev_old_end, boundary)
            prev_new_end = max(prev_new_end, hunk.new_start + hunk.new_count - 1)
            continue
        if hunk.old_start > prev_old_end + 1:
            spans.extend(_map_unchanged(
                prev_old_end + 1, hunk.old_start - 1, prev_new_end + 1,
                old_start, old_end,
            ))
        h_old_end = hunk.old_start + hunk.old_count - 1
        if hunk.new_count > 0 and old_start <= h_old_end and old_end >= hunk.old_start:
            spans.append((hunk.new_start, hunk.new_start + hunk.new_count - 1))
        prev_old_end = max(prev_old_end, h_old_end)
        prev_new_end = max(prev_new_end, hunk.new_start + hunk.new_count - 1)
    tail_start = prev_old_end + 1
    if old_end >= tail_start:
        spans.extend(_map_unchanged(
            tail_start, old_end, prev_new_end + 1, old_start, old_end,
        ))
    return sorted(set(spans))


def _spans_overlap(spans: Sequence[tuple[int, int]], start: int, end: int) -> bool:
    return any(lo <= end and hi >= start for lo, hi in spans)


def _is_edited_in_place(nearest: dict[str, Any], path: str,
                        block_line: int, block_end_line: int,
                        hunks_by_path: dict[str, list[git_ops.DiffHunk]]) -> tuple[bool, list[tuple[int, int]]]:
    if nearest.get("nearest_path") != path:
        return False, []
    old_start = nearest.get("nearest_block_line")
    old_end = nearest.get("nearest_block_end_line")
    if old_start is None or old_end is None:
        return False, []
    mapped = map_parent_interval(int(old_start), int(old_end),
                                 hunks_by_path.get(path, []))
    return _spans_overlap(mapped, block_line, block_end_line), mapped


def _diff_hunks_readonly(repo_dir: Path, sha: str, lang_group: str,
                         timeout: int) -> dict[str, list[git_ops.DiffHunk]]:
    specs = git_ops._pathspecs(
        list(LANG_EXTENSIONS[lang_group]), non_code_segments_for_diff(),
    )
    text = git_ops.run_git_text(
        ["diff", "--no-color", "--no-renames", "--unified=0", f"{sha}^", sha, "--", *specs],
        repo_dir, timeout, lazy_fetch=False,
    )
    return git_ops._parse_unified_zero(text).hunks


def _format_spans(spans: Sequence[tuple[int, int]]) -> str:
    return ";".join(f"{lo}-{hi}" for lo, hi in spans)


def _process_row(row: dict[str, str], repo: dict[str, str], repo_dir: Path,
                 revfiles: RevFiles, shapes: dict[str, str],
                 tokens_by_fp: dict[str, tuple[str, ...]],
                 occurrences: list[dict[str, Any]],
                 counts: dict[str, int]) -> None:
    expected = {kind: _new_count(row, kind) for kind in KINDS}
    if not any(expected.values()):
        return
    timeout = revfiles.timeout
    sha = row["sha"]
    parent = ps._first_parent(repo_dir, sha, timeout)
    pre = ps.collect_occurrences(revfiles, parent, shapes, tokens_by_fp)
    post = ps.collect_occurrences(revfiles, sha, shapes, tokens_by_fp)
    hunks_by_path = _diff_hunks_readonly(repo_dir, sha, repo["lang_group"], timeout)
    added_by_file = {
        path: {line for hunk in hunks if hunk.new_count > 0
               for line in range(hunk.new_start, hunk.new_start + hunk.new_count)}
        for path, hunks in hunks_by_path.items()
    }
    for kind in KINDS:
        pre_list = pre[kind]
        post_list = post[kind]
        pre_counter = Counter(occ.fingerprint for occ in pre_list)
        post_counter = Counter(occ.fingerprint for occ in post_list)
        selected = ps.select_new_occurrences(
            kind, post_list, pre_counter, post_counter, expected[kind],
            added_by_file,
        )
        counts[f"new_{kind}"] = len(selected)
        parent_by_language: dict[str, list[ps.Occ]] = defaultdict(list)
        for occ in pre_list:
            parent_by_language[occ.language].append(occ)
        for new_occ in selected:
            nearest = ps._nearest_for_query(
                kind, new_occ, parent_by_language, tokens_by_fp,
            )
            edited, mapped = _is_edited_in_place(
                nearest, new_occ.path, new_occ.block_line,
                new_occ.block_end_line, hunks_by_path,
            )
            counts[f"edited_{kind}"] += 1 if edited else 0
            occurrences.append({
                "repo_id": repo["id"],
                "full_name": repo["full_name"],
                "sha": sha,
                "parent_sha": parent,
                "kind": kind,
                "language": new_occ.language,
                "path": new_occ.path,
                "line": new_occ.line,
                "block_line": new_occ.block_line,
                "block_end_line": new_occ.block_end_line,
                "fingerprint": new_occ.fingerprint,
                "nearest_scope": nearest.get("nearest_scope", ""),
                "nearest_path": nearest.get("nearest_path") or "",
                "nearest_line": nearest.get("nearest_line") or "",
                "nearest_block_line": nearest.get("nearest_block_line") or "",
                "nearest_block_end_line": nearest.get("nearest_block_end_line") or "",
                "nearest_fingerprint": nearest.get("nearest_fingerprint") or "",
                "local_file_distance": nearest.get("local_file_distance"),
                "local_dir_distance": nearest.get("local_dir_distance"),
                "local_repo_distance": nearest.get("local_repo_distance"),
                "mapped_parent_spans": _format_spans(mapped),
                "edited_in_place": 1 if edited else 0,
            })


def process_repo(job: dict[str, Any]) -> dict[str, Any]:
    repo = job["repo"]
    repo_id = repo["id"]
    repo_dir = Path(job["cache"]) / str(repo_id)
    result: dict[str, Any] = {
        "repo_id": repo_id, "occurrences": [], "counts": [], "errors": [],
    }
    if not repo_dir.exists():
        result["errors"].append(f"repo {repo_id}: clone cache missing: {repo_dir}")
        return result
    cfg = load_config(Path(_GLOBALS["config_path"]))
    timeout = _GLOBALS["timeout"]
    revfiles = RevFiles(
        repo_dir, cfg, repo["full_name"], repo["lang_group"], timeout,
        non_code_segments_for_diff(), lazy_fetch=False,
    )
    shapes: dict[str, str] = {}
    tokens_by_fp: dict[str, tuple[str, ...]] = {}
    for row in job["rows"]:
        counts = {
            "new_swallowed_error": 0, "new_deep_if": 0,
            "edited_swallowed_error": 0, "edited_deep_if": 0,
        }
        try:
            _process_row(
                row, repo, repo_dir, revfiles, shapes, tokens_by_fp,
                result["occurrences"], counts,
            )
        except Exception as exc:  # recorded per row; non-zero exit if any error
            result["errors"].append(
                f"repo {repo_id} {row['sha']}: {type(exc).__name__}: {exc}"
            )
            continue
        result["counts"].append({
            "repo_id": repo_id,
            "sha": row["sha"],
            "new_occurrences_swallowed_error": counts["new_swallowed_error"],
            "new_occurrences_deep_if": counts["new_deep_if"],
            "edited_in_place_swallowed_error": counts["edited_swallowed_error"],
            "edited_in_place_deep_if": counts["edited_deep_if"],
        })
    return result


def _group_jobs(rows: list[dict[str, str]], repos: dict[str, dict[str, str]],
                cache: Path) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        if _new_count(row, "swallowed_error") > 0 or _new_count(row, "deep_if") > 0:
            grouped[row["repo_id"]].append(row)
    jobs: list[dict[str, Any]] = []
    for repo_id in sorted(grouped, key=int):
        repo = repos[repo_id]
        if not repo.get("lang_group"):
            raise ValueError(f"repo {repo_id}: accepted_candidates lacks lang_group")
        jobs.append({
            "repo": repo,
            "rows": sorted(grouped[repo_id], key=lambda r: r["sha"]),
            "cache": str(cache),
        })
    return jobs


def run(args: argparse.Namespace) -> dict[str, Any]:
    canonical = Path(args.canonical)
    rows, repos = _load_inputs(canonical, Path(args.repos))
    jobs = _group_jobs(rows, repos, Path(args.cache))
    if args.limit_repos:
        jobs = jobs[:args.limit_repos]
    results: list[dict[str, Any]] = []
    if args.workers <= 1:
        _init_worker(str(Path(args.config).resolve()), args.timeout)
        results = [process_repo(job) for job in jobs]
    else:
        import multiprocessing

        context = multiprocessing.get_context("fork")
        with ProcessPoolExecutor(
            max_workers=args.workers, mp_context=context,
            initializer=_init_worker,
            initargs=(str(Path(args.config).resolve()), args.timeout),
        ) as pool:
            futures = [pool.submit(process_repo, job) for job in jobs]
            for future in as_completed(futures):
                results.append(future.result())
    occurrences = [item for res in results for item in res["occurrences"]]
    occurrences.sort(key=lambda r: (
        int(r["repo_id"]), r["sha"], r["kind"], r["path"],
        int(r["block_line"]), int(r["line"]), r["fingerprint"],
    ))
    by_row = {(item["repo_id"], item["sha"]): item
              for res in results for item in res["counts"]}
    count_rows: list[dict[str, Any]] = []
    for row in sorted(rows, key=lambda r: (int(r["repo_id"]), r["sha"])):
        key = (row["repo_id"], row["sha"])
        entry = by_row.get(key)
        if entry is None and (_new_count(row, "swallowed_error") > 0
                              or _new_count(row, "deep_if") > 0):
            entry = {
                "repo_id": row["repo_id"], "sha": row["sha"],
                "new_occurrences_swallowed_error": "",
                "new_occurrences_deep_if": "",
                "edited_in_place_swallowed_error": "",
                "edited_in_place_deep_if": "",
            }
        if entry is None:
            entry = {
                "repo_id": row["repo_id"], "sha": row["sha"],
                "new_occurrences_swallowed_error": 0,
                "new_occurrences_deep_if": 0,
                "edited_in_place_swallowed_error": 0,
                "edited_in_place_deep_if": 0,
            }
        count_rows.append(entry)
    counts_path = Path(args.out_counts)
    occ_path = Path(args.out_dir) / "occurrences.csv"
    _write_csv(occ_path, OCCURRENCE_COLUMNS, occurrences)
    _write_csv(counts_path, COUNT_COLUMNS, count_rows)
    errors = [
        {"repo_id": res["repo_id"], "error": error}
        for res in sorted(results, key=lambda r: int(r["repo_id"]))
        for error in res["errors"]
    ]
    summary = {
        "canonical": str(canonical),
        "canonical_sha256": _sha256(canonical),
        "rows_total": len(rows),
        "rows_with_new": sum(
            1 for row in rows
            if _new_count(row, "swallowed_error") > 0
            or _new_count(row, "deep_if") > 0
        ),
        "repos_processed": len(jobs),
        "occurrences": len(occurrences),
        "new_occurrences": {
            kind: sum(1 for item in occurrences if item["kind"] == kind)
            for kind in KINDS
        },
        "edited_in_place": {
            kind: sum(1 for item in occurrences
                      if item["kind"] == kind and int(item["edited_in_place"]) == 1)
            for kind in KINDS
        },
        "edited_in_place_repos": {
            kind: len({item["repo_id"] for item in occurrences
                       if item["kind"] == kind and int(item["edited_in_place"]) == 1})
            for kind in KINDS
        },
        "counts_output": str(counts_path),
        "counts_sha256": _sha256(counts_path),
        "occurrences_output": str(occ_path),
        "occurrences_sha256": _sha256(occ_path),
        "errors": errors,
        "workers": args.workers,
    }
    Path(args.out_dir).mkdir(parents=True, exist_ok=True)
    summary_path = Path(args.out_dir) / "edited_in_place_summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return summary


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--canonical", required=True)
    parser.add_argument("--repos", required=True)
    parser.add_argument("--cache", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--out-counts", required=True)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--limit-repos", type=int, default=0)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    summary = run(args)
    return 0 if not summary["errors"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
