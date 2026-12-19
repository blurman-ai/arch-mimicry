#!/usr/bin/env python3
"""Run one experiment task through opencode CLI in an isolated container.

The adapter is used as an --agent-command for scripts/experiment_runner.py.
It starts a disposable container, mounts only the run workspace, prompt file
and the opencode binary, imports the OpenCode Go credential from stdin (the
temporary file is removed before opencode starts), runs
`opencode run --format json`, parses token/cost events and writes agent_meta.json.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

QUOTA_MARKERS = ("gousagelimiterror", "go usage limit", "go_usage_limit")
DEFAULT_IMAGE = "rust:1.88-bookworm"


def parse_events(raw: str) -> dict[str, Any]:
    """Parse opencode `--format json` output into usage and error summary."""
    usage = {
        "input_tokens": 0,
        "output_tokens": 0,
        "reasoning_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
    }
    steps = 0
    tool_calls = 0
    tool_errors = 0
    tool_names: dict[str, int] = {}
    retries = 0
    errors: list[dict[str, str]] = []
    session_id: str | None = None
    final_text = ""
    non_json_lines = 0
    cost_usd = 0.0

    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            non_json_lines += 1
            continue
        if not isinstance(event, dict):
            non_json_lines += 1
            continue
        if event.get("sessionID"):
            session_id = str(event["sessionID"])
        kind = event.get("type")
        part = event.get("part") if isinstance(event.get("part"), dict) else {}
        if kind == "step_finish":
            steps += 1
            tokens = part.get("tokens") if isinstance(part.get("tokens"), dict) else {}
            usage["input_tokens"] += int(tokens.get("input") or 0)
            usage["output_tokens"] += int(tokens.get("output") or 0)
            usage["reasoning_tokens"] += int(tokens.get("reasoning") or 0)
            cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
            usage["cache_read_tokens"] += int(cache.get("read") or 0)
            usage["cache_write_tokens"] += int(cache.get("write") or 0)
            cost_usd += float(part.get("cost") or 0.0)
        elif kind == "tool_use":
            tool_calls += 1
            name = str(part.get("tool") or "unknown")
            tool_names[name] = tool_names.get(name, 0) + 1
            state = part.get("state") if isinstance(part.get("state"), dict) else {}
            if state.get("status") == "error":
                tool_errors += 1
        elif kind in ("retry", "error"):
            if kind == "retry":
                retries += 1
            error = event.get("error") if isinstance(event.get("error"), dict) else {}
            errors.append({
                "type": str(error.get("type") or kind),
                "message": str(error.get("message") or event)[:500],
            })
        elif kind == "text" and part.get("text"):
            final_text = str(part["text"])

    raw_lower = raw.lower()
    quota_error = any(marker in raw_lower for marker in QUOTA_MARKERS)
    total_tokens = (usage["input_tokens"] + usage["output_tokens"]
                    + usage["reasoning_tokens"])
    return {
        "usage": {
            **usage,
            "steps": steps,
            "tool_calls": tool_calls,
            "tool_errors": tool_errors,
            "tool_names": dict(sorted(tool_names.items())),
            "retries": retries,
            "cost_usd": round(cost_usd, 8),
        },
        "tokens": total_tokens,
        "cost_usd": round(cost_usd, 8),
        "session_id": session_id,
        "quota_error": quota_error,
        "errors": errors[:20],
        "final_text": final_text[-1000:],
        "non_json_lines": non_json_lines,
    }


def build_meta(model: str, parsed: dict[str, Any], exit_code: int, *,
               timeout: bool, exec_seconds: float, stderr_tail: str = "",
               image: str = "", max_steps: int = 0,
               step_budget_exhausted: bool = False) -> dict[str, Any]:
    billing_source = ("opencode-go-subscription"
                      if model.startswith("opencode-go/") else "unknown")
    return {
        "tool": "opencode",
        "model": model,
        "billing_source": billing_source,
        "image": image,
        "cost_usd": parsed["cost_usd"],
        "tokens": parsed["tokens"],
        "usage": parsed["usage"],
        "session_id": parsed["session_id"],
        "exit_code": exit_code,
        "timeout": timeout,
        "quota_error": parsed["quota_error"],
        "errors": parsed["errors"],
        "final_text": parsed["final_text"],
        "non_json_lines": parsed["non_json_lines"],
        "exec_seconds": round(exec_seconds, 3),
        "stderr_tail": stderr_tail[-1000:],
        "max_steps": max_steps,
        "step_budget_exhausted": step_budget_exhausted,
    }


def _container_script() -> str:
    return "\n".join([
        "set -e",
        "umask 077",
        "mkdir -p /tmp/oc/cfg/opencode /tmp/oc/data/opencode /tmp/oc/state /tmp/oc/cache /tmp/oc/home",
        "cat > /tmp/oc/auth.json",
        "/opt/opencode auth import /tmp/oc/auth.json --standalone >/dev/null",
        "rm -f /tmp/oc/auth.json",
        "cd /work",
        'PROMPT="$(cat /prompt.txt)"',
        'exec /opt/opencode run --standalone --format json --model "$OPENCODE_MODEL" --auto "$PROMPT"',
    ])


def build_docker_commands(container: str, *, workdir: str, prompt_file: str,
                          opencode_bin: str, image: str, user: str,
                          model: str) -> tuple[list[str], list[str]]:
    env_args = [
        "-e", "HOME=/tmp/oc/home",
        "-e", "XDG_CONFIG_HOME=/tmp/oc/cfg",
        "-e", "XDG_DATA_HOME=/tmp/oc/data",
        "-e", "XDG_STATE_HOME=/tmp/oc/state",
        "-e", "XDG_CACHE_HOME=/tmp/oc/cache",
        "-e", "LANG=C.UTF-8",
        "-e", "LC_ALL=C.UTF-8",
    ]
    run_cmd = [
        "docker", "run", "-d", "--rm", "--name", container,
        "--user", user, *env_args,
        "-v", f"{workdir}:/work",
        "-v", f"{prompt_file}:/prompt.txt:ro",
        "-v", f"{opencode_bin}:/opt/opencode:ro",
        image, "sleep", "14400",
    ]
    exec_cmd = [
        "docker", "exec", "-i", "--user", user,
        "-e", f"OPENCODE_MODEL={model}",
        container, "bash", "-lc", _container_script(),
    ]
    return run_cmd, exec_cmd


def _launch(docker: str, run_cmd: list[str]) -> tuple[bool, str]:
    launch = subprocess.run(run_cmd, capture_output=True, text=True, timeout=60)
    if launch.returncode == 0:
        return True, ""
    return False, (launch.stderr or launch.stdout or "").strip()


def _terminate(proc: subprocess.Popen[str]) -> None:
    try:
        proc.terminate()
    except OSError:
        pass
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass


def _run_exec_with_budget(exec_cmd: list[str], auth_text: str, timeout: int,
                          max_steps: int) -> tuple[str, str, int, bool, bool]:
    """Stream opencode JSON events, stopping at max_steps and/or timeout."""
    proc = subprocess.Popen(
        exec_cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, bufsize=1,
    )
    timer_fired = {"value": False}

    def on_timeout() -> None:
        timer_fired["value"] = True
        _terminate(proc)

    timer = threading.Timer(timeout, on_timeout)
    timer.daemon = True
    timer.start()
    raw_lines: list[str] = []
    budget_hit = False
    steps = 0
    try:
        try:
            if auth_text and proc.stdin is not None:
                proc.stdin.write(auth_text)
            if proc.stdin is not None:
                proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        assert proc.stdout is not None
        for line in proc.stdout:
            raw_lines.append(line)
            if line.lstrip().startswith("{"):
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    event = None
                if isinstance(event, dict) and event.get("type") == "step_finish":
                    steps += 1
                    if max_steps > 0 and steps >= max_steps:
                        budget_hit = True
                        _terminate(proc)
                        break
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _terminate(proc)
        stderr_text = proc.stderr.read() if proc.stderr is not None else ""
        if proc.stderr is not None:
            proc.stderr.close()
    finally:
        timer.cancel()
    exit_code = proc.returncode if proc.returncode is not None else 124
    timed_out = bool(timer_fired["value"])
    if timed_out or budget_hit:
        exit_code = 124
    return "".join(raw_lines), stderr_text.strip(), exit_code, timed_out, budget_hit


def run_agent(*, model: str, prompt_file: Path, workdir: Path, auth_file: Path,
              meta_out: Path, log_out: Path | None, image: str,
              opencode_bin: Path, timeout: int, user: str,
              max_steps: int = 0) -> int:
    for path, kind in ((prompt_file, "file"), (auth_file, "file"),
                       (workdir, "dir"), (opencode_bin, "file")):
        resolved = path.resolve()
        if (kind == "file" and not resolved.is_file()) or (
                kind == "dir" and not resolved.is_dir()):
            raise SystemExit(f"{kind} not found: {path}")
    docker = shutil.which("docker")
    if not docker:
        raise SystemExit("docker is not available on PATH")

    container = f"exp011-{os.getpid()}-{uuid.uuid4().hex[:10]}"
    run_cmd, exec_cmd = build_docker_commands(
        container, workdir=str(workdir.resolve()),
        prompt_file=str(prompt_file.resolve()),
        opencode_bin=str(opencode_bin.resolve()), image=image, user=user,
        model=model,
    )
    run_cmd[0] = exec_cmd[0] = docker
    auth_text = auth_file.read_text(encoding="utf-8")
    raw, stderr_text, exit_code, timed_out = "", "", 125, False
    budget_exhausted = False
    started = time.monotonic()
    try:
        launched, launch_error = _launch(docker, run_cmd)
        if not launched:
            stderr_text, exit_code = launch_error, 125
        elif max_steps > 0:
            raw, stderr_text, exit_code, timed_out, budget_exhausted = (
                _run_exec_with_budget(exec_cmd, auth_text, timeout, max_steps)
            )
        else:
            try:
                proc = subprocess.run(
                    exec_cmd, input=auth_text, capture_output=True, text=True,
                    timeout=timeout,
                )
                raw, stderr_text = proc.stdout or "", (proc.stderr or "").strip()
                exit_code = proc.returncode
            except subprocess.TimeoutExpired as exc:
                timed_out, exit_code = True, 124
                raw = exc.stdout if isinstance(exc.stdout, str) else ""
                stderr_text = f"timeout after {timeout}s"
    finally:
        subprocess.run([docker, "rm", "-f", container],
                       capture_output=True, text=True, timeout=30)

    parsed = parse_events(raw + "\n" + stderr_text)
    if log_out is not None:
        log_out.parent.mkdir(parents=True, exist_ok=True)
        suffix = f"\n--- stderr ---\n{stderr_text}" if stderr_text else ""
        log_out.write_text(raw + suffix, encoding="utf-8")
    meta = build_meta(
        model, parsed, exit_code, timeout=timed_out,
        exec_seconds=time.monotonic() - started,
        stderr_tail=stderr_text, image=image, max_steps=max_steps,
        step_budget_exhausted=budget_exhausted,
    )
    meta_out.parent.mkdir(parents=True, exist_ok=True)
    meta_out.write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    print(json.dumps({
        "tool": "opencode", "model": model, "exit_code": exit_code,
        "tokens": meta["tokens"], "cost_usd": meta["cost_usd"],
        "steps": meta["usage"]["steps"],
        "tool_calls": meta["usage"]["tool_calls"],
        "quota_error": meta["quota_error"], "timeout": timed_out,
        "max_steps": max_steps, "step_budget_exhausted": budget_exhausted,
        "exec_seconds": meta["exec_seconds"],
    }, ensure_ascii=False))
    if meta["quota_error"]:
        return 75
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--prompt-file", required=True)
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--auth-file", required=True)
    parser.add_argument("--meta-out", required=True)
    parser.add_argument("--log-out", default=None)
    parser.add_argument("--image", default=DEFAULT_IMAGE)
    parser.add_argument("--opencode-bin", default="/home/localadm/.opencode/bin/opencode")
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--max-steps", type=int, default=0,
                        help="stop the opencode run after this many step_finish events (0 = unlimited)")
    parser.add_argument("--user", default=f"{os.getuid()}:{os.getgid()}")
    args = parser.parse_args(argv)
    return run_agent(
        model=args.model,
        prompt_file=Path(args.prompt_file),
        workdir=Path(args.workdir),
        auth_file=Path(args.auth_file),
        meta_out=Path(args.meta_out),
        log_out=Path(args.log_out) if args.log_out else None,
        image=args.image,
        opencode_bin=Path(args.opencode_bin),
        timeout=args.timeout,
        user=args.user,
        max_steps=args.max_steps,
    )


if __name__ == "__main__":
    raise SystemExit(main())
