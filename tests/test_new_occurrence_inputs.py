from __future__ import annotations

import csv
import importlib.util
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load_module(name: str):
    sys.path.insert(0, str(SCRIPTS))
    path = SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


NOI = _load_module("new_occurrence_inputs")
MANUAL = _load_module("manual_audit")


def _occ(path: str, block_line: int, line: int, fp: str, detail: str = "d") -> SimpleNamespace:
    return SimpleNamespace(
        path=path, block_line=block_line, block_end_line=block_line + 2,
        line=line, end_line=line + 1, detail=detail, fingerprint=fp,
        size=10, language="python",
    )


def test_focus_kind_and_representative_mode_use_label_and_removed_counts():
    row = {
        "removed_deep_if": "4", "removed_swallowed": "0",
        "new_deep_if": "0", "new_gross_deep_if": "0",
    }
    assert NOI.focus_kind("устранённое вхождение", row) == "deep_if"
    assert NOI.focus_kind("swallowed_error: new_gross больше старого счёта", row) == "swallowed_error"
    assert NOI.focus_kind("dep_cycle: новая или выросшая компонента", row) == "dep_cycle"
    assert NOI.representative_mode("deep_if: старый счёт не подкреплён new_gross, задето старое") == "old_counter_hit"
    assert NOI.representative_mode("swallowed_error: new_gross больше старого счёта") == "new_gross"
    assert NOI.representative_mode("устранённое вхождение") == "removed"


def test_pick_representative_prefers_deterministic_target_mode():
    new_occ_b = _occ("b.py", 20, 21, "fp-b")
    new_occ_a = _occ("a.py", 10, 11, "fp-a")
    parent_removed = _occ("old.py", 5, 5, "fp-old")
    hit = _occ("hit.py", 30, 32, "fp-hit")
    mode, occ = NOI.pick_representative(
        "new_gross", "deep_if", [new_occ_b, new_occ_a], [], {}, {}, [],
    )
    assert (mode, occ.path) == ("new_gross", "a.py")
    mode, occ = NOI.pick_representative(
        "removed", "deep_if", [new_occ_a], [parent_removed],
        Counter({"fp-old": 1}), Counter(), [],
    )
    assert (mode, occ.path) == ("removed", "old.py")
    mode, occ = NOI.pick_representative(
        "old_counter_hit", "deep_if", [], [], Counter(), Counter(), [hit],
    )
    assert (mode, occ.fingerprint) == ("old_counter_hit", "fp-hit")
    with pytest.raises(SystemExit):
        NOI.pick_representative("old_counter_hit", "deep_if", [], [], Counter(), Counter(), [])


def test_cycle_components_and_edges_find_new_and_existing_scc():
    pre_cycles = [["a.py", "b.py"]]
    post_cycles = [["a.py", "b.py"], ["c.py", "d.py"]]
    new_components, grown = NOI.cycle_components(pre_cycles, post_cycles)
    assert new_components == [["c.py", "d.py"]]
    assert grown == []
    new_edges = NOI.new_internal_edges(
        {"a.py": {"b.py"}}, pre_cycles,
        {"a.py": {"b.py"}, "b.py": {"a.py"}}, post_cycles,
    )
    assert new_edges == [("b.py", "a.py", ["a.py", "b.py"])]


def test_verify_canonical_checks_column_mapping_and_detects_mismatch(tmp_path):
    rows = [{
        "repo_id": "1", "sha": "a" * 40, "attribution_role": "direct_agent",
        "new_gross_swallowed": "2", "new_gross_deep_if": "3", "scc_new": "1",
        "removed_swallowed": "1", "removed_deep_if": "0",
        "touched_existing_swallowed": "1", "touched_existing_deep_if": "2",
        "scc_grown": "0", "edge_in_existing_scc": "0",
    }, {
        "repo_id": "1", "sha": "b" * 40, "attribution_role": "human_proxy",
        "new_gross_swallowed": "99", "new_gross_deep_if": "99", "scc_new": "99",
        "removed_swallowed": "99", "removed_deep_if": "99",
        "touched_existing_swallowed": "99", "touched_existing_deep_if": "99",
        "scc_grown": "99", "edge_in_existing_scc": "99",
    }]
    canonical = tmp_path / "canonical.csv"
    columns = [
        "repo_id", "sha", "new_gross_swallowed_error", "new_gross_deep_if",
        "new_gross_dep_cycle", "removed_swallowed_error", "removed_deep_if",
        "touched_existing_swallowed_error", "touched_existing_deep_if",
        "scc_grown", "edge_in_existing_scc",
    ]
    with canonical.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        writer.writerow({
            "repo_id": "1", "sha": "a" * 40, "new_gross_swallowed_error": "2",
            "new_gross_deep_if": "3", "new_gross_dep_cycle": "1",
            "removed_swallowed_error": "1", "removed_deep_if": "0",
            "touched_existing_swallowed_error": "1", "touched_existing_deep_if": "2",
            "scc_grown": "0", "edge_in_existing_scc": "0",
        })
    info = NOI.verify_canonical(rows, canonical)
    assert info["pilot_direct_agent_rows_checked"] == 1
    assert info["canonical_totals"]["new_gross_swallowed_error"] == 2

    with canonical.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        writer.writerow({
            "repo_id": "1", "sha": "a" * 40, "new_gross_swallowed_error": "7",
            "new_gross_deep_if": "3", "new_gross_dep_cycle": "1",
            "removed_swallowed_error": "1", "removed_deep_if": "0",
            "touched_existing_swallowed_error": "1", "touched_existing_deep_if": "2",
            "scc_grown": "0", "edge_in_existing_scc": "0",
        })
    with pytest.raises(SystemExit):
        NOI.verify_canonical(rows, canonical)


def test_manual_audit_new_occurrence_source_report_and_model_answer():
    base = {
        "repo_id": "1", "full_name": "a/b", "sha": "a" * 40, "path": "src/a.py",
        "kind": "deep_if", "old_count": "0", "new_count": "1", "fingerprint": "f",
        "evidence": "e", "source_report": "reports/mimicry/counter_v2_2026-12-19.md",
    }
    out = MANUAL._occ_row(base, "new_occurrence", 1, 20261219, "fallback.csv")
    assert out["source_report"] == "reports/mimicry/counter_v2_2026-12-19.md"
    fallback = MANUAL._occ_row(
        {key: value for key, value in base.items() if key != "source_report"},
        "new_occurrence", 2, 20261219, "fallback.csv",
    )
    assert fallback["source_report"] == "fallback.csv"

    record = MANUAL._answer_record("k", "new_occurrence", "jev-1.16", {
        "answers": {"novelty": {"choice": "new", "probabilities": {"new": 0.8}}},
    })
    row = {"model_label": "", "model_score": ""}
    MANUAL._apply_answer(row, "new_occurrence", record)
    assert row == {"model_label": "new", "model_score": "0.8000"}
