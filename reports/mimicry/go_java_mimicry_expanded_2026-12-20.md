**Противоречие постановки и данных.** Принято 100 репозиториев (50 Go, 50 Java), но строки `direct_agent` в выборке есть только у 90 из них (45 Go, 45 Java); у 10 принятых репозиториев (5 Go, 5 Java) строк `direct_agent` в выборке нет (в скрининге direct-коммиты есть: от 5 до 30). В каноническом экспорте строк `direct_agent`: 1041 в 90 репозиториях; после исключения 50 строк с `touched_loc=0` в модели 991 строк в 89 репозиториях. Ещё 1 репозиторий с direct_agent-строками (`omaraldulimay/harbor-desk`, 2 строк) целиком выпадает из модели: все строки с `touched_loc=0`. У Go `dep_cycle` не строится (#020); у Java `dep_cycle` в `direct_agent` имеет 5 новых SCC в 5 репозиториях (`density_dep_cycle>0` у 44 строк модели) — sparse. `swallowed_error` не sparse (677 событий / 53 репоз. в модели; Go 570/31, Java 107/22), `deep_if` не sparse (417/53; Go 267/33, Java 150/20). Видовые оценки считаются в двухвидовой модели (`swallowed_error`, `deep_if`) и помечаются описательными; `dep_cycle` как исход sparse.

# Поиск мимикрии на расширенной выборке новых Go/Java репозиториев — 2026-12-20 (#024)

## Коротко

- Общая часть внутри репозитория (FE, `direct_agent`, `touched_loc>0`): все — RR 3.66 [1.82; 7.96] (рост; n=991, репозиториев 89, событий 1099); Go — RR 7.79 [3.53; 21.79] (рост; n=537, репозиториев 45, событий 837); Java — RR 0.76 [0.31; 1.93] (не различается; n=454, репозиториев 44, событий 262).
- Без правок на месте: все — RR 1.55 [1.06; 2.36] (рост; n=991, репозиториев 89, событий 686); Go — RR 2.43 [1.65; 4.33] (рост; n=537, репозиториев 45, событий 446); Java — RR 0.55 [0.17; 1.60] (не различается; n=454, репозиториев 44, событий 240).
- `swallowed_error` (двухвидовая модель, описательно): all — RR 3.37 [1.76; 5.39], p=0.000, p Holm=0.000, вердикт рост (eligible=True); событий 677, репоз. 89, эффективных 53, неудач 0; go — RR 4.83 [2.51; 9.62], p=0.000, p Holm=0.000, вердикт — (клетки sparse: `dep_cycle`); событий 570, репоз. 45, эффективных 31, неудач 0; java — RR 0.56 [0.18; 3.66], p=0.212, p Holm=0.636, вердикт не различается (eligible=True); событий 107, репоз. 44, эффективных 22, неудач 0.
  Без правок на месте: all — RR 1.14 [0.71; 2.08], p=0.273, p Holm=0.819, вердикт — (клетки sparse: `dep_cycle`); событий 306, репоз. 89, эффективных 46, неудач 0; go — RR 1.37 [0.85; 3.14], p=0.089, p Holm=0.267, вердикт — (клетки sparse: `dep_cycle`); событий 217, репоз. 45, эффективных 25, неудач 0; java — RR 0.43 [0.09; 2.03], p=0.105, p Holm=0.315, вердикт — (клетки sparse: `dep_cycle`); событий 89, репоз. 44, эффективных 21, неудач 0.
- `deep_if` (двухвидовая модель, описательно): all — RR 1.29 [0.90; 1.86], p=0.084, p Holm=0.252, вердикт — (клетки sparse: `dep_cycle`); событий 417, репоз. 89, эффективных 53, неудач 0; go — RR 1.49 [1.08; 2.24], p=0.007, p Holm=0.021, вердикт — (клетки sparse: `dep_cycle`); событий 267, репоз. 45, эффективных 33, неудач 0; java — RR 0.51 [0.02; 1.76], p=0.180, p Holm=0.540, вердикт — (клетки sparse: `dep_cycle`); событий 150, репоз. 44, эффективных 20, неудач 0.
  Без правок на месте: all — RR 1.06 [0.71; 1.55], p=0.388, p Holm=1.000, вердикт — (клетки sparse: `dep_cycle`); событий 375, репоз. 89, эффективных 53, неудач 0; go — RR 1.21 [0.83; 1.89], p=0.150, p Holm=0.450, вердикт — (клетки sparse: `dep_cycle`); событий 229, репоз. 45, эффективных 33, неудач 0; java — RR 0.47 [0.02; 1.69], p=0.148, p Holm=0.444, вердикт — (клетки sparse: `dep_cycle`); событий 146, репоз. 44, эффективных 20, неудач 0.
- `dep_cycle`: Go не строится (#020); у Java 5 событий / 5 репоз. в модели (sparse <20 событий / <10 репозиториев); модель не оценивается.
- Плацебо общей части (проходит: медиана в [0.90; 1.10] и наблюдённая оценка вне центрального 95 % интервала перестановок): основная all — да (медиана 0.98 [0.63; 1.54]); основная go — да (медиана 0.98 [0.54; 1.81]); основная java — нет (медиана 1.00 [0.44; 2.16]); без правок all — да (медиана 1.00 [0.68; 1.44]); без правок go — да (медиана 0.98 [0.60; 1.67]); без правок java — нет (медиана 1.01 [0.41; 2.34]).
- Ответ: на расширенной выборке новых Go/Java репозиториев внутрирепозиторная FE-ассоциация по общей части: все: 3.66 [1.82; 7.96] (рост), без правок 1.55 [1.06; 2.36] (рост); Go: 7.79 [3.53; 21.79] (рост), без правок 2.43 [1.65; 4.33] (рост); Java: 0.76 [0.31; 1.93] (не различается), без правок 0.55 [0.17; 1.60] (не различается). Плацебо общей части: основная/all: да; основная/go: да; основная/java: нет; без правок/all: да; без правок/go: да; без правок/java: нет. У Java связь между репозиториями по Мундлаку положительная (RR_между 3.69 [1.95; 7.07], рост), но внутри репозитория RR_внутри 1.20 [0.46; 2.35] (не различается). По видам: `swallowed_error` (объединённый срез) — RR 3.37 [1.76; 5.39], p Holm 0.000, вердикт рост, плацебо да; без правок — RR 1.14 [0.71; 2.08], p Holm 0.819, вердикт не присваивается (клетки sparse: `dep_cycle`), плацебо нет; Go — RR 4.83 [2.51; 9.62], p Holm 0.000, вердикт не присваивается (клетки sparse: `dep_cycle`), плацебо да; Java — RR 0.56 [0.18; 3.66], p Holm 0.636, вердикт не различается, плацебо нет. `deep_if` — RR 1.29 [0.90; 1.86], p Holm 0.252, вердикт не присваивается (клетки sparse: `dep_cycle`), плацебо нет; без правок — RR 1.06 [0.71; 1.55], p Holm 1.000, вердикт не присваивается (клетки sparse: `dep_cycle`), плацебо нет. `dep_cycle` остаётся sparse (5 событий / 5 репоз. Java, у Go не строится). Вердикт `swallowed_error` в объединённом срезе формальный: двухвидовая модель сравнивает диагональ только с `deep_if`, а клетка `dep_cycle→swallowed_error` (43 событий / 5 репоз.) проходит порог клетки, но `dep_cycle` как исход остаётся sparse. Выборка неслучайная (89 репозиториев / 991 строк модели), вердикты — по формальному правилу #018; подтверждающим вывод не является.

## Входные данные, скрининг и канонический экспорт

- Конфиг `configs/go_java_expanded_2026-12-20.yaml`: квоты `go: 50`, `java: 50`, `target_repos: 100`, `min_cell_repos: 1`; discovery не запускался, новых GitHub API запросов нет; `tmp/wave4_021` скопирован в `tmp/wave5_024` и изменялся только в копии.
- Скрининг: в #021 обработано 40 (принято 21, отклонено 15, `clone_failed` 4); в #024 — вызовов `screen`: 252 в 12 запусках (248 новых уникальных репозиториев + 4 повторных попыток `clone_failed`), прошли 79, отклонены 168, новых `clone_failed` 1. Всего в копии: уникальных попыток 288 (Go 98, Java 190), прошли 100 (50 Go, 50 Java), отклонены 183 (Go 46, Java 137), осталось `clone_failed` кандидатов 5 (из них с attempts≥2: 4; backoff). Причины отклонений: go insufficient_agent_commits 45, low_own_loc 1, java insufficient_agent_commits 136, not_application 1.
  Клоны с ошибкой: `Dan1el71/billforge` (`attempts` 1: fatal: error processing shallow info: 4); `jabrena/setup-cli` (`attempts` 2: fatal: error processing shallow info: 4); `captain-corgi/vcd-go-sepay-example` (`attempts` 2: fatal: error processing shallow info: 4); `captain-corgi/vcd-simple-blog` (`attempts` 2: fatal: error processing shallow info: 4); `jabrena/churrera-cli` (`attempts` 2: fatal: error processing shallow info: 4).
- Отбор: `select` выбрал 100 репозиториев (Go 50, Java 50; отклонено отбором 0), дыры квот: нет; клетки `min_cell_repos=1`: `deep_if` present 82 / absent 18, `dep_cycle` present 18 / absent 82, `swallowed_error` present 85 / absent 15; `base accepted` из #021 сохранились: 21/21.
- Диск и API: `tmp/wave4_021` 0.296 GiB → `tmp/wave5_024` 1.332 GiB (+1.036 GiB); общий бюджет 11.960 / 20.000 GiB. Новых GitHub API запросов: 0 (в копии БД 14 старых записей #021); платных вызовов и LLM нет; клоны blobless/sparse.
- Канонический экспорт: `data/mimicry/go_java_expanded_2026-12-20_commit_samples_canonical.csv`, sha256 до/после `4c8371a178f5ab9caa5138f51242613b8e9a515ba281ce5777f963bb2ec05544` / `4c8371a178f5ab9caa5138f51242613b8e9a515ba281ce5777f963bb2ec05544`. Строк: 1041 (`direct_agent`), репозиториев: 90; исключено `touched_loc=0`: 50; в модели: 991 строк в 89 репозиториях. Языки: Go 555 / 45 (537 / 45 в модели), Java 486 / 45 (454 / 44 в модели).
- Счётчики `edited_in_place`: `data/mimicry/go_java_expanded_2026-12-20_edited_in_place.csv`, sha256 `71078188f83368710d7035cb3b2cbdfadf051e9922a0fc90aefa1251c0b6d642`. Правило #018 (ближайший прецедент #008 в том же файле + diff-сопоставление строк) применимо и к Go/Java: извлечённые `new_gross` совпали с каноническим экспортом по всем строкам (`new_occurrences` swallowed 696, deep_if 422); `dep_cycle` разбором по строкам не покрыт и в чувствительности не меняется.
- Сверка с экспортом #024 `/home/localadm/projects/arch-mimicry/tmp/wave5_024/exports/commit_samples.csv` (sha256 `0254edf334f85e418cc40c4053f4c534e0ff090545ea58dd13a0651014d867bf`, direct_agent строк 1041): отсутствующих строк 0, расхождений исходов 0, расхождений флагов 0; сверка пройдена.
- Сверка с экспортом #021 `/home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/commit_samples.csv` (sha256 `532e01c35f70ae79460ccd0e6578241291c43ffe1ecc26dbb69613e552fec64b`, direct_agent строк 184 в репозиториях с direct-строками): в каноническом экспорте для тех же репозиториев 184 строк, отсутствующих в источнике 0, отсутствующих в каноническом экспорте 0, расхождений исходов 0, расхождений флагов 0; сверка пройдена.
- Детерминизм: повторная сборка `/home/localadm/projects/arch-mimicry/tmp/wave5_024/repeat_commit_samples_canonical.csv` дала sha256 `4c8371a178f5ab9caa5138f51242613b8e9a515ba281ce5777f963bb2ec05544`, совпадает с каноническим экспортом: да.
- Канонический экспорт повторяет определения #004/#018: offset `log(added_own_lines)`, ковариаты `log(files_touched)` и `log(touched_loc)`, дозы `log1p` плотностей (`density_*`, `flag_*`, кольца `density_func/file/dir/repo_*`, `density_invisible_*`), исходы `new_gross_*`, `removed_*`, `touched_existing_*`, `scc_new`; у Go `dep_cycle` структурно 0, у Java циклы пакетов считаются как в #020 (см. проверку парсера ниже).

### Проверка парсера и `owncode` на 100 принятых репозиториях

Проверено 100 из 100 принятых репозиториев; сверка с `screen_bundle` (копия #021 + скрининг #024): совпало 97/100 (расхождений 3); ошибок: 0; пропавших blob-ов: 0.

| Язык | Репоз. | Своих файлов | Своих строк | parse_errors | syntactic_errors | swallowed | deep_if | циклы | внешние импорты | совпало с bundle |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| go | 50 | 17721 | 4349548 | 0 | 39 | 6782 | 14410 | 0 | 0 | 50/50 |
| java | 50 | 25166 | 2718269 | 0 | 144 | 1743 | 3291 | 120 | 151821 | 47/50 |

Расхождения `screen_bundle` и проверки: `zeng-alt/TenantFusion` (java; external_imports: проверка 7637 против bundle 7632, own_files: проверка 1416 против bundle 1417); `OtterMind/Nubase` (java; own_files: проверка 526 против bundle 527); `aconeshana/claude-code-java` (java; own_files: проверка 1873 против bundle 1874).
Причина — разное поведение на файлах с NUL-байтом в первых 4096 байтах: `screening._read_text` возвращает `None`, и файл классифицируется по пути как `own` с 0 строк, а проверка читает blob через git и `classify_file` относит его к `binary/nul_byte`. В полях расхождений `own_loc` совпадает (`own_files` отличается на 1), поэтому на плотности канонического экспорта это не влияет; у репозиториев с расхождением `external_imports` отсутствующий в `ModuleIndex` проверки путь больше не резолвит импорты в него.

### Выборка и счётчики

| Язык | Строк direct | Репоз. | Строк в модели | Репоз. в модели | `touched_loc=0` | Своих строк |
|---|---:|---:|---:|---:|---:|---:|
| go | 555 | 45 | 537 | 45 | 18 | 168073 |
| java | 486 | 45 | 454 | 44 | 32 | 222939 |
| all | 1041 | 90 | 991 | 89 | 50 | 391012 |

| Язык | `new_gross` swallowed | `new_gross` deep_if | `scc_new` | `removed` swallowed | `removed` deep_if | `touched_existing` swallowed | `touched_existing` deep_if |
|---|---:|---:|---:|---:|---:|---:|---:|
| go | 588 / 31 репоз. | 271 / 33 репоз. | 0 / 0 репоз. | 437 / 28 репоз. | 208 / 24 репоз. | 401 / 29 репоз. | 165 / 21 репоз. |
| java | 108 / 23 репоз. | 151 / 20 репоз. | 5 / 5 репоз. | 83 / 12 репоз. | 50 / 9 репоз. | 93 / 12 репоз. | 65 / 10 репоз. |
| all | 696 / 54 репоз. | 422 / 53 репоз. | 5 / 5 репоз. | 520 / 40 репоз. | 258 / 33 репоз. | 494 / 41 репоз. | 230 / 31 репоз. |

Принятые репозитории без строк `direct_agent` в выборке (10): `AimTune/tenarium` (go, vibe_small, 6 direct-коммитов в скрининге); `Chat2AnyLLM/code-agent-manager` (go, ai_native, 30 direct-коммитов в скрининге); `MLG-SERBUR/matrix-robobot` (java, ai_native, 18 direct-коммитов в скрининге); `ratek-20/factorial-mcp-server` (java, ai_native, 12 direct-коммитов в скрининге); `IntelIP/ProfitCtl` (go, vibe_small, 5 direct-коммитов в скрининге); `johnny4young/janusly` (go, vibe_small, 22 direct-коммитов в скрининге); `massimobonanni/GitHubCopilot-Demos` (java, ai_native, 7 direct-коммитов в скрининге); `bmoczulski/yocache` (go, vibe_small, 7 direct-коммитов в скрининге); `Davico84/DentDesk` (java, vibe_small, 24 direct-коммитов в скрининге); `eerenyilmazz/saas-platform` (java, vibe_small, 7 direct-коммитов в скрининге).

### Описательно: все 2809 строк экспорта #024 по ролям (без плотностей и моделей)

| Язык | Роль | Строк | Репоз. | Своих строк | new_gross swallowed | new_gross deep_if | scc_new |
|---|---|---:|---:|---:|---:|---:|---:|
| go | direct_agent | 555 | 45 | 168073 | 588 | 271 | 0 |
| go | inferred_agent | 270 | 39 | 95314 | 349 | 250 | 0 |
| go | human_proxy | 690 | 45 | 152318 | 490 | 432 | 0 |
| java | direct_agent | 486 | 45 | 222939 | 108 | 151 | 5 |
| java | inferred_agent | 267 | 33 | 163507 | 47 | 171 | 14 |
| java | human_proxy | 541 | 43 | 177495 | 95 | 186 | 14 |

Эти строки не входят в канонический экспорт и модели #018: основной срез — только `direct_agent`; `inferred_agent` и `human_proxy` не смешиваются с ним.

### Правки на месте (`edited_in_place`)

| Все строки | Вид | Новых вхождений | `edited_in_place` | Доля | Репозиториев |
|---|---|---:|---:|---:|---:|
| go | `swallowed_error` | 588 | 353 | 60.0% | 28 |
| go | `deep_if` | 271 | 38 | 14.0% | 12 |
| java | `swallowed_error` | 108 | 18 | 16.7% | 6 |
| java | `deep_if` | 151 | 4 | 2.6% | 2 |
| all | `swallowed_error` | 696 | 371 | 53.3% | 34 |
| all | `deep_if` | 422 | 42 | 10.0% | 14 |

| Строки модели | Вид | Новых вхождений | `edited_in_place` | Доля | Репозиториев |
|---|---|---:|---:|---:|---:|
| go | `swallowed_error` | 570 | 353 | 61.9% | 28 |
| go | `deep_if` | 267 | 38 | 14.2% | 12 |
| java | `swallowed_error` | 107 | 18 | 16.8% | 6 |
| java | `deep_if` | 150 | 4 | 2.7% | 2 |
| all | `swallowed_error` | 677 | 371 | 54.8% | 34 |
| all | `deep_if` | 417 | 42 | 10.1% | 14 |

Доля `edited_in_place` в модели: go `swallowed_error` 353/570 = 61.9% (28 репоз.); go `deep_if` 38/267 = 14.2% (12 репоз.); java `swallowed_error` 18/107 = 16.8% (6 репоз.); java `deep_if` 4/150 = 2.7% (2 репоз.); all `swallowed_error` 371/677 = 54.8% (34 репоз.); all `deep_if` 42/417 = 10.1% (14 репоз.). Правило механическое, ручной разметки для Go/Java нет; `dep_cycle` не покрыт.

### Sparse-клетки и исходы (основная модель)

| Язык | Исход A | Событий | Репоз. | Sparse исход | Клетка B→A: событий / репоз. | Sparse клетки |
|---|---|---:|---:|---|---|---|
| go | `swallowed_error` | 570 | 31 | нет | `swallowed_error` 562 / 31; `deep_if` 483 / 28; `dep_cycle` 0 / 0 | `dep_cycle` |
| go | `deep_if` | 267 | 33 | нет | `swallowed_error` 159 / 28; `deep_if` 214 / 32; `dep_cycle` 0 / 0 | `dep_cycle` |
| go | `dep_cycle` | 0 | 0 | да | `swallowed_error` 0 / 0; `deep_if` 0 / 0; `dep_cycle` 0 / 0 | `swallowed_error`, `deep_if`, `dep_cycle` |
| java | `swallowed_error` | 107 | 22 | нет | `swallowed_error` 65 / 12; `deep_if` 62 / 9; `dep_cycle` 43 / 5 | нет |
| java | `deep_if` | 150 | 20 | нет | `swallowed_error` 83 / 10; `deep_if` 89 / 13; `dep_cycle` 60 / 4 | `dep_cycle` |
| java | `dep_cycle` | 5 | 5 | да | `swallowed_error` 2 / 2; `deep_if` 2 / 2; `dep_cycle` 2 / 2 | `swallowed_error`, `deep_if`, `dep_cycle` |
| all | `swallowed_error` | 677 | 53 | нет | `swallowed_error` 627 / 43; `deep_if` 545 / 37; `dep_cycle` 43 / 5 | нет |
| all | `deep_if` | 417 | 53 | нет | `swallowed_error` 242 / 38; `deep_if` 303 / 45; `dep_cycle` 60 / 4 | `dep_cycle` |
| all | `dep_cycle` | 5 | 5 | да | `swallowed_error` 2 / 2; `deep_if` 2 / 2; `dep_cycle` 2 / 2 | `swallowed_error`, `deep_if`, `dep_cycle` |

## Оценки

Модели: условная пуассоновская FE внутри репозитория (#018; условие по сумме событий репозитория), offset и ковариаты как выше, доза `log1p`; проверка Мундлака — NB2 GEE #004 с отклонением и средней репозитория; бутстреп по репозиториям B=1000, seed=20261219; плацебо — перестановка контекста внутри репозитория, B=1000, seed=20261220. Квартили `D` — внутри среза: Q1(D) go 0.000, java 0.000, all 0.000; Q3(D) go 2.017, java 1.171, all 1.649.

### Общая часть: FE и плацебо

| Срез | Язык | n | Репоз. | Эффективных репоз. | Событий | Q1(D) | Q3(D) | Q3−Q1 | β_D | RR [95% ДИ] | Вердикт | Неудач бутстрепа | Плацебо: медиана [95% интервал], проходит |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|---|
| основная | go | 537 | 45 | 38 | 837 | 0.000 | 2.017 | 2.017 | 1.018 | 7.79 [3.53; 21.79] | рост | 0 | 0.98 [0.54; 1.81], проходит: да; неудач 0 |
| основная | java | 454 | 44 | 31 | 262 | 0.000 | 1.171 | 1.171 | -0.232 | 0.76 [0.31; 1.93] | не различается | 0 | 1.00 [0.44; 2.16], проходит: нет; неудач 0 |
| основная | all | 991 | 89 | 69 | 1099 | 0.000 | 1.649 | 1.649 | 0.787 | 3.66 [1.82; 7.96] | рост | 0 | 0.98 [0.63; 1.54], проходит: да; неудач 0 |
| без правок на месте | go | 537 | 45 | 36 | 446 | 0.000 | 2.017 | 2.017 | 0.441 | 2.43 [1.65; 4.33] | рост | 0 | 0.98 [0.60; 1.67], проходит: да; неудач 0 |
| без правок на месте | java | 454 | 44 | 31 | 240 | 0.000 | 1.171 | 1.171 | -0.504 | 0.55 [0.17; 1.60] | не различается | 0 | 1.01 [0.41; 2.34], проходит: нет; неудач 0 |
| без правок на месте | all | 991 | 89 | 67 | 686 | 0.000 | 1.649 | 1.649 | 0.264 | 1.55 [1.06; 2.36] | рост | 0 | 1.00 [0.68; 1.44], проходит: да; неудач 0 |

Недействительные ДИ общей части: нет (во всех срезах ДИ получены).

### Общая часть: проверка Мундлака

| Срез | Язык | β внутри | RR_внутри [95% ДИ] | Вердикт | β между | RR_между [95% ДИ] | Вердикт | θ | Неудач |
|---|---|---:|---|---:|---:|---|---:|---:|---:|
| основная | go | 1.061 | 8.49 [4.37; 16.21] | рост | 1.701 | 30.91 [7.27; 80.34] | рост | 1.19 | 0 |
| основная | java | 0.158 | 1.20 [0.46; 2.35] | не различается | 1.115 | 3.69 [1.95; 7.07] | рост | 0.47 | 3 |
| основная | all | 0.952 | 4.80 [2.70; 7.62] | рост | 1.664 | 15.53 [6.88; 29.61] | рост | 1.11 | 0 |
| без правок на месте | go | 0.516 | 2.83 [1.64; 5.04] | рост | 0.842 | 5.46 [2.33; 12.42] | рост | 1.09 | 0 |
| без правок на месте | java | -0.084 | 0.91 [0.26; 1.85] | не различается | 1.056 | 3.44 [1.85; 6.34] | рост | 0.42 | 3 |
| без правок на месте | all | 0.418 | 1.99 [1.27; 3.03] | рост | 1.019 | 5.36 [3.30; 9.22] | рост | 0.54 | 1 |

При доле неудачных подгонок > 2,5 % ДИ не публикуется; недействительные клетки Мундлака по общей части: нет.

### Видовая часть (двухвидовая модель `swallowed_error` + `deep_if`; `dep_cycle` не входит)

Правило #004/#018: исход sparse при <20 событиях или <10 репозиториях; клетка (контекст B, исход A) sparse при <10 событиях A у коммитов с `d_iB>0` или <5 репозиториях. `swallowed_error` как исход не sparse: 677 событий / 53 репоз. в модели (Go 570/31, Java 107/22); `deep_if`: 417/53 (Go 267/33, Java 150/20). `dep_cycle` sparse: 5 событий / 5 репоз. (Go 0/0, у Go не строится по #020; Java 5/5, `density_dep_cycle>0` у 44 строк модели) — модель для исхода `dep_cycle` не оценивается. Двухвидовая модель (контексты `swallowed_error`, `deep_if`) оценена для обоих видов; контраст Δ_A — диагональ против единственного соседа `deep_if`, а не среднего двух соседей; eligibility вердикта проверяется по трём предзаданным контекстам (#023/#004). Клетка `dep_cycle→swallowed_error` в объединённом срезе: 43 событий / 5 репоз.

| Срез | Язык | Вид A | Событий | β→A swallowed | β→A deep_if | Δ_A | RR_A [95% ДИ] | p напр. | p Holm | Вердикт | Клетки sparse | Плацебо: медиана [95% интервал], проходит |
|---|---|---|---:|---:|---:|---:|---|---:|---:|---|---|---|
| основная | go | `swallowed_error` | 570 | 2.001 | 0.427 | 1.574 | 4.83 [2.51; 9.62] | 0.000 | 0.000 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 0.97 [0.48; 1.73], проходит: да; неудач 0 |
| основная | go | `deep_if` | 267 | 0.134 | 0.532 | 0.398 | 1.49 [1.08; 2.24] | 0.007 | 0.021 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 1.01 [0.66; 1.61], проходит: нет; неудач 0 |
| основная | java | `swallowed_error` | 107 | -0.134 | 0.450 | -0.584 | 0.56 [0.18; 3.66] | 0.212 | 0.636 | не различается (eligible=True) | нет | 1.02 [0.22; 4.83], проходит: нет; неудач 0 |
| основная | java | `deep_if` | 150 | 0.176 | -0.501 | -0.677 | 0.51 [0.02; 1.76] | 0.180 | 0.540 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 1.01 [0.20; 5.03], проходит: нет; неудач 0 |
| основная | all | `swallowed_error` | 677 | 1.622 | 0.407 | 1.215 | 3.37 [1.76; 5.39] | 0.000 | 0.000 | рост (eligible=True) | нет | 1.00 [0.56; 1.75], проходит: да; неудач 0 |
| основная | all | `deep_if` | 417 | 0.131 | 0.388 | 0.257 | 1.29 [0.90; 1.86] | 0.084 | 0.252 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 1.01 [0.67; 1.54], проходит: нет; неудач 0 |
| без правок на месте | go | `swallowed_error` | 217 | 0.710 | 0.396 | 0.314 | 1.37 [0.85; 3.14] | 0.089 | 0.267 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 1.03 [0.40; 2.33], проходит: нет; неудач 0 |
| без правок на месте | go | `deep_if` | 229 | 0.230 | 0.423 | 0.192 | 1.21 [0.83; 1.89] | 0.150 | 0.450 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 1.01 [0.63; 1.63], проходит: нет; неудач 0 |
| без правок на месте | java | `swallowed_error` | 89 | -0.605 | 0.233 | -0.838 | 0.43 [0.09; 2.03] | 0.105 | 0.315 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 1.02 [0.22; 4.87], проходит: нет; неудач 0 |
| без правок на месте | java | `deep_if` | 146 | 0.089 | -0.674 | -0.763 | 0.47 [0.02; 1.69] | 0.148 | 0.444 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 0.99 [0.18; 5.03], проходит: нет; неудач 0 |
| без правок на месте | all | `swallowed_error` | 306 | 0.446 | 0.319 | 0.128 | 1.14 [0.71; 2.08] | 0.273 | 0.819 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 1.02 [0.45; 2.15], проходит: нет; неудач 0 |
| без правок на месте | all | `deep_if` | 375 | 0.204 | 0.258 | 0.054 | 1.06 [0.71; 1.55] | 0.388 | 1.000 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 1.01 [0.66; 1.52], проходит: нет; неудач 0 |

#### Мундлак по видам (двухвидовая модель, описательно)

| Срез | Язык | Вид A | beta внутри swallowed | beta внутри deep_if | Δ внутри | RR внутри [95% ДИ] | beta между swallowed | beta между deep_if | Δ между | RR между [95% ДИ] | θ | Неудач |
|---|---|---|---:|---:|---:|---|---:|---:|---:|---|---:|---:|
| основная | go | `swallowed_error` | 1.760 | 0.312 | 1.448 | 4.25 [2.92; 7.44] | 2.294 | 0.412 | 1.882 | 6.57 [2.38; 22.66] | 1.49 | 0 |
| основная | go | `deep_if` | 0.084 | 0.602 | 0.518 | 1.68 [1.15; 2.44] | 0.201 | 0.945 | 0.743 | 2.10 [1.18; 5.10] | 1.34 | 1 |
| основная | java | `swallowed_error` | -0.209 | 0.208 | -0.417 | 0.66 [0.21; 3.21] | 1.542 | 0.990 | 0.552 | 1.74 [0.59; 24.53] | 0.69 | 5 |
| основная | java | `deep_if` | 0.111 | 0.336 | 0.225 | 1.25 — | -0.413 | 1.853 | 2.266 | 9.64 — | 0.61 | 143 |
| основная | all | `swallowed_error` | 1.396 | 0.326 | 1.070 | 2.91 [1.89; 4.55] | 2.116 | 0.822 | 1.294 | 3.65 [1.64; 10.24] | 1.09 | 0 |
| основная | all | `deep_if` | 0.112 | 0.522 | 0.410 | 1.51 [0.97; 2.17] | 0.007 | 1.392 | 1.385 | 3.99 [1.67; 10.43] | 0.65 | 6 |
| без правок на месте | go | `swallowed_error` | 0.978 | 0.125 | 0.853 | 2.35 — | 1.608 | 0.320 | 1.288 | 3.63 — | 1.21 | 30 |
| без правок на месте | go | `deep_if` | 0.132 | 0.473 | 0.341 | 1.41 [0.96; 2.15] | -0.099 | 0.874 | 0.973 | 2.65 [1.41; 6.04] | 1.04 | 1 |
| без правок на месте | java | `swallowed_error` | -0.620 | 0.217 | -0.837 | 0.43 [0.12; 1.89] | 1.372 | 1.027 | 0.345 | 1.41 [0.42; 12.47] | 1.39 | 3 |
| без правок на месте | java | `deep_if` | 0.097 | 0.182 | 0.084 | 1.09 — | -0.498 | 1.709 | 2.207 | 9.09 — | 0.52 | 165 |
| без правок на месте | all | `swallowed_error` | 0.569 | 0.100 | 0.469 | 1.60 [0.95; 2.91] | 1.630 | 0.391 | 1.239 | 3.45 [1.36; 11.30] | 1.06 | 0 |
| без правок на месте | all | `deep_if` | 0.138 | 0.382 | 0.244 | 1.28 [0.85; 1.94] | -0.248 | 1.328 | 1.576 | 4.83 [1.94; 12.37] | 0.51 | 12 |
ДИ Мундлака по видам не публикуются при >2,5 % неудачных подгонок: основная/java/deep_if: неудач 143/1000; без правок на месте/go/swallowed_error: неудач 30/1000; без правок на месте/java/deep_if: неудач 165/1000.


## Независимая сверка

| Срез | Язык | Оценка | Основной RR [95% ДИ] (неудач) | Независимый RR [95% ДИ] (неудач, seed 20261220) | Точечное совпадение |
|---|---|---|---|---|---|
| основная | all | общая часть: 3.66 [1.82; 7.96] (неудач 0) | 3.66 [1.98; 8.22] (неудач 0) | да |
| основная | all | `swallowed_error` (2 вида, описательно): 3.37 [1.76; 5.39] (неудач 0) | 3.37 [1.85; 5.46] (неудач 0) | да |
| основная | all | `deep_if` (2 вида, описательно): 1.29 [0.90; 1.86] (неудач 0) | 1.29 [0.90; 1.82] (неудач 0) | да |
| основная | go | общая часть: 7.79 [3.53; 21.79] (неудач 0) | 7.79 [3.11; 22.31] (неудач 0) | да |
| основная | go | `swallowed_error` (2 вида, описательно): 4.83 [2.51; 9.62] (неудач 0) | 4.83 [2.42; 9.74] (неудач 0) | да |
| основная | go | `deep_if` (2 вида, описательно): 1.49 [1.08; 2.24] (неудач 0) | 1.49 [1.09; 2.30] (неудач 0) | да |
| основная | java | общая часть: 0.76 [0.31; 1.93] (неудач 0) | 0.76 [0.32; 2.14] (неудач 0) | да |
| основная | java | `swallowed_error` (2 вида, описательно): 0.56 [0.18; 3.66] (неудач 0) | 0.56 [0.20; 3.61] (неудач 0) | да |
| основная | java | `deep_if` (2 вида, описательно): 0.51 [0.02; 1.76] (неудач 0) | 0.51 [0.03; 2.02] (неудач 0) | да |
| без правок на месте | all | общая часть: 1.55 [1.06; 2.36] (неудач 0) | 1.55 [1.05; 2.47] (неудач 0) | да |
| без правок на месте | all | `swallowed_error` (2 вида, описательно): 1.14 [0.71; 2.08] (неудач 0) | 1.14 [0.73; 1.99] (неудач 0) | да |
| без правок на месте | all | `deep_if` (2 вида, описательно): 1.06 [0.71; 1.55] (неудач 0) | 1.06 [0.73; 1.54] (неудач 0) | да |
| без правок на месте | go | общая часть: 2.43 [1.65; 4.33] (неудач 0) | 2.43 [1.67; 4.26] (неудач 0) | да |
| без правок на месте | go | `swallowed_error` (2 вида, описательно): 1.37 [0.85; 3.14] (неудач 0) | 1.37 [0.87; 3.30] (неудач 0) | да |
| без правок на месте | go | `deep_if` (2 вида, описательно): 1.21 [0.83; 1.89] (неудач 0) | 1.21 [0.84; 1.90] (неудач 0) | да |
| без правок на месте | java | общая часть: 0.55 [0.17; 1.60] (неудач 0) | 0.55 [0.17; 1.76] (неудач 0) | да |
| без правок на месте | java | `swallowed_error` (2 вида, описательно): 0.43 [0.09; 2.03] (неудач 0) | 0.43 [0.10; 2.71] (неудач 0) | да |
| без правок на месте | java | `deep_if` (2 вида, описательно): 0.47 [0.02; 1.69] (неудач 0) | 0.47 [0.02; 2.18] (неудач 0) | да |

Точечные оценки независимой реализации (numpy, профилирование перехватов репозиториев, seed бутстрепа 20261220) совпали с основным расчётом: 18 из 18. ДИ отличаются из-за другого seed и генератора ресэмплинга.

## Ограничения

- Объём: принято 100 репозиториев (50 Go, 50 Java), но строки `direct_agent` в выборке есть у 90 из них (45 Go, 45 Java); в модели 991 строк / 89 репозиториев / 1099 событий. Go даёт 537 строк и 837 событий, Java — 454 и 262. Выборка не случайная: скрининг брал первых по `queue_priority, id` кандидатов в выбранных когортах, пока пул не дошёл до квоты; репозитории с большим `own_loc` доминируют в сумме строк. Это описательный анализ, а не подтверждающая выборка. Когорты принятых: go: ai_native 31, vibe_small 19; java: ai_native 27, vibe_small 23. В #024 вызовов `screen`: 252 (248 новых уникальных репозиториев и повторы старых `clone_failed`), прошли 79, отклонены 168.
- Видовая часть: двухвидовая модель (`swallowed_error`, `deep_if`) исключает `dep_cycle` из контекстов (у Go он не строится, у Java исход sparse), а контраст Δ_A — диагональ против единственного соседа `deep_if`; вердикты проверяются по трём предзаданным контекстам, поэтому у Go клетка `dep_cycle` пуста, у `deep_if` клетка `dep_cycle` sparse, а `swallowed_error` без правок теряет eligibility из-за sparse-клетки. `swallowed_error` как исход больше не sparse, `deep_if` — тоже. Для исхода `dep_cycle` порог #004 — ≥20 событий и ≥10 репозиториев с событиями; сейчас в Java 5 событий в 5 репозиториях при 44 репозиториях модели. При том же темпе нужно ~176 Java-репозиториев модели (≈4.0× текущего) для ≥20 событий и ~88 для ≥10 репозиториев с событиями; Go `dep_cycle` не строится, поэтому квота Go объём не даёт. Клетка `dep_cycle→deep_if` в объединённом срезе: 60 событий / 4 репоз. (порог 5 репоз.) — sparse.
- `edited_in_place` — механическое правило #018; для Go/Java ручной разметки нет. В модели оно снимает 371/677 `swallowed_error` (54.8%) и 42/417 `deep_if` (10.1%). Чувствительность без правок снижает общую часть: все с 3.66 до 1.55, Go с 7.79 до 2.43, Java с 0.76 до 0.55; `dep_cycle` правилом не покрыт и в чувствительности не меняется.
- Парсер/`owncode`: проверено 100 из 100 принятых репозиториев, ошибок 0, пропавших blob-ов 0; `parse_errors` 0 у Go 0 / Java 0, `syntactic_errors` Go 39 / Java 144. Сверка с bundle: 97/100. Расхождений с `screen_bundle`: 3 (файлы с NUL-байтом, разное поведение `screening._read_text` и `classify_file`; `own_loc` совпадает, на плотности не влияет). Это проверка извлечения, а не семантической точности видов долга; человеческой разметки для Go/Java нет.
- Сеть/API/диск: платные вызовы и LLM не использовались; сеть — только git для клонов и blobless-истории; новых GitHub API запросов 0 (в копии БД остаются 14 записей #021). `tmp/wave4_021` 0.296 GiB → `tmp/wave5_024` 1.332 GiB (+1.036 GiB); общий бюджет 11.960 / 20.000 GiB. Сырьё и промежуточные результаты — в `tmp/wave5_024/`; клоны и БД #021/#023 не изменялись.

## Команды повтора

```bash
cd /home/localadm/projects/arch-mimicry
PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python
export PYTHONPATH=src
# 0. Копия каталога #021 в tmp/wave5_024 (сырьё вне git; на чистой копии)
test ! -e /home/localadm/projects/arch-mimicry/tmp/wave5_024 && cp -a /home/localadm/projects/arch-mimicry/tmp/wave4_021 /home/localadm/projects/arch-mimicry/tmp/wave5_024
# 1. Скрининг #024 (в worktree root конфига заменялся основным клоном, как в #021);
#    те же параметры, что в analysis_runs копии:
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml screen --langs go --cohorts ai_native --limit 22 --workers 4
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml screen --langs go --cohorts vibe_small --limit 20 --workers 4
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml screen --langs java --cohorts ai_native --limit 22 --workers 4
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml screen --langs java --cohorts vibe_small --limit 20 --workers 4
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml screen --langs go --cohorts ai_native --limit 8 --workers 6
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml screen --langs go --cohorts vibe_small --limit 20 --workers 6
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml screen --langs go --cohorts vibe_small --limit 10 --workers 6
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml screen --langs java --cohorts vibe_small --limit 40 --workers 8
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml screen --langs java --cohorts ai_native --limit 40 --workers 8
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml screen --langs java --cohorts vibe_small --limit 25 --workers 8
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml screen --langs java --cohorts vibe_small --limit 20 --workers 8
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml screen --langs java --cohorts vibe_small --limit 5 --workers 5
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml select
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml sample --workers 8
$PY -m archmimicry --config configs/go_java_expanded_2026-12-20.yaml export
# 2. Канонический экспорт Go/Java direct_agent из данных #024
$PY scripts/wave1_canonical.py \
  --export /home/localadm/projects/arch-mimicry/tmp/wave5_024/exports/commit_samples.csv \
  --db /home/localadm/projects/arch-mimicry/tmp/wave5_024/catalog.sqlite \
  --cache /home/localadm/projects/arch-mimicry/tmp/wave5_024/cache/repos \
  --manifest data/discovery/go_java_expanded_2026-12-20/go_java_manifest.json \
  --repos /home/localadm/projects/arch-mimicry/tmp/wave5_024/exports/accepted_candidates.csv \
  --config configs/go_java_expanded_2026-12-20.yaml --workers 10 \
  --out data/mimicry/go_java_expanded_2026-12-20_commit_samples_canonical.csv \
  --summary /home/localadm/projects/arch-mimicry/tmp/wave5_024/canonical_build_summary.json
# 2b. Повторная сборка для детерминизма (сравнить sha256 с каноническим экспортом)
$PY scripts/wave1_canonical.py \
  --export /home/localadm/projects/arch-mimicry/tmp/wave5_024/exports/commit_samples.csv \
  --db /home/localadm/projects/arch-mimicry/tmp/wave5_024/catalog.sqlite \
  --cache /home/localadm/projects/arch-mimicry/tmp/wave5_024/cache/repos \
  --manifest data/discovery/go_java_expanded_2026-12-20/go_java_manifest.json \
  --repos /home/localadm/projects/arch-mimicry/tmp/wave5_024/exports/accepted_candidates.csv \
  --config configs/go_java_expanded_2026-12-20.yaml --workers 10 \
  --out /home/localadm/projects/arch-mimicry/tmp/wave5_024/repeat_commit_samples_canonical.csv \
  --summary /home/localadm/projects/arch-mimicry/tmp/wave5_024/repeat_canonical_build_summary.json && \
  sha256sum data/mimicry/go_java_expanded_2026-12-20_commit_samples_canonical.csv /home/localadm/projects/arch-mimicry/tmp/wave5_024/repeat_commit_samples_canonical.csv
# 3. edited_in_place по правилу #018
$PY scripts/edited_in_place.py \
  --canonical data/mimicry/go_java_expanded_2026-12-20_commit_samples_canonical.csv \
  --repos /home/localadm/projects/arch-mimicry/tmp/wave5_024/exports/accepted_candidates.csv \
  --cache /home/localadm/projects/arch-mimicry/tmp/wave5_024/cache/repos \
  --config configs/go_java_expanded_2026-12-20.yaml \
  --out-dir /home/localadm/projects/arch-mimicry/tmp/wave5_024/edited_in_place \
  --out-counts data/mimicry/go_java_expanded_2026-12-20_edited_in_place.csv --workers 10
# 4. Проверка парсера/owncode на 100 принятых репозиториях
$PY scripts/go_java_parser_check.py \
  --db /home/localadm/projects/arch-mimicry/tmp/wave5_024/catalog.sqlite \
  --cache /home/localadm/projects/arch-mimicry/tmp/wave5_024/cache/repos \
  --repos /home/localadm/projects/arch-mimicry/tmp/wave5_024/exports/accepted_candidates.csv \
  --config configs/go_java_expanded_2026-12-20.yaml --workers 10 \
  --out-json data/mimicry/go_java_expanded_2026-12-20_parser_check.json \
  --out-csv data/mimicry/go_java_expanded_2026-12-20_parser_check.csv
# 5. Независимый пересчёт (системный python3 с numpy)
python3 scripts/verify_go_java_mimicry.py \
  --canonical data/mimicry/go_java_expanded_2026-12-20_commit_samples_canonical.csv \
  --edited-counts data/mimicry/go_java_expanded_2026-12-20_edited_in_place.csv \
  --boot 1000 --seed 20261220 \
  --out-json data/mimicry/go_java_expanded_2026-12-20_verify.json
# 6. Основной расчёт и отчёт
$PY scripts/go_java_mimicry_report.py \
  --edition 024 --edition-tag '#024' \
  --report-title 'Поиск мимикрии на расширенной выборке новых Go/Java репозиториев' \
  --source-label '#024' \
  --canonical data/mimicry/go_java_expanded_2026-12-20_commit_samples_canonical.csv \
  --edited-counts data/mimicry/go_java_expanded_2026-12-20_edited_in_place.csv \
  --rebuild-canonical /home/localadm/projects/arch-mimicry/tmp/wave5_024/repeat_commit_samples_canonical.csv \
  --source-export /home/localadm/projects/arch-mimicry/tmp/wave5_024/exports/commit_samples.csv \
  --base-export /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/commit_samples.csv \
  --base-summary data/discovery/go_java_2026-12-20/summary.json \
  --base-manifest data/discovery/go_java_2026-12-20/go_java_manifest.json \
  --manifest data/discovery/go_java_expanded_2026-12-20/go_java_manifest.json \
  --catalog-db /home/localadm/projects/arch-mimicry/tmp/wave5_024/catalog.sqlite \
  --accepted-candidates /home/localadm/projects/arch-mimicry/tmp/wave5_024/exports/accepted_candidates.csv \
  --config configs/go_java_expanded_2026-12-20.yaml \
  --project-root /home/localadm/projects/arch-mimicry \
  --parser-check-json data/mimicry/go_java_expanded_2026-12-20_parser_check.json \
  --verification-json data/mimicry/go_java_expanded_2026-12-20_verify.json \
  --date 2026-12-20 --boot 1000 --placebo-replicates 1000 \
  --seed 20261219 --placebo-seed 20261220 --workers 12 \
  --expected-sha 4c8371a178f5ab9caa5138f51242613b8e9a515ba281ce5777f963bb2ec05544 \
  --expected-counts-sha 71078188f83368710d7035cb3b2cbdfadf051e9922a0fc90aefa1251c0b6d642 \
  --summary-json data/mimicry/go_java_expanded_2026-12-20_summary.json \
  --models-csv data/mimicry/go_java_expanded_2026-12-20_models.csv \
  --sparse-csv data/mimicry/go_java_expanded_2026-12-20_sparse_cells.csv \
  --out-md reports/mimicry/go_java_mimicry_expanded_2026-12-20.md
TMPDIR=/home/localadm/projects/arch-mimicry/tmp/024_pytest_tmp $PY -m pytest -q
```

В работе шаги конвейера (`screen`, `select`, `sample`, `export`) запускались из worktree `tmp/worktrees/024` драйвером, заменявшим `cfg.root` на `/home/localadm/projects/arch-mimicry` (как в #021); команды выше — эквивалент из основного клона после слияния. Входные sha256: экспорт #024 `0254edf334f85e418cc40c4053f4c534e0ff090545ea58dd13a0651014d867bf`; канонический экспорт `4c8371a178f5ab9caa5138f51242613b8e9a515ba281ce5777f963bb2ec05544`; счётчики `edited_in_place` `71078188f83368710d7035cb3b2cbdfadf051e9922a0fc90aefa1251c0b6d642`.
