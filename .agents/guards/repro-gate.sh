#!/usr/bin/env bash
# ведомый файл baseline: template/guards/repro-gate.sh; правка — в dgtls/baseline, здесь затирается накатом
# gate: timeout=10 | Проверка поля «Локальный повтор» в задаче
# PreToolUse/Bash: PR не создаётся, пока в задаче не записано поле о локальном
# повторе.
#
# Зачем: классификация «бага / не бага / повтор невозможен» должна прозвучать
# до того, как работа поехала в PR, — а не восстанавливаться потом по журналу.
# Замер 16.08.2026: блокировка оказалась поведением по замыслу, и это выяснилось
# после дня замеров на проде, хотя логика воспроизводилась локальным тестом с
# одной фикстурой.
#
# Как работает: из команды `gh pr create` достаются ссылки на задачи
# (`<org>/<репозиторий>#N` в любом месте команды, `#N` при заданном `--repo`).
# Для каждой ищется `docs/tasks/<префикс>-NNNN.md`; хотя бы в одном из найденных
# обязано стоять поле:
#
#   Локальный повтор: воспроизведён — тест: <какой>
#     либо: воспроизведён — контур: <что прогнали>
#     либо: воспроизведён — экран: <что увидели>
#     либо: невозможен локально / не требуется / не бага — <причина>
#
# Запасной выход для PR, которым поле не положено (продвижения, зеркала, правки
# документов): строка «Локальный повтор: не требуется — <причина>» прямо в теле
# PR. Она видна ревьюеру — отписка будет на виду.
#
# Организация и соответствие «репозиторий → префикс файла задачи» берутся из
# манифеста, а не из кода: второй список тех же репозиториев разошёлся бы с
# первым молча. Где манифест лежит — `TASKS_MANIFEST` в `.agents/guards.conf`,
# по умолчанию `repos/repos.yaml` или `.agents/repos.yaml`. Манифеста нет —
# гейт молчит.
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

# Запасной выход: явная строка в теле PR. Тело бывает в самой команде
# (`--body '…'`) и в файле (`--body-file путь`) — длинное тело пишут файлом, и
# читать одну командную строку значит отбивать его строку, которая в теле PR
# есть. Относительный путь считается от каталога команды (`cd`, `git -C`, cwd
# харнесса): от корня клона он находил не тот файл или никакой. Переменная,
# присвоенная в той же команде (`S=…; … --body-file $S/pr.md`), раскрывается.
# Файл тела, которого ещё нет на диске (его пишет соседний вызов того же хода),
# — не отказ: ссылки на задачи тогда берутся из коммитов ветки ниже
# (dgtls/baseline#157).
repro_body=$cmd
body_unread=''
body_file=$(printf '%s' "$cmd" | sed -nE 's/.*--body-file[[:space:]]+("([^"]+)"|'"'"'([^'"'"']+)'"'"'|([^[:space:]]+)).*/\2\3\4/p')
if [ -n "$body_file" ]; then
  if command -v python3 >/dev/null 2>&1; then
    body_file=$(printf '%s' "$GUARDS_CMD_FULL" \
      | python3 -I "$(dirname "${BASH_SOURCE[0]}")/cmd_text.py" expand "$body_file" 2>/dev/null) || true
  fi
  case $body_file in
    /*) ;;
    *) body_file="$(guards_cmd_dir "$cmd")/$body_file" ;;
  esac
  if [ -f "$body_file" ]; then
    repro_body="$cmd
$(cat "$body_file" 2>/dev/null || true)"
  else
    body_unread="$body_file"
  fi
fi

if printf '%s' "$repro_body" | grep -qE 'Локальный повтор:[[:space:]]*не требуется[[:space:]]*[—-][[:space:]]*[^[:space:]]'; then
  exit 0
fi

# Задачи — из рабочего дерева команды (`guards_tasks_dir`), имена файлов — из
# манифеста и `TASKS_FILE_GLOB` (`guards_task_file`). Манифеста нет — гейт молчит.
manifest=$(guards_manifest)
[ -n "$manifest" ] || exit 0
org=$(printf '%s' "$manifest" | head -1 | cut -f1)

prefix_for() { # <репозиторий>
  printf '%s' "$manifest" | awk -F'\t' -v r="$1" '$2 == r { print $3; exit }'
}

# PR в репозиторий не из манифеста — не наш трекер: файла задачи для него здесь
# нет и не будет, и отказ «нет ссылки на задачу» на нём ложный. Замер
# 26.10–05.11.2026: PR в личные репозитории и в чужие проекты, отбитые так.
pr_repo=$(printf '%s' "$cmd" | grep -oE -- '(--repo|-R)[[:space:]]+[^[:space:];&|]+' | head -1 \
            | sed -E 's/^(--repo|-R)[[:space:]]+//; s#^https://github\.com/##; s#\.git$##')
if [ -n "$pr_repo" ] && { [ "${pr_repo%%/*}" != "$org" ] || [ -z "$(prefix_for "${pr_repo#*/}")" ]; }; then
  exit 0
fi

needs_eyes=0
if [ -n "$EYES_REPO_RE" ] \
   && git config --get remote.origin.url 2>/dev/null | grep -qE "$EYES_REPO_RE"; then
  needs_eyes=1
fi
# В монорепозитории экранная часть — каталог, а не репозиторий, и по origin её
# не отличить. Тогда признак — изменённые в ветке пути.
if [ "$needs_eyes" = 0 ] && [ -n "$EYES_PATH_RE" ]; then
  # База — та, против которой открывается PR, и только потом ветка по
  # умолчанию. Ветки растут из рабочей полосы, а не из прод-ветви: диф против
  # `origin/main` показывает всё, что успело слиться в рабочую ветку до этой
  # ветки, и гейт требует экранного повтора у изменения, где нет ни строки
  # экрана.
  #
  # Замер 07.09.2026: правка сторожей и документов отбита с текстом «правку
  # здесь видит человек», потому что в диф попали шесть фронтовых файлов из
  # чужого PR, слитого в рабочую ветку часом раньше. Отбитый вызов — `gh pr
  # create` в конце связки, поэтому не выполнилось и всё до него, включая
  # коммит.
  base=$(printf '%s' "$cmd" | grep -oE -- '(--base|-B)[[:space:]]+[^[:space:];&|]+' | head -1 | sed -E 's/^(--base|-B)[[:space:]]+//')
  if [ -n "$base" ]; then
    git rev-parse --verify -q "origin/$base^{commit}" >/dev/null 2>&1 && base="origin/$base"
  else
    base=$(git symbolic-ref -q --short refs/remotes/origin/HEAD 2>/dev/null)
    base="${base:-origin/main}"
  fi
  mb=$(git merge-base HEAD "$base" 2>/dev/null)
  if [ -n "$mb" ] && git diff --name-only "$mb" HEAD 2>/dev/null | grep -qE "$EYES_PATH_RE"; then
    needs_eyes=1
  fi
fi

# Поле, записанное в той же команде прибором `repro-field`: к моменту хука его
# ещё нет в файле, и гейт судит его по вызову (`cmd_text.py repro-fields`).
# Ссылки из этих вызовов — тоже ссылки PR на задачи.
field_calls=''
if command -v python3 >/dev/null 2>&1; then
  field_calls=$(printf '%s' "$GUARDS_CMD_FULL" \
    | python3 -I "$(dirname "${BASH_SOURCE[0]}")/cmd_text.py" repro-fields 2>/dev/null) || field_calls=''
fi

files_checked="" files_missing_field="" files_tests_only="" found_field=0
missing_refs="" eyes_refs=""

# Запись из вызова прибора годна — поле есть, как если бы оно стояло в файле.
while IFS="$(printf '\t')" read -r fref ftext; do
  [ -n "$fref" ] || continue
  [ -n "$(guards_task_ref "$fref" "$manifest")" ] || continue
  fline=$(guards_repro_line "$ftext") || continue
  if [ "$needs_eyes" = 1 ] && ! printf '%s' "$fline" | grep -qE "$REPRO_EYES_RE"; then
    files_tests_only="$files_tests_only $fref"
    eyes_refs="$eyes_refs $fref"
    continue
  fi
  found_field=1
done <<EOF
$field_calls
EOF
[ "$found_field" = 1 ] && exit 0

# Где искать ссылки: команда и тело PR. Тела нет на диске — коммиты ветки: номер
# задачи в каждом из них ставит хук коммита, и это та же задача, что в теле.
haystack=$repro_body
if [ -n "$body_unread" ]; then
  base_ref=$(printf '%s' "$cmd" | grep -oE -- '(--base|-B)[[:space:]]+[^[:space:];&|]+' | head -1 | sed -E 's/^(--base|-B)[[:space:]]+//')
  for b in ${base_ref:-main dev}; do
    if git -C "$(guards_cmd_dir "$cmd")" rev-parse --verify -q "origin/$b" >/dev/null 2>&1; then
      haystack="$haystack
$(git -C "$(guards_cmd_dir "$cmd")" log --format=%B "origin/$b..HEAD" 2>/dev/null)"
      break
    fi
  done
fi

# Квалифицированные ссылки <org>/<repo>#N — из любого места.
refs=$(printf '%s' "$haystack" | grep -oE "$org/[A-Za-z0-9_.-]+#[0-9]+" | sort -u)
# Голые #N осмысленны только вместе с --repo.
repo_flag=$(printf '%s' "$cmd" | grep -oE -- "(--repo|-R)[[:space:]]+$org/[A-Za-z0-9_.-]+" | head -1 | awk '{print $2}')
if [ -n "$repo_flag" ]; then
  bare=$(printf '%s' "$haystack" | grep -oE '(^|[^/A-Za-z0-9_.-])#[0-9]+' | grep -oE '#[0-9]+' | sort -u)
  for b in $bare; do refs="$refs
$repo_flag$b"; done
fi

for ref in $refs; do
  [ -n "$ref" ] || continue
  file=$(guards_task_file "$ref" "$manifest" "$cmd")
  [ -n "$file" ] || continue
  files_checked="$files_checked $file"
  if grep -qE "$REPRO_FIELD_RE" "$file"; then
    if [ "$needs_eyes" = 1 ] && ! grep -qE "$REPRO_EYES_RE" "$file"; then
      files_tests_only="$files_tests_only ${file##*/}"
      eyes_refs="$eyes_refs $ref"
    else
      found_field=1
    fi
  else
    files_missing_field="$files_missing_field ${file##*/}"
    missing_refs="$missing_refs $ref"
  fi
done

[ "$found_field" = 1 ] && exit 0

# Отказ отдаёт готовую команду: агент узнаёт правило из отказа, а не из
# документа (замер 02.09–05.11.2026: отказ этого гейта в 66 % сессий с PR,
# около трёх на сессию — поиск файла, дерева и формы поля). Прибор пишет поле в
# нужный файл, гейт засчитывает его вызов в той же команде.
field_bin="$(cd "$(dirname "${BASH_SOURCE[0]}")/../bin" 2>/dev/null && pwd)/repro-field"
fix_line() { # <ссылки> <вид-заглушка>
  local r out=''
  for r in $1; do out="$out$field_bin $r '$2' && "; done
  printf '%s<та же команда>' "$out"
}

hint_head="Повтори ту же команду с префиксом — прибор впишет поле в файл задачи, гейт засчитает его в этой же команде:

"
hint="

Вид: $(printf '%s' "$REPRO_KINDS" | sed 's/|/, /g') — «<вид>: <что проверено>»; либо «невозможен локально — <причина>», «не требуется — <причина>», «не бага — <как переформулировано>». Для PR, которому поле не положено (продвижение, зеркало, документы), — строка «Локальный повтор: не требуется — <причина>» прямо в теле PR."

if [ -n "$files_tests_only" ]; then
  guards_deny "Правку здесь видит человек, и подтверждать её тестами нельзя. В задаче$files_tests_only стоит «воспроизведён — тест», а нужен «контур» или «экран». ${EYES_STAND_HINT:+Поднять локальный контур: $EYES_STAND_HINT. }Замер 16.08.2026: первый же снимок нашёл два блока об одном и том же и сломанный вход, которых не увидел ни один из 644 тестов. $hint_head$(fix_line "$eyes_refs" 'экран: <что увидели>')$hint"
fi

if [ -n "$files_checked" ]; then
  guards_deny "PR ссылается на задачу, но поле «Локальный повтор» не заполнено ни в одной:$files_missing_field. $hint_head$(fix_line "$missing_refs" '<вид>: <что проверено>')$hint"
fi

# Рабочая копия вне манифеста проекта: зеркала задач для неё здесь нет и быть
# не может, файла гейт не найдёт никогда. Тогда полная форма поля прямо в теле
# PR — единственное место, где вид повтора вообще можно объявить.
#
# Замер 07.09.2026: сессия проекта работала в соседнем клоне общей обвязки,
# гейт читал `docs/tasks/` своего корня и отбивал PR, у которого поле было
# заполнено по всей форме. Отказ гасил и push, и коммит.
#
# Сужено до чужого клона намеренно: там, где зеркало есть, поле по-прежнему
# пишется в файл задачи, а не в тело PR.
if [ -z "$files_checked" ]; then
  here=$(git config --get remote.origin.url 2>/dev/null \
           | sed -E 's#\.git$##; s#^.*[:/]([^/]+)/([^/]+)$#\2#')
  if [ -n "$here" ] && [ -z "$(prefix_for "$here")" ] \
     && printf '%s' "$cmd" | grep -qE "$REPRO_FIELD_RE"; then
    exit 0
  fi
fi

[ -z "$body_unread" ] || hint="$hint Файла тела PR нет ($body_unread); ссылки искались в команде и коммитах ветки."
guards_deny "В команде PR не нашлось ни одной ссылки на задачу с файлом в docs/tasks/. Назови задачу ($org/<репозиторий>#N) в теле PR или в вызове прибора. $hint_head$(fix_line "$org/<репозиторий>#N" '<вид>: <что проверено>')$hint"
