# [DISCOVERY][CATALOG] Go и Java в discovery, screening и отборе: новые репозитории и кодовые базы

**Created:** 2026-12-20
**Started:** 2026-12-20
**Finished:** 2026-12-20
**Status:** completed
**Module:** DISCOVERY / `config.py`, `discovery.py`, `screening.py`, `selection.py`, `export.py`
**Priority:** high
**Difficulty:** M
**Blocks:** пополнение каталога кодовыми базами на Go и Java
**Blocked by:** —
**Related:** #001, #003, #006, #016, #020

## Question

Какие новые репозитории и кодовые базы на Go и Java попадают в каталог по существующему
дешёвому циклу discovery → screening → отбор, если добавить эти языки в конфиг и
обнаружение? Сколько их, какие проходят фильтры своего кода и какие сигналы долга видны
без LLM-прогонов?

## Scope

1. Разрешить `lang_group` `go` и `java` в конфиге и discovery (сейчас `config.py` принимает
   только `ts_js`/`python`/`cpp`, а метаданные GitHub `Go`/`Java` не отображаются в группу).
   Добавить языковые расширения/файлы в sparse checkout и классификацию (Go: `go.mod`,
   `go.sum`, `*_test.go`; Java: `pom.xml`, `build.gradle*`, `settings.gradle*`,
   `src/test/java`, `*Test.java`/`*Tests.java`), не ломая старые языки. Учесть, что
   `owncode.py`, `parsing.py`, `signals.py` уже поддерживают Go/Java из #020.
2. Добавить discovery-стратегии для Go и Java (серверные сервисы/CLI/бизнес-приложения,
   новые агентские репозитории, темы и `pushed:>=2026-01-01`), по аналогии с #001/#016.
   Не менять замороженные конфиги волны 1 (`configs/wave1_2026-12-19.yaml`) и не трогать
   выборки #012/#013/#018/#019.
3. Отбор/экспорт/метрики (`selection.py`, `export.py`) должны работать с новыми группами
   (квоты по языкам задаются конфигом, старые значения по умолчанию не ломать). Тесты на
   фильтрацию языков, классификацию файлов, sparse checkout и отбор.
4. Провести ограниченный реальный discovery Go/Java на копии каталога или отдельном
   конфиге в `tmp/wave4_021/` (не писать в живой `data/catalog/catalog.sqlite` и
   `data/cache`, пока работает таймер #016): найти новые репозитории, скрининг
   ограниченной выборки (например 20–40 репозиториев), измерить свои строки и сигналы
   долга счётчиком #003. Бюджет диска — общий лимит 20 ГБ по всем корпусам (`budget.py`);
   не превышать, клоны — blobless/sparse и ограниченный объём. Без LLM и без платных
   вызовов.
5. Отчёт в `reports/discovery/` с числами, командами повтора, ограничениями и списком
   найденных кодовых баз/репозиториев (компактно в `data/`, сырьё — в постоянном каталоге
   или `tmp/wave4_021/` по правилам HANDOFF). Новые задачи не заводить; находки — в низ
   своей задачи.

## Acceptance

1. `pytest -q` зелёный; старые конфиги и тесты не сломаны.
2. `discovery` и `screening` реально находят и разбирают Go/Java репозитории на отдельной
   копии; числа и команды повтора в отчёте.
3. Нет записи в живой каталог, `data/annotations/*`, замороженные выборки и чужие
   деревья; нет LLM-вызовов и печати ключей.

## Done

- 2026-12-20 — Go/Java разрешены в `config.py`: единый перечень
  `SUPPORTED_LANG_GROUPS = (ts_js, python, cpp, go, java)` для стратегий,
  `target_by_lang` и валидации; `discovery._lang_group_for` отображает GitHub
  `Go` → `go`, `Java` → `java` (fallback языка `None` сохранён).
- 2026-12-20 — `configs/go_java.yaml`: отдельный конфиг с 14 стратегиями Go/Java
  (server, cli, saas/business, claude-code, cursor, vibe-coding, copilot;
  `pushed:>=2026-01-01`, `is:public`, `archived:false`, `fork:false`,
  `size:30..120000`), квотами `go: 20` и `java: 20` (`target_repos: 40`,
  `min_cell_repos: 1`), путями `tmp/wave4_021/*`.
- 2026-12-20 — `screening.py`: в `sparse_patterns` добавлены Go/Java-файлы
  (`go.mod`, `go.sum`, `*_test.go`; `pom.xml`, `build.gradle*`,
  `settings.gradle*`, `src/test/java/**`, `*Test.java`, `*Tests.java`);
  старые языки не изменены. Классификация #020 уже даёт для них
  `CONFIG`/`TEST`/`OWN` — проверено тестами, `owncode.py` не менялся.
- 2026-12-20 — `budget.py`: при отдельном `cache_dir` (например
  `tmp/wave4_021/cache`) общий бюджет теперь учитывает и основной
  `data/cache`, если он существует; иначе `budget.py` видел только новый кеш и
  `data/corpora/*` + `tmp/wave*`. Тест на alternate cache добавлен; поведение
  пилота/волны 1 не изменилось.
- 2026-12-20 — тесты: `tests/test_go_java_discovery.py` (9 тестов: конфиг,
  маппинг языков, sparse-паттерны, классификация, discovery, `_analyze_worktree`
  Go/Java, selection/export/report/status с квотами go/java),
  `tests/test_budget.py` (+1 тест). Полный
  `TMPDIR=... PYTHONPATH=src ../venv/bin/pytest -q` — **219 passed**.
- 2026-12-20 — реальный ограниченный прогон на копии в
  `/home/localadm/projects/arch-mimicry/tmp/wave4_021` (cfg root = основной клон,
  чтобы `budget.py` считал общий лимит; живой каталог/`data/cache` не менялись):
  discovery 14 стратегий — 14 API-запросов, все 200, ошибок 0, попаданий 1290,
  новых 1202 (go 636, java 566); из них 215 сразу отклонены правилами
  discovery (`excluded_library_like` 208, `excluded_template` 6,
  `excluded_size` 1), 71,9 с.
  Скрининг ограниченной выборки `--cohorts ai_native`: по 20 Go и 20 Java
  (40 обработано, 91,2 с и 88,8 с): 36 с `screen_bundle` (по 18 на язык),
  21 прошёл (`screened` → после `select` 12 Go + 9 Java `accepted`), 15
  отклонены `insufficient_agent_commits`, 4 `clone_failed` (`fatal: error
  processing shallow info: 4`) возвращены candidate с backoff. Сигналы
  скрининга: Go — `swallowed_error` 1437 вхождений в 15/18, `deep_if` 7652 в
  16/18, `dep_cycle` 0; Java — `swallowed_error` 499 в 13/18, `deep_if` 1145 в
  15/18, `dep_cycle` 66 циклов в 5/18; синтаксических ошибок 5 Go / 24 Java,
  parse_errors 0. `select` — 21 selected, квоты `go=12/20`, `java=9/20` (дыры
  квот не ослаблялись); `sample` — 21/21 репозиториев, 598 строк коммитов
  (361 Go / 237 Java), ошибок 0; счётчик #003 на прямых агентских коммитах:
  Go 131 строк/26373 own lines, `new_gross_swallowed` 33, `new_gross_deep_if`
  52, `scc_new` 0; Java 53/8081, 20, 20, 0; полные агрегаты —
  `data/discovery/go_java_2026-12-20/summary.json`. Бюджет на конец:
  `10.589 GiB / 20.0 GiB` (свободно `9.411 GiB`), `tmp/wave4_021` —
  `0.296 GiB` (317 825 153 байт). LLM/платных вызовов не было.
- 2026-12-20 — отчёт:
  `reports/discovery/go_java_catalog_2026-12-20.md`;
  компактные результаты в `data/discovery/go_java_2026-12-20/`
  (`summary.json`, `discovered_repos.csv`, `screened_repos.csv`,
  `search_runs.csv`, манифест `go_java_manifest.*`), сырьё/логи/БД/клоны —
  в `tmp/wave4_021/`.

## Changed files

| File | Change |
|---|---|
| `src/archmimicry/config.py` | `SUPPORTED_LANG_GROUPS` (добавлены `go`, `java`), валидация `target_by_lang` и стратегий |
| `src/archmimicry/discovery.py` | Маппинг GitHub `Go`/`Java` в `lang_group` `go`/`java` |
| `src/archmimicry/screening.py` | Go/Java-паттерны sparse checkout (`go.mod`, `go.sum`, `*_test.go`; `pom.xml`, `build.gradle*`, `settings.gradle*`, `src/test/java/**`, `*Test.java`, `*Tests.java`) |
| `src/archmimicry/budget.py` | Общий учёт основного `data/cache` при отдельном `cache_dir` |
| `configs/go_java.yaml` | Новый конфиг Go/Java: 14 стратегий, квоты `go: 20`/`java: 20`, пути `tmp/wave4_021/*` |
| `tests/test_go_java_discovery.py` | Новые тесты Go/Java config/discovery/sparse/classification/screen/selection/export/report/status |
| `tests/test_budget.py` | Тест учёта `data/cache` при alternate `cache_dir` |
| `data/discovery/go_java_2026-12-20/` | Компактные результаты прогона: summary, списки репозиториев, search_runs, манифест |
| `reports/discovery/go_java_catalog_2026-12-20.md` | Отчёт по прогону и ограничениям |
| `backlog/wip/021_discovery_go_java_catalog.md` | Задача перенесена в wip, Done/Changed/решения/тупики/остатки |

## Решения

- `configs/pilot.yaml` не менялся: иначе после слияния фоновый таймер #016 начал бы
  строить окна и скрининг по Go/Java в живом каталоге без отдельного решения по
  квотам/диску. Go/Java вынесены в отдельный `configs/go_java.yaml`; таймер
  читает только `pilot.yaml` и остаётся на прежних стратегиях и квотах.
- У `configs/go_java.yaml` пути ведут в `tmp/wave4_021/*`; корень конфига —
  каталог проекта (`configs/`), поэтому при запуске из основного клона после
  слияния `budget.py` считает общий лимит по всем корпусам. Во время работы в
  worktree драйвер подменял `cfg.root` на основной клон, не меняя исходники.
- Go `dep_cycle` не строится (как в #020: циклы импортов запрещены компилятором
  Go на уровне пакетов), Java-циклы пакетов строятся и видны (66 циклов в
  5/18 репозиториев на скрининге).
- Ограниченный прогон сортировал очередь `ai_native` по `queue_priority, id`:
  по 20 Go и 20 Java, чтобы обе группы были представлены; это не случайная
  выборка, а первые по id кандидаты с агентом (ограничение указано в отчёте).

## Тупики

- 4 клона из 40 упали на `clone_shallow_blobless` с
  `fatal: error processing shallow info: 4` (известная ошибка shallow-клонов
  GitHub Actions): `jabrena/setup-cli`, `captain-corgi/vcd-go-sepay-example`,
  `captain-corgi/vcd-simple-blog`, `jabrena/churrera-cli`. Они остались
  `candidate` с `clone_failed` и backoff; повторять в этой сессии не стали,
  лимит прогона уже был выбран.
- `selection` с `min_cell_repos=1` выбрал все 21 прошедших скрининг, поэтому
  дыры квот только языковые (`go=12/20`, `java=9/20`), а не по клеткам;
  расширять выборку за пределы 40 репозиториев в этой задаче не требовалось.

## Что осталось

- Сведено в `main` (`545f616`), ветка и дерево удалены 20.12.2026; `configs/pilot.yaml` не менялся, таймер #016 работает по старым стратегиям. Вопрос включения Go/Java в живой `pilot.yaml` и таймер — по решению владельца.

- Если нужно пополнить каталог Go/Java сверх 21 принятого: увеличивать
  `target_repos`/лимит скрининга и/или расширять набор стратегий (сейчас
  `search_pages_per_strategy: 1`, по 100 попаданий на стратегию), не ослабляя
  фильтры. Решение о включении Go/Java в живой `pilot.yaml` и таймер #016 —
  за владельцем; отдельный конфиг к этому готов.
- 4 `clone_failed` можно перезапустить `screen` после backoff (они уже
  `candidate`), если нужен полный 40/40 без потерь.
- Сравнивать сигналы Go/Java с волной 1 статистически рано: 21 репозиторий
  (12 Go, 9 Java) — пилотный объём, не модель #018.
