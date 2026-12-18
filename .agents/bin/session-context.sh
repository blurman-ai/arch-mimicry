#!/usr/bin/env bash
# ведомый файл baseline: template/bin/session-context.sh; правка — в dgtls/baseline, здесь затирается накатом
# Довод изолированное git-дерево до рабочего: непубличное — симлинком,
# окружения подпроектов — собраны. Сам git-worktree этот прибор не делает:
# в Claude Code его создаёт EnterWorktree (`.claude/worktrees/<имя>`), из
# терминала — обычный `git worktree add`. Довод один и тот же в обоих случаях.
#
#   .agents/bin/session-context.sh <путь к дереву>       довести до рабочего
#   .agents/bin/session-context.sh <путь> --unlink        снять только симлинки
#   .agents/bin/session-context.sh <путь> --check          что будет сделано
#
# Зачем разведено с созданием дерева, а не одна команда на всё: у Claude Code
# есть готовый EnterWorktree, писать поверх него второй git worktree add —
# заводить вторую конвенцию рядом с `.claude/worktrees/`, которой она уже
# органически пользуется (замер 07.09.2026 в источнике: четыре дерева именно там).
#
# Непубличное в git не входит, поэтому свежее дерево приезжает без него —
# сессия остаётся без собственного `CLAUDE.local.md`. Кандидаты пробуются по
# существованию в исходном дереве, путь у каждого проекта свой: `docs/private`
# или `private`.
#
# `--unlink` нужен перед `git worktree remove`/`ExitWorktree(action: remove)`:
# симлинк на CLAUDE.local.md сам git-worktree читает как чужой неотслеживаемый
# файл и отказывает без --force. Удаление симлинка не теряет данных — цель
# остаётся в исходном дереве; сам прибор `git worktree remove` не зовёт.
set -uo pipefail

# ROOT — не место самого скрипта, а корень главного дерева: сам скрипт обычно
# лежит и запускается из свежесозданного дерева, которое непубличного не несёт
# по построению — оттуда его и берём. `git worktree add` копирует только
# отслеживаемое; `--git-common-dir` из любого дерева репозитория указывает на
# `.git` главного, `dirname` от него — на само главное дерево.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMMON_GIT="$(cd "$HERE" && git rev-parse --git-common-dir 2>/dev/null)" \
  || { echo "не git-репозиторий: $HERE" >&2; exit 5; }
# Из главного дерева git отдаёт относительный путь (".git"), из worktree —
# абсолютный. Разрешаем относительно $HERE, а не текущего каталога вызова.
case "$COMMON_GIT" in /*) : ;; *) COMMON_GIT="$HERE/$COMMON_GIT" ;; esac
ROOT="$(cd "$(dirname "$COMMON_GIT")" && pwd)"

DEST="${1:-}"
[ -n "$DEST" ] || { echo "путь к дереву обязателен: .agents/bin/session-context.sh <путь> [--unlink|--check]" >&2; exit 2; }
shift || true
MODE=apply
case "${1:-}" in --unlink) MODE=unlink ;; --check) MODE=check ;; esac

[ -d "$DEST" ] || { echo "нет такого дерева: $DEST" >&2; exit 3; }
DEST="$(cd "$DEST" && pwd)"
[ -e "$DEST/.git" ] || { echo "не похоже на git-дерево: $DEST" >&2; exit 3; }
[ "$DEST" = "$ROOT" ] && { echo "цель совпадает с основным деревом — нечего доводить" >&2; exit 4; }

PRIVATE_CANDIDATES=(CLAUDE.local.md docs/private private .claude/settings.local.json)

if [ "$MODE" = unlink ]; then
  for p in "${PRIVATE_CANDIDATES[@]}"; do
    [ -h "$DEST/$p" ] && rm "$DEST/$p" && echo "снят симлинк $p"
  done
  exit 0
fi

echo "Дерево: $DEST"
echo
echo "Непубличное"
for p in "${PRIVATE_CANDIDATES[@]}"; do
  src="$ROOT/$p"
  [ -e "$src" ] || continue
  dst="$DEST/$p"
  if [ -h "$dst" ] && [ "$(readlink "$dst")" = "$src" ]; then
    printf '  %-28s уже подключено\n' "$p"
    continue
  fi
  if [ "$MODE" = check ]; then
    printf '  %-28s будет подключено\n' "$p"
    continue
  fi
  mkdir -p "$(dirname "$dst")"
  ln -sfn "$src" "$dst"
  printf '  %-28s подключено\n' "$p"
done

echo
echo "Окружения подпроектов"
# Глубина 3 — монорепозитории вида server/, frontend/, campaign_approval_bot/;
# .venv/node_modules/.git из обхода выкинуты, иначе find уходит внутрь них.
# uv — со всеми группами: хук pre-push гоняет тесты и типы, а их зависимости
# лежат в группах, и без них push из нового дерева отбивается.
while IFS= read -r -d '' marker; do
  dir="$(dirname "$marker")"
  rel="${dir#"$DEST"/}"; [ "$rel" = "$dir" ] && rel="."
  case "$(basename "$marker")" in
    pyproject.toml)
      if [ "$MODE" = check ]; then
        printf '  %-28s uv sync --locked --all-groups\n' "$rel"
      elif command -v uv >/dev/null 2>&1; then
        ( cd "$dir" && uv sync --locked --all-groups --quiet ) \
          && printf '  %-28s uv sync --locked --all-groups — собрано\n' "$rel" \
          || printf '  %-28s uv sync --locked --all-groups — отказал, смотреть руками\n' "$rel"
      else
        printf '  %-28s пропущено — uv не найден\n' "$rel"
      fi ;;
    package.json)
      if [ "$MODE" = check ]; then
        printf '  %-28s npm ci\n' "$rel"
      elif command -v npm >/dev/null 2>&1; then
        ( cd "$dir" && npm ci --silent >/dev/null 2>&1 ) \
          && printf '  %-28s npm ci — собрано\n' "$rel" \
          || printf '  %-28s npm ci — отказал, смотреть руками\n' "$rel"
      else
        printf '  %-28s пропущено — npm не найден\n' "$rel"
      fi ;;
  esac
done < <(find "$DEST" -maxdepth 3 \
  \( -name .git -o -name node_modules -o -name .venv -o -name '.claude' \) -prune -o \
  \( -name pyproject.toml -o -name package.json \) -print0)

[ "$MODE" = check ] && exit 0
echo
echo "готово: $DEST"
echo "перед снятием дерева — сначала $0 $DEST --unlink"
