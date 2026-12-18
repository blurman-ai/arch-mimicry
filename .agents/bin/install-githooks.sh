#!/usr/bin/env bash
# ведомый файл baseline: template/bin/install-githooks.sh; правка — в dgtls/baseline, здесь затирается накатом
# Раскладывает хуки по этому репозиторию и по клонам в repos/, если они есть.
#
#   .agents/bin/install-githooks.sh           поставить (идемпотентно)
#   .agents/bin/install-githooks.sh --check   ничего не менять, показать
#                                             расхождения; код 1 — не всё стоит
#   .agents/bin/install-githooks.sh --remove  снять хуки и алиас
#
# Ставится пять файлов: commit-msg (не даёт закоммитить без ссылки на задачу),
# prepare-commit-msg (подставляет заданную ссылку и метку агента), pre-commit
# (адрес, годный для подписи, и язык репозитория), pre-push (полный прогон
# затронутого перед push) и сам git-ticket под алиас.
#
# Чужие хуки не затираются молча: файл без нашей метки сохраняется рядом как
# <имя>.before-baseline и о нём сообщается.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/../githooks"
ROOT="$(cd "$HERE/../.." && pwd)"
# Метка «наш файл». Обобщена до семейства: гейтов три — задача, подпись, язык.
MARK="agentkit-[a-z-]*gate"
MODE="${1:-install}"

case "$MODE" in
  install|--check|--remove) ;;
  *) echo "usage: install-githooks.sh [--check|--remove]" >&2; exit 2 ;;
esac

HOOKS=(commit-msg prepare-commit-msg pre-commit pre-push git-ticket)
EVENTS=(commit-msg prepare-commit-msg pre-commit pre-push)
ALIAS='!"$(git rev-parse --git-common-dir)"/hooks/git-ticket'
# Метка строки-делегата, которой наш хук вызывается из чужого. Нужна там, где
# репозиторий уже занял core.hooksPath своими проверками: git знает ровно один
# хук на событие, поэтому второй вызывается цепочкой из первого.
CHAIN="agentkit-hook-chain"

# Строка, вызывающая наш хук и передающая его код возврата дальше.
#
# Тело зовётся из .git/hooks, а не из каталога рядом: при core.hooksPath этот
# каталог лежит в рабочем дереве, и всё, что в него положить, попадёт в индекс
# репозитория — вместе с чужими правилами на язык и формат. В дереве остаётся
# только эта строка.
chain_line() {
  # Тело зовётся только если оно есть. Строка-делегат уезжает в историю чужого
  # репозитория вместе с его .githooks, и у того, кто клонировал его без нашей
  # обвязки, вызов несуществующего файла отбивал бы каждый коммит.
  printf '_h="$(git rev-parse --git-common-dir)/hooks/agentkit-%s"; if [ -x "$_h" ]; then "$_h" "$@" || exit $?; fi  # %s\n' "$1" "$CHAIN"
}

# Заглушка ложится в каталог, который репозиторий версионирует, и осталась бы
# в нём как неотслеживаемый файл: клон навсегда «грязный».
local_exclude() { # <git-dir> <путь от корня репозитория>
  local ex="$1/info/exclude"
  mkdir -p "$(dirname "$ex")"
  [ -f "$ex" ] || : > "$ex"
  grep -qxF "$2" "$ex" || printf '%s\n' "$2" >> "$ex"
}

chain_shim() {
  printf '#!/bin/sh\n# %s\n%s\n' "$CHAIN" "$(chain_line "$1")"
}

for h in "${HOOKS[@]}"; do
  [ -f "$SRC/$h" ] || { echo "не найден шаблон: $SRC/$h" >&2; exit 2; }
done

# Куда ставим: сам проект и всё, что склонировано в repos/ (зонтичный профиль).
targets() {
  [ -e "$ROOT/.git" ] && echo "$ROOT"
  local d
  for d in "$ROOT"/repos/*/; do
    [ -e "$d/.git" ] && echo "${d%/}"
  done
  return 0
}

fail=0
while read -r repo; do
  [ -n "$repo" ] || continue
  name="$(basename "$repo")"
  printf '%-22s' "$name"

  # --git-common-dir, а не --git-dir: рабочее дерево (git worktree) собственного
  # каталога hooks не имеет, хуки у дерева и основного клона общие.
  git_dir="$(git -C "$repo" rev-parse --git-common-dir 2>/dev/null)" || { echo "не git-репозиторий"; continue; }
  case "$git_dir" in /*) ;; *) git_dir="$repo/$git_dir" ;; esac
  mkdir -p "$git_dir/hooks"

  # core.hooksPath перекрывает .git/hooks целиком. Если он задан — репозиторий
  # уже держит там свои проверки, и класть наши файлы поверх нельзя: git
  # вызывает ровно один хук на событие, чужая проверка молча исчезнет. Наши
  # хуки едут туда под именем agentkit-<событие>, а в существующий файл
  # дописывается одна строка-делегат.
  custom="$(git -C "$repo" config --get core.hooksPath || true)"
  chained=0
  if [ -n "$custom" ]; then
    chained=1
    case "$custom" in /*) hooks_dir="$custom" ;; *) hooks_dir="$repo/$custom" ;; esac
  else
    hooks_dir="$git_dir/hooks"
  fi
  mkdir -p "$hooks_dir"

  if [ "$MODE" = "--remove" ]; then
    removed=""
    if [ "$chained" = 1 ]; then
      for h in "${HOOKS[@]}"; do
        for f in "$git_dir/hooks/agentkit-$h" "$git_dir/hooks/$h" "$hooks_dir/agentkit-$h" "$hooks_dir/$h"; do
          [ -f "$f" ] && grep -qE "$MARK" "$f" && { rm -f "$f"; removed="$removed $(basename "$f")"; }
        done
      done
      for h in "${EVENTS[@]}"; do
        dst="$hooks_dir/$h"
        { [ -f "$dst" ] && grep -q "$CHAIN" "$dst"; } || continue
        # Файл, который весь состоит из делегата, — наш; в чужом убираем строку.
        if [ "$(grep -c . "$dst")" -le 3 ] && ! grep -qv "^#!\|^# $CHAIN\|$CHAIN\$" "$dst"; then
          rm -f "$dst"; removed="$removed $h"
        else
          grep -v "$CHAIN" "$dst" > "$dst.tmp" && mv "$dst.tmp" "$dst" && chmod +x "$dst"
          removed="$removed $h(строка)"
        fi
      done
    else
      for h in "${HOOKS[@]}"; do
        if [ -f "$hooks_dir/$h" ] && grep -qE "$MARK" "$hooks_dir/$h"; then
          rm -f "$hooks_dir/$h"; removed="$removed $h"
        fi
      done
    fi
    git -C "$repo" config --unset alias.ticket 2>/dev/null || true
    echo "снято:${removed:- ничего}"
    continue
  fi

  # Где лежит наш файл под данное событие. В цепочке — всегда в .git/hooks:
  # каталог core.hooksPath версионируется репозиторием.
  # git-ticket без префикса: на него смотрит алиас, а .git/hooks при заданном
  # core.hooksPath git не вызывает вовсе — путать не с чем.
  our_path() { # <событие>
    if [ "$chained" = 1 ]; then
      [ "$1" = "git-ticket" ] && echo "$git_dir/hooks/git-ticket" || echo "$git_dir/hooks/agentkit-$1"
    else
      echo "$hooks_dir/$1"
    fi
  }

  missing=""; stale=""; foreign=""
  for h in "${HOOKS[@]}"; do
    dst="$(our_path "$h")"
    if [ ! -f "$dst" ]; then
      missing="$missing $h"
    elif ! grep -qE "$MARK" "$dst"; then
      foreign="$foreign $h"
    elif ! cmp -s "$SRC/$h" "$dst"; then
      stale="$stale $h"
    fi
  done
  if [ "$chained" = 1 ]; then
    for h in "${EVENTS[@]}"; do
      { [ -f "$hooks_dir/$h" ] && grep -q "$CHAIN" "$hooks_dir/$h"; } || missing="$missing $h(вызов)"
    done
  fi
  alias_now="$(git -C "$repo" config --get alias.ticket || true)"
  [ "$alias_now" = "$ALIAS" ] || missing="$missing alias.ticket"

  if [ "$MODE" = "--check" ]; then
    if [ -z "$missing$stale$foreign" ]; then
      echo "установлено$([ "$chained" = 1 ] && echo " (цепочкой в $custom)")"
    else
      echo "нет:${missing:- —} · устарело:${stale:- —} · чужое:${foreign:- —}"
      fail=1
    fi
    continue
  fi

  for h in "${HOOKS[@]}"; do
    dst="$(our_path "$h")"
    if [ -f "$dst" ] && ! grep -qE "$MARK" "$dst"; then
      mv "$dst" "$dst.before-baseline"
      echo
      printf '  чужой %s сохранён как %s.before-baseline — перенесите нужное руками\n' "$h" "$(basename "$dst")"
      printf '%-22s' ""
    fi
    install -m 0755 "$SRC/$h" "$dst"
  done

  if [ "$chained" = 1 ]; then
    for h in "${EVENTS[@]}"; do
      dst="$hooks_dir/$h"
      if [ ! -f "$dst" ]; then
        chain_shim "$h" > "$dst"
      elif ! grep -q "$CHAIN" "$dst"; then
        # После shebang, до чужих проверок: свой отказ дешевле чужого.
        awk -v line="$(chain_line "$h")" 'NR==1 {print; print line; next} {print}' "$dst" > "$dst.tmp" \
          && mv "$dst.tmp" "$dst"
      elif ! grep -qF "$(chain_line "$h")" "$dst"; then
        # Строка есть, но прежней редакции. Меняется только она: файл чужой, и
        # без этого установка молча оставляла бы старый вызов навсегда.
        awk -v line="$(chain_line "$h")" -v pat="hooks/agentkit-$h" \
          'index($0, pat) && !done { print line; done=1; next } { print }' "$dst" > "$dst.tmp" \
          && mv "$dst.tmp" "$dst"
      fi
      chmod +x "$dst"
      # Заглушка, которой в индексе репозитория нет, — наша, и прятать её надо
      # после создания: иначе на первом заходе она ещё не существует и клон
      # остаётся «грязным» до второго. Проверяется на каждом заходе — файлы
      # прежних версий этого скрипта тоже расчищаются.
      if [ -f "$dst" ] && ! git -C "$repo" ls-files --error-unmatch "$custom/$h" >/dev/null 2>&1; then
        local_exclude "$git_dir" "$custom/$h"
      fi
    done
  fi

  git -C "$repo" config alias.ticket "$ALIAS"
  echo "готово$([ "$chained" = 1 ] && echo " (цепочкой в $custom)")${stale:+ (обновлено:$stale)}${missing:+ (поставлено:$missing)}"
done < <(targets)

exit "$fail"
