"""Typed configuration loader. Missing keys are errors, never silent defaults."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


class ConfigError(Exception):
    pass


SUPPORTED_LANG_GROUPS = ("ts_js", "python", "cpp", "go", "java")


def _req(mapping: dict[str, Any], key: str, where: str) -> Any:
    if key not in mapping:
        raise ConfigError(f"{where}: missing required key '{key}'")
    value = mapping[key]
    if value is None:
        raise ConfigError(f"{where}.{key}: null is not a value")
    return value


@dataclass(frozen=True)
class Paths:
    catalog_db: Path
    cache_dir: Path
    exports_dir: Path
    samples_dir: Path
    reports_dir: Path


@dataclass(frozen=True)
class Limits:
    disk_budget_bytes: int
    repo_min_size_kb: int
    repo_max_size_kb: int
    clone_timeout_seconds: int
    checkout_timeout_seconds: int
    git_timeout_seconds: int
    max_attempts: int
    retry_backoff_seconds: int
    workers: int
    search_per_page: int
    search_pages_per_strategy: int
    api_wait_max_seconds: int
    history_days: int
    min_agent_commits_year: int
    max_agent_commits_sample: int
    max_human_commits_sample: int
    human_size_band_factor: float
    commit_diff_try_limit: int
    sampling_headroom_bytes: int
    min_own_loc: int
    target_repos: int
    target_by_lang: dict[str, int]
    min_cell_repos: int
    selection_version: int
    analyzer_version: str


@dataclass(frozen=True)
class InferredAttribution:
    min_body_chars: int
    min_bullets: int
    min_paragraphs: int
    confidence: str


@dataclass(frozen=True)
class Attribution:
    agent_identity_patterns: tuple[str, ...]
    agent_trailer_patterns: tuple[str, ...]
    non_ai_identity_patterns: tuple[str, ...]
    inferred: InferredAttribution
    assistant_files: tuple[str, ...]
    human_proxy_kind: str


@dataclass(frozen=True)
class Strategy:
    name: str
    lang_group: str
    query: str


@dataclass(frozen=True)
class Background:
    window_hours: int
    lookback_windows: int
    window_fields: tuple[str, ...]
    history_refresh_interval_seconds: int


@dataclass(frozen=True)
class ManifestSettings:
    name: str
    seed: int | None
    holdout_fraction: float
    target_agent_commits: int | None
    pilot_manifest: Path | None


@dataclass(frozen=True)
class Config:
    root: Path
    version: int
    paths: Paths
    limits: Limits
    attribution: Attribution
    strategies: tuple[Strategy, ...]
    background: Background
    overrides: dict[str, Any]
    manifest: ManifestSettings


def _parse_limits(raw: dict[str, Any]) -> Limits:
    where = "limits"
    target_by_lang_raw = _req(raw, "target_by_lang", where)
    if not isinstance(target_by_lang_raw, dict) or not target_by_lang_raw:
        raise ConfigError("limits.target_by_lang must be a non-empty mapping")
    target_by_lang = {}
    for key, value in target_by_lang_raw.items():
        if str(key) not in SUPPORTED_LANG_GROUPS:
            raise ConfigError(f"limits.target_by_lang.{key} unknown language group")
        if not isinstance(value, int) or value <= 0:
            raise ConfigError(f"limits.target_by_lang.{key} must be a positive integer")
        target_by_lang[str(key)] = value
    target_repos = int(_req(raw, "target_repos", where))
    if sum(target_by_lang.values()) != target_repos:
        raise ConfigError("limits.target_by_lang must sum to limits.target_repos")
    analyzer = _req(raw, "analyzer_version", where)
    if not isinstance(analyzer, str) or not analyzer:
        raise ConfigError("limits.analyzer_version must be a non-empty string")
    return Limits(
        disk_budget_bytes=int(_req(raw, "disk_budget_bytes", where)),
        repo_min_size_kb=int(_req(raw, "repo_min_size_kb", where)),
        repo_max_size_kb=int(_req(raw, "repo_max_size_kb", where)),
        clone_timeout_seconds=int(_req(raw, "clone_timeout_seconds", where)),
        checkout_timeout_seconds=int(_req(raw, "checkout_timeout_seconds", where)),
        git_timeout_seconds=int(_req(raw, "git_timeout_seconds", where)),
        max_attempts=int(_req(raw, "max_attempts", where)),
        retry_backoff_seconds=int(_req(raw, "retry_backoff_seconds", where)),
        workers=int(_req(raw, "workers", where)),
        search_per_page=int(_req(raw, "search_per_page", where)),
        search_pages_per_strategy=int(_req(raw, "search_pages_per_strategy", where)),
        api_wait_max_seconds=int(_req(raw, "api_wait_max_seconds", where)),
        history_days=int(_req(raw, "history_days", where)),
        min_agent_commits_year=int(_req(raw, "min_agent_commits_year", where)),
        max_agent_commits_sample=int(_req(raw, "max_agent_commits_sample", where)),
        max_human_commits_sample=int(_req(raw, "max_human_commits_sample", where)),
        human_size_band_factor=float(_req(raw, "human_size_band_factor", where)),
        commit_diff_try_limit=int(_req(raw, "commit_diff_try_limit", where)),
        sampling_headroom_bytes=int(_req(raw, "sampling_headroom_bytes", where)),
        min_own_loc=int(_req(raw, "min_own_loc", where)),
        target_repos=target_repos,
        target_by_lang=target_by_lang,
        min_cell_repos=int(_req(raw, "min_cell_repos", where)),
        selection_version=int(_req(raw, "selection_version", where)),
        analyzer_version=analyzer,
    )


def _parse_strategy(raw: dict[str, Any], index: int) -> Strategy:
    where = f"discovery.strategies[{index}]"
    lang_group = str(_req(raw, "lang_group", where))
    if lang_group not in SUPPORTED_LANG_GROUPS:
        raise ConfigError(f"{where}.lang_group unknown: {lang_group}")
    query = str(_req(raw, "query", where)).strip()
    if not query:
        raise ConfigError(f"{where}.query must not be empty")
    return Strategy(name=str(_req(raw, "name", where)), lang_group=lang_group, query=query)


def _parse_background(raw: dict[str, Any]) -> Background:
    where = "background"
    window_hours = int(_req(raw, "window_hours", where))
    lookback_windows = int(_req(raw, "lookback_windows", where))
    if window_hours <= 0:
        raise ConfigError("background.window_hours must be positive")
    if lookback_windows <= 0:
        raise ConfigError("background.lookback_windows must be positive")
    fields_raw = _req(raw, "window_fields", where)
    if not isinstance(fields_raw, list) or not fields_raw:
        raise ConfigError("background.window_fields must be a non-empty list")
    fields = tuple(str(value) for value in fields_raw)
    if any(value not in ("created", "pushed") for value in fields):
        raise ConfigError("background.window_fields supports only created and pushed")
    if len(set(fields)) != len(fields):
        raise ConfigError("background.window_fields must be unique")
    interval = int(_req(raw, "history_refresh_interval_seconds", where))
    if interval <= 0:
        raise ConfigError("background.history_refresh_interval_seconds must be positive")
    return Background(
        window_hours=window_hours,
        lookback_windows=lookback_windows,
        window_fields=fields,
        history_refresh_interval_seconds=interval,
    )


def _nullable(mapping: dict[str, Any], key: str, where: str) -> Any:
    if key not in mapping:
        raise ConfigError(f"{where}: missing required key '{key}'")
    return mapping[key]


def _parse_manifest(raw: dict[str, Any]) -> ManifestSettings:
    where = "manifest"
    name = _req(raw, "name", where)
    if not isinstance(name, str) or not name or any(ch in name for ch in "/\\"):
        raise ConfigError("manifest.name must be a non-empty file-safe string")
    seed_raw = _nullable(raw, "seed", where)
    if seed_raw is not None and (not isinstance(seed_raw, int) or isinstance(seed_raw, bool)):
        raise ConfigError("manifest.seed must be an integer or null")
    fraction_raw = _req(raw, "holdout_fraction", where)
    if isinstance(fraction_raw, bool) or not isinstance(fraction_raw, (int, float)):
        raise ConfigError("manifest.holdout_fraction must be a number")
    fraction = float(fraction_raw)
    if fraction < 0.0 or fraction >= 1.0:
        raise ConfigError("manifest.holdout_fraction must be in [0, 1)")
    target_raw = _nullable(raw, "target_agent_commits", where)
    if target_raw is not None and (not isinstance(target_raw, int)
                                   or isinstance(target_raw, bool) or target_raw <= 0):
        raise ConfigError("manifest.target_agent_commits must be a positive integer or null")
    pilot_raw = _nullable(raw, "pilot_manifest", where)
    if pilot_raw is not None and (not isinstance(pilot_raw, str) or not pilot_raw.strip()):
        raise ConfigError("manifest.pilot_manifest must be a non-empty path or null")
    if fraction > 0.0:
        if seed_raw is None:
            raise ConfigError("manifest.seed is required when holdout_fraction > 0")
        if pilot_raw is None:
            raise ConfigError("manifest.pilot_manifest is required when holdout_fraction > 0")
    return ManifestSettings(
        name=name,
        seed=seed_raw,
        holdout_fraction=fraction,
        target_agent_commits=target_raw,
        pilot_manifest=Path(pilot_raw) if pilot_raw is not None else None,
    )


def load_config(path: Path) -> Config:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ConfigError("config root must be a mapping")
    if int(_req(raw, "version", "config")) != 1:
        raise ConfigError("unsupported config version")

    paths_raw = _req(raw, "paths", "config")
    paths = Paths(
        catalog_db=Path(_req(paths_raw, "catalog_db", "paths")),
        cache_dir=Path(_req(paths_raw, "cache_dir", "paths")),
        exports_dir=Path(_req(paths_raw, "exports_dir", "paths")),
        samples_dir=Path(_req(paths_raw, "samples_dir", "paths")),
        reports_dir=Path(_req(paths_raw, "reports_dir", "paths")),
    )

    limits = _parse_limits(_req(raw, "limits", "config"))

    attr_raw = _req(raw, "attribution", "config")
    inferred_raw = _req(attr_raw, "inferred", "attribution")
    inferred = InferredAttribution(
        min_body_chars=int(_req(inferred_raw, "min_body_chars", "attribution.inferred")),
        min_bullets=int(_req(inferred_raw, "min_bullets", "attribution.inferred")),
        min_paragraphs=int(_req(inferred_raw, "min_paragraphs", "attribution.inferred")),
        confidence=str(_req(inferred_raw, "confidence", "attribution.inferred")),
    )
    if inferred.min_body_chars <= 0 or inferred.min_bullets <= 0 or inferred.min_paragraphs <= 0:
        raise ConfigError("attribution.inferred thresholds must be positive")
    if not inferred.confidence:
        raise ConfigError("attribution.inferred.confidence must not be empty")
    attribution = Attribution(
        agent_identity_patterns=tuple(str(x) for x in _req(attr_raw, "agent_identity_patterns", "attribution")),
        agent_trailer_patterns=tuple(str(x) for x in _req(attr_raw, "agent_trailer_patterns", "attribution")),
        non_ai_identity_patterns=tuple(str(x) for x in _req(attr_raw, "non_ai_identity_patterns", "attribution")),
        inferred=inferred,
        assistant_files=tuple(str(x) for x in _req(attr_raw, "assistant_files", "attribution")),
        human_proxy_kind=str(_req(attr_raw, "human_proxy_kind", "attribution")),
    )
    if (not attribution.agent_identity_patterns or not attribution.agent_trailer_patterns
            or not attribution.non_ai_identity_patterns):
        raise ConfigError("attribution patterns must not be empty")
    if attribution.human_proxy_kind != "no_agent_marker":
        raise ConfigError("attribution.human_proxy_kind must be no_agent_marker")

    disc_raw = _req(raw, "discovery", "config")
    strategies_raw = _req(disc_raw, "strategies", "discovery")
    if not isinstance(strategies_raw, list) or not strategies_raw:
        raise ConfigError("discovery.strategies must be a non-empty list")
    strategies = tuple(_parse_strategy(item, i) for i, item in enumerate(strategies_raw))
    names = [s.name for s in strategies]
    if len(names) != len(set(names)):
        raise ConfigError("discovery.strategies names must be unique")

    background = _parse_background(_req(raw, "background", "config"))

    overrides = _req(raw, "overrides", "config")
    if not isinstance(overrides, dict):
        raise ConfigError("overrides must be a mapping")
    manifest = _parse_manifest(_req(raw, "manifest", "config"))

    root = path.resolve().parent.parent
    return Config(
        root=root,
        version=1,
        paths=paths,
        limits=limits,
        attribution=attribution,
        strategies=strategies,
        background=background,
        overrides=overrides,
        manifest=manifest,
    )


def resolve(cfg: Config, rel: Path) -> Path:
    return rel if rel.is_absolute() else cfg.root / rel
