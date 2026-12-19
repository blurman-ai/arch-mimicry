# Листы ручного аудита 2026-12 (#005)

_Подготовлено 19.12.2026, seed `20261219`._ Разметчик заполняет только
`human_label` и `comment`. Колонки `model_label` и `model_score` — предварительные
метки модели, не ручная разметка: перед разметкой их лучше скрыть, чтобы не
подстраивать ответ под модель. Все строки в `human_label` сейчас пустые;
размечено человеком: **0**.

Генератор и подсчёт точности: `scripts/manual_audit.py`.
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

## `new_occurrences.csv` — шаблон, ждёт #003

Сейчас файл содержит только заголовок (0 строк): 20 примеров расхождений и
30 случайных новых вхождений должны прийти из отчёта и экспорта #003
(`reports/mimicry/counter_v2_*.md`). Когда они появятся, лист собирается:

```bash
PYTHONPATH=src tmp/venv/bin/python scripts/manual_audit.py new-occurrences \
  --discrepancies-csv <CSV: 20 примеров расхождений из #003> \
  --occurrences-csv <CSV: new_gross-вхождения из #003> \
  --seed 20261219 --out data/annotations/audit_2026-12/new_occurrences.csv
```

Входные CSV должны иметь колонки `repo_id, full_name, sha, path, kind` и могут
иметь `old_count, new_count, fingerprint, evidence`. Скрипт требует ровно 20
строк расхождений и не меньше 30 новых вхождений, сортирует и берёт 30 случайных
с seed, заполняет `sheet` (`discrepancy` / `new_occurrence`), `source_report` и
оставляет `human_label` пустым. В `human_label` для обеих частей: `new`
(действительно новое вхождение), `moved` (перенос), `edited_old` (правка
старого), `unclear`.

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
- **Новые вхождения:** если строки появятся, печатаются доли
  `new`/`moved`/`edited_old`/`unclear` по `sheet`.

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
