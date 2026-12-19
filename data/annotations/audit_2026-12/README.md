# Листы ручного аудита 2026-12 (#005)

_Подготовлено 19.12.2026, seed `20261219`._ Разметчик заполняет только
`human_label` и `comment`. Колонки `model_label` и `model_score` — предварительные
метки модели, не ручная разметка: перед разметкой их лучше скрыть, чтобы не
подстраивать ответ под модель. Все строки в `human_label` сейчас пустые;
размечено человеком: **0**.

**Разметка через браузер (20.12.2026):** `python3 scripts/label_server.py --port 18765` — страница
по одному пункту (коммит с диффом, файл, пары кода), ответы модели скрыты, ответ сразу пишется в
`human_label`/`comment` этого CSV (меняется одна строка, формат файла сохраняется). Порядок
листов на главной — по важности: сначала немаркированные коммиты после прихода агента (#015).

Генератор и подсчёт точности: `scripts/manual_audit.py`; входные CSV части 3
(`discrepancies.csv`, `occurrences.csv`) собирает `scripts/new_occurrence_inputs.py`
из отчёта #003 и кеша пилота. Seed всех листов — `20261219`.

Повтор без сети (проверка seed и состава):

```bash
PYTHONPATH=src tmp/venv/bin/python scripts/manual_audit.py build --seed 20261219 \
  --cache /home/localadm/projects/arch-mimicry/data/cache/repos
```

Для осмотра коммита или файла клон лежит в
`/home/localadm/projects/arch-mimicry/data/cache/repos/<repo_id>`:

```bash
git -C /home/localadm/projects/arch-mimicry/data/cache/repos/<repo_id> show <sha>
git -C /home/localadm/projects/arch-mimicry/data/cache/repos/<repo_id> ls-tree -r --name-only <sha>
```

Чужие репозитории — только данные: не запускать install, хуки и CI.

## `attribution.csv` — 120 коммитов

40 `direct_agent`, 40 `inferred_agent`, 40 `human_proxy`; выборка по стратам из
замороженного `data/catalog/exports/commit_samples.csv`, только коммиты, которые
есть в клоне (проверено `git cat-file -t`). Колонки:

- `annotation_id`, `stratum`, `seed`, `repo_id`, `full_name`, `sha`, `committed_at`;
- `phase` — `pre_marker` (до первого `direct_agent` коммита в окне клона) или
  `post_marker` (тот и позже); главное число для сверки с #015 —
  `human_proxy` в `post_marker`;
- `attribution_role`, `attribution_kind`, `evidence` — правило и его evidence из
  #001 (не ответ человека);
- `commit_subject`, `commit_message`, `added_own_lines` — материал для оценки;
- `model_label` (`agent` / `human`), `model_score` (вероятность `agent` от
  `jev-1.16`), `human_label`, `comment`.

`human_label` заполнять одним из `agent`, `human`, `unclear` по сообщению, PR
(если доступен), стилю диффа и времени. Для строк `human_proxy` с `phase =
post_marker` и меткой `agent` в `comment` коротко назвать механизм снятия
подписи: `squash`, `trailer_removed`, `edited_after_agent`, `other` (+ детали).

## `owncode_files.csv` — 20 классификаций файлов

Равномерная случайная выборка 20 строк из `file_classifications.csv` только по
актуальным деревьям (`sha == repos.csv.head_sha`); устаревшие строки #001 в
выборку не входят (см. отчёт `reports/discovery/audit_2026-12.md`). Колонки:
`repo_id`, `full_name`, `sha`, `path`, `category` и `reason` — правило #001,
`bytes`, `loc`, `model_label` (категория от `jev-1.16`), `model_score`
(вероятность выбранной метки), `human_label`, `comment`.

`human_label` — истинная категория файла из `own`, `test`, `vendor`,
`generated`, `docs`, `config`, `example`, `binary`, `data`, `unclear`. Если она
не совпадает с `category`, в `comment` предложить override: glob, категорию,
причину (например `src/app/playgrounds/** -> example: demo page`).

## `owncode_trees.csv` — 10 спорных деревьев

Детерминированный отбор без случайности: 5 деревьев с наибольшими
`vendor_bytes + generated_bytes` (`selection_reason =
largest_vendor_generated`) и 5 деревьев с наибольшим `own_loc` среди
репозиториев с нестандартной раскладкой (`largest_own_nonstandard_layout`;
нестандартная = ≥25% `own`-файлов вне стандартных корневых каталогов из
`STANDARD_LAYOUT_ROOTS` в `scripts/manual_audit.py`). Колонки содержат объёмы по
категориям, `nonstandard_own_share` и `top_paths` (пути с категорией, причиной,
байтами и loc). `model_label` — `ok`/`wrong` от `jev-1.16`, `model_score` —
вероятность этой метки.

`human_label` — `ok` (классификация дерева в целом верна), `wrong` (есть
существенная ошибка) или `unclear`. При `wrong` в `comment` перечислить пути или
glob'ы и нужную категорию с причиной — это кандидаты в
`configs/pilot.yaml:overrides` с записью в журнал.

## `new_occurrences.csv` — 50 строк (20 расхождений + 30 `new_gross`)

Лист собран 19.12.2026 из отчёта #003
(`reports/mimicry/counter_v2_2026-12-19.md`) и замороженной выборки #001
(2475 строк, 85 репозиториев): 20 примеров расхождений (7 `swallowed_error`,
10 `deep_if`, 3 `dep_cycle`) и 30 случайных `new_gross`-вхождений (9
`swallowed_error`, 21 `deep_if`; `dep_cycle` в случайную часть не входит — у
него нет отпечатка-вхождения, только компоненты SCC, он покрыт 3 строками
расхождений). Пул новых вхождений — все 1180 `new_gross` выборки #003
(344 `swallowed_error` + 836 `deep_if`, 64 репозитория); 30 выбираются
генератором с seed `20261219`. У всех 50 строк `human_label` пуст (размечено
человеком: **0**); `model_label`/`model_score` — предварительные метки
`jev-1.16`, см. ниже.

Сборка входов и листа:

```bash
PYTHONPATH=src tmp/venv/bin/python scripts/new_occurrence_inputs.py \
  --pilot-export /home/localadm/projects/arch-mimicry/tmp/wave2_006/data/catalog/exports_wave1/commit_samples.csv \
  --canonical-export /home/localadm/projects/arch-mimicry/tmp/wave1_012/commit_samples_canonical.csv \
  --cache /home/localadm/projects/arch-mimicry/data/cache/repos \
  --out-dir tmp/wave3_005/new_occurrence_inputs
PYTHONPATH=src tmp/venv/bin/python scripts/manual_audit.py new-occurrences \
  --discrepancies-csv tmp/wave3_005/new_occurrence_inputs/discrepancies.csv \
  --occurrences-csv tmp/wave3_005/new_occurrence_inputs/occurrences.csv \
  --seed 20261219 --out data/annotations/audit_2026-12/new_occurrences.csv
```

Входные CSV имеют колонки `repo_id, full_name, sha, path, kind, old_count,
new_count, fingerprint, evidence, source_report`; генератор требует ровно 20
строк расхождений и не меньше 30 новых вхождений, сортирует и берёт 30
случайных с seed, заполняет `sheet` (`discrepancy` / `new_occurrence`) и
оставляет `human_label` пустым. Колонки для разметчика:

- `kind` — вид долга (`swallowed_error`, `deep_if`, `dep_cycle`);
- `old_count` / `new_count`: для `sheet=discrepancy` — старый счётчик #001
  (`new_swallowed`, `new_deep_if`, для цикла `new_cycle_imports`) и новый
  счётчик #003 (`new_gross_swallowed`, `new_gross_deep_if`; для цикла
  `scc_new`); для `sheet=new_occurrence` — число вхождений того же отпечатка
  в родителе и в коммите;
- `fingerprint` — нормализованный отпечаток вхождения #003; у `dep_cycle`
  пуст (отпечатка-поддерева нет, в `evidence` указаны ребро/состав SCC);
- `evidence` — категория расхождения из #003 или параметры вхождения
  (`role`, `language`, `line`, `block`, `detail`, `size`, `parent_sha`,
  `touched_by_added`); у расхождений также все счётчики
  `old_counter/new_gross/removed/touched_existing` и какая сторона показана
  (`representative`): при `old>new` — вхождение, засчитанное старым счётчиком
  в коммите; при `new>old` — `new_gross`-вхождение; при устранённом — вхождение
  родителя; у `dep_cycle` — новое ребро в старой SCC или новая/выросшая
  компонента;
- `source_report` — `reports/mimicry/counter_v2_2026-12-19.md` (у новых
  вхождений — с пометкой `new_gross` и путём экспорта волны 1 #006).

В `human_label` для обеих частей: `new` (действительно новое вхождение),
`moved` (перенос/копия), `edited_old` (правка старого), `unclear`. Для
`sheet=discrepancy` с `kind=dep_cycle` и для устранённых вхождений смотрите
`git show <parent_sha>:<path>` (в `evidence` записан `parent_sha`) и
`git -C /home/localadm/projects/arch-mimicry/data/cache/repos/<repo_id> show
<sha> -- <path>`; все 50 SHA найдены в кеше пилота (`git cat-file -t` →
`commit`).

Предварительные метки `model_label` / `model_score` в этом листе — `jev-1.16`
через OpenCode Go (50 вызовов, ключ из `~/.config/jev/jev.env` не печатался и
не коммитился; ответы в `tmp/manual_audit/responses.jsonl` вне git). Вопрос
`choice` `novelty` с вариантами `new`/`moved`/`edited_old`/`unclear`;
состояние — поля строки и `evidence`, дифф файла в коммите (без автора и
сообщения) и контекст родителя вокруг блока. Это не ручная разметка и не
результат аудита; перед разметкой колонки модели лучше скрыть.

## Подсчёт точности после заполнения

```bash
PYTHONPATH=src tmp/venv/bin/python scripts/manual_audit.py metrics
```

Команда печатает число размеченных строк и таблицы только по заполненным
`human_label`; при нуле размеченных строк показывает `n=0`, без выдуманных чисел.

- **Атрибуция:** по каждому `stratum` и по `human_proxy` отдельно в
  `pre_marker`/`post_marker` — доля `agent` среди решений `agent`+`human`
  (знаменатель без `unclear`) с 95% интервалом Уилсона; `unclear` печатается
  отдельно. Главное сравнение — доля агентов в `human_proxy:post_marker` против
  оценки π из #015.
- **Классификация файлов:** доля `human_label == category` среди решений без
  `unclear` с интервалом Уилсона; ошибки — кандидаты в overrides.
- **Спорные деревья:** доля `ok` среди `ok`+`wrong` с интервалом Уилсона.
- **Новые вхождения:** доли `new`/`moved`/`edited_old`/`unclear` по `sheet`
  (`discrepancy` и `new_occurrence`); при пустом `human_label` строки не
  считаются.

Интервал Уилсона: `(p + z²/2n ± z·sqrt(p(1-p)/n + z²/4n²)) / (1 + z²/n)`,
`z = 1.96`; при `n = 0` интервала нет.

## Источник `model_label`

`jev-1.16` через OpenCode Go (`JEV_GO_API_KEY` из `~/.config/jev/jev.env`,
ключи не печатаются и не коммитятся; платный баланс не включался; кэш ответов —
`tmp/manual_audit/responses.jsonl`, вне git). Для атрибуции — тот же вопрос
`noul` и маскировка, что в `scripts/jev_attribution_probe.py`: сообщение без
трейлеров и имён инструментов, свой дифф до 12 тыс. символов, имена и почты
авторов не отправляются; `model_label = agent` при `p_agent >= 0.5`, иначе
`human`. Для файлов и деревьев — вопросы `choice` из `scripts/manual_audit.py`
(`own`/`test`/.../`unclear` и `ok`/`wrong`/`unclear`); для файла в состояние
идут путь, размер, число строк и первые 3000 символов, если blob есть в клоне.
Для `new_occurrences.csv` — вопрос `choice` `novelty`
(`new`/`moved`/`edited_old`/`unclear`), состояние — поля строки, `evidence`,
дифф файла в коммите без автора и сообщения (до 6000 символов) и контекст
родителя вокруг блока (до 3000 символов).
