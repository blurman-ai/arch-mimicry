# [INFRA][DATA] Корпус волны 1 из `tmp/` в постоянное место и в git; учёт диска по всем корпусам

**Created:** 2026-12-20
**Started:** 2026-12-20
**Finished:** 2026-12-20
**Status:** completed
**Module:** DATA / `budget.py`, `status.py`, `data/`
**Priority:** critical
**Difficulty:** S
**Blocks:** воспроизводимость #012/#013/#018 из git, пакет #014
**Blocked by:** — (не трогать каталоги, которые читают работающие подсессии, до их сведения)
**Related:** #006, #012, #013, #016

## Что не так (замер 20.12.2026)

- Отчёт #012 построен на `tmp/wave2_006/data/catalog/exports_wave1/commit_samples.csv` и
  `tmp/wave1_012/commit_samples_canonical.csv`; БД корпуса — `tmp/wave2_006/data/catalog/catalog.sqlite`.
  В git этого нет; правило `~/projects/AGENTS.md`: «результат, который нельзя потерять, в
  `tmp/` не живёт». Из git отчёт #012 не воспроизвести.
- Клоны: `tmp/wave2_006/data/cache` 7,4 ГБ, `tmp/wave1_013` 2,2 ГБ, `data/cache` 1,2 ГБ —
  около 10,8 ГБ при лимите 20 ГБ. `archmimicry status` показывает 0,98 ГБ: бюджет считает
  только `data/cache`, отказ в новом клоне при превышении по корпусам в `tmp/` не сработает.

## Scope

1. Компактные экспорты волны 1 — в git: `data/catalog/exports_wave1/` (CSV/JSONL таблиц, как у
   пилота), канонический экспорт #012 и отложенный #013 — в `data/samples/` или
   `data/catalog/`, с sha256 в манифестах. Большие файлы — сжатыми; БД и клоны в git не идут.
2. БД и клоны волны 1 — в постоянное место вне `tmp/` (например `data/corpora/wave1/`), пути в
   отчётах #012/#013 и скриптах — на него; старые пути в `tmp/` удалить после сверки sha256.
3. Бюджет диска считает все корпуса проекта (`data/cache`, `data/corpora/*`, временные
   клоны в `tmp/`), `status` показывает разбивку; тест на отказ при превышении с учётом
   нескольких корпусов.
4. **Ошибки фильтров своего кода** (аудит #005, 4 из 10 деревьев): overrides с записью в
   журнал и тестами — `src/**/*.js` при одноимённом `.ts` → generated (`hostinger/mcp`);
   `src/utils/languageUtils.ts`, `src/utils/ebible/ebibleCorpusUtils.ts` → data (`codex-editor`);
   `.map/**` как установленная копия `src/mapify_cli/templates/**` → generated
   (`map-framework`, сейчас двойной счёт строк и долга); суффикс `*_unittest.*` → test
   (`scada-client`). Оценить, сколько строк и событий волны 1 это меняет, и пересчитать затронутое.
5. Удалить дубли клонов (`tmp/wave1_013` держит копии 126 репозиториев из `tmp/wave2_006`),
   если они не нужны после #013.

## Acceptance

1. Отчёт #012 пересобирается из git + постоянного каталога корпуса командой из отчёта; sha256
   совпадают.
2. `status` показывает реальную занятость по всем корпусам; тест бюджета зелёный.
3. В `tmp/` не осталось ничего, на что ссылаются отчёты.

## Done

- **Корпус перенесён в `data/corpora/wave1/` (вне git, `data/corpora/` в `.gitignore`):**
  - `data/corpora/wave1/` — бывший `tmp/wave2_006` (БД `data/catalog/catalog.sqlite` sha256
    `f9eeab4ab894fbcf8511cab6ba584eab30b986761482d5a5a98129a60f0e42a6`, экспорт
    `data/catalog/exports_wave1/`, 468 клонов main в `data/cache/repos`);
  - `canonical_012/` — бывший `tmp/wave1_012` (`commit_samples_canonical.csv` sha256
    `4a363bab3efba8a59c3d6f74d6fdb8a598aa3f025bd518b99c8047cabc849013`, summary);
  - `holdout_013/` — бывший `tmp/wave1_013` (открытая БД sha256
    `3bae0bc49a9e4dfd77ca569840d5dcceeeb7e9a07b7ee967c5e9430eb85d5c40`, `exports_holdout/`,
    канонический экспорт `16d7ac37108338cffbcfb2cf62b7db29288dfc9d49091fa2e08882a9601de6ce`,
    126 клонов с догруженными promisor-объектами, provenance, logs);
  - `edited_in_place_018/` — бывший `tmp/wave3_018` (полные вхождения/логи #018, 4,6 МБ);
  - `canonical_overrides_2026-12-20/` — пересчёт с overrides #019.
  Все файлы вне клонов сверены sha256 до/после переноса (39/22/16/30 файлов, расхождений 0);
  `tmp/wave2_006`, `tmp/wave1_012`, `tmp/wave1_013`, `tmp/wave3_018` удалены. `tmp/wave3_020` и
  `tmp/wave3_011*` других задач не тронуты.
- **Дубли клонов.** Тест `edited_in_place` отложенной выборки на клонах из `tmp/wave2_006`
  упал с `could not fetch ... from promisor remote`: в `tmp/wave1_013` лежали не просто копии,
  а копии с догруженными объектами (1,92 ГиБ против 1,48 ГиБ у исходных 126). Поэтому удалены
  дублирующие 126 клонов из основного кеша `data/corpora/wave1/data/cache/repos` (осталось 468
  main), а расширенные 126 оставлены в `holdout_013/data/cache/repos`; освобождено ~1,48 ГиБ.
  После переноса `edited_in_place --holdout` с новыми путями отработал без ошибок и дал тот же
  sha256 счётчиков `e75512e7…`; `wave1_canonical.py` с новым конфигом на отложенной дал тот же
  sha256 `16d7ac…`. Размер `data/corpora/wave1` — 8,5 ГБ по `du` (7,487 GiB по `dir_size_bytes`),
  `data/cache` — 2,2 ГБ по `du` (1,767 GiB).
- **Компактные экспорты в git:**
  - `data/catalog/exports_wave1/`: `accepted_candidates.csv`, `commit_samples.csv` (без сжатия),
    `repos.csv.gz`, `measurements.jsonl.gz`, `file_classifications.csv.gz` (gzip -n), всего ~12 МБ;
    `MANIFEST.json` — sha256 сжатых и несжатых файлов, байты, источник. sha256 несжатых
    совпадают с `reports/discovery/wave1_2026-12-19.md`.
  - `data/samples/`: `wave1_commit_samples_canonical.csv` (sha `4a363bab…`, 5315 строк),
    `wave1_commit_samples_holdout_canonical.csv` (sha `16d7ac37…`, 1330 строк),
    `wave1_commit_samples_canonical_overrides_2026-12-20.csv` (sha `798d968f…`, 5313 строк);
    `wave1_canonical_manifest.json` — sha256, строки, `touched_loc=0`, config/источник.
  - `data/corpora/*`, `catalog.sqlite`, клоны в git не входят.
  - Воспроизведение из git + постоянного корпуса: `wave1_canonical.py` с
    `configs/wave1_2026-12-19.yaml` на `$W` даёт sha `4a363bab3efba8a59c3d6f74d6fdb8a598aa3f025bd518b99c8047cabc849013`
    (сверено с git-копией); `wave1_mimicry_report.py --from-summary $T/analysis_summary.json`
    рендерит прежние числа; полный пересчёт с overrides — отдельный отчёт и summary.
- **Бюджет диска.** `budget.py`: `corpus_paths`/`used_bytes`/`disk_status` считают `data/cache`,
  `data/corpora/*` и `tmp/wave*` (вложенный путь не считается дважды), `check_budget`,
  `reserve_budget`, `prune_cache` используют общий итог; `background._disk_headroom_error` и
  `screening._clone_and_analyze` проверяют общий итог. `status` печатает разбивку `corpus ...`.
  Команда `PYTHONPATH=src tmp/venv/bin/python -m archmimicry --config configs/pilot.yaml status`
  (из основной копии; в worktree нет `data/catalog/catalog.sqlite` и `data/cache`) показывает
  **9.774 GiB / 20.0 GiB (48.87%)** на финальной проверке (`data/cache` растёт от таймера #016): `data/corpora/wave1` 7.488 GiB, `data/cache` 1.842 GiB,
  остальное — `tmp/wave*` других задач. Тесты: новый `tests/test_budget.py` (разбивка, отказ
  при превышении из-за других корпусов, отсутствие двойного счёта вложенного кеша).
- **Overrides 4 ошибок фильтров** (`configs/pilot.yaml` и `configs/wave1.yaml`; замороженная
  копия без overrides — `configs/wave1_2026-12-19.yaml`; `data/annotations/*` не менялись):
  - `hostinger/mcp`: `src/**/*.js` → `generated` (скомпилированные двойники `.ts`, проверено:
    у всех 40 `src/**/*.js` есть одноимённый `.ts`);
  - `genesis-ai-dev/codex-editor`: `src/utils/languageUtils.ts` и
    `src/utils/ebible/ebibleCorpusUtils.ts` → `data` (таблицы в коде);
  - `azalio/map-framework`: `.map/**` → `generated` (установленная копия
    `src/mapify_cli/templates/map/**`, 36 файлов совпадают);
  - `alexsmn/scada-client`: `*_unittest.*` → `test`.
  `wave1_canonical.py` при непустых overrides для затронутых репозиториев пересчитывает
  `added_own_lines`, `files_touched`, `touched_loc`, исходы счётчика и плотности (тем же
  кодом, что `commits._compute_commit`, без сети); строки без своих строк после фильтра
  выбывают. `sampling_fingerprint` включает overrides (для пустых overrides исторический
  `3f38f9a35f7d67c5` сохранён) — новая выборка не возьмёт старый кеш. Тесты в
  `tests/test_owncode.py` и `tests/test_wave1_canonical.py`.
- **Пересчёт волны 1 (до → после):** канонический экспорт main `4a363bab…` → `798d968f…`:
  строк 5315 → 5313 (выбыли 2 коммита `scada-client` без своих строк: `a2d8b22d…`, `38d622fc…`;
  изменено 51 строка), в модели 4994 → 4992 строки, репозиториев 441 → 441, событий
  `new_gross_total` 2957 → 2949. `added_own_lines` 1 275 556 → 1 268 324 (−7 232).
  По репозиториям: `hostinger/mcp` 11833 → 6172 своих строк (события 0→0, изменились
  `files_touched`/`touched_loc`/плотности); `scada-client` 3049 → 2025, строк 20→18;
  `codex-editor` 552 → 552, изменились только плотности `dir`/`repo`; `map-framework`
  3416 → 2869, новых `swallowed_error` 10→7, `deep_if` 18→13, `removed` swallowed 4→2,
  `deep_if` 3→2, `touched_existing` swallowed 4→2, `deep_if` 5→3 (дубли `.map/**`).
  Итого по всем строкам: `new_gross_swallowed_error` 1431→1428, `new_gross_deep_if` 2013→2008,
  `removed_swallowed_error` 832→830, `removed_deep_if` 1041→1040,
  `touched_existing_swallowed_error` 449→447, `touched_existing_deep_if` 733→731; `dep_cycle`
  без изменений (54/49).
  `edited_in_place` пересчитаны тем же правилом #018: вхождений 3444 → 3436, `edited_in_place`
  454 → 454 (169/285 без изменений), счётчики изменились только у двух строк `map-framework`
  и выбыли 2 строки `scada-client`; новые счётчики —
  `data/mimicry/wave1_main_edited_in_place_overrides_2026-12-20.csv` (sha `fe72d204…`).
  Сводка пересчёта — `data/mimicry/wave1_overrides_2026-12-20_recalc.json`.
- **Модели после overrides:**
  - **#018** (то же правило `edited_in_place` и та же модель, main): строк 4994→4992, событий
    2957→2949; `RR_общ` 2.38 [1.91; 3.05] → 2.38 [1.91; 3.06] (рост); `swallowed_error`
    3.06 [2.10; 5.03] → **3.02 [2.09; 4.92]** (рост); `deep_if` 1.74 [1.28; 2.52] →
    **1.73 [1.27; 2.50]** (рост); `dep_cycle` 0.85 [0.07; 4.53] без изменений (не
    различается); без правок на месте `RR_общ` 2.02 [1.61; 2.62] → 2.02 [1.61; 2.63],
    `swallowed_error` 2.74 [1.88; 4.48] → 2.70 [1.85; 4.34], `deep_if` 1.55 [1.16; 2.25] →
    1.54 [1.15; 2.22]. Вердикты те же. Summary —
    `data/mimicry/within_repo_2026-12-20_main_summary_overrides.json`. Отложенная выборка #013
    не затронута: в ней нет репозиториев с overrides, sha256 `16d7ac…` не меняется, её
    модель/summary и числа — прежние (проверено повторным `within_repo_report.py --holdout`).
  - **#012** (GEE, план #004, main): `RR_общ` 3.77 [3.13; 4.59] → 3.77 [3.13; 4.60];
    `swallowed_error` 3.86 [3.04; 5.17] → 3.87 [3.04; 5.18];
    `deep_if` 2.81 [2.21; 4.02] → 2.81 [2.21; 4.03]; `dep_cycle` 2.33 [0.97; 4.20] →
    2.34 [0.97; 4.20]; вердикты не изменились. Summary —
    `data/mimicry/wave1_overrides_2026-12-20_analysis_summary.json` (B=1000/1000,
    seed 20261219/20261220).
  - Отдельная поправка с числами до/после и командами:
    `reports/mimicry/wave1_overrides_2026-12-20.md`; в отчётах #012 и #018 — ссылка на неё,
    исходные таблицы сохранены как замороженные. Правило `edited_in_place` и модель #018 не
    менялись; пересчитаны main-канонический экспорт, счётчики, модели #012/#018 и их summary.
- **Пути и проверки.** В `reports/` (включая `#012/#013/#018`, discovery/audit/semantic/jev),
  `scripts/`, `docs/`, `data/` (кроме `data/annotations/*` — не менялись по условию) не осталось
  ссылок на `tmp/wave2_006`, `tmp/wave1_012`, `tmp/wave1_013`, `tmp/wave3_018`:
  `grep -rn "tmp/wave2_006\|tmp/wave1_012\|tmp/wave1_013\|tmp/wave3_018" reports scripts docs data AGENTS.md | grep -v data/annotations/`
  пуст. Команды #018 с новыми путями проверены: `edited_in_place --holdout` — sha `e75512e7…`
  (совпал), `within_repo_report.py --holdout` — модели совпали с замороженным summary (`models` и `edited_in_place` равны; отличается только `workers` 4 против 12), ошибок 0.
  Полный `PYTHONPATH=src tmp/venv/bin/pytest -q` (TMPDIR задан) — **195 passed**.
  Журнал: `docs/journal/JOURNAL.md` (запись 20.12.2026 о #019).

## Changed files

| File | Change |
|---|---|
| `configs/pilot.yaml`, `configs/wave1.yaml` | 4 проектных overrides (#019) |
| `configs/wave1_2026-12-19.yaml` | Замороженная копия конфига без overrides для повтора #012/#013 |
| `src/archmimicry/budget.py` | `corpus_paths`/`used_bytes`: `data/cache`, `data/corpora/*`, `tmp/wave*`; общий учёт в `check_budget`/`reserve_budget`/`prune_cache`, разбивка в `disk_status` |
| `src/archmimicry/status.py` | Печать разбивки корпусов в `disk` |
| `src/archmimicry/background.py`, `screening.py` | Проверка лимита по общему `used_bytes(cfg)` |
| `src/archmimicry/commits.py` | `sampling_fingerprint` учитывает непустые overrides (исторический fingerprint пустых сохранён) |
| `src/archmimicry/semantic/runner.py`, `sampling.py` | Пути корпуса на `data/corpora/wave1` |
| `scripts/wave1_canonical.py` | Пересчёт `added_own_lines`/исходов для репозиториев с overrides (офлайн, тем же кодом) |
| `scripts/wave1_overrides_recalc.py` | Новый: сводка до/после по строкам, событиям, репозиториям |
| `scripts/wave1_overrides_report.py` | Новый: генератор поправки `reports/mimicry/wave1_overrides_2026-12-20.md` |
| `scripts/wave1_mimicry_report.py`, `within_repo_report.py`, `confirmation_report.py`, `new_occurrence_inputs.py`, `wave1_holdout_open.py` | Пути постоянного корпуса, команды повтора, `--config configs/wave1_2026-12-19.yaml` для замороженных прогонов |
| `tests/test_budget.py` | Новый: разбивка по корпусам, отказ при превышении, без двойного счёта |
| `tests/test_owncode.py`, `tests/test_wave1_canonical.py` | Тесты overrides 4 деревьев, fingerprint, пересчёта только своих файлов |
| `data/catalog/exports_wave1/*` | Компактные экспорты волны 1 (3 `.gz` + 2 CSV) и `MANIFEST.json` |
| `data/samples/wave1_*canonical*` | Замороженные canonical #012/#013, пересчёт с overrides, `wave1_canonical_manifest.json` |
| `data/mimicry/wave1_main_edited_in_place_overrides_2026-12-20.csv`, `wave1_overrides_2026-12-20_recalc.json`, `within_repo_2026-12-20_main_summary_overrides.json` | Компактные результаты пересчёта #019 |
| `data/mimicry/within_repo_2026-12-20_{main,holdout}_summary.json` | Обновлены пути canonical на постоянный корпус |
| `reports/mimicry/wave1_overrides_2026-12-20.md` | Новая поправка: overrides, строки/события, модели #012/#018 до/после, команды |
| `reports/mimicry/wave1_2026-12-19.md`, `within_repo_2026-12-20.md`, `confirmation_2026-12-19.md` | Пути на постоянный корпус, ссылки на поправку #019; числа заморожены |
| `reports/discovery/wave1_2026-12-19.md`, `audit_2026-12.md`, `reports/mimicry/semantic_layer_2026-12-19.md`, `jev_prefilter_2026-12-19.md` | Пути, sha сжатых экспортов, пометка overrides #019 |
| `docs/STATUS.md`, `docs/journal/HANDOFF.md`, `docs/journal/JOURNAL.md` | Данные/бюджет/overrides, запись в журнал |
| `AGENTS.md`, `.gitignore` | Постоянный корпус и бюджет; `/data/corpora/` вне git |
| `backlog/wip/019_crt_wave1_data_and_disk_accounting.md` | Задача перенесена в `wip/`, Started/Finished/Status, Done |
| `backlog/completed/{006,012,013}.md`, `backlog/future/002*.md`, `backlog/wip/018*.md` | Обновлены пути `tmp/wave*` на постоянный корпус |

## Решения (приняты самостоятельно)

| Решение | Почему |
|---|---|
| Постоянный корпус — `data/corpora/wave1/` с вложенными `canonical_012/`, `holdout_013/`, `edited_in_place_018/`, `canonical_overrides_2026-12-20/` | Сохраняет относительные пути `data/catalog/...`, `data/cache/repos` внутри рабочей копии `W` и отделяет клоны от git |
| В git — компактные таблицы: малые без сжатия, 3 крупные `.gz`; sha256 несжатых в `MANIFEST.json` | 60 МБ CSV в git не нужны; команды повтора имеют `commit_samples.csv`/`accepted_candidates.csv` без распаковки, остальные проверяются по sha |
| Оставлены оба канонических экспорта: замороженный `4a363bab…` и пересчёт с overrides `798d968f…`; конфиг без overrides — `configs/wave1_2026-12-19.yaml` | Замороженные отчёты #012/#013/#018 воспроизводятся с прежними sha; пересчёт #019 не переписывает историю |
| Удалены дубли 126 клонов из `data/cache/repos` (W), оставлены 126 расширенных в `holdout_013/data/cache/repos` | Исходные клоны W не проходят `edited_in_place` (нет promisor-объектов), а расширенные нужны #013/#018; локальный тест подтвердил ошибку W и успех H |
| Overrides — в обоих конфигах (`pilot.yaml` и `wave1.yaml`), с причиной и ссылкой на дерево аудита; `sampling_fingerprint` меняется при непустых overrides | Единое правило для будущих выборок и чистый контур: старый кеш сэмплирования не маскирует новый фильтр; пустой конфиг сохраняет исторический fingerprint |
| Для `hostinger/mcp` override по пути `src/**/*.js` (без проверки наличия `.ts` в момент классификации) | Проверено по дереву: все 40 `src/**/*.js` имеют одноимённый `.ts`; путь файла — единственный вход `classify_file` |
| Пересчёт #018 — только main; отложенная #013 не пересчитывается | В отложенной выборке нет репозиториев с overrides; sha256 её экспорта и счётчиков совпадает, модель зарегистрирована с размахом 1.594 до #019 |
| Строки `scada-client` без своих строк после фильтра выбывают из экспорта | Так же работает сэмплирование (`added_own_lines > 0`); иначе логарифм offset не определён |

## Что опровергнуто / тупики

- **«Копии 126 клонов в `tmp/wave1_013` — просто дубли, можно удалить их» — нет.**
  `edited_in_place --holdout` на клонах из `tmp/wave2_006` падал: `warning: lazy fetching
  disabled ... could not fetch ... from promisor remote`. В `wave1_013` 126 клонов — копии с
  догруженными promisor-объектами (1,92 ГиБ против 1,48 ГиБ). Удалены дубли из W, H оставлен;
  `edited_in_place --holdout` на H проходит с прежним sha256 `e75512e7…`.
- **`wave1_canonical.py` без правки исходов не исправляет двойной счёт долга.** Применение
  overrides только к плотностям оставляло `new_gross`/`removed` от старых файлов; поэтому
  пересчёт исходов и `added_own_lines` для затронутых репозиториев встроен в скрипт и сверен
  на замороженном конфиге: 53/53 строк совпали со старым каноническим экспортом.
- **`data/annotations/*` не менялись** (прямое требование #019), поэтому две README и
  `semantic_2026-12-19/subsample_manifest.json` в `data/annotations/` сохраняют исторические
  ссылки на `tmp/`; это входы разметки, живые команды их не используют.

## Открытые вопросы / что осталось

1. Свести ветку `feat/019-wave1-data-and-disk` в `main` (push/PR/merge не делались);
   постоянный каталог `data/corpora/wave1/` уже лежит в основной копии вне git.
2. `tmp/` других задач (`wave3_011*`, `wave3_020`, `wave2_016`, `wave3_002`, ...) не удалялись;
   их ссылки в отчётах #011/#016/#020 остаются в силе.
3. Полный `wave1_mimicry_report.py` на замороженном экспорте не перезапускался заново (числа
   и summary #012 проверены рендером из сохранённого summary и пересборкой canonical с тем же
   sha256 `4a363bab…`); полный пересчёт с overrides выполнен и сохранён в
   `data/mimicry/wave1_overrides_2026-12-20_analysis_summary.json`.
