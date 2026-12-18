---
name: task
description: Работа с задачами через .agents/bin/backlog — синхронизировать зеркало на диске, посмотреть, что просело, возобновить задачу, завести новую из черновика или отправить находку комментарием. Вызывать, когда речь о бэклоге, тикетах, issue или доске.
---
<!-- ведомый файл baseline: template/codex/skills/task/SKILL.md; правка — в dgtls/baseline, здесь затирается накатом -->

# Конвейер задач

Одно умение — три двери: у Claude Code `.claude/commands/task.md`, у Cursor
`.cursor/commands/task.md`, здесь то же для Codex. Поведение и причины описаны
один раз в [.agents/rules/11-backlog.md](../../../.agents/rules/11-backlog.md).

```bash
.agents/bin/backlog sync                  # трекер → диск, верх у всех задач
.agents/bin/backlog review                # что просело
.agents/bin/backlog dupes                 # две задачи об одном: пары-кандидаты
.agents/bin/backlog resume la-341         # верх и наш низ по одной задаче
.agents/bin/backlog new <черновик> --repo la --type Bug --confirm
.agents/bin/backlog comment la-341 --section "Что установлено" --confirm
```

Первые четыре только читают. Последние два меняют трекер: без `--confirm` они
показывают, что уедет, и требуют явного приказа владельца. Хука на `gh issue
create` здесь нет — `--confirm` и есть эта защита.

Файл задачи состоит из двух половин: верх из трекера перезаписывается `sync`, низ
под меткой не трогается никогда. Находка идёт в низ существующей задачи, а не в
новый тикет.

Искать по задачам — обычным `grep docs/tasks/`, не `gh search`.
