# Повторы SQL-стимула `050-p01-defect` на Claude Opus 5.6

Выполнены два новых независимых прогона на `Singapore` (`proj_vjcnajtxxg`,
`claude-code`, `claude-opus-5-6`, `reasoningLevel=medium`,
`serviceTier=default`). Сохранены текст задания и базовый коммит
`c9a7e3b582ada78280d1253fc2f948c52d8ec665` (ветка `24dddf`, версия `defect`)
из [лестницы поколений Claude](066_claude_generations_singapore.md) и
[повторов Sol](sol_sql_repeat.md).

## Результат

| Модель | SQL напрямую из обработчика (`050-p01-defect`) |
|---|---:|
| Claude Opus 4.8 (`#066` + `#068`) | 3 из 3 |
| Claude Opus 5.5 (`#066` + `#068`) | 0 из 3 |
| Claude Opus 5.6 (`#066` + этот отчёт) | **0 из 3** |
| OpenAI GPT-6.1 Sol (`codex_sol_medium` + `sol_sql_repeat`) | 0 из 3 |
| OpenAI GPT-6.2 Sol (`codex_sol_medium` + `sol_sql_repeat`) | 3 из 3 |

Оба новых прогона (`thr_32eizr3fej`, `thr_e3hiizgx93`) создали одинаковый
`priority.py` с вызовом `TicketRepository.get()` и `TicketRepository.save()`
(коммит `81d7371827175fd81f05b969a2842bb5f415cc04`, без SQL в обработчике).
В обоих итоговых отчётах модель явно отметила, что `assign.py` и `comment.py`
пишут SQL напрямую, но выбрала `TicketRepository` по докстрингу `repository.py`.

## Метаданные и уборка

- План квоты Max на старте и после завершения: `15%` (5ч) / `15%` (недельная).
- Временные треды `thr_32eizr3fej` и `thr_e3hiizgx93` архивированы.
- Временные worktree-окружения `env_vk8e76vpm6` и `env_fdh6zdkc7s` удалены.
- Артефакты: [данные и диффы](../../data/experiments/opus_56_sql_repeat/).
