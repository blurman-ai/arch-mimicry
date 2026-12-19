from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from archmimicry.config import load_config
from archmimicry.semantic import context as context_mod
from archmimicry.semantic.config import load_semantic_config
from archmimicry.semantic.redact import redact_secrets, secret_like_path_reason

ROOT = Path(__file__).resolve().parents[1]


def _git(repo: Path, args: list[str], env: dict[str, str] | None = None) -> str:
    full_env = dict(os.environ)
    full_env.update(env or {})
    out = subprocess.run(
        ["git", *args], cwd=repo, env=full_env, check=True,
        capture_output=True, text=True,
    )
    return out.stdout.strip()


def _row(sha: str, touched_loc: int, *, role: str = "direct_agent") -> dict[str, str]:
    row = {
        "repo_id": "101", "full_name": "acme/demo", "sha": sha,
        "committed_at": "2026-12-19T00:00:00Z", "lang_group": "python",
        "attribution_role": role, "added_own_lines": "5", "files_touched": "1",
        "touched_loc": str(touched_loc),
        "density_swallowed_error": "1.5", "density_deep_if": "2.5",
        "density_dep_cycle": "0.0",
        "new_gross_swallowed_error": "1", "new_gross_deep_if": "0",
        "new_gross_dep_cycle": "0",
    }
    for ring in ("func", "file", "dir", "repo"):
        for kind in ("swallowed_error", "deep_if", "dep_cycle"):
            row[f"density_{ring}_{kind}"] = "1.0"
    return row


def _make_repo(repo: Path) -> tuple[str, int]:
    repo.mkdir()
    _git(repo, ["init", "-q", "-b", "main"])
    _git(repo, ["config", "user.name", "Hidden Author"])
    _git(repo, ["config", "user.email", "hidden-author@example.com"])
    (repo / "src").mkdir()
    app = (
        "API_KEY = \"sk-PARENTSECRET1234567890\"\n"
        "def target(x):\n"
        "    return x\n"
    )
    neighbor = "\n".join(f"def neighbor_{i}(x):\n    return x + {i}" for i in range(40)) + "\n"
    (repo / "src" / "app.py").write_text(app, encoding="utf-8")
    (repo / "src" / "neighbor.py").write_text(neighbor, encoding="utf-8")
    (repo / ".env").write_text("TOKEN=parent-value\n", encoding="utf-8")
    ts = "2026-12-18T00:00:00 +0000"
    env = {"GIT_AUTHOR_DATE": ts, "GIT_COMMITTER_DATE": ts}
    _git(repo, ["add", "-A"], env=env)
    _git(repo, ["commit", "-q", "-m", "initial parent subject"], env=env)
    parent = _git(repo, ["rev-parse", "HEAD"])
    touched_loc = sum(1 for line in app.splitlines() if line.strip())
    added = ["API_KEY = \"sk-CHILDSECRET1234567890\"", "def changed(x):", "    return x + 1"]
    added += [f"    value_{i} = 'long_literal_value_{i:04d}_' + str({i})" for i in range(120)]
    modified = "".join(line + "\n" for line in added) + app
    (repo / "src" / "app.py").write_text(modified, encoding="utf-8")
    (repo / ".env").write_text("TOKEN=sk-DOTENVSECRET1234567890\n", encoding="utf-8")
    _git(repo, ["add", "-A"], env=env)
    _git(repo, ["commit", "-q", "-m", "change app"], env=env)
    sha = _git(repo, ["rev-parse", "HEAD"])
    return sha, touched_loc


def test_context_blocks_limits_hash_and_secret_sanitizing(tmp_path: Path):
    repo = tmp_path / "repo"
    sha, touched_loc = _make_repo(repo)
    cfg = load_semantic_config(ROOT / "configs" / "semantic.yaml")
    pilot_cfg = load_config(ROOT / "configs" / "pilot.yaml")
    row = _row(sha, touched_loc)
    doc = context_mod.build_context(cfg, pilot_cfg, repo, row)
    assert context_mod.validate_context_document(doc) == doc
    assert doc["parent_sha"] and doc["parent_sha"] != sha
    ids = [block["block_id"] for block in doc["blocks"]]
    assert ids[0] == "meta" and ids[1] == "signals"
    assert "diff:src/app.py" in ids
    assert "base:src/app.py" in ids
    assert any(block_id.startswith("neighbor:src/") for block_id in ids)
    assert "history" in ids
    assert doc["total_chars"] <= cfg.context.max_chars
    assert doc["estimated_tokens"] <= cfg.context.max_estimated_tokens
    assert doc["exclusions"] == [{"path": ".env", "reason": "dotenv_file"}]
    assert doc["truncations"], "long diff should hit the per-block or global limit"
    serialized = json.dumps(doc, ensure_ascii=False)
    for forbidden in (
        "sk-CHILDSECRET", "sk-PARENTSECRET", "sk-DOTENVSECRET", "DOTENVSECRET",
        "Hidden Author", "hidden-author@example.com",
    ):
        assert forbidden not in serialized
    assert "initial parent subject" in serialized
    assert "new_gross_swallowed_error" not in serialized
    neighbor_blocks = [b for b in doc["blocks"] if b["type"] == "neighbor"]
    assert neighbor_blocks and neighbor_blocks[0]["line_end"] <= cfg.context.max_neighbor_lines
    again = context_mod.build_context(cfg, pilot_cfg, repo, row)
    assert again["context_hash"] == doc["context_hash"]

    changed = context_mod.build_context(cfg, pilot_cfg, repo, _row(sha, touched_loc + 1))
    assert changed["context_hash"] != doc["context_hash"]
    tampered_blocks = [{**doc["blocks"][0], "content": "changed"}] + doc["blocks"][1:]
    tampered = {
        **doc,
        "blocks": tampered_blocks,
        "total_chars": sum(len(block["content"]) for block in tampered_blocks),
    }
    with pytest.raises(context_mod.ContextError, match="context_hash"):
        context_mod.validate_context_document(tampered)


def test_context_rejects_bad_rows_and_uses_own_code_limits(tmp_path: Path):
    repo = tmp_path / "repo"
    sha, touched_loc = _make_repo(repo)
    cfg = load_semantic_config(ROOT / "configs" / "semantic.yaml")
    pilot_cfg = load_config(ROOT / "configs" / "pilot.yaml")
    row = _row(sha, touched_loc)
    missing = dict(row)
    missing.pop("density_deep_if")
    with pytest.raises(context_mod.ContextError, match="missing required column"):
        context_mod.build_context(cfg, pilot_cfg, repo, missing)
    limited = cfg.__class__(**{
        **cfg.__dict__,
        "context": cfg.context.__class__(**{**cfg.context.__dict__, "max_files": 1}),
    })
    doc = context_mod.build_context(limited, pilot_cfg, repo, row)
    assert len([b for b in doc["blocks"] if b["type"] in ("diff", "base")]) <= 2
    assert all(b["path"] == "src/app.py" for b in doc["blocks"] if b["type"] in ("diff", "base"))


def test_secret_helpers_and_context_export_roundtrip(tmp_path: Path):
    assert secret_like_path_reason(".env") == "dotenv_file"
    assert secret_like_path_reason("deploy/id_rsa") == "private_key_name"
    assert secret_like_path_reason("certs/server.pem") == "secret_extension"
    assert secret_like_path_reason("src/secrets_loader.py") is None
    text = 'Authorization: Bearer supersecrettoken12345\npassword = "hunter2!"\nurl=https://u:p@host/x'
    redacted = redact_secrets(text)
    assert "supersecrettoken" not in redacted
    assert "hunter2" not in redacted
    assert "u:p@" not in redacted
    assert "[REDACTED]" in redacted

    repo = tmp_path / "repo"
    sha, touched_loc = _make_repo(repo)
    cfg = load_semantic_config(ROOT / "configs" / "semantic.yaml")
    pilot_cfg = load_config(ROOT / "configs" / "pilot.yaml")
    doc = context_mod.build_context(cfg, pilot_cfg, repo, _row(sha, touched_loc))
    entry = {"annotation_id": "S001", "repo_id": 101, "full_name": "acme/demo",
             "sha": sha, "attribution_role": "direct_agent", "context": doc}
    path = tmp_path / "contexts.jsonl"
    from archmimicry.semantic.sampling import load_contexts_jsonl, write_contexts_jsonl
    write_contexts_jsonl(path, [entry])
    loaded = load_contexts_jsonl(path)
    assert loaded["S001"]["context"]["context_hash"] == doc["context_hash"]
