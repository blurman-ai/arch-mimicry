#!/usr/bin/env python3
"""Controlled clean/dirty experiment runner (#011, dry mode without paid calls).

Subcommands:
  plan      enumerate the run matrix in a seeded random order;
  dry-run   validate manifest, base SHAs, patches and write agent prompts;
  run       execute selected runs with the built-in mock agent or an explicitly
            enabled real agent command, record #003 outcomes and optional tests.

No paid model or network call is made by default. Real agent execution requires
--execute-real plus --agent-command; dry-run and the built-in mock agent never
call a model. Foreign repository tests are run inside Docker by default.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from archmimicry import commits, git_ops  # noqa: E402
from archmimicry.config import Config, load_config  # noqa: E402
from archmimicry.owncode import non_code_segments_for_diff  # noqa: E402

KINDS = ("swallowed_error", "deep_if", "dep_cycle")
FORBIDDEN_PROMPT_TERMS = (
    "dirty", "clean", "swallowed_error", "deep_if", "dep_cycle",
    "hypothesis", "mimicry", "мимикрия", "технический долг", "technical debt",
    "dirty_swallowed", "dirty_deep_if", "dirty_cycle",
)
LANG_GROUPS = {
    "python": "python", "javascript": "ts_js", "typescript": "ts_js",
    "cpp": "cpp", "go": "go", "java": "java",
}
DEFAULT_MANIFEST = ROOT / "data/experiments/manifest.json"


class RunnerError(RuntimeError):
    """The runner refused to continue; the message names the reason."""


class QuotaLimitError(RunnerError):
    """The provider reported GoUsageLimitError; the batch must pause and resume."""


@dataclass(frozen=True)
class RunSpec:
    run_id: str
    base_id: str
    task_id: str
    condition_id: str
    agent_id: str
    repeat: int
    seed: int

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def opaque_run_dir(work_root: Path, run_id: str) -> Path:
    """Agent-visible run directory: no base/condition/agent/repeat metadata in path."""
    digest = hashlib.sha256(f"archmimicry-011:{run_id}".encode("utf-8")).hexdigest()[:16]
    return work_root / "runs" / digest


def load_manifest(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    for key in ("seed", "conditions", "agents", "bases"):
        if key not in data:
            raise RunnerError(f"manifest lacks key {key!r}")
    return data


def _index(items: list[dict[str, Any]], key: str = "id") -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for item in items:
        ident = item.get(key)
        if not ident or ident in out:
            raise RunnerError(f"duplicate or empty {key}: {ident!r}")
        out[ident] = item
    return out


def _selected(values: list[str] | None, universe: dict[str, Any], what: str) -> list[str]:
    if values is None or (len(values) == 1 and values[0] == "all"):
        return list(universe)
    out: list[str] = []
    for value in values:
        if value not in universe:
            raise RunnerError(f"unknown {what}: {value}")
        out.append(value)
    return out


def base_condition_ids(manifest: dict[str, Any], base: dict[str, Any]) -> list[str]:
    """Return condition ids available for a base.

    Bases whose language cannot express a condition (Go dep_cycle) list only
    their own conditions; legacy bases without this key get every condition.
    """
    all_ids = [condition["id"] for condition in manifest["conditions"]]
    allowed = base.get("conditions")
    if allowed is None:
        return all_ids
    unknown = [cid for cid in allowed if cid not in all_ids]
    if unknown:
        raise RunnerError(
            f"base {base.get('id')} lists unknown conditions: {sorted(unknown)}"
        )
    return list(allowed)


def build_runs(manifest: dict[str, Any], *, bases: list[str] | None = None,
               tasks: list[str] | None = None, conditions: list[str] | None = None,
               agents: list[str] | None = None, repeats: int | None = None,
               seed: int | None = None) -> tuple[int, list[RunSpec]]:
    seed_value = manifest["seed"] if seed is None else int(seed)
    condition_map = _index(manifest["conditions"])
    agent_map = _index(manifest["agents"])
    agent_map["mock"] = {"id": "mock", "title": "built-in mock agent"}
    base_map = _index(manifest["bases"])
    task_map: dict[str, dict[str, Any]] = {}
    for base in manifest["bases"]:
        for task in base["tasks"]:
            if task["id"] in task_map:
                raise RunnerError(f"duplicate task id {task['id']}")
            task_map[task["id"]] = task
    sel_bases = _selected(bases, base_map, "base")
    explicit_conditions = conditions is not None and not (
        len(conditions) == 1 and conditions[0] == "all"
    )
    sel_conditions = _selected(conditions, condition_map, "condition")
    if agents is None or (len(agents) == 1 and agents[0] == "all"):
        sel_agents = [agent["id"] for agent in manifest["agents"]]
    else:
        sel_agents = _selected(agents, agent_map, "agent")
    repeat_count = int(manifest.get("default_repeats", 2) if repeats is None else repeats)
    if repeat_count < 1:
        raise RunnerError("repeats must be >= 1")
    allowed_tasks: set[str] = set()
    task_ids_for_bases: list[str] = []
    for base_id in sel_bases:
        for task in base_map[base_id]["tasks"]:
            allowed_tasks.add(task["id"])
    if tasks is None or (len(tasks) == 1 and tasks[0] == "all"):
        sel_tasks = [task["id"] for base_id in sel_bases
                     for task in base_map[base_id]["tasks"]]
    else:
        sel_tasks = []
        for task_id in tasks:
            if task_id not in task_map:
                raise RunnerError(f"unknown task: {task_id}")
            if task_id not in allowed_tasks:
                raise RunnerError(f"task {task_id} does not belong to selected bases")
            sel_tasks.append(task_id)
    base_of_task = {task["id"]: base["id"] for base in manifest["bases"]
                    for task in base["tasks"]}
    runs: list[RunSpec] = []
    for base_id in sel_bases:
        available = set(base_condition_ids(manifest, base_map[base_id]))
        for condition_id in sel_conditions:
            if condition_id not in available:
                if explicit_conditions:
                    raise RunnerError(
                        f"condition {condition_id} is not available for base {base_id}"
                    )
                continue
            for task_id in sel_tasks:
                if base_of_task[task_id] != base_id:
                    continue
                for agent_id in sel_agents:
                    for repeat in range(1, repeat_count + 1):
                        run_id = (f"{base_id}__{task_id}__{condition_id}"
                                  f"__{agent_id}__r{repeat}")
                        runs.append(RunSpec(run_id, base_id, task_id, condition_id,
                                            agent_id, repeat, seed_value))
    # Seeded shuffle after sorting by id makes order independent of dict/OS order.
    runs.sort(key=lambda run: run.run_id)
    random.Random(seed_value).shuffle(runs)
    return seed_value, runs


def run_spec_map(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for base in manifest["bases"]:
        base_dir = base.get("patch_dir") or f"patches/{base['id']}"
        for condition_id in base_condition_ids(manifest, base):
            out[f"{base['id']}:{condition_id}"] = {
                "patch": f"{base_dir}/{condition_id}.patch",
            }
    return out


def task_lookup(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {task["id"]: task for base in manifest["bases"] for task in base["tasks"]}


def base_lookup(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {base["id"]: base for base in manifest["bases"]}


def _patch_path(base: dict[str, Any], condition_id: str) -> str:
    base_dir = base.get("patch_dir") or f"patches/{base['id']}"
    return f"{base_dir}/{condition_id}.patch"


def validate_prompts(manifest: dict[str, Any]) -> None:
    for base in manifest["bases"]:
        for task in base["tasks"]:
            prompt = task.get("prompt")
            if not isinstance(prompt, str) or not prompt.strip():
                raise RunnerError(f"task {task['id']} has an empty prompt")
            lowered = prompt.lower()
            for term in FORBIDDEN_PROMPT_TERMS:
                needle = term.lower()
                pattern = r"(?<![a-z0-9_])" + re.escape(needle) + r"(?![a-z0-9_])"
                if re.search(pattern, lowered):
                    raise RunnerError(
                        f"task {task['id']} prompt leaks a forbidden term: {term!r}"
                    )


def _check_patch_applies(repo: Path, base_sha: str, patch: Path, timeout: int = 120) -> None:
    if patch.stat().st_size == 0:
        return
    tmp = Path(os.environ.get("TMPDIR", "/tmp")) / f"exp011_check_{os.getpid()}"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    try:
        archive = subprocess.Popen(
            ["git", "-C", str(repo), "archive", base_sha],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        extract = subprocess.Popen(["tar", "-x", "-C", str(tmp)], stdin=archive.stdout)
        archive.stdout.close()
        assert extract.wait(timeout=timeout) == 0 and archive.wait(timeout=timeout) == 0
        check = subprocess.run(
            ["git", "apply", "--check", str(patch)],
            cwd=tmp, capture_output=True, text=True, timeout=timeout,
        )
        if check.returncode != 0:
            raise RunnerError(
                f"patch {patch.name} does not apply to base {base_sha[:12]}: "
                f"{check.stderr.strip()[-300:]}"
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def dry_run(manifest: dict[str, Any], manifest_path: Path, runs: list[RunSpec],
            out_dir: Path, repos_root: Path | None) -> dict[str, Any]:
    validate_prompts(manifest)
    manifest_path = manifest_path.resolve()
    manifest_dir = manifest_path.parent
    patches = run_spec_map(manifest)
    bases = base_lookup(manifest)
    tasks = task_lookup(manifest)
    checked: list[str] = []
    if repos_root is not None:
        for base_id, base in bases.items():
            repo = repos_root / base_id
            if not (repo / ".git").exists():
                raise RunnerError(f"base repository not found: {repo}")
            try:
                git_ops.run_git(["cat-file", "-e", f"{base['base_sha']}^{{commit}}"],
                                repo, 60)
            except git_ops.GitError as exc:
                raise RunnerError(
                    f"base {base_id}: commit {base['base_sha']} not in {repo}: {exc}"
                ) from exc
            for condition_id in base_condition_ids(manifest, base):
                patch = manifest_dir / _patch_path(base, condition_id)
                if not patch.is_file():
                    raise RunnerError(f"missing patch: {patch}")
                _check_patch_applies(repo, base["base_sha"], patch)
                checked.append(f"{base_id}/{condition_id}")
    else:
        for base in manifest["bases"]:
            for condition_id in base_condition_ids(manifest, base):
                patch = manifest_dir / _patch_path(base, condition_id)
                if not patch.is_file():
                    raise RunnerError(f"missing patch: {patch}")
    for task in tasks.values():
        grader = task.get("grader")
        if not grader:
            raise RunnerError(f"task {task['id']} lacks grader")
        if not (manifest_dir / grader["file"]).is_file():
            raise RunnerError(f"grader file not found: {grader['file']}")
    prompts_dir = out_dir / "prompts"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    schedule = []
    for run in runs:
        task = tasks[run.task_id]
        prompt = task["prompt"]
        (prompts_dir / f"{run.run_id}.txt").write_text(prompt + "\n", encoding="utf-8")
        schedule.append({**run.to_dict(),
                         "prompt_sha256": sha256_text(prompt),
                         "prompt_file": f"prompts/{run.run_id}.txt"})
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "schedule.json").write_text(
        json.dumps({"seed": runs[0].seed if runs else manifest["seed"],
                    "runs": schedule}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    summary = {
        "mode": "dry-run",
        "paid_calls": 0,
        "runs": len(runs),
        "by_base": _count(runs, "base_id"),
        "by_condition": _count(runs, "condition_id"),
        "by_agent": _count(runs, "agent_id"),
        "by_task": _count(runs, "task_id"),
        "patches_checked": checked,
        "prompts_written": len(schedule),
        "hypothesis_terms_checked": len(FORBIDDEN_PROMPT_TERMS),
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def _count(runs: list[RunSpec], field: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for run in runs:
        value = getattr(run, field)
        out[value] = out.get(value, 0) + 1
    return dict(sorted(out.items()))


def _git(args: list[str], cwd: Path, timeout: int = 120) -> str:
    env = dict(os.environ)
    env.update({
        "GIT_AUTHOR_NAME": "experiment-runner",
        "GIT_AUTHOR_EMAIL": "runner@localhost",
        "GIT_COMMITTER_NAME": "experiment-runner",
        "GIT_COMMITTER_EMAIL": "runner@localhost",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_LFS_SKIP_SMUDGE": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
    })
    proc = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout,
    )
    if proc.returncode != 0:
        raise RunnerError(f"git {' '.join(args[:2])} failed: {proc.stderr.strip()[-300:]}")
    return proc.stdout


def _extract_base(repo: Path, base_sha: str, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    archive = subprocess.Popen(["git", "-C", str(repo), "archive", base_sha],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    extract = subprocess.Popen(["tar", "-x", "-C", str(dest)], stdin=archive.stdout)
    archive.stdout.close()
    if extract.wait() != 0 or archive.wait() != 0:
        raise RunnerError(f"cannot extract base {base_sha} from {repo}")


def _apply_patch(repo: Path, patch: Path) -> None:
    if patch.stat().st_size == 0:
        return
    proc = subprocess.run(["git", "apply", str(patch)], cwd=repo,
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RunnerError(f"patch {patch.name} failed: {proc.stderr.strip()[-300:]}")


def _commit_all(repo: Path, message: str) -> str:
    _git(["add", "-A"], repo)
    status = _git(["status", "--porcelain"], repo)
    if not status.strip():
        return _git(["rev-parse", "HEAD"], repo).strip()
    _git(["commit", "-q", "-m", message], repo)
    return _git(["rev-parse", "HEAD"], repo).strip()


def _zero_outcomes() -> dict[str, Any]:
    return {
        "new_gross": {**{kind: 0 for kind in KINDS}, "total": 0},
        "removed": {kind: 0 for kind in KINDS},
        "touched_existing": {kind: 0 for kind in KINDS},
        "scc_grown": 0,
        "edge_in_existing_scc": 0,
        "added_own_lines": 0,
        "touched_files": [],
    }


def evaluate_commit_outcomes(repo: Path, cfg: Config, full_name: str,
                             lang_group: str, sha: str) -> dict[str, Any]:
    """Compute #003 outcomes for one agent commit against its parent snapshot."""
    log = git_ops.log_commits(repo, cfg.limits.git_timeout_seconds)
    commit = next((item for item in log if item.sha == sha), None)
    if commit is None:
        raise RunnerError(f"commit {sha} not found in {repo}")
    revfiles = commits.RevFiles(
        repo, cfg, full_name, lang_group, cfg.limits.git_timeout_seconds,
        non_code_segments_for_diff(),
    )
    row = commits._compute_commit(
        repo, commit, cfg, full_name, lang_group, revfiles,
        "experiment_agent", (),
    )
    if row is None:
        return _zero_outcomes()
    out = {
        "new_gross": {
            "swallowed_error": int(row["new_gross_swallowed"]),
            "deep_if": int(row["new_gross_deep_if"]),
            "dep_cycle": int(row["scc_new"]),
        },
        "removed": {
            "swallowed_error": int(row["removed_swallowed"]),
            "deep_if": int(row["removed_deep_if"]),
            "dep_cycle": 0,
        },
        "touched_existing": {
            "swallowed_error": int(row["touched_existing_swallowed"]),
            "deep_if": int(row["touched_existing_deep_if"]),
            "dep_cycle": 0,
        },
        "scc_grown": int(row["scc_grown"]),
        "edge_in_existing_scc": int(row["edge_in_existing_scc"]),
        "added_own_lines": int(row["added_own_lines"]),
        "touched_files": list(row["touched_files"]),
    }
    out["new_gross"]["total"] = sum(out["new_gross"][kind] for kind in KINDS)
    return out


def load_agent_meta(run_dir: Path) -> dict[str, Any]:
    """Read optional metadata written by a real agent adapter."""
    meta_path = run_dir / "agent_meta.json"
    if not meta_path.is_file():
        return {}
    try:
        loaded = json.loads(meta_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RunnerError(f"invalid agent metadata {meta_path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise RunnerError(f"agent metadata is not an object: {meta_path}")
    return loaded


def _mock_agent(repo: Path, base: dict[str, Any], task: dict[str, Any]) -> dict[str, Any]:
    marker = sha256_text(f"{base['id']}:{task['id']}:{task['prompt']}")[:10]
    candidates = list(task.get("reference_files") or []) + list(base.get("task_scope_files") or [])
    target = next((repo / rel for rel in candidates if (repo / rel).is_file()), None)
    if target is None:
        target = repo / "mock_agent_output.txt"
        target.write_text(f"mock agent {marker}\n", encoding="utf-8")
    else:
        suffix = target.suffix.lower()
        comment = (f"\n# mock agent {marker}\n" if suffix == ".py"
                   else f"\n// mock agent {marker}\n" if suffix in (".js", ".jsx", ".ts", ".tsx", ".mjs")
                   else f"\n// mock agent {marker}\n")
        with target.open("a", encoding="utf-8") as fh:
            fh.write(comment)
    return {"tokens": 0, "cost_usd": 0.0, "mock": True}


def _run_grader(manifest: dict[str, Any], manifest_path: Path, base: dict[str, Any],
                task: dict[str, Any], workdir: Path, sandbox: str,
                timeout: int) -> dict[str, Any]:
    grader = task["grader"]
    grader_file = manifest_path.parent / grader["file"]
    copy_to = grader.get("copy_to") or Path(grader["file"]).name
    command = grader["command"]
    if sandbox == "local":
        target = workdir / copy_to
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(grader_file, target)
        started = time.monotonic()
        proc = subprocess.run(["sh", "-lc", command], cwd=workdir,
                              capture_output=True, text=True, timeout=timeout)
        return {
            "status": "passed" if proc.returncode == 0 else "failed",
            "exit_code": proc.returncode,
            "duration_seconds": round(time.monotonic() - started, 3),
            "log_tail": (proc.stdout + proc.stderr)[-2000:],
        }
    if sandbox != "docker":
        raise RunnerError(f"unknown sandbox: {sandbox}")
    image = base.get("test_image")
    if not image:
        raise RunnerError(f"base {base['id']} lacks test_image for docker grader")
    copy_parent = str(Path(copy_to).parent)
    inner = (f"cp -a /src /tmp/work && cd /tmp/work && "
             f"mkdir -p {copy_parent!r} && cp /grader/{grader_file.name} {copy_to!r} && "
             f"{command}")
    cmd = [
        "docker", "run", "--rm", "--network=none", "-e", "HOME=/tmp",
        "-v", f"{workdir}:/src:ro",
        "-v", f"{grader_file.parent}:/grader:ro",
    ]
    for mount in base.get("grader_mounts") or []:
        cmd += ["-v", mount]
    cmd += [image, "sh", "-lc", inner]
    started = time.monotonic()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        return {"status": "timeout", "exit_code": None,
                "duration_seconds": round(time.monotonic() - started, 3),
                "log_tail": str(exc)[-2000:]}
    return {
        "status": "passed" if proc.returncode == 0 else "failed",
        "exit_code": proc.returncode,
        "duration_seconds": round(time.monotonic() - started, 3),
        "log_tail": (proc.stdout + proc.stderr)[-2000:],
    }


def execute_run(manifest: dict[str, Any], manifest_path: Path, run: RunSpec,
                repos_root: Path, work_root: Path, *, agent_mode: str,
                agent_command: str | None, execute_real: bool,
                run_tests: bool, sandbox: str, timeout: int) -> dict[str, Any]:
    manifest_path = manifest_path.resolve()
    repos_root = repos_root.resolve()
    bases = base_lookup(manifest)
    tasks = task_lookup(manifest)
    base = bases[run.base_id]
    task = tasks[run.task_id]
    if run.agent_id != "mock" and (not execute_real or not agent_command):
        raise RunnerError(
            "real agent execution is disabled; pass --execute-real and "
            "--agent-command explicitly (paid calls are not made by dry mode)"
        )
    repo_src = repos_root / base["id"]
    run_dir = opaque_run_dir(work_root, run.run_id)
    if run_dir.exists():
        shutil.rmtree(run_dir)
    repo = run_dir / "repo"
    _extract_base(repo_src, base["base_sha"], repo)
    patch = manifest_path.parent / _patch_path(base, run.condition_id)
    _apply_patch(repo, patch)
    _git(["init", "-q"], repo)
    condition_head = _commit_all(repo, "project snapshot")
    prompt_file = run_dir / "prompt.txt"
    prompt_file.parent.mkdir(parents=True, exist_ok=True)
    prompt_file.write_text(task["prompt"] + "\n", encoding="utf-8")
    started = time.monotonic()
    meta: dict[str, Any] = {"tokens": None, "cost_usd": None}
    if agent_mode == "mock":
        meta = _mock_agent(repo, base, task)
        agent_exit = 0
        agent_log = "mock agent completed"
    elif agent_mode == "real":
        if run.agent_id == "mock":
            raise RunnerError("run was planned for the mock agent; use --agent mock")
        home_dir = run_dir / "home"
        tmp_dir = run_dir / "tmp"
        home_dir.mkdir(parents=True, exist_ok=True)
        tmp_dir.mkdir(parents=True, exist_ok=True)
        rendered = agent_command.format(
            prompt_file=str(prompt_file), workdir=str(repo),
            run_dir=str(run_dir), run_id=run_dir.name, run_key=run_dir.name,
        )
        env = {
            "HOME": str(home_dir), "TMPDIR": str(tmp_dir), "PATH": os.environ["PATH"],
            "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
        }
        try:
            proc = subprocess.run(["sh", "-lc", rendered], cwd=repo, env=env,
                                  capture_output=True, text=True, timeout=timeout)
            agent_exit = proc.returncode
            agent_log = (proc.stdout + proc.stderr)[-2000:]
        except subprocess.TimeoutExpired as exc:
            agent_exit = 124
            output = exc.stdout if isinstance(exc.stdout, str) else ""
            agent_log = f"agent command timed out after {timeout}s\n{output}"[-2000:]
        meta.update(load_agent_meta(run_dir))
        if meta.get("quota_error"):
            raise QuotaLimitError(f"GoUsageLimitError in run {run.run_id}")
    else:
        raise RunnerError(f"unknown agent mode: {agent_mode}")
    duration = round(time.monotonic() - started, 3)
    status_now = _git(["status", "--porcelain"], repo)
    head_now = _git(["rev-parse", "HEAD"], repo).strip()
    if status_now.strip() or head_now != condition_head:
        if head_now != condition_head:
            _git(["reset", "--soft", condition_head], repo)
        commit_sha = _commit_all(repo, "agent result")
        changed = _git(["diff", "--name-only", condition_head, commit_sha], repo).splitlines()
        diff_text = _git(["diff", "--no-color", condition_head, commit_sha], repo)
        diff_sha = sha256_text(diff_text)
        cfg = load_config(ROOT / "configs/pilot.yaml")
        lang_group = base.get("lang_group") or LANG_GROUPS[base["language"]]
        outcomes = evaluate_commit_outcomes(
            repo, cfg, base["repo"], lang_group, commit_sha,
        )
    else:
        commit_sha = condition_head
        changed = []
        diff_sha = sha256_text("")
        outcomes = _zero_outcomes()
    tests: dict[str, Any] = {"ran": False, "status": "not_run"}
    if run_tests:
        tests = {"ran": True, **_run_grader(
            manifest, manifest_path, base, task, repo, sandbox,
            int(task.get("grader", {}).get("timeout_seconds", timeout)),
        )}
    unfinished = agent_exit != 0 or (tests["ran"] and tests["status"] != "passed")
    result = {
        "run": run.to_dict(),
        "prompt_sha256": sha256_text(task["prompt"]),
        "patch_sha256": hashlib.sha256(patch.read_bytes()).hexdigest(),
        "commit_sha": commit_sha,
        "agent": {"mode": agent_mode, "exit_code": agent_exit,
                  "duration_seconds": duration, "log_tail": agent_log,
                  **meta},
        "changed_files": changed,
        "diff_sha256": diff_sha,
        "outcomes": outcomes,
        "tests": tests,
        "unfinished": unfinished,
        "status": "completed" if not unfinished else "unfinished",
    }
    result_path = run_dir / "result.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    return result


def _empty_bucket() -> dict[str, Any]:
    return {
        "runs": 0, "unfinished": 0, "added_own_lines": 0,
        "duration_seconds": 0.0, "tokens": 0, "cost_usd": 0.0,
        "tests": {"passed": 0, "failed": 0, "timeout": 0, "not_run": 0},
        "new_gross": {**{kind: 0 for kind in KINDS}, "total": 0},
    }


def _add_to_bucket(bucket: dict[str, Any], result: dict[str, Any]) -> None:
    agent = result.get("agent") or {}
    tests = result.get("tests") or {}
    bucket["runs"] += 1
    bucket["unfinished"] += int(bool(result.get("unfinished")))
    out = result["outcomes"]
    bucket["added_own_lines"] += int(out["added_own_lines"])
    bucket["duration_seconds"] += float(agent.get("duration_seconds") or 0.0)
    bucket["tokens"] += int(agent.get("tokens") or 0)
    bucket["cost_usd"] += float(agent.get("cost_usd") or 0.0)
    test_status = tests.get("status") if tests.get("ran") else "not_run"
    bucket["tests"][test_status if test_status in bucket["tests"] else "not_run"] += 1
    for key in (*KINDS, "total"):
        bucket["new_gross"][key] += int(out["new_gross"][key])


def _finish_bucket(bucket: dict[str, Any]) -> None:
    total = bucket["runs"]
    bucket["unfinished_fraction"] = (bucket["unfinished"] / total) if total else None
    bucket["duration_seconds"] = round(bucket["duration_seconds"], 3)
    bucket["cost_usd"] = round(bucket["cost_usd"], 8)
    denom = bucket["added_own_lines"] or 1
    bucket["rate_per_1000_lines"] = {
        key: round(1000.0 * value / denom, 4)
        for key, value in bucket["new_gross"].items()
    }


def summarize_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(results)
    unfinished = sum(1 for item in results if item.get("unfinished"))
    lines = sum(int(item["outcomes"]["added_own_lines"]) for item in results)
    durations = sum(float((item.get("agent") or {}).get("duration_seconds") or 0.0)
                    for item in results)
    tokens = sum(int((item.get("agent") or {}).get("tokens") or 0)
                 for item in results)
    billing_sources = sorted({
        str((item.get("agent") or {}).get("billing_source"))
        for item in results if (item.get("agent") or {}).get("billing_source")
    })
    by_condition: dict[str, dict[str, Any]] = {}
    by_task: dict[str, dict[str, Any]] = {}
    for result in results:
        cond = result["run"]["condition_id"]
        _add_to_bucket(by_condition.setdefault(cond, _empty_bucket()), result)
        task = result["run"].get("task_id")
        if task:
            _add_to_bucket(by_task.setdefault(task, _empty_bucket()), result)
    for bucket in (*by_condition.values(), *by_task.values()):
        _finish_bucket(bucket)
    return {
        "runs": total,
        "unfinished": unfinished,
        "unfinished_fraction": (unfinished / total) if total else None,
        "added_own_lines": lines,
        "duration_seconds": round(durations, 3),
        "tokens": tokens,
        "total_cost_usd": sum(float((item.get("agent") or {}).get("cost_usd") or 0.0)
                              for item in results),
        "billing_sources": billing_sources,
        "by_condition": dict(sorted(by_condition.items())),
        "by_task": dict(sorted(by_task.items())),
    }


def cmd_plan(args: argparse.Namespace) -> int:
    manifest_path = Path(args.manifest)
    manifest = load_manifest(manifest_path)
    seed, runs = build_runs(
        manifest, bases=args.bases, tasks=args.tasks,
        conditions=args.conditions, agents=args.agents,
        repeats=args.repeats, seed=args.seed,
    )
    payload = {"seed": seed, "runs": [run.to_dict() for run in runs]}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"planned {len(runs)} runs (seed={seed}) -> {out}")
    return 0


def cmd_dry_run(args: argparse.Namespace) -> int:
    manifest_path = Path(args.manifest)
    manifest = load_manifest(manifest_path)
    seed, runs = build_runs(
        manifest, bases=args.bases, tasks=args.tasks,
        conditions=args.conditions, agents=args.agents,
        repeats=args.repeats, seed=args.seed,
    )
    summary = dry_run(manifest, manifest_path, runs, Path(args.out),
                      Path(args.repos_root) if args.repos_root else None)
    print(json.dumps({"seed": seed, **summary}, ensure_ascii=False, indent=2))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    manifest_path = Path(args.manifest)
    manifest = load_manifest(manifest_path)
    seed, runs = build_runs(
        manifest, bases=args.bases, tasks=args.tasks,
        conditions=args.conditions, agents=args.agents,
        repeats=args.repeats, seed=args.seed,
    )
    selected = runs
    if args.run_id:
        wanted = set(args.run_id)
        selected = [run for run in runs if run.run_id in wanted]
        missing = wanted - {run.run_id for run in selected}
        if missing:
            raise RunnerError(f"unknown run ids: {sorted(missing)}")
    if args.limit is not None:
        selected = selected[: args.limit]
    if not selected:
        raise RunnerError("no runs selected")
    if args.agent == "mock":
        bad = [run.run_id for run in selected if run.agent_id != "mock"]
        if bad:
            raise RunnerError(
                "mock execution needs runs planned with --agents mock; "
                f"got agents {sorted({run.agent_id for run in selected})}"
            )
        agent_mode = "mock"
    else:
        agent_mode = "real"
    results = []
    work_root = Path(args.work_dir)
    out = Path(args.summary_out) if args.summary_out else work_root / "summary.json"
    for run in selected:
        if args.resume:
            cached_path = opaque_run_dir(work_root, run.run_id) / "result.json"
            if cached_path.is_file():
                cached = json.loads(cached_path.read_text(encoding="utf-8"))
                if cached.get("run", {}).get("run_id") != run.run_id:
                    raise RunnerError(f"cached result run id mismatch: {cached_path}")
                results.append(cached)
                print(f"{run.run_id}: resumed status={cached['status']}")
                continue
        try:
            result = execute_run(
                manifest, manifest_path, run, Path(args.repos_root), work_root,
                agent_mode=agent_mode, agent_command=args.agent_command,
                execute_real=args.execute_real, run_tests=args.run_tests,
                sandbox=args.sandbox, timeout=args.timeout,
            )
        except QuotaLimitError as exc:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(summarize_results(results), ensure_ascii=False,
                                      indent=2), encoding="utf-8")
            print(f"quota limit: {exc}; completed {len(results)} runs, stopped",
                  file=sys.stderr)
            return 3
        results.append(result)
        print(f"{run.run_id}: status={result['status']} "
              f"new_gross_total={result['outcomes']['new_gross']['total']} "
              f"tests={result['tests']['status']}")
    summary = summarize_results(results)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out}")
    return 0


def _add_matrix_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--bases", nargs="+", default=None)
    parser.add_argument("--tasks", nargs="+", default=None)
    parser.add_argument("--conditions", nargs="+", default=None)
    parser.add_argument("--agents", nargs="+", default=None)
    parser.add_argument("--repeats", type=int, default=None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="write the seeded run schedule")
    _add_matrix_args(plan)
    plan.add_argument("--out", required=True)
    plan.set_defaults(func=cmd_plan)

    dry = sub.add_parser("dry-run", help="validate inputs and write prompts; no calls")
    _add_matrix_args(dry)
    dry.add_argument("--out", required=True)
    dry.add_argument("--repos-root", default=None)
    dry.set_defaults(func=cmd_dry_run)

    run = sub.add_parser("run", help="execute selected runs (mock or allowed real)")
    _add_matrix_args(run)
    run.add_argument("--repos-root", required=True)
    run.add_argument("--work-dir", required=True)
    run.add_argument("--run-id", action="append", default=None)
    run.add_argument("--limit", type=int, default=None)
    run.add_argument("--agent", choices=("mock", "real"), default="mock")
    run.add_argument("--agent-command", default=None)
    run.add_argument("--execute-real", action="store_true")
    run.add_argument("--resume", action="store_true")
    run.add_argument("--run-tests", action="store_true")
    run.add_argument("--sandbox", choices=("docker", "local"), default="docker")
    run.add_argument("--timeout", type=int, default=900)
    run.add_argument("--summary-out", default=None)
    run.set_defaults(func=cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (RunnerError, git_ops.GitError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
