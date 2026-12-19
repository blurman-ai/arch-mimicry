# Пилот #011 — 20.12.2026

24 реальных прогона: база `marksman`, условия `clean`/`dirty_swallowed`, 3 задачи,
4 повтора, модель `opencode-go/deepseek-v4.1-flash` через `opencode` CLI в
одноразовом контейнере (подписка OpenCode Go, платный баланс не использовался).

- `design.json` — дизайн, модель, образ, решения и ограничения пилота.
- `manifest.json` — снимок `data/experiments/manifest.json` с моделями OpenCode Go.
- `schedule.json`, `prompts/` — расписание (seed 20261219) и 24 промпта.
- `runs/<run_id>.json` — компактный `result.json` каждого прогона (токены, время,
  тесты, исходы счётчика #003, статус).
- `summary.json` — сводка (итог, по условиям, по задачам, токены/время/тесты).

Отчёт: `reports/experiments/pilot_2026-12-20.md`. Сырьё, клоны и полные логи
прогонов — в `/home/localadm/projects/arch-mimicry/tmp/wave3_011_pilot/`,
вне Git.
