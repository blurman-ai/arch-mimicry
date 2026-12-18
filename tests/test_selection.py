from __future__ import annotations

import dataclasses
import json

from archmimicry import db, export, report, screening, selection
from archmimicry.lifecycle import Reason, RepoState, transition

from .conftest import repo_metadata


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
        "excluded_by_reason": {
            "vendor:segment": {"files": 1, "bytes": 0, "loc": 0, "unknown_size_files": 1}
        },
        "signals": {
            kind: {"present": signals[kind]} for kind in selection.KINDS
        },
        "checkers": {
            "eslint": {"present": False}, "ruff": {"present": False},
            "clang_tidy": {"present": False}, "ci_workflow": {"present": False},
        },
    }
    db.put_measurement(conn, repo_id, "screen_bundle", "k", "ok", bundle, cfg.limits.analyzer_version)


def test_selection_is_deterministic_and_idempotent(cfg):
    small = dataclasses.replace(
        cfg.limits, min_cell_repos=1, target_repos=4,
        target_by_lang={"ts_js": 2, "python": 2, "cpp": 0},
    )
    cfg = dataclasses.replace(cfg, limits=small)
    conn = db.connect(cfg)
    # ts_js #1 has all three kinds; ts_js #2 all absent; python #3 swallowed only;
    # python #4 deep only; python #5 dep only.
    _screened(conn, cfg, 1, "TypeScript",
              {"swallowed_error": True, "deep_if": True, "dep_cycle": True})
    _screened(conn, cfg, 2, "TypeScript",
              {"swallowed_error": False, "deep_if": False, "dep_cycle": False})
    _screened(conn, cfg, 3, "Python",
              {"swallowed_error": True, "deep_if": False, "dep_cycle": False})
    _screened(conn, cfg, 4, "Python",
              {"swallowed_error": False, "deep_if": True, "dep_cycle": False})
    _screened(conn, cfg, 5, "Python",
              {"swallowed_error": False, "deep_if": False, "dep_cycle": True})
    conn.commit()

    first = selection.select_deterministic(conn, cfg)
    assert first.lang_counts == {"cpp": 0, "python": 2, "ts_js": 2}
    assert first.selected == [1, 2, 3, 4]
    assert first.cell_counts == {
        "swallowed_error": {"present": 2, "absent": 2},
        "deep_if": {"present": 2, "absent": 2},
        "dep_cycle": {"present": 1, "absent": 3},
    }
    assert first.gaps == []
    statuses = dict(conn.execute("SELECT id, status FROM repos"))
    assert statuses == {1: "accepted", 2: "accepted", 3: "accepted", 4: "accepted", 5: "rejected"}

    second = selection.select_deterministic(conn, cfg)
    assert second.selected == first.selected
    assert second.rejected_count == 0
    assert dict(conn.execute("SELECT id, status FROM repos")) == statuses
    assert conn.execute("SELECT COUNT(*) AS c FROM repo_transitions").fetchone()["c"] == 20
    conn.close()


def test_report_and_export_manifest_state_rule_version_and_seed(cfg):
    small = dataclasses.replace(
        cfg.limits, min_cell_repos=1, target_repos=2,
        target_by_lang={"ts_js": 1, "python": 1, "cpp": 0},
    )
    cfg = dataclasses.replace(cfg, limits=small)
    conn = db.connect(cfg)
    _screened(conn, cfg, 1, "TypeScript",
              {"swallowed_error": True, "deep_if": False, "dep_cycle": False})
    _screened(conn, cfg, 2, "Python",
              {"swallowed_error": True, "deep_if": True, "dep_cycle": False})
    conn.commit()
    selection.select_deterministic(conn, cfg)
    export.export_all(conn, cfg)
    manifest = json.loads((cfg.paths.samples_dir / "pilot_manifest.json").read_text())
    assert manifest["rule_version"] == cfg.limits.selection_version
    assert manifest["seed"] is None
    assert "deterministic" in manifest["rule"]
    assert [item["id"] for item in manifest["repos"]] == [1, 2]
    path = report.generate_report(conn, cfg, date_label="2026-12-18")
    text = path.read_text(encoding="utf-8")
    assert "Дыры квот" in text
    assert "swallowed_error:absent=0/1" in text
    assert "Файлов с неизвестным размером" in text
    conn.close()
