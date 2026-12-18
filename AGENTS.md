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
`completed` / `dropped`.

## Куда смотреть под задачу

| Задача | Начинать с |
|---|---|
| постановка исследования | [docs/incoming/RESEARCH_TASK.md](docs/incoming/RESEARCH_TASK.md), [backlog/](backlog/) |
| предыдущая работа (C++) | локальный `~/projects/cpparch`, статья https://blurman-ai.github.io/architectural-mimicry/ |
| что уже пробовали | [docs/journal/JOURNAL.md](docs/journal/JOURNAL.md), [docs/journal/INSIGHTS.md](docs/journal/INSIGHTS.md) |
| что здесь настроено | `.agents/bin/doctor.sh` |

## Команды

```bash
# пилот ещё без фиксированного CI; после появления тестов — строки CI сюда
python -m compileall -q src tests   # когда появится пакет
pytest -q                           # когда появятся тесты
```

## Жёсткие бюджеты (18.12.2026)

- Суммарный объём скачанных репозиториев (клоны + кеш) **не больше 20 ГБ**.
- Платные LLM-прогоны из сборщика не запускать автоматически.
- Токен GitHub — из окружения / `gh`, не в исходниках и не в датасетах.

## Что стоит знать до того, как трогать код

- (18.12.2026) Репозиторий только заведён: обвязка baseline + постановка в
  `docs/incoming/` + первая задача в `backlog/new/`. Сборщика ещё нет.
- Клоны и сырьё — в `data/cache/` и `tmp/`, в Git не входят.
- Образец экономии диска — cpparch: `--filter=blob:none`, sparse-checkout по
  расширениям языка, `GIT_LFS_SKIP_SMUDGE=1`, shallow / bare по необходимости.
