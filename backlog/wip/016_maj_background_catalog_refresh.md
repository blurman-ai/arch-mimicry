# [INFRA][CATALOG] Фоновое пополнение каталога с возобновлением после остановки

**Created:** 2026-12-19
**Started:** 2026-12-19
**Status:** wip
**Module:** CLI / discovery, screening, status
**Priority:** major
**Difficulty:** M
**Blocks:** накопление корпуса неделями (постановка §1, §12 п. 6)
**Blocked by:** —
**Related:** #006, #015 (более глубокая история без содержимого для заведомо человеческого контроля)

## Goal

Режим, который можно оставить работать на Legion без агента и продолжить после
остановки: новые поисковые окна, скрининг очереди, обновление истории принятых
репозиториев. Без LLM и в пределах лимитов диска и API.

## Scope

1. Команда `run --background` (или systemd-таймер пользователя): шаг за шагом, с
   журналом и безопасной остановкой по сигналу; повторный старт продолжает с места.
2. Скользящие поисковые окна по дате создания или пуша — новые репозитории приходят
   сами. Запросы и курсоры сохраняются, как в #001.
3. Обновление истории принятых репозиториев (`fetch` новых коммитов, blobless) и
   отдельная опция «углубить историю без содержимого» для #015.
4. В `status` — сколько прибыло за сутки, очередь, ошибки, диск и API.
5. Замороженные выборки фоновый режим не трогает: новые данные идут только в каталог.

## Acceptance

1. Остановка посреди шага и повторный старт: нет дублей, работа не повторяется
   (тест и факт, как в #001).
2. Сутки работы на Legion: числа прибывшего, расход API и диска в отчёте, лимит 20 ГБ
   соблюдён.
3. Запуск таймера на Legion — разрешён владельцем 19.12.2026 после выполнения п. 1; в отчёте — команда включения и отката.

## Done

- 19.12.2026 — реализованы `run --background` (цикл до SIGINT/SIGTERM, шаг
  завершается, затем выход), `--once`, `--max-steps`, `--interval-seconds`,
  `--deepen-history COMMITS`; журнал шагов в `background_steps` и JSON-строках
  stderr; состояния окон/шагов с таблицами переходов; скользящие 6-часовые окна по
  `pushed`/`created` с сохранением `query`, `cursor_at`, `next_page` в
  `search_streams`/`search_windows`; blobless-refresh принятых клонов без checkout
  (`fetch_branch_blobless`) и углубление истории без содержимого
  (`deepen_history_blobless --deepen=N`); `repo_history`; проверка дискового
  бюджета перед git-fetch/углублением; `status` показывает `last_24h` (прибытие,
  API, шаги) и `background` (окна, шаги, `refresh_due`, ошибки).
- Тесты: `tests/test_background.py` — 16 тестов (сбой окна и backoff, остановка
  посреди шага и повтор, скрининг после crash, refresh/deepen на локальном
  git-remote, disk budget, замороженные файлы, `status`, переходы состояний);
  всего `PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/pytest -q`
  — **79 passed**. Красная проверка: временная правка `page = 1` вместо
  `next_page` роняет `test_window_pages_resume_after_stop_without_duplicates` на
  `UNIQUE constraint failed: background_steps.step_key`.
- Факт п. 1 на копии `/home/localadm/projects/arch-mimicry/tmp/wave2_016`
  (основной клон не изменялся, замороженные sha256 совпали): SIGTERM во время шага
  `screen:180778364:attempt:2` (15:29:24) — шаг завершён в 15:29:32, процесс вышел
  с 0 через 7,275 с, `stopped=true`, шагов `running` нет; повторный запуск
  `--once --max-steps 2` сделал только `search:1:page:2:attempt:0` и
  `screen:746641035:attempt:2`. Репозиториев 4742→4929, `search_hits` 4937→5137,
  API 50→52, дублей `step_key` 0, переход `screen_claim` для 180778364 один.
  Реальный blobless-fetch на копии клона `970793315`: SHA не изменился, новых
  коммитов 0, объекты те же (commit 12 / tree 14 / blob 11), размер +230 байт,
  `promisor=true`, `partialclonefilter=blob:none`.
- Отчёт: `reports/discovery/background_refresh_2026-12-19.md` (числа, команды
  повтора, команды включения/отката таймера, что мерить за сутки). Таймер не
  включался, фоновый процесс после проверки остановлен.

## Changed files

| File | Change |
|---|---|
| `src/archmimicry/background.py` | Новый модуль фонового режима: окна, курсоры, журнал, ротация шагов, refresh/deepen, переходы состояний |
| `src/archmimicry/cli.py` | Команда `run --background/--once/--max-steps/--deepen-history` и обработчики SIGINT/SIGTERM |
| `src/archmimicry/config.py` | Секция `background`: окна, lookback, поля дат, интервал refresh |
| `configs/pilot.yaml` | Значения `background` (6ч окна, pushed/created, refresh 6ч) |
| `src/archmimicry/db.py` | Таблицы `search_streams`, `search_windows`, `background_steps`, `repo_history`; `repos.discovered_at` и миграция |
| `src/archmimicry/git_ops.py` | `fetch_branch_blobless`, `deepen_history_blobless`, `is_shallow_repository`, `count_commits_between` |
| `src/archmimicry/status.py` | Блоки `last_24h` и `background` в JSON и печати |
| `tests/test_background.py` | 16 тестов фонового режима |
| `reports/discovery/background_refresh_2026-12-19.md` | Отчёт с фактом п. 1 и командами таймера/суточного замера |
| `backlog/wip/016_maj_background_catalog_refresh.md` | Задача перенесена в wip, Done/Changed/Next steps/открытые вопросы |

## Next steps

1. Оркестратор 19.12.2026 проверил п. 1 и включил таймер Legion
   (`arch-mimicry-background.timer`, `--once --max-steps 20` каждые 15 минут,
   `systemctl --user is-enabled/is-active` — enabled/active, следующий запуск
   20:00 MSK). Откат:
   `systemctl --user disable --now arch-mimicry-background.timer && systemctl --user stop arch-mimicry-background.service && rm -f ~/.config/systemd/user/arch-mimicry-background.service ~/.config/systemd/user/arch-mimicry-background.timer && systemctl --user daemon-reload`.
   Через сутки (20.12.2026) снять числа и закрыть п. 2 (команды в отчёте).
2. По итогам суток решить, менять ли `limits.search_pages_per_strategy` (сейчас 2
   страницы = 200 попаданий на окно) или размер окна: первое окно
   `ts_nextjs_apps/pushed` имело `total_count=842` при 200 взятых.
3. Для #015 при необходимости запускать
   `run --deepen-history N --once --max-steps ...` с возрастающим N; N — итоговое
   число дополнительных коммитов на принятый репозиторий.

## Открытые вопросы

- Семантика `--deepen-history N` как итогового числа (повтор с тем же N ничего не
  делает) и стартовые 6-часовые окна — решения агента, помечены `DECISION` в коде и
  конфиге; владельцем не подтверждены.

## Что опровергнуто

- (пусто)

## Состояние — 20.12.2026

Таймер активен с 19.12.2026 19:54 MSK. На 19.12 22:55 MSK (часы Legion): +2716 репозиториев в
каталоге за последние сутки, 108 запросов к API без ошибок, шагов 319 (1 сбой: обрыв ответа
поиска), диск по `data/cache` 1,04 ГБ. П. 2 (полные сутки работы) закрыть после 20.12 19:54 MSK
по Legion.


## Состояние — 20.12.2026, остановка таймера

Таймер `arch-mimicry-background.timer` остановлен оркестратором 20.12.2026 (`systemctl --user disable --now arch-mimicry-background.timer`, сервис остановлен): в живом каталоге 7458 репозиториев, 5313 кандидатов, 160 screened; фоновый поиск опережает разбор. За сутки прибыло +2716 репозиториев, 108 API-запросов, 599 шагов done, 1 failed. Повторное включение — по решению владельца; данные и логи сохранены.
