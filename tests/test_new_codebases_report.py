from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

from archmimicry import db

from .conftest import repo_metadata

ROOT = Path(__file__).resolve().parents[1]


def _load_module():
    import importlib.util

    path = ROOT / "scripts" / "new_codebases_report.py"
    spec = importlib.util.spec_from_file_location("new_codebases_report", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


REPORT = _load_module()


def _bundle(**overrides):
    bundle = {
        "own_loc": 1200,
        "own_files": 20,
        "own_bytes": 20000,
        "signals": {
            "swallowed_error": {"present": True, "occurrences": 4},
            "deep_if": {"present": True, "occurrences": 2},
            "dep_cycle": {
                "present": True, "cycles": 1,
                "cyclic_files": ["a.py", "b.py"],
            },
        },
        "agent_commits": {
            "direct": 9, "inferred": 2, "non_ai": 1, "commits_in_year": 12,
        },
        "assistant_files": ["AGENTS.md"],
        "excluded_by_reason": {
            "test:test_path_or_name": {"files": 2, "bytes": 100, "loc": 30},
            "generated:generated_filename": {"files": 1, "bytes": 10, "loc": 5},
        },
        "excluded_loc": 35,
        "excluded_bytes": 110,
        "parse_errors": 0,
        "syntactic_errors": 1,
        "unresolved_imports": 4,
        "external_imports": 3,
        "checkers": {
            "eslint": {"present": True},
            "ruff": {"present": False},
            "clang_tidy": {"present": False},
            "ci_workflow": {"present": True},
        },
        "decision": {"reason": "screened_eligible"},
    }
    bundle.update(overrides)
    return bundle


def _make_db(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(db.SCHEMA)
    conn.commit()
    return conn


def _add_repo(
    conn: sqlite3.Connection,
    repo_id: int,
    full_name: str,
    *,
    lang: str = "Python",
    lang_group: str = "python",
    cohort: str = "ai_native",
    discovered_at: str,
    status: str = "candidate",
    status_reason: str = "discovered",
    attempts: int = 0,
    size: int = 5000,
    last_error: str | None = None,
):
    db.insert_repo(
        conn, repo_metadata(repo_id, full_name, language=lang, size=size),
        lang_group=lang_group, cohort=cohort, cohort_evidence="test",
        inclusion_reason="test", queue_priority=0, now=discovered_at,
    )
    conn.execute(
        """
        UPDATE repos
           SET status = ?, status_reason = ?, attempts = ?, last_error = ?
         WHERE id = ?
        """,
        (status, status_reason, attempts, last_error, repo_id),
    )
    conn.commit()


def _write_manifests(samples_dir: Path) -> None:
    samples_dir.mkdir(parents=True, exist_ok=True)
    rows = {
        "pilot_manifest.csv": [(1, "acme/frozen-pilot")],
        "wave1_manifest.csv": [(4, "acme/frozen-wave1")],
        "wave1_holdout.csv": [],
    }
    for name, values in rows.items():
        with (samples_dir / name).open("w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["id", "full_name"])
            writer.writerows(values)


def test_summarize_counts_arrivals_frozen_overlap_and_metrics(tmp_path):
    samples_dir = tmp_path / "samples"
    _write_manifests(samples_dir)
    baseline = tmp_path / "baseline.sqlite"
    work = tmp_path / "work.sqlite"
    conn = _make_db(baseline)
    _add_repo(conn, 1, "acme/frozen-pilot", discovered_at="2026-12-18T16:05:00Z",
              status="accepted", status_reason="selection_accepted")
    _add_repo(conn, 2, "acme/new-background", discovered_at="2026-12-19T16:10:00Z")
    _add_repo(conn, 3, "acme/new-screened", discovered_at="2026-12-19T17:00:00Z",
              status="screened", status_reason="screened_eligible", cohort="vibe_small")
    db.put_measurement(conn, 3, "screen_bundle", "k3", "ok", _bundle(), "2026-12-18.2")
    _add_repo(conn, 4, "acme/frozen-wave1", discovered_at="2026-12-19T18:00:00Z")
    _add_repo(conn, 5, "acme/old-candidate", discovered_at="2026-12-18T16:05:00Z")
    _add_repo(conn, 6, "acme/new-other", discovered_at="2026-12-19T19:00:00Z",
              lang="TypeScript", lang_group="ts_js", cohort="vibe_small")
    _add_repo(conn, 7, "acme/old-screened", discovered_at="2026-12-18T16:06:00Z",
              status="screened", status_reason="screened_eligible")
    db.put_measurement(conn, 7, "screen_bundle", "k7", "ok", _bundle(), "2026-12-18.2")
    conn.commit()
    conn.close()
    shutil.copyfile(baseline, work)

    conn = _make_db(work)
    # The #022 bounded screening turns repo 2 into screened with a bundle.
    conn.execute(
        "UPDATE repos SET status='screened', status_reason='screened_eligible', attempts=1 WHERE id=2"
    )
    bundle2 = _bundle(own_loc=800, own_files=15)
    bundle2["signals"]["dep_cycle"] = {"present": False, "cycles": 0, "cyclic_files": []}
    db.put_measurement(conn, 2, "screen_bundle", "k2", "ok", bundle2, "2026-12-18.2")
    # Repo 6 was attempted by the sample and failed with a clone error.
    conn.execute(
        "UPDATE repos SET status_reason='clone_failed', attempts=1, last_error='clone failed' WHERE id=6"
    )
    conn.commit()
    conn.close()

    summary, rows = REPORT.collect_summary(
        work, baseline, samples_dir,
        snapshot_at="2026-12-19T23:11:00Z",
        wave1_start="2026-12-19T15:20:00Z",
        sample_ids={2, 6},
    )
    assert summary["snapshot"]["total_repos"] == 7
    assert summary["arrivals_since_wave1"]["count"] == 4
    assert summary["arrivals_last_24h"]["count"] == 4
    assert summary["frozen_overlap"]["live_matching_frozen_ids"] == 2
    assert summary["frozen_overlap"]["arrivals_in_frozen"] == 1
    assert summary["frozen_overlap"]["arrivals_outside_frozen"] == 3
    assert summary["frozen_overlap"]["arrivals_outside_frozen_by_status"] == {
        "candidate": 2, "screened": 1,
    }
    screening = summary["screening"]
    assert screening["sample_ids"] == [2, 6]
    assert screening["background"]["repos"] == 1
    assert screening["background_old_screened"]["repos"] == 1
    assert screening["sample_022"]["repos"] == 1
    assert screening["combined"]["repos"] == 3
    assert screening["screened_background"]["repos"] == 2
    assert screening["screened_combined"]["repos"] == 3
    assert screening["screened_combined"]["own_loc"]["sum"] == 3200
    assert screening["screened_combined"]["signals"]["swallowed_error"]["present_repos"] == 3
    assert screening["screened_combined"]["excluded_by_category"]["test"]["files"] == 6
    assert screening["sample_failures"] == [{
        "repo_id": 6, "full_name": "acme/new-other", "status": "candidate",
        "status_reason": "clone_failed", "attempts": 1, "last_error": "clone failed",
    }]
    assert {row["full_name"] for row in rows} == {
        "acme/new-screened", "acme/new-background", "acme/new-other",
        "acme/old-screened",
    }
    failed = [row for row in rows if row["recommendation"] == "attempt_failed"]
    assert len(failed) == 1 and failed[0]["repo_id"] == 6 and failed[0]["own_loc"] == 0
    assert len(summary["recommended"]) == 3

    csv_path = tmp_path / "out.csv"
    REPORT.write_csv(rows, csv_path)
    with csv_path.open(encoding="utf-8", newline="") as fh:
        exported = list(csv.DictReader(fh))
    assert len(exported) == 4
    assert set(exported[0]) == set(REPORT.CSV_COLUMNS)


def test_pick_sample_is_deterministic_bounded_and_excludes_frozen(tmp_path):
    samples_dir = tmp_path / "samples"
    _write_manifests(samples_dir)
    db_path = tmp_path / "work.sqlite"
    conn = _make_db(db_path)
    for repo_id in range(10, 15):
        _add_repo(conn, repo_id, f"acme/cand{repo_id}",
                  discovered_at="2026-12-19T16:10:00Z", size=5000)
    _add_repo(conn, 4, "acme/frozen-wave1", discovered_at="2026-12-19T16:10:00Z")
    _add_repo(conn, 20, "acme/too-big", discovered_at="2026-12-19T16:10:00Z", size=50000)
    _add_repo(conn, 21, "acme/old", discovered_at="2026-12-18T16:10:00Z")
    conn.close()

    out = tmp_path / "sample.json"
    plan = (("python", "ai_native", 2, 15000),)
    manifest = REPORT.pick_sample(db_path, samples_dir, out, seed="022", plan=plan)
    assert manifest["count"] == 2
    assert manifest["plan"][0]["available"] == 5
    expected = sorted(
        range(10, 15),
        key=lambda rid: (hashlib.sha256(f"022:{rid}".encode()).hexdigest(), rid),
    )[:2]
    assert manifest["ids"] == sorted(expected)
    assert all(row["id"] in expected for row in manifest["repos"])
    assert json.loads(out.read_text(encoding="utf-8"))["ids"] == manifest["ids"]
    conn = sqlite3.connect(db_path)
    priorities = dict(conn.execute("SELECT id, queue_priority FROM repos"))
    conn.close()
    for rid in expected:
        assert priorities[rid] == -1
    for rid in (4, 20, 21):
        assert priorities[rid] == 0
    for rid in range(10, 15):
        if rid not in expected:
            assert priorities[rid] == 0
