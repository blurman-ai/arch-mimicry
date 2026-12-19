from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import experiment_pilot_collect as epc  # noqa: E402


def _result(run_id: str, condition: str, *, tokens: int = 100,
            lines: int = 10, test_status: str = "passed",
            unfinished: bool = False) -> dict:
    return {
        "run": {
            "run_id": run_id, "base_id": "demo", "task_id": "t1",
            "condition_id": condition, "agent_id": "model", "repeat": 1,
            "seed": 1,
        },
        "prompt_sha256": "p", "patch_sha256": "q", "commit_sha": "c",
        "agent": {
            "mode": "real", "exit_code": 0, "duration_seconds": 2.0,
            "log_tail": "tail", "tokens": tokens, "cost_usd": 0.0,
            "tool": "opencode", "model": "opencode-go/test",
            "billing_source": "opencode-go-subscription",
            "usage": {
                "input_tokens": tokens - 20, "output_tokens": 15,
                "reasoning_tokens": 5, "cache_read_tokens": 7,
                "cache_write_tokens": 0, "steps": 2, "tool_calls": 3,
                "tool_errors": 0, "retries": 0,
            },
            "final_text": "long text should be dropped",
            "session_id": "s", "timeout": False, "quota_error": False,
            "errors": [], "exec_seconds": 2.0,
        },
        "changed_files": ["app.py"], "diff_sha256": "d",
        "outcomes": {
            "new_gross": {"swallowed_error": 0, "deep_if": 0,
                          "dep_cycle": 0, "total": 0},
            "removed": {"swallowed_error": 0, "deep_if": 0, "dep_cycle": 0},
            "touched_existing": {"swallowed_error": 0, "deep_if": 0,
                                 "dep_cycle": 0},
            "scc_grown": 0, "edge_in_existing_scc": 0,
            "added_own_lines": lines, "touched_files": ["app.py"],
        },
        "tests": {"ran": True, "status": test_status, "exit_code": 0,
                  "duration_seconds": 0.5, "log_tail": "ok"},
        "unfinished": unfinished,
        "status": "unfinished" if unfinished else "completed",
    }


def test_collect_writes_compact_runs_and_summary(tmp_path):
    work = tmp_path / "work"
    for run_id, cond, tokens in (
        ("b__t1__clean__m__r1", "clean", 100),
        ("b__t1__dirty_swallowed__m__r1", "dirty_swallowed", 200),
    ):
        run_dir = work / "runs" / run_id
        run_dir.mkdir(parents=True)
        (run_dir / "result.json").write_text(
            json.dumps(_result(run_id, cond, tokens=tokens)), encoding="utf-8")
    out = tmp_path / "out"
    summary = epc.collect(work, out, expected_count=2)
    assert summary["runs"] == 2
    assert summary["tokens"] == 300
    assert summary["tokens_detail"]["input_tokens"] == 80 + 180
    assert summary["duration_stats"]["total"] == 4.0
    assert summary["tests"]["passed"] == 2
    compact = json.loads(
        (out / "runs" / "b__t1__clean__m__r1.json").read_text(encoding="utf-8"))
    assert "final_text" not in compact["agent"]
    assert "log_tail" not in compact["agent"]
    assert compact["outcomes"]["added_own_lines"] == 10
