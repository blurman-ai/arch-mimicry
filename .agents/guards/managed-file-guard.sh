#!/usr/bin/env bash
# ведомый файл baseline: template/guards/managed-file-guard.sh; правка — в dgtls/baseline, здесь затирается накатом
# gate: timeout=10 | Проверка правки ведомого файла baseline
# PreToolUse: файл с меткой ведомого (её кладёт `agent-init`, текст —
# `MANAGED_MARK` в `guards-lib.sh`) в проекте не правится — следующий накат его
# затрёт, а в другие проекты правка не попадёт. Отказ называет путь в шаблоне.
#
# Что считается правкой: `Edit`/`Write`/`MultiEdit` у Claude Code (поле
# `file_path`), а в команде Bash у трёх харнессов — `sed -i`, `perl -i`,
# перенаправление `>`/`>>` и `tee` (`cmd_text.py edit-targets`). Метка ищется в
# первых пяти строках файла; файла нет или метки нет — пропуск: посевной и свой
# файл проекта правятся свободно, как и шаблон в самом baseline.
#
# Свой прибор вместо шаблонного — запись `replaces:` в `.agents/incubating.yaml`:
# тогда `agent-init` шаблонный не кладёт и метки на месте нет.
#
# Контрольные случаи: `.agents/bin/test-guards.sh`, раздел managed.
set -uo pipefail

. "$(dirname "${BASH_SOURCE[0]}")/guards-lib.sh"
guards_load
guards_read
mark="${MANAGED_MARK:-}"
[ -n "$mark" ] || exit 0
command -v python3 >/dev/null 2>&1 || exit 0

base="${GUARDS_CWD:-$PWD}"
targets=$(printf '%s' "$GUARDS_RAW" | jq -r '.tool_input.file_path // .tool_input.notebook_path // empty' 2>/dev/null)
case "$targets" in
  ''|/*) ;;
  *) targets="$base/$targets" ;;
esac
if [ -n "${GUARDS_CMD_FULL:-$GUARDS_CMD}" ]; then
  more=$(printf '%s' "${GUARDS_CMD_FULL:-$GUARDS_CMD}" \
    | CMD_TEXT_BASE="$(guards_cmd_dir "$GUARDS_CMD")" python3 -I "$(dirname "${BASH_SOURCE[0]}")/cmd_text.py" edit-targets 2>/dev/null)
  targets="$targets
$more"
fi

# Проект может держать свой прибор вместо шаблонного: тогда файл помечен
# ведомым, но правится здесь. Признак — `replaces:` в `.agents/incubating.yaml`
# (тот же формат, что читает `bin/agent-init`). Без этой проверки отказ сам
# отправлял бы к записи, которую не признаёт (замер 30.11.2026: `new.py`
# проекта разошёлся с шаблоном по `--project` и `sync --own-task`).
# Корень ищется по пути самого файла, без `guards_roots`: контрольные случаи
# держат сторож в одиночном каталоге, где `guards-lib.sh` рядом нет.

while IFS= read -r f; do
  [ -n "$f" ] && [ -f "$f" ] || continue
  root="$base"
  probe="$f"
  while [ -n "$probe" ] && [ "$probe" != "/" ]; do
    probe="$(dirname "$probe")"
    if [ -f "$probe/.agents/incubating.yaml" ] || [ -d "$probe/docs/tasks" ]; then
      root="$probe"
      break
    fi
  done
  replaced=""
  if [ -f "$root/.agents/incubating.yaml" ]; then
    replaced="$(grep -oE '^[[:space:]]*replaces:[[:space:]]*\S+' "$root/.agents/incubating.yaml" \
      | sed -E 's/.*replaces:[[:space:]]*//' | tr -d '"'"'" || true)"
    if [ -n "$replaced" ]; then
      rel="${f#"$root"/}"
      printf '%s\n' "$replaced" | grep -qxF "$rel" && continue
    fi
  fi
  line=$(head -5 "$f" 2>/dev/null | grep -m1 -F "$mark:") || continue
  src=$(printf '%s' "$line" | sed -E 's/.*'"$mark"': ([^;]+);.*/\1/')
  repo=$(printf '%s' "$line" | sed -E 's/.*правка — в ([^,]+),.*/\1/')
  guards_deny "$f — ведомый файл baseline ($src): правка здесь затрётся следующим накатом и в другие проекты не попадёт. Правь в $repo и накати (bin/agent-init <проект>); свой прибор вместо шаблонного — запись replaces: в .agents/incubating.yaml."
done <<EOF
$targets
EOF
exit 0
