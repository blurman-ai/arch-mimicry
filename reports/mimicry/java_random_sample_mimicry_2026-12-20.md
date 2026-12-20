**Противоречие постановки и данных.** В каноническом экспорте 544 строк `direct_agent` в 52 репозиториях; после исключения 48 строк с `touched_loc=0` в модели 496 строк в 50 репозиториях. Строк `direct_agent` в выборке нет у 4 принятых: `allanhladki/flat2java` (5 direct-коммитов в скрининге); `copilot-dev-days/appmod-workshop-java` (15 direct-коммитов в скрининге); `Blueforce-Tech-Inc/BlueCortexCE` (111 direct-коммитов в скрининге); `Azer-khadhraoui/ATB-Credit-Platform` (7 direct-коммитов в скрининге). Ещё 2 репозитория с direct_agent-строками целиком выпадают из модели (`a-besson/aws-lamdba`, 2 строк): все строки с `touched_loc=0`. Общая часть: Q1(D)=Q3(D)=0 (плотность долга >0 у 111 из 496 строк модели), поэтому доза log1p(D) между квартилями не варьирует и RR 1.00 [1.00; 1.00] вырожден — это не оценка эффекта; плацебо также вырождено. `swallowed_error` не sparse (195 событий / 11 репоз.), `deep_if` не sparse (70/13), `dep_cycle` sparse (0/0). Цель 88–150 модельных репозиториев не достигнута: в модели 50 при цели плана 130 принятых.

# Поиск мимикрии на случайной выборке Java-репозиториев — 2026-12-20 (#025)

## Коротко

- Общая часть внутри репозитория (FE, `direct_agent`, `touched_loc>0`): не оценивается: Q3−Q1=0, доза `log1p(D)` не варьирует между квартилями (β_D=0.474, RR 1.00 [1.00; 1.00] вырожден; n=496, репозиториев 50, событий 231).
- Без правок на месте: не оценивается: Q3−Q1=0, доза `log1p(D)` не варьирует между квартилями (β_D=0.402, RR 1.00 [1.00; 1.00] вырожден; n=496, репозиториев 50, событий 225).
- `swallowed_error` (двухвидовая модель, описательно): RR 2.48 [1.10; 597497.26], p=0.018, p Holm=0.054, вердикт — (клетки sparse: `dep_cycle`); событий 167, репоз. 50, эффективных 11, неудач 2.
  Без правок на месте: RR 2.63 [0.76; 262679281474604.75], p=0.056, p Holm=0.168, вердикт — (клетки sparse: `deep_if`, `dep_cycle`); событий 162, репоз. 50, эффективных 10, неудач 2.
- `deep_if` (двухвидовая модель, описательно): RR 2.14 [0.83; 61.04], p=0.041, p Holm=0.123, вердикт — (клетки sparse: `dep_cycle`); событий 64, репоз. 50, эффективных 12, неудач 1.
  Без правок на месте: RR 1.90 [0.82; 61.04], p=0.047, p Holm=0.141, вердикт — (клетки sparse: `dep_cycle`); событий 63, репоз. 50, эффективных 12, неудач 1.
- `dep_cycle`: 0 событий / 0 репоз. в модели (sparse при порогах <20 событий / <10 репозиториев); у Go не строится; модель для исхода `dep_cycle` не оценивается.
- Рамка: 6503 Java-репозиториев по 64 стратегиям (исключено пересечение с #021/#024: 250); план 800 попыток в 8 батчах, цель 130 принятых; фактически принято 56.
- Скрининг: попыток 800, принято 56, отклонено 720 (insufficient_agent_commits 712, low_own_loc 3, not_application 5); clone_failed 24; вызовов screen 8.
- Плацебо общей части (проходит: медиана в [0.90; 1.10] и наблюдённая оценка вне центрального 95 % интервала перестановок; при Q3−Q1=0 не интерпретируется): основная — нет (медиана 1.00 [1.00; 1.00]); без правок — нет (медиана 1.00 [1.00; 1.00]).
- Ответ: общая часть внутри репозитория на этой выборке не оценивается (Q1(D)=Q3(D)=0, доза `log1p(D)` не варьирует; RR 1.00 [1.00; 1.00] вырожден, плацебо также вырождено). По видам описательно: `swallowed_error` — RR 2.48 [1.10; 597497.26], p=0.018, p Holm=0.054, вердикт — (клетки sparse: `dep_cycle`); событий 167, репоз. 50, эффективных 11, неудач 2; `deep_if` — RR 2.14 [0.83; 61.04], p=0.041, p Holm=0.123, вердикт — (клетки sparse: `dep_cycle`); событий 64, репоз. 50, эффективных 12, неудач 1. Объём выборки (50 модельных репозиториев при цели 88–150) и высокая доля отсева рамки (56/800 = 7.0%) ограничивают выводы; `dep_cycle` sparse; сравнение с #024 по общей части невозможно из-за Q3−Q1=0.

## Рамка, план и скрининг

- Рамка зафиксирована до скрининга: `data/discovery/java_random_2026-12-20/frame_summary.json`; 6503 репозиториев (target 6491, general 12); поиск — 64 стратегий, {'ok': 64}, 127 страниц, сумма `total_count` 8308, окон >1000: 0; исключено пересечение с #021/#024 250 кандидатов (id из каталогов 1202).
  Страты рамки: `agent_mark=0:5639, 1:864`; когорты ai_later:2, ai_native:857, vibe_small:5632, young_other:12; размер large:477, medium:1190, small:4836; активность earlier:3665, recent:2838. Seed `20261225`; порядок `sha256(seed:repo_id)`, правило — `reports/mimicry/java_random_sample_design_2026-12-20.md`.
- План: `data/discovery/java_random_2026-12-20/plan_summary.json`; 800 слотов (788 target, 12 general), батчей 8; цель 130 принятых, максимум 800 попыток. Отбор не зависит от `queue_priority` и исходов.
- Скрининг `/home/localadm/projects/arch-mimicry/tmp/wave6_025/catalog.sqlite`: попыток 800, принято 56, отклонено 720 (insufficient_agent_commits 712, low_own_loc 3, not_application 5), `clone_failed` 24. По батчам плана (план/попыток/принято/отклонено): b1 100/100/8/89; b2 100/100/5/95; b3 100/100/2/97; b4 100/100/14/82; b5 100/100/8/89; b6 100/100/5/93; b7 100/100/8/85; b8 100/100/6/90.
  По когортам (попыток/принято/отклонено/clone_failed): ai_native 107/20/86/1; vibe_small 681/32/626/23; young_other 12/4/8/0.
  Клоны с ошибкой: `ahsan-ali-mughal/QuizApp` (attempts 1: fatal: error processing shallow info: 4); `iOmega8561/DetergentsShop` (attempts 1: fatal: error processing shallow info: 4); `salt-hai/multiple-object-storage` (attempts 1: fatal: error processing shallow info: 4); `woowacourse-teams/2024-pengcook` (attempts 1: fatal: error processing shallow info: 4); `RickContreras/FilmHub-Backend` (attempts 1: fatal: error processing shallow info: 4); `noyzys/nautchkafe-auth-rest` (attempts 1: fatal: error processing shallow info: 4); `lemon-puls/txing-oj-backend` (attempts 1: fatal: error processing shallow info: 4); `YashSahsani/Learning-SpringBoot` (attempts 1: fatal: error processing shallow info: 4); `Learnathon-By-Geeky-Solutions/byte-breeze` (attempts 1: fatal: error processing shallow info: 4); `MKaaNa/OtelRezervasyon` (attempts 1: fatal: error processing shallow info: 4); `tmckinneydev/ecommerce-microservices` (attempts 1: fatal: error processing shallow info: 4); `rajatc3/kitchen-sink` (attempts 1: fatal: error processing shallow info: 4); `bitesaitzz/quickcloud` (attempts 1: fatal: error processing shallow info: 4); `Timirlon/afisha` (attempts 1: fatal: error processing shallow info: 4); `NadimJebali/WCL` (attempts 1: fatal: error processing shallow info: 4); `Kayanja2023/Java_Blogging_Application-Springboot-` (attempts 1: fatal: error processing shallow info: 4); `Jhon-Quiceno/backend-estudiantes` (attempts 1: fatal: error processing shallow info: 4); `Nakotex7906/BookFronteraBack` (attempts 1: fatal: error processing shallow info: 4); `pamindu-virunjith/ABCompany_Microservices_Project` (attempts 1: fatal: error processing shallow info: 4); `abiha-aftab/SellerDashboard` (attempts 1: fatal: error processing shallow info: 4); `MouadHallaffou/SmartShop` (attempts 1: fatal: error processing shallow info: 4); `VekRest/vekrest-vekconsumer-modulo4.1` (attempts 1: fatal: error processing shallow info: 4); `VekRest/vekrest-veklambda-modulo3` (attempts 1: fatal: error processing shallow info: 4); `deepak-usa/github-copilot-workshops-full` (attempts 1: fatal: error processing shallow info: 4).
  Вызовов `screen`: 8, обработано по статистике запусков 800, уникальных попыток 800. GitHub API записей в каталоге: 128.
- Диск и API: `tmp/wave6_025` 0.317 GiB; общий бюджет 12.277 / 20.000 GiB; квота select `java: 500` (`target_repos: 500`, верхняя граница, не цель отбора); платных вызовов и LLM нет; клоны blobless/sparse.

## Входные данные, канонический экспорт и проверки

- Канонический экспорт: `data/mimicry/java_random_2026-12-20_commit_samples_canonical.csv`, sha256 до/после `0e16a98ee1e7ba03483f582b9f07a6b481fd2e536c2f9f93ab44a4fe20e3c8df` / `0e16a98ee1e7ba03483f582b9f07a6b481fd2e536c2f9f93ab44a4fe20e3c8df`. Строк: 544 (`direct_agent`), репозиториев: 52; исключено `touched_loc=0`: 48; в модели: 496 строк в 50 репозиториях. Языки: Java 544 / 52 (496 / 50 в модели).
- Счётчики `edited_in_place`: `data/mimicry/java_random_2026-12-20_edited_in_place.csv`, sha256 `b7349f34fa7f4c93c979fd425303877e202feb72e54b7685d1c851f993006617`. Правило #018 (ближайший прецедент #008 в том же файле + diff-сопоставление строк); извлечённые `new_gross` совпали с каноническим экспортом по всем строкам (`new_occurrences` swallowed 195, deep_if 70); `dep_cycle` разбором по строкам не покрыт и в чувствительности не меняется.
- Сверка с экспортом #025 `/home/localadm/projects/arch-mimicry/tmp/wave6_025/exports/commit_samples.csv` (sha256 `cf67e18ed853e71c70e5b6fe13b3c40ccb500ef4a8af2e7b07c10447f2dba43e`, direct_agent строк 544): отсутствующих строк 0, расхождений исходов 0, расхождений флагов 0; сверка пройдена.
- Детерминизм: повторная сборка `/home/localadm/projects/arch-mimicry/tmp/wave6_025/repeat_commit_samples_canonical.csv` дала sha256 `0e16a98ee1e7ba03483f582b9f07a6b481fd2e536c2f9f93ab44a4fe20e3c8df`, совпадает с каноническим экспортом: да.
- Канонический экспорт повторяет определения #004/#018: offset `log(added_own_lines)`, ковариаты `log(files_touched)` и `log(touched_loc)`, дозы `log1p` плотностей (`density_*`, `flag_*`, кольца `density_func/file/dir/repo_*`, `density_invisible_*`), исходы `new_gross_*`, `removed_*`, `touched_existing_*`, `scc_new`; Java-циклы пакетов считаются как в #020.

### Проверка парсера и `owncode` на 56 принятых репозиториях

Проверено 56 из 56 принятых репозиториев; сверка с `screen_bundle`: совпало 56/56 (расхождений 0); ошибок: 0; пропавших blob-ов: 0.

| Язык | Репоз. | Своих файлов | Своих строк | parse_errors | syntactic_errors | swallowed | deep_if | циклы | внешние импорты | совпало с bundle |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| java | 56 | 16334 | 1170842 | 0 | 21 | 422 | 297 | 11 | 88007 | 56/56 |

### Выборка и счётчики

| Строк direct | Репоз. | Строк в модели | Репоз. в модели | `touched_loc=0` | Своих строк |
|---:|---:|---:|---:|---:|---:|
| 544 | 52 | 496 | 50 | 48 | 144964 |

| `new_gross` swallowed | `new_gross` deep_if | `scc_new` | `removed` swallowed | `removed` deep_if | `touched_existing` swallowed | `touched_existing` deep_if |
|---:|---:|---:|---:|---:|---:|---:|
| 195 / 11 репоз. | 70 / 13 репоз. | 0 / 0 репоз. | 28 / 7 репоз. | 12 / 6 репоз. | 26 / 8 репоз. | 11 / 6 репоз. |

Принятые репозитории без строк `direct_agent` в выборке (4): `allanhladki/flat2java` (vibe_small, 5 direct-коммитов в скрининге); `copilot-dev-days/appmod-workshop-java` (ai_native, 15 direct-коммитов в скрининге); `Blueforce-Tech-Inc/BlueCortexCE` (ai_native, 111 direct-коммитов в скрининге); `Azer-khadhraoui/ATB-Credit-Platform` (vibe_small, 7 direct-коммитов в скрининге).

### Описательно: все 1085 строк экспорта по ролям (без плотностей и моделей)

| Язык | Роль | Строк | Репоз. | Своих строк | new_gross swallowed | new_gross deep_if | scc_new |
|---|---|---:|---:|---:|---:|---:|---:|
| java | direct_agent | 544 | 52 | 144964 | 195 | 70 | 0 |
| java | inferred_agent | 127 | 18 | 60547 | 4 | 21 | 0 |
| java | human_proxy | 414 | 33 | 83671 | 36 | 28 | 0 |

Эти строки не входят в канонический экспорт и модели #018: основной срез — только `direct_agent`; `inferred_agent` и `human_proxy` не смешиваются с ним.

### Правки на месте (`edited_in_place`)

| Все строки | Вид | Новых вхождений | `edited_in_place` | Доля | Репозиториев |
|---|---|---:|---:|---:|---:|
| java | `swallowed_error` | 195 | 5 | 2.6% | 3 |
| java | `deep_if` | 70 | 1 | 1.4% | 1 |

| Строки модели | Вид | Новых вхождений | `edited_in_place` | Доля | Репозиториев |
|---|---|---:|---:|---:|---:|
| java | `swallowed_error` | 167 | 5 | 3.0% | 3 |
| java | `deep_if` | 64 | 1 | 1.6% | 1 |

Правило механическое, ручной разметки для Java нет; `dep_cycle` не покрыт.

### Sparse-клетки и исходы (основная модель)

| Исход A | Событий | Репоз. | Sparse исход | Клетка B→A: событий / репоз. | Sparse клетки |
|---|---:|---:|---|---|---|
| `swallowed_error` | 195 | 11 | нет | `swallowed_error` 135 / 8; `deep_if` 102 / 5; `dep_cycle` 0 / 0 | `dep_cycle` |
| `deep_if` | 70 | 13 | нет | `swallowed_error` 22 / 5; `deep_if` 27 / 7; `dep_cycle` 0 / 0 | `dep_cycle` |
| `dep_cycle` | 0 | 0 | да | `swallowed_error` 0 / 0; `deep_if` 0 / 0; `dep_cycle` 0 / 0 | `swallowed_error`, `deep_if`, `dep_cycle` |

## Оценки

Модели: условная пуассоновская FE внутри репозитория (#018; условие по сумме событий репозитория), offset и ковариаты как выше, доза `log1p`; проверка Мундлака — NB2 GEE #004 с отклонением и средней репозитория; бутстреп по репозиториям B=1000, seed=20261219; плацебо — перестановка контекста внутри репозитория, B=1000, seed=20261220. Квартили `D` — внутри среза: Q1(D) 0.000, Q3(D) 0.000.

### Общая часть: FE и плацебо

| Срез | n | Репоз. | Эффективных репоз. | Событий | Q1(D) | Q3(D) | Q3−Q1 | β_D | RR [95% ДИ] | Вердикт | Неудач бутстрепа | Плацебо: медиана [95% интервал], проходит |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|
| основная | 496 | 50 | 17 | 231 | 0.000 | 0.000 | 0.000 | 0.474 | 1.00 [1.00; 1.00] | не оценивается (Q3−Q1=0) | 0 | 1.00 [1.00; 1.00], проходит: нет; неудач 0 |
| без правок на месте | 496 | 50 | 16 | 225 | 0.000 | 0.000 | 0.000 | 0.402 | 1.00 [1.00; 1.00] | не оценивается (Q3−Q1=0) | 0 | 1.00 [1.00; 1.00], проходит: нет; неудач 0 |

Q1(D)=Q3(D)=0: у 111 из 496 строк модели плотность хотя бы одного вида >0; квартильная разность дозы равна нулю, поэтому `exp(beta_D * 0)=1.00 [1.00; 1.00]` — вырожденный результат, а не оценка «эффекта нет». Плацебо при этом тоже вырождено (наблюдённая оценка 1.00 внутри интервала [1.00; 1.00]).

### Общая часть: проверка Мундлака

| Срез | β внутри | RR_внутри [95% ДИ] | Вердикт | β между | RR_между [95% ДИ] | Вердикт | θ | Неудач |
|---|---:|---|---:|---:|---|---:|---:|---:|
| основная | 0.628 | 1.00 — | — | 1.626 | 1.00 — | — | 2.33 | 138 |
| без правок на месте | 0.574 | 1.00 — | — | 1.729 | 1.00 — | — | 1.88 | 105 |

Мундлак при Q3−Q1=0 также даёт вырожденные RR 1.00 для внутри- и межрепозиторной частей; ДИ не публикуются из-за >2,5 % неудачных подгонок бутстрепа (138/1000 основная, 105/1000 без правок).

### Видовая часть (двухвидовая модель `swallowed_error` + `deep_if`; `dep_cycle` не входит)

Правило #004/#018: исход sparse при <20 событиях или <10 репозиториях; клетка (контекст B, исход A) sparse при <10 событиях A у коммитов с `d_iB>0` или <5 репозиториях. `swallowed_error`: 195 событий / 11 репоз.; `deep_if`: 70 / 13; `dep_cycle`: 0 / 0 (density_dep_cycle>0 у 7 строк модели; Java-циклы пакетов считаются как в #020, для Go не строятся). Двухвидовая модель оценена для обоих видов; контраст Δ_A — диагональ против единственного соседа `deep_if`; eligibility вердикта проверяется по трём предзаданным контекстам.

| Срез | Вид A | Событий | β→A swallowed | β→A deep_if | Δ_A | RR_A [95% ДИ] | p напр. | p Holm | Вердикт | Клетки sparse | Плацебо: медиана [95% интервал], проходит |
|---|---|---:|---:|---:|---:|---|---:|---:|---|---|---|
| основная | `swallowed_error` | 167 | 0.546 | -0.361 | 0.907 | 2.48 [1.10; 597497.26] | 0.018 | 0.054 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 1.07 [0.45; 4.45], проходит: нет; неудач 5 |
| основная | `deep_if` | 64 | 0.141 | 0.900 | 0.759 | 2.14 [0.83; 61.04] | 0.041 | 0.123 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 0.96 [0.17; 3.82], проходит: нет; неудач 0 |
| без правок на месте | `swallowed_error` | 162 | 0.472 | -0.497 | 0.968 | 2.63 [0.76; 262679281474604.75] | 0.056 | 0.168 | — (клетки sparse: `deep_if`, `dep_cycle`) | `deep_if`, `dep_cycle` | 1.08 [0.43; 4.79], проходит: нет; неудач 8 |
| без правок на месте | `deep_if` | 63 | 0.191 | 0.834 | 0.642 | 1.90 [0.82; 61.04] | 0.047 | 0.141 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 0.96 [0.17; 3.75], проходит: нет; неудач 0 |

#### Мундлак по видам (двухвидовая модель, описательно)

| Срез | Вид A | beta внутри swallowed | beta внутри deep_if | Δ внутри | RR внутри [95% ДИ] | beta между swallowed | beta между deep_if | Δ между | RR между [95% ДИ] | θ | Неудач |
|---|---|---|---:|---:|---:|---|---:|---:|---:|---|---:|---:|
| основная | `swallowed_error` | 0.853 | -0.215 | 1.068 | 2.91 — | 2.029 | -1.249 | 3.278 | 26.53 — | 4.43 | 398 |
| основная | `deep_if` | 0.185 | 0.995 | 0.809 | 2.25 — | 0.394 | 2.481 | 2.087 | 8.06 — | 0.67 | 191 |
| без правок на месте | `swallowed_error` | 0.823 | -0.523 | 1.345 | 3.84 — | 2.422 | -1.171 | 3.593 | 36.33 — | 1.53 | 442 |
| без правок на месте | `deep_if` | 0.201 | 0.948 | 0.747 | 2.11 — | 0.383 | 2.506 | 2.123 | 8.36 — | 0.65 | 191 |


## Сравнение с #024 и волной 1

| Выборка | Срез | Общая часть RR [95% ДИ] | Вердикт | `swallowed_error` RR [95% ДИ] | `deep_if` RR [95% ДИ] | `dep_cycle` |
|---|---|---|---|---|---|---|
| #024 Java (n=454, репоз. 44, соб. 262) | основная | 0.76 [0.31; 1.93] | не различается | 0.56 [0.18; 3.66] | 0.51 [0.02; 1.76] | sparse (5 соб./5 реп.) |
| #024 Java (n=454, репоз. 44, соб. 240) | без правок на месте | 0.55 [0.17; 1.60] | не различается | 0.43 [0.09; 2.03] | 0.47 [0.02; 1.69] | sparse (5 соб./5 реп.) |
| Волна 1 main, все языки (n=4992, репоз. 441, соб. 2949) | основная | 2.38 [1.91; 3.06] | рост | 3.02 [2.09; 4.92] | 1.73 [1.27; 2.50] | 0.85 [0.07; 4.53] |
| Волна 1 main, все языки (n=4992, репоз. 441, соб. 2495) | без правок на месте | 2.02 [1.61; 2.63] | рост | 2.70 [1.85; 4.34] | 1.54 [1.15; 2.22] | 0.85 [0.07; 4.53] |
| Волна 1 holdout, все языки (n=1224, репоз. 116, соб. 1171) | основная | 2.01 [1.45; 2.83] | рост | — | — | — |
| Волна 1 holdout, все языки (n=1224, репоз. 116, соб. 944) | без правок на месте | 1.71 [1.23; 2.40] | рост | — | — | — |
| **#025 Java** (n=496, репоз. 50, соб. 231) | основная | 1.00 [1.00; 1.00] (вырожден) | не оценивается (Q3−Q1=0) | 2.48 [1.10; 597497.26] | 2.14 [0.83; 61.04] | — |
| **#025 Java** (n=496, репоз. 50, соб. 225) | без правок на месте | 1.00 [1.00; 1.00] (вырожден) | не оценивается (Q3−Q1=0) | 2.63 [0.76; 262679281474604.75] | 1.90 [0.82; 61.04] | — |


- Общая часть (основная): #024 Java RR 0.76 [0.31; 1.93] (не различается, p=—); #025 Java RR 1.00 [1.00; 1.00] (не оценивается: Q3−Q1=0); общая часть в #025 не оценивается: Q3(D)−Q1(D)=0, доза log1p(D) не варьирует, RR 1.00 вырожден; сравнение с #024 по общей части невозможно; плацебо #025 не интерпретируется (Q3−Q1=0).
- Общая часть (без правок на месте): #024 Java RR 0.55 [0.17; 1.60] (не различается, p=—); #025 Java RR 1.00 [1.00; 1.00] (не оценивается: Q3−Q1=0); общая часть в #025 не оценивается: Q3(D)−Q1(D)=0, доза log1p(D) не варьирует, RR 1.00 вырожден; сравнение с #024 по общей части невозможно; плацебо #025 не интерпретируется (Q3−Q1=0).
- Мундлак по общей части (основная): #024 Java внутри RR 1.20 [0.46; 2.35] (не различается, p=—), между RR 3.69 [1.95; 7.07] (рост, p=—); #025 Java внутри RR 1.00 — (—, p=—), между RR 1.00 — (—, p=—); Q3−Q1=0.000, поэтому RR 1.00 вырождены, а ДИ недействительны (138 неудач бутстрепа).
- `swallowed_error`: #024 Java RR 0.56 [0.18; 3.66] (не различается, p=0.212); #025 Java основная RR 2.48 [1.10; 597497.26] (—, p=0.018), без правок RR 2.63 [0.76; 262679281474604.75] (—, p=0.056); волна 1 (все языки) RR 3.02 [2.09; 4.92] (рост, p=0.000).
- `deep_if`: #024 Java RR 0.51 [0.02; 1.76] (—, p=0.180); #025 Java основная RR 2.14 [0.83; 61.04] (—, p=0.041), без правок RR 1.90 [0.82; 61.04] (—, p=0.047); волна 1 (все языки) RR 1.73 [1.27; 2.50] (рост, p=0.000).
- `dep_cycle`: #025 Java 0 событий / 0 репоз. в модели (sparse; порог >=20 событий и >=10 репозиториев); у Go не строится (#020); модель исхода не оценивается.
- Волна 1 (все языки, main) RR 2.38 [1.91; 3.06] (рост, p=—) против #025 Java RR 1.00 [1.00; 1.00] (не оценивается: Q3−Q1=0): сравнить общую часть нельзя: в #025 Java Q3−Q1=0, доза не варьирует, RR 1.00 вырожден.
- Цель объёма 88–150 модельных репозиториев не достигнута: в модели 50 репозиториев при цели плана 130 прошедших скрининг репозиториев; доля отсева и фактические причины — в разделе рамки/ограничений; ручного добора не было.

## Независимая сверка

| Срез | Оценка | Основной RR [95% ДИ] (неудач) | Независимый RR [95% ДИ] (неудач, seed 20261220) | Точечное совпадение |
|---|---|---|---|---|
| основная | общая часть: 1.00 [1.00; 1.00] (неудач 0) | 1.00 [1.00; 1.00] (неудач 0) | да |
| основная | `swallowed_error` (2 вида, описательно): 2.48 [1.10; 597497.26] (неудач 2) | 2.48 [1.07; 3717.53] (неудач 0) | да |
| основная | `deep_if` (2 вида, описательно): 2.14 [0.83; 61.04] (неудач 1) | 2.14 [0.77; 29.57] (неудач 0) | да |
| без правок на месте | общая часть: 1.00 [1.00; 1.00] (неудач 0) | 1.00 [1.00; 1.00] (неудач 0) | да |
| без правок на месте | `swallowed_error` (2 вида, описательно): 2.63 [0.76; 262679281474604.75] (неудач 2) | 2.63 [0.74; 515357024.80] (неудач 0) | да |
| без правок на месте | `deep_if` (2 вида, описательно): 1.90 [0.82; 61.04] (неудач 1) | 1.90 [0.77; 29.57] (неудач 0) | да |

Точечные оценки независимой реализации (numpy, профилирование перехватов репозиториев, seed бутстрепа 20261220) совпали с основным расчётом: 6 из 6. ДИ отличаются из-за другого seed и генератора ресэмплинга.
Для общей части совпадение точек 1.00 относится к вырожденному gap=0 (Q3−Q1=0), а не к оценке эффекта; виды совпали по точкам.

## Ограничения

- Объём: принято 56 репозиториев, строки `direct_agent` в выборке есть у 52; в каноническом экспорте 544 строк в 52 репозиториях; после исключения 48 строк с `touched_loc=0` в модели 496 строк / 50 репозиториев / 231 событий. Когорты принятых: ai_native 20, vibe_small 32, young_other 4. Попыток скрининга 800, принято 56, отклонено 720 (insufficient_agent_commits 712, low_own_loc 3, not_application 5), clone_failed 24; вызовов screen 8.
- Цель плана 130 прошедших скрининг репозиториев не достигнута: прошли скрининг 56 из 800 попыток (7.0% принятия), ранний остановленный отбор не применялся; ручного добора не было. Принятие по когортам: ai_native 20/107 (18.7%); vibe_small 32/681 (4.7%); young_other 4/12 (33.3%). В модели 50 репозиториев — ниже ориентира 88–150; вывод об эффекте на Java остаётся ограниченным объёмом рамки и долей отсева.
- Общая часть: Q1(D)=Q3(D)=0; плотность долга >0 у 111 из 496 строк модели (D=0 у 385 строк), поэтому квартильная доза не варьирует и все RR общей части (1.00) вырождены. Оценки видов не зависят от этого вырождения (доза по видам `density_<вид>` с log1p в модели вида); их вердикты не присваиваются из-за sparse-клетки `dep_cycle` и не прошедшего плацебо.
- Видовая часть: `dep_cycle` — 0 событий / 0 репоз. (sparse); двухвидовая модель сравнивает диагональ только с `deep_if`; клетки `dep_cycle` остаются sparse при порогах #004. Для Java циклы пакетов считаются как в #020; для Go `dep_cycle` не строится.
- `edited_in_place` — механическое правило #018, ручной разметки для Java нет; в модели снято `swallowed_error` 5/167, `deep_if` 1/64. Чувствительность без правок снижает/меняет общую часть: RR 1.00 → 1.00; `dep_cycle` правилом не покрыт и в чувствительности не меняется.
- Парсер/owncode: проверено 56 из 56 принятых, `parse_errors` 0, `syntactic_errors` 21, пропавших blob-ов 0, сверка с `screen_bundle` 56/56. Это проверка извлечения, а не семантической точности видов долга; человеческой разметки для Java нет.
- Диск: `tmp/wave6_025` 0.317 GiB; общий бюджет 12.277 / 20.000 GiB. Платные вызовы и LLM не использовались; сеть — только GitHub API/git для discovery и клонов; `data/annotations/*`, `data/corpora/wave1`, живые `data/catalog` и `data/cache` не изменялись.

## Команды повтора

```bash
cd /home/localadm/projects/arch-mimicry
PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python
export PYTHONPATH=src
# 0. Пустой каталог tmp/wave6_025; discovery по 64 стратегиям (5 тем x 12 окон + 4 агентские темы)
$PY -m archmimicry --config configs/java_random_025.yaml discover
# 1. Рамка и замороженный план (исключены 1202 id каталогов #021/#024):
$PY scripts/java_random_sample.py frame --config configs/java_random_025.yaml --project-root /home/localadm/projects/arch-mimicry \
  --exclude-db tmp/wave4_021/catalog.sqlite --exclude-db tmp/wave5_024/catalog.sqlite \
  --out-dir /home/localadm/projects/arch-mimicry/tmp/wave6_025/frame --compact-dir data/discovery/java_random_2026-12-20
$PY scripts/java_random_sample.py plan --config configs/java_random_025.yaml --project-root /home/localadm/projects/arch-mimicry \
  --frame /home/localadm/projects/arch-mimicry/tmp/wave6_025/frame/frame_repos.csv --out-dir /home/localadm/projects/arch-mimicry/tmp/wave6_025/plan \
  --compact-dir data/discovery/java_random_2026-12-20
# 2. Скрининг батчами по 100 в порядке плана (остановка после батча с accepted >= 130):
$PY -m archmimicry --config configs/java_random_025.yaml screen --limit 100 --workers 10 --plan java_random_025
$PY -m archmimicry --config configs/java_random_025.yaml screen --limit 100 --workers 16 --plan java_random_025
$PY -m archmimicry --config configs/java_random_025.yaml screen --limit 100 --workers 16 --plan java_random_025
$PY -m archmimicry --config configs/java_random_025.yaml screen --limit 100 --workers 16 --plan java_random_025
$PY -m archmimicry --config configs/java_random_025.yaml screen --limit 100 --workers 16 --plan java_random_025
$PY -m archmimicry --config configs/java_random_025.yaml screen --limit 100 --workers 16 --plan java_random_025
$PY -m archmimicry --config configs/java_random_025.yaml screen --limit 100 --workers 16 --plan java_random_025
$PY -m archmimicry --config configs/java_random_025.yaml screen --limit 100 --workers 16 --plan java_random_025
$PY -m archmimicry --config configs/java_random_025.yaml select
$PY -m archmimicry --config configs/java_random_025.yaml sample --workers 10
$PY -m archmimicry --config configs/java_random_025.yaml export
# 3. Канонический экспорт Java direct_agent
$PY scripts/wave1_canonical.py \
  --export /home/localadm/projects/arch-mimicry/tmp/wave6_025/exports/commit_samples.csv \
  --db /home/localadm/projects/arch-mimicry/tmp/wave6_025/catalog.sqlite \
  --cache /home/localadm/projects/arch-mimicry/tmp/wave6_025/cache/repos \
  --manifest data/discovery/java_random_2026-12-20/java_random_025_manifest.json \
  --repos /home/localadm/projects/arch-mimicry/tmp/wave6_025/exports/accepted_candidates.csv \
  --config configs/java_random_025.yaml --workers 10 \
  --out data/mimicry/java_random_2026-12-20_commit_samples_canonical.csv \
  --summary /home/localadm/projects/arch-mimicry/tmp/wave6_025/canonical_build_summary.json
# 3b. Повторная сборка для детерминизма
$PY scripts/wave1_canonical.py \
  --export /home/localadm/projects/arch-mimicry/tmp/wave6_025/exports/commit_samples.csv --db /home/localadm/projects/arch-mimicry/tmp/wave6_025/catalog.sqlite \
  --cache /home/localadm/projects/arch-mimicry/tmp/wave6_025/cache/repos --manifest data/discovery/java_random_2026-12-20/java_random_025_manifest.json \
  --repos /home/localadm/projects/arch-mimicry/tmp/wave6_025/exports/accepted_candidates.csv --config configs/java_random_025.yaml --workers 10 \
  --out /home/localadm/projects/arch-mimicry/tmp/wave6_025/repeat_commit_samples_canonical.csv \
  --summary /home/localadm/projects/arch-mimicry/tmp/wave6_025/repeat_canonical_build_summary.json && \
  sha256sum data/mimicry/java_random_2026-12-20_commit_samples_canonical.csv \
  /home/localadm/projects/arch-mimicry/tmp/wave6_025/repeat_commit_samples_canonical.csv
# 4. edited_in_place по правилу #018
$PY scripts/edited_in_place.py \
  --canonical data/mimicry/java_random_2026-12-20_commit_samples_canonical.csv \
  --repos /home/localadm/projects/arch-mimicry/tmp/wave6_025/exports/accepted_candidates.csv --cache /home/localadm/projects/arch-mimicry/tmp/wave6_025/cache/repos \
  --config configs/java_random_025.yaml --out-dir /home/localadm/projects/arch-mimicry/tmp/wave6_025/edited_in_place \
  --out-counts data/mimicry/java_random_2026-12-20_edited_in_place.csv --workers 10
# 5. Проверка парсера/owncode
$PY scripts/go_java_parser_check.py \
  --db /home/localadm/projects/arch-mimicry/tmp/wave6_025/catalog.sqlite --cache /home/localadm/projects/arch-mimicry/tmp/wave6_025/cache/repos \
  --repos /home/localadm/projects/arch-mimicry/tmp/wave6_025/exports/accepted_candidates.csv --config configs/java_random_025.yaml --workers 10 \
  --out-json data/mimicry/java_random_2026-12-20_parser_check.json \
  --out-csv data/mimicry/java_random_2026-12-20_parser_check.csv
# 6. Независимый пересчёт
python3 scripts/verify_go_java_mimicry.py \
  --canonical data/mimicry/java_random_2026-12-20_commit_samples_canonical.csv \
  --edited-counts data/mimicry/java_random_2026-12-20_edited_in_place.csv \
  --boot 1000 --seed 20261220 \
  --out-json data/mimicry/java_random_2026-12-20_verify.json
# 7. Основной расчёт и отчёт
$PY scripts/java_random_mimicry_report.py \
  --canonical data/mimicry/java_random_2026-12-20_commit_samples_canonical.csv \
  --edited-counts data/mimicry/java_random_2026-12-20_edited_in_place.csv \
  --rebuild-canonical /home/localadm/projects/arch-mimicry/tmp/wave6_025/repeat_commit_samples_canonical.csv \
  --source-export /home/localadm/projects/arch-mimicry/tmp/wave6_025/exports/commit_samples.csv \
  --frame-summary data/discovery/java_random_2026-12-20/frame_summary.json --plan-summary data/discovery/java_random_2026-12-20/plan_summary.json \
  --parser-check-json data/mimicry/java_random_2026-12-20_parser_check.json \
  --verification-json data/mimicry/java_random_2026-12-20_verify.json \
  --base-summary data/mimicry/go_java_expanded_2026-12-20_summary.json \
  --wave1-summary data/mimicry/within_repo_2026-12-20_main_summary_overrides.json \
  --wave1-holdout-summary data/mimicry/within_repo_2026-12-20_holdout_summary.json \
  --config configs/java_random_025.yaml --project-root /home/localadm/projects/arch-mimicry \
  --catalog-db /home/localadm/projects/arch-mimicry/tmp/wave6_025/catalog.sqlite \
  --accepted-candidates /home/localadm/projects/arch-mimicry/tmp/wave6_025/exports/accepted_candidates.csv \
  --manifest data/discovery/java_random_2026-12-20/java_random_025_manifest.json \
  --date 2026-12-20 --boot 1000 --placebo-replicates 1000 \
  --seed 20261219 --placebo-seed 20261220 --workers 10 \
  --expected-sha 0e16a98ee1e7ba03483f582b9f07a6b481fd2e536c2f9f93ab44a4fe20e3c8df \
  --expected-counts-sha b7349f34fa7f4c93c979fd425303877e202feb72e54b7685d1c851f993006617 \
  --summary-json data/mimicry/java_random_2026-12-20_summary.json \
  --models-csv data/mimicry/java_random_2026-12-20_models.csv \
  --sparse-csv data/mimicry/java_random_2026-12-20_sparse_cells.csv \
  --out-md reports/mimicry/java_random_sample_mimicry_2026-12-20.md
TMPDIR=/home/localadm/projects/arch-mimicry/tmp/025_pytest_tmp $PY -m pytest -q
```

В работе шаги конвейера запускались из worktree драйвером, заменявшим `cfg.root` на `/home/localadm/projects/arch-mimicry`, как в #021/#024; команды выше — эквивалент из основного клона после слияния. Входные sha256: канонический экспорт `0e16a98ee1e7ba03483f582b9f07a6b481fd2e536c2f9f93ab44a4fe20e3c8df`; счётчики `edited_in_place` `b7349f34fa7f4c93c979fd425303877e202feb72e54b7685d1c851f993006617`.
