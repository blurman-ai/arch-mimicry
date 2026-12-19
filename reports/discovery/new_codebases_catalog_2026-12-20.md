# Новые кодовые базы из фонового каталога — 2026-12-20

**Постановка и данные.** Расхождений, требующих остановки, нет. Уточнение: волна 1
строилась на отдельном каталоге `data/corpora/wave1` (15 626 репозиториев), живой
каталог — пилотный (4 742 на 18.12 + фоновые поступления); «с момента волны 1» здесь —
`discovered_at >= 2026-12-19T15:20:00Z`, поэтому сравниваются именно поступления
живого каталога. Снимок снят 20.12.2026 в 02:11 MSK (`2026-12-19T23:11:00Z`) через
read-only backup, `PRAGMA integrity_check = ok`; работа шла только с копией
(`tmp/wave4_022/catalog_snapshot.sqlite` — нетронутый снимок,
`tmp/wave4_022/catalog.sqlite` — рабочая копия после ограниченного скрининга #022).
В снимке: 11 668 переходов, 117 прогонов поиска, 9 085 `search_hits`, 158 записей
`api_usage`, 903 измерения (818 `screen_bundle` + 85 `commit_sampling`), 311 104
строки `file_classifications`, 2 475 `commit_samples`, 92 окна, 580 шагов фона,
85 строк `repo_history`.

Живой `data/catalog/catalog.sqlite` до снятия снимка: sha256
`09d3e08cbaf18b4d217d3b17821692a2c37e8a0b2f8f7cc2b4d7ad6956ee7d05`, 148 561 920
байт, mtime 20.12 02:03:34 MSK. После работы (замер 02:31 MSK): sha256
`28f223fd395bfdc023dadb5db1b49e14f4340df47e77dc58e18d11f2e0932cfe`, 149 303 296
байт, mtime 02:17:38 MSK. Файл менял таймер `arch-mimicry-background.timer`
(02:15–02:17 MSK, 20 шагов), эта сессия его не открывала на запись; замороженные
выборки и `data/annotations/*` не изменялись (sha256 35 файлов до/после совпали:
`FROZEN_OK` / `FROZEN_AFTER_OK`).

Все числа разделов «Что пришло» и «Метрики» (если не указано иное) — поля
`data/discovery/new_codebases_summary_2026-12-20.json`, полученного командой
`scripts/new_codebases_report.py summarize` из «Команд повтора». Таблица строк —
`data/discovery/new_codebases_2026-12-20.csv` (300 строк, 50 колонок).

## Что пришло

Снимок: **7 458** репозиториев; по статусам: `accepted` 85, `candidate` 5 327
(5 325 `discovered` + 2 `clone_failed` с отложенным повтором), `rejected` 1 883,
`screened` 155, `failed` 8. Очередь: `eligible_candidates` 5 325,
`scheduled_retries` 2, `screening_in_progress` 0. Языковые группы: `python` 3 482,
`ts_js` 3 415, `cpp` 561; языки GitHub: Python 3 481, TypeScript 2 849, JavaScript 566,
C++ 561, `null` 1 (`editcobio/girder`, попал в `python` по стратегии `py_archived`).
Когорты: `ai_native` 3 336, `vibe_small` 3 229, `mature_human` 401,
`archived_rewrite` 400, `young_other` 68, `ai_later` 24.

`status` на снимке до скрининга #022 совпал: `last_24h arrived=2716`
(`candidate` 2010, `failed` 2, `rejected` 586, `screened` 118), `api_requests=108`,
`api_errors=0`, `background_steps` 579 `done` + 1 `failed`, `windows` 92 `done`.

| Поступления | Всего | candidate | rejected | screened | failed |
|---|---:|---:|---:|---:|---:|
| С момента волны 1 (`discovered_at >= 2026-12-19T15:20:00Z`) | 2 716 | 2 010 | 586 | 118 | 2 |
| За сутки от снимка (`>= 2026-12-18T23:11:00Z`) | 2 716 | 2 010 | 586 | 118 | 2 |
| Вне замороженных волн (по `id`/`full_name`) | 2 645 | 1 973 | 586 | 84 | 2 |

Поступления (все 2 716): язык Python 1 576, TypeScript 946, JavaScript 167, C++ 27;
группы `python` 1 576, `ts_js` 1 113, `cpp` 27; когорты `ai_native` 1 450,
`vibe_small` 1 155, `mature_human` 83, `young_other` 16, `ai_later` 12; время
`16:00:07Z–19:45:34Z`. Вне замороженных волн (2 645): `python` 1 542, `ts_js` 1 076,
`cpp` 27; `ai_native` 1 382, `vibe_small` 1 155, `mature_human` 83, `young_other` 16,
`ai_later` 9. Причины поступлений вне волн: `excluded_library_like` 412,
`insufficient_agent_commits` 138, `excluded_template` 24, `excluded_mirror` 7,
`not_application` 2, `low_own_loc` 2, `excluded_size` 1; `failed: clone_failed` 2;
остальные 1 973 — `candidate: discovered`, 84 — `screened_eligible`.

Замороженные `data/samples/*` (уникально 594 `id`/`full_name`: `pilot_manifest.csv` 85,
`wave1_manifest.csv` 468, `wave1_holdout.csv` 126; 85 пилотных входят в волну 1)
пересекаются с живым каталогом в **296** строках (по `id` и по `full_name` одинаково):
`accepted` 85, `candidate` 154, `screened` 57. Из 2 716 поступлений **71** уже есть в
замороженных волнах (`screened` 34, `candidate` 37), поэтому вне волн — 2 645; всего
вне волн в живом каталоге 7 162 (`candidate` 5 173, `rejected` 1 883, `failed` 8,
`screened` 98). Эти 98 = 84 поступления вне волн + 14 старых кандидатов 18.12,
проскринированных фоном 19.12 (они не входят в замороженные манифесты).

Поиск и фон на снимке:

- `search_runs`: 117 `ok`, ошибок 0 (25 начальных + 92 фоновых за 16:00–19:45Z).
- `search_windows`: 92 `done` (46 потоков × 2 окна: 06:00–11:59Z и 12:00–17:59Z),
  108 страниц, 4 153 попадания, `new_repos` 2 716, `rejected_new` 444
  (`pushed` 2 450, `created` 266). Крупнейшие потоки: `py_fastapi_apps:pushed` 357,
  `ts_nextjs_apps:pushed` 356, `py_claude_code:pushed` 335,
  `py_automation_apps:pushed` 330, `ts_claude_code:pushed` 298,
  `js_express_apps:pushed` 143.
- `search_streams`: 46, курсор у всех `2026-12-19T18:00:00Z`; окно 18:00–23:59Z на
  момент снимка ещё не создано (создаётся в 00:00Z = 03:00 MSK).
- `search_hits`: 9 085 строк, 7 458 различных репозиториев (начальные 4 937 / 4 742,
  фоновые 4 148 / 3 492). Сверка: `analysis_runs` пилота насчитал 4 940 попаданий,
  в `search_hits` 4 937 — 3 повтора `repo_id` внутри прогонов отсечены первичным
  ключом; в фоне окна дали 4 153 попадания, строк 4 148 — 5 повторов внутри прогонов
  (run 72: 200 против 199; run 84: 112 против 108). Сумма `new_repos` по окнам 2 716
  совпадает с числом поступлений.
- API: 158 запросов `search/200`, ошибок 0. `background_steps`: 580, из них
  `search_page` 108 `done` + 1 `failed` (`search:67:page:1:attempt:0`,
  `internal_error: IncompleteRead`), `screen_repo` 356 `done`, `refresh_repo` 115
  `done`. `repo_history`: 85 строк, 115 refresh-циклов, 623 новых коммита, сбоев 0,
  последний refresh 23:01:42Z.

## Метрики новых кодовых баз

Ограниченный скрининг #022: из 1 973 новых кандидатов вне волн отобрано 60
детерминированно (`sha256("022:repo_id")` внутри страт `lang_group × cohort`,
размер ≤ 15 000 KB, для `young_other` ≤ 30 000 KB): `python` 30 (`ai_native` 12,
`vibe_small` 12, `mature_human` 4, `young_other` 2), `ts_js` 24 (`ai_native` 10,
`vibe_small` 10, `mature_human` 3, `young_other` 1), `cpp` 6 (`vibe_small` 5,
`mature_human` 1). Обработано 60, ошибок/повторов 0: `screened` 17, `rejected` 43
(все `insufficient_agent_commits`). Рабочая копия после скрининга: `accepted` 85,
`candidate` 5 267, `rejected` 1 926, `screened` 172, `failed` 8.

Новых `accepted` вне волн нет (все 85 `accepted` — замороженный пилот). Вне волн
проскринировано 115 кодовых баз: 84 новых поступления + 14 старых кандидатов
18.12 + 17 из выборки #022. В CSV 300 строк с метриками: 115 `screened` и
185 `rejected` (142 поступления фона + 43 выборки; у фона 138
`insufficient_agent_commits`, 2 `low_own_loc`, 2 `not_application`; у выборки все 43
`insufficient_agent_commits`). Исключённые на discovery (444 поступления) и
нескринированные 1 913 новых кандидатов в CSV не входят.

| Метрика `screened` вне волн | Значение (115) |
|---|---:|
| Свои строки `own_loc`: сумма / медиана / min–max | 7 098 982 / 21 870 / 201–803 028 |
| Свои файлы `own_files`: сумма / медиана | 36 811 / 129 |
| Свои байты `own_bytes` | 318 903 942 |
| Прямые агентские коммиты: сумма / медиана / max / ≥5 | 38 533 / 67 / 3 555 / 115 из 115 |
| Косвенные агентские коммиты: сумма / медиана | 7 949 / 10 |
| `non_ai_automation_commits` | 9 452 |
| Файлы-приметы агентской обвязки: репозиториев / файлов | 70 / 118 |
| `swallowed_error`: репозиториев / вхождений | 98 (85,2 %) / 6 278 |
| `deep_if`: репозиториев / вхождений | 95 (82,6 %) / 10 343 |
| `dep_cycle`: репозиториев / компонент-циклов / файлов в циклах | 54 (47,0 %) / 179 / 928 |
| Классификация: `test` файлов / строк | 21 823 / 4 384 176 |
| Классификация: `generated` файлов / строк | 192 / 50 127 |
| Классификация: `vendor` файлов / строк | 194 / 112 068 |
| `docs` / `example` файлов | 388 / 195 |
| Исключённые строки всего | 4 630 657 |
| `parse_errors` / `syntactic_errors`: репозиториев / всего | 2 / 5 · 30 / 297 |
| `unresolved_imports` | 77 131 |
| Чекеры: `eslint` / `ruff` / `clang_tidy` / `ci_workflow` | 44 / 21 / 1 / 101 |

По источникам `screened` (новые поступления фона 84, старые кандидаты фона 14,
выборка #022 17): `own_loc` сумма 5 293 125 / 1 060 670 / 745 187; медиана прямых
агентских коммитов 63 / 116,5 / 71; `swallowed_error` 72 / 11 / 15 репозиториев,
`deep_if` 69 / 12 / 14, `dep_cycle` 38 / 8 / 8; `test` строк 3 528 715 / 572 230 /
283 231, `generated` строк 7 286 / 42 498 / 343; `parse_errors` 5 / 0 / 0,
`syntactic_errors` 111 / 182 / 4.

По языковым группам `screened` (`python` 52, `ts_js` 62, `cpp` 1): `own_loc` сумма
2 794 511 / 4 164 032 / 140 439, медиана 22 032 / 21 789,5 / 140 439; медиана прямых
агентских коммитов 68 / 63 / 279; `swallowed_error`/`deep_if`/`dep_cycle` в
репозиториях 45/45/28, 52/49/25, 1/1/1; `test` строк 1 968 996 / 2 397 835 / 17 345;
`generated` строк 1 783 / 8 454 / 39 890; `syntactic_errors` 5 / 120 / 172.
По когортам: `ai_native` 43 (`own_loc` медиана 20 889, прямые коммиты медиана 118,
сигналы 37/36/15), `vibe_small` 65 (19 594; 32; 55/53/34), `ai_later` 3 (23 175; 94;
2/2/2), `young_other` 3 (88 947; 544; 3/3/3), `mature_human` 1 (89 499; 21; 1/1/0).
Единственный `cpp` в `screened` вне волн — старый кандидат `SamiAhmed7777/triangles_v5`
(`background_old`, 140 439 своих строк, 279 прямых коммитов, сигналы 1/1/1); все 6
`cpp` из выборки #022 отклонены по `insufficient_agent_commits`, ещё 13 новых `cpp`
кандидатов не скринировались.

Ошибки новых поступлений вне волн на снимке: 2 `failed` (`clone_failed`, 3 попытки,
`fatal: error processing shallow info: 4`) — `nayeem-miah/react-redux-toolkit-update-eid-server`
и `Fraser-Isbester/gh-copilot-metrics`; 2 `candidate` с `clone_failed` и повтором на
00:00Z — `Eisha313/vendor-nexus`, `Eisha313/metric-glance`; у `screened`
`philippe-tressard/coprofirst` остался `last_error` от таймаута (историческая запись
до успешного скрининга). В выборке #022 ошибок нет; 2 `parse_errors` и 30
`syntactic_errors` в `screened` — данные разбора кода, не сбои скрининга.

## Что брать дальше

Топ-12 по прозрачной эвристике `promise_score` (когорта `ai_native`/`ai_later` +3,
файлы обвязки +2, `dep_cycle` +2, `swallowed_error`/`deep_if` по +1, прямые коммиты
≥20/≥100 по +1, `own_loc` 500–100 000 +1, >300 000 −2; полный список — колонки
`promise_score`/`recommendation` CSV). Остальные 103 `screened` помечены
`eligible_reserve`, 185 `rejected` — `not_eligible`.

| Репозиторий | Язык | Когорта | Источник | Своих строк | Прямых коммитов | Косвенных | swallowed / deep_if / циклы | Обвязка | Score |
|---|---|---|---|---:|---:|---:|---|---|---:|
| `assafelovic/gpt-researcher` | python | ai_later | background | 23 175 | 143 | 47 | 9 / 53 / 5 | `.cursorrules` | 12 |
| `Druvo/stillopen` | python | ai_native | sample_022 | 45 441 | 157 | 0 | 14 / 17 / 3 | `CLAUDE.md` | 12 |
| `keithmerrilliv/coding-model-server` | python | ai_native | background | 46 721 | 1 033 | 27 | 48 / 85 / 4 | `AGENTS.md` | 12 |
| `ebibibi/ebi-agent-chat-relay` | python | ai_native | background | 84 383 | 429 | 265 | 6 / 68 / 3 | `.cursorrules`, copilot, `AGENTS.md` | 12 |
| `jamesmurdza/background-agents` | ts_js | ai_native | background | 87 353 | 3 335 | 112 | 53 / 81 / 1 | `AGENTS.md`, `CLAUDE.md` | 12 |
| `eeshsingh123/office-town` | ts_js | ai_native | sample_022 | 90 484 | 890 | 0 | 1 / 6 / 4 | `AGENTS.md`, `CLAUDE.md` | 12 |
| `dmgrok/agent-plugins` | python | ai_native | background | 7 917 | 34 | 16 | 16 / 21 / 1 | copilot-instructions | 11 |
| `yantrikos/yantrikdb-mcp` | python | ai_native | background | 9 211 | 91 | 22 | 10 / 24 / 1 | `AGENTS.md` | 11 |
| `Sirius207/taiwanmemo-kit` | python | ai_native | sample_022 | 11 348 | 61 | 0 | 6 / 11 / 2 | `CLAUDE.md` | 11 |
| `DavidDworetzky/Geist` | python | ai_later | background | 60 253 | 94 | 5 | 8 / 78 / 6 | `.cursorrules`, `AGENTS.md` | 11 |
| `imboard-ai/ai-dossier` | ts_js | ai_native | background | 130 801 | 451 | 18 | 110 / 119 / 9 | `AGENTS.md`, `CLAUDE.md` | 11 |
| `sijiaoh/pockode` | ts_js | ai_native | background | 134 028 | 871 | 66 | 11 / 19 / 4 | `AGENTS.md`, `CLAUDE.md` | 11 |

Отдельно стоит взять в наблюдения: `SamiAhmed7777/triangles_v5` (единственная `cpp`
в `screened` вне волн), три `young_other` из выборки — `buildswithpaul/Frappe_Assistant_Core`
(88 947 строк, 1 250 прямых коммитов), `Matteo842/SaveState` (70 773, 35),
`ch-bas/threejs-sims-house-builder` (190 404, 544) — и по одному кандидату с
`dep_cycle` из `eligible_reserve` при необходимости добить ячейку `dep_cycle`.
Для следующего шага (если понадобится commit-счётчик #003) брать 12–20 из топа на
копии каталога, помечая их `accepted` только в копии и не запуская `select` на
замороженных данных.

## Найденные противоречия и наблюдения

1. **Go/Java не покрыты discovery.** В `configs/pilot.yaml` 25 стратегий, все
   `ts_js`/`python`/`cpp`; `config.py` (`_parse_strategy`) принимает только эти три
   `lang_group`, `discovery.py` (`_lang_group_for`) для `Go`/`Java` бросает
   `ValueError: unsupported repository language`. В снимке 0 репозиториев Go/Java
   (языки только C++, JavaScript, Python, TypeScript и один `null`). При этом
   `owncode.py`, `parsing.py`, `signals.py` уже поддерживают `go`/`java` из #020;
   это предмет #021, здесь не исправлялось.
2. **C++ в фоновом конфиге покрыт тремя стратегиями** (`cpp_qt_apps`,
   `cpp_desktop_apps`, `cpp_webserver_apps`), тогда как в `configs/wave1.yaml` их 16
   (`cpp_cmake_apps`, `cpp_game_apps`, `cpp_embedded_apps`, `cpp_claude_code` и др.).
   Итог в поступлениях: `cpp` 27 из 2 716 (1,0 %); в выборке #022 6 из 6 `cpp`
   отклонены, 13 новых `cpp` кандидатов остались; в `screened` вне волн один `cpp`
   (`background_old`). Расхождение конфигов — к #021/следующей правке конфига.
3. **Пересечение с замороженными волнами.** Живой каталог — не тот, на котором
   собиралась волна 1; 296 строк совпали с `data/samples/wave1_*` по `id`/`full_name`,
   71 из 2 716 поступлений уже лежат в волнах (34 `screened`, 37 `candidate`), а 57
   `screened` живого каталога — замороженные имена. Фильтр только по `discovered_at`
   или только по статусу дал бы двойной счёт; отчёт и CSV исключают пересечение по
   манифестам. Замороженные файлы не изменялись.
4. **Очередь и ошибки.** Всего `candidate` 5 327, но `eligible_candidates` 5 325:
   разница — 2 `clone_failed` с `next_attempt_at` 00:00:31Z/00:00:48Z 20.12.
   У прошедшего скрининг `philippe-tressard/coprofirst` остался `last_error`
   (`git timed out after 180s`) от прежней попытки; у `daormar/debasher` (замороженное
   имя) — `GitError: timeout...`. Ещё 2 новых поступления окончательно `failed`
   (`clone_failed`, 3 попытки): `nayeem-miah/react-redux-toolkit-update-eid-server`,
   `Fraser-Isbester/gh-copilot-metrics`.
5. **Сверка поисковых таблиц.** `analysis_runs` пилота: 4 940 попаданий, в
   `search_hits` 4 937 (3 дубля `repo_id` в одном прогоне отсечены PK); окна фона:
   4 153 попадания, строк `search_hits` 4 148 (5 дублей: run 72 — 1, run 84 — 4);
   `search_windows.new_repos` = 2 716 = поступления; `search_runs` 117 `ok`;
   API 158/158 `200`; один `search_page` шаг упал `IncompleteRead`, окно завершено
   повтором. На 23:11Z курсоры потоков стоят на 18:00Z: следующее окно
   18:00–23:59Z создаётся в 00:00Z (03:00 MSK), поэтому `status.last_24h` и
   `discovered_at` зависят от времени запуска — в отчёте время снимка
   зафиксировано (`--snapshot-at`).
6. **Статические сигналы против счётчика #003 на коммитах.** В `screen_bundle`
   лежат те же три вида (`swallowed_error`, `deep_if`, `dep_cycle`) и те же
   детекторы `signals.py`, что использует #003; числа выше — вхождения в текущем
   HEAD своего кода. По-коммитный `new_gross`/`scc_new` из `commit_samples` для новых
   кодовых баз не считался: ни один новый репозиторий не `accepted`, а `sample`
   требует `accepted` и не должен смешиваться с замороженным отбором. Для перехода
   к по-коммитным метрикам нужен отдельный прогон `sample` на выбранных кодовых
   базах в копии каталога.

## Фактический расход и ограничения

- Диск на 02:29 MSK: общий бюджет `budget.used_bytes` = **11 369 278 566 байт**
  (10,59 GiB из 20,0 GiB, 52,94 %), свободно на разделе 12 202 975 232 байт
  (11,37 GiB). `tmp/wave4_022` = 377 876 906 байт: `catalog_snapshot.sqlite`
  148 561 920, рабочая `catalog.sqlite` 151 805 952, новый кеш 77 335 228 (17
  сохранённых клонов из 60 попыток; 43 отклонённых клона удалены `remove_repo_cache`),
  конфиг/манифест/выводы ~0,2 МБ. Рост `data/cache` в замере — от таймера #016;
  параллельный `tmp/wave4_021` в бюджет входит, но не этой сессии.
- Сеть: 0 запросов GitHub API из команд #022 (в рабочей БД `api_usage` осталось 158,
  как в снимке); 60 попыток blobless/shallow sparse-клона через `git` для выборки;
  install/хуки/CI чужих репозиториев не запускались (`GIT_LFS_SKIP_SMUDGE=1`,
  `--no-checkout`, sparse materialization только своих расширений).
- LLM не вызывались, платные сервисы не использовались.
- Выборка 60 — детерминированная стратифицированная, не вероятностная; доли
  `screened` по стратам описывают выборку, а не распространённость в каталоге.
  Ограничение размера ≤ 15 000 KB (для `young_other` ≤ 30 000 KB) оставило за
  пределами выборки крупные репозитории; все 60 обработаны без ошибок.
- Точный повтор чисел возможен на сохранённом снимке `tmp/wave4_022/catalog_snapshot.sqlite`
  (в git не входит); на новом снимке живого каталога числа сдвинутся из-за таймера.
  Компактные строки и сводка — в git (`data/discovery/`), клоны выборки — в
  `tmp/wave4_022/cache` (77 МБ).

## Команды повтора

```bash
cd /home/localadm/projects/arch-mimicry/tmp/worktrees/022   # после слияния: cd /home/localadm/projects/arch-mimicry
MAIN=/home/localadm/projects/arch-mimicry
W=$MAIN/tmp/wave4_022
PY=$MAIN/tmp/venv/bin/python
mkdir -p "$W" "$MAIN/tmp/022_pytest_tmp"

# Для точного повтора таблиц на сохранённом снимке шаги 2–3 не нужны: файлы уже
# лежат в tmp/wave4_022, достаточно шагов 4–5. Для нового снимка использовать
# отдельный каталог W (например tmp/wave4_022_new), чтобы не затереть сохранённый.

# 1. sha256 замороженных выборок/аннотаций до и после (35 файлов)
find "$MAIN/data/samples" "$MAIN/data/annotations" \
     "$MAIN/data/catalog/exports" "$MAIN/data/catalog/exports_wave1" \
     -type f -print0 | sort -z | xargs -0 sha256sum > "$W/frozen_before.sha256"
sha256sum -c "$W/frozen_before.sha256" --quiet && echo FROZEN_OK

# 2. Снимок живого каталога без записи в него и проверка целостности
sha256sum "$MAIN/data/catalog/catalog.sqlite"
$PY - <<'PY'
import sqlite3
live = "/home/localadm/projects/arch-mimicry/data/catalog/catalog.sqlite"
dst = "/home/localadm/projects/arch-mimicry/tmp/wave4_022/catalog_snapshot.sqlite"
src = sqlite3.connect(f"file:{live}?mode=ro", uri=True, timeout=30)
out = sqlite3.connect(dst)
src.backup(out)
out.execute("PRAGMA journal_mode=DELETE")
out.commit()
print("integrity:", out.execute("PRAGMA integrity_check").fetchone()[0])
for t in ("repos", "repo_transitions", "search_runs", "search_hits", "api_usage",
          "measurements", "file_classifications", "commit_samples", "analysis_runs",
          "search_streams", "search_windows", "background_steps", "repo_history"):
    print(t, out.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
out.close(); src.close()
PY
cp "$W/catalog_snapshot.sqlite" "$W/catalog.sqlite"             # рабочая копия (не живой каталог)
$PY - <<'PY'
from pathlib import Path
import yaml
main = Path("/home/localadm/projects/arch-mimicry")
w = main / "tmp/wave4_022"
data = yaml.safe_load((main / "configs/pilot.yaml").read_text(encoding="utf-8"))
data["paths"] = {
    "catalog_db": str(w / "catalog.sqlite"),
    "cache_dir": str(w / "cache"),
    "exports_dir": str(w / "exports"),
    "samples_dir": str(w / "samples"),
    "reports_dir": str(w / "reports"),
}
(w / "config.yaml").write_text(
    yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
PY

# 3. Детерминированная выборка 60 кандидатов и ограниченный скрининг
PYTHONPATH=src "$PY" scripts/new_codebases_report.py pick-sample \
  --db "$W/catalog.sqlite" --samples-dir data/samples --seed 022 \
  --out "$W/sample_manifest.json"
PYTHONPATH=src "$PY" -m archmimicry --config "$W/config.yaml" \
  screen --limit 60 --workers 4
# ожидаемо: processed 60, screened 17, rejected 43, retried 0, failed 0, cache 77 МБ

# 4. Сводка и CSV (300 строк: 226 background + 14 background_old + 60 sample_022)
PYTHONPATH=src "$PY" scripts/new_codebases_report.py summarize \
  --db "$W/catalog.sqlite" --baseline-db "$W/catalog_snapshot.sqlite" \
  --samples-dir data/samples \
  --snapshot-at 2026-12-19T23:11:00Z --wave1-start 2026-12-19T15:20:00Z \
  --sample-manifest "$W/sample_manifest.json" \
  --out-csv data/discovery/new_codebases_2026-12-20.csv \
  --out-summary data/discovery/new_codebases_summary_2026-12-20.json

# 5. Проверки: тесты, неизменность замороженных файлов, API/статусы рабочей копии, бюджет
TMPDIR="$MAIN/tmp/022_pytest_tmp" PYTHONPATH=src "$PY" -m pytest -q
sha256sum -c "$W/frozen_before.sha256" --quiet && echo FROZEN_AFTER_OK
sha256sum data/discovery/new_codebases_2026-12-20.csv \
  data/discovery/new_codebases_summary_2026-12-20.json "$W/catalog_snapshot.sqlite"
du -sb "$W/cache" "$W"
sqlite3 "$W/catalog.sqlite" \
  "select status,count(*) from repos group by 1 order by 1; \
   select count(*) from api_usage;"
sqlite3 "$W/catalog_snapshot.sqlite" \
  "select id,full_name,status,status_reason,attempts,last_error,next_attempt_at \
     from repos where (status='candidate' and status_reason!='discovered') \
        or (status='failed' and discovered_at>='2026-12-19T15:20:00Z');"
sqlite3 "$W/catalog_snapshot.sqlite" \
  "select w.id,w.strategy_name,w.hits, \
          (select count(*) from search_hits h where h.run_id=w.search_run_id) rows \
     from search_windows w \
    where w.hits != (select count(*) from search_hits h where h.run_id=w.search_run_id); \
   select count(*) from search_hits h join search_runs r on r.id=h.run_id where r.id<=25; \
   select count(*) from search_hits h join search_runs r on r.id=h.run_id where r.id>25;"
$PY - <<'PY'
import sys
sys.path.insert(0, "/home/localadm/projects/arch-mimicry/tmp/worktrees/022/src")
from pathlib import Path
from archmimicry import budget
from archmimicry.config import load_config
cfg = load_config(Path("/home/localadm/projects/arch-mimicry/configs/pilot.yaml"))
print("budget used:", budget.used_bytes(cfg), "bytes")
for label, path in budget.corpus_paths(cfg):
    print(budget.dir_size_bytes(path), label)
PY
```

Контрольные sha256 артефактов отчёта: CSV
`e502ef7b712f4021c94003750fccde2e5bdfa814d348f48519e7079a173f65af`
(82 710 байт), summary JSON
`f053da33f520f19148df2a8a09375062cffc7a787979edf3641abdedc4fa4df9`
(62 107 байт), снимок `catalog_snapshot.sqlite`
`090209886d2a40c5aa9c5ac8407435db8d59c45e449c4b27b36befe9567fbc67`.
