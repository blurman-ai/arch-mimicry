from __future__ import annotations

from pathlib import Path

from archmimicry.semantic import runner as runner_mod
from archmimicry.semantic import sampling as sampling_mod
from archmimicry.semantic.cache import connect_cache
from archmimicry.semantic.config import load_semantic_config

ROOT = Path(__file__).resolve().parents[1]


def _write_artifacts(tmp_path: Path):
    from archmimicry.semantic import context as context_mod

    cfg = load_semantic_config(ROOT / "configs" / "semantic.yaml")
    blocks = [{
        "block_id": "diff:src/a.py", "type": "diff", "path": "src/a.py",
        "line_start": 1, "line_end": 2,
        "content": "1: def f():\n2:     return 1\n",
    }]
    total = sum(len(block["content"]) for block in blocks)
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
    manifest = {
        "manifest": "semantic_calibration",
        "selection_version": cfg.subsample.version,
        "seed": cfg.subsample.seed,
        "rule": "test rule",
        "per_stratum": 1,
        "strata": ["new_swallowed"],
        "strata_counts": {"new_swallowed": 1},
        "lang_counts": {"python": 1},
        "rows": [{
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
        }],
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
    manifest_path = tmp_path / "subsample_manifest.json"
    contexts_path = tmp_path / "contexts.jsonl"
    sampling_mod.write_manifest(manifest_path, manifest)
    sampling_mod.write_contexts_jsonl(contexts_path, entries)
    sheet_rows = sampling_mod.build_sheet_rows(manifest, source_canonical_sha256="0" * 64)
    sampling_mod.write_sheet(tmp_path / "calibration_sheet.csv", sheet_rows)
    return cfg, manifest, manifest_path, contexts_path


def test_dry_run_two_passes_and_report_first_line(tmp_path: Path):
    cfg, manifest, manifest_path, contexts_path = _write_artifacts(tmp_path)
    summary = runner_mod.run_dry_run(
        cfg,
        manifest_path=manifest_path,
        contexts_path=contexts_path,
        cache_db=tmp_path / "run" / "cache.sqlite",
        log_file=tmp_path / "run" / "calls.jsonl",
        passes=2,
    )
    first, second = summary["passes"]
    assert first["client_calls"] == 1 and first["cache_hits"] == 0
    assert first["states"] == {"success": 1}
    assert second["client_calls"] == 0 and second["cache_hits"] == 1
    assert second["states"] == {"success": 1}
    assert summary["client_kind"] == "fake"
    assert summary["estimate"]["calls_expected"] == 1
    assert summary["estimate"]["price_input_micros_per_mtok"] is None
    assert summary["estimate"]["cost_mark"] == "price_not_configured"
    assert summary["estimate"]["input_tokens_est_total"] > 0
    assert first["cost"]["known_total_micros"] == 0
    assert "fake_zero" in first["cost"]["sources"]

    log_lines = (tmp_path / "run" / "calls.jsonl").read_text(encoding="utf-8").splitlines()
    assert log_lines and all("prompt" not in line for line in log_lines)
    conn = connect_cache(tmp_path / "run" / "cache.sqlite")
    try:
        calls = conn.execute("SELECT COUNT(*) AS c FROM semantic_calls").fetchone()["c"]
        attempts = conn.execute("SELECT COUNT(*) AS c FROM semantic_call_attempts").fetchone()["c"]
    finally:
        conn.close()
    assert calls == 1 and attempts == 1

    from archmimicry.semantic.calibration import read_sheet
    sheet_rows = read_sheet(tmp_path / "calibration_sheet.csv")
    assert len(sheet_rows) == 4
    assert all(row["human_label"] == "" for row in sheet_rows)
    text = runner_mod.render_report(
        cfg=cfg, manifest=manifest,
        contexts=sampling_mod.load_contexts_jsonl(contexts_path),
        sheet_rows=sheet_rows, summary=summary, calibration=None,
    )
    assert text.splitlines()[0].startswith("**Калибровка ждёт ручной разметки")
    assert "0 из 4" in text.splitlines()[0]
    assert "price_not_configured" in text or "не придумывается" in text
    assert "24" not in text.splitlines()[0]
