"""Deterministic quota selection from screened repositories."""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from . import budget, db, lifecycle
from .config import Config, resolve
from .lifecycle import Reason, RepoState

KINDS = ("swallowed_error", "deep_if", "dep_cycle")
PARTITION_MEASUREMENT_KEY = "selection_partition"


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
    deferred_ids: list[int] = field(default_factory=list)
    deferred_lang_counts: dict[str, int] = field(default_factory=dict)
    total_lang_counts: dict[str, int] = field(default_factory=dict)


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


def bundle_cell(candidate: Candidate, kind: str) -> bool:
    if kind not in candidate.cells:
        raise KeyError(f"candidate {candidate.repo_id} has no cell for {kind}")
    return candidate.cells[kind]


def load_pilot_ids(cfg: Config) -> set[int]:
    """IDs frozen by the pilot manifest; holdout never splits known pilot repos."""
    if cfg.manifest.pilot_manifest is None:
        return set()
    path = resolve(cfg, cfg.manifest.pilot_manifest)
    payload = json.loads(path.read_text(encoding="utf-8"))
    repos = payload.get("repos")
    if not isinstance(repos, list):
        raise ValueError(f"pilot manifest {path} has no repos list")
    return {int(item["id"]) for item in repos}


def _new_total_for_main(required_main: int, fraction: float) -> int:
    # DECISION 2026-12-19: inflate the selection cap so the main sample still reaches
    # the #006 target after the deferred holdout is removed (owner not confirmed).
    if required_main <= 0:
        return 0
    if fraction <= 0.0:
        return required_main
    total = required_main
    while total - int(math.floor(fraction * total)) < required_main:
        total += 1
    return total


def _selection_caps(cfg: Config, pilot_lang_counts: dict[str, int]) -> dict[str, int]:
    caps: dict[str, int] = {}
    fraction = cfg.manifest.holdout_fraction
    for lang, target in cfg.limits.target_by_lang.items():
        known = pilot_lang_counts.get(lang, 0)
        required_new = max(0, target - known)
        caps[lang] = known + _new_total_for_main(required_new, fraction)
    return caps


def _partition_selected(
    cfg: Config,
    selected: list[int],
    by_id: dict[int, Candidate],
    pilot_ids: set[int],
) -> tuple[dict[int, str], list[int]]:
    partition = {rid: "main" for rid in selected}
    deferred: list[int] = []
    fraction = cfg.manifest.holdout_fraction
    seed = cfg.manifest.seed
    if fraction <= 0.0:
        return partition, deferred
    if seed is None:
        raise ValueError("manifest.seed is required for holdout partitioning")
    by_lang: dict[str, list[int]] = defaultdict(list)
    for rid in selected:
        if rid not in pilot_ids:
            by_lang[by_id[rid].lang_group].append(rid)
    for lang in sorted(by_lang):
        # DECISION 2026-12-19: stratify the seeded holdout by language so every
        # language keeps its 75% main share; order is sha256(seed:repo_id) (owner not confirmed).
        ordered = sorted(
            by_lang[lang],
            key=lambda rid: hashlib.sha256(f"{seed}:{rid}".encode("utf-8")).hexdigest(),
        )
        count = int(math.floor(fraction * len(ordered)))
        for rid in ordered[:count]:
            partition[rid] = "deferred"
            deferred.append(rid)
    deferred.sort()
    return partition, deferred


def _cell_counts(ids: list[int], by_id: dict[int, Candidate]) -> dict[str, dict[str, int]]:
    counts = {kind: {"present": 0, "absent": 0} for kind in KINDS}
    for rid in ids:
        candidate = by_id[rid]
        for kind in KINDS:
            label = "present" if bundle_cell(candidate, kind) else "absent"
            counts[kind][label] += 1
    return counts


def _record_partition(
    conn: sqlite3.Connection,
    cfg: Config,
    selected: list[int],
    partition: dict[int, str],
    pilot_ids: set[int],
) -> None:
    cache_key = (
        f"{cfg.manifest.name}:{cfg.limits.selection_version}:{cfg.manifest.seed}"
    )
    for rid in selected:
        value = {
            "manifest": cfg.manifest.name,
            "partition": partition[rid],
            "origin": "pilot" if rid in pilot_ids else "new",
            "seed": cfg.manifest.seed,
            "holdout_fraction": cfg.manifest.holdout_fraction,
            "selection_version": cfg.limits.selection_version,
        }
        db.put_measurement(
            conn, rid, PARTITION_MEASUREMENT_KEY, cache_key, "ok", value,
            cfg.limits.analyzer_version,
        )


def select_deterministic(conn: sqlite3.Connection, cfg: Config) -> SelectionResult:
    candidates = _load_candidates(conn)
    by_id = {c.repo_id: c for c in candidates}
    use_partitions = cfg.manifest.holdout_fraction > 0.0
    pilot_ids = load_pilot_ids(cfg) if use_partitions else set()
    missing_pilot = pilot_ids - set(by_id)
    if missing_pilot:
        raise ValueError(
            "pilot manifest repos are not in the screened/accepted pool: "
            + ", ".join(str(rid) for rid in sorted(missing_pilot)[:10])
        )
    pilot_candidates = [by_id[rid] for rid in sorted(pilot_ids)]
    pilot_lang_counts: dict[str, int] = {lang: 0 for lang in cfg.limits.target_by_lang}
    for candidate in pilot_candidates:
        pilot_lang_counts[candidate.lang_group] = (
            pilot_lang_counts.get(candidate.lang_group, 0) + 1
        )
    caps = _selection_caps(cfg, pilot_lang_counts)
    total_lang = {lang: 0 for lang in sorted(caps)}
    selected: list[int] = []
    selected_set: set[int] = set()

    def priority_key(c: Candidate) -> tuple:
        return (c.queue_priority, c.lang_group, c.repo_id)

    pool = sorted(candidates, key=priority_key)

    def can_take(candidate: Candidate) -> bool:
        cap = caps.get(candidate.lang_group, 0)
        return candidate.repo_id not in selected_set and total_lang.get(
            candidate.lang_group, 0
        ) < cap

    def take(pick: Candidate) -> None:
        selected.append(pick.repo_id)
        selected_set.add(pick.repo_id)
        total_lang[pick.lang_group] = total_lang.get(pick.lang_group, 0) + 1

    for candidate in pilot_candidates:
        if can_take(candidate):
            take(candidate)

    remaining_cells = {kind: {"present": 0, "absent": 0} for kind in KINDS}
    for candidate in pilot_candidates:
        if candidate.repo_id in selected_set:
            for kind in KINDS:
                label = "present" if bundle_cell(candidate, kind) else "absent"
                remaining_cells[kind][label] += 1

    # DECISION 2026-12-18: fill the scarcest under-quota cell first, choosing the
    # candidate covering the most other open cells; deterministic tie-break priority_key.
    while True:
        deficits = [
            (kind, polarity)
            for kind in KINDS
            for polarity in (True, False)
            if remaining_cells[kind]["present" if polarity else "absent"]
            < cfg.limits.min_cell_repos
        ]
        if not deficits:
            break
        scored: list[tuple[int, tuple, int, int, Candidate]] = []
        for kind, polarity in deficits:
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
                           0 if polarity else 1, best))
        if not scored:
            break
        _, _, _, _, pick = min(scored, key=lambda item: (item[0], item[2], item[3], item[1]))
        take(pick)
        for kind in KINDS:
            label = "present" if bundle_cell(pick, kind) else "absent"
            remaining_cells[kind][label] += 1

    for lang in sorted(caps):
        while total_lang.get(lang, 0) < caps[lang]:
            pick = next(
                (candidate for candidate in pool
                 if candidate.repo_id not in selected_set and candidate.lang_group == lang),
                None,
            )
            if pick is None:
                break
            take(pick)
    selected.sort()
    selected_set = set(selected)

    partition, deferred_ids = _partition_selected(cfg, selected, by_id, pilot_ids)
    main_ids = [rid for rid in selected if partition[rid] == "main"]
    lang_counts = {lang: 0 for lang in sorted(cfg.limits.target_by_lang)}
    deferred_lang_counts = {lang: 0 for lang in sorted(cfg.limits.target_by_lang)}
    total_lang_counts = {lang: 0 for lang in sorted(cfg.limits.target_by_lang)}
    for rid in selected:
        lang = by_id[rid].lang_group
        total_lang_counts[lang] = total_lang_counts.get(lang, 0) + 1
        if partition[rid] == "main":
            lang_counts[lang] = lang_counts.get(lang, 0) + 1
        else:
            deferred_lang_counts[lang] = deferred_lang_counts.get(lang, 0) + 1
    cell_counts = _cell_counts(main_ids, by_id)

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
        "manifest": cfg.manifest.name,
        "holdout_fraction": cfg.manifest.holdout_fraction,
        "seed": cfg.manifest.seed,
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
    if use_partitions:
        _record_partition(conn, cfg, selected, partition, pilot_ids)
    conn.commit()
    stats = {
        "selected": len(selected),
        "main_selected": len(main_ids),
        "deferred": len(deferred_ids),
        "rejected": rejected_count,
        "lang_counts": lang_counts,
        "deferred_lang_counts": deferred_lang_counts,
        "total_lang_counts": total_lang_counts,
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
        deferred_ids=deferred_ids,
        deferred_lang_counts=deferred_lang_counts,
        total_lang_counts=total_lang_counts,
    )
