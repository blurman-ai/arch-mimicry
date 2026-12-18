# backlog/

Локальные задачи исследования. Один файл — одна задача. Формат как в cpparch.

```
backlog/
  new/*.md        — очередь
  wip/*.md        — в работе (есть Started)
  future/*.md     — отложено
  completed/*.md  — сделано
  dropped/*.md    — не делаем; причина в Outcome
```

Имя файла: `NNN_<priority>_<short_name>.md`

- `NNN` — трёхзначный ID, не меняется
- `priority`: `blk` / `crt` / `maj` / `min`

Ссылка между задачами — по `#NNN`. Состояние GitHub-доски здесь не дублируется;
если появится трекер — зеркало в `docs/tasks/` по `.agents/rules/11-backlog.md`.
