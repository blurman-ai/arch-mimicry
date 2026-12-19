"""Disk budget accounting for cloned repositories."""
from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path

from .config import Config, resolve

_RESERVATIONS_LOCK = threading.Lock()
_RESERVATIONS: dict[tuple[str, int], int] = {}


def reservation_key(cfg: Config, repo_id: int) -> tuple[str, int]:
    return (str(cache_dir(cfg)), int(repo_id))


def reserve_budget(cfg: Config, key: tuple[str, int], extra_bytes: int) -> None:
    """Reserve estimated clone bytes so parallel workers cannot overshoot the budget.

    The budget covers every corpus of the project: the active cache, permanent
    corpus directories and temporary clones under tmp/wave*.
    """
    with _RESERVATIONS_LOCK:
        used = used_bytes(cfg)
        reserved = sum(v for k, v in _RESERVATIONS.items() if k[0] == key[0])
        limit = cfg.limits.disk_budget_bytes
        if used + reserved + extra_bytes > limit:
            raise BudgetExceeded(used + reserved, limit, extra_bytes)
        _RESERVATIONS[key] = extra_bytes


def release_reservation(key: tuple[str, int]) -> None:
    with _RESERVATIONS_LOCK:
        _RESERVATIONS.pop(key, None)


def reserved_bytes(cfg: Config) -> int:
    root = str(cache_dir(cfg))
    with _RESERVATIONS_LOCK:
        return sum(v for k, v in _RESERVATIONS.items() if k[0] == root)


class BudgetExceeded(Exception):
    def __init__(self, used: int, limit: int, extra: int):
        super().__init__(f"disk budget exceeded: used={used} extra={extra} limit={limit}")
        self.used = used
        self.limit = limit
        self.extra = extra


def dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            fp = os.path.join(root, name)
            try:
                total += os.path.getsize(fp)
            except OSError:
                continue
    return total


def cache_dir(cfg: Config) -> Path:
    return resolve(cfg, cfg.paths.cache_dir)


def repos_dir(cfg: Config) -> Path:
    return cache_dir(cfg) / "repos"


def repo_dir(cfg: Config, repo_id: int) -> Path:
    return repos_dir(cfg) / str(int(repo_id))


def _relative_label(cfg: Config, path: Path) -> str:
    try:
        return path.resolve().relative_to(cfg.root.resolve()).as_posix()
    except ValueError:
        return str(path)


def corpus_paths(cfg: Config) -> list[tuple[str, Path]]:
    """Active cache, permanent data/corpora/* and temporary tmp/wave* corpora."""
    active_cache = cache_dir(cfg)
    candidates: list[tuple[str, Path]] = [
        (_relative_label(cfg, active_cache), active_cache),
    ]
    # Separation configs put their cache under tmp/wave* or data/corpora/*;
    # the main clone's data/cache corpus is still charged to the shared budget.
    default_cache = cfg.root / "data" / "cache"
    if default_cache.exists() and default_cache.resolve() != active_cache.resolve():
        candidates.append((_relative_label(cfg, default_cache), default_cache))
    corpora_root = cfg.root / "data" / "corpora"
    if corpora_root.exists():
        for entry in sorted(corpora_root.iterdir()):
            if entry.is_dir() and not entry.is_symlink():
                candidates.append((_relative_label(cfg, entry), entry))
    tmp_root = cfg.root / "tmp"
    if tmp_root.exists():
        for entry in sorted(tmp_root.glob("wave*")):
            if entry.is_dir() and not entry.is_symlink():
                candidates.append((_relative_label(cfg, entry), entry))
    # Shallowest paths win, so a nested cache_dir is not counted twice.
    ordered = sorted(
        enumerate(candidates),
        key=lambda item: (len(item[1][1].resolve().parts), item[0]),
    )
    kept: list[tuple[str, Path]] = []
    kept_resolved: list[Path] = []
    for _index, (label, path) in ordered:
        resolved = path.resolve()
        if any(resolved == parent or parent in resolved.parents for parent in kept_resolved):
            continue
        kept.append((label, path))
        kept_resolved.append(resolved)
    return kept


def used_bytes(cfg: Config) -> int:
    """Total bytes of every corpus counted against the project disk budget."""
    return sum(dir_size_bytes(path) for _label, path in corpus_paths(cfg))


def disk_status(cfg: Config, conn) -> dict:
    base = cache_dir(cfg)
    by_repo = []
    breakdown = [
        {"name": label, "path": str(path), "bytes": dir_size_bytes(path)}
        for label, path in corpus_paths(cfg)
    ]
    total = sum(item["bytes"] for item in breakdown)
    rdir = repos_dir(cfg)
    if rdir.exists():
        for entry in sorted(rdir.iterdir()):
            if not entry.is_dir():
                continue
            size = dir_size_bytes(entry)
            repo_id_str = entry.name.split(".", 1)[0]
            row = None
            if repo_id_str.isdigit():
                row = conn.execute(
                    "SELECT full_name, status, size_kb FROM repos WHERE id = ?", (int(repo_id_str),)
                ).fetchone()
            by_repo.append({
                "repo_id": repo_id_str,
                "full_name": row["full_name"] if row else None,
                "status": row["status"] if row else None,
                "bytes": size,
            })
    by_repo.sort(key=lambda item: (-item["bytes"], item["repo_id"]))
    return {
        "used_bytes": total,
        "limit_bytes": cfg.limits.disk_budget_bytes,
        "breakdown": breakdown,
        "top_repos": by_repo[:10],
        "repo_count": len(by_repo),
    }


def estimate_clone_bytes(metadata_size_kb: int) -> int:
    # Shallow blobless + sparse checkout usually fits well below the full API size.
    return max(512 * 1024, int(metadata_size_kb) * 1024 // 20)


def check_budget(cfg: Config, extra_bytes: int) -> None:
    used = used_bytes(cfg)
    limit = cfg.limits.disk_budget_bytes
    if used + extra_bytes > limit:
        raise BudgetExceeded(used, limit, extra_bytes)


def prune_cache(cfg: Config, conn, *, target_bytes: int | None = None) -> int:
    """Delete rejected/failed caches first, then completed sampled accepted caches."""
    limit = cfg.limits.disk_budget_bytes if target_bytes is None else target_bytes
    used = used_bytes(cfg)
    if used <= limit:
        return 0
    rows = conn.execute(
        """
        SELECT id, status, status_changed_at FROM repos
         WHERE status IN ('rejected', 'failed')
         ORDER BY status_changed_at ASC, id ASC
        """
    ).fetchall()
    freed = 0
    for row in rows:
        if used <= limit:
            break
        path = repo_dir(cfg, row["id"])
        if path.exists():
            size = dir_size_bytes(path)
            shutil.rmtree(path, ignore_errors=True)
            freed += size
            used -= size
    if used > limit:
        # DECISION 2026-12-19: once measurements are stored, accepted clones are a
        # cache like any other; drop them before refusing new work (owner not confirmed).
        sampled = conn.execute(
            """
            SELECT r.id FROM repos r
              JOIN measurements m ON m.repo_id = r.id
             WHERE r.status = 'accepted'
               AND m.key = 'commit_sampling' AND m.status = 'ok'
             ORDER BY r.id ASC
            """
        ).fetchall()
        for row in sampled:
            if used <= limit:
                break
            path = repo_dir(cfg, row["id"])
            if path.exists():
                size = dir_size_bytes(path)
                shutil.rmtree(path, ignore_errors=True)
                freed += size
                used -= size
    return freed


def remove_repo_cache(cfg: Config, repo_id: int) -> None:
    path = repo_dir(cfg, repo_id)
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
