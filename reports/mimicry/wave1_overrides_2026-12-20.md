# Поправка #019: overrides фильтров своего кода и пересчёт волны 1 — 2026-12-20

**Что это.** Четыре проектных overrides из аудита #005 (`data/annotations/` не менялись) применены к пересчёту канонического экспорта волны 1; замороженные артефакты #012/#013/#018 сохранены, их исходные числа воспроизводятся прежними командами с `configs/wave1_2026-12-19.yaml`. Ниже — числа до и после и команды.

## Overrides (configs/pilot.yaml и configs/wave1.yaml)

| Репозиторий | Что классифицировано иначе | Категория | Причина |
|---|---|---|---|
| `alexsmn/scada-client` | `*_unittest.*` | `test` | unit tests named *_unittest.* (audit #005, tree ownt-010) |
| `azalio/map-framework` | `.map/**` | `generated` | installed copy of src/mapify_cli/templates/** (audit #005, tree ownt-008) |
| `genesis-ai-dev/codex-editor` | `src/utils/languageUtils.ts` | `data` | language table in code (audit #005, tree ownt-007) |
| `genesis-ai-dev/codex-editor` | `src/utils/ebible/ebibleCorpusUtils.ts` | `data` | bible corpus metadata table in code (audit #005, tree ownt-007) |
| `hostinger/mcp` | `src/**/*.js` | `generated` | compiled JS twin of same-name .ts (audit #005, tree ownt-004) |

## Канонический экспорт и счётчики

- Замороженный экспорт #012: `data/samples/wave1_commit_samples_canonical.csv`, sha256 `4a363bab3efba8a59c3d6f74d6fdb8a598aa3f025bd518b99c8047cabc849013` (5315 строк).
- Пересчёт с overrides: `data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv`, sha256 `798d968fb8edf2e3b8454b26a9ef5a82a4e59096cab4d71f59af9339bbde841e` (5313 строк; выбыло 2, изменено 51); в модели 4994 → 4992 строк, репозиториев 441 → 441.
- `added_own_lines`: 1275556 → 1268324 (-7232).
- `edited_in_place` пересчитаны тем же правилом #018 (модель и правило не менялись): новых вхождений 3444 → 3436, `edited_in_place` 454 → 454 (`swallowed_error` 169/169, `deep_if` 285/285); изменились только счётчики `map-framework` (`new_occurrences` 2→1 и 2→1, `edited_in_place` 0) и выбыли 2 строки `scada-client`. Файл: `data/mimicry/wave1_main_edited_in_place_overrides_2026-12-20.csv`.

| Репозиторий | Строк до → после | Выбыло | Своих строк до → после | new_gross swallowed до → после | new_gross deep_if до → после | removed/touched swallowed до → после |
|---|---:|---:|---:|---:|---:|---:|
| `genesis-ai-dev/codex-editor` (`739492572`) | 4 → 4 | 0 | 552 → 552 | 1 → 1 | 2 → 2 | 3 → 3 |
| `hostinger/mcp` (`964517869`) | 20 → 20 | 0 | 11833 → 6172 | 0 → 0 | 0 → 0 | 0 → 0 |
| `alexsmn/scada-client` (`1047563934`) | 20 → 18 | 2 | 3049 → 2025 | 0 → 0 | 0 → 0 | 0 → 0 |
| `azalio/map-framework` (`1071020840`) | 9 → 9 | 0 | 3416 → 2869 | 10 → 7 | 18 → 13 | 8 → 4 |
| **Итого** | **5315 → 5313** | **2** | **1275556 → 1268324** | **1431 → 1428** | **2013 → 2008** | **1281 → 1277** |

Что изменилось: строки — записи `direct_agent` канонического экспорта; события — суммы `new_gross_*`, `removed_*`, `touched_existing_*` по этим строкам. `scada-client` потерял 2 коммита, где после фильтра `*_unittest.*` не осталось своих строк (`a2d8b22d…`, `38d622fc…`); `map-framework` потерял 3 новых `swallowed_error` и 5 новых `deep_if`, 2 `removed` и 2 `touched_existing` (`swallowed_error`), 1 `removed` и 2 `touched_existing` (`deep_if`) — это дубли из `.map/**`. `hostinger/mcp` сохранил 0 событий, но `added_own_lines` упал 11833 → 6172 и `files_touched`/`touched_loc` уменьшились вдвое; `codex-editor` изменил только плотности `dir`/`repo` (таблицы данных убраны из своего кода).

## Модель #012 (GEE, план #004): до → после

| Оценка | n до / после | Событий до / после | RR до [95% ДИ] | RR после [95% ДИ] | ΔRR | Вердикт до / после |
|---|---:|---:|---|---|---:|---|
| `RR_общ` | 4994 / 4992 | 2957 / 2949 | 3.77 [3.13; 4.59] | 3.77 [3.13; 4.60] | +0.00 | рост / рост |
| `swallowed_error` | 4994 / 4992 | 1231 / 1228 | 3.86 [3.04; 5.17] | 3.87 [3.04; 5.18] | +0.00 | рост / рост |
| `deep_if` | 4994 / 4992 | 1677 / 1672 | 2.81 [2.21; 4.02] | 2.81 [2.21; 4.03] | +0.00 | рост / рост |
| `dep_cycle` | 4994 / 4992 | 49 / 49 | 2.33 [0.97; 4.20] | 2.34 [0.97; 4.20] | +0.01 | не различается / не различается |

Все числа модели #012 пересчитаны тем же скриптом и seed (B=1000/1000, 20261219/20261220); полный summary — `data/mimicry/wave1_overrides_2026-12-20_analysis_summary.json`. Вердикты и порядок величин не изменились.

## Модель #018 (внутри репозитория, без правок на месте): до → после

| Оценка | n до / после | Событий до / после | RR до [95% ДИ] | RR после [95% ДИ] | ΔRR | Вердикт до / после |
|---|---:|---:|---|---|---:|---|
| `RR_общ` (FE) | 4994 / 4992 | 2957 / 2949 | 2.38 [1.91; 3.05] | 2.38 [1.91; 3.06] | +0.00 | рост / рост |
| `swallowed_error` | 4994 / 4992 | 1231 / 1228 | 3.06 [2.10; 5.03] | 3.02 [2.09; 4.92] | -0.04 | рост / рост |
| `deep_if` | 4994 / 4992 | 1677 / 1672 | 1.74 [1.28; 2.52] | 1.73 [1.27; 2.50] | -0.01 | рост / рост |
| `dep_cycle` | 4994 / 4992 | 49 / 49 | 0.85 [0.07; 4.53] | 0.85 [0.07; 4.53] | +0.00 | не различается / не различается |
| `RR_общ` без правок | 4994 / 4992 | 2503 / 2495 | 2.02 [1.61; 2.62] | 2.02 [1.61; 2.63] | +0.00 | рост / рост |
| `swallowed_error` без правок | 4994 / 4992 | 1062 / 1059 | 2.74 [1.88; 4.48] | 2.70 [1.85; 4.34] | -0.04 | рост / рост |
| `deep_if` без правок | 4994 / 4992 | 1392 / 1387 | 1.55 [1.16; 2.25] | 1.54 [1.15; 2.22] | -0.01 | рост / рост |
| `dep_cycle` без правок | 4994 / 4992 | 49 / 49 | 0.85 [0.07; 4.53] | 0.85 [0.07; 4.53] | +0.00 | не различается / не различается |

- Строк в экспорте 5313, в модели 4992 в 441 репозиториях; исключено `touched_loc=0`: 321. Размах общей части Q3−Q1: 1.594 → 1.597 (общая часть и виды пересчитываются с новым размахом по основной выборке).
- Правило `edited_in_place` и модель #018 не менялись; пересчитаны main-выборка и её модельные числа. Отложенная выборка #013 не затронута: в ней нет репозиториев с overrides, sha256 `16d7ac37108338cffbcfb2cf62b7db29288dfc9d49091fa2e08882a9601de6ce` совпадает при пересборке с новым конфигом, а её модель #018 и summary остаются прежними (числа отложенной в отчёте #018 без изменений).

## Команды повтора

```bash
W=/home/localadm/projects/arch-mimicry/data/corpora/wave1
T=$W/canonical_012
H=$W/holdout_013
O=$W/canonical_overrides_2026-12-20
PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python
# 1. Канонический экспорт с overrides и сверка sha256 с git-копией
PYTHONPATH=src $PY scripts/wave1_canonical.py \
  --export data/catalog/exports_wave1/commit_samples.csv \
  --db $W/data/catalog/catalog.sqlite --cache $W/data/cache/repos \
  --manifest data/samples/wave1_manifest.json \
  --repos data/catalog/exports_wave1/accepted_candidates.csv \
  --config configs/wave1.yaml --workers 10 \
  --out data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv \
  --summary $O/canonical_build_summary.json
sha256sum data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv $O/commit_samples_canonical.csv
# 2. Таблица до/после по строкам и событиям
PYTHONPATH=src $PY scripts/wave1_overrides_recalc.py \
  --canonical $T/commit_samples_canonical.csv \
  --export data/catalog/exports_wave1/commit_samples.csv \
  --repos data/catalog/exports_wave1/accepted_candidates.csv \
  --cache $W/data/cache/repos --config configs/wave1.yaml \
  --out $O/commit_samples_canonical.csv \
  --summary data/mimicry/wave1_overrides_2026-12-20_recalc.json
# 3. edited_in_place основной выборки с overrides
PYTHONPATH=src $PY scripts/edited_in_place.py \
  --canonical data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv \
  --repos data/catalog/exports_wave1/accepted_candidates.csv \
  --cache $W/data/cache/repos --config configs/wave1.yaml \
  --out-dir $W/edited_in_place_018/main_edited_overrides \
  --out-counts data/mimicry/wave1_main_edited_in_place_overrides_2026-12-20.csv --workers 10
# 4. Модель #018 на пересчитанной основной выборке
PYTHONPATH=src $PY scripts/within_repo_report.py \
  --canonical data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv \
  --edited-counts data/mimicry/wave1_main_edited_in_place_overrides_2026-12-20.csv \
  --date 2026-12-20 --boot 1000 --placebo-replicates 1000 \
  --seed 20261219 --placebo-seed 20261220 --workers 16 \
  --expected-sha 798d968fb8edf2e3b8454b26a9ef5a82a4e59096cab4d71f59af9339bbde841e \
  --summary-json data/mimicry/within_repo_2026-12-20_main_summary_overrides.json \
  --out-md $O/within_repo_overrides.md
# 5. Модель #012 на пересчитанном каноническом экспорте
PYTHONPATH=src $PY scripts/wave1_mimicry_report.py \
  --canonical data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv \
  --wave1-export data/catalog/exports_wave1/commit_samples.csv \
  --pilot-export data/catalog/exports/commit_samples.csv \
  --build-summary $O/canonical_build_summary.json \
  --date 2026-12-20 --boot 1000 --placebo-replicates 1000 \
  --seed 20261219 --placebo-seed 20261220 --workers 16 \
  --out $O/wave1_overrides_full.md \
  --summary-json data/mimicry/wave1_overrides_2026-12-20_analysis_summary.json
# 6. Отложенная выборка: пересборка с новым конфигом даёт тот же sha256 #013
PYTHONPATH=src $PY scripts/wave1_canonical.py \
  --export $H/exports_holdout/commit_samples.csv --db $H/data/catalog/catalog.sqlite \
  --cache $H/data/cache/repos --manifest data/samples/wave1_holdout.json \
  --repos $H/exports_holdout/accepted_candidates.csv --config configs/wave1.yaml --workers 10 \
  --out $H/repeat/commit_samples_holdout_canonical.csv --summary $H/repeat/canonical_holdout_build_summary.json
sha256sum $H/commit_samples_holdout_canonical.csv $H/repeat/commit_samples_holdout_canonical.csv
PYTHONPATH=src $PY -m pytest -q
```

