#!/usr/bin/env python3
"""Build the canonical #004 analysis export for wave 1 from #006 data.

The frozen wave-1 export (#006) has counter-v2 outcomes but lacks the density,
ring, flag and size columns required by docs/research/analysis_plan.md.  This
script derives those columns for direct_agent commits from the frozen wave-1
catalog database (diff metadata) and the read-only clone cache.  It never
writes into the source workspace: all git calls disable lazy fetch.

Definitions (plan #004 plus decisions needed to make the missing columns):
- touched_files and touched_loc: own files touched by the commit and the sum of
  their non-empty lines in the parent revision.  Rows whose touched_loc is 0
  (commit only creates files absent in the parent) are emitted with
  touched_loc=0 and listed for exclusion from the NB model.
  DECISION 2026-12-19: files_touched counts own touched files, matching
  #003 touched_files; test/vendor touched paths are not included (owner not
  confirmed).
- density_k: 1000 * occurrences of kind k in touched parent files / touched_loc.
  Occurrences are parsed swallowed_error / deep_if nodes; for dep_cycle a file
  belongs to a cyclic SCC (one occurrence per cyclic file), matching power_sim.
  DECISION 2026-12-19: dep_cycle occurrence is a cyclic file indicator and its
  nearest ring is the touched files ("same file" in the plan), so the
  dep_cycle file ring is structurally empty (owner not confirmed).
- density_func/file/dir/repo: non-overlapping rings.  func is the union of
  innermost function/class spans containing changed parent lines (for dep_cycle
  the same file as nearest unit); file is the rest of touched files; dir is
  untouched own files in touched directories; repo is the other own files.
  Every ring density is 1000 * occurrences / own LOC of that ring (0 if LOC=0).
  density_invisible_k is the dir ring (same definition in the plan).
- flag_k = 1[density_k > 0].
- new_gross_dep_cycle = scc_new; removed/touched_existing for dep_cycle are
  not defined by #003 and are set to 0.
"""
from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import json
import multiprocessing
import os
import posixpath
import sqlite3
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from archmimicry import git_ops  # noqa: E402
from archmimicry.commits import RevFiles, _touched_existing  # noqa: E402
from archmimicry.config import Config, load_config  # noqa: E402
from archmimicry.owncode import (  # noqa: E402
    LANG_EXTENSIONS, Category, classify_file, non_code_segments_for_diff,
)
from archmimicry.parsing import (  # noqa: E402
    FUNCTION_SCOPE_KINDS, CLASS_SCOPE_KINDS, PARSER_KEYS, ParsedFile,
    language_of, parse_file,
)
from tree_sitter import Parser  # noqa: E402
from archmimicry.signals import (  # noqa: E402
    ModuleIndex, cycle_outcomes, resolve_imports, scc_cycles,
)

import fit_mimicry as fm  # noqa: E402

KINDS = fm.KINDS
CYCLIC_KIND = "dep_cycle"
PARSER_LANGUAGE = {key: key for key in PARSER_KEYS}
EXTRA_COLUMNS = (
    "sha", "full_name", "committed_at", "attribution_kind",
    "scc_grown", "edge_in_existing_scc", "touched_loc_zero",
)
OUTPUT_COLUMNS = list(fm.required_columns()) + list(EXTRA_COLUMNS)
TOUCHED_DIFF_META = "diff_meta_json"


class CanonicalError(RuntimeError):
    """Input data or git state does not allow deriving canonical columns."""


@dataclass(frozen=True)
class FileStats:
    loc: int
    swallowed: tuple[int, ...]
    deep_if: tuple[int, ...]
    imports: tuple[Any, ...]


@dataclass(frozen=True)
class TouchedFile:
    loc: int
    swallowed: tuple[int, ...]
    deep_if: tuple[int, ...]
    spans: tuple[tuple[int, int], ...]
    nonempty: tuple[int, ...]
    cyclic: bool


@dataclass
class RevisionView:
    touched: dict[str, TouchedFile]
    dir_loc: int
    dir_counts: dict[str, int]
    repo_loc: int
    repo_counts: dict[str, int]


_GLOBALS: dict[str, Any] = {}


def _git_env_ok() -> None:
    os.environ.setdefault("GIT_TERMINAL_PROMPT", "0")


def _run_git(args: Sequence[str], repo: Path, timeout: int, *,
             input_data: bytes | None = None) -> bytes:
    _git_env_ok()
    return git_ops.run_git(list(args), repo, timeout, lazy_fetch=False,
                           input_data=input_data)


def _tree_entries(repo: Path, rev: str, timeout: int) -> dict[str, str]:
    out = _run_git(["ls-tree", "-r", "-z", rev], repo, timeout)
    entries: dict[str, str] = {}
    for record in out.split(b"\0"):
        if not record:
            continue
        meta, path_b = record.split(b"\t", 1)
        cols = meta.decode("utf-8", errors="replace").split()
        if len(cols) >= 3 and cols[1] == "blob":
            entries[path_b.decode("utf-8", errors="replace")] = cols[2]
    return entries


def _read_blobs(repo: Path, oids: Iterable[str], timeout: int) -> dict[str, bytes | None]:
    unique = sorted(set(oids))
    if not unique:
        return {}
    payload = "".join(f"{oid}\n" for oid in unique).encode("utf-8")
    out = _run_git(["cat-file", "--batch"], repo, timeout, input_data=payload)
    result: dict[str, bytes | None] = {}
    pos = 0
    for oid in unique:
        nl = out.find(b"\n", pos)
        if nl < 0:
            raise CanonicalError("truncated cat-file --batch output")
        header = out[pos:nl].decode("utf-8", errors="replace")
        pos = nl + 1
        parts = header.split()
        if len(parts) >= 2 and parts[1] == "missing":
            raise CanonicalError(f"blob {oid} missing locally (read-only cache)")
        if len(parts) < 3 or parts[1] != "blob" or not parts[2].isdigit():
            raise CanonicalError(f"unexpected cat-file header: {header[:200]}")
        size = int(parts[2])
        result[oid] = out[pos:pos + size]
        pos += size + 1
    return result


def _diff_hunks(repo: Path, sha: str, lang_group: str, timeout: int) -> dict[str, list[git_ops.DiffHunk]]:
    specs = git_ops._pathspecs(list(LANG_EXTENSIONS[lang_group]), non_code_segments_for_diff())
    text = _run_git(
        ["diff", "--no-color", "--no-renames", "--unified=0", f"{sha}^", sha, "--", *specs],
        repo, timeout,
    ).decode("utf-8", errors="replace")
    return git_ops._parse_unified_zero(text).hunks


def _first_parent(repo: Path, sha: str, timeout: int) -> str:
    line = _run_git(["rev-list", "--parents", "-n", "1", sha], repo, timeout).decode().strip()
    parts = line.split()
    if len(parts) != 2:
        raise CanonicalError(f"expected single-parent commit {sha}, got {parts!r}")
    return parts[1]


def _span_nodes(path: str, text: str) -> tuple[tuple[int, int], ...]:
    language = language_of(path)
    if language == "python":
        return _python_spans(text)
    return _treesitter_spans(path, text, language)


def _python_spans(text: str) -> tuple[tuple[int, int], ...]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return ()
    spans: list[tuple[int, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            end = getattr(node, "end_lineno", None) or node.lineno
            spans.append((int(node.lineno), int(end)))
    return tuple(sorted(set(spans)))


def _treesitter_spans(path: str, text: str, parser_key: str) -> tuple[tuple[int, int], ...]:
    parser = Parser(PARSER_KEYS[parser_key])
    tree = parser.parse(text.encode("utf-8", errors="replace"))
    if tree.root_node.has_error:
        return ()
    spans: list[tuple[int, int]] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type in FUNCTION_SCOPE_KINDS or node.type in CLASS_SCOPE_KINDS or node.type == "class":
            spans.append((node.start_point[0] + 1, node.end_point[0] + 1))
        stack.extend(node.children)
    return tuple(sorted(set(spans)))


def _parse_stats(path: str, text: str) -> FileStats:
    parsed = parse_file(path, text)
    loc = sum(1 for line in text.splitlines() if line.strip())
    return FileStats(
        loc=loc,
        swallowed=tuple(int(o.block_line) for o in parsed.swallowed),
        deep_if=tuple(int(o.block_line) for o in parsed.deep_if),
        imports=tuple(parsed.imports),
    )


def _stats_cached(path: str, blob: str, text: str, cache: dict[tuple[str, str], FileStats]) -> FileStats:
    key = (language_of(path), blob)
    if key not in cache:
        cache[key] = _parse_stats(path, text)
    return cache[key]


def _spans_cached(path: str, blob: str, text: str,
                  cache: dict[tuple[str, str], tuple[tuple[int, int], ...]]) -> tuple[tuple[int, int], ...]:
    key = (language_of(path), blob)
    if key not in cache:
        cache[key] = _span_nodes(path, text)
    return cache[key]


def _own_entries(repo: Path, rev: str, tree_cache: dict[str, dict[str, str]],
                 cfg: Config, full_name: str, lang_group: str, timeout: int) -> dict[str, str]:
    if rev not in tree_cache:
        exts = set(LANG_EXTENSIONS[lang_group])
        entries = _tree_entries(repo, rev, timeout)
        tree_cache[rev] = {
            path: blob for path, blob in entries.items()
            if posixpath.splitext(path)[1].lower() in exts
            and classify_file(cfg, full_name, path).category == "own"
        }
    return tree_cache[rev]


def _edges_for(own: dict[str, str], stats: dict[str, FileStats]) -> dict[str, set[str]]:
    index = ModuleIndex.build(frozenset(own))
    edges: dict[str, set[str]] = {}
    for path in sorted(own):
        parsed = ParsedFile(path=path, language=language_of(path),
                            imports=list(stats[path].imports))
        resolution = resolve_imports(path, parsed, index)
        if resolution.targets:
            edges[path] = set(resolution.targets)
    return edges


def _counts_for(stats: FileStats, cyclic: bool) -> dict[str, int]:
    return {
        "swallowed_error": len(stats.swallowed),
        "deep_if": len(stats.deep_if),
        CYCLIC_KIND: 1 if cyclic else 0,
    }


def _add_counts(target: dict[str, int], counts: dict[str, int]) -> None:
    for kind in KINDS:
        target[kind] = target.get(kind, 0) + counts[kind]


def _revision_view(repo: Path, rev: str, touched_set: set[str], touched_dirs: set[str],
                   stats_cache: dict[tuple[str, str], FileStats],
                   spans_cache: dict[tuple[str, str], tuple[tuple[int, int], ...]],
                   tree_cache: dict[str, dict[str, str]],
                   cfg: Config, full_name: str, lang_group: str, timeout: int) -> RevisionView:
    own = _own_entries(repo, rev, tree_cache, cfg, full_name, lang_group, timeout)
    blobs = _read_blobs(repo, own.values(), timeout)
    stats_by_path: dict[str, FileStats] = {}
    for path, blob in own.items():
        raw = blobs.get(blob)
        if raw is None:
            raise CanonicalError(f"missing blob content for {path}@{rev}")
        text = raw.decode("utf-8", errors="replace")
        stats_by_path[path] = _stats_cached(path, blob, text, stats_cache)
    edges = _edges_for(own, stats_by_path)
    cyclic_files = {path for comp in scc_cycles(edges) for path in comp}
    touched: dict[str, TouchedFile] = {}
    dir_loc = 0
    dir_counts: dict[str, int] = {}
    repo_loc = 0
    repo_counts: dict[str, int] = {}
    for path in sorted(own):
        stats = stats_by_path[path]
        blob = own[path]
        cyclic = path in cyclic_files
        if path in touched_set:
            raw = blobs.get(blob)
            if raw is None:
                raise CanonicalError(f"missing blob content for {path}@{rev}")
            text = raw.decode("utf-8", errors="replace")
            spans = _spans_cached(path, blob, text, spans_cache)
            nonempty = tuple(i for i, line in enumerate(text.splitlines(), 1) if line.strip())
            touched[path] = TouchedFile(
                loc=stats.loc, swallowed=stats.swallowed, deep_if=stats.deep_if,
                spans=spans, nonempty=nonempty, cyclic=cyclic,
            )
            continue
        counts = _counts_for(stats, cyclic)
        if (posixpath.dirname(path) or ".") in touched_dirs:
            dir_loc += stats.loc
            _add_counts(dir_counts, counts)
        else:
            repo_loc += stats.loc
            _add_counts(repo_counts, counts)
    return RevisionView(touched, dir_loc, dir_counts, repo_loc, repo_counts)


def _changed_parent_lines(hunks: list[git_ops.DiffHunk]) -> set[int]:
    lines: set[int] = set()
    for hunk in hunks:
        if hunk.old_count > 0:
            start = max(1, hunk.old_start)
            lines.update(range(start, hunk.old_start + hunk.old_count))
        else:
            lines.add(hunk.old_start if hunk.old_start >= 1 else 1)
    return lines


def _select_spans(info: TouchedFile | None, changed: set[int]) -> list[tuple[int, int]]:
    if info is None or not changed:
        return []
    chosen: set[tuple[int, int]] = set()
    spans = info.spans
    for line in changed:
        containing = [span for span in spans if span[0] <= line <= span[1]]
        if containing:
            chosen.add(min(containing, key=lambda s: (s[1] - s[0], s[0])))
    return _merge_intervals(sorted(chosen))


def _merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[list[int]] = []
    for start, end in intervals:
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def _inside(line: int, intervals: Sequence[tuple[int, int]]) -> bool:
    return any(start <= line <= end for start, end in intervals)


def _func_loc(info: TouchedFile, intervals: Sequence[tuple[int, int]]) -> int:
    return sum(1 for line in info.nonempty if _inside(line, intervals))


@dataclass
class FeatureRow:
    repo_id: str
    lang_group: str
    sha: str
    added_own_lines: int
    files_touched: int
    touched_loc: int
    touched_loc_raw: int
    density: dict[str, float]
    counts_touched: dict[str, int]
    func_counts: dict[str, int]
    file_counts: dict[str, int]
    func_loc: int
    file_loc: int
    func_loc_dep: int
    dir_loc: int
    dir_counts: dict[str, int]
    repo_loc: int
    repo_counts: dict[str, int]


def _commit_features(repo_id: str, lang_group: str, sha: str, added_lines: int,
                     touched_files: list[str], hunks: dict[str, list[git_ops.DiffHunk]],
                     view: RevisionView) -> FeatureRow:
    touched = sorted(set(touched_files))
    touched_set = set(touched)
    touched_loc = 0
    counts = {kind: 0 for kind in KINDS}
    func_counts = {kind: 0 for kind in KINDS}
    file_counts = {kind: 0 for kind in KINDS}
    func_loc = 0
    per_file_spans: dict[str, list[tuple[int, int]]] = {}
    for path in touched:
        info = view.touched.get(path)
        if info is None:
            continue
        touched_loc += info.loc
        counts["swallowed_error"] += len(info.swallowed)
        counts["deep_if"] += len(info.deep_if)
        counts[CYCLIC_KIND] += 1 if info.cyclic else 0
        intervals = _select_spans(info, _changed_parent_lines(hunks.get(path, [])))
        per_file_spans[path] = intervals
        func_loc += _func_loc(info, intervals)
    for path in touched:
        info = view.touched.get(path)
        if info is None:
            continue
        intervals = per_file_spans.get(path, [])
        in_func_sw = sum(1 for line in info.swallowed if _inside(line, intervals))
        in_func_dp = sum(1 for line in info.deep_if if _inside(line, intervals))
        func_counts["swallowed_error"] += in_func_sw
        func_counts["deep_if"] += in_func_dp
        file_counts["swallowed_error"] += len(info.swallowed) - in_func_sw
        file_counts["deep_if"] += len(info.deep_if) - in_func_dp
    # dep_cycle is file-level: its nearest ("func") ring is the touched files.
    func_counts[CYCLIC_KIND] = counts[CYCLIC_KIND]
    file_counts[CYCLIC_KIND] = 0
    func_loc_dep = touched_loc
    file_loc = max(0, touched_loc - func_loc)
    density = _densities(counts, touched_loc)
    return FeatureRow(
        repo_id=repo_id, lang_group=lang_group, sha=sha,
        added_own_lines=added_lines, files_touched=len(touched),
        touched_loc=touched_loc, touched_loc_raw=touched_loc,
        density=density, counts_touched=counts,
        func_counts=func_counts, file_counts=file_counts,
        func_loc=func_loc, file_loc=file_loc, func_loc_dep=func_loc_dep,
        dir_loc=view.dir_loc, dir_counts=view.dir_counts,
        repo_loc=view.repo_loc, repo_counts=view.repo_counts,
    )


def _densities(counts: dict[str, int], loc: int) -> dict[str, float]:
    return {kind: (1000.0 * counts[kind] / loc if loc > 0 else 0.0) for kind in KINDS}


def _row_from_feature(feature: FeatureRow, meta: dict[str, Any]) -> dict[str, Any]:
    row: dict[str, Any] = {
        "repo_id": feature.repo_id,
        "lang_group": feature.lang_group,
        "attribution_role": "direct_agent",
        "added_own_lines": feature.added_own_lines,
        "files_touched": feature.files_touched,
        "touched_loc": feature.touched_loc,
        "sha": feature.sha,
        "full_name": meta["full_name"],
        "committed_at": meta["committed_at"],
        "attribution_kind": meta["attribution_kind"],
        "scc_grown": int(meta.get("scc_grown", 0)),
        "edge_in_existing_scc": int(meta.get("edge_in_existing_scc", 0)),
        "touched_loc_zero": int(feature.touched_loc == 0),
    }
    outcomes = {
        "swallowed_error": (
            int(meta["new_gross_swallowed"]), int(meta["removed_swallowed"]),
            int(meta["touched_existing_swallowed"]),
        ),
        "deep_if": (
            int(meta["new_gross_deep_if"]), int(meta["removed_deep_if"]),
            int(meta["touched_existing_deep_if"]),
        ),
        CYCLIC_KIND: (int(meta["scc_new"]), 0, 0),
    }
    for kind in KINDS:
        gross, removed, touched_existing = outcomes[kind]
        row[f"new_gross_{kind}"] = gross
        row[f"removed_{kind}"] = removed
        row[f"touched_existing_{kind}"] = touched_existing
        row[f"density_{kind}"] = feature.density[kind]
        row[f"flag_{kind}"] = 1 if feature.density[kind] > 0 else 0
        row[f"density_func_{kind}"] = _density_or_zero(
            feature.func_counts[kind], feature.func_loc_dep if kind == CYCLIC_KIND else feature.func_loc)
        row[f"density_file_{kind}"] = _density_or_zero(feature.file_counts[kind], feature.file_loc)
        row[f"density_dir_{kind}"] = _density_or_zero(feature.dir_counts.get(kind, 0), feature.dir_loc)
        row[f"density_repo_{kind}"] = _density_or_zero(feature.repo_counts.get(kind, 0), feature.repo_loc)
        row[f"density_invisible_{kind}"] = row[f"density_dir_{kind}"]
    return row


def _density_or_zero(count: int, loc: int) -> float:
    return 1000.0 * count / loc if loc > 0 else 0.0


def _diff_offline_changes(repo: Path, sha: str, lang_group: str,
                          timeout: int) -> git_ops.DiffResult:
    specs = git_ops._pathspecs(
        list(LANG_EXTENSIONS[lang_group]), non_code_segments_for_diff(),
    )
    text = git_ops.run_git_text(
        ["diff", "--no-color", "--no-renames", "--unified=0", f"{sha}^", sha,
         "--", *specs],
        repo, timeout, lazy_fetch=False,
    )
    return git_ops._parse_unified_zero(text)


def recompute_commit_for_overrides(
    revfiles: RevFiles, repo_dir: Path, sha: str, cfg: Config,
    full_name: str, lang_group: str, timeout: int,
) -> dict[str, Any] | None:
    """Recompute outcomes and added own lines when classification overrides apply.

    Mirrors commits._compute_commit with lazy fetch disabled; recording starts at
    the first file classified own under cfg.  Returns None when no own lines remain.
    """
    parent = _first_parent(repo_dir, sha, timeout)
    changes = _diff_offline_changes(repo_dir, sha, lang_group, timeout)
    diff = changes.added
    hunks_by_file = changes.hunks
    if not diff:
        return None
    pre_analysis = revfiles.analysis(parent)
    post_analysis = revfiles.analysis(sha)
    touched_own: list[str] = []
    added_by_file: dict[str, set[int]] = {}
    for path, lines in sorted(diff.items()):
        if not lines:
            continue
        content = revfiles.content(sha, path)
        if content is None:
            continue
        cls = classify_file(cfg, full_name, path, content=content)
        if cls.category != Category.OWN.value:
            continue
        touched_own.append(path)
        added_by_file[path] = lines
    if not touched_own:
        return None
    post_edges, _, post_cyclic, post_cycle_lines = revfiles.reachable_graph(sha, touched_own)
    pre_edges, _, pre_cyclic, _pre_cycle_lines = revfiles.reachable_graph(parent, touched_own)
    added_own_lines = 0
    new_counts = {kind: 0 for kind in KINDS}
    for path in touched_own:
        content = revfiles.content(sha, path)
        lines = content.splitlines() if content is not None else []
        added = added_by_file[path]
        for line_no in added:
            if 1 <= line_no <= len(lines) and lines[line_no - 1].strip():
                added_own_lines += 1
        parsed = revfiles.parsed(sha, path)
        if parsed is None:
            continue
        added_swallowed = sum(
            1 for occ in parsed.swallowed
            if any(occ.line <= n <= occ.end_line for n in added)
        )
        added_deep = sum(1 for occ in parsed.deep_if if occ.line in added)
        cycle_lines = {line for p, line in post_cycle_lines if p == path}
        added_cycle = sum(1 for line in cycle_lines if line in added)
        new_counts["swallowed_error"] += added_swallowed
        new_counts["deep_if"] += added_deep
        new_counts["dep_cycle"] += added_cycle
    gross_swallowed = sum((post_analysis.swallowed - pre_analysis.swallowed).values())
    removed_swallowed = sum((pre_analysis.swallowed - post_analysis.swallowed).values())
    gross_deep = sum((post_analysis.deep_if - pre_analysis.deep_if).values())
    removed_deep = sum((pre_analysis.deep_if - post_analysis.deep_if).values())
    touched_swallowed, touched_deep = _touched_existing(
        revfiles, parent, touched_own, hunks_by_file,
    )
    cycle_counts = cycle_outcomes(
        pre_analysis.edges, pre_analysis.cycles,
        post_analysis.edges, post_analysis.cycles,
    )
    return {
        "sha": sha,
        "parent_sha": parent,
        "touched_files": touched_own,
        "added_own_lines": added_own_lines,
        "new_counts": new_counts,
        "new_gross_swallowed": gross_swallowed,
        "removed_swallowed": removed_swallowed,
        "touched_existing_swallowed": touched_swallowed,
        "new_gross_deep_if": gross_deep,
        "removed_deep_if": removed_deep,
        "touched_existing_deep_if": touched_deep,
        "scc_new": cycle_counts["scc_new"],
        "scc_grown": cycle_counts["scc_grown"],
        "edge_in_existing_scc": cycle_counts["edge_in_existing_scc"],
    }


def _repo_task(task: dict[str, Any]) -> dict[str, Any]:
    cfg: Config = _GLOBALS["cfg"]
    timeout: int = _GLOBALS["timeout"]
    repo_id = str(task["repo_id"])
    repo = Path(task["cache_dir"]) / repo_id
    stats_cache: dict[tuple[str, str], FileStats] = {}
    spans_cache: dict[tuple[str, str], tuple[tuple[int, int], ...]] = {}
    tree_cache: dict[str, dict[str, str]] = {}
    rows: list[dict[str, Any]] = []
    dropped = 0
    try:
        meta_by_sha = {row["sha"]: row for row in task["rows"]}
        override_active = bool(cfg.overrides) and task["full_name"] in cfg.overrides
        revfiles = None
        if override_active:
            revfiles = RevFiles(
                repo, cfg, task["full_name"], task["lang_group"], timeout,
                non_code_segments_for_diff(), lazy_fetch=False,
            )
        for row in task["rows"]:
            sha = row["sha"]
            meta = dict(meta_by_sha[sha])
            if revfiles is not None:
                recomputed = recompute_commit_for_overrides(
                    revfiles, repo, sha, cfg, task["full_name"],
                    task["lang_group"], timeout,
                )
                if recomputed is None or recomputed["added_own_lines"] <= 0:
                    dropped += 1
                    continue
                parent = recomputed["parent_sha"]
                touched = list(recomputed["touched_files"])
                added_lines = int(recomputed["added_own_lines"])
                for key in (
                    "new_gross_swallowed", "removed_swallowed",
                    "touched_existing_swallowed", "new_gross_deep_if",
                    "removed_deep_if", "touched_existing_deep_if",
                    "scc_new", "scc_grown", "edge_in_existing_scc",
                ):
                    meta[key] = recomputed[key]
            else:
                parent = _first_parent(repo, sha, timeout)
                touched = list(json.loads(row[TOUCHED_DIFF_META])["touched_files"])
                added_lines = int(row["added_own_lines"])
            touched_set = set(touched)
            touched_dirs = {posixpath.dirname(path) or "." for path in touched}
            view = _revision_view(
                repo, parent, touched_set, touched_dirs, stats_cache,
                spans_cache, tree_cache, cfg, task["full_name"], task["lang_group"], timeout,
            )
            hunks = _diff_hunks(repo, sha, task["lang_group"], timeout)
            feature = _commit_features(
                repo_id, task["lang_group"], sha, added_lines,
                touched, hunks, view,
            )
            rows.append(_row_from_feature(feature, meta))
        return {"repo_id": repo_id, "rows": rows, "error": None,
                "rows_total": len(task["rows"]), "rows_dropped": dropped}
    except Exception as exc:  # per-repo failure is explicit in summary
        return {"repo_id": repo_id, "rows": [], "error": f"{type(exc).__name__}: {exc}",
                "rows_total": len(task["rows"]), "rows_dropped": dropped}


def _load_inputs(export_path: Path, db_path: Path, manifest_path: Path,
                 repos_path: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]]]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    main_ids = {str(item["id"]) for item in manifest["repos"]}
    repos = {
        row["id"]: row for row in csv.DictReader(repos_path.open(encoding="utf-8", newline=""))
        if row["id"] in main_ids
    }
    if len(repos) != len(main_ids):
        raise CanonicalError("repos file does not cover all main manifest repositories")
    export_rows = [
        row for row in csv.DictReader(export_path.open(encoding="utf-8", newline=""))
        if row["attribution_role"] == "direct_agent" and row["repo_id"] in main_ids
    ]
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        db_rows = {
            (str(row["repo_id"]), row["sha"]): dict(row)
            for row in conn.execute("SELECT * FROM commit_samples")
            if str(row["repo_id"]) in main_ids
        }
    finally:
        conn.close()
    merged: list[dict[str, Any]] = []
    for export_row in export_rows:
        key = (export_row["repo_id"], export_row["sha"])
        db_row = db_rows.get(key)
        if db_row is None:
            raise CanonicalError(f"commit sample {key} missing in catalog database")
        item = {**export_row, TOUCHED_DIFF_META: db_row[TOUCHED_DIFF_META],
                "full_name": repos[export_row["repo_id"]]["full_name"]}
        merged.append(item)
    return merged, repos


def _group_tasks(rows: list[dict[str, Any]], repos: dict[str, dict[str, str]],
                 cache_dir: Path, only_repo_ids: set[str] | None) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if only_repo_ids is not None and row["repo_id"] not in only_repo_ids:
            continue
        grouped.setdefault(row["repo_id"], []).append(row)
    tasks: list[dict[str, Any]] = []
    for repo_id in sorted(grouped, key=int):
        rows_for_repo = sorted(grouped[repo_id], key=lambda r: (r["committed_at"], r["sha"]))
        meta = repos[repo_id]
        tasks.append({
            "repo_id": repo_id,
            "full_name": meta["full_name"],
            "lang_group": meta["lang_group"],
            "cache_dir": str(cache_dir),
            "rows": rows_for_repo,
        })
    return tasks


def _init_worker(config_path: str, timeout: int) -> None:
    _GLOBALS["cfg"] = load_config(Path(config_path))
    _GLOBALS["timeout"] = timeout


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row[column] for column in OUTPUT_COLUMNS})


def build(args: argparse.Namespace) -> dict[str, Any]:
    export_path = Path(args.export)
    cfg = load_config(Path(args.config))
    inputs, repos = _load_inputs(export_path, Path(args.db), Path(args.manifest), Path(args.repos))
    only_ids = set(args.repo_ids.split(",")) if args.repo_ids else None
    tasks = _group_tasks(inputs, repos, Path(args.cache), only_ids)
    if args.limit_repos:
        tasks = tasks[:args.limit_repos]
    workers = max(1, args.workers)
    results: list[dict[str, Any]] = []
    if workers == 1:
        _init_worker(args.config, args.timeout)
        for task in tasks:
            results.append(_repo_task(task))
    else:
        context = multiprocessing.get_context("fork")
        with ProcessPoolExecutor(
            max_workers=workers, mp_context=context,
            initializer=_init_worker, initargs=(args.config, args.timeout),
        ) as pool:
            futures = [pool.submit(_repo_task, task) for task in tasks]
            for future in as_completed(futures):
                results.append(future.result())
    rows = [row for result in results for row in result["rows"]]
    rows.sort(key=lambda r: (int(r["repo_id"]), r["committed_at"], r["sha"]))
    errors = [
        {"repo_id": r["repo_id"], "error": r["error"], "rows": r["rows_total"]}
        for r in sorted(results, key=lambda r: int(r["repo_id"])) if r["error"]
    ]
    out_path = Path(args.out)
    _write_csv(out_path, rows)
    summary = {
        "input_export": str(export_path),
        "input_export_sha256": _sha256(export_path),
        "output": str(out_path),
        "output_sha256": _sha256(out_path),
        "tasks": len(tasks),
        "rows": len(rows),
        "rows_with_touched_loc_zero": sum(1 for row in rows if int(row["touched_loc"]) == 0),
        "rows_total_input": sum(task["rows_total"] if "rows_total" in task else len(task["rows"]) for task in tasks),
        "rows_dropped_by_overrides": sum(int(result.get("rows_dropped", 0)) for result in results),
        "overrides": sorted(cfg.overrides) if cfg.overrides else [],
        "errors": errors,
        "workers": workers,
    }
    if args.summary:
        Path(args.summary).parent.mkdir(parents=True, exist_ok=True)
        Path(args.summary).write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                      encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return summary


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", required=True, help="frozen wave-1 commit_samples.csv")
    parser.add_argument("--db", required=True, help="frozen wave-1 catalog.sqlite (read-only)")
    parser.add_argument("--cache", required=True, help="frozen wave-1 clone cache (read-only)")
    parser.add_argument("--manifest", required=True, help="wave1_manifest.json (main only)")
    parser.add_argument("--repos", required=True, help="accepted_candidates.csv of wave 1")
    parser.add_argument("--config", required=True, help="config with overrides for classification")
    parser.add_argument("--out", required=True)
    parser.add_argument("--summary", default=None)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--limit-repos", type=int, default=0)
    parser.add_argument("--repo-ids", default=None)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    summary = build(args)
    return 0 if not summary["errors"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
