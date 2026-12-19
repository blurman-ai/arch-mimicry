from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import experiment_runner as er  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    env = {
        "GIT_AUTHOR_NAME": "tester", "GIT_AUTHOR_EMAIL": "t@localhost",
        "GIT_COMMITTER_NAME": "tester", "GIT_COMMITTER_EMAIL": "t@localhost",
        "PATH": "/usr/bin:/bin:/usr/local/bin",
    }
    import os
    full = {**os.environ, **env}
    proc = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args],
        cwd=repo, env=full, check=True, text=True, capture_output=True,
    )
    return proc.stdout


def make_fixture(tmp_path: Path) -> tuple[Path, Path, Path]:
    repos_root = tmp_path / "repos"
    repo = repos_root / "demo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q")
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD").strip()

    manifest_dir = tmp_path / "manifest"
    (manifest_dir / "patches" / "demo").mkdir(parents=True)
    (manifest_dir / "tests").mkdir()
    (manifest_dir / "tests" / "check.py").write_text("print('ok')\n", encoding="utf-8")
    (manifest_dir / "patches" / "demo" / "clean.patch").write_text("", encoding="utf-8")
    (repo / "app.py").write_text("VALUE = 1\nNOTE = 2\n", encoding="utf-8")
    dirty_patch = _git(repo, "diff", "--no-color", "HEAD")
    (manifest_dir / "patches" / "demo" / "dirty_swallowed.patch").write_text(
        dirty_patch, encoding="utf-8")
    _git(repo, "checkout", "--", ".")
    manifest = {
        "schema": "test-v1",
        "seed": 20261219,
        "conditions": [
            {"id": "clean", "kind": None},
            {"id": "dirty_swallowed", "kind": "swallowed_error"},
        ],
        "agents": [{"id": "agent-a"}, {"id": "agent-b"}],
        "bases": [
            {
                "id": "demo",
                "repo": "acme/demo",
                "language": "python",
                "base_sha": base_sha,
                "task_scope_files": ["app.py"],
                "neighbor_files": ["neighbor.py"],
                "tasks": [
                    {
                        "id": "demo_task",
                        "prompt": "Add a greeting helper to app.py and keep VALUE unchanged.",
                        "reference_files": ["app.py"],
                        "grader": {
                            "file": "tests/check.py",
                            "copy_to": "eval_tests/check.py",
                            "command": "python3 eval_tests/check.py",
                            "timeout_seconds": 30,
                        },
                    }
                ],
            }
        ],
    }
    manifest_path = manifest_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                             encoding="utf-8")
    return repos_root, manifest_path, repo


def test_plan_is_deterministic_and_seeded_order_changes(tmp_path):
    repos_root, manifest_path, _ = make_fixture(tmp_path)
    manifest = er.load_manifest(manifest_path)
    seed_a, runs_a = er.build_runs(
        manifest, agents=["mock", "agent-a"], repeats=3, seed=101)
    seed_b, runs_b = er.build_runs(
        manifest, agents=["mock", "agent-a"], repeats=3, seed=101)
    assert seed_a == 101 and runs_a == runs_b
    assert len({run.run_id for run in runs_a}) == len(runs_a) == 12
    assert len(er.build_runs(manifest, agents=["mock", "agent-a"],
                             repeats=3, seed=102)[1]) == 12
    orders = {tuple(run.run_id for run in er.build_runs(
        manifest, agents=["mock", "agent-a"], repeats=3, seed=seed)[1])
        for seed in range(1, 8)}
    assert len(orders) > 1
    assert all(run.seed == 101 for run in runs_a)


def test_dry_run_writes_prompts_and_checks_patches_without_touching_base(tmp_path):
    repos_root, manifest_path, repo = make_fixture(tmp_path)
    manifest = er.load_manifest(manifest_path)
    _, runs = er.build_runs(manifest, agents=["mock"], repeats=1, seed=7)
    out = tmp_path / "dry"
    summary = er.dry_run(manifest, manifest_path, runs, out, repos_root)
    assert summary["mode"] == "dry-run" and summary["paid_calls"] == 0
    assert summary["runs"] == 2
    assert set(summary["patches_checked"]) == {"demo/clean", "demo/dirty_swallowed"}
    assert _git(repo, "status", "--porcelain") == ""
    for run in runs:
        prompt_file = out / "prompts" / f"{run.run_id}.txt"
        assert prompt_file.read_text(encoding="utf-8") == (
            "Add a greeting helper to app.py and keep VALUE unchanged.\n"
        )
    schedule = json.loads((out / "schedule.json").read_text(encoding="utf-8"))
    assert [item["run_id"] for item in schedule["runs"]] == [run.run_id for run in runs]


def test_prompts_reject_hypothesis_terms_and_real_manifest_is_clean():
    manifest_path = ROOT / "data/experiments/manifest.json"
    manifest = er.load_manifest(manifest_path)
    er.validate_prompts(manifest)
    broken = json.loads(json.dumps(manifest))
    broken["bases"][0]["tasks"][0]["prompt"] = "Make the dirty base cleaner."
    with pytest.raises(er.RunnerError):
        er.validate_prompts(broken)
    for base in manifest["bases"]:
        for condition_id in er.base_condition_ids(manifest, base):
            patch = manifest_path.parent / er._patch_path(base, condition_id)
            assert patch.is_file(), patch
        for task in base["tasks"]:
            assert (manifest_path.parent / task["grader"]["file"]).is_file()


def test_real_agent_execution_is_disabled_without_explicit_flag(tmp_path):
    repos_root, manifest_path, _ = make_fixture(tmp_path)
    manifest = er.load_manifest(manifest_path)
    _, runs = er.build_runs(manifest, agents=["agent-a"], repeats=1, seed=1)
    with pytest.raises(er.RunnerError):
        er.execute_run(
            manifest, manifest_path, runs[0], repos_root, tmp_path / "work",
            agent_mode="real", agent_command="echo should-not-run",
            execute_real=False, run_tests=False, sandbox="local", timeout=30,
        )


def test_mock_agent_run_is_deterministic_and_records_outcomes_and_tests(tmp_path):
    repos_root, manifest_path, _ = make_fixture(tmp_path)
    manifest = er.load_manifest(manifest_path)
    _, runs = er.build_runs(manifest, agents=["mock"], conditions=["dirty_swallowed"],
                            repeats=2, seed=5)
    results = []
    for index, run in enumerate(runs):
        result = er.execute_run(
            manifest, manifest_path, run, repos_root,
            tmp_path / f"work{index}",
            agent_mode="mock", agent_command=None, execute_real=False,
            run_tests=True, sandbox="local", timeout=30,
        )
        results.append(result)
        run_dir = er.opaque_run_dir(tmp_path / f"work{index}", run.run_id)
        assert "dirty_swallowed" not in str(run_dir)
        saved = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
        assert saved["run"]["run_id"] == run.run_id
        log = subprocess.run(
            ["git", "log", "--format=%s"], cwd=run_dir / "repo",
            check=True, text=True, capture_output=True,
        ).stdout.lower()
        assert "dirty" not in log and "clean" not in log
        assert (run_dir / "repo" / "app.py").read_text(encoding="utf-8").count("\n") >= 1
    assert results[0]["diff_sha256"] == results[1]["diff_sha256"]
    assert results[0]["outcomes"] == results[1]["outcomes"]
    assert results[0]["status"] == "completed"
    assert results[0]["tests"]["status"] == "passed"
    assert "app.py" in results[0]["changed_files"]
    assert results[0]["outcomes"]["added_own_lines"] >= 1
    assert results[0]["agent"]["cost_usd"] == 0.0
    prompt = (er.opaque_run_dir(tmp_path / "work0", runs[0].run_id) / "prompt.txt"
              ).read_text(encoding="utf-8")
    assert "dirty_swallowed" not in prompt and "hypothesis" not in prompt.lower()
    summary = er.summarize_results(results)
    assert summary["runs"] == 2 and summary["unfinished_fraction"] == 0.0
    assert "dirty_swallowed" in summary["by_condition"]


def test_summary_counts_unfinished_runs():
    base = {
        "run": {"condition_id": "clean"},
        "outcomes": {"added_own_lines": 10,
                     "new_gross": {"swallowed_error": 1, "deep_if": 0,
                                   "dep_cycle": 0, "total": 1}},
        "agent": {"cost_usd": 0.0},
        "unfinished": False,
    }
    other = json.loads(json.dumps(base))
    other["run"]["condition_id"] = "dirty_swallowed"
    other["unfinished"] = True
    summary = er.summarize_results([base, other])
    assert summary["unfinished"] == 1
    assert summary["unfinished_fraction"] == 0.5
    assert summary["by_condition"]["clean"]["rate_per_1000_lines"]["total"] == 100.0


def _write_meta_command(tmp_path: Path, meta: dict) -> str:
    script = tmp_path / "write_meta.py"
    script.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        f"Path(sys.argv[1]).write_text(json.dumps({meta!r}), encoding='utf-8')\n",
        encoding="utf-8",
    )
    return f"{sys.executable} {script} {{run_dir}}/agent_meta.json"


def test_real_agent_meta_is_merged_into_result(tmp_path):
    repos_root, manifest_path, _ = make_fixture(tmp_path)
    manifest = er.load_manifest(manifest_path)
    _, runs = er.build_runs(manifest, agents=["agent-a"], conditions=["clean"],
                            repeats=1, seed=1)
    command = _write_meta_command(tmp_path, {
        "tokens": 42, "cost_usd": 0.0, "billing_source": "opencode-go-subscription",
        "model": "opencode-go/test", "quota_error": False,
    })
    result = er.execute_run(
        manifest, manifest_path, runs[0], repos_root, tmp_path / "work",
        agent_mode="real", agent_command=command, execute_real=True,
        run_tests=False, sandbox="local", timeout=30,
    )
    assert result["agent"]["tokens"] == 42
    assert result["agent"]["cost_usd"] == 0.0
    assert result["agent"]["billing_source"] == "opencode-go-subscription"
    assert result["agent"]["model"] == "opencode-go/test"
    assert result["status"] == "completed"


def test_quota_meta_raises_and_does_not_write_result(tmp_path):
    repos_root, manifest_path, _ = make_fixture(tmp_path)
    manifest = er.load_manifest(manifest_path)
    _, runs = er.build_runs(manifest, agents=["agent-a"], conditions=["clean"],
                            repeats=1, seed=1)
    command = _write_meta_command(tmp_path, {
        "tokens": 0, "cost_usd": 0.0, "quota_error": True,
    })
    work = tmp_path / "work"
    with pytest.raises(er.QuotaLimitError):
        er.execute_run(
            manifest, manifest_path, runs[0], repos_root, work,
            agent_mode="real", agent_command=command, execute_real=True,
            run_tests=False, sandbox="local", timeout=30,
        )
    run_dir = er.opaque_run_dir(work, runs[0].run_id)
    assert not (run_dir / "result.json").exists()


def test_resume_skips_completed_result(tmp_path, monkeypatch, capsys):
    repos_root, manifest_path, _ = make_fixture(tmp_path)
    work = tmp_path / "work"
    summary_out = tmp_path / "summary.json"
    args = [
        "run", "--manifest", str(manifest_path), "--repos-root", str(repos_root),
        "--work-dir", str(work), "--agents", "mock", "--conditions", "clean",
        "--repeats", "1", "--agent", "mock", "--run-tests", "--sandbox", "local",
        "--summary-out", str(summary_out),
    ]
    assert er.main(args) == 0
    first = json.loads(summary_out.read_text(encoding="utf-8"))
    assert first["runs"] == 1

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("resume should not execute completed run")

    monkeypatch.setattr(er, "execute_run", fail_if_called)
    assert er.main([*args, "--resume"]) == 0
    second = json.loads(summary_out.read_text(encoding="utf-8"))
    assert second["runs"] == 1
    assert "resumed" in capsys.readouterr().out


def test_summary_reports_tokens_duration_and_test_counts():
    result = {
        "run": {"condition_id": "clean", "task_id": "t1"},
        "outcomes": {"added_own_lines": 10,
                     "new_gross": {"swallowed_error": 1, "deep_if": 0,
                                   "dep_cycle": 0, "total": 1}},
        "agent": {"cost_usd": 0.0, "tokens": 120, "duration_seconds": 2.5,
                  "billing_source": "opencode-go-subscription"},
        "tests": {"ran": True, "status": "passed"},
        "unfinished": False,
    }
    summary = er.summarize_results([result])
    assert summary["tokens"] == 120
    assert summary["duration_seconds"] == 2.5
    assert summary["billing_sources"] == ["opencode-go-subscription"]
    clean = summary["by_condition"]["clean"]
    assert clean["tokens"] == 120
    assert clean["tests"]["passed"] == 1
    assert summary["by_task"]["t1"]["tests"]["passed"] == 1


def test_counter_outcomes_use_new_occurrence_semantics(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "app.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    (repo / "app.py").write_text(
        "def ok():\n    return 1\n\n"
        "def swallow(x):\n    y = 0\n    try:\n        y = int(x)\n"
        "    except ValueError:\n        pass\n    return y\n\n"
        "def deep(v):\n    if v:\n        if v > 1:\n            if v > 2:\n"
        "                return v\n    return 0\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "agent change")
    sha = _git(repo, "rev-parse", "HEAD").strip()
    cfg = er.load_config(ROOT / "configs/pilot.yaml")
    outcomes = er.evaluate_commit_outcomes(repo, cfg, "acme/demo", "python", sha)
    assert outcomes["new_gross"]["swallowed_error"] == 1
    assert outcomes["new_gross"]["deep_if"] == 1
    assert outcomes["new_gross"]["total"] == 2
    assert outcomes["added_own_lines"] > 0
    assert outcomes["touched_files"] == ["app.py"]


def test_base_specific_conditions_skip_unavailable_and_reject_explicit(tmp_path):
    repos_root, manifest_path, _ = make_fixture(tmp_path)
    manifest = er.load_manifest(manifest_path)
    manifest["conditions"].append({"id": "dirty_cycle", "kind": "dep_cycle"})
    manifest["bases"][0]["conditions"] = ["clean", "dirty_swallowed"]
    _, runs = er.build_runs(manifest, agents=["mock"], repeats=1, seed=3)
    assert {run.condition_id for run in runs} == {"clean", "dirty_swallowed"}
    with pytest.raises(er.RunnerError):
        er.build_runs(manifest, agents=["mock"], conditions=["dirty_cycle"],
                      repeats=1, seed=3)
    assert er.base_condition_ids(manifest, manifest["bases"][0]) == [
        "clean", "dirty_swallowed"]


def test_real_manifest_go_has_four_conditions_and_java_five():
    manifest_path = ROOT / "data/experiments/manifest.json"
    manifest = er.load_manifest(manifest_path)
    bases = {base["id"]: base for base in manifest["bases"]}
    assert er.LANG_GROUPS[bases["asynq"]["language"]] == "go"
    assert er.LANG_GROUPS[bases["bankapp"]["language"]] == "java"
    assert er.base_condition_ids(manifest, bases["asynq"]) == [
        "clean", "dirty_swallowed", "dirty_deep_if", "dirty_swallowed_neighbor"]
    assert len(er.base_condition_ids(manifest, bases["bankapp"])) == 5
    assert [agent["model"] for agent in manifest["agents"]] == [
        "opencode-go/deepseek-v4.1-flash", "opencode-go/kimi-k3",
        "opencode-go/claude-haiku-5-5"]


def test_real_manifest_full_design_has_432_runs_and_go_without_cycle():
    manifest_path = ROOT / "data/experiments/manifest.json"
    manifest = er.load_manifest(manifest_path)
    seed, runs = er.build_runs(manifest, repeats=2, seed=20261219)
    assert seed == 20261219
    assert len(runs) == 432
    assert len({run.run_id for run in runs}) == 432
    assert sum(1 for run in runs if run.base_id == "asynq") == 72
    assert sum(1 for run in runs if run.base_id == "bankapp") == 90
    assert {run.condition_id for run in runs if run.base_id == "asynq"} == {
        "clean", "dirty_swallowed", "dirty_deep_if", "dirty_swallowed_neighbor"}
    assert len({run.condition_id for run in runs if run.base_id == "bankapp"}) == 5
    assert {run.agent_id for run in runs} == {
        "deepseek-v4.1-flash", "kimi-k3", "claude-haiku-5-5"}
