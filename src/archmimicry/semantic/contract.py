"""Answer contract for the semantic layer: claims, evidence, uncertainty, refusal."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any


class ContractError(ValueError):
    """Answer payload or evidence does not match the declared contract."""


class AnswerStatus(str, Enum):
    OK = "ok"
    REFUSED = "refused"


class ClaimValue(str, Enum):
    YES = "yes"
    NO = "no"
    UNCERTAIN = "uncertain"


class Confidence(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class DebtKind(str, Enum):
    SWALLOWED_ERROR = "swallowed_error"
    DEEP_IF = "deep_if"
    DEP_CYCLE = "dep_cycle"


class PrecedentScope(str, Enum):
    FILE = "file"
    DIR = "dir"
    REPO = "repo"
    NONE = "none"


class SimilarityValue(str, Enum):
    COPY = "copy"
    PATTERN = "pattern"
    UNRELATED = "unrelated"
    UNCERTAIN = "uncertain"


class UncertaintyLevel(str, Enum):
    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class RefusalReason(str, Enum):
    INSUFFICIENT_CONTEXT = "insufficient_context"
    AMBIGUOUS_CHANGE = "ambiguous_change"
    POLICY_REFUSAL = "policy_refusal"
    OUT_OF_SCOPE = "out_of_scope"
    INVALID_RESPONSE = "invalid_response"
    OTHER = "other"


MODEL_REFUSAL_REASONS = frozenset({
    RefusalReason.INSUFFICIENT_CONTEXT,
    RefusalReason.AMBIGUOUS_CHANGE,
    RefusalReason.POLICY_REFUSAL,
    RefusalReason.OUT_OF_SCOPE,
    RefusalReason.OTHER,
})

CLAIM_NAMES = (
    "created_debt",
    "removed_debt",
    "precedent_present",
    "precedent_similarity",
)

TOP_LEVEL_OK_KEYS = frozenset({"schema_version", "status", "claims", "uncertainty"})
TOP_LEVEL_REFUSED_KEYS = frozenset({"schema_version", "status", "refusal_reason", "note"})
CLAIM_KEYS = {
    "created_debt": frozenset({"value", "kinds", "confidence", "evidence"}),
    "removed_debt": frozenset({"value", "kinds", "confidence", "evidence"}),
    "precedent_present": frozenset({"value", "scope", "confidence", "evidence"}),
    "precedent_similarity": frozenset({"value", "confidence", "evidence"}),
}
EVIDENCE_KEYS = frozenset({"block_id", "path", "line_start", "line_end", "quote"})
UNCERTAINTY_KEYS = frozenset({"level", "notes"})
_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class AnswerLimits:
    max_quote_chars: int
    max_note_chars: int
    max_notes: int
    max_evidence_items: int


@dataclass(frozen=True)
class ValidatedAnswer:
    status: AnswerStatus
    payload: dict[str, Any]
    refusal_reason: RefusalReason | None


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _normalized(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def _require_mapping(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ContractError(f"{where}: expected an object")
    return value


def _require_exact_keys(mapping: dict[str, Any], expected: frozenset[str], where: str) -> None:
    actual = frozenset(mapping)
    missing = sorted(expected - actual)
    unknown = sorted(actual - expected)
    if missing:
        raise ContractError(f"{where}: missing keys: {', '.join(missing)}")
    if unknown:
        raise ContractError(f"{where}: unknown keys: {', '.join(unknown)}")


def _enum(value: Any, enum_type: type[Enum], where: str) -> Any:
    if not isinstance(value, str):
        raise ContractError(f"{where}: expected a string enum value")
    allowed = {member.value for member in enum_type}
    if value not in allowed:
        raise ContractError(f"{where}: unknown value {value!r}; allowed: {sorted(allowed)}")
    return enum_type(value)


def _require_str(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise ContractError(f"{where}: expected a string")
    return value


def _require_int(value: Any, where: str, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ContractError(f"{where}: expected an integer >= {minimum}")
    return value


def _validate_evidence_list(
    raw: Any,
    where: str,
    *,
    limits: AnswerLimits,
    blocks: dict[str, dict[str, Any]],
    require_nonempty: bool,
) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise ContractError(f"{where}.evidence: expected a list")
    if require_nonempty and not raw:
        raise ContractError(f"{where}.evidence: positive claim needs at least one citation")
    if len(raw) > limits.max_evidence_items:
        raise ContractError(
            f"{where}.evidence: at most {limits.max_evidence_items} items allowed"
        )
    validated: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        item_where = f"{where}.evidence[{index}]"
        mapping = _require_mapping(item, item_where)
        _require_exact_keys(mapping, EVIDENCE_KEYS, item_where)
        block_id = _require_str(mapping["block_id"], f"{item_where}.block_id")
        if not block_id:
            raise ContractError(f"{item_where}.block_id: must not be empty")
        if block_id not in blocks:
            raise ContractError(f"{item_where}.block_id: unknown context block {block_id!r}")
        block = blocks[block_id]
        path = mapping["path"]
        if path is not None:
            path = _require_str(path, f"{item_where}.path")
        block_path = _require_str(block["path"], f"{block_id}.path") if block["path"] is not None else None
        if block_path is not None and path != block_path:
            raise ContractError(
                f"{item_where}.path {path!r} does not match block path {block_path!r}"
            )
        if block_path is None and path is not None:
            raise ContractError(f"{item_where}.path: block {block_id!r} has no path")
        line_start_raw = mapping["line_start"]
        line_end_raw = mapping["line_end"]
        if (line_start_raw is None) != (line_end_raw is None):
            raise ContractError(f"{item_where}: line_start and line_end must be both null or ints")
        line_start: int | None = None
        line_end: int | None = None
        if line_start_raw is not None:
            line_start = _require_int(line_start_raw, f"{item_where}.line_start", minimum=1)
            line_end = _require_int(line_end_raw, f"{item_where}.line_end", minimum=1)
            if line_end < line_start:
                raise ContractError(f"{item_where}: line_end < line_start")
            block_start = block["line_start"]
            block_end = block["line_end"]
            if block_start is not None and block_end is not None:
                if line_start < block_start or line_end > block_end:
                    raise ContractError(
                        f"{item_where}: lines {line_start}-{line_end} outside block range "
                        f"{block_start}-{block_end}"
                    )
        quote = _require_str(mapping["quote"], f"{item_where}.quote")
        if not quote.strip():
            raise ContractError(f"{item_where}.quote: must not be empty")
        if len(quote) > limits.max_quote_chars:
            raise ContractError(
                f"{item_where}.quote: {len(quote)} chars exceeds {limits.max_quote_chars}"
            )
        content = _require_str(block["content"], f"{block_id}.content")
        if _normalized(quote) not in _normalized(content):
            raise ContractError(f"{item_where}.quote: not found in block {block_id!r}")
        validated.append({
            "block_id": block_id,
            "path": path,
            "line_start": line_start,
            "line_end": line_end,
            "quote": quote,
        })
    return validated


def _validate_claim(
    name: str,
    raw: Any,
    *,
    limits: AnswerLimits,
    blocks: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    where = f"claims.{name}"
    mapping = _require_mapping(raw, where)
    _require_exact_keys(mapping, CLAIM_KEYS[name], where)
    if name in ("created_debt", "removed_debt"):
        value = _enum(mapping["value"], ClaimValue, f"{where}.value").value
        kinds_raw = mapping["kinds"]
        if not isinstance(kinds_raw, list):
            raise ContractError(f"{where}.kinds: expected a list")
        kinds = [_enum(item, DebtKind, f"{where}.kinds[]").value for item in kinds_raw]
        if len(set(kinds)) != len(kinds):
            raise ContractError(f"{where}.kinds: duplicate values")
        if value == ClaimValue.YES.value and not kinds:
            raise ContractError(f"{where}.kinds: value yes requires at least one kind")
        if value != ClaimValue.YES.value and kinds:
            raise ContractError(f"{where}.kinds: only value yes may list kinds")
        require_evidence = value == ClaimValue.YES.value
        evidence = _validate_evidence_list(
            mapping["evidence"], where, limits=limits, blocks=blocks,
            require_nonempty=require_evidence,
        )
        return {
            "value": value,
            "kinds": kinds,
            "confidence": _enum(mapping["confidence"], Confidence, f"{where}.confidence").value,
            "evidence": evidence,
        }
    if name == "precedent_present":
        value = _enum(mapping["value"], ClaimValue, f"{where}.value").value
        scope = _enum(mapping["scope"], PrecedentScope, f"{where}.scope").value
        if value == ClaimValue.YES.value and scope == PrecedentScope.NONE.value:
            raise ContractError(f"{where}.scope: value yes requires file, dir or repo")
        if value != ClaimValue.YES.value and scope != PrecedentScope.NONE.value:
            raise ContractError(f"{where}.scope: non-yes value requires scope none")
        evidence = _validate_evidence_list(
            mapping["evidence"], where, limits=limits, blocks=blocks,
            require_nonempty=value == ClaimValue.YES.value,
        )
        return {
            "value": value,
            "scope": scope,
            "confidence": _enum(mapping["confidence"], Confidence, f"{where}.confidence").value,
            "evidence": evidence,
        }
    value = _enum(mapping["value"], SimilarityValue, f"{where}.value").value
    positive = value in (SimilarityValue.COPY.value, SimilarityValue.PATTERN.value)
    evidence = _validate_evidence_list(
        mapping["evidence"], where, limits=limits, blocks=blocks,
        require_nonempty=positive,
    )
    return {
        "value": value,
        "confidence": _enum(mapping["confidence"], Confidence, f"{where}.confidence").value,
        "evidence": evidence,
    }


def _validate_uncertainty(
    raw: Any,
    claims: dict[str, dict[str, Any]],
    *,
    limits: AnswerLimits,
) -> dict[str, Any]:
    mapping = _require_mapping(raw, "uncertainty")
    _require_exact_keys(mapping, UNCERTAINTY_KEYS, "uncertainty")
    level = _enum(mapping["level"], UncertaintyLevel, "uncertainty.level").value
    notes_raw = mapping["notes"]
    if not isinstance(notes_raw, list):
        raise ContractError("uncertainty.notes: expected a list")
    if len(notes_raw) > limits.max_notes:
        raise ContractError(f"uncertainty.notes: at most {limits.max_notes} notes allowed")
    notes: list[str] = []
    for index, note in enumerate(notes_raw):
        text = _require_str(note, f"uncertainty.notes[{index}]")
        if not text.strip():
            raise ContractError(f"uncertainty.notes[{index}]: must not be empty")
        if len(text) > limits.max_note_chars:
            raise ContractError(
                f"uncertainty.notes[{index}]: {len(text)} chars exceeds {limits.max_note_chars}"
            )
        notes.append(text)
    has_uncertain = any(claim["value"] == ClaimValue.UNCERTAIN.value for claim in claims.values())
    if has_uncertain and level == UncertaintyLevel.NONE.value:
        raise ContractError("uncertainty.level: cannot be none when a claim is uncertain")
    return {"level": level, "notes": notes}


def validate_answer(
    payload: Any,
    *,
    schema_version: str,
    blocks: dict[str, dict[str, Any]],
    limits: AnswerLimits,
) -> ValidatedAnswer:
    """Validate a decoded model answer against the contract and supplied context blocks."""
    mapping = _require_mapping(payload, "answer")
    if "schema_version" not in mapping:
        raise ContractError("answer: missing key 'schema_version'")
    if mapping["schema_version"] != schema_version:
        raise ContractError(
            f"answer.schema_version: expected {schema_version!r}, got {mapping['schema_version']!r}"
        )
    if "status" not in mapping:
        raise ContractError("answer: missing key 'status'")
    status = _enum(mapping["status"], AnswerStatus, "answer.status")
    if status == AnswerStatus.REFUSED:
        _require_exact_keys(mapping, TOP_LEVEL_REFUSED_KEYS, "answer")
        reason = _enum(mapping["refusal_reason"], RefusalReason, "answer.refusal_reason")
        if reason not in MODEL_REFUSAL_REASONS:
            raise ContractError(
                f"answer.refusal_reason: model may not use internal reason {reason.value!r}"
            )
        note = _require_str(mapping["note"], "answer.note")
        if len(note) > limits.max_note_chars:
            raise ContractError(
                f"answer.note: {len(note)} chars exceeds {limits.max_note_chars}"
            )
        return ValidatedAnswer(
            status=status,
            payload={
                "schema_version": schema_version,
                "status": status.value,
                "refusal_reason": reason.value,
                "note": note,
            },
            refusal_reason=reason,
        )
    _require_exact_keys(mapping, TOP_LEVEL_OK_KEYS, "answer")
    claims_raw = _require_mapping(mapping["claims"], "claims")
    _require_exact_keys(claims_raw, frozenset(CLAIM_NAMES), "claims")
    claims = {
        name: _validate_claim(name, claims_raw[name], limits=limits, blocks=blocks)
        for name in CLAIM_NAMES
    }
    uncertainty = _validate_uncertainty(mapping["uncertainty"], claims, limits=limits)
    return ValidatedAnswer(
        status=status,
        payload={
            "schema_version": schema_version,
            "status": status.value,
            "claims": claims,
            "uncertainty": uncertainty,
        },
        refusal_reason=None,
    )


def extract_evidence(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten claim-level evidence for separate storage in the call cache."""
    claims = payload["claims"]
    evidence: list[dict[str, Any]] = []
    for claim_name in CLAIM_NAMES:
        for item in claims[claim_name]["evidence"]:
            evidence.append({"claim": claim_name, **item})
    return evidence
