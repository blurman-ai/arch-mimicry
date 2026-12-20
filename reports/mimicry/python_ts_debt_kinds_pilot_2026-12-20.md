# Пилот видов грязи Python и TypeScript/JS (#031) — 2026-12-20

Пилот 10 Python + 10 TypeScript/JS репозиториев из заморозки
`reports/mimicry/python_ts_debt_kinds_design_2026-12-20.md` посчитан детектором
`src/archmimicry/debt_kinds_031.py` и пересчётом
`scripts/python_ts_debt_kinds.py`. Старые три вида волны 1, `KINDS`,
канонический экспорт, карточки и старые множители Python 2,22 и TypeScript/JS
2,27 не менялись.

## Вход и проверка

- Канонический экспорт: `data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv`,
  sha256 `798d968fb8edf2e3b8454b26a9ef5a82a4e59096cab4d71f59af9339bbde841e`.
- Строки модели в пилоте: Python 106 из 10 репозиториев, TypeScript/JS 110 из 10;
  всего 216 из 20.
- Сверка пересчёта с CSV: `new_gross_swallowed_error` и `new_gross_deep_if` —
  расхождений 0. `touched_loc`, `files_touched`, `added_own_lines` — расхождений 0.
  Пропущенных своих blob'ов 0, ошибок строк 0.
- Контроль карточек Jev уже пройден до детектора: 35/35, грязный `dirty`, чистый
  `clean` (`data/mimicry/python_ts_031_jev_control_2026-12-20.json`).

## Порог расширения

Порог из заморозки: у вида есть вхождения на HEAD пилота, размах дозы внутри
репозитория больше нуля хотя бы в одном пилотном репозитории, контроль карточки
пройден.

| Язык | Вид | HEAD вхождения / репозитории | строки с дозой > 0 | репозитории с размахом > 0 | новых вхождений | edited_in_place | порог |
|---|---|---:|---:|---:|---:|---:|---|
| Python | `bare_except` | 0 / 0 | 0/106 | 0 | 0 | 0 | не пройден |
| Python | `broad_except_silent` | 607 / 10 | 68/106 | 7 | 33 | 17 | пройден |
| Python | `mutable_default` | 0 / 0 | 0/106 | 0 | 0 | 0 | не пройден |
| Python | `untyped_public` | 0 / 0 | 0/106 | 0 | 0 | 0 | не пройден |
| Python | `read_default` | 5981 / 10 | 98/106 | 10 | 166 | 18 | пройден |
| Python | `call_without_deadline` | 3 / 1 | 0/106 | 0 | 0 | 0 | не пройден |
| Python | `env_in_rule` | 391 / 9 | 32/106 | 5 | 8 | 0 | пройден |
| TS/JS | `caught_hidden` | 2250 / 10 | 71/110 | 10 | 184 | 17 | пройден |
| TS/JS | `explicit_any` | 457 / 9 | 25/110 | 5 | 27 | 0 | пройден |
| TS/JS | `as_on_external` | 579 / 9 | 35/110 | 7 | 54 | 0 | пройден |
| TS/JS | `non_null_assertion` | 1814 / 9 | 46/110 | 9 | 69 | 3 | пройден |
| TS/JS | `ts_ignore` | 0 / 0 | 0/110 | 0 | 0 | 0 | не пройден |
| TS/JS | `read_default` | 11122 / 10 | 87/110 | 10 | 679 | 27 | пройден |
| TS/JS | `call_without_deadline` | 552 / 9 | 26/110 | 6 | 76 | 2 | пройден |
| TS/JS | `env_in_rule` | 781 / 9 | 42/110 | 8 | 26 | 0 | пройден |

Не прошли порог 5 видов из 15: Python `bare_except`, `mutable_default`,
`untyped_public`, `call_without_deadline`; TypeScript/JS `ts_ignore`.

`untyped_public` в пилоте неизмерим по построению: ни один из 10 пилотных
Python-репозиториев не входит в 24 репозитория с местным требованием типов
(`tmp/031_inventory/rules_python.json`). Это не нулевая частота вида в его
популяции, а отсутствие популяции внутри пилота.

## Сырые ставки пилота

Это описательные ставки без модели и без поправки на размер правки; вердикт по
ним не выносится.

| Язык | Вид | доза > 0: события / строки / на 1000 | доза = 0: события / строки / на 1000 |
|---|---|---:|---:|
| Python | `broad_except_silent` | 33 / 11411 / 2,89 | 0 / 2570 / 0,00 |
| Python | `read_default` | 164 / 13380 / 12,26 | 2 / 601 / 3,33 |
| Python | `env_in_rule` | 6 / 7841 / 0,77 | 2 / 6140 / 0,33 |
| TS/JS | `caught_hidden` | 182 / 51363 / 3,54 | 2 / 2158 / 0,93 |
| TS/JS | `explicit_any` | 23 / 4992 / 4,61 | 4 / 48529 / 0,08 |
| TS/JS | `as_on_external` | 52 / 46674 / 1,11 | 2 / 6847 / 0,29 |
| TS/JS | `non_null_assertion` | 67 / 48670 / 1,38 | 2 / 4851 / 0,41 |
| TS/JS | `read_default` | 629 / 51205 / 12,28 | 50 / 2316 / 21,59 |
| TS/JS | `call_without_deadline` | 73 / 43086 / 1,69 | 3 / 10435 / 0,29 |
| TS/JS | `env_in_rule` | 17 / 47718 / 0,36 | 9 / 5803 / 1,55 |

## Решение после пилота

Порог расширения пройден у 10 видов из 15, поэтому полный пересчёт волны 1
открыт. Противоречие постановки: acceptance требует дозу и множитель каждого
нового вида, а пять видов не прошли пилотный порог. Решение исполнителя до
полного пересчёта: пересчитать все замороженные виды, потому что они уже
читаются тем же обходом и отдельной стоимости не имеют; подтверждающими считать
только виды, прошедшие порог. Для пяти видов вне порога числа публикуются
отдельно как описательные, без вывода о расширении вида. Для `untyped_public`
дополнительно помечается, что пилот не покрывал 24 репозитория с требованием
типов.

## Артефакты

| Файл | sha256 |
|---|---|
| `data/mimicry/python_ts_debt_kinds_pilot_2026-12-20_rows.csv` | `59192c459355b331e42277b86ef231ccb36db1168570579649ea363b3ac75aa6` |
| `data/mimicry/python_ts_debt_kinds_pilot_2026-12-20_head.csv` | `3c07d98ba79f3ab9b19f557a8539c67fa34cde03ed6531781480cfaff45c1f93` |
| `data/mimicry/python_ts_debt_kinds_pilot_2026-12-20_edited_in_place.csv` | `f7b871c719d954479ec9d835a4e91bbf84f6db0ebf9a97748c85c7d6bcd907c4` |
| `data/mimicry/python_ts_debt_kinds_pilot_2026-12-20_summary.json` | `a807a963c665f755d363dcd87fc7286293dc896643d62bc49315b6cc2c6dadaf` |

Крупные чекпоинты пересчёта — вне git в `tmp/031_pilot/`.

## Команда повтора

```bash
PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python -u \
  scripts/python_ts_debt_kinds.py pilot --workers 12
```
