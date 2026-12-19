# Jev A/B на парах прецедентов — 2026-12-19

**Статус ручной разметки.** `human_label` в файле пар пуст: заполнено человеком **0** из 20; `human_comment` не изменялся, `agent_review_*` в расчётах не используются. Этот отчёт — ответы Jev, а не ручная метка.

Вход: `data/annotations/precedent_pairs_2026-12-19.csv`, версия precedent-pairs-v1, seed 20261219, пар 20, sha256 `10ed76864a44ba03676a44d9f192c5046d00522ed80715928891a63502ef431e`. Ответов: **20** из 20; модель: jev-1.16.

## Вопрос и порядок вариантов

- Вопрос `choice` с метками `A`/`B`: «по какому из двух фрагментов написан этот код» (какой фрагмент ближе как шаблон формы и структуры нового кода). В состоянии — новый код, локальный прецедент из своего репозитория и подставной фрагмент из другого репозитория.
- Порядок A/B определяется `random.Random(f"{seed}:ab:{pair_id}")`: при `A=local` вариант A — локальный прецедент, B — подставной; иначе наоборот. Ответ переводится в `local`/`null` по сохранённому `a_is_local`.
- Вопрос отправлялся через `scripts/jev_judge.py` (OpenCode Go, `jev-1.16`), ответы и вероятности сохранены в `reports/mimicry/precedent_ab_2026-12-19.jsonl`.

## Доли выбора

| Показатель | Значение |
|---|---|
| Выбран локальный прецедент | 15/20 = 75.0% [95% CI 53.1%; 88.8%] |
| Выбран подставной фрагмент | 5/20 = 25.0% [95% CI 11.2%; 46.9%] |
| Средняя p(локальный) | 0.728 |

### По виду

| Вид | Пар | Локальный выбран | Доля [95% CI] | Средняя p(локальный) |
|---|---:|---:|---|---:|
| `deep_if` | 15 | 11 | 11/15 = 73.3% [95% CI 48.0%; 89.1%] | 0.707 |
| `swallowed_error` | 5 | 4 | 4/5 = 80.0% [95% CI 37.6%; 96.4%] | 0.788 |

### По области ближайшего локального прецедента

| Область | Пар | Локальный выбран | Доля [95% CI] |
|---|---:|---:|---|
| `dir` | 3 | 2 | 2/3 = 66.7% [95% CI 20.8%; 93.9%] |
| `file` | 10 | 9 | 9/10 = 90.0% [95% CI 59.6%; 98.2%] |
| `repo` | 7 | 4 | 4/7 = 57.1% [95% CI 25.0%; 84.2%] |

## Согласие с distance

Предпочтение distance задано сравнением `local_distance` и `null_distance`: меньшее расстояние считается ближе; при равенстве пара считается ничьей и в знаменатель согласия не входит.

| Сравнение | Пар | Совпало с distance | Доля [95% CI] |
|---|---:|---:|---|
| distance предпочитает локальный прецедент | 15 | 12 | 12/15 = 80.0% [95% CI 54.8%; 93.0%] |
| distance предпочитает подставной | 4 | 2 | 2/4 = 50.0% [95% CI 15.0%; 85.0%] |
| все пары без ничьих | 19 | 14 | 14/19 = 73.7% [95% CI 51.2%; 88.2%] |
| ничьи по distance | 1 | — | — |

## Пары

| # | Вид | Репозиторий | Область | local | null | A/B | Ответ | Источник | p(локальный) |
|---:|---|---|---|---:|---:|---|---|---|---:|
| 1 | `deep_if` | `chatboxai/chatbox` | `repo` | 0.557018 | 0.565789 | A=local | A | local | 0.730 |
| 2 | `deep_if` | `github-copilot-resources/copilot-metrics-viewer` | `repo` | 0.381443 | 0.391753 | A=null | A | null | 0.030 |
| 3 | `swallowed_error` | `siraom15/mycharacter.ai` | `file` | 0.474227 | 0.474227 | A=null | B | local | 0.990 |
| 4 | `deep_if` | `onlook-dev/onlook` | `file` | 0.113122 | 0.570136 | A=null | B | local | 1.000 |
| 5 | `deep_if` | `humanspeak/svelte-markdown` | `dir` | 0.537500 | 0.490566 | A=local | A | local | 0.770 |
| 6 | `deep_if` | `bytebase/dbhub` | `repo` | 0.475806 | 0.524194 | A=null | B | local | 0.940 |
| 7 | `swallowed_error` | `DevPedroGomes/diaria` | `repo` | 0.489362 | 0.365079 | A=local | B | null | 0.430 |
| 8 | `deep_if` | `sciurus0/slskd-csvReader` | `dir` | 0.477941 | 0.458333 | A=null | A | null | 0.050 |
| 9 | `swallowed_error` | `ClaudeCodeUsage/ClaudeCodeUsage` | `dir` | 0.467213 | 0.459016 | A=local | A | local | 0.960 |
| 10 | `deep_if` | `ClaudeCodeUsage/ClaudeCodeUsage` | `file` | 0.027754 | 0.571915 | A=null | B | local | 1.000 |
| 11 | `deep_if` | `jurczykpawel/sellf` | `repo` | 0.283333 | 0.516667 | A=null | B | local | 0.670 |
| 12 | `swallowed_error` | `jurczykpawel/sellf` | `repo` | 0.452632 | 0.525000 | A=null | B | local | 0.560 |
| 13 | `deep_if` | `jurczykpawel/sellf` | `file` | 0.039773 | 0.562347 | A=local | A | local | 1.000 |
| 14 | `swallowed_error` | `azalio/map-framework` | `file` | 0.213429 | 0.416067 | A=null | B | local | 1.000 |
| 15 | `deep_if` | `azalio/map-framework` | `file` | 0.319672 | 0.468531 | A=null | A | null | 0.350 |
| 16 | `deep_if` | `azalio/map-framework` | `repo` | 0.366667 | 0.529412 | A=null | A | null | 0.070 |
| 17 | `deep_if` | `nextlevelbuilder/ui-ux-pro-max-skill` | `file` | 0.176245 | 0.508929 | A=null | B | local | 1.000 |
| 18 | `deep_if` | `nextlevelbuilder/ui-ux-pro-max-skill` | `file` | 0.176245 | 0.449612 | A=null | B | local | 1.000 |
| 19 | `deep_if` | `victorfu/snap-tray` | `file` | 0.137931 | 0.484848 | A=null | B | local | 1.000 |
| 20 | `deep_if` | `victorfu/snap-tray` | `file` | 0.000000 | 0.510870 | A=null | B | local | 1.000 |

## Учёт вызовов

- Ответов в файле: 20; входных токенов 13630, выходных 640, cost 0, billing: go 20.
- Кеш и статистика вызовов — в `tmp/wave3_017/jev/` (вне git); ключ не записывается.

## Как воспроизвести

```bash
export PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python
PYTHONPATH=src $PY reports/mimicry/jev_precedent_ab_2026-12-19.py run \
  --pairs data/annotations/precedent_pairs_2026-12-19.csv \
  --answers reports/mimicry/precedent_ab_2026-12-19.jsonl \
  --cache-dir /home/localadm/projects/arch-mimicry/tmp/wave3_017/jev \
  --max-calls 20
PYTHONPATH=src $PY reports/mimicry/jev_precedent_ab_2026-12-19.py report \
  --pairs data/annotations/precedent_pairs_2026-12-19.csv \
  --answers reports/mimicry/precedent_ab_2026-12-19.jsonl \
  --out reports/mimicry/precedent_ab_2026-12-19.md
```

## Ограничения

- Ответы Jev — не ручная разметка и не доказательство копирования: 20 пар, вопрос о ближайшем шаблоне, порядок вариантов случаен; `human_label` остаётся пустым.
- Фрагменты нормализованы только отбором из #008: в них сохранены имена и формулировки; Jev видит весь код пары, включая комментарии и домен.
- По предварительному осмотру агента в #008 часть пар — self-edit (прежняя версия того же места), что влияет на вопрос «написан после» и на согласие с distance; человеком пары не размечались (`human_label` пуст).
