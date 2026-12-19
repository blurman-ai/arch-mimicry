from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from archmimicry import budget, db, status


def _relative_cfg(cfg, *, limit: int = 20 * 1024 ** 3):
    paths = dataclasses.replace(
        cfg.paths,
        catalog_db=Path("data/catalog/catalog.sqlite"),
        cache_dir=Path("data/cache"),
        exports_dir=Path("data/catalog/exports"),
        samples_dir=Path("data/samples"),
        reports_dir=Path("reports"),
    )
    return dataclasses.replace(
        cfg, paths=paths,
        limits=dataclasses.replace(cfg.limits, disk_budget_bytes=limit),
    )


def _write(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def test_disk_status_counts_all_corpora_with_breakdown(cfg, capsys):
    cfg = _relative_cfg(cfg)
    root = cfg.root
    _write(root / "data" / "cache" / "repos" / "1" / "blob", 100)
    _write(root / "data" / "corpora" / "wave1" / "data" / "cache" / "repos" / "2" / "blob", 200)
    _write(root / "tmp" / "wave1_012" / "file", 300)
    _write(root / "tmp" / "wave3_020" / "file", 400)
    _write(root / "tmp" / "not_wave" / "file", 500)
    conn = db.connect(cfg)
    state = budget.disk_status(cfg, conn)
    breakdown = {item["name"]: item["bytes"] for item in state["breakdown"]}
    assert breakdown == {
        "data/cache": 100,
        "data/corpora/wave1": 200,
        "tmp/wave1_012": 300,
        "tmp/wave3_020": 400,
    }
    assert state["used_bytes"] == 1000
    assert budget.used_bytes(cfg) == 1000
    full = status.collect_status(conn, cfg)
    assert full["disk"]["used_bytes"] == 1000
    status.print_status(full)
    out = capsys.readouterr().out
    assert "corpus" in out and "data/corpora/wave1" in out and "tmp/wave1_012" in out
    conn.close()


def test_budget_refuses_clone_when_other_corpora_push_over_limit(cfg):
    cfg = _relative_cfg(cfg, limit=250)
    root = cfg.root
    _write(root / "data" / "cache" / "repos" / "1" / "blob", 100)
    _write(root / "data" / "corpora" / "wave1" / "file", 100)
    _write(root / "tmp" / "wave9" / "file", 100)
    assert budget.used_bytes(cfg) == 300
    with pytest.raises(budget.BudgetExceeded) as excinfo:
        budget.check_budget(cfg, 0)
    assert excinfo.value.used == 300
    key = budget.reservation_key(cfg, 2)
    with pytest.raises(budget.BudgetExceeded):
        budget.reserve_budget(cfg, key, 1)
    room = _relative_cfg(cfg, limit=400)
    budget.reserve_budget(room, key, 99)
    assert budget.reserved_bytes(room) == 99
    with pytest.raises(budget.BudgetExceeded):
        budget.reserve_budget(room, budget.reservation_key(room, 3), 2)
    budget.release_reservation(key)


def test_alternate_cache_still_counts_default_data_cache(cfg):
    paths = dataclasses.replace(cfg.paths, cache_dir=Path("tmp/wave4_021/cache"))
    cfg = dataclasses.replace(cfg, paths=paths)
    _write(cfg.root / "data" / "cache" / "repos" / "1" / "blob", 100)
    _write(cfg.root / "tmp" / "wave4_021" / "cache" / "repos" / "2" / "blob", 200)
    breakdown = {name: path for name, path in budget.corpus_paths(cfg)}
    assert set(breakdown) == {"data/cache", "tmp/wave4_021"}
    assert budget.used_bytes(cfg) == 300


def test_nested_cache_under_corpus_is_counted_once(cfg):
    paths = dataclasses.replace(
        cfg.paths, cache_dir=Path("data/corpora/wave1/data/cache"),
    )
    cfg = dataclasses.replace(cfg, paths=paths)
    _write(cfg.root / "data" / "corpora" / "wave1" / "data" / "cache" / "blob", 123)
    entries = budget.corpus_paths(cfg)
    assert len(entries) == 1
    assert entries[0][0] == "data/corpora/wave1"
    assert budget.used_bytes(cfg) == 123
