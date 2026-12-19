**Калибровка ждёт ручной разметки (`human_label`: 0 из 96) и подтверждения бюджета владельцем; платные вызовы не выполнялись — отчёт описывает дизайн, сухой прогон фейковым клиентом и смету.**

# Семантический слой #002 — дизайн, сухой прогон и смета — 2026-12-19

## Коротко

- Замороженная подвыборка: **24** коммитов `direct_agent` из волны 1 (#003/#006/#012), страты по сигналам, seed `20261219`, версия `semantic-calibration-v1`; лист калибровки — **96** строк (`24 × 4` утверждения), `human_label` пуст: **0 из 96**.
- Сухой прогон `fake`: первый проход — **24** вызовов клиента, кеш-хитов **0**, состояния {'success': 24}; повторный проход — **0** вызовов, кеш-хитов **24**.
- Платные вызовы и платный баланс не включались: `provider.mode=fake`, `provider.model=fake-semantic-v1`, `live_calls_enabled=false`, `owner_confirmation=null`.

Противоречий постановки и данных нет. Канонический экспорт волны 1 (#003/#006/#012) лежит в основном `data/corpora/wave1/canonical_012/` вне Git; его sha256 зафиксирован в манифесте, скрипт воспроизводит подвыборку и контексты из него. Файлы #001 не изменялись.

## Контракт ответа

Реализация — `src/archmimicry/semantic/contract.py`, схема `semantic-answer-v1`. Один ответ — один JSON-объект со статусом `ok` или `refused`.

- Утверждения `ok`: `created_debt` и `removed_debt` — значение `yes`/`no`/`uncertain`, список видов `swallowed_error`/`deep_if`/`dep_cycle` (непустой только при `yes`), уверенность `low`/`medium`/`high`; `precedent_present` — `yes`/`no`/`uncertain` и область `file`/`dir`/`repo`/`none`; `precedent_similarity` — `copy`/`pattern`/`unrelated`/`uncertain`.
- Evidence: у каждого позитивного утверждения (`yes`, `copy`, `pattern`) не менее одной цитаты. Цитата проверяется как подстрока содержимого указанного блока контекста (после нормализации пробелов); `block_id` должен существовать, путь и диапазон строк — совпадать с блоком и его границами. Модель не может сослаться на блок, которого не было во входе.
- Неопределённость хранится в самом ответе: значения `uncertain`, `uncertainty.level` (`none`/`low`/`medium`/`high`) и заметки; при любом `uncertain` уровень `none` запрещён.
- Отказ: статус `refused` с причиной из перечня `insufficient_context`/`ambiguous_change`/`policy_refusal`/`out_of_scope`/`other` и короткой заметкой. Внутренняя причина `invalid_response` записывается в кеш при нарушении контракта, но моделью не принимается.

## Конфиг и предохранители

`configs/semantic.yaml` загружается `src/archmimicry/semantic/config.py` без молчаливых умолчаний: отсутствующий ключ, `null` в обязательном поле, неизвестный ключ или несовместимый режим — ошибка `SemanticConfigError`. Версия анализатора `semantic-2026-12-19.1`, версия промпта `semantic-prompt-v1` (`fe7deba395af5ba53898dcbb7082141d2654b50092e168538fc6821240449408`), модель `fake-semantic-v1`. Лимиты: `budget.max_calls=72`, `max_output_tokens_per_call=800`, `max_cost_micros=None` (не задан — платный прогон запрещён режимом `fake`), попыток 3, таймаут `30.0` с, backoff `1.0` с. Конфиг пилота #001 не менялся.

## Контекст

Сборка — `src/archmimicry/semantic/context.py`: изменённые свои файлы (через классификатор пилота), базовая версия изменённых файлов вокруг диффа, детерминированный сосед в том же каталоге, метаданные коммита (sha, родитель, дата, сообщение без имён и почт авторов), история коммитов по задетым путям (sha, время, тема) и базовые статические сигналы #003/#012. Исходы счётчика (`new_gross`/`removed`/`touched_existing`) в промпт не отправляются, чтобы не подсказывать ответ модели; они остаются в манифесте и листе.

Лимиты: `max_chars=20000`, `max_estimated_tokens=5000` при оценке `ceil(chars/4)` (`ceil(chars/4)`), файлов ≤ 6, дифф ≤ 3000 символов на файл, база ≤ 40 строк / 2500 символов, соседей ≤ 2, история ≤ 5 коммитов.

Собрано контекстов: **24**; блоков по типам {'base': 74, 'diff': 106, 'history': 19, 'meta': 24, 'neighbor': 31, 'signals': 24}; исключено путей по причинам {'max_files_limit': 245, 'no_parent_base_context': 31} (секретоподобные файлы не читаются); усечений блоков 124. Размер контекста в символах: мин 3071, медиана 15989, макс 20000, сумма 352072; оценка токенов 88026 по `ceil(chars/4)`. Это оценка по символам, а не токенизатор провайдера.

Секреты: секретоподобные файлы (`.env*`, ключи, credential-файлы) исключаются из контекста; строки контекста, ответа и лога проходят редакцию шаблонов ключей (`sk-...`, `Bearer`, `API_KEY=...` и др., `redact.py`). Хеш состава контекста — sha256 канонического JSON блоков (`context_hash`), одинаков на повторе и меняется при изменении содержимого.

## Кеш, состояния и адаптер

`src/archmimicry/semantic/cache.py`: SQLite-таблица `semantic_calls` с хранимым полем `state` и таблицей переходов, единственный писатель — `transition_call`; попытки складываются в `semantic_call_attempts`. Полный ключ кеша — sha256 от `sha`, `schema_version`, `analyzer_version`, `model`, `prompt_version`, `context_hash`, `attribution_role`; роль входит в ключ, поэтому `direct_agent`, `inferred_agent` и `human_proxy` не смешиваются.

Состояния: `pending` → `in_flight` → `success`/`refused`/`retry`/`timeout`/`failed`; `retry` → `in_flight`; `timeout`/`failed` → `retry` только явным `retry_terminal` (ручной повтор). У каждого состояния есть следующее действие (`next_action`), у таймаута и ошибки — выход через повтор; успех и отказ терминальны и повторный запуск читает их из кеша без вызова клиента. Отказ пишется своей причиной из перечня `RefusalReason`, ошибка — кодом из `ErrorCode`, сообщение редакчится от секретов.

Адаптер — `src/archmimicry/semantic/adapter.py`: фейковый клиент `FakeClient` детерминирован по хешу контекста, без сети; `build_client` отказывает для режима `live`. Расход и стоимость каждого вызова пишутся в попытку (`usage_json`, `cost_json`); фейковый расход — синтетическая оценка по символам, стоимость `0` с источником `fake_zero`, а не данные провайдера.

## Замороженная подвыборка

Правило: `direct_agent rows of the frozen #003/#006/#012 wave-1 canonical export with touched_loc>0 and repo in wave1 main manifest (deferred holdout excluded); rows are assigned by priority to strata new_swallowed, new_deep_if, removed, touched_existing_only, cycle, control; within each stratum order by sha256(seed:stratum:repo_id:sha) and take per_stratum rows`. Версия отбора `semantic-calibration-v1`, seed `20261219`, `per_stratum=4`. Источник — `data/corpora/wave1/canonical_012/commit_samples_canonical.csv` (sha256 `4a363bab3efba8a59c3d6f74d6fdb8a598aa3f025bd518b99c8047cabc849013`, строк 5315), main-манифест волны 1 `data/samples/wave1_manifest.json` (sha256 `ca5c97ed7cdbf9952333516b0ee6d4c97f26e30b1d6685f01554ae05bae652e9`, main-репозиториев 468), holdout `data/samples/wave1_holdout.json` (sha256 `0a7fed8fccb24bbe6ff573675c81b32ecf427ba5c7897439ec77d4beae55d87f`, отложенных репозиториев 126, использовано строк 0). Строки `touched_loc=0` и не-`direct_agent` в пул не входят; #001 не изменялся.

| Страта | Кандидатов в пуле | Взято в подвыборку |
|---|---|---|
| `new_swallowed` | 523 | 4 |
| `new_deep_if` | 365 | 4 |
| `removed` | 106 | 4 |
| `touched_existing_only` | 44 | 4 |
| `cycle` | 32 | 4 |
| `control` | 3924 | 4 |

| Язык | Коммитов в подвыборке |
|---|---|
| `cpp` | 2 |
| `python` | 10 |
| `ts_js` | 12 |

| ID | Страта | Репозиторий | SHA | Язык | Контекст, символов | Хеш контекста |
|---|---|---|---|---|---|---|
| S001 | `new_swallowed` | `alisaitteke/photoshop-mcp` | `ed148d867d8d` | ts_js | 16500 | `b93edb069c84` |
| S002 | `new_swallowed` | `zhuchenxi113/ai-limit` | `88126997e267` | python | 10850 | `d5520ca127b4` |
| S003 | `new_swallowed` | `Ceneka/sshya` | `9c5662382876` | ts_js | 12830 | `ad17b7556f77` |
| S004 | `new_swallowed` | `filthyrake/vlog` | `0d081bc16fa6` | python | 20000 | `4860c19ba743` |
| S005 | `new_deep_if` | `ussi69-dotcom/deckterm` | `06f9c9da9dad` | ts_js | 20000 | `bacf57b5c9c4` |
| S006 | `new_deep_if` | `PerviousFurther/qt-galgame-by-ai` | `a31e7fa4d080` | cpp | 14283 | `2f859d4540c4` |
| S007 | `new_deep_if` | `victorfu/snap-tray` | `ee55c79d8112` | cpp | 20000 | `e287476524a7` |
| S008 | `new_deep_if` | `github-copilot-resources/copilot-metrics-viewer` | `e4618767add0` | ts_js | 17106 | `f9b87e700c45` |
| S009 | `removed` | `kroqdotdev/webhooks-cc` | `c002e5704d40` | ts_js | 14125 | `1f5d3f270c0b` |
| S010 | `removed` | `anhmtk/agentshare-mcp` | `5e294aa6bfe3` | python | 6401 | `2877f2e6570a` |
| S011 | `removed` | `Farstax/agent-bridge` | `2ded371dc84b` | ts_js | 15785 | `292527dff903` |
| S012 | `removed` | `sensigo-hq/realm` | `396b82673538` | ts_js | 20000 | `be431faf8088` |
| S013 | `touched_existing_only` | `mooracle/copilot-budget` | `3ca09d4e7825` | ts_js | 13419 | `67743c04de58` |
| S014 | `touched_existing_only` | `ashlesh-t/cognirepo` | `acd95f5b0ca3` | python | 16193 | `fbc24f038e56` |
| S015 | `touched_existing_only` | `cerberussecurityai/cerberus` | `08c4dea876e5` | python | 5478 | `8e2b8b8287aa` |
| S016 | `touched_existing_only` | `jurczykpawel/sellf` | `7a649697b49a` | ts_js | 20000 | `25ad8e31f018` |
| S017 | `cycle` | `andgineer/lexiflux` | `585fd0457bda` | python | 11284 | `bec5887a41cd` |
| S018 | `cycle` | `andgineer/lexiflux` | `93934f948bdf` | python | 18912 | `12d8387d0cca` |
| S019 | `cycle` | `TracqiTechnology/Skyhook` | `32d809aa6924` | python | 20000 | `1b5738bd089a` |
| S020 | `cycle` | `wzjoriv/stubpy` | `2f8911bc99f0` | python | 18699 | `eb17087b1240` |
| S021 | `control` | `gurubaladhinesh/isai-flow` | `316b44276a4f` | ts_js | 3071 | `643f66e12a7c` |
| S022 | `control` | `Holden-Lin/claudex-switch` | `907c59854e53` | ts_js | 4953 | `637ba9022370` |
| S023 | `control` | `veritasfuji-japan/veritas_os` | `68f9b550493e` | python | 13037 | `73b8c6f8db38` |
| S024 | `control` | `rcrsr/rill` | `a5c81b858e67` | ts_js | 19146 | `fed1ea991e52` |

## Лист ручной калибровки

Файл `calibration_sheet.csv` в `data/annotations/semantic_2026-12-19/` — **96** строк: 24 коммитов × 4 утверждения. Заполняет человек только `human_label` и `human_comment`; сейчас размечено **0** строк, комментариев **0**. Колонок с ответом модели в листе нет — сухой прогон и кеш лежат отдельно и не выдаются за разметку.

| Утверждение | Допустимые значения `human_label` |
|---|---|
| `created_debt` | `yes`, `no`, `uncertain` |
| `removed_debt` | `yes`, `no`, `uncertain` |
| `precedent_present` | `yes`, `no`, `uncertain` |
| `precedent_similarity` | `copy`, `pattern`, `unrelated`, `uncertain` |

Правило сравнения (`calibration.py`): `human_label` сравнивается со значением утверждения модели только когда метка человека заполнена и не `uncertain`, состояние вызова `success`, а значение модели не `uncertain`. Отказы, таймауты, ошибки, `uncertain` и пустые метки считаются отдельно (no-decision) и не засчитываются как совпадение. Совпадения — доля `matches / both_decided` с интервалом Уилсона; при нуле решённых строк доля не показывается.

Калибровка сейчас: строк 96, размечено 0, обе стороны решили 0, совпадений 0, доля —.

## Сухой прогон фейковым клиентом

| Проход | Вызовов клиента | Кеш-хитов | Повторов | Состояния |
|---|---|---|---|---|
| 1 | 24 | 0 | 0 | `{'success': 24}` |
| 2 | 0 | 24 | 0 | `{'success': 24}` |

Клиент `FakeClient` не делает сетевых вызовов и помечен `client_kind=fake`; модель `fake-semantic-v1` не является разметкой или доказанным фактом. Фейковые ответы детерминированы хешем контекста и покрывают только проверку контракта, кеша и повтора.

Статусы ответов первого прохода: `{'ok': 24}`; распределение значений утверждений (фейк, не калибровка):

| Утверждение | Значения фейковых ответов |
|---|---|
| `created_debt` | `{'no': 4, 'uncertain': 7, 'yes': 13}` |
| `removed_debt` | `{'no': 8, 'uncertain': 8, 'yes': 8}` |
| `precedent_present` | `{'no': 9, 'uncertain': 11, 'yes': 4}` |
| `precedent_similarity` | `{'copy': 4, 'pattern': 7, 'uncertain': 7, 'unrelated': 6}` |

## Смета вызовов и стоимости

Ожидаемые вызовы: **24** (24 строк × 1 вызов); предельный случай с повторами: **72** (× 3); жёсткий бюджет конфига — **72** вызовов. Вход в символах на вызов: мин 6277, медиана 20920.5, макс 25898, сумма 464343.

Оценка входных токенов (**оценка**, метод `ceil(chars/4)`, не токенизатор провайдера): **116094** на один проход 24 вызовов, до **348282** при исчерпании повторов. Потолок выхода по контракту: 800 токенов на вызов, то есть до **19200** на проход и **57600** с повторами; фейковый выход (синтетический) — 6968 токенов по той же оценке.

**Денежная цена не придумывается.** Провайдер и тариф не выбраны, `max_cost_micros=null`, `price_input_micros_per_mtok=null`, `price_output_micros_per_mtok=null`. Формула для подстановки тарифа владельца: `cost_usd = coefficient_input * P_in_per_mtok + coefficient_output * P_out_per_mtok; provider prices are set by the owner`; коэффициенты при `P_in`/`P_out` за 1 млн токенов — **0.348282** и **0.057600** соответственно (верхняя граница с повторами). Фейковая стоимость в кеше — 0 микр. USD (без суммы: 0; источники: {'fake_zero': 24}), это не смета денег.

## Тесты и воспроизведение

```bash
export MAIN=/home/localadm/projects/arch-mimicry
export PY="$MAIN/tmp/venv/bin/python"
export CACHE=/home/localadm/projects/arch-mimicry/data/corpora/wave1/data/cache/repos
export CANON=/home/localadm/projects/arch-mimicry/data/corpora/wave1/canonical_012/commit_samples_canonical.csv
PYTHONPATH=src "$PY" scripts/semantic_layer.py freeze \
  --config configs/semantic.yaml --canonical-csv "$CANON" \
  --wave1-manifest data/samples/wave1_manifest.json \
  --wave1-holdout data/samples/wave1_holdout.json \
  --repo-cache "$CACHE" --out-dir data/annotations/semantic_2026-12-19
export RUN=/home/localadm/projects/arch-mimicry/tmp/wave3_002/dry_run
PYTHONPATH=src "$PY" scripts/semantic_layer.py dry-run \
  --config configs/semantic.yaml \
  --manifest data/annotations/semantic_2026-12-19/subsample_manifest.json \
  --contexts data/annotations/semantic_2026-12-19/contexts.jsonl \
  --cache-db "$RUN/cache.sqlite" --log-file "$RUN/calls.jsonl" \
  --summary-out data/annotations/semantic_2026-12-19/dry_run_summary.json
PYTHONPATH=src "$PY" scripts/semantic_layer.py calibrate \
  --config configs/semantic.yaml \
  --manifest data/annotations/semantic_2026-12-19/subsample_manifest.json \
  --sheet data/annotations/semantic_2026-12-19/calibration_sheet.csv \
  --cache-db "$RUN/cache.sqlite" \
  --out data/annotations/semantic_2026-12-19/calibration_summary.json
PYTHONPATH=src "$PY" scripts/semantic_layer.py report \
  --config configs/semantic.yaml \
  --manifest data/annotations/semantic_2026-12-19/subsample_manifest.json \
  --contexts data/annotations/semantic_2026-12-19/contexts.jsonl \
  --sheet data/annotations/semantic_2026-12-19/calibration_sheet.csv \
  --summary data/annotations/semantic_2026-12-19/dry_run_summary.json \
  --calibration data/annotations/semantic_2026-12-19/calibration_summary.json \
  --out reports/mimicry/semantic_layer_2026-12-19.md
PYTHONPATH=src "$PY" -m pytest -q
```

## Решения сверх задачи (владельцем не подтверждены)

| Решение | Почему |
|---|---|
| `DECISION 2026-12-19`: в промпт идут базовые плотности/размеры, но не исходы `new_gross`/`removed`/`touched_existing` | Исходы счётчика не должны подсказывать модели семантический ответ; они остаются в манифесте и листе |
| `DECISION 2026-12-19`: `attribution_role` входит в ключ кеша, но не в промпт | Роли не смешиваются в кеше и отчётах, при этом оценка кода не смещается знанием роли |
| `DECISION 2026-12-19`: лимит контекста задан в символах и оценке токенов `ceil(chars/4)` | Токенизатор провайдера без выбранной модели недоступен; оценка помечена как оценка |
| `DECISION 2026-12-19`: фейковый расход — синтетическая оценка по символам, стоимость 0 с источником `fake_zero` | Фейк не должен выглядеть реальным расходом провайдера; смета денег дана формулой при заданном тарифе |
| `DECISION 2026-12-19`: подвыборка — 4 коммита на страту из `direct_agent` волны 1, 6 страт = 24 коммита, seed 20261219 | Малая калибровочная подвыборка покрывает новые/устранённые/задетые/циклические/контрольные случаи; seed совпадает с #006/#012 |

## Ограничения и открытые вопросы

- Калибровка не выполнена: `human_label` пуст; совпадение с ручной разметкой не измерено, числа калибровки появятся только после заполнения листа человеком.
- Провайдер, модель, тариф и допустимость отправки публичного кода не выбраны; `owner_confirmation=null`, платные вызовы не выполнялись. Реальный клиент провайдера в этой задаче не реализован: `build_client` отказывает в режиме `live`; до включения нужно решение владельца и отдельный адаптер.
- Ответы фейкового клиента детерминированы и не являются семантической оценкой; отчёт не выдаёт их за разметку.
- Контекст ограничен собственными файлами/историей/сигналами и лимитом символов; точный токенный расход зависит от токенизатора выбранной модели.
- Фильтр секретов — шаблоны и имена файлов; нестандартные секреты вне шаблонов не гарантированно распознаются. Файлы секретоподобных имён исключаются целиком.
- В подвыборке только роль `direct_agent` (как и в каноническом экспорте волны 1); `inferred_agent` и `human_proxy` не смешиваются и потребуют отдельного манифеста при необходимости.
- Ручная разметка #005 и пары #008 тоже ждут человека; #002 не заменяет их.
