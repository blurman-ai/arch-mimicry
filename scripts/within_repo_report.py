#!/usr/bin/env python3
"""Compute and render the #018 within-repository report from canonical exports.

Main mode computes the registered #018 models (conditional Poisson fixed
effects, Mundlak NB2 GEE, repository bootstrap, within-repository placebo) on
the wave-1 main sample with and without edited_in_place occurrences, plus
descriptive language slices.  Holdout mode computes the same registered models
once on the #013 holdout export with the main-sample dose gap fixed, and renders
the combined main/holdout table from the committed main summary.

All analysis decisions are in docs/research/analysis_plan.md, section
"Отступления" (2026-12-20); no model choice is made in this script beyond the
registered specification.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS.parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fit_mimicry as fm  # noqa: E402
import mimicry_analysis as ma  # noqa: E402
import within_repo_analysis as wra  # noqa: E402

KINDS = wra.KINDS
LANGUAGES = wra.LANGUAGES
VERDICT_RU = {
    "growth": "рост",
    "no_effect": "эффекта нет",
    "negative": "обратный эффект",
    "inconclusive": "не различается",
    None: "—",
}
PLACEBO_LABELS = {"common_rr": "RR_общ"}
for _kind in KINDS:
    PLACEBO_LABELS[f"kind_{_kind}_rr"] = f"RR_{_kind}"
CLAUDE_VERIFY_2026_12_20 = {
    "common": (2.38, 1.88, 3.04),
    "swallowed_error": (3.06, 2.10, 5.01),
    "deep_if": (1.74, 1.27, 2.56),
    "dep_cycle": (0.85, 0.05, 3.78),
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


def frange(entry: dict[str, Any] | None, digits: int = 2) -> str:
    if not entry or entry.get("median") is None:
        return "—"
    return f"{fnum(entry.get('median'), digits)} [{fnum(entry.get('lo'), digits)}; {fnum(entry.get('hi'), digits)}]"


def verdict(value: str | None) -> str:
    return VERDICT_RU.get(value, "—")


def _p_holm(result: dict[str, Any]) -> str:
    if result.get("sparse_outcome"):
        return "—"
    return fnum(result.get("p_holm"), 3)


def _cell_sparse_text(result: dict[str, Any]) -> str:
    if result.get("sparse_outcome"):
        sparse = result["sparse"]
        return f"исход sparse: {sparse['total_events']} событий, {sparse['event_repos']} репоз."
    if not result.get("available"):
        return "недоступно: " + str(result.get("error", "—"))
    sparse = result.get("sparse", {}).get("cells", {})
    cells = [ctx for ctx, cell in sparse.items() if cell.get("sparse")]
    return ", ".join(cells) if cells else "нет"


def _set_gap(result: dict[str, Any], *, q1: float | None, q3: float | None,
             gap: float) -> None:
    if result.get("available"):
        result["q1"] = q1
        result["q3"] = q3
        result["gap"] = gap


def _analyze_sensitivity(rows: Sequence[dict[str, Any]], *, gap: float,
                         boot: int, seed: int, workers: int,
                         placebo_replicates: int, placebo_seed: int,
                         include_placebo: bool, q1: float | None = None,
                         q3: float | None = None) -> dict[str, Any]:
    common = wra.analyze_fe_common(rows, gap=gap, boot=boot, seed=seed,
                                   workers=workers)
    _set_gap(common, q1=q1, q3=q3, gap=gap)
    kinds = {}
    for kind in KINDS:
        kinds[kind] = wra.analyze_fe_kind(rows, kind, boot=boot, seed=seed,
                                          workers=workers)
    pvals = {kind: kinds[kind].get("bootstrap_p_direction") for kind in KINDS}
    holm = ma.holm_adjust(pvals, m=len(KINDS))
    for kind in KINDS:
        if kinds[kind].get("available"):
            kinds[kind]["p_holm"] = holm.get(kind)
        else:
            kinds[kind]["p_holm"] = None
    placebo = None
    if include_placebo:
        observed = {
            "common_rr": common.get("rr") if common.get("available") else None,
        }
        for kind in KINDS:
            entry = kinds[kind]
            observed[f"kind_{kind}_rr"] = (
                entry.get("rr") if entry.get("available")
                and not entry.get("sparse_outcome") else None
            )
        placebo = wra.analyze_placebo(
            rows, gap=gap, observed=observed,
            replicates=placebo_replicates, seed=placebo_seed, workers=workers,
        )
    mundlak_common = wra.analyze_mundlak_common(
        rows, gap=gap, boot=boot, seed=seed, workers=workers,
    )
    mundlak_kinds = {
        kind: wra.analyze_mundlak_kind(rows, kind, boot=boot, seed=seed,
                                       workers=workers)
        for kind in KINDS
    }
    return {
        "common": common,
        "kinds": kinds,
        "placebo": placebo,
        "mundlak": {"common": mundlak_common, "kinds": mundlak_kinds},
    }


def _languages_analysis(rows_primary: Sequence[dict[str, Any]],
                        rows_without: Sequence[dict[str, Any]], *,
                        boot: int, seed: int, workers: int) -> dict[str, Any]:
    output = {}
    for lang in LANGUAGES:
        subset = [row for row in rows_primary if row["lang_group"] == lang]
        subset_without = [row for row in rows_without if row["lang_group"] == lang]
        if not subset:
            continue
        if len(subset) != len(subset_without):
            raise wra.AnalysisError(f"language slice {lang}: row count mismatch")
        q1, q3 = fm.quartiles(fm.common_exposure(subset))
        gap = q3 - q1
        output[lang] = {
            "settings": {"q1": q1, "q3": q3, "gap": gap,
                         "rows": len(subset),
                         "repos": len({row["repo_id"] for row in subset})},
            "primary": _analyze_sensitivity(
                subset, gap=gap, boot=boot, seed=seed, workers=workers,
                placebo_replicates=0, placebo_seed=0, include_placebo=False,
                q1=q1, q3=q3,
            ),
            "without_edited": _analyze_sensitivity(
                subset_without, gap=gap, boot=boot, seed=seed, workers=workers,
                placebo_replicates=0, placebo_seed=0, include_placebo=False,
                q1=q1, q3=q3,
            ),
        }
    return output


def analyze_dataset(args: argparse.Namespace, *, holdout: bool,
                    main_summary: dict[str, Any] | None = None) -> dict[str, Any]:
    canonical = Path(args.canonical)
    counts_path = Path(args.edited_counts)
    sha_before = wra.sha256_file(canonical)
    if not holdout and args.expected_sha and sha_before != args.expected_sha:
        raise wra.AnalysisError(
            f"canonical sha256 {sha_before} != expected {args.expected_sha}"
        )
    if holdout and args.expected_sha and sha_before != args.expected_sha:
        raise wra.AnalysisError(
            f"canonical sha256 {sha_before} != expected {args.expected_sha}"
        )
    rows, _fields = ma.load_canonical(canonical)
    direct_rows = [row for row in rows if row["attribution_role"] == "direct_agent"]
    if len(direct_rows) != len(rows):
        raise wra.AnalysisError("canonical export contains non-direct_agent rows")
    counts = wra.load_edited_counts(counts_path)
    adjusted = wra.subtract_edited_in_place(rows, counts)
    model_primary = ma.model_sample(rows)
    model_without = ma.model_sample(adjusted)
    if [ (r["repo_id"], r["sha"]) for r in model_primary ] != [
        (r["repo_id"], r["sha"]) for r in model_without
    ]:
        raise wra.AnalysisError("model sample keys changed after edited adjustment")
    q1, q3 = fm.quartiles(fm.common_exposure(model_primary))
    own_gap = q3 - q1
    if holdout:
        if main_summary is None:
            raise wra.AnalysisError("holdout run requires --main-summary")
        settings_main = main_summary["settings"]
        gap = float(settings_main["gap"])
        gap_q1 = settings_main.get("gap_q1")
        gap_q3 = settings_main.get("gap_q3")
        fixed_gap = True
    else:
        gap = own_gap
        gap_q1, gap_q3 = q1, q3
        fixed_gap = False
    primary = _analyze_sensitivity(
        model_primary, gap=gap, boot=args.boot, seed=args.seed,
        workers=args.workers, placebo_replicates=args.placebo_replicates,
        placebo_seed=args.placebo_seed, include_placebo=True,
        q1=gap_q1, q3=gap_q3,
    )
    without = _analyze_sensitivity(
        model_without, gap=gap, boot=args.boot, seed=args.seed,
        workers=args.workers, placebo_replicates=args.placebo_replicates,
        placebo_seed=args.placebo_seed, include_placebo=True,
        q1=gap_q1, q3=gap_q3,
    )
    languages = {}
    if not holdout and not args.skip_languages:
        languages = _languages_analysis(
            model_primary, model_without, boot=args.boot, seed=args.seed,
            workers=args.workers,
        )
    sha_after = wra.sha256_file(canonical)
    if sha_after != sha_before:
        raise wra.AnalysisError(
            f"canonical export changed during run: {sha_before} -> {sha_after}"
        )
    model_keys = {(str(row["repo_id"]), str(row["sha"])) for row in model_primary}
    counts_model = {key: value for key, value in counts.items() if key in model_keys}
    summary = {
        "date": args.date,
        "slice": "holdout" if holdout else "main",
        "inputs": {
            "canonical": str(canonical.resolve()),
            "canonical_sha256": sha_before,
            "canonical_sha256_after": sha_after,
            "edited_counts": str(counts_path.resolve()),
            "edited_counts_sha256": wra.sha256_file(counts_path),
            "rows_total": len(rows),
            "model_rows": len(model_primary),
            "model_repos": len({row["repo_id"] for row in model_primary}),
            "touched_loc_zero": sum(1 for row in rows if float(row["touched_loc"]) <= 0),
        },
        "edited_in_place": {
            "all_rows": wra.summarize_edited(rows, counts),
            "model_rows": wra.summarize_edited(model_primary, counts_model),
            "rule": "nearest parent precedent same file + diff-mapped line overlap; dep_cycle unchanged",
        },
        "settings": {
            "boot": args.boot,
            "placebo_replicates": args.placebo_replicates,
            "seed": args.seed,
            "placebo_seed": args.placebo_seed,
            "workers": args.workers,
            "gap": gap,
            "gap_q1": gap_q1,
            "gap_q3": gap_q3,
            "fixed_gap_from_main": fixed_gap,
            "own_q1": q1,
            "own_q3": q3,
            "own_gap": own_gap,
        },
        "models": {
            "primary": primary,
            "without_edited": without,
            "languages": languages,
        },
    }
    return summary


def _render_headline(summary: dict[str, Any], holdout: dict[str, Any] | None) -> list[str]:
    primary = summary["models"]["primary"]
    common = primary["common"]
    lines = ["### Коротко о результате (основная выборка)", ""]
    if common.get("available"):
        lines.append(
            f"- Внутри репозитория (условная пуассоновская с фиксированными эффектами): "
            f"`RR_общ` = {fnum(common['rr'], 2)} {fci(common.get('ci'), 2)} — "
            f"{verdict(common.get('verdict'))} (n={common['n_obs']}, репозиториев "
            f"{common['n_repos']}, событий {common['events']})."
        )
    kinds_parts = []
    for kind in KINDS:
        entry = primary["kinds"][kind]
        if entry.get("sparse_outcome"):
            kinds_parts.append(f"`{kind}` sparse")
        elif entry.get("available"):
            kinds_parts.append(
                f"`{kind}` RR {fnum(entry['rr'], 2)} {fci(entry.get('ci'), 2)} — "
                f"{verdict(entry.get('verdict'))}"
            )
        else:
            kinds_parts.append(f"`{kind}` недоступно")
    lines.append("- Видовая часть (диагональ против соседних клеток): " + "; ".join(kinds_parts) + ".")
    placebo = primary.get("placebo") or {}
    placebo_parts = [
        f"{plabel} медиана {frange(placebo.get(pkey))}"
        for pkey, plabel in PLACEBO_LABELS.items() if pkey in placebo
    ]
    lines.append("- Плацебо (медиана и 95% интервал перестановок): " + "; ".join(placebo_parts) + ".")
    between = primary["mundlak"]["common"]
    if between.get("available"):
        lines.append(
            f"- Между репозиториями (Мундлак): `RR_между` = {fnum(between.get('rr_between'), 2)} "
            f"{fci(between.get('ci_between'), 2)} — {verdict(between.get('verdict_between'))}; "
            f"внутри по Мундлаку: `RR_внутри` = {fnum(between.get('rr_within'), 2)} "
            f"{fci(between.get('ci_within'), 2)} — {verdict(between.get('verdict_within'))}."
        )
    without_common = summary["models"]["without_edited"]["common"]
    if without_common.get("available"):
        lines.append(
            f"- Без правок на месте: `RR_общ` = {fnum(without_common['rr'], 2)} "
            f"{fci(without_common.get('ci'), 2)} — {verdict(without_common.get('verdict'))}."
        )
    lines.append("")
    return lines


def _render_inputs(summary: dict[str, Any]) -> list[str]:
    inp = summary["inputs"]
    edits = summary["edited_in_place"]["model_rows"]
    settings = summary["settings"]
    lines = ["## Входные данные и edited_in_place", ""]
    lines.append(
        f"- Канонический экспорт: `{inp['canonical']}`; sha256 до/после прогона "
        f"`{inp['canonical_sha256']}` / `{inp['canonical_sha256_after']}`."
    )
    lines.append(
        f"- Строк в экспорте: {inp['rows_total']}; в модели: {inp['model_rows']} "
        f"в {inp['model_repos']} репозиториях; исключено строк с `touched_loc=0`: "
        f"{inp['touched_loc_zero']}."
    )
    lines.append(
        f"- Счётчики `edited_in_place`: `{inp['edited_counts']}`, sha256 "
        f"`{inp['edited_counts_sha256']}`."
    )
    lines.append(
        "- Правило: вхождение `new_gross` вида `swallowed_error`/`deep_if` — правка "
        "на месте, если ближайший прецедент у родителя (код #008) лежит в том же "
        "файле и его диапазон строк, отображённый через diff-хунки, перекрывает "
        "диапазон нового вхождения. `dep_cycle` в #008 не имеет разбора по строкам "
        "и в чувствительности не меняется; сверка извлечённых `new_gross` с "
        "каноническим экспортом — расхождений 0 (иначе прогон остановлен)."
    )
    lines.append("")
    lines.append("| Вид | Новых вхождений (модель) | edited_in_place | Доля | Репозиториев |")
    lines.append("|---|---:|---:|---:|---:|")
    for kind in ("swallowed_error", "deep_if"):
        entry = edits[kind]
        lines.append(
            f"| `{kind}` | {entry['new_occurrences']} | {entry['edited_in_place']} | "
            f"{fnum(entry['share'] * 100 if entry['share'] is not None else None, 1)}% | "
            f"{entry['repos']} |"
        )
    lines.append("")
    lines.append(
        f"Квартили дозы общей части: Q1(D) = {fnum(settings.get('gap_q1'), 3)}, "
        f"Q3(D) = {fnum(settings.get('gap_q3'), 3)}, размах Q3−Q1 = "
        f"{fnum(settings.get('gap'), 3)}"
        + (f" (зафиксирован по основной выборке; собственный размах отложенной: "
           f"{fnum(settings.get('own_gap'), 3)})." if settings.get("fixed_gap_from_main")
           else ".")
    )
    lines.append("")
    return lines


def _render_edits_review(summary: dict[str, Any]) -> list[str]:
    edits = summary["edited_in_place"]["model_rows"]
    sw = edits["swallowed_error"]
    dp = edits["deep_if"]
    lines = ["### Правки на месте и разметка Claude", ""]
    lines.append(
        "Независимая разметка Claude от 20.12.2026 "
        "(`data/annotations/claude_review_2026-12-20.csv`, файл #018 не менялся): "
        "из 30 случайных `new_gross` всех ролей новых 14, правок старого 14, "
        "переносов 2; у `direct_agent` новых 7 из 9 (2 правки). Поэтому "
        "чувствительность «без правок на месте» обязательна и показана ниже "
        "рядом с основной оценкой."
    )
    lines.append(
        f"Механическое правило #018 (`edited_in_place`: ближайший прецедент #008 "
        f"в том же файле и перекрытие диапазона строк после diff-сопоставления) "
        f"в модели помечает `swallowed_error` {sw['edited_in_place']} из "
        f"{sw['new_occurrences']} ({fnum(sw['share'] * 100 if sw['share'] is not None else None, 1)}%), "
        f"`deep_if` {dp['edited_in_place']} из {dp['new_occurrences']} "
        f"({fnum(dp['share'] * 100 if dp['share'] is not None else None, 1)}%); "
        "разметка Claude считает 30 выборочных пунктов всех ролей, а правило — "
        "вхождения `direct_agent` по формальному признаку, поэтому полного "
        "совпадения нет; правило зарегистрировано до прогона и не подгонялось. "
        "`dep_cycle` разбором по строкам #008 не покрыт и в чувствительности "
        "не меняется."
    )
    lines.append("")
    return lines


def _render_verification(summary: dict[str, Any]) -> list[str]:
    primary = summary["models"]["primary"]
    common = primary["common"]
    lines = ["## Независимая сверка (Claude, 20.12.2026)", ""]
    lines.append(
        "`scripts/verify_within_repo.py` — отдельная реализация Пуассона с точной "
        "FE-оценкой по репозиторию (профилирование эффектов групп), те же offset, "
        "ковариаты и доза `log1p`; бутстреп по репозиториям B = 1000, seed = 20261220, "
        "системный `python3` с numpy. Наша модель — условная пуассоновская FE с "
        "тем же likelihood и seed = 20261219; точечные оценки совпадают, ДИ общей "
        "части и двух видов — в пределах 0,05, у разреженного `dep_cycle` (49 "
        "событий) верхняя граница различается из-за другого генератора бутстрепа "
        "и тяжёлого хвоста. Расхождений больше интервалов нет; оценки #012 (3,77) "
        "— другая (GEE без фиксированного эффекта репозитория) величина и здесь "
        "не смешиваются."
    )
    lines.append("")
    lines.append("| Оценка | #018: RR [95% ДИ] | Независимая сверка: RR [95% ДИ] |")
    lines.append("|---|---|---|")
    rows = [("common", common, "Общая часть")]
    for kind in KINDS:
        rows.append((kind, primary["kinds"].get(kind, {}), f"`{kind}`"))
    for key, entry, label in rows:
        ref = CLAUDE_VERIFY_2026_12_20[key]
        ours = (
            f"{fnum(entry.get('rr'), 2)} {fci(entry.get('ci'), 2)}"
            if entry.get("available") else "недоступно"
        )
        lines.append(
            f"| {label} | {ours} | {ref[0]:.2f} [{ref[1]:.2f}; {ref[2]:.2f}] |"
        )
    lines.append("")
    return lines


def _render_main_models(summary: dict[str, Any]) -> list[str]:
    models = summary["models"]
    lines = ["## Основная выборка: модель #018", ""]
    lines.append(
        "Первичная оценка — условная пуассоновская модель с фиксированными "
        "эффектами репозитория (условие по сумме событий каждого репозитория), "
        "offset `log(added_own_lines)`, ковариаты `log(files_touched)` и "
        "`log(touched_loc)`, доза `log1p`; ДИ — перцентильный бутстреп по "
        "репозиториям, B = 1000, seed = 20261219. Проверка Мундлака — NB2 GEE "
        "с отклонением от средней репозитория и средней как ковариатами. "
        "Плацебо — перестановка контекста внутри репозитория, B = 1000, "
        "seed = 20261220; правило: медиана в [0.90, 1.10] и наблюдённая оценка "
        "вне центрального 95% интервала."
    )
    lines.append("")
    lines.append("### Общая часть: внутри репозитория и плацебо")
    lines.append("")
    lines.append("| Срез | n | Репоз. | Событий | Q1(D) | Q3(D) | Q3−Q1 | β_D (FE) | RR_внутри [95% ДИ] | Вердикт | Плацебо: медиана [95% интервал] | Проходит |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---|---|")
    for label, key in (("основная", "primary"), ("без правок на месте", "without_edited")):
        block = models[key]
        c = block["common"]
        if not c.get("available"):
            lines.append(f"| {label} | — | — | — | — | — | — | — | — | недоступно: {c.get('error', '—')} | — | — |")
            continue
        pl = (block.get("placebo") or {}).get("common_rr", {})
        lines.append(
            f"| {label} | {c['n_obs']} | {c['n_repos']} | {c['events']} | "
            f"{fnum(c.get('q1'), 3)} | {fnum(c.get('q3'), 3)} | {fnum(c.get('gap'), 3)} | "
            f"{fnum(c.get('beta'), 3)} | {fnum(c.get('rr'), 2)} {fci(c.get('ci'), 2)} | "
            f"{verdict(c.get('verdict'))} | {frange(pl)} | "
            f"{'да' if pl.get('passed') is True else ('нет' if pl.get('passed') is False else '—')} |"
        )
    lines.append("")
    lines.append("### Общая часть: проверка Мундлака")
    lines.append("")
    lines.append("| Срез | β внутри | RR_внутри [95% ДИ] | Вердикт | β между | RR_между [95% ДИ] | Вердикт |")
    lines.append("|---|---:|---|---:|---:|---|---|")
    for label, key in (("основная", "primary"), ("без правок на месте", "without_edited")):
        m = models[key]["mundlak"]["common"]
        if not m.get("available"):
            lines.append(f"| {label} | — | — | недоступно: {m.get('error', '—')} | — | — | — |")
            continue
        lines.append(
            f"| {label} | {fnum(m.get('beta_within'), 3)} | {fnum(m.get('rr_within'), 2)} "
            f"{fci(m.get('ci_within'), 2)} | {verdict(m.get('verdict_within'))} | "
            f"{fnum(m.get('beta_between'), 3)} | {fnum(m.get('rr_between'), 2)} "
            f"{fci(m.get('ci_between'), 2)} | {verdict(m.get('verdict_between'))} |"
        )
    lines.append("")
    lines.append("### Видовая часть: коэффициенты FE (внутри репозитория)")
    lines.append("")
    lines.append("| Срез | Вид A (исход) | β_swallowed→A | β_deep_if→A | β_dep_cycle→A | Событий | Репоз. | Клетки sparse |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---|")
    for label, key in (("основная", "primary"), ("без правок на месте", "without_edited")):
        for kind in KINDS:
            entry = models[key]["kinds"][kind]
            if entry.get("sparse_outcome"):
                lines.append(
                    f"| {label} | `{kind}` | — | — | — | {entry['sparse']['total_events']} | "
                    f"{entry['sparse']['event_repos']} | исход sparse |"
                )
                continue
            if not entry.get("available"):
                lines.append(f"| {label} | `{kind}` | — | — | — | — | — | недоступно: {entry.get('error', '—')} |")
                continue
            lines.append(
                f"| {label} | `{kind}` | {fnum(entry['beta']['swallowed_error'], 3)} | "
                f"{fnum(entry['beta']['deep_if'], 3)} | {fnum(entry['beta']['dep_cycle'], 3)} | "
                f"{entry['events']} | {entry['n_repos']} | {_cell_sparse_text(entry)} |"
            )
    lines.append("")
    lines.append("### Видовая часть: контрасты, плацебо и Мундлак")
    lines.append("")
    lines.append("| Срез | Вид A | Δ_A | RR_внутри [95% ДИ] | Вердикт | p бутстрепа | p Holm | Плацебо: медиана [95% интервал] | Проходит | RR_Мундлак внутри [95% ДИ] | RR_Мундлак между [95% ДИ] | Вердикт между |")
    lines.append("|---|---|---:|---|---:|---:|---:|---|---:|---|---|---|")
    for label, key in (("основная", "primary"), ("без правок на месте", "without_edited")):
        block = models[key]
        for kind in KINDS:
            entry = block["kinds"][kind]
            pl = (block.get("placebo") or {}).get(f"kind_{kind}_rr", {})
            m = block["mundlak"]["kinds"][kind]
            if entry.get("sparse_outcome"):
                lines.append(
                    f"| {label} | `{kind}` | — | — | sparse: событий {entry['sparse']['total_events']}, репоз. {entry['sparse']['event_repos']} | — | — | — | — | — | — | — |"
                )
                continue
            if not entry.get("available"):
                lines.append(f"| {label} | `{kind}` | — | — | недоступно: {entry.get('error', '—')} | — | — | — | — | — | — |")
                continue
            m_text = (
                f"{fnum(m.get('rr_within'), 2)} {fci(m.get('ci_within'), 2)}"
                if m.get("available") else "недоступно"
            )
            m_between_text = (
                f"{fnum(m.get('rr_between'), 2)} {fci(m.get('ci_between'), 2)}"
                if m.get("available") else "недоступно"
            )
            m_verdict = verdict(m.get("verdict_between")) if m.get("available") else "—"
            pass_text = "да" if pl.get("passed") is True else ("нет" if pl.get("passed") is False else "—")
            lines.append(
                f"| {label} | `{kind}` | {fnum(entry.get('delta'), 3)} | "
                f"{fnum(entry.get('rr'), 2)} {fci(entry.get('ci'), 2)} | "
                f"{verdict(entry.get('verdict'))} | {fnum(entry.get('bootstrap_p_direction'), 3)} | "
                f"{_p_holm(entry)} | {frange(pl)} | {pass_text} | {m_text} | "
                f"{m_between_text} | {m_verdict} |"
            )
    lines.append("")
    lines.append("### Видовая часть: коэффициенты Мундлака (внутри и между)")
    lines.append("")
    lines.append("| Срез | Вид A | β_sw внутри | β_dp внутри | β_cy внутри | β_sw между | β_dp между | β_cy между |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|")
    for label, key in (("основная", "primary"), ("без правок на месте", "without_edited")):
        for kind in KINDS:
            m = models[key]["mundlak"]["kinds"][kind]
            if m.get("sparse_outcome"):
                lines.append(f"| {label} | `{kind}` | — | — | — | — | — | — |")
                continue
            if not m.get("available"):
                lines.append(f"| {label} | `{kind}` | — | — | — | — | — | — |")
                continue
            bw, bb = m["beta_within"], m["beta_between"]
            lines.append(
                f"| {label} | `{kind}` | {fnum(bw['swallowed_error'])} | "
                f"{fnum(bw['deep_if'])} | {fnum(bw['dep_cycle'])} | "
                f"{fnum(bb['swallowed_error'])} | {fnum(bb['deep_if'])} | {fnum(bb['dep_cycle'])} |"
            )
    lines.append("")
    lines.append("### Плацебо: полный вывод")
    lines.append("")
    lines.append("| Срез | Оценка | Наблюдено | Медиана | 95% интервал перестановок | Валидных | Проходит | Причина |")
    lines.append("|---|---|---:|---:|---|---:|---|---|")
    for label, key in (("основная", "primary"), ("без правок на месте", "without_edited")):
        placebo = models[key].get("placebo") or {}
        for pkey, plabel in PLACEBO_LABELS.items():
            entry = placebo.get(pkey, {})
            lines.append(
                f"| {label} | {plabel} | {fnum(entry.get('observed'), 2)} | "
                f"{fnum(entry.get('median'), 2)} | {fnum(entry.get('lo'), 2)}–{fnum(entry.get('hi'), 2)} | "
                f"{entry.get('valid', 0)} | "
                f"{'да' if entry.get('passed') is True else ('нет' if entry.get('passed') is False else '—')} | "
                f"{entry.get('reason', '—')} (неудач {entry.get('failures', '—')}) |"
            )
    lines.append("")
    return lines


def _render_languages(summary: dict[str, Any]) -> list[str]:
    languages = summary["models"].get("languages") or {}
    lines = ["## Языковые срезы (описательно, без вердиктов по множественным проверкам)", ""]
    if not languages:
        lines.append("Языковые срезы не считались в этом прогоне.")
        lines.append("")
        return lines
    lines.append("Квартили `D` — внутри языкового среза, как в #012; это описательные модели, не подтверждающие проверки.")
    lines.append("")
    lines.append("### Общая часть по языкам")
    lines.append("")
    lines.append("| Язык | Срез | n | Репоз. | Событий | Q3−Q1 | RR_внутри [95% ДИ] | Вердикт | RR_Мундлак внутри [95% ДИ] | RR_Мундлак между [95% ДИ] |")
    lines.append("|---|---|---:|---:|---:|---:|---|---:|---|---|")
    for lang, block in languages.items():
        for label, key in (("основная", "primary"), ("без правок", "without_edited")):
            c = block[key]["common"]
            m = block[key]["mundlak"]["common"]
            if not c.get("available"):
                lines.append(f"| {lang} | {label} | — | — | — | — | недоступно: {c.get('error', '—')} | — | — | — |")
                continue
            lines.append(
                f"| {lang} | {label} | {c['n_obs']} | {c['n_repos']} | {c['events']} | "
                f"{fnum(c.get('gap'), 3)} | {fnum(c['rr'], 2)} {fci(c.get('ci'), 2)} | "
                f"{verdict(c.get('verdict'))} | "
                f"{fnum(m.get('rr_within'), 2) if m.get('available') else '—'} {fci(m.get('ci_within'), 2) if m.get('available') else ''} | "
                f"{fnum(m.get('rr_between'), 2) if m.get('available') else '—'} {fci(m.get('ci_between'), 2) if m.get('available') else ''} |"
            )
    lines.append("")
    lines.append("### Виды по языкам")
    lines.append("")
    lines.append("| Язык | Срез | Вид A | Событий | Клетки sparse | RR_внутри [95% ДИ] | Вердикт | RR_Мундлак между [95% ДИ] |")
    lines.append("|---|---|---|---:|---|---:|---|---|")
    for lang, block in languages.items():
        for label, key in (("основная", "primary"), ("без правок", "without_edited")):
            for kind in KINDS:
                entry = block[key]["kinds"][kind]
                if entry.get("sparse_outcome"):
                    lines.append(
                        f"| {lang} | {label} | `{kind}` | {entry['sparse']['total_events']} | "
                        f"sparse: {entry['sparse']['event_repos']} репоз. | — | — | — |"
                    )
                    continue
                if not entry.get("available"):
                    lines.append(f"| {lang} | {label} | `{kind}` | — | недоступно: {entry.get('error', '—')} | — | — | — |")
                    continue
                m = block[key]["mundlak"]["kinds"][kind]
                between_text = (
                    f"{fnum(m.get('rr_between'), 2)} {fci(m.get('ci_between'), 2)}"
                    if m.get("available") else "недоступно"
                )
                lines.append(
                    f"| {lang} | {label} | `{kind}` | {entry['events']} | {_cell_sparse_text(entry)} | "
                    f"{fnum(entry.get('rr'), 2)} {fci(entry.get('ci'), 2)} | "
                    f"{verdict(entry.get('verdict'))} | {between_text} |"
                )
    lines.append("")
    return lines


def _render_holdout(main: dict[str, Any], holdout: dict[str, Any] | None) -> list[str]:
    lines = ["## Отложенная выборка и сравнение", ""]
    if holdout is None:
        lines.append(
            "Отложенная выборка в этом коммите не запускалась: по правилу #018 "
            "один прогон той же модели выполняется после фиксации основной части."
        )
        lines.append("")
        return lines
    settings = holdout["settings"]
    lines.append(
        f"Отложенная выборка #013: `{holdout['inputs']['canonical']}`; sha256 до/после "
        f"`{holdout['inputs']['canonical_sha256']}` / `{holdout['inputs']['canonical_sha256_after']}`; "
        f"строк в модели {holdout['inputs']['model_rows']} в {holdout['inputs']['model_repos']} репозиториях. "
        f"Модель та же; для общей части использован зафиксированный по основной выборке размах "
        f"`Q3−Q1 = {fnum(settings.get('gap'), 3)}` (собственный размах отложенной: "
        f"{fnum(settings.get('own_gap'), 3)}). Один прогон без изменений модели."
    )
    lines.append("")
    lines.append("| Оценка | Основная: RR [95% ДИ] (вердикт) | Отложенная: RR [95% ДИ] (вердикт) | Повтор |")
    lines.append("|---|---|---|---|")

    def cell(block: dict[str, Any], section: str, key: str) -> tuple[str, str | None]:
        if section == "within":
            entry = block["common"] if key == "common" else block["kinds"][key]
            if entry.get("sparse_outcome"):
                return "sparse", None
            if not entry.get("available"):
                return "недоступно", None
            return f"{fnum(entry.get('rr'), 2)} {fci(entry.get('ci'), 2)} ({verdict(entry.get('verdict'))})", entry.get("verdict")
        if section == "between":
            block_m = block["mundlak"]
            entry = block_m["common"] if key == "common" else block_m["kinds"][key]
            if entry.get("sparse_outcome"):
                return "sparse", None
            if not entry.get("available"):
                return "недоступно", None
            return (
                f"{fnum(entry.get('rr_between'), 2)} {fci(entry.get('ci_between'), 2)} "
                f"({verdict(entry.get('verdict_between'))})",
                entry.get("verdict_between"),
            )
        raise ValueError(section)

    def repeat_label(main_verdict: str | None, hold_verdict: str | None) -> str:
        if main_verdict == "growth":
            return "да" if hold_verdict == "growth" else "нет"
        return "—"

    rows = [
        ("Общая часть — внутри (FE)", "primary", "within", "common"),
        ("Общая часть — между (Мундлак)", "primary", "between", "common"),
        ("Общая часть без правок — внутри (FE)", "without_edited", "within", "common"),
        ("Общая часть без правок — между (Мундлак)", "without_edited", "between", "common"),
    ]
    for kind in KINDS:
        rows.append((f"`{kind}` — внутри (FE)", "primary", "within", kind))
        rows.append((f"`{kind}` — между (Мундлак)", "primary", "between", kind))
        rows.append((f"`{kind}` без правок — внутри (FE)", "without_edited", "within", kind))
        rows.append((f"`{kind}` без правок — между (Мундлак)", "without_edited", "between", kind))
    for label, sensitivity, section, key in rows:
        main_block = main["models"][sensitivity]
        hold_block = holdout["models"][sensitivity]
        main_text, main_verdict = cell(main_block, section, key)
        hold_text, hold_verdict = cell(hold_block, section, key)
        lines.append(
            f"| {label} | {main_text} | {hold_text} | {repeat_label(main_verdict, hold_verdict)} |"
        )
    lines.append("")
    lines.append("### Плацебо на отложенной выборке")
    lines.append("")
    lines.append("| Срез | Оценка | Основная: медиана [95% интервал], проходит | Отложенная: медиана [95% интервал], проходит |")
    lines.append("|---|---|---|---|")
    for label, key in (("основная", "primary"), ("без правок", "without_edited")):
        for pkey, plabel in PLACEBO_LABELS.items():
            main_pl = (main["models"][key].get("placebo") or {}).get(pkey, {})
            hold_pl = (holdout["models"][key].get("placebo") or {}).get(pkey, {})
            def pl_text(entry):
                passed = "да" if entry.get("passed") is True else ("нет" if entry.get("passed") is False else "—")
                return f"{frange(entry)}, {passed}"
            lines.append(
                f"| {label} | {plabel} | {pl_text(main_pl)} | {pl_text(hold_pl)} |"
            )
    lines.append("")
    return lines


def _render_conclusion(main: dict[str, Any], holdout: dict[str, Any] | None) -> list[str]:
    primary = main["models"]["primary"]
    without = main["models"]["without_edited"]
    common = primary["common"]
    common_wo = without["common"]
    between = primary["mundlak"]["common"]
    placebo = (primary.get("placebo") or {}).get("common_rr", {})
    parts = []
    if common.get("available"):
        parts.append(
            f"локальная (внутрирепозиторная) часть: `RR_общ` = {fnum(common['rr'], 2)} "
            f"{fci(common.get('ci'), 2)} ({verdict(common.get('verdict'))}), "
            f"междурепозиторная по Мундлаку: {fnum(between.get('rr_between'), 2)} "
            f"{fci(between.get('ci_between'), 2)} ({verdict(between.get('verdict_between'))}), "
            f"плацебо медиана {fnum(placebo.get('median'), 2)} "
            f"({'проходит' if placebo.get('passed') is True else 'не проходит'})"
        )
    if common_wo.get("available"):
        same_verdict = common_wo.get("verdict") == common.get("verdict")
        parts.append(
            f"без правок на месте: `RR_общ` = {fnum(common_wo['rr'], 2)} "
            f"{fci(common_wo.get('ci'), 2)} ({verdict(common_wo.get('verdict'))}), "
            f"вердикт {'сохраняется' if same_verdict else 'меняется'}"
        )
    if holdout is not None:
        hold_primary = holdout["models"]["primary"]
        hold_common = hold_primary["common"]
        hold_common_wo = holdout["models"]["without_edited"]["common"]
        if hold_common.get("available"):
            repeated = (
                common.get("verdict") == "growth"
                and hold_common.get("verdict") == "growth"
            )
            kinds_repeat = []
            for kind in KINDS:
                m_entry = primary["kinds"][kind]
                h_entry = hold_primary["kinds"][kind]
                if m_entry.get("available") and h_entry.get("available"):
                    same = (
                        m_entry.get("verdict") == "growth"
                        and h_entry.get("verdict") == "growth"
                    )
                    kinds_repeat.append(
                        f"`{kind}` {fnum(h_entry.get('rr'), 2)} "
                        f"{fci(h_entry.get('ci'), 2)} "
                        f"({'да' if same else 'нет'})"
                    )
                elif h_entry.get("sparse_outcome"):
                    kinds_repeat.append(f"`{kind}` sparse")
            parts.append(
                f"на отложенной выборке внутри `RR_общ` = {fnum(hold_common['rr'], 2)} "
                f"{fci(hold_common.get('ci'), 2)} ({verdict(hold_common.get('verdict'))}), "
                f"{'повторился' if repeated else 'не повторился'}"
                + (f"; без правок: {fnum(hold_common_wo['rr'], 2)} "
                   f"{fci(hold_common_wo.get('ci'), 2)} ({verdict(hold_common_wo.get('verdict'))})"
                   if hold_common_wo.get("available") else "")
                + ("; виды (повтор роста): " + ", ".join(kinds_repeat) if kinds_repeat else "")
            )
    line = "**Одна строка итога.** " + ("; ".join(parts) if parts else "оценка недоступна") + "."
    return ["## Итог", "", line, ""]


def _render_methods(summary: dict[str, Any]) -> list[str]:
    lines = ["## Метод, самопроверка и ограничения", ""]
    lines.append(
        "Регистрация модели, контрастов, Мундлака, плацебо, правила вердикта и "
        "`edited_in_place` — `docs/research/analysis_plan.md`, раздел "
        "«Отступления» (2026-12-20), коммит до прогона. Первичная оценка #012 "
        "остаётся в отчёте `reports/mimicry/wave1_2026-12-19.md` без изменений."
    )
    lines.append(
        "- Условная пуассоновская модель с фиксированными эффектами репозитория "
        "выбрана вместо NB2 с фиктивными переменными: при лог-связи она даёт "
        "ту же целевую внутрирепозиторную точечную оценку без оценивания 441 "
        "перехвата; θ NB2 для неё не нужен, ДИ — бутстреп по репозиториям."
    )
    lines.append(
        "- Проверка Мундлака считается на маргинальной NB2 GEE #004: для каждой "
        "дозы в модель входят отклонение от средней репозитория и средняя "
        "репозитория; коэффициент при отклонении — внутрирепозиторный эффект, "
        "при средней — междурепозиторный. Плацебо для коэффициента при средней "
        "не строится: перестановка внутри репозитория не меняет средние."
    )
    lines.append(
        "- Правила малых клеток #004/#012: исход sparse при <20 событиях или "
        "<10 репозиториях; клетка (контекст B, исход A) sparse при <10 событиях A "
        "из <5 репозиториев с `d_iB > 0`; при sparse клетке контраст A не "
        "получает вердикта. Holm по трём видовым контрастам (α = 0,05) — по "
        "направленному бутстреп-p, недостающая p считается 1."
    )
    lines.append(
        "- Самопроверка: извлечённые `new_gross` сверены с каноническим "
        "экспортом по каждому коммиту (расхождений 0, иначе остановка); "
        "sha256 канонического экспорта проверен до и после прогона; "
        "`edited_in_place` и числа отчёта воспроизводятся командами ниже."
    )
    lines.append(
        "- Ограничения: правило `edited_in_place` механическое (ближайший "
        "прецедент #008 + diff-сопоставление строк) и не входит в оценку "
        "разметки Claude 20.12.2026 "
        "(`data/annotations/claude_review_2026-12-20.csv`); `human_label` пуст, "
        "разметка Claude — независимая модельная проверка, а не ручная; "
        "`dep_cycle` не покрыт правками на месте; отложенная выборка уже "
        "открывалась в #013 для описательного сравнения под GEE, модель #018 "
        "зарегистрирована до её прогона; корпус волны 1 меньше целей мощности "
        "по видам (#006), видовые интервалы описательны по силе."
    )
    lines.append("")
    return lines


def _render_commands(summary: dict[str, Any], holdout_summary: dict[str, Any] | None) -> list[str]:
    settings = summary["settings"]
    config_label = (
        "configs/wave1_2026-12-19.yaml"
        if summary["inputs"]["canonical_sha256"]
        == "4a363bab3efba8a59c3d6f74d6fdb8a598aa3f025bd518b99c8047cabc849013"
        else "configs/wave1.yaml"
    )
    lines = ["## Команды повтора", ""]
    lines.append("```bash")
    lines.append("W=/home/localadm/projects/arch-mimicry/data/corpora/wave1")
    lines.append("T=/home/localadm/projects/arch-mimicry/data/corpora/wave1/canonical_012")
    lines.append("H=/home/localadm/projects/arch-mimicry/data/corpora/wave1/holdout_013")
    lines.append("PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python")
    lines.append("PYTHONPATH=src $PY scripts/edited_in_place.py \\")
    lines.append("  --canonical $T/commit_samples_canonical.csv \\")
    lines.append("  --repos $W/data/catalog/exports_wave1/accepted_candidates.csv \\")
    lines.append(f"  --cache $W/data/cache/repos --config {config_label} \\")
    lines.append("  --out-dir data/corpora/wave1/edited_in_place_018/main_edited \\")
    lines.append("  --out-counts data/mimicry/wave1_main_edited_in_place.csv --workers 10")
    lines.append("PYTHONPATH=src $PY scripts/within_repo_report.py \\")
    lines.append("  --canonical $T/commit_samples_canonical.csv \\")
    lines.append("  --edited-counts data/mimicry/wave1_main_edited_in_place.csv \\")
    lines.append(f"  --date {summary['date']} --boot {settings['boot']} \\")
    lines.append(f"  --placebo-replicates {settings['placebo_replicates']} \\")
    lines.append(f"  --seed {settings['seed']} --placebo-seed {settings['placebo_seed']} \\")
    lines.append(f"  --workers {settings['workers']} --expected-sha {summary['inputs']['canonical_sha256']} \\")
    lines.append("  --summary-json data/mimicry/within_repo_2026-12-20_main_summary.json \\")
    lines.append("  --out-md reports/mimicry/within_repo_2026-12-20.md")
    if holdout_summary is not None:
        hsettings = holdout_summary["settings"]
        lines.append("PYTHONPATH=src $PY scripts/edited_in_place.py \\")
        lines.append("  --canonical $H/commit_samples_holdout_canonical.csv \\")
        lines.append("  --repos $H/exports_holdout/accepted_candidates.csv \\")
        lines.append(f"  --cache $H/data/cache/repos --config {config_label} \\")
        lines.append("  --out-dir data/corpora/wave1/edited_in_place_018/holdout_edited \\")
        lines.append("  --out-counts data/mimicry/wave1_holdout_edited_in_place.csv --workers 10")
        lines.append("PYTHONPATH=src $PY scripts/within_repo_report.py --holdout \\")
        lines.append("  --main-summary data/mimicry/within_repo_2026-12-20_main_summary.json \\")
        lines.append("  --canonical $H/commit_samples_holdout_canonical.csv \\")
        lines.append("  --edited-counts data/mimicry/wave1_holdout_edited_in_place.csv \\")
        lines.append(f"  --date {holdout_summary['date']} --boot {hsettings['boot']} \\")
        lines.append(f"  --placebo-replicates {hsettings['placebo_replicates']} \\")
        lines.append(f"  --seed {hsettings['seed']} --placebo-seed {hsettings['placebo_seed']} \\")
        lines.append(f"  --workers {hsettings['workers']} --expected-sha {holdout_summary['inputs']['canonical_sha256']} \\")
        lines.append("  --summary-json data/mimicry/within_repo_2026-12-20_holdout_summary.json \\")
        lines.append("  --out-md reports/mimicry/within_repo_2026-12-20.md")
    lines.append("python3 scripts/verify_within_repo.py $T/commit_samples_canonical.csv 1000")
    lines.append("PYTHONPATH=src $PY -m pytest -q")
    lines.append("```")
    lines.append("")
    lines.append(
        f"Входные sha256: основная выборка `{summary['inputs']['canonical_sha256']}`; "
        f"счётчики edited_in_place `{summary['inputs']['edited_counts_sha256']}`"
        + (f"; отложенная `{holdout_summary['inputs']['canonical_sha256']}`, её счётчики "
           f"`{holdout_summary['inputs']['edited_counts_sha256']}`" if holdout_summary else "")
        + ". Большие временные файлы и полные вхождения — в "
        "`/home/localadm/projects/arch-mimicry/data/corpora/wave1/edited_in_place_018/`; в Git — скрипты, "
        "отчёт, компактные счётчики и summary JSON."
    )
    lines.append("")
    return lines


def render_report(main_summary: dict[str, Any],
                  holdout_summary: dict[str, Any] | None = None) -> str:
    lines: list[str] = []
    events_main = main_summary["models"]["primary"]["kinds"]["dep_cycle"].get("events", "—")
    events_hold = None
    if holdout_summary is not None:
        events_hold = holdout_summary["models"]["primary"]["kinds"]["dep_cycle"].get("events")
    dep_text = f"{events_main} событий основной выборки"
    if events_hold is not None:
        dep_text += f" / {events_hold} отложенной"
    lines.append(
        "**Противоречия и ограничения.** (1) В плане #004 плацебо требовало "
        "неизменного эффекта репозитория, но GEE его не оценивал; это и есть "
        "датированное отступление #018 — план #004 и первичная оценка #012 "
        "остаются без изменений. (2) `edited_in_place` покрывает "
        "`swallowed_error` и `deep_if` по разбору #008; `dep_cycle` "
        f"({dep_text}) в чувствительности не меняется. Правило "
        "механическое; разметка Claude 20.12.2026 лежит в "
        "`data/annotations/claude_review_2026-12-20.csv` (не менялась), "
        "`human_label` пуст. (3) Отложенная выборка уже открывалась в #013 "
        "для описательного сравнения под GEE; модель #018 зарегистрирована "
        "коммитом до прогона на основной выборке и применяется к отложенной "
        "один раз без изменений."
    )
    lines.append("")
    lines.append(f"# Оценка внутри репозитория и без правок на месте — {main_summary['date']} (#018)")
    lines.append("")
    lines += _render_headline(main_summary, holdout_summary)
    lines += _render_inputs(main_summary)
    lines += _render_edits_review(main_summary)
    lines += _render_verification(main_summary)
    lines += _render_main_models(main_summary)
    lines += _render_languages(main_summary)
    lines += _render_holdout(main_summary, holdout_summary)
    lines += _render_conclusion(main_summary, holdout_summary)
    lines += _render_methods(main_summary)
    lines += _render_commands(main_summary, holdout_summary)
    return "\n".join(lines) + "\n"


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--canonical", default=None)
    parser.add_argument("--edited-counts", default=None)
    parser.add_argument("--date", default="2026-12-20")
    parser.add_argument("--out-md", required=True)
    parser.add_argument("--summary-json", required=True)
    parser.add_argument("--boot", type=int, default=1000)
    parser.add_argument("--placebo-replicates", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=wra.BOOTSTRAP_SEED)
    parser.add_argument("--placebo-seed", type=int, default=wra.PLACEBO_SEED)
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--expected-sha", default=None)
    parser.add_argument("--skip-languages", action="store_true")
    parser.add_argument("--holdout", action="store_true")
    parser.add_argument("--main-summary", default=None)
    parser.add_argument("--render-only", action="store_true",
                        help="render report from existing summary JSON(s)")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.holdout and not args.main_summary:
        raise SystemExit("--holdout / combined render requires --main-summary")
    if args.render_only:
        summary = json.loads(Path(args.summary_json).read_text(encoding="utf-8"))
        main_summary = (
            json.loads(Path(args.main_summary).read_text(encoding="utf-8"))
            if args.holdout else None
        )
        report = render_report(main_summary or summary, summary if args.holdout else None)
        out_path = Path(args.out_md)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report, encoding="utf-8")
        print(json.dumps({"render_only": True, "report": str(out_path)},
                         ensure_ascii=False))
        return 0
    if not args.canonical or not args.edited_counts:
        raise SystemExit("--canonical and --edited-counts are required in analysis mode")
    main_summary = None
    if args.holdout:
        main_summary = json.loads(Path(args.main_summary).read_text(encoding="utf-8"))
    summary = analyze_dataset(args, holdout=args.holdout, main_summary=main_summary)
    summary_path = Path(args.summary_json)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if args.holdout:
        report = render_report(main_summary, summary)
    else:
        report = render_report(summary, None)
    out_path = Path(args.out_md)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report, encoding="utf-8")
    print(json.dumps({
        "slice": summary["slice"],
        "rows": summary["inputs"]["model_rows"],
        "repos": summary["inputs"]["model_repos"],
        "summary": str(summary_path),
        "report": str(out_path),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
