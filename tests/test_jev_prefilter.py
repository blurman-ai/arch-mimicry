from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    import sys

    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


PF = _load("jev_prefilter", ROOT / "scripts" / "jev_prefilter.py")
JUDGE = PF.jev_judge


def _answer(choice: str, probs: dict[str, float]) -> dict:
    return {
        "answers": {"verdict": {"type": "choice", "choice": choice, "probabilities": probs}},
        "usage": {
            "input_tokens": 100, "output_tokens": 5, "cost": 0,
            "opencode": {"billing_source": "go"},
        },
    }


def test_cards_load_and_broken_card_is_refused(tmp_path):
    cards = PF.load_cards()
    assert set(cards.cards) == set(PF.KINDS)
    assert "## Procedure" not in cards.procedure or "Search" not in cards.procedure
    prompt = PF.build_kind_prompt(
        cards, "swallowed_error",
        PF.Material(
            commit_message="Fix parser",
            own_diff="+    except ValueError:\n+        pass\n",
            before="try:\n    run()\nexcept ValueError:\n    log()\n",
            after="try:\n    run()\nexcept ValueError:\n    pass\n",
            path="app/loader.py", before_range="1-5 of 10", after_range="1-5 of 10",
        ),
    )
    for expected in (
        "K1. Swallowed error", "**Dirty if:**", "Commit message", "Fix parser",
        "Own-code diff lines", "Fragment before the change", "Fragment after the change",
        "app/loader.py", "except ValueError", "dirty, clean, unclear",
    ):
        assert expected in prompt
    missing = tmp_path / "broken.md"
    original = PF.DEFAULT_CARDS.read_text(encoding="utf-8")
    missing.write_text(original.replace("**Dirty if:**", "**Verdict:**", 1), encoding="utf-8")
    with pytest.raises(ValueError, match="Dirty if"):
        PF.load_cards(missing)


def test_message_cleaning_and_fragment_window():
    assert PF.clean_message(
        "Fix load\n\nCo-authored-by: Bot <bot@example.com>\nSigned-off-by: A <a@b.io>\nUser a@b.io"
    ) == "Fix load\n\nUser <email>"
    text = "\n".join(f"line {i}" for i in range(1, 201))
    snippet, label = PF.fragment_slice(text, 100, 105)
    assert "line 88" in snippet and "line 117" in snippet
    assert "line 87" not in snippet
    assert label == "88-117 of 200"
    assert PF.fragment_slice(None, 1, 1) == ("(file did not exist before this change)", "")


def test_client_caches_and_stops_on_429(tmp_path, monkeypatch):
    for name in ("JEV_GO_API_KEY", "JEV_API_KEY", "OPENCODE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    key_file = tmp_path / "jev.env"
    key_file.write_text("JEV_GO_API_KEY=secret-test-key\n", encoding="utf-8")
    cache_dir = tmp_path / "cache"
    seen: list[tuple[str, str, dict | None]] = []

    def fake_caller(prompt, key, timeout, questions):
        seen.append((prompt, key, questions))
        return _answer("dirty", {"dirty": 0.91, "clean": 0.07, "unclear": 0.02}), {
            "attempts": 1, "retries": [], "latency_ms": 12.0, "request_ms": 11.0,
        }

    client = PF.JevClient("opencode-go-1.16", cache_dir=cache_dir, key_file=key_file,
                          caller=fake_caller)
    first = client.ask("prompt one")
    second = client.ask("prompt one")
    assert first["choice"] == "dirty" and first["cached"] is False
    assert second["cached"] is True
    assert len(seen) == 1 and seen[0][1] == "secret-test-key"
    assert client.live_calls == 1 and client.cache_hits == 1
    for path in (cache_dir / "responses.jsonl", cache_dir / "stats.jsonl"):
        text = path.read_text(encoding="utf-8")
        assert "secret-test-key" not in text
        assert "prompt one" not in text

    def raise_429(prompt, key, timeout, questions):
        raise JUDGE.RequestError("http_429", attempts=1, retries=["http_429"],
                                 latency_ms=3.0)

    stopped = PF.JevClient("opencode-go-1.16", cache_dir=tmp_path / "cache2",
                           key_file=key_file, caller=raise_429)
    assert stopped.ask("prompt two") is None
    assert stopped.stop_reason == "http_429"
    assert stopped.ask("prompt three") is None
    assert stopped.live_calls == 1 and stopped.error_calls == 1


def test_label_updates_sheet_from_cache_and_stops_on_429(tmp_path, monkeypatch):
    for name in ("JEV_GO_API_KEY", "JEV_API_KEY", "OPENCODE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    key_file = tmp_path / "jev.env"
    key_file.write_text("JEV_GO_API_KEY=test-key\n", encoding="utf-8")
    sheet = tmp_path / "sheet.csv"
    columns = PF.SHEET_COLUMNS
    rows = []
    for i, kind in enumerate(("swallowed_error", "deep_if"), 1):
        rows.append({col: "" for col in columns} | {
            "annotation_id": f"kpref-{i:03d}", "stratum": kind, "kind": kind,
            "human_label": "", "comment": "human will fill",
        })
    PF._write_csv(sheet, columns, rows)
    prompts = tmp_path / "prompts.jsonl"
    with prompts.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps({
                "annotation_id": row["annotation_id"], "kind": row["kind"],
                "prompt": f"prompt for {row['annotation_id']}",
            }) + "\n")

    calls = {"n": 0}

    def fake_call(prompt, key, timeout, *, provider, max_attempts, questions):
        calls["n"] += 1
        return _answer("clean", {"dirty": 0.05, "clean": 0.9, "unclear": 0.05}), {
            "attempts": 1, "retries": [], "latency_ms": 5.0, "request_ms": 5.0,
        }

    monkeypatch.setattr(JUDGE, "call_with_meta", fake_call)
    args = SimpleNamespace(
        sheet=str(sheet), prompts=str(prompts), cache_dir=str(tmp_path / "cache"),
        provider="opencode-go-1.16", key_file=str(key_file), timeout=30.0,
        max_attempts=1, max_calls=None, dry_run=False,
    )
    assert PF.cmd_label(args) == 0
    out = list(csv.DictReader(sheet.open(encoding="utf-8")))
    assert calls["n"] == 2
    assert all(row["model_label"] == "clean" and row["model_score"] == "0.0500" for row in out)
    assert all(row["human_label"] == "" for row in out)
    assert PF.cmd_label(args) == 0
    assert calls["n"] == 2  # second run from cache

    def call_429(prompt, key, timeout, *, provider, max_attempts, questions):
        calls["n"] += 1
        raise JUDGE.RequestError("http_429", attempts=1, retries=["http_429"], latency_ms=1.0)

    monkeypatch.setattr(JUDGE, "call_with_meta", call_429)
    sheet2 = tmp_path / "sheet2.csv"
    PF._write_csv(sheet2, columns, rows)
    args2 = SimpleNamespace(**{**vars(args), "sheet": str(sheet2),
                               "cache_dir": str(tmp_path / "cache_429")})
    assert PF.cmd_label(args2) == 1
    out2 = list(csv.DictReader(sheet2.open(encoding="utf-8")))
    assert calls["n"] == 3  # one call total before stopping, not two rows
    assert all(row["model_label"] == "" for row in out2)


def test_eval_uses_only_human_label_and_prints_blocked(tmp_path, capsys):
    columns = PF.SHEET_COLUMNS
    base = {col: "" for col in columns}
    rows = [
        base | {"annotation_id": "a1", "kind": "swallowed_error",
                "model_label": "dirty", "model_score": "0.9", "model_p_clean": "0.05",
                "human_label": ""},
        base | {"annotation_id": "a2", "kind": "deep_if",
                "model_label": "clean", "model_score": "0.1", "model_p_clean": "0.9",
                "human_label": ""},
    ]
    sheet = tmp_path / "sheet.csv"
    PF._write_csv(sheet, columns, rows)
    assert PF.cmd_eval(SimpleNamespace(sheet=[str(sheet)], threshold=0.85)) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].startswith("BLOCKED:")
    assert "n=0" in out
    assert "model_label/agent_review_*" in out
    results = PF.evaluate_rows(rows, 0.85)
    assert results["swallowed_error"]["labeled"] == 0
    assert results["swallowed_error"]["auc"] is None


def test_eval_metrics_and_label_validation():
    rows = [
        {"annotation_id": "d1", "kind": "swallowed_error", "human_label": "dirty",
         "model_score": "0.9", "model_p_clean": "0.05", "model_label": "dirty"},
        {"annotation_id": "d2", "kind": "swallowed_error", "human_label": "dirty",
         "model_score": "0.8", "model_p_clean": "0.90", "model_label": "clean"},
        {"annotation_id": "c1", "kind": "swallowed_error", "human_label": "clean",
         "model_score": "0.2", "model_p_clean": "0.10", "model_label": "dirty"},
        {"annotation_id": "c2", "kind": "swallowed_error", "human_label": "clean",
         "model_score": "0.1", "model_p_clean": "0.95", "model_label": "clean"},
        {"annotation_id": "u1", "kind": "swallowed_error", "human_label": "unclear",
         "model_score": "0.5", "model_p_clean": "0.5", "model_label": "unclear"},
    ]
    result = PF.evaluate_rows(rows, 0.85)["swallowed_error"]
    assert result["labeled"] == 5 and result["decisive"] == 4
    assert result["dirty"] == 2 and result["clean"] == 2 and result["unclear"] == 1
    assert result["auc"] == pytest.approx(1.0)
    assert result["recall"] == pytest.approx(0.5)
    assert result["false"] == pytest.approx(0.5)
    assert result["dropped"] == pytest.approx(0.5)
    assert result["dirty_dropped"] == pytest.approx(0.5)
    assert result["clean_dropped"] == pytest.approx(0.5)
    assert result["judge_false"] == pytest.approx(0.5)
    assert PF.mann_whitney_auc([0.5, 0.5], [1, 1]) is None
    assert PF.mann_whitney_auc([0.5, 0.5], [1, 0]) == 0.5

    bad = [dict(rows[0], human_label="maybe")]
    with pytest.raises(ValueError, match="unknown human_label"):
        PF.evaluate_rows(bad, 0.85)
    missing = [dict(rows[0], model_p_clean="")]
    with pytest.raises(ValueError, match="missing model_p_clean"):
        PF.evaluate_rows(missing, 0.85)


def test_eval_command_prints_metrics_when_human_labels_exist(tmp_path, capsys):
    columns = PF.SHEET_COLUMNS
    base = {col: "" for col in columns}
    rows = [
        base | {"annotation_id": "d1", "kind": "swallowed_error", "human_label": "dirty",
                "model_label": "dirty", "model_score": "0.90", "model_p_clean": "0.05"},
        base | {"annotation_id": "c1", "kind": "swallowed_error", "human_label": "clean",
                "model_label": "clean", "model_score": "0.10", "model_p_clean": "0.90"},
    ]
    sheet = tmp_path / "labeled.csv"
    PF._write_csv(sheet, columns, rows)
    assert PF.cmd_eval(SimpleNamespace(sheet=[str(sheet)], threshold=0.90)) == 0
    out = capsys.readouterr().out
    assert "threshold 0.90" in out
    assert "swallowed_error | 2 (1/1/0) | 1.000 | 1.000 | 0.000 | 0.500 | 0.000 | 1.000 | 0.000" in out
    assert "deep_if | 0 (0/0/0) | n/a" in out


def test_accounting_summarizes_stats(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "stats.jsonl").write_text(
        json.dumps({"ts": 1797683186.0, "model": "jev-1.16", "outcome": "answer",
                    "billing_source": "go"}) + "\n"
        + json.dumps({"ts": 1797683187.0, "model": "jev-1.16", "outcome": "error",
                      "error": "http_429"}) + "\n",
        encoding="utf-8",
    )
    (cache / "responses.jsonl").write_text("{}\n", encoding="utf-8")
    lines = PF.summarize_accounting(cache / "stats.jsonl", cache / "responses.jsonl")
    text = "\n".join(lines)
    assert "records 2; responses cache" in text
    assert "jev-1.16" in text and "http_429" in text
    assert "go 1" in text
