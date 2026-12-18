#!/usr/bin/env bash
# ведомый файл baseline: template/guards/owned-dirs-guard.sh; правка — в dgtls/baseline, здесь затирается накатом
# gate: timeout=10 | Проверка владения каталогом перед рекурсивным удалением
# PreToolUse/Bash (и Write у Claude Code): сессия рекурсивно удаляет только
# каталоги, которые создала сама. Логика — `owned-dirs.py` рядом; эта обёртка
# нужна, потому что `wire-harness.sh` подключает к Codex и Cursor гейты `*.sh`.
#
# Контрольные случаи: `.agents/bin/test-owned-dirs.sh`.
command -v python3 >/dev/null 2>&1 || exit 0
exec python3 -I "$(dirname "${BASH_SOURCE[0]}")/owned-dirs.py"
