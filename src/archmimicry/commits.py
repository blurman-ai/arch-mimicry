"""Sampled commit diffs: new debt occurrences per 1000 added own lines."""
from __future__ import annotations

import hashlib
import json
import multiprocessing
import sqlite3
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from typing import Any

from . import budget, db, git_ops
from .attribution import AttributionClassifier, AttributionKind, attribution_fingerprint
from .config import Config
from .git_ops import GitCommit, GitError
from .owncode import (
    BUILD_SEGMENTS, LANG_EXTENSIONS, Category, classify_file, non_code_segments_for_diff,
)
from .parsing import ParsedFile, language_of, parse_file
from .selection import PARTITION_MEASUREMENT_KEY
from .signals import ModuleIndex, cycle_outcomes, resolve_imports, scc_cycles
from .screening import bundle_cache_key

# DECISION 2026-12-19: bump the commit-sampling version while keeping the frozen
# pilot analyzer_version, so old screen bundles and old columns stay comparable.
SAMPLING_VERSION = "2026-12-19.1"
KINDS = ("swallowed_error", "deep_if", "dep_cycle")


def sampling_fingerprint(cfg: Config) -> str:
    limits = cfg.limits
    payload = {
        "sampling_version": SAMPLING_VERSION,
        "analyzer_version": limits.analyzer_version,
        "max_agent": limits.max_agent_commits_sample,
        "max_human": limits.max_human_commits_sample,
        "band_factor": limits.human_size_band_factor,
        "try_limit": limits.commit_diff_try_limit,
        "history_days": limits.history_days,
        "attribution": attribution_fingerprint(cfg.attribution),
    }
    # Keep the historical fingerprint unchanged for configs without overrides;
    # overrides change outcomes and must invalidate cached commit sampling.
    if cfg.overrides:
        payload["overrides"] = cfg.overrides
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def parse_as_of(text: str) -> datetime:
    """Parse an optional reference time for a reproducible history cutoff.

    DECISION 2026-12-19: the wall-clock cutoff of the pilot drifts between days;
    --as-of pins it to the frozen #001 run time (not confirmed by the owner).
    """
    normalized = text.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(f"invalid --as-of timestamp: {text!r}") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"--as-of must include a timezone: {text!r}")
    return parsed.astimezone(timezone.utc)


def _as_of_label(as_of: datetime | None) -> str:
    if as_of is None:
        return "now"
    return as_of.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sampling_cache_key(head_sha: str, cfg: Config, as_of: datetime | None) -> str:
    base = f"{head_sha}|{cfg.limits.analyzer_version}|{sampling_fingerprint(cfg)}"
    if as_of is None:
        return base
    return f"{base}|as_of={_as_of_label(as_of)}"


def _evenly(items: list, limit: int) -> list:
    if limit <= 0:
        return []
    if len(items) <= limit:
        return list(items)
    if limit == 1:
        return [items[0]]
    indices = sorted({round(i * (len(items) - 1) / (limit - 1)) for i in range(limit)})
    return [items[i] for i in indices]


@dataclass
class RevisionAnalysis:
    swallowed: Counter[str]
    deep_if: Counter[str]
    edges: dict[str, set[str]]
    cycles: list[list[str]]


class RevFiles:
    """Lazy access to own-code files at arbitrary revisions in a partial clone."""

    def __init__(self, repo_dir, cfg: Config, full_name: str, lang_group: str,
                 timeout: int, excluded_segments: list[str], *,
                 lazy_fetch: bool = True):
        self.repo_dir = repo_dir
        self.cfg = cfg
        self.full_name = full_name
        self.lang_group = lang_group
        self.timeout = timeout
        self.extensions = list(LANG_EXTENSIONS[lang_group])
        self.excluded_segments = excluded_segments
        self.lazy_fetch = lazy_fetch
        self._tree_blobs_cache: dict[str, dict[str, str]] = {}
        self._own_blobs_cache: dict[str, dict[str, str]] = {}
        self._content_cache: dict[str, str | None] = {}
        self._parsed_cache: dict[tuple[str, str], ParsedFile | None] = {}
        self._index_cache: dict[str, ModuleIndex] = {}
        self._analysis_cache: dict[str, RevisionAnalysis] = {}

    def tree_blobs(self, rev: str) -> dict[str, str]:
        if rev not in self._tree_blobs_cache:
            entries = git_ops.list_tree_blobs(self.repo_dir, rev, self.timeout)
            self._tree_blobs_cache[rev] = {path: blob for path, blob in entries}
        return self._tree_blobs_cache[rev]

    def own_blobs(self, rev: str) -> dict[str, str]:
        if rev in self._own_blobs_cache:
            return self._own_blobs_cache[rev]
        exts = set(self.extensions)
        own: dict[str, str] = {}
        for path, blob in self.tree_blobs(rev).items():
            if PurePosixPath(path).suffix.lower() not in exts:
                continue
            cls = classify_file(self.cfg, self.full_name, path)
            if cls.category == Category.OWN.value:
                own[path] = blob
        self._own_blobs_cache[rev] = own
        return own

    def own_paths(self, rev: str) -> set[str]:
        return set(self.own_blobs(rev))

    def index(self, rev: str) -> ModuleIndex:
        if rev not in self._index_cache:
            self._index_cache[rev] = ModuleIndex.build(self.own_paths(rev))
        return self._index_cache[rev]

    def ensure_contents(self, blobs: list[str]) -> None:
        missing = sorted({blob for blob in blobs if blob not in self._content_cache})
        if not missing:
            return
        fetched = git_ops.show_blobs(
            self.repo_dir, missing, self.timeout, lazy_fetch=self.lazy_fetch,
        )
        for blob in missing:
            data = fetched[blob]
            self._content_cache[blob] = (
                None if data is None else data.decode("utf-8", errors="replace")
            )

    def content(self, rev: str, path: str) -> str | None:
        tree = self.tree_blobs(rev)
        if path not in tree:
            return None
        blob = tree[path]
        if blob not in self._content_cache:
            self.ensure_contents([blob])
        return self._content_cache[blob]

    def parsed_blob(self, path: str, blob: str) -> ParsedFile | None:
        language = language_of(path)
        key = (language, blob)
        if key in self._parsed_cache:
            return self._parsed_cache[key]
        if blob not in self._content_cache:
            self.ensure_contents([blob])
        text = self._content_cache[blob]
        if text is None:
            self._parsed_cache[key] = None
            return None
        parsed = parse_file(path, text)
        self._parsed_cache[key] = parsed
        return parsed

    def parsed(self, rev: str, path: str) -> ParsedFile | None:
        own = self.own_blobs(rev)
        if path not in own:
            return None
        return self.parsed_blob(path, own[path])

    def analysis(self, rev: str) -> RevisionAnalysis:
        if rev in self._analysis_cache:
            return self._analysis_cache[rev]
        blobs = self.own_blobs(rev)
        self.ensure_contents(list(blobs.values()))
        index = self.index(rev)
        swallowed: Counter[str] = Counter()
        deep_if: Counter[str] = Counter()
        edges: dict[str, set[str]] = {}
        for path in sorted(blobs):
            parsed = self.parsed_blob(path, blobs[path])
            if parsed is None:
                continue
            for occ in parsed.swallowed:
                swallowed[occ.fingerprint] += 1
            for occ in parsed.deep_if:
                deep_if[occ.fingerprint] += 1
            res = resolve_imports(path, parsed, index)
            if res.targets:
                edges[path] = set(res.targets)
        result = RevisionAnalysis(
            swallowed=swallowed,
            deep_if=deep_if,
            edges=edges,
            cycles=scc_cycles(edges),
        )
        self._analysis_cache[rev] = result
        return result

    def reachable_graph(self, rev: str, starts: list[str]):
        """BFS from starts over own-code imports; returns edges, edge_lines, cyclic_files, cycle_lines."""
        index = self.index(rev)
        edges: dict[str, set[str]] = {}
        edge_lines: list[tuple[str, int, str]] = []
        seen: set[str] = set()
        queue = [p for p in starts if p in self.own_paths(rev)]
        while queue:
            path = queue.pop()
            if path in seen:
                continue
            seen.add(path)
            parsed = self.parsed(rev, path)
            if parsed is None:
                continue
            res = resolve_imports(path, parsed, index)
            if res.targets:
                edges[path] = set(res.targets)
            for line, target in res.edges:
                edge_lines.append((path, line, target))
                if target not in seen and target in self.own_paths(rev):
                    queue.append(target)
        cycles = scc_cycles(edges)
        cyclic_files: set[str] = set()
        for comp in cycles:
            cyclic_files.update(comp)
        cycle_lines: set[tuple[str, int]] = set()
        for path, line, target in edge_lines:
            if path in cyclic_files and target in cyclic_files:
                for comp in cycles:
                    if path in comp and target in comp:
                        cycle_lines.add((path, line))
                        break
        return edges, edge_lines, cyclic_files, cycle_lines


def _span_touched(start: int, end: int, hunks: list[git_ops.DiffHunk]) -> bool:
    """Whether a hunk adds lines inside an old occurrence line span.

    DECISION 2026-12-19: a pure insertion after old line k is inside [start, end]
    when start <= k < end; a replacement touches when old ranges overlap.
    """
    for hunk in hunks:
        if hunk.new_count <= 0:
            continue
        if hunk.old_count > 0:
            old_end = hunk.old_start + hunk.old_count - 1
            if hunk.old_start <= end and old_end >= start:
                return True
        elif start <= hunk.old_start < end:
            return True
    return False


def _touched_existing(
    revfiles: RevFiles,
    parent: str,
    touched_own: list[str],
    hunks_by_file: dict[str, list[git_ops.DiffHunk]],
) -> tuple[int, int]:
    swallowed = deep_if = 0
    for path in touched_own:
        pre_parsed = revfiles.parsed(parent, path)
        if pre_parsed is None:
            continue
        hunks = hunks_by_file[path]
        for occ in pre_parsed.swallowed:
            if _span_touched(occ.block_line, occ.block_end_line, hunks):
                swallowed += 1
        for occ in pre_parsed.deep_if:
            if _span_touched(occ.block_line, occ.block_end_line, hunks):
                deep_if += 1
    return swallowed, deep_if


def _compute_commit(
    repo_dir,
    commit: GitCommit,
    cfg: Config,
    full_name: str,
    lang_group: str,
    revfiles: RevFiles,
    attribution_kind: str,
    evidence: tuple[dict, ...],
) -> dict[str, Any] | None:
    if not commit.parents:
        return None
    parent = commit.parents[0]
    timeout = cfg.limits.git_timeout_seconds
    extensions = list(LANG_EXTENSIONS[lang_group])
    excluded = non_code_segments_for_diff()
    try:
        changes = git_ops.diff_changes(repo_dir, commit.sha, extensions, excluded, timeout)
    except GitError:
        return None
    diff = changes.added
    hunks_by_file = changes.hunks
    if not diff:
        return None
    pre_analysis = revfiles.analysis(parent)
    post_analysis = revfiles.analysis(commit.sha)
    touched_own: list[str] = []
    added_by_file: dict[str, set[int]] = {}
    for path, lines in sorted(diff.items()):
        if not lines:
            continue
        content = revfiles.content(commit.sha, path)
        if content is None:
            continue
        cls = classify_file(cfg, full_name, path, content=content)
        if cls.category != Category.OWN.value:
            continue
        touched_own.append(path)
        added_by_file[path] = lines
    if not touched_own:
        return None
    post_edges, _, post_cyclic, post_cycle_lines = revfiles.reachable_graph(commit.sha, touched_own)
    pre_edges, _, pre_cyclic, pre_cycle_lines = revfiles.reachable_graph(parent, touched_own)

    added_own_lines = 0
    post_lines_cache: dict[str, list[str]] = {}
    new_counts = {kind: 0 for kind in KINDS}
    for path in touched_own:
        content = revfiles.content(commit.sha, path)
        lines = content.splitlines() if content is not None else []
        post_lines_cache[path] = lines
        added = added_by_file[path]
        for line_no in added:
            if 1 <= line_no <= len(lines) and lines[line_no - 1].strip():
                added_own_lines += 1
        parsed = revfiles.parsed(commit.sha, path)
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

    local_context: dict[str, bool] = {}
    swallowed_dirty = deep_dirty = cycle_dirty = False
    for path in touched_own:
        pre_parsed = revfiles.parsed(parent, path)
        if pre_parsed is not None:
            if pre_parsed.swallowed:
                swallowed_dirty = True
            if pre_parsed.deep_if:
                deep_dirty = True
        if path in pre_cyclic:
            cycle_dirty = True
    local_context["swallowed_error"] = swallowed_dirty
    local_context["deep_if"] = deep_dirty
    local_context["dep_cycle"] = cycle_dirty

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
        "sha": commit.sha,
        "committed_at": datetime.fromtimestamp(commit.timestamp, tz=timezone.utc)
        .strftime("%Y-%m-%dT%H:%M:%SZ"),
        "attribution_kind": attribution_kind,
        "evidence": list(evidence),
        "added_own_lines": added_own_lines,
        "new_counts": new_counts,
        "local_context": local_context,
        "touched_files": touched_own,
        "pre_cyclic_files": sorted(pre_cyclic)[:50],
        "post_cycle_count": len([1 for p, _ in post_cycle_lines if p in touched_own]),
        "edges_touched": len(post_edges),
        "new_gross_swallowed": gross_swallowed,
        "removed_swallowed": removed_swallowed,
        "net_swallowed": gross_swallowed - removed_swallowed,
        "touched_existing_swallowed": touched_swallowed,
        "new_gross_deep_if": gross_deep,
        "removed_deep_if": removed_deep,
        "net_deep_if": gross_deep - removed_deep,
        "touched_existing_deep_if": touched_deep,
        "scc_new": cycle_counts["scc_new"],
        "scc_grown": cycle_counts["scc_grown"],
        "edge_in_existing_scc": cycle_counts["edge_in_existing_scc"],
    }


def _sample_worker(cfg: Config, repo_id: int) -> dict[str, Any]:
    conn = db.connect(cfg)
    try:
        return sample_repo_commits(conn, cfg, repo_id)
    finally:
        conn.close()


def partition_for(conn: sqlite3.Connection, repo_id: int) -> str | None:
    row = db.get_measurement(conn, repo_id, PARTITION_MEASUREMENT_KEY)
    if row is None or row["status"] != "ok":
        return None
    value = json.loads(row["value_json"])
    partition = value.get("partition")
    if partition not in ("main", "deferred"):
        raise ValueError(f"repo {repo_id} has unknown partition {partition!r}")
    return partition


def _sample_one_process(cfg: Config, repo_id: int, as_of: datetime | None,
                        ) -> tuple[int, dict[str, Any] | None, str | None]:
    conn = db.connect(cfg)
    try:
        row = db.get_measurement(conn, repo_id, "commit_sampling")
        head_row = conn.execute("SELECT head_sha FROM repos WHERE id = ?", (repo_id,)).fetchone()
        if head_row is None:
            return repo_id, None, f"repo {repo_id} is not in catalog"
        key = _sampling_cache_key(head_row["head_sha"], cfg, as_of)
        if row is not None and row["status"] == "ok":
            cached = json.loads(row["value_json"])
            if cached["cache_key"] == key:
                return repo_id, {**cached, "cache_hit": True}, None
        summary = sample_repo_commits(conn, cfg, repo_id, as_of=as_of)
        return repo_id, summary, None
    except Exception as exc:  # per-repo failure is recorded, run continues
        return repo_id, None, f"{type(exc).__name__}: {exc}"
    finally:
        conn.close()


def sample_accepted(conn: sqlite3.Connection, cfg: Config, *, limit: int | None = None,
                    workers: int | None = None,
                    as_of: datetime | None = None) -> dict[str, Any]:
    ids = [int(row["id"]) for row in conn.execute(
        "SELECT id FROM repos WHERE status = 'accepted' ORDER BY id ASC"
    )]
    deferred_skipped = 0
    if cfg.manifest.holdout_fraction > 0.0:
        main_ids: list[int] = []
        for repo_id in ids:
            partition = partition_for(conn, repo_id)
            if partition is None:
                raise ValueError(f"repo {repo_id} has no selection_partition")
            if partition == "deferred":
                deferred_skipped += 1
                continue
            main_ids.append(repo_id)
        ids = main_ids
    if limit is not None:
        ids = ids[:limit]
    run_id = db.start_run(conn, "sample", {
        "limit": limit, "workers": workers, "as_of": _as_of_label(as_of),
    })
    stats = {
        "repos": len(ids), "sampled": 0, "cache_hits": 0,
        "deferred_skipped": deferred_skipped, "errors": [],
    }
    if not ids:
        db.finish_run(conn, run_id, stats)
        return stats
    workers_n = workers if workers is not None else cfg.limits.workers

    def record(result: tuple[int, dict[str, Any] | None, str | None]) -> None:
        repo_id, summary, error = result
        if error is not None:
            stats["errors"].append(f"{repo_id}: {error}")
            return
        stats["sampled"] += 1
        stats["cache_hits"] += 1 if summary["cache_hit"] else 0
    if workers_n <= 1:
        for rid in ids:
            record(_sample_one_process(cfg, rid, as_of))
    else:
        context = multiprocessing.get_context("fork")
        with ProcessPoolExecutor(max_workers=workers_n, mp_context=context) as pool:
            futures = [pool.submit(_sample_one_process, cfg, rid, as_of) for rid in ids]
            for future in as_completed(futures):
                record(future.result())
    db.finish_run(conn, run_id, stats)
    return stats


def ensure_history_blobs(repo_dir, timeout: int) -> bool:
    """Best-effort batch fetch of missing blobs in sparse paths across shallow history."""
    try:
        git_ops.run_git(["backfill", "--sparse"], repo_dir, timeout, lazy_fetch=True)
        return True
    except GitError:
        return False


def sample_repo_commits(
    conn: sqlite3.Connection,
    cfg: Config,
    repo_id: int,
    as_of: datetime | None = None,
    *,
    open_deferred: bool = False,
) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM repos WHERE id = ?", (repo_id,)).fetchone()
    if row is None:
        raise ValueError(f"repo {repo_id} is not in catalog")
    if row["status"] != "accepted":
        raise ValueError(f"repo {repo_id} is not accepted")
    if cfg.manifest.holdout_fraction > 0.0:
        partition = partition_for(conn, repo_id)
        if partition is None:
            raise ValueError(f"repo {repo_id} has no selection_partition")
        if partition == "deferred" and not open_deferred:
            raise ValueError(f"repo {repo_id} is deferred; outcomes stay closed until #013")
    repo_dir = budget.repo_dir(cfg, repo_id)
    if not repo_dir.exists():
        raise FileNotFoundError(f"clone cache is missing for accepted repo {repo_id}")
    try:
        budget.check_budget(cfg, cfg.limits.sampling_headroom_bytes)
    except budget.BudgetExceeded:
        budget.prune_cache(cfg, conn)
        budget.check_budget(cfg, cfg.limits.sampling_headroom_bytes)
    head = row["head_sha"]
    cache_key = _sampling_cache_key(head, cfg, as_of)
    existing = db.get_measurement(conn, repo_id, "commit_sampling")
    if existing is not None and existing["status"] == "ok":
        cached = json.loads(existing["value_json"])
        if cached.get("cache_key") == cache_key:
            return {**cached, "cache_hit": True}

    full_name = row["full_name"]
    lang_group = row["lang_group"]
    timeout = cfg.limits.git_timeout_seconds
    ensure_history_blobs(repo_dir, cfg.limits.checkout_timeout_seconds)
    commits = git_ops.log_commits(repo_dir, timeout)
    reference = as_of if as_of is not None else datetime.now(timezone.utc)
    cutoff = int((reference - timedelta(days=cfg.limits.history_days)).timestamp())
    in_year = [c for c in commits if c.timestamp >= cutoff and len(c.parents) == 1]
    in_year.sort(key=lambda c: (c.timestamp, c.sha))
    classifier = AttributionClassifier(cfg.attribution)
    direct_commits: list[tuple[GitCommit, Any]] = []
    inferred_commits: list[tuple[GitCommit, Any]] = []
    human_commits: list[tuple[GitCommit, Any]] = []
    non_ai_total = 0
    for commit in in_year:
        result = classifier.classify(commit)
        if result.is_direct_agent:
            direct_commits.append((commit, result))
        elif result.is_inferred_agent:
            inferred_commits.append((commit, result))
        elif result.is_non_ai_automation:
            non_ai_total += 1
        else:
            human_commits.append((commit, result))

    revfiles = RevFiles(repo_dir, cfg, full_name, lang_group, timeout, non_code_segments_for_diff())
    agent_samples: list[dict[str, Any]] = []
    agent_pool = sorted(
        direct_commits + inferred_commits,
        key=lambda item: (item[0].timestamp, item[0].sha),
    )
    agent_candidates = _evenly(agent_pool, max(cfg.limits.max_agent_commits_sample * 2,
                                               cfg.limits.max_agent_commits_sample))
    for commit, result in agent_candidates:
        if len(agent_samples) >= cfg.limits.max_agent_commits_sample:
            break
        sample = _compute_commit(repo_dir, commit, cfg, full_name, lang_group, revfiles,
                                 result.kind.value, result.evidence)
        if sample is not None and sample["added_own_lines"] > 0:
            agent_samples.append(sample)

    agent_sizes = [s["added_own_lines"] for s in agent_samples]
    factor = cfg.limits.human_size_band_factor
    if agent_sizes:
        band_min = max(1, int(min(agent_sizes) / factor))
        band_max = int(max(agent_sizes) * factor)
    else:
        band_min = 1
        band_max = 10**9

    human_samples: list[dict[str, Any]] = []
    human_candidate_pool = _evenly(human_commits, max(cfg.limits.commit_diff_try_limit * 2, 40))
    tried = 0
    for commit, result in human_candidate_pool:
        if len(human_samples) >= cfg.limits.max_human_commits_sample:
            break
        if tried >= cfg.limits.commit_diff_try_limit:
            break
        tried += 1
        sample = _compute_commit(repo_dir, commit, cfg, full_name, lang_group, revfiles,
                                 cfg.attribution.human_proxy_kind, result.evidence)
        if sample is None or sample["added_own_lines"] <= 0:
            continue
        if band_min <= sample["added_own_lines"] <= band_max:
            human_samples.append(sample)

    conn.execute("DELETE FROM commit_samples WHERE repo_id = ?", (repo_id,))
    counter_columns = list(db.COUNTER_COLUMNS)
    insert_columns = [
        "repo_id", "sha", "committed_at", "attribution_kind", "evidence_json",
        "added_own_lines", "new_swallowed", "new_deep_if", "new_cycle_imports",
        "local_context_json", "diff_meta_json", *counter_columns,
    ]
    insert_sql = (
        f"INSERT INTO commit_samples({', '.join(insert_columns)}) "
        f"VALUES ({', '.join('?' for _ in insert_columns)})"
    )
    for sample in agent_samples + human_samples:
        values = [
            repo_id, sample["sha"], sample["committed_at"], sample["attribution_kind"],
            json.dumps(sample["evidence"], ensure_ascii=False),
            sample["added_own_lines"], sample["new_counts"]["swallowed_error"],
            sample["new_counts"]["deep_if"], sample["new_counts"]["dep_cycle"],
            json.dumps(sample["local_context"], ensure_ascii=False, sort_keys=True),
            json.dumps({
                "touched_files": sample["touched_files"],
                "pre_cyclic_files": sample["pre_cyclic_files"],
                "post_cycle_count": sample["post_cycle_count"],
                "edges_touched": sample["edges_touched"],
            }, ensure_ascii=False),
        ]
        values.extend(sample[column] for column in counter_columns)
        conn.execute(insert_sql, values)
    summary = {
        "cache_key": cache_key,
        "head_sha": head,
        "sampling_version": SAMPLING_VERSION,
        "as_of": _as_of_label(as_of),
        "direct_agent_commits_total": len(direct_commits),
        "inferred_agent_commits_total": len(inferred_commits),
        "agent_commits_total": len(direct_commits) + len(inferred_commits),
        "non_ai_commits_total": non_ai_total,
        "human_commits_total": len(human_commits),
        "agent_sampled": len(agent_samples),
        "inferred_sampled": sum(
            1 for sample in agent_samples
            if sample["attribution_kind"] == AttributionKind.INFERRED_AGENT_HEURISTIC.value
        ),
        "human_sampled": len(human_samples),
        "human_candidates_tried": tried,
        "agent_size_band": [band_min, band_max],
        "cache_hit": False,
    }
    db.put_measurement(conn, repo_id, "commit_sampling", cache_key, "ok", summary,
                       cfg.limits.analyzer_version)
    conn.commit()
    return summary
