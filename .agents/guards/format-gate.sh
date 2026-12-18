#!/usr/bin/env bash
# ведомый файл baseline: template/guards/format-gate.sh; правка — в dgtls/baseline, здесь затирается накатом
# gate: timeout=120 | Проверка форматирования той же версией, что в CI
# PreToolUse/Bash: не давать открывать PR с форматированием, которое завалит CI.
#
# Зачем: замер 16.08.2026 — PR упал на `static-analysis / ruff` не на ошибках, а
# на форматировании. Локально этого было не видно: `uv run ruff` в окружении нет
# вовсе, команда не находится, и «у меня чисто» означало лишь, что линтер не
# запускался. Круг «PR → красный CI → правка → ждать снова» стоит дороже, чем
# проверка за несколько секунд до отправки.
#
# Версия линтера здесь НЕ хранится: она читается из того же объявления, которым
# пользуется CI, — `.github/workflows/static-analysis.yml` в репозитории, а если
# версия там не переопределена, то из общего workflow (`SHARED_STATIC_ANALYSIS`
# в `.agents/guards.conf`). Иначе появилась бы вторая копия числа, и она бы
# разъехалась.
#
# Сторож мягкий по построению: не смог определить версию, каталог или сам
# uvx — пропускает молча. Право говорить «нет» остаётся у CI; здесь только
# ранний сигнал.
#
# Зовётся тремя харнессами: Claude Code, Codex и Cursor. Договор разбирает
# `guards-lib.sh`.
#
# Контрольные случаи: `.agents/bin/test-guards.sh`.
set -uo pipefail

. "$(dirname "${BASH_SOURCE[0]}")/guards-lib.sh"
guards_load

guards_read
cmd="$GUARDS_CMD"
[ -n "$cmd" ] || exit 0
guards_calls "$cmd" 'gh[[:space:]]+pr[[:space:]]+create' || exit 0

command -v uvx >/dev/null 2>&1 || exit 0

repo_root=$(git rev-parse --show-toplevel 2>/dev/null) || exit 0
wf="$repo_root/.github/workflows/static-analysis.yml"
[ -f "$wf" ] || exit 0

# Проверка формата включена только там, где её включили в CI.
grep -qE '^[[:space:]]*format:[[:space:]]*true' "$wf" || exit 0

workdir=$(grep -E '^[[:space:]]*working_directory:' "$wf" | head -1 | sed -E 's/.*working_directory:[[:space:]]*//; s/["'"'"']//g')
workdir="${workdir:-.}"
[ -d "$repo_root/$workdir" ] || exit 0

# Версия: переопределение у потребителя, иначе умолчание из общего workflow.
ver=$(grep -E '^[[:space:]]*ruff_version:' "$wf" | head -1 | sed -E 's/.*ruff_version:[[:space:]]*//; s/["'"'"']//g')
if [ -z "$ver" ]; then
  [ -n "$SHARED_STATIC_ANALYSIS" ] || exit 0
  shared="$GUARDS_ROOT/$SHARED_STATIC_ANALYSIS"
  [ -f "$shared" ] || exit 0
  ver=$(grep -A4 -E '^[[:space:]]*ruff_version:' "$shared" | grep -E '^[[:space:]]*default:' | head -1 | sed -E 's/.*default:[[:space:]]*//; s/["'"'"']//g')
fi
[ -n "$ver" ] || exit 0

out=$(cd "$repo_root/$workdir" && uvx "ruff@$ver" format --check . 2>&1) && exit 0

# ruff 0.16 печатает путь строкой «  --> файл:строка:столбец».
files=$(printf '%s' "$out" | grep -oE '^[[:space:]]*--> [^:]+' | sed -E 's/.*--> /  /' | sort -u | head -8)
guards_deny "Форматирование разойдётся с CI — PR упадёт на static-analysis / ruff.

$files

Починить: cd $workdir && uvx ruff@$ver format .

Версия взята из объявления CI, а не из хука. Локальный \`uv run ruff\` здесь не показатель: в окружении его может не быть вовсе, и тогда молчание значит «не запускался», а не «чисто»."
