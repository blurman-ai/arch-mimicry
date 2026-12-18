#!/usr/bin/env bash
# ведомый файл baseline: template/guards/guards-lib.sh; правка — в dgtls/baseline, здесь затирается накатом
# Общее для гейтов: чтение конфигурации проекта, разбор входа и ответ харнессу.
#
# Подключается точкой, самостоятельно не запускается. Гейты лежат здесь, а не в
# `.claude/`, потому что их зовут три разных харнесса: у Claude Code и Codex
# договор общий (`PreToolUse`, `tool_input.command`, `hookSpecificOutput`), у
# Cursor свой (`beforeShellExecution`, `command`, `permission`). Скрипт один;
# на каком языке отвечать, он узнаёт по форме входа, а не по настройке — иначе
# в одном из трёх мест настройка молча разойдётся с правдой.
#
# Конфигурация лежит в `.agents/guards.conf` и в git: настройка через
# `git config` осталась бы в одном клоне, и у второго человека сторож молча
# ничего не сторожил бы.

# Шаблоны гейтов — русский текст и длинное тире, а харнесс зовёт хук без
# локали. Под `C` grep и sed сравнивают по байту: `[—-]` в `REPRO_FIELD_RE`
# не узнаёт тире, которое пишет сам `repro-field`, и заполненное поле не
# засчитывалось никогда (замер 20.11.2026, задача 1321 проекта-источника:
# три отказа подряд).
# Меняется только тип символов: порядок сортировки и формат чисел остаются.
guards_utf8() {
  case "$(locale charmap 2>/dev/null)" in UTF-8 | utf8) return 0 ;; esac
  # Список целиком и без конвейера: под `pipefail` гейтов `locale -a | grep -q`
  # падает по SIGPIPE на первом совпадении, и найденная локаль читается как нет.
  local name known
  known=$(locale -a 2>/dev/null)
  for name in C.UTF-8 C.utf8 en_US.UTF-8 en_US.utf8; do
    if grep -qx "$name" <<<"$known"; then
      unset LC_ALL
      export LC_CTYPE="$name"
      return 0
    fi
  done
}
guards_utf8

guards_load() {
  local root="${CLAUDE_PROJECT_DIR:-${CODEX_PROJECT_DIR:-${CURSOR_PROJECT_DIR:-.}}}"
  PROD_HOST_RE='' PROD_DECL_FILE='tmp/repro/PROD-ACCESS.md'
  PROD_DECL_MAX_AGE_MIN='480' PROD_READ_RE='' PROD_FILTER_RE=''
  SECRETS_PATHS_RE='' SECRETS_TOOL_RE='' SECRETS_TOOL_HINT=''
  EYES_REPO_RE='' EYES_PATH_RE='' EYES_STAND_HINT='' SHARED_STATIC_ANALYSIS=''
  TASKS_FILE_GLOB='{prefix}-{num04}.md' TASKS_MANIFEST=''
  DEPLOY_TARGETS='' DEPLOY_MANDATE_FILE='tmp/deploy/MANDATE'
  DEPLOY_MANDATE_MAX_AGE_MIN='90'
  # Push рабочей ветки — только вместе с PR (`github-write-guard.sh`); пусто в
  # guards.conf — выключено. Ветки полос и перечисленные здесь пушатся одни.
  PUSH_WITH_PR='1' PUSH_ALONE_BRANCHES='main master dev develop'
  # Вопрос владельцу — только на создание PR (вместе с push одной командой) и
  # на перечень `ASK_ALWAYS_RE`; остальная запись в GitHub проходит молча
  # (`guards_quiet_allows`). Пусто в guards.conf — спрашивается всё, как раньше.
  ASK_ONLY_PR_CREATE='1' PROD_BRANCHES=''
  ASK_ALWAYS_RE='gh[[:space:]]+repo[[:space:]]+(delete|archive|rename|edit|transfer|create)|gh[[:space:]]+(ruleset|secret|variable|environment)[[:space:]]|gh[[:space:]]+(issue|label|release|project)[[:space:]]+(delete|transfer)|gh[[:space:]]+project[[:space:]]+field-delete|gh[[:space:]]+workflow[[:space:]]+(enable|disable)|gh[[:space:]]+pr[[:space:]]+merge[^;&|]*--admin|(-X|--method|--request)[[:space:]]*DELETE|deleteRef|deleteRepository|deleteIssue|/protection|/rulesets|/actions/(secrets|variables)|/collaborators|/hooks|/keys|/environments'
  # Метка ведомого файла — та же строка, что `MANAGED_MARK` в bin/agent-init;
  # совпадение сверяет bin/selftest.sh. Пусто в guards.conf — сторож молчит.
  MANAGED_MARK='ведомый файл baseline'
  # shellcheck disable=SC1090
  [ -f "$root/.agents/guards.conf" ] && . "$root/.agents/guards.conf"
  # Модуль приносит значения, которых проект не написал сам: тексты отказов
  # приёмки. Непустое значение проекта сильнее — пустое значит «не решено», а не
  # «выключить». Тот же порядок у `closing_note` в хуке коммита и в гейте CI.
  local conf key
  for conf in "$root"/.agents/modules/*/guards.conf; do
    [ -f "$conf" ] || continue
    for key in $(sed -n 's/^\([A-Z_][A-Z0-9_]*\)=.*/\1/p' "$conf"); do
      [ -n "${!key:-}" ] && continue
      eval "$(grep -E "^$key=" "$conf" | head -1)"
    done
  done
  GUARDS_ROOT="$root"
}

# Вход читается один раз: со stdin его больше не взять.
#
# `GUARDS_DIALECT` — `codex` (он же Claude Code) или `cursor`. Узнаётся по полю,
# а не по имени вызвавшего: имена меняются, форма договора нет. Не разобрался —
# гейт молчит: сторож, падающий на неожиданном входе, ломает работу вместо
# того, чтобы её защищать.
#
# `GUARDS_RAW` остаётся целиком: PostToolUse-хуку нужен ответ инструмента, а
# читать stdin второй раз некому. `GUARDS_CWD` — каталог, где выполняется
# команда; хук зовётся из корня проекта, а работа в зонте над `repos/` идёт в
# другом репозитории, и по своему `$PWD` этого не узнать.
guards_read() {
  local raw
  raw=$(cat 2>/dev/null) || raw=''
  GUARDS_RAW="$raw"
  GUARDS_CMD=''
  GUARDS_DIALECT=''
  GUARDS_CWD=''
  [ -n "$raw" ] || return 0
  GUARDS_CWD=$(printf '%s' "$raw" | jq -r '.cwd // ""' 2>/dev/null) || GUARDS_CWD=''
  GUARDS_CMD=$(printf '%s' "$raw" | jq -r '.tool_input.command // ""' 2>/dev/null) || GUARDS_CMD=''
  if [ -n "$GUARDS_CMD" ]; then
    GUARDS_DIALECT=codex
    GUARDS_CMD_FULL="$GUARDS_CMD"
    guards_tally seen
    return 0
  fi
  GUARDS_CMD=$(printf '%s' "$raw" | jq -r '.command // ""' 2>/dev/null) || GUARDS_CMD=''
  [ -n "$GUARDS_CMD" ] && GUARDS_DIALECT=cursor
  GUARDS_CMD_FULL="$GUARDS_CMD"
  guards_tally seen
  return 0
}

# Счётчик решений по гейтам: строка «время, гейт, решение, язык харнесса» на
# каждый вызов (`seen`) и на каждый ответ (`deny`/`ask`/`allow`). Доля отказов
# гейта — `.agents/bin/guards-stats`. Файл — в общем каталоге git клона, один на
# все его деревья и вне истории; `GUARDS_TALLY_FILE` подменяет его в
# контрольных случаях. Сбой записи гейт не останавливает.
guards_tally() { # <решение>
  local file="${GUARDS_TALLY_FILE:-}" gate
  if [ -z "$file" ]; then
    file=$(git -C "${GUARDS_CWD:-.}" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || return 0
    file="$file/guards-decisions.tsv"
  fi
  gate=$(basename "$0" .sh)
  printf '%s\t%s\t%s\t%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$gate" "$1" "${GUARDS_DIALECT:-codex}" \
    >>"$file" 2>/dev/null || true
}

# Тело heredoc — данные, а не команды. `python3 - <<PY … PY`, `cat > f <<EOF …
# EOF`: всё между меткой и её закрытием уходит в файл или на вход программе, и
# разделители внутри принадлежат тексту, а не оболочке.
#
# Замер 07.09.2026 в проекте-источнике: правка самих сторожей была отбита
# гейтом повтора, потому что в питоновской строке внутри heredoc стоял пример
# связки push и создания PR. Гейт увидел вызов после `&&` и потребовал ссылку
# на задачу у команды, которая ничего наружу не отправляет. Второй раз тем же
# вечером — на этой же правке.
guards_bare() { # <команда> → она же без тел heredoc
  # Тело вырезается не всегда: `bash <<EOF … EOF`, `sh`, `ssh host <<EOF`,
  # `eval`, `xargs` **исполняют** его, и вызов внутри — настоящий вызов. Замер
  # 07.09.2026, сразу после первой редакции этой функции: `bash <<EOF` с
  # `git push` внутри проходил мимо сторожа. Поэтому строка, открывающая
  # heredoc, сначала проверяется на исполнителя, и при нём не вырезается ничего.
  printf '%s' "$1" | awk '
    BEGIN { runs = "(^|[[:space:];&|(])(sudo[[:space:]]+|env[[:space:]]+|nohup[[:space:]]+|timeout[[:space:]]+[^[:space:]]+[[:space:]]+)*((ba|z|k|da)?sh|ssh|eval|xargs)([[:space:]]|$)" }
    !inside && match($0, /<<-?[[:space:]]*[\x27"]?[A-Za-z_][A-Za-z0-9_]*[\x27"]?/) {
      if ($0 ~ runs) { print; next }
      tag = substr($0, RSTART, RLENGTH)
      gsub(/^<<-?[[:space:]]*/, "", tag)
      gsub(/[\x27"]/, "", tag)
      print
      inside = 1
      next
    }
    inside && $0 ~ "^[[:space:]]*" tag "[[:space:]]*$" { inside = 0; next }
    !inside { print }
  '
}

# Вызов, а не упоминание: начало команды, разделитель или подстановка. Без этой
# привязки гейт ловит собственную самопроверку и любой текст в кавычках.
# `\|` — альтернатива в регулярном выражении (`grep -n "a\|gh pr create"`), а не
# конвейер: без вырезания строка поиска читалась вызовом и отбивалась
# (dgtls/baseline#157, трижды за одну сессию 05.11.2026).
guards_calls() { # <команда> <регулярное выражение вызова>
  guards_bare "$1" | sed 's/\\|/ /g' | grep -qE "(^|[;&|]|&&|\|\||\\\$\()[[:space:]]*$2"
}

# То же без учёта регистра: у `gh api -X post` метод пишется как придётся.
guards_calls_i() { # <команда> <регулярное выражение вызова>
  guards_bare "$1" | sed 's/\\|/ /g' | grep -qEi "(^|[;&|]|&&|\|\||\\\$\()[[:space:]]*$2"
}

# Отказ и вопрос — на языке того, кто позвал. У Cursor решение зовётся
# `permission`, причина разделена надвое: человеку и агенту. Текст один и тот
# же: расхождение здесь означало бы два источника одной формулировки.
guards_answer() { # <allow|deny|ask> <причина>
  guards_tally "$1"
  if [ "${GUARDS_DIALECT:-codex}" = cursor ]; then
    jq -n --arg p "$1" --arg r "$2" \
      '{permission:$p, user_message:$r, agent_message:$r}'
  else
    jq -n --arg p "$1" --arg r "$2" \
      '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:$p,permissionDecisionReason:$r}}'
  fi
  exit 0
}

# Отказ гасит связку целиком: у `PreToolUse` нет способа выполнить команду
# частично. Отбитый `gh pr create` в конце `git add && git commit && gh pr
# create` означает, что не выполнилось и всё до него, включая коммит, — а
# читается как сорвавшийся PR при сделанном коммите, после чего следующий
# `git commit --amend` попадает в чужой коммит. Замер 07.09.2026: так и
# случилось, правка уехала в мерж-коммит.
#
# Поэтому отказ называет это сам, когда в команде есть разделитель.
guards_deny() { # <причина>
  case "${GUARDS_CMD:-}" in
    *'&&'*|*';'*|*'|'*)
      guards_answer deny "$1 Отказ гасит всю команду: ничего из связки не выполнено, включая коммит." ;;
    *)
      guards_answer deny "$1" ;;
  esac
}
guards_ask()   { guards_answer ask   "$1"; }
# Явное «разрешено» отличается от молчания: молчащий гейт возвращает решение
# харнессу, и там команда может быть спрошена по своим правилам. Мандат уже
# отвечает за это действие — он и говорит «да» вслух.
guards_allow() { guards_answer allow "$1"; }

# --- мандат на продвижение ------------------------------------------------
#
# Одно «да» на первое действие продвижения открывает полосу: PR, мерж,
# перезапуск CI и повторные попытки в том же репозитории проходят молча, пока
# мандат жив. Без него каждый шаг выкладки — отдельный диалог, и человек
# кликает четыре раза там, где решение принял один раз.
#
# Мандат выдаёт не агент, а `deploy-mandate.sh` на PostToolUse: этот хук
# зовётся только после того, как команда была разрешена, то есть мандат —
# след состоявшегося согласия человека. PreToolUse исхода диалога не видит, и
# самому себе выписать мандат гейт не может.
#
# Полоса названа целевой веткой (`цель`). Полоса на `dev` не открывает `main`:
# PR с явной `--base main` под дев-мандатом спрашивает заново.
#
# Свежесть — по времени изменения файла, как у декларации повтора. Полоса
# закрывается сама: сменилась ветка, репозиторий или прошло
# `DEPLOY_MANDATE_MAX_AGE_MIN` минут — снова вопрос.

guards_mandate_path() {
  local f="${DEPLOY_MANDATE_FILE:-tmp/deploy/MANDATE}"
  case "$f" in
    /*) printf '%s' "$f" ;;
    *)  printf '%s/%s' "${GUARDS_ROOT:-.}" "$f" ;;
  esac
}

# Приводит адрес репозитория к виду `org/repo`: в команде он пишется как
# `-R org/repo`, в `origin` — полным URL, и сравнивать надо одно с одним.
guards_repo_slug() { # <url или slug>
  printf '%s' "$1" | sed -E 's#^git@[^:]+:##; s#^[a-z]+://[^/]+/##; s#\.git$##; s#/$##'
}

guards_repo_at() { # <каталог> → org/repo рабочей копии
  local d="${1:-.}"
  [ -d "$d" ] || return 0
  guards_repo_slug "$(git -C "$d" remote get-url origin 2>/dev/null)"
}

guards_branch_at() { # <каталог> → текущая ветка
  local d="${1:-.}"
  [ -d "$d" ] || return 0
  git -C "$d" branch --show-current 2>/dev/null
}

# Полоса, которой отвечает это действие. Ветка назначения названа и объявлена
# полосой — она и есть полоса. Обычная рабочая ветка полосу не называет, и тогда
# берётся первая объявленная — самая узкая.
#
# Угадывать по `default_branch` пробовали и отказались: замер 04.09.2026 — в источнике
# ветка по умолчанию `main`, а работа по правилу проекта возвращается в `dev`.
# Ветка по умолчанию отвечает на другой вопрос. Порядок в `DEPLOY_TARGETS`
# объявляет проект, и ошибка догадки стоит одного лишнего вопроса: PR с явной
# базой откроет свою полосу сам, когда его разрешат.
guards_lane_for() { # <ветка назначения> <каталог, не используется>
  local dest="$1" t
  for t in ${DEPLOY_TARGETS:-}; do
    [ "$dest" = "$t" ] && { printf '%s' "$t"; return 0; }
  done
  printf '%s' "${DEPLOY_TARGETS%% *}"
}

# Мандат жив и внутренне цел. Заполняет MANDATE_REPO/BRANCH/TARGET/PR.
guards_mandate_live() {
  MANDATE_REPO='' MANDATE_BRANCH='' MANDATE_TARGET='' MANDATE_PR=''
  [ -n "${DEPLOY_TARGETS:-}" ] || return 1
  local f; f=$(guards_mandate_path)
  [ -f "$f" ] || return 1
  [ -n "$(find "$f" -mmin "-${DEPLOY_MANDATE_MAX_AGE_MIN:-90}" 2>/dev/null)" ] || return 1
  MANDATE_REPO=$(sed -n 's/^репозиторий:[[:space:]]*//p' "$f" | head -1)
  MANDATE_BRANCH=$(sed -n 's/^ветка:[[:space:]]*//p' "$f" | head -1)
  MANDATE_TARGET=$(sed -n 's/^цель:[[:space:]]*//p' "$f" | head -1)
  MANDATE_PR=$(sed -n 's/^pr:[[:space:]]*//p' "$f" | head -1)
  [ -n "$MANDATE_REPO" ] && [ -n "$MANDATE_BRANCH" ] && [ -n "$MANDATE_TARGET" ] || return 1
  # Цель вне объявленных проектом — мандат считается негодным: список полос
  # ведёт проект, а не файл, который может пережить смену правил.
  printf ' %s ' "$DEPLOY_TARGETS" | grep -q " $MANDATE_TARGET " || return 1
  return 0
}

# Репозиторий, названный в самой команде (`-R org/repo`). Пусто — не назван.
guards_cmd_repo() { # <команда>
  local r
  r=$(printf '%s' "$1" | grep -oE '(-R|--repo)[[:space:]]+[^[:space:];&|]+' | head -1) || return 0
  [ -n "$r" ] || return 0
  guards_repo_slug "$(printf '%s' "$r" | sed -E 's/^(-R|--repo)[[:space:]]+//')"
}

# Рабочая копия, к которой относится команда. Три источника, каждый следующий
# точнее предыдущего: каталог оболочки, `cd <путь> && …` в самой команде,
# `git -C <путь>`.
#
# `cd` разбирается не для красоты: замер 04.09.2026 — `cd <другой репозиторий>
# && git push` выписал мандат на репозиторий и ветку сессии, а не на те, куда
# ушёл push. Мандат на чужой репозиторий пропускал бы там всё молча.
guards_cmd_dir() { # <команда>
  local base="${GUARDS_CWD:-$PWD}" d
  d=$(printf '%s' "$1" | grep -oE '(^|[;&|]|&&)[[:space:]]*cd[[:space:]]+[^[:space:];&|]+' | head -1 \
        | sed -E 's/.*cd[[:space:]]+//') || d=''
  case "$d" in
    '') ;;
    /*) base="$d" ;;
    *)  base="$base/$d" ;;
  esac
  d=$(printf '%s' "$1" | grep -oE 'git[[:space:]]+-C[[:space:]]+[^[:space:];&|]+' | head -1 \
        | sed -E 's/.*-C[[:space:]]+//') || d=''
  case "$d" in
    '')  printf '%s' "$base" ;;
    /*)  printf '%s' "$d" ;;
    *)   printf '%s/%s' "$base" "$d" ;;
  esac
}

# Команда относится к репозиторию мандата.
guards_mandate_same_repo() { # <команда>
  local named; named=$(guards_cmd_repo "$1")
  if [ -n "$named" ]; then
    [ "$named" = "$MANDATE_REPO" ]
    return
  fi
  [ "$(guards_repo_at "$(guards_cmd_dir "$1")")" = "$MANDATE_REPO" ]
}

# Вызов `git push`: между `git` и `push` — только его опции (`-C <путь>`,
# `-c ключ=значение`, `--git-dir=…`). Одно объявление на всех сторожей: прежний
# `git[^;&|]*push` в трёх копиях брал и `git stash push … <путь>`, а путь
# называл веткой — 23 отказа «не удалось определить коммит ветки» за две недели
# в проекте-потребителе (dgtls/baseline#157).
GUARDS_PUSH_RE='git([[:space:]]+-[^[:space:];&|]+([[:space:]]+[^-[:space:];&|][^[:space:];&|]*)?)*[[:space:]]+push([[:space:]]|$)'

# Ветка назначения у `git push`. Пусто — не определилась.
guards_push_dest() { # <команда>
  # Команда сохраняется до `set --`: дальше позиционные параметры заняты
  # разбором, и `$1` означает уже не её. Замер 04.09.2026: у `git push` без
  # аргументов разбор оставлял `$1` пустым, обращение к нему роняло подоболочку
  # под `set -u`, и ветка молча читалась из каталога самого хука — то есть не из
  # того репозитория, к которому относится команда.
  local cmd_str="$1" seg after tok ref='' remote_seen=0
  seg=$(guards_bare "$cmd_str" | grep -oE "${GUARDS_PUSH_RE}[^;&|]*" | head -1)
  [ -n "$seg" ] || return 0
  after=${seg#*[[:space:]]push}
  set -f
  # shellcheck disable=SC2086
  set -- $after
  set +f
  for tok in "$@"; do
    case "$tok" in
      -*) continue ;;
    esac
    if [ "$remote_seen" = 0 ]; then remote_seen=1; continue; fi
    ref=$tok
    break
  done
  if [ -z "$ref" ]; then
    guards_branch_at "$(guards_cmd_dir "$cmd_str")"
    return 0
  fi
  # `src:dst` — важна правая половина: именно она называет, куда ляжет.
  case "$ref" in
    *:*) ref=${ref#*:} ;;
  esac
  printf '%s' "${ref#refs/heads/}"
}

# Разрушающая форма push: мандат её не покрывает никогда. Перезапись и удаление
# истории — из списка «остановись и спроси» даже в автономном режиме.
guards_push_destructive() { # <команда>
  printf '%s' "$1" | grep -qE -- '(^|[[:space:]])(-f|--force|--force-with-lease([=][^[:space:]]*)?|--delete|--mirror|--prune)([[:space:]]|$)' \
    || printf '%s' "$1" | grep -qE '[[:space:]](\+|:)[A-Za-z0-9._/-]+([[:space:]]|$)'
}

# Прод-ветвь репозитория: `PROD_BRANCHES` — записи `org/repo:ветка`.
guards_prod_branch() { # <org/repo> <ветка>
  [ -n "${1:-}" ] && [ -n "${2:-}" ] || return 1
  printf ' %s ' "${PROD_BRANCHES:-}" | grep -qF " $1:$2 "
}

# `gh pr merge` вливает в прод-ветвь — или это нельзя исключить. Базы в команде
# нет: у репозитория с объявленной прод-ветвью она спрашивается у GitHub; не
# ответил — считается продом. `GUARDS_GH` подменяет `gh` в контрольных случаях.
guards_merge_to_prod() { # <команда> <org/repo>
  local repo="$2" seg arg tok base
  [ -n "$repo" ] || return 0
  printf ' %s' "${PROD_BRANCHES:-}" | grep -qF " $repo:" || return 1
  seg=$(guards_bare "$1" | grep -oE 'gh[[:space:]]+pr[[:space:]]+merge[^;&|]*' | head -1)
  arg=''
  set -f
  # shellcheck disable=SC2086
  set -- ${seg#*merge}
  set +f
  while [ $# -gt 0 ]; do
    case "$1" in
      -R|--repo|-t|--subject|-b|--body|-F|--body-file|-A|--author-email|--match-head-commit) shift 2; continue ;;
      -*) shift; continue ;;
    esac
    arg=$1; break
  done
  base=$(timeout 8 "${GUARDS_GH:-gh}" pr view $arg -R "$repo" --json baseRefName --jq .baseRefName 2>/dev/null) || return 0
  [ -n "$base" ] || return 0
  guards_prod_branch "$repo" "$base"
}

# Запись в GitHub, о которой владелец не спрашивается (решение 05.11.2026,
# dgtls/baseline#157: 3 091 вопрос сторожа за 27 дней, из них 1 914 — push и
# PR, 352 — мерж своего PR, около 500 — задачи). Вопрос остаётся на создание
# PR — вместе с push это одна команда и одно «да», — на `ASK_ALWAYS_RE`
# (секреты, настройки, удаление), на разрушающий push, push прямо в ветку
# полосы и мерж в прод-ветвь.
guards_quiet_allows() { # <команда>
  local cmd="$1" here named dest
  [ -n "${ASK_ONLY_PR_CREATE:-}" ] || return 1
  guards_calls "$cmd" 'gh[[:space:]]+pr[[:space:]]+create' && return 1
  [ -n "${ASK_ALWAYS_RE:-}" ] && guards_bare "$cmd" | grep -qEi -- "$ASK_ALWAYS_RE" && return 1
  here=$(guards_repo_at "$(guards_cmd_dir "$cmd")")
  named=$(guards_cmd_repo "$cmd")
  [ -n "$named" ] || named="$here"
  if guards_calls "$cmd" "$GUARDS_PUSH_RE"; then
    [ "$(guards_bare "$cmd" | grep -oE "$GUARDS_PUSH_RE" | wc -l)" -eq 1 ] || return 1
    guards_push_destructive "$cmd" && return 1
    dest=$(guards_push_dest "$cmd")
    [ -n "$dest" ] || return 1
    case " ${PUSH_ALONE_BRANCHES:-} ${DEPLOY_TARGETS:-} HEAD " in
      *" $dest "*) return 1 ;;
    esac
    guards_prod_branch "$here" "$dest" && return 1
  fi
  if guards_calls "$cmd" 'gh[[:space:]]+pr[[:space:]]+merge'; then
    guards_merge_to_prod "$cmd" "$named" && return 1
  fi
  return 0
}

# Действие покрыто живым мандатом. Вид называет вызывающий гейт — он же и
# разбирал команду, второй раз угадывать незачем.
guards_mandate_allows() { # <push|pr-create|pr-merge|ci> <команда>
  local kind="$1" cmd="$2"
  guards_mandate_live || return 1
  guards_mandate_same_repo "$cmd" || return 1
  case "$kind" in
    push)
      guards_push_destructive "$cmd" && return 1
      local dest; dest=$(guards_push_dest "$cmd")
      [ -n "$dest" ] || return 1
      [ "$dest" = "$MANDATE_BRANCH" ] || [ "$dest" = "$MANDATE_TARGET" ]
      ;;
    pr-create)
      # База названа — обязана совпасть с полосой. Не названа — база по
      # умолчанию у репозитория, а она и есть рабочая ветка проекта.
      local base
      base=$(printf '%s' "$cmd" | grep -oE '(-B|--base)[[:space:]]+[^[:space:];&|]+' | head -1 \
               | sed -E 's/^(-B|--base)[[:space:]]+//')
      [ -z "$base" ] || [ "$base" = "$MANDATE_TARGET" ]
      ;;
    pr-merge)
      # Номер PR решает, в какую ветку уедет код, а базы в команде нет. Поэтому
      # мержится молча только тот PR, который открыт под этим же мандатом; чужой
      # номер спрашивает заново — иначе дев-полоса выложила бы прод.
      local num
      num=$(printf '%s' "$cmd" | grep -oE 'pr[[:space:]]+merge[[:space:]]+[0-9]+' | head -1 \
              | grep -oE '[0-9]+$')
      if [ -z "$num" ]; then
        # Без номера мержится PR текущей ветки — она обязана быть веткой мандата.
        [ "$(guards_branch_at "$(guards_cmd_dir "$cmd")")" = "$MANDATE_BRANCH" ]
        return
      fi
      [ -n "$MANDATE_PR" ] && [ "$num" = "$MANDATE_PR" ]
      ;;
    ci) return 0 ;;
    *)  return 1 ;;
  esac
}

# --- поле «Локальный повтор» ------------------------------------------------
# Одно объявление на гейт PR (`repro-gate.sh`) и на прибор записи
# (`.agents/bin/repro-field`): разойдись они, прибор писал бы строку, которую
# гейт не принимает (dgtls/baseline#157).
#
# Вид повтора обязателен, а не галочка. Гейт, принимавший любое «воспроизведён»,
# пропустил правку экрана, проверенную одними юнит-тестами: ни контура, ни
# снимка не было, а поле стояло заполненным (поймано на себе 16.08.2026).
REPRO_KINDS='тест|контур|экран'
REPRO_FIELD_RE="Локальный повтор:[[:space:]]*(воспроизведён|есть)[[:space:]]*[—-][[:space:]]*($REPRO_KINDS)([^[:alpha:]]|\$)|Локальный повтор:[[:space:]]*(невозможен( локально)?|не требуется|не бага)[[:space:]]*[—-][[:space:]]*[^[:space:]]"
# Там, где правку видит человек, «тест» не доказательство: экран проверяется экраном.
REPRO_EYES_RE='Локальный повтор:[[:space:]]*(воспроизведён|есть)[[:space:]]*[—-][[:space:]]*(контур|экран)([^[:alpha:]]|$)'

# Строка поля из короткой записи: «тест: <какой>» → «Локальный повтор:
# воспроизведён — тест: <какой>»; «не требуется — <причина>» и остальные
# состояния — как есть. Негодная запись — код 1 и пустой вывод.
guards_repro_line() { # <запись>
  local text line
  text=$(printf '%s' "$1" | sed -E 's/^[[:space:]]*(Локальный повтор:)?[[:space:]]*//')
  if printf '%s' "$text" | grep -qE "^($REPRO_KINDS)[[:space:]]*:"; then
    text="воспроизведён — $text"
  fi
  line="Локальный повтор: $text"
  printf '%s' "$line" | grep -qE "$REPRO_FIELD_RE" || return 1
  printf '%s' "$line"
}

# Манифест проекта: строки «организация<таб>репозиторий<таб>префикс». Где он —
# `TASKS_MANIFEST`, по умолчанию `repos/repos.yaml` или `.agents/repos.yaml`.
# Нет манифеста или PyYAML — пусто.
guards_manifest() {
  python3 - "$GUARDS_ROOT" "${TASKS_MANIFEST:-}" <<'PY' 2>/dev/null || true
import pathlib, re, sys
try:
    import yaml
except Exception:
    raise SystemExit(0)
root = pathlib.Path(sys.argv[1])
named = sys.argv[2] if len(sys.argv) > 2 else ""
# Названный в guards.conf манифест — единственный: у проекта уже есть список
# репозиториев, и второй разошёлся бы с ним молча.
cands = (root / named,) if named else (root / "repos" / "repos.yaml", root / ".agents" / "repos.yaml")
data = None
for cand in cands:
    if cand.exists():
        try:
            data = yaml.safe_load(cand.read_text(encoding="utf-8")) or {}
        except Exception:
            raise SystemExit(0)
        break
if data is None:
    raise SystemExit(0)
for entry in (data.get("repos") or []) + (data.get("tracker_extra_repos") or []):
    m = re.match(r"https://github\.com/([^/]+)/([^/]+?)(?:\.git)?$", entry.get("url") or "")
    short = entry.get("short")
    if m and short:
        print(f"{m.group(1)}\t{m.group(2)}\t{short}")
PY
}

# Каталог задач для команды: рабочее дерево, где она выполняется (`cd`,
# `git -C`, cwd харнесса), а не главный клон — работа идёт в git worktree, поле
# пишется в файл задачи ветки, а харнесс зовёт сторожа с корнем главного клона.
# Замер 27.09.2026: два PR агентов из рабочих деревьев отбиты при заполненном
# поле. Только дерево того же репозитория (общий git-common-dir): чужой
# репозиторий со своим docs/tasks — не наш файл задачи.
guards_tasks_dir() { # [команда]
  if [ -n "${REPRO_TASKS_DIR:-}" ]; then printf '%s' "$REPRO_TASKS_DIR"; return 0; fi
  local work common_root
  work=$(git -C "$(guards_cmd_dir "${1:-}")" rev-parse --show-toplevel 2>/dev/null) || work=''
  common_root=$(git -C "$GUARDS_ROOT" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || common_root=''
  if [ -z "$work" ] || [ ! -d "$work/docs/tasks" ] || [ -z "$common_root" ] \
     || [ "$(git -C "$work" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" != "$common_root" ]; then
    work=$GUARDS_ROOT
  fi
  printf '%s/docs/tasks' "$work"
}

# Ссылка на задачу в полную форму `<org>/<репозиторий>#N`. Понимает и её саму,
# и короткую `<префикс>#N` из манифеста (`be#12`). Не узнана — пусто.
guards_task_ref() { # <ссылка> <манифест>
  local ref="$1" manifest="$2" pre num
  case "$ref" in
    */*\#*) printf '%s' "$ref"; return 0 ;;
    *\#*) pre=${ref%%#*}; num=${ref##*#} ;;
    *) return 0 ;;
  esac
  printf '%s' "$num" | grep -qE '^[0-9]+$' || return 0
  printf '%s' "$manifest" | awk -F'\t' -v p="$pre" -v n="$num" '$3 == p { print $1 "/" $2 "#" n; exit }'
}

# Файл задачи по полной ссылке. Имя — из `TASKS_FILE_GLOB`: у одних
# `la-0279.md`, у других `279_короткое-имя.md`. Нет файла — пусто.
guards_task_file() { # <org/repo#N> <манифест> [команда]
  local ref="$1" manifest="$2" repo num prefix glob cand dir
  repo=${ref#*/}; repo=${repo%%#*}; num=${ref##*#}
  prefix=$(printf '%s' "$manifest" | awk -F'\t' -v r="$repo" '$2 == r { print $3; exit }')
  [ -n "$prefix" ] || return 0
  glob="${TASKS_FILE_GLOB//\{prefix\}/$prefix}"
  glob="${glob//\{num04\}/$(printf '%04d' "$num")}"
  glob="${glob//\{num\}/$num}"
  dir=$(guards_tasks_dir "${3:-}")
  for cand in "$dir"/$glob; do
    [ -f "$cand" ] && { printf '%s' "$cand"; return 0; }
  done
}
