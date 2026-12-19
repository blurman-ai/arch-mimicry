# [RESEARCH][AUDIT] Ручной аудит атрибуции, классификации файлов и новых вхождений

**Created:** 2026-12-19
**Started:** 2026-12-19
**Deadline:** 2026-12-27
**Milestone:** M0 — честный оценщик
**Status:** wip
**Module:** AUDIT / attribution.py, owncode.py, commits.py
**Priority:** critical
**Difficulty:** M
**Blocks:** #012, #014; внешняя проверка для #015
**Blocked by:** — (часть 3 — после #003)
**Related:** #001 Next steps п. 3; постановка §5, §6

## Goal

Измерить вручную, насколько верны три вещи, на которых держится контраст: роль коммита,
принадлежность файла своему коду и «новизна» вхождения. Ответ — точность с интервалом и
список правок правил, а не «выглядит нормально».

## Scope

1. **Атрибуция.** Случайная стратифицированная выборка из `commit_samples.csv`
   (seed записан): 40 `direct_agent`, 40 `inferred_agent`, 40 `human_proxy`. На каждый —
   метка «агент / человек / неясно» по сообщению, PR, стилю диффа, времени. Итог: доля
   агентов в каждой роли с интервалом Уилсона. Главное число — сколько агентов
   прячется в немаркированных коммитах после первого маркера: это внешняя проверка
   оценки π из #015. Отдельно отметить, какой механизм снял подпись (squash, настройка,
   правка руками после агента).
2. **Свой код.** 20 случайных классификаций и 10 спорных деревьев (крупнейшие по
   объёму `vendor`/`generated`, а также крупнейшие `own` в репозиториях с
   нестандартной раскладкой). Ошибки — в `project-specific overrides` с журналом.
3. **Новые вхождения.** 20 примеров расхождений из отчёта #003 и 30 случайных новых
   вхождений по видам: действительно новое / перенос / правка старого.
4. Лист разметки: `data/annotations/audit_2026-12/*.csv` (SHA, метка, комментарий,
   кто размечал). Итоги — `reports/discovery/audit_2026-12.md`.

## Acceptance

1. Три таблицы точности с интервалами и числом размеченных.
2. Найденные ошибки фильтров — либо правки с тестами, либо запись «принимаем, почему».
3. Доля агентов среди немаркированных после события сверена с оценкой #015;
   расхождение больше интервала — объяснено.

## Done

- 19.12.2026 — подготовлены воспроизводимые листы волны 1 в
  `data/annotations/audit_2026-12/`, seed `20261219` записан в каждой строке:
  `attribution.csv` (120: 40/40/40, 61 репозиторий, `phase` pre/post первого
  прямого маркера; все 120 коммитов найдены в кеше), `owncode_files.csv` (20
  случайных актуальных строк), `owncode_trees.csv` (10 спорных: 5 крупнейших
  vendor+generated + 5 крупнейших own с нестандартной раскладкой),
  `new_occurrences.csv` (заголовок шаблона, 0 строк — ждёт #003).
- `human_label` пуст во всех листах; человеком размечено **0** строк. В отдельной
  колонке `model_label` (+ `model_score`) — предварительные метки `jev-1.16`
  через OpenCode Go: 150 вызовов (120+20+10), ключ из `~/.config/jev/jev.env`,
  имена и почты авторов в Jev не отправлялись, кэш ответов в
  `tmp/manual_audit/responses.jsonl` вне git. Это не ручная разметка.
- `scripts/manual_audit.py`: `build` (выборка + проверка коммитов в кеше),
  `label` (Jev с кэшем), `metrics` (выводит `n=0` при пустом `human_label`;
  после заполнения считает доли с 95% Уилсоном), `new-occurrences` (вход из
  #003: 20 расхождений + 30 случайных вхождений). 5 тестов, `pytest -q` — 43
  passed.
- Отчёт `reports/discovery/audit_2026-12.md` и инструкция разметчика
  `data/annotations/audit_2026-12/README.md`: как заполнять, как считать
  точность, источник меток модели, команды повтора.
- Находка по данным #001: в `file_classifications.csv` 50 141 строка на 92
  дерева `(repo_id, sha)` при 85 принятых репозиториях; у 7 репозиториев
  сохранены строки старого `head_sha` — 7 706 устаревших строк (15,4%).
  Замороженный экспорт не менялся; выборка и объёмы считаются по строкам
  `sha == repos.csv.head_sha` (42 435 строк), устаревшие перечислены в выводе
  `build`.

## Next steps

1. Человеку — заполнить `human_label` в `attribution.csv`, `owncode_files.csv`,
   `owncode_trees.csv`; скрыть `model_label`/`model_score` на время разметки.
   После заполнения — `PYTHONPATH=src tmp/venv/bin/python scripts/manual_audit.py metrics`.
2. По ошибочным `owncode_files`/`owncode_trees` оформить
   `project-specific overrides` в `configs/pilot.yaml` с записью в журнал.
3. После #003 (отчёт `reports/mimicry/counter_v2_*.md` и экспорт) собрать
   `new_occurrences.csv` командой `new-occurrences` (см. README) и разметить.

## Что ждёт #003

20 примеров расхождений и 30 случайных новых вхождений не выдумывались:
`new_occurrences.csv` содержит только заголовок, генератор готов в
`scripts/manual_audit.py new-occurrences`, входные колонки описаны в README.

После слияния #003 (19.12.2026) отчёт `reports/mimicry/counter_v2_2026-12-19.md`
и код счётчика v2 в `main`; построчного экспорта вхождений и 20 примеров в CSV
в ветке #003 нет (экспорт v2 пересобирается в `tmp/` командами из отчёта).
Перед сборкой `new_occurrences.csv` нужны два входных CSV; их придётся получить
из отчёта/кода #003 (`scripts/counter_v2_report.py`, отпечатки в `parsing.py`).

## Changed files

| File | Change |
|---|---|
| `scripts/manual_audit.py` | Генератор листов (`build`), метки Jev (`label`), точность (`metrics`), сборка листа #003 (`new-occurrences`) |
| `tests/test_manual_audit.py` | 5 тестов: стратифицированная выборка, спорные деревья, Уилсон, `metrics` с пустым/заполненным `human_label`, воспроизводимость `new-occurrences` |
| `data/annotations/audit_2026-12/README.md` | Инструкция разметчика, колонки, источник `model_label`, подсчёт точности, генератор части 3 |
| `data/annotations/audit_2026-12/attribution.csv` | 120 строк (40/40/40), seed 20261219, `human_label` пуст, `model_label` `jev-1.16` |
| `data/annotations/audit_2026-12/owncode_files.csv` | 20 случайных актуальных классификаций, `human_label` пуст, `model_label` `jev-1.16` |
| `data/annotations/audit_2026-12/owncode_trees.csv` | 10 спорных деревьев (5 vendor+generated + 5 own non-standard), `human_label` пуст, `model_label` `jev-1.16` |
| `data/annotations/audit_2026-12/new_occurrences.csv` | Шаблон заголовка, 0 строк — ждёт #003 |
| `reports/discovery/audit_2026-12.md` | Отчёт волны 1: состав, дефект данных #001, метки модели, как считать точность, команды повтора |
| `backlog/wip/005_crt_manual_audit_attribution_owncode.md` | Задача перенесена из `new/` в `wip/`, Started/Status, Done, Next steps, Changed files |
