from __future__ import annotations

import dataclasses
import json
import sqlite3
from pathlib import Path

import pytest

from archmimicry.semantic import cache as cache_mod
from archmimicry.semantic.adapter import (
    BudgetExceeded, ClientPermanentError, ClientTemporaryError, ClientTimeout,
    Completion, Cost, FakeClient, LiveCallsDisabled, SafeLogger, SemanticAdapter,
    Usage, build_client,
)
from archmimicry.semantic.config import load_prompt, load_semantic_config
from archmimicry.semantic.context import (
    CONTEXT_VERSION, compute_context_hash, estimate_tokens, token_estimate_method,
)

ROOT = Path(__file__).resolve().parents[1]


def _cfg(**overrides):
    cfg = load_semantic_config(ROOT / "configs" / "semantic.yaml")
    return dataclasses.replace(cfg, **overrides)


def _context_doc(text: str | None = None) -> dict:
    content = text or "1: def f(x):\n2:     return x\n3: \n"
    blocks = [{
        "block_id": "diff:src/a.py", "type": "diff", "path": "src/a.py",
        "line_start": 1, "line_end": 3, "content": content,
    }]
    total = sum(len(block["content"]) for block in blocks)
    method = token_estimate_method(4)
    return {
        "context_version": CONTEXT_VERSION,
        "parent_sha": "b" * 40,
        "blocks": blocks,
        "exclusions": [],
        "truncations": [],
        "total_chars": total,
        "estimated_tokens": estimate_tokens(total, 4),
        "token_estimate_method": method,
        "context_hash": compute_context_hash(blocks),
    }


def _valid_payload(quote: str = "1: def f(x):") -> dict:
    evidence = {
        "block_id": "diff:src/a.py", "path": "src/a.py",
        "line_start": 1, "line_end": 1, "quote": quote,
    }
    return {
        "schema_version": "semantic-answer-v1", "status": "ok",
        "claims": {
            "created_debt": {"value": "no", "kinds": [], "confidence": "low",
                             "evidence": []},
            "removed_debt": {"value": "no", "kinds": [], "confidence": "low",
                             "evidence": []},
            "precedent_present": {"value": "no", "scope": "none", "confidence": "low",
                                  "evidence": []},
            "precedent_similarity": {"value": "unrelated", "confidence": "low",
                                     "evidence": []},
        },
        "uncertainty": {"level": "none", "notes": []},
    }


class ScriptedClient:
    kind = "scripted"

    def __init__(self, actions):
        self.actions = list(actions)
        self.calls = 0

    def complete(self, request):
        self.calls += 1
        action = self.actions.pop(0)
        if isinstance(action, BaseException):
            raise action
        return action


def _completion(payload=None, *, input_tokens=10, output_tokens=5,
                amount_micros=0, cost_source="fake_zero", message=None):
    return Completion(
        payload=payload or _valid_payload(),
        usage=Usage(input_tokens, output_tokens, 0, "scripted_fake"),
        cost=Cost(amount_micros, "USD", cost_source),
    )


def _adapter(tmp_path: Path, cfg, actions):
    conn = cache_mod.connect_cache(tmp_path / "cache.sqlite")
    client = ScriptedClient(actions)
    logger = SafeLogger(tmp_path / "calls.jsonl")
    sleeps: list[float] = []
    ticks = {"n": 0}

    def now():
        ticks["n"] += 1
        return f"2026-12-19T00:00:{ticks['n']:02d}Z"

    adapter = SemanticAdapter(
        cfg, conn, client, logger, load_prompt(cfg),
        now_fn=now, sleep_fn=sleeps.append,
    )
    return adapter, conn, client, sleeps, logger


def _run(adapter, *, sha="a" * 40, role="direct_agent", doc=None, retry_terminal=False):
    return adapter.run_item(
        repo_id=1, full_name="acme/demo", sha=sha, attribution_role=role,
        context_document=doc or _context_doc(), retry_terminal=retry_terminal,
    )


def test_cache_key_contains_all_components_and_roles_do_not_collide():
    base = dict(
        sha="a" * 40, schema_version="semantic-answer-v1",
        analyzer_version="semantic-2026-12-19.1", model="fake-semantic-v1",
        prompt_version="semantic-prompt-v1", context_hash="c" * 64,
        attribution_role="direct_agent",
    )
    key = cache_mod.compute_cache_key(**base)
    assert cache_mod.compute_cache_key(**base) == key
    for field, value in (
        ("sha", "b" * 40), ("schema_version", "v2"), ("analyzer_version", "a2"),
        ("model", "other"), ("prompt_version", "p2"), ("context_hash", "d" * 64),
        ("attribution_role", "inferred_agent"),
    ):
        changed = dict(base)
        changed[field] = value
        assert cache_mod.compute_cache_key(**changed) != key
    with pytest.raises(cache_mod.CacheError):
        cache_mod.compute_cache_key(**{**base, "sha": ""})


def test_cache_key_role_separation_and_idempotent_success(tmp_path: Path):
    cfg = _cfg()
    adapter, conn, client, _, _ = _adapter(
        tmp_path, cfg, [_completion(), _completion()],
    )
    first = _run(adapter, role="direct_agent")
    assert first.client_calls == 1 and first.cache_hit is False
    assert first.record.state == cache_mod.CallState.SUCCESS
    assert first.record.next_action == cache_mod.NextAction.DONE
    assert first.record.response_json is not None
    evidence = json.loads(first.record.evidence_json)
    assert evidence == []
    stored = cache_mod.get_call(conn, first.record.cache_key)
    assert stored.usage_json and json.loads(stored.cost_json)["source"] == "fake_zero"
    attempts = cache_mod.list_attempts(conn, first.record.cache_key)
    assert [(a["state"], a["cause"]) for a in attempts] == [("success", "answer")]

    second = _run(adapter, role="direct_agent")
    assert second.cache_hit is True and second.client_calls == 0
    assert client.calls == 1

    inferred = _run(adapter, role="inferred_agent")
    assert inferred.client_calls == 1 and client.calls == 2
    assert inferred.record.cache_key != first.record.cache_key
    assert len(cache_mod.list_attempts(conn, inferred.record.cache_key)) == 1


def test_refusal_and_invalid_answer_are_stored_and_not_recalled(tmp_path: Path):
    cfg = _cfg()
    refused_payload = {
        "schema_version": "semantic-answer-v1", "status": "refused",
        "refusal_reason": "insufficient_context", "note": "no diff",
    }
    invalid_payload = {"schema_version": "semantic-answer-v1", "status": "ok"}
    adapter, conn, client, _, _ = _adapter(
        tmp_path, cfg, [_completion(refused_payload), _completion(invalid_payload)],
    )
    first = _run(adapter)
    assert first.record.state == cache_mod.CallState.REFUSED
    assert first.record.refusal_reason == "insufficient_context"
    assert json.loads(first.record.response_json)["status"] == "refused"
    assert _run(adapter).client_calls == 0
    second = _run(adapter, sha="b" * 40)
    assert second.record.state == cache_mod.CallState.REFUSED
    assert second.record.refusal_reason == cache_mod.RefusalReason.INVALID_RESPONSE
    assert second.record.response_json is None
    assert "invalid" in (second.record.error_message or "") or second.record.error_message
    assert client.calls == 2
    assert _run(adapter, sha="b" * 40).client_calls == 0


def test_timeout_retries_then_success_and_exhausted_timeout_manual_retry(tmp_path: Path):
    cfg = _cfg()
    adapter, conn, client, sleeps, _ = _adapter(
        tmp_path, cfg,
        [ClientTimeout("slow"), ClientTimeout("slow2"), _completion()],
    )
    result = _run(adapter)
    assert result.record.state == cache_mod.CallState.SUCCESS
    assert result.client_calls == 3
    assert sleeps == [cfg.retry.backoff_seconds, cfg.retry.backoff_seconds]
    attempts = cache_mod.list_attempts(conn, result.record.cache_key)
    assert [a["state"] for a in attempts] == ["retry", "retry", "success"]
    assert [a["error_code"] for a in attempts[:2]] == ["timeout", "timeout"]
    assert _run(adapter).client_calls == 0

    adapter2, conn2, client2, _, _ = _adapter(
        tmp_path / "second", cfg,
        [ClientTimeout("t1"), ClientTimeout("t2"), ClientTimeout("t3"), _completion()],
    )
    exhausted = _run(adapter2, sha="c" * 40)
    assert exhausted.record.state == cache_mod.CallState.TIMEOUT
    assert exhausted.record.next_action == cache_mod.NextAction.MANUAL_RETRY
    assert exhausted.client_calls == 3
    assert _run(adapter2, sha="c" * 40).client_calls == 0
    recovered = _run(adapter2, sha="c" * 40, retry_terminal=True)
    assert recovered.record.state == cache_mod.CallState.SUCCESS
    assert recovered.record.cycle == 1
    assert recovered.client_calls == 1
    assert client2.calls == 4


def test_temporary_and_permanent_errors_have_declared_outcomes(tmp_path: Path):
    cfg = _cfg()
    adapter, conn, _, _, _ = _adapter(
        tmp_path, cfg,
        [ClientTemporaryError(cache_mod.ErrorCode.RATE_LIMITED, "429"), _completion()],
    )
    result = _run(adapter)
    assert result.client_calls == 2
    assert result.record.state == cache_mod.CallState.SUCCESS
    attempts = cache_mod.list_attempts(conn, result.record.cache_key)
    assert attempts[0]["error_code"] == "rate_limited"

    adapter2, conn2, _, _, _ = _adapter(
        tmp_path / "perm", cfg,
        [ClientPermanentError(cache_mod.ErrorCode.PROVIDER_ERROR, "bad request")],
    )
    permanent = _run(adapter2, sha="d" * 40)
    assert permanent.record.state == cache_mod.CallState.FAILED
    assert permanent.record.error_code == cache_mod.ErrorCode.PROVIDER_ERROR
    assert _run(adapter2, sha="d" * 40).client_calls == 0


def test_budget_caps_calls_and_cost_and_live_mode_is_blocked(tmp_path: Path):
    cfg = _cfg(budget=dataclasses.replace(_cfg().budget, max_calls=1))
    adapter, conn, client, _, _ = _adapter(
        tmp_path, cfg, [_completion(), _completion()],
    )
    assert _run(adapter, sha="a" * 40).client_calls == 1
    with pytest.raises(BudgetExceeded):
        _run(adapter, sha="b" * 40)
    assert client.calls == 1

    cfg_cost = _cfg(budget=dataclasses.replace(
        _cfg().budget, max_calls=10, max_cost_micros=5,
    ))
    adapter2, _, client2, _, _ = _adapter(
        tmp_path / "cost", cfg_cost,
        [_completion(amount_micros=5), _completion(amount_micros=5)],
    )
    assert _run(adapter2, sha="a" * 40).client_calls == 1
    with pytest.raises(BudgetExceeded):
        _run(adapter2, sha="b" * 40)
    assert client2.calls == 1

    live_cfg = _cfg(provider=dataclasses.replace(
        _cfg().provider, mode="live", live_calls_enabled=True,
        owner_confirmation="owner-ok",
    ))
    with pytest.raises(LiveCallsDisabled):
        build_client(live_cfg)


def test_secrets_never_reach_logs_or_stored_error(tmp_path: Path):
    cfg = _cfg()
    secret = "sk-TOPSECRETTOKEN1234567890"
    message = f"Authorization: Bearer anothersecret123456 API_KEY={secret}"
    adapter, conn, _, _, logger = _adapter(
        tmp_path, cfg,
        [ClientPermanentError(cache_mod.ErrorCode.NETWORK_ERROR, message)],
    )
    result = _run(adapter)
    assert result.record.state == cache_mod.CallState.FAILED
    assert secret not in (result.record.error_message or "")
    assert "anothersecret" not in (result.record.error_message or "")
    log_text = (tmp_path / "calls.jsonl").read_text(encoding="utf-8")
    assert secret not in log_text
    assert "anothersecret" not in log_text
    assert "[REDACTED]" in log_text
    stored = cache_mod.get_call(conn, result.record.cache_key)
    assert secret not in (stored.error_message or "")


def test_transition_table_single_writer_accepts_only_declared_transitions(tmp_path: Path):
    conn = cache_mod.connect_cache(tmp_path / "states.sqlite")
    cfg = _cfg()
    now = "2026-12-19T00:00:00Z"
    targets = list(cache_mod.CallState)

    def make_key(index: int) -> str:
        return f"{index:04d}" + "0" * 60

    def drive(key: str, state: cache_mod.CallState) -> None:
        cache_mod.create_call(
            conn, cache_key=key, client_kind="scripted", repo_id=1,
            full_name="acme/demo", sha="a" * 40, attribution_role="direct_agent",
            schema_version=cfg.schema_version, analyzer_version=cfg.analyzer_version,
            model=cfg.provider.model, prompt_version=cfg.prompt.version,
            context_hash="c" * 64, max_attempts=3, now=now,
        )
        if state == cache_mod.CallState.PENDING:
            return
        cache_mod.transition_call(conn, key, cache_mod.CallState.IN_FLIGHT,
                                  cache_mod.TransitionCause.START, now=now)
        if state == cache_mod.CallState.IN_FLIGHT:
            return
        if state == cache_mod.CallState.RETRY:
            cache_mod.transition_call(
                conn, key, state, cache_mod.TransitionCause.TIMEOUT, now=now,
                error_code=cache_mod.ErrorCode.TIMEOUT, next_attempt_at=now,
            )
        elif state == cache_mod.CallState.SUCCESS:
            cache_mod.transition_call(
                conn, key, state, cache_mod.TransitionCause.ANSWER, now=now,
                response={"status": "ok"}, evidence=[], usage={"input_tokens": 1},
                cost={"amount_micros": 0},
            )
        elif state == cache_mod.CallState.REFUSED:
            cache_mod.transition_call(
                conn, key, state, cache_mod.TransitionCause.MODEL_REFUSAL, now=now,
                refusal_reason=cache_mod.RefusalReason.OTHER,
                response={"status": "refused"}, usage={"input_tokens": 1},
                cost={"amount_micros": 0},
            )
        elif state == cache_mod.CallState.TIMEOUT:
            cache_mod.transition_call(
                conn, key, state, cache_mod.TransitionCause.TIMEOUT, now=now,
                error_code=cache_mod.ErrorCode.TIMEOUT,
            )
        elif state == cache_mod.CallState.FAILED:
            cache_mod.transition_call(
                conn, key, state, cache_mod.TransitionCause.PERMANENT_ERROR, now=now,
                error_code=cache_mod.ErrorCode.PROVIDER_ERROR,
            )

    idx = 0
    for from_state in cache_mod.CallState:
        for to_state in targets:
            idx += 1
            key = make_key(idx)
            drive(key, from_state)
            allowed = cache_mod.TRANSITIONS.get((from_state, to_state))
            if allowed is None:
                with pytest.raises(cache_mod.CacheError):
                    cache_mod.transition_call(
                        conn, key, to_state, cache_mod.TransitionCause.START, now=now,
                    )
            else:
                with pytest.raises(cache_mod.CacheError):
                    wrong = next(cause for cause in cache_mod.TransitionCause if cause not in allowed)
                    cache_mod.transition_call(conn, key, to_state, wrong, now=now)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO semantic_calls (cache_key, client_kind, repo_id, full_name, sha, "
            "attribution_role, schema_version, analyzer_version, model, prompt_version, "
            "context_hash, state, next_action, attempt, cycle, max_attempts, created_at, "
            "updated_at) VALUES ('x','c',1,'f','s','r','a','b','m','p','h','bogus','done',"
            "0,0,1,'t','t')"
        )


def test_orphaned_in_flight_is_recovered(tmp_path: Path):
    cfg = _cfg()
    conn = cache_mod.connect_cache(tmp_path / "orphan.sqlite")
    logger = SafeLogger(tmp_path / "orphan.jsonl")
    doc = _context_doc()
    prompt = load_prompt(cfg)
    ticks = {"n": 0}

    def now():
        ticks["n"] += 1
        return f"2026-12-19T00:00:{ticks['n']:02d}Z"

    setup = SemanticAdapter(
        cfg, conn, ScriptedClient([]), logger, prompt,
        now_fn=now, sleep_fn=lambda _seconds: None,
    )
    request, _ = setup._make_request(doc)
    key = cache_mod.compute_cache_key(
        sha="f" * 40, schema_version=cfg.schema_version,
        analyzer_version=cfg.analyzer_version, model=cfg.provider.model,
        prompt_version=cfg.prompt.version, context_hash=request.context_hash,
        attribution_role="direct_agent",
    )
    cache_mod.create_call(
        conn, cache_key=key, client_kind="scripted", repo_id=1,
        full_name="acme/demo", sha="f" * 40, attribution_role="direct_agent",
        schema_version=cfg.schema_version, analyzer_version=cfg.analyzer_version,
        model=cfg.provider.model, prompt_version=cfg.prompt.version,
        context_hash=request.context_hash, max_attempts=3, now=now(),
    )
    cache_mod.transition_call(
        conn, key, cache_mod.CallState.IN_FLIGHT, cache_mod.TransitionCause.START,
        now=now(),
    )
    client = ScriptedClient([_completion()])
    adapter = SemanticAdapter(
        cfg, conn, client, logger, prompt, now_fn=now, sleep_fn=lambda _seconds: None,
    )
    outcome = _run(adapter, sha="f" * 40, doc=doc)
    assert outcome.record.state == cache_mod.CallState.SUCCESS
    assert outcome.client_calls == 1
    attempts = cache_mod.list_attempts(conn, key)
    assert [(item["state"], item["error_code"]) for item in attempts] == [
        ("retry", "interrupted"), ("success", None),
    ]
