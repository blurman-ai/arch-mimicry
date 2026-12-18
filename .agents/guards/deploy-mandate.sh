#!/usr/bin/env bash
# ведомый файл baseline: template/guards/deploy-mandate.sh; правка — в dgtls/baseline, здесь затирается накатом
# gate: event=PostToolUse timeout=10 | Мандат на продвижение
# PostToolUse/Bash: выдаёт мандат на продвижение после того, как человек
# разрешил первое действие выкладки.
#
# Зачем отдельный хук. Гейт `github-write-guard.sh` зовётся ДО команды и исхода
# диалога не видит: он может спросить, но не может узнать ответ. PostToolUse
# зовётся только после того, как команда была разрешена и выполнена, — то есть
# сам факт его вызова и есть след состоявшегося «да». Мандат, который агент
# выписывал бы себе сам, не стоил бы ничего.
#
# Что открывает мандат — в `guards-lib.sh` (`guards_mandate_allows`): PR, мерж,
# перезапуск CI и повторные попытки в том же репозитории и до той же ветки.
# Трекер, доска, настройки репозитория и перезапись истории не покрываются
# никогда.
#
# Полоса названа целевой веткой. Ветка назначения push'а входит в
# `DEPLOY_TARGETS` — открыта она; обычная рабочая ветка — открыта первая полоса
# из списка, то есть та, куда работа возвращается по умолчанию.
#
# Мандат закрывается сам: временем (`DEPLOY_MANDATE_MAX_AGE_MIN`), сменой ветки
# или репозитория. Снять руками — удалить файл.
#
# Хук ничего не отвечает харнессу: он ведёт состояние, а не судит команду.
# Проект без `DEPLOY_TARGETS` мандатов не выдаёт вовсе, и всё остаётся как было.
set -uo pipefail

. "$(dirname "${BASH_SOURCE[0]}")/guards-lib.sh"
guards_load
guards_read
cmd="$GUARDS_CMD"
[ -n "$cmd" ] || exit 0
[ -n "${DEPLOY_TARGETS:-}" ] || exit 0

PUSH="$GUARDS_PUSH_RE"
PR_CREATE='gh[[:space:]]+pr[[:space:]]+create'
PR_MERGE='gh[[:space:]]+pr[[:space:]]+merge'

kind=''
if guards_calls "$cmd" "$PUSH" && ! printf '%s' "$cmd" | grep -qE -- '--dry-run'; then
  # Перезапись и удаление истории полосы не открывают: это действие из списка
  # «остановись и спроси», и согласие на него — согласие ровно на него.
  guards_push_destructive "$cmd" && exit 0
  kind=push
elif guards_calls "$cmd" "$PR_CREATE"; then
  kind=pr-create
elif guards_calls "$cmd" "$PR_MERGE"; then
  kind=pr-merge
else
  exit 0
fi

dir=$(guards_cmd_dir "$cmd")
repo=$(guards_cmd_repo "$cmd")
[ -n "$repo" ] || repo=$(guards_repo_at "$dir")
[ -n "$repo" ] || exit 0
branch=$(guards_branch_at "$dir")
[ -n "$branch" ] || exit 0

case "$kind" in
  push)
    lane=$(guards_lane_for "$(guards_push_dest "$cmd")" "$dir")
    ;;
  pr-create)
    base=$(printf '%s' "$cmd" | grep -oE '(-B|--base)[[:space:]]+[^[:space:];&|]+' | head -1 \
             | sed -E 's/^(-B|--base)[[:space:]]+//')
    lane=$(guards_lane_for "$base" "$dir")
    ;;
  pr-merge)
    # Мерж полосу не открывает, а только продлевает уже открытую: иначе
    # одобренный мерж чужого PR выписывал бы мандат на весь репозиторий.
    guards_mandate_live || exit 0
    lane="$MANDATE_TARGET"
    ;;
esac
[ -n "$lane" ] || exit 0

# Номер PR — из ответа инструмента: `gh pr create` печатает ссылку. Он и решает,
# какой PR потом мержится молча.
pr=$(printf '%s' "$GUARDS_RAW" | grep -oE 'https://github\.com/[^"[:space:]]+/pull/[0-9]+' | head -1 \
       | grep -oE '[0-9]+$')

file=$(guards_mandate_path)
mkdir -p "$(dirname "$file")" 2>/dev/null || exit 0

# Продление живого мандата не теряет уже известный номер PR: он приходит один
# раз, при создании, а мержится PR позже и другой командой.
if guards_mandate_live \
   && [ "$MANDATE_REPO" = "$repo" ] && [ "$MANDATE_BRANCH" = "$branch" ] \
   && [ "$MANDATE_TARGET" = "$lane" ]; then
  [ -n "$pr" ] || pr="$MANDATE_PR"
fi

tmp="$file.$$"
{
  printf 'репозиторий: %s\n' "$repo"
  printf 'ветка: %s\n' "$branch"
  printf 'цель: %s\n' "$lane"
  [ -n "$pr" ] && printf 'pr: %s\n' "$pr"
  printf 'выдан: %s\n' "$(date '+%Y-%m-%d %H:%M:%S %z')"
  printf 'по команде: %s\n' "$(printf '%s' "$cmd" | head -c 200 | tr '\n' ' ')"
} > "$tmp" 2>/dev/null && mv "$tmp" "$file" 2>/dev/null
rm -f "$tmp" 2>/dev/null
exit 0
