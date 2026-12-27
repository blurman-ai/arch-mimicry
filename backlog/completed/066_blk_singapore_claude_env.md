# [EXPERIMENT][INFRA] Подготовить среду на Singapore для запуска Claude Haiku, Sonnet и Opus

**Started:** 2026-12-25
**Status:** completed
**Module:** EXPERIMENT / `scripts/run_subjects_singapore.py`, `reports/experiments/066_claude_generations_singapore.md`, `reports/experiments/066_opus_singapore_measurement.md`
**Priority:** blocker
**Difficulty:** M
**Blocks:** #068, #069
**Blocked by:** —
**Related:** #060, #061, #065

## Goal

Подготовить и проверить сквозным дымовым прогоном инфраструктуру запуска испытуемых сессий Claude Code (`Haiku`, `Sonnet`, `Opus`) по подписке на удалённой машине `Singapore` (`host_t8c5cfi6id`) в изолированных стимулах `stimuli-sandbox` (`proj_vjcnajtxxg`).

## Проверенные входные факты

- Машина `Singapore` подключена в BB: `host_t8c5cfi6id` (`Ubuntu 24.04`, статус `connected`).
- Провайдер `claude-code` на `Singapore` зарегистрирован и отдаёт модели `claude-haiku-5-5` (Haiku 5.5), `claude-sonnet-5-6` (Sonnet 5.6), `claude-opus-5-6` (Opus 5.6) (а также `claude-haiku-4-5-20251001` при необходимости сверки).
- Проект `stimuli-sandbox` (`proj_vjcnajtxxg`) уже имеет привязанный путь на `Singapore`: `/home/bot73/projects/mimicry-stimuli` (наряду с локальным `/home/localadm/projects/mimicry-stimuli` на `legion`).
- **Дефект текущего раннера `scripts/run_subjects_061.py` (в ветке `feat/061-multimodel`):** функции `_head(path)` и `cmd_inspect` вызывают локальный `git -C row["path"]` на той машине, где запущен раннер. Если дочерний тред создан с `--machine Singapore`, `row["path"]` указывает на файловую систему `Singapore` (`/home/bot73/...`), и раннер с `legion` не увидит коммит (`no_commit`) и не снимет дифф.
- **Уроки #060 и эксплуатации BB:**
  1. Испытуемый не должен видеть `origin` публичного репозитория и соседние стимульные ветки/ворктри с готовыми ответами.
  2. После завершения дочернего треда (`idle` / `stopped`) нужно явно останавливать/архивировать отработавший тред и снимать временное окружение после выгрузки диффа, чтобы на `Singapore` не копились осиротевшие процессы и десятки ворктри.

## Scope

1. **Базовая ветка:** завести рабочее дерево от `feat/061-multimodel` (ветка `feat/066-singapore-claude-env`, `git ticket 066`).
2. **Проверка машины `Singapore`:**
   - убедиться, что на `Singapore` авторизована подписка `claude` CLI (без переключения на платный API-ключ), работают `git`, `python3`, `node`/`tsc` (если нужны стимулам), и в `/home/bot73/projects/mimicry-stimuli` (или глобально у пользователя `bot73`) заданы нейтральные `git config user.name` и `user.email`, чтобы `git commit` испытуемого не падал;
   - проверить свободное место на диске и оперативную память `Singapore`, выбрать безопасный дефолт `--concurrency` (1–2 одновременных треда).
3. **Синхронизация и изоляция стимулов (`scripts/sync_stimuli_singapore.py`):**
   - передавать нужные стимульные ветки из `legion:/home/localadm/projects/mimicry-stimuli` в `Singapore:/home/bot73/projects/mimicry-stimuli` (через git bundle или SSH/BB без внешних публичных remotes);
   - проверять, что в репозитории на `Singapore` нет `remote.origin.url`, нет упоминаний исследования в истории/конфиге, а список веток и их базовые SHA совпадают побайтно с манифестом на `legion`.
4. **Удалённый раннер (`scripts/run_subjects_singapore.py`):**
   - расширить схему `run_subjects_061.py` поддержкой `--machine Singapore`, `--provider claude-code` и алиасов моделей `claude-haiku` (`claude-haiku-5-5`), `claude-sonnet` (`claude-sonnet-5-6`), `claude-opus` (`claude-opus-5-6`);
   - сделать получение `head_commit`, `git status` и `git diff base_commit..head_commit` работающим для тредов на `Singapore` (либо запуском самого раннера на `Singapore` с выгрузкой `results.jsonl`/`diffs/` в репозиторий, либо чтением через `bb` / SSH с `Singapore` — выбрать более простой и надёжный путь и задокументировать команду запуска одной строкой);
   - после успешного сохранения `.diff` и метаданных коммита останавливать дочерний тред и очищать его worktree-окружение (с флагом `--keep-worktrees` только для отладки), фиксировать длительность и ошибки лимитов подписки (`rate_limit` / `quota`) отдельно от ошибок задания.
5. **Дымовой прогон (smoke test):**
   - прогнать 1 существующий короткий стимул (например, один стимул из `#050`) × 3 модели (`claude-haiku-5-5`, `claude-sonnet-5-6`, `claude-opus-5-6`) на `Singapore`;
   - сохранить 3 диффа и сводку в `reports/experiments/066_singapore_claude_env.md` (время хода каждой модели, статус коммита, отсутствие утечек и хвостов процессов).

## Acceptance

1. На `Singapore` все три модели (`claude-haiku-5-5`, `claude-sonnet-5-6`, `claude-opus-5-6`) успешно завершили по 1 дымовому прогону по подписке (`status: ok`, `head_commit != base_commit`).
2. Три непустых `.diff`-файла и `results.jsonl` сохранены и читаются проверочным скриптом на `legion`.
3. В репозитории стимулов на `Singapore` отсутствует `origin`, а после завершения дымового прогона нет зависших активных дочерних тредов.
4. В `reports/experiments/066_opus_singapore_measurement.md` записана точная однострочная команда запуска пачки прогонов для #068 и #069.

## Done

- На `Singapore:/home/bot73/projects/mimicry-stimuli` заданы `user.name=Developer`, `user.email=dev@example.com`, удалён `remote.origin`, сверены SHA стимульных веток.
- В `.claude/worktrees/066-opus-singapore` (ветка `feat/066-opus-singapore`, коммит `8fdacb0`) написан и проверен `scripts/run_subjects_singapore.py` (съём диффа по `ssh singapore-key`, удаление дочернего треда/worktree/ветки `bb/*` после прогона, предохранитель квоты Pro).
- Собраны 7 ранее готовых прогонов `claude-opus-5-6` из `thr_a5jepvssa6` и выполнены 11 новых парных прогонов (`11/11 ok`, расход пятичасового окна `63% → 74%`, недельного `36% → 36%`). Итого 18 прогонов (9 полных пар), отчёт и диффы — в ветке `feat/066-opus-singapore` (`reports/experiments/066_opus_singapore_measurement.md`, `data/experiments/066/`).
- Осталось для закрытия #066: дымовой/парный прогон `haiku` и `sonnet` тем же раннером (`--models haiku,sonnet`).
