#!/usr/bin/env python3
"""Collect compact result JSON files and summary for the #011 pilot.

Reads result.json files from a runner work directory, copies a compact form of
each run into <out-dir>/runs/<run_id>.json and writes <out-dir>/summary.json
with token, duration, test and outcome aggregates.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import experiment_runner as er  # noqa: E402

USAGE_FIELDS = (
    "input_tokens", "output_tokens", "reasoning_tokens",
    "cache_read_tokens", "cache_write_tokens",
    "steps", "tool_calls", "tool_errors", "retries",
)


def compact_result(result: dict[str, Any]) -> dict[str, Any]:
    agent = result.get("agent") or {}
    keep_agent = (
        "mode", "exit_code", "duration_seconds", "tokens", "cost_usd",
        "tool", "model", "billing_source", "image", "usage", "session_id",
        "timeout", "quota_error", "errors", "exec_seconds",
    )
    tests = result.get("tests") or {}
    return {
        "run": result["run"],
        "prompt_sha256": result.get("prompt_sha256"),
        "patch_sha256": result.get("patch_sha256"),
        "commit_sha": result.get("commit_sha"),
        "agent": {key: agent[key] for key in keep_agent if key in agent},
        "changed_files": result.get("changed_files", []),
        "diff_sha256": result.get("diff_sha256"),
        "outcomes": result.get("outcomes"),
        "tests": {key: tests[key] for key in
                  ("ran", "status", "exit_code", "duration_seconds", "log_tail")
                  if key in tests},
        "unfinished": bool(result.get("unfinished")),
        "status": result.get("status"),
    }


def _stats(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"total": 0.0, "mean": None, "median": None, "min": None, "max": None}
    return {
        "total": round(sum(values), 3),
        "mean": round(sum(values) / len(values), 3),
        "median": round(statistics.median(values), 3),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
    }


def build_summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    summary = er.summarize_results(results)
    usage = {field: 0 for field in USAGE_FIELDS}
    for result in results:
        fields = ((result.get("agent") or {}).get("usage") or {})
        for field in USAGE_FIELDS:
            usage[field] += int(fields.get(field) or 0)
    durations = [float((item.get("agent") or {}).get("duration_seconds") or 0.0)
                 for item in results]
    lines = [int(item["outcomes"]["added_own_lines"]) for item in results]
    test_counts = {"passed": 0, "failed": 0, "timeout": 0, "not_run": 0}
    for result in results:
        tests = result.get("tests") or {}
        status = tests.get("status") if tests.get("ran") else "not_run"
        test_counts[status if status in test_counts else "not_run"] += 1
    summary.update({
        "tokens_detail": usage,
        "duration_stats": _stats(durations),
        "added_own_lines_stats": {key: round(value, 3) if value is not None else None
                                  for key, value in _stats(lines).items()},
        "tests": test_counts,
        "quota_errors": sum(1 for item in results
                            if (item.get("agent") or {}).get("quota_error")),
        "timeouts": sum(1 for item in results
                        if (item.get("agent") or {}).get("timeout")),
        "agent_nonzero_exits": sum(1 for item in results
                                   if int((item.get("agent") or {}).get("exit_code") or 0) != 0),
        "unfinished_run_ids": sorted(
            item["run"]["run_id"] for item in results if item.get("unfinished")
        ),
    })
    return summary


def collect(work_dir: Path, out_dir: Path, expected_count: int | None = None) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for path in sorted(work_dir.glob("runs/*/result.json")):
        results.append(json.loads(path.read_text(encoding="utf-8")))
    results.sort(key=lambda item: item["run"]["run_id"])
    ids = [item["run"]["run_id"] for item in results]
    if len(set(ids)) != len(ids):
        raise er.RunnerError("duplicate run_id in work directory results")
    if expected_count is not None and len(results) != expected_count:
        raise er.RunnerError(
            f"expected {expected_count} results, found {len(results)} in {work_dir}"
        )
    compact = [compact_result(item) for item in results]
    runs_dir = out_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    for item in compact:
        path = runs_dir / f"{item['run']['run_id']}.json"
        path.write_text(json.dumps(item, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    summary = build_summary(compact)
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--expected-count", type=int, default=None)
    args = parser.parse_args(argv)
    summary = collect(Path(args.work_dir), Path(args.out_dir), args.expected_count)
    print(json.dumps({
        "runs": summary["runs"],
        "unfinished": summary["unfinished"],
        "unfinished_fraction": summary["unfinished_fraction"],
        "added_own_lines": summary["added_own_lines"],
        "tokens": summary["tokens"],
        "duration_seconds": summary["duration_seconds"],
        "total_cost_usd": summary["total_cost_usd"],
        "tests": summary["tests"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
