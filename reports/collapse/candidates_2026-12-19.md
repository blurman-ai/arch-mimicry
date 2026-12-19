# Кандидаты архитектурного коллапса — 2026-12-19

**Ограничения данных (противоречие постановки и данных).** В замороженном пилоте #001 85 принятых репозиториев с клонами; у 74 из 85 это shallow-клоны (`--shallow-since`, окно 2025-12-18…2026-12-18, от 1 до 6 границ), у 11 история начинается с создания внутри окна. Blobs большинства исторических коммитов в клоне не скачаны (blobless partial clone; в клоне есть файлы HEAD и blob'ы выборочных коммитов #001): тренд связности импортов по снимкам из §7 постановки не измеряется; доступны путь-уровневая концентрация по трём деревьям (first/mid/HEAD), история имён/сообщений и статические сигналы только на HEAD. Когорта `archived_rewrite` (400 репозиториев) не имеет клонов, измерений и `direct_agent_commits`, а `archived=true` — исход, поэтому она не входит ни в кандидатов, ни в контроль. Токена GitHub нет (`gh auth status` не залогинен, в окружении токена нет): issue/PR-проверка шла анонимно и в этом прогоне покрыла 16 из 52 отобранных репозиториев (36 запросов — HTTP 403 rate limit); в балл этот сигнал не входил. Историческая классификация своего кода идёт по расширению `lang_group` и пути без содержимого и не ловит generated-по-содержимому: на HEAD число собственных файлов по пути и по замороженному `screen_bundle` расходится в 21 из 85 репозиториев (медиана расхождения 1 файл, максимум 10 — `nottelabs/notte`). Blobless-клон не детектирует переименования по сходству: в удалениях вычтены только пары с совпадающим basename, переименования со сменой имени остаются удалениями.

## Рабочее определение

Кандидат — репозиторий в верхнем ранге дешёвых сигналов окна; это повод для кейса, не диагноз.

Коллапсом для кейсов считаем состояние, в котором одновременно выполняются три условия:

1. **Деградация по ≥2 независимым группам проверяемых признаков**, длящаяся или повторяющаяся не менее 3 месяцев: рост доли правок существующего кода относительно нового; каскады повторных fix/revert одних и тех же собственных файлов; крупные удаления или замены собственных файлов; падение потока кодовых коммитов после пика; рост концентрации модулей или правок; текстовые свидетельства в issue/PR/релизах/сообщениях, подтверждённые чтением контекста.
2. **Связь с интенсивной агентской разработкой:** прямые агентские коммиты (`direct_agent_commits`) идут до или во время начала деградации.
3. **Альтернативные объяснения проверены и названы:** завершение продукта, плановая миграция или смена платформы, смена команды/владельца, рефакторинг без потери способности развивать, перенос или архивирование. Если объяснение покрывает всю динамику, коллапс не засчитывается.

Отбор 26 кандидатов и 26 контрастных — верхние ранги по построению; доли в этой выборке не являются распространённостью явления.

## Сигналы и источники

| Группа | Сигнал и формула | Источник | Примечание |
|---|---|---|---|
| Каскады fix/revert | `repeat_fix_count/(fix_count+1)` и `revert_count/(code_commits+1)`; fix — тема `^(fix|fixes|fixed|bugfix|hotfix)` с необязательными `(scope)`/`!` и разделителем `:`/пробел; повтор — тот же собственный файл (A/M) трогался fix-коммитом ≤14 суток назад; revert — тема `^Revert` или тело `This reverts commit` | `git log --name-status --no-renames` клона `<cache>/<id>`; роли — `AttributionClassifier` из `configs/pilot.yaml`; команда ниже | В таблицах `cascade` = `повт.fix/fix; rev` |
| Старый против нового кода | `old_level_smoothed=(old+1)/(old+new+2)`; коммиты с правкой A/M делятся пополам по порядку, `Δsm=(old2+1)/(n2+2)-(old1+1)/(n1+2)`; old/new — касания M/A собственных файлов | тот же `git log`; коммиты не-merge, без не-AI автоматизации, без diff shallow-границы | В таблицах `old` = `old_share_all`; `Δsm`; компонент — среднее рангов уровня и Δ |
| Крупные удаления | В коммите `unmatched_deleted = D_own - min-пары по basename между D_own и A_own`; берётся коммит с максимумом `unmatched_deleted`; `deletion_share=unmatched_deleted/own_files_before`; `own_files_before` — `git ls-tree -r <parent>` с тем же путь-фильтром | тот же `git log` + `git ls-tree` родителя; SHA коммита в колонке `del` | Переименования по сходству не detect; generated-по-содержимому не исключён |
| Падение активности | `peak30` — максимум числа кодовых коммитов в скользящем 30-дневном окне; `last30` — коммиты за 30 суток до cutoff `2026-12-18T18:00Z`; `drop=1-last30/peak30`; `drop_w=drop*min(1,peak30/20)` | timestamps коммитов клона + классификация ролей | Кодовый коммит = не-merge, не не-AI автоматизация, есть собственный файл; граница shallow не даёт diff |
| Концентрация структуры | HHI долей собственных файлов по первому сегменту пути: `Σ(share_top²)` в снимках first (первый коммит с собственными файлами), mid и HEAD; `ΔHHI=HHI_head-HHI_first` | `git ls-tree -r --name-only` трёх ревизий клона `<cache>/<id>` | Связность импортов по снимкам не измеряется (см. ограничения); в таблицах `HHI first→head (Δ)` |
| Концентрация правок | `top10_touch_share` — доля A/M-касаний собственных файлов на `ceil(0.1*n)` самых частых файлов; вспомогательно `multi_touch_share` | тот же `git log` | В таблицах `top10` |
| Текстовые маркеры коммитов | `strong` — regex фраз `unmaintainable`, `starting over`, `start(ing) the project/codebase/app over`, `technical/tech debt`, `spaghetti`, `tangled`, `beyond repair`, `clean slate`, `complete/full/from-scratch/architectural/massive/huge/big rewrite`, `rewrite the whole/entire/all/codebase/project/app/architecture`, `rip out`, `architectural collapse`, `rewrite everything/all`; `task` — `rewrite|rewriting|rewritten|unmaintainable|starting over|technical debt|tech debt`; считаются по всем dev-коммитам (не-merge, без не-AI автоматизации) | `git log` сообщения клона | **В балл не входит**; в таблицах `kw s/t`; SHA примеров ниже |
| Issue/PR маркеры | тот же словарь `task` по title+body последних ≤100 issue/PR репозитория | `GET https://api.github.com/repos/<owner>/<repo>/issues?state=all&per_page=100&sort=created&direction=desc` (анонимно) | **В балл не входит**; в таблицах `issue` = `маркеры/получено` или `err403`; покрытие 16/52; шум от релиз-ноутов зависимостей |
| Статические сигналы HEAD | `dep_cycle` (число циклов), `swallowed_error` и `deep_if` (occurrences) | `data/catalog/exports/measurements.jsonl`, ключ `screen_bundle` | Только состояние HEAD, тренда нет; в балл и таблицы не входят |
| Переменные контроля | `direct_agent_commits`, `own_loc`, `age_days = cutoff - created_at` | `data/catalog/exports/repos.csv` | Матчинг внутри языка по `log1p` этих трёх переменных |

Балл: внутри своего языка каждая метрика переводится в перцентиль (средний ранг, шкала 0…1); `score` — среднее шести компонент: `rework` = среднее рангов `cascade_rate` и `revert_rate`; `old_code` = среднее рангов `old_level_smoothed` и `old_share_delta_smoothed`; `deletion` = среднее рангов `deletion_share` и `log1p(unmatched_deleted)`; `activity` = ранг `activity_drop_weighted`; `struct_conc` = ранг `ΔHHI`; `change_conc` = ранг `top10_touch_share`. Ключевые слова, issue/PR и статические сигналы HEAD в балл не входят. Квоты: 12 `ts_js` + 12 `python` + 2 `cpp` = 26 кандидатов (верх рейтинга своего языка). Контрастные — 26 репозиториев из остатка того же языка, 1:1 к кандидатам, минимизируя евклидово расстояние по стандартизованным внутри языка `log1p(direct_agent_commits)`, `log1p(own_loc)`, `log1p(age_days)`; жадное назначение и 2-opt замены, tie-break по id. Отбор использует только коммиты окна ≤ `2026-12-18T18:00Z` и метаданные каталога; `archived` и будущие события не используются.

## Отбор и контроль

| Группа | Агентские коммиты, медиана (IQR) | own_loc, медиана (IQR) | Возраст, дней, медиана (IQR) | min–max агентов |
|---|---:|---:|---:|---|
| Кандидаты (26) | 101 (44–342) | 36019 (16162–134834) | 537 (419–660) | 6–6461 |
| Контрастные (26) | 88 (30–290) | 38475 (12615–71052) | 562 (408–662) | 6–2321 |

Парное расстояние в стандартизованном пространстве трёх переменных: медиана 0.81, p90 1.55, максимум 1.92 (`genesis-ai-dev/codex-editor` ↔ `microsoft/GitHub-Copilot-for-Azure`). Когорты: кандидаты `ai_native` 13, `vibe_small` 12, `ai_later` 1; контрастные — те же 13/12/1; языки в обеих группах 12/12/2. Крайние значения агентской интенсивности у кандидатов выше, поэтому по парному расстоянию матчинг не идеален; полные значения расстояний и компонент — в JSON, печатаемом командой ниже.

## Кандидаты (26)

| Пара | Репозиторий (id) | Язык / когорта | Создан | Агенты | own_loc | Балл | cascade | old | del | activity | HHI | top10 | kw s/t | issue |
|---|---|---|---|---:|---:|---:|---|---|---|---|---|---|---|---|
| ts_js:01 | [genesis-ai-dev/codex-editor](https://github.com/genesis-ai-dev/codex-editor) (739492572) | ts_js/ai_native | 2024-01-05 | 87 | 327247 | 0.761 | 69/123; rev 3 | 93%; -0.07 | 74/520 (14%) c8884a6 | 238→6; 0.97 | 0.52→0.47 (-0.06) | 0.56 | 1/5 | err403 |
| ts_js:02 | [mhibajene/hedgr-copilot](https://github.com/mhibajene/hedgr-copilot) (1016215458) | ts_js/ai_native | 2025-07-08 | 257 | 17142 | 0.753 | 14/31; rev 0 | 77%; +0.19 | 10/148 (7%) 1716fd1 | 59→0; 1.00 | 0.52→0.81 (+0.28) | 0.50 | 0/2 | 3/100 |
| ts_js:03 | [DevPedroGomes/diaria](https://github.com/DevPedroGomes/diaria) (989096719) | ts_js/vibe_small | 2025-05-23 | 44 | 26797 | 0.718 | 9/17; rev 0 | 82%; +0.16 | 15/57 (26%) 1526d93 | 57→6; 0.89 | 0.50→0.51 (+0.00) | 0.40 | 0/2 | err403 |
| ts_js:04 | [chaterm/Chaterm](https://github.com/chaterm/Chaterm) (965885460) | ts_js/ai_native | 2025-04-14 | 63 | 145404 | 0.704 | 117/236; rev 0 | 92%; -0.04 | 16/277 (6%) e9ac03a | 153→64; 0.58 | 0.96→0.98 (+0.02) | 0.65 | 0/1 | err403 |
| ts_js:05 | [omnidotdev/runa-app](https://github.com/omnidotdev/runa-app) (980411212) | ts_js/vibe_small | 2025-05-09 | 16 | 28360 | 0.651 | 111/231; rev 8 | 88%; -0.02 | 12/254 (5%) eefed69 | 108→27; 0.75 | 1.00→0.99 (-0.01) | 0.39 | 0/1 | err403 |
| ts_js:06 | [jurczykpawel/sellf](https://github.com/jurczykpawel/sellf) (1026281093) | ts_js/vibe_small | 2025-07-25 | 2010 | 131310 | 0.647 | 750/1023; rev 2 | 87%; +0.00 | 17/490 (3%) e04780c | 441→346; 0.22 | 0.96→1.00 (+0.04) | 0.42 | 4/28 | 18/100 |
| ts_js:07 | [thasegawadesign/hasegawatatsuya.com](https://github.com/thasegawadesign/hasegawatatsuya.com) (867897532) | ts_js/vibe_small | 2024-10-05 | 153 | 13221 | 0.643 | 88/156; rev 1 | 89%; +0.06 | 3/66 (5%) 93d0dc4 | 107→51; 0.52 | 1.00→0.96 (-0.04) | 0.49 | 0/0 | err403 |
| ts_js:08 | [integry/propr](https://github.com/integry/propr) (989037215) | ts_js/ai_native | 2025-05-23 | 6461 | 524245 | 0.638 | 952/1211; rev 6 | 87%; -0.03 | 15/1920 (1%) d1c9a0d | 1212→1015; 0.16 | 0.38→0.40 (+0.02) | 0.51 | 4/112 | err403 |
| ts_js:09 | [upstash/context7](https://github.com/upstash/context7) (955620917) | ts_js/ai_native | 2025-03-26 | 30 | 21375 | 0.614 | 21/58; rev 1 | 84%; +0.05 | 7/92 (8%) 94cdfb1 | 63→52; 0.17 | 1.00→1.00 (+0.00) | 0.48 | 0/4 | err403 |
| ts_js:10 | [chatboxai/chatbox](https://github.com/chatboxai/chatbox) (610260322) | ts_js/ai_later | 2023-03-06 | 337 | 240078 | 0.596 | 379/621; rev 7 | 81%; +0.03 | 71/1515 (5%) f873ea5 | 332→160; 0.52 | 0.92→0.62 (-0.30) | 0.47 | 4/19 | err403 |
| ts_js:11 | [onlook-dev/onlook](https://github.com/onlook-dev/onlook) (820087727) | ts_js/ai_native | 2024-06-25 | 42 | 184679 | 0.595 | 140/172; rev 0 | 54%; +0.48 | 964/1060 (91%) e10ccba | 214→214; 0.00 | 0.51→0.75 (+0.24) | 0.37 | 0/4 | err403 |
| ts_js:12 | [mailtrap/mailtrap-mcp](https://github.com/mailtrap/mailtrap-mcp) (954200084) | ts_js/ai_native | 2025-03-24 | 44 | 12387 | 0.585 | 0/10; rev 0 | 63%; +0.17 | 15/290 (5%) 0c76eab | 63→7; 0.89 | 0.92→0.99 (+0.07) | 0.35 | 0/1 | err403 |
| python:01 | [authenticfake/clike](https://github.com/authenticfake/clike) (1051595141) | python/ai_native | 2025-09-06 | 252 | 41309 | 0.785 | 146/185; rev 0 | 90%; +0.08 | 17/113 (15%) 072e0e5 | 205→26; 0.87 | 0.52→0.57 (+0.05) | 0.52 | 0/12 | 6/100 |
| python:02 | [juninmd/o-canto-de-silicio](https://github.com/juninmd/o-canto-de-silicio) (1155897231) | python/vibe_small | 2026-02-12 | 298 | 424 | 0.744 | 0/1; rev 0 | 86%; +0.25 | 5/10 (50%) e402248 | 29→0; 1.00 | 1.00→1.00 (+0.00) | 0.88 | 0/0 | err403 |
| python:03 | [ascending-llc/jarvis-registry](https://github.com/ascending-llc/jarvis-registry) (1069465928) | python/ai_native | 2025-10-04 | 70 | 78277 | 0.721 | 114/185; rev 5 | 84%; -0.04 | 24/222 (11%) 8c03a47 | 371→47; 0.87 | 0.17→0.33 (+0.16) | 0.46 | 0/11 | 2/100 |
| python:04 | [7tg/django-admin-mcp](https://github.com/7tg/django-admin-mcp) (1120964398) | python/ai_native | 2025-12-22 | 82 | 6537 | 0.713 | 50/71; rev 0 | 89%; +0.07 | 2/24 (8%) 40535e9 | 66→3; 0.95 | 0.62→0.89 (+0.27) | 0.47 | 0/2 | err403 |
| python:05 | [Notipus/Notipus](https://github.com/Notipus/Notipus) (820954034) | python/vibe_small | 2024-06-27 | 429 | 38876 | 0.694 | 114/153; rev 1 | 85%; +0.04 | 13/114 (11%) f091135 | 236→1; 1.00 | 1.00→0.88 (-0.12) | 0.50 | 1/9 | err403 |
| python:06 | [Soju06/codex-lb](https://github.com/Soju06/codex-lb) (1129437678) | python/ai_native | 2026-01-07 | 356 | 237997 | 0.667 | 558/692; rev 7 | 86%; +0.07 | 14/147 (10%) 57e840c | 296→152; 0.49 | 1.00→0.88 (-0.12) | 0.66 | 1/59 | err403 |
| python:07 | [aisa-group/PostTrainBench](https://github.com/aisa-group/PostTrainBench) (1105791206) | python/ai_native | 2025-11-28 | 14 | 21028 | 0.653 | 0/7; rev 1 | 67%; +0.17 | 17/87 (20%) 839d987 | 38→8; 0.79 | 0.37→0.49 (+0.12) | 0.42 | 0/5 | err403 |
| python:08 | [nottelabs/notte](https://github.com/nottelabs/notte) (900152988) | python/ai_native | 2024-12-08 | 372 | 48690 | 0.646 | 42/101; rev 1 | 89%; -0.03 | 27/173 (16%) c1ad034 | 261→46; 0.82 | 0.98→0.56 (-0.42) | 0.50 | 0/4 | err403 |
| python:09 | [chnm/apiary-django](https://github.com/chnm/apiary-django) (1086503009) | python/vibe_small | 2025-10-30 | 62 | 5675 | 0.622 | 0/1; rev 0 | 69%; +0.12 | 6/113 (5%) dba944c | 42→0; 1.00 | 0.26→0.33 (+0.08) | 0.47 | 0/0 | 0/52 |
| python:10 | [vladbrincoveanu/ImmoAgent](https://github.com/vladbrincoveanu/ImmoAgent) (1014914884) | python/vibe_small | 2025-07-06 | 212 | 19153 | 0.619 | 127/159; rev 0 | 89%; +0.07 | 8/64 (12%) 008781f | 105→58; 0.45 | 0.75→0.67 (-0.08) | 0.57 | 0/4 | 12/100 |
| python:11 | [celuma/celuma-backend](https://github.com/celuma/celuma-backend) (1038351450) | python/vibe_small | 2025-08-15 | 6 | 49848 | 0.610 | 4/15; rev 0 | 76%; +0.00 | 28/91 (31%) 6241ea4 | 37→12; 0.68 | 0.74→0.76 (+0.02) | 0.47 | 0/0 | 3/100 |
| python:12 | [masa10-f/HumanCompiler](https://github.com/masa10-f/HumanCompiler) (1006480032) | python/vibe_small | 2025-06-22 | 115 | 33162 | 0.601 | 12/29; rev 0 | 86%; -0.03 | 12/81 (15%) 4d1a746 | 36→8; 0.78 | 1.00→1.00 (+0.00) | 0.47 | 1/12 | 8/100 |
| cpp:01 | [viodid/webserv](https://github.com/viodid/webserv) (1081880697) | cpp/vibe_small | 2025-10-23 | 17 | 4173 | 0.625 | 25/39; rev 2 | 89%; -0.01 | 2/20 (10%) 9f6bccb | 111→0; 1.00 | 0.50→0.50 (+0.00) | 0.37 | 0/0 | 0/23 |
| cpp:02 | [victorfu/snap-tray](https://github.com/victorfu/snap-tray) (1120436750) | cpp/vibe_small | 2025-12-21 | 465 | 127151 | 0.562 | 388/561; rev 11 | 85%; +0.04 | 31/410 (8%) fdac97c | 372→97; 0.74 | 0.50→0.48 (-0.02) | 0.53 | 0/7 | err403 |

## Контрастные (26)

| Пара | Репозиторий (id) | Язык / когорта | Создан | Агенты | own_loc | Балл | cascade | old | del | activity | HHI | top10 | kw s/t | issue |
|---|---|---|---|---:|---:|---:|---|---|---|---|---|---|---|---|
| ts_js:01 | [microsoft/GitHub-Copilot-for-Azure](https://github.com/microsoft/GitHub-Copilot-for-Azure) (879753997) | ts_js/ai_native | 2024-10-28 | 515 | 66134 | 0.427 | 2/19; rev 1 | 60%; -0.05 | 5/46 (11%) d0c21c0 | 23→7; 0.70 | 1.00→0.26 (-0.74) | 0.38 | 0/16 | err403 |
| ts_js:02 | [iqbalussain/jobmanager](https://github.com/iqbalussain/jobmanager) (998893118) | ts_js/vibe_small | 2025-06-09 | 139 | 24984 | 0.449 | 0/2; rev 0 | 81%; -0.16 | 53/246 (22%) aa6eba3 | 66→66; 0.00 | 0.95→0.93 (-0.02) | 0.43 | 0/0 | err403 |
| ts_js:03 | [stacklok/toolhive-studio](https://github.com/stacklok/toolhive-studio) (988411508) | ts_js/ai_native | 2025-05-22 | 121 | 62956 | 0.410 | 11/71; rev 0 | 79%; +0.03 | 14/528 (3%) 28d4f81 | 76→14; 0.82 | 0.75→0.50 (-0.25) | 0.31 | 0/4 | err403 |
| ts_js:04 | [hostinger/mcp](https://github.com/hostinger/mcp) (964517869) | ts_js/ai_native | 2025-04-11 | 48 | 123387 | 0.501 | 74/78; rev 1 | 99%; +0.02 | 2/3 (67%) 9d8fab5 | 83→73; 0.12 | 1.00→0.71 (-0.29) | 0.35 | 0/0 | err403 |
| ts_js:05 | [harshlocham/semantask](https://github.com/harshlocham/semantask) (1010085062) | ts_js/ai_native | 2025-06-28 | 14 | 57855 | 0.467 | 12/47; rev 0 | 73%; +0.10 | 11/258 (4%) e879753 | 241→4; 0.98 | 0.92→0.59 (-0.33) | 0.37 | 0/1 | 4/100 |
| ts_js:06 | [hellojakejohn/ReWork-App](https://github.com/hellojakejohn/ReWork-App) (992176213) | ts_js/ai_native | 2025-05-28 | 428 | 38627 | 0.528 | 1/6; rev 1 | 78%; +0.06 | 36/143 (25%) c1d1b84 | 182→168; 0.08 | 0.98→0.90 (-0.08) | 0.42 | 0/12 | err403 |
| ts_js:07 | [humanspeak/svelte-markdown](https://github.com/humanspeak/svelte-markdown) (880536873) | ts_js/ai_native | 2024-10-29 | 322 | 13309 | 0.399 | 10/33; rev 1 | 68%; -0.11 | 1/35 (3%) 1ba528d | 19→8; 0.55 | 0.86→0.69 (-0.16) | 0.38 | 2/15 | err403 |
| ts_js:08 | [fderuiter/wedding_website](https://github.com/fderuiter/wedding_website) (964641511) | ts_js/vibe_small | 2025-04-11 | 1248 | 262695 | 0.507 | 160/260; rev 1 | 90%; +0.06 | 7/187 (4%) 1a77e21 | 586→554; 0.05 | 0.93→0.82 (-0.11) | 0.41 | 2/5 | err403 |
| ts_js:09 | [g4-api/g4-vscode-extension](https://github.com/g4-api/g4-vscode-extension) (909635290) | ts_js/vibe_small | 2024-12-29 | 31 | 41963 | 0.453 | 8/17; rev 0 | 85%; -0.10 | 1/27 (4%) bc6095c | 50→12; 0.76 | 1.00→0.56 (-0.44) | 0.46 | 0/0 | err403 |
| ts_js:10 | [pdovhomilja/nextcrm-app](https://github.com/pdovhomilja/nextcrm-app) (663249691) | ts_js/ai_later | 2023-07-06 | 1094 | 105562 | 0.573 | 201/471; rev 1 | 79%; +0.20 | 107/636 (17%) 6cd94a3 | 479→92; 0.81 | 0.41→0.24 (-0.17) | 0.31 | 0/13 | err403 |
| ts_js:11 | [kunwarVivek/mcp-github-project-manager](https://github.com/kunwarVivek/mcp-github-project-manager) (903027325) | ts_js/ai_native | 2024-12-13 | 62 | 149474 | 0.459 | 60/88; rev 0 | 78%; +0.02 | 53/559 (9%) bb58e3f | 105→81; 0.23 | 0.76→0.56 (-0.20) | 0.34 | 3/12 | err403 |
| ts_js:12 | [lacymorrow/vibe.rehab](https://github.com/lacymorrow/vibe.rehab) (1005118942) | ts_js/ai_native | 2025-06-19 | 13 | 11158 | 0.235 | 3/17; rev 0 | 77%; -0.10 | 1/117 (1%) 8b73a9f | 7→5; 0.10 | 0.60→0.46 (-0.14) | 0.28 | 1/3 | 2/41 |
| python:01 | [xyzjonas/datakura](https://github.com/xyzjonas/datakura) (1080505386) | python/vibe_small | 2025-10-21 | 265 | 45136 | 0.557 | 28/53; rev 0 | 79%; +0.01 | 3/285 (1%) 1dc5901 | 156→149; 0.04 | 0.76→0.93 (+0.18) | 0.61 | 0/0 | 2/100 |
| python:02 | [shizukutanaka/Magi](https://github.com/shizukutanaka/Magi) (1088273598) | python/vibe_small | 2025-11-02 | 81 | 1595 | 0.580 | 19/27; rev 0 | 79%; +0.23 | 24/53 (45%) acc9706 | 44→9; 0.80 | 1.00→0.94 (-0.06) | 0.31 | 0/0 | 0/67 |
| python:03 | [azalio/map-framework](https://github.com/azalio/map-framework) (1071020840) | python/ai_native | 2025-10-06 | 145 | 173293 | 0.590 | 160/212; rev 0 | 89%; +0.01 | 6/39 (15%) c7ad70d | 104→66; 0.37 | 0.62→0.50 (-0.12) | 0.64 | 2/25 | 1/100 |
| python:04 | [retroverse-studios/visual-cataloguer](https://github.com/retroverse-studios/visual-cataloguer) (1124544841) | python/vibe_small | 2025-12-29 | 61 | 5581 | 0.540 | 8/13; rev 0 | 81%; +0.12 | 1/16 (6%) d12557b | 23→0; 1.00 | 1.00→0.93 (-0.07) | 0.40 | 0/0 | err403 |
| python:05 | [MarcusJellinghaus/mcp-workspace](https://github.com/MarcusJellinghaus/mcp-workspace) (946252051) | python/ai_native | 2025-03-10 | 54 | 38323 | 0.457 | 14/46; rev 0 | 81%; +0.11 | 1/64 (2%) ff3651e | 47→47; 0.00 | 0.54→0.83 (+0.29) | 0.41 | 1/13 | err403 |
| python:06 | [jbrunclik/moneypenny](https://github.com/jbrunclik/moneypenny) (1120133902) | python/vibe_small | 2025-12-20 | 2321 | 72589 | 0.576 | 258/364; rev 1 | 88%; +0.09 | 12/412 (3%) 4e53945 | 377→139; 0.63 | 1.00→0.58 (-0.42) | 0.48 | 3/14 | err403 |
| python:07 | [nicedreamzapp/MattPaint](https://github.com/nicedreamzapp/MattPaint) (1123188805) | python/vibe_small | 2025-12-26 | 13 | 13101 | 0.349 | 0/0; rev 0 | 13%; +0.51 | 1/75 (1%) 9200f58 | 8→0; 0.40 | 1.00→1.00 (+0.00) | 0.22 | 0/0 | err403 |
| python:08 | [DataDrivenSustainabilitySolutions/off-key](https://github.com/DataDrivenSustainabilitySolutions/off-key) (914288466) | python/vibe_small | 2025-01-09 | 280 | 70539 | 0.425 | 10/37; rev 0 | 82%; -0.07 | 19/371 (5%) 932f831 | 181→101; 0.44 | 1.00→0.79 (-0.21) | 0.45 | 1/6 | err403 |
| python:09 | [Greg-2600/oobir](https://github.com/Greg-2600/oobir) (1117943746) | python/ai_native | 2025-12-17 | 25 | 10282 | 0.389 | 16/21; rev 0 | 82%; +0.12 | 0/0 — | 86→86; 0.00 | 1.00→0.26 (-0.74) | 0.53 | 0/2 | err403 |
| python:10 | [sciurus0/slskd-csvReader](https://github.com/sciurus0/slskd-csvReader) (993771129) | python/ai_native | 2025-05-31 | 64 | 7672 | 0.384 | 0/2; rev 0 | 84%; +0.08 | 1/19 (5%) 3968090 | 40→8; 0.80 | 1.00→0.61 (-0.39) | 0.29 | 0/3 | err403 |
| python:11 | [BrianBett125/Maarifa](https://github.com/BrianBett125/Maarifa) (982653718) | python/ai_native | 2025-05-13 | 6 | 18736 | 0.274 | 1/7; rev 0 | 50%; -0.10 | 2/128 (2%) b6d4214 | 72→72; 0.00 | 0.35→0.15 (-0.20) | 0.45 | 0/6 | err403 |
| python:12 | [Yash03x/spyboxd](https://github.com/Yash03x/spyboxd) (1003209243) | python/vibe_small | 2025-06-16 | 111 | 36742 | 0.501 | 7/16; rev 0 | 71%; +0.08 | 6/21 (29%) e317652 | 94→7; 0.93 | 1.00→0.41 (-0.59) | 0.42 | 0/3 | 8/100 |
| cpp:01 | [RisingWater/anything](https://github.com/RisingWater/anything) (1094771797) | cpp/vibe_small | 2025-11-12 | 7 | 4781 | 0.229 | 0/2; rev 0 | 96%; +0.07 | 0/0 — | 4→0; 0.20 | 0.52→0.51 (-0.01) | 0.27 | 0/0 | 0/0 |
| cpp:02 | [cuihairu/soar](https://github.com/cuihairu/soar) (1120340155) | cpp/vibe_small | 2025-12-21 | 95 | 23906 | 0.542 | 38/55; rev 1 | 82%; -0.04 | 0/0 — | 125→7; 0.94 | 0.52→0.70 (+0.18) | 0.48 | 0/6 | err403 |

Столбцы: `cascade` = повторные fix / все fix; число revert; `old` = доля правок существующих файлов среди A/M-касаний; сглаженная Δ между половинами окна; `del` = не-переименованные удалённые / собственных файлов до коммита (доля; SHA коммита); `activity` = пик 30-дневного окна → последние 30 суток; `drop_w`; `HHI` = HHI top-level долей first→HEAD (Δ); `top10` = доля касаний на 10% самых частых файлов; `kw s/t` = strong/task совпадений в сообщениях коммитов; `issue` = маркеры/получено или `err403` (шумный сигнал, не в балле).

## Текстовые триггеры (не доказательства)

Ключевое слово — только повод проверить; ни одно совпадение не использовалось в отборе. Примеры выше по словарю показывают, что regex ловит и обычную речь:

- `haris-musa/excel-mcp-server` (вне пар, python, ранг 19/40, балл 0.513): `113e34f89c11` 2026-09-28 `feat!: rewrite for MCP Python SDK 2 and MCP spec 2026-07-28 (v1.0.0)` — 11 не-переименованных удалённых собственных файлов из 14 до коммита, добавлено 30. Альтернатива — плановая миграция SDK; в кейсы — как триггер, не как кандидат отбора.
- `github-copilot-resources/copilot-metrics-viewer` (вне пар, ts_js, ранг 28/40): `57aa7004d052` 2026-04-21 `Pr 341 - New UI (#343)` — в теле `complete rewrite`; альтернатива — новая UI-версия.
- `integry/propr` (кандидат ts_js:08): `strong=4`, `task=112`; `3a697037e115` даёт `Tech Debt` в сводке агента, `100cbd4ee4b5` — `starting over` про переиндексацию. Regex срабатывает на обычные обсуждения.
- `jurczykpawel/sellf` (кандидат ts_js:06): `4cfc3b006bfe` 2026-03-15 `refactor: marketplace tech debt — seller auth, webhook routing, schema perf, advisory lock`; `88d1a161f290` ловит `full rewrite` в теле к обычному fix тестов.
- `jbrunclik/moneypenny` (контроль python:06, балл 0.576): `6dc684ee408d` 2025-12-21 `docs: reorganize and expand technical debt documentation`; `strong=3`, `task=14` — ключевое слово есть и у контроля.
- `chatboxai/chatbox` (кандидат ts_js:10): `strong=4`, `task=19`; `45b565815be5` `rewriting the whole conversation` — про сообщение, не архитектуру.
- `onlook-dev/onlook` (кандидат ts_js:11): `e10ccbac07c0fdf573b76ac26ddb75de3348b4a3` 2026-11-17 `Onlook: the desktop editor replaces v1 (#3149)` — 964 не-переименованных удалённых из 1060 до коммита, 1314 добавлено; повод для кейса «переписывание v1».
- `nottelabs/notte` (кандидат python:08): `c1ad034d6149564a662a49c8e99a3de483ac3b06` 2026-10-12 `refactor!: remove the agent loop and AgentFallback` — 27 из 173; альтернатива — смена продукта.
- `alexsmn/scada-client` (вне пар, cpp, ранг 3/5): `b783845583f87bcb1ef046b89cc895541e6e4ef7` удаляет 1042/1042, `ca18697ef7143822afeec4597307c659f7c849a5` возвращает дерево; даты инвертированы (родитель 2026-08-02, коммит 2026-07-25) — похоже на артефакт истории/rebase. Крайнее значение сигнала удаления не считать коллапсом без проверки.

Issue/PR: получено 16/52 выбранных репозиториев, 36 — HTTP 403 rate limit; сигнал не входит в балл. Regex по title+body ловит релиз-ноуты зависимостей: `jurczykpawel/sellf` PR #134 `chore(deps): Bump the maintenance group...` (matched `rewrite`), `vladbrincoveanu/ImmoAgent` PR #110, `lacymorrow/vibe.rehab` PR #29, `Yash03x/spyboxd` PR #215. Для кейсов нужен токен, фильтр ботов и поиск по заголовку с просмотром контекста; текущие числа — только указатель на URL в JSON.

## Заготовка кейсов (к 24.01)

Приоритет по независимым сигналам и явным событиям (не по ключевым словам):

1. `onlook-dev/onlook` (ts_js:11) — временная шкала вокруг `e10ccbac07c0` (2026-11-17), до/после: удаление 964 собственных файлов, добавление 1314, ΔHHI +0.24; проверить альтернативу «плановая замена v1 на desktop-редактор» по PR/релизам и агентским коммитам до события.
2. `nottelabs/notte` (python:08) — `c1ad034d6149` (2026-10-12, удаление 27 из 173) и спад активности 261→46; проверить смену продукта/удаление агентского контура.
3. `genesis-ai-dev/codex-editor` (ts_js:01) — спад 238→6, удаление 74/520 (2026-02-11) и высокий churn; проверить, не завершение ли это этапа/рефакторинг.
4. `authenticfake/clike` (python:01) — верхний балл 0.785 по всем группам; проверить временную шкалу WP-коммитов и документов 2026-10-04, удаление 17/113.
5. `Notipus/Notipus` (python:05) — активность 236→1, `repeat_fix` 114/153, удаление 13/114; проверить альтернативу «переезд/пауза» и историю архитектурных изменений.
6. `jurczykpawel/sellf` (ts_js:06) — каскады 750/1023, явный маркер `4cfc3b006bfe`; проверить, является ли рост fix обычной поддержкой зрелого продукта.
7. `Soju06/codex-lb` (python:06) — `repeat_fix` 558/692, 356 агентских коммитов, крупные `feat!`-изменения; проверить миграции/совместимость.

Для каждого кейса нужны: SHA снимков before/after, ряды метрик по месяцам (не только два среза), ссылки на PR/issue/release, проверка перечисленных альтернатив и явный вывод «подтверждено / отклонено / недостаточно данных».

## Воспроизведение

Скрипт читает историю по замороженному `head_sha` из `repos.csv`: фоновое обновление может сдвинуть HEAD клона, и `git log HEAD` без пина даёт уже другие числа. Из корня рабочего дерева или основной копии (в рабочем дереве `data/cache/repos` и `data/catalog/catalog.sqlite` лежат в основной копии — переданы флагами):

```bash
AR="$HOME/projects/arch-mimicry/data"
PYTHONPATH=src tmp/venv/bin/python scripts/collapse_candidates.py \
  --cache "$AR/cache/repos" --exports "$AR/catalog/exports" \
  --db "$AR/catalog/catalog.sqlite" \
  --out tmp/collapse_signals_2026-12-19.json \
  --csv tmp/collapse_signals_2026-12-19.csv \
  --issues-cache tmp/collapse_issues_2026-12-19.json
```

Полная issue/PR-проверка (после сброса анонимного лимита GitHub): добавить `--fetch-issues`. Скрипт не пишет в кеш, запускает git с `GIT_NO_LAZY_FETCH=1`, `core.hooksPath=/dev/null`, безLLM. JSON содержит все метрики, компоненты, SHA снимков, полные списки совпадений и issue-ответы; CSV — плоскую таблицу 85 репозиториев. Отдельная проверка примера коммита:

```bash
git -C "$AR/cache/repos/<id>" -c core.hooksPath=/dev/null log --name-status --no-renames -1 <sha>
```

## Кейсы (волна 3, 2026-12-19)

Отчёт: [cases_2026-12-19.md](cases_2026-12-19.md); скрипт `scripts/collapse_cases.py` (привязан к замороженному `head_sha` из `repos.csv`, как и `scripts/collapse_candidates.py` после этой волны). Проверены 5 временных шкал лучших кандидатов (`onlook-dev/onlook`, `nottelabs/notte`, `genesis-ai-dev/codex-editor`, `authenticfake/clike`, `jurczykpawel/sellf`) и ещё 3 репозитория (`Notipus/Notipus`, `Soju06/codex-lb`, keyword-триггер `haris-musa/excel-mcp-server`). Убедительных кейсов коллапса нет: 4 из 5 шкал отклонены явной альтернативой (плановая замена v1→desktop v2 в PR #3149; плановая реструктуризация PR #1202 из private staging; плановый hardening/релизы и рефакторинг с safety nets; непрерывная разработка зрелого продукта с 58 релизами), `codex-editor` — недостаточно данных (спад потока есть, но второй независимой группы деградации ≥3 мес нет, direct-коммиты 7.9%, релизы идут). `Notipus` (прерывистые сессии), `codex-lb` (провал 2 месяца и подъём в декабре) и `excel-mcp-server` (плановая миграция MCP SDK 2, direct 10/245) также не засчитаны.
