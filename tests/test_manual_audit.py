from __future__ import annotations

import csv
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_module():
    path = ROOT / "scripts" / "manual_audit.py"
    spec = importlib.util.spec_from_file_location("manual_audit", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


AUDIT = _load_module()


def test_attribution_sample_is_stratified_and_deterministic():
    rows = []
    for role in AUDIT.ROLES:
        for i in range(50):
            rows.append({
                "repo_id": str(i % 5),
                "committed_at": f"2026-01-{i % 28 + 1:02d}T00:00:00Z",
                "sha": f"{role}-{i:039d}",
                "attribution_role": role,
                "full_name": f"o/r{i}",
                "attribution_kind": "kind",
                "evidence_json": "[]",
                "added_own_lines": "1",
            })
    first = AUDIT.select_attribution(rows, 20261219)
    second = AUDIT.select_attribution(list(reversed(rows)), 20261219)
    assert len(first) == 120
    assert [r["sha"] for r in first] == [r["sha"] for r in second]
    for role in AUDIT.ROLES:
        assert sum(r["attribution_role"] == role for r in first) == 40
    assert len({r["sha"] for r in first}) == 120


def test_disputed_trees_pick_largest_five_vendor_and_five_nonstandard_own():
    manifest = {}
    rows = []
    for i in range(6):
        rid = f"v{i}"
        manifest[rid] = {"full_name": f"v/{i}"}
        rows.append({
            "repo_id": rid, "sha": f"{i:040d}", "path": "third_party/lib.cpp",
            "category": "vendor", "reason": "vendor_path_segment",
            "bytes": str((i + 1) * 100), "loc": "10",
        })
        rows.append({
            "repo_id": rid, "sha": f"{i:040d}", "path": "src/app.cpp",
            "category": "own", "reason": "code_extension", "bytes": "10", "loc": "5",
        })
    for i in range(6):
        rid = f"o{i}"
        manifest[rid] = {"full_name": f"o/{i}"}
        rows.append({
            "repo_id": rid, "sha": f"{i + 100:040d}", "path": "weird/module.py",
            "category": "own", "reason": "code_extension",
            "bytes": "100", "loc": str((i + 1) * 100),
        })
        rows.append({
            "repo_id": rid, "sha": f"{i + 100:040d}", "path": "src/testfile.py",
            "category": "own", "reason": "code_extension", "bytes": "100", "loc": "1",
        })
    trees = AUDIT.select_disputed_trees(rows, manifest, 20261219)
    assert len(trees) == 10
    vendor = [t for t in trees if t["selection_reason"] == "largest_vendor_generated"]
    own = [t for t in trees if t["selection_reason"] == "largest_own_nonstandard_layout"]
    assert {t["repo_id"] for t in vendor} == {"v5", "v4", "v3", "v2", "v1"}
    assert {t["repo_id"] for t in own} == {"o5", "o4", "o3", "o2", "o1"}
    assert all(t["human_label"] == "" for t in trees)


def test_wilson_interval():
    assert AUDIT.wilson(0, 0) is None
    low, high = AUDIT.wilson(5, 10)
    assert low < 0.5 < high
    assert low == pytest.approx(0.2366, abs=0.002)
    assert high == pytest.approx(0.7634, abs=0.002)
    low0, high0 = AUDIT.wilson(0, 10)
    assert low0 == 0.0 and high0 > 0.25


def test_metrics_keeps_human_zero_and_scores_only_filled(tmp_path, capsys):
    path = tmp_path / "owncode_files.csv"
    rows = [{
        "annotation_id": "ownf-001", "stratum": "random_file", "seed": "1",
        "repo_id": "1", "full_name": "a/b", "sha": "0" * 40, "path": "src/a.py",
        "category": "own", "reason": "code_extension", "bytes": "1", "loc": "1",
        "model_label": "own", "model_score": "0.9", "human_label": "", "comment": "",
    }]
    AUDIT.write_sheet(path, AUDIT.FILE_COLUMNS, rows)
    AUDIT.metrics(SimpleNamespace(dir=str(tmp_path)))
    out = capsys.readouterr().out
    assert "human labeled 0" in out
    assert "human labeled total: 0" in out
    assert "n=0" in out

    rows[0]["human_label"] = "own"
    AUDIT.write_sheet(path, AUDIT.FILE_COLUMNS, rows)
    AUDIT.metrics(SimpleNamespace(dir=str(tmp_path)))
    out = capsys.readouterr().out
    assert "human labeled 1" in out
    assert "1/1 = 1.000" in out
    rows[0]["human_label"] = "bogus"
    AUDIT.write_sheet(path, AUDIT.FILE_COLUMNS, rows)
    with pytest.raises(ValueError):
        AUDIT.metrics(SimpleNamespace(dir=str(tmp_path)))


def test_new_occurrences_sampler_is_reproducible(tmp_path):
    discrep = tmp_path / "disc.csv"
    occ = tmp_path / "occ.csv"
    columns = ["repo_id", "full_name", "sha", "path", "kind", "old_count", "new_count",
               "fingerprint", "evidence"]
    with discrep.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns)
        w.writeheader()
        for i in range(20):
            w.writerow({"repo_id": "1", "full_name": "a/b", "sha": f"{i:040d}",
                        "path": f"src/d{i}.py", "kind": "swallowed_error",
                        "old_count": "1", "new_count": "0", "fingerprint": "f", "evidence": ""})
    with occ.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns)
        w.writeheader()
        for i in range(35):
            w.writerow({"repo_id": "1", "full_name": "a/b", "sha": f"{i + 100:040d}",
                        "path": f"src/n{i}.py", "kind": "deep_if",
                        "old_count": "0", "new_count": "1", "fingerprint": str(i), "evidence": ""})
    out1 = tmp_path / "out1.csv"
    out2 = tmp_path / "out2.csv"
    args = SimpleNamespace(discrepancies_csv=str(discrep), occurrences_csv=str(occ),
                           seed=20261219, out=str(out1), force=False)
    AUDIT.new_occurrences(args)
    args.out = str(out2)
    AUDIT.new_occurrences(args)
    a = out1.read_text(encoding="utf-8")
    b = out2.read_text(encoding="utf-8")
    assert a == b
    rows = list(csv.DictReader(out1.open(encoding="utf-8")))
    assert len(rows) == 50
    assert sum(r["sheet"] == "discrepancy" for r in rows) == 20
    assert sum(r["sheet"] == "new_occurrence" for r in rows) == 30
    assert all(r["human_label"] == "" for r in rows)
