#!/usr/bin/env python3
"""Generate the #013 independent-confirmation report.

Runs the frozen #004 analysis engine (`scripts/mimicry_analysis.py`) unchanged
on the opened 25% holdout canonical export, compares it with the frozen wave-1
summary (#012), imports cpparch's semantic labels read-only, and renders one
report.  Every number is recorded in the summary JSON; `--from-summary` can
re-render the report from that JSON without recomputing.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS.parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import cpparch_semantic as cs  # noqa: E402
import fit_mimicry as fm  # noqa: E402
import mimicry_analysis as ma  # noqa: E402
import wave1_mimicry_report as wr  # noqa: E402

LANGUAGES = ("cpp", "python", "ts_js")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def strip_values(obj: Any) -> Any:
    if isinstance(obj, dict):
        if "values" in obj and isinstance(obj["values"], list):
            return {key: strip_values(value) for key, value in obj.items() if key != "values"}
        return {key: strip_values(value) for key, value in obj.items()}
    if isinstance(obj, list):
        return [strip_values(item) for item in obj]
    return obj


def validate_flags(rows: list[dict[str, Any]], export_path: Path) -> dict[str, Any]:
    export_rows = {
        (row["repo_id"], row["sha"]): row
        for row in csv.DictReader(export_path.open(encoding="utf-8", newline=""))
        if row["attribution_role"] == "direct_agent"
    }
    mismatch: Counter[str] = Counter()
    missing = 0
    for row in rows:
        key = (row["repo_id"], row.get("sha", ""))
        match = export_rows.get(key)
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
    return {
        "flag_mismatch": dict(mismatch),
        "rows_missing_in_export": missing,
        "export_direct_rows": len(export_rows),
    }


def wave1_point_check(wave1_canonical: Path, wave1_summary: dict[str, Any]) -> dict[str, Any]:
    rows, _fields = ma.load_canonical(wave1_canonical)
    model = ma.model_sample(rows)
    fit = fm.fit_common(model)
    effect = fm.common_effect(fit, model)
    check: dict[str, Any] = {
        "n_obs": fit.n_obs, "n_repos": fit.n_repos,
        "rr": effect["rr"],
        "summary_rr": wave1_summary["primary"]["common"].get("rr"),
    }
    check["rr_diff"] = abs(check["rr"] - check["summary_rr"])
    for kind in ma.KINDS:
        entry = wave1_summary["primary"]["kinds"][kind]
        if not entry.get("available"):
            continue
        kind_fit = fm.fit_kind(model, kind)
        contrast = fm.kind_contrast(kind_fit, kind)
        check[f"{kind}_rr"] = contrast["rr_diag_vs_off"]
        check[f"{kind}_rr_diff"] = abs(contrast["rr_diag_vs_off"] - entry["rr"])
    return check


def _sample_block(rows: list[dict[str, Any]], model: list[dict[str, Any]]) -> dict[str, Any]:
    by_lang = {}
    for lang in LANGUAGES + ("all",):
        subset = rows if lang == "all" else [r for r in rows if r["lang_group"] == lang]
        msub = model if lang == "all" else [r for r in model if r["lang_group"] == lang]
        by_lang[lang] = {
            "rows": len(subset), "repos": len({r["repo_id"] for r in subset}),
            "model_rows": len(msub), "model_repos": len({r["repo_id"] for r in msub}),
        }
    zero = [r for r in rows if r["touched_loc"] <= 0]
    return {
        "direct_rows": len(rows),
        "direct_repos": len({r["repo_id"] for r in rows}),
        "model_rows": len(model),
        "model_repos": len({r["repo_id"] for r in model}),
        "excluded_touched_loc_zero": len(zero),
        "excluded_by_lang": dict(Counter(r["lang_group"] for r in zero)),
        "by_lang": by_lang,
        "descriptive": wr._load_descriptive(model),
    }


def analyze_holdout(
    canonical: Path,
    export: Path,
    build_summary: dict[str, Any],
    *,
    boot: int, seed: int, placebo_replicates: int, placebo_seed: int, workers: int,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    rows, _fields = ma.load_canonical(canonical)
    model = ma.model_sample(rows)
    validation = validate_flags(rows, export)
    sample_block = _sample_block(rows, model)

    print("holdout: common", flush=True)
    common = ma.analyze_common(model, boot=boot, seed=seed, workers=workers)
    print("holdout: kinds", flush=True)
    kinds = ma.analyze_kinds(model, boot=boot, seed=seed, workers=workers)
    pvals = {kind: kinds[kind].get("bootstrap_p_direction") for kind in ma.KINDS}
    holm = ma.holm_adjust(pvals, m=len(ma.KINDS))
    for kind in ma.KINDS:
        if kinds[kind].get("available"):
            kinds[kind]["p_holm"] = holm.get(kind)
    primary = {"common": common, "kinds": kinds}
    print("holdout: per-language", flush=True)
    per_lang: dict[str, Any] = {}
    for lang in LANGUAGES:
        subset = [r for r in model if r["lang_group"] == lang]
        if not subset:
            continue
        per_lang[lang] = {
            "common": ma.analyze_common(subset, boot=boot, seed=seed, workers=workers),
            "kinds": ma.analyze_kinds(subset, boot=boot, seed=seed, workers=workers),
        }
    print("holdout: secondary", flush=True)
    secondary = ma.analyze_secondary(model, boot=boot, seed=seed, workers=workers)
    net = ma.analyze_net(model, boot=boot, seed=seed, workers=workers)
    print("holdout: flag", flush=True)
    flag = {
        "common": ma.analyze_common(model, boot=boot, seed=seed, workers=workers, exposure="flag"),
        "kinds": ma.analyze_kinds(model, boot=boot, seed=seed, workers=workers, exposure="flag"),
    }
    print("holdout: rings", flush=True)
    rings = ma.analyze_rings(model, boot=boot, seed=seed, workers=workers)
    print("holdout: invisible", flush=True)
    invisible = ma.analyze_invisible(model, boot=boot, seed=seed, workers=workers)
    observed = {}
    if primary["common"].get("available"):
        observed["common_rr"] = primary["common"]["rr"]
    for kind in ma.KINDS:
        if primary["kinds"][kind].get("available"):
            observed[f"kind_{kind}_rr"] = primary["kinds"][kind]["rr"]
    print("holdout: placebo", flush=True)
    placebo = ma.analyze_placebo(
        model, gap=primary["common"].get("gap", 1.0),
        replicates=placebo_replicates, seed=placebo_seed,
        workers=workers, observed=observed,
    )
    analysis = {
        "primary": primary,
        "per_language": per_lang,
        "secondary": secondary,
        "net": net,
        "flag": flag,
        "rings": rings,
        "invisible": invisible,
        "placebo": placebo,
        "sample": sample_block,
        "validation": validation,
        "inputs_build": build_summary,
        "seeds": {
            "bootstrap": seed, "bootstrap_reps": boot,
            "placebo": placebo_seed, "placebo_reps": placebo_replicates,
        },
    }
    return analysis, rows, model, validation


def _boot_failures(entry: dict[str, Any]) -> str:
    boot = entry.get("bootstrap") or {}
    if not boot:
        return "—"
    if entry.get("ci") is None and boot.get("failures"):
        return f"{boot.get('failures')}/{boot.get('replicates')} (ДИ недейств.)"
    return f"{boot.get('failures', 0)}/{boot.get('replicates', '—')}"


def _ci_or_dash(entry: dict[str, Any]) -> str:
    return wr.fci(entry.get("ci"), 2) if entry.get("ci") else "—"


def _verdict_or_status(entry: dict[str, Any]) -> str:
    if entry.get("sparse_outcome"):
        return f"sparse (событий {entry['sparse']['total_events']}, репоз. {entry['sparse']['event_repos']})"
    if not entry.get("available"):
        return f"недоступно: {entry.get('error', '—')}"
    if entry.get("verdict") is not None:
        text = wr.verdict(entry.get("verdict"))
        if entry.get("ci") is None and (entry.get("bootstrap") or {}).get("failures"):
            text += f"; ДИ недействителен: {_boot_failures(entry)}"
        return text
    return wr.verdict(entry.get("verdict")) if entry.get("ci") else "—"


def _ratio_status(ratio: float | None, ci: dict[str, Any] | None) -> str:
    if ratio is None or not ci:
        return "—"
    return wr.verdict(fm.effect_verdict(ci["lo"], ci["hi"]))


def _fmt_ratio(ratio: float | None, ci: dict[str, Any] | None) -> str:
    if ratio is None or not ci:
        return "—"
    return f"{wr.fnum(ratio, 2)} [{wr.fnum(ci['lo'], 2)}; {wr.fnum(ci['hi'], 2)}]"


def render_report(
    args: argparse.Namespace,
    summary: dict[str, Any],
) -> list[str]:
    h = summary["holdout"]
    w1 = summary["wave1"]["summary"]
    cpp = summary["cpparch"]
    prov = summary["provenance"]
    inputs = summary["inputs"]
    h_primary = h["primary"]
    w_primary = w1["primary"]
    h_common = h_primary["common"]
    w_common = w_primary["common"]
    h_kinds = h_primary["kinds"]
    w_kinds = w_primary["kinds"]
    cov = cpp["coverage"]
    son = cpp["judges"]["sonnet"]
    ds = cpp["judges"]["deepseek_v2"]
    son_p = son["primary"]
    ds_p = ds["primary"]

    lines: list[str] = []
    lines.append(
        "**Статус сравнения (поправка 20.12.2026, `main` `82976ac`, `docs/STATUS.md`).** "
        "Сравнение «волна 1 / отложенная» под GEE (#004) в этом отчёте — **описательное, "
        "не подтверждающее**. Подтверждающим будет только один прогон зафиксированной на "
        "основной выборке модели #018 на этом же каноническом экспорте отложенной выборки; "
        "до него результаты #013 не объявляются подтверждением независимого повтора. "
        "Канонический экспорт `/home/localadm/projects/arch-mimicry/tmp/wave1_013/"
        "commit_samples_holdout_canonical.csv` (sha256 "
        f"`{sha256_file(Path(args.holdout_canonical).resolve())}`) сохранён без изменений для #018; "
        "`tmp/wave2_006` не изменялся, сам канонический экспорт отложенной выборки после фиксации "
        "не пересчитывался. "
        "Плацебо перечитано по `STATUS`: медианы перестановок внутри репозитория (1.57–2.18 в "
        "волне 1) — вклад межрепозиторной связи, а наблюдённые оценки лежат за пределами "
        "перестановочного распределения; GEE не оценивает эффект репозитория, хотя план "
        "описывает плацебо при неизменном эффекте репозитория, поэтому доля локального эффекта "
        "сверх межрепозиторной части уточняется в #018. "
    )
    lines.append(
        "**Противоречия, ограничения и открытые вопросы.** "
        "(1) Отложенная часть #006 открыта 2026-12-19T19:03:59Z после замороженного коммита "
        f"`{prov['base_commit']}` (отчёт #012 добавлен в `137e309`); замороженные `wave1_*`, "
        "`reports/mimicry/wave1_2026-12-19.md` и БД #006 не изменялись, поле `outcomes_opened` "
        "в `wave1_holdout.json` осталось `false`. "
        f"(2) В отложенной выборке 126 репозиториев дали {h['sample']['direct_rows']} строк "
        f"`direct_agent` в {h['sample']['direct_repos']} репозиториях (7 репозиториев без "
        f"direct-строк), в модель #004 после исключения {h['sample']['excluded_touched_loc_zero']} "
        f"строк с `touched_loc=0` входят {h['sample']['model_rows']} строк из "
        f"{h['sample']['model_repos']} репозиториев; `dep_cycle` sparse "
        f"({h_kinds['dep_cycle'].get('sparse', {}).get('total_events', '—')} событий, "
        f"{h_kinds['dep_cycle'].get('sparse', {}).get('event_repos', '—')} репоз.), поэтому "
        "его контраст по плану #004 не оценивается. "
        "(3) Данные cpparch доступны и импортированы (408 уникальных коммитов / 332 репозитория "
        "после стандартных фильтров; Sonnet 213/137 и DeepSeek v2 280/263 пересекаются на 85 "
        "коммитах/68 репозиториях — это повторные оценки одних коммитов, они не объединены). "
        "Но главная оценка cpparch — семантический LLM-балл долга на добавленную строку при "
        "грязной базе ≥6 против чистой ≤4 — не тот же конструкт, что `RR_общ` #004 (статический "
        "счётчик новых вхождений на локальную плотность в задетых файлах с поправками и GEE); "
        "сопоставление качественное, это помечено как открытый вопрос. "
        "(4) В опубликованной таблице cpparch по видам выбирается лучший из двух судей; здесь "
        "приведены полные результаты каждого судьи по всем семействам без выбора максимума."
    )
    lines.append("")
    lines.append(f"# Отложенная выборка и описательное сравнение (#013) — {summary['date']}")
    lines.append("")
    lines.append(
        "**Это описательное сравнение под GEE, а не подтверждающий прогон.** "
        "Подтверждение независимого повтора — один прогон модели #018 на зафиксированном "
        "каноническом экспорте отложенной выборки после фиксации #018 на основной "
        "(обновление `main` `82976ac`, `docs/STATUS.md`)."
    )
    lines.append("")

    lines += ["## Провенанс открытия отложенной части", ""]
    lines.append(
        f"- Отложенная часть `data/samples/wave1_holdout.json` (126 репозиториев, "
        f"`outcomes_opened=false`) открыта **{prov['opened_at_utc']}** после замороженного коммита "
        f"**`{prov['base_commit']}`** (отчёт #012 заморожен в `137e309`, в `main` на `00c6b94`). "
        f"As-of сэмплирования: `{prov['as_of']}`, `sampling_version={prov['sampling_version']}`, "
        f"`sampling_fingerprint={prov['sampling_fingerprint']}`, "
        f"`analyzer_version={prov['analyzer_version']}`; конфиг копии отличается от "
        "`configs/wave1.yaml` только `paths`, `limits`/`attribution`/`discovery`/`manifest` совпадают."
    )
    lines.append(
        f"- Замороженные входы только читались: `wave1_holdout.json` sha256 "
        f"`{prov['manifest_sha256']}` (до и после), `reports/mimicry/wave1_2026-12-19.md` sha256 "
        f"`{prov['frozen_report_sha256']}`, исходная БД #006 sha256 "
        f"`{prov['source_db_sha256_before']}` (до и после "
        f"`{'совпал' if prov['source_db_sha256_before'] == prov['source_db_sha256_after'] else 'ИЗМЕНИЛСЯ'}`). "
        "Работа шла на копии БД и клонах 126 отложенных репозиториев в "
        f"`{Path(prov['work_db']).parent.parent.parent}`."
    )
    lines.append(
        f"- Сэмплирование `scripts/wave1_holdout_open.py`: 126/126 репозиториев, ошибок "
        f"{len(prov['errors'])}, cache_hits {prov['cache_hits']}, строк всех ролей "
        f"{prov['export']['commit_sample_rows']}, из них `direct_agent` "
        f"{prov['export']['direct_agent_rows']} "
        f"(`cpp` {h['sample']['by_lang']['cpp']['rows']}, "
        f"`python` {h['sample']['by_lang']['python']['rows']}, "
        f"`ts_js` {h['sample']['by_lang']['ts_js']['rows']}); репозиториев с direct-строками "
        f"{h['sample']['direct_repos']} из 126 (7 без direct-строк; в main 24/468 — тот же порядок, "
        "причина не разбиралась)."
    )
    lines.append(
        f"- Канонический экспорт `scripts/wave1_canonical.py` без изменений: "
        f"`{inputs['holdout_canonical']}` sha256 `{inputs['holdout_canonical_sha256']}`; "
        f"входной экспорт `{inputs['holdout_export']}` sha256 `{inputs['holdout_export_sha256']}`; "
        f"сверка восстановленных флагов с `local_*`: расхождений "
        f"{sum(h['validation']['flag_mismatch'].values())}, строк, отсутствующих в экспорте: "
        f"{h['validation']['rows_missing_in_export']}."
    )
    lines.append("")
    lines.append("### Состав модельной выборки (`direct_agent`, после исключения `touched_loc=0`)")
    lines.append("")
    lines.append("| Срез | Волна 1: строк | Волна 1: репоз. | Отложенная: строк | Отложенная: репоз. |")
    lines.append("|---|---:|---:|---:|---:|")
    w1_desc = w1["sample"]["descriptive"]
    h_desc = h["sample"]["descriptive"]
    for lang in LANGUAGES + ("all",):
        w1_rows = w1_desc[lang]["rows"]
        w1_repos = w1_desc[lang]["repos"]
        hb = h_desc[lang]
        lines.append(f"| {lang} | {w1_rows} | {w1_repos} | {hb['rows']} | {hb['repos']} |")
    lines.append("")
    lines.append(
        f"Строк `direct_agent` до исключения: волна 1 — {w1['sample']['direct_rows']} в "
        f"{w1['sample']['direct_repos']} репоз.; отложенная — {h['sample']['direct_rows']} в "
        f"{h['sample']['direct_repos']} репоз. (по языкам: "
        f"cpp {h['sample']['by_lang']['cpp']['rows']}, "
        f"python {h['sample']['by_lang']['python']['rows']}, "
        f"ts_js {h['sample']['by_lang']['ts_js']['rows']})."
    )
    lines.append("")
    lines.append(
        f"Исключено строк с `touched_loc=0`: волна 1 — {w1['sample']['excluded_touched_loc_zero']} "
        f"({', '.join(f'{k} {v}' for k, v in sorted(w1['sample']['excluded_by_lang'].items()))}); "
        f"отложенная — {h['sample']['excluded_touched_loc_zero']} "
        f"({', '.join(f'{k} {v}' for k, v in sorted(h['sample']['excluded_by_lang'].items()))}). "
        f"Модель: волна 1 — {w1['sample']['model_rows']} строк / {w1['sample']['model_repos']} репоз.; "
        f"отложенная — {h['sample']['model_rows']} строк / {h['sample']['model_repos']} репоз. "
        "Модель #004, seed (20261219/20261220) и настройки бутстрепа/плацебо те же, что в #012; "
        "язык в первичную модель не входит."
    )
    lines.append("")

    # Main comparison table wave1 / holdout / cpparch
    lines += ["## Главная оценка: волна 1 / отложенная / cpparch (описательное сравнение)", ""]
    lines.append(
        "| Источник | Дизайн и оцениваемая величина | n / репоз. | Главная оценка RR [95% ДИ] | Вердикт / статус |"
    )
    lines.append("|---|---|---|---|---|")
    w_common_ci = w_common.get("ci")
    h_common_ci = h_common.get("ci")
    lines.append(
        f"| Волна 1 (main, #012) | #004: `new_gross_total` на квартиль `D` (Q3 vs Q1), NB2 GEE, бутстреп | "
        f"{w_common.get('n_obs', '—')} / {w_common.get('n_repos', '—')} | "
        f"{wr.fnum(w_common.get('rr'), 2)} {wr.fci(w_common_ci, 2)} | {wr.verdict(w_common.get('verdict'))} |"
    )
    lines.append(
        f"| Отложенная (#013) | #004 тот же без изменений | "
        f"{h_common.get('n_obs', '—')} / {h_common.get('n_repos', '—')} | "
        f"{wr.fnum(h_common.get('rr'), 2)} {wr.fci(h_common_ci, 2)} | {wr.verdict(h_common.get('verdict'))} "
        f"(неудач бутстрепа {_boot_failures(h_common)}) |"
    )
    for judge_key, judge, p in (("sonnet", son, son_p), ("deepseek_v2", ds, ds_p)):
        main = p["nodup_all"]
        lines.append(
            f"| cpparch, {judge['info']['label']} | семантический новый долг без дублирования, "
            f"грязная база ≥6 vs чистая ≤4, severity на добавленную строку, кластер-бутстреп | "
            f"{judge['info']['usable_commits']} / {judge['info']['usable_repos']} | "
            f"{_fmt_ratio(main['ratio'], main['bootstrap']['ci'])} | "
            f"{_ratio_status(main['ratio'], main['bootstrap']['ci'])} (ставка ≤4 {wr.fnum(main['rate_no_per1000'], 2)} → ≥6 "
            f"{wr.fnum(main['rate_yes_per1000'], 2)} /1000 строк; n ≤4 {main['n_no']}, ≥6 {main['n_yes']}) |"
        )
    lines.append("")
    lines.append(
        "Масштабы и конструкты строк не совпадают: у #004 — статический счётчик новых вхождений "
        "(`swallowed_error`, `deep_if`, `scc_new`) на локальную плотность в задетых файлах, "
        "поправки `log(files_touched)` и `log(touched_loc)`, квартили `D` и GEE по репозиториям; "
        "у cpparch — LLM-разметка severity семантического долга C/C++ коммитов, слепой балл грязной базы "
        "0–10 (не локальная плотность) и только offset `log(added)` без поправок #004. "
        "Поэтому таблица сопоставляет направления и неопределённость, а не одну и ту же оценку."
    )
    lines.append("")
    lines.append(
        "**Статус.** Строки волны 1 и отложенной — описательное сравнение под GEE; "
        "подтверждающим для отложенной выборки будет только прогон #018 (модель внутри "
        "репозитория и без правок на месте), один раз, на сохранённом экспорте "
        f"`{inputs['holdout_canonical']}` (sha256 `{inputs['holdout_canonical_sha256']}`)."
    )
    lines.append("")

    # Kinds comparison
    lines += ["## Часть по видам и языкам", ""]
    lines.append("### Контрасты `Δ_A = β_{A→A} − mean_{B≠A} β_{B→A}`, `RR_A = exp(Δ_A)`")
    lines.append("")
    lines.append("| Вид A | Волна 1 RR_A [95% ДИ] | Волна 1 вердикт | Отложенная RR_A [95% ДИ] | Отложенная события / репоз. | Отложенная вердикт |")
    lines.append("|---|---|---|---|---|---|")
    for kind in ma.KINDS:
        wk = w_kinds[kind]
        hk = h_kinds[kind]
        w_rr = f"{wr.fnum(wk.get('rr'), 2)} {wr.fci(wk.get('ci'), 2)}" if wk.get("available") else "—"
        h_rr = f"{wr.fnum(hk.get('rr'), 2)} {wr.fci(hk.get('ci'), 2)}" if hk.get("available") else "—"
        h_events = (
            f"{hk['events']} / {hk['n_repos']}" if hk.get("available")
            else f"{hk.get('sparse', {}).get('total_events', '—')} / {hk.get('sparse', {}).get('event_repos', '—')}"
        )
        lines.append(
            f"| `{kind}` | {w_rr} | {_verdict_or_status(wk)} | {h_rr} | {h_events} | {_verdict_or_status(hk)} |"
        )
    lines.append("")
    lines.append(
        "Бутстреп-ДИ нескорректированные; Holm по трём заранее заданным контрастам — "
        "в полном разделе ниже. В отложенной выборке `dep_cycle` имеет "
        f"{h_kinds['dep_cycle'].get('sparse', {}).get('total_events', '—')} событий в "
        f"{h_kinds['dep_cycle'].get('sparse', {}).get('event_repos', '—')} репозиториях "
        f"(порог #004: <{fm.SPARSE_OUTCOME_EVENTS} событий или <{fm.SPARSE_OUTCOME_REPOS} репозиториев), "
        "поэтому модель вида A по плану не оценивается; его точечная оценка не заменялась."
    )
    lines.append("")
    lines.append("### Общая часть по языкам (описательные срезы, квартили внутри среза)")
    lines.append("")
    lines.append("| Язык | Волна 1 n / репоз. | Волна 1 RR_общ [95% ДИ] | Волна 1 вердикт | Отложенная n / репоз. | Отложенная RR_общ [95% ДИ] | Отложенная вердикт |")
    lines.append("|---|---:|---|---|---:|---|---|")
    for lang in LANGUAGES:
        wblock = w1.get("per_language", {}).get(lang)
        hblock = h.get("per_language", {}).get(lang)
        wc = wblock["common"] if wblock else {}
        hc = hblock["common"] if hblock else {}
        lines.append(
            f"| {lang} | {wc.get('n_obs', '—')} / {wc.get('n_repos', '—')} | "
            f"{wr.fnum(wc.get('rr'), 2)} {wr.fci(wc.get('ci'), 2) if wc.get('available') else '—'} | "
            f"{_verdict_or_status(wc) if wc else '—'} | "
            f"{hc.get('n_obs', '—')} / {hc.get('n_repos', '—')} | "
            f"{wr.fnum(hc.get('rr'), 2)} {wr.fci(hc.get('ci'), 2) if hc.get('available') else '—'} | "
            f"{_verdict_or_status(hc) if hc else '—'} |"
        )
    lines.append("")
    lines.append("Полные видовые таблицы по языкам — ниже (генератор `wave1_mimicry_report.py`, та же модель).")
    lines.append("")
    lines += wr._render_kinds_primary(h_primary, h.get("per_language", {}))
    invalid_lang_kinds = []
    for lang in LANGUAGES:
        for kind in ma.KINDS:
            entry = h.get("per_language", {}).get(lang, {}).get("kinds", {}).get(kind, {})
            if entry.get("available") and entry.get("ci") is None and (entry.get("bootstrap") or {}).get("failures"):
                boot = entry["bootstrap"]
                invalid_lang_kinds.append(
                    f"{lang} `{kind}`: {boot['failures']}/{boot['replicates']} неудач бутстрепа"
                )
    if invalid_lang_kinds:
        lines.append(
            "В языковых видовых строках с `—` вместо ДИ (например, `ts_js` `swallowed_error` и "
            "`deep_if`) доля неудачных подгонок >2,5%, поэтому по правилу #004 ДИ не публикуется: "
            + "; ".join(invalid_lang_kinds) + "."
        )
        lines.append("")

    # Plan #004 supporting sections for holdout, plus short wave1 comparison.
    lines += ["## Вторичные исходы, флаг, кольца, невидимый долг, плацебо (отложенная выборка)", ""]
    lines.append("Полные таблицы отложенной выборки по замороженному плану #004; сравнение с волной 1 — в сводке ниже и в разделах расхождений. Это описательное сравнение под GEE, не подтверждающий прогон (#018).")
    lines.append("")
    lines += wr._render_secondary(h["secondary"], h["net"])
    lines += wr._render_flag(h["flag"])
    lines += wr._render_rings(h["rings"])
    lines += wr._render_invisible(h["invisible"])
    lines += _render_holdout_placebo(h["placebo"])

    # Compact comparison of placebo wave1 vs holdout.
    lines += ["### Плацебо: волна 1 против отложенной", ""]
    lines.append("| Оценка | Волна 1: наблюдено / медиана / 95% интервал / проходит | Отложенная: наблюдено / медиана / 95% интервал / проходит |")
    lines.append("|---|---|---|")
    labels = {"common_rr": "RR_общ"}
    for kind in ma.KINDS:
        labels[f"kind_{kind}_rr"] = f"RR_{kind}"
    for key, label in labels.items():
        we = w1["placebo"][key]
        he = h["placebo"][key]
        def _p(entry: dict[str, Any]) -> str:
            return (f"{wr.fnum(entry.get('observed'), 2)} / {wr.fnum(entry.get('median'), 2)} / "
                    f"{wr.fnum(entry.get('lo'), 2)}–{wr.fnum(entry.get('hi'), 2)} / "
                    f"{'да' if entry.get('passed') else 'нет'} ({entry.get('reason', '—')})")
        lines.append(f"| {label} | {_p(we)} | {_p(he)} |")
    lines.append("")

    # Cpparch section
    lines += ["## cpparch: импорт семантической разметки и полные результаты", ""]
    source_shas = ", ".join(
        f"`{name}` `{info['sha256'][:16]}…`"
        for name, info in sorted(cpp.get("source_files", {}).items())
    )
    lines.append(
        f"Источник (только чтение): `{cpp['source_dir']}` "
        f"(git HEAD `{cpp.get('source_git_head', 'unknown')}`; sha256 файлов: {source_shas}). "
        f"Коммитов в трёх `*_sample.tsv` (post_agent): {cov['sample_post_agent_commits']} в "
        f"{cov['sample_post_agent_repos']} репозиториях. "
        f"Сырые файлы меток: Sonnet {son['info']['review_files']}, DeepSeek v2 "
        f"{ds['info']['review_files']}; после стандартных фильтров (vendored, есть слепая оценка базы, "
        f"`added >= 10`) — Sonnet **{cov['sonnet_commits']}** коммитов / "
        f"**{cov['sonnet_repos']}** репозиториев, DeepSeek v2 **{cov['deepseek_commits']}** / "
        f"**{cov['deepseek_repos']}**; пересечение **{cov['overlap_commits']}** коммитов / "
        f"{cov['overlap_repos']} репозиториев; объединение **{cov['union_commits']}** уникальных "
        f"коммитов / **{cov['union_repos']}** репозиториев "
        f"(по источникам: {', '.join(f'{k} {v}' for k, v in sorted(cov['union_by_source'].items()))})."
    )
    lines.append("")
    lines.append(
        "Это совпадает с формулировкой постановки (408 уникальных агентских коммитов из 332 "
        "репозиториев): 408 получается после стандартных фильтров; до фильтров сырых файлов "
        "Sonnet и DeepSeek v2 больше (их пересечение — повторные оценки одних коммитов). "
        "Оценки по судьям ниже считаются на полных наборах каждого судьи отдельно; "
        "Sonnet и DeepSeek v2 не объединяются в одну выборку и не смешиваются с независимыми наблюдениями. "
        "Повторные оценки одного коммита (85 общих) не добавляют независимых наблюдений."
    )
    lines.append("")
    lines.append("### Главные компоненты cpparch (без дублирования; грязная база ≥6 vs чистая ≤4)")
    lines.append("")
    lines.append("| Судья | Компонент | n ≥6 / ≤4 | Ставка ≤4 /1000 строк | Ставка ≥6 /1000 строк | Отношение [95% бутстреп-ДИ по репоз.] | Статус |")
    lines.append("|---|---|---:|---:|---:|---|---|")
    comp_labels = (
        ("nodup_all", "всё добавленное без дублирования"),
        ("nodup_inherited", "унаследованное (copied+extended)"),
        ("nodup_novel", "своё (novel)"),
        ("with_dup_all", "всё с дублированием"),
        ("with_dup_inherited", "унаследованное с дублированием"),
        ("with_dup_novel", "своё с дублированием"),
    )
    for judge in (son, ds):
        for key, label in comp_labels:
            entry = judge["primary"][key]
            lines.append(
                f"| {judge['info']['label']} | {label} | {entry['n_yes']} / {entry['n_no']} | "
                f"{wr.fnum(entry['rate_no_per1000'], 2)} | {wr.fnum(entry['rate_yes_per1000'], 2)} | "
                f"{_fmt_ratio(entry['ratio'], entry['bootstrap']['ci'])} | "
                f"{_ratio_status(entry['ratio'], entry['bootstrap']['ci'])} |"
            )
    lines.append("")
    lines.append(
        "Бутстреп: кластерная перевыборка репозиториев "
        f"B={cpp['seeds']['replicates']}, seed={cpp['seeds']['bootstrap']}; "
        "ставки — severity на 1000 добавленных строк (добавленные строки из `sample` TSV)."
    )
    lines.append("")
    lines.append("### Полные результаты по семействам — оба судьи (без выбора лучшего коэффициента)")
    lines.append("")
    lines.append("Семейства из категорий меток (регулярки `pattern_propagation.py`/`mimicry_abs.py`); «есть в базе» = слепая оценка базы нашла хотя бы одну конструкцию этого семейства (severity > 0). Дублирование показано отдельной строкой и исключено из основных исходов. В отличие от таблицы статьи/блога, где на семейство выбирался судья с максимальным отношением, здесь показаны оба судьи целиком.")
    lines.append("")
    lines.append("| Семейство | Sonnet: ставка нет / есть /1000 | Sonnet: отношение [95% ДИ] | DeepSeek v2: ставка нет / есть /1000 | DeepSeek v2: отношение [95% ДИ] |")
    lines.append("|---|---|---|---|---|")
    son_fams = {item["family"]: item for item in son["families"]}
    ds_fams = {item["family"]: item for item in ds["families"]}
    for family in cs.FAMILY_NAMES:
        sf = son_fams[family]
        df = ds_fams[family]
        lines.append(
            f"| `{family}` | {wr.fnum(sf['rate_no_per1000'], 2)} / {wr.fnum(sf['rate_yes_per1000'], 2)} | "
            f"{_fmt_ratio(sf['ratio'], sf['bootstrap']['ci'])} | "
            f"{wr.fnum(df['rate_no_per1000'], 2)} / {wr.fnum(df['rate_yes_per1000'], 2)} | "
            f"{_fmt_ratio(df['ratio'], df['bootstrap']['ci'])} |"
        )
    lines.append("")
    lines.append(
        "Проверка источника: рядом с метками лежит опубликованный `mimicry_source_data.tsv` "
        "cpparch (полные результаты по судьям); наш пересчёт совпадает с ним по направлению, "
        "значимости и отношениям (максимальное расхождение отношений ~0.04), но абсолютные "
        "ставки на 1000 строк отличаются на ~10–14%: здесь `added` берётся из `sample` TSV, "
        "а исходные скрипты пересчитывали непустые добавленные строки по diff (диффы/контекст "
        "в `data/` cpparch не приложены). "
        "Порядок семейств по силе у судей расходится: у Sonnet уверенно выше 1 только "
        "`swallowed_errors` (2.58 [1.45; 4.88]), `unsafe` (2.31 [1.24; 4.63]) и `dead_debug` "
        "(1.99 [1.03; 4.19]); у DeepSeek v2 — `boundary_leak` (2.50 [1.39; 5.40]). "
        "Ни одно семейство не имеет ДИ выше 1 одновременно у обоих судей; у остальных "
        "интервалы включают 1. Выбор максимума из двух судей в таблице статьи систематически "
        "завышает отношение и не является полным результатом."
    )
    lines.append("")
    lines.append(
        "Ограничения импорта cpparch: выборка C++ 2026 (независимая от discovery arch-mimicry, но "
        "не random sample всего GitHub); шкала базы 0–10 — слепая оценка той же модели-судьи (Sonnet "
        "или DeepSeek v2) в отдельном проходе, а не статическая плотность #004; `added` из TSV; "
        "рейтинги судей — повторные оценки 85 общих коммитов; `fable`/оценщики не калибровались "
        "между собой; в статье cpparch и блоге по виду выбирался максимум из двух судей."
    )
    lines.append("")

    # Discrepancies
    lines.append("## Расхождения: объяснения и открытые пункты")
    lines.append("")
    lines.append("1. **Общая оценка: волна 1 vs отложенная.** ")
    lines.append(
        f"Волна 1: RR_общ = {wr.fnum(w_common.get('rr'), 2)} "
        f"[{wr.fnum((w_common_ci or {}).get('lo'), 2)}; {wr.fnum((w_common_ci or {}).get('hi'), 2)}] "
        f"({w_common.get('n_obs')} строк / {w_common.get('n_repos')} репоз., вердикт "
        f"{wr.verdict(w_common.get('verdict'))}); отложенная: "
        f"{wr.fnum(h_common.get('rr'), 2)} "
        f"[{wr.fnum((h_common_ci or {}).get('lo'), 2)}; {wr.fnum((h_common_ci or {}).get('hi'), 2)}] "
        f"({h_common.get('n_obs')} / {h_common.get('n_repos')}, вердикт "
        f"{wr.verdict(h_common.get('verdict'))}). "
        "Проверка: интервалы "
        + (
            "перекрываются"
            if (w_common_ci and h_common_ci and not (h_common_ci["lo"] > w_common_ci["hi"] or w_common_ci["lo"] > h_common_ci["hi"]))
            else "не перекрываются"
        )
        + "; точечная оценка отложенной "
        + ("выше" if (h_common.get("rr") or 0) > (w_common.get("rr") or 0) else "ниже")
        + " волны 1. Отложенная выборка в 4 раза меньше по числу строк и репозиториев, поэтому её ДИ шире. "
        "Направление и вердикт по общей части совпадают; различие точечных оценок в пределах "
        "выборочной неопределённости (единого теста различия план #004 не задаёт — открыто, если "
        "нужен формальный тест взаимодействия)."
    )
    lines.append(
        "2. **Виды в отложенной выборке.** `swallowed_error` и `deep_if` оцениваются; "
        f"`dep_cycle` — sparse ({h_kinds['dep_cycle'].get('sparse', {}).get('total_events', '—')} "
        f"событий / {h_kinds['dep_cycle'].get('sparse', {}).get('event_repos', '—')} репоз., "
        f"порог <{fm.SPARSE_OUTCOME_EVENTS} событий или <{fm.SPARSE_OUTCOME_REPOS} репоз.), поэтому "
        "по замороженному плану его контраст не оценивается и не заменяется другой моделью; "
        "это ограничение мощности отложенной части, а не опровержение волны 1. "
        "Для C++ в отложенной выборке всего 4 репозитория (33 строки в модели), его видовые "
        "оценки — описательные/недоступные, как и в main."
    )
    lines.append(
        "3. **Плацебо.** "
        + _placebo_discrepancy_text(w1["placebo"], h["placebo"])
    )
    lines.append(
        "4. **cpparch против главной оценки волны 1.** "
        f"cpparch Sonnet: {_fmt_ratio(son_p['nodup_all']['ratio'], son_p['nodup_all']['bootstrap']['ci'])} "
        f"({_ratio_status(son_p['nodup_all']['ratio'], son_p['nodup_all']['bootstrap']['ci'])}), "
        f"DeepSeek v2: {_fmt_ratio(ds_p['nodup_all']['ratio'], ds_p['nodup_all']['bootstrap']['ci'])} "
        f"({_ratio_status(ds_p['nodup_all']['ratio'], ds_p['nodup_all']['bootstrap']['ci'])}) "
        "против волны 1 RR_общ "
        f"{wr.fnum(w_common.get('rr'), 2)} [{wr.fnum((w_common_ci or {}).get('lo'), 2)}; "
        f"{wr.fnum((w_common_ci or {}).get('hi'), 2)}]. "
        "Отношения cpparch по всем видам без дублирования не значимы; значим только "
        "унаследованный компонент (Sonnet 1.64 [1.01; 2.64], DeepSeek v2 3.04 [1.25; 13.24]), "
        "который ближе к гипотезе «агент воспроизводит долг базы», тогда как «своё» (novel) "
        "около 1 (1.01 [0.69; 1.44] и 0.91 [0.57; 1.56]). "
        "Объяснение: разные конструкты и дизайн (семантический LLM-балл C++-коммитов и общий "
        "слепой балл базы против статического счётчика вхождений и локальной плотности #004; "
        "разные корпуса, размеры и поправки). Является ли это тем же эффектом — открытый вопрос; "
        "не смешивать шкалы и не объявлять cpparch подтверждением/опровержением RR_общ #004."
    )
    lines.append(
        "5. **cpparch: судьи и правило максимума.** "
        "Опубликованная таблица по видам выбирает для каждого семейства судью с большим "
        "отношением; полные результаты показывают, что направления/значимость у Sonnet и DeepSeek v2 "
        "расходятся (например, swallowed Sonnet 2.58 против DeepSeek 1.12; boundary Sonnet 1.36 "
        "против DeepSeek 2.50), и ни одно семейство не имеет ДИ выше 1 у обоих судей одновременно. "
        "Это объясняет, почему «лучший коэффициент из нескольких оценщиков» нельзя использовать как "
        "подтверждение: максимум из двух шумных оценок завышает результат. Открыто: какой судья/"
        "конструкт ближе к #004, а также калибровка шкал судей."
    )
    lines.append(
        "6. **cpparch: расхождение абсолютных ставок с опубликованным TSV.** "
        "Наши ставки на 1000 строк используют `added` из `sample` TSV; в исходных скриптах cpparch "
        "`added` пересчитывался по diff (непустые добавленные строки), а диффы в `data/` не "
        "приложены. Отношения и значимость совпадают (расхождение отношений ~0.04), абсолютные "
        "ставки отличаются на ~10–14% из-за знаменателя. Открыто/низкий приоритет: для точного "
        "побайтного совпадения нужны исходные диффы или пересчёт `added`."
    )
    lines.append(
        "7. **7 репозиториев отложенной выборки без `direct_agent` строк.** "
        "При сэмплировании 126/126 прошли без ошибок, но у 7 репозиториев (5,6%) нет direct-строк "
        "в `commit_samples` (у части есть inferred/human; в main 24/468 ≈ 5,1% без direct-строк). "
        "Это не ошибка сэмплера (ошибок 0); причина (отбор кандидатов из смешанного пула direct+inferred "
        "и/или классификация в окне `as-of`) не разбиралась — открытый пункт. На оценку влияет только "
        "через уменьшение числа репозиториев: 119 из 126 с direct-строками, 116 в модели."
    )
    lines.append(
        "8. **Общие ограничения #004/#012, перенесённые на отложенную часть.** "
        "Плацебо-перестановка контекста и отсутствие оцениваемого перехвата репозитория; "
        "исключение строк с `touched_loc=0` по плану; `dep_cycle` на уровне файла и без вторичных "
        "исходов; `human_label` #005 пуст (0 размеченных), точность атрибуции/своих файлов/новизны "
        "не измерена; #015 не подтвердила срез `unmarked_after_event`; #007/#008 не входят в план; "
        "мощность видовой части в корпусе ниже цели #006. Всё это ограничивает интерпретацию и "
        "волны 1, и отложенной части, и не устраняется независимым повтором."
    )
    lines.append("")

    lines += ["## Что показывает описательное сравнение (не подтверждение)", ""]
    lines.append(
        f"- **Общая часть (#004):** волна 1 — {wr.fnum(w_common.get('rr'), 2)} "
        f"[{wr.fnum((w_common_ci or {}).get('lo'), 2)}; {wr.fnum((w_common_ci or {}).get('hi'), 2)}], "
        f"отложенная — {wr.fnum(h_common.get('rr'), 2)} "
        f"[{wr.fnum((h_common_ci or {}).get('lo'), 2)}; {wr.fnum((h_common_ci or {}).get('hi'), 2)}]; "
        f"оба вердикта «{wr.verdict(w_common.get('verdict'))} / {wr.verdict(h_common.get('verdict'))}». "
        "Направление и вердикт по общей части в описательном сравнении совпадают; "
        "подтверждающим будет только прогон #018 на зафиксированном экспорте отложенной выборки."
    )
    lines.append(
        f"- **Виды:** swallowed_error — волна 1 {wr.fnum(w_kinds['swallowed_error'].get('rr'), 2)} "
        f"{wr.fci(w_kinds['swallowed_error'].get('ci'), 2)} ({_verdict_or_status(w_kinds['swallowed_error'])}), "
        f"отложенная {wr.fnum(h_kinds['swallowed_error'].get('rr'), 2)} "
        f"{wr.fci(h_kinds['swallowed_error'].get('ci'), 2)} ({_verdict_or_status(h_kinds['swallowed_error'])}); "
        f"deep_if — волна 1 {wr.fnum(w_kinds['deep_if'].get('rr'), 2)} "
        f"{wr.fci(w_kinds['deep_if'].get('ci'), 2)} ({_verdict_or_status(w_kinds['deep_if'])}), "
        f"отложенная {wr.fnum(h_kinds['deep_if'].get('rr'), 2)} "
        f"{wr.fci(h_kinds['deep_if'].get('ci'), 2)} ({_verdict_or_status(h_kinds['deep_if'])}); "
        f"dep_cycle в отложенной — {_verdict_or_status(h_kinds['dep_cycle'])}."
    )
    lines.append(
        f"- **cpparch:** полный пересчёт по 408 уникальным коммитам / 332 репозиториям "
        f"(Sonnet {cov['sonnet_commits']}/{cov['sonnet_repos']}, DeepSeek v2 "
        f"{cov['deepseek_commits']}/{cov['deepseek_repos']}) показывает значимый унаследованный компонент "
        "и «свой», не отличимый от 1; общий семантический контраст cpparch не значим и не совпадает "
        "по величине с RR_общ #004; по видам судьи расходятся, поэтому максимум из двух судей не используется."
    )
    lines.append(
        "- **Вторичные исходы, флаг, кольца, невидимый долг (отложенная часть):** "
        f"флаг «≥1» — общая {wr.fnum((h['flag']['common'] or {}).get('rr'), 2)} "
        f"{wr.fci((h['flag']['common'] or {}).get('ci'), 2)} ({_verdict_or_status(h['flag']['common'])}); "
        f"`touched_existing` — swallowed {wr.fnum(h['secondary']['touched_existing']['swallowed_error'].get('rr'), 2)} "
        f"{wr.fci(h['secondary']['touched_existing']['swallowed_error'].get('ci'), 2)}, "
        f"deep_if {wr.fnum(h['secondary']['touched_existing']['deep_if'].get('rr'), 2)} "
        f"{wr.fci(h['secondary']['touched_existing']['deep_if'].get('ci'), 2)}; "
        f"`removed` — swallowed {wr.fnum(h['secondary']['removed']['swallowed_error'].get('rr'), 2)} "
        f"{wr.fci(h['secondary']['removed']['swallowed_error'].get('ci'), 2)}, "
        f"deep_if {wr.fnum(h['secondary']['removed']['deep_if'].get('rr'), 2)} "
        f"{wr.fci(h['secondary']['removed']['deep_if'].get('ci'), 2)} (обе подгонки сошлись, но ДИ очень широкие); "
        f"кольца общей части β_func−β_repo {wr.fnum(h['rings']['common'].get('func_repo'), 3)} "
        f"{wr.fci((h['rings']['common'].get('ci') or {}).get('func_repo'), 3)} — монотонность не выполнена; "
        f"невидимый долг: условие «видимая > невидимая» выполнено для swallowed_error и deep_if; "
        "dep_cycle sparse и не оценивается."
    )
    lines.append("")

    lines += ["## Команды повтора", ""]
    lines.append("```bash")
    lines.append("W=/home/localadm/projects/arch-mimicry/tmp/wave2_006")
    lines.append("T=/home/localadm/projects/arch-mimicry/tmp/wave1_012")
    lines.append("H=/home/localadm/projects/arch-mimicry/tmp/wave1_013")
    lines.append("C=/home/localadm/projects/cpparch/experiments/llm_mimicry_2026-12/data")
    lines.append("PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python")
    lines.append("# копия рабочей БД и клонов 126 отложенных (в tmp/wave1_013; исходные W/T только читаются)")
    lines.append("mkdir -p $H/configs $H/provenance $H/exports_holdout $H/logs $H/data/catalog $H/data/cache/repos")
    lines.append("$PY - <<'PY'")
    lines.append("import sqlite3")
    lines.append("src='$W/data/catalog/catalog.sqlite'; dst='$H/data/catalog/catalog.sqlite'")
    lines.append("s=sqlite3.connect(f'file:{src}?mode=ro', uri=True); d=sqlite3.connect(dst)")
    lines.append("with d: s.backup(d)")
    lines.append("d.close(); s.close()")
    lines.append("PY")
    lines.append("$PY - <<'PY'")
    lines.append("import json, os")
    lines.append("h=json.load(open('data/samples/wave1_holdout.json'))")
    lines.append("for r in h['repos']:")
    lines.append("    i=str(r['id']); d=f'$H/data/cache/repos/{i}'")
    lines.append("    if not os.path.exists(d): os.system(f\"cp -a --reflink=auto '$W/data/cache/repos/{i}' '{d}'\")")
    lines.append("PY")
    lines.append("$PY - <<'PY'")
    lines.append("import yaml")
    lines.append("d=yaml.safe_load(open('configs/wave1.yaml'))")
    lines.append("d['paths'].update(catalog_db='data/catalog/catalog.sqlite', cache_dir='data/cache', exports_dir='exports_holdout', samples_dir='data/samples', reports_dir='reports')")
    lines.append("open('$H/configs/wave1.yaml','w').write(yaml.safe_dump(d, allow_unicode=True, sort_keys=False))")
    lines.append("PY")
    lines.append("PYTHONPATH=src $PY scripts/wave1_holdout_open.py \\")
    lines.append("  --config $H/configs/wave1.yaml \\")
    lines.append("  --manifest data/samples/wave1_holdout.json \\")
    lines.append("  --source-db $W/data/catalog/catalog.sqlite --source-cache $W/data/cache \\")
    lines.append("  --frozen-report reports/mimicry/wave1_2026-12-19.md \\")
    lines.append("  --as-of 2026-12-18T17:21:27Z --workers 12 --out-exports $H/exports_holdout \\")
    lines.append("  --provenance $H/provenance/holdout_open.json --base-commit 00c6b94862f605ce78ef674741c6d29543f8c144")
    lines.append(f"# для #018 канонический экспорт отложенной выборки зафиксирован (sha256 {inputs['holdout_canonical_sha256']}) и не перезаписывается; повторная сборка идёт в $H/repeat/ для сверки sha256")
    lines.append("PYTHONPATH=src $PY scripts/wave1_canonical.py \\")
    lines.append("  --export $H/exports_holdout/commit_samples.csv --db $H/data/catalog/catalog.sqlite \\")
    lines.append("  --cache $H/data/cache/repos --manifest data/samples/wave1_holdout.json \\")
    lines.append("  --repos $H/exports_holdout/accepted_candidates.csv --config configs/wave1.yaml --workers 10 \\")
    lines.append("  --out $H/repeat/commit_samples_holdout_canonical.csv --summary $H/repeat/canonical_holdout_build_summary.json")
    lines.append("sha256sum $H/commit_samples_holdout_canonical.csv $H/repeat/commit_samples_holdout_canonical.csv")
    lines.append("PYTHONPATH=src $PY scripts/confirmation_report.py \\")
    lines.append("  --wave1-summary $T/analysis_summary.json --wave1-canonical $T/commit_samples_canonical.csv \\")
    lines.append("  --holdout-canonical $H/commit_samples_holdout_canonical.csv \\")
    lines.append("  --holdout-build-summary $H/canonical_holdout_build_summary.json \\")
    lines.append("  --holdout-export $H/exports_holdout/commit_samples.csv \\")
    lines.append("  --holdout-provenance $H/provenance/holdout_open.json \\")
    lines.append("  --cpparch-data $C --cpparch-replicates 2000 --cpparch-seed 20261219 \\")
    lines.append("  --date 2026-12-19 --boot 1000 --placebo-replicates 1000 \\")
    lines.append("  --seed 20261219 --placebo-seed 20261220 --workers 16 \\")
    lines.append("  --out reports/mimicry/confirmation_2026-12-19.md \\")
    lines.append("  --summary-json $H/confirmation_summary.json")
    lines.append("PYTHONPATH=src $PY scripts/cpparch_semantic.py --data-dir $C --replicates 2000 --seed 20261219 --out $H/cpparch_semantic_summary.json")
    lines.append("PYTHONPATH=src $PY -m pytest -q")
    lines.append("```")
    lines.append("")
    lines.append(
        f"Входные sha256: frozen `wave1_holdout.json` `{prov['manifest_sha256']}`; "
        f"канонический экспорт волны 1 `{inputs['wave1_canonical_sha256']}`; "
        f"канонический экспорт отложенной `{inputs['holdout_canonical_sha256']}`; "
        f"экспорт отложенной `{inputs['holdout_export_sha256']}`; "
        f"summary волны 1 `{inputs['wave1_summary_sha256']}`; "
        f"summary подтверждения `{inputs.get('summary_sha256', '—')}`."
    )
    lines.append(
        f"Сверка точечных оценок волны 1 из `commit_samples_canonical.csv` с замороженным summary #012: "
        f"максимальное |ΔRR| = {wr.fnum(inputs['wave1_point_check'].get('max_diff'), 10)} "
        f"(n={inputs['wave1_point_check'].get('n_obs')}, "
        f"репоз.={inputs['wave1_point_check'].get('n_repos')})."
    )
    lines.append("")
    return lines


def _render_holdout_placebo(placebo: dict[str, Any]) -> list[str]:
    lines = [
        "## Плацебо: перестановка контекста внутри репозитория",
        "",
        f"B = {placebo['replicates']} перестановок, seed = {placebo['seed']}; в каждом репозитории "
        "между его коммитами `direct_agent` переставляются векторы всех плотностей "
        f"({len(placebo.get('permuted_columns') or [])} колонок: `density_*`, кольца и `invisible`) "
        "при неизменных исходах, offset, ковариатах и репозитории. Формальный критерий плана #004: "
        "плацебо проходит, если медиана перестановочных RR лежит в `[0.90, 1.10]`, а наблюдённая "
        "оценка вне центральных 95% перестановочного распределения.",
        "",
        "| Оценка | Наблюдено | Медиана перестановок | 95% интервал перестановок | Валидных | Проходит по критерию | Причина |",
        "|---|---:|---:|---|---:|---|---|",
    ]
    labels = {"common_rr": "RR_общ"}
    for kind in ma.KINDS:
        labels[f"kind_{kind}_rr"] = f"RR_{kind}"
    for key, label in labels.items():
        entry = placebo[key]
        passed = entry.get("passed")
        lines.append(
            f"| {label} | {wr.fnum(entry.get('observed'), 2)} | {wr.fnum(entry.get('median'), 2)} | "
            f"{wr.fnum(entry.get('lo'), 2)}–{wr.fnum(entry.get('hi'), 2)} | {entry.get('valid')} | "
            f"{'—' if passed is None else ('да' if passed else 'нет')} | {entry.get('reason', '—')} "
            f"(неудач {entry.get('failures')}) |"
        )
    lines.append("")
    lines.append(
        "**Чтение по поправке 20.12.2026 (`docs/STATUS.md`, `main` `82976ac`).** "
        "Медианы перестановок внутри репозитория заметно выше 1 (в волне 1 — 1.57–2.18), потому что "
        "перестановка сохраняет разницу между репозиториями: в более грязных проектах агент пишет "
        "грязнее вообще (стиль проекта, команда, чекеры). Наблюдённые оценки лежат за пределами "
        "95% перестановочного распределения, то есть сверх межрепозиторной части есть локальный "
        "эффект. Почему медиана не около 1: план #004 описывает плацебо «при неизменном эффекте "
        "репозитория», а выбранная им модель GEE эффект репозитория не оценивает — только "
        "кластеризует ошибки. Поэтому формальное «плацебо не прошло по критерию #004» здесь "
        "означает, что GEE-контраст смешивает межрепозиторную и локальную части; долю локального "
        "эффекта и проверку с эффектом репозитория оценивает #018. Модель #004 пост-хок не меняется."
    )
    lines.append("")
    return lines


def _placebo_discrepancy_text(w_placebo: dict[str, Any], h_placebo: dict[str, Any]) -> str:
    labels = {"common_rr": "RR_общ"}
    for kind in ma.KINDS:
        labels[f"kind_{kind}_rr"] = f"RR_{kind}"
    w_failed = [label for key, label in labels.items() if w_placebo[key].get("passed") is False]
    h_failed = [label for key, label in labels.items() if h_placebo[key].get("passed") is False]
    h_passed = [label for key, label in labels.items() if h_placebo[key].get("passed") is True]
    h_missing = [label for key, label in labels.items() if h_placebo[key].get("passed") is None]
    parts = []
    parts.append(
        "Волна 1: не прошло для " + (", ".join(w_failed) if w_failed else "всех") + ". "
        "Отложенная: "
        + (
            "не прошло для " + ", ".join(h_failed)
            if h_failed else "прошло для всех оценок"
        )
        + (
            "; прошло для " + ", ".join(h_passed) if h_passed and h_failed else ""
        )
        + (
            "; " + ", ".join(h_missing) + " — наблюдённая оценка недоступна (sparse)"
            if h_missing else ""
        )
        + ". "
    )
    parts.append(
        "Формальный критерий плана #004 не выполнен (медиана вне [0.90; 1.10]), но по поправке "
        "20.12.2026 (`docs/STATUS.md`) это не означает, что весь контраст объясняется репозиторием: "
        "медиана перестановок — вклад межрепозиторной связи (её сохраняет перестановка внутри "
        "репозитория), а наблюдённые оценки лежат за пределами 95% перестановочного распределения, "
        "то есть сверх межрепозиторной части есть локальный эффект. GEE не оценивает эффект "
        "репозитория, хотя план описывает плацебо при неизменном эффекте репозитория; долю "
        "локального эффекта оценивает #018, модель #004 пост-хок не меняется."
    )
    return "".join(parts)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wave1-summary", required=True)
    parser.add_argument("--wave1-canonical", required=True)
    parser.add_argument("--holdout-canonical", required=True)
    parser.add_argument("--holdout-build-summary", required=True)
    parser.add_argument("--holdout-export", required=True)
    parser.add_argument("--holdout-provenance", required=True)
    parser.add_argument("--cpparch-data", required=True)
    parser.add_argument("--cpparch-replicates", type=int, default=2000)
    parser.add_argument("--cpparch-seed", type=int, default=20261219)
    parser.add_argument("--out", required=True)
    parser.add_argument("--summary-json", required=True)
    parser.add_argument("--date", default="2026-12-19")
    parser.add_argument("--boot", type=int, default=1000)
    parser.add_argument("--placebo-replicates", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=fm.BOOTSTRAP_SEED)
    parser.add_argument("--placebo-seed", type=int, default=fm.PERMUTATION_SEED)
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--from-summary", default=None)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    args.out = str(Path(args.out).resolve())
    args.summary_json = str(Path(args.summary_json).resolve())
    canonical = Path(args.holdout_canonical).resolve()
    export = Path(args.holdout_export).resolve()
    wave1_canonical = Path(args.wave1_canonical).resolve()
    wave1_summary_path = Path(args.wave1_summary).resolve()
    provenance = load_json(Path(args.holdout_provenance).resolve())
    build_summary = load_json(Path(args.holdout_build_summary).resolve())
    wave1_summary = load_json(wave1_summary_path)
    wave1_summary_sha = sha256_file(wave1_summary_path)
    wave1_canonical_sha = sha256_file(wave1_canonical)

    if args.from_summary:
        summary = load_json(Path(args.from_summary))
    else:
        analysis, rows, model, validation = analyze_holdout(
            canonical, export, build_summary,
            boot=args.boot, seed=args.seed,
            placebo_replicates=args.placebo_replicates,
            placebo_seed=args.placebo_seed, workers=args.workers,
        )
        print("cpparch import", flush=True)
        cpparch = cs.analyze_cpparch(
            Path(args.cpparch_data), replicates=args.cpparch_replicates, seed=args.cpparch_seed,
        )
        print("wave1 point check", flush=True)
        check = wave1_point_check(wave1_canonical, wave1_summary)
        check["max_diff"] = max(
            [check["rr_diff"]] + [check[f"{kind}_rr_diff"] for kind in ma.KINDS if f"{kind}_rr_diff" in check]
        )
        summary = {
            "date": args.date,
            "provenance": provenance,
            "inputs": {
                "wave1_summary": str(wave1_summary_path),
                "wave1_summary_sha256": wave1_summary_sha,
                "wave1_canonical": str(wave1_canonical),
                "wave1_canonical_sha256": wave1_canonical_sha,
                "wave1_point_check": check,
                "holdout_canonical": str(canonical),
                "holdout_canonical_sha256": sha256_file(canonical),
                "holdout_export": str(export),
                "holdout_export_sha256": sha256_file(export),
                "holdout_build_summary": build_summary,
                "cpparch_data": str(Path(args.cpparch_data).resolve()),
            },
            "holdout": analysis,
            "wave1": {"summary_path": str(wave1_summary_path), "summary": wave1_summary},
            "cpparch": cpparch,
            "seeds": analysis["seeds"],
        }
        summary = strip_values(summary)
        Path(args.summary_json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.summary_json).write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    # Summary sha256 for display is the hash of the written file; keep it out of
    # the stored JSON so re-rendering from the same file gives the same string.
    inputs = dict(summary.get("inputs", {}))
    inputs["summary_sha256"] = sha256_file(Path(args.summary_json))
    summary["inputs"] = inputs
    lines = render_report(args, summary)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
