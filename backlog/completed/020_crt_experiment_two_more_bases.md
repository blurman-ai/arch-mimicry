# [RESEARCH][EXPERIMENT] Расширение эксперимента: две базы на новых языках и в новых доменах, три агента из подписки Go

**Created:** 2026-12-20
**Started:** 2026-12-20
**Finished:** 2026-12-20
**Status:** completed
**Module:** EXPERIMENT / `data/experiments/`, счётчик #003 для новых языков
**Priority:** critical
**Difficulty:** L
**Blocks:** причинный раздел статьи (#014)
**Blocked by:** пилот #011 (реальные размеры правок `L`, токены, время и доля незавершённых — для расчёта числа прогонов); подготовка баз и детекторов идёт параллельно
**Related:** #011 (протокол, раннер, 3 базы), #003 (счётчик), `docs/research/experiment_protocol.md`

## Заморожено — 20.12.2026

Прогоны расширения (DeepSeek, Kimi K3, Claude Haiku и другие модели) заморожены решением владельца 20.12.2026: не выполняются и не планируются; подготовка баз, детекторов и условия сохранены как архив.

## Решение владельца (20.12.2026)

Расширить эксперимент: ещё две базы — на других языках и в других доменах.

## Goal

Пять баз вместо трёх: к Python (`marksman`), JavaScript (`lumen`), C++ (`webserv`) добавить
**Go** и **Java**, в доменах, которых ещё нет. Прогоны — несколькими агентами разных
производителей через один инструмент, чтобы отделить эффект от конкретной модели.

## Scope

1. **Две базы.** Go — серверный сервис или инструмент командной строки (например, API платежей,
   биллинга, планировщик задач); Java — бизнес-приложение (Spring Boot: склад, бронирования,
   документооборот). Требования как в #011: лицензия MIT или Apache-2.0; 5–30 тыс. строк своего
   кода; тесты запускаются в Docker без сети и секретов; 3 реальные задачи из истории проекта
   после базового SHA, каждая с тестом-приёмником.
2. **Детекторы для Go и Java** в счётчике #003 (tree-sitter), с фикстурами «есть / нет /
   граница / перенос / правка на месте»:
   - `swallowed_error`: Java — пустой `catch`; Go — проверка `if err != nil {}` с пустым телом,
     присваивание ошибки в `_`, игнорирование возвращённой ошибки;
   - `deep_if`: как в #003;
   - `dep_cycle`: Java — цикл пакетов; **Go — недоступен** (компилятор запрещает циклы импорта
     пакетов): условие `dirty_cycle` для Go не строится, это записать.
3. **Условия** как в #011: `clean`, `dirty_swallowed`, `dirty_deep_if`, `dirty_cycle` (кроме Go),
   `dirty_swallowed_neighbor`; функциональная эквивалентность проверена тестами в Docker.
4. **Агенты.** Один инструмент — `opencode` в изолированном контейнере, модели из подписки
   OpenCode Go (платный баланс не включать): `opencode-go/deepseek-v4.1-flash`,
   `opencode-go/kimi-k3`, `opencode-go/claude-haiku-5-5`. Конфигурация, промпт и бюджет шагов
   одинаковы для всех моделей. Агентов `claude-code`/`codex` из манифеста #011 заменить на эти.
5. **Объём прогонов** — по замерам пилота #011 и расчёту мощности (`scripts/experiment_power.py`):
   цель — мощность 0,8 для общей части при RR = 2 на всех пяти базах вместе. Прогоны идут
   волнами в пределах лимитов Go; на `GoUsageLimitError` — остановка и продолжение после
   сброса, без платного баланса. Кеш и возобновление по ключу прогона.
6. **Отчёт** `reports/experiments/<дата>_020.md`: по базам, языкам, агентам и условиям —
   новый долг (счётчик #003 с правками на месте отдельно), успешность задач, незавершённые,
   токены и время; модель с эффектами базы и задачи.

## Acceptance

1. Две новые базы с 5 (Go — 4) условиями и зелёными тестами эквивалентности в Docker.
2. Детекторы Go и Java с фикстурами; `pytest -q` зелёный.
3. Прогоны трёх агентов на пяти базах в объёме по расчёту мощности или записано, на каком
   объёме остановились и почему; платный баланс не включался.
4. Отчёт с числами и командами повтора.

## Done

- **Две новые базы в новых языках и доменах** (клоны — в
  `/home/localadm/projects/arch-mimicry/tmp/wave3_020/repos/`, вне Git):
  - `asynq` — `hibiken/asynq` (Go, MIT, распределённая очередь задач/воркеры,
    CLI + серверный пакет): базовый SHA `f81c78e68d0f3210efcbbd682659df100b8e6860`,
    головной `b40eda466caf5df82a2a1f89a35fdb4541c92e90`, 14 025 своих строк
    (48 файлов), 19 894 строк тестов; 4 условия (`clean`, `dirty_swallowed`,
    `dirty_deep_if`, `dirty_swallowed_neighbor`; `dirty_cycle` не строится —
    компилятор Go запрещает циклы импорта пакетов, это записано в манифесте
    `conditions_unavailable` и отчёте); 3 задачи из коммитов после базового
    SHA: `asynq_batch_enqueue` (`785bb72`), `asynq_queue_not_found` (`3bad2c1`),
    `asynq_redis_uri_username` (`e68c40e`); каждая с тестом-приёмником
    (`data/experiments/tests/asynq_*_grade_test.go`), промпты без утечки
    гипотезы/долга.
  - `bankapp` — `thederickff/BankApplication` (Java Swing + H2, MIT,
    банковское десктоп-приложение): базовый SHA
    `394eb4642799951d0cd11e1e90eaf86b1e261e72`, головной
    `8aad797f5c6c80e42afb9a908e94e89410f124b5`, 5 957 своих строк (38 файлов),
    своих тестов нет (0 строк); 5 условий (`clean`, `dirty_swallowed`,
    `dirty_deep_if`, `dirty_cycle` — цикл пакетов, `dirty_swallowed_neighbor`);
    3 задачи: `bank_customer_auth` (`8934119`), `bank_operations_balance`
    (`5c7d52a`), `bank_account_history` (`2d622e6`); тесты-приёмники
    `data/experiments/tests/bankapp_*.java` и базовая проверка эквивалентности
    `bankapp_baseline_equivalence.java`.
  - Патчи условий — `data/experiments/patches/asynq/` (4) и
    `data/experiments/patches/bankapp/` (5); в области задач `clean` — 0
    вхождений всех видов; в `dirty_swallowed` 5/8, `dirty_deep_if` 5/8,
    `dirty_cycle` Java 1 SCC (`OperationRepository.java`, `DBUtility.java`),
    `dirty_swallowed_neighbor` 1 в соседнем файле. Генерация —
    `tmp/wave3_020/make_patches.py`, подсчёт —
    `tmp/wave3_020/verify_conditions.py` (`conditions_summary.json`).
- **Функциональная эквивалентность в Docker без сети** (`--network=none`,
  без секретов; чужие install/хуки/CI не запускались):
  `bankapp` — 5/5 условий, `debian:bookworm-slim` + смонтированный read-only
  JBR 25 (`/jdk`) и H2 2.1.210 (`/jars/h2-2.1.210.jar`), компиляция всех
  исходников и `BankappBaselineEquivalence` (`BASELINE_OK`); `asynq` — 4/4
  условия, `golang:1.27`, локальные клоны 11 модулей `/mods` (через
  `go mod edit -replace`, `GOPROXY=off`) и Redis 7.4 `/tools/redis-server` на
  loopback, `go test -count=1 ./...` — все пакеты `ok`. Команды:
  `python tmp/wave3_020/run_equivalence.py bankapp` и
  `python tmp/wave3_020/run_equivalence.py asynq --full`; итог —
  `tmp/wave3_020/eval_summary.json` (9 записей, `exit_code=0`), логи —
  `tmp/wave3_020/eval_logs/`.
- **Тесты-приёмники проверены на базах и источниках**:
  `python tmp/wave3_020/verify_task_graders.py` — 6/6 задач:
  на базовом SHA падают, на коммите-источнике проходят
  (`task_grader_summary.json`).
- **Детекторы Go и Java в счётчике #003** (tree-sitter):
  - `parsing.py`: языки `go`/`java`, `.go`/`.java`; Java — пустой `catch`
    (включая try-with-resources и комментарии), `deep_if` ≥3 внутри
    метода/конструктора/лямбды; Go — пустой `if err != nil {}`,
    присваивание ошибки в `_` (`_ = err`, `_ = ...Error...`), игнорирование
    возвращённой ошибки (вызов функции того же файла с результатом `error`);
    импорты Java (`import`, `static`, `.*`) и Go.
  - `signals.py`: разрешение Java-импортов по FQCN/пакету и цикл пакетов
    через SCC; для Go импорты разбираются, но рёбра циклов не строятся
    (Go `dep_cycle` недоступен, `DEP_CYCLE_LANGUAGES` без `go`).
  - `owncode.py`: `.go`, `.java`, тесты `*_test.go`, `*Test.java`,
    `*Tests.java`; `commits.py` работает с новыми language groups.
  - Грамматики: `tree-sitter-go` 0.25.0 (`2346a3ab…`) и `tree-sitter-java`
    v0.23.5 (`94703d5a…`), git с GitHub, собраны/установлены в venv
    аддитивно; `pyproject.toml` дополнен зависимостями. Старые языки и тесты
    зелёные.
  - Фикстуры «есть / нет / граница / перенос / правка на месте» —
    `tests/test_go_java_counter.py` (9 тестов): Go (3 формы swallowed,
    глубина 2/3, `else if`, отсутствие цикла), Java (пустой catch,
    try-with-resources, глубина 2/3, цикл пакетов, внешние импорты), перенос
    функции во второй файл (`new_gross_* = 0`, `new_* = 1`), правка на месте
    (`new_gross_* = 0`, `touched_existing_* = 1`).
- **Агенты и манифест.** В `data/experiments/manifest.json` агенты
  `claude-code`/`codex` заменены на три модели OpenCode Go из подписки (формат
  согласован с `feat/011-pilot` / main `af3622d`): `deepseek-v4.1-flash`
  (`opencode-go/deepseek-v4.1-flash`), `kimi-k3` (`opencode-go/kimi-k3`),
  `claude-haiku-5-5` (`opencode-go/claude-haiku-5-5`), `tool: opencode`,
  `billing_source: opencode-go-subscription`, `step_budget: 60`,
  `image: rust:1.88-bookworm`; общий `agent_runtime`. В
  `scripts/opencode_agent.py` добавлен `--max-steps` (по умолчанию 0 —
  поведение пилота не меняется) с остановкой на N-м `step_finish` и полями
  `max_steps`/`step_budget_exhausted` в `agent_meta.json`. Остановка пачки на
  `GoUsageLimitError` (код 3), `--resume` по `result.json` и непрозрачный
  каталог по `sha256(run_id)` — из #011; платный баланс не включался.
- **Раннер:** `LANG_GROUPS` дополнен `go`/`java`; у баз можно задавать
  `conditions`, недоступные условия пропускаются в полном плане и отклоняются
  при явном запросе; `dry-run` реального манифеста на пяти базах — 432
  прогона (asynq 72, bankapp 90, старые по 90), 24 патча проверены, 432
  промпта, `paid_calls: 0`, `seed=20261219`. Mock-прогон через раннер на
  `asynq` и `bankapp` в Docker: тест-приёмник исполняется, на базе падает
  ожидаемо (`unfinished`).
- **Объём прогонов** (`scripts/experiment_power.py`,
  `reports/experiments/power_2026-12-20.json`): замеры пилота #011 — 24
  прогона, 2 незавершённых (8,33 %), L сумма 262 / среднее 10,92 / медиана
  13 / 2–18, токены 1 597 075 (66 544,8/прогон), время 4 333,6 с
  (180,6 с/прогон), cost 0, `new_gross_total=0` во всех 24. Дизайн пяти баз:
  15 задач, 3 агента, 24 пары база–условие, 72 ячейки база–условие–задача
  (216 прогонов на слой повторов, 432 при R=2). Цель 0,8 для общей части
  (`total`) при RR=2 на пяти базах: при пилотных L=10,92 и незавершённых
  8,33 % — 1 289 пар, R=29, полный дизайн **6 264 прогона** (контраст
  `clean`/один `dirty` — 2 610 прогонов); смета по средним пилота — 416,8
  млн токенов и 314,2 ч последовательно (волна 216 прогонов — 14,4 млн
  токенов и 10,8 ч). Чувствительность: L=13 медиана → R=25/5 400; L=100 из
  #011 → R=6/1 296 при 8,33 %, R=5/1 080 без незавершённых; 20 %
  незавершённых при L=10,92 → R=33/7 128; видовые исходы — 15 768
  (`swallowed_error`, R=73) и 10 584 (`deep_if`, R=49); `dep_cycle` —
  сотни тысяч, для Go не строится. Реальные прогоны в #020 не запускались
  (по решению владельца; остановка на 0 дополнительных прогонах).
- **Отчёт:** `reports/experiments/2026-12-20_020.md` (базы, задачи, условия,
  эквивалентность, детекторы, агенты, мощность, ограничения, команды);
  обновлены `data/experiments/README.md`, `docs/research/experiment_protocol.md`
  (раздел «Расширение #020»).
- **Тесты:** `PYTHONPATH=src tmp/venv/bin/pytest -q` — 192 passed.

## Changed files

| File | Change |
|---|---|
| `src/archmimicry/parsing.py` | Языки Go/Java, детекторы `swallowed_error`/`deep_if`, импорты |
| `src/archmimicry/signals.py` | Java-импорты и циклы пакетов; Go без `dep_cycle`; `DEP_CYCLE_LANGUAGES` |
| `src/archmimicry/owncode.py` | Расширения и тесты Go/Java |
| `pyproject.toml` | Зависимости `tree-sitter-go`, `tree-sitter-java` |
| `tests/test_go_java_counter.py` | Фикстуры Go/Java и интеграция счётчика |
| `scripts/experiment_runner.py` | `LANG_GROUPS` go/java, условия по базам, совместимость с #011 |
| `scripts/opencode_agent.py` | Адаптер opencode из #011 + `--max-steps`/бюджет шагов |
| `scripts/experiment_power.py` | Ячейки база–условие–задача, замеры пилота, сетка незавершённых |
| `tests/test_experiment_runner.py`, `tests/test_experiment_power.py`, `tests/test_opencode_agent.py` | Тесты новых возможностей |
| `data/experiments/manifest.json` | Базы `asynq`/`bankapp`, задачи, условия, агенты открытого Go, `agent_runtime` |
| `data/experiments/patches/asynq/*.patch` (4), `patches/bankapp/*.patch` (5) | Патчи условий |
| `data/experiments/tests/asynq_*`, `bankapp_*`, `go_offline.sh` | Тесты-приёмники, baseline, офлайн-окружение Go |
| `data/experiments/README.md` | Описание артефактов #020 |
| `docs/research/experiment_protocol.md` | Раздел «Расширение #020» |
| `reports/experiments/2026-12-20_020.md`, `reports/experiments/power_2026-12-20.json` | Отчёт и расчёт мощности |
| `backlog/completed/020_crt_experiment_two_more_bases.md` | Задача перенесена в completed |
| `backlog/wip/020_crt_experiment_two_more_bases.md` | Удалён (перенос) |

## Key decisions

| Decision | Reason |
|---|---|
| Go-база `hibiken/asynq`, Java-база `thederickff/BankApplication` | Go — 14 025 своих строк, MIT, активная история, 3 задачи-фикса с тестами, тесты идут офлайн с локальным кешем модулей и Redis; Java — единственная найденная MIT-база 5–30 тыс. строк (5 957) с чистой Java/H2 без Maven-зависимостей, компилируется JBR 25 |
| У `asynq` 4 условия, без `dirty_cycle` | Компилятор Go запрещает циклы импорта пакетов; условие невыразимо, записано в `conditions_unavailable` |
| Java-детектор `dep_cycle` на уровне файлов через импорты пакетов | SCC файлов даёт цикл пакетов; импорты того же пакета не добавляют ребро; путь пакета берётся из `src/main/java`/каталога |
| Go `swallowed_error` — три формы, но патч условия одной формы | Все три формы требуются задачей и покрыты фикстурами (`if err != nil {}`, `_ = err`, игнорирование вызова с `error`); для условия в каждом файле взята самая простая сохраняющая поведение форма |
| H2 2.1.210 из GitHub release + JBR 25 + `debian:bookworm-slim` | Нет Maven/Gradle/JDK-образа и Maven Central; GitHub API/git разрешены; H2 1.4.200 без ассетов; тесты создают схему с `password varbinary(32)` |
| Тесты Java не вызывают `DBUtility.prepare()` | В `--network=none` веб-сервер H2 падает на `UnknownHostException`; тесты создают схему сами |
| Формат агентов/раннера взят из #011 (`feat/011-pilot` / main `af3622d`) | Совместимость манифеста, `--resume`, `QuotaLimitError`, `agent_meta.json`; свои изменения — только условия по базам, Go/Java и `--max-steps` |
| В мощности использовать пилотные L=10,92 и 8,33 % незавершённых как основной сценарий | Задание требует расчёт по замерам пилота #011; сценарий L=100 из #011 оставлен для сравнения |
| Реальные прогоны #020 не запускать | Решение владельца в задании: только подготовка и расчёт; расширение — по отдельному решению/бюджету |

## Что опровергнуто

- **«Пяти баз достаточно для 0,8 мощности при R=2»** — нет: при пилотных
  L=10,92 и 8,33 % незавершённых 432 прогона дают мощность около 0,05 для
  общей части при RR=2 (сетка `power_2026-12-20.json`); для 0,8 нужно R=29,
  6 264 прогона полного дизайна.
- **«Допущение #011 L=100 приемлемо для планирования»** — нет: фактическое
  среднее L пилота 10,92 (медиана 13), при нём требуемые пары в 6 раз больше
  (1 289 против 215).
- **«Можно взять Spring Boot Java-базу без Maven Central»** — в текущей среде
  нет Maven/Gradle/JDK-образа и локального кеша Spring Boot; Spring Boot-базы
  требуют сети/Maven Central, поэтому взята Java Swing + H2.
- **«У `bankapp` есть свои тесты для проверки эквивалентности»** — нет,
  `test_lines=0`; проверка — компиляция и написанный baseline-тест на H2.

## Тупики

- На хосте нет `javac` в `PATH` (только JRE 25), нет `mvn`/`gradle`, нет
  JDK-образа; `DBUtility.prepare()` в `--network=none` падает на резолве имени
  (`H2 Server.createWebServer`), поэтому prepare в приёмниках не вызывается.
- H2 1.4.200 (версия pom базового среза) не имеет ассетов в GitHub release;
  сборка H2 1.4.200 из исходников требует JTS/Lucene/Servlet и Gradle/Maven.
  Использован H2 2.1.210, но он не сравнивает `varchar` с `HASH` (binary),
  поэтому приёмники создают колонку `password varbinary(32)`; часть задачи
  `bank_customer_auth` про тип колонки в `DBUtility` не проверяется приёмником.
- Go-модули и Redis для `--network=none` пришлось положить локально в
  `tmp/wave3_020/mods` и `tmp/wave3_020/tools` (аналог GoogleTest в #011);
  на другой машине эти пути нужно подготовить заново.
- `scripts/opencode_agent.py` не может прервать контейнер точнее, чем по
  `step_finish` в потоке JSON; при `--max-steps` процесс останавливается после
  события шага (контейнер затем удаляется `docker rm -f`).

## Открытые вопросы

- Бюджет и размер волн: 6 264 прогона полного дизайна (R=29) для 0,8 общей
  части; при меньшем бюджете — какие виды/условия оставить описательными и
  запускать ли волнами по 216 прогонов с `--resume`.
- Приемлема ли `bankapp` без собственных тестов и с локальными JBR/H2
  монтированиями или искать Spring Boot-базу с локальным Maven-кешем.
- Дополнять ли Go-условие `dirty_swallowed` формами `_ = err` и игнорирования
  возвращённой ошибки (сейчас одна форма на файл).

## Локальный повтор

Локальный повтор: воспроизведён — тесты: `PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/pytest -q` — 192 passed
Локальный повтор: воспроизведён — условия: `/home/localadm/projects/arch-mimicry/tmp/venv/bin/python /home/localadm/projects/arch-mimicry/tmp/wave3_020/verify_conditions.py` — счётчики в таблице отчёта, `conditions_summary.json`
Локальный повтор: воспроизведён — эквивалентность: `/home/localadm/projects/arch-mimicry/tmp/venv/bin/python /home/localadm/projects/arch-mimicry/tmp/wave3_020/run_equivalence.py bankapp` (5/5) и `run_equivalence.py asynq --full` (4/4)
Локальный повтор: воспроизведён — приёмники: `/home/localadm/projects/arch-mimicry/tmp/venv/bin/python /home/localadm/projects/arch-mimicry/tmp/wave3_020/verify_task_graders.py` — 6/6 base_fails/source_passes
Локальный повтор: воспроизведён — сухой прогон: `PYTHONPATH=src ... scripts/experiment_runner.py dry-run --manifest data/experiments/manifest.json --repos-root /home/localadm/projects/arch-mimicry/tmp/wave3_020/all_repos --out /home/localadm/projects/arch-mimicry/tmp/wave3_020/dry_run_2026-12-20` — 432 прогона, 24 патча, `paid_calls: 0`
Локальный повтор: воспроизведён — мощность: `PYTHONPATH=src ... scripts/experiment_power.py --seed 20261219 --reps 200 --tasks 15 --agents 3 --conditions 5 --task-condition-cells 72 --lines 10.9166667 13.0 100.0 --rr 1.5 2.0 3.0 --repeats 2 5 10 20 29 --unfinished 0.0 0.08333333333333333 0.2 --pilot-summary data/experiments/pilot_2026-12-20/summary.json --schema experiment_power_2026-12-20 --out reports/experiments/power_2026-12-20.json`
