**Приёмка #017 по метрикам #005 заблокирована ручной разметкой:** `human_label` пуст во всех листах #005 и в парах #008 — 0 из 120 в `attribution.csv`, 0 из 20 в `owncode_files.csv`, 0 из 10 в `owncode_trees.csv`, 0 из 50 в `new_occurrences.csv` (лист собран в `main` коммитом `056b4ab` после старта #017; на базе ветки `00c6b94` файл был пустым — 0 строк), 0 из 20 в `precedent_pairs_2026-12-19.csv`; в листе кандидатов #017 `jev_prefilter_2026-12-19.csv` — 0 из 6. Метрики по видам и вердикт «пускаем / не пускаем как предфильтр» не считаются до заполнения `human_label` человеком; колонки `model_*` и `agent_review_*` как разметка не используются.

# Jev для видов долга пилота — 2026-12-19

## Что сделано

- Адаптер `scripts/jev_judge.py` — копия `clean-contour/tools/jev_judge.py` из `17b905d` с провайдерами OpenCode Go `opencode-go-1.16` (`jev-1.16`) и `opencode-go-1.14` (`jev-1.14`), ключом `JEV_GO_API_KEY`, `User-Agent: opencode-ai/1.0` для `opencode*` и общим аргументом `questions` для вопроса A/B. `--selftest` проходит все контрольные случаи без сети, включая оба Go-провайдера.
- Карточки трёх видов #003 в формате clean-contour: `docs/research/jev_kind_cards.md` (`sha256` текста, первые 12 hex — `e393cbb6c429`). На каждый вид — `K1` `swallowed_error`, `K2` `deep_if`, `K3` `dep_cycle`: секции `Search`, `Questions`, `Dirty if`, `Does not count`, `Dirty`, `Clean`; в `Dirty` и `Clean` по примеру Python, TypeScript и C++. `check-cards` проверяет наличие всех секций, трёх видов и трёх языков примеров.
- `scripts/jev_prefilter.py`: `build-sheet` берёт новые вхождения из канонического экспорта v2 (`new_gross_swallowed_error`, `new_gross_deep_if`, `new_gross_dep_cycle`) и клона, собирает материал «сообщение коммита + свой дифф + фрагмент до + фрагмент после» и пишет лист с пустым `human_label` и точные промпты; `label` вызывает `jev-1.16`, кеширует ответы по ключу `(model, questions, state)` и пишет статистику по каждому вызову; при HTTP 429 (и любой транспортной ошибке) останавливается, не делая следующих вызовов; `eval` считает метрики только по `human_label`; `accounting` сводит вызовы, ошибки и usage.
- Материал промпта: сообщение коммита без трейлеров `Co-authored-by`/`Signed-off-by` и с маской почт
  (до 2000 символов); свой дифф изменённых своих файлов с `-U2` (до 12000 символов); фрагменты до и после вокруг диапазона вхождения (контекст 12 строк, до 80 строк); `choice`-вопрос с критериями `dirty`/`clean`/`unclear`; версия промпта `jev-kind-prompt-v1`.
- Для #008: `reports/mimicry/jev_precedent_ab_2026-12-19.py` задаёт `choice` A/B «по какому из двух фрагментов написан этот код», случайный порядок A/B по `random.Random(f"{seed}:ab:{pair_id}")`, ответы — в `reports/mimicry/precedent_ab_2026-12-19.jsonl`, отчёт — `reports/mimicry/precedent_ab_2026-12-19.md`. Файл пар только читается: `human_label`/`human_comment` не изменены (`human_label` пуст: 0 из 20).
- Лист кандидатов для будущей разметки #005: `data/annotations/jev_prefilter_2026-12-19.csv` (6 строк, seed `20261219`; `human_label` пуст). Это небольшой смоук-лист на четырёх малых пилотных репозиториях, а не полная выборка видов; модель в нём — `jev-1.16` (колонки `model_label`, `model_score` = p_dirty, `model_p_clean`, `model_p_unclear`).

## Ограничения и расхождения

- `new_gross_dep_cycle` в каноническом экспорте волны 1 равен `scc_new` (см. `scripts/wave1_canonical.py`); `scc_grown` и `edge_in_existing_scc` из #003 в этом столбце не учитываются. Карточка `K3` описывает все три исхода цикла, но `build-sheet` по столбцу `new_gross_dep_cycle` строит кандидатов только для `scc_new`.
- Смоук-лист #017 — 6 кандидатов (по 2 на вид) из репозиториев `732798198`, `720436617`, `815471761`, `809629648`; он проверяет адаптер, карточки и формат материала, но не заменяет выборку #005 и не даёт метрик по видам.
- Экзамен clean-contour на `jev-1.16` в этой сессии заново не запускался: адаптер проверен `--selftest` (без сети) и живыми вызовами #008 (20) и смоука карточек (6). Согласие карточек с clean-contour exam не измерялось — у трёх карточек #003 нет своего размеченного экзаменационного корпуса.
- `eval` требует у листа колонки `kind`, `human_label` (`dirty`/`clean`/`unclear`), `model_label`, `model_score` (p_dirty) и `model_p_clean`. Для `new_occurrences.csv` #005 (`human_label` в таксономии `new`/`moved`/`edited_old`) и для листов без p_clean метрики не выдумываются: заполнять `human_label` нужно в листе с колонками #017 или в листе, приведённом к ним. Иные значения `human_label` и отсутствие `model_p_clean` у размеченной строки останавливают `eval` ошибкой.

## Метрики `eval` (когда `human_label` заполнен человеком)

Порог `T` действует так же, как в clean-contour: `clean` отбрасывается при `p_clean >= T`, остальное эскалируется сильной модели. `eval` печатает по каждому виду:

- `AUC` — Mann-Whitney AUC `p_dirty` (`model_score`) против `human_label` `dirty=1` / `clean=0`, ничьи весят 0.5; при отсутствии одного класса `n/a`;
- `recall@T` — доля размеченных `dirty`, оставленных (эскалированных), а не отброшенных как `clean`;
- `false@T` — доля размеченных `clean`, эскалированных (ложные тревоги, ушедшие дальше);
- `dropped@T` — доля всех решающих размеченных строк (`dirty`+`clean`), отброшенных при пороге; отдельно `dirty_dropped`, `clean_dropped`, `judge_false`;
- `labeled (dirty/clean/unclear)` — число размеченных строк; `unclear` в AUC и доли не входит.

Порог по умолчанию `0.85` — исходный порог clean-contour, а не выбранный на разметке пилота. После заполнения `human_label` порог нужно назвать и передать явно; сейчас метрики не считаются.

Текущий вывод `eval` (лист #017, 6 строк, размечено 0):

```
BLOCKED: human_label пуст (размечено 0 из 6 строк) — метрики #005 не считаются; model_label/agent_review_* не заменяют ручную разметку.
  swallowed_error: rows 2, labeled 0, n=0
  deep_if: rows 2, labeled 0, n=0
  dep_cycle: rows 2, labeled 0, n=0
```

Точная команда после заполнения `human_label` (заменить порог на выбранный):

```bash
export PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python
PYTHONPATH=src $PY scripts/jev_prefilter.py eval \
  --sheet data/annotations/jev_prefilter_2026-12-19.csv --threshold 0.85
```

## Живые прогоны

### #008: Jev A/B на 20 парах

`reports/mimicry/precedent_ab_2026-12-19.md`, ответы `reports/mimicry/precedent_ab_2026-12-19.jsonl`. 20 вызовов `jev-1.16` через OpenCode Go, ошибок и 429 — 0, кеш-хитов — 0, входных токенов 13630, выходных 640, `cost 0`, `billing_source go` 20. `human_label` пуст (0 из 20), `agent_review_*` не использовались.

- Локальный прецедент выбран **15/20 = 75.0%** [95% CI 53.1%; 88.8%], подставной — 5/20; средняя p(локальный) 0.728.
- По виду: `deep_if` 11/15 = 73.3% [48.0%; 89.1%], `swallowed_error` 4/5 = 80.0% [37.6%; 96.4%].
- По области локального прецедента: `file` 9/10 = 90.0%, `dir` 2/3 = 66.7%, `repo` 4/7 = 57.1%.
- Согласие с distance: там, где `local_distance < null_distance` (15 пар), локальный выбран в 12/15 = 80.0% [54.8%; 93.0%]; там, где ближе подставной (4 пары), подставной выбран в 2/4 = 50.0%; одна пара с равными distance в знаменатель не входит; по 19 парам без ничьих совпадение 14/19 = 73.7% [51.2%; 88.2%].

### Смоук карточек трёх видов на 6 кандидатах

6 вызовов `jev-1.16` через OpenCode Go, ошибок и 429 — 0, кеш-хитов — 0, входных токенов 33312, выходных 242, `cost 0`, `billing_source go` 6. Ответы сохранены в модели листа (`model_label`/`model_score`/`model_p_clean`/`model_p_unclear`), `human_label` пуст.

| Вид | Кандидатов | `dirty` | `clean` | `unclear` | p_dirty / p_clean / p_unclear |
|---|---:|---:|---:|---:|---|
| `swallowed_error` | 2 | 2 | 0 | 0 | `kpref-001`: .70/.30/.00; `kpref-002`: .73/.27/.00 |
| `deep_if` | 2 | 0 | 2 | 0 | `kpref-003`: .12/.66/.22; `kpref-004`: .07/.89/.04 |
| `dep_cycle` | 2 | 0 | 0 | 2 | `kpref-005`: .00/.31/.69; `kpref-006`: .17/.27/.56 |

### Учёт вызовов

`accounting`: 26 записей `stats.jsonl` и 26 записей кеша ответов; все 26 — `jev-1.16`, `outcome=answer`, `billing_source=go`, дата 2026-12-19; входных токенов 46 942, выходных 882, `cost 0`; 429 и ошибок нет. Платный баланс и `jev-1.13-free` не включались; ключ в кеш, статистику и отчёт не записывался.

## Файлы и sha256

| Файл | sha256 / примечание |
|---|---|
| `data/annotations/precedent_pairs_2026-12-19.csv` | `10ed76864a44ba03676a44d9f192c5046d00522ed80715928891a63502ef431e`; не изменялся, `human_label` пуст |
| `data/annotations/jev_prefilter_2026-12-19.csv` | `91554927d2985f1f4ce37f70dde4b15dee7cc08c0378111f34faeee168bbb33f`; 6 строк, `human_label` пуст |
| `reports/mimicry/precedent_ab_2026-12-19.jsonl` | `e068f19323d824b49759c017089e164873ce41b5fd7afb500abf92d82d82e7ab`; 20 ответов |
| `/home/localadm/projects/arch-mimicry/data/corpora/wave1/canonical_012/commit_samples_canonical.csv` | `4a363bab3efba8a59c3d6f74d6fdb8a598aa3f025bd518b99c8047cabc849013`; вход v2 |

## Как воспроизвести

```bash
export MAIN=/home/localadm/projects/arch-mimicry
export PY="$MAIN/tmp/venv/bin/python"
export CACHE="$MAIN/tmp/wave3_017/jev"

PYTHONPATH=src "$PY" scripts/jev_prefilter.py check-cards
python3 scripts/jev_judge.py --selftest

PYTHONPATH=src "$PY" scripts/jev_prefilter.py build-sheet \
  --export "$MAIN/data/corpora/wave1/canonical_012/commit_samples_canonical.csv" \
  --manifest data/samples/pilot_manifest.csv \
  --cache "$MAIN/data/cache/repos" --config configs/pilot.yaml \
  --repo-ids 732798198,720436617,815471761,809629648 \
  --per-kind 2 --seed 20261219 \
  --out-sheet data/annotations/jev_prefilter_2026-12-19.csv \
  --out-prompts "$CACHE/kind_prompts.jsonl"

PYTHONPATH=src "$PY" scripts/jev_prefilter.py label \
  --sheet data/annotations/jev_prefilter_2026-12-19.csv \
  --prompts "$CACHE/kind_prompts.jsonl" --cache-dir "$CACHE" \
  --provider opencode-go-1.16 --max-calls 6

PYTHONPATH=src "$PY" scripts/jev_prefilter.py eval \
  --sheet data/annotations/jev_prefilter_2026-12-19.csv --threshold 0.85

PYTHONPATH=src "$PY" scripts/jev_prefilter.py accounting --cache-dir "$CACHE"

PYTHONPATH=src "$PY" reports/mimicry/jev_precedent_ab_2026-12-19.py run \
  --pairs data/annotations/precedent_pairs_2026-12-19.csv \
  --answers reports/mimicry/precedent_ab_2026-12-19.jsonl \
  --cache-dir "$CACHE" --max-calls 20
PYTHONPATH=src "$PY" reports/mimicry/jev_precedent_ab_2026-12-19.py report \
  --pairs data/annotations/precedent_pairs_2026-12-19.csv \
  --answers reports/mimicry/precedent_ab_2026-12-19.jsonl \
  --out reports/mimicry/precedent_ab_2026-12-19.md

PYTHONPATH=src "$PY" -m pytest -q
```

Повторный `label` и `run` на тех же входах берут ответы из `$CACHE/responses.jsonl` без новых вызовов; `build-sheet` при непустом `human_label` отказывается перезаписывать лист без `--force`.

## Открытые вопросы

- Кто и когда заполняет `human_label` в листе #017 (6 строк смоука) или в отдельном листе #005 с колонками #017 — без этого приёмка #017 п. 1–2 остаётся заблокированной.
- Какой порог считать выбранным после разметки: `0.85` — только база clean-contour; `eval` принимает любой `--threshold`.
- Нужна ли полная выборка кандидатов по трём видам для разметки #005 (сейчас `build-sheet` умеет собрать её из канонического экспорта и кеша, но прогон на весь пилот/волну 1 не запускался) и нужно ли включать в неё `scc_grown`/`edge_in_existing_scc` для `dep_cycle` отдельно от `scc_new`.
