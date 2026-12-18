"""Sampled commit diffs: new debt occurrences per 1000 added own lines."""
from __future__ import annotations

import hashlib
import json
import sqlite3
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
from .parsing import ParsedFile, parse_file
from .signals import ModuleIndex, resolve_imports, scc_cycles
from .screening import bundle_cache_key

SAMPLING_VERSION = "2026-12-18.2"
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
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _sampling_cache_key(head_sha: str, cfg: Config) -> str:
    return f"{head_sha}|{cfg.limits.analyzer_version}|{sampling_fingerprint(cfg)}"


def _evenly(items: list, limit: int) -> list:
    if limit <= 0:
        return []
    if len(items) <= limit:
        return list(items)
    if limit == 1:
        return [items[0]]
    indices = sorted({round(i * (len(items) - 1) / (limit - 1)) for i in range(limit)})
    return [items[i] for i in indices]


class RevFiles:
    """Lazy access to own-code files at arbitrary revisions in a partial clone."""

    def __init__(self, repo_dir, cfg: Config, full_name: str, lang_group: str,
                 timeout: int, excluded_segments: list[str]):
        self.repo_dir = repo_dir
        self.cfg = cfg
        self.full_name = full_name
        self.lang_group = lang_group
        self.timeout = timeout
        self.extensions = list(LANG_EXTENSIONS[lang_group])
        self.excluded_segments = excluded_segments
        self._tree_cache: dict[str, list[str]] = {}
        self._own_cache: dict[str, set[str]] = {}
        self._content_cache: dict[tuple[str, str], str | None] = {}
        self._parsed_cache: dict[tuple[str, str], ParsedFile | None] = {}
        self._index_cache: dict[str, ModuleIndex] = {}

    def own_paths(self, rev: str) -> set[str]:
        if rev in self._own_cache:
            return self._own_cache[rev]
        tree = git_ops.list_tree(self.repo_dir, rev, self.timeout)
        self._tree_cache[rev] = tree
        own: set[str] = set()
        exts = set(self.extensions)
        for path in tree:
            if PurePosixPath(path).suffix.lower() not in exts:
                continue
            cls = classify_file(self.cfg, self.full_name, path)
            if cls.category == Category.OWN.value:
                own.add(path)
        self._own_cache[rev] = own
        return own

    def index(self, rev: str) -> ModuleIndex:
        if rev not in self._index_cache:
            self._index_cache[rev] = ModuleIndex.build(self.own_paths(rev))
        return self._index_cache[rev]

    def content(self, rev: str, path: str) -> str | None:
        key = (rev, path)
        if key in self._content_cache:
            return self._content_cache[key]
        try:
            text = git_ops.show_file(self.repo_dir, rev, path, self.timeout, lazy_fetch=True)
        except GitError:
            text = None
        self._content_cache[key] = text
        return text

    def parsed(self, rev: str, path: str) -> ParsedFile | None:
        key = (rev, path)
        if key in self._parsed_cache:
            return self._parsed_cache[key]
        if path not in self.own_paths(rev):
            self._parsed_cache[key] = None
            return None
        text = self.content(rev, path)
        if text is None:
            self._parsed_cache[key] = None
            return None
        parsed = parse_file(path, text)
        self._parsed_cache[key] = parsed
        return parsed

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


def _parse_added_by_file(diff: dict[str, set[int]]) -> dict[str, set[int]]:
    return diff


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
        diff = git_ops.diff_added_lines(repo_dir, commit.sha, extensions, excluded, timeout)
    except GitError:
        return None
    if not diff:
        return None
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
    }


def _sample_worker(cfg: Config, repo_id: int) -> dict[str, Any]:
    conn = db.connect(cfg)
    try:
        return sample_repo_commits(conn, cfg, repo_id)
    finally:
        conn.close()


def sample_accepted(conn: sqlite3.Connection, cfg: Config, *, limit: int | None = None,
                    workers: int | None = None) -> dict[str, Any]:
    ids = [int(row["id"]) for row in conn.execute(
        "SELECT id FROM repos WHERE status = 'accepted' ORDER BY id ASC"
    )]
    if limit is not None:
        ids = ids[:limit]
    run_id = db.start_run(conn, "sample", {"limit": limit, "workers": workers})
    stats = {"repos": len(ids), "sampled": 0, "cache_hits": 0, "errors": []}
    if not ids:
        db.finish_run(conn, run_id, stats)
        return stats

    def one(repo_id: int) -> tuple[int, dict[str, Any] | None, str | None]:
        c = db.connect(cfg)
        try:
            row = db.get_measurement(c, repo_id, "commit_sampling")
            head_row = c.execute("SELECT head_sha FROM repos WHERE id = ?", (repo_id,)).fetchone()
            key = _sampling_cache_key(head_row["head_sha"], cfg)
            if row is not None and row["status"] == "ok":
                cached = json.loads(row["value_json"])
                if cached["cache_key"] == key:
                    return repo_id, {**cached, "cache_hit": True}, None
            summary = sample_repo_commits(c, cfg, repo_id)
            return repo_id, summary, None
        except Exception as exc:  # per-repo failure is recorded, run continues
            return repo_id, None, f"{type(exc).__name__}: {exc}"
        finally:
            c.close()

    from concurrent.futures import ThreadPoolExecutor, as_completed
    workers_n = workers if workers is not None else cfg.limits.workers
    with ThreadPoolExecutor(max_workers=max(1, workers_n)) as pool:
        futures = {pool.submit(one, rid): rid for rid in ids}
        for future in as_completed(futures):
            repo_id, summary, error = future.result()
            if error is not None:
                stats["errors"].append(f"{repo_id}: {error}")
                continue
            stats["sampled"] += 1
            stats["cache_hits"] += 1 if summary.get("cache_hit") else 0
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
) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM repos WHERE id = ?", (repo_id,)).fetchone()
    if row is None:
        raise ValueError(f"repo {repo_id} is not in catalog")
    if row["status"] != "accepted":
        raise ValueError(f"repo {repo_id} is not accepted")
    repo_dir = budget.repo_dir(cfg, repo_id)
    if not repo_dir.exists():
        raise FileNotFoundError(f"clone cache is missing for accepted repo {repo_id}")
    try:
        budget.check_budget(cfg, cfg.limits.sampling_headroom_bytes)
    except budget.BudgetExceeded:
        budget.prune_cache(cfg, conn)
        budget.check_budget(cfg, cfg.limits.sampling_headroom_bytes)
    head = row["head_sha"]
    cache_key = _sampling_cache_key(head, cfg)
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
    cutoff = int((datetime.now(timezone.utc) - timedelta(days=cfg.limits.history_days)).timestamp())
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
    for sample in agent_samples + human_samples:
        conn.execute(
            """
            INSERT INTO commit_samples(
                repo_id, sha, committed_at, attribution_kind, evidence_json,
                added_own_lines, new_swallowed, new_deep_if, new_cycle_imports,
                local_context_json, diff_meta_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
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
            ),
        )
    summary = {
        "cache_key": cache_key,
        "head_sha": head,
        "sampling_version": SAMPLING_VERSION,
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
