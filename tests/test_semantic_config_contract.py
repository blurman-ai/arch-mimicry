from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from archmimicry.semantic import config as config_mod
from archmimicry.semantic.contract import (
    AnswerStatus, ContractError, RefusalReason, canonical_json, extract_evidence,
    validate_answer,
)

ROOT = Path(__file__).resolve().parents[1]
CONFIG_TEXT = (ROOT / "configs" / "semantic.yaml").read_text(encoding="utf-8")


def _write_config(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "configs" / "semantic.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    return path


def _blocks():
    return {
        "diff:src/a.py": {
            "block_id": "diff:src/a.py", "type": "diff", "path": "src/a.py",
            "line_start": None, "line_end": None,
            "content": "+1: try:\n+2:     return int(x)\n+3: except ValueError:\n+4:     pass\n",
        },
        "base:src/a.py": {
            "block_id": "base:src/a.py", "type": "base", "path": "src/a.py",
            "line_start": 1, "line_end": 3,
            "content": "1: def f(x):\n2:     return x\n3:     \n",
        },
    }


def _claim(value="no", *, kinds=None, evidence=None, confidence="low", scope=None):
    item = {
        "value": value,
        "confidence": confidence,
        "evidence": [] if evidence is None else evidence,
    }
    if scope is not None:
        item["scope"] = scope
    if kinds is not None:
        item["kinds"] = kinds
    return item


def _payload(claims: dict | None = None):
    claims = claims or {
        "created_debt": _claim("no", kinds=[]),
        "removed_debt": _claim("no", kinds=[]),
        "precedent_present": _claim("no", scope="none"),
        "precedent_similarity": _claim("unrelated"),
    }
    return {
        "schema_version": "semantic-answer-v1",
        "status": "ok",
        "claims": claims,
        "uncertainty": {"level": "none", "notes": []},
    }


def _validate(payload, cfg=None):
    cfg = cfg or config_mod.load_semantic_config(ROOT / "configs" / "semantic.yaml")
    return validate_answer(
        payload, schema_version="semantic-answer-v1", blocks=_blocks(), limits=cfg.answer,
    )


def test_semantic_config_loads_and_rejects_missing_unknown_null(tmp_path: Path):
    cfg = config_mod.load_semantic_config(ROOT / "configs" / "semantic.yaml")
    assert cfg.provider.mode == "fake"
    assert cfg.provider.live_calls_enabled is False
    assert cfg.budget.max_cost_micros is None
    assert cfg.subsample.seed == 20261219
    assert len(cfg.subsample.strata) == 6
    prompt = config_mod.load_prompt(cfg)
    assert prompt.version == cfg.prompt.version
    assert prompt.sha256 and "{context_json}" in prompt.text

    for needle in ("  max_calls: 72\n", "  max_chars: 20000\n", "  mode: fake\n"):
        config_dir = tmp_path / f"missing_{abs(hash(needle))}"
        config_path = config_dir / "configs" / "semantic.yaml"
        config_path.parent.mkdir(parents=True)
        config_path.write_text(CONFIG_TEXT.replace(needle, "", 1), encoding="utf-8")
        with pytest.raises(config_mod.SemanticConfigError, match="missing"):
            config_mod.load_semantic_config(config_path)
    bad_unknown = _write_config(
        tmp_path / "unknown", CONFIG_TEXT.replace("budget:\n", "budget:\n  surprise: 1\n", 1),
    )
    with pytest.raises(config_mod.SemanticConfigError, match="unknown"):
        config_mod.load_semantic_config(bad_unknown)
    bad_null = _write_config(
        tmp_path / "null", CONFIG_TEXT.replace("  max_chars: 20000\n", "  max_chars: null\n", 1),
    )
    with pytest.raises(config_mod.SemanticConfigError, match="null"):
        config_mod.load_semantic_config(bad_null)
    bad_fake = _write_config(
        tmp_path / "fake", CONFIG_TEXT.replace(
            "  live_calls_enabled: false\n", "  live_calls_enabled: true\n", 1,
        ),
    )
    with pytest.raises(config_mod.SemanticConfigError, match="fake mode"):
        config_mod.load_semantic_config(bad_fake)


def test_live_mode_requires_confirmation_and_cost_cap(tmp_path: Path):
    live_text = CONFIG_TEXT.replace("  mode: fake\n", "  mode: live\n", 1)
    live_text = live_text.replace("  live_calls_enabled: false\n", "  live_calls_enabled: true\n", 1)
    live_text = live_text.replace("  owner_confirmation: null\n", "  owner_confirmation: owner-approval-1\n", 1)
    live_text = live_text.replace("  max_cost_micros: null\n", "  max_cost_micros: 1000000\n", 1)
    cfg = config_mod.load_semantic_config(_write_config(tmp_path / "live", live_text))
    assert cfg.provider.mode == "live"
    no_cap = CONFIG_TEXT.replace("  mode: fake\n", "  mode: live\n", 1)
    no_cap = no_cap.replace("  live_calls_enabled: false\n", "  live_calls_enabled: true\n", 1)
    no_cap = no_cap.replace("  owner_confirmation: null\n", "  owner_confirmation: owner-approval-1\n", 1)
    with pytest.raises(config_mod.SemanticConfigError, match="max_cost_micros"):
        config_mod.load_semantic_config(_write_config(tmp_path / "no_cap", no_cap))
    no_confirm = live_text.replace("  owner_confirmation: owner-approval-1\n", "  owner_confirmation: null\n", 1)
    with pytest.raises(config_mod.SemanticConfigError, match="owner_confirmation"):
        config_mod.load_semantic_config(_write_config(tmp_path / "no_confirm", no_confirm))


def test_prompt_requires_context_placeholder_and_existing_file(tmp_path: Path):
    cfg = config_mod.load_semantic_config(ROOT / "configs" / "semantic.yaml")
    prompt_path = tmp_path / "prompt.txt"
    prompt_path.write_text("no placeholder", encoding="utf-8")
    bad_cfg = dataclasses.replace(
        cfg, root=tmp_path, prompt=dataclasses.replace(cfg.prompt, path=Path("prompt.txt")),
    )
    with pytest.raises(config_mod.SemanticConfigError, match="placeholder"):
        config_mod.load_prompt(bad_cfg)
    missing_cfg = dataclasses.replace(
        cfg, root=tmp_path, prompt=dataclasses.replace(cfg.prompt, path=Path("missing.txt")),
    )
    with pytest.raises(config_mod.SemanticConfigError, match="does not exist"):
        config_mod.load_prompt(missing_cfg)


def test_contract_accepts_valid_answer_with_grounded_evidence():
    quote = "+2:     return int(x)"
    claim = _claim("yes", kinds=["swallowed_error"],
                   evidence=[{"block_id": "diff:src/a.py", "path": "src/a.py",
                              "line_start": None, "line_end": None, "quote": quote}])
    payload = _payload({
        "created_debt": claim,
        "removed_debt": _claim("no", kinds=[]),
        "precedent_present": _claim("yes", scope="file",
                                    evidence=[{"block_id": "base:src/a.py", "path": "src/a.py",
                                               "line_start": 1, "line_end": 2,
                                               "quote": "1: def f(x):"}]),
        "precedent_similarity": _claim("pattern",
                                       evidence=[{"block_id": "base:src/a.py", "path": "src/a.py",
                                                  "line_start": 2, "line_end": 2,
                                                  "quote": "2:     return x"}]),
    })
    payload["uncertainty"] = {"level": "low", "notes": ["one uncertain branch"]}
    validated = _validate(payload)
    assert validated.status == AnswerStatus.OK
    assert validated.refusal_reason is None
    assert validated.payload["claims"]["created_debt"]["kinds"] == ["swallowed_error"]
    assert canonical_json(validated.payload) == canonical_json(validated.payload)
    evidence = extract_evidence(validated.payload)
    assert [item["claim"] for item in evidence] == [
        "created_debt", "precedent_present", "precedent_similarity",
    ]


def test_contract_rejects_ungrounded_evidence_and_bad_claim_values():
    good_ev = {"block_id": "base:src/a.py", "path": "src/a.py",
               "line_start": 1, "line_end": 1, "quote": "1: def f(x):"}
    bad_cases = []
    p = _payload()
    p["extra"] = 1
    bad_cases.append(p)
    p = _payload()
    p["claims"].pop("removed_debt")
    bad_cases.append(p)
    p = _payload()
    p["claims"]["created_debt"]["value"] = "maybe"
    bad_cases.append(p)
    p = _payload()
    p["claims"]["created_debt"] = _claim("yes", kinds=[])
    bad_cases.append(p)
    p = _payload()
    p["claims"]["created_debt"] = _claim("no", kinds=["deep_if"])
    bad_cases.append(p)
    p = _payload()
    p["claims"]["precedent_present"] = _claim("yes", scope="none")
    bad_cases.append(p)
    p = _payload()
    p["claims"]["precedent_similarity"] = _claim("copy", evidence=[])
    bad_cases.append(p)
    for payload in bad_cases:
        with pytest.raises(ContractError):
            _validate(payload)

    good_positive = _payload()
    good_positive["claims"]["created_debt"] = _claim("yes", kinds=["deep_if"], evidence=[good_ev])
    for bad_ev in (
        {**good_ev, "block_id": "missing"},
        {**good_ev, "path": "src/other.py"},
        {**good_ev, "line_start": 4, "line_end": 4, "quote": "1: def f(x):"},
        {**good_ev, "quote": "1: not in block"},
    ):
        payload = _payload()
        payload["claims"]["created_debt"] = _claim("yes", kinds=["deep_if"], evidence=[bad_ev])
        with pytest.raises(ContractError):
            _validate(payload)
    with pytest.raises(ContractError):
        _validate({**good_positive, "uncertainty": {"level": "none", "notes": ["x"]}} | {
            "claims": {**good_positive["claims"], "removed_debt": _claim("uncertain", kinds=[])},
        })


def test_contract_refusal_and_uncertainty():
    refused = {
        "schema_version": "semantic-answer-v1", "status": "refused",
        "refusal_reason": "insufficient_context", "note": "no diff block",
    }
    validated = _validate(refused)
    assert validated.status == AnswerStatus.REFUSED
    assert validated.refusal_reason == RefusalReason.INSUFFICIENT_CONTEXT
    with pytest.raises(ContractError):
        _validate({**refused, "refusal_reason": "invalid_response"})
    with pytest.raises(ContractError):
        _validate({**refused, "note": "x" * 10_000})
    uncertain = _payload()
    uncertain["claims"]["created_debt"] = _claim("uncertain", kinds=[])
    uncertain["uncertainty"] = {"level": "none", "notes": []}
    with pytest.raises(ContractError):
        _validate(uncertain)
    uncertain["uncertainty"] = {"level": "medium", "notes": ["insufficient local code"]}
    assert _validate(uncertain).status == AnswerStatus.OK
