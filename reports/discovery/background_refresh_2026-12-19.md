# Фоновое пополнение каталога — 2026-12-19

Реализованы `run --background`, скользящие окна поиска, обновление истории
принятых репозиториев, `--deepen-history` и суточные поля в `status`. LLM не
используются, запись в GitHub не выполняется. Тесты: **79 passed**
(`PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/pytest -q`).

## Что изменилось

- `src/archmimicry/background.py` — журнал шагов в `background_steps` (ключ шага
  уникален), состояния окон и шагов с таблицами переходов, очереди `search_streams`
  / `search_windows`, состояние обновления истории `repo_history`, ротация шагов
  поиск → скрининг → refresh → deepen.
- `src/archmimicry/cli.py` — команда `run --background` (цикл до SIGINT/SIGTERM,
  шаг завершается, затем процесс выходит), `--once`, `--max-steps`,
  `--interval-seconds`, `--deepen-history COMMITS`. Журнал шагов пишется JSON-строками
  в stderr и в таблицу `background_steps`.
- `src/archmimicry/git_ops.py` — `fetch_branch_blobless` и
  `deepen_history_blobless`: `git fetch --filter=blob:none --no-tags` без checkout,
  обновление локальной ветки на удалённый SHA; `--deepen=N` для истории без
  содержимого.
- `src/archmimicry/config.py`, `configs/pilot.yaml` — секция `background`:
  6-часовые окна, `window_fields: [pushed, created]`, lookback 1 окно, refresh
  истории раз в 6 часов.
- `src/archmimicry/db.py` — таблицы фона и `repos.discovered_at`; миграция старого
  каталога заполняет `discovered_at` временем записанного перехода `discovered`.
- `src/archmimicry/status.py` — `last_24h` (прибыло репозиториев по статусам и
  когортам, запросы и ошибки API, шаги фона) и `background` (окна, шаги,
  `refresh_due`, последние упавшие шаги).
- Фоновый режим не вызывает `select`, `sample`, `export`, `report` и не меняет
  `data/samples/` и `data/catalog/exports/`.

## Проверка остановки и повторного старта (приёмка п. 1)

Копия рабочего каталога лежит в
`/home/localadm/projects/arch-mimicry/tmp/wave2_016/` (203 MiB с двумя копиями БД).
Кэш после фоновых шагов — 5 612 414 байт; вместе с копией одного принятого клона
`970793315` для проверки fetch — 5 722 303 байт (`du -sb`). Основной клон не
изменялся, замороженные файлы сверены до и после:

```bash
sha256sum -c /home/localadm/projects/arch-mimicry/tmp/wave2_016/frozen_before.sha256
(cd /home/localadm/projects/arch-mimicry/tmp/wave2_016 && sha256sum -c copy_frozen_before.sha256)
```

Запуск 1 — демон с интервалом простоя 1 с; SIGTERM отправлен скриптом во время
шага `screen:180778364:attempt:2`:

```bash
PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python -m archmimicry \
  --config /home/localadm/projects/arch-mimicry/tmp/wave2_016/configs/pilot.yaml \
  run --background --interval-seconds 1
```

- Журнал после остановки: шаг `search:1:page:1:attempt:0` — `done`, 15:29:18–15:29:24;
  шаг `screen:180778364:attempt:2` — `done`, 15:29:24–15:29:32. SIGTERM пришёл
  в 15:29:24 во время шага скрининга; процесс завершил шаг и вышел с кодом 0
  через 7,275 с. Строка состояния процесса:
  `{"deepened":0,"refreshed":0,"screened":1,"search_pages":1,"steps_done":2,"steps_failed":0,"stopped":true,"windows_done":0}`.
  Запущенных шагов (`state='running'`) не осталось.
- Запуск 2 после остановки:

```bash
PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python -m archmimicry \
  --config /home/localadm/projects/arch-mimicry/tmp/wave2_016/configs/pilot.yaml \
  run --background --once --max-steps 2
```

  Появились только новые шаги `search:1:page:2:attempt:0` (15:29:43–48) и
  `screen:746641035:attempt:2` (15:29:48–50; репозиторий вернулся в `candidate` с
  `clone_failed`, шаг завершён). Страница 1 и репозиторий `180778364` повторно не
  обрабатывались.
- Итог копии до/после обоих запусков: репозиториев 4742 → 4929, `search_hits`
  4937 → 5137, запросов API 50 → 52, окно 1 `done` (`pages_fetched=2`, `hits=200`,
  `new_repos=187`, `total_count=842`), в журнале 4 шага, дублей `step_key` — 0.
  Репозиторий `180778364`: `candidate/analysis_error` с `attempts=1` → `screened`,
  `attempts=2`, переход `screen_claim` для него один (с 1 до 2), `status='screening'`
  в каталоге — 0.

Дублями здесь считаются: повтор `step_key` в `background_steps`; повторный переход
`screen_claim`/повторная обработка уже завершённого репозитория; повторный запрос
страницы окна; повторная строка репозитория с тем же GitHub id или `search_hits` с тем
же `(run_id, repo_id)`. Команды проверки:

```bash
sqlite3 /home/localadm/projects/arch-mimicry/tmp/wave2_016/data/catalog/catalog.sqlite \
  "select id,step_key,kind,state,started_at,finished_at from background_steps order by id;"
sqlite3 /home/localadm/projects/arch-mimicry/tmp/wave2_016/data/catalog/catalog.sqlite \
  "select count(*)-count(distinct step_key) from background_steps;"
sqlite3 /home/localadm/projects/arch-mimicry/tmp/wave2_016/data/catalog/catalog.sqlite \
  "select state,next_page,pages_fetched,hits,new_repos,rejected_new,total_count from search_windows where id=1;"
sqlite3 /home/localadm/projects/arch-mimicry/tmp/wave2_016/data/catalog/catalog.sqlite \
  "select status,status_reason,attempts from repos where id=180778364;"
sqlite3 /home/localadm/projects/arch-mimicry/tmp/wave2_016/data/catalog/catalog.sqlite \
  "select count(*) from repo_transitions where repo_id=180778364 and to_status='screening' and reason='screen_claim';"
```

Проверка реального blobless-fetch на копии принятого клона
`/home/localadm/projects/arch-mimicry/tmp/wave2_016/data/cache/repos/970793315`
(`vaugouin/subtitle-translate`): `fetch_branch_blobless` вернул тот же SHA
(`8b983a8250a2`), новых коммитов 0, объектов до и после одинаково
(`commit` 12, `tree` 14, `blob` 11), размер клона 109 659 → 109 889 байт (+230),
конфигурация `remote.origin.promisor=true`, `partialclonefilter=blob:none`.
Результат лежит в `refresh_fact.txt` той же копии.

Тесты остановки и повтора: `test_window_pages_resume_after_stop_without_duplicates`,
`test_signal_stop_during_step_finishes_step_then_exits`,
`test_screen_resume_after_crash_keeps_single_claim`,
`test_screen_restart_moves_to_next_repo_not_first`,
`test_failed_window_waits_backoff_and_retries_same_page`,
`test_refresh_history_fetches_new_commit_once_and_schedules_next`,
`test_deepen_history_blobless_advances_without_content_and_is_idempotent`,
`test_sliding_windows_advance_cursor_when_time_moves`.
Проверка красная на дефекте: при временной правке `page = 1` вместо `next_page`
тест `test_window_pages_resume_after_stop_without_duplicates` падает на
`UNIQUE constraint failed: background_steps.step_key` (после проверки правка
возвращена).

## Таймер Legion: команды включения и отката

Таймер не включался, фоновый процесс после проверки остановлен. Таймер запускает
ограниченный проход `--once --max-steps 20` каждые 15 минут; альтернатива —
долгий сервис `run --background` с `Restart=always`.

Включение (после слияния ветки, чтобы основной `configs/pilot.yaml` содержал
секцию `background`):

```bash
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/arch-mimicry-background.service <<'EOF'
[Unit]
Description=arch-mimicry background catalog refresh

[Service]
Type=oneshot
WorkingDirectory=/home/localadm/projects/arch-mimicry
Environment=PYTHONPATH=/home/localadm/projects/arch-mimicry/src
ExecStart=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python -m archmimicry --config /home/localadm/projects/arch-mimicry/configs/pilot.yaml run --background --once --max-steps 20
Nice=10
EOF
cat > ~/.config/systemd/user/arch-mimicry-background.timer <<'EOF'
[Unit]
Description=arch-mimicry background catalog refresh every 15 minutes

[Timer]
OnCalendar=*:0/15
Persistent=true
Unit=arch-mimicry-background.service

[Install]
WantedBy=timers.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now arch-mimicry-background.timer
systemctl --user list-timers arch-mimicry-background.timer
journalctl --user -u arch-mimicry-background -f
```

Откат:

```bash
systemctl --user disable --now arch-mimicry-background.timer
systemctl --user stop arch-mimicry-background.service
rm -f ~/.config/systemd/user/arch-mimicry-background.service \
      ~/.config/systemd/user/arch-mimicry-background.timer
systemctl --user daemon-reload
```

## Сутки на Legion (приёмка п. 2): что мерить

Запуск на сутки в этой сессии не выполнялся. После включения таймера снять
начальные и конечные числа:

```bash
PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python -m archmimicry \
  --config /home/localadm/projects/arch-mimicry/configs/pilot.yaml status
sqlite3 /home/localadm/projects/arch-mimicry/data/catalog/catalog.sqlite \
  "select count(*) from repos where discovered_at >= strftime('%Y-%m-%dT%H:%M:%SZ','now','-1 day');"
sqlite3 /home/localadm/projects/arch-mimicry/data/catalog/catalog.sqlite \
  "select resource,status,count(*) from api_usage where ts >= strftime('%Y-%m-%dT%H:%M:%SZ','now','-1 day') group by 1,2;"
sqlite3 /home/localadm/projects/arch-mimicry/data/catalog/catalog.sqlite \
  "select kind,state,count(*) from background_steps where started_at >= strftime('%Y-%m-%dT%H:%M:%SZ','now','-1 day') group by 1,2;"
du -sb /home/localadm/projects/arch-mimicry/data/cache
sha256sum /home/localadm/projects/arch-mimicry/data/samples/pilot_manifest.* \
  /home/localadm/projects/arch-mimicry/data/catalog/exports/*
```

В отчёт за сутки внести: число прибывших репозиториев по статусам/когортам и
`search_windows` (`hits/new_repos`), расход API (`api_usage` по resource/status и
ошибкам), занятость диска (`status` disk + `du -sb data/cache`, потолок
21 474 836 480 байт), число шагов и окон по состояниям, упавшие шаги с
`error_code` (`status` и `background_steps`), совпадение sha256 замороженных файлов.

## Решения сверх задачи

- 6-часовые окна, lookback 1 окно и refresh истории раз в 6 часов — стартовые
  значения `configs/pilot.yaml`, владельцем не подтверждены (тег `DECISION` в
  конфиге).
- Шаги выполняются последовательно, по одному journal-row; ротация поиск → скрининг
  → refresh → deepen, чтобы очередь скрининга не вытесняла refresh (тег `DECISION`
  в `background.py`).
- `--deepen-history N` задаёт итоговое число дополнительных коммитов на принятый
  репозиторий; повтор с тем же N работу не повторяет, больший N углубляет дальше
  (тег `DECISION` в `background.py`).
- Принятые репозитории без записи `repo_history` получают первый refresh сразу при
  первом фоновом запуске (тег `DECISION` в `background.py`).
- `refresh` обновляет локальную ветку blobless-клонов и `repo_history`, но не меняет
  `repos.head_sha` и замороженные экспорты.
- Таймер предложен как `--once --max-steps 20` каждые 15 минут; число шагов и период
  можно подобрать после суток.

## Открытые вопросы и ограничения

- Окно поиска ограничено `search_pages_per_strategy: 2` (200 попаданий): первое
  окно `ts_nextjs_apps/pushed` имело `total_count=842`, взято 200. Для охвата
  популярных окон нужно решить, уменьшать ли окно или увеличивать число страниц
  после суток на Legion.
- Семантика `--deepen-history N` (итоговое число, а не прирост за вызов) — решение
  агента; если #015 нужны инкрементальные углубления, достаточно передавать
  возрастающее N.
- У `screened` репозитория `last_error` от прошлой попытки не очищается существующим
  `lifecycle.transition`; на фоновый шаг это не влияет.
