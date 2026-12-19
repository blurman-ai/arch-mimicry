# Дополнительные виды долга clean-contour на пилоте — 2026-12-19

**Противоречие постановки и данных:** не обнаружено; 5 C++ репозиториев (159 строк выборки) маршрут `evidence_audit` не измеряет (языки `py,ts`) и вынесены в неизмеренные, как записано в пороге до просмотра исходов.

**Поправка к тексту регистрации (2026-12-19):** в зарегистрированном тексте указан sha256 `ef6f376e27bdce2551f5ae5f10e0868c79a25f61c4b62f2c040feb640ba76062` — это хеш пересобранного экспорта #003 с новыми колонками (`tmp/counter_v2/exports/commit_samples.csv`); фактический замороженный `data/catalog/exports/commit_samples.csv` имеет sha256 `28422f889ad964a5215bc32aa63f285716d13bc92e0fecddd6ef141367910d97` (2475 строк, 85 репозиториев; по отчёту #003 набор SHA совпал). Определения, срезы и порог не менялись.

## Версии и воспроизведение

- clean-contour: путь `/home/localadm/projects/clean-contour`, коммит `17b905d8a2ce24c1ca037bfeae6dc68f42aefc72` (ветка `feat/41-low-cost-evidence-audit`, dirty: False); `tools/evidence_audit.py` schema `1`, `tools/detectors.py` `TOOL_VERSION = 2026-12-19.4`; карточки: C4, C5, C6, C9, C22, C23, C24, C25, C26, C27, C29.
- tree-sitter: доступен True, версии {'tree-sitter': '0.27.0', 'tree-sitter-typescript': '0.23.2'}; Python 3.14.4.
- выборка: `/home/localadm/projects/arch-mimicry/tmp/worktrees/007/data/catalog/exports/commit_samples.csv`, sha256 `28422f889ad964a5215bc32aa63f285716d13bc92e0fecddd6ef141367910d97`; репозитории: `/home/localadm/projects/arch-mimicry/tmp/worktrees/007/data/catalog/exports/repos.csv`, sha256 `8f79a4115a2ecab6fd1e4ed69a59fa5b9622e242ca63de451fb675effdf7a056`; строк в выборке 2475, репозиториев 85.
- прогон: 2026-12-19T15:30:37Z — 2026-12-19T15:45:55Z, workers 10; репозиториев измерено 80, ошибок 0, неизмеренных репозиториев 5.
- определения, срезы и порог зарегистрированы до просмотра исходов коммитами `0889b76` и `d09698d` в `backlog/wip/007_maj_more_debt_kinds.md`: подтверждённые находки, ключ `(card, file, symbol, detail_key)`, порог слабой связи |r| < 0.30.

```bash
PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python scripts/debt_kinds_audit.py scan \
  --clean-contour /home/localadm/projects/clean-contour \
  --cache-repos /home/localadm/projects/arch-mimicry/data/cache/repos \
  --export data/catalog/exports/commit_samples.csv --repos data/catalog/exports/repos.csv \
  --work-dir tmp/debt_kinds --workers 8
PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python scripts/debt_kinds_audit.py report \
  --work-dir tmp/debt_kinds --out-md reports/mimicry/debt_kinds_2026-12-19.md \
  --out-coverage reports/mimicry/debt_kinds_coverage_2026-12-19.json \
  --out-rows-csv reports/mimicry/debt_kinds_2026-12-19.csv \
  --out-events-gz reports/mimicry/debt_kinds_events_2026-12-19.jsonl.gz
PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/pytest -q
```

## Покрытие и неизмеренные файлы

| Срез | Репозиториев | Строк | Уникальных снимков | Своих файлов (сумма по снимкам) | Своих строк (сумма) | Тестовых файлов (C29) | Исключено путей | Снимков с unmeasured | Отдельных unmeasured файлов | TS fallback |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| python | 40 | 1096 | 1951 | 199995 | 35289521 | 6702 | 133140 | 21 | 14 | 0 |
| ts_js | 40 | 1220 | 2247 | 597806 | 105047113 | 6421 | 208864 | 31 | 1 | 2232 |

Покрытие по карточкам (сумма по уникальным снимкам всех измеренных репозиториев):

| Карточка | Opportunities | Confirmed | Candidate | Unclear | Clean |
|---|---:|---:|---:|---:|---:|
| `C4` | 28028 | 16480 | 0 | 4201 | 7347 |
| `C5` | 1468131 | 27188 | 28 | 20133 | 1420782 |
| `C6` | 48278 | 38452 | 110 | 0 | 9716 |
| `C9` | 302206 | 9867 | 10448 | 1352 | 280539 |
| `C22` | 72116 | 47532 | 0 | 0 | 24584 |
| `C23` | 133405 | 1403 | 0 | 0 | 132002 |
| `C24` | 93991 | 23251 | 175 | 20437 | 50128 |
| `C25` | 238450 | 67578 | 453 | 16407 | 154012 |
| `C26` | 188331 | 80362 | 196 | 50902 | 56871 |
| `C27` | 745558 | 38694 | 305 | 0 | 706559 |
| `C29` | 88053 | 0 | 58 | 0 | 87995 |

Неизмеренные файлы clean-contour (уникальные пути, все снимки):

| Репозиторий | Файл | Язык | Причина | Снимков |
|---|---|---|---|---:|
| `ClaudeCodeUsage/ClaudeCodeUsage` | `src/miniMarkdown.ts` | ts | `binary_file` | 31 |
| `aisa-group/PostTrainBench` | `agents/claude_non_api/human_readable_trace.py` | py | `python parse error: SyntaxError: invalid syntax (<unknown>, line 1)` | 11 |
| `aisa-group/PostTrainBench` | `agents/claude_non_api_max/human_readable_trace.py` | py | `python parse error: SyntaxError: invalid syntax (<unknown>, line 1)` | 11 |
| `aisa-group/PostTrainBench` | `agents/claude_reprompt/human_readable_trace.py` | py | `python parse error: SyntaxError: invalid syntax (<unknown>, line 1)` | 11 |
| `aisa-group/PostTrainBench` | `agents/codex_non_api/human_readable_trace.py` | py | `python parse error: SyntaxError: invalid syntax (<unknown>, line 1)` | 11 |
| `aisa-group/PostTrainBench` | `agents/codex_non_api_high/human_readable_trace.py` | py | `python parse error: SyntaxError: invalid syntax (<unknown>, line 1)` | 11 |
| `aisa-group/PostTrainBench` | `agents/codex_non_api_high_reprompt/human_readable_trace.py` | py | `python parse error: SyntaxError: invalid syntax (<unknown>, line 1)` | 11 |
| `aisa-group/PostTrainBench` | `agents/codex_non_api_reprompt/human_readable_trace.py` | py | `python parse error: SyntaxError: invalid syntax (<unknown>, line 1)` | 11 |
| `aisa-group/PostTrainBench` | `agents/codex_non_api_xhigh/human_readable_trace.py` | py | `python parse error: SyntaxError: invalid syntax (<unknown>, line 1)` | 11 |
| `aisa-group/PostTrainBench` | `agents/codex_non_api_xhigh_reprompt/human_readable_trace.py` | py | `python parse error: SyntaxError: invalid syntax (<unknown>, line 1)` | 11 |
| `aisa-group/PostTrainBench` | `agents/codex_xhigh/human_readable_trace.py` | py | `python parse error: SyntaxError: invalid syntax (<unknown>, line 1)` | 11 |
| `aisa-group/PostTrainBench` | `agents/codex_xhigh_reprompt/human_readable_trace.py` | py | `python parse error: SyntaxError: invalid syntax (<unknown>, line 1)` | 11 |
| `aisa-group/PostTrainBench` | `agents/codexhigh/human_readable_trace.py` | py | `python parse error: SyntaxError: invalid syntax (<unknown>, line 1)` | 11 |
| `aisa-group/PostTrainBench` | `agents/codexlow/human_readable_trace.py` | py | `python parse error: SyntaxError: invalid syntax (<unknown>, line 1)` | 11 |
| `authenticfake/clike` | `orchestrator/services/capabilities.py` | py | `python parse error: SyntaxError: '[' was never closed (<unknown>, line 203)` | 1 |

Неизмеренные репозитории маршрута: C++ — `alexsmn/scada-client` (40 строк), `viodid/webserv` (40 строк), `RisingWater/anything` (6 строк), `cuihairu/soar` (33 строк), `victorfu/snap-tray` (40 строк). Языки Go/Kotlin/C# в выборке отсутствуют.

Fallback TypeScript AST на лексический путь:

| Репозиторий | Файл | Причина | Деталь | Снимков |
|---|---|---|---|---:|
| `ClaudeCodeUsage/ClaudeCodeUsage` | `src/dataLoader.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 8 |
| `ClaudeCodeUsage/ClaudeCodeUsage` | `src/extension.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 5 |
| `ClaudeCodeUsage/ClaudeCodeUsage` | `src/providers/codex/codexUsage.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 5 |
| `bytebase/dbhub` | `src/config/env.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 73 |
| `chatboxai/chatbox` | `packages/chatbox-core/src/application/image-generation/index.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 2 |
| `chatboxai/chatbox` | `packages/chatbox-core/src/backup/export-backup.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 2 |
| `chatboxai/chatbox` | `packages/chatbox-core/src/backup/sharded-backup.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 2 |
| `chatboxai/chatbox` | `packages/chatbox-core/src/persistence/session-row-sql.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 2 |
| `chatboxai/chatbox` | `src/renderer/packages/mobile-work-mode/runtime.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 2 |
| `chatboxai/chatbox` | `src/renderer/platform/interfaces.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 2 |
| `chatboxai/chatbox` | `src/renderer/platform/storages.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 2 |
| `chaterm/Chaterm` | `src/main/agent/shared/ExtensionMessage.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 38 |
| `chaterm/Chaterm` | `src/main/services/database-ai/index.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 20 |
| `chaterm/Chaterm` | `src/main/services/database-ai/sql-reference-parser.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 22 |
| `chaterm/Chaterm` | `src/main/ssh/sftpTransfer.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 36 |
| `chaterm/Chaterm` | `src/preload/index.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 44 |
| `convex/workflow` | `example/convex/_generated/api.d.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 58 |
| `convex/workflow` | `src/component/_generated/api.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 58 |
| `fderuiter/wedding_website` | `src/app/archive/things-to-do/page.tsx` | `invalid_syntax` | `tree-sitter root.has_error` | 11 |
| `fderuiter/wedding_website` | `src/app/archive/wedding-party/page.tsx` | `invalid_syntax` | `tree-sitter root.has_error` | 11 |
| `fderuiter/wedding_website` | `src/app/page.tsx` | `invalid_syntax` | `tree-sitter root.has_error` | 27 |
| `fderuiter/wedding_website` | `src/app/photos/page.tsx` | `invalid_syntax` | `tree-sitter root.has_error` | 11 |
| `genesis-ai-dev/codex-editor` | `src/providers/codexCellEditorProvider/codexDocument.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 1 |
| `github-copilot-resources/copilot-metrics-viewer` | `app/composables/useMsal.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 31 |
| `harshlocham/semantask` | `apps/socket/server/socket/handlers/call/call.handler.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 37 |
| `harshlocham/semantask` | `apps/socket/server/socket/handlers/delivery/delivered.handler.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 37 |
| `harshlocham/semantask` | `apps/socket/server/socket/handlers/message/message.handler.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 37 |
| `harshlocham/semantask` | `apps/socket/server/socket/handlers/presence/presence.handler.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 37 |
| `harshlocham/semantask` | `apps/socket/server/socket/handlers/typing/typing.handler.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 37 |
| `harshlocham/semantask` | `packages/types/task/task.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 25 |
| `harshlocham/semantask` | `src/server/socket/handlers/call/call.handler.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 41 |
| `harshlocham/semantask` | `src/server/socket/handlers/delivery/delivered.handler.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 41 |
| `harshlocham/semantask` | `src/server/socket/handlers/presence/presence.handler.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 41 |
| `harshlocham/semantask` | `src/server/socket/handlers/typing/typing.handler.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 35 |
| `hellojakejohn/ReWork-App` | `src/lib/admin-analytics.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 26 |
| `hellojakejohn/ReWork-App` | `src/lib/ai-cap.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 26 |
| `hellojakejohn/ReWork-App` | `src/lib/feed/feed-server.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 6 |
| `humanspeak/svelte-markdown` | `src/lib/preprocess/ambient.d.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 4 |
| `integry/propr` | `apps/desktop/src/preload-bridge.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 4 |
| `integry/propr` | `apps/desktop/src/shared/contract.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 4 |
| `integry/propr` | `propr-ui/src/components/Repositories/RepoChatPanel.tsx` | `invalid_syntax` | `tree-sitter root.has_error` | 10 |
| `integry/propr` | `propr-ui/src/components/Repositories/RepoImprovementsPanel.types.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 10 |
| `integry/propr` | `propr-ui/src/components/TaskList.tsx` | `invalid_syntax` | `tree-sitter root.has_error` | 64 |
| `integry/propr` | `propr-ui/src/desktop/types.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 4 |
| `integry/propr` | `src/jobs/issueJob/types.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 68 |
| `iqbalussain/jobmanager` | `src/App.tsx` | `invalid_syntax` | `tree-sitter root.has_error` | 1 |
| `iqbalussain/jobmanager` | `src/components/brand/JobFlowMark.tsx` | `invalid_syntax` | `tree-sitter root.has_error` | 2 |
| `iqbalussain/jobmanager` | `src/components/job-details/JobEditLog.tsx` | `invalid_syntax` | `tree-sitter root.has_error` | 2 |
| `iqbalussain/jobmanager` | `src/components/settings/DataManagement.tsx` | `invalid_syntax` | `tree-sitter root.has_error` | 2 |
| `jurczykpawel/sellf` | `admin-panel/public/vendor/playerstack/1f4aa57/playerstack-hls.js` | `invalid_syntax` | `tree-sitter root.has_error` | 10 |
| `jurczykpawel/sellf` | `admin-panel/src/components/ProductFormModal/types.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 42 |
| `jurczykpawel/sellf` | `admin-panel/src/types/database.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 78 |
| `jurczykpawel/sellf` | `admin-panel/src/types/index.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 42 |
| `jurczykpawel/sellf` | `admin-panel/src/types/payment.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 28 |
| `kunwarVivek/mcp-github-project-manager` | `src/services/briefs/index.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 6 |
| `mhibajene/hedgr-copilot` | `packages/ui/sandbox/DarkModeToggle (copy).tsx` | `invalid_syntax` | `tree-sitter root.has_error` | 48 |
| `omnidotdev/runa-api` | `src/lib/auth/organizations.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 32 |
| `onlook-dev/onlook` | `apps/studio/src/main/agent-host/event-log.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 64 |
| `onlook-dev/onlook` | `apps/studio/src/main/agent-host/session.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 64 |
| `onlook-dev/onlook` | `apps/studio/src/main/telemetry/events.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 64 |
| `onlook-dev/onlook` | `apps/studio/src/main/workspace/detect.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 64 |
| `onlook-dev/onlook` | `packages/events/src/channels.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 64 |
| `onlook-dev/onlook` | `packages/events/src/drafts.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 64 |
| `onlook-dev/onlook` | `packages/events/src/events.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 64 |
| `pdovhomilja/nextcrm-app` | `actions/crm/similarity/get-similar-accounts.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 61 |
| `pdovhomilja/nextcrm-app` | `actions/crm/similarity/get-similar-contacts.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 61 |
| `pdovhomilja/nextcrm-app` | `actions/crm/similarity/get-similar-leads.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 61 |
| `pdovhomilja/nextcrm-app` | `actions/crm/similarity/get-similar-opportunities.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 61 |
| `pdovhomilja/nextcrm-app` | `actions/documents/search-documents.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 28 |
| `pdovhomilja/nextcrm-app` | `actions/fulltext/unified-search.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 61 |
| `pdovhomilja/nextcrm-app` | `lib/plugins/store.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 6 |
| `pdovhomilja/nextcrm-app` | `lib/plugins/upgrade.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 12 |
| `stacklok/toolhive-studio` | `api/generated/index.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 6 |
| `upstash/context7` | `packages/sdk/src/client.ts` | `invalid_syntax` | `tree-sitter root.has_error` | 67 |

## Частота, связь и отбор (Python-срез, основной)

Срез: 40 python-репозиториев, строк выборки 1096; подтверждённые находки из `.py`, полевая точность подтверждённых 0,80 (#41). Присутствие вида — ≥1 подтверждённая находка в файлах, изменённых коммитом, в снимке родителя; для трёх видов пилота — замороженные колонки `local_*`.

### Карточки Python-среза

| Карточка | Находок родителя | Присутствие в строках | Новое | Устранено | Задето | Перенесено | Новое на 1000 строк | r со swallowed | r с deep_if | r с dep_cycle | r с log(touched_loc) | max abs r | Порог | Выбрана |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| `C4` | 4566 | 137 (12.5%) | 41 | 13 | 82 | 373 | 0.19 | 0.194 | 0.277 | 0.066 | 0.325 | 0.325 | не пройден | нет |
| `C5` | 1749 | 63 (5.7%) | 19 | 26 | 3 | 134 | 0.09 | 0.321 | 0.174 | 0.061 | 0.247 | 0.321 | не пройден | нет |
| `C6` | 4362 | 140 (12.8%) | 30 | 51 | 94 | 355 | 0.14 | 0.248 | 0.256 | 0.045 | 0.295 | 0.295 | пройден | да |
| `C9` | 5068 | 133 (12.1%) | 112 | 15 | 133 | 468 | 0.52 | 0.297 | 0.301 | 0.045 | 0.335 | 0.335 | не пройден | нет |
| `C22` | 4124 | 101 (9.2%) | 38 | 48 | 27 | 172 | 0.18 | 0.257 | 0.122 | -0.035 | 0.125 | 0.257 | пройден | да |
| `C23` | 652 | 20 (1.8%) | 8 | 27 | 8 | 16 | 0.04 | 0.162 | 0.101 | -0.031 | 0.123 | 0.162 | пройден | нет |
| `C24` | 868 | 13 (1.2%) | 8 | 3 | 5 | 17 | 0.04 | 0.066 | 0.068 | 0.010 | 0.095 | 0.095 | пройден | да |
| `C25` | 7249 | 199 (18.2%) | 316 | 36 | 76 | 366 | 1.47 | 0.240 | 0.213 | -0.006 | 0.258 | 0.258 | пройден | да |
| `C26` | 6263 | 109 (9.9%) | 44 | 52 | 103 | 329 | 0.20 | 0.184 | 0.098 | 0.013 | 0.168 | 0.184 | пройден | да |
| `C27` | 7948 | 189 (17.2%) | 60 | 43 | 166 | 1016 | 0.28 | 0.263 | 0.306 | 0.010 | 0.349 | 0.349 | не пройден | нет |
| `C29` | 0 | 0 (0.0%) | 0 | 0 | 0 | 0 | 0.00 | — | — | — | — | — | не пройден | нет |

Порог |r| < 0.30 прошли 6 карточек: `C25`, `C26`, `C6`, `C22`, `C24`, `C23`. Отобраны (не более 5, с попарным порогом): `C25`, `C26`, `C6`, `C22`, `C24`.

Матрица корреляции присутствия (Python-срез, все виды пилота и карточки):

| вид | swallowed_error | deep_if | dep_cycle | C4 | C5 | C6 | C9 | C22 | C23 | C24 | C25 | C26 | C27 | C29 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| swallowed_error | 1.00 | 0.41 | 0.10 | 0.19 | 0.32 | 0.25 | 0.30 | 0.26 | 0.16 | 0.07 | 0.24 | 0.18 | 0.26 | — |
| deep_if | 0.41 | 1.00 | 0.17 | 0.28 | 0.17 | 0.26 | 0.30 | 0.12 | 0.10 | 0.07 | 0.21 | 0.10 | 0.31 | — |
| dep_cycle | 0.10 | 0.17 | 1.00 | 0.07 | 0.06 | 0.05 | 0.05 | -0.03 | -0.03 | 0.01 | -0.01 | 0.01 | 0.01 | — |
| C4 | 0.19 | 0.28 | 0.07 | 1.00 | 0.20 | 0.21 | 0.26 | 0.08 | 0.22 | 0.16 | 0.27 | -0.01 | 0.24 | — |
| C5 | 0.32 | 0.17 | 0.06 | 0.20 | 1.00 | 0.29 | 0.32 | 0.15 | -0.00 | 0.15 | 0.21 | 0.22 | 0.23 | — |
| C6 | 0.25 | 0.26 | 0.05 | 0.21 | 0.29 | 1.00 | 0.15 | 0.26 | 0.11 | 0.06 | 0.16 | 0.14 | 0.22 | — |
| C9 | 0.30 | 0.30 | 0.05 | 0.26 | 0.32 | 0.15 | 1.00 | 0.03 | 0.01 | 0.04 | 0.06 | 0.15 | 0.28 | — |
| C22 | 0.26 | 0.12 | -0.03 | 0.08 | 0.15 | 0.26 | 0.03 | 1.00 | 0.12 | -0.01 | 0.20 | 0.14 | 0.10 | — |
| C23 | 0.16 | 0.10 | -0.03 | 0.22 | -0.00 | 0.11 | 0.01 | 0.12 | 1.00 | 0.05 | 0.11 | 0.09 | 0.06 | — |
| C24 | 0.07 | 0.07 | 0.01 | 0.16 | 0.15 | 0.06 | 0.04 | -0.01 | 0.05 | 1.00 | 0.19 | 0.08 | 0.13 | — |
| C25 | 0.24 | 0.21 | -0.01 | 0.27 | 0.21 | 0.16 | 0.06 | 0.20 | 0.11 | 0.19 | 1.00 | 0.13 | 0.30 | — |
| C26 | 0.18 | 0.10 | 0.01 | -0.01 | 0.22 | 0.14 | 0.15 | 0.14 | 0.09 | 0.08 | 0.13 | 1.00 | 0.15 | — |
| C27 | 0.26 | 0.31 | 0.01 | 0.24 | 0.23 | 0.22 | 0.28 | 0.10 | 0.06 | 0.13 | 0.30 | 0.15 | 1.00 | — |
| C29 | — | — | — | — | — | — | — | — | — | — | — | — | — | — |

Корреляция с `log1p(touched_loc)` (Python-срез): `swallowed_error` 0.363, `deep_if` 0.516, `dep_cycle` 0.192, `C4` 0.325, `C5` 0.247, `C6` 0.295, `C9` 0.335, `C22` 0.125, `C23` 0.123, `C24` 0.095, `C25` 0.258, `C26` 0.168, `C27` 0.349, `C29` —.

## Частота, связь и исходы (TypeScript-срез, отдельно)

Срез: 40 ts_js-репозиториев, строк выборки 1220; подтверждённые находки из `.ts/.tsx/.js/.jsx`, полевая точность подтверждённых 0,43 (#41). В отбор видов не входит.

### Карточки TypeScript-среза

| Карточка | Находок родителя | Присутствие в строках | Новое | Устранено | Задето | Перенесено | Новое на 1000 строк | r со swallowed | r с deep_if | r с dep_cycle | r с log(touched_loc) | max abs r | Порог | Выбрана |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| `C4` | 4102 | 86 (7.0%) | 50 | 15 | 19 | 176 | 0.21 | 0.226 | 0.320 | 0.003 | 0.275 | — | — | — |
| `C5` | 12558 | 179 (14.7%) | 104 | 67 | 92 | 393 | 0.43 | 0.251 | 0.269 | 0.146 | 0.345 | — | — | — |
| `C6` | 15595 | 149 (12.2%) | 41 | 32 | 100 | 291 | 0.17 | 0.390 | 0.392 | 0.198 | 0.365 | — | — | — |
| `C9` | 0 | 0 (0.0%) | 0 | 0 | 0 | 0 | 0.00 | — | — | — | — | — | — | — |
| `C22` | 20191 | 195 (16.0%) | 132 | 70 | 103 | 3101 | 0.55 | 0.278 | 0.254 | 0.030 | 0.265 | — | — | — |
| `C23` | 135 | 6 (0.5%) | 0 | 0 | 1 | 1 | 0.00 | 0.104 | 0.039 | -0.021 | 0.056 | — | — | — |
| `C24` | 12280 | 174 (14.3%) | 96 | 41 | 22 | 432 | 0.40 | 0.340 | 0.236 | 0.212 | 0.314 | — | — | — |
| `C25` | 28356 | 365 (29.9%) | 216 | 82 | 207 | 885 | 0.90 | 0.394 | 0.396 | 0.228 | 0.476 | — | — | — |
| `C26` | 35522 | 241 (19.8%) | 275 | 171 | 235 | 910 | 1.15 | 0.280 | 0.220 | 0.031 | 0.331 | — | — | — |
| `C27` | 12234 | 97 (8.0%) | 118 | 95 | 28 | 42 | 0.49 | 0.189 | 0.187 | 0.173 | 0.216 | — | — | — |
| `C29` | 0 | 0 (0.0%) | 0 | 0 | 0 | 0 | 0.00 | — | — | — | — | — | — | — |

Матрица корреляции присутствия (TypeScript-срез):

| вид | swallowed_error | deep_if | dep_cycle | C4 | C5 | C6 | C9 | C22 | C23 | C24 | C25 | C26 | C27 | C29 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| swallowed_error | 1.00 | 0.44 | 0.25 | 0.23 | 0.25 | 0.39 | — | 0.28 | 0.10 | 0.34 | 0.39 | 0.28 | 0.19 | — |
| deep_if | 0.44 | 1.00 | 0.30 | 0.32 | 0.27 | 0.39 | — | 0.25 | 0.04 | 0.24 | 0.40 | 0.22 | 0.19 | — |
| dep_cycle | 0.25 | 0.30 | 1.00 | 0.00 | 0.15 | 0.20 | — | 0.03 | -0.02 | 0.21 | 0.23 | 0.03 | 0.17 | — |
| C4 | 0.23 | 0.32 | 0.00 | 1.00 | 0.11 | 0.34 | — | 0.21 | -0.02 | 0.20 | 0.25 | 0.20 | 0.17 | — |
| C5 | 0.25 | 0.27 | 0.15 | 0.11 | 1.00 | 0.17 | — | 0.10 | 0.04 | 0.27 | 0.27 | 0.18 | 0.24 | — |
| C6 | 0.39 | 0.39 | 0.20 | 0.34 | 0.17 | 1.00 | — | 0.26 | 0.08 | 0.28 | 0.35 | 0.24 | 0.22 | — |
| C9 | — | — | — | — | — | — | — | — | — | — | — | — | — | — |
| C22 | 0.28 | 0.25 | 0.03 | 0.21 | 0.10 | 0.26 | — | 1.00 | 0.07 | 0.07 | 0.22 | 0.22 | 0.05 | — |
| C23 | 0.10 | 0.04 | -0.02 | -0.02 | 0.04 | 0.08 | — | 0.07 | 1.00 | 0.04 | 0.06 | -0.03 | 0.15 | — |
| C24 | 0.34 | 0.24 | 0.21 | 0.20 | 0.27 | 0.28 | — | 0.07 | 0.04 | 1.00 | 0.28 | 0.03 | 0.17 | — |
| C25 | 0.39 | 0.40 | 0.23 | 0.25 | 0.27 | 0.35 | — | 0.22 | 0.06 | 0.28 | 1.00 | 0.33 | 0.21 | — |
| C26 | 0.28 | 0.22 | 0.03 | 0.20 | 0.18 | 0.24 | — | 0.22 | -0.03 | 0.03 | 0.33 | 1.00 | 0.09 | — |
| C27 | 0.19 | 0.19 | 0.17 | 0.17 | 0.24 | 0.22 | — | 0.05 | 0.15 | 0.17 | 0.21 | 0.09 | 1.00 | — |
| C29 | — | — | — | — | — | — | — | — | — | — | — | — | — | — |

Корреляция с `log1p(touched_loc)` (TypeScript-срез): `swallowed_error` 0.433, `deep_if` 0.444, `dep_cycle` 0.239, `C4` 0.275, `C5` 0.345, `C6` 0.365, `C9` —, `C22` 0.265, `C23` 0.056, `C24` 0.314, `C25` 0.476, `C26` 0.331, `C27` 0.216, `C29` —.

## Исходы по видам (Python-срез)

`new`, `removed` — `added`/`removed` из `compare_findings` по ключу `(card, file, symbol, detail_key)` (ключа не было в снимке родителя); `touched` — старая подтверждённая находка, ключ которой есть после коммита, а диапазон охватывающего символа в файле родителя задет добавленной строкой. `moved` — совпавший ключ с другой строкой; `new_all`/`removed_all` включают `candidate` и `unclear`.

| Карточка | `new` | `removed` | `net` | `touched` | `moved` | `changed` | `new_all` | `removed_all` | `new` на 1000 строк |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `C4` | 41 | 13 | 28 | 82 | 373 | 0 | 66 | 23 | 0.19 |
| `C5` | 19 | 26 | -7 | 3 | 134 | 0 | 19 | 38 | 0.09 |
| `C6` | 30 | 51 | -21 | 94 | 355 | 0 | 30 | 51 | 0.14 |
| `C9` | 112 | 15 | 97 | 133 | 468 | 1 | 117 | 25 | 0.52 |
| `C22` | 38 | 48 | -10 | 27 | 172 | 0 | 38 | 48 | 0.18 |
| `C23` | 8 | 27 | -19 | 8 | 16 | 0 | 8 | 27 | 0.04 |
| `C24` | 8 | 3 | 5 | 5 | 17 | 0 | 13 | 10 | 0.04 |
| `C25` | 316 | 36 | 280 | 76 | 366 | 0 | 447 | 93 | 1.47 |
| `C26` | 44 | 52 | -8 | 103 | 329 | 0 | 113 | 91 | 0.20 |
| `C27` | 60 | 43 | 17 | 166 | 1016 | 0 | 60 | 43 | 0.28 |
| `C29` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.00 |

Добавлено своих строк в Python-срезе: 214744; в TypeScript-срезе: 239216.

### Отобранные виды по ролям (Python-срез)

`C25`

| Роль | Коммитов | Добавлено строк | `new` | `removed` | `touched` | `new` на 1000 строк |
|---|---:|---:|---:|---:|---:|---:|
| direct_agent | 449 | 89008 | 270 | 4 | 36 | 3.03 |
| inferred_agent | 190 | 56542 | 20 | 17 | 22 | 0.35 |
| human_proxy | 457 | 69194 | 26 | 15 | 18 | 0.38 |
| all | 1096 | 214744 | 316 | 36 | 76 | 1.47 |

`C26`

| Роль | Коммитов | Добавлено строк | `new` | `removed` | `touched` | `new` на 1000 строк |
|---|---:|---:|---:|---:|---:|---:|
| direct_agent | 449 | 89008 | 15 | 3 | 26 | 0.17 |
| inferred_agent | 190 | 56542 | 4 | 46 | 48 | 0.07 |
| human_proxy | 457 | 69194 | 25 | 3 | 29 | 0.36 |
| all | 1096 | 214744 | 44 | 52 | 103 | 0.20 |

`C6`

| Роль | Коммитов | Добавлено строк | `new` | `removed` | `touched` | `new` на 1000 строк |
|---|---:|---:|---:|---:|---:|---:|
| direct_agent | 449 | 89008 | 7 | 5 | 42 | 0.08 |
| inferred_agent | 190 | 56542 | 18 | 44 | 24 | 0.32 |
| human_proxy | 457 | 69194 | 5 | 2 | 28 | 0.07 |
| all | 1096 | 214744 | 30 | 51 | 94 | 0.14 |

`C22`

| Роль | Коммитов | Добавлено строк | `new` | `removed` | `touched` | `new` на 1000 строк |
|---|---:|---:|---:|---:|---:|---:|
| direct_agent | 449 | 89008 | 21 | 7 | 2 | 0.24 |
| inferred_agent | 190 | 56542 | 7 | 38 | 19 | 0.12 |
| human_proxy | 457 | 69194 | 10 | 3 | 6 | 0.14 |
| all | 1096 | 214744 | 38 | 48 | 27 | 0.18 |

`C24`

| Роль | Коммитов | Добавлено строк | `new` | `removed` | `touched` | `new` на 1000 строк |
|---|---:|---:|---:|---:|---:|---:|
| direct_agent | 449 | 89008 | 3 | 0 | 0 | 0.03 |
| inferred_agent | 190 | 56542 | 2 | 2 | 5 | 0.04 |
| human_proxy | 457 | 69194 | 3 | 1 | 0 | 0.04 |
| all | 1096 | 214744 | 8 | 3 | 5 | 0.04 |

## Исходы по видам (TypeScript-срез, отдельно)

| Карточка | `new` | `removed` | `net` | `touched` | `moved` | `changed` | `new_all` | `removed_all` | `new` на 1000 строк |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `C4` | 50 | 15 | 35 | 19 | 176 | 0 | 50 | 15 | 0.21 |
| `C5` | 104 | 67 | 37 | 92 | 393 | 0 | 158 | 99 | 0.43 |
| `C6` | 41 | 32 | 9 | 100 | 291 | 0 | 42 | 32 | 0.17 |
| `C9` | 0 | 0 | 0 | 0 | 0 | 0 | 32 | 18 | 0.00 |
| `C22` | 132 | 70 | 62 | 103 | 3101 | 0 | 132 | 70 | 0.55 |
| `C23` | 0 | 0 | 0 | 1 | 1 | 0 | 0 | 0 | 0.00 |
| `C24` | 96 | 41 | 55 | 22 | 432 | 0 | 158 | 63 | 0.40 |
| `C25` | 216 | 82 | 134 | 207 | 885 | 0 | 219 | 87 | 0.90 |
| `C26` | 275 | 171 | 104 | 235 | 910 | 0 | 358 | 220 | 1.15 |
| `C27` | 118 | 95 | 23 | 28 | 42 | 0 | 118 | 95 | 0.49 |
| `C29` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.00 |

### Отобранные виды по ролям (TypeScript-срез)

`C25`

| Роль | Коммитов | Добавлено строк | `new` | `removed` | `touched` | `new` на 1000 строк |
|---|---:|---:|---:|---:|---:|---:|
| direct_agent | 451 | 91678 | 76 | 25 | 78 | 0.83 |
| inferred_agent | 219 | 81474 | 86 | 22 | 57 | 1.06 |
| human_proxy | 550 | 66064 | 54 | 35 | 72 | 0.82 |
| all | 1220 | 239216 | 216 | 82 | 207 | 0.90 |

`C26`

| Роль | Коммитов | Добавлено строк | `new` | `removed` | `touched` | `new` на 1000 строк |
|---|---:|---:|---:|---:|---:|---:|
| direct_agent | 451 | 91678 | 77 | 56 | 99 | 0.84 |
| inferred_agent | 219 | 81474 | 104 | 53 | 66 | 1.28 |
| human_proxy | 550 | 66064 | 94 | 62 | 70 | 1.42 |
| all | 1220 | 239216 | 275 | 171 | 235 | 1.15 |

`C6`

| Роль | Коммитов | Добавлено строк | `new` | `removed` | `touched` | `new` на 1000 строк |
|---|---:|---:|---:|---:|---:|---:|
| direct_agent | 451 | 91678 | 15 | 11 | 37 | 0.16 |
| inferred_agent | 219 | 81474 | 14 | 16 | 23 | 0.17 |
| human_proxy | 550 | 66064 | 12 | 5 | 40 | 0.18 |
| all | 1220 | 239216 | 41 | 32 | 100 | 0.17 |

`C22`

| Роль | Коммитов | Добавлено строк | `new` | `removed` | `touched` | `new` на 1000 строк |
|---|---:|---:|---:|---:|---:|---:|
| direct_agent | 451 | 91678 | 35 | 19 | 20 | 0.38 |
| inferred_agent | 219 | 81474 | 41 | 21 | 43 | 0.50 |
| human_proxy | 550 | 66064 | 56 | 30 | 40 | 0.85 |
| all | 1220 | 239216 | 132 | 70 | 103 | 0.55 |

`C24`

| Роль | Коммитов | Добавлено строк | `new` | `removed` | `touched` | `new` на 1000 строк |
|---|---:|---:|---:|---:|---:|---:|
| direct_agent | 451 | 91678 | 43 | 19 | 9 | 0.47 |
| inferred_agent | 219 | 81474 | 31 | 10 | 5 | 0.38 |
| human_proxy | 550 | 66064 | 22 | 12 | 8 | 0.33 |
| all | 1220 | 239216 | 96 | 41 | 22 | 0.40 |

## События и происхождение находок

Артефакт событий `reports/mimicry/debt_kinds_events_2026-12-19.jsonl.gz` содержит 4830 записей `new`/`removed`/`touched` с полными полями clean-contour `finding` (`card`, `file`, `line`, `symbol`, `verdict`, `status`, `method`, `method_version`, `evidence`, `detail_key`), а также `repo_id`, `sha`, `attribution_role`, `outcome`. Сводка событий: `new:candidate`=32, `new:confirmed`=1708, `new:unclear`=438, `removed:candidate`=25, `removed:confirmed`=887, `removed:unclear`=236, `touched:confirmed`=1504.

## Ограничения

- Анализ счётов и корреляций — описательный, по замороженной выборке пилота; контраст грязный/чистый и модель #012 в #007 не считались.
- Полевая точность карточек по отдельности не переоценена: в #41 подтверждённая точность измерена по языкам (Python 0,80, TypeScript 0,43) на малой выборке; TypeScript вынесен в отдельный срез.
- `touched` определён через диапазон охватывающего символа в AST родителя (для `<module>` — строка находки); `evidence_audit` не хранит диапазон блока.
- Присутствие видов пилота взято из замороженных колонок `local_*` #001; присутствие карточек — из снимка родителя.
- Отбор и корреляции считаны по всем строкам выборки (включая `human_proxy`): 1096 строк Python и 1220 строк TypeScript; исходы по ролям приведены отдельно, сравнение с людьми не выполнялось.
- В подтверждённых находках нет C29 ни в одном срезе (только `candidate` 58) и нет C9 в TypeScript (лексический путь даёт `candidate`, `new_all` 32); в отбор эти карточки не попали.
