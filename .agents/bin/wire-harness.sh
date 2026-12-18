#!/usr/bin/env bash
# ведомый файл baseline: template/bin/wire-harness.sh; правка — в dgtls/baseline, здесь затирается накатом
# Собирает настройку гейтов для харнессов, читающих не то же, что Claude Code.
#
#   .agents/bin/wire-harness.sh            собрать
#   .agents/bin/wire-harness.sh --check    ничего не менять; код 1 — расходится
#
# Гейты лежат в одном месте — `.agents/guards/` — а зовут их три харнесса, и
# каждый читает свой файл настройки:
#
#   Claude Code  .claude/settings.json   PreToolUse/PostToolUse, ${CLAUDE_PROJECT_DIR}
#   Codex        .codex/hooks.json       тот же договор
#   Cursor       .cursor/hooks.json      beforeShellExecution/afterShellExecution
#
# Настройка Claude Code коммитится: путь в ней относительный и работает у всех.
# Для Codex и Cursor путь пишется абсолютным, потому что проверить, как они
# разрешают относительный, в этой среде было не на чем — сети до их API нет, и
# гадать о том, чем сторожат прод, нельзя. Абсолютный путь верен ровно для
# этого клона, поэтому оба файла вне git и собираются здесь.
#
# Перечень гейтов — сам каталог: каждый `*.sh`, кроме библиотек `*-lib.sh`.
# Срок и строку состояния гейт объявляет в своей шапке одной строкой:
#
#   # gate: timeout=120 | Проверка форматирования той же версией, что в CI
#   # gate: event=PostToolUse timeout=10 | Мандат на продвижение
#
# `event` по умолчанию `PreToolUse`. Гейт без объявления роняет сборку, а не
# выпадает из перечня: список, набранный руками рядом с каталогом, расходился с
# ним молча — гейт лежал в каталоге и работал у Claude Code, а Codex и Cursor
# его не звали, и прибор при этом печатал «совпадает» (dgtls/baseline#55).
#
# `.claude/settings.json` посевной — в нём разрешения проекта, собирать его
# нельзя. Поэтому он сверяется с каталогом: гейт, не подключённый там, и
# подключение гейта, которого в каталоге нет, — расхождение, код 1.
#
# Отсюда правило для всех: **склонировал репозиторий — запусти накат**. Иначе
# нет ни git-хуков, ни гейтов Codex и Cursor. Что у кого стоит, печатает
# `.agents/bin/doctor.sh`.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
GUARDS="$ROOT/.agents/guards"
MODE=write
[ "${1:-}" = "--check" ] && MODE=check

if [ ! -d "$GUARDS" ]; then
  echo "нет $GUARDS — гейты не накатаны, собирать нечего" >&2
  exit 1
fi

# Перечень: строки `имя|событие|срок|сообщение`. Разбор — до первой записи:
# при отказе ни один файл не тронут.
GATES=""
bad=""
while IFS= read -r f; do
  name="$(basename "$f" .sh)"
  case "$name" in *-lib) continue ;; esac
  decl="$(grep -m1 -E '^# gate:' "$f" | sed -E 's/^# gate:[[:space:]]*//')"
  if [ -z "$decl" ]; then
    bad+="  $name.sh — нет строки объявления «# gate: timeout=<сек> | <строка состояния>»"$'\n'
    continue
  fi
  opts="${decl%%|*}"
  msg="$(printf '%s' "${decl#*|}" | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//')"
  event=PreToolUse timeout=""
  for o in $opts; do
    case "$o" in
      event=PreToolUse|event=PostToolUse) event="${o#event=}" ;;
      timeout=*) timeout="${o#timeout=}" ;;
      *) timeout="!$o" ;;
    esac
  done
  if [ "$decl" = "$opts" ] || [ -z "$msg" ] || ! [[ "$timeout" =~ ^[0-9]+$ ]] \
     || [[ "$msg" == *[\"\\]* ]]; then
    bad+="  $name.sh — объявление не разобрано: «$decl»; форма «# gate: [event=PostToolUse] timeout=<сек> | <строка без кавычек>»"$'\n'
    continue
  fi
  GATES+="$name|$event|$timeout|$msg"$'\n'
done < <(find "$GUARDS" -maxdepth 1 -type f -name '*.sh' | LC_ALL=C sort)

if [ -n "$bad" ]; then
  printf 'гейт без объявления не собирается — иначе он молча выпадет у Codex и Cursor:\n%s' "$bad" >&2
  printf 'библиотека, а не гейт, — имя на -lib.sh\n' >&2
  exit 2
fi

# Записи гейтов одного события на языке харнесса.
entries() { # <PreToolUse|PostToolUse> <codex|cursor>
  local want="$1" dialect="$2" first=1 name event timeout msg
  while IFS='|' read -r name event timeout msg; do
    [ -n "$name" ] && [ "$event" = "$want" ] || continue
    [ "$first" = 1 ] || printf ',\n'
    first=0
    if [ "$dialect" = codex ]; then
      printf '          {\n            "type": "command",\n            "command": "%s/%s.sh",\n            "timeout": %s,\n            "statusMessage": "%s"\n          }' \
        "$GUARDS" "$name" "$timeout" "$msg"
    else
      printf '      {\n        "command": "%s/%s.sh",\n        "timeout": %s\n      }' \
        "$GUARDS" "$name" "$timeout"
    fi
  done <<< "$GATES"
}
has_event() { printf '%s' "$GATES" | cut -d'|' -f2 | grep -qx "$1"; }

codex_json() {
  printf '{\n  "hooks": {'
  local sep=''
  for ev in PreToolUse PostToolUse; do
    has_event "$ev" || continue
    printf '%s\n    "%s": [\n      {\n        "matcher": "Bash",\n        "hooks": [\n' "$sep" "$ev"
    entries "$ev" codex
    printf '\n        ]\n      }\n    ]'
    sep=','
  done
  printf '\n  }\n}\n'
}

cursor_json() {
  printf '{\n  "version": 1,\n  "hooks": {'
  local sep='' ev cev
  for ev in PreToolUse PostToolUse; do
    has_event "$ev" || continue
    case "$ev" in PreToolUse) cev=beforeShellExecution ;; *) cev=afterShellExecution ;; esac
    printf '%s\n    "%s": [\n' "$sep" "$cev"
    entries "$ev" cursor
    printf '\n    ]'
    sep=','
  done
  printf '\n  }\n}\n'
}

rc=0
put() { # <файл> <генератор>
  local dst="$ROOT/$1" gen="$2" tmp
  tmp="$(mktemp)"
  "$gen" > "$tmp"
  if [ -f "$dst" ] && cmp -s "$tmp" "$dst"; then
    printf '  %-24s совпадает\n' "$1"
    rm -f "$tmp"
    return 0
  fi
  if [ "$MODE" = check ]; then
    if [ -f "$dst" ]; then
      printf '  %-24s расходится — пути не от этого клона или перечень гейтов другой? запусти накат\n' "$1"
      rc=1
    else
      # Отсутствие — не расхождение, и это не снисхождение. Файл вне git по
      # устройству (пути в нём абсолютные), кладёт его накат, а сверка у
      # потребителя смотрит чекаут, где наката не было и быть не могло. Код 1
      # здесь красил еженедельное задание всегда и независимо от дрейфа —
      # прибор, у которого не бывает зелёного, перестают читать (#15).
      #
      # В живом клоне это видно тем же выводом и `doctor.sh`, где и важно:
      # «нет гейтов» — повод запустить накат, а не повод отбить чужой прогон.
      printf '  %-24s нет — вне git, кладётся накатом; в чекауте его и не будет\n' "$1"
    fi
    rm -f "$tmp"
    return 0
  fi
  mkdir -p "$(dirname "$dst")"
  mv "$tmp" "$dst"
  printf '  %-24s собран под этот клон\n' "$1"
}

put .codex/hooks.json codex_json
put .cursor/hooks.json cursor_json

# Сверка посевного `.claude/settings.json` с каталогом. Сравнивается подключение
# (событие и файл гейта), а не срок и строка: их проект вправе держать своими.
settings=".claude/settings.json"
if [ ! -f "$ROOT/$settings" ]; then
  printf '  %-24s нет — посевной, кладётся накатом\n' "$settings"
elif ! command -v python3 >/dev/null 2>&1; then
  # Несверенное не выдаётся за совпавшее.
  printf '  %-24s не сверен — нет python3\n' "$settings"
  rc=1
else
  report="$(printf '%s' "$GATES" | python3 -c '
import json, re, sys
path = sys.argv[1]
want = set()
for line in sys.stdin.read().splitlines():
    if line:
        name, event = line.split("|")[:2]
        want.add((event, name))
try:
    hooks = json.load(open(path, encoding="utf-8")).get("hooks", {})
except (OSError, ValueError) as e:
    print("не читается: %s" % e)
    sys.exit(0)
have = set()
for event, groups in hooks.items():
    for group in groups or []:
        for hook in group.get("hooks", []):
            m = re.search(r"\.agents/guards/([^/\"\s]+)\.sh", hook.get("command", ""))
            if m:
                have.add((event, m.group(1)))
for event, name in sorted(want - have):
    print("не подключён %s.sh (%s) — у Claude Code этого гейта нет" % (name, event))
for event, name in sorted(have - want):
    print("подключён %s.sh (%s), которого нет в .agents/guards/" % (name, event))
' "$ROOT/$settings")"
  if [ -z "$report" ]; then
    printf '  %-24s гейты совпадают с каталогом\n' "$settings"
  else
    printf '%s\n' "$report" | while IFS= read -r line; do
      printf '  %-24s %s\n' "$settings" "$line"
    done
    printf '  %-24s посевной и не собирается — подключить руками\n' "$settings"
    rc=1
  fi
fi
exit "$rc"
