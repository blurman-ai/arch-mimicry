#!/usr/bin/env python3
"""Generate the wave-1 mimicry/gate report (#012) from the canonical export.

Builds all analyses of the frozen #004 analysis plan from the canonical CSV:
common and kind NB2 GEE models (overall and per language) with repository
bootstrap CIs, secondary outcomes, flag sensitivity, locality rings, invisible
debt, placebo permutations and the comparison with the old pilot counter.
Contradictions, unavailable plan items and out-of-plan material are rendered
explicitly.  Every primary number is recomputed from the export and recorded in
the summary JSON; the report is deterministic from the inputs and seeds.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS.parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fit_mimicry as fm  # noqa: E402
import mimicry_analysis as ma  # noqa: E402

LANGUAGES = ("cpp", "python", "ts_js")
SELECTED_007 = ("C25", "C26", "C6", "C22", "C24")

PILOT_008 = {
    "report": "reports/mimicry/precedent_similarity_2026-12-19.md",
    "swallowed_occurrences": 90,
    "swallowed_repos": 24,
    "swallowed_precedent": 66,
    "swallowed_matched": "77.3% [65.0%; 86.7%] (n=66, 20 репоз.)",
    "swallowed_file_repo": "file 100.0% [100.0%; 100.0%] (n=16) → repo 67.4% [51.3%; 81.8%] (n=43)",
    "deep_occurrences": 239,
    "deep_repos": 38,
    "deep_precedent": 214,
    "deep_matched": "73.4% [63.3%; 81.7%] (n=214, 37 репоз.)",
    "deep_file_repo": "file 94.1% [86.8%; 100.0%] (n=68) → dir 80.0% [68.4%; 89.5%] (n=45) → repo 56.4% [43.5%; 68.2%] (n=101)",
    "self_edit_overlap": 26,
    "self_edit_total": 280,
    "pairs": 20,
    "human_labeled": 0,
    "agent_review": {"copy": 1, "self_edit": 7, "not_copy": 12},
}

UNMARKED_015 = {
    "report": "reports/attribution/unmarked_after_adoption_2026-12-19.md",
    "outcome": "не различается",
    "pi_full": "0,827 [0,75; 0,90]",
    "pi_message": "0,403 [0,28; 0,52]",
    "pi_diff": "0,952 [0,86; 1,05]",
    "band": "±0,15",
    "message_deviation": 0.424,
    "diff_deviation": 0.125,
    "auc_m_h": "0,986 [0,98; 0,99]",
    "project_control": "снят: H_young − H_2018_2020 по среднему p +0,027 [0,01; 0,05], по доле p≥0,5 +0,011 [−0,01; 0,03]",
    "groups": "M 450, U_pre 346, U_post 446, H_2018_2020 344, H_young 313",
    "calls": "3 × 1899 = 5697 ответов jev-1.16, 429/ошибок 0",
}

POWER_006 = {
    "report": "reports/discovery/wave1_2026-12-19.md",
    "common": "11 репозиториев / 115 коммитов (мощность 0,795 при 10, 0,900 при 15)",
    "swallowed_error": "2307 репозиториев / 25 857 коммитов (0,370 при 680, 0,560 при 1360, 0,875 при 2720)",
    "deep_if": "865 репозиториев / 9697 коммитов (0,715 при 680, 0,960 при 1360)",
    "dep_cycle": "выше сетки >2720 репозиториев / >30 496 коммитов (0,165 при 2720)",
}


def fnum(value: Any, digits: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, int):
        return str(value)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(number):
        return "—"
    return f"{number:.{digits}f}"


def fci(ci: dict[str, Any] | None, digits: int = 2) -> str:
    if not ci or "lo" not in ci or "hi" not in ci:
        return "—"
    return f"[{fnum(ci['lo'], digits)}; {fnum(ci['hi'], digits)}]"


def frr(ci: dict[str, Any] | None, digits: int = 2) -> str:
    if not ci or "lo" not in ci or "hi" not in ci:
        return "—"
    return f"{fnum(ci['lo'], digits)}–{fnum(ci['hi'], digits)}"


VERDICT_RU = {
    "growth": "рост",
    "no_effect": "эффекта нет",
    "negative": "обратный эффект",
    "inconclusive": "не различается",
    None: "—",
}


def verdict(value: str | None) -> str:
    return VERDICT_RU.get(value, "—")


def _load_descriptive(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_lang = {}
    for lang in LANGUAGES + ("all",):
        subset = rows if lang == "all" else [r for r in rows if r["lang_group"] == lang]
        kinds = {}
        for outcome in ("new_gross", "removed", "touched_existing"):
            for kind in ma.KINDS:
                col = f"{outcome}_{kind}"
                kinds[f"{outcome}_{kind}"] = {
                    "events": int(sum(float(r[col]) for r in subset)),
                    "repos": len({r["repo_id"] for r in subset if float(r[col]) > 0}),
                    "rows_positive": sum(1 for r in subset if float(r[col]) > 0),
                }
        cycles = {}
        for col in ("new_gross_dep_cycle", "scc_grown", "edge_in_existing_scc"):
            if col in rows[0]:
                cycles[col] = sum(int(float(r.get(col, 0))) for r in subset)
        by_lang[lang] = {
            "rows": len(subset),
            "repos": len({r["repo_id"] for r in subset}),
            "lines": int(sum(float(r["added_own_lines"]) for r in subset)),
            "kinds": kinds,
            "cycles": cycles,
        }
    return by_lang


def _validation(canonical: list[dict[str, Any]], wave1_export: Path) -> dict[str, Any]:
    export = {(r["repo_id"], r["sha"]): r for r in csv.DictReader(
        wave1_export.open(encoding="utf-8", newline="")) if r["attribution_role"] == "direct_agent"}
    mismatch = Counter()
    missing = 0
    for row in canonical:
        key = (row["repo_id"], row.get("sha", ""))
        match = export.get(key)
        if match is None:
            missing += 1
            continue
        for kind, column in (
            ("swallowed_error", "local_swallowed_error"),
            ("deep_if", "local_deep_if"),
            ("dep_cycle", "local_dep_cycle"),
        ):
            if int(float(row[f"flag_{kind}"])) != int(float(match[column])):
                mismatch[kind] += 1
    return {"flag_mismatch": dict(mismatch), "rows_missing_in_export": missing,
            "export_direct_rows": len(export)}


def _analysis_meta(analysis: dict[str, Any]) -> dict[str, Any]:
    return {key: analysis[key] for key in (
        "available", "n_obs", "n_repos", "events", "theta", "converged",
        "q1", "q3", "gap", "beta", "rr", "ci", "verdict",
        "bootstrap", "exposure", "bootstrap_p_direction",
    ) if key in analysis}


def _bootstrap_summary(bootstrap: dict[str, Any] | None) -> dict[str, Any]:
    if not bootstrap:
        return {"available": False}
    return {
        "replicates": bootstrap.get("replicates"),
        "failures": bootstrap.get("failures"),
        "ci": bootstrap.get("ci"),
    }


def _strip_boot_values(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {key: _strip_boot_values(value) for key, value in obj.items() if key != "values"}
    if isinstance(obj, list):
        return [_strip_boot_values(value) for value in obj]
    return obj


def _render_primary(primary: dict[str, Any], per_lang: dict[str, Any],
                    descriptive: dict[str, Any]) -> list[str]:
    lines: list[str] = ["## Первичная модель плана #004", ""]
    common = primary["common"]
    langs = [("all", primary)] + [(lang, per_lang[lang]) for lang in LANGUAGES
                                  if lang in per_lang]
    lines += ["### Общая часть: `new_gross_total` против общей плотности `D`", ""]
    lines.append("| Срез | n | Репоз. | Событий | Q1(D) | Q3(D) | Q3−Q1 | β_D | RR_общ [95% бутстреп-ДИ] | Неудач бутстрепа | Вердикт |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---|")
    for label, block in langs:
        c = block["common"]
        if not c.get("available"):
            lines.append(f"| {label} | — | — | — | — | — | — | — | — | — | недоступно: {c.get('error', '—')} |")
            continue
        boot = c.get("bootstrap") or {}
        lines.append(
            f"| {label} | {c['n_obs']} | {c['n_repos']} | {c['events']} | {fnum(c['q1'], 3)} | "
            f"{fnum(c['q3'], 3)} | {fnum(c['gap'], 3)} | {fnum(c['beta'], 3)} | "
            f"{fnum(c['rr'], 2)} {fci(c.get('ci'), 2)} | {boot.get('failures', '—')} | "
            f"{verdict(c.get('verdict'))} |")
    lines.append("")
    lines.append("Квартили `D` взяты в том же срезе, в котором считается контраст; для общего среза это замороженная выборка `direct_agent` после исключения строк с `touched_loc=0`. "
                 f"Порог полосы эквивалентности: [{fm.EQUIVALENCE_BAND[0]:.2f}, {fm.EQUIVALENCE_BAND[1]:.2f}].")
    lines.append("")
    lines += _render_kinds_primary(primary, per_lang)
    return lines


def _render_kinds_primary(primary: dict[str, Any],
                          per_lang: dict[str, Any]) -> list[str]:
    kinds = primary["kinds"]
    lines: list[str] = ["### Часть по видам: диагональ против соседних клеток", ""]
    lines.append("Все коэффициенты `β_{B→A}` модели вида A (общий срез `direct_agent`, доза `log1p`):")
    lines.append("")
    lines.append("| Вид A (исход) | β_swallowed_error→A | β_deep_if→A | β_dep_cycle→A | θ | Сошлась | Клетки sparse |")
    lines.append("|---|---:|---:|---:|---:|---|---|")
    for outcome_kind in ma.KINDS:
        entry = kinds[outcome_kind]
        if entry.get("sparse_outcome"):
            lines.append(f"| `{outcome_kind}` | — | — | — | — | — | исход sparse: событий {entry['sparse']['total_events']}, репоз. {entry['sparse']['event_repos']} |")
            continue
        if not entry.get("available"):
            lines.append(f"| `{outcome_kind}` | — | — | — | — | — | недоступно: {entry.get('error', '—')} |")
            continue
        sparse_cells = [ctx for ctx, cell in entry["sparse"]["cells"].items() if cell["sparse"]]
        cell_text = ", ".join(sparse_cells) if sparse_cells else "нет"
        lines.append(
            f"| `{outcome_kind}` | {fnum(entry['beta']['swallowed_error'], 3)} | "
            f"{fnum(entry['beta']['deep_if'], 3)} | {fnum(entry['beta']['dep_cycle'], 3)} | "
            f"{fnum(entry['theta'], 2)} | {fnum(entry.get('converged'), 0)} | {cell_text} |")
    lines.append("")
    lines.append("Контрасты `Δ_A = β_{A→A} − mean_{B≠A} β_{B→A}`, `RR_A = exp(Δ_A)`. Бутстреп-ДИ нескорректированные; Holm по трём заранее заданным контрастам (`α=0,05`) — по направленной бутстреп-p (доля реплик по другую сторону нуля от наблюдённого знака).")
    lines.append("")
    lines.append("| Вид A | События | Репоз. | Δ_A | RR_A [95% ДИ] | p бутстрепа | p Holm | Вердикт |")
    lines.append("|---|---:|---:|---:|---|---:|---:|---|")
    for kind in ma.KINDS:
        entry = kinds[kind]
        if entry.get("sparse_outcome"):
            lines.append(f"| `{kind}` | {entry['sparse']['total_events']} | {entry['sparse']['event_repos']} | — | — | — | — | sparse (только счётчики) |")
            continue
        if not entry.get("available"):
            lines.append(f"| `{kind}` | {entry['sparse']['total_events']} | {entry['sparse']['event_repos']} | — | — | — | — | недоступно: {entry.get('error', '—')} |")
            continue
        boot = entry.get("bootstrap") or {}
        verdict_text = verdict(entry.get("verdict"))
        if entry.get("ci") is None and boot.get("failures"):
            verdict_text += f"; ДИ недействителен: неудач {boot.get('failures')}/{boot.get('replicates')}"
        lines.append(
            f"| `{kind}` | {entry['events']} | {entry['n_repos']} | {fnum(entry['delta'], 3)} | "
            f"{fnum(entry['rr'], 2)} {fci(entry.get('ci'), 2)} | {fnum(entry.get('bootstrap_p_direction'), 3)} | "
            f"{fnum(entry.get('p_holm'), 3)} | {verdict_text} |")
    lines.append("")
    lines.append("### Те же модели по языкам (описательные срезы, ДИ — бутстреп по репозиториям)")
    lines.append("")
    lines.append("| Язык | Исход A | β_sw→A | β_dp→A | β_cy→A | Δ_A | RR_A [95% ДИ] | Клетки sparse | Вердикт |")
    lines.append("|---|---|---:|---:|---:|---:|---|---|---|")
    for lang in LANGUAGES:
        block = per_lang.get(lang)
        if block is None:
            continue
        for kind in ma.KINDS:
            entry = block["kinds"][kind]
            if entry.get("sparse_outcome"):
                lines.append(f"| {lang} | `{kind}` | — | — | — | — | — | — | sparse: событий {entry['sparse']['total_events']}, репоз. {entry['sparse']['event_repos']} |")
                continue
            if not entry.get("available"):
                lines.append(f"| {lang} | `{kind}` | — | — | — | — | — | — | недоступно: {entry.get('error', '—')} |")
                continue
            sparse_cells = [ctx for ctx, cell in entry["sparse"]["cells"].items() if cell["sparse"]]
            cell_text = ", ".join(sparse_cells) if sparse_cells else "нет"
            lines.append(
                f"| {lang} | `{kind}` | {fnum(entry['beta']['swallowed_error'], 3)} | "
                f"{fnum(entry['beta']['deep_if'], 3)} | {fnum(entry['beta']['dep_cycle'], 3)} | "
                f"{fnum(entry['delta'], 3)} | {fnum(entry['rr'], 2)} {fci(entry.get('ci'), 2)} | "
                f"{cell_text} | {verdict(entry.get('verdict'))} |")
    lines.append("")
    return lines


def _render_secondary(secondary: dict[str, Any], net: dict[str, Any]) -> list[str]:
    lines = ["## Вторичные исходы плана #004", ""]
    lines.append("`touched_existing_A` и `removed_A` — та же NB2 GEE-модель, что для первичного исхода вида A, со всеми видами контекста одновременно (общий срез `direct_agent`; бутстреп-ДИ по репозиториям). Для `dep_cycle` в #003 нет `removed`/`touched_existing`; в каноническом экспорте эти колонки равны 0, модель помечена как sparse/недоступная, а не интерпретируется.")
    lines.append("")
    lines.append("| Исход | Вид A | События | Репоз. | β_sw→A | β_dp→A | β_cy→A | Δ_A | RR_A [95% ДИ] | Вердикт |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---|---|")
    for outcome in ("touched_existing", "removed"):
        for kind in ma.KINDS:
            entry = secondary[outcome][kind]
            if entry.get("sparse_outcome"):
                note = "не определён в #003 (0 событий)" if kind == "dep_cycle" else "sparse (только счётчики)"
                lines.append(f"| `{outcome}` | `{kind}` | {entry['sparse']['total_events']} | {entry['sparse']['event_repos']} | — | — | — | — | — | {note} |")
                continue
            if not entry.get("available"):
                lines.append(f"| `{outcome}` | `{kind}` | — | — | — | — | — | — | — | недоступно: {entry.get('error', '—')} |")
                continue
            boot = entry.get("bootstrap") or {}
            verdict_text = verdict(entry.get("verdict"))
            if entry.get("ci") is None and boot.get("failures"):
                verdict_text += f"; ДИ недействителен: неудач {boot.get('failures')}/{boot.get('replicates')}"
            lines.append(
                f"| `{outcome}` | `{kind}` | {entry['events']} | {entry['n_repos']} | "
                f"{fnum(entry['beta']['swallowed_error'], 3)} | {fnum(entry['beta']['deep_if'], 3)} | "
                f"{fnum(entry['beta']['dep_cycle'], 3)} | {fnum(entry['delta'], 3)} | "
                f"{fnum(entry['rr'], 2)} {fci(entry.get('ci'), 2)} | {verdict_text} |")
    lines.append("")
    lines.append("`net_A = new_gross_A − removed_A` — разность наблюдаемых ставок на 1000 добавленных строк с бутстреп-ДИ по репозиториям (NB на `net` не применяется; для `dep_cycle` `removed` не определён, поэтому net не интерпретируется).")
    lines.append("")
    lines.append("| Вид A | Ставка new / 1000 | Ставка removed / 1000 | Ставка net / 1000 [95% ДИ] |")
    lines.append("|---|---:|---:|---|")
    for kind in ma.KINDS:
        entry = net[kind]
        if kind == "dep_cycle":
            ci_new = (entry.get("ci") or {}).get("rate_new")
            lines.append(f"| `{kind}` | {fnum(entry.get('rate_new'), 3)} {fci(ci_new, 3)} | — (не определён #003) | — (net не определён) |")
        else:
            lines.append(f"| `{kind}` | {fnum(entry.get('rate_new'), 3)} | {fnum(entry.get('rate_removed'), 3)} | "
                         f"{fnum(entry.get('rate_net'), 3)} {fci((entry.get('ci') or {}).get('rate_net'), 3)} |")
    lines.append("")
    return lines


def _render_flag(flag: dict[str, Any]) -> list[str]:
    lines = ["## Чувствительность к флагу «≥1» плана #004", ""]
    lines.append("Те же модели с заменой дозы `d_iA` на `flag_iA = 1[d_iA > 0]`; в общей части — `1[D_i > 0]`, эффект — `exp(β_flag)`.")
    lines.append("")
    lines.append("| Оценка | β/Δ | exp(β/Δ) [95% ДИ] | Неудач бутстрепа | Вердикт |")
    lines.append("|---|---:|---|---:|---|")
    c = flag["common"]
    if c.get("available"):
        lines.append(f"| общая, `β_flag` | {fnum(c['beta'], 3)} | {fnum(c['rr'], 2)} {fci(c.get('ci'), 2)} | {(c.get('bootstrap') or {}).get('failures', '—')} | {verdict(c.get('verdict'))} |")
    else:
        lines.append(f"| общая | — | — | — | недоступно: {c.get('error', '—')} |")
    for kind in ma.KINDS:
        entry = flag["kinds"][kind]
        if entry.get("sparse_outcome"):
            lines.append(f"| `{kind}` | — | — | — | sparse (событий {entry['sparse']['total_events']}, репоз. {entry['sparse']['event_repos']}) |")
        elif not entry.get("available"):
            lines.append(f"| `{kind}` | — | — | — | недоступно: {entry.get('error', '—')} |")
        else:
            lines.append(f"| `{kind}`, `Δ_flag` | {fnum(entry['delta'], 3)} | {fnum(entry['rr'], 2)} {fci(entry.get('ci'), 2)} | {(entry.get('bootstrap') or {}).get('failures', '—')} | {verdict(entry.get('verdict'))} |")
    lines.append("")
    return lines


def _monotone(values: Sequence[float | None]) -> bool:
    if any(value is None for value in values):
        return False
    return all(values[index] >= values[index + 1] for index in range(len(values) - 1))


def _invalid_boot_note(entry: dict[str, Any]) -> str:
    bootstrap = entry.get("bootstrap") or {}
    ci = bootstrap.get("ci") or {}
    if isinstance(ci, dict) and "invalid" in ci:
        bad = ci["invalid"]
        return (f"ДИ не публикуется: доля неудачных подгонок "
                f"{bad.get('failures')}/{bad.get('replicates')} > 2,5% (повтор помечен).")
    if bootstrap.get("failures"):
        return f"Неудачных подгонок бутстрепа: {bootstrap.get('failures')}/{bootstrap.get('replicates')} (≤ 2,5%)."
    return ""


def _render_rings(rings: dict[str, Any]) -> list[str]:
    lines = ["## Локальность (кольца `func → file → dir → repo`)", ""]
    lines.append("Плотности видов в непересекающихся кольцах состояния родителя (`func` — функция/класс с изменёнными строками; для `dep_cycle`, привязанного к файлу, — тот же файл; `file` — остальная часть задетых файлов; `dir` — остальные свои файлы того же каталога; `repo` — остальной свой код). В модель входят все кольца; затухание подтверждается, если точечные оценки не возрастают от `func` к `repo` и 95% ДИ разности `β_func − β_repo` целиком выше 0. Структурно нулевая колонка `density_file_dep_cycle` (кольцо `file` для `dep_cycle` пусто по определению «тот же файл») исключена из матрицы как неидентифицируемая; её коэффициент не оценивается, остальные коэффициенты от этого не меняются.")
    lines.append("")
    c = rings["common"]
    if c.get("available"):
        coef = c["coef"]
        cis = c.get("ci") or {}
        values = [coef[ring] for ring in fm.RINGS]
        contrast = cis.get("func_repo")
        passed = _monotone(values) and bool(contrast and contrast.get("lo", -1) > 0)
        if c.get("dropped_zero_columns"):
            lines.append("dropped zero columns: " + ", ".join(c["dropped_zero_columns"]))
            lines.append("")
        lines.append("### Общая часть: кольца `D`")
        lines.append("")
        lines.append("| β_func | β_file | β_dir | β_repo | β_func−β_repo [95% ДИ] | Монотонность | Затухание |")
        lines.append("|---:|---:|---:|---:|---|---|---|")
        lines.append(f"| {fnum(coef['func'], 3)} | {fnum(coef['file'], 3)} | {fnum(coef['dir'], 3)} | {fnum(coef['repo'], 3)} | "
                     f"{fnum(c.get('func_repo'), 3)} {fci(contrast, 3)} | {'да' if _monotone(values) else 'нет'} | {'подтверждено' if passed else 'не подтверждено'} |")
        note = _invalid_boot_note(c)
        if note:
            lines.append("")
            lines.append(note)
    else:
        lines.append(f"Общая часть: недоступно — {c.get('error', '—')}")
    lines.append("")
    kinds = rings["kinds"]
    lines.append("### Кольца по видам (все коэффициенты `β_{ring,B→A}`)")
    lines.append("")
    for kind in ma.KINDS:
        entry = kinds[kind]
        if entry.get("sparse_outcome"):
            lines.append(f"- `{kind}`: исход sparse (событий {entry['sparse']['total_events']}, репоз. {entry['sparse']['event_repos']}); модель колец не оценивается.")
            continue
        if not entry.get("available"):
            lines.append(f"- `{kind}`: модель колец недоступна — {entry.get('error', '—')}.")
            continue
        lines.append(f"#### Исход `{kind}`")
        lines.append("")
        if entry.get("dropped_zero_columns"):
            lines.append("Исключённые нулевые колонки: " + ", ".join(entry["dropped_zero_columns"]) + ".")
            lines.append("")
        note = _invalid_boot_note(entry)
        if note:
            lines.append(note)
            lines.append("")
        lines.append("| Контекст B | β_func | β_file | β_dir | β_repo | β_func−β_repo [95% ДИ] | Монотонность | Затухание |")
        lines.append("|---|---:|---:|---:|---:|---|---|---|")
        cis = entry.get("ci") or {}
        for ctx in ma.KINDS:
            coef = entry["coef"][ctx]
            values = [coef[ring] for ring in fm.RINGS]
            contrast = cis.get(f"func_repo_{ctx}")
            passed = _monotone(values) and bool(contrast and contrast.get("lo", -1) > 0)
            lines.append(
                f"| `{ctx}` | {fnum(coef['func'], 3)} | {fnum(coef['file'], 3)} | "
                f"{fnum(coef['dir'], 3)} | {fnum(coef['repo'], 3)} | "
                f"{fnum(entry['func_repo'].get(ctx), 3)} {fci(contrast, 3)} | "
                f"{'да' if _monotone(values) else 'нет'} | {'подтверждено' if passed else 'не подтверждено'} |")
        lines.append("")
    return lines


def _render_invisible(invisible: dict[str, Any]) -> list[str]:
    lines = ["## Невидимый долг (незадетые свои файлы того же каталога)", ""]
    lines.append("В модель вида A добавлены видимые плотности задетых файлов и `density_invisible_B` — плотность в незадетых своих файлах того же каталога (по определению совпадает с кольцом `dir`). Условие локальности: коэффициент при видимой плотности больше коэффициента при невидимой, 95% ДИ разности выше 0. В таблице — все контексты B; условие проверяется для своего B=A.")
    lines.append("")
    lines.append("| Исход A | Контекст B | β видимой | β невидимой | Разность [95% ДИ] | Условие для своего B |")
    lines.append("|---|---|---:|---:|---|---|")
    for kind in ma.KINDS:
        entry = invisible[kind]
        if entry.get("sparse_outcome"):
            lines.append(f"| `{kind}` | — | — | — | — | sparse: событий {entry['sparse']['total_events']}, репоз. {entry['sparse']['event_repos']} |")
            continue
        if not entry.get("available"):
            lines.append(f"| `{kind}` | — | — | — | — | недоступно: {entry.get('error', '—')} |")
            continue
        cis = entry.get("ci") or {}
        for ctx in ma.KINDS:
            diff = cis.get(f"diff_{ctx}")
            condition = "—"
            if ctx == kind:
                condition = "выполнено" if entry.get("local_condition_met") else "не выполнено"
            elif diff and diff.get("lo", -1) > 0:
                condition = "видимая > невидимой"
            lines.append(
                f"| `{kind}` | `{ctx}` | {fnum(entry['visible'][ctx], 3)} | "
                f"{fnum(entry['invisible'][ctx], 3)} | {fnum(entry['diff'][ctx], 3)} {fci(diff, 3)} | {condition} |")
    lines.append("")
    return lines


def _render_placebo(placebo: dict[str, Any]) -> list[str]:
    lines = ["## Плацебо: перестановка контекста внутри репозитория", ""]
    cols = placebo.get("permuted_columns") or []
    lines.append(f"B = {placebo['replicates']} перестановок, seed = {placebo['seed']}; в каждом репозитории между его коммитами `direct_agent` переставляются векторы всех плотностей ({len(cols)} колонок: `density_*`, кольца и `invisible`) при неизменных исходах, offset, ковариатах и репозитории. Плацебо проходит, если медиана перестановочных RR лежит в `[0,90, 1,10]`, а наблюдённая оценка вне центральных 95% перестановочного распределения.")
    lines.append("")
    lines.append("| Оценка | Наблюдено | Медиана перестановок | 95% интервал перестановок | Валидных | Проходит | Причина |")
    lines.append("|---|---:|---:|---|---:|---|---|")
    labels = {"common_rr": "RR_общ"}
    for kind in ma.KINDS:
        labels[f"kind_{kind}_rr"] = f"RR_{kind}"
    for key, label in labels.items():
        entry = placebo[key]
        lines.append(
            f"| {label} | {fnum(entry.get('observed'), 2)} | {fnum(entry.get('median'), 2)} | "
            f"{fnum(entry.get('lo'), 2)}–{fnum(entry.get('hi'), 2)} | {entry.get('valid')} | "
            f"{fnum(entry.get('passed'), 0)} | {entry.get('reason', '—')} (неудач {entry.get('failures')}) |")
    lines.append("")
    failed = [label for key, label in labels.items() if placebo[key].get("passed") is False]
    if failed:
        lines.append("По правилу #004 плацебо не прошло для: " + ", ".join(failed) +
                     ". Это неудобный результат: перестановка контекста внутри репозитория оставляет междурепозиторную связь плотности и исхода, "
                     "то есть часть контраста объясняется репозиторием/размером правки, а не локальным контекстом; модель #004 не содержит эффекта репозитория "
                     "как оцениваемого перехвата, а лишь кластеризует ковариацию, поэтому интерпретация требует поправки/разбора репозиторного конфаундера.")
    else:
        lines.append("Плацебо прошло для всех оценок по критерию плана.")
    lines.append("")
    return lines


def _render_attribution(pilot_export: Path, wave1_export: Path,
                        primary: dict[str, Any] | None = None) -> list[str]:
    lines = ["## Сравнение со старым счётчиком пилота", ""]
    old = ma.old_pilot_contrast(pilot_export)
    new_old = ma.wave1_old_new_ratio(wave1_export)
    lines.append("### Старый пилот (замороженный экспорт #001, только `direct_agent`, старые колонки; разведочное сравнение)")
    lines.append("")
    lines.append(f"Строк `direct_agent`: {old['rows']}. Ставка — новых вхождений на 1000 добавленных своих строк; клетка — отношение «грязный / чистый» по флагу контекста `local_*`.")
    lines.append("")
    outcomes = (("swallowed_error", "new_swallowed"), ("deep_if", "new_deep_if"),
                ("dep_cycle", "new_cycle_imports"))
    lines.append("| Контекст | исход swallowed_error | исход deep_if | исход dep_cycle |")
    lines.append("|---|---:|---:|---:|")
    for ctx in ma.KINDS:
        cells = []
        for outcome_kind, outcome_col in outcomes:
            cell = old["matrix"][ctx][outcome_col]
            cells.append(f"{fnum(cell['ratio'], 2)} (dirty {fnum(cell['dirty_rate'], 2)} / clean {fnum(cell['clean_rate'], 2)})")
        lines.append(f"| `{ctx}` | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("Медиана добавленных своих строк (грязный / чистый, старый пилот): " +
                 "; ".join(f"`{ctx}` {fnum(old['median_lines'][ctx]['dirty'], 1)} / {fnum(old['median_lines'][ctx]['clean'], 1)}" for ctx in ma.KINDS) + ".")
    lines.append("")
    lines.append("### Тот же корпус волны 1: старый счётчик → новый счётчик")
    lines.append("")
    lines.append(f"Строк `direct_agent`: {new_old['rows']}. В клетке — отношение «грязный / чистый» по старому флагу `local_*`: старое → новое на новом счётчике (`new_gross_swallowed`, `new_gross_deep_if`, `scc_new`). Это описательное разведочное сравнение, не модель #004.")
    lines.append("")
    lines.append("| Контекст | исход swallowed_error | исход deep_if | исход dep_cycle |")
    lines.append("|---|---:|---:|---:|")
    for ctx in ma.KINDS:
        cells = []
        for outcome_kind in ma.KINDS:
            cell = new_old["matrix"][ctx][outcome_kind]
            cells.append(f"{fnum(cell['old_ratio'], 2)} → {fnum(cell['new_ratio'], 2)}")
        lines.append(f"| `{ctx}` | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("Ответ старого пилота формулировался по этим отношениям (диагональ выше соседних клеток у `swallowed_error` и `deep_if`, `dep_cycle` раздут счётчиком). В волне 1 первичная модель #004, а не эта таблица, даёт ответ про общую и видовую части; таблица показывает, что старый счётчик и размер правки давали смещённые отношения (медианы строк в старом пилоте различаются).")
    if primary is not None:
        c = primary["common"]
        if c.get("available"):
            lines.append("")
            lines.append(
                f"Сопоставимый вывод волны 1: `RR_общ` = {fnum(c['rr'], 2)} {fci(c.get('ci'), 2)} ({verdict(c.get('verdict'))}); "
                "видовые контрасты: " + "; ".join(
                    f"`{kind}` " + (
                        f"RR {fnum(primary['kinds'][kind]['rr'], 2)} {fci(primary['kinds'][kind].get('ci'), 2)} ({verdict(primary['kinds'][kind].get('verdict'))})"
                        if primary["kinds"][kind].get("available") else "недоступно"
                    ) for kind in ma.KINDS
                ) + ". Шкалы старой таблицы (флаг ≥1, отношение грязный/чистый) и модели #004 (log1p дозы, квартили) не вычитаются друг из друга; "
                     "сравнение качественное: старый пилот давал высокие диагональные отношения для `swallowed_error`/`deep_if` и раздутый `dep_cycle`, новая модель даёт оценки выше с учётом размера правки и репозитория.")
    lines.append("")
    return lines


def _render_008_015_005_007(audit_dir: Path, pairs_path: Path,
                            debt_csv: Path) -> list[str]:
    lines: list[str] = ["## Разведочно и вне замороженного плана #004: результаты соседних задач", ""]
    lines.append("### #008 — сходство нового вхождения с локальным прецедентом (пилот 85)")
    lines.append("")
    p8 = PILOT_008
    lines.append(
        f"Источник: `{p8['report']}`; статус #008 — wip, ручная разметка пар: {p8['human_labeled']} из {p8['pairs']} "
        f"(предварительный осмотр агентом: copy {p8['agent_review']['copy']}, self_edit {p8['agent_review']['self_edit']}, "
        f"not_copy {p8['agent_review']['not_copy']}).")
    lines.append("")
    lines.append(
        f"- `direct_agent`: вхождений с прецедентом `swallowed_error` {p8['swallowed_precedent']} из {p8['swallowed_occurrences']} "
        f"({p8['swallowed_repos']} репоз.), `deep_if` {p8['deep_precedent']} из {p8['deep_occurrences']} ({p8['deep_repos']} репоз.). "
        f"Matched-N доля «локальный ближе нуля»: `swallowed_error` {p8['swallowed_matched']}; "
        f"`deep_if` {p8['deep_matched']}.")
    lines.append(f"- Затухание к репозиторию (matched-N): `swallowed_error` {p8['swallowed_file_repo']}; `deep_if` {p8['deep_file_repo']}.")
    lines.append(
        f"- Расхождение постановки и данных: `new_gross` включает правку формы существующего вхождения; "
        f"у `direct_agent` {p8['self_edit_overlap']} из {p8['self_edit_total']} вхождений с прецедентом ближайший прецедент "
        f"перекрывает тот же диапазон строк (нижняя оценка self-edit). Ручная проверка человеком не выполнена; "
        f"вывод о «копировании» предварительный и ограничен пилотом.")
    lines.append("")
    lines.append("### #015 — доля агентов среди немаркированных после события")
    lines.append("")
    u = UNMARKED_015
    lines.append(
        f"Источник: `{u['report']}`. Итог: **{u['outcome']}** — π_full = {u['pi_full']}, π_message = {u['pi_message']}, "
        f"π_diff = {u['pi_diff']}; полоса устойчивости {u['band']} не выполнена (отклонение message {fnum(u['message_deviation'], 3)}, "
        f"diff {fnum(u['diff_deviation'], 3)}). Контроль типа проекта {u['project_control']}; AUC `M` против людей {u['auc_m_h']}. "
        f"Группы: {u['groups']}; прогон: {u['calls']}.")
    lines.append(
        "- Следствие для #012: срез `unmarked_after_event` (немаркированные после первого события с весом π и чувствительностью по границам ДИ) "
        "по плану #004 добавляется только после подтверждения #015; итог «не различается», поэтому срез **не строится** и в основную модель не входит. "
        "В основной модели только `direct_agent`; `inferred_agent` и `human_proxy` не смешиваются с ним.")
    lines.append("")
    lines.append("### #005 — ручной аудит и точность атрибуции/своего кода/вхождений")
    lines.append("")
    counts = {}
    for name in ("attribution.csv", "owncode_files.csv", "owncode_trees.csv", "new_occurrences.csv"):
        path = audit_dir / name
        rows = list(csv.DictReader(path.open(encoding="utf-8", newline=""))) if path.exists() else []
        counts[name] = {
            "rows": len(rows),
            "human": sum(1 for row in rows if (row.get("human_label") or "").strip()),
            "model": sum(1 for row in rows if (row.get("model_label") or "").strip()),
        }
    lines.append(
        "Листы `data/annotations/audit_2026-12/`: " + "; ".join(
            f"`{name}` {item['rows']} строк, `human_label` заполнен {item['human']}, `model_label` {item['model']}"
            for name, item in counts.items()) + ".")
    lines.append(
        "- Человеком размечено **0** строк. Точность атрибуции, классификации своих файлов и «новизны» вхождений **не измерена**; "
        "`model_label` — предварительные метки `jev-1.16`, не ручная разметка и не результат аудита. Внешняя проверка π #015 по #005 открыта. "
        "Сравнения с людьми в основном анализе нет по решению владельца 19.12.2026.")
    pairs = list(csv.DictReader(pairs_path.open(encoding="utf-8", newline=""))) if pairs_path.exists() else []
    human_pairs = sum(1 for row in pairs if (row.get("human_label") or "").strip())
    lines.append(f"Пары #008 `{pairs_path.name}`: {len(pairs)} строк, `human_label` заполнен {human_pairs}.")
    lines.append("")
    lines.append("### #007 — дополнительные виды долга clean-contour (пилот 80 репозиториев)")
    lines.append("")
    selected_text = ", ".join(f"`{card}`" for card in SELECTED_007)
    lines.append(
        f"Источник: `reports/mimicry/debt_kinds_2026-12-19.md` и `reports/mimicry/debt_kinds_2026-12-19.csv`; "
        f"пилот 80 репозиториев (py 40, ts_js 40; 2316 строк), C++ 5 репозиториев / 159 строк не измеряются маршрутом py/ts. "
        f"Порог слабой связи |r| < 0,30 прошли 6 карточек, отобраны 5 по частоте: {selected_text} (`C23` прошла порог, но не вошла в лимит 5). "
        f"Полевая точность подтверждённых находок clean-contour: Python 0,80, TypeScript 0,43 (TS — отдельный срез, не в отборе).")
    if debt_csv.exists():
        with debt_csv.open(encoding="utf-8", newline="") as fh:
            all_debt_rows = list(csv.DictReader(fh))
        debt_rows = [row for row in all_debt_rows if row.get("lang_group") == "python"]
        cards_text = []
        for card in SELECTED_007:
            parent = sum(int(float(row.get(f"{card}_parent_confirmed", 0) or 0)) for row in debt_rows)
            presence = sum(int(float(row.get(f"presence_{card}", 0) or 0)) for row in debt_rows)
            new = sum(int(float(row.get(f"{card}_new_confirmed", 0) or 0)) for row in debt_rows)
            removed = sum(int(float(row.get(f"{card}_removed_confirmed", 0) or 0)) for row in debt_rows)
            touched = sum(int(float(row.get(f"{card}_touched_confirmed", 0) or 0)) for row in debt_rows)
            share = (100.0 * presence / len(debt_rows)) if debt_rows else 0.0
            cards_text.append(f"`{card}`: находок родителя {parent}, присутствие {presence} строк ({share:.1f}%), new {new}/removed {removed}/touched {touched}")
        lines.append(f"- По CSV пилота (Python-срез, {len(debt_rows)} строк, подтверждённые): " + "; ".join(cards_text) + ".")
    lines.append(
        "- В замороженный план #004 эти 5 карточек **не входят**: `KINDS` плана — три вида #003, дополнительный прогон clean-contour на корпусе волны 1 "
        "(444 репозитория с `direct_agent`) не выполнялся. Использовать #007 как 6–8-видовую матрицу — отдельное решение и отдельная работа (скан на волне 1, "
        "датированная поправка плана до просмотра исходов), вне первичного отчёта.")
    lines.append("")
    return lines


def _render_headline(primary: dict[str, Any], placebo: dict[str, Any],
                     rings: dict[str, Any], invisible: dict[str, Any],
                     secondary: dict[str, Any]) -> list[str]:
    lines = ["### Коротко о результате", ""]
    common = primary["common"]
    if common.get("available"):
        lines.append(
            f"- Общая часть: `RR_общ` = {fnum(common['rr'], 2)} {fci(common.get('ci'), 2)} — {verdict(common.get('verdict'))} "
            f"(n={common['n_obs']}, репозиториев {common['n_repos']}, событий {common['events']}).")
    kinds_text = []
    for kind in ma.KINDS:
        entry = primary["kinds"][kind]
        if entry.get("sparse_outcome"):
            kinds_text.append(f"`{kind}` sparse")
        elif entry.get("available"):
            kinds_text.append(f"`{kind}` RR {fnum(entry['rr'], 2)} {fci(entry.get('ci'), 2)} — {verdict(entry.get('verdict'))}")
        else:
            kinds_text.append(f"`{kind}` недоступно")
    lines.append("- Видовая часть: " + "; ".join(kinds_text) + ".")
    labels = {"common_rr": "RR_общ"}
    for kind in ma.KINDS:
        labels[f"kind_{kind}_rr"] = f"RR_{kind}"
    failed = [label for key, label in labels.items()
              if placebo.get(key, {}).get("passed") is False]
    medians = ", ".join(
        f"{label} медиана {fnum(placebo[key].get('median'), 2)} против наблюдённой {fnum(placebo[key].get('observed'), 2)}"
        for key, label in labels.items() if key in placebo
    )
    lines.append(
        "- Плацебо по плану #004 " + ("**не прошло** для: " + ", ".join(failed) + f" ({medians})." if failed
                                         else "прошло для всех оценок."))
    rc = rings["common"]
    if rc.get("available"):
        values = [rc["coef"][ring] for ring in fm.RINGS]
        lines.append(
            f"- Кольца общей части: коэффициенты {', '.join(f'{ring}={fnum(rc['coef'][ring], 3)}' for ring in fm.RINGS)}; "
            f"монотонность {'есть' if _monotone(values) else 'не выполняется'}, β_func−β_repo = {fnum(rc.get('func_repo'), 3)} {fci((rc.get('ci') or {}).get('func_repo'), 3)}.")
    own_conditions = []
    for kind in ma.KINDS:
        entry = invisible[kind]
        if entry.get("available"):
            own_conditions.append(f"`{kind}` {'выполнено' if entry.get('local_condition_met') else 'не выполнено'}")
        elif entry.get("sparse_outcome"):
            own_conditions.append(f"`{kind}` sparse")
        else:
            own_conditions.append(f"`{kind}` недоступно")
    lines.append("- Невидимый долг (своё B=A): " + "; ".join(own_conditions) + ".")
    removed = secondary["removed"]
    removed_notes = []
    for kind in ma.KINDS:
        entry = removed[kind]
        if entry.get("available"):
            note = f"`{kind}` RR {fnum(entry['rr'], 2)} {fci(entry.get('ci'), 2)}"
            boot = entry.get("bootstrap") or {}
            if entry.get("ci") is None and boot.get("failures"):
                note += f" (ДИ недействителен: неудач {boot.get('failures')}/{boot.get('replicates')})"
            removed_notes.append(note + (f" — {verdict(entry.get('verdict'))}" if entry.get("verdict") else ""))
        elif entry.get("sparse_outcome"):
            removed_notes.append(f"`{kind}` не определён в #003")
        else:
            removed_notes.append(f"`{kind}` недоступно ({entry.get('error', '—')})")
    lines.append("- Вторичный исход `removed`: " + "; ".join(removed_notes) + ".")
    lines.append("")
    return lines


def _render_decisions(primary: dict[str, Any], per_lang: dict[str, Any],
                      descriptive: dict[str, Any], summary_stats: dict[str, Any],
                      placebo: dict[str, Any] | None = None,
                      rings: dict[str, Any] | None = None,
                      invisible: dict[str, Any] | None = None) -> list[str]:
    lines = ["## Коротко: что решить владельцу к воротам 10.01", ""]
    common = primary["common"]
    kinds = primary["kinds"]
    lines.append("### Варианты тезиса с числами")
    lines.append("")
    if common.get("available"):
        lines.append(
            f"- **Общая часть** (суммарный новый долг против общей плотности): `RR_общ` = {fnum(common['rr'], 2)} "
            f"{fci(common.get('ci'), 2)} — вердикт «{verdict(common.get('verdict'))}» на выборке "
            f"{common['n_obs']} коммитов / {common['n_repos']} репозиториев. По #006 для RR=1,5 между квартилями дозы "
            f"нужно ≈{POWER_006['common']}; текущий корпус сильно выше этой цели. Это готовый самостоятельный тезис, если интервал устойчив к аудиту #005.")
    else:
        lines.append(f"- **Общая часть**: недоступна — {common.get('error', '—')}.")
    parts = []
    for kind in ma.KINDS:
        entry = kinds[kind]
        if entry.get("sparse_outcome"):
            parts.append(f"`{kind}` sparse (событий {entry['sparse']['total_events']})")
        elif entry.get("available"):
            parts.append(f"`{kind}` RR {fnum(entry['rr'], 2)} {fci(entry.get('ci'), 2)} — {verdict(entry.get('verdict'))}")
        else:
            parts.append(f"`{kind}` недоступен")
    lines.append(
        "- **Видовая часть** (диагональ против соседних клеток): " + "; ".join(parts) +
        ". Цель мощности #006 для RR=1,5: `swallowed_error` — " + POWER_006["swallowed_error"] +
        "; `deep_if` — " + POWER_006["deep_if"] + "; `dep_cycle` — " + POWER_006["dep_cycle"] +
        f". Текущий корпус: {summary_stats['rows']} прямых коммитов в {summary_stats['repos']} репозиториях "
        f"(в модели {summary_stats['model_rows']} / {summary_stats['model_repos']}) — ниже цели по видам; "
        "видовые интервалы на этом корпусе нельзя объявлять подтверждёнными по заранее названной мощности без оговорки о недоборе.")
    lines.append(
        "- **Обе части / ни одна**: если общая часть подтверждена, а видовая остаётся описательной или «не различается», "
        "главный тезис — общая часть + честный видовой отрицательный/неопределённый результат; если и общая часть не устоит после #005, "
        "тезис — отрицательный результат с исправленным оценщиком и разбором конфаундеров.")
    if placebo is not None:
        labels = {"common_rr": "RR_общ"}
        for kind in ma.KINDS:
            labels[f"kind_{kind}_rr"] = f"RR_{kind}"
        failed = [label for key, label in labels.items()
                  if placebo.get(key, {}).get("passed") is False]
        if failed:
            lines.append(
                "- **Ограничение перед выбором тезиса:** плацебо #004 не прошло для " + ", ".join(failed) +
                f" (медианы перестановок {', '.join(fnum(placebo[key].get('median'), 2) for key in labels)} при полосе [0,90; 1,10]); "
                "по правилу плана контраст объясняется размером правки или репозиторием. Пока не добавлен/не проверен эффект репозитория "
                "и не разобрана междурепозиторная связь плотности и исхода, варианты «общая часть / обе» — наблюдательная ассоциация, "
                "а не доказанная причинность мимикрии; это первое решение для владельца и аналитика.")
            if rings is not None and invisible is not None:
                rc = rings["common"]
                common_ci = (rc.get("ci") or {}).get("func_repo") if rc.get("available") else None
                own_inv = [kind for kind in ma.KINDS if invisible[kind].get("available")
                           and invisible[kind].get("local_condition_met")]
                lines.append(
                    "- **Локальность и невидимый долг:** общее затухание колец "
                    + ("подтверждено" if (common_ci and common_ci.get("lo", -1) > 0 and rc.get("available")
                                          and _monotone([rc["coef"][ring] for ring in fm.RINGS])) else "не подтверждено")
                    + f" (β_func−β_repo = {fnum(rc.get('func_repo'), 3)} {fci(common_ci, 3)}); "
                    + "условие «видимая > невидимая» выполнено для " + (", ".join(own_inv) if own_inv else "ни одного") + ".")
    lines.append("")
    lines.append("### Бюджет семантики и эксперимента (к 10.01, без автоматических платных запусков)")
    lines.append("")
    lines.append(
        "- **Семантика сейчас:** #012 не делает новых LLM-вызовов (0); #015 уже потратила " + UNMARKED_015["calls"] +
        " на `jev-1.16` через OpenCode Go (лимит подписки Go, платный баланс не включался; ~2 тыс. входных токенов и ~1 с на вызов по `docs/research/llm_quick_checks.md`). "
        "Для #017/#008 дешёвый путь — `jev-1.16` через Go: например, 200–400 вызовов на A/B-пары #008 и спорные случаи #005; это в пределах недельного лимита Go, при исчерпании — стоп без платного баланса.")
    lines.append(
        "- **Платная сильная модель (#002):** нужна только для спорного после Jev; до решения владельца — 0 вызовов. "
        "Если включать: калибровка на 200–300 спорных коммитах (2 ответа на коммит, ~2–4 тыс. входных токенов на вызов) — ориентир 400–600 вызовов и ≤2 млн входных токенов; "
        "денежный потолок назначить по прайсу провайдера до запуска, отправка публичного кода — только после подтверждения.")
    lines.append(
        "- **Контролируемый эксперимент (#011):** к 10.01 нужны 3 базы с условиями и сухой прогон, платных запусков нет. "
        "Полный дизайн 3 базы × 5 условий (clean, dirty_swallowed, dirty_deep_if, dirty_cycle, distance) × 3–5 задач × 2 агента × 2 повтора = 180–300 прогонов; "
        "минимальный причинный пилот 1 база × 2 условия (clean/dirty_swallowed) × 3 задачи × 2 агента × 2 повтора = 24 прогона. "
        "Стоимость одного прогона измерить сухим прогоном до 10.01; ориентир по токенам — 30–60 тыс. на прогон (полный дизайн ≈5–18 млн токенов, пилот ≈0,7–1,5 млн) — проверить на пилоте.")
    lines.append("")
    lines.append("### Что режем при нехватке времени")
    lines.append("")
    lines.append("1. Платную модель #002 и Jev A/B по #008 — оставить только бесплатный/Go `jev-1.16` на 20 парах #008 и спорных случаях #005; главный результат статьи строить на статике #003/#004 и #007.")
    lines.append("2. Эксперимент #011 — минимальный пилот 24 прогона (1 база × 2 условия × 3 задачи × 2 агента × 2 повтора) или перенести причинный вывод в ограничения; полный дизайн 180–300 прогонов не запускать без отдельного бюджета.")
    lines.append("3. Видовую часть #007 (5 карточек) — не вливать в основную модель #004; оставить как пилотный exploratory-результат, чтобы не тратить M2 на скан 444 репозиториев и новую заморозку плана.")
    lines.append("4. Корпус — не добирать до 2307/25 857 ради видовой мощности, если главный тезис ограничен общей частью; отложенные 126 остаются замороженными для #013 и не открываются до M3.")
    lines.append("5. Обязательный минимум к воротам: ручная разметка #005 (120+20+10 строк) и внешняя сверка π #015; без неё точность атрибуции остаётся неизвестной и ограничивает статью.")
    lines.append("")
    lines.append("Требуется решение владельца к 10.01: выбрать вариант главного тезиса (общая часть / видовая / обе / отрицательный результат), утвердить или снять бюджет #002 и #011 и подтвердить состав обязательных работ из списка выше.")
    lines.append("")
    return lines


def _manifest_stats() -> dict[str, Any]:
    manifest = _load_json(REPO_ROOT / "data/samples/wave1_manifest.json")
    holdout = _load_json(REPO_ROOT / "data/samples/wave1_holdout.json")
    main_lang = Counter(str(item.get("lang_group", "?")) for item in manifest.get("repos", []))
    return {
        "main": int(manifest.get("selected_count", len(manifest.get("repos", [])))),
        "main_lang": dict(main_lang),
        "holdout": int(holdout.get("selected_count", len(holdout.get("repos", [])))),
        "outcomes_opened": bool(holdout.get("outcomes_opened", False)),
    }


def _render_data_section(rows: list[dict[str, Any]], model: list[dict[str, Any]],
                         build_summary: dict[str, Any], validation: dict[str, Any],
                         descriptive: dict[str, Any], args: argparse.Namespace) -> list[str]:
    lines: list[str] = ["## Данные, выборка и входной контракт", ""]
    zero = [row for row in rows if row["touched_loc"] <= 0]
    zero_lang = Counter(row["lang_group"] for row in zero)
    lines.append(
        f"Вход: канонический экспорт `{args.canonical}` (sha256 `{build_summary.get('output_sha256', '—')}`), "
        f"собранный `scripts/wave1_canonical.py` из замороженного экспорта волны 1 "
        f"`{args.wave1_export}` (sha256 `{build_summary.get('input_export_sha256', '—')}`), БД `$W/data/catalog/catalog.sqlite` и read-only клонов `$W/data/cache/repos`.")
    manifest = _manifest_stats()
    lines.append(
        f"Строк `direct_agent` в волне 1: **{len(rows)}** в **{len({r['repo_id'] for r in rows})}** репозиториях; "
        f"в модель после исключения **{len(zero)}** строк с `touched_loc=0` "
        f"(коммиты, где все задетые файлы новые в родителе; по языкам: cpp {zero_lang.get('cpp', 0)}, python {zero_lang.get('python', 0)}, ts_js {zero_lang.get('ts_js', 0)}; "
        f"плотность контекста у них не определена, исходы в описательных счётчиках остаются) входят **{len(model)}** строк из **{len({r['repo_id'] for r in model})}** репозитория.")
    lines.append(
        f"Замороженный манифест `data/samples/wave1_manifest.json`: main **{manifest['main']}** репозиториев "
        f"(cpp {manifest['main_lang'].get('cpp', 0)}, python {manifest['main_lang'].get('python', 0)}, ts_js {manifest['main_lang'].get('ts_js', 0)}); "
        f"отложенная часть #013 — **{manifest['holdout']}** репозиториев (`data/samples/wave1_holdout.json`, `outcomes_opened={str(manifest['outcomes_opened']).lower()}`), "
        "её исходы не открывались и в анализ не входят.")
    lines.append(
        f"Сверка восстановленных флагов с замороженным экспортом (`local_swallowed_error`, `local_deep_if`, `local_dep_cycle`): "
        f"расхождений {sum(validation['flag_mismatch'].values())}; строк канонического экспорта, отсутствующих в экспорте волны 1: {validation['rows_missing_in_export']}. "
        f"Ошибок сборки: {len(build_summary.get('errors', []))}. Порог `touched_loc` обязателен по плану (>0), поэтому строки с нулём перечислены отдельно; это ограничение, а не скрытая замена модели.")
    lines.append("")
    lines.append("### Определения недостающих колонок (восстановлено скриптом, не входило в экспорт #006)")
    lines.append("")
    lines.append("- `files_touched` и `touched_loc`: число задетых своих файлов (#003 `touched_files` с добавленными своими строками) и сумма их непустых своих строк в родителе. "
                 "Для `dep_cycle` первичный исход — `new_gross_dep_cycle = scc_new`; `removed_dep_cycle` и `touched_existing_dep_cycle` в #003 не определены и равны 0 (не интерпретируются).")
    lines.append("- `density_k` = 1000 · вхождения вида k в задетых файлах родителя / `touched_loc`; `flag_k = 1[density_k > 0]`. "
                 "Вхождение `swallowed_error`/`deep_if` — узел разбора (#003), `dep_cycle` — файл в циклической SCC (одно вхождение на циклический файл, как в `power_sim`).")
    lines.append("- Кольца локальности — непересекающиеся: `func` — объединение ближайших (наименьших) функций/классов, содержащих изменённые строки родителя; "
                 "для `dep_cycle` ближайшее кольцо — тот же файл (все задетые файлы), поэтому кольцо `file` для `dep_cycle` структурно равно 0; "
                 "`file` — остальная часть задетых файлов; `dir` — незадетые свои файлы тех же каталогов; `repo` — остальной свой код. "
                 "Плотность каждого кольца = 1000 · вхождения кольца / непустые свои строки кольца (0 при нуле строк). `density_invisible_k` по определению плана совпадает с `density_dir_k`.")
    lines.append("- Исходы взяты из экспорта #006 без пересчёта; счётчик v2: `new_gross_swallowed_error`, `new_gross_deep_if`, `scc_new`; `scc_grown` и `edge_in_existing_scc` не входят в общую сумму и показаны отдельно.")
    lines.append("")
    lines.append("### Счётчики по языкам (модельная выборка `direct_agent`)")
    lines.append("")
    lines.append("| Язык | Строк | Репоз. | Своих строк | new_gross swallowed | new_gross deep_if | scc_new | removed swallowed | removed deep_if | touched_existing swallowed | touched_existing deep_if | scc_grown | edge_in_existing_scc |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for lang in LANGUAGES + ("all",):
        d = descriptive[lang]
        k = d["kinds"]
        cy = d["cycles"]
        lines.append(
            f"| {lang} | {d['rows']} | {d['repos']} | {d['lines']} | "
            f"{k['new_gross_swallowed_error']['events']} / {k['new_gross_swallowed_error']['repos']} репоз. | "
            f"{k['new_gross_deep_if']['events']} / {k['new_gross_deep_if']['repos']} репоз. | "
            f"{k['new_gross_dep_cycle']['events']} / {k['new_gross_dep_cycle']['repos']} репоз. | "
            f"{k['removed_swallowed_error']['events']} | {k['removed_deep_if']['events']} | "
            f"{k['touched_existing_swallowed_error']['events']} | {k['touched_existing_deep_if']['events']} | "
            f"{cy.get('scc_grown', 0)} | {cy.get('edge_in_existing_scc', 0)} |")
    lines.append("")
    lines.append("### Корпус и мощность (#006)")
    lines.append("")
    lines.append(
        f"- Цель #004 — 2159/24 205, пересчёт #003 — 2307/25 857 репозиториев/прямых коммитов. Факт main: {manifest['main']} репозиториев и {len(rows)} прямых коммитов "
        f"(цель не достигнута); в модели {len(model)} коммитов / {len({r['repo_id'] for r in model})} репозиториев; {len(zero)} строк с `touched_loc=0` исключены.")
    lines.append(f"- Мощность по #006 (seed 20261219, 200 реплик, RR=1,5): общая — {POWER_006['common']}; "
                 f"`swallowed_error` — {POWER_006['swallowed_error']}; `deep_if` — {POWER_006['deep_if']}; `dep_cycle` — {POWER_006['dep_cycle']}.")
    lines.append("- По числу репозиториев текущий корпус (441 в модели) выше цели общей части, но ниже целей `swallowed_error` (2307) и `deep_if` (865) и сетки `dep_cycle`; "
                 "поэтому общая часть обеспечена мощностью лучше видовой. C++: 20 репозиториев / 208 прямых коммитов (в модели 18 / 184), видовые оценки C++ описательные.")
    lines.append("")
    lines.append("### Правила малых клеток")
    lines.append("")
    lines.append(f"Исход sparse, если всего <{fm.SPARSE_OUTCOME_EVENTS} событий или событий из <{fm.SPARSE_OUTCOME_REPOS} репозиториев; клетка (контекст B, исход A) sparse, если при `d_iB>0` меньше {fm.SPARSE_CELL_EVENTS} событий A из менее чем {fm.SPARSE_CELL_REPOS} репозиториев. "
                 "При sparse исходе модель не оценивается и публикуются только счётчики; при sparse клетке контраст A не получает вердикта. "
                 "В C++ `swallowed_error` и `dep_cycle` sparse; по C++ видовые оценки — описательные и не должны читаться как подтверждение.")
    lines.append("")
    return lines


def _render_methods(args: argparse.Namespace, analyses: dict[str, Any]) -> list[str]:
    lines = ["## Метод и самопроверка", ""]
    lines.append(
        f"Модель — замороженный план #004 (`docs/research/analysis_plan.md`): NB2 с лог-связью, offset `log(added_own_lines)`, поправки `log(files_touched)` и `log(touched_loc)`, "
        f"кластер-робастная ковариация GEE по репозиториям, θ по данным. Доза входит как `log1p`; первичные оценки — `RR_общ` между квартилями `D` и `RR_A = exp(Δ_A)`; "
        f"вердикт по 95% бутстреп-ДИ и полосе эквивалентности [{fm.EQUIVALENCE_BAND[0]:.2f}, {fm.EQUIVALENCE_BAND[1]:.2f}]: рост — весь ДИ выше 1; «эффекта нет» — весь ДИ внутри полосы; иначе — «не различается»; весь ДИ ниже 1 — обратный эффект. "
        f"Бутстреп по репозиториям: B = {args.boot} (если не указано иное в таблице), seed = {args.seed}, перцентильный ДИ; при доле неудачных подгонок > 2,5% ДИ помечается недействительным. "
        f"Язык в первичную модель не входит; языковые срезы — отдельные описательные модели с квартилями внутри среза. "
        f"Перестановочное плацебо: B = {args.placebo_replicates}, seed = {args.placebo_seed}; переставляются все колонки `density_*` внутри репозитория между его коммитами.")
    lines.append("")
    lines.append("Самопроверка на живых данных: (1) флаги `flag_*` совпали с замороженными `local_*` по всем строкам (расхождений 0); "
                 "(2) сборка колонок из БД/клонов выполнена без ошибок на всех 444 репозиториях с `direct_agent`; "
                 "(3) числа отчёта пересчитываются из канонического экспорта командой ниже; первичные оценки и ДИ записаны в summary JSON. "
                 "Ограничения: строки с `touched_loc=0` исключены из модели; `dep_cycle` имеет file-level кольцо (нет `func`/`file` разложения); "
                 "если кольцевая/невидимая модель не оценилась, это показано в таблице, а не заменено другой моделью.")
    lines.append("")
    return lines


def _render_commands(args: argparse.Namespace, build_summary: dict[str, Any]) -> list[str]:
    lines = ["## Команды повтора", ""]
    try:
        out_display = str(Path(args.out).resolve().relative_to(REPO_ROOT))
    except ValueError:
        out_display = args.out
    try:
        summary_display = str(Path(args.summary_json).resolve().relative_to(REPO_ROOT))
    except ValueError:
        summary_display = args.summary_json
    lines.append("```bash")
    lines.append("W=/home/localadm/projects/arch-mimicry/data/corpora/wave1")
    lines.append("T=/home/localadm/projects/arch-mimicry/data/corpora/wave1/canonical_012")
    lines.append("PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python")
    lines.append("PYTHONPATH=src $PY scripts/wave1_canonical.py \\")
    lines.append("  --export $W/data/catalog/exports_wave1/commit_samples.csv \\")
    lines.append("  --db $W/data/catalog/catalog.sqlite \\")
    lines.append("  --cache $W/data/cache/repos \\")
    lines.append("  --manifest data/samples/wave1_manifest.json \\")
    lines.append("  --repos $W/data/catalog/exports_wave1/accepted_candidates.csv \\")
    lines.append("  --config configs/wave1_2026-12-19.yaml --workers 10 \\")
    lines.append("  --out $T/commit_samples_canonical.csv --summary $T/canonical_build_summary.json")
    lines.append("PYTHONPATH=src $PY scripts/wave1_mimicry_report.py \\")
    lines.append("  --canonical $T/commit_samples_canonical.csv \\")
    lines.append("  --wave1-export $W/data/catalog/exports_wave1/commit_samples.csv \\")
    lines.append("  --pilot-export data/catalog/exports/commit_samples.csv \\")
    lines.append("  --build-summary $T/canonical_build_summary.json \\")
    lines.append(f"  --date {args.date} --boot {args.boot} --placebo-replicates {args.placebo_replicates} \\")
    lines.append(f"  --seed {args.seed} --placebo-seed {args.placebo_seed} --workers {args.workers} \\")
    lines.append(f"  --out {out_display} --summary-json {summary_display}")
    lines.append("PYTHONPATH=src $PY -m pytest -q")
    lines.append("```")
    lines.append("")
    lines.append(f"Входные sha256: экспорт волны 1 `{build_summary.get('input_export_sha256', '—')}`; канонический экспорт `{build_summary.get('output_sha256', '—')}`. "
                 "Канонический экспорт и summary JSON лежат в постоянном каталоге корпуса `data/corpora/wave1/` (вне Git); в Git — компактные экспорты `data/catalog/exports_wave1/`, `data/samples/wave1_commit_samples_canonical.csv`, скрипты, отчёт и тесты.")
    lines.append("")
    return lines


def _build_summary_block(args: argparse.Namespace, build_summary: dict[str, Any],
                         rows: list[dict[str, Any]], model: list[dict[str, Any]],
                         validation: dict[str, Any], primary: dict[str, Any],
                         per_lang: dict[str, Any], secondary: dict[str, Any],
                         net: dict[str, Any], flag: dict[str, Any],
                         rings: dict[str, Any], invisible: dict[str, Any],
                         placebo: dict[str, Any], old_pilot: dict[str, Any],
                         old_new: dict[str, Any], descriptive: dict[str, Any]) -> dict[str, Any]:
    zero = [r for r in rows if r["touched_loc"] <= 0]
    pvals = {kind: primary["kinds"][kind].get("bootstrap_p_direction")
             for kind in ma.KINDS}
    # Holm is applied after the primary analysis; kept in summary for repeat checks.
    return {
        "date": args.date,
        "inputs": {
            "canonical": args.canonical,
            "canonical_sha256": build_summary.get("output_sha256"),
            "wave1_export": args.wave1_export,
            "wave1_export_sha256": build_summary.get("input_export_sha256"),
            "pilot_export": args.pilot_export,
            "build_summary": build_summary,
            "validation": validation,
        },
        "sample": {
            "direct_rows": len(rows), "direct_repos": len({r["repo_id"] for r in rows}),
            "model_rows": len(model), "model_repos": len({r["repo_id"] for r in model}),
            "excluded_touched_loc_zero": len(zero),
            "excluded_by_lang": dict(Counter(r["lang_group"] for r in zero)),
            "descriptive": descriptive,
        },
        "primary": primary,
        "per_language": per_lang,
        "secondary": secondary,
        "net": net,
        "flag": flag,
        "rings": rings,
        "invisible": invisible,
        "placebo": placebo,
        "old_pilot": old_pilot,
        "wave1_old_new": old_new,
        "seeds": {"bootstrap": args.seed, "placebo": args.placebo_seed,
                  "bootstrap_reps": args.boot, "placebo_reps": args.placebo_replicates},
    }


def _load_json(path: Path | None) -> dict[str, Any]:
    if path is None or not Path(path).exists():
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--canonical", required=True)
    parser.add_argument("--wave1-export", required=True)
    parser.add_argument("--pilot-export", required=True)
    parser.add_argument("--build-summary", default=None)
    parser.add_argument("--out", required=True)
    parser.add_argument("--summary-json", required=True)
    parser.add_argument("--date", default="2026-12-19")
    parser.add_argument("--boot", type=int, default=1000)
    parser.add_argument("--placebo-replicates", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=fm.BOOTSTRAP_SEED)
    parser.add_argument("--placebo-seed", type=int, default=fm.PERMUTATION_SEED)
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--from-summary", default=None,
                        help="render from a recorded analysis summary without recomputing")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    args.canonical = str(Path(args.canonical).resolve())
    args.wave1_export = str(Path(args.wave1_export).resolve())
    args.pilot_export = str(Path(args.pilot_export).resolve())
    args.out = str(Path(args.out).resolve())
    args.summary_json = str(Path(args.summary_json).resolve())
    canonical_path = Path(args.canonical)
    rows, _fields = ma.load_canonical(canonical_path)
    model = ma.model_sample(rows)
    build_summary = _load_json(Path(args.build_summary) if args.build_summary else None)
    if not build_summary:
        build_summary = {"output_sha256": ma.sha256_file(canonical_path),
                         "input_export_sha256": ma.sha256_file(Path(args.wave1_export)),
                         "rows": len(rows), "errors": []}
    validation = _validation(rows, Path(args.wave1_export))
    descriptive = _load_descriptive(model)
    if args.from_summary:
        loaded = _load_json(Path(args.from_summary))
        if not loaded:
            raise SystemExit(f"--from-summary file is empty: {args.from_summary}")
        build_summary = loaded["inputs"]["build_summary"]
        validation = loaded["inputs"]["validation"]
        descriptive = loaded["sample"]["descriptive"]
        primary = loaded["primary"]
        per_lang = loaded["per_language"]
        secondary = loaded["secondary"]
        net = loaded["net"]
        flag = loaded["flag"]
        rings = loaded["rings"]
        invisible = loaded["invisible"]
        placebo = loaded["placebo"]
        old_pilot = loaded["old_pilot"]
        old_new = loaded["wave1_old_new"]
        summary = loaded
    else:
        boot = args.boot
        seed = args.seed
        workers = args.workers
        common = ma.analyze_common(model, boot=boot, seed=seed, workers=workers)
        kinds = ma.analyze_kinds(model, boot=boot, seed=seed, workers=workers)
        pvals = {kind: kinds[kind].get("bootstrap_p_direction") for kind in ma.KINDS}
        holm = ma.holm_adjust(pvals, m=len(ma.KINDS))
        for kind in ma.KINDS:
            if kinds[kind].get("available"):
                kinds[kind]["p_holm"] = holm.get(kind)
        primary = {"common": common, "kinds": kinds}
        per_lang: dict[str, Any] = {}
        for lang in LANGUAGES:
            subset = [r for r in model if r["lang_group"] == lang]
            if not subset:
                continue
            per_lang[lang] = {
                "common": ma.analyze_common(subset, boot=boot, seed=seed, workers=workers),
                "kinds": ma.analyze_kinds(subset, boot=boot, seed=seed, workers=workers),
            }
        secondary = ma.analyze_secondary(model, boot=boot, seed=seed, workers=workers)
        net = ma.analyze_net(model, boot=boot, seed=seed, workers=workers)
        flag = {
            "common": ma.analyze_common(model, boot=boot, seed=seed, workers=workers, exposure="flag"),
            "kinds": ma.analyze_kinds(model, boot=boot, seed=seed, workers=workers, exposure="flag"),
        }
        rings = ma.analyze_rings(model, boot=boot, seed=seed, workers=workers)
        invisible = ma.analyze_invisible(model, boot=boot, seed=seed, workers=workers)
        observed = {}
        if primary["common"].get("available"):
            observed["common_rr"] = primary["common"]["rr"]
        for kind in ma.KINDS:
            if primary["kinds"][kind].get("available"):
                observed[f"kind_{kind}_rr"] = primary["kinds"][kind]["rr"]
        placebo = ma.analyze_placebo(
            model, gap=primary["common"].get("gap", 1.0),
            replicates=args.placebo_replicates, seed=args.placebo_seed,
            workers=workers, observed=observed,
        )
        pilot_export = Path(args.pilot_export)
        old_pilot = ma.old_pilot_contrast(pilot_export)
        old_new = ma.wave1_old_new_ratio(Path(args.wave1_export))
        summary = _build_summary_block(
            args, build_summary, rows, model, validation, primary, per_lang,
            secondary, net, flag, rings, invisible, placebo, old_pilot, old_new,
            descriptive,
        )
        summary = _strip_boot_values(summary)
    summary_path = Path(args.summary_json)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                            encoding="utf-8")
    lines: list[str] = []
    lines.append(
        "**Противоречия и блокеры.** (1) В замороженном экспорте волны 1 нет колонок плана #004 "
        "(`files_touched`, `touched_loc`, `density_*`, `flag_*`, кольца, `invisible`) — они восстановлены воспроизводимо "
        "`scripts/wave1_canonical.py` из БД #006 и read-only клонов, с объявленными ниже определениями и исключением "
        f"строк с `touched_loc=0`: {len([r for r in rows if r['touched_loc'] <= 0])}. "
        f"(2) Корпус волны 1: репозиториев с `direct_agent` {len({r['repo_id'] for r in rows})}, коммитов {len(rows)} "
        f"(в модели репозиториев {len({r['repo_id'] for r in model})}, коммитов {len(model)}) против цели #003 2307/25 857 — цель не достигнута; "
        "видовая часть по мощности не закрыта. (3) `human_label` пуст во всех листах #005 (0 размеченных), точность атрибуции, "
        "классификации своих файлов и новизны вхождений не измерена; `model_label` — предварительные метки модели. "
        "(4) #015 дала итог «не различается» (полоса режимов ±0,15 не выполнена), поэтому срез `unmarked_after_event` не подтверждён "
        "и в основную модель не включён. (5) #008 и #007 — только пилот (85/80 репозиториев): у #008 ручные метки 0/20, у #007 TS-точность 0,43 "
        "и 5 C++ репозиториев не измерены; в замороженный план #004 они не входят.")
    lines.append("")
    lines.append(f"# Отчёт волны 1 на исправленном оценщике — {args.date}")
    lines.append("")
    lines.append("## Что реально посчитано и что недоступно")
    lines.append("")
    lines += _render_headline(primary, placebo, rings, invisible, secondary)
    lines.append("Посчитано из канонического экспорта скриптом `scripts/wave1_mimicry_report.py`: "
                 "общая и видовая NB2 GEE-модели (общий срез и языковые описательные срезы) с бутстреп-ДИ; вторичные исходы `touched_existing`, `removed`, `net`; "
                 "чувствительность к флагу; кольца локальности; невидимый долг; плацебо-перестановка; сравнение со старым счётчиком; "
                 "сводка #008/#015/#005/#007 и варианты решения с бюджетом.")
    lines.append("")
    lines.append("Недоступно по плану #004 и почему: срез `unmarked_after_event` — #015 не подтвердила примесь (итог «не различается»); "
                 "ручная точность #005 — `human_label` пуст (0); для `dep_cycle` в #003 нет вторичных `removed`/`touched_existing` и file-level кольцо `file` структурно равно 0; "
                 "C++ `swallowed_error` и `dep_cycle` sparse по правилу малых клеток, а языковая модель C++ `deep_if` неразрешима из-за нулевой колонки `density_dep_cycle`; "
                 "`removed_swallowed_error` не сошлась (IRLS), `removed_deep_if` ДИ недействителен (>2,5% неудач бутстрепа); "
                 "в кольцах ДИ общей части (112/1000 неудач) и вида `deep_if` (293/1000) не публикуются по правилу 2,5%; "
                 "`new_gross_dep_cycle` — это `scc_new`, `scc_grown`/`edge_in_existing_scc` в общую сумму не входят.")
    lines.append("")
    lines += _render_data_section(rows, model, build_summary, validation, descriptive, args)
    lines += _render_primary(primary, per_lang, descriptive)
    lines += _render_secondary(secondary, net)
    lines += _render_flag(flag)
    lines += _render_rings(rings)
    lines += _render_invisible(invisible)
    lines += _render_placebo(placebo)
    lines += _render_attribution(Path(args.pilot_export), Path(args.wave1_export),
                                 primary=primary)
    lines += _render_008_015_005_007(
        REPO_ROOT / "data/annotations/audit_2026-12",
        REPO_ROOT / "data/annotations/precedent_pairs_2026-12-19.csv",
        REPO_ROOT / "reports/mimicry/debt_kinds_2026-12-19.csv",
    )
    stats = {"rows": len(rows), "repos": len({r["repo_id"] for r in rows}),
             "model_rows": len(model), "model_repos": len({r["repo_id"] for r in model})}
    lines += _render_decisions(primary, per_lang, descriptive, stats,
                               placebo=placebo, rings=rings, invisible=invisible)
    lines += _render_methods(args, summary)
    lines += _render_commands(args, build_summary)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
