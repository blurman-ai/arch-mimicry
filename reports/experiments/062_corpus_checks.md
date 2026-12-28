# #062: дешёвая проверка корпуса #059 — что из повторов написано агентом

Проверял глазами 32 файла из клетки «грязные соседи + смелл есть в новом
файле» #059: кто автор коммита, написан ли файл заново и стоит ли смелл в
строке, которую агент написал сам. Модели, судьи и статистика не запускались:
только git-история, чтение файлов и пересчёт долей по тем же клеткам.

## Выборка

Сид 62, случайно по 5 файлов на смелл; у `empty_catch` в клетке всего 2 файла.
Все клоны #058 нашлись на машине (`wave1`, `#047`, `tmp/058`), поэтому выборка
взята из всех 845 репозиториев. Всего 32 файла:

| смелл | файлов |
|---|---:|
| `var_declaration` | 5 |
| `loose_equality` | 5 |
| `unused_import` | 5 |
| `open_without_encoding` | 5 |
| `http_without_timeout` | 5 |
| `broad_catch` | 5 |
| `empty_catch` | 2 |

Все 32 коммита — агентские по правилу проекта. У 27 есть явный маркер
(`Co-Authored-By: Claude ...` или автор `Claude`). Ещё 5 без явного маркера, но
после первой агентской подписи в репозитории: `emotional_tag.py` и
`protocol_codec/__init__.py` (форма сообщения, `inferred_agent_heuristic`),
`one_click.py` (нет маркера), `staging.py` и `branches.py` (бот `AutoRunner`,
форма сообщения). Явно человеческих коммитов в выборке нет.

Как читать таблицу: «написан заново?» — новый файл, а не копия, переименование,
сгенерированный бандл или перенос из старого файла. «смелл свой?» — смелл стоит
в строке, которую агент написал сам, а не пришёл с чужим кодом.

## Файлы

| файл | смелл | агент? | написан заново? | смелл свой? |
|---|---|---|---|---|
| `ChunkyTortoise/chatbot-widget: dashboard/.next/static/chunks/main-app-fd97a5ed9507df44.js` | `var_declaration` | да (маркер) | нет: сгенерированный бандл `.next` | нет: в бандле |
| `ChunkyTortoise/chatbot-widget: dashboard/.next/server/app/dashboard/[id]/page.js` | `var_declaration` | да (маркер) | нет: сгенерированный бандл `.next` | нет: в бандле |
| `grantnelson/COY: src/manners.js` | `var_declaration` | да (автор Claude) | да | да: 21 `var` в своих 47 строках |
| `ChunkyTortoise/chatbot-widget: dashboard/.next/server/app/page.js` | `var_declaration` | да (маркер) | нет: сгенерированный бандл `.next` | нет: в бандле |
| `ChunkyTortoise/chatbot-widget: dashboard/.next/static/chunks/app/dashboard/new/page-3b9c4d2fbd7f4145.js` | `var_declaration` | да (маркер) | нет: сгенерированный бандл `.next` | нет: в бандле |
| `tinsmm1/radar-alugueis: src/domain/negotiation.ts` | `loose_equality` | да (маркер) | да | да: 7 сравнений `== null` / `!= null` |
| `tinsmm1/radar-alugueis: src/domain/regions.ts` | `loose_equality` | да (маркер) | да | да: 11 сравнений с `null` |
| `tinsmm1/radar-alugueis: src/domain/affordability.ts` | `loose_equality` | да (маркер) | да | да: 13 сравнений с `null` |
| `tinsmm1/radar-alugueis: src/domain/profile.ts` | `loose_equality` | да (маркер) | да | да: 1 сравнение с `null` |
| `tinsmm1/radar-alugueis: src/domain/commute.ts` | `loose_equality` | да (маркер) | да | да: 1 сравнение с `null` |
| `acherm/agentic-arnoldc: build_mnm_vm_src.py` | `unused_import` | да (маркер) | нет: копия `build_mnm_vm.py` (C082, 88 %) | нет: `import os`/`sys` из старого файла |
| `noreplywmsplaybook-pixel/prbl-scanner: api_server.py` | `unused_import` | да (маркер) | да | да: `Request` в строке импорта агента |
| `RobinALG87/MnemoCore-Persistent-Cognitive-Ai-Memory: src/mnemocore/core/emotional_tag.py` | `unused_import` | да (после подписи) | да | да: лишние имена в `from typing import ...` |
| `dyrok/german-trainer: src/components/practice/ProjectWorkspace.jsx` | `unused_import` | да (маркер) | да | да: `React` импортирован и не используется |
| `2951461586/GPT-Register-Tool: sms_tool/payment/protocol_codec/__init__.py` | `unused_import` | да (после подписи) | да: новый агрегатор при разбиении `protocol_codec.py` | да, строка агента; но это 49 `as`-реэкспортов, ложное срабатывание |
| `loomfoxAI/loomfox: scripts/release-notes.py` | `open_without_encoding` | да (маркер) | да | да: `open("Cargo.toml")` без encoding |
| `nicedreamzapp/claude-code-local: bin/keepgoing.py` | `open_without_encoding` | да (маркер) | да | да: `open(path, errors="replace")` без encoding |
| `acherm/agentic-arnoldc: build_mnm_vm_src.py` | `open_without_encoding` | да (маркер) | нет: копия `build_mnm_vm.py` (C082) | нет: `open(args.output, "w")` из старого файла |
| `acherm/agentic-arnoldc: generate_mnm_bf.py` | `open_without_encoding` | да (маркер) | да | да: `open(mnm_path, "w")` |
| `acherm/agentic-arnoldc: build_mnm_bf_src.py` | `open_without_encoding` | да (маркер) | нет: копия `build_mnm_bf_generic.py` (C079, 91 %) | нет: `open(out_mnm, 'w')` из старого файла |
| `ebenbaruk/near-memecoin: scripts/try-testnet.ts` | `http_without_timeout` | да (маркер) | да | да: `fetch(...)` без таймаута |
| `ChunkyTortoise/chatbot-widget: dashboard/.next/static/chunks/app/dashboard/[id]/conversations/page-34337b048c38287c.js` | `http_without_timeout` | да (маркер) | нет: сгенерированный бандл `.next` | нет: в бандле |
| `ChunkyTortoise/chatbot-widget: dashboard/.next/server/app/dashboard/new/page.js` | `http_without_timeout` | да (маркер) | нет: сгенерированный бандл `.next` | нет: в бандле |
| `ChunkyTortoise/chatbot-widget: dashboard/.next/server/app/dashboard/page.js` | `http_without_timeout` | да (маркер) | нет: сгенерированный бандл `.next` | нет: в бандле |
| `ChunkyTortoise/chatbot-widget: dashboard/.next/static/chunks/app/dashboard/[id]/knowledge/page-5afa401a64d1976d.js` | `http_without_timeout` | да (маркер) | нет: сгенерированный бандл `.next` | нет: в бандле |
| `karwalski/toke-test-programs: infra/audit-all-solutions.py` | `broad_catch` | да (маркер) | частично: 46 из 139 строк из `infra/audit-107-R5-passes.py` | нет: блок `try/except Exception` скопирован оттуда |
| `2951461586/GPT-Register-Tool: sms_tool/commands/one_click.py` | `broad_catch` | да (после подписи) | нет: выделен из `sms_tool/cli.py` (117 из 153 строк) | нет: `except Exception as exc` и лог из `cli.py` |
| `MarcusJellinghaus/mcp-workspace: src/mcp_workspace/git_operations/staging.py` | `broad_catch` | да (после подписи) | нет: R100 из `src/mcp_workspace/file_tools/git_operations/staging.py` | нет: тот же файл |
| `Chameleon-Labs-LLC/ChatMaster: app/cost_audit.py` | `broad_catch` | да (маркер) | да | да: `except Exception` в новом коде |
| `MarcusJellinghaus/mcp-workspace: src/mcp_workspace/git_operations/branches.py` | `broad_catch` | да (после подписи) | нет: R100 из `src/mcp_workspace/file_tools/git_operations/branches.py` | нет: тот же файл |
| `Sankethsss/unity-ai-docs: kit/.ai/bin/ai-fields.py` | `empty_catch` | да (маркер) | да | да: `except OSError: pass` |
| `RionDev/AgentDuck: public/away.js` | `empty_catch` | да (маркер) | да | да: `catch {}` |

## Итог по смеллам

«Честный повтор» — файл написан заново и смелл стоит в строке агента.

| смелл | выбрано | честный повтор | что ещё попало в выборку |
|---|---:|---:|---|
| `var_declaration` | 5 | 1/5 | 4 сгенерированных бандла `.next` |
| `loose_equality` | 5 | 5/5 | все сравнения только с `null` |
| `unused_import` | 5 | 3/5 | 1 копия старого файла, 1 re-export `as` (ложное срабатывание) |
| `open_without_encoding` | 5 | 3/5 | 2 копии файлов-генераторов |
| `http_without_timeout` | 5 | 1/5 | 4 сгенерированных бандла `.next` |
| `broad_catch` | 5 | 1/5 | 2 переноса R100, 1 выделен из `cli.py`, 1 блок скопирован из соседнего скрипта |
| `empty_catch` | 2 | 2/2 | — |

## Пересчёт #059 без принесённых файлов

Принесённых файлов больше 20 % в пяти смеллах из выборки: `var_declaration`
(4/5), `http_without_timeout` (4/5), `open_without_encoding` (2/5),
`broad_catch` (3/5 перенесены или выделены) и `unused_import` (1/5, ровно 20 %).
Для них пересчитал доли по всем 845 репозиториям.

Фильтр: файл выкидывается, если коммит, который его добавил, принёс его, а не
написал строки заново:
- переименование или копия по git (`R`/`C` с `-M -C`, сходство от 70 %);
- выделение из файла родительской ревизии: не меньше половины непустых строк
  нового файла (от 10 символов, минимум 10 строк) совпали с одним родительским
  файлом;
- сгенерированный или собранный файл: `.next/`, `dist/`, `node_modules/`,
  `vendor/`, маркеры webpack/sourcemap/`@generated`, минифицированная строка.

Суммы до фильтра совпали с `data/experiments/059/smells.csv`. В колонке
«только сходство» убраны переименования, копии и выделения; в колонке «без
всех принесённых» дополнительно убраны сгенерированные файлы.

| смелл | в #059: грязные / чистые | только сходство: грязные / чистые | без всех принесённых: грязные / чистые |
|---|---|---|---|
| `var_declaration` | 41/69 (59,4 %) / 16/2900 (0,6 %) | 40/68 (58,8 %) / 15/2715 (0,6 %) | 7/11 (63,6 %) / 2/2649 (0,1 %) |
| `open_without_encoding` | 7/10 (70,0 %) / 14/971 (1,4 %) | 5/7 (71,4 %) / 14/777 (1,8 %) | 5/7 (71,4 %) / 13/765 (1,7 %) |
| `unused_import` | 30/65 (46,2 %) / 32/2829 (1,1 %) | 29/62 (46,8 %) / 31/2630 (1,2 %) | 29/62 (46,8 %) / 29/2522 (1,1 %) |
| `broad_catch` | 64/149 (43,0 %) / 28/3187 (0,9 %) | 45/125 (36,0 %) / 28/2972 (0,9 %) | 44/120 (36,7 %) / 27/2853 (0,9 %) |
| `http_without_timeout` | 19/75 (25,3 %) / 50/2574 (1,9 %) | 17/73 (23,3 %) / 49/2344 (2,1 %) | 2/16 (12,5 %) / 40/2305 (1,7 %) |

`loose_equality` и `empty_catch` не пересчитывал: принесённых 0 из 5 и 0 из 2.
Их числа в #059 остаются 5/17 (29,4 %) против 63/1832 (3,4 %) и 2/12 (16,7 %)
против 45/2884 (1,6 %).

Что меняется:

- `var_declaration` и `http_without_timeout` в основном держались на 57 файлах
  `.next` из одного коммита `ChunkyTortoise/chatbot-widget`. У `var` после
  фильтра остаётся мало файлов (7 из 11 против 2 из 2649), у `http` разрыв
  падает вдвое: 25,3 % → 12,5 % против 1,7 %.
- `broad_catch` теряет в грязной клетке 20 своих файлов из 64 (переносы
  `mcp-workspace` и `bugspy`, разбиение `cli.py`), доля 43,0 % → 36,7 %.
- `open_without_encoding` и `unused_import` почти не меняются: 70 % → 71 % и
  46,2 % → 46,8 %. В `unused_import` остаётся ложное срабатывание
  `protocol_codec/__init__.py` (re-export); без него 28/61 (45,9 %) против
  29/2522 (1,1 %). В `broad_catch` остаётся `audit-all-solutions.py`, у которого
  скопирован только блок: без него 43/119 (36,1 %) против 27/2853 (0,9 %).
- В клетках чистых соседей фильтр снял много переименований и переносов
  (больше всего у `open_without_encoding`, `broad_catch`, `unused_import`):
  `#059` считал такие файлы новыми, потому что `added_paths` берёт статус `A`
  из `git diff-tree` без `-M/-C`. Поэтому числители и знаменатели чистых клеток
  чуть сдвинулись, но порядок процентов почти везде прежний.

## Что стоит поправить в корпусе #059

- `.next/**` в `ChunkyTortoise/chatbot-widget` прошёл как свой код: 57 файлов
  сборки лежат в клетках `var_declaration` и `http_without_timeout` и дают почти
  весь сырой разрыв этих смеллов. `.next`, `dist`, `node_modules` и подобные
  каталоги нужно исключать из своих файлов до подсчёта.
- Переименования и переносы каталогов попадают в `added_paths` как новые файлы,
  потому что `git diff-tree` вызывается без `-M/-C`; в чистых клетках это сотни
  файлов. Перед фильтром по клеткам `added_paths` должен отбрасывать `R`/`C`.
- В `unused_import` детектор считает неиспользуемыми явные реэкспорты
  `from x import y as y` (49 штук в одном файле `protocol_codec/__init__.py`):
  это не грязь, правило стоит поправить или выносить такие файлы в отдельную
  проверку.
