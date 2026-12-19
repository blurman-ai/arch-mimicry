"""Reproducible GitHub repository discovery into the catalog."""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from . import db, lifecycle
from .config import Config, Strategy
from .gh import GitHubClient, GitHubError
from .lifecycle import Reason, RepoState

AI_KEYWORD_RE = re.compile(
    r"\b(?:claude|cursor|copilot|codex|vibe(?:[- ]coding)?|aider|opencode|windsurf|devin|"
    r"openai|gpt|llm|ai[- ]native|ai[- ]powered|generated with ai)\b",
    re.I,
)
LIBRARY_KEYWORD_RE = re.compile(
    r"\b(?:library|framework|boilerplate|starter|template|sdk|plugin|awesome|dotfiles|"
    r"tutorial|course|interview|cheatsheet|collection of|toolkit)\b",
    re.I,
)
MIRROR_DESC_RE = re.compile(r"\b(?:mirror|fork|clone) of\b", re.I)


@dataclass(frozen=True)
class DiscoveryStats:
    strategies_run: int
    strategies_skipped: int
    api_requests: int
    hits: int
    new_repos: int
    rejected_new: int
    errors: list[str]


REQUIRED_SEARCH_ITEM_KEYS = (
    "id", "full_name", "owner", "name", "html_url", "description", "language",
    "default_branch", "created_at", "pushed_at", "updated_at", "archived", "fork",
    "is_template", "mirror_url", "license", "size", "stargazers_count",
    "forks_count", "topics",
)


def normalize_search_item(item: dict[str, Any]) -> dict[str, Any]:
    """Validate one GitHub search item; absent fields are errors, nullable ones explicit."""
    if not isinstance(item, dict):
        raise GitHubError("search item is not an object")
    missing = [key for key in REQUIRED_SEARCH_ITEM_KEYS if key not in item]
    if missing:
        raise GitHubError(f"search item misses required keys: {', '.join(missing)}")
    owner = item["owner"]
    if not isinstance(owner, dict) or "login" not in owner \
            or not isinstance(owner["login"], str) or not owner["login"]:
        raise GitHubError(f"search item {item['id']} has no owner.login")
    if item["description"] is not None and not isinstance(item["description"], str):
        raise GitHubError(f"search item {item['id']} description is not a string")
    if item["language"] is not None and not isinstance(item["language"], str):
        raise GitHubError(f"search item {item['id']} language is not a string")
    if item["default_branch"] is not None and not isinstance(item["default_branch"], str):
        raise GitHubError(f"search item {item['id']} default_branch is not a string")
    topics = item["topics"]
    if topics is None:
        topics = []
    if not isinstance(topics, list) or any(not isinstance(t, str) for t in topics):
        raise GitHubError(f"search item {item['id']} topics is not a list of strings")
    license_block = item["license"]
    if license_block is not None:
        if not isinstance(license_block, dict) or "spdx_id" not in license_block:
            raise GitHubError(f"search item {item['id']} license has no spdx_id")
    for key in ("archived", "fork", "is_template"):
        if not isinstance(item[key], bool):
            raise GitHubError(f"search item {item['id']} {key} is not a boolean")
    for key in ("id", "size", "stargazers_count", "forks_count"):
        if not isinstance(item[key], int):
            raise GitHubError(f"search item {item['id']} {key} is not an integer")
    normalized = dict(item)
    normalized["description"] = "" if item["description"] is None else item["description"]
    normalized["topics"] = topics
    return normalized


def assign_cohort(metadata: dict[str, Any]) -> tuple[str, str]:
    text = " ".join([metadata["description"], " ".join(metadata["topics"])])
    created = metadata["created_at"]
    year = int(created[:4]) if isinstance(created, str) and len(created) >= 4 and created[:4].isdigit() else 0
    stars = metadata["stargazers_count"]
    size_kb = metadata["size"]
    ai_match = AI_KEYWORD_RE.search(text)
    if metadata["archived"]:
        return "archived_rewrite", "github.archived=true"
    if ai_match:
        if year and year <= 2023:
            return "ai_later", f"created={year}; ai_keyword={ai_match.group(0).lower()}"
        return "ai_native", f"created={year}; ai_keyword={ai_match.group(0).lower()}"
    if year >= 2024:
        if stars < 50 or size_kb < 15000:
            return "vibe_small", f"created={year}; stars={stars}; size_kb={size_kb}"
        return "young_other", f"created={year}; stars={stars}; size_kb={size_kb}"
    return "mature_human", f"created={year}; no_ai_keyword"


def exclusion_reason(metadata: dict[str, Any], cfg: Config) -> tuple[Reason, str] | None:
    if metadata["fork"]:
        return Reason.EXCLUDED_FORK, "github.fork=true"
    if metadata["is_template"]:
        return Reason.EXCLUDED_TEMPLATE, "github.is_template=true"
    if metadata["mirror_url"] is not None:
        return Reason.EXCLUDED_MIRROR, f"mirror_url={metadata['mirror_url']}"
    text = " ".join([metadata["description"], " ".join(metadata["topics"])])
    if MIRROR_DESC_RE.search(text):
        return Reason.EXCLUDED_MIRROR, "description_mirror_or_fork"
    size_kb = metadata["size"]
    limits = cfg.limits
    if size_kb < limits.repo_min_size_kb or size_kb > limits.repo_max_size_kb:
        return Reason.EXCLUDED_SIZE, f"size_kb={size_kb}"
    if LIBRARY_KEYWORD_RE.search(text):
        return Reason.EXCLUDED_LIBRARY_LIKE, "description_or_topics_library_like"
    return None


def priority_for_cohort(cohort: str) -> int:
    priorities = {
        "ai_native": 0,
        "ai_later": 0,
        "vibe_small": 0,
        "mature_human": 1,
        "young_other": 1,
        "archived_rewrite": 2,
    }
    return priorities[cohort]


def _existing_strategy_ok(conn: sqlite3.Connection, strategy: Strategy, params: dict) -> bool:
    row = conn.execute(
        """
        SELECT id FROM search_runs
         WHERE strategy = ? AND query = ? AND params_json = ? AND status = 'ok'
         ORDER BY id DESC LIMIT 1
        """,
        (strategy.name, strategy.query, json.dumps(params, ensure_ascii=False, sort_keys=True)),
    ).fetchone()
    return row is not None


def _ingest_item(
    conn: sqlite3.Connection,
    cfg: Config,
    item: dict[str, Any],
    strategy: Strategy,
    run_id: int,
    position: int,
) -> tuple[bool, bool]:
    """Returns (new_repo, rejected_new)."""
    metadata = normalize_search_item(item)
    cohort, cohort_evidence = assign_cohort(metadata)
    metadata["_discovery_strategy"] = strategy.name
    metadata["_discovery_query"] = strategy.query
    lang_group = _lang_group_for(metadata, strategy.lang_group)
    inclusion = f"{strategy.name}:{strategy.query}"
    repo_id, created = db.insert_repo(
        conn, metadata,
        lang_group=lang_group,
        cohort=cohort,
        cohort_evidence=cohort_evidence,
        inclusion_reason=inclusion,
        queue_priority=priority_for_cohort(cohort),
    )
    conn.execute(
        "INSERT OR IGNORE INTO search_hits(run_id, repo_id, position) VALUES (?, ?, ?)",
        (run_id, repo_id, position),
    )
    rejected_new = False
    if created:
        exclusion = exclusion_reason(metadata, cfg)
        if exclusion is not None:
            reason, detail_text = exclusion
            lifecycle.transition(
                conn, repo_id, RepoState.REJECTED, reason,
                detail={"exclusion": detail_text, "strategy": strategy.name},
            )
            rejected_new = True
    return created, rejected_new


def _lang_group_for(metadata: dict[str, Any], fallback: str) -> str:
    language = metadata["language"]
    if language is None or language == "":
        return fallback
    normalized = language.lower()
    if normalized in ("typescript", "javascript"):
        return "ts_js"
    if normalized == "python":
        return "python"
    if normalized in ("c++", "c"):
        return "cpp"
    if normalized == "go":
        return "go"
    if normalized == "java":
        return "java"
    raise ValueError(f"unsupported repository language: {language!r}")


def run_discovery(
    conn: sqlite3.Connection,
    cfg: Config,
    *,
    strategy_names: list[str] | None = None,
    force: bool = False,
    client: GitHubClient | None = None,
) -> DiscoveryStats:
    selected = cfg.strategies
    if strategy_names is not None:
        wanted = set(strategy_names)
        selected = tuple(s for s in cfg.strategies if s.name in wanted)
        missing = wanted - {s.name for s in selected}
        if missing:
            raise ValueError(f"unknown strategies: {sorted(missing)}")
    gh = client if client is not None else GitHubClient(conn, cfg.limits)
    params = {
        "per_page": cfg.limits.search_per_page,
        "pages": cfg.limits.search_pages_per_strategy,
        "sort": "updated",
        "order": "desc",
    }
    stats = {
        "strategies_run": 0,
        "strategies_skipped": 0,
        "hits": 0,
        "new_repos": 0,
        "rejected_new": 0,
    }
    errors: list[str] = []
    run_id = db.start_run(conn, "discover", {
        "strategies": [s.name for s in selected],
        "force": force,
        **params,
    })
    for strategy in selected:
        conn.commit()
        if not force and _existing_strategy_ok(conn, strategy, params):
            stats["strategies_skipped"] += 1
            continue
        stats["strategies_run"] += 1
        started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        cur = conn.execute(
            """
            INSERT INTO search_runs(strategy, query, params_json, started_at, status)
            VALUES (?, ?, ?, ?, 'running')
            """,
            (strategy.name, strategy.query, json.dumps(params, sort_keys=True), started),
        )
        search_run_id = int(cur.lastrowid)
        conn.commit()
        pages_fetched = 0
        total_count = None
        status = "ok"
        error_text = None
        position_base = 0
        try:
            for page in range(1, cfg.limits.search_pages_per_strategy + 1):
                payload = gh.search_repositories(strategy.query, page, cfg.limits.search_per_page)
                if not isinstance(payload, dict) or "items" not in payload or "total_count" not in payload:
                    raise GitHubError("malformed search payload: missing total_count or items")
                total_count = int(payload["total_count"])
                items = payload["items"]
                if not isinstance(items, list):
                    raise GitHubError("malformed search payload: items is not a list")
                if not items:
                    break
                for offset, item in enumerate(items):
                    created, rejected_new = _ingest_item(
                        conn, cfg, item, strategy, search_run_id, position_base + offset,
                    )
                    stats["hits"] += 1
                    if created:
                        stats["new_repos"] += 1
                    if rejected_new:
                        stats["rejected_new"] += 1
                position_base += len(items)
                pages_fetched += 1
                conn.commit()
                if len(items) < cfg.limits.search_per_page:
                    break
        except GitHubError as exc:
            status = "error"
            error_text = str(exc)
            errors.append(f"{strategy.name}: {exc}")
            conn.rollback()
        conn.execute(
            """
            UPDATE search_runs
               SET finished_at = ?, status = ?, total_count = ?, pages_fetched = ?, error = ?
             WHERE id = ?
            """,
            (datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), status,
             total_count, pages_fetched, error_text, search_run_id),
        )
        conn.commit()
    stats["api_requests"] = gh.requests_made
    db.finish_run(conn, run_id, {**stats, "errors": errors})
    return DiscoveryStats(
        strategies_run=stats["strategies_run"],
        strategies_skipped=stats["strategies_skipped"],
        api_requests=gh.requests_made,
        hits=stats["hits"],
        new_repos=stats["new_repos"],
        rejected_new=stats["rejected_new"],
        errors=errors,
    )
