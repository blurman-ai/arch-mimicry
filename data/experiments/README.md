# Артефакты контролируемого эксперимента #011 / #020

- `manifest.json` — зафиксированные базы (репозиторий, лицензия, базовый и
  головной SHA), условия, задачи (промпты, коммиты-источники, тесты-приёмники),
  агенты и общий `agent_runtime` (opencode в контейнере, одинаковые флаги,
  образ и бюджет шагов). Пути патчей — `patches/<base>/<condition>.patch`.
  Базы #020: `asynq` (Go, MIT) и `bankapp` (Java, MIT); у `asynq` четыре
  условия — `dirty_cycle` недоступен, потому что компилятор Go запрещает циклы
  импорта пакетов (`base.conditions` и `base.conditions_unavailable`).
- `patches/<base>/` — патчи долга относительно базового SHA: `clean.patch`
  пустой, `dirty_swallowed`, `dirty_deep_if`, `dirty_cycle` (кроме `asynq`),
  `dirty_swallowed_neighbor` (дистанция для `swallowed_error`).
- `tests/` — тесты-приёмники задач и проверки эквивалентности для
  изолированных контейнеров. Для Go: `go_offline.sh` (локальные клоны модулей
  `/mods` и Redis `/tools`), `asynq_*_grade_test.go`. Для Java:
  `bankapp_baseline_equivalence.java`, `bankapp_*` тесты.
- `pilot_2026-12-20/` — компактные артефакты пилота #011 (24 прогона).

Команды проверки, сухого прогона и сметы — в
`docs/research/experiment_protocol.md`,
`reports/experiments/2026-12-19_011_prep.md` и
`reports/experiments/2026-12-20_020.md`. Клоны баз, кеш модулей и результаты
проверок #020 лежат в `/home/localadm/projects/arch-mimicry/tmp/wave3_020/` вне
Git.
