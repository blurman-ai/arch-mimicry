from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load():
    path = ROOT / "reports" / "mimicry" / "jev_precedent_ab_2026-12-19.py"
    spec = importlib.util.spec_from_file_location("jev_precedent_ab", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["jev_precedent_ab"] = mod
    spec.loader.exec_module(mod)
    return mod


AB = _load()
PF = AB.PF
JUDGE = PF.jev_judge

PAIR_COLUMNS = [
    "version", "seed", "pair_id", "kind", "language", "attribution_role",
    "repo_id", "full_name", "sha", "parent_sha", "committed_at",
    "new_path", "new_line", "new_block_line", "new_block_end_line",
    "new_fingerprint", "new_size", "new_code", "local_distance", "local_scope",
    "precedent_path", "precedent_line", "precedent_block_line",
    "precedent_block_end_line", "precedent_fingerprint", "precedent_size",
    "fingerprint_in_parent", "precedent_code", "null_repo_id", "null_full_name",
    "null_head_sha", "null_path", "null_line", "null_block_line",
    "null_block_end_line", "null_fingerprint", "null_size", "null_distance",
    "closer_than_null", "null_code", "human_label", "human_comment",
    "agent_review_label", "agent_review_note",
]


def _pairs(path: Path) -> None:
    rows = [
        {
            "version": "precedent-pairs-v1", "seed": "20261219", "pair_id": "1",
            "kind": "deep_if", "language": "ts", "attribution_role": "direct_agent",
            "repo_id": "1", "full_name": "o/r", "sha": "a" * 40, "parent_sha": "b" * 40,
            "committed_at": "2026-01-01T00:00:00Z", "new_path": "src/a.ts",
            "new_line": "1", "new_block_line": "1", "new_block_end_line": "2",
            "new_fingerprint": "nf", "new_size": "10", "new_code": "if (a) {\n  if (b) {}\n}",
            "local_distance": "0.200000", "local_scope": "file",
            "precedent_path": "src/b.ts", "precedent_line": "1",
            "precedent_block_line": "1", "precedent_block_end_line": "2",
            "precedent_fingerprint": "pf", "precedent_size": "10",
            "fingerprint_in_parent": "0", "precedent_code": "if (x) {\n}",
            "null_repo_id": "2", "null_full_name": "x/y", "null_head_sha": "c" * 40,
            "null_path": "lib/c.ts", "null_line": "5", "null_block_line": "5",
            "null_block_end_line": "6", "null_fingerprint": "pf2", "null_size": "11",
            "null_distance": "0.500000", "closer_than_null": "1",
            "null_code": "if (z) {\n}",
            "human_label": "", "human_comment": "",
            "agent_review_label": "not_copy", "agent_review_note": "note",
        },
        {
            "version": "precedent-pairs-v1", "seed": "20261219", "pair_id": "2",
            "kind": "swallowed_error", "language": "python", "attribution_role": "direct_agent",
            "repo_id": "1", "full_name": "o/r", "sha": "d" * 40, "parent_sha": "e" * 40,
            "committed_at": "2026-01-02T00:00:00Z", "new_path": "a.py",
            "new_line": "1", "new_block_line": "1", "new_block_end_line": "2",
            "new_fingerprint": "nf2", "new_size": "10", "new_code": "try:\n    run()\nexcept:\n    pass",
            "local_distance": "0.600000", "local_scope": "repo",
            "precedent_path": "b.py", "precedent_line": "1",
            "precedent_block_line": "1", "precedent_block_end_line": "2",
            "precedent_fingerprint": "pf3", "precedent_size": "10",
            "fingerprint_in_parent": "0", "precedent_code": "try:\n    x()\nexcept:\n    pass",
            "null_repo_id": "2", "null_full_name": "x/y", "null_head_sha": "f" * 40,
            "null_path": "c.py", "null_line": "5", "null_block_line": "5",
            "null_block_end_line": "6", "null_fingerprint": "pf4", "null_size": "11",
            "null_distance": "0.300000", "closer_than_null": "0",
            "null_code": "try:\n    y()\nexcept:\n    pass",
            "human_label": "", "human_comment": "",
            "agent_review_label": "copy", "agent_review_note": "note",
        },
    ]
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=PAIR_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def test_option_order_is_seeded_and_prompt_swaps(tmp_path, monkeypatch):
    monkeypatch.delenv("JEV_GO_API_KEY", raising=False)
    _pairs(tmp_path / "pairs.csv")
    rows = AB._read_csv(tmp_path / "pairs.csv")
    first = [AB.option_order(row) for row in rows]
    second = [AB.option_order(dict(row)) for row in rows]
    assert first == second
    row = rows[0]
    a = AB.build_ab_prompt(row, True)
    b = AB.build_ab_prompt(row, False)
    assert "if (a) {" in a and "Fragment A" in a and "Fragment B" in a
    assert a != b
    # first fragment after Fragment A is the local precedent when A=local
    assert a.index("if (x) {") < a.index("if (z) {")
    assert b.index("if (z) {") < b.index("if (x) {")


def test_run_saves_answers_and_keeps_pairs_untouched(tmp_path, monkeypatch):
    for name in ("JEV_GO_API_KEY", "JEV_API_KEY", "OPENCODE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    key_file = tmp_path / "jev.env"
    key_file.write_text("JEV_GO_API_KEY=test-key\n", encoding="utf-8")
    pairs = tmp_path / "pairs.csv"
    _pairs(pairs)
    before = pairs.read_bytes()
    answers = tmp_path / "answers.jsonl"
    calls = {"n": 0}

    def fake_call(prompt, key, timeout, *, provider, max_attempts, questions):
        calls["n"] += 1
        return {
            "answers": {"verdict": {"type": "choice", "choice": "A",
                                    "probabilities": {"A": 0.8, "B": 0.2}}},
            "usage": {"input_tokens": 50, "output_tokens": 2, "cost": 0,
                      "opencode": {"billing_source": "go"}},
        }, {"attempts": 1, "retries": [], "latency_ms": 4.0, "request_ms": 4.0}

    monkeypatch.setattr(JUDGE, "call_with_meta", fake_call)
    args = SimpleNamespace(
        pairs=str(pairs), answers=str(answers),
        cache_dir=str(tmp_path / "cache"), provider="opencode-go-1.16",
        key_file=str(key_file), timeout=30.0, max_attempts=1, max_calls=None,
    )
    assert AB.cmd_run(args) == 0
    assert calls["n"] == 2
    assert pairs.read_bytes() == before
    records = [json.loads(line) for line in answers.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 2
    for record in records:
        assert record["choice"] == "A"
        assert record["chosen_source"] == ("local" if record["a_is_local"] else "null")
        assert record["prompt_sha256"]
    assert all("test-key" not in line for line in answers.read_text(encoding="utf-8").splitlines())
    assert AB.cmd_run(args) == 0
    assert calls["n"] == 2  # answers file and cache resume without new calls

    counts = AB._agreement(records, AB._read_csv(pairs))
    assert counts["prefers_local"] == 1 and counts["prefers_null"] == 1
    report = AB.render_report(pairs, answers)
    assert "заполнено человеком **0** из 2" in report
    assert "15/20" not in report
    assert "Выбран локальный прецедент" in report


def test_run_stops_on_429(tmp_path, monkeypatch):
    for name in ("JEV_GO_API_KEY", "JEV_API_KEY", "OPENCODE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    key_file = tmp_path / "jev.env"
    key_file.write_text("JEV_GO_API_KEY=test-key\n", encoding="utf-8")
    pairs = tmp_path / "pairs.csv"
    _pairs(pairs)
    answers = tmp_path / "answers.jsonl"
    calls = {"n": 0}

    def call_429(prompt, key, timeout, *, provider, max_attempts, questions):
        calls["n"] += 1
        raise JUDGE.RequestError("http_429", attempts=1, retries=["http_429"],
                                 latency_ms=1.0)

    monkeypatch.setattr(JUDGE, "call_with_meta", call_429)
    args = SimpleNamespace(
        pairs=str(pairs), answers=str(answers),
        cache_dir=str(tmp_path / "cache"), provider="opencode-go-1.16",
        key_file=str(key_file), timeout=30.0, max_attempts=1, max_calls=None,
    )
    assert AB.cmd_run(args) == 1
    assert calls["n"] == 1
    assert answers.read_text(encoding="utf-8") == ""
