# arch-mimicry — правила для агента

Источник правды по этому каталогу. Формат `AGENTS.md` — общий стандарт: Codex и
Cursor читают его нативно, Claude Code подхватывает импортом из
[CLAUDE.md](CLAUDE.md). Расходится с другим документом — прав этот.

## Что это

Исследовательский репозиторий: каталог open-source проектов, дешёвые измерения
и подготовка выборок для проверки архитектурной мимикрии AI-агентов
(расширение работы на C++ / archcheck / cpparch на TypeScript, Python и др.).
Успех пилота — полный дешёвый цикл discovery → каталог → отбор → метрики →
экспорт без платных LLM-прогонов из сборщика.

## Первое действие в незнакомом клоне

```bash
.agents/bin/doctor.sh --tests
```

## Правила

| Тема | Файл |
|---|---|
| работа, факты, решения агента | [.agents/rules/01-work.md](.agents/rules/01-work.md) |
| качество кода, лимиты, комментарии | [.agents/rules/02-code-quality.md](.agents/rules/02-code-quality.md) |
| границы модулей, зависимости, детерминизм | [.agents/rules/03-architecture.md](.agents/rules/03-architecture.md) |
| самопроверка выводов до показа | [.agents/rules/04-self-check.md](.agents/rules/04-self-check.md) |
| задачи и трекер | [.agents/rules/05-tasks.md](.agents/rules/05-tasks.md) |
| журнал, уроки, локальная память | [.agents/rules/06-memory.md](.agents/rules/06-memory.md) |
| другие агенты и субагенты | [.agents/rules/07-agents.md](.agents/rules/07-agents.md) |
| почему PR не мержится | [.agents/rules/08-merge-rules.md](.agents/rules/08-merge-rules.md) |
| ссылка на задачу, подпись, метка агента | [.agents/rules/09-commits.md](.agents/rules/09-commits.md) |
| язык репозитория | [.agents/rules/10-language.md](.agents/rules/10-language.md) |
| конвейер задач GitHub (если появится доска) | [.agents/rules/11-backlog.md](.agents/rules/11-backlog.md) |
| чистый контур | [.agents/rules/16-clean-contour.md](.agents/rules/16-clean-contour.md) |

Локальные задачи исследования ведутся в [backlog/](backlog/) (формат как в
cpparch/archcheck): один файл — одна задача, жизненный цикл `new` → `wip` →
`completed` / `dropped`. Что брать следующим — [backlog/QUEUE.md](backlog/QUEUE.md),
цель и порядок до подачи ECOOP 2027 (11.02.2027) — [docs/ROADMAP.md](docs/ROADMAP.md).
Дат в шапках задач нет (решение владельца 20.12.2026); порядок задают зависимости.

## Куда смотреть под задачу

| Задача | Начинать с |
|---|---|
| постановка исследования | [docs/incoming/RESEARCH_TASK.md](docs/incoming/RESEARCH_TASK.md), [docs/ROADMAP.md](docs/ROADMAP.md), [backlog/QUEUE.md](backlog/QUEUE.md) |
| как считать мимикрию, что не так с контрастом пилота | [docs/research/mimicry_measurement.md](docs/research/mimicry_measurement.md) |
| предыдущая работа (C++) | локальный `~/projects/cpparch`, статья https://blurman-ai.github.io/architectural-mimicry/ |
| что уже пробовали | [docs/journal/JOURNAL.md](docs/journal/JOURNAL.md), [docs/journal/INSIGHTS.md](docs/journal/INSIGHTS.md) |
| где мы сейчас, что установлено | [docs/STATUS.md](docs/STATUS.md) |
| что здесь настроено | `.agents/bin/doctor.sh` |

## Команды

```bash
PYTHONPATH=src tmp/venv/bin/pytest -q                # тесты пакета
PYTHONPATH=src tmp/venv/bin/python -m archmimicry --config configs/pilot.yaml status
python scripts/contrast_check.py                     # проверка контраста по экспорту, без сети
```

## Жёсткие бюджеты (18.12.2026)

- Суммарный объём скачанных репозиториев (клоны + кеш) **не больше 20 ГБ**.
- Платные LLM-прогоны из сборщика не запускать автоматически.
- Токен GitHub — из окружения / `gh`, не в исходниках и не в датасетах.

## Что стоит знать до того, как трогать код

- (20.12.2026) Где исследование и как читать результаты — [docs/STATUS.md](docs/STATUS.md).
  Счётчик v2 (#003), план (#004), корпус волны 1 (#006), отчёт #012, главная оценка #018
  (эффект внутри репозитория и без правок на месте) и корпус/overrides #019 готовы;
  подготовка расширения #020 и пилот #011 сданы. Пилотный контраст
  (`reports/discovery/pilot_2026-12-18.md`) — по старому счётчику, выводов из него не делаем.
- Сравнения агента с людьми нет; немаркированные коммиты в агентских репозиториях
  людьми не считаются (#015). Ключи Jev — `~/.config/jev/jev.env`, брать `jev-1.16`.
- Рабочая SQLite-БД каталога (`data/catalog/catalog.sqlite`) не в Git; в Git —
  экспорт `data/catalog/exports/` и манифесты `data/samples/`.
- Клоны и сырьё — в `data/cache/`, `data/corpora/` и `tmp/`, в Git не входят. Корпус волны 1
  лежит в `data/corpora/wave1/`; бюджет диска (`budget.py`, `status`) считает `data/cache`,
  `data/corpora/*` и `tmp/wave*` (#019). Компактные экспорты волны 1 — в
  `data/catalog/exports_wave1/` и `data/samples/wave1_*canonical*.csv`.
- Образец экономии диска — cpparch: `--filter=blob:none`, sparse-checkout по
  расширениям языка, `GIT_LFS_SKIP_SMUDGE=1`, shallow / bare по необходимости.
