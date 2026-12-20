"""Screening: shallow sparse clone, own-code classification, debt signals, attribution."""
from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import posixpath
import re
import shutil
import sqlite3
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import budget, db, git_ops, lifecycle
from .attribution import (
    AttributionClassifier, AttributionKind, attribution_fingerprint, detect_assistant_files,
)
from .config import Config, resolve
from .git_ops import GitCommit, GitError
from .lifecycle import Reason, RepoState
from .owncode import (
    BUILD_SEGMENTS, LANG_EXTENSIONS, OWN, VENDOR_SEGMENTS, Category, classify_file, language_for_path,
)
from .parsing import ParsedFile, parse_file
from .signals import analyze_parsed_files, scc_cycles

ESLINT_NAMES = re.compile(r"^(?:eslint\.config\.[cm]?[jt]s|\.eslintrc(?:\.[a-z]+)?|eslint\.config\.json)$")
LANG_SUPPORT_PATTERNS: dict[str, tuple[str, ...]] = {
    "go": ("go.mod", "go.sum", "*_test.go"),
    "java": (
        "pom.xml", "build.gradle*", "settings.gradle*",
        "src/test/java/**", "*Test.java", "*Tests.java",
    ),
}


@dataclass
class ScreenOutcome:
    repo_id: int
    state: RepoState
    reason: Reason
    cache_hit: bool
    error: str | None = None


def config_fingerprint(cfg: Config) -> str:
    limits = cfg.limits
    payload = {
        "analyzer_version": limits.analyzer_version,
        "min_own_loc": limits.min_own_loc,
        "min_agent_commits_year": limits.min_agent_commits_year,
        "history_days": limits.history_days,
        "attribution": attribution_fingerprint(cfg.attribution),
        "overrides": cfg.overrides,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def bundle_cache_key(head_sha: str, cfg: Config) -> str:
    raw = f"{head_sha}|{cfg.limits.analyzer_version}|{config_fingerprint(cfg)}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def claim_next(conn: sqlite3.Connection, cfg: Config, in_flight: set[int],
               cohorts: set[str] | None = None,
               langs: set[str] | None = None,
               plan: str | None = None) -> int | None:
    """Atomically claim a candidate or resume an interrupted/rescreen row.

    With ``plan`` the claim order is the pre-registered screening plan rank,
    independent of queue_priority and id; candidates outside the plan are not
    claimed. Without it the historical queue_priority, id order is unchanged.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        now = iso(now_utc())
        clauses = ""
        clause_params: list[Any] = []
        if cohorts:
            ordered = sorted(cohorts)
            clauses += f" AND r.cohort IN ({','.join('?' for _ in ordered)})"
            clause_params.extend(ordered)
        if langs:
            ordered_langs = sorted(langs)
            clauses += f" AND r.lang_group IN ({','.join('?' for _ in ordered_langs)})"
            clause_params.extend(ordered_langs)
        if plan is not None:
            row = conn.execute(
                f"""
                SELECT r.id FROM repos r
                  JOIN screening_plan sp ON sp.repo_id = r.id
                 WHERE sp.plan = ?
                   AND r.status = 'candidate'
                   AND r.attempts = 0
                   AND (r.next_attempt_at IS NULL OR r.next_attempt_at <= ?)
                   {clauses}
                 ORDER BY sp.rank ASC, r.id ASC LIMIT 1
                """,
                [plan, now, *clause_params],
            ).fetchone()
        else:
            row = conn.execute(
                f"""
                SELECT r.id FROM repos r
                 WHERE r.status = 'candidate'
                   AND (r.next_attempt_at IS NULL OR r.next_attempt_at <= ?)
                   {clauses}
                 ORDER BY r.queue_priority ASC, r.id ASC LIMIT 1
                """,
                [now, *clause_params],
            ).fetchone()
        if row is not None:
            repo_id = int(row["id"])
            lifecycle.transition(
                conn, repo_id, RepoState.SCREENING, Reason.SCREEN_CLAIM,
                bump_attempts=True, detail={"claimed_at": now},
            )
            conn.commit()
            return repo_id
        excluded = sorted(in_flight)
        placeholders = ",".join("?" for _ in excluded) if excluded else ""
        params: list[Any] = []
        if plan is not None:
            query = (
                "SELECT r.id FROM repos r "
                "JOIN screening_plan sp ON sp.repo_id = r.id "
                "WHERE sp.plan = ? AND r.status = 'screening'"
            )
            params.append(plan)
        else:
            query = "SELECT r.id FROM repos r WHERE r.status = 'screening'"
        if excluded:
            query += f" AND r.id NOT IN ({placeholders})"
            params.extend(excluded)
        if clauses:
            query += clauses
            params.extend(clause_params)
        if plan is not None:
            query += " ORDER BY sp.rank ASC, r.id ASC LIMIT 1"
        else:
            query += " ORDER BY r.queue_priority ASC, r.id ASC LIMIT 1"
        row = conn.execute(query, params).fetchone()
        conn.commit()
        if row is not None:
            return int(row["id"])
        return None
    except Exception:
        conn.rollback()
        raise


def _git_retry(
    conn: sqlite3.Connection,
    repo_id: int,
    attempts: int,
    cfg: Config,
    reason: Reason,
    detail: str,
) -> None:
    now = now_utc()
    if attempts >= cfg.limits.max_attempts:
        lifecycle.transition(
            conn, repo_id, RepoState.FAILED, reason, error_detail=detail,
            detail={"attempts": attempts},
        )
    else:
        nxt = iso(now + timedelta(seconds=cfg.limits.retry_backoff_seconds * attempts))
        lifecycle.transition(
            conn, repo_id, RepoState.CANDIDATE, reason, error_detail=detail,
            next_attempt_at=nxt, detail={"attempts": attempts, "next_attempt_at": nxt},
        )


def sparse_patterns(lang_group: str) -> list[str]:
    exts = LANG_EXTENSIONS[lang_group]
    patterns = [f"*{ext}" for ext in exts]
    # Files needed to observe declared checkers without lazy-fetching blobs ad hoc.
    patterns.extend([
        "package.json", "pyproject.toml", "setup.cfg", "ruff.toml", ".ruff.toml",
        "eslint.config.*", ".eslintrc", ".eslintrc.*",
        ".clang-tidy", "_clang-tidy",
        ".github/workflows/*.yml", ".github/workflows/*.yaml",
    ])
    patterns.extend(LANG_SUPPORT_PATTERNS.get(lang_group, ()))
    for seg in sorted(VENDOR_SEGMENTS | BUILD_SEGMENTS):
        patterns.append(f"!{seg}/")
    patterns.extend(["!*.min.js", "!*.bundle.js", "!*.d.ts"])
    return patterns


def _tree_with_sizes(repo_dir: Path, rev: str, timeout: int) -> dict[str, int | None]:
    out = git_ops.run_git_text(["ls-tree", "-r", "-l", rev], repo_dir, timeout)
    files: dict[str, int | None] = {}
    for line in out.splitlines():
        if "\t" not in line:
            continue
        meta, path = line.split("\t", 1)
        cols = meta.split()
        if len(cols) < 4:
            continue
        size_s = cols[3]
        files[path] = int(size_s) if size_s.isdigit() else None
    return files


def _read_text(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:4096]:
        return None
    return data.decode("utf-8", errors="replace")


def _count_nonempty_lines(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.strip())


def _detect_checkers(
    repo_dir: Path, tree_paths: list[str], timeout: int,
) -> dict[str, dict[str, Any]]:
    workflows = [
        p for p in tree_paths
        if p.startswith(".github/workflows/") and p.endswith((".yml", ".yaml"))
    ]
    result: dict[str, dict[str, Any]] = {
        "eslint": {"present": False, "evidence": [], "status": "ok"},
        "ruff": {"present": False, "evidence": [], "status": "ok"},
        "clang_tidy": {"present": False, "evidence": [], "status": "ok"},
        "ci_workflow": {"present": bool(workflows), "evidence": workflows[:5], "status": "ok"},
    }
    for path in tree_paths:
        base = posixpath.basename(path)
        if ESLINT_NAMES.match(base) or base == ".eslintrc":
            result["eslint"]["present"] = True
            result["eslint"]["evidence"].append(path)
        if base in ("ruff.toml", ".ruff.toml"):
            result["ruff"]["present"] = True
            result["ruff"]["evidence"].append(path)
        if base in (".clang-tidy", "_clang-tidy"):
            result["clang_tidy"]["present"] = True
            result["clang_tidy"]["evidence"].append(path)
    content_checks = [
        ("eslint", "package.json", ("\"eslintconfig\"", "\"eslint\"", "eslint")),
        ("ruff", "pyproject.toml", ("[tool.ruff",)),
        ("ruff", "setup.cfg", ("[ruff",)),
    ]
    for checker, path, needles in content_checks:
        if path not in tree_paths:
            continue
        if checker == "ruff" and result["ruff"]["present"]:
            continue
        if checker == "eslint" and result["eslint"]["present"]:
            continue
        text = _read_text(repo_dir / path)
        if text is None:
            result[checker]["status"] = "not_observable"
            result[checker]["evidence"].append({"path": path, "error": "not_materialized"})
            continue
        lower = text.lower()
        if any(needle in lower for needle in needles):
            result[checker]["present"] = True
            result[checker]["evidence"].append(path)
    return result


def _analyze_worktree(
    conn: sqlite3.Connection,
    cfg: Config,
    repo_id: int,
    full_name: str,
    lang_group: str,
    repo_dir: Path,
    head_sha: str,
) -> tuple[dict[str, Any], list[tuple[str, str, str, int, int]]]:
    timeout = cfg.limits.git_timeout_seconds
    tree = _tree_with_sizes(repo_dir, head_sha, timeout)
    tree_paths = list(tree.keys())
    exts = set(LANG_EXTENSIONS[lang_group])
    classifications: list[tuple[str, str, str, int, int]] = []
    excluded_by_reason: dict[str, dict[str, int]] = {}
    own_bytes = 0
    own_loc_total = 0
    own_files = 0
    parsed: dict[str, ParsedFile] = {}
    own_paths_from_tree: set[str] = set()

    for rel_path, tree_size in sorted(tree.items()):
        suffix = posixpath.splitext(rel_path)[1].lower()
        if suffix not in exts:
            continue
        full_path = repo_dir / rel_path
        content = None
        size = tree_size if tree_size is not None else 0
        if full_path.is_file():
            try:
                size = full_path.stat().st_size
            except OSError:
                pass
            content = _read_text(full_path)
        size_known = tree_size is not None or full_path.is_file()
        cls = classify_file(cfg, full_name, rel_path, content=content)
        if cls.category == OWN:
            own_paths_from_tree.add(rel_path)
        if content is not None:
            loc = _count_nonempty_lines(content)
        else:
            loc = 0
        if content is not None or size_known:
            classifications.append((rel_path, cls.category, cls.reason, size, loc))
        if cls.category == OWN:
            own_files += 1
            own_bytes += size
            own_loc_total += loc
            if content is not None:
                parsed[rel_path] = parse_file(rel_path, content)
        else:
            key = f"{cls.category}:{cls.reason}"
            bucket = excluded_by_reason.setdefault(
                key, {"files": 0, "bytes": 0, "loc": 0, "unknown_size_files": 0}
            )
            bucket["files"] += 1
            bucket["bytes"] += size
            bucket["loc"] += loc
            if not size_known:
                bucket["unknown_size_files"] += 1

    signals = analyze_parsed_files(parsed, own_paths_from_tree)
    checkers = _detect_checkers(repo_dir, tree_paths, timeout)
    assistant_files = detect_assistant_files(tree_paths, cfg)
    own_files_list = sorted(parsed.keys())
    swallowed_files = sorted({path for path, _ in signals.swallowed})
    deep_if_files = sorted({path for path, _ in signals.deep_if})

    bundle: dict[str, Any] = {
        "head_sha": head_sha,
        "analyzer_version": cfg.limits.analyzer_version,
        "config_fingerprint": config_fingerprint(cfg),
        "lang_group": lang_group,
        "own_files": own_files,
        "own_bytes": own_bytes,
        "own_loc": own_loc_total,
        "own_files_list": own_files_list[:200],
        "excluded_by_reason": dict(sorted(excluded_by_reason.items())),
        "excluded_bytes": sum(v["bytes"] for v in excluded_by_reason.values()),
        "excluded_loc": sum(v["loc"] for v in excluded_by_reason.values()),
        "signals": {
            "swallowed_error": {
                "present": bool(signals.swallowed),
                "occurrences": len(signals.swallowed),
                "files": swallowed_files[:20],
            },
            "deep_if": {
                "present": bool(signals.deep_if),
                "occurrences": len(signals.deep_if),
                "files": deep_if_files[:20],
            },
            "dep_cycle": {
                "present": bool(signals.cycles),
                "cycles": len(signals.cycles),
                "cyclic_files": sorted(signals.cyclic_files)[:50],
            },
        },
        "parse_errors": signals.parse_errors,
        "syntactic_errors": signals.syntactic_errors,
        "unresolved_imports": signals.unresolved_imports,
        "external_imports": signals.external_imports,
        "checkers": checkers,
        "assistant_files": assistant_files,
    }
    return bundle, classifications


def _store_classifications(
    conn: sqlite3.Connection,
    repo_id: int,
    head_sha: str,
    rows: list[tuple[str, str, str, int, int]],
) -> None:
    conn.executemany(
        """
        INSERT OR REPLACE INTO file_classifications(repo_id, sha, path, category, reason, bytes, loc)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [(repo_id, head_sha, path, cat, reason, size, loc) for path, cat, reason, size, loc in rows],
    )


def _decide(bundle: dict[str, Any], cfg: Config) -> tuple[RepoState, Reason]:
    if bundle["agent_commits"]["direct"] < cfg.limits.min_agent_commits_year:
        return RepoState.REJECTED, Reason.INSUFFICIENT_AGENT_COMMITS
    if bundle["own_files"] < 1:
        return RepoState.REJECTED, Reason.NOT_APPLICATION
    if bundle["own_loc"] < cfg.limits.min_own_loc:
        return RepoState.REJECTED, Reason.LOW_OWN_LOC
    return RepoState.SCREENED, Reason.SCREENED_ELIGIBLE


def _cached_bundle(conn: sqlite3.Connection, repo_id: int, cfg: Config) -> dict[str, Any] | None:
    row = db.get_measurement(conn, repo_id, "screen_bundle")
    if row is None or row["status"] != "ok":
        return None
    try:
        bundle = json.loads(row["value_json"])
    except json.JSONDecodeError:
        return None
    if bundle["analyzer_version"] != cfg.limits.analyzer_version:
        return None
    if bundle["config_fingerprint"] != config_fingerprint(cfg):
        return None
    return bundle


def _repo_lang(row: sqlite3.Row) -> str:
    lang = row["lang_group"]
    if not isinstance(lang, str) or not lang:
        raise ValueError(f"repo {row['id']} has no lang_group")
    return lang


def screen_claimed(conn: sqlite3.Connection, cfg: Config, repo_id: int) -> ScreenOutcome:
    row = conn.execute("SELECT * FROM repos WHERE id = ?", (repo_id,)).fetchone()
    if row is None:
        raise ValueError(f"repo {repo_id} is not in catalog")
    if row["status"] != RepoState.SCREENING.value:
        return ScreenOutcome(repo_id, RepoState(row["status"]), Reason(row["status_reason"]), False)
    full_name = row["full_name"]
    lang_group = _repo_lang(row)
    attempts = int(row["attempts"])
    timeout = cfg.limits.git_timeout_seconds

    cached = _cached_bundle(conn, repo_id, cfg)
    if cached is not None:
        try:
            remote_head = _remote_head(full_name, timeout)
        except GitError as exc:
            reason = Reason.CLONE_TIMEOUT if exc.code == "timeout" else Reason.CLONE_FAILED
            _git_retry(conn, repo_id, attempts, cfg, reason, f"ls-remote: {exc.detail}")
            conn.commit()
            new_row = conn.execute("SELECT status, status_reason FROM repos WHERE id = ?",
                                   (repo_id,)).fetchone()
            return ScreenOutcome(repo_id, RepoState(new_row["status"]),
                                 Reason(new_row["status_reason"]), True, error=f"ls-remote: {exc.detail}")
        if remote_head == cached["head_sha"]:
            decision = cached["decision"]
            state = RepoState(decision["state"])
            reason = Reason(decision["reason"])
            lifecycle.transition(
                conn, repo_id, state, reason,
                detail={"cache_hit": True, "head_sha": remote_head,
                        "decision_detail": decision["detail"]},
            )
            conn.commit()
            return ScreenOutcome(repo_id, state, reason, True)

    estimate = budget.estimate_clone_bytes(int(row["size_kb"]))
    token = budget.reservation_key(cfg, repo_id)
    try:
        budget.reserve_budget(cfg, token, estimate)
    except budget.BudgetExceeded:
        budget.prune_cache(cfg, conn)
        try:
            budget.reserve_budget(cfg, token, estimate)
        except budget.BudgetExceeded as exc:
            lifecycle.transition(
                conn, repo_id, RepoState.FAILED, Reason.DISK_BUDGET_EXCEEDED,
                error_detail=f"used={exc.used} extra={exc.extra} limit={exc.limit}",
            )
            conn.commit()
            return ScreenOutcome(repo_id, RepoState.FAILED, Reason.DISK_BUDGET_EXCEEDED, False,
                                 error=str(exc))
    try:
        return _clone_and_analyze(conn, cfg, row, attempts, timeout)
    finally:
        budget.release_reservation(token)


def _clone_and_analyze(conn, cfg, row, attempts: int, timeout: int) -> ScreenOutcome:
    repo_id = int(row["id"])
    full_name = row["full_name"]
    lang_group = _repo_lang(row)
    repo_dir = budget.repo_dir(cfg, repo_id)
    since = (now_utc() - timedelta(days=cfg.limits.history_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    url = f"https://github.com/{full_name}.git"
    try:
        git_ops.clone_shallow_blobless(url, repo_dir, since, cfg.limits.clone_timeout_seconds)
    except GitError as exc:
        reason = Reason.CLONE_TIMEOUT if exc.code == "timeout" else Reason.CLONE_FAILED
        budget.remove_repo_cache(cfg, repo_id)
        _git_retry(conn, repo_id, attempts, cfg, reason, exc.detail)
        conn.commit()
        new_row = conn.execute("SELECT status, status_reason FROM repos WHERE id = ?",
                               (repo_id,)).fetchone()
        return ScreenOutcome(repo_id, RepoState(new_row["status"]),
                             Reason(new_row["status_reason"]), False, error=exc.detail)

    try:
        git_ops.materialize_sparse(repo_dir, sparse_patterns(lang_group),
                                   cfg.limits.checkout_timeout_seconds)
    except GitError as exc:
        reason = Reason.CLONE_TIMEOUT if exc.code == "timeout" else Reason.CHECKOUT_FAILED
        budget.remove_repo_cache(cfg, repo_id)
        _git_retry(conn, repo_id, attempts, cfg, reason, exc.detail)
        conn.commit()
        new_row = conn.execute("SELECT status, status_reason FROM repos WHERE id = ?",
                               (repo_id,)).fetchone()
        return ScreenOutcome(repo_id, RepoState(new_row["status"]),
                             Reason(new_row["status_reason"]), False, error=exc.detail)

    try:
        if budget.used_bytes(cfg) > cfg.limits.disk_budget_bytes:
            budget.remove_repo_cache(cfg, repo_id)
            lifecycle.transition(
                conn, repo_id, RepoState.FAILED, Reason.DISK_BUDGET_EXCEEDED,
                error_detail="disk budget exceeded after clone",
            )
            conn.commit()
            return ScreenOutcome(repo_id, RepoState.FAILED, Reason.DISK_BUDGET_EXCEEDED, False,
                                 error="disk budget exceeded after clone")

        head = git_ops.head_sha(repo_dir, timeout)
        bundle, classifications = _analyze_worktree(
            conn, cfg, repo_id, full_name, lang_group, repo_dir, head,
        )
        commits = git_ops.log_commits(repo_dir, cfg.limits.git_timeout_seconds)
        cutoff = int((now_utc() - timedelta(days=cfg.limits.history_days)).timestamp())
        classifier = AttributionClassifier(cfg.attribution)
        in_year = [c for c in commits if c.timestamp >= cutoff]
        non_merges = [c for c in in_year if len(c.parents) <= 1]
        direct = []
        inferred = []
        bot_count = trailer_count = message_marker_count = non_ai_count = 0
        for commit in non_merges:
            result = classifier.classify(commit)
            if result.is_direct_agent:
                direct.append((commit, result))
                if result.kind == AttributionKind.DIRECT_BOT_AUTHOR:
                    bot_count += 1
                elif result.kind == AttributionKind.DIRECT_COAUTHOR_TRAILER:
                    trailer_count += 1
                elif result.kind == AttributionKind.DIRECT_MESSAGE_MARKER:
                    message_marker_count += 1
            elif result.is_inferred_agent:
                inferred.append((commit, result))
            elif result.is_non_ai_automation:
                non_ai_count += 1
        governed = len(direct) + len(inferred) + non_ai_count
        bundle["agent_commits"] = {
            "direct": len(direct),
            "bot_author": bot_count,
            "coauthor_trailer": trailer_count,
            "message_marker": message_marker_count,
            "inferred": len(inferred),
            "non_ai": non_ai_count,
            "unmarked": len(non_merges) - governed,
            "commits_in_year": len(in_year),
            "merges_in_year": len(in_year) - len(non_merges),
            "sample": [
                {
                    "sha": c.sha[:12],
                    "committed_at": datetime.fromtimestamp(c.timestamp, tz=timezone.utc)
                    .strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "kind": r.kind.value,
                    "evidence": list(r.evidence),
                }
                for c, r in direct[:20]
            ],
            "inferred_sample": [
                {
                    "sha": c.sha[:12],
                    "committed_at": datetime.fromtimestamp(c.timestamp, tz=timezone.utc)
                    .strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "kind": r.kind.value,
                    "evidence": list(r.evidence),
                }
                for c, r in inferred[:10]
            ],
        }
        state, reason = _decide(bundle, cfg)
        bundle["decision"] = {
            "state": state.value,
            "reason": reason.value,
            "detail": {
                "own_loc": bundle["own_loc"],
                "direct_agent_commits": len(direct),
            },
        }
        cache_key = bundle_cache_key(head, cfg)
        bundle["cache_key"] = cache_key
        db.put_measurement(conn, repo_id, "screen_bundle", cache_key, "ok", bundle,
                           cfg.limits.analyzer_version)
        _store_classifications(conn, repo_id, head, classifications)
        conn.execute("UPDATE repos SET head_sha = ?, catalog_updated_at = ? WHERE id = ?",
                     (head, iso(now_utc()), repo_id))
        lifecycle.transition(
            conn, repo_id, state, reason,
            detail={"head_sha": head, "cache_key": cache_key,
                    "own_loc": bundle["own_loc"], "direct_agent_commits": len(direct)},
        )
        conn.commit()
        if state == RepoState.REJECTED:
            budget.remove_repo_cache(cfg, repo_id)
        return ScreenOutcome(repo_id, state, reason, False)
    except Exception as exc:  # analysis failure must leave an explicit state and exit
        conn.rollback()
        budget.remove_repo_cache(cfg, repo_id)
        _git_retry(conn, repo_id, attempts, cfg, Reason.ANALYSIS_ERROR,
                   f"{type(exc).__name__}: {exc}"[:500])
        conn.commit()
        new_row = conn.execute("SELECT status, status_reason FROM repos WHERE id = ?",
                               (repo_id,)).fetchone()
        return ScreenOutcome(repo_id, RepoState(new_row["status"]),
                             Reason(new_row["status_reason"]), False,
                             error=f"{type(exc).__name__}: {exc}")

def _remote_head(full_name: str, timeout: int) -> str:
    url = f"https://github.com/{full_name}.git"
    out = git_ops.run_git_text(["ls-remote", url, "HEAD"], None, timeout)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "HEAD":
            return parts[0]
    raise GitError("failed", "ls-remote did not return HEAD")


def _worker(cfg: Config, repo_id: int) -> ScreenOutcome:
    conn = db.connect(cfg)
    try:
        return screen_claimed(conn, cfg, repo_id)
    finally:
        conn.close()


@dataclass
class ScreenStats:
    processed: int
    accepted_ready: int
    rejected: int
    retried: int
    failed: int
    cache_hits: int
    errors: list[str]


def screen_pending(
    conn: sqlite3.Connection,
    cfg: Config,
    *,
    limit: int | None = None,
    workers: int | None = None,
    cohorts: set[str] | None = None,
    langs: set[str] | None = None,
    plan: str | None = None,
) -> ScreenStats:
    workers_n = workers if workers is not None else cfg.limits.workers
    params: dict[str, Any] = {"limit": limit, "workers": workers_n}
    if cohorts:
        params["cohorts"] = sorted(cohorts)
    if langs:
        params["langs"] = sorted(langs)
    if plan is not None:
        params["plan"] = plan
    run_id = db.start_run(conn, "screen", params)
    stats = {"processed": 0, "screened": 0, "rejected": 0, "retried": 0,
             "failed": 0, "cache_hits": 0}
    errors: list[str] = []
    in_flight: set[int] = set()
    futures = {}
    # DECISION 2026-12-20 (#025): workers are processes, not threads, because
    # own-code analysis is Python CPU-bound and the GIL caps one screening run
    # at ~1.5 cores; each worker still opens its own SQLite connection.
    context = multiprocessing.get_context("fork")
    with ProcessPoolExecutor(max_workers=max(1, workers_n), mp_context=context) as pool:
        while limit is None or stats["processed"] + len(in_flight) < limit:
            repo_id = claim_next(conn, cfg, in_flight, cohorts, langs, plan)
            if repo_id is None:
                break
            in_flight.add(repo_id)
            futures[pool.submit(_worker, cfg, repo_id)] = repo_id
            # Drain completed so workers stay busy without collecting results at the end.
            done = [f for f in futures if f.done()]
            for future in done:
                rid = futures.pop(future)
                in_flight.discard(rid)
                _record_outcome(future, rid, stats, errors, cfg)
        for future in as_completed(list(futures)):
            rid = futures[future]
            in_flight.discard(rid)
            _record_outcome(future, rid, stats, errors, cfg)
    db.finish_run(conn, run_id, {**stats, "errors": errors})
    return ScreenStats(
        processed=stats["processed"],
        accepted_ready=stats["screened"],
        rejected=stats["rejected"],
        retried=stats["retried"],
        failed=stats["failed"],
        cache_hits=stats["cache_hits"],
        errors=errors,
    )


def _record_outcome(future, repo_id: int, stats: dict[str, int], errors: list[str],
                    cfg: Config) -> None:
    try:
        outcome = future.result()
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        errors.append(f"{repo_id}: {detail}")
        _record_worker_crash(cfg, repo_id, detail)
        stats["processed"] += 1
        stats["failed"] += 1
        return
    stats["processed"] += 1
    if outcome.cache_hit:
        stats["cache_hits"] += 1
    if outcome.state == RepoState.SCREENED:
        stats["screened"] += 1
    elif outcome.state == RepoState.REJECTED:
        stats["rejected"] += 1
    elif outcome.state == RepoState.CANDIDATE:
        stats["retried"] += 1
    elif outcome.state == RepoState.FAILED:
        stats["failed"] += 1
    if outcome.error:
        errors.append(f"{repo_id}: {outcome.error}")


def _record_worker_crash(cfg: Config, repo_id: int, detail: str) -> None:
    conn = db.connect(cfg)
    try:
        row = conn.execute(
            "SELECT status, attempts FROM repos WHERE id = ?", (repo_id,)
        ).fetchone()
        if row is not None and row["status"] == RepoState.SCREENING.value:
            _git_retry(conn, repo_id, int(row["attempts"]), cfg, Reason.ANALYSIS_ERROR, detail)
            conn.commit()
    finally:
        conn.close()


def request_rescreen(conn: sqlite3.Connection, cfg: Config, repo_ids: list[int]) -> int:
    count = 0
    for repo_id in repo_ids:
        row = conn.execute("SELECT status FROM repos WHERE id = ?", (repo_id,)).fetchone()
        if row is None:
            continue
        state = RepoState(row["status"])
        if state in (RepoState.ACCEPTED, RepoState.REJECTED, RepoState.SCREENED):
            lifecycle.transition(conn, repo_id, RepoState.SCREENING, Reason.RESCREEN_REQUESTED,
                                 bump_attempts=True, detail={"manual_request": True})
            count += 1
    conn.commit()
    return count


def requeue_failed(conn: sqlite3.Connection, repo_id: int,
                   cfg: Config | None = None) -> None:
    row = conn.execute("SELECT status FROM repos WHERE id = ?", (repo_id,)).fetchone()
    if row is None:
        return
    was_screening = row["status"] == RepoState.SCREENING.value
    lifecycle.transition(conn, repo_id, RepoState.CANDIDATE, Reason.MANUAL_REQUEUE,
                         detail={"manual_request": True})
    if was_screening and cfg is not None:
        budget.remove_repo_cache(cfg, repo_id)
    conn.commit()
