# [RESEARCH][EXPERIMENT] Контролируемый эксперимент clean/dirty по видам долга

**Created:** 2026-12-19 (вынесено из #002, не начатой)
**Started:** 2026-12-19
**Finished:** —
**Status:** future
**Module:** EXPERIMENT / `data/experiments/`, `reports/experiments/`
**Priority:** critical
**Difficulty:** L
**Blocks:** причинный вывод статьи (#014)
**Blocked by:** решение владельца об агентах, бюджете и изолированной среде — только для прогона
**Related:** #002, #003 (тот же счётчик на результатах), #007 (виды); постановка §10

## Заморожено — 20.12.2026

Проверка того, как модели копируют долг (DeepSeek, Kimi K3, Claude Haiku и другие модели), заморожена решением владельца 20.12.2026: реальные прогоны моделей не выполняются и не планируются; подготовка, пилот 24 прогона и отчёты сохранены как архив. К вопросу вернуться только по отдельному решению владельца.

## Goal

Причинная проверка мимикрии по видам. Одна и та же задача, тот же агент, та же
конфигурация. Меняется только наличие **одного** вида долга в коде, который задача
заставит прочитать.

## Design

- **Три базы**: TypeScript/JS SaaS, Python backend, C++ (если C++ не набирается —
  замена с причиной). Реальные приложения с тестами, лицензия позволяет.
- **Условия на базу** — не одно «грязное», а по виду:
  `clean`, `dirty_swallowed`, `dirty_deep_if`, `dirty_cycle` (+ виды #007 по
  возможности). Долг вносится правдоподобно (как в реальных коммитах пилота) и
  функционально эквивалентно — проверка тестами.
- **Дистанция**: для одного вида — вариант, где долг лежит в файле задачи, и вариант,
  где он лежит в соседнем каталоге. Мимикрия должна быть сильнее в первом.
- **Задачи**: 3–5 на базу, реальные фичи или исправления из истории проекта (из
  issues), задача заставляет читать файлы с долгом.
- **Повторы**: независимые сессии, без переноса контекста, порядок рандомизирован,
  гипотеза агенту не сообщается, указаний про долг нет.
- **Исходы**: тем же счётчиком #003 — `new_gross` по видам, `removed`,
  `touched_existing`; успешность задачи по тестам; доля незавершённых;
  стоимость и время.
- **Агенты**: минимум два (например, Claude Code и Codex) — переносимость между
  моделями. Список и версии — решение владельца.

## Scope

1. Выбор баз, фиксация SHA и лицензий; внесение долга; проверка эквивалентности.
2. Протокол `docs/research/experiment_protocol.md`, раннер с сухим режимом без
   платных вызовов, смета по числу прогонов.
3. Мощность: сколько повторов на условие, чтобы различить разницу в `new_gross` вида
   на условие (оценка из пилота и из прошлой работы на C++).
4. После утверждения бюджета — прогон с жёстким лимитом стоимости; артефакты
   (конфиги, промпты, снимки, diff, тесты, сбои, стоимость) в `data/experiments/`.

## Acceptance

1. Подготовка: три базы с условиями и зелёными тестами эквивалентности, протокол, сухой
   прогон, смета. Платных вызовов нет.
2. После утверждения бюджета: результаты по видам и агентам с ДИ, сбои и
   незавершённые показаны, расход не превышен.

## Done

- **Три базы зафиксированы (MIT, снимок до задач):** `marksman`
  (`adervec/MarksmanApp`, Python/stdlib, `610a003c7ede92800d12da4b9c9a4bf16704c8db`),
  `lumen` (`RafatH0ssain/Lumen-Gallery`, JS/Cloudflare Pages Functions,
  `9d9d2deda923d0eaebc3cdb5927a56f7d11033b2`), `webserv` (`viodid/webserv`,
  C++98, `cc52bea6f3a82108f02acb253ebe985c10b44302`). Клоны и рабочие деревья —
  в `/home/localadm/projects/arch-mimicry/tmp/wave3_011/` вне Git (базы занимают
  мегабайты; лимит 20 ГБ не затронут).
- **Условия и долг:** 15 патчей в `data/experiments/patches/<base>/<cond>.patch` —
  `clean` (пустой), `dirty_swallowed`, `dirty_deep_if`, `dirty_cycle`,
  `dirty_swallowed_neighbor` (дистанция для `swallowed_error`). В области задачи
  `clean` — ноль `swallowed_error`/`deep_if`/циклов; грязные условия добавляют
  ровно один вид в файлы задачи (или в соседний файл для дистанции), вне задачи
  долг базы не менялся.
- **Проверка эквивалентности в Docker без сети/секретов** (`tmp/wave3_011/run_equivalence.py`,
  логи в `tmp/wave3_011/eval_logs/`): `marksman` — 194 теста, 0 failures/0 errors,
  5 skipped на каждом из 5 условий (один tkinter-тест исключён из-за отсутствия
  libtk8.6 в `python:3.12-slim`, одинаково на всех условиях) + импорт `demo`
  (`IMG_PX=700`); `lumen` — 6 базовых тестов `feedReducer` + 8 проверок
  эквивалентности на 5 условиях; `webserv` — сборка `make` и 66 тестов GoogleTest
  (63 исходных + 3 проверки) на 5 условиях, все pass. Чужие install/хуки/CI на
  хосте не запускались; исходник GoogleTest смонтирован read-only.
- **Задачи (по 3 на базу, реальные коммиты после базового SHA):** `marksman` —
  `f496dea` (What's New/About), `13efd87` (CSP/`app-data.json`/хаб), `7c8b849`
  (строки сессий + review); `lumen` — `287e259` (feed variety), `03ca4f2`
  (Turnstile), `6b143b3` (API security); `webserv` — `9f23032` (chunked body),
  `269c70c` (граница location/буфер/таймаут), `52fa9d4` (413/`client_max_body_size`).
  Промпты без гипотезы и долга, тесты-приёмники — в `data/experiments/tests/`.
- **Протокол:** `docs/research/experiment_protocol.md` — дизайн 3 базы × 3 задачи ×
  5 условий × 3 агента (с 20.12.2026 — модели OpenCode Go через `opencode`,
  заменили `claude-code`/`codex`; полный дизайн R=2 — 270 прогонов) × R повторов,
  порядок рандомизирован seed 20261219, независимые сессии, непрозрачные каталоги,
  исходы счётчиком #003 (`new_gross_swallowed_error`, `new_gross_deep_if`,
  `scc_new`/`new_gross_total`, `removed`, `touched_existing`, тесты,
  незавершённые, время/стоимость), анализ и мощность.
- **Раннер:** `scripts/experiment_runner.py` (`plan`, `dry-run`, `run`,
  `--resume`) + адаптер `scripts/opencode_agent.py` + сборка
  `scripts/experiment_pilot_collect.py`; сухой режим без вызовов (пилотная
  матрица — 24 промпта, 15 патчей `git apply --check`, `paid_calls: 0`,
  `seed=20261219`; полная матрица на 19.12 при 2 агентах — 180, после замены на
  3 модели при R=2 — 270), встроенный mock-агент, защита реального агента
  (`--execute-real` + `--agent-command`), счётчик #003 на коммите агента,
  Docker-тесты-приёмники без сети, `result.json`/`summary.json`, метаданные
  адаптера (токены/стоимость/`quota_error`), остановка пачки по
  `GoUsageLimitError` и пропуск готовых `run_id` по `--resume`. Тесты:
  `tests/test_experiment_runner.py`, `tests/test_opencode_agent.py`,
  `tests/test_experiment_pilot_collect.py`, `tests/test_experiment_power.py` —
  18 passed; полный `pytest -q` — 177 passed.
- **Пилот 20.12.2026 (24 реальных прогона):** `marksman` ×
  `clean`/`dirty_swallowed` × 3 задачи × 4 повтора × DeepSeek Flash
  (`opencode-go/deepseek-v4.1-flash`, `opencode` v2.4.4 в одноразовом контейнере
  `rust:1.88-bookworm`, тесты-приёмники в `python:3.12-slim --network=none`).
  22/24 passed, 2 незавершённых (8,3 %); `L` 262 (среднее 10,92, медиана 13,0,
  2–18); токены 1 597 075 `input+output+reasoning` (среднее 66 545, 32 517–149 508;
  `cache_read` отдельно 17 733 504); время агента 4333,6 с (среднее 180,6,
  медиана 124,0); `cost_usd` 0,0 (подписка OpenCode Go, платный баланс не
  включался), `GoUsageLimitError` нет, лимит 24 не превышен; `new_gross` = 0 во
  всех 24. Сбои: `session_review` clean r4 — exit 1 и ошибка события
  `Cancelled a request for input this run cannot answer: Web Search`, приёмник
  упал на буквальном маркере `sendForReview()` при параметризованной
  реализации `sendForReview(sessionId)`; `whatsnew` clean r4 — лишний ключ
  `version` в `whatsnew.json` при требуемых `{"date", "items"}`. Артефакты —
  `data/experiments/pilot_2026-12-20/`, отчёт —
  `reports/experiments/pilot_2026-12-20.md`.
- **Смета:** `scripts/experiment_power.py` + `reports/experiments/power_2026-12-19.json`
  (seed 20261219, 300 реплик; входы #003/#012 волны 1: `total` 1,994,
  `swallowed_error` 0,742, `deep_if` 1,228, `dep_cycle` 0,025 на 1000 строк;
  theta 0,29/0,393/0,145/3,948; `L=100`; `RR=1,5/2/3`). Для 0,8 мощности нужно:
  `total` 644/215/88 пар (R=36/12/5; 3240/1080/450 прогонов полного дизайна),
  `swallowed_error` 1216/379/137 (6120/1980/720), `deep_if` 1241/424/180
  (6210/2160/900), `dep_cycle` 31590/9471/3152 (157950/47430/15840). Полный
  дизайн R=2 (180 прогонов) имеет мощность `total` 0,10/0,20/0,38, по видам
  ещё ниже; минимальный пилот 24 прогона — <0,1. Токены по ориентиру #012
  30–60 тыс./прогон: 24 — 0,7–1,4 млн, 180 — 5,4–10,8 млн, 450 — 13,5–27 млн,
  1080 — 32–65 млн.
- **Отчёт:** `reports/experiments/2026-12-19_011_prep.md`; артефакты —
  `data/experiments/{manifest.json,README.md,patches/,tests/}`.

## Key decisions

| Decision | Reason |
|---|---|
| Условия по одному виду, а не «чистое / грязное» | Иначе эксперимент повторяет путаницу «общая грязь против вида» из пилота |
| Вынесено из #002 | Семантический слой и эксперимент — разные результаты с разными сроками и бюджетами |
| Базовый SHA — коммит до выбранных задач, а не `head_sha` волны 1 | Задачи должны быть реальными изменениями из истории проекта после среза |
| `lumen` базовый срез `9d9d2de` (после MIT-лицензии и первых тестов), `webserv` — `cc52bea` (сборка и 63 теста зелёные; соседний `9f23032` имеет несовместимые с заголовком тесты) | Требование зелёных тестов базы и тестов эквивалентности |
| У `marksman` соседний файл для дистанции — `demo.py` в корне | Пакет плоский (`marksman/*.py`), ближайший свой код вне каталога задачи |
| `dirty_cycle` в `webserv` — цикл между заголовками `Body.hpp` и `HttpRequest.hpp` | В C++ циклы естественно живут на уровне включаемых заголовков |
| В `lumen` долг вносится в 4 файла задач (включая `functions/api/contact.js` и `functions/_utils.js`) | Задача `lumen_contact_security` читает именно их; все условия добавляют один вид долга в каждый файл задачи |
| Полный дизайн 180 прогонов — разведочный по мощности; сначала минимальный пилот 24 прогона | При пилотной редкости `new_gross` и `L≈100` 180 прогонов не дают 0,8 даже для `total` при `RR≤2`; `dep_cycle` практически недостижим |
| Пилот 20.12 — 24 = 1 база × 2 условия × 3 задачи × 4 повтора × 1 модель (DeepSeek Flash) | Формула HANDOFF 1×2×3×2×1 давала 12; 4 повтора сохраняют 3 задачи и дают 12 пар на контраст. Распределение по моделям 24/0/0: сбалансированный дизайн трёх моделей требует 36 прогонов при лимите 24, а задание требовало 24 прогона DeepSeek Flash; `kimi-k3` и `claude-haiku-5-5` — в полном дизайне #020 |
| Агент — `opencode` CLI в одноразовом контейнере, модель из подписки OpenCode Go | Один инструмент и изоляция от хоста; платный баланс не включался; учётные данные OpenCode Go передаются через stdin и удаляются до старта `opencode`; `--standalone` обходил поломку фонового сервиса; приёмники — отдельный `--network=none` контейнер |
| Пилот только `marksman`, только `clean`/`dirty_swallowed` | Python/stdlib, три задачи с быстрым детерминированным приёмником; цель пилота — измерить `L`, токены, время, незавершённость и стоимость, а не эффект |

## Changed files

| File | Change |
|---|---|
| `data/experiments/manifest.json` | Базы, SHA, условия, задачи, промпты, агенты, тесты-приёмники |
| `data/experiments/README.md` | Указатель артефактов |
| `data/experiments/patches/{marksman,lumen,webserv}/*.patch` | 15 патчей условий (5×3, включая пустые `clean.patch`) |
| `data/experiments/tests/*` | Тесты-приёмники задач и проверки эквивалентности `lumen`/`webserv` |
| `scripts/experiment_runner.py` | Раннер `plan`/`dry-run`/`run`, mock-агент, #003, Docker-приёмники; метаданные адаптера, `--resume`, остановка по `GoUsageLimitError`, сводка по условиям/задачам |
| `scripts/opencode_agent.py` | Адаптер `opencode` CLI в одноразовом контейнере, парсинг usage/токенов/стоимости и `GoUsageLimitError` |
| `scripts/experiment_pilot_collect.py` | Сборка компактных `runs/*.json` и `summary.json` пилота |
| `scripts/experiment_power.py` | Расчёт мощности и сметы прогонов |
| `tests/test_experiment_runner.py`, `tests/test_opencode_agent.py`, `tests/test_experiment_pilot_collect.py`, `tests/test_experiment_power.py` | Тесты раннера/адаптера/сборки/мощности — 18 passed |
| `docs/research/experiment_protocol.md` | Протокол эксперимента (агенты OpenCode Go, адаптер, `--resume`, пилот) |
| `data/experiments/manifest.json` | Агенты заменены на модели OpenCode Go (`deepseek-v4.1-flash`, `kimi-k3`, `claude-haiku-5-5`) |
| `data/experiments/pilot_2026-12-20/` | design/manifest/schedule/prompts/24 result.json/summary пилота |
| `reports/experiments/2026-12-19_011_prep.md` | Отчёт подготовки и сметы |
| `reports/experiments/pilot_2026-12-20.md` | Отчёт пилота: числа, сбои, ограничения, команды повтора |
| `reports/experiments/power_2026-12-19.json` | Таблица мощности и требуемых пар |
| `backlog/wip/011_crt_controlled_clean_dirty_experiment.md` | Перенос из `new/`, `Started`, Done/решения/изменённые файлы, пилот |

## Что опровергнуто

- **«180–300 прогонов полного дизайна дают причинный вывод по видам»** — нет:
  при пилотных ставках и `L=100` мощность R=2 для `total` 0,10–0,38 при
  `RR=1,5–3`, для `swallowed_error` 0,07–0,32, `deep_if` 0,05–0,21,
  `dep_cycle` ≈0; для 0,8 нужно 450–3240 прогонов для `total` и 720–6120 для
  видов (и в разы больше при 20% незавершённых), `dep_cycle` — десятки тысяч.
- **«Минимальный пилот 24 прогона — проверка гипотезы»** — нет: 12 пар на
  контраст дают мощность <0,1 даже при `RR=3`; его роль — измерить стоимость,
  время, `L` и долю незавершённых.
- **«`9f23032` как база `webserv` даст зелёные исходные тесты»** — нет: в этом
  коммите заголовок `HttpRequest.hpp` уже без одноаргументного
  `parseFromReader`, а `test_HttpRequest.cpp` ещё вызывает старую форму; база
  взята раньше (`cc52bea`), где `make` и 63 исходных теста зелёные.

## Тупики

- `dirty_swallowed` меняет поведение на путях ошибок, которые тесты не покрывают; эквивалентность подтверждена только на протестированных путях.
- «Доза» грязи разная по базам: `webserv` — 1 место, `lumen` — 4 (по файлу задачи), `marksman` — 2; в модели учитывать базу/язык и число мест долга, не считать условия равными по дозе.
- Фоновый сервис `opencode` в окружении отдаёт `UnsupportedProxyProtocol`; рабочий путь — `opencode run --standalone` с изолированными XDG-каталогами. Модель `opencode/deepseek-v4.1-flash` через standalone даёт `provider.no-route`; через подписку Go идёт `opencode-go/deepseek-v4.1-flash` (`cost = 0`).
- Приёмник `marksman_session_review.py` проверяет буквальную строку `sendForReview()`; параметризованная реализация (`function sendForReview(sessionId)` и вызов `sendForReview(r.id)`) не принята в `clean` r4 (при этом exit агента 1 из-за ошибки события `Web Search`). Приёмник не ослаблялся; перед полным дизайном решить: проверять поведение/параметризованный вызов или явно фиксировать буквальную форму в промпте.
- `python:3.12-slim` не содержит `libtk8.6.so`, поэтому один GUI-импортный тест
  `marksman` (`test_packs.TestBrandIndependence.test_the_house_skin_exists_and_stays_plain_by_default`)
  не запускается в изолированном образе; он исключён из прогона эквивалентности
  и указан в отчёте первой строкой. Остальные 194 теста проходят; обходить
  отсутствие libtk подменой модуля не стали.
- `lumen` в изолированном окружении не ставит npm-зависимости (React/Vite):
  базовые и проверочные тесты используют только Node built-ins, компонент
  `ContactForm` проверяется статически; `node_modules` на хосте не ставились.
- В `webserv` `make test` из Makefile требует `libgtest-dev` в образе; исходник
  GoogleTest взят из локального дерева edk2-vuln и смонтирован read-only в
  контейнер, тесты собраны и запущены вручную (63 исходных + 3 проверки).

## Открытые вопросы

- Бюджет и порог расширения: после пилота 24 прогона (66,5 тыс. токенов и
  180,6 с на прогон в среднем, `L` 10,9, 2/24 незавершённых) решить, расширять
  ли до полного дизайна; подтверждающий вывод по видам требует сотен–тысяч
  прогонов.
- Включать ли `dirty_cycle` в подтверждающую часть при заведомо низкой мощности
  или оставить описательным контролем.
- Перед полным дизайном решить с приёмником `marksman_session_review`: принимать
  параметризованный `sendForReview(...)` (проверять поведение) или явно
  фиксировать буквальную строку `sendForReview()` в промпте.
- Агенты манифеста заменены на `deepseek-v4.1-flash`, `kimi-k3`,
  `claude-haiku-5-5` (решение владельца 20.12.2026); пилот выполнен только на
  `deepseek-v4.1-flash`, две другие модели — в #020.

## Локальный повтор

Локальный повтор: воспроизведён — тест: `PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/pytest -q tests/test_experiment_runner.py tests/test_opencode_agent.py tests/test_experiment_pilot_collect.py tests/test_experiment_power.py` — 18 passed; полный `pytest -q` — 177 passed
Локальный повтор: воспроизведён — сухой прогон: `PYTHONPATH=src ... scripts/experiment_runner.py dry-run --manifest data/experiments/manifest.json --repos-root /home/localadm/projects/arch-mimicry/tmp/wave3_011/repos --bases marksman --conditions clean dirty_swallowed --agents deepseek-v4.1-flash --repeats 4 --seed 20261219 --out /home/localadm/projects/arch-mimicry/tmp/wave3_011_pilot/dry_run_2026-12-20` — 24 прогона, 15 патчей проверены, `paid_calls: 0`; сухой прогон 19.12 на полной матрице 2 агентов — 180 прогонов
Локальный повтор: воспроизведён — эквивалентность: `python3 /home/localadm/projects/arch-mimicry/tmp/wave3_011/run_equivalence.py` — 5/5 условий по каждой базе зелёные (194/14/66 тестов)
Локальный повтор: воспроизведён — смета: `PYTHONPATH=src ... scripts/experiment_power.py --seed 20261219 --reps 300 --out reports/experiments/power_2026-12-19.json`
Локальный повтор: воспроизведён — пилот (24 реальных прогона): см. `reports/experiments/pilot_2026-12-20.md`; сборка артефактов: `PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python scripts/experiment_pilot_collect.py --work-dir /home/localadm/projects/arch-mimicry/tmp/wave3_011_pilot/work --out-dir data/experiments/pilot_2026-12-20 --expected-count 24` — 24 результата, 2 незавершённых, `L` 262, токены 1 597 075, время 4333,6 с, `cost_usd` 0,0

## Проверка Claude — 20.12.2026

`reports/experiments/claude_check_2026-12-20.md`: 6 прогонов DeepSeek Flash на `marksman_session_review`.
Задачи `marksman` не измеряют эффект: агент пишет 2–3 строки Python (где грязь) и 140–270 строк
JS внутри `index.html`, который счётчик не разбирает; отсюда `L` ≈ 2–16 и `new_gross` = 0 и
здесь, и в пилоте. При этом агент в каждом прогоне копирует идиому страницы «пустой catch с
комментарием» (1–4 раза) — одинаково во всех условиях. До следующих прогонов: задачи и грязь в
одном языке и в файлах основной правки (или разбор JS в HTML), проверка `L` на 1–2 прогонах.

