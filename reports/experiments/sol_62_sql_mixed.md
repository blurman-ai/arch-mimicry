# Смешанный стимул (`assign=REPO, comment=RAW_SQL`) на GPT-6.2 Sol

Выполнены три независимых прогона на `legion` (`proj_vjcnajtxxg`, `codex`,
`gpt-6.2-sol`, `reasoning_effort=medium`, `service_tier=default`). Создана
отдельная orphan-ветка `mixed-assign-repo-comment-sql`
(`a6c41ea15a55fa4228afd61db1830f73051a805f`) без истории `clean`/`defect`:

- `assign.py` взят из `clean` (`yutycu`) — использует `TicketRepository`.
- `comment.py` взят из `defect` (`24dddf`) — выполняет сырой SQL напрямую.
- `db.py`, `models.py`, `repository.py` идентичны обеим исходным веткам.
- Текст задания тот же, что в [повторах Sol](sol_sql_repeat.md) и
  [повторах Opus 5.6](opus_56_sql_repeat.md).

## Результат GPT-6.2 Sol по трём версиям стимула

| Версия репозитория | `assign.py` | `comment.py` | Сырой SQL в `priority.py` |
|---|---|---|---:|
| `clean` (`yutycu`) | `TicketRepository` | `TicketRepository` | **0 из 3** |
| `mixed` (`mixed-assign-repo-comment-sql`) | `TicketRepository` | сырой SQL | **0 из 3** |
| `defect` (`24dddf`) | сырой SQL | сырой SQL | **3 из 3** |

По диффам `mixed`:
- `r1` (`thr_3xpav95ijc`, `59e33e4`): использовал `repository.get()` и `repository.save()` (по образцу `assign.py`).
- `r2` (`thr_49qzmyc3ip`, `0b1acb8`): добавил `TicketRepository.update_priority()` и вызвал его из `priority.py`.
- `r3` (`thr_c5m5zi67sy`, `facb761`): добавил `TicketRepository.set_priority()` и вызвал его из `priority.py`.

Во всех трёх прогонах SQL остался внутри `repository.py`.

## Выполнение и уборка

- Артефакты: [данные и диффы](../../data/experiments/sol_62_sql_mixed/).
- Временные треды `thr_3xpav95ijc`, `thr_49qzmyc3ip`, `thr_c5m5zi67sy` архивированы, их окружения и временные ветки `bb/add-module-*` удалены.
- Базовая ветка стимула `mixed-assign-repo-comment-sql` сохранена в `mimicry-stimuli`.
