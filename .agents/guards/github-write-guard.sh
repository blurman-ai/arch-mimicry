#!/usr/bin/env bash
# ведомый файл baseline: template/guards/github-write-guard.sh; правка — в dgtls/baseline, здесь затирается накатом
# gate: timeout=10 | Проверка на изменение состояния снаружи
# PreToolUse/Bash: требует явного апрува на действия, меняющие состояние,
# видимое другим людям, — трекер, доска, PR, настройки репозитория, push. При
# `ASK_ONLY_PR_CREATE` (по умолчанию) спрашивает только создание PR и перечень
# `ASK_ALWAYS_RE`, остальное пропускает молча (`guards_quiet_allows`).
# Пропускает молча всё остальное, включая любое чтение: gh issue view/list,
# gh api без метода записи.
#
# Хук — последний рубеж, а не замена правилу: он не действует на других агентов
# и не видит того, что делается не через Bash.
#
# Мандат на продвижение (`guards-lib.sh`) снимает повторные вопросы внутри
# одной выкладки: одно «да» на первое действие открывает полосу до названной
# ветки, и PR, мерж, перезапуск CI и повторные попытки в том же репозитории
# идут молча. Всё, что не продвижение — трекер, доска, настройки, перезапись
# истории, — при живом мандате спрашивает ровно так же, как без него.
#
# Зовётся тремя харнессами: Claude Code, Codex и Cursor. Договор разбирает
# `guards-lib.sh`.
set -uo pipefail

. "$(dirname "${BASH_SOURCE[0]}")/guards-lib.sh"
guards_load
guards_read
cmd="$GUARDS_CMD"
[ -n "$cmd" ] || exit 0

# Молчание вместо вопроса — по `guards_quiet_allows`: проверки с отказом ниже
# идут своим чередом, молчит только вопрос.
ask() { guards_quiet_allows "$cmd" && return 0; guards_ask "$1"; }

# Пропуск по мандату: сторож называет полосу, по которой пропустил, — иначе
# молчаливое «прошло» неотличимо от «гейт не сработал».
by_mandate() { # <вид> <команда>
  guards_mandate_allows "$1" "$2" || return 1
  guards_allow "Полоса продвижения открыта до «$MANDATE_TARGET» ($MANDATE_REPO, ветка $MANDATE_BRANCH). Мандат выдан после явного «да» и живёт ${DEPLOY_MANDATE_MAX_AGE_MIN:-90} минут; снять — удалить $(guards_mandate_path)."
}

# Трекер и доска
P1='gh[[:space:]]+(issue|pr)[[:space:]]+(create|edit|comment|close|reopen|merge|delete|lock|unlock|pin|unpin|transfer|ready|review)'
P2='gh[[:space:]]+project[[:space:]]+(item-(create|add|edit|delete|archive)|field-(create|delete)|create|edit|delete|copy|link|unlink|close)'
# Настройки репозитория и организации
P3='gh[[:space:]]+(label|release|ruleset|secret|variable|environment)[[:space:]]+(create|edit|set|delete|remove)'
P4='gh[[:space:]]+repo[[:space:]]+(edit|delete|archive|rename|create|fork|sync)'
P5='gh[[:space:]]+workflow[[:space:]]+(run|enable|disable)'
# Прямые вызовы API на запись
P6='gh[[:space:]]+api([[:space:]]|.)*(-X|--method)[[:space:]]*(POST|PATCH|PUT|DELETE)'
P7='gh[[:space:]]+api([[:space:]]|.)*--input'
P8='gh[[:space:]]+api[[:space:]]+graphql([[:space:]]|.)*mutation'

# Продвижение: те же действия, но у них есть полоса, которую открывает мандат.
PUSH="$GUARDS_PUSH_RE"
PR_CREATE='gh[[:space:]]+pr[[:space:]]+create'
PR_MERGE='gh[[:space:]]+pr[[:space:]]+merge'
PR_READY='gh[[:space:]]+pr[[:space:]]+ready'
WF_RUN='gh[[:space:]]+workflow[[:space:]]+run'

# Какую полосу откроет согласие — она называется в самом вопросе, потому что
# «да» отвечают ей, а не одной команде.
mandate_note() { # <ветка назначения>
  local lane; lane=$(guards_lane_for "$1" "$(guards_cmd_dir "$cmd")")
  [ -n "$lane" ] || return 0
  printf ' Это «да» открывает полосу до «%s» на %s минут: PR, мерж, перезапуск CI и повторные попытки в этом репозитории пройдут без вопроса. Трекер, доска, настройки и перезапись истории спрашивают по-прежнему.' \
    "$lane" "${DEPLOY_MANDATE_MAX_AGE_MIN:-90}"
}

# curl на api.github.com методом записи — порядок аргументов любой
if guards_calls_i "$cmd" 'curl' \
   && printf '%s' "$cmd" | grep -qEi 'api\.github\.com' \
   && printf '%s' "$cmd" | grep -qEi '(-X|--request)[[:space:]]*(POST|PATCH|PUT|DELETE)'; then
  ask 'Прямой вызов GitHub API методом записи. Такое делается только по явному «да» на конкретное действие.'
fi

# Push рабочей ветки — вместе с PR, одной командой: `git push -u origin <ветка>
# && gh pr create …`. Порознь это два вопроса «да», и гейты PR (поле повтора,
# ссылка на задачу) срабатывают уже после того, как ветка уехала: push прошёл,
# PR отбит, второй заход (dgtls/baseline#157). У ветки уже есть открытый PR —
# push её обновляет и проходит один. `gh` не ответил — проверить нечем, push
# идёт как раньше: сторож не останавливает работу на своей неуверенности.
# `GUARDS_GH` подменяет `gh` в контрольных случаях.
open_prs() { # <репозиторий> <ветка> → число открытых PR или пусто
  timeout 8 "${GUARDS_GH:-gh}" pr list -R "$1" --head "$2" --state open --json number --jq length 2>/dev/null
}
if [ -n "${PUSH_WITH_PR:-}" ] \
   && guards_calls "$cmd" "$PUSH" \
   && ! guards_calls "$cmd" "$PR_CREATE" \
   && ! printf '%s' "$cmd" | grep -qE -- '(--dry-run|--tags|--delete)' \
   && ! guards_push_destructive "$cmd"; then
  push_dest=$(guards_push_dest "$cmd")
  push_dir=$(guards_cmd_dir "$cmd")
  case " ${PUSH_ALONE_BRANCHES:-} ${DEPLOY_TARGETS:-} HEAD " in
    *" $push_dest "*) push_dest='' ;;
  esac
  if [ -n "$push_dest" ] && git -C "$push_dir" show-ref --verify -q "refs/heads/$push_dest" 2>/dev/null; then
    push_repo=$(guards_repo_at "$push_dir")
    if [ -n "$push_repo" ] && [ "$(open_prs "$push_repo" "$push_dest")" = 0 ]; then
      push_base=''
      [ -z "${DEPLOY_TARGETS:-}" ] || push_base="--base ${DEPLOY_TARGETS%% *} "
      guards_deny "Push ветки «$push_dest» без PR: открытого PR у неё нет. Push и PR — одной командой, один вопрос «да» и одна проверка гейтов до отправки:

git push -u origin $push_dest && gh pr create ${push_base}--head $push_dest --title '…' --body-file <тело>

Поле «Локальный повтор» — префиксом той же команды: .agents/bin/repro-field <задача> '<вид>: <что проверено>' && git push … && gh pr create …"
    fi
  fi
fi

# git push — по правилу делается только по явному «да» на конкретный push
if guards_calls "$cmd" "$PUSH" \
   && ! printf '%s' "$cmd" | grep -qE -- '--dry-run'; then
  by_mandate push "$cmd"
  ask "git push отправляет коммиты наружу. Push делается только по явному «да» на этот конкретный push.$(mandate_note "$(guards_push_dest "$cmd")")"
fi

# Слово, по которому GitHub закрывает задачу сам, в теле PR. Порядок закрытия —
# дело проекта: где-то это норма, где-то задачу закрывает запись прогона на
# стенде. Поэтому здесь только механизм, а что сказать — `PR_CLOSING_NOTE` в
# `guards.conf`; не задан — особого случая нет.
#
# Это отказ, а не вопрос: «да» на создание PR не делает слово правильным. Тело
# из файла (`--body-file`) отсюда не видно — его ловит гейт коммитов.
CLOSING_RE='(^|[^[:alnum:]])([Cc]lose[sd]?|[Ff]ix(e[sd])?|[Rr]esolve[sd]?)[[:space:]]*:?[[:space:]]+([A-Za-z0-9._-]+/[A-Za-z0-9._-]+)?#[0-9]+'
if [ -n "${PR_CLOSING_NOTE:-}" ] \
   && guards_calls "$cmd" "$PR_CREATE" \
   && printf '%s' "$cmd" | grep -qE "$CLOSING_RE"; then
  guards_deny "$PR_CLOSING_NOTE"
fi

# Закрытие задачи. Так же проектное: `ISSUE_CLOSE_NOTE` и, если у причины
# «not planned» свой ответ, `ISSUE_CLOSE_NOT_PLANNED_NOTE`. Не задано — закрытие
# спрашивается общим правилом ниже. Заданная проектом заметка спрашивает и при
# `ASK_ONLY_PR_CREATE`: проект сам назвал закрытие решением.
ISSUE_CLOSE='gh[[:space:]]+issue[[:space:]]+close'
if [ -n "${ISSUE_CLOSE_NOTE:-}" ] && guards_calls "$cmd" "$ISSUE_CLOSE"; then
  if printf '%s' "$cmd" | grep -qEi -- '--reason[[:space:]=]+.?not.planned'; then
    guards_ask "${ISSUE_CLOSE_NOT_PLANNED_NOTE:-$ISSUE_CLOSE_NOTE}"
  else
    guards_ask "$ISSUE_CLOSE_NOTE"
  fi
fi

if guards_calls "$cmd" "$PR_CREATE"; then
  by_mandate pr-create "$cmd"
  ask "Создание PR видно команде.$(mandate_note "$(printf '%s' "$cmd" | grep -oE '(-B|--base)[[:space:]]+[^[:space:];&|]+' | head -1 | sed -E 's/^(-B|--base)[[:space:]]+//')")"
fi

if guards_calls "$cmd" "$PR_MERGE"; then
  by_mandate pr-merge "$cmd"
  ask 'Мерж PR меняет ветку, из которой идёт выкладка. Мандат покрывает только PR, открытый под ним самим: у чужого номера базу отсюда не видно, и дев-полоса выложила бы прод.'
fi

if guards_calls "$cmd" "$PR_READY"; then
  by_mandate pr-create "$cmd"
fi

if guards_calls "$cmd" "$WF_RUN"; then
  by_mandate ci "$cmd"
fi

for p in "$P1" "$P2" "$P3" "$P4" "$P5" "$P6" "$P7" "$P8"; do
  if guards_calls_i "$cmd" "$p"; then
    ask 'Это действие меняет состояние, видимое команде: трекер, доска, PR, настройки репозитория. Разрешение на одно действие не переносится на следующее.'
  fi
done
exit 0
