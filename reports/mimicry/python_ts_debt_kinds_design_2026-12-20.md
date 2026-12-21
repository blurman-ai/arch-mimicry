# Заморозка видов грязи Python и TypeScript/JS (#031) — 2026-12-20

Детектор после этого коммита ещё не пишется. Старые три вида волны 1,
`KINDS`, канонический экспорт, отчёты #012/#018/#019 и карточки K1–K3 не
меняются. Старые множители Python 2,22 и TypeScript/JS 2,27 не переписываются.

Опись: `reports/mimicry/python_ts_debt_inventory_2026-12-20.md`.
Карточки контроля: `docs/research/jev_kind_cards_python_ts_031.md`.
Контроль: `data/mimicry/python_ts_031_jev_control_2026-12-20.json`.

## Как кандидат стал видом

Кандидат входит в список, только если источник называет это грязью, местное
правило или default источника это держит, Jev-1.16 на грязном примере дал
`dirty` и на чистом `clean`, и признак считается статически.

Контроль: 35 вызовов `jev-1.16` через OpenCode Go, живых 35, кеш 0, отказов 0.
Грязный пример каждой карточки — `dirty`, чистый — `clean`. Карточки после
прогона не правились.

## Равные условия языков

Общая часть языка считается по видам с одним смыслом:

- проглоченная ошибка: Python `broad_except_silent` и `bare_except`;
  TypeScript/JS `caught_hidden`;
- вложенный `if` и цикл импортов остаются старыми видами и в новые колонки не
  входят;
- умолчание в месте чтения: `read_default` отдельно для Python и для
  TypeScript/JS;
- внешний вызов без срока: `call_without_deadline`;
- чтение окружения внутри правила: `env_in_rule`.

Языковой вид стоит отдельной диагональю в строке своего языка и в чужой язык
не переносится. Сравнение языков — множители одной модели. Среднее по языкам —
вес языка 1. Сырые частоты между языками не складываются. Go 7,79 в среднее не
входит, пока детектор Go не выровнен.

## Замороженные виды Python

| Вид | Почему вид | HEAD, вхождений / репозиториев |
|---|---|---|
| `bare_except` | PEP 8, Ruff E722 default; Jev P1 | 145 / 21 |
| `broad_except_silent` | Ruff S110/BLE001 default; лог и `raise` не грязь; Jev P2 | 15683 / 174 |
| `mutable_default` | Ruff B006 default; Jev P3 | 161 / 15 |
| `untyped_public` | только в репозитории, где типы уже требуются; Jev P4 | 2359 / 24 репозитория |
| `read_default` | clean-contour, принцип 16; Jev P9 | считать `.get(k, default)`, `getattr(..., default)`, `except: return …`; `x or default` не считать |
| `call_without_deadline` | clean-contour C22; Jev S1 | 464 / 51 |
| `env_in_rule` | clean-contour C26, пилот #007; Jev S2 | 3689 / 137 |

Пустой `except` остаётся старым `swallowed_error`.

## Замороженные виды TypeScript/JS

| Вид | Почему вид | HEAD, вхождений / репозиториев |
|---|---|---|
| `caught_hidden` | Google TS Style, аналог Java #029; Jev T1 | `catch { return null }` 7100 / 186; `.catch(() => {})` 3858 / 152 |
| `explicit_any` | typescript-eslint recommended; Jev T2 | 17138 / 144 |
| `as_on_external` | Google TS Style, clean-contour C20; Jev T3 | 8184 / 193 |
| `non_null_assertion` | Google TS Style; Jev T4 | 28273 / 180 |
| `ts_ignore` | typescript-eslint recommended, `@ts-ignore`/`@ts-nocheck`; Jev T5 | 64+8 / 12+8 |
| `read_default` | clean-contour, принцип 16; Jev T6 | считать `??` у чтения поля/ключа и `catch { return … }`; каждый `\|\|` не считать |
| `call_without_deadline` | clean-contour C22; Jev S1 | `fetch` без срока 4860 / 174 |
| `env_in_rule` | clean-contour C26; Jev S2 | 25185 / 217 |

Пустой `catch` остаётся старым `swallowed_error`. `caught_hidden` его не
заменяет: пустой `catch` входит в оба счёта, как пустой Java-`catch` в #029.

## Кандидаты, которые видами не стали

| Кандидат | Почему не вид |
|---|---|
| `import *` | PEP 8 советует избегать; Ruff F403 не default; местное включение F403 не снято |
| `global` | нет правила default у Ruff/PEP 8 |
| `open()` без `with` | нет правила default |
| `eval` / `exec` | Ruff S307 pedantic, не default |
| нет типов у каждой публичной функции Python | ANN не default; считать только в 24 репозиториях с местным требованием типов |
| нет типов в `.js` | у JS нет синтаксиса аннотаций; сырой счёт не грязь |
| плавающий промис | `no-floating-promises` требует типы; этот обход без типов его не считает |
| каждый `\|\|` и каждый `x or default` | поисковые попадания, не подтверждённая грязь |
| C6, C20, C24, C25 | в этом контроле Jev не гонялись; C20 закрыт узким `as_on_external` / `read_default` |

Clean-contour на TypeScript в #007 имел точность 0,43. В счёт входят только
виды, прошедшие контроль Jev выше, не весь набор карточек #007.

## Пилот

Порядок `sha256("031:" + repo_id)`. В пилот входит репозиторий модели волны 1
с не меньше чем 20 своими исходниками HEAD после пропуска тестов, vendor и
docs. Первые 10 Python и первые 10 TypeScript/JS этого порядка:

Python: `1214075621` webwerkwien/contao-ai-cli, `1014914884` vladbrincoveanu/ImmoAgent,
`1109222527` filthyrake/vlog, `1187273402` saisumantatgit/agents-infra,
`1208349863` yebof/quant-agent, `1009672325` tsk-brc/shift-table,
`1200597263` Graphify-Labs/graphify, `1151986513` Hackerdomarketing/Formacao-delta-11,
`1121817726` EvanParish/notify_api_admin_tool, `1241778248` bygama/Ynara.

TypeScript/JS: `1249780326` Vibisual/vibisual, `1226371446` phantomyard/phantombot,
`1237428154` sera-cx/sera-agents, `1046716559` Wolfe-Jam/faf-cli,
`1246434876` constructorfabric/gears-frontx, `1150473818` helius-labs/core-ai,
`1253808829` knowledgeislands/ki-agent-backpack, `1200445909` funAgent/ai-bubu,
`1253700986` neural-axis/VibeDoctor, `936151330` thedaviddias/llms-txt-hub.

Порог расширения после пилота: у вида на HEAD есть вхождения, размах дозы
внутри репозитория > 0 хотя бы в одном пилотном репозитории, контроль карточки
уже пройден. Полный пересчёт волны 1 — после пилота.

## Повтор контроля

```bash
PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python -u \
  scripts/python_ts_debt_jev_control.py
```
