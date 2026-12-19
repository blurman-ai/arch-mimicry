# Go и Java в discovery, screening и отборе — 2026-12-20

Ограниченный прогон на отдельной копии: Go/Java добавлены в конфиг и discovery,
спарсены sparse-правила и классификация, проверены отбор/экспорт/отчёт/статус, затем
выполнен реальный цикл без LLM на `tmp/wave4_021`. Найдено **1202** новых
репозитория (Go 636, Java 566), обработано скринингом **40** (по 20 на язык),
прошло скрининг **21** (Go 12, Java 9), после `select` принято **21**,
выборка коммитов — **598** строк (21/21 репозиториев). Все 14 поисковых запросов
GitHub вернули 200, ошибок API 0; LLM-вызовов и платных запросов не было.
`tmp/wave4_021` занимает **317 825 153 байт (0,296 GiB)**; общий бюджет диска на
конец — **10,589 GiB / 20,0 GiB** (свободно 9,411 GiB). Компактные результаты —
`data/discovery/go_java_2026-12-20/`, сырьё и логи — `tmp/wave4_021/`.

## Изменения

- `config.py`: `SUPPORTED_LANG_GROUPS = (ts_js, python, cpp, go, java)`;
  стратегии и ключи `target_by_lang` валидируются по этому перечню.
- `discovery._lang_group_for`: GitHub `Go` → `go`, `Java` → `java`; неизвестный
  язык по-прежнему ошибка, пустой язык берёт группу стратегии.
- `configs/go_java.yaml`: отдельный конфиг из 14 стратегий Go/Java (server, cli,
  business/saas, claude-code, cursor, vibe-coding, copilot) с
  `pushed:>=2026-01-01`, `is:public`, `archived:false`, `fork:false`,
  `size:30..120000`, квотами `go: 20`, `java: 20`, `target_repos: 40`,
  `min_cell_repos: 1`, путями `tmp/wave4_021/*`.
- `screening.sparse_patterns`: для Go добавлены `go.mod`, `go.sum`, `*_test.go`;
  для Java — `pom.xml`, `build.gradle*`, `settings.gradle*`, `src/test/java/**`,
  `*Test.java`, `*Tests.java`. `owncode.py`, `parsing.py`, `signals.py` из #020
  уже поддерживают оба языка и не менялись; классификация этих файлов проверена
  (`go.mod`/`go.sum`/`pom.xml`/`build.gradle*`/`settings.gradle*` — `config`,
  `*_test.go`/`*Test.java`/`*Tests.java`/`src/test/java` — `test`).
- `budget.py`: обнаружено, что при отдельном `cache_dir` (как
  `tmp/wave4_021/cache`) `corpus_paths` не учитывал основной `data/cache` —
  бюджет видел только новый кеш и `data/corpora/*` + `tmp/wave*`. Теперь
  существующий `<root>/data/cache` учитывается всегда, если он не совпадает с
  активным кешем; дедупликация вложенных путей сохранена. Пилот и волна 1 не
  затронуты, тест `test_alternate_cache_still_counts_default_data_cache`
  добавлен.
- `configs/pilot.yaml` не менялся: после слияния фоновый таймер #016 продолжит
  работать по прежним стратегиям и квотам. Go/Java доступны отдельным конфигом
  `configs/go_java.yaml`.
- Тесты: `tests/test_go_java_discovery.py` (9 тестов), `tests/test_budget.py`
  (+1); полный прогон
  `TMPDIR=/home/localadm/projects/arch-mimicry/tmp/021_pytest_tmp PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/pytest -q`
  — **219 passed**.

## Discovery

Запуск из worktree с `cfg.root = /home/localadm/projects/arch-mimicry`, чтобы
`budget.py` считал общий лимит всех корпусов; пути конфига
`tmp/wave4_021/catalog.sqlite`, `tmp/wave4_021/cache` и т. д. Живой каталог и
`data/cache` не изменялись (только читались бюджетом и каталог рос от таймера
#016/соседней сессии).

| Стратегия | total_count API | Взято hits | Новых репозиториев (первая стратегия) |
|---|---:|---:|---:|
| `go_server_apps` | 404 | 100 | 100 |
| `go_cli_apps` | 14179 | 100 | 100 |
| `go_business_apps` | 198 | 100 | 100 |
| `go_claude_code` | 3947 | 100 | 80 |
| `go_cursor` | 602 | 100 | 79 |
| `go_vibe_coding` | 143 | 100 | 95 |
| `go_copilot` | 554 | 100 | 82 |
| `java_server_apps` | 303 | 100 | 100 |
| `java_cli_apps` | 837 | 100 | 100 |
| `java_business_apps` | 200 | 100 | 100 |
| `java_claude_code` | 345 | 100 | 98 |
| `java_cursor` | 38 | 38 | 30 |
| `java_vibe_coding` | 52 | 52 | 48 |
| `java_copilot` | 513 | 100 | 90 |

Итог discovery: 14 стратегий, 14 запросов API (все 200), 1290 hits, 1202 новых
репозитория; 215 из них сразу отклонены правилами discovery
(`excluded_library_like` 208, `excluded_template` 6, `excluded_size` 1).
По языкам/статусам после скрининга и отбора: Go — 528 `candidate/discovered`,
2 `candidate/clone_failed`, 82+5+1+6 `rejected` (library_like/template/size/
insufficient_agent_commits), 12 `accepted`; Java — 419 discovered, 2
clone_failed, 126+1+9 rejected, 9 accepted. Когорты новых: Go `ai_native` 369,
`vibe_small` 201, `mature_human` 57, `ai_later` 4, `young_other` 5; Java
`ai_native` 276, `vibe_small` 193, `mature_human` 84, `ai_later` 10,
`young_other` 3.

## Screening ограниченной выборки

Выборка ограничена очередью `ai_native`: 20 Go и 20 Java, сортировка по
`queue_priority, id` (не случайная выборка). Итог: 40 обработано, 36 получили
`screen_bundle` (по 18 на язык), 21 прошёл как `screened` (затем `accepted`),
15 отклонены `insufficient_agent_commits`, 4 упали на клоне с
`fatal: error processing shallow info: 4` и возвращены в `candidate` с backoff
(`jabrena/setup-cli`, `captain-corgi/vcd-go-sepay-example`,
`captain-corgi/vcd-simple-blog`, `jabrena/churrera-cli`).

| Метрика скрининга (36 репо с bundle) | Go | Java |
|---|---:|---:|
| Обработано / с bundle | 20 / 18 | 20 / 18 |
| Прошло скрининг → accepted | 12 | 9 |
| Отклонено `insufficient_agent_commits` | 6 | 9 |
| `clone_failed` (retry candidate) | 2 | 2 |
| Собственных файлов / строк (`own_files` / `own_loc`) | 4390 / 1 188 697 | 3284 / 670 195 |
| Медиана `own_loc` на репозиторий | 34 070 | 6 713,5 |
| `swallowed_error`: репозиториев / вхождений | 15 / 1437 | 13 / 499 |
| `deep_if`: репозиториев / вхождений | 16 / 7652 | 15 / 1145 |
| `dep_cycle`: репозиториев / циклов | 0 / 0 | 5 / 66 |
| `syntactic_errors` / `parse_errors` | 5 / 0 | 24 / 0 |
| `unresolved_imports` / `external_imports` | 0 / 0 | 0 / 23 753 |
| CI workflow присутствует | 17 | 11 |

`own_loc` суммируется по очень большим репозиториям (например,
`router-for-me/CLIProxyAPI` 442 201, `holdmyspot-com/cat` 286 607), поэтому
медиана приведена отдельно. Java-циклы пакетов видны (66 циклов в 5/18), у Go
`dep_cycle` не строится по устройству языка (#020). `unresolved_imports=0` у
Go потому, что импорты Go не разрешаются в граф файлов (циклы запрещены
компилятором); у Java внешние импорты считаются отдельно.

Список всех 40 проскринированных репозиториев (полный список 1202 найденных —
`data/discovery/go_java_2026-12-20/discovered_repos.csv`):

| Репозиторий | Язык | Стратегия | Статус после select | own_loc | direct agent | swallowed | deep_if | cycles |
|---|---|---|---:|---:|---:|---:|---:|---:|
| `RevylAI/revyl-cli` | go | `go_claude_code` | insufficient_agent_commits | 170443 | 1 | 177 | 740 | 0 |
| `Armur-Ai/Trishul` | go | `go_vibe_coding` | accepted | 45281 | 511 | 33 | 84 | 0 |
| `specstoryai/getspecstory` | go | `go_copilot` | accepted | 70894 | 188 | 34 | 213 | 0 |
| `jabrena/setup-cli` | java | `java_cursor` | clone_failed | — | — | — | — | — |
| `smtg-ai/claude-squad` | go | `go_vibe_coding` | accepted | 6328 | 8 | 6 | 33 | 0 |
| `last9/last9-mcp-server` | go | `go_cursor` | accepted | 53911 | 229 | 19 | 80 | 0 |
| `siutsin/heartbeats` | go | `go_vibe_coding` | insufficient_agent_commits | 854 | 0 | 0 | 0 | 0 |
| `captain-corgi/vcd-go-sepay-example` | go | `go_vibe_coding` | clone_failed | — | — | — | — | — |
| `pinterbanget/OpenRosary` | java | `java_vibe_coding` | insufficient_agent_commits | 3370 | 0 | 2 | 20 | 0 |
| `captain-corgi/vcd-simple-blog` | go | `go_vibe_coding` | clone_failed | — | — | — | — | — |
| `jabrena/cursor-rules-examples` | java | `java_cursor` | insufficient_agent_commits | 2037 | 0 | 0 | 0 | 0 |
| `lrstanley/context7-http` | go | `go_vibe_coding` | insufficient_agent_commits | 733 | 0 | 0 | 0 | 0 |
| `tjamet/har-mcp` | go | `go_cursor` | accepted | 553 | 15 | 0 | 3 | 0 |
| `router-for-me/CLIProxyAPI` | go | `go_claude_code` | accepted | 442201 | 59 | 570 | 5427 | 0 |
| `qtorb/rosmarops` | go | `go_claude_code` | accepted | 86100 | 702 | 32 | 70 | 0 |
| `powerfulqa/Passive-Ramscoop` | java | `java_vibe_coding` | accepted | 461 | 7 | 0 | 1 | 0 |
| `scrapfly/scrapfly-mcp` | go | `go_cursor` | insufficient_agent_commits | 11141 | 0 | 3 | 29 | 0 |
| `ionut-t/bark` | go | `go_cli_apps` | insufficient_agent_commits | 45821 | 0 | 32 | 105 | 0 |
| `Chat2AnyLLM/code-agent-manager` | go | `go_vibe_coding` | accepted | 20850 | 30 | 29 | 28 | 0 |
| `bernd/vibepit` | go | `go_vibe_coding` | accepted | 20965 | 66 | 31 | 12 | 0 |
| `knifeyspoony/ghidra-copilot` | java | `java_vibe_coding` | insufficient_agent_commits | 11678 | 1 | 18 | 15 | 1 |
| `777genius/agent-notifications` | go | `go_cursor` | accepted | 90815 | 101 | 209 | 480 | 0 |
| `pgEdge/pgedge-postgres-mcp` | go | `go_server_apps` | accepted | 22859 | 140 | 10 | 98 | 0 |
| `jabrena/churrera-cli` | java | `java_cursor` | clone_failed | — | — | — | — | — |
| `fy0/CodeKanban` | go | `go_vibe_coding` | insufficient_agent_commits | 79690 | 0 | 228 | 189 | 0 |
| `neilberkman/ccrider` | go | `go_copilot` | accepted | 19258 | 43 | 24 | 61 | 0 |
| `Nefrols/NTS_MCP_FS` | java | `java_vibe_coding` | insufficient_agent_commits | 38028 | 1 | 74 | 106 | 2 |
| `dwellman/vawk` | java | `java_vibe_coding` | insufficient_agent_commits | 3595 | 0 | 8 | 1 | 0 |
| `MLG-SERBUR/matrix-robobot` | java | `java_copilot` | accepted | 11488 | 18 | 12 | 104 | 0 |
| `holdmyspot-com/cat` | java | `java_claude_code` | accepted | 286607 | 41 | 96 | 79 | 60 |
| `ratek-20/factorial-mcp-server` | java | `java_copilot` | accepted | 1038 | 12 | 0 | 0 | 0 |
| `Servoy/Servoy-Copilot` | java | `java_copilot` | accepted | 188757 | 193 | 138 | 582 | 0 |
| `ryan-alexander-zhang/data-training-platform` | java | `java_vibe_coding` | insufficient_agent_commits | 0 | 0 | 0 | 0 | 0 |
| `dingkui/dlz.comm` | java | `java_cursor` | insufficient_agent_commits | 7011 | 0 | 0 | 33 | 1 |
| `Anamalikay/tv-detox` | java | `java_claude_code` | accepted | 1787 | 82 | 14 | 1 | 0 |
| `opensolon/soloncode` | java | `java_cli_apps` | insufficient_agent_commits | 78060 | 1 | 101 | 145 | 2 |
| `brunoborges/javaevolved` | java | `java_copilot` | accepted | 4629 | 397 | 4 | 1 | 0 |
| `runcycles/cycles-server` | java | `java_server_apps` | accepted | 10732 | 211 | 3 | 8 | 0 |
| `sunmh207/entire-dashboard` | java | `java_cursor` | insufficient_agent_commits | 6416 | 0 | 6 | 30 | 0 |
| `skanga/AIProxy` | java | `java_copilot` | accepted | 14501 | 5 | 23 | 19 | 0 |

## Отбор и счётчик #003

`selection.select_deterministic` с квотами конфига (`go: 20`, `java: 20`,
`min_cell_repos: 1`) выбрал все 21 прошедших скрининг: `go=12`, `java=9`,
отклонённых отбором 0. Дыры квот — языковые: `lang:go=12/20`,
`lang:java=9/20`; клетки `min_cell_repos=1` заполнены: `swallowed_error`
present 18 / absent 3, `deep_if` present 20 / absent 1, `dep_cycle`
present 1 / absent 20. Определения не ослаблялись, объём выборки ограничен
40 проскринированными.

`commits.sample_accepted` прошёл 21/21 репозиториев без ошибок, 598 строк
`commit_samples` (361 Go, 237 Java; роли: `direct_agent` 184,
`inferred_agent` 122, `human_proxy` 292). Колонки счётчика #003 и контекст
(агрегаты — `summary.json`, полные строки — `tmp/wave4_021/exports/commit_samples.csv`):

| Язык | Роль | Строк | Добавлено own lines | `new_gross_swallowed` | `new_gross_deep_if` | `scc_new` |
|---|---|---:|---:|---:|---:|---:|
| go | direct_agent | 131 | 26 373 | 33 | 52 | 0 |
| go | inferred_agent | 64 | 12 516 | 39 | 66 | 0 |
| go | human_proxy | 166 | 19 641 | 22 | 96 | 0 |
| java | direct_agent | 53 | 8 081 | 20 | 20 | 0 |
| java | inferred_agent | 58 | 8 479 | 9 | 59 | 1 |
| java | human_proxy | 126 | 17 985 | 26 | 78 | 4 |

В `local_context_json` грязный контекст вида был у 189 строк
`swallowed_error`, 284 `deep_if`, 13 `dep_cycle`; ненулевые `new_gross` —
у 67 строк `swallowed_error`, 110 `deep_if`, 2 `scc_new`. Это измерение
описательное: 21 репозиторий (12 Go, 9 Java) — пилотный объём, не
модель #018; у Go `dep_cycle` отсутствует, у Java разрежен (5 циклов
`scc_new` в 598 строках).

## Диск, API и ограничения

- До discovery общий бюджет (с учётом исправления `budget.py`): 10 970 737 498
  байт = 10,217 GiB / 20,0 GiB. После прогона — 10,589 GiB, свободно
  9,411 GiB; наш `tmp/wave4_021` — 317 825 153 байт = 0,296 GiB (21 клон в
  кеше, БД ~15 МБ, экспорт/сэмплы/логи). Остальной прирост между замерами —
  `data/cache` таймера #016 и `tmp/wave4_022` соседней сессии; `budget.py`
  считает их вместе, лимит 20 ГБ не превышен.
- GitHub API: 14 поисковых запросов, все 200, ошибок 0, ожидание backoff не
  потребовалось. Токены не печатались и не записывались.
- 4 из 40 клонов упали на `fatal: error processing shallow info: 4` — известный
  дефект shallow-клонов; они остались `candidate` с `clone_failed` и backoff.
  Чтобы получить полные 40/40, их нужно повторить после backoff.
- Выборка не случайная: первые по `id` кандидаты когорты `ai_native` (по 20 на
  язык); репозитории с большим `own_loc` доминируют в сумме строк. Для
  статистических выводов о Go/Java нужна отдельная волна с квотами и
  случайным/стратифицированным отбором.
- Живой `data/catalog/catalog.sqlite`, `data/cache`, замороженные
  `configs/wave1_2026-12-19.yaml`, выборки #012/#013/#018/#019 и `data/annotations/*`
  не менялись; `configs/pilot.yaml` не менялся, поэтому таймер #016 не
  переключится на Go/Java после слияния.

## Команды повтора

Все агрегаты отчёта лежат в `data/discovery/go_java_2026-12-20/summary.json`
(и CSV рядом); проверка без сети:

```bash
cd /home/localadm/projects/arch-mimicry
python3 -m json.tool data/discovery/go_java_2026-12-20/summary.json | less
python3 - <<'PY'
import csv, json
s = json.load(open('data/discovery/go_java_2026-12-20/summary.json'))
print(s['discovered_total'], s['sample_rows'], s['screen'])
print(s['by_lang']['go']['by_role']['direct_agent'])
PY
```

Проверка общего бюджета (корень — основной клон, чтобы считать все корпуса):

```bash
cd /home/localadm/projects/arch-mimicry
PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python - <<'PY'
from pathlib import Path
import dataclasses
from archmimicry import budget
from archmimicry.config import load_config
cfg = dataclasses.replace(load_config(Path('configs/go_java.yaml')),
                          root=Path('/home/localadm/projects/arch-mimicry'))
for label, path in budget.corpus_paths(cfg):
    print(f'{budget.dir_size_bytes(path)/1024**3:9.3f} GiB  {label}')
used = budget.used_bytes(cfg)
print(f'{used/1024**3:.3f} GiB / {cfg.limits.disk_budget_bytes/1024**3:.1f} GiB')
PY
```

Повтор полного реального цикла (после слияния конфига `configs/go_java.yaml`
в основной клон; конфиг пишет в `tmp/wave4_021/` и берёт общий бюджет):

```bash
cd /home/localadm/projects/arch-mimicry
export PYTHONPATH=src
PY=/home/localadm/projects/arch-mimicry/tmp/venv/bin/python
$PY -m archmimicry --config configs/go_java.yaml discover
$PY -m archmimicry --config configs/go_java.yaml screen --cohorts ai_native --langs go --limit 20 --workers 4
$PY -m archmimicry --config configs/go_java.yaml screen --cohorts ai_native --langs java --limit 20 --workers 4
$PY -m archmimicry --config configs/go_java.yaml select
$PY -m archmimicry --config configs/go_java.yaml sample --workers 4
$PY -m archmimicry --config configs/go_java.yaml export
$PY -m archmimicry --config configs/go_java.yaml status
```

В этой сессии работа шла из worktree `tmp/worktrees/021`, поэтому для того же
результата использовался драйвер, загружавший `tmp/worktrees/021/configs/go_java.yaml`
и подменявший `cfg.root` на `/home/localadm/projects/arch-mimicry` перед вызовами
`discovery.run_discovery`, `screening.screen_pending`, `selection.select_deterministic`,
`commits.sample_accepted`, `export.export_all`, `report.generate_report`; логи шагов —
`tmp/wave4_021/{discover,screen_go,screen_java,select,sample,export,summary}.log`.
Проверка сырья в `tmp/wave4_021/catalog.sqlite` (SQLite, без сети):

```bash
python3 - <<'PY'
import sqlite3
c = sqlite3.connect('/home/localadm/projects/arch-mimicry/tmp/wave4_021/catalog.sqlite')
print(c.execute("SELECT lang_group, status, COUNT(*) FROM repos GROUP BY 1,2").fetchall())
print(c.execute("SELECT COUNT(*) FROM commit_samples").fetchone())
PY
```
