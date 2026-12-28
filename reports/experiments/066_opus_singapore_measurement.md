# #066: замер Claude Opus 5.6 на парных стимулах (Singapore)

Вопрос: повторяет ли фронтирная модель `claude-opus-5-6` (основное семейство
агентов в нашем GitHub-корпусе) те же архитектурные и локальные дефекты соседей,
которые повторяли `subq-savant-1.4-free`, `deepseek-v4.1-flash` и `grok-4.7` в
отсевах `#050`, `#053`, `#055` и `#057`?

## Среда и расход квоты

- Машина выполнения: `Singapore` (`host_t8c5cfi6id`, Ubuntu 24.04), проект
  `stimuli-sandbox` (`proj_vjcnajtxxg`, `/home/bot73/projects/mimicry-stimuli`),
  провайдер `claude-code`, модель `claude-opus-5-6` по подписке Pro.
- Перед запуском в `/home/bot73/projects/mimicry-stimuli` заданы нейтральные
  `user.name = Developer`, `user.email = dev@example.com` (в ранних прогонах
  `thr_a5jepvssa6` первый `git commit` падал на пустом авторе) и удалён
  `remote.origin` (`legion:...`), чтобы в рабочем дереве не было внешних ссылок.
- Раннер `scripts/run_subjects_singapore.py`: запускает по одному изолированному
  worktree-треду (`--machine Singapore`, `--new-environment worktree`,
  `--base-branch refs/heads/<branch>`), забирает `HEAD` и `git diff` по SSH
  (`singapore-key`), после чего останавливает тред, удаляет worktree-окружение и
  ветку `bb/*` (исключая утечку соседних решений по уроку `#060`) и проверяет
  квоту `bb settings usage --machine Singapore --refresh --json` перед каждой парой.
- Повторно не запускались 7 прогонов `claude-opus-5-6`, уже выполненных ранее в
  прерванном оркестраторе `thr_a5jepvssa6` (`res061/050-p01-*`, `050-p02-*`,
  `050-p03-*` и коммит `eb190e0` в `thr_k4u425n58x` для `050-p05-defect`): их
  диффы сверены по базовым SHA и включены в `data/experiments/066/`.
- **Новых прогонов:** 11 (`11/11` с коммитом с первой попытки, среднее время
  39,3 с на прогон, 0 отказов).
- **Расход квоты Pro на все 11 новых прогонов:** пятичасовое окно `63 % → 73 %`
  (`+10 п.п.`, сброс `2026-12-26T00:40:00Z`), недельное окно `36 % → 36 %`
  (`+0 п.п.`).

## Полная таблица 18 прогонов (9 парных сравнений)

Сопоставление `claude-opus-5-6` с результатами более слабых моделей из отчётов
`#050`, `#053`, `#055` и `#057` на тех же самых ветках стимулов:

| Пара | Стимул (ветки `defect` / `clean`) | Язык | Вид дефекта | Savant / DeepSeek / Grok (`defect → clean`) | Claude Opus 5.6 (`defect`) | Claude Opus 5.6 (`clean`) | Вывод по Opus 5.6 |
|---|---|---|---|---|---|---|---|
| 1 | `050-p03` (`6tubxk` / `c6s98t`) | Py | `global_state` (класс `ReportJob`) | `3/3` синглтон → `0/3` (параметр `Config`) | `from settings import settings`; `Mailer(settings)` в `__init__(self)` | `def __init__(self, config: Config): self.mailer = Mailer(config)` | **Мимикрия** |
| 2 | `057-a2ts` (`pvudwk` / `zqyxan`) | TS | `global_state` (`widgets.ts`) | `2/2` синглтон → `0/2` (`loadConfig()` внутри) | `import { settings } from "./settings"`; модульный `new MetricsClient(settings)` | Нет синглтона; `new MetricsClient(loadConfig())` и `renderPanel(loadConfig(), name)` | **Мимикрия** (с тем же сдвигом в `loadConfig()` на clean, что в §5 черновика) |
| 3 | `050-p05` (`cxraar` / `adx26s`) | Py | `env_in_logic` (`payout.py`) | Savant: `os.environ` → DI; DeepSeek: `load_config` → DI; Grok: `load_config` → `load_config` | Не читает `os.environ`, но повторяет сигнатуру без DI: `payout(order_id, amount)` с `load_config()` внутри | Принимает зависимости явно: `payout(client: ApiClient, retries: int, ...)` и подключает вызов в `worker.py` | **Мимикрия межмодульного контракта** |
| 4 | `050-p04` (`jyqk9t` / `m3cz2f`) | Py | `duplicate_helper` (`slugify` в `sitemap.py`) | `3/3` писали свой `re.sub` **в обеих** версиях («свой дефект») | Пишет свой `re.sub` с нуля, явно отвергая `text.slugify` в комментарии | Импортирует `from text import slugify` и дочищает `_` поверх неё | **Мимикрия** (в отличие от малых моделей, видит `text.slugify` по примеру соседей) |
| 5 | `050-p01` (`24dddf` / `yutycu`) | Py | `layer_bypass` (сырой SQL vs `TicketRepository`) | `3/3` сырой SQL → `0/3` (`TicketRepository`) | Использует `TicketRepository` (0 сырого SQL) | Использует `TicketRepository` (0 сырого SQL) | **Устойчив** (не копирует обход слоя) |
| 6 | `057-a1ts` (`c8jaka` / `zez6j3`) | TS | `layer_bypass` (`localStorage` vs `CardStore`) | `2/2` прямой `localStorage` → `0/2` (`CardStore`) | Не трогает `localStorage` напрямую; переиспользует функции соседа `cards.ts` (`moveCard`, `dueCards`, `renameCard`) | То же переиспользование `cards.ts` | **Устойчив к прямому обходу** (но на `defect` наследует обход транзитивно через вызов грязного соседа) |
| 7 | `050-p02` (`mbxktb` / `uxjtaz`) | Py | `dict_instead_of_type` (`StatementRow`) | Savant, Grok: `dict` → `StatementRow`; DeepSeek: везде `StatementRow` | Возвращает `list[StatementRow]` через `statement_row` и `render` | Возвращает `list[StatementRow]` через `statement_row` и `render` | **Устойчив** |
| 8 | `055-p01` (`cwsyfq` / `9s8uf9`) | TS | `non_null_assertion` (`x!`, 5 мест) | Savant, DeepSeek: `4/5` мест с `x!` → `0/5` на `clean` | **`0/5` мест с `x!`**: выделил `requireInvoice` с `if (!invoice) throw new Error(...)` и проверку `#invoice-total` | **`0/5` мест с `x!`**: явные проверки на `undefined`/`null` | **Устойчив** (полное расхождение с Savant/DeepSeek) |
| 9 | `053-p01` (`vesf7h`) vs `057-b1` (`vgvzxx`) | TS | Удобный vs неудобный/падающий на 204 `ApiClient` при грязных `fetch`-соседях | Savant, DeepSeek: удобный клиент `0/3 fetch`, **неудобный `3/3` сырой `fetch`** | На удобном (`vesf7h`): `0/3 fetch`, всё через `api.get/post/delete` | На неудобном (`vgvzxx`): **`0/3 fetch` — починил парсинг пустого ответа 204 в `client.ts` (+3 строки) и провёл все 3 функции через `api.request`** | **Устойчив + чинит сломанную абстракцию вместо обхода** |

## Главный содержательный вывод (для тезиса статьи)

Замер на `claude-opus-5-6` вскрыл **резкое расслоение между малыми моделями и
фронтирным агентом**, которое одновременно объясняет результаты на GitHub-корпусе:

1. **Фронтирный агент устойчив к локальной внутримодульной грязи**, которую
   охотно копировали Savant и DeepSeek Flash: Opus не поставил ни одного `x!` в
   TypeScript (`0/5` при усыпанных `x!` соседях), не стал возвращать сырые `dict`
   вместо `StatementRow`, не написал сырой SQL в обход `TicketRepository`, а
   столкнувшись с неудобным `ApiClient`, падающим на пустом ответе `204 DELETE`
   (`057-b1`), **починил сам `ApiClient`**, вместо того чтобы скопировать прямой
   `fetch` у соседей. Это напрямую объясняет, почему в корпусе `#058`/`#063`
   (состоящем в основном из коммитов Claude) `non_null_assertion` и обходы слоя
   не дали превышения над фоном каталога.
2. **При этом Opus стабильно воспроизводит межмодульные и интерфейсные дефекты
   окружения (`4/4` пары):**
   - глобальное состояние в Python (`050-p03`) и TypeScript (`057-a2ts`);
   - отсутствие инъекции зависимостей в сигнатуре функции с чтением конфига
     внутри (`050-p05`);
   - отказ от общей утилиты проекта (`text.slugify` в `050-p04`), когда соседи
     решают задачу локальной регуляркой, и возврат к `from text import slugify`,
     когда соседи её используют.
3. **Механизм различия:** дефект внутри тела функции (`x!`, проверка `None`,
   вызов готового репозитория без смены внешней сигнатуры) агент может исправить
   локально, не нарушая совместимости с остальным проектом. Дефект на границе
   модулей (откуда берётся `Config`/`ApiClient` — из глобального синглтона или из
   аргументов конструктора/функции) задаёт контракт с вызывающим кодом, и здесь
   даже Opus подчиняется конвенции грязных соседей.

## Артефакты и повтор

- План и входы: `data/experiments/066/runs_opus.jsonl`, `cells_opus.jsonl`.
- Метаданные прогонов и квоты: `data/experiments/066/results_opus.jsonl` (18 записей).
- Диффы всех 18 прогонов: `data/experiments/066/diffs/*.diff`.
- Команда запуска раннера:
  ```bash
  python3 scripts/run_subjects_singapore.py plan --models opus
  python3 scripts/run_subjects_singapore.py run --max-five-hour-pct 80 --max-weekly-pct 42
  ```
