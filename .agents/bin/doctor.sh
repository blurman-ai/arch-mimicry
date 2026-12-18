#!/usr/bin/env bash
# ведомый файл baseline: template/bin/doctor.sh; правка — в dgtls/baseline, здесь затирается накатом
# Одна команда, с которой начинается работа в проекте: что здесь стоит, что
# настроено и чего нет.
#
#   .agents/bin/doctor.sh          показать состояние; код 1 — что-то не так
#   .agents/bin/doctor.sh --tests  дополнительно прогнать контрольные случаи
#
# Смысл прибора — снять вопрос «как здесь всё устроено» без чтения истории и
# без расспросов. Всё, что он печатает, — измерено сейчас, а не описано когда-то.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
RUN_TESTS=0
[ "${1:-}" = "--tests" ] && RUN_TESTS=1

fail=0
# Ширина считается в символах, а не в байтах: printf '%-28s' в bash выравнивает
# по байтам, и любая кириллица в подписи разъезжает столбец вдвое.
pad() { local w=$(( 26 - ${#1} )); [ "$w" -lt 1 ] && w=1; printf '  %s%*s' "$1" "$w" ""; }
say()  { pad "$1"; printf '%s\n' "$2"; }
warn() { pad "$1"; printf '%s\n' "$2"; fail=1; }
# Имена подкаталогов через пробел. Не `find -printf`: его нет у find macOS, и
# прибор печатал «нет» там, где навыки и модули стояли.
subdirs() { local d; for d in "$1"/*/; do [ -d "$d" ] && printf '%s ' "$(basename "$d")"; done; }

# Свой прибор вместо шаблонного: проект объявляет его в `.agents/incubating.yaml`
# полем `replaces`, и накат шаблонного не кладёт. Без этой функции прибор читал
# отсутствие шаблонного файла как «не стоит»: хуки, поставленные своим
# установщиком, печатались строкой «нет install-githooks.sh» с кодом 1, а свои
# контрольные случаи не прогонялись вовсе (#68, замер 10.10.2026).
own_tool() { # <путь шаблонного файла от корня> → путь своего или пусто
  [ -f "$ROOT/.agents/incubating.yaml" ] || return 0
  awk -v want="$1" '
    /^[[:space:]]*-[[:space:]]*path:/ {
      p = $0; sub(/.*path:[[:space:]]*/, "", p); gsub(/["\x27[:space:]]/, "", p)
    }
    /^[[:space:]]*replaces:/ {
      r = $0; sub(/.*replaces:[[:space:]]*/, "", r); gsub(/["\x27[:space:]]/, "", r)
      if (r == want) { print p; exit }
    }
  ' "$ROOT/.agents/incubating.yaml"
}

echo "Проект: $ROOT"
echo

# --- документы ---------------------------------------------------------------
echo "Правила и вход"
for f in AGENTS.md CLAUDE.md; do
  [ -f "$ROOT/$f" ] && say "$f" "есть ($(wc -c <"$ROOT/$f") байт)" || warn "$f" "нет"
done
[ -f "$ROOT/CLAUDE.local.md" ] && say "CLAUDE.local.md" "есть (личный слой, вне git)" \
                               || say "CLAUDE.local.md" "нет — личный протокол не подключён"
if [ -d "$ROOT/.agents/rules" ]; then
  say "правила" "$(ls "$ROOT/.agents/rules" | wc -l) файлов в .agents/rules/"
else
  warn "правила" "нет каталога .agents/rules/"
fi
[ -f "$ROOT/.agents/VERSION" ] && say "версия шаблона" "$(head -1 "$ROOT/.agents/VERSION")" \
                              || warn "версия шаблона" "нет .agents/VERSION"

# --- двери агентов -----------------------------------------------------------
echo
echo "Двери агентов"
doors=""
[ -d "$ROOT/.claude" ] && doors="$doors claude"
[ -d "$ROOT/.cursor" ] && doors="$doors cursor"
[ -d "$ROOT/.codex" ]  && doors="$doors codex"
[ -n "$doors" ] && say "открыты" "${doors# }" || warn "открыты" "ни одной"
if [ -d "$ROOT/.claude/commands" ]; then
  say "команды Claude Code" "$(ls "$ROOT/.claude/commands" 2>/dev/null | sed 's/\.md$//' | tr '\n' ' ')"
fi
if [ -d "$ROOT/.agents/skills" ]; then
  skills="$(subdirs "$ROOT/.agents/skills")"
  say "навыки" "${skills:-нет}"
fi
[ -f "$ROOT/.claude/settings.json" ] && say "settings.json" "есть$(grep -q '"hooks"' "$ROOT/.claude/settings.json" && echo ", с хуками")"
[ -f "$ROOT/.mcp.json" ] && say "MCP" "$(python3 -c 'import json,sys;print(" ".join(json.load(open(sys.argv[1]))["mcpServers"]))' "$ROOT/.mcp.json" 2>/dev/null || echo "есть .mcp.json")"

# --- git ---------------------------------------------------------------------
echo
echo "Git этого клона"
if [ -e "$ROOT/.git" ]; then
  say "ветка" "$(git -C "$ROOT" branch --show-current 2>/dev/null || echo '—')"
  style="$(git -C "$ROOT" config --get agent.ticketStyle || echo bare)"
  say "форма ссылки" "$style$([ "$style" = qualified ] && echo ' (org/repo#8)' || echo ' (#123)')"
  email="$(git -C "$ROOT" config --get user.email || echo '—')"
  want="$(git -C "$ROOT" config --get agent.commitEmail || true)"
  say "адрес автора" "$email${want:+ (закреплён)}"
  sign="$(git -C "$ROOT" config --get commit.gpgsign || echo false)"
  [ "$sign" = true ] && say "подпись" "включена" || warn "подпись" "выключена"
  tr_="$(git -C "$ROOT" config --get agent.trailer || echo '— (определяется по окружению)')"
  say "подпись агента" "$tr_"
  lang="$(git -C "$ROOT" config --get agent.language || echo 'не объявлен')"
  say "язык репозитория" "$lang"
  # Задача — у дерева, а не у клона: у связанных рабочих деревьев своя
  # (template/githooks/git-ticket). Показываем именно ту, что подставится
  # в коммит отсюда.
  gitdir="$(git -C "$ROOT" rev-parse --absolute-git-dir)"
  [ -f "$gitdir/ticket" ] && say "текущая задача" "$(cat "$gitdir/ticket")" \
                          || say "текущая задача" "не задана (git ticket 123)"
  if [ -x "$HERE/stale-worktrees.sh" ]; then
    if stale="$("$HERE/stale-worktrees.sh")"; then
      say "рабочие деревья" "смерженных неснятых нет"
    else
      warn "рабочие деревья" "смержены, пора снять (п. 17):"
      printf '%s\n' "$stale" | sed 's/^/  /'
    fi
  fi
else
  say "git" "каталог не под git"
fi

# --- приборы -----------------------------------------------------------------
echo
echo "Приборы"
if [ -x "$HERE/install-githooks.sh" ]; then
  out="$("$HERE/install-githooks.sh" --check 2>&1)" || fail=1
  printf '%s\n' "$out" | sed 's/^/  /'
else
  own="$(own_tool .agents/bin/install-githooks.sh)"
  if [ -n "$own" ] && [ -x "$ROOT/$own" ]; then
    say "хуки" "ставит свой прибор проекта: $own (incubating.yaml)"
    out="$("$ROOT/$own" --check 2>&1)" || fail=1
    printf '%s\n' "$out" | sed 's/^/  /'
  else
    warn "хуки" "нет install-githooks.sh"
  fi
fi
[ -f "$ROOT/.github/workflows/commit-ticket-gate.yml" ] && say "гейт задачи в CI" "есть" \
                                                        || warn "гейт задачи в CI" "нет workflow"
# Зеркало задач: есть ли манифест, сколько задач лежит на диске и когда их верх
# в последний раз сверяли с трекером. Дата важнее числа: `review` строится из
# файлов и настолько свеж, насколько давно делали sync.
manifest=""
for p in repos/repos.yaml .agents/repos.yaml; do
  [ -f "$ROOT/$p" ] && { manifest="$p"; break; }
done
if [ -n "$manifest" ]; then
  if grep -q "ЗАПОЛНИТЬ" "$ROOT/$manifest"; then
    say "манифест задач" "$manifest — заготовка, не заполнен"
  else
    say "манифест задач" "$manifest · $(grep -c '^  - name:' "$ROOT/$manifest" || true) репозиториев"
  fi
fi
if [ -d "$ROOT/docs/tasks" ]; then
  n=$(find "$ROOT/docs/tasks" -maxdepth 1 -name '*.md' ! -name 'INDEX.md' ! -name 'REVIEW.md' | wc -l)
  stamp=$(grep -ho 'снят [0-9-]* [0-9:]* UTC' "$ROOT"/docs/tasks/*.md 2>/dev/null | sort | tail -1)
  say "задачи на диске" "$n файлов${stamp:+ · верх $stamp}"
else
  say "задачи на диске" "зеркала нет — .agents/bin/backlog sync"
fi

# Файл с правилами веток — не доказательство: правило либо действует на
# площадке, либо не действует вовсе. Замер в источнике 14.08.2026: защита считалась
# настроенной, а первый ruleset был создан в тот день — до этого ни одного, и
# никто этого не видел, потому что смотрели в репозиторий, а не в GitHub.
if [ -f "$ROOT/.agents/branch-rules.conf" ]; then
  n=$(grep -cvE '^\s*(#|$|org:|prefix:)' "$ROOT/.agents/branch-rules.conf" || true)
  if [ "$n" -eq 0 ]; then
    # Заготовка на свежем проекте — не беда, а ещё не сделанная работа: она
    # числится в .agents/coverage.yaml областью DEL. Беда — когда файл называет
    # репозитории, а площадка отвечает иначе.
    say "правила веток" "заготовка — репозитории не вписаны, площадка не спрошена"
  elif ! command -v gh >/dev/null 2>&1; then
    warn "правила веток" "$n репозиториев в файле, площадка не спрошена — нет gh"
  else
    out="$(timeout 90 "$HERE/branch-rules.sh" --check 2>&1)"; rc=$?
    first_bad="$(printf '%s\n' "$out" | grep -vE 'совпадает$' | grep -vE '^\s*$' | head -1)"
    if [ "$rc" = 0 ]; then
      say "правила веток" "$n репозиториев · площадка совпадает"
    elif [ "$rc" = 124 ]; then
      warn "правила веток" "площадка не ответила за 90 с"
    else
      warn "правила веток" "площадка расходится: ${first_bad:-см. branch-rules.sh --check}"
    fi
  fi
elif grep -q 'replaces:[[:space:]]*\.agents/branch-rules\.conf' \
       "$ROOT/.agents/incubating.yaml" 2>/dev/null; then
  # Проект ведёт правила веток своим прибором и объявил это. Строка про
  # «живёт кликами» здесь была бы неправдой.
  say "правила веток" "ведёт свой прибор проекта (incubating.yaml)"
else
  warn "правила веток" "не заданы — правило веток живёт кликами, а не файлом"
fi

# --- гейты -------------------------------------------------------------------
# Гейт без своего факта проекта молчит: сторож, отбивающий всё подряд в
# ненастроенном проекте, снимут в первый же день. Цена молчания — его не видно,
# поэтому состояние печатается здесь, а не выясняется в день, когда сторож был
# нужен и промолчал.
if [ -f "$ROOT/.agents/guards.conf" ]; then
  # shellcheck disable=SC1091
  PROD_HOST_RE='' SECRETS_PATHS_RE='' EYES_REPO_RE=''
  . "$ROOT/.agents/guards.conf"
  idle=""
  [ -n "$PROD_HOST_RE" ]    || idle="$idle прод"
  [ -n "$SECRETS_PATHS_RE" ] || idle="$idle секреты"
  [ -n "$EYES_REPO_RE" ]    || idle="$idle экран"
  if [ -z "$idle" ]; then
    say "гейты" "прод, секреты и экран названы"
  else
    say "гейты" "молчат (нечего сторожить):$idle — .agents/guards.conf"
  fi
else
  warn "гейты" "нет .agents/guards.conf — четыре сторожа не знают, что здесь прод и секрет"
fi

# --- инкубация ---------------------------------------------------------------
# Прибор, выросший в проекте, уезжает в шаблон не сам. Здесь печатается срок:
# «инкубируется семь недель» — это уже не инкубация, а второй источник правды.
if [ -f "$ROOT/.agents/incubating.yaml" ]; then
  n=$(grep -cE '^[[:space:]]*-[[:space:]]*path:' "$ROOT/.agents/incubating.yaml" || true)
  if [ "$n" -eq 0 ]; then
    say "инкубация" "пусто — вся обвязка из шаблона"
  else
    to_tpl=$(awk '/^[[:space:]]*-[[:space:]]*path:/{p=1} /target:[[:space:]]*template/{if(p){c++;p=0}} END{print c+0}' \
             "$ROOT/.agents/incubating.yaml")
    oldest=$(grep -oE 'since:[[:space:]]*[0-9]{4}-[0-9]{2}-[0-9]{2}' "$ROOT/.agents/incubating.yaml" \
             | grep -oE '[0-9]{4}-[0-9]{2}-[0-9]{2}' | sort | head -1)
    weeks=""
    if [ -n "$oldest" ]; then
      # Дата считается питоном: `date -d` есть только у GNU, на macOS он молча
      # давал 0, и срок выходил в тысячи недель.
      d=$(python3 -c 'import datetime,sys; print((datetime.date.today()-datetime.date.fromisoformat(sys.argv[1])).days // 7)' "$oldest")
      weeks=", старшему $d нед."
    fi
    say "инкубация" "$n файлов, из них в шаблон $to_tpl$weeks"
  fi
else
  warn "инкубация" "нет .agents/incubating.yaml — незаявленное в обвязке не отслеживается"
fi

# --- спеки -------------------------------------------------------------------
# Отчёт, а не отказ: форма накопленных спек чинится правкой текста, и красный
# doctor на ней заслонил бы то, что сломано на самом деле.
if [ -d "$ROOT/specs" ] && [ -x "$HERE/specs-check.py" ]; then
  echo
  echo "Спеки"
  n=$("$HERE/specs-check.py" "$ROOT/specs" 2>/dev/null | grep -c . || true)
  if [ "${n:-0}" -eq 0 ]; then
    say "форма" "в порядке · .agents/rules/14-specs.md"
  else
    say "форма" "$n строк отчёта · .agents/bin/specs-check.py"
  fi
fi

# --- размещение гейта --------------------------------------------------------
# Не названо в guards.conf — строка, а не отказ: CI проекта может быть устроен
# иначе, и шаблон этого не угадывает.
if [ -x "$HERE/gate-placement.py" ]; then
  gp="$("$HERE/gate-placement.py" 2>&1)"
  case $? in
    0) say "размещение гейта" "по правилу · .agents/rules/15-gate-placement.md" ;;
    2) say "размещение гейта" "не названо — GATE_* в .agents/guards.conf" ;;
    *) warn "размещение гейта" "$(printf '%s\n' "$gp" | grep -c '^✗') нарушений · .agents/bin/gate-placement.py" ;;
  esac
fi

# --- области -----------------------------------------------------------------
# Что в проекте закрыто, а что забыли завести. Строка короткая намеренно:
# подробности печатает сам прибор, здесь — только повод его запустить.
echo
echo "Области"
if [ -x "$HERE/coverage.py" ] && [ -f "$ROOT/.agents/coverage.yaml" ]; then
  line="$("$HERE/coverage.py" 2>/dev/null | tail -1)"
  say "покрытие" "${line:-не прочиталось} · .agents/bin/coverage.py --open"
  if ! "$HERE/coverage.py" >/dev/null 2>&1; then
    warn "карта и состояние" "расходятся — .agents/bin/coverage.py"
  fi
else
  warn "покрытие" "нет .agents/coverage.yaml — области не размечены"
fi
if [ -d "$ROOT/.agents/modules" ]; then
  say "модули" "$(subdirs "$ROOT/.agents/modules")"
else
  say "модули" "нет — agent-module list"
fi

# --- память ------------------------------------------------------------------
echo
echo "Память"
journal=""
for p in docs/journal/JOURNAL.md docs/private/JOURNEY.md JOURNEY.md JOURNAL.md; do
  [ -f "$ROOT/$p" ] && { journal="$ROOT/$p"; break; }
done
if [ -n "$journal" ]; then
  last="$(grep -m1 -oE '[0-9]{2}\.[0-9]{2}\.[0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2}' "$journal" || echo '—')"
  say "журнал" "${journal#$ROOT/} · последняя запись $last"
else
  warn "журнал" "нет"
fi
insights=""
for p in docs/journal/INSIGHTS.md docs/private/INSIGHTS.md INSIGHTS.md; do
  [ -f "$ROOT/$p" ] && { insights="$ROOT/$p"; break; }
done
if [ -n "$insights" ]; then
  say "уроки" "${insights#$ROOT/} · $(grep -c '^- ' "$insights" || true) строк"
else
  warn "уроки" "нет"
fi

slug="$(printf '%s' "$ROOT" | sed 's/[^A-Za-z0-9]/-/g')"
mem="$HOME/.claude/projects/$slug/memory"
if [ -d "$mem" ]; then
  say "локальная память" "$(ls "$mem"/*.md 2>/dev/null | grep -vc 'MEMORY.md$' || true) фактов в $mem"
else
  say "локальная память" "пуста — заведётся при первой записи"
fi
[ -d "$ROOT/.serena" ] && say "serena" "проект заведён"

# --- контрольные случаи ------------------------------------------------------
if [ "$RUN_TESTS" = 1 ]; then
  echo
  echo "Контрольные случаи"
  for t in "$HERE/test-commit-gate.sh" "$HERE/check-git-identity.sh --selftest" \
           "$HERE/check-language.sh --selftest" "$HERE/test-guards.sh" "$HERE/test-owned-dirs.sh" \
           "$HERE/backlog --selftest" \
           "$HERE/backlog_lib/sync.py --selftest" "$HERE/backlog_lib/new.py --selftest" \
           "$HERE/specs-check.py --selftest" "$HERE/gate-placement.py --selftest" \
           "$HERE/stale-worktrees.sh --selftest" "$HERE/deepseek --selftest"; do
    set -- $t
    if [ ! -x "$1" ]; then
      # Шаблонного нет — прогоняется свой, объявленный вместо него. Только
      # одноимённый: ключ `--selftest` — договор шаблонного прибора, и прибор
      # с другим именем его не обещал. Замер 10.10.2026: вместо
      # `stale-worktrees.sh` был объявлен прибор, заводящий деревья, и
      # `--selftest` ушёл ему первым аргументом.
      own="$(own_tool ".agents/bin/${1#"$HERE"/}")"
      [ -n "$own" ] && [ -x "$ROOT/$own" ] || continue
      [ "$(basename "$own")" = "$(basename "$1")" ] || continue
      shift; set -- "$ROOT/$own" "$@"
    fi
    echo "  $(basename "$1") ${2:-}"
    if "$@" 2>&1 | sed 's/^/    /'; then :; else fail=1; fi
  done
fi

echo
if [ "$fail" -eq 0 ]; then
  echo "Всё на месте."
else
  echo "Что-то не на месте — строки выше. Поставить недостающее: .agents/bin/install-githooks.sh"
  echo "Обновить шаблон целиком: <шаблон>/bin/agent-init \"$ROOT\""
fi
exit "$fail"
