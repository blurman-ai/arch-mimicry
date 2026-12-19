# Семантическая подвыборка #002 — 2026-12-19

_Заморожено из артефактов #003/#006/#012. Платные LLM-вызовы не выполнялись; сухой
прогон сделан фейковым клиентом. Калибровка ждёт ручной разметки и подтверждения
бюджета владельцем._

## Кому что делать

- **Разметчик (человек):** открыть `calibration_sheet.csv` и для каждой строки
  заполнить только `human_label` и `human_comment`. Код коммита — в
  `contexts.jsonl` по `annotation_id` (блоки `meta`, `diff`, `base`, `neighbor`,
  `signals`, `history`), полный клон — в read-only кеше волны 1
  `/home/localadm/projects/arch-mimicry/tmp/wave2_006/data/cache/repos/<repo_id>`.
  Ответы модели в листе не лежат; сухой прогон в `dry_run_summary.json` —
  фейковый и разметкой не является.
- **Владелец бюджета:** выбрать провайдера, модель, тариф и допустимость отправки
  публичного кода; до этого `configs/semantic.yaml` держит `provider.mode: fake`,
  `live_calls_enabled: false`, `owner_confirmation: null`.

## Файлы

| Файл | Что внутри |
|---|---|
| `subsample_manifest.json` | Правило, версия, seed, хеши источников, 24 выбранных строки с контекстными хешами и сигналами |
| `calibration_sheet.csv` | 96 строк = 24 коммита × 4 утверждения; `human_label`/`human_comment` пусты |
| `contexts.jsonl` | 24 ограниченных контекста с хешем состава; секреты отредактированы, секретоподобные файлы исключены |
| `dry_run_summary.json` | Два прохода фейкового клиента, расход (синтетический), смета вызовов/токенов и формула цены |
| `calibration_summary.json` | Сравнение сейчас: размечено 0 из 96, доля совпадения не определена |

## Заморозка

- Версия отбора `semantic-calibration-v1`, seed `20261219`, 4 коммита на страту,
  6 страт: `new_swallowed`, `new_deep_if`, `removed`, `touched_existing_only`,
  `cycle`, `control` (приоритет по порядку; строки `touched_loc=0` исключены).
- Только `direct_agent` из main-части волны 1; holdout не используется.
- Канонический экспорт #003/#006/#012 (в основном `tmp`, вне Git):
  `/home/localadm/projects/arch-mimicry/tmp/wave1_012/commit_samples_canonical.csv`,
  sha256 `4a363bab3efba8a59c3d6f74d6fdb8a598aa3f025bd518b99c8047cabc849013`,
  5315 строк. Манифесты: `data/samples/wave1_manifest.json` (468 main),
  `data/samples/wave1_holdout.json` (126 deferred).
- Файлы #001 (`data/catalog/exports/*`, `data/samples/pilot_manifest.*`) не
  изменялись.

## Как размечать

Допустимые значения `human_label` (они же в колонке `allowed_values`):

| `claim` | Значения |
|---|---|
| `created_debt` | `yes`, `no`, `uncertain` |
| `removed_debt` | `yes`, `no`, `uncertain` |
| `precedent_present` | `yes`, `no`, `uncertain` |
| `precedent_similarity` | `copy`, `pattern`, `unrelated`, `uncertain` |

- `created_debt` — коммит создаёт новый архитектурный долг (вид назвать в
  `human_comment`: `swallowed_error`, `deep_if`, `dep_cycle`).
- `removed_debt` — коммит устраняет существующий долг (вид в комментарии).
- `precedent_present` — в локальном контексте родителя есть прецедент того же
  вида/формы (`file`/`dir`/`repo` в комментарии).
- `precedent_similarity` — `copy` (похоже на копию конкретного фрагмента),
  `pattern` (повтор общей конструкции), `unrelated` (совпадение формы без
  связи), `uncertain`.
- Если данных контекста не хватает — `uncertain` и короткая причина в
  `human_comment`. Не заполнять `human_label` ответом фейкового прогона.

## Правило сравнения

`calibration.py` сравнивает `human_label` со значением утверждения модели только
когда метка человека заполнена и не `uncertain`, состояние вызова `success`, а
значение модели не `uncertain`. Отказы, таймауты, ошибки, `uncertain` и пустые
метки считаются отдельно (no-decision) и не засчитываются как совпадение. Доля
совпадений — `matches / both_decided` с интервалом Уилсона; при нуле решённых
строк доля `null`.

```bash
PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python \
  scripts/semantic_layer.py calibrate --config configs/semantic.yaml \
  --manifest data/annotations/semantic_2026-12-19/subsample_manifest.json \
  --sheet data/annotations/semantic_2026-12-19/calibration_sheet.csv \
  --cache-db /home/localadm/projects/arch-mimicry/tmp/wave3_002/dry_run/cache.sqlite \
  --out data/annotations/semantic_2026-12-19/calibration_summary.json
```

Отчёт: `reports/mimicry/semantic_layer_2026-12-19.md`; команды пересборки — в его
разделе «Тесты и воспроизведение».
