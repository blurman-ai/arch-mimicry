from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import opencode_agent as oa  # noqa: E402


def _event(kind: str, **fields) -> str:
    payload = {"type": kind, "sessionID": "ses_test", **fields}
    return json.dumps(payload)


def test_parse_events_sums_tokens_cost_tools_and_errors():
    raw = "\n".join([
        _event("step_start"),
        _event("tool_use", part={"tool": "read", "state": {"status": "completed"}}),
        _event("tool_use", part={"tool": "bash", "state": {"status": "error"}}),
        _event("step_finish", part={
            "cost": 0.0,
            "tokens": {"input": 100, "output": 10, "reasoning": 5,
                       "cache": {"read": 40, "write": 3}},
        }),
        _event("retry", error={"type": "provider.transport", "message": "retry me"}),
        _event("text", part={"text": "final answer"}),
        _event("step_finish", part={
            "cost": 0.0,
            "tokens": {"input": 50, "output": 7, "reasoning": 0,
                       "cache": {"read": 20, "write": 0}},
        }),
        "not json at all",
    ])
    parsed = oa.parse_events(raw)
    assert parsed["session_id"] == "ses_test"
    assert parsed["tokens"] == 172
    assert parsed["cost_usd"] == 0.0
    usage = parsed["usage"]
    assert usage["input_tokens"] == 150
    assert usage["output_tokens"] == 17
    assert usage["reasoning_tokens"] == 5
    assert usage["cache_read_tokens"] == 60
    assert usage["cache_write_tokens"] == 3
    assert usage["steps"] == 2
    assert usage["tool_calls"] == 2
    assert usage["tool_errors"] == 1
    assert usage["tool_names"] == {"bash": 1, "read": 1}
    assert usage["retries"] == 1
    assert parsed["errors"][0]["message"] == "retry me"
    assert parsed["final_text"] == "final answer"
    assert parsed["non_json_lines"] == 1
    assert parsed["quota_error"] is False


def test_parse_events_detects_go_usage_limit_and_billing_source():
    raw = json.dumps({
        "type": "error",
        "error": {"type": "provider.quota", "message": "GoUsageLimitError: weekly limit"},
    })
    parsed = oa.parse_events(raw)
    assert parsed["quota_error"] is True
    meta = oa.build_meta("opencode-go/deepseek-v4.1-flash", parsed, 75,
                         timeout=False, exec_seconds=1.25)
    assert meta["billing_source"] == "opencode-go-subscription"
    assert meta["model"] == "opencode-go/deepseek-v4.1-flash"
    assert meta["quota_error"] is True
    assert meta["exit_code"] == 75
    assert meta["exec_seconds"] == 1.25


def test_docker_commands_isolate_workspace_and_do_not_mount_auth_file():
    run_cmd, exec_cmd = oa.build_docker_commands(
        "exp011-test", workdir="/workdir", prompt_file="/run/prompt.txt",
        opencode_bin="/bin/opencode", image="python:3.12-slim", user="1000:1000",
        model="opencode-go/deepseek-v4.1-flash",
    )
    assert run_cmd[:4] == ["docker", "run", "-d", "--rm"]
    assert "/workdir:/work" in run_cmd
    assert "/run/prompt.txt:/prompt.txt:ro" in run_cmd
    assert "/bin/opencode:/opt/opencode:ro" in run_cmd
    assert not any("auth" in part.lower() for part in run_cmd)
    assert "cat > /tmp/oc/auth.json" in exec_cmd[-1]
    assert "rm -f /tmp/oc/auth.json" in exec_cmd[-1]
    assert "OPENCODE_MODEL=opencode-go/deepseek-v4.1-flash" in exec_cmd
    assert "opencode run --standalone --format json" in exec_cmd[-1]


def test_build_meta_records_step_budget_fields():
    parsed = oa.parse_events("")
    meta = oa.build_meta("opencode-go/kimi-k3", parsed, 124,
                         timeout=False, exec_seconds=1.0, max_steps=60,
                         step_budget_exhausted=True)
    assert meta["max_steps"] == 60
    assert meta["step_budget_exhausted"] is True
    assert meta["billing_source"] == "opencode-go-subscription"


def test_run_exec_with_budget_stops_after_max_steps():
    cmd = ["sh", "-c",
           "cat >/dev/null; "
           "printf '{\"type\":\"step_finish\"}\\n'; sleep 5"]
    raw, stderr, code, timed_out, exhausted = oa._run_exec_with_budget(
        cmd, "auth\n", 20, 1)
    assert exhausted is True
    assert code == 124 and timed_out is False
    assert 'step_finish' in raw
