"""Strict semantic-layer config loader. Missing, null and unknown keys are errors."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .contract import AnswerLimits


class SemanticConfigError(Exception):
    pass


@dataclass(frozen=True)
class SemanticPaths:
    pilot_config: Path
    cache_db: Path
    log_file: Path
    annotations_dir: Path
    reports_dir: Path


@dataclass(frozen=True)
class PromptConfig:
    version: str
    path: Path


@dataclass(frozen=True)
class ProviderConfig:
    mode: str
    model: str
    live_calls_enabled: bool
    owner_confirmation: str | None


@dataclass(frozen=True)
class BudgetConfig:
    max_calls: int
    max_output_tokens_per_call: int
    max_cost_micros: int | None


@dataclass(frozen=True)
class RetryConfig:
    max_attempts: int
    backoff_seconds: float
    timeout_seconds: float


@dataclass(frozen=True)
class ContextConfig:
    max_chars: int
    max_estimated_tokens: int
    token_estimate_divisor: int
    max_files: int
    max_file_diff_chars: int
    max_base_lines: int
    max_base_chars: int
    max_neighbors: int
    max_neighbor_lines: int
    max_neighbor_chars: int
    max_commit_message_chars: int
    max_history_commits: int
    max_history_chars: int
    git_timeout_seconds: int


@dataclass(frozen=True)
class SubsampleConfig:
    version: str
    seed: int
    per_stratum: int
    strata: tuple[str, ...]


@dataclass(frozen=True)
class SemanticConfig:
    root: Path
    version: int
    paths: SemanticPaths
    schema_version: str
    analyzer_version: str
    prompt: PromptConfig
    provider: ProviderConfig
    budget: BudgetConfig
    retry: RetryConfig
    context: ContextConfig
    answer: AnswerLimits
    subsample: SubsampleConfig


@dataclass(frozen=True)
class PromptTemplate:
    version: str
    path: Path
    text: str
    sha256: str


def _mapping(raw: Any, where: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise SemanticConfigError(f"{where}: expected a mapping")
    return raw


def _require_keys(mapping: dict[str, Any], expected: set[str], where: str) -> None:
    actual = set(mapping)
    missing = sorted(expected - actual)
    unknown = sorted(actual - expected)
    if missing:
        raise SemanticConfigError(f"{where}: missing required key(s): {', '.join(missing)}")
    if unknown:
        raise SemanticConfigError(f"{where}: unknown key(s): {', '.join(unknown)}")


def _value(mapping: dict[str, Any], key: str, where: str) -> Any:
    if key not in mapping:
        raise SemanticConfigError(f"{where}: missing required key '{key}'")
    value = mapping[key]
    if value is None:
        raise SemanticConfigError(f"{where}.{key}: null is not a value")
    return value


def _nullable_value(mapping: dict[str, Any], key: str, where: str) -> Any:
    if key not in mapping:
        raise SemanticConfigError(f"{where}: missing required key '{key}'")
    return mapping[key]


def _string(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SemanticConfigError(f"{where}: expected a non-empty string")
    return value


def _positive_int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise SemanticConfigError(f"{where}: expected a positive integer")
    return value


def _nonnegative_int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SemanticConfigError(f"{where}: expected a non-negative integer")
    return value


def _positive_float(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) <= 0:
        raise SemanticConfigError(f"{where}: expected a positive number")
    return float(value)


def _nonnegative_float(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) < 0:
        raise SemanticConfigError(f"{where}: expected a non-negative number")
    return float(value)


def _boolean(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise SemanticConfigError(f"{where}: expected a boolean")
    return value


def _parse_paths(raw: Any) -> SemanticPaths:
    mapping = _mapping(raw, "paths")
    _require_keys(
        mapping,
        {"pilot_config", "cache_db", "log_file", "annotations_dir", "reports_dir"},
        "paths",
    )
    return SemanticPaths(
        pilot_config=Path(_string(_value(mapping, "pilot_config", "paths"), "paths.pilot_config")),
        cache_db=Path(_string(_value(mapping, "cache_db", "paths"), "paths.cache_db")),
        log_file=Path(_string(_value(mapping, "log_file", "paths"), "paths.log_file")),
        annotations_dir=Path(
            _string(_value(mapping, "annotations_dir", "paths"), "paths.annotations_dir")
        ),
        reports_dir=Path(_string(_value(mapping, "reports_dir", "paths"), "paths.reports_dir")),
    )


def _parse_prompt(raw: Any) -> PromptConfig:
    mapping = _mapping(raw, "prompt")
    _require_keys(mapping, {"version", "path"}, "prompt")
    return PromptConfig(
        version=_string(_value(mapping, "version", "prompt"), "prompt.version"),
        path=Path(_string(_value(mapping, "path", "prompt"), "prompt.path")),
    )


def _parse_provider(raw: Any) -> ProviderConfig:
    mapping = _mapping(raw, "provider")
    _require_keys(mapping, {"mode", "model", "live_calls_enabled", "owner_confirmation"}, "provider")
    mode = _string(_value(mapping, "mode", "provider"), "provider.mode")
    if mode not in ("fake", "live"):
        raise SemanticConfigError("provider.mode must be 'fake' or 'live'")
    model = _string(_value(mapping, "model", "provider"), "provider.model")
    live = _boolean(_value(mapping, "live_calls_enabled", "provider"), "provider.live_calls_enabled")
    confirmation_raw = _nullable_value(mapping, "owner_confirmation", "provider")
    confirmation: str | None
    if confirmation_raw is None:
        confirmation = None
    else:
        confirmation = _string(confirmation_raw, "provider.owner_confirmation")
    if mode == "fake":
        if live or confirmation is not None:
            raise SemanticConfigError(
                "provider: fake mode requires live_calls_enabled=false and owner_confirmation=null"
            )
    else:
        if not live or confirmation is None:
            raise SemanticConfigError(
                "provider: live mode requires live_calls_enabled=true and a non-empty "
                "owner_confirmation"
            )
    return ProviderConfig(
        mode=mode,
        model=model,
        live_calls_enabled=live,
        owner_confirmation=confirmation,
    )


def _parse_budget(raw: Any, provider: ProviderConfig) -> BudgetConfig:
    mapping = _mapping(raw, "budget")
    _require_keys(mapping, {"max_calls", "max_output_tokens_per_call", "max_cost_micros"}, "budget")
    max_calls = _positive_int(_value(mapping, "max_calls", "budget"), "budget.max_calls")
    max_out = _positive_int(
        _value(mapping, "max_output_tokens_per_call", "budget"),
        "budget.max_output_tokens_per_call",
    )
    cost_raw = _nullable_value(mapping, "max_cost_micros", "budget")
    max_cost: int | None
    if cost_raw is None:
        max_cost = None
    else:
        max_cost = _nonnegative_int(cost_raw, "budget.max_cost_micros")
    if provider.mode == "live" and max_cost is None:
        raise SemanticConfigError("budget.max_cost_micros is required in live mode")
    return BudgetConfig(
        max_calls=max_calls,
        max_output_tokens_per_call=max_out,
        max_cost_micros=max_cost,
    )


def _parse_retry(raw: Any) -> RetryConfig:
    mapping = _mapping(raw, "retry")
    _require_keys(mapping, {"max_attempts", "backoff_seconds", "timeout_seconds"}, "retry")
    max_attempts = _positive_int(
        _value(mapping, "max_attempts", "retry"), "retry.max_attempts",
    )
    backoff = _nonnegative_float(
        _value(mapping, "backoff_seconds", "retry"), "retry.backoff_seconds",
    )
    timeout = _positive_float(
        _value(mapping, "timeout_seconds", "retry"), "retry.timeout_seconds",
    )
    return RetryConfig(max_attempts=max_attempts, backoff_seconds=backoff, timeout_seconds=timeout)


def _parse_context(raw: Any) -> ContextConfig:
    mapping = _mapping(raw, "context")
    keys = {
        "max_chars", "max_estimated_tokens", "token_estimate_divisor", "max_files",
        "max_file_diff_chars", "max_base_lines", "max_base_chars", "max_neighbors",
        "max_neighbor_lines", "max_neighbor_chars", "max_commit_message_chars",
        "max_history_commits", "max_history_chars", "git_timeout_seconds",
    }
    _require_keys(mapping, keys, "context")
    return ContextConfig(
        max_chars=_positive_int(_value(mapping, "max_chars", "context"), "context.max_chars"),
        max_estimated_tokens=_positive_int(
            _value(mapping, "max_estimated_tokens", "context"), "context.max_estimated_tokens",
        ),
        token_estimate_divisor=_positive_int(
            _value(mapping, "token_estimate_divisor", "context"),
            "context.token_estimate_divisor",
        ),
        max_files=_positive_int(
            _value(mapping, "max_files", "context"), "context.max_files",
        ),
        max_file_diff_chars=_positive_int(
            _value(mapping, "max_file_diff_chars", "context"),
            "context.max_file_diff_chars",
        ),
        max_base_lines=_positive_int(
            _value(mapping, "max_base_lines", "context"), "context.max_base_lines",
        ),
        max_base_chars=_positive_int(
            _value(mapping, "max_base_chars", "context"), "context.max_base_chars",
        ),
        max_neighbors=_nonnegative_int(
            _value(mapping, "max_neighbors", "context"), "context.max_neighbors",
        ),
        max_neighbor_lines=_positive_int(
            _value(mapping, "max_neighbor_lines", "context"), "context.max_neighbor_lines",
        ),
        max_neighbor_chars=_positive_int(
            _value(mapping, "max_neighbor_chars", "context"), "context.max_neighbor_chars",
        ),
        max_commit_message_chars=_positive_int(
            _value(mapping, "max_commit_message_chars", "context"),
            "context.max_commit_message_chars",
        ),
        max_history_commits=_positive_int(
            _value(mapping, "max_history_commits", "context"),
            "context.max_history_commits",
        ),
        max_history_chars=_positive_int(
            _value(mapping, "max_history_chars", "context"), "context.max_history_chars",
        ),
        git_timeout_seconds=_positive_int(
            _value(mapping, "git_timeout_seconds", "context"), "context.git_timeout_seconds",
        ),
    )


def _parse_answer(raw: Any) -> AnswerLimits:
    mapping = _mapping(raw, "answer")
    _require_keys(
        mapping,
        {"max_quote_chars", "max_note_chars", "max_notes", "max_evidence_items"},
        "answer",
    )
    return AnswerLimits(
        max_quote_chars=_positive_int(
            _value(mapping, "max_quote_chars", "answer"), "answer.max_quote_chars",
        ),
        max_note_chars=_positive_int(
            _value(mapping, "max_note_chars", "answer"), "answer.max_note_chars",
        ),
        max_notes=_positive_int(
            _value(mapping, "max_notes", "answer"), "answer.max_notes",
        ),
        max_evidence_items=_positive_int(
            _value(mapping, "max_evidence_items", "answer"), "answer.max_evidence_items",
        ),
    )


def _parse_subsample(raw: Any) -> SubsampleConfig:
    mapping = _mapping(raw, "subsample")
    _require_keys(mapping, {"version", "seed", "per_stratum", "strata"}, "subsample")
    version = _string(_value(mapping, "version", "subsample"), "subsample.version")
    seed_raw = _value(mapping, "seed", "subsample")
    if isinstance(seed_raw, bool) or not isinstance(seed_raw, int):
        raise SemanticConfigError("subsample.seed: expected an integer")
    per_stratum = _positive_int(
        _value(mapping, "per_stratum", "subsample"), "subsample.per_stratum",
    )
    strata_raw = _value(mapping, "strata", "subsample")
    if not isinstance(strata_raw, list) or not strata_raw:
        raise SemanticConfigError("subsample.strata: expected a non-empty list")
    strata = tuple(_string(item, "subsample.strata[]") for item in strata_raw)
    if len(set(strata)) != len(strata):
        raise SemanticConfigError("subsample.strata: duplicate values")
    return SubsampleConfig(
        version=version, seed=seed_raw, per_stratum=per_stratum, strata=strata,
    )


def load_semantic_config(path: Path) -> SemanticConfig:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    mapping = _mapping(raw, "config")
    _require_keys(
        mapping,
        {
            "version", "paths", "schema_version", "analyzer_version", "prompt",
            "provider", "budget", "retry", "context", "answer", "subsample",
        },
        "config",
    )
    version_raw = _value(mapping, "version", "config")
    if isinstance(version_raw, bool) or not isinstance(version_raw, int) or version_raw != 1:
        raise SemanticConfigError("config.version: unsupported version (expected 1)")
    schema_version = _string(_value(mapping, "schema_version", "config"), "config.schema_version")
    analyzer_version = _string(
        _value(mapping, "analyzer_version", "config"), "config.analyzer_version",
    )
    prompt = _parse_prompt(_value(mapping, "prompt", "config"))
    provider = _parse_provider(_value(mapping, "provider", "config"))
    budget = _parse_budget(_value(mapping, "budget", "config"), provider)
    retry = _parse_retry(_value(mapping, "retry", "config"))
    context = _parse_context(_value(mapping, "context", "config"))
    answer = _parse_answer(_value(mapping, "answer", "config"))
    subsample = _parse_subsample(_value(mapping, "subsample", "config"))
    paths = _parse_paths(_value(mapping, "paths", "config"))
    root = path.resolve().parent.parent
    return SemanticConfig(
        root=root,
        version=1,
        paths=paths,
        schema_version=schema_version,
        analyzer_version=analyzer_version,
        prompt=prompt,
        provider=provider,
        budget=budget,
        retry=retry,
        context=context,
        answer=answer,
        subsample=subsample,
    )


def resolve_path(cfg: SemanticConfig, rel: Path) -> Path:
    return rel if rel.is_absolute() else cfg.root / rel


def load_prompt(cfg: SemanticConfig) -> PromptTemplate:
    path = resolve_path(cfg, cfg.prompt.path)
    if not path.is_file():
        raise SemanticConfigError(f"prompt file does not exist: {path}")
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        raise SemanticConfigError(f"prompt file is empty: {path}")
    if text.count("{context_json}") != 1:
        raise SemanticConfigError(
            f"prompt file must contain exactly one '{{context_json}}' placeholder: {path}"
        )
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return PromptTemplate(
        version=cfg.prompt.version, path=path, text=text, sha256=digest,
    )
