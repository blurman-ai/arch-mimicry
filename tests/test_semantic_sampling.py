from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from archmimicry.semantic import calibration as calibration_mod
from archmimicry.semantic import sampling as sampling_mod
from archmimicry.semantic.config import load_semantic_config

ROOT = Path(__file__).resolve().parents[1]


def _row(repo_id: int, sha: str, **overrides) -> dict[str, str]:
    row = {
        "repo_id": str(repo_id), "full_name": f"acme/r{repo_id}", "sha": sha,
        "committed_at": "2026-12-19T00:00:00Z", "lang_group": "python",
        "attribution_role": "direct_agent", "added_own_lines": "10",
        "files_touched": "1", "touched_loc": "100",
        "new_gross_swallowed_error": "0", "new_gross_deep_if": "0",
        "new_gross_dep_cycle": "0", "removed_swallowed_error": "0",
        "removed_deep_if": "0", "touched_existing_swallowed_error": "0",
        "touched_existing_deep_if": "0", "scc_grown": "0",
        "edge_in_existing_scc": "0", "density_swallowed_error": "1.0",
        "density_deep_if": "2.0", "density_dep_cycle": "0.0",
    }
    row.update({key: str(value) for key, value in overrides.items()})
    return row


def test_stratum_priority_and_zero_touched_excluded():
    assert sampling_mod.stratum_for_row(_row(1, "a" * 40, touched_loc=0)) is None
    assert sampling_mod.stratum_for_row(_row(1, "a" * 40, new_gross_swallowed_error=1,
                                             new_gross_deep_if=2)) == "new_swallowed"
    assert sampling_mod.stratum_for_row(_row(1, "a" * 40, new_gross_deep_if=2,
                                             removed_swallowed_error=1)) == "new_deep_if"
    assert sampling_mod.stratum_for_row(_row(1, "a" * 40, removed_deep_if=1,
                                             touched_existing_deep_if=2)) == "removed"
    assert sampling_mod.stratum_for_row(_row(1, "a" * 40, touched_existing_swallowed_error=1,
                                             scc_grown=1)) == "touched_existing_only"
    assert sampling_mod.stratum_for_row(_row(1, "a" * 40, new_gross_dep_cycle=1)) == "cycle"
    assert sampling_mod.stratum_for_row(_row(1, "a" * 40)) == "control"


def test_select_subsample_is_deterministic_and_respects_seed_roles_and_holdout():
    rows = []
    for repo_id in range(1, 5):
        rows.append(_row(repo_id, f"{repo_id:040x}", new_gross_swallowed_error=1))
        rows.append(_row(repo_id, f"{repo_id:039x}1", new_gross_deep_if=1))
        rows.append(_row(repo_id, f"{repo_id:039x}2", removed_deep_if=1))
        rows.append(_row(repo_id, f"{repo_id:039x}3",
                         touched_existing_swallowed_error=1))
        rows.append(_row(repo_id, f"{repo_id:039x}4", scc_grown=1))
        rows.append(_row(repo_id, f"{repo_id:039x}5"))
    rows.append(_row(5, "f" * 40, attribution_role="inferred_agent",
                     new_gross_swallowed_error=1))
    rows.append(_row(5, "e" * 40, touched_loc=0, new_gross_swallowed_error=1))
    strata = ("new_swallowed", "new_deep_if", "removed",
              "touched_existing_only", "cycle", "control")
    main = {1, 2, 3, 4, 5}
    first = sampling_mod.select_subsample(
        rows, seed=20261219, per_stratum=2, strata=strata,
        main_repo_ids=main, holdout_repo_ids=set(),
    )
    second = sampling_mod.select_subsample(
        list(reversed(rows)), seed=20261219, per_stratum=2, strata=strata,
        main_repo_ids=main, holdout_repo_ids=set(),
    )
    assert [(r["annotation_id"], r["repo_id"], r["sha"], r["stratum"]) for r in first] == [
        (r["annotation_id"], r["repo_id"], r["sha"], r["stratum"]) for r in second
    ]
    assert len(first) == 12
    assert len({r["sha"] for r in first}) == 12
    assert all(r["attribution_role"] == "direct_agent" for r in first)
    assert all(r["sha"] not in {"e" * 40, "f" * 40} for r in first)
    counts = {}
    for row in first:
        counts[row["stratum"]] = counts.get(row["stratum"], 0) + 1
    assert counts == {stratum: 2 for stratum in strata}
    other = sampling_mod.select_subsample(
        rows, seed=7, per_stratum=2, strata=strata,
        main_repo_ids=main, holdout_repo_ids=set(),
    )
    assert [r["sha"] for r in other] != [r["sha"] for r in first]
    with pytest.raises(sampling_mod.SamplingError, match="holdout"):
        sampling_mod.select_subsample(
            rows, seed=1, per_stratum=1, strata=strata,
            main_repo_ids=main, holdout_repo_ids={1},
        )
    with pytest.raises(sampling_mod.SamplingError, match="not in the wave-1 main"):
        sampling_mod.select_subsample(
            rows, seed=1, per_stratum=1, strata=strata,
            main_repo_ids={1, 2}, holdout_repo_ids=set(),
        )
    with pytest.raises(sampling_mod.SamplingError, match="need 5"):
        sampling_mod.select_subsample(
            rows, seed=1, per_stratum=5, strata=strata,
            main_repo_ids=main, holdout_repo_ids=set(),
        )


def _manifest_and_contexts(tmp_path: Path):
    cfg = load_semantic_config(ROOT / "configs" / "semantic.yaml")
    from archmimicry.semantic import context as context_mod
    from archmimicry.semantic.contract import canonical_json

    blocks = [{
        "block_id": "diff:src/a.py", "type": "diff", "path": "src/a.py",
        "line_start": 1, "line_end": 2,
        "content": "1: def f():\n2:     return 1\n",
    }]
    total = sum(len(b["content"]) for b in blocks)
    doc = {
        "context_version": context_mod.CONTEXT_VERSION,
        "parent_sha": "b" * 40,
        "blocks": blocks,
        "exclusions": [],
        "truncations": [],
        "total_chars": total,
        "estimated_tokens": context_mod.estimate_tokens(total, 4),
        "token_estimate_method": context_mod.token_estimate_method(4),
        "context_hash": context_mod.compute_context_hash(blocks),
    }
    manifest_row = {
        "annotation_id": "S001", "stratum": "new_swallowed",
        "selection_hash": "h" * 64, "repo_id": 1, "full_name": "acme/demo",
        "sha": "a" * 40, "parent_sha": "b" * 40,
        "committed_at": "2026-12-19T00:00:00Z", "lang_group": "python",
        "attribution_role": "direct_agent", "added_own_lines": 4,
        "files_touched": 1, "touched_loc": 10,
        "new_gross_swallowed_error": 1, "new_gross_deep_if": 0,
        "new_gross_dep_cycle": 0, "removed_swallowed_error": 0,
        "removed_deep_if": 0, "touched_existing_swallowed_error": 0,
        "touched_existing_deep_if": 0, "scc_grown": 0,
        "edge_in_existing_scc": 0, "context_hash": doc["context_hash"],
        "context_chars": doc["total_chars"],
        "context_estimated_tokens": doc["estimated_tokens"],
    }
    manifest = {
        "manifest": "semantic_calibration",
        "selection_version": cfg.subsample.version,
        "seed": cfg.subsample.seed,
        "rule": "test rule",
        "per_stratum": 1,
        "strata": ["new_swallowed"],
        "strata_counts": {"new_swallowed": 1},
        "lang_counts": {"python": 1},
        "rows": [manifest_row],
        "sources": {
            "canonical_export": "x", "canonical_sha256": "0" * 64,
            "canonical_rows_total": 1,
            "wave1_manifest": "m", "wave1_manifest_sha256": "1" * 64,
            "wave1_main_repo_count": 1,
            "wave1_holdout_manifest": "h", "wave1_holdout_sha256": "2" * 64,
            "wave1_holdout_repo_count": 0, "wave1_holdout_rows_used": 0,
            "pilot_artifacts_modified": False,
        },
        "human_labeled": 0,
        "sheet": "calibration_sheet.csv",
        "contexts_file": "contexts.jsonl",
    }
    entries = [{
        "annotation_id": "S001", "repo_id": 1, "full_name": "acme/demo",
        "sha": "a" * 40, "attribution_role": "direct_agent", "context": doc,
    }]
    return cfg, manifest, entries


def test_sheet_rows_have_empty_human_labels_and_guard_existing(tmp_path: Path):
    cfg, manifest, _ = _manifest_and_contexts(tmp_path)
    rows = sampling_mod.build_sheet_rows(manifest, source_canonical_sha256="0" * 64)
    assert len(rows) == 4
    assert {row["claim"] for row in rows} == set(sampling_mod.CALIBRATION_CLAIMS)
    assert all(row["human_label"] == "" and row["human_comment"] == "" for row in rows)
    assert "model_label" not in sampling_mod.SHEET_COLUMNS
    assert "model_score" not in sampling_mod.SHEET_COLUMNS
    path = tmp_path / "sheet.csv"
    sampling_mod.write_sheet(path, rows)
    sampling_mod.guard_existing_sheet(path, force=False)
    rows[0]["human_label"] = "yes"
    sampling_mod.write_sheet(path, rows)
    with pytest.raises(sampling_mod.SamplingError, match="refusing to overwrite"):
        sampling_mod.guard_existing_sheet(path, force=False)
    sampling_mod.guard_existing_sheet(path, force=True)


def test_calibration_comparison_excludes_uncertain_and_no_decision():
    claims = sampling_mod.CALIBRATION_CLAIMS
    sheet_rows = []
    for annotation, claim, label in (
        ("A", "created_debt", "yes"),
        ("B", "created_debt", "no"),
        ("C", "created_debt", "uncertain"),
        ("D", "created_debt", "yes"),
        ("E", "created_debt", ""),
        ("A", "removed_debt", "yes"),
    ):
        sheet_rows.append({
            "annotation_id": annotation, "claim": claim,
            "allowed_values": "|".join(claims[claim]),
            "human_label": label, "human_comment": "",
        })
    answers = {
        "A": {"state": "success", "claims": {
            "created_debt": {"value": "yes"}, "removed_debt": {"value": "uncertain"},
        }, "refusal_reason": None},
        "B": {"state": "success", "claims": {
            "created_debt": {"value": "uncertain"}, "removed_debt": {"value": "no"},
        }, "refusal_reason": None},
        "C": {"state": "success", "claims": {
            "created_debt": {"value": "yes"}, "removed_debt": {"value": "no"},
        }, "refusal_reason": None},
        "D": {"state": "refused", "claims": None, "refusal_reason": "ambiguous_change"},
        "E": {"state": "success", "claims": {
            "created_debt": {"value": "no"}, "removed_debt": {"value": "no"},
        }, "refusal_reason": None},
    }
    result = calibration_mod.compare_claims(sheet_rows, answers)
    created = result["claims"]["created_debt"]
    assert created["human_empty"] == 1
    assert created["human_uncertain"] == 1
    assert created["both_decided"] == 1
    assert created["matches"] == 1
    assert created["agreement"] == 1.0
    assert created["model_no_decision"] == 1
    assert created["model_uncertain"] == 1
    assert result["claims"]["removed_debt"]["model_uncertain"] == 1
    assert result["claims"]["removed_debt"]["agreement"] is None
    assert result["totals"]["human_labeled"] == 5

    empty = calibration_mod.compare_claims(
        [{**row, "human_label": ""} for row in sheet_rows], answers,
    )
    assert empty["totals"]["human_labeled"] == 0
    assert empty["totals"]["agreement"] is None
    bad = [dict(sheet_rows[0], human_label="maybe")]
    with pytest.raises(calibration_mod.CalibrationError, match="unknown human_label"):
        calibration_mod.compare_claims(bad, answers)


def test_read_wave1_ids_checks_partitions(tmp_path: Path):
    manifest = tmp_path / "wave1.json"
    holdout = tmp_path / "holdout.json"
    manifest.write_text(json.dumps({"repos": [
        {"id": 1, "partition": "main"}, {"id": 2, "partition": "main"},
    ]}), encoding="utf-8")
    holdout.write_text(json.dumps({"repos": [{"id": 3, "partition": "deferred"}]}),
                       encoding="utf-8")
    main, deferred, sha_m, sha_h = sampling_mod.read_wave1_ids(manifest, holdout)
    assert main == {1, 2} and deferred == {3}
    assert len(sha_m) == len(sha_h) == 64
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"repos": [{"id": 1, "partition": "deferred"}]}),
                   encoding="utf-8")
    with pytest.raises(sampling_mod.SamplingError, match="not main"):
        sampling_mod.read_wave1_ids(bad, holdout)


def test_write_freeze_artifacts_is_deterministic_and_keeps_labels_empty(tmp_path: Path):
    import dataclasses
    from archmimicry.semantic import context as context_mod
    from archmimicry.semantic.config import load_semantic_config

    base_cfg = load_semantic_config(ROOT / "configs" / "semantic.yaml")
    cfg = dataclasses.replace(
        base_cfg,
        subsample=dataclasses.replace(
            base_cfg.subsample, version="test-freeze-v1", seed=11, per_stratum=1,
            strata=("new_swallowed", "control"),
        ),
    )
    canonical = tmp_path / "canonical.csv"
    columns = list(sampling_mod.STRATUM_COLUMNS)
    with canonical.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerow(_row(1, "a" * 40, new_gross_swallowed_error=1))
        writer.writerow(_row(2, "b" * 40))
    manifest_path = tmp_path / "wave1.json"
    holdout_path = tmp_path / "holdout.json"
    manifest_path.write_text(json.dumps({"repos": [
        {"id": 1, "partition": "main"}, {"id": 2, "partition": "main"},
    ]}), encoding="utf-8")
    holdout_path.write_text(json.dumps({"repos": []}), encoding="utf-8")

    def context_builder(row: dict[str, str]) -> dict:
        text = f"1: # {row['sha']}\n"
        blocks = [{
            "block_id": "diff:src/a.py", "type": "diff", "path": "src/a.py",
            "line_start": 1, "line_end": 1, "content": text,
        }]
        total = len(text)
        return {
            "context_version": context_mod.CONTEXT_VERSION,
            "parent_sha": "p" * 40,
            "blocks": blocks, "exclusions": [], "truncations": [],
            "total_chars": total,
            "estimated_tokens": context_mod.estimate_tokens(total, 4),
            "token_estimate_method": context_mod.token_estimate_method(4),
            "context_hash": context_mod.compute_context_hash(blocks),
        }

    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    first = sampling_mod.write_freeze_artifacts(
        out_dir=first_dir, cfg=cfg, canonical_path=canonical,
        wave1_manifest_path=manifest_path, wave1_holdout_path=holdout_path,
        context_builder=context_builder,
    )
    second = sampling_mod.write_freeze_artifacts(
        out_dir=second_dir, cfg=cfg, canonical_path=canonical,
        wave1_manifest_path=manifest_path, wave1_holdout_path=holdout_path,
        context_builder=context_builder,
    )
    assert first == second
    assert first["selection_version"] == "test-freeze-v1"
    assert first["seed"] == 11
    assert len(first["rows"]) == 2
    assert first["sources"]["canonical_rows_total"] == 2
    for name in ("subsample_manifest.json", "contexts.jsonl", "calibration_sheet.csv"):
        assert (first_dir / name).read_bytes() == (second_dir / name).read_bytes()
    loaded = sampling_mod.load_manifest(first_dir / "subsample_manifest.json")
    assert len(sampling_mod.load_contexts_jsonl(first_dir / "contexts.jsonl")) == 2
    sheet_rows = list(csv.DictReader(
        (first_dir / "calibration_sheet.csv").open(encoding="utf-8", newline="")
    ))
    assert len(sheet_rows) == 8
    assert all(row["human_label"] == "" and row["human_comment"] == "" for row in sheet_rows)
    assert loaded["human_labeled"] == 0
