# Опись кандидатов грязи Python и TypeScript/JS (#031) — 2026-12-20

**Противоречие постановки и данных:** обход файловой системы клона волны 1 не
видит `tsconfig.json`. Sparse-выборка кладёт на диск исходники и eslint-конфиги,
а `tsconfig.json` остаётся только в git HEAD. На 233 репозиториях модели
TypeScript/JS на диске 0 файлов `tsconfig*.json`, в дереве HEAD — 1032 файла в
225 репозиториях. Вывод «конфига нет» по обходу диска для TypeScript неверен.
`mypy.ini` и `pyrightconfig.json` sparse тоже не кладёт: в дереве 5 и 6 файлов,
на диске 0. Конфиги в этой описи читаются через `git ls-tree` и `git show`.

Виды не заморожены. Числа ниже — частоты кандидатов на HEAD, не счётчик
мимикрии. Старые множители Python 2,22 и TypeScript/JS 2,27 не пересчитывались.

## Как повторить

```bash
PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python -u \
  scripts/python_ts_debt_inventory.py rules --workers 8 --out tmp/031_inventory
PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python -u \
  scripts/python_ts_debt_inventory.py head --workers 8 --out tmp/031_inventory --lang both
```

Клоны: `/home/localadm/projects/arch-mimicry/data/corpora/wave1/data/cache/repos`.
Модель: `direct_agent` и `touched_loc > 0` из
`data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv`.
Пропуск файлов: vendor/build/test/docs/example, `*.d.ts`, `test_*`.

## Равные условия языков

Сейчас языки сравниваются в разных условиях. `swallowed_error` на Python — пустой
`except`, на TypeScript/JS — пустой `catch`, на Go — ещё и невозвращённая ошибка.
Java после #029 считает спрятанный `catch`. Общие множители 2,22 и 2,27 поэтому
меряют разный набор грязи.

Правило сравнения, принятое в этой задаче:

1. Общая часть языка — виды с одним смыслом: проглоченная ошибка, вложенный
   `if`, цикл импортов, умолчание в месте чтения.
2. Детектор проглоченной ошибки языковой: пустой `except`, пустой и спрятанный
   `catch`, непроверенная ошибка Go.
3. Языковой вид (`any`, нет типов там, где репозиторий уже требует типы) стоит
   отдельной диагональю в строке своего языка.
4. Сравниваются множители одной модели. Среднее по языкам — вес языка 1.
   Сырые частоты событий между языками не складываются.
5. Go 7,79 в среднее не входит, пока детектор Go не выровнен.

## Местные правила

Python, 190 репозиториев модели, дерево прочитано у 190:

| Правило | Репозиториев |
|---|---:|
| есть конфиг в дереве HEAD | 147 |
| Ruff | 106 |
| mypy или pyright упомянуты | 71 |
| `disallow_untyped_defs` / incomplete / strict | 21 |
| выбран Ruff ANN | 4 |
| репозиторий уже требует типы | 24 |
| конфигов в дереве больше, чем на диске | 11 |

TypeScript/JS, 233 репозитория модели, дерево прочитано у 233:

| Правило | Репозиториев |
|---|---:|
| `tsconfig*.json` в дереве HEAD | 225 |
| `tsconfig*.json` на диске клона | 0 |
| `strict: true` хотя бы в одном tsconfig | 214 |
| есть пакет `typescript` | 224 |
| eslint-конфиг | 110 |
| typescript-eslint `recommended` | 46 |
| `recommended-type-checked` | 5 |
| правило `no-explicit-any` в конфиге | 45 |
| `no-floating-promises` в конфиге | 8 |
| `no-non-null-assertion` в конфиге | 8 |
| репозиторий уже требует типы | 217 |
| конфиг выключает одно из правил-кандидатов | 24 |

Отсутствие типа на Python считать в 24 репозиториях, где типы уже требуются:
2359 публичных функций без полной аннотации из 31392. На TypeScript `strict`
уже стоит у 214 репозиториев; явный `any` там — 15471 вхождение.

## Источники

Python:

- PEP 8: голый `except:` запрещён; `from module import *` лучше не использовать.
- Ruff default: E722 bare except, S110 try-except-pass, BLE001 blind except,
  B006 mutable default. ANN missing-annotation в default не входит. F403
  star-import — pedantic. S307 eval — pedantic.
- Google Python Style и The Little Book of Python Anti-Patterns называют те же
  пустые и широкие обработчики и изменяемый default.

TypeScript/JS:

- ESLint `recommended` включает `no-empty`. Пустой `catch` с комментарием внутри
  правило пропускает.
- typescript-eslint `recommended` включает `no-explicit-any` и `ban-ts-comment`.
  `@ts-ignore` и `@ts-nocheck` в recommended запрещены; `@ts-expect-error`
  допускается с описанием.
- `no-floating-promises` входит в `recommended-type-checked`, не в базовый
  `recommended`.
- `no-non-null-assertion` входит в `strict`, не в `recommended`.
- Google TypeScript Style: пустой `catch` почти никогда неверен; `as` и `!`
  небезопасны; `@ts-ignore` / `@ts-expect-error` / `@ts-nocheck` не использовать.
- Clean-contour, принцип 16: умолчание в месте чтения запрещено. Для TS это
  `?? fallback`, `catch { return default; }`. Карточки C20 и принцип 16 в #007
  не входили. Точность TS-находок #007 была 0,43.

## Частоты на HEAD

Python: 190 репозиториев, 32034 файла, ошибок разбора 7.

| Кандидат | Вхождений | Репозиториев |
|---|---:|---:|
| пустой `except` | 8055 | 167 |
| голый `except` | 145 | 21 |
| `except Exception` / `BaseException` | 31350 | 181 |
| широкий `except` без `raise` и без лога | 15683 | 174 |
| широкий пустой `except` | 3187 | 124 |
| нет полной аннотации у публичной функции | 37271 / 176673 | 174 |
| изменяемый default | 161 | 15 |
| `import *` | 314 | 21 |
| `global` | 1683 | 136 |
| `eval` / `exec` | 43 | 24 |
| `open()` без `with` | 476 из 4489 | 67 |
| `.get(ключ, умолчание)` | 82091 | 187 |
| `x or умолчание` | 184955 | 190 |
| `getattr(..., умолчание)` | 20603 | 169 |
| `except …: return …` | 29960 | 181 |
| `requests`/`httpx` без `timeout` | 464 | 51 |

TypeScript/JS: 233 репозитория, 88108 файлов, ошибок разбора 545.

| Кандидат | Вхождений | Репозиториев |
|---|---:|---:|
| пустой `catch` | 14800 | 213 |
| `catch { return null/undefined }` | 7100 | 186 |
| `catch { return … }` с другим значением | 17292 | 216 |
| `.catch(() => {})` | 3858 | 152 |
| `.catch(() => null)` и сходный запас | 6745 | 163 |
| явный `any` | 17138 | 144 |
| `as` / утверждение типа | 136937 | 226 |
| `as` на `res.json()` / `JSON.parse` | 8184 | 193 |
| `!` non-null | 28273 | 180 |
| `@ts-ignore` | 64 | 12 |
| `@ts-nocheck` | 8 | 8 |
| `@ts-expect-error` | 50 | 24 |
| `?? запас` | 227854 | 232 |
| `\|\| запас` | 408929 | 233 |
| `fetch` без `signal`/`timeout` | 4860 | 174 |

Примеры с HEAD:

- Python `except Exception: pass` — `1009778978:main.py:113`.
- Python изменяемый default — `1104435539:zerorepo/rpg_gen/base/tools/handler.py:90`,
  `env_params: List[Any]=[]`.
- TypeScript `catch (error) { return null; }` — `1005118942:lib/mdx.ts:34`.
  Текущий `swallowed_error` это не считает.
- TypeScript `(await response.json().catch(() => null)) as ServiceBody` —
  `1005118942:lib/mail-service.ts:115`.
- TypeScript `}: any` — `1005118942:components/mdx-content.tsx:20`.

## Что из частот ещё не вид

Широкий `except Exception` с логом или `raise` источник грязью не считает.
`.get(ключ, умолчание)`, `??` и `||` на HEAD встречаются почти в каждом
репозитории: это поисковые попадания принципа 16, не подтверждённая грязь.
`as` без проверки внешних данных шире, чем `as` на `json()`. Функции в `.js`
без аннотаций в AST есть у всех JS-функций: язык аннотаций не требует, сырой
счёт 160539 в репозиториях с TypeScript видом не является. `no-non-null-assertion`
в recommended не входит. Плавающий промис без типов статически этим обходом не
считался.

Решение «вид / не вид» — после контроля Jev-1.16. До коммита заморозки детектор
не пишется.
