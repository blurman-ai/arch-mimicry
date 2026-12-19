# [RESEARCH][CORPUS] Добор C++ и расширение корпуса по расчёту мощности

**Created:** 2026-12-19
**Started:** 2026-12-19
**Finished:** 2026-12-19
**Deadline:** 2027-01-08
**Milestone:** M1 — корпус и дешёвые проверки
**Status:** completed
**Module:** DISCOVERY / SCREEN / SELECT / SAMPLE
**Priority:** critical
**Difficulty:** L
**Blocks:** #012, #013
**Blocked by:** #003 (счётчик), #004 (сколько нужно)
**Related:** #001 Next steps п. 1; постановка §8

## Goal

Довести выборку агентских коммитов до размера, который #004 назвал достаточным для
общей и видовой частей гипотезы, и закрыть дыру C++ (5 из 20). Новая выборка — новый замороженный
манифест, пилотный остаётся как есть.

## Context

После #001: 85 репозиториев (`ts_js` 40, `python` 40, `cpp` 5), 953 прямых агентских
коммита. В каталоге 3397 кандидатов не проскринированы. Диск занят на 0,8–1 ГБ из 20 ГБ.
Поиск сделал всего 50 запросов к API. Ограничение не в ресурсах, а в C++-кандидатах с
агентскими коммитами.

## Scope

1. C++: новые поисковые стратегии (CMake-приложения, игры, embedded, desktop, Qt) и
   проверка оставшихся C++-кандидатов. Определения видов не ослаблять. Дыра остаётся
   дырой — в отчёте.
2. Расширение до размера из #004 с потолком агентских коммитов на репозиторий (не
   наращивать одним проектом). Немаркированные коммиты после события в основную выборку
   — только если #015 подтвердит атрибуцию, отдельным срезом с поправкой на примесь.
3. **Отложенная выборка для #013**: заранее отделить случайные 25 % новых репозиториев
   по seed, не открывать их исходы до M3.
4. Манифест `data/samples/wave1_manifest.{json,csv}` с правилом, версией, seed и
   отложенной частью. Диск — в пределах 20 ГБ, статус в отчёте.

## Acceptance

1. Число репозиториев и агентских коммитов по языкам не меньше расчёта #004, либо
   записано, почему не набралось.
2. Отложенная часть заморожена отдельно; её исходы не посчитаны.
3. Идемпотентный повтор: `discover`/`select`/`sample`/`export` дают те же sha256.

## Расчёт мощности #004 (19.12.2026)

Повтор:
`PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python scripts/power_sim.py --reps 200 --seed 20261219 --workers 8 --out tmp/power_sim_2026-12-19.json`

Цель — мощность 0,8 при односторонней α = 0,025 (95% ДИ выше 1), эффект RR = 1,5
(между квартилями дозы `log1p(плотность)` для общей части; диагональ против соседних
клеток для видовой). Симуляция на эмпирических распределениях пилота: 85
репозиториев, 953 прямых агентских коммита, 11,21 коммита на репозиторий; базовые
ставки `new_gross` на чистых коммитах (0,333 / 0,564 / 0,055 на 1000 строк для
`swallowed_error` / `deep_if` / `dep_cycle`), положительные плотности по
`screen_bundle`. Исходы в репликах пуассоновские (`theta=1e6`), междурепозиторный
разброс σ=0 по моменту пилота; момент θ чистых коммитов 0,368. Это ориентир:
после #003 базовые ставки и разброс нужно пересчитать тем же скриптом
(`--theta`, `--sigma`).

| Часть / вид | Мощность на сетке | Нужно репозиториев | Нужно агентских коммитов |
|---|---|---:|---:|
| Общая (квартили дозы) | 5: 0,565; 10: 0,81; 15: 0,91; 20: 0,95 | **10** | **≈109** |
| `deep_if` | 170: 0,34; 680: 0,77; 1360: 0,97; 2720: 1,00 | **755** | **≈8460** |
| `swallowed_error` | 170: 0,15; 680: 0,335; 1360: 0,59; 2720: 0,905 | **2159** | **≈24 205** |
| `dep_cycle` | 680: 0,13; 1360: 0,155; 2720: 0,225 | выше сетки (>2720) | выше сетки (>30 496) |

Нерешённые подгонки считаются неотклонениями. Для `dep_cycle` на пилоте всего 6
чистых событий (0,055 на 1000 строк), поэтому мощность 0,8 в разумном корпусе не
достигается: вид остаётся описательным или ждёт более частых видов #007. Для C++
в пилоте 0 чистых событий по всем видам — отдельную оценку по языку пилот не даёт,
квоту C++ нужно пересчитать после #003. Чтобы закрыть общую часть и два вида,
нужно не меньше **2159 репозиториев и ≈24 205 агентских коммитов** по смеси пилота;
это много больше пилотных 85/953 и требует проверки диска 20 ГБ и достижимости
кандидатов.

## Пересчёт мощности после #003 (19.12.2026)

Повтор: `PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python scripts/power_sim.py --export /home/localadm/projects/arch-mimicry/tmp/wave2_006/data/catalog/exports/commit_samples.csv --repos /home/localadm/projects/arch-mimicry/tmp/wave2_006/data/catalog/exports/accepted_candidates.csv --measurements /home/localadm/projects/arch-mimicry/tmp/wave2_006/data/catalog/exports/measurements.jsonl --reps 200 --seed 20261219 --workers 8 --out /home/localadm/projects/arch-mimicry/tmp/wave2_006/logs/power_sim_v2.json`

Ставки на чистых прямых агентских коммитах после #003: `swallowed_error` 0,3327,
`deep_if` 0,4898, `dep_cycle` (`scc_new`) 0,0277 на 1000 строк. Узкое место —
`swallowed_error`: **2307 репозиториев / 25 857 коммитов** (старые 2159 / 24 205).

| Часть / вид | Сила на сетке | Нужно репозиториев | Нужно коммитов |
|---|---|---:|---:|
| Общая | 5: 0,555; 10: 0,795; 15: 0,900; 20: 0,925 | 11 | 115 |
| `deep_if` | 170: 0,255; 680: 0,715; 1360: 0,960; 2720: 0,995 | 865 | 9697 |
| `swallowed_error` | 170: 0,155; 680: 0,370; 1360: 0,560; 2720: 0,875 | **2307** | **25 857** |
| `dep_cycle` | 170: 0,120; 680: 0,105; 1360: 0,160; 2720: 0,165 | выше сетки (>2720) | выше сетки (>30 496) |

## Done

- **Итог волны 1:** main — **468** репозиториев (`cpp` 20, `python` 199, `ts_js` 249) и
  **5315** прямых агентских коммитов в выборке; отложено для #013 — **126** (25% новых).
  Цель #004 (2159/24 205) и пересчёт #003 (2307/25 857) не достигнуты; причина — пропускная
  способность скрининга и сэмплирования (~0,3–0,5 репозитория/с), не GitHub API (170
  поисковых запросов, ошибок 0), не отсутствие кандидатов (осталось 11 225 `candidate`) и не
  лимит 20 ГБ (занято 6,394 GiB; средний клон ≈11,0 MiB; все клоны 594 принятых ≈6,4 GiB;
  полный набор 2307 main + 25% отложенных ≈3047 клонов ≈33 GiB без очистки сэмплированных).
- **Расчёт мощности #003:** `scripts/power_sim.py` расширен на колонки v2 (`new_gross_*`,
  `scc_new`); повтор с seed 20261219, 200 реплик: `swallowed_error` 2307/25 857,
  `deep_if` 865/9697, общая 11/115, `dep_cycle` выше сетки (2720, сила 0,165). Цели
  `configs/wave1.yaml`: `target_repos: 2307`, `target_agent_commits: 25857`,
  `target_by_lang: {ts_js: 1144, python: 1143, cpp: 20}`, `selection_version: 3`,
  `holdout_fraction: 0.25`, `seed: 20261219`, `max_agent_commits_sample: 20`,
  `analyzer_version: 2026-12-18.2` (fingerprint пилота сохранён: `1905e8ba49586991`).
- **Discovery:** 38 стратегий (25 пилота + 13 C++: `cpp_cmake_apps`, `cpp_cmake_desc`,
  `cpp_game_apps`, `cpp_game_dev_apps`, `cpp_embedded_apps`, `cpp_desktop_topic`,
  `cpp_desktop_app`, `cpp_qt6_apps`, `cpp_qml_apps`, `cpp_claude_code`, `cpp_cursor`,
  `cpp_vibe_coding`, `cpp_copilot`), 5 страниц на стратегию; 170 запросов API, 16 573
  попаданий, 10 884 новых репозитория, 1883 новых исключения, ошибок 0. В каталоге
  **15 626** репозиториев; всего запросов API за историю 220 (search/200=220). Повтор
  `discover` пропустил 38 стратегий и сделал 0 запросов.
- **Скрининг:** в волне 1 проскринировано 1172 кандидата (партии 20/40 + прерванная 1500
  с возвратом 1297 `screening`→`candidate` + 416 C++ `ai_native` + 500 `ai_native`/`ai_later`
  `ts_js`/`python`), принято 509 новых (383 main + 126 отложенных), отклонено 663.
  C++: решений `screened_eligible` 123 (5 пилота + 118 новых), после квоты принято 24
  (20 main + 4 отложенных), 99 лишних C++ отклонены `selection_not_selected`; дыра
  `cpp` 5/20 закрыта до **20/20 main**. Сбои скрининга: 1 `failed` (`umitduran03/vibe_aura`,
  repository not found), 4 retry C++ (2 `RecursionError`, 2 shallow error), 1 retry
  `RecursionError` в партии `ts_js`/`python`.
- **Отбор и holdout:** main 468 (`cpp` 20, `python` 199, `ts_js` 249), отложено 126 (`cpp` 4,
  `python` 53, `ts_js` 69); клетки main: `swallowed_error` 407/61, `deep_if` 414/54,
  `dep_cycle` 196/272; дыры квот `python` 199/1143, `ts_js` 249/1144. Пилотные 85 всегда
  main; новые репозитории делятся по языкам: сортировка `sha256("20261219:<repo_id>")`,
  первые `floor(0.25 * n_lang)` — deferred. Квоты отбора раздуты на долю holdout, чтобы
  main после отделения достигал цели по языку (`cpp` cap 24 = 20 main + 4 deferred).
- **Сэмплирование:** `sample --as-of 2026-12-18T17:21:27Z --workers 12` (тот же срез
  времени, что #003; пилотные 85 — cache hit). main 468: 467 с `commit_sampling` и
  строками, 1 ошибка `RecursionError` (`1216267923` `heymegabyte/agent-skills`); 126
  отложенных пропущены (`deferred_skipped=126`), их `commit_samples`/`commit_sampling` = 0.
  Всего 13 391 строка: `direct_agent` 5315 (`cpp` 208, `python` 2275, `ts_js` 2832),
  `inferred_agent` 2190, `human_proxy` 5886. Потолок соблюдён: максимум `agent_sampled` = 20,
  максимум прямых строк на репозиторий = 20. `sample_accepted` переведён на
  `ProcessPoolExecutor` при `workers > 1` (потоки упирались в GIL: ~0,14 репозитория/с;
  первый потоковый прогон остановлен на 193 сохранённых измерениях и продолжен процессами).
- **Манифест и экспорт:** `data/samples/wave1_manifest.{json,csv}` (main; правило, версия 3,
  seed 20261219, `holdout_fraction: 0.25`, `target_agent_commits: 25857`, `sampling_as_of:
  2026-12-18T17:21:27Z`, `max_agent_commits_per_repo: 20`, блок `deferred`) и отдельный
  `data/samples/wave1_holdout.{json,csv}` (126 отложенных, `outcomes_opened: false`).
  Экспорт волны 1 — в постоянной рабочей копии
  `/home/localadm/projects/arch-mimicry/tmp/wave2_006/data/catalog/exports_wave1/` (60 МБ;
  в Git не коммитился, как экспорт #003): `repos.csv`, `accepted_candidates.csv`,
  `commit_samples.csv`, `measurements.jsonl`, `file_classifications.csv`. Замороженные
  `data/samples/pilot_manifest.*` и `data/catalog/exports/` не изменены (sha256 совпали
  с `main`). Рабочая копия целиком: `/home/localadm/projects/arch-mimicry/tmp/wave2_006/`
  (`data/catalog/catalog.sqlite` 290 МБ, `data/cache` 7,4 ГБ по `du`, 594 клона,
  `configs/`, `logs/`).
- **Идемпотентность:** повтор `discover`/`select`/`sample`/`export` на замороженной БД:
  discover `strategies_skipped=38, api_requests=0`; select `selected=594, main_selected=468,
  deferred=126, rejected_count=0`; sample `cache_hits=467, deferred_skipped=126, errors=1`;
  export — все 9 файлов побайтно совпали (`diff` пуст). sha256:
  `wave1_manifest.json` `ca5c97ed7cdbf9952333516b0ee6d4c97f26e30b1d6685f01554ae05bae652e9`,
  `wave1_manifest.csv` `52ce651d1c0540d282db56d7c8b7b8bcf2f1e17957b2862d1687114bbce94a1d`,
  `wave1_holdout.json` `0a7fed8fccb24bbe6ff573675c81b32ecf427ba5c7897439ec77d4beae55d87f`,
  `wave1_holdout.csv` `338b63a3d8391048e56017090f712cb53fc5c34b8fa822338f131675236f300f`,
  `commit_samples.csv` `5e5f431b7d510520e2eab74bc447c2cda8dfb53e011cdfc3e6d451d1bf8c73d3`.
- **Отчёт и тесты:** `reports/discovery/wave1_2026-12-19.md` генерируется
  `scripts/wave1_report.py`; `PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python -m pytest -q`
  — **69 passed**; добавлены `tests/test_wave1.py` (конфиг, holdout, экспорт и его
  побайтовая повторяемость, отказ отложенным исходам, фильтр `screen --cohorts`,
  `requeue` прерванного `screening`) и тест `power_sim` на колонки v2/legacy.

## Changed files

| File | Change |
|---|---|
| `configs/pilot.yaml` | Добавлена секция `manifest` для пилота (`name: pilot`, `seed: null`, `holdout_fraction: 0.0`) |
| `configs/wave1.yaml` | Новый конфиг волны 1: 38 стратегий (25 пилота + 13 C++), 5 страниц, цели 2307/25 857 и квоты 1144/1143/20, `selection_version: 3`, seed 20261219, holdout 0.25, потолок 20 |
| `scripts/power_sim.py` | Чтение колонок v2 (`new_gross_*`, `scc_new`) с сохранением legacy-режима, `outcome_source/outcome_columns` в мета |
| `scripts/wave1_report.py` | Генератор отчёта волны 1: каталог/API, цель, main/deferred по языкам, C++/квоты, диск, мощность, sha256, команды и фактические прогоны |
| `src/archmimicry/config.py` | `ManifestSettings`, обязательная секция `manifest`, валидация seed/holdout/pilot_manifest |
| `src/archmimicry/selection.py` | Пилотные ID всегда main, раздутие квот под holdout, стратифицированный по языкам holdout `sha256(seed:repo_id)`, запись `selection_partition`, статистика main/deferred/total, отказ от отсутствующих пилотных ID |
| `src/archmimicry/commits.py` | Пропуск отложенных в `sample_accepted`, запрет `sample_repo_commits` для отложенных, `ProcessPoolExecutor` при `workers > 1`, `deferred_skipped` в статистике |
| `src/archmimicry/export.py` | Манифест `{manifest.name}_manifest.*`, отдельный holdout-манифест, проверка отсутствия исходов у отложенных, фильтр main-таблиц, `sampling_as_of`, сохранение формата пилота при `holdout_fraction == 0` |
| `src/archmimicry/budget.py` | `prune_cache` дополнительно удаляет кеши принятых репозиториев с готовым `commit_sampling` при превышении лимита |
| `src/archmimicry/screening.py` | Фильтры `cohorts`/`langs` в `claim_next`/`screen_pending`, возврат прерванного `screening` в `candidate` с удалением частичного кеша |
| `src/archmimicry/lifecycle.py` | Переход `SCREENING -> CANDIDATE` с `MANUAL_REQUEUE` |
| `src/archmimicry/cli.py` | `screen --cohorts/--langs`, передача `cfg` в `requeue`, вывод `main_selected/deferred/total_lang_counts` в `select` |
| `tests/test_power_sim.py` | Тест выбора колонок v2/legacy |
| `tests/test_wave1.py` | Тесты конфига волны 1, holdout/квот, экспорта и sha256-повторяемости, отказа отложенным исходам, фильтра cohort, возврата прерванного screening |
| `data/samples/wave1_manifest.json`, `data/samples/wave1_manifest.csv` | Замороженный манифест волны 1 (468 main, правило/версия 3/seed, цели, потолок 20, блок `deferred`) |
| `data/samples/wave1_holdout.json`, `data/samples/wave1_holdout.csv` | Отдельный замороженный список 126 отложенных для #013 (`outcomes_opened: false`) |
| `reports/discovery/wave1_2026-12-19.md` | Отчёт волны 1: числа по языкам, причина недобора, C++, диск, мощность #003, sha256, команды |
| `backlog/wip/006_crt_cpp_quota_and_corpus_scale.md` | Перенос из `new/`, `Started`, Done/Changed files, расчёты, решения, открытые вопросы |

## Что опровергнуто

- **«Цель #004 (2159/24 205) остаётся ориентиром после #003» — нет.** На новых чистых
  ставках `deep_if` 0,564→0,490 и `dep_cycle` 0,055→0,028; порог `swallowed_error` вырос
  до **2307/25 857** (та же `power_sim.py`, seed 20261219, 200 реплик).
- **«20 потоков `sample` масштабируют разбор» — нет.** Потоки упирались в GIL: ~0,14
  репозитория/с; прогон остановлен на 193 измерениях, продолжен процессами (12 процессов,
  тот же результат), после чего остаток 193→467 прошёл за минуты.
- **«20 ГБ хватит на 2307 main + отложенные при сохранении всех клонов» — нет.** Средний
  принятый клон ≈11,0 MiB; ≈3047 клонов ≈33 GiB. Без очистки 20 GiB хватает примерно на
  1860 клонов; в `budget.prune_cache` добавлена очистка сэмплированных принятых клонов.
- **«C++ ограничен малым числом кандидатов» — нет после новых тем.** 13 новых C++
  стратегий дали 118 новых `screened_eligible` (123 с пилотом); квота 20 main закрыта,
  99 лишних C++ отклонены квотой.

## Тупики

- Прерванная партия `screen --cohorts ai_native --limit 1500` (id 23) и потоковый
  `sample` (id 27) записаны в отчёт как прерванные; незавершённые 1297 `screening`
  возвращены в `candidate`, частичные измерения сэмплирования (193) сохранены.
- Один принятый main-репозиторий `1216267923` (`heymegabyte/agent-skills`, `ts_js`) падает
  `RecursionError` в разборе и остаётся без `commit_sampling`; повторное `sample` тратит
  на него время и снова завершается ошибкой. В манифесте он остаётся (467/468 с исходами).
- Ретро-таймаут `1230655525` разрешился при повторе `sample` (частично скачанные блобы).
- Немаркированные после события в основную выборку не включались: #015 не подтвердила
  атрибуцию; `human_proxy` в экспорте — отдельная роль протокола #001, не смешанная с
  `direct_agent`.

## Решения сверх задачи (владельцем не подтверждены)

- `DECISION 2026-12-19`: `target_by_lang` в `configs/wave1.yaml` — `ts_js` 1144,
  `python` 1143, `cpp` 20 (power_sim даёт только общий итог; соотношение `ts_js`/`python`
  как в пилоте 40/40, C++ сохраняет квоту 20).
- `DECISION 2026-12-19`: квоты отбора раздуты на долю holdout, чтобы main после отделения
  25% достигал цели по языку; holdout стратифицирован по языкам, порядок
  `sha256("<seed>:<repo_id>")`, первые `floor(0.25 * n_lang)`.
- `DECISION 2026-12-19`: `sample --as-of 2026-12-18T17:21:27Z` для волны 1 (срез #003),
  чтобы пилотные 85 были cache-hit и вся выборка имела один срез времени.
- `DECISION 2026-12-19`: отдельный файл `wave1_holdout.{json,csv}` в дополнение к блоку
  `deferred` в `wave1_manifest.json`; экспорт волны 1 не коммитится (60 МБ) — как #003.
- `DECISION 2026-12-19`: `screen --cohorts/--langs` и `requeue` для прерванного
  `screening` (`SCREENING -> CANDIDATE`, `MANUAL_REQUEUE`); `sample_accepted` на процессах
  при `workers > 1`; `budget.prune_cache` удаляет сэмплированные принятые клоны.
- `DECISION 2026-12-19`: `selection_version: 3` и `as_of` в `sampling` манифеста волны 1.

## Открытые вопросы

- Подтвердить владельцем решения сверх задачи: пропорции `target_by_lang`, раздутие квот
  и стратификацию holdout, `--as-of 2026-12-18T17:21:27Z`, формат `wave1_holdout.*`.
- Что делать с `1216267923` (`RecursionError`): оставить как 1 репозиторий без исходов
  (467/468) или завести состояние сбоя сэмплирования и исключать из #012 явно.
- 99 C++ репозиториев с `screened_eligible`, отклонённых квотой `cpp=20`: оставить
  квоту 20 или следующей партией добирать C++ сверх 20 (в #006 квота 20/20 закрыта).
- Осталось 11 225 `candidate` (в т.ч. 1653 `python` `ai_native`, 1365 `ts_js` `ai_native`,
  4 `cpp` `ai_native`, 5 `cpp` `ai_later`); продолжение — #016/следующей сессией с
  очисткой сэмплированных клонов. Физически свободно 19 ГБ на диске при кеше 7,4 ГБ
  (`du`), запас меньше логического лимита 20 ГБ.
- Отложенные 126 репозиториев заморожены в `wave1_holdout.*` и имеют клоны в рабочей
  копии; исходы (`commit_samples`, `commit_sampling`) — 0. Открывать их в #013 после M3.

## Локальный повтор

Локальный повтор: воспроизведён — тест: `PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python -m pytest -q` — 69 passed
Локальный повтор: воспроизведён — контур: `/home/localadm/projects/arch-mimicry/tmp/wave2_006/configs/wave1.yaml` — `discover → screen → select → sample --as-of 2026-12-18T17:21:27Z → export`; повтор дал те же sha256 (см. отчёт)
Локальный повтор: воспроизведён — экран: `reports/discovery/wave1_2026-12-19.md`, статус `archmimicry status`: 15 626 репозиториев, диск 6,394 GiB / 20 GiB, 594 клона
