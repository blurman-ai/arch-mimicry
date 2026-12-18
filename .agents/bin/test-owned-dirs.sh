#!/usr/bin/env bash
# ведомый файл baseline: template/bin/test-owned-dirs.sh; правка — в dgtls/baseline, здесь затирается накатом
# Контрольные случаи .agents/guards/owned-dirs.py: что сессия создала — удаляет сама, чужое — отказ.
# В сеть не ходит, реестр — во временном каталоге.
set -u
# Счётчик решений сторожей — не в git клона, где идёт прогон (guards-lib.sh).
export GUARDS_TALLY_FILE=/dev/null
HOOK="${GUARDS_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../guards" && pwd)}/owned-dirs-guard.sh"
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
export OWNED_DIRS_STATE="$T/state"
B="$T/work"
mkdir -p "$B/pre/inner" "$B/pre2"   # создано не сессией
pass=0 fail=0

run() { # <сессия> <инструмент> <поле> <значение> [cwd]
  printf '{"session_id":"%s","tool_name":"%s","cwd":"%s","tool_input":{"%s":%s}}' \
    "$1" "$2" "${5:-$B}" "$3" "$(printf '%s' "$4" | jq -Rs .)" | "$HOOK"
}
decide() { # → allow|deny|silent
  local o; o=$(run "$@")
  [ -z "$o" ] && { echo silent; return; }
  printf '%s' "$o" | jq -r .hookSpecificOutput.permissionDecision
}
bash_() { decide S1 Bash command "$1" "${2:-$B}"; }
check() {
  if [ "$2" = "$3" ]; then pass=$((pass+1)); printf '  ok   %s\n' "$1"
  else fail=$((fail+1)); printf '  НЕТ  %s — ждали %s, получили %s\n' "$1" "$2" "$3"; fi
}

# Учёт: mkdir записывает, сам каталог создаём как харнесс — после хука.
check "mkdir молчит" silent "$(bash_ "mkdir -p $B/own/a")"; mkdir -p "$B/own/a"
check "свой каталог" allow "$(bash_ "rm -rf $B/own")"
check "внутри своего" allow "$(bash_ "rm -r $B/own/a")"
check "свой, относительно cwd" allow "$(bash_ "rm -r own")"
check "свой после cd" allow "$(bash_ "cd $B && rm -r own")"
check "свой с перенаправлением" allow "$(bash_ "rm -r $B/own 2>&1")"
check "rmdir своего" allow "$(bash_ "rmdir $B/own/a")"

check "чужой каталог" deny "$(bash_ "rm -r $B/pre")"
check "чужой после cd" deny "$(bash_ "cd $B && rm -r pre")"
check "свой и чужой разом" deny "$(bash_ "rm -r $B/own $B/pre")"
check "маска" deny "$(bash_ "rm -r $B/own/*")"
check "переменная" deny "$(bash_ 'rm -r "$X"')"
check "sudo" deny "$(bash_ "sudo rm -r $B/own")"
check "rmdir чужого пустого" allow "$(bash_ "rmdir $B/pre2")"
check "rmdir чужого с содержимым" deny "$(bash_ "rmdir $B/pre")"
check "rmdir -p чужого пустого" deny "$(bash_ "rmdir -p $B/pre2")"
check "rmdir чужого пустого и с содержимым" deny "$(bash_ "rmdir $B/pre2 $B/pre")"
check "sudo rmdir чужого пустого" deny "$(bash_ "sudo rmdir $B/pre2")"
check "без цели" deny "$(bash_ "rm -r")"
check "незакрытая кавычка" deny "$(bash_ "rm -r \"$B/own")"
check "вторая команда в цепочке — чужая" deny "$(bash_ "ls && rm -rf $B/pre")"
check "другая сессия" deny "$(decide S2 Bash command "rm -r $B/own")"

# Имя записано, а каталог родился раньше записи: владения нет.
printf '%s\t%s\n' "$(( $(date +%s) + 100 ))" "$B/pre2" >> "$OWNED_DIRS_STATE/S1.list"
check "каталог старше записи" deny "$(bash_ "rm -r $B/pre2")"

# Write в новый каталог записывает его верх.
check "Write молчит" silent "$(decide S1 Write file_path "$B/w/x/f.txt")"; mkdir -p "$B/w/x"
check "каталог от Write" allow "$(bash_ "rm -r $B/w")"
check "Write в существующий — не владение" deny "$(decide S1 Write file_path "$B/pre/f.txt" >/dev/null; bash_ "rm -r $B/pre")"

# Scratchpad сессии — её по построению.
check "scratchpad своей сессии" allow "$(bash_ "rm -r /tmp/claude-1000/proj/S1/scratchpad/x")"
check "scratchpad чужой сессии" deny "$(bash_ "rm -r /tmp/claude-1000/proj/S9/scratchpad/x")"

# Обёртка прячет цель до исполнения.
check "xargs rm -r" deny "$(bash_ "ls | xargs rm -r")"
check "bash -c" deny "$(bash_ "bash -c 'rm -rf $B/own'")"
check "find -exec rm -r" deny "$(bash_ "find $B -name x -exec rm -r {} +")"
check "find без удаления" silent "$(bash_ "find $B -name x")"

# Не удаление — сторож молчит.
check "rm файла без -r" silent "$(bash_ "rm $B/pre/inner/f")"
check "слова в echo" silent "$(bash_ 'echo "rm -rf /"')"
check "обычная команда" silent "$(bash_ "ls $B")"

# Ложные отказы из журналов 11–25.10.2026 (dgtls/baseline#157): heredoc с
# апострофом ломал разбор, и любое `rm` в строке давало «команду не разобрать».
HD=$'cat > /tmp/x.py <<\'EOF\'\nprint("it\'s")\nEOF\ndocker rm -f fe549-nginx'
check "heredoc с апострофом и docker rm -f" silent "$(bash_ "$HD")"
HD=$'python3 - <<\'EOF\'\ns="don\'t rm -rf /"\nEOF\nls'
check "rm -rf в тексте heredoc" silent "$(bash_ "$HD")"
check "rmdir внутри ssh-строки с апострофом" silent "$(bash_ "ssh host \"docker run alpine rmdir /t\"; echo it\\'s")"
HD=$'cat > /tmp/x <<\'EOF\'\nit\'s\nEOF\nrm -rf '"$B/pre"
check "чужое rm -rf после heredoc" deny "$(bash_ "$HD")"
HD=$'bash <<\'EOF\'\nrm -rf '"$B/own"$'\nEOF'
check "rm -rf в heredoc, поданном в bash" deny "$(bash_ "$HD")"
check "незакрытая кавычка и rm -r" deny "$(bash_ "echo it\\'s; rm -r $B/pre")"

# Cursor: команда в `command`, сессия — `conversation_id`, ответ — `permission`.
cursor_() {
  local o
  o=$(printf '{"conversation_id":"S1","cwd":"%s","command":%s}' "$B" "$(printf '%s' "$1" | jq -Rs .)" | "$HOOK")
  [ -n "$o" ] && printf '%s' "$o" | jq -r '.permission' || echo silent
}
check "Cursor: чужой каталог" deny "$(cursor_ "rm -rf $B/pre")"
check "Cursor: обычная команда" silent "$(cursor_ "ls $B")"

echo
[ "$fail" -eq 0 ] && echo "Всё сошлось: $pass проверок." || { echo "Провалено $fail из $((pass+fail))."; exit 1; }
