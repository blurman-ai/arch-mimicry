#!/usr/bin/env python3
"""Precedent similarity for #003 new_gross occurrences (#008).

For every new_gross occurrence in a #003 v2 commit_samples export, find the
nearest parent occurrence of the same kind and language (same shape language),
compare its tree-token distance with a size-matched random occurrence of the
same kind and language from another pilot repository, and summarize the share
closer than null by kind, role and proximity (file -> directory -> repository).

Commands:
  extract  re-extract occurrences from the pilot cache and export, compute local
           and null distances, write occurrences.csv, sensitivity.json, meta.json
           and the seed-selected review pairs CSV (pairs_v1).
  report   render the markdown report from extract artifacts.

Only git data and local files are read; no network LLM calls are made here.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import posixpath
import random
import statistics
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from archmimicry import git_ops
from archmimicry.commits import RevFiles
from archmimicry.config import load_config
from archmimicry.owncode import LANG_EXTENSIONS, non_code_segments_for_diff
from archmimicry.similarity import (
    METRIC_VERSION,
    PoolIndex,
    PoolOccurrence,
    bootstrap_share,
    distance_below,
    normalized_distance,
    pick_size_matched,
    tokenize_shape,
)

KINDS = ("swallowed_error", "deep_if")
ROLES = ("direct_agent", "inferred_agent", "human_proxy")
PAIRS_VERSION = "precedent-pairs-v1"
DEFAULT_SEED = 20261219
DEFAULT_N_BOOT = 1000
DEFAULT_PAIR_COUNT = 20
DEFAULT_NULL_REPEATS = 10
MAX_SNIPPET_LINES = 200
SPARSE_MIN_N = 20
SPARSE_MIN_REPOS = 10

REQUIRED_EXPORT_COLUMNS = (
    "repo_id", "full_name", "sha", "committed_at", "attribution_kind",
    "attribution_role", "new_gross_swallowed", "new_gross_deep_if",
)

OCCURRENCE_COLUMNS = [
    "repo_id", "full_name", "sha", "parent_sha", "committed_at",
    "attribution_kind", "attribution_role", "kind", "language", "path",
    "line", "block_line", "block_end_line", "detail", "fingerprint", "size",
    "fingerprint_in_parent", "parent_count_repo", "parent_count_dir",
    "parent_count_file", "parent_sizes_repo", "parent_sizes_dir",
    "parent_sizes_file", "local_file_distance", "local_dir_distance",
    "local_repo_distance", "nearest_scope", "nearest_path", "nearest_line",
    "nearest_block_line", "nearest_block_end_line", "nearest_fingerprint",
    "nearest_size", "null_repo_id", "null_full_name", "null_head_sha",
    "null_path", "null_line", "null_block_line", "null_block_end_line",
    "null_fingerprint", "null_size", "null_distance", "closer_than_null",
    "matched_null_repo_distance", "closer_than_matched_null_repo",
]

PAIR_COLUMNS = [
    "version", "seed", "pair_id", "kind", "language", "attribution_role",
    "repo_id", "full_name", "sha", "parent_sha", "committed_at",
    "new_path", "new_line", "new_block_line", "new_block_end_line",
    "new_fingerprint", "new_size", "new_code",
    "local_distance", "local_scope", "precedent_path", "precedent_line",
    "precedent_block_line", "precedent_block_end_line",
    "precedent_fingerprint", "precedent_size", "fingerprint_in_parent",
    "precedent_code", "null_repo_id", "null_full_name", "null_head_sha",
    "null_path", "null_line", "null_block_line", "null_block_end_line",
    "null_fingerprint", "null_size", "null_distance", "closer_than_null",
    "null_code", "human_label", "human_comment", "agent_review_label",
    "agent_review_note",
]


@dataclass(frozen=True)
class Occ:
    path: str
    language: str
    line: int
    block_line: int
    block_end_line: int
    detail: str
    fingerprint: str
    size: int


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise SystemExit(f"{path}: empty CSV header")
        return list(reader)


def _load_repos(path: Path) -> dict[str, dict[str, str]]:
    rows = _read_csv(path)
    accepted = {row["id"]: row for row in rows if row["status"] == "accepted"}
    if not accepted:
        raise SystemExit(f"{path}: no accepted repositories")
    return accepted


def _load_export(path: Path) -> list[dict[str, str]]:
    rows = _read_csv(path)
    if not rows:
        raise SystemExit(f"{path}: empty export")
    missing = [col for col in REQUIRED_EXPORT_COLUMNS if col not in rows[0]]
    if missing:
        raise SystemExit(f"{path}: missing columns: {', '.join(missing)}")
    return rows


def _register_shape(
    fingerprint: str,
    shape: str,
    shapes: dict[str, str],
    tokens_by_fp: dict[str, tuple[str, ...]],
) -> tuple[str, ...]:
    if not shape:
        raise ValueError(f"occurrence {fingerprint} has empty normalized shape")
    previous = shapes.get(fingerprint)
    if previous is None:
        shapes[fingerprint] = shape
    elif previous != shape:
        raise ValueError(f"fingerprint {fingerprint} has two different shapes")
    tokens = tokens_by_fp.get(fingerprint)
    if tokens is None:
        tokens = tokenize_shape(shape)
        tokens_by_fp[fingerprint] = tokens
    return tokens


def collect_occurrences(
    revfiles: RevFiles,
    rev: str,
    shapes: dict[str, str],
    tokens_by_fp: dict[str, tuple[str, ...]],
) -> dict[str, list[Occ]]:
    blobs = revfiles.own_blobs(rev)
    revfiles.ensure_contents(list(blobs.values()))
    result: dict[str, list[Occ]] = {kind: [] for kind in KINDS}
    for path in sorted(blobs):
        parsed = revfiles.parsed_blob(path, blobs[path])
        if parsed is None:
            continue
        for kind, occurrences in (
            ("swallowed_error", parsed.swallowed),
            ("deep_if", parsed.deep_if),
        ):
            for occurrence in occurrences:
                tokens = _register_shape(
                    occurrence.fingerprint, occurrence.shape, shapes, tokens_by_fp,
                )
                result[kind].append(Occ(
                    path=path,
                    language=parsed.language,
                    line=occurrence.line,
                    block_line=occurrence.block_line,
                    block_end_line=occurrence.block_end_line,
                    detail=occurrence.detail,
                    fingerprint=occurrence.fingerprint,
                    size=len(tokens),
                ))
    return result


def _first_parent(repo_dir: Path, sha: str, timeout: int) -> str:
    line = git_ops.run_git_text(
        ["rev-list", "--parents", "-n", "1", sha], repo_dir, timeout,
    ).strip()
    parts = line.split()
    if len(parts) != 2:
        raise ValueError(f"expected a single-parent commit, got {parts!r}")
    return parts[1]


def _diff_added_lines(
    repo_dir: Path, sha: str, lang_group: str, timeout: int,
) -> dict[str, set[int]]:
    changes = git_ops.diff_changes(
        repo_dir, sha, list(LANG_EXTENSIONS[lang_group]),
        non_code_segments_for_diff(), timeout,
    )
    return changes.added


def _span_touched(occ: Occ, added_by_file: dict[str, set[int]]) -> bool:
    lines = added_by_file.get(occ.path)
    if not lines:
        return False
    return any(occ.block_line <= number <= occ.block_end_line for number in lines)


def select_new_occurrences(
    kind: str,
    post_occurrences: list[Occ],
    pre_counter: Counter[str],
    post_counter: Counter[str],
    expected: int,
    added_by_file: dict[str, set[int]],
) -> list[Occ]:
    diff_counts = post_counter - pre_counter
    total = sum(diff_counts.values())
    if total != expected:
        raise ValueError(
            f"new_gross {kind} mismatch: extracted {total} != export {expected}"
        )
    selected: list[Occ] = []
    for fingerprint in sorted(diff_counts):
        needed = diff_counts[fingerprint]
        matches = [occ for occ in post_occurrences if occ.fingerprint == fingerprint]
        matches.sort(key=lambda occ: (
            0 if _span_touched(occ, added_by_file) else 1,
            occ.path, occ.block_line, occ.line, occ.detail,
        ))
        if len(matches) < needed:
            raise ValueError(f"selection underflow for {kind}: {fingerprint}")
        selected.extend(matches[:needed])
    return selected


def _nearest_in_scope(
    query_occ: Occ,
    query_tokens: tuple[str, ...],
    candidates: list[Occ],
    tokens_by_fp: dict[str, tuple[str, ...]],
) -> tuple[float | None, Occ | None]:
    if not candidates:
        return None, None
    best_by_fp: dict[str, Occ] = {}
    for occ in candidates:
        current = best_by_fp.get(occ.fingerprint)
        if current is None or (
            occ.path, occ.block_line, occ.line, occ.detail
        ) < (current.path, current.block_line, current.line, current.detail):
            best_by_fp[occ.fingerprint] = occ
    if query_occ.fingerprint in best_by_fp:
        return 0.0, best_by_fp[query_occ.fingerprint]
    ordered = sorted(best_by_fp.values(), key=lambda occ: (
        abs(occ.size - query_occ.size), occ.path, occ.block_line,
        occ.line, occ.detail, occ.fingerprint,
    ))
    best_distance: float | None = None
    best_occ: Occ | None = None
    for candidate in ordered:
        max_len = max(query_occ.size, candidate.size)
        if best_distance is None:
            distance = normalized_distance(query_tokens, tokens_by_fp[candidate.fingerprint])
        else:
            lower_bound = abs(query_occ.size - candidate.size) / max_len
            if lower_bound >= best_distance:
                continue
            distance = distance_below(
                query_tokens, tokens_by_fp[candidate.fingerprint], best_distance,
            )
            if distance >= best_distance:
                continue
        if best_distance is None or distance < best_distance:
            best_distance = distance
            best_occ = candidate
            if best_distance == 0.0:
                break
    return best_distance, best_occ


def _nearest_for_query(
    kind: str,
    query_occ: Occ,
    parent_by_language: dict[str, list[Occ]],
    tokens_by_fp: dict[str, tuple[str, ...]],
) -> dict[str, Any]:
    repo_candidates = parent_by_language.get(query_occ.language, [])
    file_candidates: list[Occ] = []
    dir_candidates: list[Occ] = []
    query_dir = posixpath.dirname(query_occ.path)
    for candidate in repo_candidates:
        if candidate.path == query_occ.path:
            file_candidates.append(candidate)
        if posixpath.dirname(candidate.path) == query_dir:
            dir_candidates.append(candidate)
    query_tokens = tokens_by_fp[query_occ.fingerprint]
    file_distance, file_ref = _nearest_in_scope(
        query_occ, query_tokens, file_candidates, tokens_by_fp,
    )
    dir_distance, dir_ref = _nearest_in_scope(
        query_occ, query_tokens, dir_candidates, tokens_by_fp,
    )
    repo_distance, repo_ref = _nearest_in_scope(
        query_occ, query_tokens, repo_candidates, tokens_by_fp,
    )
    nearest_scope = ""
    nearest_ref: Occ | None = None
    if repo_distance is not None:
        if file_distance is not None and file_distance <= repo_distance + 1e-12:
            nearest_scope, nearest_ref = "file", file_ref
        elif dir_distance is not None and dir_distance <= repo_distance + 1e-12:
            nearest_scope, nearest_ref = "dir", dir_ref
        else:
            nearest_scope, nearest_ref = "repo", repo_ref
    return {
        "parent_count_repo": len(repo_candidates),
        "parent_count_dir": len(dir_candidates),
        "parent_count_file": len(file_candidates),
        "parent_sizes_repo": [occ.size for occ in repo_candidates],
        "parent_sizes_dir": [occ.size for occ in dir_candidates],
        "parent_sizes_file": [occ.size for occ in file_candidates],
        "local_file_distance": file_distance,
        "local_dir_distance": dir_distance,
        "local_repo_distance": repo_distance,
        "nearest_scope": nearest_scope,
        "nearest_path": nearest_ref.path if nearest_ref else None,
        "nearest_line": nearest_ref.line if nearest_ref else None,
        "nearest_block_line": nearest_ref.block_line if nearest_ref else None,
        "nearest_block_end_line": nearest_ref.block_end_line if nearest_ref else None,
        "nearest_fingerprint": nearest_ref.fingerprint if nearest_ref else None,
        "nearest_size": nearest_ref.size if nearest_ref else None,
    }


def _process_row(
    row: dict[str, str],
    repo: dict[str, str],
    repo_dir: Path,
    revfiles: RevFiles,
    shapes: dict[str, str],
    tokens_by_fp: dict[str, tuple[str, ...]],
    queries: list[dict[str, Any]],
) -> None:
    expected = {
        "swallowed_error": int(row["new_gross_swallowed"]),
        "deep_if": int(row["new_gross_deep_if"]),
    }
    if not any(expected.values()):
        return
    timeout = revfiles.timeout
    sha = row["sha"]
    parent = _first_parent(repo_dir, sha, timeout)
    pre_occurrences = collect_occurrences(revfiles, parent, shapes, tokens_by_fp)
    post_occurrences = collect_occurrences(revfiles, sha, shapes, tokens_by_fp)
    added_by_file = _diff_added_lines(repo_dir, sha, repo["lang_group"], timeout)
    for kind in KINDS:
        pre_list = pre_occurrences[kind]
        post_list = post_occurrences[kind]
        pre_counter = Counter(occ.fingerprint for occ in pre_list)
        post_counter = Counter(occ.fingerprint for occ in post_list)
        selected = select_new_occurrences(
            kind, post_list, pre_counter, post_counter, expected[kind],
            added_by_file,
        )
        if not selected:
            continue
        parent_by_language: dict[str, list[Occ]] = defaultdict(list)
        for occ in pre_list:
            parent_by_language[occ.language].append(occ)
        for new_occ in selected:
            nearest = _nearest_for_query(kind, new_occ, parent_by_language, tokens_by_fp)
            queries.append({
                "repo_id": repo["id"],
                "full_name": repo["full_name"],
                "sha": sha,
                "parent_sha": parent,
                "committed_at": row["committed_at"],
                "attribution_kind": row["attribution_kind"],
                "attribution_role": row["attribution_role"],
                "kind": kind,
                "language": new_occ.language,
                "path": new_occ.path,
                "line": new_occ.line,
                "block_line": new_occ.block_line,
                "block_end_line": new_occ.block_end_line,
                "detail": new_occ.detail,
                "fingerprint": new_occ.fingerprint,
                "size": new_occ.size,
                "fingerprint_in_parent": pre_counter.get(new_occ.fingerprint, 0),
                **nearest,
            })


def process_repo(job: dict[str, Any]) -> dict[str, Any]:
    repo = job["repo"]
    repo_id = repo["id"]
    repo_dir = Path(job["cache"]) / str(repo_id)
    result: dict[str, Any] = {
        "repo_id": repo_id,
        "pool": [],
        "queries": [],
        "shapes": {},
        "errors": [],
    }
    if not repo_dir.exists():
        result["errors"].append(f"repo {repo_id}: clone cache missing: {repo_dir}")
        return result
    cfg = load_config(Path(job["config"]))
    timeout = cfg.limits.git_timeout_seconds
    revfiles = RevFiles(
        repo_dir, cfg, repo["full_name"], repo["lang_group"], timeout,
        non_code_segments_for_diff(),
    )
    shapes: dict[str, str] = {}
    tokens_by_fp: dict[str, tuple[str, ...]] = {}
    try:
        head_occurrences = collect_occurrences(
            revfiles, repo["head_sha"], shapes, tokens_by_fp,
        )
    except Exception as exc:  # recorded per repo; run reports errors explicitly
        result["errors"].append(f"repo {repo_id} head: {type(exc).__name__}: {exc}")
        head_occurrences = {kind: [] for kind in KINDS}
    for kind in KINDS:
        for occ in head_occurrences[kind]:
            result["pool"].append(PoolOccurrence(
                repo_id=int(repo_id), kind=kind, language=occ.language,
                path=occ.path, line=occ.line, block_line=occ.block_line,
                block_end_line=occ.block_end_line,
                fingerprint=occ.fingerprint, size=occ.size,
            ))
    for row in job["rows"]:
        try:
            _process_row(
                row, repo, repo_dir, revfiles, shapes, tokens_by_fp,
                result["queries"],
            )
        except Exception as exc:
            result["errors"].append(
                f"repo {repo_id} {row['sha']}: {type(exc).__name__}: {exc}"
            )
    result["shapes"] = shapes
    return result


def _query_sort_key(query: dict[str, Any]) -> tuple:
    return (
        int(query["repo_id"]), query["sha"], query["kind"], query["path"],
        int(query["block_line"]), int(query["line"]), query["fingerprint"],
        query["detail"],
    )


def _merge_results(
    results: list[dict[str, Any]],
) -> tuple[dict[str, str], list[PoolOccurrence], list[dict[str, Any]], list[str]]:
    shapes: dict[str, str] = {}
    pool: list[PoolOccurrence] = []
    queries: list[dict[str, Any]] = []
    errors: list[str] = []
    for result in results:
        errors.extend(result["errors"])
        for fingerprint, shape in result["shapes"].items():
            previous = shapes.get(fingerprint)
            if previous is None:
                shapes[fingerprint] = shape
            elif previous != shape:
                errors.append(f"shape mismatch for fingerprint {fingerprint}")
        pool.extend(result["pool"])
        queries.extend(result["queries"])
    queries.sort(key=_query_sort_key)
    return shapes, pool, queries, errors


def _tokens_getter(shapes: dict[str, str]):
    cache: dict[str, tuple[str, ...]] = {}

    def get(fingerprint: str) -> tuple[str, ...]:
        tokens = cache.get(fingerprint)
        if tokens is None:
            shape = shapes.get(fingerprint)
            if shape is None:
                raise ValueError(f"missing shape for fingerprint {fingerprint}")
            tokens = tokenize_shape(shape)
            cache[fingerprint] = tokens
        return tokens

    return get


def _pool_by_key(pool: list[PoolOccurrence]) -> dict[tuple[str, str], list[PoolOccurrence]]:
    grouped: dict[tuple[str, str], list[PoolOccurrence]] = defaultdict(list)
    for item in pool:
        grouped[(item.kind, item.language)].append(item)
    for items in grouped.values():
        items.sort(key=lambda item: (
            item.repo_id, item.path, item.line, item.block_line,
            item.block_end_line, item.fingerprint, item.size,
        ))
    return grouped


def _null_distance(
    query: dict[str, Any],
    seed_rng: random.Random,
    pool_by: dict[tuple[str, str], list[PoolOccurrence]],
    get_tokens,
    repos: dict[str, dict[str, str]],
) -> tuple[PoolOccurrence | None, str | None, float | None]:
    pool = pool_by.get((query["kind"], query["language"]), [])
    chosen = pick_size_matched(
        seed_rng, int(query["size"]), pool, int(query["repo_id"]),
    )
    if chosen is None:
        return None, None, None
    head_sha = repos[str(chosen.repo_id)]["head_sha"]
    distance = normalized_distance(
        get_tokens(query["fingerprint"]), get_tokens(chosen.fingerprint),
    )
    return chosen, head_sha, distance


def assign_nulls(
    queries: list[dict[str, Any]],
    shapes: dict[str, str],
    pool_by: dict[tuple[str, str], list[PoolOccurrence]],
    repos: dict[str, dict[str, str]],
    seed: int,
) -> None:
    get_tokens = _tokens_getter(shapes)
    rng = random.Random(seed)
    for query in queries:
        chosen, head_sha, distance = _null_distance(
            query, rng, pool_by, get_tokens, repos,
        )
        if chosen is None:
            query.update({
                "null_repo_id": None, "null_full_name": None, "null_head_sha": None,
                "null_path": None, "null_line": None, "null_block_line": None,
                "null_block_end_line": None, "null_fingerprint": None,
                "null_size": None, "null_distance": None, "closer_than_null": None,
            })
            continue
        query.update({
            "null_repo_id": chosen.repo_id,
            "null_full_name": repos[str(chosen.repo_id)]["full_name"],
            "null_head_sha": head_sha,
            "null_path": chosen.path,
            "null_line": chosen.line,
            "null_block_line": chosen.block_line,
            "null_block_end_line": chosen.block_end_line,
            "null_fingerprint": chosen.fingerprint,
            "null_size": chosen.size,
            "null_distance": distance,
            "closer_than_null": (
                None if query["local_repo_distance"] is None
                else bool(query["local_repo_distance"] < distance)
            ),
        })


def compute_matched_null(
    queries: list[dict[str, Any]],
    shapes: dict[str, str],
    pool_by: dict[tuple[str, str], list[PoolOccurrence]],
    seed: int,
) -> None:
    get_tokens = _tokens_getter(shapes)
    rng = random.Random(f"{seed}:matched-null-repo")
    indexes: dict[tuple[str, str, int], PoolIndex] = {}
    for query in queries:
        if query["attribution_role"] != "direct_agent":
            query["matched_null_repo_distance"] = None
            query["closer_than_matched_null_repo"] = None
            continue
        sizes = query["parent_sizes_repo"]
        if not sizes or query["local_repo_distance"] is None:
            query["matched_null_repo_distance"] = None
            query["closer_than_matched_null_repo"] = None
            continue
        key = (query["kind"], query["language"], int(query["repo_id"]))
        index = indexes.get(key)
        if index is None:
            entries = [
                item for item in pool_by.get((query["kind"], query["language"]), [])
                if item.repo_id != int(query["repo_id"])
            ]
            index = PoolIndex(entries)
            indexes[key] = index
        if len(index) == 0:
            query["matched_null_repo_distance"] = None
            query["closer_than_matched_null_repo"] = None
            continue
        samples: dict[str, PoolOccurrence] = {}
        for size in sizes:
            chosen = index.pick(rng, int(size))
            if chosen is not None:
                samples.setdefault(chosen.fingerprint, chosen)
        if not samples:
            query["matched_null_repo_distance"] = None
            query["closer_than_matched_null_repo"] = None
            continue
        query_size = int(query["size"])
        if query["fingerprint"] in samples:
            distance: float | None = 0.0
        else:
            query_tokens = get_tokens(query["fingerprint"])
            ordered = sorted(samples.values(), key=lambda item: (
                abs(item.size - query_size), item.size, item.repo_id,
                item.path, item.line, item.block_line, item.fingerprint,
            ))
            best: float | None = None
            for chosen in ordered:
                if best is None:
                    current = normalized_distance(
                        query_tokens, get_tokens(chosen.fingerprint),
                    )
                else:
                    max_len = max(query_size, chosen.size)
                    lower_bound = abs(query_size - chosen.size) / max_len
                    if lower_bound >= best:
                        continue
                    current = distance_below(
                        query_tokens, get_tokens(chosen.fingerprint), best,
                    )
                    if current >= best:
                        continue
                if best is None or current < best:
                    best = current
                    if best == 0.0:
                        break
            distance = best
        query["matched_null_repo_distance"] = distance
        query["closer_than_matched_null_repo"] = (
            bool(query["local_repo_distance"] < distance)
            if distance is not None else None
        )


def null_sensitivity(
    queries: list[dict[str, Any]],
    shapes: dict[str, str],
    pool_by: dict[tuple[str, str], list[PoolOccurrence]],
    repos: dict[str, dict[str, str]],
    seed: int,
    repeats: int,
) -> list[dict[str, Any]]:
    get_tokens = _tokens_getter(shapes)
    direct = [q for q in queries if q["attribution_role"] == "direct_agent"]
    output: list[dict[str, Any]] = []
    for offset in range(repeats):
        current_seed = seed + offset
        rng = random.Random(current_seed)
        totals: Counter[tuple[str, str]] = Counter()
        closer: Counter[tuple[str, str]] = Counter()
        for query in direct:
            _, _, null_dist = _null_distance(query, rng, pool_by, get_tokens, repos)
            if query["local_repo_distance"] is None or null_dist is None:
                continue
            key = (query["attribution_role"], query["kind"])
            totals[key] += 1
            if query["local_repo_distance"] < null_dist:
                closer[key] += 1
        by_kind: dict[str, dict[str, Any]] = {}
        for kind in KINDS:
            n = totals[("direct_agent", kind)]
            k = closer[("direct_agent", kind)]
            by_kind[kind] = {
                "n": n, "closer": k, "share": (k / n) if n else None,
            }
        total_n = sum(totals.values())
        total_k = sum(closer.values())
        output.append({
            "seed": current_seed,
            "by_kind": by_kind,
            "direct_agent": {
                "n": total_n, "closer": total_k,
                "share": (total_k / total_n) if total_n else None,
            },
        })
    return output


def format_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        return f"{value:.6f}"
    if isinstance(value, (list, tuple)):
        return ";".join(str(item) for item in value)
    return str(value)


def write_occurrences(
    path: Path,
    queries: list[dict[str, Any]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=OCCURRENCE_COLUMNS)
        writer.writeheader()
        for query in queries:
            writer.writerow({
                column: format_cell(query[column]) for column in OCCURRENCE_COLUMNS
            })


def _snippet(
    repo_dir: Path, rev: str, path: str, start: int, end: int, timeout: int,
) -> str:
    text = git_ops.show_file(repo_dir, rev, path, timeout, lazy_fetch=True)
    lines = text.splitlines()
    first = max(1, start)
    last = min(len(lines), end)
    if first > last:
        raise ValueError(f"empty snippet range {path}:{first}-{last}")
    chosen = lines[first - 1:last]
    if len(chosen) > MAX_SNIPPET_LINES:
        chosen = chosen[:MAX_SNIPPET_LINES] + [
            f"[... truncated: {len(chosen) - MAX_SNIPPET_LINES} lines omitted ...]"
        ]
    return "\n".join(chosen)


def select_pairs(
    queries: list[dict[str, Any]], seed: int, count: int,
) -> list[dict[str, Any]]:
    eligible = [
        query for query in queries
        if query["attribution_role"] == "direct_agent"
        and query["local_repo_distance"] is not None
        and query["nearest_path"] is not None
    ]
    eligible.sort(key=_query_sort_key)
    if len(eligible) < count:
        raise ValueError(f"not enough eligible direct_agent occurrences: {len(eligible)} < {count}")
    rng = random.Random(f"{seed}:{PAIRS_VERSION}")
    chosen = rng.sample(eligible, count)
    chosen.sort(key=_query_sort_key)
    return chosen


def build_pair_rows(
    chosen: list[dict[str, Any]],
    repos: dict[str, dict[str, str]],
    cache_dir: Path,
    config_path: Path,
    seed: int,
) -> list[dict[str, Any]]:
    cfg = load_config(config_path)
    timeout = cfg.limits.git_timeout_seconds
    rows: list[dict[str, Any]] = []
    for index, query in enumerate(chosen, start=1):
        repo_dir = cache_dir / str(query["repo_id"])
        new_code = _snippet(
            repo_dir, query["sha"], query["path"],
            int(query["block_line"]), int(query["block_end_line"]), timeout,
        )
        local_code = _snippet(
            repo_dir, query["parent_sha"], query["nearest_path"],
            int(query["nearest_block_line"]), int(query["nearest_block_end_line"]),
            timeout,
        )
        null_code = ""
        if query["null_repo_id"] is not None:
            null_dir = cache_dir / str(query["null_repo_id"])
            null_code = _snippet(
                null_dir, query["null_head_sha"], query["null_path"],
                int(query["null_block_line"]), int(query["null_block_end_line"]),
                timeout,
            )
        rows.append({
            "version": PAIRS_VERSION,
            "seed": seed,
            "pair_id": index,
            "kind": query["kind"],
            "language": query["language"],
            "attribution_role": query["attribution_role"],
            "repo_id": query["repo_id"],
            "full_name": query["full_name"],
            "sha": query["sha"],
            "parent_sha": query["parent_sha"],
            "committed_at": query["committed_at"],
            "new_path": query["path"],
            "new_line": query["line"],
            "new_block_line": query["block_line"],
            "new_block_end_line": query["block_end_line"],
            "new_fingerprint": query["fingerprint"],
            "new_size": query["size"],
            "new_code": new_code,
            "local_distance": format_cell(query["local_repo_distance"]),
            "local_scope": query["nearest_scope"],
            "precedent_path": query["nearest_path"],
            "precedent_line": query["nearest_line"],
            "precedent_block_line": query["nearest_block_line"],
            "precedent_block_end_line": query["nearest_block_end_line"],
            "precedent_fingerprint": query["nearest_fingerprint"],
            "precedent_size": query["nearest_size"],
            "fingerprint_in_parent": query["fingerprint_in_parent"],
            "precedent_code": local_code,
            "null_repo_id": query["null_repo_id"],
            "null_full_name": query["null_full_name"],
            "null_head_sha": query["null_head_sha"],
            "null_path": query["null_path"],
            "null_line": query["null_line"],
            "null_block_line": query["null_block_line"],
            "null_block_end_line": query["null_block_end_line"],
            "null_fingerprint": query["null_fingerprint"],
            "null_size": query["null_size"],
            "null_distance": format_cell(query["null_distance"]),
            "closer_than_null": format_cell(query["closer_than_null"]),
            "null_code": null_code,
            "human_label": "",
            "human_comment": "",
            "agent_review_label": "",
            "agent_review_note": "",
        })
    return rows


def write_pairs(path: Path, rows: list[dict[str, Any]], *, force: bool) -> None:
    if path.exists() and not force:
        existing = _read_csv(path)
        reviewed = any(
            row["human_label"].strip() or row["agent_review_label"].strip()
            for row in existing
        )
        if reviewed:
            raise SystemExit(
                f"refusing to overwrite reviewed pairs in {path}; use --force"
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=PAIR_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row[col] for col in PAIR_COLUMNS})


def cmd_extract(args: argparse.Namespace) -> int:
    export_path = Path(args.export)
    repos_path = Path(args.repos)
    cache_dir = Path(args.cache)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    export_rows = _load_export(export_path)
    repos = _load_repos(repos_path)
    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in export_rows:
        repo_id = row["repo_id"]
        if repo_id not in repos:
            raise SystemExit(f"export repo_id {repo_id} is not an accepted repo")
        if repos[repo_id]["full_name"] != row["full_name"]:
            raise SystemExit(f"repo {repo_id}: full_name mismatch")
        if int(row["new_gross_swallowed"]) > 0 or int(row["new_gross_deep_if"]) > 0:
            groups[repo_id].append(row)
    jobs = [
        {
            "repo": repos[repo_id],
            "rows": rows,
            "config": str(Path(args.config).resolve()),
            "cache": str(cache_dir.resolve()),
        }
        for repo_id, rows in sorted(groups.items(), key=lambda item: int(item[0]))
    ]
    results: list[dict[str, Any]] = []
    if args.workers <= 1:
        for job in jobs:
            results.append(process_repo(job))
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(process_repo, job) for job in jobs]
            for future in as_completed(futures):
                results.append(future.result())
    shapes, all_pool, queries, errors = _merge_results(results)
    pool_by = _pool_by_key(all_pool)
    assign_nulls(queries, shapes, pool_by, repos, args.seed)
    compute_matched_null(queries, shapes, pool_by, args.seed)
    sensitivity = null_sensitivity(
        queries, shapes, pool_by, repos, args.seed, args.null_repeats,
    )
    pairs = build_pair_rows(
        select_pairs(queries, args.seed, args.pair_count),
        repos, cache_dir, Path(args.config), args.seed,
    )
    write_occurrences(out_dir / "occurrences.csv", queries)
    write_pairs(Path(args.pairs), pairs, force=args.force)
    (out_dir / "sensitivity.json").write_text(
        json.dumps(sensitivity, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    meta = {
        "metric_version": METRIC_VERSION,
        "pairs_version": PAIRS_VERSION,
        "seed": args.seed,
        "n_boot": args.n_boot,
        "null_repeats": args.null_repeats,
        "export_sha256": _sha256(export_path),
        "export_rows": len(export_rows),
        "repos_processed": len(jobs),
        "repos_accepted": len(repos),
        "new_gross_queries": len(queries),
        "pool_occurrences": len(all_pool),
        "pool_by_kind_language": {
            f"{kind}|{language}": len(items)
            for (kind, language), items in sorted(pool_by.items())
        },
        "errors": errors,
    }
    (out_dir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "queries": len(queries),
        "pool": len(all_pool),
        "errors": len(errors),
        "pairs": len(pairs),
        "out_dir": str(out_dir),
    }, ensure_ascii=False))
    if errors:
        for error in errors[:20]:
            print("ERROR:", error)
        return 1
    return 0


def _parse_float(value: str) -> float | None:
    return None if value == "" else float(value)


def _parse_int(value: str) -> int | None:
    return None if value == "" else int(value)


def load_occurrences(path: Path) -> list[dict[str, Any]]:
    rows = _read_csv(path)
    for row in rows:
        for column in (
            "local_file_distance", "local_dir_distance", "local_repo_distance",
            "null_distance", "matched_null_repo_distance",
        ):
            row[column] = _parse_float(row[column])
        for column in (
            "repo_id", "size", "fingerprint_in_parent", "parent_count_repo",
            "parent_count_dir", "parent_count_file", "line", "block_line",
            "block_end_line", "null_repo_id", "null_line", "null_block_line",
            "null_block_end_line", "null_size", "nearest_size", "nearest_line",
            "nearest_block_line", "nearest_block_end_line",
        ):
            row[column] = _parse_int(row[column])
        row["closer_than_null"] = (
            None if row["closer_than_null"] == "" else row["closer_than_null"] == "1"
        )
        row["closer_than_matched_null_repo"] = (
            None if row["closer_than_matched_null_repo"] == ""
            else row["closer_than_matched_null_repo"] == "1"
        )
    return rows


def _is_self_overlap(row: dict[str, Any]) -> bool:
    if row["nearest_path"] is None or row["nearest_path"] != row["path"]:
        return False
    if row["nearest_block_line"] is None or row["nearest_block_end_line"] is None:
        return False
    return (
        int(row["nearest_block_line"]) <= int(row["block_end_line"])
        and int(row["nearest_block_end_line"]) >= int(row["block_line"])
    )


def _fmt_share_ci(rows: list[tuple[int, bool]], *, n_boot: int, seed: int) -> str:
    if not rows:
        return "—"
    ci = bootstrap_share(rows, n_boot=n_boot, seed=seed)
    return f"{ci.estimate:.1%} [{ci.low:.1%}; {ci.high:.1%}]"


def _median(values: list[float]) -> str:
    if not values:
        return "—"
    return f"{statistics.median(values):.3f}"


def _mark_sparse(n: int, repos: int) -> str:
    if n < SPARSE_MIN_N or repos < SPARSE_MIN_REPOS:
        return " (sparse)"
    return ""


def _subset_rows(
    rows: list[dict[str, Any]], *, role: str, kind: str, scope: str | None = None,
) -> list[dict[str, Any]]:
    chosen = [row for row in rows if row["attribution_role"] == role and row["kind"] == kind]
    if scope is not None:
        chosen = [row for row in chosen if row["nearest_scope"] == scope]
    return chosen


def _share_rows(selected: list[dict[str, Any]]) -> list[tuple[int, bool]]:
    return [
        (int(row["repo_id"]), bool(row["closer_than_null"]))
        for row in selected
        if row["closer_than_null"] is not None
    ]


def _table_presence(rows: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| Вид | Роль | Вхождений | Репозиториев | С прецедентом | Без прецедента | Точный отпечаток в родителе | Место перекрывается |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for kind in KINDS:
        for role in ROLES:
            selected = [r for r in rows if r["kind"] == kind and r["attribution_role"] == role]
            with_local = [r for r in selected if r["local_repo_distance"] is not None]
            without_local = len(selected) - len(with_local)
            exact = sum(1 for r in selected if r["fingerprint_in_parent"])
            overlap = sum(1 for r in with_local if _is_self_overlap(r))
            repos = len({r["repo_id"] for r in selected})
            lines.append(
                f"| `{kind}` | {role} | {len(selected)} | {repos} | {len(with_local)} | "
                f"{without_local} | {exact} | {overlap} |"
            )
    return lines


def _table_scope(
    rows: list[dict[str, Any]],
    *,
    role: str,
    n_boot: int,
    seed: int,
) -> list[str]:
    lines = [
        "| Вид | Ближайший прецедент | Вхождений | Репозиториев | Доля ближе нуля [95% CI] | Равно | Медиана локального | Медиана нуля |",
        "|---|---|---:|---:|---|---:|---:|---:|",
    ]
    for kind in KINDS:
        for scope in ("file", "dir", "repo"):
            selected = _subset_rows(rows, role=role, kind=kind, scope=scope)
            selected = [r for r in selected if r["closer_than_null"] is not None]
            n = len(selected)
            repos = len({r["repo_id"] for r in selected})
            share = _fmt_share_ci(_share_rows(selected), n_boot=n_boot, seed=seed)
            ties = sum(
                1 for r in selected
                if r["local_repo_distance"] == r["null_distance"]
            )
            local_values = [float(r["local_repo_distance"]) for r in selected]
            null_values = [float(r["null_distance"]) for r in selected]
            lines.append(
                f"| `{kind}` | {scope}{_mark_sparse(n, repos)} | {n} | {repos} | "
                f"{share} | {ties} | {_median(local_values)} | {_median(null_values)} |"
            )
    return lines


def _share_rows_field(
    selected: list[dict[str, Any]], field: str,
) -> list[tuple[int, bool]]:
    return [
        (int(row["repo_id"]), bool(row[field]))
        for row in selected
        if row[field] is not None
    ]


def _table_matched_control(
    rows: list[dict[str, Any]],
    *,
    n_boot: int,
    seed: int,
    exclude_self: bool,
) -> list[str]:
    lines = [
        "| Вид | Ближайший прецедент | Вхождений | Репозиториев | Доля ближе matched-N нуля [95% CI] | Равно | Медиана локального | Медиана matched-N |",
        "|---|---|---:|---:|---|---:|---:|---:|",
    ]
    selected_all = [
        r for r in rows
        if r["attribution_role"] == "direct_agent"
        and r["closer_than_matched_null_repo"] is not None
        and not (exclude_self and _is_self_overlap(r))
    ]
    for kind in KINDS:
        kind_rows = [r for r in selected_all if r["kind"] == kind]
        groups = [
            (scope, [r for r in kind_rows if r["nearest_scope"] == scope])
            for scope in ("file", "dir", "repo")
        ]
        groups.append(("итого", kind_rows))
        for scope, selected in groups:
            n = len(selected)
            repos = len({r["repo_id"] for r in selected})
            share = _fmt_share_ci(
                _share_rows_field(selected, "closer_than_matched_null_repo"),
                n_boot=n_boot, seed=seed,
            )
            ties = sum(
                1 for r in selected
                if r["local_repo_distance"] == r["matched_null_repo_distance"]
            )
            local_values = [float(r["local_repo_distance"]) for r in selected]
            matched_values = [float(r["matched_null_repo_distance"]) for r in selected]
            lines.append(
                f"| `{kind}` | {scope}{_mark_sparse(n, repos)} | {n} | {repos} | "
                f"{share} | {ties} | {_median(local_values)} | {_median(matched_values)} |"
            )
    return lines


def _table_nested_scope(
    rows: list[dict[str, Any]], *, n_boot: int, seed: int,
) -> list[str]:
    lines = [
        "| Вид | Область | Вхождений с прецедентом в области | Репозиториев | Доля ближе нуля [95% CI] | Медиана локального | Медиана нуля |",
        "|---|---|---:|---:|---|---:|---:|",
    ]
    field_by_scope = {
        "file": "local_file_distance",
        "dir": "local_dir_distance",
        "repo": "local_repo_distance",
    }
    for kind in KINDS:
        for scope in ("file", "dir", "repo"):
            field = field_by_scope[scope]
            selected = []
            for row in rows:
                if row["attribution_role"] != "direct_agent" or row["kind"] != kind:
                    continue
                if row[field] is None or row["null_distance"] is None:
                    continue
                row_copy = dict(row)
                row_copy["closer_scope"] = bool(row[field] < row["null_distance"])
                selected.append(row_copy)
            n = len(selected)
            repos = len({r["repo_id"] for r in selected})
            share_rows = [(int(r["repo_id"]), bool(r["closer_scope"])) for r in selected]
            share = _fmt_share_ci(share_rows, n_boot=n_boot, seed=seed)
            local_values = [float(r[field]) for r in selected]
            null_values = [float(r["null_distance"]) for r in selected]
            lines.append(
                f"| `{kind}` | {scope}{_mark_sparse(n, repos)} | {n} | {repos} | "
                f"{share} | {_median(local_values)} | {_median(null_values)} |"
            )
    return lines


def _table_sensitivity(
    sensitivity: list[dict[str, Any]],
) -> list[str]:
    lines = [
        "| Вид | Повторов нуля | Минимум доли | Среднее | Максимум |",
        "|---|---:|---:|---:|---:|",
    ]
    for kind in KINDS:
        values = [
            item["by_kind"][kind]["share"]
            for item in sensitivity
            if item["by_kind"][kind]["share"] is not None
        ]
        if not values:
            lines.append(f"| `{kind}` | {len(sensitivity)} | — | — | — |")
            continue
        lines.append(
            f"| `{kind}` | {len(values)} | {min(values):.1%} | "
            f"{statistics.fmean(values):.1%} | {max(values):.1%} |"
        )
    values = [
        item["direct_agent"]["share"]
        for item in sensitivity
        if item["direct_agent"]["share"] is not None
    ]
    if values:
        lines.append(
            f"| все виды `direct_agent` | {len(values)} | {min(values):.1%} | "
            f"{statistics.fmean(values):.1%} | {max(values):.1%} |"
        )
    return lines


def _pairs_summary(pairs_path: Path) -> list[str]:
    if not pairs_path.exists():
        return ["Файл пар ещё не создан."]
    rows = _read_csv(pairs_path)
    versions = sorted({row["version"] for row in rows})
    seeds = sorted({row["seed"] for row in rows})
    human = sum(1 for row in rows if row["human_label"].strip())
    agent = Counter(
        row["agent_review_label"].strip()
        for row in rows
        if row["agent_review_label"].strip()
    )
    kinds = Counter(row["kind"] for row in rows)
    scopes = Counter(row["local_scope"] for row in rows)
    lines = [
        f"- Файл: `{pairs_path}`; пар: **{len(rows)}**; версия: `{', '.join(versions)}`; seed: `{', '.join(seeds)}`.",
        f"- Состав: " + ", ".join(f"`{k}` {v}" for k, v in sorted(kinds.items())) + "; "
        + "по близости ближайшего прецедента: "
        + ", ".join(f"`{k}` {v}" for k, v in sorted(scopes.items())) + ".",
        f"- Заполнено человеком (`human_label`): **{human}** из {len(rows)}. "
        "Ручная разметка человеком не выполнена.",
    ]
    if agent:
        lines.append(
            "- Предварительный осмотр агентом (не человеком, не ручная разметка; "
            "колонки `agent_review_label`/`agent_review_note`): "
            + ", ".join(f"`{k}` {v}" for k, v in sorted(agent.items())) + ". "
            "Метка `copy` — воспроизведение конкретного соседнего фрагмента, "
            "`self_edit` — ближайший «прецедент» оказался прежней версией того же "
            "изменяемого места, `not_copy` — совпадение общей конструкции без копии."
        )
    else:
        lines.append(
            "- Предварительный осмотр агентом не записан: колонки "
            "`agent_review_label`/`agent_review_note` пусты."
        )
    brute = [
        row for row in rows
        if row["closer_than_null"] == "1"
    ]
    lines.append(
        f"- Из {len(rows)} пар локальный прецедент ближе подставного из другого "
        f"репозитория в **{len(brute)}**; это отбор по расстоянию, а не ручная метка."
    )
    if any(row["agent_review_label"].strip() for row in rows):
        lines += [
            "",
            "| # | Вид | Репозиторий | Область | local | null | agent_review_label | agent_review_note |",
            "|---:|---|---|---|---:|---:|---|---|",
        ]
        for row in rows:
            note = row["agent_review_note"].replace("|", "/")
            lines.append(
                f"| {row['pair_id']} | `{row['kind']}` | "
                f"`{row['full_name']}` | `{row['local_scope']}` | "
                f"{row['local_distance']} | {row['null_distance']} | "
                f"`{row['agent_review_label']}` | {note} |"
            )
    return lines


def render_report(
    occurrences_path: Path,
    pairs_path: Path,
    meta_path: Path,
    sensitivity_path: Path,
    *,
    date_label: str,
) -> str:
    rows = load_occurrences(occurrences_path)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    sensitivity = json.loads(sensitivity_path.read_text(encoding="utf-8"))
    seed = int(meta["seed"])
    n_boot = int(meta["n_boot"])
    direct = [r for r in rows if r["attribution_role"] == "direct_agent"]
    with_local = [r for r in direct if r["local_repo_distance"] is not None]
    self_overlap = sum(1 for r in with_local if _is_self_overlap(r))
    naive_parts = []
    matched_parts = []
    for kind in KINDS:
        naive_selected = [
            r for r in direct
            if r["kind"] == kind and r["closer_than_null"] is not None
        ]
        matched_selected = [
            r for r in direct
            if r["kind"] == kind
            and r["closer_than_matched_null_repo"] is not None
        ]
        naive_parts.append(
            f"`{kind}` "
            + _fmt_share_ci(_share_rows_field(naive_selected, "closer_than_null"),
                            n_boot=n_boot, seed=seed)
        )
        matched_parts.append(
            f"`{kind}` "
            + _fmt_share_ci(
                _share_rows_field(matched_selected, "closer_than_matched_null_repo"),
                n_boot=n_boot, seed=seed,
            )
        )
    pair_rows = _read_csv(pairs_path) if pairs_path.exists() else []
    human_count = sum(1 for row in pair_rows if row["human_label"].strip())
    agent_counts = Counter(
        row["agent_review_label"].strip()
        for row in pair_rows
        if row["agent_review_label"].strip()
    )
    agent_text = ", ".join(
        f"`{label}` {count}" for label, count in sorted(agent_counts.items())
    ) if agent_counts else "метки не заполнены"
    lines: list[str] = []
    add = lines.append
    add(f"# Сходство нового вхождения с локальным прецедентом — {date_label}")
    add("")
    add(
        "**Расхождение постановки и данных.** `new_gross` из #003 — разность "
        "мультимножеств отпечатков, а не только новое место: правка существующего "
        "вхождения меняет нормализованную форму и тоже попадает в `new_gross`. "
        f"У `direct_agent` из {len(with_local)} вхождений с прецедентом у "
        f"{self_overlap} ближайший родительский прецедент лежит в том же файле и "
        "перекрывает новый диапазон строк (нижняя оценка; сдвинутые правки туда не "
        "попадают). В предварительном осмотре 20 пар (ниже) прежней версией того же "
        f"места оказались {agent_counts.get('self_edit', 0)}. Второе: постановочный "
        "нуль — одно случайное вхождение — "
        "смещён числом кандидатов: минимум по локальным кандидатам почти всегда "
        "ближе одного случайного. Поэтому ниже отдельно показан контроль matched-N "
        "с тем же числом кандидатов и подобранным размером."
    )
    add("")
    add(
        f"**Статус ручной проверки.** 20 пар подготовлены и лежат в файле для #002; "
        f"человеком пары не просмотрены (`human_label` пуст: {human_count} из "
        f"{len(pair_rows)}). Предварительный осмотр агентом (не человеком): "
        f"{agent_text}."
    )
    add("")
    add(
        f"Вход — экспорт #003 `commit_samples.csv` (sha256 `{meta['export_sha256']}`, "
        f"строк {meta['export_rows']}), принятые репозитории пилота "
        f"{meta['repos_accepted']}. Замер: метрика `{meta['metric_version']}`, "
        f"seed `{seed}`, бутстреп B={n_boot}, повторов нуля {meta['null_repeats']}. "
        f"Извлечено вхождений `new_gross`: **{meta['new_gross_queries']}**; "
        f"репозиториев с новыми вхождениями: **{meta['repos_processed']}**; "
        f"ошибок сверки с экспортом: **{len(meta['errors'])}**."
    )
    add("")
    add(
        "**Коротко.** В основном срезе `direct_agent` постановочный нуль даёт "
        + "; ".join(naive_parts)
        + "; matched-N контроль: "
        + "; ".join(matched_parts)
        + ". Контроль matched-N выполнен только для `direct_agent`; в нём локальный "
        "прецедент ближе подставного с тем же числом кандидатов, и доля падает от "
        "файла к репозиторию. По предварительному осмотру 20 пар агентом: "
        f"copy — {agent_counts.get('copy', 0)}, self_edit — "
        f"{agent_counts.get('self_edit', 0)}, not_copy — "
        f"{agent_counts.get('not_copy', 0)}; человеком пары не проверялись."
    )
    add("")
    add("## Что считается")
    add("")
    add(
        "- Вхождение `new_gross` извлекается заново кодом разбора #003 из снимков "
        "родителя и коммита для тех же строк экспорта v2. Для каждого коммита сумма "
        "разностей мультимножеств отпечатков сверена с колонками "
        "`new_gross_swallowed`/`new_gross_deep_if` экспорта; расхождение останавливает "
        "прогон. Если у нового отпечатка в результате несколько одинаковых экземпляров, "
        "в новые выбираются сначала те, чей диапазон пересекает добавленные строки "
        "диффа, затем по порядку пути и строки."
    )
    add(
        "- Форма вхождения — нормализованное поддерево разбора #003 (имена, литералы и "
        "комментарии стёрты; форма, типы узлов и имена полей сохранены). "
        f"Расстояние метрики `{meta['metric_version']}`: форма превращается в "
        "последовательность токенов (идентификаторы, имена полей, скобки и знаки "
        "пунктуации), расстояние — расстояние Левенштейна на токенах, делённое на "
        "максимум длин; 0 — совпадение формы, 1 — полное отсутствие общих токенов. "
        "Меньшее расстояние означает более похожую форму."
    )
    add(
        "- Локальный прецедент ищется в своём коде родителя того же коммита, того же "
        "вида и того же языка разбора (`python`, `ts`, `tsx`, `js`, `jsx`, `cpp`). "
        "Для каждого вхождения считаются три вложенные области: `file` — тот же файл, "
        "`dir` — тот же каталог, `repo` — весь свой код репозитория. Основная "
        "таблица по дистанции относит вхождение к области, в которой достигнуто "
        "ближайшее расстояние (при равенстве выбирается более близкая область: "
        "`file` → `dir` → `repo`). Отдельная таблица считает ближайшее расстояние "
        "внутри каждой области независимо."
    )
    add(
        "- Нуль: случайное вхождение того же вида и языка из **другого** "
        "репозитория пилота. Пул — все свои вхождения в состоянии HEAD 85 принятых "
        f"репозиториев (`{meta['pool_occurrences']}` вхождений). Размер подобран по "
        "числу токенов формы: кандидаты в пределах ±20 % (не меньше ±2 токена); "
        "если таких нет — ближайший размер. Один случайный кандидат на вхождение, "
        "seed фиксирован; чувствительность к выбору нуля показана отдельно."
    )
    add(
        "- Основной срез — `attribution_role == \"direct_agent\"`; `inferred_agent` "
        "показан отдельно и не смешан с ним; `human_proxy` приведён только для "
        "описания и не трактуется как человеческий контроль (решение владельца "
        "19.12.2026)."
    )
    add("")
    add("## Вхождения и наличие прецедента")
    add("")
    lines.extend(_table_presence(rows))
    add("")
    add(
        "`Точный отпечаток в родителе` — число новых вхождений, чей отпечаток уже "
        "встречался в своём коде родителя (увеличение кратности, например копия "
        "блока); у них расстояние до локального прецедента равно 0. "
        "`Место перекрывается` — ближайший родительский прецедент лежит в том же "
        "файле и пересекается с новым диапазоном строк; это нижняя оценка "
        "«прецедент — прежняя версия того же места» (сдвинутые правки в том же "
        "месте сюда не попадают, см. ручной разбор пар)."
    )
    add("")
    add("## Основной срез: `direct_agent`, по виду и области ближайшего прецедента")
    add("")
    lines.extend(_table_scope(rows, role="direct_agent", n_boot=n_boot, seed=seed))
    add("")
    add(
        "Доля — доля вхождений, где расстояние до локального прецедента строго "
        "меньше расстояния до подставного вхождения из другого репозитория; "
        "95 % ДИ — перцентильный бутстреп по репозиториям (ресэмплируются "
        "репозитории целиком). `Равно` — число ничьих (в том числе 0 против 0). "
        f"Помечены `sparse` клетки с числом вхождений < {SPARSE_MIN_N} или числом "
        f"репозиториев < {SPARSE_MIN_REPOS}. Этот нуль — одно случайное вхождение; "
        "он не учитывает число локальных кандидатов, поэтому сам по себе не "
        "отличает подражание от минимума из многих кандидатов."
    )
    add("")
    add("### Вложенные области: ближайший прецедент внутри области")
    add("")
    lines.extend(_table_nested_scope(rows, n_boot=n_boot, seed=seed))
    add("")
    add(
        "В строке `file` учитываются только вхождения, у которых в том же файле "
        "родителя есть хотя бы один прецедент того же вида и языка; аналогично "
        "`dir` и `repo`. Одно и то же вхождение входит в несколько строк, если у него "
        "есть прецедент в нескольких областях."
    )
    add("")
    add("## Контроль числа кандидатов и размера (matched-N, `direct_agent`)")
    add("")
    add(
        "Для каждого локального кандидата его размер (число токенов формы) "
        "сопоставляется со случайным вхождением того же вида и языка из другого "
        "репозитория в той же полосе размера; берётся минимум расстояний по всем "
        "таким подставным кандидатам. Число подставных кандидатов равно числу "
        "локальных кандидатов в репозитории, поэтому доля «локальный ближе нуля» "
        "не раздута числом кандидатов. При обменяемости ожидается около 50 % "
        "минус ничьи."
    )
    add("")
    lines.extend(_table_matched_control(
        rows, n_boot=n_boot, seed=seed, exclude_self=False,
    ))
    add("")
    add(
        "Тот же контроль без вхождений, у которых ближайший прецедент перекрывает "
        "новое место в том же файле (нижняя оценка self-edit по диапазону):"
    )
    add("")
    lines.extend(_table_matched_control(
        rows, n_boot=n_boot, seed=seed, exclude_self=True,
    ))
    add("")
    add("## Другие роли (раздельно, без смешивания)")
    add("")
    add("### `inferred_agent`")
    add("")
    lines.extend(_table_scope(rows, role="inferred_agent", n_boot=n_boot, seed=seed))
    add("")
    add("### `human_proxy` — описательно, не человеческий контроль")
    add("")
    lines.extend(_table_scope(rows, role="human_proxy", n_boot=n_boot, seed=seed))
    add("")
    add("## Чувствительность к выбору нуля (`direct_agent`)")
    add("")
    lines.extend(_table_sensitivity(sensitivity))
    add("")
    add(
        f"Для каждого из {meta['null_repeats']} последовательных seed (начиная с "
        f"`{seed}`) нуль выбран заново; локальные расстояния не менялись. "
        "Разброс показывает вклад случайного выбора подставного вхождения."
    )
    add("")
    add("## Пары для ручной проверки и #002")
    add("")
    lines.extend(_pairs_summary(pairs_path))
    add("")
    add(
        "Отбор пар детерминированный: равномерная выборка без возвращения из "
        "`direct_agent`-вхождений `new_gross`, у которых есть локальный прецедент, "
        f"seed `{seed}` и версия `{PAIRS_VERSION}`; внутри файла пары упорядочены "
        "по `(repo_id, sha, kind, path, block_line, line, fingerprint)`. В файле "
        "лежат код нового вхождения, код ближайшего локального прецедента, код "
        "подставного вхождения из другого репозитория и пустые колонки "
        "`human_label`/`human_comment` для ручной разметки."
    )
    add("")
    add("### Ограничения")
    add("")
    add(
        "- Постановочный нуль (одно случайное вхождение) смещён числом локальных "
        "кандидатов: минимум из N локальных почти всегда меньше расстояния до "
        "одного случайного. Вывод о локальном сходстве опирается на matched-N "
        "контроль, а не на высокие доли постановочного нуля."
    )
    add(
        "- `new_gross` #003 включает правку формы существующего вхождения: "
        "ближайший прецедент может быть прежней версией того же места, а не "
        "отдельным образцом. Перекрытие диапазона строк — нижняя оценка; "
        "сдвинутые правки в том же файле (в парах 3 и 19) в неё не входят. "
        "Контроль без перекрывающихся self-edit сохраняет градиент, но полностью "
        "self-edit не исключает."
    )
    add(
        "- Matched-N контроль сравнивает локальный репозиторий с пулом других "
        "репозиториев; стиль и фреймворк своего репозитория могут сами по себе "
        "давать более близкие формы, независимо от копирования агентом. Это "
        "наблюдательная проверка, а не причинность; предварительный ручной "
        "осмотр агентом нашёл копию только в 1 из 20 пар."
    )
    add(
        "- Нормализованное дерево стирает имена и литералы: совпадение отпечатка "
        "(расстояние 0) доказывает совпадение формы, а не смысла; ручная проверка "
        "нужна, чтобы отличить копию кода от одинаковой конструкции."
    )
    add(
        "- Пул нуля взят в состоянии HEAD репозиториев пилота, а локальный прецедент — "
        "в состоянии родителя коммита; возраст и объём кода различаются. Размер "
        "вхождения подобран, но стиль репозитория и язык полностью не уравнены."
    )
    add(
        "- `swallowed_error` и `deep_if` имеют разную распространённость и размеры; "
        "клетки `sparse` не годятся для сильного вывода."
    )
    add(
        "- Ручная разметка человеком не выполнена; `human_label` в файле пар пуст. "
        "Предварительный агентский осмотр не заменяет ручную проверку."
    )
    add(
        "- Jev A/B (`choice` «по какому из двух фрагментов написан код») в этой "
        "задаче не запускалась: необязательный пункт, основная часть — дешёвое "
        "расстояние без LLM. Файл пар с кодом нового вхождения, локального и "
        "подставного фрагментов готов для #017/#002."
    )
    add("")
    add("## Как воспроизвести")
    add("")
    add("```bash")
    add("export MAIN=/home/localadm/projects/arch-mimicry")
    add('export PY="$MAIN/tmp/venv/bin/python"')
    add("mkdir -p tmp/counter_v2 tmp/precedent")
    add('cp "$MAIN/data/catalog/catalog.sqlite" tmp/counter_v2/catalog.sqlite')
    add("PYTHONPATH=src \"$PY\" - <<'PY'")
    add("from pathlib import Path")
    add("import os, yaml")
    add("root = Path.cwd(); main = Path(os.environ['MAIN'])")
    add("data = yaml.safe_load(Path('configs/pilot.yaml').read_text(encoding='utf-8'))")
    add("data['paths'] = {")
    add("    'catalog_db': str((root / 'tmp/counter_v2/catalog.sqlite').resolve()),")
    add("    'cache_dir': str((main / 'data/cache').resolve()),")
    add("    'exports_dir': str((root / 'tmp/counter_v2/exports').resolve()),")
    add("    'samples_dir': str((root / 'tmp/counter_v2/samples').resolve()),")
    add("    'reports_dir': str((root / 'tmp/counter_v2/reports').resolve()),")
    add("}")
    add("Path('tmp/counter_v2/config.yaml').write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')")
    add("PY")
    add("PYTHONPATH=src \"$PY\" -m archmimicry --config tmp/counter_v2/config.yaml sample --workers 8 --as-of 2026-12-18T17:21:27Z")
    add("PYTHONPATH=src \"$PY\" -m archmimicry --config tmp/counter_v2/config.yaml export")
    add(
        f"PYTHONPATH=src \"$PY\" scripts/precedent_similarity.py extract "
        f"--export tmp/counter_v2/exports/commit_samples.csv "
        f"--repos data/catalog/exports/repos.csv "
        f"--cache \"$MAIN/data/cache/repos\" "
        f"--config configs/pilot.yaml --out-dir tmp/precedent "
        f"--pairs tmp/precedent/pairs.csv --seed {seed} "
        f"--n-boot {n_boot} --null-repeats {meta['null_repeats']} --workers 4"
    )
    add(
        f"PYTHONPATH=src \"$PY\" scripts/precedent_similarity.py report "
        f"--occurrences tmp/precedent/occurrences.csv "
        f"--pairs data/annotations/precedent_pairs_{date_label}.csv "
        f"--meta tmp/precedent/meta.json --sensitivity tmp/precedent/sensitivity.json "
        f"--date {date_label} --out reports/mimicry/precedent_similarity_{date_label}.md"
    )
    add("```")
    add("")
    add(
        "Повтор `extract` на том же кэше и экспорте даёт те же `occurrences.csv`, "
        "`sensitivity.json` и `meta.json` (без меток ручной проверки в файле пар). "
        "Файл пар с заполненными `agent_review_*` защищён от перезаписи без `--force`."
    )
    add("")
    return "\n".join(lines)


def cmd_report(args: argparse.Namespace) -> int:
    text = render_report(
        Path(args.occurrences), Path(args.pairs), Path(args.meta),
        Path(args.sensitivity), date_label=args.date,
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(str(out))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    extract = sub.add_parser("extract", help="extract occurrences and compute distances")
    extract.add_argument("--export", required=True)
    extract.add_argument("--repos", required=True)
    extract.add_argument("--cache", required=True)
    extract.add_argument("--config", required=True)
    extract.add_argument("--out-dir", required=True)
    extract.add_argument("--pairs", required=True)
    extract.add_argument("--seed", type=int, default=DEFAULT_SEED)
    extract.add_argument("--n-boot", type=int, default=DEFAULT_N_BOOT)
    extract.add_argument("--pair-count", type=int, default=DEFAULT_PAIR_COUNT)
    extract.add_argument("--null-repeats", type=int, default=DEFAULT_NULL_REPEATS)
    extract.add_argument("--workers", type=int, default=4)
    extract.add_argument("--force", action="store_true")
    extract.set_defaults(func=cmd_extract)

    report = sub.add_parser("report", help="render markdown report from extract artifacts")
    report.add_argument("--occurrences", required=True)
    report.add_argument("--pairs", required=True)
    report.add_argument("--meta", required=True)
    report.add_argument("--sensitivity", required=True)
    report.add_argument("--date", required=True)
    report.add_argument("--out", required=True)
    report.set_defaults(func=cmd_report)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
