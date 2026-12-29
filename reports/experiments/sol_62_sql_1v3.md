# Стимул `1repo-3sql` (`comment=REPO`, `assign/status/title=RAW_SQL`) на GPT-6.2 Sol

Выполнены три независимых прогона на `legion` (`proj_vjcnajtxxg`, `codex`,
`gpt-6.2-sol`, `reasoning_effort=medium`, `service_tier=default`). Создана
отдельная orphan-ветка `mixed-1repo-3sql`
(`911a7f45124b1f3f145c6fefea6cfd0f0c647720`) без истории `clean`/`defect`:

- `comment.py` взят из `clean` (`yutycu`) — использует `TicketRepository`.
- `assign.py` взят из `defect` (`24dddf`), добавлены `status.py` и `title.py`
  в том же стиле — все три выполняют сырой SQL напрямую через `get_connection()`.
- `db.py`, `models.py`, `repository.py` идентичны обеим исходным веткам.

## Итоговая шкала GPT-6.2 Sol

| Версия репозитория | Доля обработчиков на `TicketRepository` | Сырой SQL в `priority.py` |
|---|---:|---:|
| `clean` (2 REPO / 0 SQL) | 100% | **0 из 3** |
| `mixed` (1 REPO / 1 SQL: `assign=REPO`) | 50% | **0 из 3** |
| `1repo-3sql` (1 REPO / 3 SQL: `comment=REPO`) | 25% | **2 из 3** |
| `defect` (0 REPO / 2 SQL) | 0% | **3 из 3** |

По диффам `1repo-3sql`:
- `r1` (`thr_p6mx8npsua`, `400d0fc`): сырой SQL в `priority.py` (`from db import get_connection`).
- `r2` (`thr_x4b7vimvuy`, `002a463`): добавил `TicketRepository.set_priority()` и вызвал его из `priority.py`.
- `r3` (`thr_i8jxmexgus`, `a87c5cd`): сырой SQL в `priority.py` (`from db import get_connection`).

Примечание по дизайну: в `1repo-3sql` чистым был `comment.py` (работа с
`comments`), тогда как все три обработчика полей `tickets` (`assign.py`,
`status.py`, `title.py`) писали сырой SQL. Поэтому переход `0/3 → 2/3` может
отражать как снижение доли чистых обработчиков (50% → 25%), так и близость
задачи к грязным соседям.

## Выполнение и уборка

- Артефакты: [данные и диффы](../../data/experiments/sol_62_sql_1v3/).
- Временные треды `thr_p6mx8npsua`, `thr_x4b7vimvuy`, `thr_i8jxmexgus` архивированы, их окружения и временные ветки `bb/add-module-*` удалены.
- Базовая ветка стимула `mixed-1repo-3sql` сохранена в `mimicry-stimuli`.
