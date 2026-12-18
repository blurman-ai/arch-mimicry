"""Deterministic quota selection from screened repositories."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from . import budget, db, lifecycle
from .config import Config
from .lifecycle import Reason, RepoState

KINDS = ("swallowed_error", "deep_if", "dep_cycle")


@dataclass(frozen=True)
class Candidate:
    repo_id: int
    full_name: str
    lang_group: str
    cohort: str
    queue_priority: int
    cells: dict[str, bool]


@dataclass
class SelectionResult:
    selected: list[int]
    rejected_count: int
    lang_counts: dict[str, int]
    cell_counts: dict[str, dict[str, int]]
    gaps: list[str]


def _load_candidates(conn: sqlite3.Connection) -> list[Candidate]:
    rows = conn.execute(
        """
        SELECT id, full_name, lang_group, cohort, queue_priority
          FROM repos WHERE status IN ('screened', 'accepted')
         ORDER BY id ASC
        """
    ).fetchall()
    candidates: list[Candidate] = []
    for row in rows:
        m = db.get_measurement(conn, int(row["id"]), "screen_bundle")
        if m is None or m["status"] != "ok":
            continue
        bundle = json.loads(m["value_json"])
        cells = {
            kind: bool(bundle["signals"][kind]["present"])
            for kind in KINDS
        }
        candidates.append(Candidate(
            repo_id=int(row["id"]),
            full_name=row["full_name"],
            lang_group=row["lang_group"],
            cohort=row["cohort"],
            queue_priority=int(row["queue_priority"]),
            cells=cells,
        ))
    return candidates


def _candidate_has(candidate: Candidate, kind: str, polarity: bool) -> bool:
    return bundle_cell(candidate, kind) == polarity


def bundle_cell(candidate: Candidate, kind: str) -> bool:
    if kind not in candidate.cells:
        raise KeyError(f"candidate {candidate.repo_id} has no cell for {kind}")
    return candidate.cells[kind]


def select_deterministic(conn: sqlite3.Connection, cfg: Config) -> SelectionResult:
    candidates = _load_candidates(conn)
    by_id = {c.repo_id: c for c in candidates}
    lang_counts = {lang: 0 for lang in sorted(cfg.limits.target_by_lang)}
    cell_counts = {kind: {"present": 0, "absent": 0} for kind in KINDS}
    selected: list[int] = []

    def priority_key(c: Candidate) -> tuple:
        return (c.queue_priority, c.lang_group, c.repo_id)

    pool = sorted(candidates, key=priority_key)
    selected_set: set[int] = set()

    def can_take(candidate: Candidate) -> bool:
        return (
            candidate.repo_id not in selected_set
            and lang_counts[candidate.lang_group] < cfg.limits.target_by_lang[candidate.lang_group]
        )

    def deficit_cells() -> list[tuple[str, bool]]:
        return [
            (kind, polarity)
            for kind in KINDS
            for polarity in (True, False)
            if cell_counts[kind]["present" if polarity else "absent"] < cfg.limits.min_cell_repos
        ]

    def take(pick: Candidate) -> None:
        selected.append(pick.repo_id)
        selected_set.add(pick.repo_id)
        lang_counts[pick.lang_group] += 1
        for k in KINDS:
            label = "present" if bundle_cell(pick, k) else "absent"
            cell_counts[k][label] += 1

    # DECISION 2026-12-18: fill the scarcest under-quota cell first, choosing the
    # candidate covering the most other open cells; deterministic tie-break priority_key.
    while True:
        deficits = deficit_cells()
        if not deficits:
            break
        scored: list[tuple[int, tuple, int, int, Candidate, tuple[str, bool]]] = []
        for deficit in deficits:
            kind, polarity = deficit
            eligible = [
                candidate for candidate in pool
                if can_take(candidate) and bundle_cell(candidate, kind) == polarity
            ]
            if not eligible:
                continue
            best = min(
                eligible,
                key=lambda candidate: (
                    -sum(
                        1 for k, p in deficits
                        if bundle_cell(candidate, k) == p
                    ),
                    priority_key(candidate),
                ),
            )
            scored.append((len(eligible), priority_key(best), KINDS.index(kind),
                           0 if polarity else 1, best, deficit))
        if not scored:
            break
        _, _, _, _, pick, _ = min(scored, key=lambda item: (item[0], item[2], item[3], item[1]))
        take(pick)

    for lang in sorted(cfg.limits.target_by_lang):
        cap = cfg.limits.target_by_lang[lang]
        while lang_counts[lang] < cap:
            pick = None
            for candidate in pool:
                if candidate.repo_id in selected_set or candidate.lang_group != lang:
                    continue
                pick = candidate
                break
            if pick is None:
                break
            take(pick)
    selected.sort()
    selected_set = set(selected)
    gaps: list[str] = []
    for kind in KINDS:
        for label in ("present", "absent"):
            have = cell_counts[kind][label]
            if have < cfg.limits.min_cell_repos:
                gaps.append(f"{kind}:{label}={have}/{cfg.limits.min_cell_repos}")
    for lang in sorted(cfg.limits.target_by_lang):
        if lang_counts[lang] < cfg.limits.target_by_lang[lang]:
            gaps.append(f"lang:{lang}={lang_counts[lang]}/{cfg.limits.target_by_lang[lang]}")

    run_id = db.start_run(conn, "select", {
        "selection_version": cfg.limits.selection_version,
        "target_repos": cfg.limits.target_repos,
        "target_by_lang": cfg.limits.target_by_lang,
        "min_cell_repos": cfg.limits.min_cell_repos,
    })
    rejected_count = 0
    for candidate in sorted(candidates, key=lambda c: c.repo_id):
        row = conn.execute("SELECT status FROM repos WHERE id = ?", (candidate.repo_id,)).fetchone()
        state = RepoState(row["status"])
        chosen = candidate.repo_id in selected_set
        if chosen and state == RepoState.SCREENED:
            lifecycle.transition(conn, candidate.repo_id, RepoState.ACCEPTED,
                                 Reason.SELECTION_ACCEPTED,
                                 detail={"selection_version": cfg.limits.selection_version})
        elif not chosen and state in (RepoState.SCREENED, RepoState.ACCEPTED):
            lifecycle.transition(conn, candidate.repo_id, RepoState.REJECTED,
                                 Reason.SELECTION_NOT_SELECTED,
                                 detail={"selection_version": cfg.limits.selection_version})
            budget.remove_repo_cache(cfg, candidate.repo_id)
            rejected_count += 1
    conn.commit()
    stats = {
        "selected": len(selected),
        "rejected": rejected_count,
        "lang_counts": lang_counts,
        "cell_counts": cell_counts,
        "gaps": gaps,
    }
    db.finish_run(conn, run_id, stats)
    return SelectionResult(
        selected=selected,
        rejected_count=rejected_count,
        lang_counts=lang_counts,
        cell_counts=cell_counts,
        gaps=gaps,
    )
