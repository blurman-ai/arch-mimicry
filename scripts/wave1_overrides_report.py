#!/usr/bin/env python3
"""Render the #019 correction report for overrides and recalculated models."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Sequence

VERDICT = {
    "growth": "рост",
    "no_effect": "эффекта нет",
    "negative": "обратный эффект",
    "inconclusive": "не различается",
    None: "—",
}
KINDS = ("swallowed_error", "deep_if", "dep_cycle")


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _f(value: Any, digits: int = 2) -> str:
    if value is None:
        return "—"
    return f"{float(value):.{digits}f}"


def _ci(entry: dict[str, Any]) -> str:
    ci = entry.get("ci") or {}
    if "lo" not in ci or "hi" not in ci:
        return "—"
    return f"[{_f(ci['lo'])}; {_f(ci['hi'])}]"


def _delta(old: float | None, new: float | None, digits: int = 2) -> str:
    if old is None or new is None:
        return "—"
    return f"{new - old:+.{digits}f}"


def _row(label: str, old: dict[str, Any], new: dict[str, Any]) -> str:
    old_rr = old.get("rr")
    new_rr = new.get("rr")
    old_n = old.get("n_obs", "—")
    new_n = new.get("n_obs", "—")
    return (
        f"| {label} | {old_n} / {new_n} | "
        f"{old.get('events', '—')} / {new.get('events', '—')} | "
        f"{_f(old_rr)} {_ci(old)} | {_f(new_rr)} {_ci(new)} | "
        f"{_delta(old_rr, new_rr)} | "
        f"{VERDICT.get(old.get('verdict'), '—')} / {VERDICT.get(new.get('verdict'), '—')} |"
    )


def _repo_table(summary: dict[str, Any]) -> list[str]:
    lines = [
        "| Репозиторий | Строк до → после | Выбыло | Своих строк до → после | "
        "new_gross swallowed до → после | new_gross deep_if до → после | "
        "removed/touched swallowed до → после |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for repo in summary["repos"]:
        before = repo["outcomes_before"]
        after = repo["outcomes_after"]
        sw_old = before["new_gross_swallowed_error"]
        sw_new = after["new_gross_swallowed_error"]
        dp_old = before["new_gross_deep_if"]
        dp_new = after["new_gross_deep_if"]
        rt_old = (
            before["removed_swallowed_error"]
            + before["touched_existing_swallowed_error"]
        )
        rt_new = (
            after["removed_swallowed_error"]
            + after["touched_existing_swallowed_error"]
        )
        lines.append(
            f"| `{repo['full_name']}` (`{repo['repo_id']}`) | "
            f"{repo['rows_before']} → {repo['rows_after']} | {repo['rows_dropped']} | "
            f"{repo['added_own_lines_before']} → {repo['added_own_lines_after']} | "
            f"{sw_old} → {sw_new} | {dp_old} → {dp_new} | {rt_old} → {rt_new} |"
        )
    totals = summary["totals"]
    before = totals["outcomes_before"]
    after = totals["outcomes_after"]
    lines.append(
        f"| **Итого** | **{totals['rows_before']} → {totals['rows_after']}** | "
        f"**{totals['rows_dropped']}** | "
        f"**{totals['added_own_lines_before']} → {totals['added_own_lines_after']}** | "
        f"**{before['new_gross_swallowed_error']} → {after['new_gross_swallowed_error']}** | "
        f"**{before['new_gross_deep_if']} → {after['new_gross_deep_if']}** | "
        f"**{before['removed_swallowed_error'] + before['touched_existing_swallowed_error']} → "
        f"{after['removed_swallowed_error'] + after['touched_existing_swallowed_error']}** |"
    )
    return lines


def _model_012(summary: dict[str, Any], label: str) -> dict[str, Any]:
    return summary[label]


def render(args: argparse.Namespace) -> str:
    recalc = _load(Path(args.recalc))
    old_012 = _load(Path(args.old_012_summary))
    new_012 = _load(Path(args.new_012_summary))
    old_018 = _load(Path(args.old_018_summary))
    new_018 = _load(Path(args.new_018_summary))
    lines: list[str] = []
    lines.append("# Поправка #019: overrides фильтров своего кода и пересчёт волны 1 — 2026-12-20")
    lines.append("")
    lines.append(
        "**Что это.** Четыре проектных overrides из аудита #005 (`data/annotations/` не "
        "менялись) применены к пересчёту канонического экспорта волны 1; замороженные "
        "артефакты #012/#013/#018 сохранены, их исходные числа воспроизводятся прежними "
        "командами с `configs/wave1_2026-12-19.yaml`. Ниже — числа до и после и команды."
    )
    lines.append("")
    lines.append("## Overrides (configs/pilot.yaml и configs/wave1.yaml)")
    lines.append("")
    lines.append("| Репозиторий | Что классифицировано иначе | Категория | Причина |")
    lines.append("|---|---|---|---|")
    for repo, rules in sorted(recalc["overrides"].items()):
        for rule in rules:
            lines.append(
                f"| `{repo}` | `{rule['glob']}` | `{rule['category']}` | {rule['reason']} |"
            )
    lines.append("")
    lines.append("## Канонический экспорт и счётчики")
    lines.append("")
    lines.append(
        f"- Замороженный экспорт #012: `data/samples/wave1_commit_samples_canonical.csv`, "
        "sha256 `4a363bab3efba8a59c3d6f74d6fdb8a598aa3f025bd518b99c8047cabc849013` "
        f"({recalc['totals']['rows_before']} строк)."
    )
    lines.append(
        f"- Пересчёт с overrides: `data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv`, "
        f"sha256 `{recalc['output_sha256']}` ({recalc['totals']['rows_after']} строк; "
        f"выбыло {recalc['totals']['rows_dropped']}, изменено {recalc['totals']['rows_changed']}); "
        "в модели "
        f"{recalc['totals']['model_rows_before']} → {recalc['totals']['model_rows_after']} строк, "
        f"репозиториев {recalc['totals']['model_repos_before']} → {recalc['totals']['model_repos_after']}."
    )
    lines.append(
        f"- `added_own_lines`: {recalc['totals']['added_own_lines_before']} → "
        f"{recalc['totals']['added_own_lines_after']} "
        f"({recalc['totals']['added_own_lines_after'] - recalc['totals']['added_own_lines_before']:+d})."
    )
    lines.append(
        "- `edited_in_place` пересчитаны тем же правилом #018 (модель и правило не менялись): "
        "новых вхождений 3444 → 3436, `edited_in_place` 454 → 454 "
        "(`swallowed_error` 169/169, `deep_if` 285/285); изменились только счётчики "
        "`map-framework` (`new_occurrences` 2→1 и 2→1, `edited_in_place` 0) и выбыли 2 строки "
        "`scada-client`. Файл: `data/mimicry/wave1_main_edited_in_place_overrides_2026-12-20.csv`."
    )
    lines.append("")
    lines += _repo_table(recalc)
    lines.append("")
    lines.append(
        "Что изменилось: строки — записи `direct_agent` канонического экспорта; события — суммы "
        "`new_gross_*`, `removed_*`, `touched_existing_*` по этим строкам. "
        "`scada-client` потерял 2 коммита, где после фильтра `*_unittest.*` не осталось своих "
        "строк (`a2d8b22d…`, `38d622fc…`); `map-framework` потерял 3 новых `swallowed_error` "
        "и 5 новых `deep_if`, 2 `removed` и 2 `touched_existing` (`swallowed_error`), "
        "1 `removed` и 2 `touched_existing` (`deep_if`) — это дубли из `.map/**`. "
        "`hostinger/mcp` сохранил 0 событий, но `added_own_lines` упал 11833 → 6172 и "
        "`files_touched`/`touched_loc` уменьшились вдвое; `codex-editor` изменил только "
        "плотности `dir`/`repo` (таблицы данных убраны из своего кода)."
    )
    lines.append("")
    lines.append("## Модель #012 (GEE, план #004): до → после")
    lines.append("")
    lines.append("| Оценка | n до / после | Событий до / после | RR до [95% ДИ] | RR после [95% ДИ] | ΔRR | Вердикт до / после |")
    lines.append("|---|---:|---:|---|---|---:|---|")
    lines.append(_row("`RR_общ`", old_012["primary"]["common"], new_012["primary"]["common"]))
    for kind in KINDS:
        lines.append(_row(f"`{kind}`", old_012["primary"]["kinds"][kind],
                          new_012["primary"]["kinds"][kind]))
    lines.append("")
    lines.append(
        "Все числа модели #012 пересчитаны тем же скриптом и seed (B=1000/1000, "
        "20261219/20261220); полный summary — "
        "`data/mimicry/wave1_overrides_2026-12-20_analysis_summary.json`. "
        "Вердикты и порядок величин не изменились."
    )
    lines.append("")
    lines.append("## Модель #018 (внутри репозитория, без правок на месте): до → после")
    lines.append("")
    p_old = old_018["models"]["primary"]
    p_new = new_018["models"]["primary"]
    w_old = old_018["models"]["without_edited"]
    w_new = new_018["models"]["without_edited"]
    lines.append("| Оценка | n до / после | Событий до / после | RR до [95% ДИ] | RR после [95% ДИ] | ΔRR | Вердикт до / после |")
    lines.append("|---|---:|---:|---|---|---:|---|")
    lines.append(_row("`RR_общ` (FE)", p_old["common"], p_new["common"]))
    for kind in KINDS:
        lines.append(_row(f"`{kind}`", p_old["kinds"][kind], p_new["kinds"][kind]))
    lines.append(_row("`RR_общ` без правок", w_old["common"], w_new["common"]))
    for kind in KINDS:
        lines.append(_row(f"`{kind}` без правок", w_old["kinds"][kind],
                          w_new["kinds"][kind]))
    lines.append("")
    lines.append(
        f"- Строк в экспорте {new_018['inputs']['rows_total']}, в модели "
        f"{new_018['inputs']['model_rows']} в {new_018['inputs']['model_repos']} репозиториях; "
        f"исключено `touched_loc=0`: {new_018['inputs']['touched_loc_zero']}. "
        f"Размах общей части Q3−Q1: {_f(old_018['settings']['gap'], 3)} → "
        f"{_f(new_018['settings']['gap'], 3)} (общая часть и виды пересчитываются с новым "
        "размахом по основной выборке)."
    )
    lines.append(
        "- Правило `edited_in_place` и модель #018 не менялись; пересчитаны main-выборка и "
        "её модельные числа. Отложенная выборка #013 не затронута: в ней нет репозиториев "
        "с overrides, sha256 `16d7ac37108338cffbcfb2cf62b7db29288dfc9d49091fa2e08882a9601de6ce` "
        "совпадает при пересборке с новым конфигом, а её модель #018 и summary остаются "
        "прежними (числа отложенной в отчёте #018 без изменений)."
    )
    lines.append("")
    lines.append("## Команды повтора")
    lines.append("")
    lines.append("```bash")
    lines.append("W=/home/localadm/projects/arch-mimicry/data/corpora/wave1")
    lines.append("T=$W/canonical_012")
    lines.append("H=$W/holdout_013")
    lines.append("O=$W/canonical_overrides_2026-12-20")
    lines.append("PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python")
    lines.append("# 1. Канонический экспорт с overrides и сверка sha256 с git-копией")
    lines.append("PYTHONPATH=src $PY scripts/wave1_canonical.py \\")
    lines.append("  --export data/catalog/exports_wave1/commit_samples.csv \\")
    lines.append("  --db $W/data/catalog/catalog.sqlite --cache $W/data/cache/repos \\")
    lines.append("  --manifest data/samples/wave1_manifest.json \\")
    lines.append("  --repos data/catalog/exports_wave1/accepted_candidates.csv \\")
    lines.append("  --config configs/wave1.yaml --workers 10 \\")
    lines.append("  --out data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv \\")
    lines.append("  --summary $O/canonical_build_summary.json")
    lines.append("sha256sum data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv $O/commit_samples_canonical.csv")
    lines.append("# 2. Таблица до/после по строкам и событиям")
    lines.append("PYTHONPATH=src $PY scripts/wave1_overrides_recalc.py \\")
    lines.append("  --canonical $T/commit_samples_canonical.csv \\")
    lines.append("  --export data/catalog/exports_wave1/commit_samples.csv \\")
    lines.append("  --repos data/catalog/exports_wave1/accepted_candidates.csv \\")
    lines.append("  --cache $W/data/cache/repos --config configs/wave1.yaml \\")
    lines.append("  --out $O/commit_samples_canonical.csv \\")
    lines.append("  --summary data/mimicry/wave1_overrides_2026-12-20_recalc.json")
    lines.append("# 3. edited_in_place основной выборки с overrides")
    lines.append("PYTHONPATH=src $PY scripts/edited_in_place.py \\")
    lines.append("  --canonical data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv \\")
    lines.append("  --repos data/catalog/exports_wave1/accepted_candidates.csv \\")
    lines.append("  --cache $W/data/cache/repos --config configs/wave1.yaml \\")
    lines.append("  --out-dir $W/edited_in_place_018/main_edited_overrides \\")
    lines.append("  --out-counts data/mimicry/wave1_main_edited_in_place_overrides_2026-12-20.csv --workers 10")
    lines.append("# 4. Модель #018 на пересчитанной основной выборке")
    lines.append("PYTHONPATH=src $PY scripts/within_repo_report.py \\")
    lines.append("  --canonical data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv \\")
    lines.append("  --edited-counts data/mimicry/wave1_main_edited_in_place_overrides_2026-12-20.csv \\")
    lines.append("  --date 2026-12-20 --boot 1000 --placebo-replicates 1000 \\")
    lines.append("  --seed 20261219 --placebo-seed 20261220 --workers 16 \\")
    lines.append("  --expected-sha 798d968fb8edf2e3b8454b26a9ef5a82a4e59096cab4d71f59af9339bbde841e \\")
    lines.append("  --summary-json data/mimicry/within_repo_2026-12-20_main_summary_overrides.json \\")
    lines.append("  --out-md $O/within_repo_overrides.md")
    lines.append("# 5. Модель #012 на пересчитанном каноническом экспорте")
    lines.append("PYTHONPATH=src $PY scripts/wave1_mimicry_report.py \\")
    lines.append("  --canonical data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv \\")
    lines.append("  --wave1-export data/catalog/exports_wave1/commit_samples.csv \\")
    lines.append("  --pilot-export data/catalog/exports/commit_samples.csv \\")
    lines.append("  --build-summary $O/canonical_build_summary.json \\")
    lines.append("  --date 2026-12-20 --boot 1000 --placebo-replicates 1000 \\")
    lines.append("  --seed 20261219 --placebo-seed 20261220 --workers 16 \\")
    lines.append("  --out $O/wave1_overrides_full.md \\")
    lines.append("  --summary-json data/mimicry/wave1_overrides_2026-12-20_analysis_summary.json")
    lines.append("# 6. Отложенная выборка: пересборка с новым конфигом даёт тот же sha256 #013")
    lines.append("PYTHONPATH=src $PY scripts/wave1_canonical.py \\")
    lines.append("  --export $H/exports_holdout/commit_samples.csv --db $H/data/catalog/catalog.sqlite \\")
    lines.append("  --cache $H/data/cache/repos --manifest data/samples/wave1_holdout.json \\")
    lines.append("  --repos $H/exports_holdout/accepted_candidates.csv --config configs/wave1.yaml --workers 10 \\")
    lines.append("  --out $H/repeat/commit_samples_holdout_canonical.csv --summary $H/repeat/canonical_holdout_build_summary.json")
    lines.append("sha256sum $H/commit_samples_holdout_canonical.csv $H/repeat/commit_samples_holdout_canonical.csv")
    lines.append("PYTHONPATH=src $PY -m pytest -q")
    lines.append("```")
    lines.append("")
    return "\n".join(lines) + "\n"


def _parse() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--recalc", required=True)
    ap.add_argument("--old-012-summary", required=True)
    ap.add_argument("--new-012-summary", required=True)
    ap.add_argument("--old-018-summary", required=True)
    ap.add_argument("--new-018-summary", required=True)
    ap.add_argument("--out", required=True)
    return ap.parse_args()


def main() -> int:
    args = _parse()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(args), encoding="utf-8")
    print(str(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
