#!/usr/bin/env bash
# ведомый файл baseline: template/guards/worktree-gate.sh; правка — в dgtls/baseline, здесь затирается накатом
# gate: timeout=10 | Место рабочего дерева задачи
# PreToolUse/Bash: рабочее дерево задачи заводится там, где его потом ищут.
#
# Зачем: одна задача — одно git-дерево, и место у дерева одно —
# `.claude/worktrees/` в корне клона. Туда его кладёт `EnterWorktree`, там его
# доводит до рабочего `.agents/bin/session-context.sh` (непубличное симлинками,
# окружения подпроектов), оттуда его снимает `ExitWorktree`. Дерево, заведённое
# руками в `/tmp` или в каталоге сессии, из этой цепочки выпадает целиком:
# `CLAUDE.local.md` и `docs/private` в него не приезжают, окружения не
# собираются, а владелец его не находит.
#
# Замер 09.09.2026 в проекте-источнике: агент завёл дерево `git worktree add` в
# scratchpad-каталоге сессии, потому что правило жило только в комментарии
# внутри `session-context.sh` — то есть там, где его читают уже после ошибки.
# Правило переписано словами, а этот сторож — его механическая половина.
#
# Сторож мягкий: не понял команду, не нашёл корень клона, не увидел пути —
# пропускает молча. Он называет место, а не решает, нужно ли дерево вообще.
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
guards_calls "$cmd" 'git([[:space:]]+-[^[:space:]]+)*[[:space:]]+worktree[[:space:]]+add' || exit 0

# Корень клона, в котором команда выполняется: `.claude/worktrees/` считается от
# него, а не от каталога, где висит хук. В зонте над несколькими репозиториями
# это разные места.
repo_root=$(cd "${GUARDS_CWD:-.}" 2>/dev/null && git rev-parse --show-toplevel 2>/dev/null) || exit 0
[ -n "$repo_root" ] || exit 0
# Из дерева `--show-toplevel` отдаёт само дерево; конвенция считается от главного.
common=$(cd "${GUARDS_CWD:-.}" 2>/dev/null && git rev-parse --git-common-dir 2>/dev/null) || exit 0
case "$common" in
  /*) main_root=$(dirname "$common") ;;
  *)  main_root=$(cd "$repo_root/$(dirname "$common")" 2>/dev/null && pwd -P) ;;
esac
[ -n "$main_root" ] || exit 0

# Путь дерева — первый позиционный аргумент после `add`. Флаги пропускаются, а
# `-b`/`-B`/`--reason` съедают ещё и своё значение.
path=$(printf '%s' "$cmd" | awk '
  { for (i = 1; i <= NF; i++) if ($i == "worktree" && $(i+1) == "add") { start = i + 2; break } }
  start {
    for (i = start; i <= NF; i++) {
      if ($i == "-b" || $i == "-B" || $i == "--reason") { i++; continue }
      if (substr($i, 1, 1) == "-") continue
      print $i; exit
    }
  }')
[ -n "$path" ] || exit 0
path=${path%\"}; path=${path#\"}; path=${path%\'}; path=${path#\'}

case "$path" in
  /*) absolute="$path" ;;
  # pwd -P: git отдаёт корень физическим путём, а на macOS /tmp и /var — симлинки
  # на /private/…; логический путь не совпал бы с ним, и дерево по конвенции
  # получало отказ.
  *)  absolute="$(cd "${GUARDS_CWD:-.}" 2>/dev/null && pwd -P)/$path" ;;
esac

allowed="$main_root/.claude/worktrees"
case "$absolute" in
  "$allowed"/*) exit 0 ;;
esac

name=$(basename "$path")
guards_deny "Рабочее дерево заводится в .claude/worktrees/, а не по произвольному пути.

  просили: $path
  место:   $allowed/$name

Там дерево находит \`.agents/bin/session-context.sh\` — он подключает непубличное
(CLAUDE.local.md, docs/private) и собирает окружения подпроектов; дерево мимо
этого места приезжает без них, и владелец его не находит.

Как надо:

  EnterWorktree(name: $name)                       или git worktree add $allowed/$name
  .agents/bin/session-context.sh $allowed/$name    довести до рабочего

Снимать — тем же скриптом с --unlink, иначе симлинки держат git."
