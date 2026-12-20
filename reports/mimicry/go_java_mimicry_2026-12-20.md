**Противоречие постановки и данных.** Принято 21 репозиторий, но строки `direct_agent` в выборке есть только у 18 из них (11 Go, 7 Java); у `Chat2AnyLLM/code-agent-manager` (11 строк: 6 `human_proxy`, 5 `inferred_agent`), `MLG-SERBUR/matrix-robobot` (20 `human_proxy` и 20 `inferred_agent`) и `ratek-20/factorial-mcp-server` (20 `human_proxy`) строк `direct_agent` в выборке нет. В каноническом экспорте 184 строк `direct_agent` в 18 репозиториях; после исключения 9 строк с `touched_loc=0` в модели 175 строк в 18 репозиториях. У Go `dep_cycle` не строится (#020); у Java `dep_cycle` в `direct_agent` имеет 0 новых SCC (`scc_new=0`), `density_dep_cycle>0` только у 1 строки. Поэтому трёхвидовая модель неоценима: `swallowed_error` sparse как исход (53 события, 9 репозиториев), `dep_cycle` sparse (0 событий); видовые оценки считаются только для `deep_if` в двухвидовой модели (`swallowed_error`, `deep_if`) и помечаются описательными.

# Поиск мимикрии на новых Go/Java репозиториях — 2026-12-20 (#023)

## Коротко

- Общая часть внутри репозитория (FE, `direct_agent`, `touched_loc>0`): все — RR 5.90 [2.49; 16.61] (рост; n=175, репозиториев 18, событий 124); Go — RR 7.63 [3.86; 19.19] (рост; n=124, репозиториев 11, событий 84); Java — RR 3.64, ДИ недействителен (неудач 42/1000 > 2,5 %), вердикт — (n=51, репозиториев 7, событий 40).
- Без правок на месте: все — RR 3.40 [1.61; 10.91] (рост; n=175, репозиториев 18, событий 97); Go — RR 4.23 [1.99; 11.32] (рост; n=124, репозиториев 11, событий 62); Java — RR 3.79, ДИ недействителен (неудач 42/1000 > 2,5 %), вердикт — (n=51, репозиториев 7, событий 35).
- Виды: `swallowed_error` sparse (53 события / 9 репоз. в модели; Go 33/4, Java 20/5) — модель не оценивается; `deep_if` в двухвидовой модели — RR 1.63 [0.85; 3.18], p=0.064, p Holm=0.192; без правок на месте — 1.61 [0.74; 3.19]; вердикт не присваивается: клетка `dep_cycle→deep_if` sparse (0 событий), плацебо не проходит; `dep_cycle` sparse (0 событий; у Go не строится).
- Плацебо общей части: медиана перестановок 0.99 [0.31; 2.94], проходит: да; неудач 0 (все, основная); 0.93 [0.29; 3.44], проходит: да; неудач 0 (Go); 1.04 [0.24; 7.15], проходит: нет; неудач 0 (Java). У Java основная оценка не получает ДИ: bootstrap failures 42/1000 > 2,5 %; независимый пересчёт с другим seed даёт 24/1000 и тот же точечный RR.
- Ответ: **на новых Go/Java репозиториях видна описательная ассоциация по общей части (точечные RR > 1, правило #018 формально даёт «рост», плацебо проходит для объединённого среза и Go; без правок вердикт сохраняется), но подтверждением это не является** — 18 репозиториев и 124 события, неслучайная выборка первых 20 кандидатов `ai_native` на язык, широкие ДИ, Go даёт 124 из 175 строк модели и 84 из 124 событий, Java-ДИ недействителен, видовая часть sparse/описательна и без вердикта; для видовой мимикрии данных мало.

## Входные данные, канонический экспорт и проверки

- Канонический экспорт: `/home/localadm/projects/arch-mimicry/tmp/worktrees/023/data/mimicry/go_java_2026-12-20_commit_samples_canonical.csv`, sha256 до/после `c9927b54c9508c4ddd7e10f3217516b2adfd9cb0cfb9e3ef50c6159d0fc954b3` / `c9927b54c9508c4ddd7e10f3217516b2adfd9cb0cfb9e3ef50c6159d0fc954b3`. Строк: 184 (`direct_agent`), репозиториев: 18; исключено `touched_loc=0`: 9; в модели: 175 строк в 18 репозиториях. Языки: Go 131 строка / 11 репоз. (124 / 11 в модели), Java 53 / 7 (51 / 7 в модели).
- Счётчики `edited_in_place`: `/home/localadm/projects/arch-mimicry/tmp/worktrees/023/data/mimicry/go_java_2026-12-20_edited_in_place.csv`, sha256 `a5073bc2149e9eaa0b822afeb16e1ed90b34246d6ebb3fc568da3bfe6ee58e8b`. Правило #018 (ближайший прецедент #008 в том же файле + diff-сопоставление строк) применимо и к Go/Java: извлечённые `new_gross` совпали с каноническим экспортом по всем строкам (`new_occurrences` swallowed 53, deep_if 72); `dep_cycle` разбором по строкам не покрыт и в чувствительности не меняется.
- Сверка с экспортом #021 `commit_samples.csv` (sha256 `532e01c35f70ae79460ccd0e6578241291c43ffe1ecc26dbb69613e552fec64b`, direct_agent строк 184): отсутствующих строк 0, расхождений исходов 0, расхождений флагов 0; сверка пройдена.
- Детерминизм: повторная сборка `/home/localadm/projects/arch-mimicry/tmp/wave5_023/repeat_commit_samples_canonical.csv` дала sha256 `c9927b54c9508c4ddd7e10f3217516b2adfd9cb0cfb9e3ef50c6159d0fc954b3`, совпадает с каноническим экспортом: да.
- Канонический экспорт повторяет определения #004/#018: offset `log(added_own_lines)`, ковариаты `log(files_touched)` и `log(touched_loc)`, дозы `log1p` плотностей (`density_*`, `flag_*`, кольца `density_func/file/dir/repo_*`, `density_invisible_*`), исходы `new_gross_*`, `removed_*`, `touched_existing_*`, `scc_new`; у Go `dep_cycle` структурно 0, у Java циклы пакетов считаются как в #020 (см. проверку парсера ниже).

### Проверка парсера и `owncode` на 21 принятом репозитории

Проверено 21 из 21 принятых репозиториев; сверка с `screen_bundle` #021: совпало 21/21 (расхождений 0); ошибок: 0; пропавших blob-ов: 0.

| Язык | Репоз. | Своих файлов | Своих строк | parse_errors | syntactic_errors | swallowed | deep_if | циклы | внешние импорты | совпало с bundle |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| go | 12 | 3485 | 880015 | 0 | 5 | 997 | 6589 | 0 | 0 | 12/12 |
| java | 9 | 2519 | 520000 | 0 | 24 | 290 | 795 | 60 | 18070 | 9/9 |

### Выборка и счётчики

| Язык | Строк direct | Репоз. | Строк в модели | Репоз. в модели | `touched_loc=0` | Своих строк |
|---|---:|---:|---:|---:|---:|---:|
| go | 131 | 11 | 124 | 11 | 7 | 26373 |
| java | 53 | 7 | 51 | 7 | 2 | 8081 |
| all | 184 | 18 | 175 | 18 | 9 | 34454 |

| Язык | `new_gross` swallowed | `new_gross` deep_if | `scc_new` | `removed` swallowed | `removed` deep_if | `touched_existing` swallowed | `touched_existing` deep_if |
|---|---:|---:|---:|---:|---:|---:|---:|
| go | 33 / 4 репоз. | 52 / 9 репоз. | 0 / 0 репоз. | 28 / 4 репоз. | 5 / 4 репоз. | 23 / 4 репоз. | 3 / 2 репоз. |
| java | 20 / 5 репоз. | 20 / 4 репоз. | 0 / 0 репоз. | 54 / 3 репоз. | 24 / 2 репоз. | 62 / 4 репоз. | 31 / 3 репоз. |
| all | 53 / 9 репоз. | 72 / 13 репоз. | 0 / 0 репоз. | 82 / 7 репоз. | 29 / 6 репоз. | 85 / 8 репоз. | 34 / 5 репоз. |

### Описательно: все 598 строк #021 по ролям (без плотностей и моделей)

| Язык | Роль | Строк | Репоз. | Своих строк | new_gross swallowed | new_gross deep_if | scc_new |
|---|---|---:|---:|---:|---:|---:|---:|
| go | direct_agent | 131 | 11 | 26373 | 33 | 52 | 0 |
| go | inferred_agent | 64 | 10 | 12516 | 39 | 66 | 0 |
| go | human_proxy | 166 | 10 | 19641 | 22 | 96 | 0 |
| java | direct_agent | 53 | 7 | 8081 | 20 | 20 | 0 |
| java | inferred_agent | 58 | 6 | 8479 | 9 | 59 | 1 |
| java | human_proxy | 126 | 8 | 17985 | 26 | 78 | 4 |

Эти строки не входят в канонический экспорт и модели #018: основной срез — только `direct_agent`; `inferred_agent` и `human_proxy` не смешиваются с ним.

### Правки на месте (`edited_in_place`)

| Все строки | Вид | Новых вхождений | `edited_in_place` | Доля | Репозиториев |
|---|---|---:|---:|---:|---:|
| go | `swallowed_error` | 33 | 20 | 60.6% | 4 |
| go | `deep_if` | 52 | 2 | 3.8% | 1 |
| java | `swallowed_error` | 20 | 5 | 25.0% | 1 |
| java | `deep_if` | 20 | 0 | 0.0% | 0 |
| all | `swallowed_error` | 53 | 25 | 47.2% | 5 |
| all | `deep_if` | 72 | 2 | 2.8% | 1 |

| Строки модели | Вид | Новых вхождений | `edited_in_place` | Доля | Репозиториев |
|---|---|---:|---:|---:|---:|
| go | `swallowed_error` | 33 | 20 | 60.6% | 4 |
| go | `deep_if` | 51 | 2 | 3.9% | 1 |
| java | `swallowed_error` | 20 | 5 | 25.0% | 1 |
| java | `deep_if` | 20 | 0 | 0.0% | 0 |
| all | `swallowed_error` | 53 | 25 | 47.2% | 5 |
| all | `deep_if` | 71 | 2 | 2.8% | 1 |

Доля `edited_in_place` у `swallowed_error` высокая (25/53 = 47,2 % в модели; Go 20/33, Java 5/20), у `deep_if` — 2/71 = 2,8 % в модели (2/72 во всех строках; только Go 2/51 в модели). Правило механическое, ручной разметки для Go/Java нет; `dep_cycle` не покрыт.

### Sparse-клетки и исходы (основная модель)

| Язык | Исход A | Событий | Репоз. | Sparse исход | Клетка B→A: событий / репоз. | Sparse клетки |
|---|---|---:|---:|---|---|---|
| go | `swallowed_error` | 33 | 4 | да | `swallowed_error` 27 / 4; `deep_if` 24 / 3; `dep_cycle` 0 / 0 | `swallowed_error`, `deep_if`, `dep_cycle` |
| go | `deep_if` | 51 | 9 | да | `swallowed_error` 19 / 6; `deep_if` 47 / 9; `dep_cycle` 0 / 0 | `dep_cycle` |
| go | `dep_cycle` | 0 | 0 | да | `swallowed_error` 0 / 0; `deep_if` 0 / 0; `dep_cycle` 0 / 0 | `swallowed_error`, `deep_if`, `dep_cycle` |
| java | `swallowed_error` | 20 | 5 | да | `swallowed_error` 19 / 4; `deep_if` 18 / 4; `dep_cycle` 1 / 1 | `swallowed_error`, `deep_if`, `dep_cycle` |
| java | `deep_if` | 20 | 4 | да | `swallowed_error` 16 / 3; `deep_if` 19 / 4; `dep_cycle` 0 / 0 | `swallowed_error`, `deep_if`, `dep_cycle` |
| java | `dep_cycle` | 0 | 0 | да | `swallowed_error` 0 / 0; `deep_if` 0 / 0; `dep_cycle` 0 / 0 | `swallowed_error`, `deep_if`, `dep_cycle` |
| all | `swallowed_error` | 53 | 9 | да | `swallowed_error` 46 / 8; `deep_if` 42 / 7; `dep_cycle` 1 / 1 | `dep_cycle` |
| all | `deep_if` | 71 | 13 | нет | `swallowed_error` 35 / 9; `deep_if` 66 / 13; `dep_cycle` 0 / 0 | `dep_cycle` |
| all | `dep_cycle` | 0 | 0 | да | `swallowed_error` 0 / 0; `deep_if` 0 / 0; `dep_cycle` 0 / 0 | `swallowed_error`, `deep_if`, `dep_cycle` |

## Оценки

Модели: условная пуассоновская FE внутри репозитория (#018; условие по сумме событий репозитория), offset и ковариаты как выше, доза `log1p`; проверка Мундлака — NB2 GEE #004 с отклонением и средней репозитория; бутстреп по репозиториям B=1000, seed=20261219; плацебо — перестановка контекста внутри репозитория, B=1000, seed=20261220. Квартили `D` — внутри среза; для объединённого среза Q1=0,000, Q3=2.057.

### Общая часть: FE и плацебо

| Срез | Язык | n | Репоз. | Эффективных репоз. | Событий | Q1(D) | Q3(D) | Q3−Q1 | β_D | RR [95% ДИ] | Вердикт | Неудач бутстрепа | Плацебо: медиана [95% интервал], проходит |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|---|
| основная | go | 124 | 11 | 9 | 84 | 0.000 | 1.950 | 1.950 | 1.042 | 7.63 [3.86; 19.19] | рост | 0 | 0.93 [0.29; 3.44], проходит: да; неудач 0 |
| основная | java | 51 | 7 | 6 | 40 | 0.861 | 2.063 | 1.203 | 1.074 | 3.64 — | — | 42 | 1.04 [0.24; 7.15], проходит: нет; неудач 0 |
| основная | all | 175 | 18 | 15 | 124 | 0.000 | 2.057 | 2.057 | 0.862 | 5.90 [2.49; 16.61] | рост | 0 | 0.99 [0.31; 2.94], проходит: да; неудач 0 |
| без правок на месте | go | 124 | 11 | 9 | 62 | 0.000 | 1.950 | 1.950 | 0.739 | 4.23 [1.99; 11.32] | рост | 0 | 0.91 [0.26; 3.88], проходит: да; неудач 0 |
| без правок на месте | java | 51 | 7 | 6 | 35 | 0.861 | 2.063 | 1.203 | 1.108 | 3.79 — | — | 42 | 1.05 [0.25; 6.38], проходит: нет; неудач 0 |
| без правок на месте | all | 175 | 18 | 15 | 97 | 0.000 | 2.057 | 2.057 | 0.595 | 3.40 [1.61; 10.91] | рост | 0 | 0.96 [0.28; 3.27], проходит: да; неудач 0 |

Замечание по таблице: Q1(D)=0,000 для объединённого среза и Go, Q1(D)=0,861 для Java; Q3−Q1 указан в столбце размаха. У Java ДИ не публикуется: 42/1000 неудачных подгонок > 2,5 %; у Java без правок — 42/1000.

### Общая часть: проверка Мундлака

| Срез | Язык | β внутри | RR_внутри [95% ДИ] | Вердикт | β между | RR_между [95% ДИ] | Вердикт | θ | Неудач |
|---|---|---:|---|---:|---:|---|---:|---:|---:|
| основная | go | 1.240 | 11.22 [4.66; 28.97] | рост | 1.235 | 11.13 [5.87; 77.90] | рост | 1.70 | 25 |
| основная | java | 0.368 | 1.56 — | — | 0.262 | 1.37 — | — | 1.47 | 151 |
| основная | all | 1.056 | 8.79 [3.21; 22.11] | рост | 1.071 | 9.06 [3.70; 53.49] | рост | 1.17 | 19 |
| без правок на месте | go | 0.903 | 5.82 — | — | 0.908 | 5.88 — | — | 0.86 | 46 |
| без правок на месте | java | 0.366 | 1.55 — | — | 0.272 | 1.39 — | — | 1.85 | 129 |
| без правок на месте | all | 0.761 | 4.78 — | — | 0.792 | 5.10 — | — | 0.86 | 41 |

При доле неудачных подгонок > 2,5 % ДИ не публикуется; в таблице видны неудачные бутстрепы по срезам (Java — 151/1000 основной; без правок — 41/1000 объединённый, 46/1000 Go, 129/1000 Java; поэтому соответствующие клетки без ДИ и без вердикта).

### Видовая часть (двухвидовая модель `swallowed_error` + `deep_if`; `dep_cycle` не входит)

По правилу #004/#018 `swallowed_error` sparse как исход: 53 события из 9 репозиториев (<10 репозиториев), Go 33/4, Java 20/5; модель не оценивается, публикуются счётчики. `dep_cycle`: Go не строится (#020), Java `scc_new=0` в `direct_agent` (density>0 только у 1 строки), sparse. Единственная оцениваемая видовая оценка — `deep_if` в объединённом срезе (71 событие, 13 репозиториев с событиями), и она описательная: клетка `dep_cycle→deep_if` sparse (0 событий), поэтому по трёхвидовому правилу вердикт не присваивается; кроме того, плацебо не проходит.

| Срез | Язык | Вид A | Событий | β→A swallowed | β→A deep_if | Δ_A | RR_A [95% ДИ] | p напр. | p Holm | Вердикт | Клетки sparse | Плацебо: медиана [95% интервал], проходит |
|---|---|---|---:|---:|---:|---:|---|---:|---:|---|---|---|
| основная | go | `swallowed_error` | 33 | — | — | — | — | — | — | sparse: 4 репоз. | — | — |
| основная | go | `deep_if` | 51 | — | — | — | — | — | — | sparse: 9 репоз. | — | — |
| основная | java | `swallowed_error` | 20 | — | — | — | — | — | — | sparse: 5 репоз. | — | — |
| основная | java | `deep_if` | 20 | — | — | — | — | — | — | sparse: 4 репоз. | — | — |
| основная | all | `swallowed_error` | 53 | — | — | — | — | — | — | sparse: 9 репоз. | — | — |
| основная | all | `deep_if` | 71 | 0.205 | 0.696 | 0.491 | 1.63 [0.85; 3.18] | 0.064 | 0.192 | — (eligible=False) | `dep_cycle` | 1.00 [0.39; 3.76], проходит: нет; неудач 0 |
| без правок на месте | go | `swallowed_error` | 13 | — | — | — | — | — | — | sparse: 3 репоз. | — | — |
| без правок на месте | go | `deep_if` | 49 | — | — | — | — | — | — | sparse: 9 репоз. | — | — |
| без правок на месте | java | `swallowed_error` | 15 | — | — | — | — | — | — | sparse: 5 репоз. | — | — |
| без правок на месте | java | `deep_if` | 20 | — | — | — | — | — | — | sparse: 4 репоз. | — | — |
| без правок на месте | all | `swallowed_error` | 28 | — | — | — | — | — | — | sparse: 8 репоз. | — | — |
| без правок на месте | all | `deep_if` | 69 | 0.228 | 0.704 | 0.476 | 1.61 [0.74; 3.19] | 0.100 | 0.300 | — (eligible=False) | `dep_cycle` | 1.03 [0.38; 4.21], проходит: нет; неудач 0 |

#### Мундлак для `deep_if` (двухвидовая модель, описательно)

| Срез | Язык | beta внутри swallowed | beta внутри deep_if | Δ внутри | RR внутри [95% ДИ] | beta между swallowed | beta между deep_if | Δ между | RR между [95% ДИ] | θ | Неудач |
|---|---|---:|---:|---:|---|---:|---:|---:|---|---:|---:|
| основная | go | — | — | — | недоступно | — | — | — | — | — | — |
| основная | java | — | — | — | недоступно | — | — | — | — | — | — |
| основная | all | -0.050 | 0.884 | 0.935 | 2.55 — | -0.010 | 0.927 | 0.937 | 2.55 — | 1.33 | 40 |
| без правок на месте | go | — | — | — | недоступно | — | — | — | — | — | — |
| без правок на месте | java | — | — | — | недоступно | — | — | — | — | — | — |
| без правок на месте | all | -0.072 | 0.881 | 0.953 | 2.59 — | -0.160 | 0.921 | 1.081 | 2.95 — | 1.29 | 39 |

## Независимая сверка

| Срез | Язык | Основной RR [95% ДИ] (неудач) | Независимый RR [95% ДИ] (неудач, seed 20261220) | Точечное совпадение |
|---|---|---|---|---|
| основная | all | общая часть: 5.90 [2.49; 16.61] (неудач 0) | 5.90 [2.63; 18.19] (неудач 0) | да |
| основная | all | `deep_if` (2 вида, описательно): 1.63 [0.85; 3.18] (неудач 0) | 1.63 [0.72; 3.15] (неудач 0) | да |
| основная | go | общая часть: 7.63 [3.86; 19.19] (неудач 0) | 7.63 [3.66; 20.47] (неудач 0) | да |
| основная | java | общая часть: 3.64 — (неудач 42) | 3.64 [0.26; 21.37] (неудач 24) | да |
| без правок на месте | all | общая часть: 3.40 [1.61; 10.91] (неудач 0) | 3.40 [1.57; 11.65] (неудач 0) | да |
| без правок на месте | all | `deep_if` (2 вида, описательно): 1.61 [0.74; 3.19] (неудач 0) | 1.61 [0.63; 3.20] (неудач 0) | да |
| без правок на месте | go | общая часть: 4.23 [1.99; 11.32] (неудач 0) | 4.23 [2.09; 11.48] (неудач 0) | да |
| без правок на месте | java | общая часть: 3.79 — (неудач 42) | 3.79 [0.26; 21.37] (неудач 24) | да |

Точечные оценки независимой реализации (numpy, профилирование перехватов репозиториев, другой seed бутстрепа 20261220) совпали с основным расчётом точно; ДИ близки по нижней границе и отличаются в верхней (широкий хвост при 18 репозиториях, другой seed и генератор ресэмплинга; для Java основной ДИ недействителен, у независимой 24/1000 неудач против 42/1000 у основной — порог 2,5 % рядом).

## Ограничения

- Объём: 21 принятый репозиторий, но `direct_agent` только в 18 (11 Go, 7 Java); в модели 175 строк / 18 репозиториев / 124 события; Go даёт 124 строки и 84 события, Java — 51 строку и 40 событий при 7 репозиториях. Выборка #021 — первые 20 кандидатов `ai_native` на язык по `queue_priority, id`, не случайная; репозитории с большим `own_loc` доминируют в сумме строк. Это пилотный анализ, а не подтверждающая выборка; выводы описательные.
- Видовая часть: `swallowed_error` sparse по исходу (9 репозиториев < 10), `dep_cycle` — 0 событий (`scc_new=0` в `direct_agent` Java; Go не строится). `deep_if` оценена только в двухвидовой модели (исключён `dep_cycle`, у которого нет вариации исхода и лишь 1 строка с density>0); по трёхвидовому правилу клетка `dep_cycle→deep_if` sparse, вердикт не присваивается, плацебо не проходит. Кольца локальности и невидимый долг в модели не включались из-за разреженности (в экспорте колонки есть; ненулевые клетки — в summary JSON).
- `edited_in_place` — механическое правило #018; для Go/Java ручной разметки нет. Оно снимает 25/53 `swallowed_error` и 2/71 `deep_if` в модели; чувствительность без правок снижает общую часть с 5,90 до 3,40 (Go с 7,63 до 4,23), вердикт «рост» и плацебо для объединённого среза/Go сохраняются, но величина зависимости от размера правок большая. Для Java без правок оценка остаётся недействительной по ДИ (129–151 неудач Мундлака, bootstrap 42/1000).
- Парсер/owncode: все 21 принятый репозиторий разобран без `parse_errors` (5 синтаксических ошибок Go, 24 Java — совпадают с #021), 0 пропавших blob-ов; сверка с `screen_bundle` #021 — 21/21. Это проверка извлечения, а не семантической точности видов долга; человеческой разметки для Go/Java нет.
- Платные вызовы/LLM не использовались; сеть не использовалась; клоны и БД #021 не изменялись, сырьё и промежуточные результаты — в `tmp/wave5_023/`.

## Команды повтора

```bash
cd /home/localadm/projects/arch-mimicry/tmp/worktrees/023
PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python
export PYTHONPATH=src
# 1. Канонический экспорт Go/Java direct_agent из данных #021 (компактно в data/mimicry, summary в tmp)
$PY scripts/wave1_canonical.py \
  --export /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/commit_samples.csv \
  --db /home/localadm/projects/arch-mimicry/tmp/wave4_021/catalog.sqlite \
  --cache /home/localadm/projects/arch-mimicry/tmp/wave4_021/cache/repos \
  --manifest data/discovery/go_java_2026-12-20/go_java_manifest.json \
  --repos /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/accepted_candidates.csv \
  --config configs/go_java.yaml --workers 8 \
  --out data/mimicry/go_java_2026-12-20_commit_samples_canonical.csv \
  --summary /home/localadm/projects/arch-mimicry/tmp/wave5_023/canonical_build_summary.json
# 1b. Повторная сборка для детерминизма (сравнить sha256 с data/mimicry/...)
$PY scripts/wave1_canonical.py \
  --export /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/commit_samples.csv \
  --db /home/localadm/projects/arch-mimicry/tmp/wave4_021/catalog.sqlite \
  --cache /home/localadm/projects/arch-mimicry/tmp/wave4_021/cache/repos \
  --manifest data/discovery/go_java_2026-12-20/go_java_manifest.json \
  --repos /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/accepted_candidates.csv \
  --config configs/go_java.yaml --workers 8 \
  --out /home/localadm/projects/arch-mimicry/tmp/wave5_023/repeat_commit_samples_canonical.csv \
  --summary /home/localadm/projects/arch-mimicry/tmp/wave5_023/repeat_canonical_build_summary.json && \
  sha256sum data/mimicry/go_java_2026-12-20_commit_samples_canonical.csv \
  /home/localadm/projects/arch-mimicry/tmp/wave5_023/repeat_commit_samples_canonical.csv
# 2. edited_in_place по правилу #018
$PY scripts/edited_in_place.py \
  --canonical data/mimicry/go_java_2026-12-20_commit_samples_canonical.csv \
  --repos /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/accepted_candidates.csv \
  --cache /home/localadm/projects/arch-mimicry/tmp/wave4_021/cache/repos \
  --config configs/go_java.yaml \
  --out-dir /home/localadm/projects/arch-mimicry/tmp/wave5_023/edited_in_place \
  --out-counts data/mimicry/go_java_2026-12-20_edited_in_place.csv --workers 8
# 3. Проверка парсера/owncode на 21 репозитории
$PY scripts/go_java_parser_check.py \
  --db /home/localadm/projects/arch-mimicry/tmp/wave4_021/catalog.sqlite \
  --cache /home/localadm/projects/arch-mimicry/tmp/wave4_021/cache/repos \
  --repos /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/accepted_candidates.csv \
  --config configs/go_java.yaml --workers 4 \
  --out-json data/mimicry/go_java_2026-12-20_parser_check.json \
  --out-csv data/mimicry/go_java_2026-12-20_parser_check.csv
# 4. Независимый пересчёт (системный python3 с numpy)
python3 scripts/verify_go_java_mimicry.py \
  --canonical data/mimicry/go_java_2026-12-20_commit_samples_canonical.csv \
  --edited-counts data/mimicry/go_java_2026-12-20_edited_in_place.csv \
  --boot 1000 --seed 20261220 \
  --out-json data/mimicry/go_java_2026-12-20_verify.json
# 5. Основной расчёт и отчёт
$PY scripts/go_java_mimicry_report.py \
  --canonical data/mimicry/go_java_2026-12-20_commit_samples_canonical.csv \
  --edited-counts data/mimicry/go_java_2026-12-20_edited_in_place.csv \
  --rebuild-canonical /home/localadm/projects/arch-mimicry/tmp/wave5_023/repeat_commit_samples_canonical.csv \
  --source-export /home/localadm/projects/arch-mimicry/tmp/wave4_021/exports/commit_samples.csv \
  --parser-check-json data/mimicry/go_java_2026-12-20_parser_check.json \
  --verification-json data/mimicry/go_java_2026-12-20_verify.json \
  --discovery-summary data/discovery/go_java_2026-12-20/summary.json \
  --date 2026-12-20 --boot 1000 --placebo-replicates 1000 \
  --seed 20261219 --placebo-seed 20261220 --workers 8 \
  --expected-sha c9927b54c9508c4ddd7e10f3217516b2adfd9cb0cfb9e3ef50c6159d0fc954b3 \
  --expected-counts-sha a5073bc2149e9eaa0b822afeb16e1ed90b34246d6ebb3fc568da3bfe6ee58e8b \
  --summary-json data/mimicry/go_java_2026-12-20_summary.json \
  --models-csv data/mimicry/go_java_2026-12-20_models.csv \
  --sparse-csv data/mimicry/go_java_2026-12-20_sparse_cells.csv \
  --out-md reports/mimicry/go_java_mimicry_2026-12-20.md
TMPDIR=/home/localadm/projects/arch-mimicry/tmp/023_pytest_tmp $PY -m pytest -q
```

Входные sha256: исходный экспорт #021 `532e01c35f70ae79460ccd0e6578241291c43ffe1ecc26dbb69613e552fec64b`; канонический экспорт `c9927b54c9508c4ddd7e10f3217516b2adfd9cb0cfb9e3ef50c6159d0fc954b3`; счётчики `edited_in_place` `a5073bc2149e9eaa0b822afeb16e1ed90b34246d6ebb3fc568da3bfe6ee58e8b`.
