#!/usr/bin/env bash
# ведомый файл baseline: template/guards/prod-access-guard.sh; правка — в dgtls/baseline, здесь затирается накатом
# gate: timeout=10 | Проверка декларации локального повтора
# PreToolUse/Bash: прод-хост не трогается, пока не записана декларация повтора.
#
# Зачем: правило «сначала минимальный повтор локально, прод только как
# подтверждение» живёт в памяти агента и проигрывает инерции — когда SSH уже
# открыт, следующая проба на проде дешевле локального теста. Замер 16.08.2026:
# четыре замера на проде до первого локального теста, который занял 0,6 с и дал
# более твёрдый ответ. Хук ставит правило в точку действия.
#
# Что считается касанием прода: ssh/scp/rsync/sftp на хост из `PROD_HOST_RE` в
# любом месте команды — и «дебажный» путь скопировать скрипт на хост, и запуск
# внутри прод-контейнера мимо коммитов.
#
# DECISION 04.09.2026: `ssh`, чья удалённая команда стоит в белом списке
# `PROD_READ_RE`, проходит без декларации. Прежде дверь была одна на чтение и
# запись, и это расходилось с правилом проекта «читать хост можно свободно,
# граница проходит по записи»: команда наблюдения останавливалась ровно там,
# где работа должна идти сама. Список — данные, а не проза в коде, и `cat` в
# него не входит: чтение произвольного файла на проде выносит в транскрипт
# значения из `.env`. `curl` входит, но проходит только без метода записи и без
# тела — одно имя стоит по обе стороны границы, и различают их аргументы.
# Пусто — гейт работает по-старому, одной дверью. Копирование (`scp`, `rsync`,
# `sftp`) послаблением не пользуется ни в одну сторону: скачивание отличается
# от закачивания одним аргументом, а цена ошибки несимметрична.
#
# Что требуется: файл из `PROD_DECL_FILE` (вне git), свежий, с полями:
#
#   задача: <номер или короткое имя работы>
#   повтор: есть — <тест или команда локального повтора>
#     либо: невозможен — <почему именно>
#     либо: не требуется — диагностика <какой жалобы или инцидента>
#     либо: не бага — <как переформулирован дефект>
#
# Декларация не спрашивает разрешения у владельца — она заставляет агента
# произнести классификацию до касания прода. Файл остаётся следом для лога.
#
# Хост, пути и сроки — в `.agents/guards.conf`. Хост не назван — гейт молчит,
# и об этом говорит `doctor.sh`.
#
# Зовётся тремя харнессами: Claude Code, Codex и Cursor. Договор разбирает
# `guards-lib.sh`.
#
# Контрольные случаи: `.agents/bin/test-guards.sh`.
set -uo pipefail

. "$(dirname "${BASH_SOURCE[0]}")/guards-lib.sh"
guards_load

guards_read
cmd=$(guards_bare "$GUARDS_CMD")
[ -n "$cmd" ] || exit 0
[ -n "$PROD_HOST_RE" ] || exit 0

# Хост назван в начале команды, после разделителя или внутри подстановки.
printf '%s' "$cmd" \
  | grep -qE "(^|[;&|[:space:]($])(ssh|scp|rsync|sftp)[[:space:]][^;&|]*($PROD_HOST_RE)" || exit 0

# Чтение по белому списку: `ssh <хост> <команда наблюдения>` без декларации.
#
# Разбирается только та форма, которую видно целиком. Обрезанная кавычка,
# перенаправление, обратные кавычки и подстановка означают, что часть удалённой
# команды сюда не дошла, — такую строку гейт не судит и требует декларацию.
prod_seg_read_ok() { # <один вызов ssh>
  local seg="$1" rest host remote q
  for q in '"' "'"; do
    [ $(( $(printf '%s' "$seg" | tr -cd "$q" | wc -c) % 2 )) -eq 0 ] || return 1
  done
  rest=${seg#*ssh }
  set -f
  # shellcheck disable=SC2086
  set -- $rest
  set +f
  host=''
  while [ $# -gt 0 ]; do
    case "$1" in
      # Ключи с отдельным значением: пропускаются парой, иначе значение
      # прочиталось бы как имя хоста.
      -o|-p|-i|-l|-F|-J|-b|-c|-D|-E|-I|-L|-m|-O|-Q|-R|-S|-W|-w)
        [ $# -ge 2 ] || return 1
        shift 2 ;;
      -*) shift ;;
      *)  host="$1"; shift; break ;;
    esac
  done
  [ -n "$host" ] || return 1
  remote="$*"
  # Вход без команды — это сессия, а не чтение: что в ней будет, не видно.
  [ -n "$remote" ] || return 1
  remote=$(printf '%s' "$remote" | sed -E "s/^\"(.*)\"$/\1/; s/^'(.*)'\$/\1/")
  printf '%s' "$remote" | grep -q '[<>`]' && return 1
  printf '%s' "$remote" | grep -qF '$(' && return 1
  # Запрос по HTTP читает, пока у него нет метода записи и тела. Это условие
  # проверяется здесь, а не списком: `curl` — одно имя на обе стороны границы,
  # и различает их не команда, а её аргументы (лог Loki и `/health` читаются
  # именно им).
  printf '%s' "$remote" \
    | grep -qE -- '(-X|--request)[[:space:]]*(POST|PUT|PATCH|DELETE)|(^| )(-d|--data([-a-z]*)?|-F|--form|-T|--upload-file)([[:space:]]|=)' \
    && return 1
  # Каждое звено: начало звена — из `PROD_READ_RE`, звено после `|` — фильтр
  # из `PROD_FILTER_RE` без пути в аргументах (`| grep x /opt/app/.env` читает
  # файл, а не вывод). До 25.10.2026 судилось только первое слово, и `ssh хост
  # 'docker ps | grep db'` уходило в декларацию целиком.
  local kind part parts
  if command -v python3 >/dev/null 2>&1; then
    parts=$(printf '%s' "$remote" | python3 -I "$(dirname "${BASH_SOURCE[0]}")/cmd_text.py" remote-parts 2>/dev/null) || return 1
  else
    printf '%s' "$remote" | grep -q '[;&|]' && return 1
    parts="first	$remote"
  fi
  while IFS='	' read -r kind part; do
    [ -n "$part" ] || continue
    if [ "$kind" = pipe ] && [ -n "${PROD_FILTER_RE:-}" ] \
       && printf '%s' "$part" | grep -qE "^($PROD_FILTER_RE)([[:space:]]|$)" \
       && ! printf '%s' "$part" | grep -q '/'; then
      continue
    fi
    printf '%s' "$part" | grep -qE "^($PROD_READ_RE)([[:space:]]|$)" || return 1
  done <<PARTS
$parts
PARTS
  return 0
}

# Послабление даётся строке целиком, а не первому вызову в ней: судится каждый
# `ssh` на прод-хост. Иначе `ssh <хост> uptime && ssh <хост> docker restart`
# проходил бы по первой половине — разобрано до контрольных случаев, но такой
# случай теперь стоит в наборе.
prod_read_allowed() {
  [ -n "${PROD_READ_RE:-}" ] || return 1
  # Копирование послаблением не пользуется — ни в одну сторону.
  printf '%s' "$cmd" \
    | grep -qE "(^|[;&|[:space:]($])(scp|rsync|sftp)[[:space:]][^;&|]*($PROD_HOST_RE)" && return 1
  # Вызовы ssh режутся по разделителям вне кавычек (`cmd_text.py`): прежний
  # `[^;&|]*` резал `ssh хост 'systemctl … | grep …; free'` посреди кавычек, и
  # чтение уходило в декларацию (dgtls/baseline#157). Без python3 —
  # прежний разбор: он строже, а не мягче.
  local seg seen=0 segs
  if command -v python3 >/dev/null 2>&1; then
    segs=$(printf '%s' "$cmd" | python3 -I "$(dirname "${BASH_SOURCE[0]}")/cmd_text.py" ssh-segments 2>/dev/null) \
      || segs=$(printf '%s' "$cmd" | grep -oE "(^|[;&|]|&&|\|\|)[[:space:]]*ssh[[:space:]][^;&|]*")
  else
    segs=$(printf '%s' "$cmd" | grep -oE "(^|[;&|]|&&|\|\|)[[:space:]]*ssh[[:space:]][^;&|]*")
  fi
  while IFS= read -r seg; do
    [ -n "$seg" ] || continue
    printf '%s' "$seg" | grep -qE "($PROD_HOST_RE)" || continue
    seen=1
    prod_seg_read_ok "$seg" || return 1
  done <<EOF
$segs
EOF
  [ "$seen" = 1 ]
}

prod_read_allowed && exit 0

max_age_min="${REPRO_MAX_AGE_MIN:-$PROD_DECL_MAX_AGE_MIN}"

# Где декларация. Харнесс зовёт хук с корнем главного клона, а работа идёт в
# рабочем дереве, и декларация, записанная там, не находилась (dgtls/baseline#72);
# декларация, которую пишет сама команда (`printf … > tmp/repro/PROD-ACCESS.md;
# ssh …`), к моменту хука ещё не на диске. Вместе — 47 отказов «устарела» за две
# недели в проекте-потребителе (dgtls/baseline#157). Порядок: текст из команды,
# затем самый свежий файл среди корней — рабочей копии команды и проекта.
decl_text_file=''
if [ -n "${REPRO_DECL_FILE:-}" ]; then
  decl="$REPRO_DECL_FILE"
else
  decl=''
  while IFS= read -r root; do
    [ -n "$root" ] || continue
    cand="$root/$PROD_DECL_FILE"
    [ -f "$cand" ] || continue
    if [ -z "$decl" ] || [ "$cand" -nt "$decl" ]; then decl="$cand"; fi
  done <<EOF
$(git -C "$(guards_cmd_dir "$cmd")" rev-parse --show-toplevel 2>/dev/null)
$GUARDS_ROOT
EOF
  [ -n "$decl" ] || decl="$GUARDS_ROOT/$PROD_DECL_FILE"
fi
if command -v python3 >/dev/null 2>&1; then
  written=$(printf '%s' "$GUARDS_CMD_FULL" \
    | CMD_TEXT_BASE="$(guards_cmd_dir "$cmd")" python3 -I "$(dirname "${BASH_SOURCE[0]}")/cmd_text.py" written "$decl" 2>/dev/null) \
    || written=$(printf '%s' "$GUARDS_CMD_FULL" \
      | CMD_TEXT_BASE="$(guards_cmd_dir "$cmd")" python3 -I "$(dirname "${BASH_SOURCE[0]}")/cmd_text.py" written "$PROD_DECL_FILE" 2>/dev/null) \
    || written=''
  if [ -n "$written" ]; then
    decl_text_file=$(mktemp)
    trap 'rm -f "$decl_text_file"' EXIT
    printf '%s\n' "$written" > "$decl_text_file"
    decl="$decl_text_file"
  fi
fi

template="Перед касанием прода запиши декларацию в $PROD_DECL_FILE:

задача: <номер или короткое имя>
повтор: есть — <тест/команда локального повтора>
  (либо: невозможен — <причина>; не требуется — диагностика <чего>; не бага — <что вместо>)

Правило: сначала минимальный повтор локально, прод — только как подтверждение. Декларация — твоя классификация, а не вопрос владельцу."

if [ ! -f "$decl" ]; then
  guards_deny "Прод-хост без декларации повтора. $template"
fi

if [ -z "$(find "$decl" -mmin "-$max_age_min" 2>/dev/null)" ]; then
  guards_deny "Декларация повтора устарела (старше $((max_age_min / 60)) ч) — работа, скорее всего, уже другая. Перепиши $PROD_DECL_FILE под текущую задачу. $template"
fi

if ! grep -qE '^задача:[[:space:]]*[^[:space:]]' "$decl"; then
  guards_deny "В декларации не названа задача. $template"
fi

if ! grep -qE '^повтор:[[:space:]]*(есть|воспроизведён|невозможен|не требуется|не бага)([[:space:]]*(—|-)[[:space:]]*[^[:space:]]|[[:space:]]*$)' "$decl"; then
  guards_deny "В декларации нет заполненной строки «повтор:» с одним из состояний: есть / невозможен / не требуется / не бага. $template"
fi

# Состояние без причины после тире допускается только у «есть»/«воспроизведён»
# (там причина — сам тест). Остальные три обязаны объяснить себя.
if grep -qE '^повтор:[[:space:]]*(невозможен|не требуется|не бага)[[:space:]]*$' "$decl"; then
  state=$(grep -oE '^повтор:[[:space:]]*[^[:space:]]+( [^[:space:]—-]+)?' "$decl" | head -1 | sed 's/^повтор:[[:space:]]*//')
  guards_deny "Состояние «повтор: $state» требует причины после тире: почему невозможен, что диагностируется или как переформулирован дефект."
fi

exit 0
