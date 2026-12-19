"""Dry-run orchestration, usage/cost summary and report rendering."""
from __future__ import annotations

import json
import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import adapter as adapter_mod
from . import cache as cache_mod
from . import context as context_mod
from .adapter import SemanticAdapter, SafeLogger, build_client
from .config import SemanticConfig, load_prompt
from .contract import CLAIM_NAMES
from .sampling import CALIBRATION_CLAIMS, load_contexts_jsonl, load_manifest


class DryRunError(RuntimeError):
    pass


def deterministic_clock(start: str = "2026-12-19T00:00:00Z"):
    base = datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone(timezone.utc)
    state = {"ticks": 0}

    def now() -> str:
        current = base + timedelta(seconds=state["ticks"])
        state["ticks"] += 1
        return current.strftime("%Y-%m-%dT%H:%M:%SZ")

    return now


def _context_for_row(
    row: dict[str, Any],
    contexts: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    annotation_id = row["annotation_id"]
    if annotation_id not in contexts:
        raise DryRunError(f"context for {annotation_id} is missing")
    entry = contexts[annotation_id]
    for field in ("repo_id", "full_name", "sha", "attribution_role"):
        if entry[field] != row[field]:
            raise DryRunError(
                f"context {annotation_id} field {field} disagrees with manifest"
            )
    document = context_mod.validate_context_document(entry["context"])
    if document["context_hash"] != row["context_hash"]:
        raise DryRunError(
            f"context {annotation_id} hash disagrees with manifest"
        )
    return document


def _parse_usage(record: cache_mod.SemanticCallRecord) -> dict[str, Any] | None:
    if record.usage_json is None:
        return None
    usage = json.loads(record.usage_json)
    expected = {"input_tokens", "output_tokens", "cached_input_tokens", "token_source"}
    if not isinstance(usage, dict) or set(usage) != expected:
        raise DryRunError("stored usage_json has unexpected keys")
    return usage


def _parse_cost(record: cache_mod.SemanticCallRecord) -> dict[str, Any] | None:
    if record.cost_json is None:
        return None
    cost = json.loads(record.cost_json)
    expected = {"amount_micros", "currency", "source"}
    if not isinstance(cost, dict) or set(cost) != expected:
        raise DryRunError("stored cost_json has unexpected keys")
    return cost


def _row_outcome(
    annotation_id: str,
    stratum: str,
    outcome: adapter_mod.CallOutcome,
    prompt_chars: int,
) -> dict[str, Any]:
    record = outcome.record
    return {
        "annotation_id": annotation_id,
        "stratum": stratum,
        "state": record.state.value,
        "next_action": record.next_action.value,
        "cache_hit": outcome.cache_hit,
        "client_calls": outcome.client_calls,
        "attempt": record.attempt,
        "cycle": record.cycle,
        "error_code": record.error_code.value if record.error_code is not None else None,
        "refusal_reason": record.refusal_reason.value
        if record.refusal_reason is not None else None,
        "usage": _parse_usage(record),
        "cost": _parse_cost(record),
        "prompt_chars": prompt_chars,
    }


def _aggregate_pass(pass_rows: list[dict[str, Any]], pass_index: int) -> dict[str, Any]:
    states: Counter[str] = Counter()
    usage_total: Counter[str] = Counter()
    token_sources: Counter[str] = Counter()
    cost_known = 0
    cost_unreported = 0
    cost_sources: Counter[str] = Counter()
    for row in pass_rows:
        states[row["state"]] += 1
        if row["usage"] is not None:
            for field in ("input_tokens", "output_tokens", "cached_input_tokens"):
                usage_total[field] += int(row["usage"][field])
            token_sources[row["usage"]["token_source"]] += 1
        if row["cost"] is not None:
            cost_sources[row["cost"]["source"]] += 1
            amount = row["cost"]["amount_micros"]
            if amount is None:
                cost_unreported += 1
            else:
                cost_known += int(amount)
    calls = sum(row["client_calls"] for row in pass_rows)
    rows_with_calls = sum(1 for row in pass_rows if row["client_calls"] > 0)
    return {
        "pass": pass_index,
        "rows": pass_rows,
        "client_calls": calls,
        "cache_hits": sum(1 for row in pass_rows if row["cache_hit"]),
        "rows_with_calls": rows_with_calls,
        "retry_attempts": calls - rows_with_calls,
        "states": {key: states[key] for key in sorted(states)},
        "usage": {
            "input_tokens": usage_total["input_tokens"],
            "output_tokens": usage_total["output_tokens"],
            "cached_input_tokens": usage_total["cached_input_tokens"],
            "token_sources": {key: token_sources[key] for key in sorted(token_sources)},
        },
        "cost": {
            "known_total_micros": cost_known,
            "unreported_records": cost_unreported,
            "sources": {key: cost_sources[key] for key in sorted(cost_sources)},
        },
    }


def _input_stats(
    manifest: dict[str, Any],
    contexts: dict[str, dict[str, Any]],
    adapter: SemanticAdapter,
) -> dict[str, Any]:
    prompt_chars: list[int] = []
    context_chars: list[int] = []
    context_tokens: list[int] = []
    methods: set[str] = set()
    for row in manifest["rows"]:
        document = _context_for_row(row, contexts)
        prompt = adapter.render_prompt(document)
        prompt_chars.append(len(prompt))
        context_chars.append(document["total_chars"])
        context_tokens.append(document["estimated_tokens"])
        methods.add(document["token_estimate_method"])
    if len(methods) != 1:
        raise DryRunError(f"context documents use mixed token estimate methods: {methods}")
    return {
        "prompt_chars_total": sum(prompt_chars),
        "prompt_chars_min": min(prompt_chars),
        "prompt_chars_median": statistics.median(prompt_chars),
        "prompt_chars_max": max(prompt_chars),
        "context_chars_total": sum(context_chars),
        "context_chars_min": min(context_chars),
        "context_chars_median": statistics.median(context_chars),
        "context_chars_max": max(context_chars),
        "context_estimated_tokens_total": sum(context_tokens),
        "token_estimate_method": next(iter(methods)),
        "prompt_chars_by_annotation": {
            row["annotation_id"]: prompt_chars[index]
            for index, row in enumerate(manifest["rows"])
        },
    }


def _claim_counts(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts: dict[str, Counter[str]] = {claim: Counter() for claim in CLAIM_NAMES}
    statuses: Counter[str] = Counter()
    for row in rows:
        if row["response"] is None:
            continue
        status = row["response"]["status"]
        statuses[status] += 1
        if status != "ok":
            continue
        for claim in CLAIM_NAMES:
            value = row["response"]["claims"][claim]["value"]
            if value not in CALIBRATION_CLAIMS[claim]:
                raise DryRunError(f"unexpected claim value {value!r} for {claim}")
            counts[claim][value] += 1
    return {
        "response_statuses": {key: statuses[key] for key in sorted(statuses)},
        "claim_values": {
            claim: {
                value: counts[claim][value]
                for value in sorted(CALIBRATION_CLAIMS[claim])
            }
            for claim in CLAIM_NAMES
        },
    }


def run_dry_run(
    cfg: SemanticConfig,
    *,
    manifest_path: Path,
    contexts_path: Path,
    cache_db: Path,
    log_file: Path,
    passes: int = 2,
) -> dict[str, Any]:
    if cfg.provider.mode != "fake":
        raise adapter_mod.LiveCallsDisabled("dry run requires provider.mode=fake")
    if passes <= 0:
        raise DryRunError("passes must be positive")
    manifest = load_manifest(manifest_path)
    contexts = load_contexts_jsonl(contexts_path)
    if set(contexts) != {row["annotation_id"] for row in manifest["rows"]}:
        raise DryRunError("contexts annotation_id set does not match manifest")
    prompt = load_prompt(cfg)
    client = build_client(cfg)
    conn = cache_mod.connect_cache(cache_db)
    try:
        logger = SafeLogger(log_file)
        adapter = SemanticAdapter(
            cfg, conn, client, logger, prompt,
            now_fn=deterministic_clock(),
            sleep_fn=lambda _seconds: None,
        )
        inputs = _input_stats(manifest, contexts, adapter)
        pass_summaries: list[dict[str, Any]] = []
        for pass_index in range(1, passes + 1):
            pass_rows: list[dict[str, Any]] = []
            for row in manifest["rows"]:
                document = _context_for_row(row, contexts)
                outcome = adapter.run_item(
                    repo_id=int(row["repo_id"]),
                    full_name=row["full_name"],
                    sha=row["sha"],
                    attribution_role=row["attribution_role"],
                    context_document=document,
                )
                pass_rows.append(_row_outcome(
                    row["annotation_id"], row["stratum"], outcome,
                    inputs["prompt_chars_by_annotation"][row["annotation_id"]],
                ))
                response = None
                if outcome.record.response_json is not None:
                    response = json.loads(outcome.record.response_json)
                pass_rows[-1]["response"] = response
            summary = _aggregate_pass(pass_rows, pass_index)
            summary["response_counts"] = _claim_counts(pass_rows)
            for item in pass_rows:
                item.pop("response")
            pass_summaries.append(summary)
    finally:
        conn.close()
    rows_count = len(manifest["rows"])
    calls_expected = rows_count
    calls_max = rows_count * cfg.retry.max_attempts
    first_usage = pass_summaries[0]["usage"]
    estimate = {
        "mark": "estimate",
        "rows": rows_count,
        "calls_expected": calls_expected,
        "calls_max_by_retry": calls_max,
        "budget_max_calls": cfg.budget.max_calls,
        "max_output_tokens_per_call": cfg.budget.max_output_tokens_per_call,
        "input_tokens_est_total": first_usage["input_tokens"],
        "input_tokens_est_worst_attempts": first_usage["input_tokens"] * cfg.retry.max_attempts,
        "output_tokens_est_fake_total": first_usage["output_tokens"],
        "output_tokens_cap_total": rows_count * cfg.budget.max_output_tokens_per_call,
        "output_tokens_cap_worst_attempts": calls_max * cfg.budget.max_output_tokens_per_call,
        "token_estimate_method": "ceil(chars/4); fake token counts are synthetic",
        "cost_mark": "price_not_configured",
        "price_input_micros_per_mtok": None,
        "price_output_micros_per_mtok": None,
        "cost_coefficient_input_per_million_input_tokens": (
            first_usage["input_tokens"] * cfg.retry.max_attempts / 1_000_000
        ),
        "cost_coefficient_output_per_million_output_tokens": (
            calls_max * cfg.budget.max_output_tokens_per_call / 1_000_000
        ),
        "cost_formula": (
            "cost_usd = coefficient_input * P_in_per_mtok + "
            "coefficient_output * P_out_per_mtok; provider prices are set by the owner"
        ),
        "note": "No provider price or real provider token usage is asserted; fake cost is zero.",
    }
    return {
        "dry_run": True,
        "client": cfg.provider.mode,
        "client_kind": client.kind,
        "model": cfg.provider.model,
        "schema_version": cfg.schema_version,
        "analyzer_version": cfg.analyzer_version,
        "prompt_version": cfg.prompt.version,
        "prompt_sha256": prompt.sha256,
        "manifest": {
            "selection_version": manifest["selection_version"],
            "seed": manifest["seed"],
            "rows": rows_count,
            "strata_counts": manifest["strata_counts"],
            "lang_counts": manifest["lang_counts"],
        },
        "inputs": inputs,
        "passes": pass_summaries,
        "estimate": estimate,
    }


def _fmt_num(value: Any) -> str:
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.3f}".rstrip("0").rstrip(".")
    return str(value)


def _table_header(columns: list[str]) -> list[str]:
    lines = ["| " + " | ".join(columns) + " |"]
    lines.append("|" + "|".join("---" for _ in columns) + "|")
    return lines


def _context_totals(contexts: dict[str, dict[str, Any]]) -> dict[str, Any]:
    exclusions: Counter[str] = Counter()
    truncations = 0
    block_types: Counter[str] = Counter()
    for entry in contexts.values():
        document = entry["context"]
        for item in document["exclusions"]:
            exclusions[item["reason"]] += 1
        truncations += len(document["truncations"])
        for block in document["blocks"]:
            block_types[block["type"]] += 1
    return {
        "exclusions_by_reason": {key: exclusions[key] for key in sorted(exclusions)},
        "truncations": truncations,
        "block_types": {key: block_types[key] for key in sorted(block_types)},
    }


def _sheet_stats(sheet_rows: list[dict[str, str]]) -> dict[str, Any]:
    labeled = sum(1 for row in sheet_rows if (row["human_label"] or "").strip())
    comments = sum(1 for row in sheet_rows if (row["human_comment"] or "").strip())
    return {"rows": len(sheet_rows), "labeled": labeled, "comments": comments}


def render_report(
    *,
    cfg: SemanticConfig,
    manifest: dict[str, Any],
    contexts: dict[str, dict[str, Any]],
    sheet_rows: list[dict[str, str]],
    summary: dict[str, Any],
    calibration: dict[str, Any] | None,
) -> str:
    sheet = _sheet_stats(sheet_rows)
    lines: list[str] = []
    add = lines.append
    add(
        "**Калибровка ждёт ручной разметки (`human_label`: "
        f"{sheet['labeled']} из {sheet['rows']}) и подтверждения бюджета владельцем; "
        "платные вызовы не выполнялись — отчёт описывает дизайн, сухой прогон "
        "фейковым клиентом и смету.**"
    )
    add("")
    add("# Семантический слой #002 — дизайн, сухой прогон и смета — 2026-12-19")
    add("")
    add("## Коротко")
    add("")
    pass1 = summary["passes"][0]
    pass2 = summary["passes"][1] if len(summary["passes"]) > 1 else None
    add(
        f"- Замороженная подвыборка: **{len(manifest['rows'])}** коммитов "
        f"`direct_agent` из волны 1 (#003/#006/#012), страты по сигналам, seed "
        f"`{manifest['seed']}`, версия `{manifest['selection_version']}`; лист "
        f"калибровки — **{sheet['rows']}** строк "
        f"(`{len(manifest['rows'])} × {len(CALIBRATION_CLAIMS)}` утверждения), "
        f"`human_label` пуст: **{sheet['labeled']} из {sheet['rows']}**."
    )
    add(
        f"- Сухой прогон `{summary['client_kind']}`: первый проход — "
        f"**{pass1['client_calls']}** вызовов клиента, кеш-хитов **{pass1['cache_hits']}**, "
        f"состояния {pass1['states']}; " + (
            f"повторный проход — **{pass2['client_calls']}** вызовов, "
            f"кеш-хитов **{pass2['cache_hits']}**."
            if pass2 is not None else "повторный проход не запускался."
        )
    )
    add(
        f"- Платные вызовы и платный баланс не включались: `provider.mode="
        f"{summary['client']}`, `provider.model={summary['model']}`, "
        "`live_calls_enabled=false`, `owner_confirmation=null`."
    )
    add("")
    add("Противоречий постановки и данных нет. Канонический экспорт волны 1 (#003/#006/#012) "
        "лежит в основном `data/corpora/wave1/canonical_012/` вне Git; его sha256 зафиксирован в манифесте, "
        "скрипт воспроизводит подвыборку и контексты из него. Файлы #001 не изменялись.")
    add("")
    add("## Контракт ответа")
    add("")
    add("Реализация — `src/archmimicry/semantic/contract.py`, схема "
        f"`{cfg.schema_version}`. Один ответ — один JSON-объект со статусом `ok` или "
        "`refused`.")
    add("")
    add("- Утверждения `ok`: `created_debt` и `removed_debt` — значение "
        "`yes`/`no`/`uncertain`, список видов `swallowed_error`/`deep_if`/`dep_cycle` "
        "(непустой только при `yes`), уверенность `low`/`medium`/`high`; "
        "`precedent_present` — `yes`/`no`/`uncertain` и область "
        "`file`/`dir`/`repo`/`none`; `precedent_similarity` — "
        "`copy`/`pattern`/`unrelated`/`uncertain`.")
    add("- Evidence: у каждого позитивного утверждения (`yes`, `copy`, `pattern`) "
        "не менее одной цитаты. Цитата проверяется как подстрока содержимого "
        "указанного блока контекста (после нормализации пробелов); `block_id` должен "
        "существовать, путь и диапазон строк — совпадать с блоком и его границами. "
        "Модель не может сослаться на блок, которого не было во входе.")
    add("- Неопределённость хранится в самом ответе: значения `uncertain`, "
        "`uncertainty.level` (`none`/`low`/`medium`/`high`) и заметки; при любом "
        "`uncertain` уровень `none` запрещён.")
    add("- Отказ: статус `refused` с причиной из перечня "
        "`insufficient_context`/`ambiguous_change`/`policy_refusal`/`out_of_scope`/"
        "`other` и короткой заметкой. Внутренняя причина `invalid_response` "
        "записывается в кеш при нарушении контракта, но моделью не принимается.")
    add("")
    add("## Конфиг и предохранители")
    add("")
    add("`configs/semantic.yaml` загружается `src/archmimicry/semantic/config.py` без "
        "молчаливых умолчаний: отсутствующий ключ, `null` в обязательном поле, "
        "неизвестный ключ или несовместимый режим — ошибка `SemanticConfigError`. "
        f"Версия анализатора `{cfg.analyzer_version}`, версия промпта "
        f"`{cfg.prompt.version}` (`{summary['prompt_sha256']}`), модель "
        f"`{cfg.provider.model}`. Лимиты: `budget.max_calls={cfg.budget.max_calls}`, "
        f"`max_output_tokens_per_call={cfg.budget.max_output_tokens_per_call}`, "
        f"`max_cost_micros={cfg.budget.max_cost_micros}` (не задан — платный прогон "
        f"запрещён режимом `fake`), попыток {cfg.retry.max_attempts}, таймаут "
        f"`{cfg.retry.timeout_seconds}` с, backoff `{cfg.retry.backoff_seconds}` с. "
        "Конфиг пилота #001 не менялся.")
    add("")
    add("## Контекст")
    add("")
    totals = _context_totals(contexts)
    add("Сборка — `src/archmimicry/semantic/context.py`: изменённые свои файлы "
        "(через классификатор пилота), базовая версия изменённых файлов вокруг "
        "диффа, детерминированный сосед в том же каталоге, метаданные коммита "
        "(sha, родитель, дата, сообщение без имён и почт авторов), история коммитов "
        "по задетым путям (sha, время, тема) и базовые статические сигналы #003/#012. "
        "Исходы счётчика (`new_gross`/`removed`/`touched_existing`) в промпт не "
        "отправляются, чтобы не подсказывать ответ модели; они остаются в манифесте "
        "и листе.")
    add("")
    add(
        f"Лимиты: `max_chars={cfg.context.max_chars}`, "
        f"`max_estimated_tokens={cfg.context.max_estimated_tokens}` при оценке "
        f"`{summary['inputs']['token_estimate_method']}` "
        f"(`ceil(chars/{cfg.context.token_estimate_divisor})`), "
        f"файлов ≤ {cfg.context.max_files}, дифф ≤ {cfg.context.max_file_diff_chars} "
        f"символов на файл, база ≤ {cfg.context.max_base_lines} строк / "
        f"{cfg.context.max_base_chars} символов, соседей ≤ {cfg.context.max_neighbors}, "
        f"история ≤ {cfg.context.max_history_commits} коммитов."
    )
    add("")
    add(
        f"Собрано контекстов: **{len(contexts)}**; блоков по типам {totals['block_types']}; "
        f"исключено путей по причинам {totals['exclusions_by_reason']} (секретоподобные "
        f"файлы не читаются); усечений блоков {totals['truncations']}. Размер контекста "
        f"в символах: мин {summary['inputs']['context_chars_min']}, медиана "
        f"{_fmt_num(summary['inputs']['context_chars_median'])}, макс "
        f"{summary['inputs']['context_chars_max']}, сумма "
        f"{summary['inputs']['context_chars_total']}; оценка токенов "
        f"{summary['inputs']['context_estimated_tokens_total']} по "
        f"`{summary['inputs']['token_estimate_method']}`. Это оценка по символам, а не "
        "токенизатор провайдера."
    )
    add("")
    add("Секреты: секретоподобные файлы (`.env*`, ключи, credential-файлы) исключаются "
        "из контекста; строки контекста, ответа и лога проходят редакцию шаблонов "
        "ключей (`sk-...`, `Bearer`, `API_KEY=...` и др., `redact.py`). Хеш состава "
        "контекста — sha256 канонического JSON блоков (`context_hash`), одинаков на "
        "повторе и меняется при изменении содержимого.")
    add("")
    add("## Кеш, состояния и адаптер")
    add("")
    add("`src/archmimicry/semantic/cache.py`: SQLite-таблица `semantic_calls` с "
        "хранимым полем `state` и таблицей переходов, единственный писатель — "
        "`transition_call`; попытки складываются в `semantic_call_attempts`. Полный "
        "ключ кеша — sha256 от `sha`, `schema_version`, `analyzer_version`, `model`, "
        "`prompt_version`, `context_hash`, `attribution_role`; роль входит в ключ, "
        "поэтому `direct_agent`, `inferred_agent` и `human_proxy` не смешиваются.")
    add("")
    add("Состояния: `pending` → `in_flight` → `success`/`refused`/`retry`/`timeout`/"
        "`failed`; `retry` → `in_flight`; `timeout`/`failed` → `retry` только явным "
        "`retry_terminal` (ручной повтор). У каждого состояния есть следующее "
        "действие (`next_action`), у таймаута и ошибки — выход через повтор; "
        "успех и отказ терминальны и повторный запуск читает их из кеша без вызова "
        "клиента. Отказ пишется своей причиной из перечня `RefusalReason`, ошибка — "
        "кодом из `ErrorCode`, сообщение редакчится от секретов.")
    add("")
    add("Адаптер — `src/archmimicry/semantic/adapter.py`: фейковый клиент "
        "`FakeClient` детерминирован по хешу контекста, без сети; `build_client` "
        "отказывает для режима `live`. Расход и стоимость каждого вызова пишутся в "
        "попытку (`usage_json`, `cost_json`); фейковый расход — синтетическая оценка "
        "по символам, стоимость `0` с источником `fake_zero`, а не данные провайдера.")
    add("")
    add("## Замороженная подвыборка")
    add("")
    add(
        f"Правило: `{manifest['rule']}`. Версия отбора "
        f"`{manifest['selection_version']}`, seed `{manifest['seed']}`, "
        f"`per_stratum={manifest['per_stratum']}`. Источник — "
        f"`{manifest['sources']['canonical_export']}` (sha256 "
        f"`{manifest['sources']['canonical_sha256']}`, строк "
        f"{manifest['sources']['canonical_rows_total']}), main-манифест волны 1 "
        f"`{manifest['sources']['wave1_manifest']}` (sha256 "
        f"`{manifest['sources']['wave1_manifest_sha256']}`, main-репозиториев "
        f"{manifest['sources']['wave1_main_repo_count']}), holdout "
        f"`{manifest['sources']['wave1_holdout_manifest']}` (sha256 "
        f"`{manifest['sources']['wave1_holdout_sha256']}`, отложенных "
        f"репозиториев {manifest['sources']['wave1_holdout_repo_count']}, "
        f"использовано строк {manifest['sources']['wave1_holdout_rows_used']}). "
        "Строки `touched_loc=0` и не-`direct_agent` в пул не входят; #001 не "
        "изменялся.")
    add("")
    header = _table_header(["Страта", "Кандидатов в пуле", "Взято в подвыборку"])
    lines.extend(header)
    for stratum in manifest["strata"]:
        selected = sum(1 for row in manifest["rows"] if row["stratum"] == stratum)
        add(f"| `{stratum}` | {manifest['strata_counts'][stratum]} | {selected} |")
    add("")
    header = _table_header(["Язык", "Коммитов в подвыборке"])
    lines.extend(header)
    for lang in sorted(manifest["lang_counts"]):
        add(f"| `{lang}` | {manifest['lang_counts'][lang]} |")
    add("")
    header = _table_header([
        "ID", "Страта", "Репозиторий", "SHA", "Язык", "Контекст, символов", "Хеш контекста",
    ])
    lines.extend(header)
    for item in manifest["rows"]:
        add(
            f"| {item['annotation_id']} | `{item['stratum']}` | `{item['full_name']}` | "
            f"`{item['sha'][:12]}` | {item['lang_group']} | {item['context_chars']} | "
            f"`{item['context_hash'][:12]}` |"
        )
    add("")
    add("## Лист ручной калибровки")
    add("")
    add("Файл `calibration_sheet.csv` в `data/annotations/semantic_2026-12-19/` — "
        f"**{sheet['rows']}** строк: {len(manifest['rows'])} коммитов × 4 утверждения. "
        "Заполняет человек только `human_label` и `human_comment`; "
        f"сейчас размечено **{sheet['labeled']}** строк, комментариев "
        f"**{sheet['comments']}**. Колонок с ответом модели в листе нет — "
        "сухой прогон и кеш лежат отдельно и не выдаются за разметку.")
    add("")
    header = _table_header(["Утверждение", "Допустимые значения `human_label`"])
    lines.extend(header)
    for claim, allowed in CALIBRATION_CLAIMS.items():
        add(f"| `{claim}` | `{'`, `'.join(allowed)}` |")
    add("")
    add("Правило сравнения (`calibration.py`): `human_label` сравнивается со "
        "значением утверждения модели только когда метка человека заполнена и не "
        "`uncertain`, состояние вызова `success`, а значение модели не `uncertain`. "
        "Отказы, таймауты, ошибки, `uncertain` и пустые метки считаются отдельно "
        "(no-decision) и не засчитываются как совпадение. Совпадения — доля "
        "`matches / both_decided` с интервалом Уилсона; при нуле решённых строк "
        "доля не показывается.")
    if calibration is not None:
        totals = calibration["totals"]
        add("")
        add(
            f"Калибровка сейчас: строк {totals['sheet_rows']}, размечено "
            f"{totals['human_labeled']}, обе стороны решили "
            f"{totals['both_decided']}, совпадений {totals['matches']}, "
            f"доля {totals['agreement'] if totals['agreement'] is not None else '—'}."
        )
    add("")
    add("## Сухой прогон фейковым клиентом")
    add("")
    header = _table_header([
        "Проход", "Вызовов клиента", "Кеш-хитов", "Повторов", "Состояния",
    ])
    lines.extend(header)
    for entry in summary["passes"]:
        add(
            f"| {entry['pass']} | {entry['client_calls']} | {entry['cache_hits']} | "
            f"{entry['retry_attempts']} | `{entry['states']}` |"
        )
    add("")
    add(
        "Клиент `FakeClient` не делает сетевых вызовов и помечен `client_kind="
        f"{summary['client_kind']}`; модель `{summary['model']}` не является "
        "разметкой или доказанным фактом. Фейковые ответы детерминированы хешем "
        "контекста и покрывают только проверку контракта, кеша и повтора."
    )
    first_counts = summary["passes"][0]["response_counts"]
    add("")
    add(f"Статусы ответов первого прохода: `{first_counts['response_statuses']}`; "
        "распределение значений утверждений (фейк, не калибровка):")
    add("")
    header = _table_header(["Утверждение", "Значения фейковых ответов"])
    lines.extend(header)
    for claim in CLAIM_NAMES:
        add(f"| `{claim}` | `{first_counts['claim_values'][claim]}` |")
    add("")
    add("## Смета вызовов и стоимости")
    add("")
    estimate = summary["estimate"]
    add(
        f"Ожидаемые вызовы: **{estimate['calls_expected']}** "
        f"({estimate['rows']} строк × 1 вызов); предельный случай с повторами: "
        f"**{estimate['calls_max_by_retry']}** (× {cfg.retry.max_attempts}); "
        f"жёсткий бюджет конфига — **{estimate['budget_max_calls']}** вызовов. "
        f"Вход в символах на вызов: мин {summary['inputs']['prompt_chars_min']}, "
        f"медиана {_fmt_num(summary['inputs']['prompt_chars_median'])}, макс "
        f"{summary['inputs']['prompt_chars_max']}, сумма "
        f"{summary['inputs']['prompt_chars_total']}."
    )
    add("")
    add(
        f"Оценка входных токенов (**оценка**, метод `ceil(chars/"
        f"{cfg.context.token_estimate_divisor})`, не токенизатор провайдера): "
        f"**{estimate['input_tokens_est_total']}** на один проход "
        f"{estimate['rows']} вызовов, до "
        f"**{estimate['input_tokens_est_worst_attempts']}** при исчерпании "
        f"повторов. Потолок выхода по контракту: "
        f"{estimate['max_output_tokens_per_call']} токенов на вызов, то есть до "
        f"**{estimate['output_tokens_cap_total']}** на проход и "
        f"**{estimate['output_tokens_cap_worst_attempts']}** с повторами; "
        f"фейковый выход (синтетический) — {estimate['output_tokens_est_fake_total']} "
        "токенов по той же оценке."
    )
    add("")
    add("**Денежная цена не придумывается.** Провайдер и тариф не выбраны, "
        "`max_cost_micros=null`, `price_input_micros_per_mtok=null`, "
        "`price_output_micros_per_mtok=null`. Формула для подстановки тарифа "
        "владельца: "
        f"`{estimate['cost_formula']}`; коэффициенты при "
        "`P_in`/`P_out` за 1 млн токенов — "
        f"**{estimate['cost_coefficient_input_per_million_input_tokens']:.6f}** "
        "и "
        f"**{estimate['cost_coefficient_output_per_million_output_tokens']:.6f}** "
        "соответственно (верхняя граница с повторами). Фейковая стоимость в "
        "кеше — "
        f"{first_counts_cost(summary)}, это не смета денег."
    )
    add("")
    add("## Тесты и воспроизведение")
    add("")
    add("```bash")
    add("export MAIN=/home/localadm/projects/arch-mimicry")
    add('export PY="$MAIN/tmp/venv/bin/python"')
    add("export CACHE=/home/localadm/projects/arch-mimicry/data/corpora/wave1/data/cache/repos")
    add("export CANON=/home/localadm/projects/arch-mimicry/data/corpora/wave1/canonical_012/commit_samples_canonical.csv")
    add("PYTHONPATH=src \"$PY\" scripts/semantic_layer.py freeze \\")
    add("  --config configs/semantic.yaml --canonical-csv \"$CANON\" \\")
    add("  --wave1-manifest data/samples/wave1_manifest.json \\")
    add("  --wave1-holdout data/samples/wave1_holdout.json \\")
    add("  --repo-cache \"$CACHE\" --out-dir data/annotations/semantic_2026-12-19")
    add("export RUN=/home/localadm/projects/arch-mimicry/tmp/wave3_002/dry_run")
    add("PYTHONPATH=src \"$PY\" scripts/semantic_layer.py dry-run \\")
    add("  --config configs/semantic.yaml \\")
    add("  --manifest data/annotations/semantic_2026-12-19/subsample_manifest.json \\")
    add("  --contexts data/annotations/semantic_2026-12-19/contexts.jsonl \\")
    add("  --cache-db \"$RUN/cache.sqlite\" --log-file \"$RUN/calls.jsonl\" \\")
    add("  --summary-out data/annotations/semantic_2026-12-19/dry_run_summary.json")
    add("PYTHONPATH=src \"$PY\" scripts/semantic_layer.py calibrate \\")
    add("  --config configs/semantic.yaml \\")
    add("  --manifest data/annotations/semantic_2026-12-19/subsample_manifest.json \\")
    add("  --sheet data/annotations/semantic_2026-12-19/calibration_sheet.csv \\")
    add("  --cache-db \"$RUN/cache.sqlite\" \\")
    add("  --out data/annotations/semantic_2026-12-19/calibration_summary.json")
    add("PYTHONPATH=src \"$PY\" scripts/semantic_layer.py report \\")
    add("  --config configs/semantic.yaml \\")
    add("  --manifest data/annotations/semantic_2026-12-19/subsample_manifest.json \\")
    add("  --contexts data/annotations/semantic_2026-12-19/contexts.jsonl \\")
    add("  --sheet data/annotations/semantic_2026-12-19/calibration_sheet.csv \\")
    add("  --summary data/annotations/semantic_2026-12-19/dry_run_summary.json \\")
    add("  --calibration data/annotations/semantic_2026-12-19/calibration_summary.json \\")
    add("  --out reports/mimicry/semantic_layer_2026-12-19.md")
    add("PYTHONPATH=src \"$PY\" -m pytest -q")
    add("```")
    add("")
    add("## Решения сверх задачи (владельцем не подтверждены)")
    add("")
    add("| Решение | Почему |")
    add("|---|---|")
    add("| `DECISION 2026-12-19`: в промпт идут базовые плотности/размеры, но не исходы "
        "`new_gross`/`removed`/`touched_existing` | Исходы счётчика не должны "
        "подсказывать модели семантический ответ; они остаются в манифесте и листе |")
    add("| `DECISION 2026-12-19`: `attribution_role` входит в ключ кеша, но не в промпт | "
        "Роли не смешиваются в кеше и отчётах, при этом оценка кода не смещается "
        "знанием роли |")
    add("| `DECISION 2026-12-19`: лимит контекста задан в символах и оценке токенов "
        "`ceil(chars/4)` | Токенизатор провайдера без выбранной модели недоступен; "
        "оценка помечена как оценка |")
    add("| `DECISION 2026-12-19`: фейковый расход — синтетическая оценка по символам, "
        "стоимость 0 с источником `fake_zero` | Фейк не должен выглядеть реальным "
        "расходом провайдера; смета денег дана формулой при заданном тарифе |")
    add("| `DECISION 2026-12-19`: подвыборка — 4 коммита на страту из `direct_agent` "
        "волны 1, 6 страт = 24 коммита, seed 20261219 | Малая калибровочная подвыборка "
        "покрывает новые/устранённые/задетые/циклические/контрольные случаи; seed "
        "совпадает с #006/#012 |")
    add("")
    add("## Ограничения и открытые вопросы")
    add("")
    add("- Калибровка не выполнена: `human_label` пуст; совпадение с ручной разметкой "
        "не измерено, числа калибровки появятся только после заполнения листа "
        "человеком.")
    add("- Провайдер, модель, тариф и допустимость отправки публичного кода не "
        "выбраны; `owner_confirmation=null`, платные вызовы не выполнялись. Реальный "
        "клиент провайдера в этой задаче не реализован: `build_client` отказывает "
        "в режиме `live`; до включения нужно решение владельца и отдельный адаптер.")
    add("- Ответы фейкового клиента детерминированы и не являются семантической "
        "оценкой; отчёт не выдаёт их за разметку.")
    add("- Контекст ограничен собственными файлами/историей/сигналами и лимитом "
        "символов; точный токенный расход зависит от токенизатора выбранной модели.")
    add("- Фильтр секретов — шаблоны и имена файлов; нестандартные секреты вне "
        "шаблонов не гарантированно распознаются. Файлы секретоподобных имён "
        "исключаются целиком.")
    add("- В подвыборке только роль `direct_agent` (как и в каноническом экспорте "
        "волны 1); `inferred_agent` и `human_proxy` не смешиваются и потребуют "
        "отдельного манифеста при необходимости.")
    add("- Ручная разметка #005 и пары #008 тоже ждут человека; #002 не заменяет их.")
    add("")
    return "\n".join(lines)


def first_counts_cost(summary: dict[str, Any]) -> str:
    cost = summary["passes"][0]["cost"]
    return (
        f"{cost['known_total_micros']} микр. USD "
        f"(без суммы: {cost['unreported_records']}; источники: {cost['sources']})"
    )
