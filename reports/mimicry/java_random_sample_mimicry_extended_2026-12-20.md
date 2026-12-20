**Противоречие постановки и данных.** В объединённом каноническом экспорте 1396 строк `direct_agent` в 143 репозиториях; после исключения 158 строк с `touched_loc=0` в модели 1238 строк в 140 репозиториях. Новая часть #026: 852 строк в 91 репозиториях, в модели 742 строк в 90 репозиториях. Принято по #025+#026 156 репозиториев при 2000 попытках (новых слотов 1200/1200, правило остановки: пройти все 1200 новых слотов (2000 попыток суммарно)). Ориентир 130–150 принятых превышен на 6 репозиториев: план пройден целиком (1200 новых слотов, 2000 попыток). Ранняя остановка при 150 не сработала, поскольку цикл скрининга считал только `status='accepted'` (как записано в дизайне), а новые принятые до `select` имеют `status='screened'`; ручного добора и отбора по исходам не было. Общая часть объединённой выборки оценивается: Q1(D)=0.000, Q3(D)=0.261, Q3−Q1=0.261, RR 1.09 [1.05; 1.18] (эффекта нет). В новой части #026 Q1(D)=0.000, Q3(D)=0.659, RR 1.15 [1.00; 1.54] (не различается). Sparse-клетки: объединённая #025+#026: `swallowed_error` не sparse (372/36), `deep_if` не sparse (180/37), `dep_cycle` sparse (8/4); новая часть #026: `swallowed_error` не sparse (177/25), `deep_if` не sparse (110/24), `dep_cycle` sparse (8/4).

# Поиск мимикрии на расширенной случайной выборке Java-репозиториев — 2026-12-20 (#026)

## Коротко

- **Основной анализ — объединённая выборка #025+#026.** Общая часть внутри репозитория (FE, `direct_agent`, `touched_loc>0`): RR 1.09 [1.05; 1.18] (эффекта нет; n=1238, репозиториев 140, событий 494); без правок на месте: RR 1.05 [0.99; 1.10] (эффекта нет; n=1238, репозиториев 140, событий 446).
  - `swallowed_error` (двухвидовая модель, описательно): RR 1.77 [0.97; 4.24], p=0.028, p Holm=0.084, вердикт — (клетки sparse: `dep_cycle`); событий 332, репоз. 140, эффективных 33, неудач 0. Без правок: RR 1.61 [0.81; 4.18], p=0.092, p Holm=0.276, вердикт — (клетки sparse: `dep_cycle`); событий 313, репоз. 140, эффективных 31, неудач 0.
  - `deep_if` (двухвидовая модель, описательно): RR 2.02 [1.01; 3.90], p=0.024, p Holm=0.072, вердикт рост (eligible=True); событий 154, репоз. 140, эффективных 33, неудач 0. Без правок: RR 1.51 [0.76; 2.77], p=0.117, p Holm=0.351, вердикт не различается (eligible=True); событий 125, репоз. 140, эффективных 30, неудач 0.
  - `dep_cycle`: 8 событий / 4 репоз. (sparse); модель исхода не оценивается.
- **Чувствительность — новая часть #026.** Общая часть: RR 1.15 [1.00; 1.54] (не различается; n=742, репозиториев 90, событий 263); без правок: RR 1.00 [0.73; 1.10] (не различается; n=742, репозиториев 90, событий 221).
  - `swallowed_error`: RR 1.78 [0.81; 8.17], p=0.053, p Holm=0.159, вердикт — (клетки sparse: `dep_cycle`); событий 165, репоз. 90, эффективных 22, неудач 0. Без правок: RR 1.51 [0.52; 8.20], p=0.187, p Holm=0.561, вердикт — (клетки sparse: `dep_cycle`); событий 151, репоз. 90, эффективных 21, неудач 0.
  - `deep_if`: RR 1.70 [0.59; 5.68], p=0.166, p Holm=0.498, вердикт не различается (eligible=True); событий 90, репоз. 90, эффективных 21, неудач 0. Без правок: RR 0.97 [0.30; 2.06], p=0.418, p Holm=1.000, вердикт не различается (eligible=True); событий 62, репоз. 90, эффективных 18, неудач 0.
  - `dep_cycle`: 8 событий / 4 репоз. (sparse).
- Рамка и план: 6503 Java-репозиториев (та же рамка #025, seed 20261225); план #026 — 1200 новых слотов (ранги 801..2000, батчи 9..20); пройдено 1200 новых слотов.
- Скрининг суммарно: попыток 2000, принято 156 (из них новых 100), отклонено 1787 (insufficient_agent_commits 1770, low_own_loc 8, not_application 9); `clone_failed` 57; вызовов `screen`: 20.
- Плацебо общей части (проходит: медиана в [0.90; 1.10] и наблюдённая оценка вне центрального 95 % интервала перестановок; при Q3−Q1=0 не интерпретируется): объединённая основная — да (медиана 1.00 [0.96; 1.05]); новая часть основная — нет (медиана 1.00 [0.86; 1.16]).
- **Ответ.** На объединённой случайной выборке Java-репозиториев внутрирепозиторная FE-ассоциация по общей части — RR 1.09 [1.05; 1.18] (эффекта нет; n=1238, репозиториев 140, событий 494); без правок — RR 1.05 [0.99; 1.10] (эффекта нет; n=1238, репозиториев 140, событий 446); по Мундлаку внутри 1.13 — (—), между 1.46 — (—) — ДИ Мундлака не публикуются при >2,5 % неудач бутстрепа (67/1000). По видам описательно: `swallowed_error` — RR 1.77 [0.97; 4.24], p=0.028, p Holm=0.084, вердикт — (клетки sparse: `dep_cycle`); событий 332, репоз. 140, эффективных 33, неудач 0; `deep_if` — RR 2.02 [1.01; 3.90], p=0.024, p Holm=0.072, вердикт рост (eligible=True); событий 154, репоз. 140, эффективных 33, неудач 0. Объём — 140 модельных репозиториев; `dep_cycle` sparse.

## Рамка, план и скрининг

- Рамка #025 используется без изменений: `data/discovery/java_random_2026-12-20/frame_summary.json`; 6503 репозиториев (target 6491, general 12); 64 стратегий, {'ok': 64}, 127 страниц, сумма `total_count` 8308; исключено пересечение с #021/#024 250 кандидатов (id из каталогов 1202). Seed `20261225`; порядок `sha256(seed:repo_id)`, страты и группы — как в #025.
- План #025: `data/discovery/java_random_2026-12-20/plan_summary.json`; 800 слотов (ранги 1..800, батчи 1..8); 788 target, 12 general.
- План #026: `data/discovery/java_random_extended_2026-12-20/plan_summary.json`; 1200 новых слотов (ранги 801..2000, батчи 9..20); 1200 target, 0 general; пересечение с id плана #025 — 0; sha256 плана `6c5814a58842a1abc1c76cfa66ba30089c20a31b679a5b2e12977a88166064bb`. Правило остановки — `reports/mimicry/java_random_sample_design_extended_2026-12-20.md` (цель суммарно 130–150 принятых, максимум 2000 попыток).
- Скрининг `java_random_025` (в копии `tmp/wave7_026/catalog.sqlite`): попыток 800 из плана 800, принято 56, отклонено 720 (insufficient_agent_commits 712, low_own_loc 3, not_application 5), `clone_failed` 24, батчей пройдено 8/8. По батчам (план/попыток/принято/отклонено): b1 100/100/8/89; b2 100/100/5/95; b3 100/100/2/97; b4 100/100/14/82; b5 100/100/8/89; b6 100/100/5/93; b7 100/100/8/85; b8 100/100/6/90.
  По когортам (попыток/принято/отклонено/clone_failed): ai_native 107/20/86/1; vibe_small 681/32/626/23; young_other 12/4/8/0.
  Клоны с ошибкой: `ahsan-ali-mughal/QuizApp` (attempts 1: fatal: error processing shallow info: 4); `iOmega8561/DetergentsShop` (attempts 1: fatal: error processing shallow info: 4); `salt-hai/multiple-object-storage` (attempts 1: fatal: error processing shallow info: 4); `woowacourse-teams/2024-pengcook` (attempts 1: fatal: error processing shallow info: 4); `RickContreras/FilmHub-Backend` (attempts 1: fatal: error processing shallow info: 4); `noyzys/nautchkafe-auth-rest` (attempts 1: fatal: error processing shallow info: 4); `lemon-puls/txing-oj-backend` (attempts 1: fatal: error processing shallow info: 4); `YashSahsani/Learning-SpringBoot` (attempts 1: fatal: error processing shallow info: 4); `Learnathon-By-Geeky-Solutions/byte-breeze` (attempts 1: fatal: error processing shallow info: 4); `MKaaNa/OtelRezervasyon` (attempts 1: fatal: error processing shallow info: 4); `tmckinneydev/ecommerce-microservices` (attempts 1: fatal: error processing shallow info: 4); `rajatc3/kitchen-sink` (attempts 1: fatal: error processing shallow info: 4); `bitesaitzz/quickcloud` (attempts 1: fatal: error processing shallow info: 4); `Timirlon/afisha` (attempts 1: fatal: error processing shallow info: 4); `NadimJebali/WCL` (attempts 1: fatal: error processing shallow info: 4); `Kayanja2023/Java_Blogging_Application-Springboot-` (attempts 1: fatal: error processing shallow info: 4); `Jhon-Quiceno/backend-estudiantes` (attempts 1: fatal: error processing shallow info: 4); `Nakotex7906/BookFronteraBack` (attempts 1: fatal: error processing shallow info: 4); `pamindu-virunjith/ABCompany_Microservices_Project` (attempts 1: fatal: error processing shallow info: 4); `abiha-aftab/SellerDashboard` (attempts 1: fatal: error processing shallow info: 4); `MouadHallaffou/SmartShop` (attempts 1: fatal: error processing shallow info: 4); `VekRest/vekrest-vekconsumer-modulo4.1` (attempts 1: fatal: error processing shallow info: 4); `VekRest/vekrest-veklambda-modulo3` (attempts 1: fatal: error processing shallow info: 4); `deepak-usa/github-copilot-workshops-full` (attempts 1: fatal: error processing shallow info: 4).
- Скрининг `java_random_026` (в копии `tmp/wave7_026/catalog.sqlite`): попыток 1200 из плана 1200, принято 100, отклонено 1067 (insufficient_agent_commits 1058, low_own_loc 5, not_application 4), `clone_failed` 33, батчей пройдено 12/12. По батчам (план/попыток/принято/отклонено): b9 100/100/6/91; b10 100/100/9/89; b11 100/100/7/88; b12 100/100/10/89; b13 100/100/8/89; b14 100/100/9/89; b15 100/100/9/89; b16 100/100/8/88; b17 100/100/7/89; b18 100/100/11/87; b19 100/100/10/86; b20 100/100/6/93.
  По когортам (попыток/принято/отклонено/clone_failed): ai_native 162/33/128/1; vibe_small 1038/67/939/32.
  Клоны с ошибкой: `noahhhx/authentication` (attempts 1: fatal: error processing shallow info: 4); `barbaraeguche/snakes-and-ladders` (attempts 1: fatal: error processing shallow info: 4); `mk-nascimento/attus-management_people-api` (attempts 1: fatal: error processing shallow info: 4); `AkshatSrivastava0312/Courses-API` (attempts 1: fatal: error processing shallow info: 4); `AlongTheBlue/AlongTheBlue_SERVER` (attempts 1: fatal: error processing shallow info: 4); `justedlev/dotask.x` (attempts 1: fatal: error processing shallow info: 4); `stiebo/spring-ai-samples` (attempts 1: fatal: error processing shallow info: 4); `WesleyMime/Adopet` (attempts 1: fatal: error processing shallow info: 4); `CodeSparkApp/api` (attempts 1: fatal: error processing shallow info: 4); `Mikepn02/selenium-test-demo` (attempts 1: fatal: error processing shallow info: 4); `P4r1nc3/FlashDash_Core` (attempts 1: fatal: error processing shallow info: 4); `mohammedAljadd/roomPro` (attempts 1: fatal: error processing shallow info: 4); `prestigeDevelop/SpringBoot_and_postgres` (attempts 1: fatal: error processing shallow info: 4); `0xthomasit/book-loan-microservices` (attempts 1: fatal: error processing shallow info: 4); `Pronoy-Anirudhya/spring-flowable-event-driven-saga-example` (attempts 1: fatal: error processing shallow info: 4); `posture-track/posture-track-backend` (attempts 1: fatal: error processing shallow info: 4); `vientorepublic/spring` (attempts 1: fatal: error processing shallow info: 4); `thenriquedb/url-shortener` (attempts 1: fatal: error processing shallow info: 4); `Goal651/vynqtalk-server` (attempts 1: fatal: error processing shallow info: 4); `juggleim/jugglechat-server-java` (attempts 1: fatal: error processing shallow info: 4); `webcane/hello-spring-boot-cognito` (attempts 1: fatal: error processing shallow info: 4); `firecode16/traelo-security` (attempts 1: fatal: error processing shallow info: 4); `bunnystring/portfolio-ac-backend` (attempts 1: fatal: error processing shallow info: 4); `caiorodri/agendamento-veterinario` (attempts 1: fatal: error processing shallow info: 4); `bunnystring/concurrency-backend` (attempts 1: fatal: error processing shallow info: 4); `andreas-papadakis/banking-backoffice` (attempts 1: fatal: error processing shallow info: 4); `Dani2044/san-miguel-platform` (attempts 1: fatal: error processing shallow info: 4); `Shuudy/kovoit` (attempts 1: fatal: error processing shallow info: 4); `Abhinav-Kumar012/lastmile_microservice` (attempts 1: fatal: error processing shallow info: 4); `odevpedro/ead-decoder-project` (attempts 1: fatal: error processing shallow info: 4); `NicolasBelmonte23/CadastroDeNinja` (attempts 1: fatal: error processing shallow info: 4); `VekRest/vekrest-vekgateway-modulo2` (attempts 1: fatal: error processing shallow info: 4); `buss-sooin/barcode-old-pipeline` (attempts 1: fatal: error processing shallow info: 4).
- Итог скрининга: суммарно попыток 2000, принято 156 (цель 130–150), новых слотов 1200/1200; правило остановки — пройти все 1200 новых слотов (2000 попыток суммарно). Вызовов `screen`: 20 (#025 8, #026 12), обработано по статистике запусков 2000, уникальных попыток 2000; GitHub API записей в каталоге: 128 (discovery в #026 не повторялся).
- Диск и API: `tmp/wave7_026` 0.682 GiB; общий бюджет 12.960 / 20.000 GiB; квота select `java: 500` (`target_repos: 500`, верхняя граница, не цель отбора); платных вызовов и LLM нет; клоны blobless/sparse.

## Входные данные, канонический экспорт и проверки

- Канонический экспорт (объединённая выборка): `data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv`, sha256 до/после `c55d2849da768b25a09424947aa259c145c00574014f919c962bcc2a339856b5` / `c55d2849da768b25a09424947aa259c145c00574014f919c962bcc2a339856b5`. Строк: 1396 (`direct_agent`), репозиториев: 143; исключено `touched_loc=0`: 158; в модели: 1238 строк в 140 репозиториях. Языки: Java 1396 / 143 (1238 / 140 в модели). Новая часть #026: 852 строк в 91 репозиториях, в модели 742 строк / 90 репозиториев.
- Счётчики `edited_in_place`: `data/mimicry/java_random_extended_2026-12-20_edited_in_place.csv`, sha256 `9b6be5ea5563c0d7bcb0eb226d3f593a405b9a73b7e7d8a96e809479d6bc1ea5`. Правило #018 (ближайший прецедент #008 в том же файле + diff-сопоставление строк); извлечённые `new_gross` совпали с каноническим экспортом по всем строкам (`new_occurrences` swallowed 372, deep_if 180); `dep_cycle` разбором по строкам не покрыт и в чувствительности не меняется.
- Сверка с экспортом #026 `tmp/wave7_026/exports/commit_samples.csv` (sha256 `1d9f0f0a0ed6908a7a01e77b123722ce88ebf8c1fa00044c41f516f255ddbb6f`, direct_agent строк 1396): отсутствующих строк 0, расхождений исходов 0, расхождений флагов 0; сверка пройдена.
- Детерминизм: повторная сборка `tmp/wave7_026/repeat_commit_samples_canonical.csv` дала sha256 `c55d2849da768b25a09424947aa259c145c00574014f919c962bcc2a339856b5`, совпадает с каноническим экспортом: да.
- Канонический экспорт повторяет определения #004/#018: offset `log(added_own_lines)`, ковариаты `log(files_touched)` и `log(touched_loc)`, дозы `log1p` плотностей (`density_*`, `flag_*`, кольца `density_func/file/dir/repo_*`, `density_invisible_*`), исходы `new_gross_*`, `removed_*`, `touched_existing_*`, `scc_new`; Java-циклы пакетов считаются как в #020.

### Проверка парсера и `owncode` на 156 принятых репозиториях

| Срез | Проверено/принято | Репоз. | Своих файлов | Своих строк | parse_errors | syntactic_errors | swallowed | deep_if | циклы | внешние импорты | совпало с bundle |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| объединённая #025+#026 | 156/156 | 156 | 36323 | 2872531 | 0 | 98 | 1422 | 1029 | 52 | 206021 | 155/156 |
| новая часть #026 | 100/100 | 100 | 19989 | 1701689 | 0 | 77 | 1000 | 732 | 41 | 118014 | 99/100 |

Объединённая выборка: ошибок 0, пропавших blob-ов 0, расхождений с `screen_bundle` 1. Это проверка извлечения, а не семантической точности видов долга.
Расхождения `screen_bundle` и проверки: `mateaix/mateclaw` (external_imports: проверка 10621 против bundle 10620, own_files: проверка 1656 против bundle 1657).
Причина расхождения: классификация файла по содержимому в проверке (NUL-байт в первых 4096 байтах или маркер сгенерированного файла) против классификации по пути, когда скрининг не прочитал содержимое; канонический экспорт и модели используют классификацию по пути (как `RevFiles`).

### Выборка и счётчики (объединённая выборка и новая часть)

| Срез | Строк direct | Репоз. | Строк в модели | Репоз. в модели | `touched_loc=0` | Своих строк |
|---|---:|---:|---:|---:|---:|---:|
| объединённая #025+#026 | 1396 | 143 | 1238 | 140 | 158 | 376706 |
| новая часть #026 | 852 | 91 | 742 | 90 | 110 | 231742 |

| Срез | `new_gross` swallowed | `new_gross` deep_if | `scc_new` | `removed` swallowed | `removed` deep_if | `touched_existing` swallowed | `touched_existing` deep_if |
|---|---:|---:|---:|---:|---:|---:|---:|
| объединённая #025+#026 | 372 / 36 репоз. | 180 / 37 репоз. | 8 / 4 репоз. | 57 / 17 репоз. | 59 / 20 репоз. | 49 / 15 репоз. | 50 / 19 репоз. |
| новая часть #026 | 177 / 25 репоз. | 110 / 24 репоз. | 8 / 4 репоз. | 29 / 10 репоз. | 47 / 14 репоз. | 23 / 7 репоз. | 39 / 13 репоз. |

Принятые репозитории объединённая #025+#026 без строк `direct_agent` в выборке (13): `hendisantika/employee-api` (vibe_small, 5 direct-коммитов в скрининге); `allanhladki/flat2java` (vibe_small, 5 direct-коммитов в скрининге); `alexmond/jsupervisor` (vibe_small, 8 direct-коммитов в скрининге); `hendisantika/ecommerce-app1` (vibe_small, 5 direct-коммитов в скрининге); `Level-Up-Together/product-service` (vibe_small, 40 direct-коммитов в скрининге); `copilot-dev-days/appmod-workshop-java` (ai_native, 15 direct-коммитов в скрининге); `rameshreddy-adutla/gitsage` (ai_native, 5 direct-коммитов в скрининге); `Blueforce-Tech-Inc/BlueCortexCE` (ai_native, 111 direct-коммитов в скрининге); `buldiei/claude-code-session-ledger` (ai_native, 19 direct-коммитов в скрининге); `Azer-khadhraoui/ATB-Credit-Platform` (vibe_small, 7 direct-коммитов в скрининге); `Cicicrr/cc-manger` (ai_native, 6 direct-коммитов в скрининге); `Saktawdi/OpenWorktree` (ai_native, 7 direct-коммитов в скрининге); `Team-yorijori/yorijori` (vibe_small, 6 direct-коммитов в скрининге).

Принятые репозитории новая часть #026 без строк `direct_agent` в выборке (9): `hendisantika/employee-api` (vibe_small, 5 direct-коммитов в скрининге); `alexmond/jsupervisor` (vibe_small, 8 direct-коммитов в скрининге); `hendisantika/ecommerce-app1` (vibe_small, 5 direct-коммитов в скрининге); `Level-Up-Together/product-service` (vibe_small, 40 direct-коммитов в скрининге); `rameshreddy-adutla/gitsage` (ai_native, 5 direct-коммитов в скрининге); `buldiei/claude-code-session-ledger` (ai_native, 19 direct-коммитов в скрининге); `Cicicrr/cc-manger` (ai_native, 6 direct-коммитов в скрининге); `Saktawdi/OpenWorktree` (ai_native, 7 direct-коммитов в скрининге); `Team-yorijori/yorijori` (vibe_small, 6 direct-коммитов в скрининге).

### Описательно: все 2901 строк экспорта по ролям (без плотностей и моделей)

| Язык | Роль | Строк | Репоз. | Своих строк | new_gross swallowed | new_gross deep_if | scc_new |
|---|---|---:|---:|---:|---:|---:|---:|
| java | direct_agent | 1396 | 143 | 376706 | 372 | 180 | 8 |
| java | inferred_agent | 386 | 51 | 244337 | 54 | 89 | 3 |
| java | human_proxy | 1119 | 91 | 209282 | 105 | 138 | 3 |

Эти строки не входят в канонический экспорт и модели #018: основной срез — только `direct_agent`; `inferred_agent` и `human_proxy` не смешиваются с ним.

### Правки на месте (`edited_in_place`)

| Срез | Строки | Вид | Новых вхождений | `edited_in_place` | Доля | Репозиториев |
|---|---|---|---:|---:|---:|---:|
| объединённая #025+#026 | все строки | `swallowed_error` | 372 | 19 | 5.1% | 10 |
| объединённая #025+#026 | все строки | `deep_if` | 180 | 29 | 16.1% | 13 |
| объединённая #025+#026 | строки модели | `swallowed_error` | 332 | 19 | 5.7% | 10 |
| объединённая #025+#026 | строки модели | `deep_if` | 154 | 29 | 18.8% | 13 |
| новая часть #026 | все строки | `swallowed_error` | 177 | 14 | 7.9% | 7 |
| новая часть #026 | все строки | `deep_if` | 110 | 28 | 25.5% | 12 |
| новая часть #026 | строки модели | `swallowed_error` | 165 | 14 | 8.5% | 7 |
| новая часть #026 | строки модели | `deep_if` | 90 | 28 | 31.1% | 12 |

Правило механическое, ручной разметки для Java нет; `dep_cycle` не покрыт.

### Sparse-клетки и исходы

| Срез | Исход A | Событий | Репоз. | Sparse исход | Клетка B→A: событий / репоз. | Sparse клетки |
|---|---|---:|---:|---|---|---|
| объединённая #025+#026 | `swallowed_error` | 372 | 36 | нет | `deep_if` 150 / 11; `dep_cycle` 1 / 1; `swallowed_error` 265 / 20 | `dep_cycle` |
| объединённая #025+#026 | `deep_if` | 180 | 37 | нет | `deep_if` 102 / 22; `dep_cycle` 22 / 5; `swallowed_error` 78 / 16 | нет |
| объединённая #025+#026 | `dep_cycle` | 8 | 4 | да | `deep_if` 0 / 0; `dep_cycle` 6 / 3; `swallowed_error` 0 / 0 | `deep_if`, `dep_cycle`, `swallowed_error` |
| новая часть #026 | `swallowed_error` | 177 | 25 | нет | `deep_if` 48 / 6; `dep_cycle` 1 / 1; `swallowed_error` 130 / 12 | `dep_cycle` |
| новая часть #026 | `deep_if` | 110 | 24 | нет | `deep_if` 75 / 15; `dep_cycle` 22 / 5; `swallowed_error` 56 / 11 | нет |
| новая часть #026 | `dep_cycle` | 8 | 4 | да | `deep_if` 0 / 0; `dep_cycle` 6 / 3; `swallowed_error` 0 / 0 | `deep_if`, `dep_cycle`, `swallowed_error` |

## Оценки

Модели: условная пуассоновская FE внутри репозитория (#018; условие по сумме событий репозитория), offset и ковариаты как выше, доза `log1p`; проверка Мундлака — NB2 GEE #004 с отклонением и средней репозитория; бутстреп по репозиториям B=1000, seed=20261219; плацебо — перестановка контекста внутри репозитория, B=1000, seed=20261220. Основной анализ — объединённая выборка #025+#026; новая часть #026 — отдельная предзарегистрированная чувствительность (квартили дозы считаются внутри каждого среза). Квартили `D`: объединённая Q1(D) 0.000, Q3(D) 0.261; новая часть Q1(D) 0.000, Q3(D) 0.659.

### Общая часть: FE и плацебо

| Срез | n | Репоз. | Эффективных репоз. | Событий | Q1(D) | Q3(D) | Q3−Q1 | β_D | RR [95% ДИ] | Вердикт | Неудач бутстрепа | Плацебо: медиана [95% интервал], проходит |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|
| объединённая #025+#026, основная | 1238 | 140 | 53 | 494 | 0.000 | 0.261 | 0.261 | 0.329 | 1.09 [1.05; 1.18] | эффекта нет | 0 | 1.00 [0.96; 1.05], проходит: да; неудач 0 |
| объединённая #025+#026, без правок на месте | 1238 | 140 | 49 | 446 | 0.000 | 0.261 | 0.261 | 0.189 | 1.05 [0.99; 1.10] | эффекта нет | 0 | 1.00 [0.95; 1.05], проходит: нет; неудач 0 |
| новая часть #026, основная | 742 | 90 | 36 | 263 | 0.000 | 0.659 | 0.659 | 0.213 | 1.15 [1.00; 1.54] | не различается | 0 | 1.00 [0.86; 1.16], проходит: нет; неудач 0 |
| новая часть #026, без правок на месте | 742 | 90 | 33 | 221 | 0.000 | 0.659 | 0.659 | -0.005 | 1.00 [0.73; 1.10] | не различается | 0 | 1.01 [0.84; 1.19], проходит: нет; неудач 0 |

### Общая часть: проверка Мундлака

| Срез | β внутри | RR_внутри [95% ДИ] | Вердикт | β между | RR_между [95% ДИ] | Вердикт | θ | Неудач |
|---|---:|---|---:|---:|---|---:|---:|---:|
| объединённая #025+#026, основная | 0.467 | 1.13 — | — | 1.436 | 1.46 — | — | 5.42 | 67 |
| объединённая #025+#026, без правок на месте | 0.307 | 1.08 — | — | 1.498 | 1.48 — | — | 4.39 | 26 |
| новая часть #026, основная | 0.349 | 1.26 — | — | 1.443 | 2.59 — | — | 9.19 | 37 |
| новая часть #026, без правок на месте | 0.074 | 1.05 — | — | 1.557 | 2.79 — | — | 7.86 | 37 |

Мундлак (объединённая #025+#026, основная): 67/1000 неудачных подгонок бутстрепа > 2,5 %, поэтому ДИ и вердикты не публикуются; точечные RR приведены.

Мундлак (объединённая #025+#026, без правок на месте): 26/1000 неудачных подгонок бутстрепа > 2,5 %, поэтому ДИ и вердикты не публикуются; точечные RR приведены.

Мундлак (новая часть #026, основная): 37/1000 неудачных подгонок бутстрепа > 2,5 %, поэтому ДИ и вердикты не публикуются; точечные RR приведены.

Мундлак (новая часть #026, без правок на месте): 37/1000 неудачных подгонок бутстрепа > 2,5 %, поэтому ДИ и вердикты не публикуются; точечные RR приведены.

Формальный вердикт «эффекта нет» (объединённая #025+#026, основная): 95% ДИ [1.05; 1.18] целиком внутри полосы эквивалентности [0.80; 1.25], поэтому код `fit_mimicry.effect_verdict` отдаёт `no_effect` приоритетно, хотя нижняя граница выше 1; это малый эффект в пределах полосы, а не подтверждение роста.

### Видовая часть (двухвидовая модель `swallowed_error` + `deep_if`; `dep_cycle` не входит)

объединённая #025+#026: `swallowed_error` 372 событий / 36 репоз.; `deep_if` 180 / 37; `dep_cycle` 8 / 4 (density_dep_cycle>0 у 37 строк модели; Java-циклы пакетов считаются как в #020, для Go не строятся).
новая часть #026: `swallowed_error` 177 событий / 25 репоз.; `deep_if` 110 / 24; `dep_cycle` 8 / 4 (density_dep_cycle>0 у 30 строк модели; Java-циклы пакетов считаются как в #020, для Go не строятся).

Правило #004/#018: исход sparse при <20 событиях или <10 репозиториях; клетка (контекст B, исход A) sparse при <10 событиях A у коммитов с `d_iB>0` или <5 репозиториях. Двухвидовая модель оценена для обоих видов; контраст Δ_A — диагональ против единственного соседа `deep_if`; eligibility вердикта проверяется по трём предзаданным контекстам.

| Срез | Вид A | Событий | β→A swallowed | β→A deep_if | Δ_A | RR_A [95% ДИ] | p напр. | p Holm | Вердикт | Клетки sparse | Плацебо: медиана [95% интервал], проходит |
|---|---|---:|---:|---:|---:|---|---:|---:|---|---|---|
| объединённая #025+#026, основная | `swallowed_error` | 332 | 0.337 | -0.233 | 0.570 | 1.77 [0.97; 4.24] | 0.028 | 0.084 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 1.02 [0.61; 1.70], проходит: да; неудач 0 |
| объединённая #025+#026, основная | `deep_if` | 154 | 0.114 | 0.819 | 0.704 | 2.02 [1.01; 3.90] | 0.024 | 0.072 | рост (eligible=True) | нет | 0.97 [0.49; 1.84], проходит: да; неудач 0 |
| объединённая #025+#026, без правок на месте | `swallowed_error` | 313 | 0.254 | -0.224 | 0.478 | 1.61 [0.81; 4.18] | 0.092 | 0.276 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 1.03 [0.59; 1.70], проходит: нет; неудач 0 |
| объединённая #025+#026, без правок на месте | `deep_if` | 125 | 0.083 | 0.493 | 0.410 | 1.51 [0.76; 2.77] | 0.117 | 0.351 | не различается (eligible=True) | нет | 0.96 [0.44; 2.07], проходит: нет; неудач 0 |
| новая часть #026, основная | `swallowed_error` | 165 | 0.159 | -0.419 | 0.578 | 1.78 [0.81; 8.17] | 0.053 | 0.159 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 1.02 [0.60; 1.79], проходит: нет; неудач 0 |
| новая часть #026, основная | `deep_if` | 90 | 0.539 | 1.068 | 0.529 | 1.70 [0.59; 5.68] | 0.166 | 0.498 | не различается (eligible=True) | нет | 0.99 [0.39; 2.40], проходит: нет; неудач 0 |
| новая часть #026, без правок на месте | `swallowed_error` | 151 | 0.077 | -0.335 | 0.413 | 1.51 [0.52; 8.20] | 0.187 | 0.561 | — (клетки sparse: `dep_cycle`) | `dep_cycle` | 1.02 [0.58; 1.90], проходит: нет; неудач 0 |
| новая часть #026, без правок на месте | `deep_if` | 62 | 0.164 | 0.135 | -0.029 | 0.97 [0.30; 2.06] | 0.418 | 1.000 | не различается (eligible=True) | нет | 1.01 [0.34; 2.81], проходит: нет; неудач 0 |

`deep_if` (объединённая #025+#026, основная): формальный вердикт «рост» по 95% ДИ и eligibility, но p Holm=0.072 > 0,05 — по Holm-поправке контраст не значим.

#### Мундлак по видам (двухвидовая модель, описательно)

| Срез | Вид A | beta внутри swallowed | beta внутри deep_if | Δ внутри | RR внутри [95% ДИ] | beta между swallowed | beta между deep_if | Δ между | RR между [95% ДИ] | θ | Неудач |
|---|---|---|---:|---:|---:|---|---:|---:|---:|---|---:|---:|
| объединённая #025+#026, основная | `swallowed_error` | 0.652 | -0.293 | 0.945 | 2.57 — | 1.792 | 0.726 | 1.066 | 2.90 — | 1.54 | 114 |
| объединённая #025+#026, основная | `deep_if` | 0.146 | 1.096 | 0.950 | 2.59 [1.33; 5.16] | 0.262 | 2.320 | 2.059 | 7.84 [1.70; 29.15] | 0.69 | 18 |
| объединённая #025+#026, без правок на месте | `swallowed_error` | 0.519 | -0.299 | 0.818 | 2.27 — | 1.835 | 0.982 | 0.852 | 2.34 — | 1.36 | 115 |
| объединённая #025+#026, без правок на месте | `deep_if` | 0.151 | 0.765 | 0.614 | 1.85 — | 0.385 | 2.367 | 1.981 | 7.25 — | 0.53 | 27 |
| новая часть #026, основная | `swallowed_error` | 0.290 | -0.396 | 0.687 | 1.99 — | 1.892 | 1.284 | 0.608 | 1.84 — | 10.62 | 102 |
| новая часть #026, основная | `deep_if` | 0.400 | 1.366 | 0.966 | 2.63 [0.85; 5.47] | -0.062 | 1.114 | 1.176 | 3.24 [0.70; 19.63] | 1.64 | 9 |
| новая часть #026, без правок на месте | `swallowed_error` | 0.169 | -0.365 | 0.534 | 1.71 — | 1.929 | 1.479 | 0.449 | 1.57 — | 7.71 | 52 |
| новая часть #026, без правок на месте | `deep_if` | 0.266 | 0.597 | 0.331 | 1.39 [0.38; 2.73] | 0.061 | 1.361 | 1.299 | 3.67 [0.65; 28.35] | 1.05 | 22 |


## Сравнение с #024, #025 и волной 1

| Выборка | Срез | Общая часть RR [95% ДИ] | Вердикт | `swallowed_error` RR [95% ДИ] | `deep_if` RR [95% ДИ] | `dep_cycle` |
|---|---|---|---|---|---|---|
| #024 Java (n=454, репоз. 44, соб. 262) | основная | 0.76 [0.31; 1.93] | не различается | 0.56 [0.18; 3.66] | 0.51 [0.02; 1.76] | sparse (5 соб./5 реп.) |
| #024 Java (n=454, репоз. 44, соб. 240) | без правок на месте | 0.55 [0.17; 1.60] | не различается | 0.43 [0.09; 2.03] | 0.47 [0.02; 1.69] | sparse (5 соб./5 реп.) |
| #025 Java (n=496, репоз. 50, соб. 231) | основная | 1.00 [1.00; 1.00] (вырожден) | не оценивается (Q3−Q1=0) | 2.48 [1.10; 597497.26] | 2.14 [0.83; 61.04] | sparse (0 соб./0 реп.) |
| #025 Java (n=496, репоз. 50, соб. 225) | без правок на месте | 1.00 [1.00; 1.00] (вырожден) | не оценивается (Q3−Q1=0) | 2.63 [0.76; 262679281474604.75] | 1.90 [0.82; 61.04] | sparse (0 соб./0 реп.) |
| **#026 объединённая #025+#026** (n=1238, репоз. 140, соб. 494) | основная | 1.09 [1.05; 1.18] | эффекта нет | 1.77 [0.97; 4.24] | 2.02 [1.01; 3.90] | sparse (8 соб./4 реп.) |
| **#026 объединённая #025+#026** (n=1238, репоз. 140, соб. 446) | без правок на месте | 1.05 [0.99; 1.10] | эффекта нет | 1.61 [0.81; 4.18] | 1.51 [0.76; 2.77] | sparse (8 соб./4 реп.) |
| **#026 новая часть #026** (n=742, репоз. 90, соб. 263) | основная | 1.15 [1.00; 1.54] | не различается | 1.78 [0.81; 8.17] | 1.70 [0.59; 5.68] | sparse (8 соб./4 реп.) |
| **#026 новая часть #026** (n=742, репоз. 90, соб. 221) | без правок на месте | 1.00 [0.73; 1.10] | не различается | 1.51 [0.52; 8.20] | 0.97 [0.30; 2.06] | sparse (8 соб./4 реп.) |
| Волна 1 main, все языки (n=4992, репоз. 441, соб. 2949) | основная | 2.38 [1.91; 3.06] | рост | 3.02 [2.09; 4.92] | 1.73 [1.27; 2.50] | 0.85 [0.07; 4.53] |
| Волна 1 main, все языки (n=4992, репоз. 441, соб. 2495) | без правок на месте | 2.02 [1.61; 2.63] | рост | 2.70 [1.85; 4.34] | 1.54 [1.15; 2.22] | 0.85 [0.07; 4.53] |
| Волна 1 holdout, все языки (n=1224, репоз. 116, соб. 1171) | основная | 2.01 [1.45; 2.83] | рост | 2.31 [1.43; 4.09] | 0.97 [0.40; 2.21] | sparse (6 соб./5 реп.) |
| Волна 1 holdout, все языки (n=1224, репоз. 116, соб. 944) | без правок на месте | 1.71 [1.23; 2.40] | рост | 2.16 [1.32; 4.50] | 1.06 [0.49; 2.21] | sparse (6 соб./5 реп.) |


- Общая часть (основная): #024 Java RR 0.76 [0.31; 1.93] (не различается, p=—); #025 Java RR 1.00 [1.00; 1.00] (не оценивается: Q3−Q1=0); #026 объединённая #025+#026 RR 1.09 [1.05; 1.18] (эффекта нет, p=—), плацебо проходит; #026 новая часть #026 RR 1.15 [1.00; 1.54] (не различается, p=—), плацебо не проходит; волна 1 (все языки) RR 2.38 [1.91; 3.06] (рост, p=—).
- Общая часть (без правок на месте): #024 Java RR 0.55 [0.17; 1.60] (не различается, p=—); #025 Java RR 1.00 [1.00; 1.00] (не оценивается: Q3−Q1=0); #026 объединённая #025+#026 RR 1.05 [0.99; 1.10] (эффекта нет, p=—), плацебо не проходит; #026 новая часть #026 RR 1.00 [0.73; 1.10] (не различается, p=—), плацебо не проходит; волна 1 (все языки) RR 2.02 [1.61; 2.63] (рост, p=—).
- Мундлак по общей части (объединённая #025+#026, основная): внутри 1.13 — (—), между 1.46 — (—), θ=5.42.
- Мундлак по общей части (новая часть #026, основная): внутри 1.26 — (—), между 2.59 — (—), θ=9.19.
- `swallowed_error`: #024 Java RR 0.56 [0.18; 3.66] (не различается, p=0.212); #025 Java RR 2.48 [1.10; 597497.26] (—, p=0.018); #026 объединённая #025+#026 основная: RR 1.77 [0.97; 4.24] (—, p=0.028); #026 объединённая #025+#026 без правок: RR 1.61 [0.81; 4.18] (—, p=0.092); #026 новая часть #026 основная: RR 1.78 [0.81; 8.17] (—, p=0.053); #026 новая часть #026 без правок: RR 1.51 [0.52; 8.20] (—, p=0.187); волна 1 RR 3.02 [2.09; 4.92] (рост, p=0.000).
- `deep_if`: #024 Java RR 0.51 [0.02; 1.76] (—, p=0.180); #025 Java RR 2.14 [0.83; 61.04] (—, p=0.041); #026 объединённая #025+#026 основная: RR 2.02 [1.01; 3.90] (рост, p=0.024); #026 объединённая #025+#026 без правок: RR 1.51 [0.76; 2.77] (не различается, p=0.117); #026 новая часть #026 основная: RR 1.70 [0.59; 5.68] (не различается, p=0.166); #026 новая часть #026 без правок: RR 0.97 [0.30; 2.06] (не различается, p=0.418); волна 1 RR 1.73 [1.27; 2.50] (рост, p=0.000).
- `dep_cycle` (объединённая #025+#026): 8 событий / 4 репоз. в модели (sparse при порогах >=20 событий и >=10 репозиториев); у Go не строится (#020); модель исхода не оценивается.
- `dep_cycle` (новая часть #026): 8 событий / 4 репоз. в модели (sparse при порогах >=20 событий и >=10 репозиториев); у Go не строится (#020); модель исхода не оценивается.
- Объём: суммарно принято 156 репозиториев при 2000 попытках; новых слотов пройдено 1200 из 1200 (правило остановки: пройти все 1200 новых слотов (2000 попыток суммарно)). В модели 140 репозиториев (новая часть — 90).

## Независимая сверка

| Срез | Оценка | Основной RR [95% ДИ] (неудач) | Независимый RR [95% ДИ] (неудач, seed 20261220) | Точечное совпадение |
|---|---|---|---|---|
| объединённая #025+#026, основная | общая часть: 1.09 [1.05; 1.18] (неудач 0) | 1.09 [1.05; 1.18] (неудач 0) | да |
| объединённая #025+#026, основная | `swallowed_error` (2 вида, описательно): 1.77 [0.97; 4.24] (неудач 0) | 1.77 [0.99; 4.05] (неудач 0) | да |
| объединённая #025+#026, основная | `deep_if` (2 вида, описательно): 2.02 [1.01; 3.90] (неудач 0) | 2.02 [0.99; 3.91] (неудач 0) | да |
| объединённая #025+#026, без правок на месте | общая часть: 1.05 [0.99; 1.10] (неудач 0) | 1.05 [1.00; 1.11] (неудач 0) | да |
| объединённая #025+#026, без правок на месте | `swallowed_error` (2 вида, описательно): 1.61 [0.81; 4.18] (неудач 0) | 1.61 [0.79; 4.00] (неудач 0) | да |
| объединённая #025+#026, без правок на месте | `deep_if` (2 вида, описательно): 1.51 [0.76; 2.77] (неудач 0) | 1.51 [0.74; 2.71] (неудач 0) | да |
| новая часть #026, основная | общая часть: 1.15 [1.00; 1.54] (неудач 0) | 1.15 [0.99; 1.51] (неудач 0) | да |
| новая часть #026, основная | `swallowed_error` (2 вида, описательно): 1.78 [0.81; 8.17] (неудач 0) | 1.78 [0.89; 7.79] (неудач 0) | да |
| новая часть #026, основная | `deep_if` (2 вида, описательно): 1.70 [0.59; 5.68] (неудач 0) | 1.70 [0.65; 5.24] (неудач 0) | да |
| новая часть #026, без правок на месте | общая часть: 1.00 [0.73; 1.10] (неудач 0) | 1.00 [0.73; 1.08] (неудач 0) | да |
| новая часть #026, без правок на месте | `swallowed_error` (2 вида, описательно): 1.51 [0.52; 8.20] (неудач 0) | 1.51 [0.63; 7.30] (неудач 0) | да |
| новая часть #026, без правок на месте | `deep_if` (2 вида, описательно): 0.97 [0.30; 2.06] (неудач 0) | 0.97 [0.33; 2.23] (неудач 0) | да |

Точечные оценки независимой реализации (numpy, профилирование перехватов репозиториев, seed бутстрепа 20261220) совпали с основным расчётом: объединённая — 6 из 6; новая часть — 6 из 6. ДИ отличаются из-за другого seed и генератора ресэмплинга.

## Ограничения

- Объём: в объединённом каноническом экспорте 1396 строк `direct_agent` в 143 репозиториях; после исключения 158 строк с `touched_loc=0` в модели 1238 строк / 140 репозиториев / 494 событий общей части. Новая часть #026: 852 строк в 91 репозиториях, в модели 742 строк / 90 репозиториев / 263 событий.  Когорты всех принятых: ai_native 53, vibe_small 99, young_other 4. Попыток скрининга 2000, принято 156, отклонено 1787 (insufficient_agent_commits 1770, low_own_loc 8, not_application 9), clone_failed 57.
- Правило остановки: пройти все 1200 новых слотов (2000 попыток суммарно); суммарно принято 156 при 2000 попытках (новых слотов 1200/1200); ручного добора не было. Ориентир 130–150 превышен на 6: ранняя остановка при 150 не сработала, поскольку цикл считал только `status='accepted'` до `select` (новые принятые имеют `status='screened'`); план пройден целиком, все принятые из завершённых батчей вошли в выборку.
- Общая часть (объединённая #025+#026): Q1(D)=0.000, Q3(D)=0.261, Q3−Q1=0.261; RR 1.09 [1.05; 1.18]; плацебо проходит.
- Общая часть (новая часть #026): Q1(D)=0.000, Q3(D)=0.659, Q3−Q1=0.659; RR 1.15 [1.00; 1.54]; плацебо не проходит.
- Видовая часть (объединённая #025+#026): `dep_cycle` — 8 событий / 4 репоз. (sparse); двухвидовая модель сравнивает диагональ только с `deep_if`; клетки `dep_cycle` остаются sparse при порогах #004. Для Java циклы пакетов считаются как в #020.
- Видовая часть (новая часть #026): `dep_cycle` — 8 событий / 4 репоз. (sparse); двухвидовая модель сравнивает диагональ только с `deep_if`; клетки `dep_cycle` остаются sparse при порогах #004. Для Java циклы пакетов считаются как в #020.
- `edited_in_place` (объединённая) — механическое правило #018, ручной разметки для Java нет; в модели снято `swallowed_error` 19/332, `deep_if` 29/154; `dep_cycle` правилом не покрыт и в чувствительности не меняется.
- `edited_in_place` (новая часть) — механическое правило #018, ручной разметки для Java нет; в модели снято `swallowed_error` 14/165, `deep_if` 28/90; `dep_cycle` правилом не покрыт и в чувствительности не меняется.
- Парсер/owncode: объединённая выборка — проверено 156 из 156 принятых, `parse_errors` 0, `syntactic_errors` 98, пропавших blob-ов 0, сверка с `screen_bundle` 155/156. Новая часть: проверено 100 из 100, сверка с `screen_bundle` 99/100, `parse_errors` 0, `syntactic_errors` 77. Это проверка извлечения, а не семантической точности видов долга; человеческой разметки для Java нет.
- Диск: `tmp/wave7_026` 0.682 GiB; общий бюджет 12.960 / 20.000 GiB. Платные вызовы и LLM не использовались; сеть — только git для клонов; `data/annotations/*`, `data/corpora/wave1`, `data/catalog`, `data/cache`, `tmp/wave4_021`, `tmp/wave5_024`, `tmp/wave5_023`, `tmp/wave6_025` не изменялись.

## Команды повтора

```bash
cd /home/localadm/projects/arch-mimicry
PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python
export PYTHONPATH=src
# 0. Копия каталога и клонов #025 (клоны #025 читаются только из копии)
cp -a tmp/wave6_025 tmp/wave7_026
# 1. План java_random_026: следующие 1200 слотов плана #025 (ранги 801..2000, батчи 9..20)
$PY scripts/java_random_sample.py plan --config configs/java_random_026.yaml \
  --project-root /home/localadm/projects/arch-mimicry \
  --frame tmp/wave7_026/frame/frame_repos.csv \
  --expected-frame-sha256 46b097dc9b3a76ebfbf2204932465fa05ea86299fc8276cdafca9ec7b255d1c5 \
  --existing-plan-csv tmp/wave6_025/plan/screening_plan.csv \
  --expected-existing-plan-sha256 6932ead4790b34e2392622b38a8c40a479aa0f30f2af4102c0045c28c9bb71ad \
  --continued-from-plan java_random_025 --plan-name java_random_026 --task 026 \
  --batches 12 --batch-size 100 --target-slots 90 --general-slots 10 \
  --target-accepted 150 --max-attempts 2000 \
  --out-dir tmp/wave7_026/plan_026 --compact-dir data/discovery/java_random_extended_2026-12-20
# 2. Скрининг новых слотов батчами по 100 (остановка после батча при сумме принятых >= 150)
$PY -m archmimicry --config configs/java_random_026.yaml screen --limit 100 --workers 16 --plan java_random_026
$PY -m archmimicry --config configs/java_random_026.yaml screen --limit 100 --workers 16 --plan java_random_026
$PY -m archmimicry --config configs/java_random_026.yaml screen --limit 100 --workers 16 --plan java_random_026
$PY -m archmimicry --config configs/java_random_026.yaml screen --limit 100 --workers 16 --plan java_random_026
$PY -m archmimicry --config configs/java_random_026.yaml screen --limit 100 --workers 16 --plan java_random_026
$PY -m archmimicry --config configs/java_random_026.yaml screen --limit 100 --workers 16 --plan java_random_026
$PY -m archmimicry --config configs/java_random_026.yaml screen --limit 100 --workers 16 --plan java_random_026
$PY -m archmimicry --config configs/java_random_026.yaml screen --limit 100 --workers 16 --plan java_random_026
$PY -m archmimicry --config configs/java_random_026.yaml screen --limit 100 --workers 16 --plan java_random_026
$PY -m archmimicry --config configs/java_random_026.yaml screen --limit 100 --workers 16 --plan java_random_026
$PY -m archmimicry --config configs/java_random_026.yaml screen --limit 100 --workers 16 --plan java_random_026
$PY -m archmimicry --config configs/java_random_026.yaml screen --limit 100 --workers 16 --plan java_random_026
$PY -m archmimicry --config configs/java_random_026.yaml select
$PY -m archmimicry --config configs/java_random_026.yaml sample --workers 10
$PY -m archmimicry --config configs/java_random_026.yaml export
cp tmp/wave7_026/samples/java_random_026_manifest.json \
  data/discovery/java_random_extended_2026-12-20/java_random_026_manifest.json
# 3. Канонический экспорт объединённой выборки #025+#026
$PY scripts/wave1_canonical.py \
  --export tmp/wave7_026/exports/commit_samples.csv \
  --db tmp/wave7_026/catalog.sqlite \
  --cache tmp/wave7_026/cache/repos \
  --manifest data/discovery/java_random_extended_2026-12-20/java_random_026_manifest.json \
  --repos tmp/wave7_026/exports/accepted_candidates.csv \
  --config configs/java_random_026.yaml --workers 10 \
  --out data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv \
  --summary tmp/wave7_026/canonical_build_summary.json
# 3b. Повторная сборка для детерминизма
$PY scripts/wave1_canonical.py \
  --export tmp/wave7_026/exports/commit_samples.csv --db tmp/wave7_026/catalog.sqlite \
  --cache tmp/wave7_026/cache/repos \
  --manifest data/discovery/java_random_extended_2026-12-20/java_random_026_manifest.json \
  --repos tmp/wave7_026/exports/accepted_candidates.csv --config configs/java_random_026.yaml \
  --workers 10 --out tmp/wave7_026/repeat_commit_samples_canonical.csv \
  --summary tmp/wave7_026/repeat_canonical_build_summary.json && \
  sha256sum data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv \
  tmp/wave7_026/repeat_commit_samples_canonical.csv
# 4. edited_in_place по правилу #018
$PY scripts/edited_in_place.py \
  --canonical data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv \
  --repos tmp/wave7_026/exports/accepted_candidates.csv \
  --cache tmp/wave7_026/cache/repos --config configs/java_random_026.yaml \
  --out-dir tmp/wave7_026/edited_in_place \
  --out-counts data/mimicry/java_random_extended_2026-12-20_edited_in_place.csv --workers 10
# 5. Проверка парсера/owncode
$PY scripts/go_java_parser_check.py \
  --db tmp/wave7_026/catalog.sqlite --cache tmp/wave7_026/cache/repos \
  --repos tmp/wave7_026/exports/accepted_candidates.csv \
  --config configs/java_random_026.yaml --workers 10 \
  --out-json data/mimicry/java_random_extended_2026-12-20_parser_check.json \
  --out-csv data/mimicry/java_random_extended_2026-12-20_parser_check.csv
# 6. Независимый пересчёт: объединённая выборка и новая часть #026
python3 scripts/verify_go_java_mimicry.py \
  --canonical data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv \
  --edited-counts data/mimicry/java_random_extended_2026-12-20_edited_in_place.csv \
  --boot 1000 --seed 20261220 \
  --out-json data/mimicry/java_random_extended_2026-12-20_verify.json
python3 scripts/verify_go_java_mimicry.py \
  --canonical data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv \
  --edited-counts data/mimicry/java_random_extended_2026-12-20_edited_in_place.csv \
  --plan-csv data/discovery/java_random_extended_2026-12-20/screening_plan.csv \
  --boot 1000 --seed 20261220 \
  --out-json data/mimicry/java_random_extended_2026-12-20_verify_new.json
# 7. Основной расчёт и отчёт (объединённая выборка и чувствительность новой части)
$PY scripts/java_random_extended_mimicry_report.py \
  --canonical data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv \
  --edited-counts data/mimicry/java_random_extended_2026-12-20_edited_in_place.csv \
  --new-plan-csv data/discovery/java_random_extended_2026-12-20/screening_plan.csv \
  --rebuild-canonical tmp/wave7_026/repeat_commit_samples_canonical.csv \
  --source-export tmp/wave7_026/exports/commit_samples.csv \
  --frame-summary data/discovery/java_random_2026-12-20/frame_summary.json \
  --plan-summary-025 data/discovery/java_random_2026-12-20/plan_summary.json \
  --plan-summary-026 data/discovery/java_random_extended_2026-12-20/plan_summary.json \
  --parser-check-json data/mimicry/java_random_extended_2026-12-20_parser_check.json \
  --parser-check-csv data/mimicry/java_random_extended_2026-12-20_parser_check.csv \
  --verification-json data/mimicry/java_random_extended_2026-12-20_verify.json \
  --new-verification-json data/mimicry/java_random_extended_2026-12-20_verify_new.json \
  --old-summary data/mimicry/java_random_2026-12-20_summary.json \
  --base-summary data/mimicry/go_java_expanded_2026-12-20_summary.json \
  --wave1-summary data/mimicry/within_repo_2026-12-20_main_summary_overrides.json \
  --wave1-holdout-summary data/mimicry/within_repo_2026-12-20_holdout_summary.json \
  --config configs/java_random_026.yaml --project-root /home/localadm/projects/arch-mimicry \
  --catalog-db tmp/wave7_026/catalog.sqlite \
  --accepted-candidates tmp/wave7_026/exports/accepted_candidates.csv \
  --manifest data/discovery/java_random_extended_2026-12-20/java_random_026_manifest.json \
  --date 2026-12-20 --boot 1000 --placebo-replicates 1000 \
  --seed 20261219 --placebo-seed 20261220 --workers 10 \
  --expected-sha c55d2849da768b25a09424947aa259c145c00574014f919c962bcc2a339856b5 \
  --expected-counts-sha 9b6be5ea5563c0d7bcb0eb226d3f593a405b9a73b7e7d8a96e809479d6bc1ea5 \
  --summary-json data/mimicry/java_random_extended_2026-12-20_summary.json \
  --models-csv data/mimicry/java_random_extended_2026-12-20_models.csv \
  --sparse-csv data/mimicry/java_random_extended_2026-12-20_sparse_cells.csv \
  --out-md reports/mimicry/java_random_sample_mimicry_extended_2026-12-20.md
TMPDIR=/home/localadm/projects/arch-mimicry/tmp/026_pytest_tmp $PY -m pytest -q
```

В работе шаги конвейера запускались из worktree драйвером, заменявшим `cfg.root` на `/home/localadm/projects/arch-mimicry`, как в #021/#024/#025; команды выше — эквивалент из основного клона после слияния. Входные sha256: канонический экспорт `c55d2849da768b25a09424947aa259c145c00574014f919c962bcc2a339856b5`; счётчики `edited_in_place` `9b6be5ea5563c0d7bcb0eb226d3f593a405b9a73b7e7d8a96e809479d6bc1ea5`.
