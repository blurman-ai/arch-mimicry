from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import pytest
import yaml

from archmimicry import commits, db
from archmimicry.config import load_config
from archmimicry.lifecycle import Reason, RepoState, transition
from archmimicry.selection import PARTITION_MEASUREMENT_KEY

from .conftest import REPO_ROOT, repo_metadata
from .test_screening import _git

import sys

SCRIPTS = REPO_ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import wave1_holdout_open as who  # noqa: E402


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _commit_at(repo: Path, message: str, date: str, *, author: str | None = None) -> str:
    env = {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    if author is not None:
        env.update({
            "GIT_AUTHOR_NAME": author,
            "GIT_AUTHOR_EMAIL": "copilot@users.noreply.github.com",
            "GIT_COMMITTER_NAME": author,
            "GIT_COMMITTER_EMAIL": "copilot@users.noreply.github.com",
        })
    _git(repo, ["add", "-A"], env=env)
    _git(repo, ["commit", "-q", "-m", message], env=env)
    return _git(repo, ["rev-parse", "HEAD"])


def _build_repo(repo: Path) -> str:
    repo.mkdir(parents=True)
    _git(repo, ["init", "-q", "-b", "main"])
    _git(repo, ["config", "user.name", "Human"])
    _git(repo, ["config", "user.email", "human@example.com"])
    (repo / "app.py").write_text("def base(x):\n    return x\n", encoding="utf-8")
    _commit_at(repo, "initial", "2026-06-01T00:00:00Z")
    (repo / "app.py").write_text(
        "def base(x):\n    return x\n\n\n"
        "def added(x):\n    if x:\n        if x > 1:\n            return x\n    return 0\n",
        encoding="utf-8",
    )
    _commit_at(repo, "bot: add helper", "2026-06-02T00:00:00Z",
               author="copilot-swe-agent[bot]")
    return _git(repo, ["rev-parse", "HEAD"])


def _write_config(path: Path, *, db_path: Path, cache_dir: Path, exports_dir: Path,
                  samples_dir: Path, reports_dir: Path, pilot_manifest: Path | None = None) -> Path:
    raw = yaml.safe_load((REPO_ROOT / "configs" / "pilot.yaml").read_text(encoding="utf-8"))
    raw["paths"].update(
        catalog_db=str(db_path), cache_dir=str(cache_dir),
        exports_dir=str(exports_dir), samples_dir=str(samples_dir),
        reports_dir=str(reports_dir),
    )
    if pilot_manifest is not None:
        raw["manifest"] = {
            "name": "wave1", "seed": 20261219, "holdout_fraction": 0.25,
            "target_agent_commits": 25857, "pilot_manifest": str(pilot_manifest),
        }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _insert_deferred_repo(conn, cfg, repo_id: int, full_name: str, head: str) -> None:
    db.insert_repo(
        conn, repo_metadata(repo_id, full_name), lang_group="python",
        cohort="ai_native", cohort_evidence="test", inclusion_reason="test",
        queue_priority=0,
    )
    conn.execute("UPDATE repos SET head_sha = ? WHERE id = ?", (head, repo_id))
    transition(conn, repo_id, RepoState.SCREENING, Reason.SCREEN_CLAIM, bump_attempts=True)
    transition(conn, repo_id, RepoState.SCREENED, Reason.SCREENED_ELIGIBLE)
    transition(conn, repo_id, RepoState.ACCEPTED, Reason.SELECTION_ACCEPTED)
    db.put_measurement(
        conn, repo_id, PARTITION_MEASUREMENT_KEY, "partition", "ok",
        {"partition": "deferred"}, cfg.limits.analyzer_version,
    )
    conn.commit()


def _deferred_workspace(tmp_path: Path, repo_id: int = 901):
    source_root = tmp_path / "source"
    work_root = tmp_path / "work"
    source_db = source_root / "data" / "catalog.sqlite"
    source_cache = source_root / "cache"
    work_db = work_root / "data" / "catalog.sqlite"
    work_cache = work_root / "cache"
    for directory in (source_db.parent, source_cache / "repos", work_db.parent,
                      work_cache / "repos"):
        directory.mkdir(parents=True, exist_ok=True)
    pilot = tmp_path / "pilot.json"
    pilot.write_text(json.dumps({"repos": []}), encoding="utf-8")
    source_cfg_path = _write_config(
        source_root / "configs" / "wave1.yaml", db_path=source_db,
        cache_dir=source_cache, exports_dir=source_root / "exports",
        samples_dir=source_root / "samples", reports_dir=source_root / "reports",
        pilot_manifest=pilot,
    )
    source_cfg = load_config(source_cfg_path)
    repo = source_cache / "repos" / str(repo_id)
    head = _build_repo(repo)
    conn = db.connect(source_cfg)
    _insert_deferred_repo(conn, source_cfg, repo_id, "acme/deferred", head)
    conn.close()

    with sqlite3.connect(f"file:{source_db}?mode=ro", uri=True) as src, \
            sqlite3.connect(work_db) as dst:
        src.backup(dst)
    shutil.copytree(repo, work_cache / "repos" / str(repo_id))
    work_cfg_path = _write_config(
        work_root / "configs" / "wave1.yaml", db_path=work_db,
        cache_dir=work_cache, exports_dir=work_root / "exports",
        samples_dir=work_root / "samples", reports_dir=work_root / "reports",
        pilot_manifest=pilot,
    )
    manifest = tmp_path / "wave1_holdout.json"
    manifest.write_text(json.dumps({
        "manifest": "wave1_holdout", "selected_count": 1,
        "outcomes_opened": False,
        "repos": [{"id": repo_id}],
    }), encoding="utf-8")
    return {
        "source_cfg_path": source_cfg_path, "source_db": source_db,
        "source_cache": source_cache, "work_cfg_path": work_cfg_path,
        "work_db": work_db, "work_cache": work_cache, "manifest": manifest,
        "repo_id": repo_id,
    }


def _wave_config_for_guard(base_cfg, tmp_path: Path):
    import dataclasses
    from archmimicry.config import ManifestSettings
    pilot = tmp_path / "pilot.json"
    pilot.write_text(json.dumps({"repos": []}), encoding="utf-8")
    manifest = ManifestSettings(
        name="wave1", seed=20261219, holdout_fraction=0.25,
        target_agent_commits=25857, pilot_manifest=pilot,
    )
    return dataclasses.replace(base_cfg, manifest=manifest)


def test_default_sampling_still_refuses_deferred_but_explicit_open_samples(base_cfg, cfg, tmp_path):
    wave = _wave_config_for_guard(dataclasses_replace(base_cfg, cfg), tmp_path)
    conn = db.connect(wave)
    repo_id = 902
    repo = wave.paths.cache_dir / "repos" / str(repo_id)
    head = _build_repo(repo)
    _insert_deferred_repo(conn, wave, repo_id, "acme/deferred902", head)
    with pytest.raises(ValueError, match="deferred"):
        commits.sample_repo_commits(conn, wave, repo_id)
    summary = commits.sample_repo_commits(conn, wave, repo_id, open_deferred=True)
    assert summary["agent_sampled"] >= 1
    assert conn.execute(
        "SELECT COUNT(*) AS c FROM commit_samples WHERE repo_id = ?", (repo_id,)
    ).fetchone()["c"] >= 1
    # The explicit flag is one-shot: normal sampling keeps refusing even with cache present.
    with pytest.raises(ValueError, match="deferred"):
        commits.sample_repo_commits(conn, wave, repo_id)
    conn.close()


def dataclasses_replace(base_cfg, cfg_fixture):
    import dataclasses
    return dataclasses.replace(base_cfg, root=cfg_fixture.root, paths=cfg_fixture.paths)


def test_holdout_manifest_validation(tmp_path: Path):
    path = tmp_path / "holdout.json"
    path.write_text(json.dumps({
        "selected_count": 1, "outcomes_opened": False,
        "repos": [{"id": 1}],
    }), encoding="utf-8")
    ids, payload = who.load_holdout_manifest(path)
    assert ids == [1] and payload["outcomes_opened"] is False
    path.write_text(json.dumps({
        "selected_count": 2, "repos": [{"id": 1}, {"id": 1}],
    }), encoding="utf-8")
    with pytest.raises(who.HoldoutError):
        who.load_holdout_manifest(path)
    path.write_text(json.dumps({"selected_count": 2, "repos": [{"id": 1}]}), encoding="utf-8")
    with pytest.raises(who.HoldoutError):
        who.load_holdout_manifest(path)


def test_copy_workspace_guard_refuses_frozen_paths(cfg, tmp_path: Path):
    db_path = tmp_path / "catalog.sqlite"
    db_path.write_bytes(b"x")
    cache = tmp_path / "cache"
    cache.mkdir()
    import dataclasses
    work = dataclasses.replace(cfg, paths=dataclasses.replace(
        cfg.paths, catalog_db=db_path, cache_dir=cache,
    ))
    with pytest.raises(who.HoldoutError, match="catalog_db"):
        who._validate_copy_workspace(work, db_path, tmp_path / "other-cache")
    with pytest.raises(who.HoldoutError, match="cache_dir"):
        who._validate_copy_workspace(work, tmp_path / "other-db", cache)
    who._validate_copy_workspace(work, tmp_path / "other-db", tmp_path / "other-cache")


def test_open_holdout_end_to_end_writes_export_provenance_and_keeps_source(tmp_path: Path):
    ws = _deferred_workspace(tmp_path)
    source_db_before = _sha(ws["source_db"])
    source_cache_before = sorted(
        (str(p.relative_to(ws["source_cache"])), p.stat().st_size)
        for p in ws["source_cache"].rglob("*") if p.is_file()
    )
    manifest_before = _sha(ws["manifest"])
    provenance = who.open_holdout(
        ws["work_cfg_path"], ws["manifest"], ws["source_db"], ws["source_cache"],
        as_of_text="2026-12-18T17:21:27Z", workers=1,
        out_exports=tmp_path / "work" / "exports",
        provenance_path=tmp_path / "work" / "provenance" / "holdout_open.json",
        base_commit="deadbeef",
    )
    assert provenance["export"]["direct_agent_rows"] == 1
    assert provenance["errors"] == []
    assert provenance["base_commit"] == "deadbeef"
    assert provenance["as_of"] == "2026-12-18T17:21:27Z"
    assert provenance["manifest_outcomes_opened_field"] is False
    assert provenance["source_db_sha256_before"] == provenance["source_db_sha256_after"]
    assert _sha(ws["source_db"]) == source_db_before
    assert _sha(ws["manifest"]) == manifest_before
    source_cache_after = sorted(
        (str(p.relative_to(ws["source_cache"])), p.stat().st_size)
        for p in ws["source_cache"].rglob("*") if p.is_file()
    )
    assert source_cache_after == source_cache_before
    assert (tmp_path / "work" / "provenance" / "holdout_open.json").exists()
    assert (tmp_path / "work" / "provenance" / "holdout_sampling_summary.json").exists()
    accepted = list(csv.DictReader(
        (tmp_path / "work" / "exports" / "accepted_candidates.csv").open(encoding="utf-8")
    ))
    assert [int(row["id"]) for row in accepted] == [ws["repo_id"]]
    samples = list(csv.DictReader(
        (tmp_path / "work" / "exports" / "commit_samples.csv").open(encoding="utf-8")
    ))
    assert samples and samples[0]["attribution_role"] in ("direct_agent", "inferred_agent", "human_proxy")
    # Working copy got the outcome; frozen source DB stayed closed.
    with sqlite3.connect(ws["work_db"]) as conn:
        assert conn.execute("SELECT COUNT(*) FROM commit_samples").fetchone()[0] >= 1
    with sqlite3.connect(f"file:{ws['source_db']}?mode=ro", uri=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM commit_samples").fetchone()[0] == 0
