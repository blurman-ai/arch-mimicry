# Артефакты контролируемого эксперимента #011

- `manifest.json` — зафиксированные базы (репозиторий, лицензия, базовый и
  головной SHA), условия, задачи (промпты, коммиты-источники, тесты-приёмники)
  и агенты. Пути патчей — `patches/<base>/<condition>.patch`.
- `patches/<base>/` — патчи долга относительно базового SHA: `clean.patch`
  пустой, `dirty_swallowed`, `dirty_deep_if`, `dirty_cycle`,
  `dirty_swallowed_neighbor` (дистанция для `swallowed_error`).
- `tests/` — тесты-приёмники задач и проверки эквивалентности для
  изолированных контейнеров.

Команды проверки, сухого прогона и сметы — в
`docs/research/experiment_protocol.md` и
`reports/experiments/2026-12-19_011_prep.md`. Клоны баз и результаты проверок
лежат в `/home/localadm/projects/arch-mimicry/tmp/wave3_011/` вне Git.
