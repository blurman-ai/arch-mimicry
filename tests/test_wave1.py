from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from archmimicry import commits, db, export, screening, selection
from archmimicry.config import ManifestSettings, load_config
from archmimicry.lifecycle import Reason, RepoState, transition

from .conftest import REPO_ROOT, repo_metadata


def _screened(conn, cfg, repo_id: int, lang: str, signals: dict[str, bool]):
    db.insert_repo(
        conn, repo_metadata(repo_id, f"acme/r{repo_id}", language=lang),
        lang_group="ts_js" if lang in ("TypeScript", "JavaScript") else "python",
        cohort="ai_native", cohort_evidence="test", inclusion_reason="test",
        queue_priority=0,
    )
    transition(conn, repo_id, RepoState.SCREENING, Reason.SCREEN_CLAIM, bump_attempts=True)
    transition(conn, repo_id, RepoState.SCREENED, Reason.SCREENED_ELIGIBLE)
    bundle = {
        "analyzer_version": cfg.limits.analyzer_version,
        "config_fingerprint": screening.config_fingerprint(cfg),
        "agent_commits": {
            "direct": 6, "bot_author": 6, "coauthor_trailer": 0,
            "message_marker": 0, "inferred": 0, "non_ai": 0,
        },
        "own_loc": 500,
        "own_files": 10,
        "parse_errors": 0,
        "unresolved_imports": 0,
        "excluded_by_reason": {},
        "signals": {kind: {"present": signals[kind]} for kind in selection.KINDS},
        "checkers": {
            "eslint": {"present": False}, "ruff": {"present": False},
            "clang_tidy": {"present": False}, "ci_workflow": {"present": False},
        },
    }
    db.put_measurement(conn, repo_id, "screen_bundle", "k", "ok", bundle,
                       cfg.limits.analyzer_version)


def _wave_cfg(cfg, tmp_path: Path, pilot_ids: list[int]):
    pilot_path = tmp_path / "pilot_manifest.json"
    pilot_path.write_text(
        json.dumps({"repos": [{"id": rid} for rid in pilot_ids]}), encoding="utf-8",
    )
    manifest = ManifestSettings(
        name="wave1", seed=20261219, holdout_fraction=0.25,
        target_agent_commits=25857, pilot_manifest=pilot_path,
    )
    limits = dataclasses.replace(
        cfg.limits, min_cell_repos=1, target_repos=17,
        target_by_lang={"ts_js": 8, "python": 8, "cpp": 1},
        selection_version=3,
    )
    return dataclasses.replace(cfg, limits=limits, manifest=manifest)


def test_wave1_config_has_targets_seed_and_new_cpp_strategies():
    cfg = load_config(REPO_ROOT / "configs" / "wave1.yaml")
    assert cfg.manifest.name == "wave1"
    assert cfg.manifest.seed == 20261219
    assert cfg.manifest.holdout_fraction == 0.25
    assert cfg.limits.target_repos == 2307
    assert cfg.manifest.target_agent_commits == 25857
    assert cfg.limits.max_agent_commits_sample == 20
    names = {strategy.name for strategy in cfg.strategies}
    for name in (
        "cpp_cmake_apps", "cpp_game_apps", "cpp_embedded_apps",
        "cpp_desktop_app", "cpp_qt6_apps", "cpp_claude_code",
    ):
        assert name in names


def test_wave1_selection_keeps_pilot_main_and_splits_new_quarter(cfg, tmp_path):
    wave = _wave_cfg(cfg, tmp_path, pilot_ids=[1])
    conn = db.connect(wave)
    for rid in range(1, 22):
        _screened(conn, wave, rid, "TypeScript" if rid <= 12 else "Python",
                  {"swallowed_error": rid % 2 == 0, "deep_if": True, "dep_cycle": False})
    conn.commit()
    result = selection.select_deterministic(conn, wave)
    assert 1 in result.selected
    assert result.deferred_ids
    # 25% of new repos per language by floor; pilot repo is never deferred.
    assert 1 not in result.deferred_ids
    new_total = len(result.selected) - 1
    assert len(result.deferred_ids) == round(new_total * 0.25)
    assert result.lang_counts["ts_js"] + result.lang_counts["python"] == len(result.selected) - len(result.deferred_ids)
    partitions = {}
    for rid in result.selected:
        part = commits.partition_for(conn, rid)
        assert part in ("main", "deferred")
        partitions[rid] = part
        if rid in result.deferred_ids:
            assert part == "deferred"
            with pytest.raises(ValueError, match="deferred"):
                commits.sample_repo_commits(conn, wave, rid)
    assert partitions[1] == "main"
    again = selection.select_deterministic(conn, wave)
    assert again.selected == result.selected
    assert again.deferred_ids == result.deferred_ids
    assert again.lang_counts == result.lang_counts
    conn.close()


def test_requeue_interrupted_screening_returns_candidate_and_drops_cache(cfg):
    conn = db.connect(cfg)
    db.insert_repo(
        conn, repo_metadata(903, "acme/interrupted"), lang_group="python",
        cohort="ai_native", cohort_evidence="test", inclusion_reason="test",
        queue_priority=0,
    )
    conn.commit()
    assert screening.claim_next(conn, cfg, set(), {"ai_native"}, {"python"}) == 903
    repo = cfg.paths.cache_dir / "repos" / "903"
    repo.mkdir(parents=True)
    (repo / "partial").write_text("x", encoding="utf-8")
    screening.requeue_failed(conn, 903, cfg)
    row = conn.execute("SELECT status, status_reason FROM repos WHERE id = 903").fetchone()
    assert row["status"] == "candidate"
    assert row["status_reason"] == "manual_requeue"
    assert not repo.exists()
    conn.close()


def test_screen_cohort_filter_claims_only_requested_cohort(cfg):
    conn = db.connect(cfg)
    for rid, cohort in ((901, "ai_native"), (902, "vibe_small")):
        db.insert_repo(
            conn, repo_metadata(rid, f"acme/c{rid}"), lang_group="python",
            cohort=cohort, cohort_evidence="test", inclusion_reason="test",
            queue_priority=0,
        )
    conn.commit()
    assert screening.claim_next(conn, cfg, set(), {"vibe_small"}) == 902
    status = dict(conn.execute("SELECT id, status FROM repos"))
    assert status == {901: "candidate", 902: "screening"}
    conn.close()


def test_wave1_export_writes_main_manifest_and_separate_holdout(cfg, tmp_path):
    wave = _wave_cfg(cfg, tmp_path, pilot_ids=[1])
    conn = db.connect(wave)
    for rid in range(1, 10):
        _screened(conn, wave, rid, "TypeScript" if rid <= 5 else "Python",
                  {"swallowed_error": rid % 2 == 0, "deep_if": True, "dep_cycle": False})
    conn.commit()
    result = selection.select_deterministic(conn, wave)
    out = export.export_all(conn, wave)
    before = {
        name: (wave.paths.samples_dir / name).read_bytes()
        for name in ("wave1_manifest.json", "wave1_manifest.csv",
                     "wave1_holdout.json", "wave1_holdout.csv")
    }
    export.export_all(conn, wave)
    for name, content in before.items():
        assert (wave.paths.samples_dir / name).read_bytes() == content
    assert out["deferred"] == len(result.deferred_ids)
    manifest = json.loads((wave.paths.samples_dir / "wave1_manifest.json").read_text())
    holdout = json.loads((wave.paths.samples_dir / "wave1_holdout.json").read_text())
    assert manifest["manifest"] == "wave1"
    assert manifest["seed"] == 20261219
    assert manifest["rule_version"] == 3
    assert manifest["deferred_count"] == len(result.deferred_ids)
    assert manifest["deferred"]["repo_ids"] == sorted(result.deferred_ids)
    assert holdout["outcomes_opened"] is False
    assert [item["id"] for item in holdout["repos"]] == sorted(result.deferred_ids)
    main_ids = {item["id"] for item in manifest["repos"]}
    assert main_ids.isdisjoint(set(result.deferred_ids))
    csv_lines = (wave.paths.samples_dir / "wave1_manifest.csv").read_text().splitlines()
    assert len(csv_lines) == 1 + len(main_ids)
    # A deferred repo with an outcome row is refused.
    rid = result.deferred_ids[0]
    conn.execute(
        """
        INSERT INTO commit_samples(
            repo_id, sha, committed_at, attribution_kind, evidence_json,
            added_own_lines, new_swallowed, new_deep_if, new_cycle_imports,
            local_context_json, diff_meta_json
        ) VALUES (?, 'deadbeef', '2026-12-19T00:00:00Z', 'direct_bot_author', '[]',
                  1, 0, 0, 0, '{}', '{}')
        """,
        (rid,),
    )
    conn.commit()
    with pytest.raises(ValueError, match="deferred repo"):
        export.export_all(conn, wave)
    conn.close()
