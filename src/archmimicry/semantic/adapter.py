"""Call adapter with deterministic fake mode, retry/refusal/timeout states and budget caps."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from . import context as context_mod
from . import cache as cache_mod
from .cache import (
    CallState, ErrorCode, SemanticCallRecord, TransitionCause,
    count_attempts, count_in_flight, create_call, get_call, sum_cost_micros,
    transition_call,
)
from .config import PromptTemplate, SemanticConfig
from .contract import (
    AnswerStatus, ClaimValue, Confidence, ContractError, DebtKind,
    PrecedentScope, RefusalReason, SimilarityValue, UncertaintyLevel, canonical_json,
    extract_evidence, validate_answer,
)
from .redact import redact_secrets, sanitize_object


class AdapterError(RuntimeError):
    pass


class LiveCallsDisabled(AdapterError):
    pass


class BudgetExceeded(AdapterError):
    def __init__(self, used_calls: int, max_calls: int, used_cost_micros: int,
                 max_cost_micros: int | None):
        super().__init__(
            f"budget exceeded: calls={used_calls}/{max_calls}, "
            f"cost_micros={used_cost_micros}/{max_cost_micros}"
        )
        self.used_calls = used_calls
        self.max_calls = max_calls
        self.used_cost_micros = used_cost_micros
        self.max_cost_micros = max_cost_micros


class ClientError(Exception):
    pass


class ClientTimeout(ClientError):
    pass


class ClientTemporaryError(ClientError):
    def __init__(self, code: ErrorCode, message: str):
        if not isinstance(code, ErrorCode):
            raise AdapterError(f"temporary error code is not declared: {code!r}")
        super().__init__(message)
        self.code = code


class ClientPermanentError(ClientError):
    def __init__(self, code: ErrorCode, message: str):
        if not isinstance(code, ErrorCode):
            raise AdapterError(f"permanent error code is not declared: {code!r}")
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    token_source: str

    def __post_init__(self) -> None:
        for name, value in (
            ("input_tokens", self.input_tokens),
            ("output_tokens", self.output_tokens),
            ("cached_input_tokens", self.cached_input_tokens),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise AdapterError(f"usage.{name} must be a non-negative integer")
        if not isinstance(self.token_source, str) or not self.token_source.strip():
            raise AdapterError("usage.token_source must be a non-empty string")

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "token_source": self.token_source,
        }


@dataclass(frozen=True)
class Cost:
    amount_micros: int | None
    currency: str
    source: str

    def __post_init__(self) -> None:
        if self.amount_micros is not None:
            if isinstance(self.amount_micros, bool) or not isinstance(self.amount_micros, int) \
                    or self.amount_micros < 0:
                raise AdapterError("cost.amount_micros must be a non-negative integer or null")
        if self.currency != "USD":
            raise AdapterError("cost.currency must be USD")
        if not isinstance(self.source, str) or not self.source.strip():
            raise AdapterError("cost.source must be a non-empty string")

    def to_dict(self) -> dict[str, Any]:
        return {
            "amount_micros": self.amount_micros,
            "currency": self.currency,
            "source": self.source,
        }


@dataclass(frozen=True)
class Completion:
    payload: dict[str, Any]
    usage: Usage
    cost: Cost

    def __post_init__(self) -> None:
        if not isinstance(self.payload, dict):
            raise AdapterError("completion.payload must be an object")
        if not isinstance(self.usage, Usage):
            raise AdapterError("completion.usage must be Usage")
        if not isinstance(self.cost, Cost):
            raise AdapterError("completion.cost must be Cost")


@dataclass(frozen=True)
class PromptRequest:
    model: str
    schema_version: str
    prompt_version: str
    prompt: str
    context_hash: str
    context_blocks: dict[str, dict[str, Any]]
    timeout_seconds: float

    def __post_init__(self) -> None:
        for name, value in (
            ("model", self.model),
            ("schema_version", self.schema_version),
            ("prompt_version", self.prompt_version),
            ("prompt", self.prompt),
            ("context_hash", self.context_hash),
        ):
            if not isinstance(value, str) or not value.strip():
                raise AdapterError(f"request.{name} must be a non-empty string")
        if self.timeout_seconds <= 0:
            raise AdapterError("request.timeout_seconds must be positive")


class ModelClient(Protocol):
    kind: str

    def complete(self, request: PromptRequest) -> Completion:
        ...


@dataclass(frozen=True)
class CallOutcome:
    record: SemanticCallRecord
    cache_hit: bool
    client_calls: int


def _ceiling_div(chars: int, divisor: int) -> int:
    return (chars + divisor - 1) // divisor


class FakeClient:
    """Deterministic network-free client for tests and the dry run."""

    kind = "fake"

    def __init__(self, *, token_estimate_divisor: int, max_quote_chars: int):
        if isinstance(token_estimate_divisor, bool) or not isinstance(token_estimate_divisor, int) \
                or token_estimate_divisor <= 0:
            raise AdapterError("token_estimate_divisor must be a positive integer")
        if isinstance(max_quote_chars, bool) or not isinstance(max_quote_chars, int) \
                or max_quote_chars <= 0:
            raise AdapterError("max_quote_chars must be a positive integer")
        self.token_estimate_divisor = token_estimate_divisor
        self.max_quote_chars = max_quote_chars

    def _evidence(self, request: PromptRequest) -> dict[str, Any]:
        block_ids = sorted(request.context_blocks)
        if not block_ids:
            raise ClientPermanentError(ErrorCode.CLIENT_ERROR, "fake client got no context blocks")
        with_path = [
            block_id for block_id in block_ids
            if request.context_blocks[block_id]["path"] is not None
            and request.context_blocks[block_id]["content"].strip()
        ]
        without_path = [
            block_id for block_id in block_ids
            if request.context_blocks[block_id]["content"].strip()
        ]
        chosen_id = with_path[0] if with_path else without_path[0]
        block = request.context_blocks[chosen_id]
        quote = ""
        for line in block["content"].splitlines():
            candidate = line.strip()
            if candidate:
                quote = candidate[:self.max_quote_chars]
                break
        if not quote:
            raise ClientPermanentError(ErrorCode.CLIENT_ERROR, "fake client found no quote")
        if block["line_start"] is not None and block["line_end"] is not None:
            line_start = block["line_start"]
            line_end = block["line_end"]
        else:
            line_start = None
            line_end = None
        return {
            "block_id": chosen_id,
            "path": block["path"],
            "line_start": line_start,
            "line_end": line_end,
            "quote": quote,
        }

    def complete(self, request: PromptRequest) -> Completion:
        seed = int(request.context_hash[:8], 16)
        evidence_item = self._evidence(request)
        kinds = [kind.value for kind in DebtKind]
        created_values = (ClaimValue.NO, ClaimValue.YES, ClaimValue.UNCERTAIN)
        removed_values = (ClaimValue.NO, ClaimValue.UNCERTAIN, ClaimValue.YES)
        created_value = created_values[seed % 3]
        removed_value = removed_values[(seed // 3) % 3]
        precedent_value = (ClaimValue.NO, ClaimValue.YES, ClaimValue.UNCERTAIN)[(seed // 7) % 3]
        similarity_values = (
            SimilarityValue.UNRELATED, SimilarityValue.PATTERN,
            SimilarityValue.COPY, SimilarityValue.UNCERTAIN,
        )
        similarity_value = similarity_values[(seed // 11) % 4]
        scopes = (PrecedentScope.FILE, PrecedentScope.DIR, PrecedentScope.REPO)
        confidences = (Confidence.LOW, Confidence.MEDIUM, Confidence.HIGH)
        claims = {
            "created_debt": {
                "value": created_value.value,
                "kinds": [kinds[seed % 3]] if created_value == ClaimValue.YES else [],
                "confidence": confidences[(seed // 5) % 3].value,
                "evidence": [evidence_item],
            },
            "removed_debt": {
                "value": removed_value.value,
                "kinds": [kinds[(seed // 2) % 3]] if removed_value == ClaimValue.YES else [],
                "confidence": confidences[(seed // 13) % 3].value,
                "evidence": [evidence_item],
            },
            "precedent_present": {
                "value": precedent_value.value,
                "scope": scopes[seed % 3].value if precedent_value == ClaimValue.YES
                else PrecedentScope.NONE.value,
                "confidence": confidences[(seed // 17) % 3].value,
                "evidence": [evidence_item],
            },
            "precedent_similarity": {
                "value": similarity_value.value,
                "confidence": confidences[(seed // 19) % 3].value,
                "evidence": [evidence_item],
            },
        }
        uncertain = any(claim["value"] == "uncertain" for claim in claims.values())
        level = UncertaintyLevel.LOW if uncertain else UncertaintyLevel.NONE
        payload = {
            "schema_version": request.schema_version,
            "status": AnswerStatus.OK.value,
            "claims": claims,
            "uncertainty": {
                "level": level.value,
                "notes": ["fake deterministic uncertainty"] if uncertain else [],
            },
        }
        input_tokens = _ceiling_div(len(request.prompt), self.token_estimate_divisor)
        output_tokens = _ceiling_div(
            len(canonical_json(payload)), self.token_estimate_divisor,
        )
        usage = Usage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=0,
            token_source=f"chars_div_{self.token_estimate_divisor}_fake_estimate",
        )
        return Completion(payload=payload, usage=usage, cost=Cost(0, "USD", "fake_zero"))


def build_client(cfg: SemanticConfig) -> FakeClient:
    if cfg.provider.mode != "fake":
        raise LiveCallsDisabled(
            "live provider calls are disabled: owner confirmation of provider, model "
            "and budget is required before a real client is built"
        )
    return FakeClient(
        token_estimate_divisor=cfg.context.token_estimate_divisor,
        max_quote_chars=cfg.answer.max_quote_chars,
    )


class SafeLogger:
    """Append-only JSONL log with secret redaction applied before writing."""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def event(self, payload: dict[str, Any]) -> None:
        safe = sanitize_object(payload)
        line = canonical_json(safe)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


class SemanticAdapter:
    def __init__(
        self,
        cfg: SemanticConfig,
        conn: sqlite3.Connection,
        client: ModelClient,
        logger: SafeLogger,
        prompt: PromptTemplate,
        *,
        now_fn: Any,
        sleep_fn: Any,
    ):
        if prompt.version != cfg.prompt.version:
            raise AdapterError(
                f"prompt version {prompt.version!r} does not match config "
                f"{cfg.prompt.version!r}"
            )
        self.cfg = cfg
        self.conn = conn
        self.client = client
        self.logger = logger
        self.prompt = prompt
        self.now_fn = now_fn
        self.sleep_fn = sleep_fn

    def render_prompt(self, context_document: dict[str, Any]) -> str:
        document = context_mod.validate_context_document(context_document)
        payload = {
            "context_version": document["context_version"],
            "blocks": document["blocks"],
        }
        rendered = self.prompt.text.replace("{context_json}", canonical_json(payload))
        return rendered

    def _make_request(
        self, context_document: dict[str, Any],
    ) -> tuple[PromptRequest, dict[str, dict[str, Any]]]:
        document = context_mod.validate_context_document(context_document)
        blocks = context_mod.blocks_index(document["blocks"])
        request = PromptRequest(
            model=self.cfg.provider.model,
            schema_version=self.cfg.schema_version,
            prompt_version=self.cfg.prompt.version,
            prompt=self.render_prompt(document),
            context_hash=document["context_hash"],
            context_blocks=blocks,
            timeout_seconds=self.cfg.retry.timeout_seconds,
        )
        return request, blocks

    def _check_budget(self) -> None:
        used_calls = count_attempts(self.conn) + count_in_flight(self.conn)
        costs = sum_cost_micros(self.conn)
        max_cost = self.cfg.budget.max_cost_micros
        if used_calls >= self.cfg.budget.max_calls:
            raise BudgetExceeded(
                used_calls, self.cfg.budget.max_calls, costs["total_micros"], max_cost,
            )
        if max_cost is not None and costs["total_micros"] >= max_cost:
            raise BudgetExceeded(
                used_calls, self.cfg.budget.max_calls, costs["total_micros"], max_cost,
            )

    def _log_call(
        self,
        event: str,
        record: SemanticCallRecord,
        *,
        cache_hit: bool | None = None,
        client_calls: int | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "event": event,
            "cache_key": record.cache_key,
            "client_kind": record.client_kind,
            "repo_id": record.repo_id,
            "sha": record.sha,
            "attribution_role": record.attribution_role,
            "state": record.state.value,
            "next_action": record.next_action.value,
            "attempt": record.attempt,
            "cycle": record.cycle,
            "error_code": record.error_code.value if record.error_code is not None else None,
            "refusal_reason": record.refusal_reason.value
            if record.refusal_reason is not None else None,
            "error_message": record.error_message,
            "context_hash": record.context_hash,
        }
        if cache_hit is not None:
            payload["cache_hit"] = cache_hit
        if client_calls is not None:
            payload["client_calls"] = client_calls
        self.logger.event(payload)

    def _finish_cached(self, record: SemanticCallRecord) -> CallOutcome:
        self._log_call("cached", record, cache_hit=True, client_calls=0)
        return CallOutcome(record=record, cache_hit=True, client_calls=0)

    def run_item(
        self,
        *,
        repo_id: int,
        full_name: str,
        sha: str,
        attribution_role: str,
        context_document: dict[str, Any],
        retry_terminal: bool = False,
    ) -> CallOutcome:
        request, blocks = self._make_request(context_document)
        key = cache_mod.compute_cache_key(
            sha=sha,
            schema_version=self.cfg.schema_version,
            analyzer_version=self.cfg.analyzer_version,
            model=self.cfg.provider.model,
            prompt_version=self.cfg.prompt.version,
            context_hash=request.context_hash,
            attribution_role=attribution_role,
        )
        record = get_call(self.conn, key)
        if record is None:
            self._check_budget()
            record = create_call(
                self.conn,
                cache_key=key,
                client_kind=self.client.kind,
                repo_id=repo_id,
                full_name=full_name,
                sha=sha,
                attribution_role=attribution_role,
                schema_version=self.cfg.schema_version,
                analyzer_version=self.cfg.analyzer_version,
                model=self.cfg.provider.model,
                prompt_version=self.cfg.prompt.version,
                context_hash=request.context_hash,
                max_attempts=self.cfg.retry.max_attempts,
                now=self.now_fn(),
            )
        else:
            terminal = self._handle_existing(record, retry_terminal=retry_terminal)
            if terminal is not None:
                return terminal
            record = get_call(self.conn, key)
            if record is None:
                raise AdapterError(f"call {key} disappeared")
        calls = 0
        while True:
            if record.state in (CallState.PENDING, CallState.RETRY):
                self._check_budget()
                record = transition_call(
                    self.conn, key, CallState.IN_FLIGHT, TransitionCause.START,
                    now=self.now_fn(),
                )
            if record.state != CallState.IN_FLIGHT:
                return self._finish_cached(record)
            self._log_call("call_start", record)
            calls += 1
            outcome = self._perform_attempt(key, record, request, blocks)
            self.logger.event({
                "event": "attempt_end",
                "cache_key": key,
                "repo_id": record.repo_id,
                "sha": record.sha,
                "state": outcome.record.state.value,
                "attempt": outcome.record.attempt,
                "error_code": outcome.record.error_code.value
                if outcome.record.error_code is not None else None,
                "refusal_reason": outcome.record.refusal_reason.value
                if outcome.record.refusal_reason is not None else None,
            })
            if outcome.done:
                self._log_call("finished", outcome.record, cache_hit=False, client_calls=calls)
                return CallOutcome(
                    record=outcome.record, cache_hit=False, client_calls=calls,
                )
            record = outcome.record
            self.sleep_fn(self.cfg.retry.backoff_seconds)

    def _handle_existing(
        self, record: SemanticCallRecord, *, retry_terminal: bool,
    ) -> CallOutcome | None:
        if record.state in (CallState.SUCCESS, CallState.REFUSED):
            return self._finish_cached(record)
        if record.state in (CallState.TIMEOUT, CallState.FAILED):
            if not retry_terminal:
                return self._finish_cached(record)
            transition_call(
                self.conn, record.cache_key, CallState.RETRY, TransitionCause.MANUAL_RETRY,
                now=self.now_fn(),
            )
            self._log_call("manual_retry", get_call(self.conn, record.cache_key))
            return None
        if record.state == CallState.IN_FLIGHT:
            now = self.now_fn()
            if record.attempt >= record.max_attempts:
                failed = transition_call(
                    self.conn, record.cache_key, CallState.FAILED,
                    TransitionCause.RETRIES_EXHAUSTED, now=now,
                    error_code=ErrorCode.INTERRUPTED,
                    error_message="interrupted in-flight call; attempts exhausted",
                )
                self._log_call("recovered", failed)
                if not retry_terminal:
                    return self._finish_cached(failed)
                transition_call(
                    self.conn, record.cache_key, CallState.RETRY,
                    TransitionCause.MANUAL_RETRY, now=self.now_fn(),
                )
                return None
            recovered = transition_call(
                self.conn, record.cache_key, CallState.RETRY, TransitionCause.INTERRUPTED,
                now=now, error_code=ErrorCode.INTERRUPTED,
                error_message="interrupted in-flight call", next_attempt_at=now,
            )
            self._log_call("recovered", recovered)
        return None

    def _perform_attempt(
        self,
        key: str,
        record: SemanticCallRecord,
        request: PromptRequest,
        blocks: dict[str, dict[str, Any]],
    ) -> "AttemptOutcome":
        try:
            completion = self.client.complete(request)
        except ClientTimeout as exc:
            return self._handle_timeout(key, record, str(exc))
        except ClientTemporaryError as exc:
            return self._handle_temporary(key, record, exc)
        except ClientPermanentError as exc:
            failed = transition_call(
                self.conn, key, CallState.FAILED, TransitionCause.PERMANENT_ERROR,
                now=self.now_fn(), error_code=exc.code, error_message=str(exc),
            )
            return AttemptOutcome(record=failed, done=True)
        usage = completion.usage.to_dict()
        cost = completion.cost.to_dict()
        try:
            validated = validate_answer(
                completion.payload,
                schema_version=self.cfg.schema_version,
                blocks=blocks,
                limits=self.cfg.answer,
            )
        except ContractError as exc:
            refused = transition_call(
                self.conn, key, CallState.REFUSED, TransitionCause.INVALID_ANSWER,
                now=self.now_fn(), refusal_reason=RefusalReason.INVALID_RESPONSE,
                error_message=str(exc), usage=usage, cost=cost,
            )
            return AttemptOutcome(record=refused, done=True)
        if validated.status == AnswerStatus.REFUSED:
            refused = transition_call(
                self.conn, key, CallState.REFUSED, TransitionCause.MODEL_REFUSAL,
                now=self.now_fn(), refusal_reason=validated.refusal_reason,
                response=validated.payload, usage=usage, cost=cost,
            )
            return AttemptOutcome(record=refused, done=True)
        success = transition_call(
            self.conn, key, CallState.SUCCESS, TransitionCause.ANSWER,
            now=self.now_fn(), response=validated.payload,
            evidence=extract_evidence(validated.payload), usage=usage, cost=cost,
        )
        return AttemptOutcome(record=success, done=True)

    def _handle_timeout(
        self, key: str, record: SemanticCallRecord, message: str,
    ) -> "AttemptOutcome":
        now = self.now_fn()
        if record.attempt < record.max_attempts:
            retried = transition_call(
                self.conn, key, CallState.RETRY, TransitionCause.TIMEOUT,
                now=now, error_code=ErrorCode.TIMEOUT, error_message=message,
                next_attempt_at=now,
            )
            return AttemptOutcome(record=retried, done=False)
        timed_out = transition_call(
            self.conn, key, CallState.TIMEOUT, TransitionCause.TIMEOUT,
            now=now, error_code=ErrorCode.TIMEOUT, error_message=message,
        )
        return AttemptOutcome(record=timed_out, done=True)

    def _handle_temporary(
        self, key: str, record: SemanticCallRecord, exc: ClientTemporaryError,
    ) -> "AttemptOutcome":
        now = self.now_fn()
        if record.attempt < record.max_attempts:
            retried = transition_call(
                self.conn, key, CallState.RETRY, TransitionCause.TRANSIENT_ERROR,
                now=now, error_code=exc.code, error_message=str(exc),
                next_attempt_at=now,
            )
            return AttemptOutcome(record=retried, done=False)
        failed = transition_call(
            self.conn, key, CallState.FAILED, TransitionCause.RETRIES_EXHAUSTED,
            now=now, error_code=exc.code, error_message=str(exc),
        )
        return AttemptOutcome(record=failed, done=True)


@dataclass(frozen=True)
class AttemptOutcome:
    record: SemanticCallRecord
    done: bool
