#!/usr/bin/env bash
# ведомый файл baseline: template/bin/test-guards.sh; правка — в dgtls/baseline, здесь затирается накатом
# Контрольные случаи гейтов: прод, секреты, поле «Локальный повтор»,
# форматирование, запись в GitHub и мандат на продвижение. В сеть не ходит,
# прод не трогает, работает во временном каталоге со своей конфигурацией.
#
# Проверка, которая ни на каком входе не говорит «нет», — не проверка. Поэтому
# здесь пары «обязан пропустить» / «обязан отбить»: сторож, пропускающий всё,
# провалит половину набора, сторож, запрещающий всё, — вторую.
#
# Проверяется и ненастроенный проект: без `.agents/guards.conf` гейт обязан
# молчать, а не отбивать работу.
#
# `GUARDS_DIR` называет каталог гейтов, если он не рядом. Проект, взявший из
# шаблона часть набора, прогоняет тот же файл: разделы, чьего гейта на месте
# нет, пропускаются с отметкой — иначе контрольные случаи пришлось бы
# переписывать в каждом таком проекте заново, и они разошлись бы за месяц.
set -uo pipefail

HOOKS="${GUARDS_DIR:-}"
if [ -z "$HOOKS" ]; then
  for d in "$(dirname "${BASH_SOURCE[0]}")/../guards" \
           "$(dirname "${BASH_SOURCE[0]}")/../.claude/hooks"; do
    [ -d "$d" ] && { HOOKS="$(cd "$d" && pwd)"; break; }
  done
fi
[ -n "$HOOKS" ] || { echo "Каталог гейтов не найден; назовите его в GUARDS_DIR." >&2; exit 1; }

# Какие разделы прогонять, знает проект, а не запускающий: он и объявляет это в
# своей `guards.conf`. Читается до подмены `CLAUDE_PROJECT_DIR` подставным
# проектом — дальше настоящий корень уже не виден.
if [ -z "${GUARDS_ONLY:-}" ]; then
  GUARDS_REAL_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  if [ -f "$GUARDS_REAL_ROOT/.agents/guards.conf" ]; then
    GUARDS_ONLY=$(sed -n "s/^GUARDS_ONLY=['\"]\(.*\)['\"].*/\1/p" \
                    "$GUARDS_REAL_ROOT/.agents/guards.conf" | head -1)
  fi
fi
PROD_GUARD="$HOOKS/prod-access-guard.sh"
SECRETS_GUARD="$HOOKS/secrets-read-guard.sh"
PR_GATE="$HOOKS/repro-gate.sh"
FMT_GUARD="$HOOKS/format-gate.sh"
WT_GUARD="$HOOKS/worktree-gate.sh"
GH_GUARD="$HOOKS/github-write-guard.sh"
MANDATE_HOOK="$HOOKS/deploy-mandate.sh"
MANAGED_GUARD="$HOOKS/managed-file-guard.sh"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

pass=0
fail=0

# Подставной проект: своя конфигурация гейтов и свой манифест.
PROJ="$TMP/proj"
mkdir -p "$PROJ/.agents" "$PROJ/docs/tasks"
cat > "$PROJ/.agents/guards.conf" <<'CONF'
PROD_HOST_RE='prod-host|myproject\.example\.test'
PROD_DECL_FILE='tmp/repro/PROD-ACCESS.md'
PROD_DECL_MAX_AGE_MIN='480'
PROD_READ_RE='docker (ps|logs|inspect|stats|top|images|version|info)|docker compose (ps|logs|config)|systemctl (status|list-units|is-active|show)|journalctl|uptime|df|du|free|uname|hostname|ls|stat|curl'
PROD_FILTER_RE='grep|head|tail|wc|sort|uniq|cut|tr|jq'
SECRETS_PATHS_RE='(\.config/example/secrets|docs/private/[A-Z-]*\.secret|\.env\.keys)'
SECRETS_TOOL_RE='(^|[;&|[:space:]])(bin/secrets|\./bin/secrets)([[:space:]]|$)'
PR_CLOSING_NOTE='Слово closes в теле PR: задачу закрывает прогон, а не слово.'
ISSUE_CLOSE_NOTE='Задачу закрывает запись прогона.'
ISSUE_CLOSE_NOT_PLANNED_NOTE='Отказ от работы — единственное закрытие рукой.'
SECRETS_TOOL_HINT='Значения читаются через bin/secrets.'
EYES_REPO_RE='example_frontend'
EYES_STAND_HINT='repos/example_infra/stand'
SHARED_STATIC_ANALYSIS=''
DEPLOY_TARGETS='dev main'
DEPLOY_MANDATE_FILE='tmp/deploy/MANDATE'
DEPLOY_MANDATE_MAX_AGE_MIN='90'
# Прежний порядок «спрашивать всё»: на нём стоят случаи мандата. Молчаливый
# порядок по умолчанию — отдельным проектом в разделе сторожа записи.
ASK_ONLY_PR_CREATE=''
CONF
cat > "$PROJ/.agents/repos.yaml" <<'YAML'
schema_version: 1
tracker_project: https://github.com/orgs/example/projects/1
repos:
  - name: backend
    url: https://github.com/example/example_backend.git
    short: be
  - name: frontend
    url: https://github.com/example/example_frontend.git
    short: fe
  - name: infra
    url: https://github.com/example/example_infra.git
    short: infra
YAML
export CLAUDE_PROJECT_DIR="$PROJ"
# Счётчик решений — во временный файл, не в git того клона, где идёт прогон.
export GUARDS_TALLY_FILE="$TMP/tally-all.tsv"

# Проект без конфигурации: гейты обязаны молчать.
BARE="$TMP/bare"
mkdir -p "$BARE"

# Решение сторожа по команде: печатает allow|ask|deny.
#
# Договоров два. У Claude Code и Codex команда лежит в `tool_input.command`, а
# ответ — в `hookSpecificOutput.permissionDecision`. У Cursor команда в
# `command`, ответ в `permission`. Гейт один и обязан отвечать на языке того,
# кто позвал; `GUARDS_TONGUE` переключает набор на второй договор, и весь набор
# прогоняется дважды.
GUARDS_TONGUE="${GUARDS_TONGUE:-codex}"

#
# Ругань гейта в stderr — сама по себе провал, а не шум. Молчащий сторож
# читается как «разрешено», поэтому упавшая подоболочка ничем не отличается от
# решения пропустить. Замер 04.09.2026: `$1` после `set --` роняло разбор
# `git push` без аргументов, ветка молча читалась из чужого каталога, и набор
# оставался зелёным — он смотрел только stdout.
verdict() { # <хук> <команда>
  local out err
  err="$TMP/stderr.$$"
  if [ "$GUARDS_TONGUE" = cursor ]; then
    out=$(printf '{"command":%s,"cwd":"%s","sandbox":false}' \
            "$(printf '%s' "$2" | jq -Rs .)" "$PWD" | "$1" 2>"$err")
  else
    out=$(printf '{"hook_event_name":"PreToolUse","tool_name":"Bash","cwd":"%s","tool_input":{"command":%s}}' \
            "$PWD" "$(printf '%s' "$2" | jq -Rs .)" | "$1" 2>"$err")
  fi
  # Причина — в самом вердикте: строка «НЕТ» доходит до журнала CI, отдельный
  # stderr набора — нет (05.11.2026 журнал сказал «гейт упал» и ничего больше).
  if [ -s "$err" ]; then
    printf 'гейт упал: %s\n' "$(head -1 "$err" | cut -c1-300)"
    rm -f "$err"
    return 0
  fi
  rm -f "$err"
  [ -z "$out" ] && { echo allow; return 0; }
  if [ "$GUARDS_TONGUE" = cursor ]; then
    printf '%s' "$out" | jq -r '.permission // "allow"' 2>/dev/null || echo allow
  else
    printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecision // "allow"' 2>/dev/null || echo allow
  fi
}

# Часть правил живёт в формулировке, а не в решении: отказ, не назвавший
# погашенную связку, формально верен и на деле вводит в заблуждение. Поэтому
# рядом с `verdict` — чтение самой причины.
reason() { # <гейт> <команда> → текст причины
  local out err
  err="$TMP/err.$$"
  out=$(printf '{"hook_event_name":"PreToolUse","tool_name":"Bash","cwd":"%s","tool_input":{"command":%s}}' \
          "$PWD" "$(printf '%s' "$2" | jq -Rs .)" | "$1" 2>"$err")
  rm -f "$err"
  [ -z "$out" ] && return 0
  printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecisionReason // ""' 2>/dev/null
}

says() { # <имя> <кусок текста> <причина>
  case "$3" in
    *"$2"*) pass=$((pass + 1)); printf '  ok   %s\n' "$1" ;;
    *) fail=$((fail + 1)); printf '  НЕТ  %s — в причине нет «%s»\n' "$1" "$2" ;;
  esac
}

# Состарить файл на N минут. `touch -d '2 days ago'` понимает только GNU touch,
# на macOS он молча оставлял файл свежим, и случаи «протух» проходили зря.
age_file() { # <файл> <минут>
  python3 -c 'import os,sys,time; t=time.time()-60*float(sys.argv[2]); os.utime(sys.argv[1],(t,t))' "$1" "$2"
}

check() { # <имя> <ожидание> <результат>
  if [ "$2" = "$3" ]; then
    pass=$((pass + 1)); printf '  ok   %s\n' "$1"
  else
    fail=$((fail + 1)); printf '  НЕТ  %s — ждали %s, получили %s\n' "$1" "$2" "$3"
  fi
}

# Команды, которые смотрят и ничего не меняют. Список ведётся здесь,
# потому что «вроде бы не должно спрашивать» — не замер: один
# недосмотренный паттерн возвращает диалог на команду наблюдения, и
# замечают это в середине выкладки.
READONLY=(
  'gh pr view 42 -R example/example_backend'
  'gh pr list -R example/example_backend --state open'
  'gh pr checks 42 -R example/example_backend --watch'
  'gh pr diff 42 -R example/example_backend'
  'gh pr status'
  'gh issue view 808 -R example/example_backend'
  'gh issue list -R example/example_backend --label bug'
  'gh run list -R example/example_backend --limit 3'
  'gh run view 12345 -R example/example_backend --log-failed'
  'gh run watch 12345 -R example/example_backend'
  'gh run rerun 12345 -R example/example_backend --failed'
  'gh workflow list -R example/example_backend'
  'gh workflow view deploy.yml -R example/example_backend'
  'gh release list -R example/example_backend'
  'gh label list -R example/example_backend'
  'gh secret list -R example/example_backend'
  'gh ruleset list -R example/example_backend'
  'gh variable list -R example/example_backend'
  'gh repo view example/example_backend --json defaultBranchRef'
  'gh project item-list 1 --owner example'
  'gh project list --owner example'
  'gh cache list -R example/example_backend'
  'gh api repos/example/example_backend/commits'
  'gh api -X GET repos/example/example_backend/pulls'
  'gh api graphql -f query="query { viewer { login } }"'
  'gh browse --no-browser -R example/example_backend'
  'git fetch --all --prune'
  'git log --oneline origin/dev..HEAD'
  'git status --porcelain'
  'git diff origin/main --stat'
  'git push --dry-run origin feature'
  'curl -s https://api.github.com/repos/example/example_backend'
)

# Раздел прогоняется, если гейт на месте и не отключён. Отсутствие печатается:
# молча пропущенный набор выглядит как пройденный.
#
# `GUARDS_ONLY` перечисляет ключи разделов через пробел. Нужен проекту, который
# взял из шаблона часть набора, а на остальных местах держит свои гейты,
# написанные до него: файл там лежит, но судить его этими ожиданиями нельзя.
section() { # <ключ> <заголовок> <файл гейта>...
  local key="$1" title="$2" f
  shift 2
  if [ -n "${GUARDS_ONLY:-}" ] && ! printf ' %s ' "$GUARDS_ONLY" | grep -q " $key "; then
    printf '\n== %s ==\n  —    раздел не выбран в GUARDS_ONLY, пропущен\n' "$title"
    return 1
  fi
  for f in "$@"; do
    if [ ! -x "$f" ]; then
      printf '\n== %s ==\n  —    гейта нет в этом проекте, раздел пропущен\n' "$title"
      return 1
    fi
  done
  printf '\n== %s ==\n' "$title"
  return 0
}

echo "== Договор: $GUARDS_TONGUE =="

# Чтение не спрашивает — и это проверяется у каждого гейта, какой есть в
# проекте, а не у того, кто про чтение помнит. Диалог на команду наблюдения
# останавливает работу ровно там, где она должна идти сама; какой из пяти
# сторожей его показал, из самого диалога не видно.
# Контрольный случай самого набора: гейт, ругнувшийся в stderr, обязан дать
# вердикт с текстом ругани — иначе в журнале CI остаётся «гейт упал» без причины.
noisy="$TMP/noisy-gate.sh"
printf '#!/bin/sh\necho "контрольная ругань 42" >&2\n' > "$noisy"; chmod +x "$noisy"
check "упавший гейт называет причину" "гейт упал: контрольная ругань 42" "$(verdict "$noisy" 'ls')"

if section readonly "Чтение не спрашивает"; then
for g in "$PROD_GUARD" "$SECRETS_GUARD" "$PR_GATE" "$FMT_GUARD" "$GH_GUARD" "$WT_GUARD"; do
  [ -x "$g" ] || continue
  gname=$(basename "$g" .sh)
  for ro in "${READONLY[@]}"; do
    check "$gname ← ${ro:0:40}" allow "$(verdict "$g" "$ro")"
  done
done
fi

if section prod "Сторож прода" "$PROD_GUARD"; then

DECL="$TMP/PROD-ACCESS.md"
export REPRO_DECL_FILE="$DECL"

check "обычная команда не трогается" allow "$(verdict "$PROD_GUARD" 'ls -la /tmp')"
check "ssh на чужой хост не трогается" allow "$(verdict "$PROD_GUARD" 'ssh other-host uptime')"

rm -f "$DECL"
check "ssh без декларации" deny "$(verdict "$PROD_GUARD" 'ssh prod-host docker restart api')"
check "scp без декларации" deny "$(verdict "$PROD_GUARD" 'scp /tmp/p.py prod-host:/tmp/p.py')"
check "ssh в подстановке" deny "$(verdict "$PROD_GUARD" 'X=$(ssh prod-host docker restart api); echo "$X"')"
check "ssh после разделителя" deny "$(verdict "$PROD_GUARD" 'cd /tmp && ssh prod-host docker restart api')"
check "хост по домену" deny "$(verdict "$PROD_GUARD" 'ssh deploy@myproject.example.test docker restart api')"


# Чтение на проде декларации не требует (DECISION 04.09.2026). Список читающих
# команд — данные в `PROD_READ_RE`; здесь пары «обязан пропустить» и «обязан
# отбить», иначе послабление незаметно превращается в открытую дверь.
rm -f "$DECL"
for ro in \
  'ssh prod-host docker logs --tail 50 api' \
  'ssh prod-host "docker compose ps"' \
  'ssh prod-host uptime' \
  'ssh prod-host df -h' \
  'ssh -o StrictHostKeyChecking=no deploy@prod-host journalctl -u nginx --since -1h' \
  'ssh prod-host docker inspect api | jq .State' \
  'ssh prod-host curl -s localhost:8000/health' \
  'ssh prod-host "curl -sG localhost:3100/loki/api/v1/labels"' \
  'ssh prod-host docker ps && ssh prod-host uptime' \
  "ssh -o ConnectTimeout=8 prod-host 'systemctl list-units --no-pager | grep -i actions; free -m | head -2; uptime' 2>&1 | tail -15" \
  "ssh prod-host 'docker ps --format \"{{.Names}}\" | grep -i -E \"postgres|db\"'" \
  ; do
  check "чтение прода: ${ro:0:44}" allow "$(verdict "$PROD_GUARD" "$ro")"
done

for rw in \
  'ssh prod-host docker restart api' \
  'ssh prod-host curl -X POST localhost:8000/admin/reload' \
  'ssh prod-host "curl --data @payload.json localhost:8000/x"' \
  'ssh prod-host docker exec api sh -c uptime' \
  'ssh prod-host cat /opt/app/.env' \
  'ssh prod-host "docker logs api > /tmp/x"' \
  'ssh prod-host "docker logs api | tee /etc/motd"' \
  'ssh prod-host uptime && ssh prod-host docker restart api' \
  'ssh prod-host' \
  'ssh prod-host "docker logs $(cat /etc/id)"' \
  'scp /tmp/p.py prod-host:/tmp/p.py' \
  'scp prod-host:/var/log/app.log .' \
  'ssh prod-host docker ps; scp x prod-host:/tmp/x' \
  "ssh prod-host 'uptime; docker restart api'" \
  "ssh prod-host 'docker ps | grep x /opt/app/.env'" \
  "ssh prod-host 'docker logs api | sh'" \
  "ssh prod-host 'uptime || docker restart api'" \
  ; do
  check "запись на прод: ${rw:0:44}" deny "$(verdict "$PROD_GUARD" "$rw")"
done

# Список пуст — послабления нет, дверь одна, как было до 04.09.2026.
NOREAD="$TMP/noread"
mkdir -p "$NOREAD/.agents"
sed "s|^PROD_READ_RE=.*|PROD_READ_RE=''|" "$PROJ/.agents/guards.conf" > "$NOREAD/.agents/guards.conf"
check "пустой список — чтение снова спрашивает" deny \
  "$(CLAUDE_PROJECT_DIR="$NOREAD" verdict "$PROD_GUARD" 'ssh prod-host uptime')"

printf 'задача:\nповтор: есть — тест\n' > "$DECL"
check "задача не названа" deny "$(verdict "$PROD_GUARD" 'ssh prod-host docker restart api')"

printf 'задача: be#808\n' > "$DECL"
check "нет строки повтора" deny "$(verdict "$PROD_GUARD" 'ssh prod-host docker restart api')"

printf 'задача: be#808\nповтор: невозможен\n' > "$DECL"
check "состояние без причины" deny "$(verdict "$PROD_GUARD" 'ssh prod-host docker restart api')"

printf 'задача: be#808\nповтор: выдумка — что-то\n' > "$DECL"
check "неизвестное состояние" deny "$(verdict "$PROD_GUARD" 'ssh prod-host docker restart api')"

printf 'задача: be#808\nповтор: есть — tests/test_x.py\n' > "$DECL"
age_file "$DECL" 2880   # 2 суток
check "декларация протухла" deny "$(verdict "$PROD_GUARD" 'ssh prod-host docker restart api')"

# Декларацию пишет сама команда перед ssh: к моменту хука файла ещё нет, судится
# текст из команды (dgtls/baseline#157). Пустая декларация в той же команде —
# отказ, как и на диске.
rm -f "$DECL"
check "декларация в той же команде" allow \
  "$(verdict "$PROD_GUARD" "printf 'задача: be#808\nповтор: не требуется — диагностика очереди\n' > $DECL; ssh prod-host docker restart api")"
check "декларация в той же команде без причины" deny \
  "$(verdict "$PROD_GUARD" "printf 'задача: be#808\nповтор: невозможен\n' > $DECL; ssh prod-host docker restart api")"
HD="cat > $DECL <<'EOF'"$'\n'"задача: be#808"$'\n'"повтор: есть — tests/test_x.py"$'\n'"EOF"$'\n'"ssh prod-host docker restart api"
check "декларация heredoc в той же команде" allow "$(verdict "$PROD_GUARD" "$HD")"
rm -f "$DECL"

for state in 'есть — tests/test_checkout_cancel.py' \
             'невозможен — воспроизводится только на данных клиента' \
             'не требуется — диагностика жалобы по оплате' \
             'не бага — поведение по замыслу, дефект в невидимости отказа'; do
  printf 'задача: be#808\nповтор: %s\n' "$state" > "$DECL"
  check "годная декларация: ${state%% —*}" allow "$(verdict "$PROD_GUARD" 'ssh prod-host docker restart api')"
done

# Ненастроенный проект: сторожу нечего сторожить, работа не встаёт.
check "без guards.conf прод не сторожится" allow \
  "$(CLAUDE_PROJECT_DIR="$BARE" verdict "$PROD_GUARD" 'ssh prod-host uptime')"

unset REPRO_DECL_FILE
fi

if section secrets "Сторож секретов" "$SECRETS_GUARD"; then

check "посторонняя команда" allow "$(verdict "$SECRETS_GUARD" 'ls -la /tmp')"
check "cut по файлу с ключами" ask "$(verdict "$SECRETS_GUARD" 'cut -d= -f1 .env.keys')"
check "cat по карте секретов" ask "$(verdict "$SECRETS_GUARD" 'cat docs/private/DEPLOY-KEYS.secret')"
check "grep внутри каталога значений" ask "$(verdict "$SECRETS_GUARD" 'grep API ~/.config/example/secrets/dev')"
check "свой прибор пропускается" allow "$(verdict "$SECRETS_GUARD" 'bin/secrets names dev')"
check "ls по тем же путям" allow "$(verdict "$SECRETS_GUARD" 'ls -la .env.keys')"
check "wc -l по тем же путям" allow "$(verdict "$SECRETS_GUARD" 'wc -l .env.keys')"
# Вложенная команда разворачивает содержимое, как бы безобидно ни начиналась.
check "find -exec cat" ask "$(verdict "$SECRETS_GUARD" 'find . -name .env.keys -exec cat {} \;')"
check "без guards.conf секреты не сторожатся" allow \
  "$(CLAUDE_PROJECT_DIR="$BARE" verdict "$SECRETS_GUARD" 'cut -d= -f1 .env.keys')"
fi

if section pr "Гейт на PR" "$PR_GATE"; then

TASKS="$PROJ/docs/tasks"
printf '# be#808\n\nтело\n' > "$TASKS/be-0808.md"
printf '# be#493\n\nЛокальный повтор: воспроизведён — тест: tests/test_usage.py\n' > "$TASKS/be-0493.md"
printf '# fe#815 тестами\n\nЛокальный повтор: воспроизведён — тест: openCheckouts.test.ts\n' > "$TASKS/fe-0815.md"
printf '# fe#816 глазами\n\nЛокальный повтор: воспроизведён — экран: снимок блока оплат\n' > "$TASKS/fe-0816.md"

check "не PR — не трогается" allow "$(verdict "$PR_GATE" 'gh pr list --repo example/example_infra')"
check "PR на задачу без поля" deny "$(verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#808"')"
check "PR на задачу с полем" allow "$(verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#493"')"
# Харнесс зовёт хук без локали: замер 20.11.2026 (задача 1321 проекта-источника) — под `C` шаблон
# `[—-]` сравнивает по байту, и поле с длинным тире, которое пишет сам
# `repro-field`, не засчитывалось никогда: три отказа подряд на заполненное поле.
check "PR на задачу с полем, хук без локали" allow \
  "$(LC_ALL=C LANG='' LC_CTYPE='' verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#493"')"
check "голый номер при --repo" allow "$(verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит #493"')"
check "голый номер, задача без поля" deny "$(verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит #808"')"
check "PR без ссылки на задачу" deny "$(verdict "$PR_GATE" 'gh pr create --repo example/example_infra --title "мелочь"')"
check "запасной выход в теле PR" allow "$(verdict "$PR_GATE" 'gh pr create --repo example/example_infra --body "Продвижение. Локальный повтор: не требуется — перенос готового на прод"')"
check "запасной выход без причины" deny "$(verdict "$PR_GATE" 'gh pr create --repo example/example_infra --body "Локальный повтор: не требуется"')"
# Длинное тело пишут файлом. Гейт читал одну командную строку и отбивал строку,
# которая в теле PR есть: замер 11.09.2026 в проекте-источнике — `--body-file`
# с запасным выходом внутри остановлен, тот же текст через `--body` прошёл.
printf 'Правка документов.\nЛокальный повтор: не требуется — документы\n' > "$TMP/pr-body.md"
printf 'Правка документов, и ни слова о повторе.\n' > "$TMP/pr-mute.md"
check "запасной выход в файле тела" allow "$(verdict "$PR_GATE" "gh pr create --repo example/example_infra --body-file $TMP/pr-body.md")"
check "файл тела без запасного выхода" deny "$(verdict "$PR_GATE" "gh pr create --repo example/example_infra --body-file $TMP/pr-mute.md")"
check "файла тела нет — не пропускать молча" deny "$(verdict "$PR_GATE" "gh pr create --repo example/example_infra --body-file $TMP/pr-missing.md")"
# Ссылка на задачу в файле тела, относительный путь — от каталога команды,
# переменная из той же команды (dgtls/baseline#157).
printf 'чинит example/example_backend#493\n' > "$TMP/pr-ref.md"
printf 'чинит example/example_backend#808\n' > "$TMP/pr-ref-bad.md"
check "ссылка на задачу в файле тела" allow "$(verdict "$PR_GATE" "gh pr create --repo example/example_backend --body-file $TMP/pr-ref.md")"
check "ссылка в файле тела, задача без поля" deny "$(verdict "$PR_GATE" "gh pr create --repo example/example_backend --body-file $TMP/pr-ref-bad.md")"
check "относительный путь тела — от каталога команды" allow \
  "$(verdict "$PR_GATE" "cd $TMP && gh pr create --repo example/example_backend --body-file pr-ref.md")"
check "путь тела через переменную из той же команды" allow \
  "$(verdict "$PR_GATE" "S=$TMP; gh pr create --repo example/example_backend --body-file \$S/pr-ref.md")"
# Файла тела ещё нет (его пишет соседний вызов того же хода): ссылки — из
# коммитов ветки.
CREPO="$TMP/crepo"
# Коммиты подставного репозитория — без настроек машины: в CI нет ни имени, ни подписи.
gc() { git -C "$CREPO" -c user.name=t -c user.email=t@example.test -c commit.gpgsign=false "$@"; }
git init -q -b main "$CREPO" && gc commit -q --allow-empty -m base \
  && git -C "$CREPO" update-ref refs/remotes/origin/main HEAD \
  && gc commit -q --allow-empty -m "правка (#493)"
check "тела нет, задача из коммитов ветки с полем" allow \
  "$(verdict "$PR_GATE" "cd $CREPO && gh pr create --repo example/example_backend --base main --body-file $TMP/ещё-нет.md")"
git -C "$CREPO" checkout -q -b other origin/main && gc commit -q --allow-empty -m "другая (#808)"
check "тела нет, в коммитах задача без поля" deny \
  "$(verdict "$PR_GATE" "cd $CREPO && gh pr create --repo example/example_backend --base main --body-file $TMP/ещё-нет.md")"
# Ссылка на задачу, файла которой нет: гейту не на что смотреть, и он обязан
# требовать явного слова, а не пропускать молча.
check "ссылка на задачу без файла" deny "$(verdict "$PR_GATE" 'gh pr create --repo example/example_infra --body "чинит example/example_infra#999"')"

printf '# be#494\n\nЛокальный повтор: воспроизведён — чем-то\n' > "$TASKS/be-0494.md"
check "повтор без вида" deny "$(verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#494"')"

# Там, где правку видит человек, тестами её подтверждать нельзя.
mkdir -p "$TMP/fe" && (cd "$TMP/fe" && git init -q . && git remote add origin https://github.com/example/example_frontend.git)
check "экран: только тесты" deny "$(cd "$TMP/fe" && verdict "$PR_GATE" 'gh pr create --repo example/example_frontend --body "чинит example/example_frontend#815"')"
check "экран: смотрели глазами" allow "$(cd "$TMP/fe" && verdict "$PR_GATE" 'gh pr create --repo example/example_frontend --body "чинит example/example_frontend#816"')"
check "в бэкенде теста достаточно" allow "$(verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#493"')"

# Упоминание строки внутри кавычек — не вызов. Гейт, ловивший её без привязки к
# началу команды, блокировал собственную самопроверку и любой текст о себе.
check "упоминание в кавычках, не вызов" allow "$(verdict "$PR_GATE" 'echo "как открыть: gh pr create --repo x"')"
# `\|` в строке поиска grep — альтернатива, не конвейер (dgtls/baseline#157).
check "grep с \\| и словами вызова — не вызов" allow \
  "$(verdict "$PR_GATE" 'grep -n "Локальный повтор\|gh pr create" docs/x.md')"
check "контроль: настоящий конвейер в gh pr create — вызов" deny \
  "$(verdict "$PR_GATE" 'echo x | gh pr create --repo example/example_infra --title "мелочь"')"

# Другое соглашение об именах файлов задач: гейт обязан находить их по маске из
# конфигурации, иначе он не находит ничего и отбивает каждый PR.
PROJ2="$TMP/proj2"
mkdir -p "$PROJ2/.agents" "$PROJ2/docs/tasks"
sed "s|TASKS_FILE_GLOB.*|TASKS_FILE_GLOB='{num}_*.md'|" "$PROJ/.agents/guards.conf" \
  > "$PROJ2/.agents/guards.conf"
grep -q TASKS_FILE_GLOB "$PROJ2/.agents/guards.conf" \
  || printf "TASKS_FILE_GLOB='{num}_*.md'\n" >> "$PROJ2/.agents/guards.conf"
cp "$PROJ/.agents/repos.yaml" "$PROJ2/.agents/repos.yaml"
printf '# be#12\n\nЛокальный повтор: воспроизведён — тест: tests/test_a.py\n' \
  > "$PROJ2/docs/tasks/12_short-name.md"
printf '# be#13\n\nтело\n' > "$PROJ2/docs/tasks/13_other.md"
check "маска имени: поле найдено" allow \
  "$(CLAUDE_PROJECT_DIR="$PROJ2" verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#12"')"
check "маска имени: поля нет" deny \
  "$(CLAUDE_PROJECT_DIR="$PROJ2" verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#13"')"

# Манифест лежит не там, где по умолчанию: у проекта уже есть свой список
# репозиториев, и второй завести нельзя.
PROJ3="$TMP/proj3"
mkdir -p "$PROJ3/docs/tasks" "$PROJ3/.agents"
sed "s|TASKS_MANIFEST=.*|TASKS_MANIFEST='docs/project.yaml'|" "$PROJ/.agents/guards.conf" \
  > "$PROJ3/.agents/guards.conf"
grep -q "TASKS_MANIFEST='docs" "$PROJ3/.agents/guards.conf" \
  || printf "TASKS_MANIFEST='docs/project.yaml'\n" >> "$PROJ3/.agents/guards.conf"
cp "$PROJ/.agents/repos.yaml" "$PROJ3/docs/project.yaml"
printf '# be#493\n\nЛокальный повтор: воспроизведён — тест: tests/test_usage.py\n' \
  > "$PROJ3/docs/tasks/be-0493.md"
printf '# be#808\n\nтело\n' > "$PROJ3/docs/tasks/be-0808.md"
check "манифест по своему пути: поле найдено" allow \
  "$(CLAUDE_PROJECT_DIR="$PROJ3" verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#493"')"
check "манифест по своему пути: поля нет" deny \
  "$(CLAUDE_PROJECT_DIR="$PROJ3" verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#808"')"

# Рабочее дерево: поле заполнено в файле задачи ветки, а харнесс зовёт
# сторожа с корнем главного клона, где этой ветки нет.
WTMAIN="$TMP/wtmain"
cp -r "$PROJ3" "$WTMAIN"
(
  cd "$WTMAIN" && git init -q -b main . && git config user.email t@e.test && git config user.name t \
    && git add -A && git commit -q -m base && git worktree add -q -b feature "$TMP/wtbranch" 2>/dev/null
)
printf '# be#808\n\nЛокальный повтор: воспроизведён — тест: tests/test_808.py\n' \
  > "$TMP/wtbranch/docs/tasks/be-0808.md"
check "рабочее дерево: поле в ветке" allow \
  "$(cd "$TMP/wtbranch" && CLAUDE_PROJECT_DIR="$WTMAIN" verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#808"')"
check "главный клон без поля: отказ" deny \
  "$(cd "$WTMAIN" && CLAUDE_PROJECT_DIR="$WTMAIN" verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#808"')"
check "чужой репозиторий со своими задачами: не наш файл" deny \
  "$(cd "$TMP/wtbranch" && CLAUDE_PROJECT_DIR="$PROJ3" verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#808"')"
check "cd в рабочее дерево в команде" allow \
  "$(cd "$WTMAIN" && CLAUDE_PROJECT_DIR="$WTMAIN" verdict "$PR_GATE" "cd $TMP/wtbranch && gh pr create --repo example/example_backend --body 'чинит example/example_backend#808'")"

# Монорепозиторий: экранная часть — каталог, а не репозиторий. Признак — пути,
# изменённые в ветке; по origin её не отличить.
MONO="$TMP/mono"
mkdir -p "$MONO/.agents/docs" "$MONO/docs/tasks" "$MONO/frontend" "$MONO/server"
sed -e "s|EYES_REPO_RE=.*|EYES_REPO_RE=''|" -e "s|EYES_PATH_RE=.*|EYES_PATH_RE='^frontend/'|" \
  "$PROJ/.agents/guards.conf" > "$MONO/.agents/guards.conf"
grep -q "EYES_PATH_RE='\^frontend/'" "$MONO/.agents/guards.conf" \
  || printf "EYES_PATH_RE='^frontend/'\n" >> "$MONO/.agents/guards.conf"
cp "$PROJ/.agents/repos.yaml" "$MONO/.agents/repos.yaml"
printf '# be#815 тестами\n\nЛокальный повтор: воспроизведён — тест: a.test.ts\n' \
  > "$MONO/docs/tasks/be-0815.md"
(
  cd "$MONO" && git init -q . && git config user.email t@e.test && git config user.name t
  printf 'x\n' > server/a.py && git add -A && git commit -qm base
  git branch -f main && git remote add origin https://github.com/example/example_backend.git
  git update-ref refs/remotes/origin/main "$(git rev-parse HEAD)"
  git symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
  printf 'y\n' > server/b.py && git add -A && git commit -qm "только сервер"
)
check "монорепо: тронут сервер — теста хватает" allow \
  "$(cd "$MONO" && CLAUDE_PROJECT_DIR="$MONO" verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#815"')"
(cd "$MONO" && printf 'z\n' > frontend/c.tsx && git add -A && git commit -qm "тронут экран")
check "монорепо: тронут экран — теста мало" deny \
  "$(cd "$MONO" && CLAUDE_PROJECT_DIR="$MONO" verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#815"')"

check "без манифеста поле не требуется" allow \
  "$(CLAUDE_PROJECT_DIR="$BARE" verdict "$PR_GATE" 'gh pr create --repo example/example_infra --title "мелочь"')"

# Клон вне манифеста: зеркала задач для него нет, и файла гейт не найдёт
# никогда. Полная форма поля в теле PR — единственное доступное место.
FOREIGN="$TMP/foreign"
mkdir -p "$FOREIGN"
(
  cd "$FOREIGN" && git init -q . && git config user.email t@e.test && git config user.name t \
    && git commit -q --allow-empty -m base \
    && git remote add origin https://github.com/example/example_toolkit.git
)
check "чужой клон: полная форма в теле PR" allow \
  "$(cd "$FOREIGN" && verdict "$PR_GATE" 'gh pr create --base main --title x --body "Локальный повтор: воспроизведён — тест: самопроверка сторожей"')"
check "чужой клон: без поля всё равно отказ" deny \
  "$(cd "$FOREIGN" && verdict "$PR_GATE" 'gh pr create --base main --title x --body "правка"')"
# И обратное, ради чего послабление сужено: там, где зеркало есть, поле
# по-прежнему пишется в файл задачи, а не в тело PR.
OWN="$TMP/own"
mkdir -p "$OWN"
(
  cd "$OWN" && git init -q . && git config user.email t@e.test && git config user.name t \
    && git commit -q --allow-empty -m base \
    && git remote add origin https://github.com/example/example_backend.git
)
check "свой клон: поле в теле PR файла не заменяет" deny \
  "$(cd "$OWN" && verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#808, Локальный повтор: воспроизведён — тест: свой"')"

# PR в репозиторий не из манифеста — не наш трекер (dgtls/baseline#157): замер
# 26.10–05.11.2026, PR в личные и чужие репозитории отбивались «нет ссылки на
# задачу». Свои — по-прежнему судятся, и с `-R`, и с `--repo`.
check "-R чужой организации — не наш трекер" allow \
  "$(verdict "$PR_GATE" 'gh pr create -R someone/tool --base main --title x --body "fix"')"
check "--repo своей организации вне манифеста — не наш трекер" allow \
  "$(verdict "$PR_GATE" 'gh pr create --repo example/example_toolkit --title x')"
check "контроль: -R своего репозитория без ссылки — отказ" deny \
  "$(verdict "$PR_GATE" 'gh pr create -R example/example_infra --title "мелочь"')"
check "-R и голый номер задачи с полем" allow \
  "$(verdict "$PR_GATE" 'gh pr create -R example/example_backend --body "чинит #493"')"

# Прибор `repro-field` в той же команде: файл к моменту хука прежний, поле
# засчитывается по вызову.
RF="$(dirname "$HOOKS")/bin/repro-field"
check "repro-field в той же команде — поле засчитано" allow \
  "$(verdict "$PR_GATE" "$RF be#808 'тест: tests/test_808.py' && git push -u origin x && gh pr create --repo example/example_backend --body 'чинит example/example_backend#808'")"
check "repro-field полной ссылкой, тело без ссылки" allow \
  "$(verdict "$PR_GATE" "$RF example/example_backend#808 'не требуется — правка CI' && gh pr create --repo example/example_backend --title t")"
check "repro-field без вида — отказ" deny \
  "$(verdict "$PR_GATE" "$RF be#808 'чем-то' && gh pr create --repo example/example_backend --body 'чинит example/example_backend#808'")"
check "repro-field на неизвестную задачу — отказ" deny \
  "$(verdict "$PR_GATE" "$RF zz#808 'тест: x' && gh pr create --repo example/example_backend --body 'чинит example/example_backend#808'")"
check "repro-field: экран тестом не подтверждается" deny \
  "$(cd "$TMP/fe" && verdict "$PR_GATE" "$RF fe#815 'тест: a.test.ts' && gh pr create --repo example/example_frontend --body 'чинит #815'")"
check "repro-field: экран глазами" allow \
  "$(cd "$TMP/fe" && verdict "$PR_GATE" "$RF fe#815 'экран: снимок блока' && gh pr create --repo example/example_frontend --body 'чинит #815'")"
check "упоминание repro-field в кавычках — не вызов" deny \
  "$(verdict "$PR_GATE" "echo 'repro-field be#808 тест: x' && gh pr create --repo example/example_backend --body 'чинит example/example_backend#808'")"

# Отказ отдаёт готовую строку прибора с задачей, которой не хватает поля.
says "отказ называет прибор и задачу" "repro-field example/example_backend#808 '<вид>: <что проверено>' && <та же команда>" \
  "$(reason "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#808"')"
says "отказ «нет ссылки» тоже даёт строку прибора" "repro-field example/<репозиторий>#N" \
  "$(reason "$PR_GATE" 'gh pr create --repo example/example_infra --title "мелочь"')"

# Сам прибор: пишет ту строку, которую гейт принимает, туда, где гейт ищет.
RFP="$TMP/rfp"
mkdir -p "$RFP/docs/tasks" "$RFP/.agents"
cp "$PROJ/.agents/guards.conf" "$PROJ/.agents/repos.yaml" "$RFP/.agents/"
printf '# be#808\n\nтело' > "$RFP/docs/tasks/be-0808.md"
rf() { (cd "$RFP" && CLAUDE_PROJECT_DIR="$RFP" "$RF" "$@" >/dev/null 2>&1); echo $?; }
check "прибор: годная запись — код 0" 0 "$(rf be#808 'тест: tests/test_808.py')"
check "прибор: строка в файле в форме поля" 1 \
  "$(grep -cx 'Локальный повтор: воспроизведён — тест: tests/test_808.py' "$RFP/docs/tasks/be-0808.md")"
check "прибор: повтор той же записи не дублирует" 0 "$(rf be#808 'тест: tests/test_808.py')"
check "прибор: после повтора строка одна" 1 \
  "$(grep -c 'Локальный повтор:' "$RFP/docs/tasks/be-0808.md")"
check "гейт принимает строку, вписанную прибором" allow \
  "$(CLAUDE_PROJECT_DIR="$RFP" verdict "$PR_GATE" 'gh pr create --repo example/example_backend --body "чинит example/example_backend#808"')"
before=$(cksum < "$RFP/docs/tasks/be-0808.md")
check "прибор: запись без вида — код 2" 2 "$(rf be#808 'чем-то')"
check "прибор: неизвестная задача — код 2" 2 "$(rf zz#1 'тест: x')"
check "прибор: задачи нет на диске — код 2" 2 "$(rf be#999 'тест: x')"
check "прибор: на отказах файл не менялся" "$before" "$(cksum < "$RFP/docs/tasks/be-0808.md")"
fi

if section github "Сторож записи в GitHub" "$GH_GUARD" "$MANDATE_HOOK"; then

# Рабочая копия, на которую смотрит сторож: origin и ветка берутся из неё.
GHREPO="$TMP/ghrepo"
mkdir -p "$GHREPO"
(
  cd "$GHREPO" && git init -q -b feature . \
    && git config user.email t@e.test && git config user.name t \
    && git commit -q --allow-empty -m base \
    && git remote add origin https://github.com/example/example_backend.git
)

MANDATE="$PROJ/tmp/deploy/MANDATE"
mkdir -p "$PROJ/tmp/deploy"

mandate() { # <ветка> <цель> [pr] [минут назад]
  {
    printf 'репозиторий: example/example_backend\n'
    printf 'ветка: %s\n' "$1"
    printf 'цель: %s\n' "$2"
    [ -n "${3:-}" ] && printf 'pr: %s\n' "$3"
  } > "$MANDATE"
  [ -n "${4:-}" ] && age_file "$MANDATE" "$4"
  return 0
}

rm -f "$MANDATE"

# Упоминание — не вызов. Сторож, ловивший свои слова в строке поиска, спрашивал
# разрешения на `grep` — тот самый шум, ради которого всё и разбиралось.
check "grep со словами команды" allow "$(verdict "$GH_GUARD" 'grep -n "gh pr merge" -r docs/')"
check "рассказ о команде в echo" allow "$(verdict "$GH_GUARD" 'echo "дальше: git push -u origin dev"')"

for ro in "${READONLY[@]}"; do
  check "чтение: ${ro:0:46}" allow "$(verdict "$GH_GUARD" "$ro")"
done

# Без мандата всё как было: каждый шаг спрашивает.
check "push без мандата" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git push -u origin feature')"
# `git stash push` — не push (dgtls/baseline#157); `git -C <путь> push` — push.
check "git stash push — не push" allow "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git stash push -q -m t app/x.py')"
check "git -C <путь> stash push — не push" allow "$(cd "$GHREPO" && verdict "$GH_GUARD" "git -C $GHREPO stash push -m t")"
check "stash и push в одной строке — push спрашивает" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git stash push -m t && git push origin feature')"
check "git -C <путь> push — push" ask "$(verdict "$GH_GUARD" "git -C $GHREPO push origin feature")"
check "PR без мандата" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'gh pr create --base dev --title x')"
check "мерж без мандата" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'gh pr merge 42 -R example/example_backend')"

# Push рабочей ветки — вместе с PR (dgtls/baseline#157). Ответ `gh` о числе
# открытых PR подменяется заглушкой: в сеть набор не ходит.
FAKEGH="$TMP/fake-gh"
printf '#!/bin/sh\nprintf "%%s\\n" "${FAKE_OPEN_PRS-}"\n[ -n "${FAKE_OPEN_PRS-}" ]\n' > "$FAKEGH"
chmod +x "$FAKEGH"
pushv() { # <открытых PR или пусто> <команда>
  (cd "$GHREPO" && GUARDS_GH="$FAKEGH" FAKE_OPEN_PRS="$1" verdict "$GH_GUARD" "$2")
}
check "push ветки без открытого PR — отказ" deny "$(pushv 0 'git push -u origin feature')"
says "отказ даёт связку push && PR" "git push -u origin feature && gh pr create" \
  "$(cd "$GHREPO" && GUARDS_GH="$FAKEGH" FAKE_OPEN_PRS=0 reason "$GH_GUARD" 'git push -u origin feature')"
check "push вместе с PR — вопрос, не отказ" ask \
  "$(pushv 0 'git push -u origin feature && gh pr create --base dev --title x')"
check "push ветки с открытым PR — вопрос" ask "$(pushv 1 'git push origin feature')"
check "gh не ответил — push как раньше" ask "$(pushv '' 'git push origin feature')"
check "push полосы dev — без PR" ask "$(pushv 0 'git push origin dev')"
check "push тега — без PR" ask "$(pushv 0 'git push origin v1.0')"
check "force-push не судится этим правилом" ask "$(pushv 0 'git push --force origin feature')"
check "--dry-run — не push" allow "$(pushv 0 'git push --dry-run origin feature')"
PROJNP="$TMP/proj-nopush"
mkdir -p "$PROJNP/.agents" && cp "$PROJ/.agents/guards.conf" "$PROJ/.agents/repos.yaml" "$PROJNP/.agents/"
printf "PUSH_WITH_PR=''\n" >> "$PROJNP/.agents/guards.conf"
check "выключено в guards.conf проекта — вопрос" ask \
  "$(cd "$GHREPO" && CLAUDE_PROJECT_DIR="$PROJNP" GUARDS_GH="$FAKEGH" FAKE_OPEN_PRS=0 verdict "$GH_GUARD" 'git push origin feature')"

mandate feature dev
check "push ветки под мандатом" allow "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git push -u origin feature')"
check "push без аргументов под мандатом" allow "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git push')"
check "push в целевую ветку полосы" allow "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git push origin dev')"
check "PR в свою полосу" allow "$(cd "$GHREPO" && verdict "$GH_GUARD" 'gh pr create --base dev --title x')"
check "PR без базы" allow "$(cd "$GHREPO" && verdict "$GH_GUARD" 'gh pr create --title x')"
check "перезапуск workflow" allow "$(cd "$GHREPO" && verdict "$GH_GUARD" 'gh workflow run deploy.yml -R example/example_backend')"

# Ради чего мандат сужен: полоса на dev не открывает прод.
check "PR в main под дев-мандатом" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'gh pr create --base main --title x')"
check "push в main под дев-мандатом" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git push origin main')"
check "push чужой ветки" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git push origin other')"

# Перезапись истории не покрывается никогда: у неё нет отмены.
check "force-push под мандатом" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git push --force origin feature')"
check "force-with-lease под мандатом" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git push --force-with-lease origin feature')"
check "удаление ветки под мандатом" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git push origin --delete feature')"
check "удаление двоеточием" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git push origin :feature')"

# Трекер и настройки — не продвижение, мандат их не касается.
check "закрытие задачи под мандатом" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'gh issue close 5 -R example/example_backend')"
check "доска под мандатом" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'gh project item-edit --id x')"
check "секрет репозитория под мандатом" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'gh secret set TOKEN -R example/example_backend')"
check "api на запись под мандатом" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'gh api -X POST repos/example/example_backend/issues')"

# Мерж: молча уходит только PR, открытый под этим же мандатом.
mandate feature dev 42
check "мерж своего PR" allow "$(cd "$GHREPO" && verdict "$GH_GUARD" 'gh pr merge 42 -R example/example_backend')"
check "мерж чужого номера" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'gh pr merge 77 -R example/example_backend')"

# `cd` внутри команды уводит в другой репозиторий, и мандат туда не тянется.
# Замер 04.09.2026: без разбора `cd` мандат выписывался на репозиторий сессии.
OTHER="$TMP/other"
mkdir -p "$OTHER"
(
  cd "$OTHER" && git init -q -b feature . \
    && git config user.email t@e.test && git config user.name t \
    && git commit -q --allow-empty -m base \
    && git remote add origin https://github.com/example/example_frontend.git
)
mandate feature dev
check "cd в чужой репозиторий" ask \
  "$(cd "$GHREPO" && verdict "$GH_GUARD" "cd $OTHER && git push -u origin feature")"
check "cd в свой репозиторий" allow \
  "$(cd "$OTHER" && verdict "$GH_GUARD" "cd $GHREPO && git push -u origin feature")"

# Дальше — без мандата: разбирается сама команда, а не полоса продвижения.
rm -f "$MANDATE"

# Порядок по умолчанию: вопрос только на создание PR и на `ASK_ALWAYS_RE`
# (dgtls/baseline#157, решение владельца 05.11.2026).
PROJQ="$TMP/proj-quiet"
mkdir -p "$PROJQ/.agents" && cp "$PROJ/.agents/repos.yaml" "$PROJQ/.agents/"
grep -v '^ASK_ONLY_PR_CREATE=' "$PROJ/.agents/guards.conf" | grep -v '^ISSUE_CLOSE' > "$PROJQ/.agents/guards.conf"
printf "PROD_BRANCHES='example/example_frontend:main'\n" >> "$PROJQ/.agents/guards.conf"
FAKEPR="$TMP/fake-gh-pr"
printf '#!/bin/sh\ncase "$*" in *baseRefName*) printf "%%s\\n" "${FAKE_BASE-}"; [ -n "${FAKE_BASE-}" ] ;; *) printf "%%s\\n" "${FAKE_OPEN_PRS-}"; [ -n "${FAKE_OPEN_PRS-}" ] ;; esac\n' > "$FAKEPR"
chmod +x "$FAKEPR"
qv() { # <открытых PR> <база PR> <команда>
  (cd "$GHREPO" && CLAUDE_PROJECT_DIR="$PROJQ" GUARDS_GH="$FAKEPR" FAKE_OPEN_PRS="$1" FAKE_BASE="$2" verdict "$GH_GUARD" "$3")
}
check "тихо: push && PR — один вопрос" ask "$(qv 0 '' 'git push -u origin feature && gh pr create --base dev --title x && gh pr merge --auto --merge')"
check "тихо: push ветки без PR — отказ" deny "$(qv 0 '' 'git push -u origin feature')"
check "тихо: push в ветку с открытым PR" allow "$(qv 1 '' 'git push origin feature')"
check "тихо: мерж своего PR" allow "$(qv 1 '' 'gh pr merge 42 --merge -R example/example_backend')"
check "тихо: мерж PR в рабочую ветку при объявленной прод-ветви" allow "$(qv 1 dev 'gh pr merge 42 --squash -R example/example_frontend')"
check "тихо: мерж PR в прод-ветвь — вопрос" ask "$(qv 1 main 'gh pr merge 42 -R example/example_frontend')"
check "тихо: база не определилась — вопрос" ask "$(qv 1 '' 'gh pr merge 42 -R example/example_frontend')"
check "тихо: мерж в обход проверок — вопрос" ask "$(qv 1 '' 'gh pr merge 42 --admin -R example/example_backend')"
check "тихо: задача — создание" allow "$(qv 1 '' 'gh issue create -R example/example_backend --title x --body y')"
check "тихо: задача — правка, комментарий, закрытие" allow "$(qv 1 '' 'gh issue edit 5 --add-label x && gh issue comment 5 -b y && gh issue close 5 -R example/example_backend')"
check "тихо: доска" allow "$(qv 1 '' 'gh project item-edit --id x --field-id y')"
check "тихо: запуск workflow" allow "$(qv 1 '' 'gh workflow run ci.yml -R example/example_backend')"
check "тихо: api на запись" allow "$(qv 1 '' 'gh api -X POST repos/example/example_backend/issues/5/comments -f body=x')"
check "тихо: секрет — вопрос" ask "$(qv 1 '' 'gh secret set TOKEN -R example/example_backend')"
check "тихо: защита ветки через api — вопрос" ask "$(qv 1 '' 'gh api -X PUT repos/example/example_backend/branches/main/protection --input p.json')"
check "тихо: удаление через api — вопрос" ask "$(qv 1 '' 'gh api -X DELETE repos/example/example_backend/git/refs/heads/x')"
check "тихо: force-push — вопрос" ask "$(qv 1 '' 'git push --force origin feature')"
check "тихо: push прямо в ветку полосы — вопрос" ask "$(qv 1 '' 'git push origin main')"
check "тихо: удаление репозитория — вопрос" ask "$(qv 1 '' 'gh repo delete example/example_backend --yes')"

# Тело heredoc — данные, а не команды. Без этого разбора пример связки в тексте
# считается вызовом, и правка сторожей отбивается сама собой.
check "упоминание команды в теле heredoc не вызов" allow \
  "$(verdict "$GH_GUARD" "$(printf 'python3 - <<PY\nprint("x && gh pr create")\nPY')")"
check "вызов после закрытия heredoc — вызов" ask \
  "$(cd "$GHREPO" && verdict "$GH_GUARD" "$(printf 'cat > f <<EOF\nтекст\nEOF\ngh pr create --base main')")"
# И обратное: оболочка тело heredoc исполняет, значит вызов внутри настоящий.
check "bash исполняет тело heredoc — это вызов" ask \
  "$(cd "$GHREPO" && verdict "$GH_GUARD" "$(printf 'bash <<EOF\ngit push -u origin dev\nEOF')")"
check "ssh исполняет тело heredoc — это вызов" ask \
  "$(cd "$GHREPO" && verdict "$GH_GUARD" "$(printf 'ssh host <<EOF\ngit push\nEOF')")"

# Порядок закрытия задаётся проектом; механизм общий.
check "closes в теле PR — отказ, не вопрос" deny \
  "$(cd "$GHREPO" && verdict "$GH_GUARD" 'gh pr create --base main --title x --body "Closes example/example_backend#5"')"
check "ссылка без слова — вопрос как обычно" ask \
  "$(cd "$GHREPO" && verdict "$GH_GUARD" 'gh pr create --base main --title x --body "работа по example/example_backend#5"')"
says "закрытие называет порядок проекта" "запись прогона" \
  "$(cd "$GHREPO" && reason "$GH_GUARD" 'gh issue close 5 -R example/example_backend')"
says "у not planned свой ответ" "Отказ от работы" \
  "$(cd "$GHREPO" && reason "$GH_GUARD" 'gh issue close 5 --reason "not planned" -R example/example_backend')"
check "без объявления порядка closes не отбивается" ask \
  "$(cd "$GHREPO" && CLAUDE_PROJECT_DIR="$BARE" verdict "$GH_GUARD" 'gh pr create --base main --title x --body "Closes example/example_backend#5"')"

# Тексты приносит модуль приёмки. Проект их не написал — действуют значения
# модуля; написал — его. Пустое значение проекта (посевная заготовка) значит
# «не решено», и модуль, поставленный по решению, иначе молчал бы.
MODP="$TMP/modproj"
mkdir -p "$MODP/.agents/modules/acceptance"
printf "PR_CLOSING_NOTE=''\nISSUE_CLOSE_NOTE=''\n" > "$MODP/.agents/guards.conf"
printf "PR_CLOSING_NOTE='Текст модуля про closes.'\nISSUE_CLOSE_NOTE='Текст модуля про закрытие.'\n" \
  > "$MODP/.agents/modules/acceptance/guards.conf"
check "closes отбит значением модуля при пустом проектном" deny \
  "$(cd "$GHREPO" && CLAUDE_PROJECT_DIR="$MODP" verdict "$GH_GUARD" 'gh pr create --base main --title x --body "Fixes example/example_backend#5"')"
says "закрытие называет текст модуля" "Текст модуля про закрытие" \
  "$(cd "$GHREPO" && CLAUDE_PROJECT_DIR="$MODP" reason "$GH_GUARD" 'gh issue close 5 -R example/example_backend')"
printf "PR_CLOSING_NOTE=''\nISSUE_CLOSE_NOTE='Свой текст проекта.'\n" > "$MODP/.agents/guards.conf"
says "текст проекта сильнее текста модуля" "Свой текст проекта" \
  "$(cd "$GHREPO" && CLAUDE_PROJECT_DIR="$MODP" reason "$GH_GUARD" 'gh issue close 5 -R example/example_backend')"

# Отказ гасит связку целиком: у PreToolUse нет способа выполнить её частично.
says "отказ называет погашенную связку" "ничего из связки не выполнено" \
  "$(cd "$GHREPO" && reason "$GH_GUARD" 'git add -A && git commit -m x && gh pr create --base main --body "Closes example/example_backend#5"')"

mandate feature dev
# `git push` без аргументов ветку не называет, и взять её можно только из
# репозитория команды. Замер 04.09.2026: бралась из каталога самого хука.
check "cd, push без аргументов — чужой репозиторий" ask \
  "$(cd "$GHREPO" && verdict "$GH_GUARD" "cd $OTHER && git push")"
check "cd, push без аргументов — свой репозиторий" allow \
  "$(cd "$OTHER" && verdict "$GH_GUARD" "cd $GHREPO && git push")"

# Мандат чужого репозитория не действует здесь.
mandate feature dev
sed -i.bak 's#^репозиторий:.*#репозиторий: example/example_frontend#' "$MANDATE" && rm -f "$MANDATE.bak"
check "мандат другого репозитория" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git push -u origin feature')"

# Протухший мандат равен отсутствующему: полоса закрывается сама.
mandate feature dev '' 120
check "мандат протух" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git push -u origin feature')"

# Цель, которой проект не объявлял: список полос ведёт проект, а не файл.
mandate feature release
check "цель вне списка полос" ask "$(cd "$GHREPO" && verdict "$GH_GUARD" 'git push -u origin feature')"

# Проект без объявленных полос: мандат не действует, работа идёт как раньше.
mandate feature dev
BAREASK="$TMP/bare-ask"
mkdir -p "$BAREASK/.agents" && printf "ASK_ONLY_PR_CREATE=''\n" > "$BAREASK/.agents/guards.conf"
check "без DEPLOY_TARGETS полосы нет" ask \
  "$(cd "$GHREPO" && CLAUDE_PROJECT_DIR="$BAREASK" verdict "$GH_GUARD" 'git push -u origin feature')"
rm -f "$MANDATE"

echo
echo "== Выдача мандата =="

# PostToolUse зовётся после того, как команда разрешена: сам его вызов и есть
# след «да». Хук ничего не отвечает — проверяется файл, который он пишет.
post() { # <команда> [ответ инструмента]
  printf '{"hook_event_name":"PostToolUse","tool_name":"Bash","cwd":%s,"tool_input":{"command":%s},"tool_response":{"stdout":%s,"stderr":""}}' \
    "$(printf '%s' "$GHREPO" | jq -Rs .)" \
    "$(printf '%s' "$1" | jq -Rs .)" \
    "$(printf '%s' "${2:-}" | jq -Rs .)" \
    | "$MANDATE_HOOK" >/dev/null 2>&1
}

field() { sed -n "s/^$1:[[:space:]]*//p" "$MANDATE" 2>/dev/null | head -1; }

rm -f "$MANDATE"
post 'git push -u origin feature'
check "push рабочей ветки открыл полосу" dev "$(field цель)"
check "полоса помнит ветку" feature "$(field ветка)"
check "полоса помнит репозиторий" example/example_backend "$(field репозиторий)"

rm -f "$MANDATE"
post 'git push origin main'
check "push в прод-ветвь открыл свою полосу" main "$(field цель)"

rm -f "$MANDATE"
post 'gh pr create --base main --title x -R example/example_backend' \
     'https://github.com/example/example_backend/pull/91'
check "PR в main открыл прод-полосу" main "$(field цель)"
check "номер PR запомнен" 91 "$(field pr)"

# Догадка при push рабочей ветки обязана ошибаться в узкую сторону: ветка по
# умолчанию у репозитория может быть прод-ветвью (замер 04.09.2026 в источнике), и
# полоса, взятая оттуда, открыла бы прод по push'у обычной ветки.
WSREPO="$TMP/wsrepo"
mkdir -p "$WSREPO"
(
  cd "$WSREPO" && git init -q -b feature . \
    && git config user.email t@e.test && git config user.name t \
    && git commit -q --allow-empty -m base \
    && git remote add origin https://github.com/example/example_backend.git \
    && git update-ref refs/remotes/origin/main "$(git rev-parse HEAD)" \
    && git symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
)
rm -f "$MANDATE"
printf '{"hook_event_name":"PostToolUse","tool_name":"Bash","cwd":%s,"tool_input":{"command":"git push -u origin feature"},"tool_response":{"stdout":""}}' \
  "$(printf '%s' "$WSREPO" | jq -Rs .)" | "$MANDATE_HOOK" >/dev/null 2>&1
check "прод-ветвь по умолчанию полосу не открывает" dev "$(field цель)"
check "PR в main под такой полосой спрашивает" ask \
  "$(cd "$WSREPO" && verdict "$GH_GUARD" 'gh pr create --base main --title x')"

# Разрешённый PR с явной базой сам называет полосу: догадка исправляется одним
# вопросом, а не остаётся неверной до конца выкладки.
post 'gh pr create --base main --title x' 'https://github.com/example/example_backend/pull/5'
check "разрешённый PR перевёл полосу" main "$(field цель)"

rm -f "$MANDATE"
printf '{"hook_event_name":"PostToolUse","tool_name":"Bash","cwd":%s,"tool_input":{"command":%s},"tool_response":{"stdout":""}}' \
  "$(printf '%s' "$GHREPO" | jq -Rs .)" \
  "$(printf '%s' "cd $OTHER && git push -u origin feature" | jq -Rs .)" \
  | "$MANDATE_HOOK" >/dev/null 2>&1
check "мандат достаётся тому репозиторию, куда ушёл push" example/example_frontend "$(field репозиторий)"

rm -f "$MANDATE"
post 'git push --force origin feature'
check "force-push полосы не открывает" '' "$(field цель)"

rm -f "$MANDATE"
post 'gh pr merge 42 -R example/example_backend'
check "мерж сам полосы не открывает" '' "$(field цель)"

rm -f "$MANDATE"
post 'git status'
check "посторонняя команда полосы не открывает" '' "$(field цель)"

# Номер PR приходит один раз — при создании; продление не должно его терять.
rm -f "$MANDATE"
post 'gh pr create --base dev --title x' 'https://github.com/example/example_backend/pull/91'
post 'git push -u origin feature'
check "продление сохранило номер PR" 91 "$(field pr)"

rm -f "$MANDATE"
CLAUDE_PROJECT_DIR="$BARE" post 'git push -u origin feature'
check "без DEPLOY_TARGETS мандат не выдаётся" '' "$(field цель)"

rm -f "$MANDATE"
fi

if section managed "Правка ведомого файла" "$MANAGED_GUARD"; then

# Метку кладёт agent-init; сторож отказывает в правке файла с ней и молчит на
# файле без неё (dgtls/baseline#159).
MF="$TMP/managed"
mkdir -p "$MF"
printf '#!/usr/bin/env bash\n# ведомый файл baseline: template/guards/x.sh; правка — в example/baseline, здесь затирается накатом\necho x\n' > "$MF/x.sh"
printf '<!-- ведомый файл baseline: template/rules/r.md; правка — в example/baseline, здесь затирается накатом -->\n# Правило\n' > "$MF/r.md"
printf '#!/usr/bin/env bash\necho своё\n' > "$MF/own.sh"
edit_verdict() { # <инструмент> <путь>
  local out
  out=$(printf '{"hook_event_name":"PreToolUse","tool_name":"%s","cwd":"%s","tool_input":{"file_path":%s,"old_string":"a","new_string":"b"}}' \
          "$1" "$PWD" "$(printf '%s' "$2" | jq -Rs .)" | "$MANAGED_GUARD" 2>/dev/null)
  [ -z "$out" ] && { echo allow; return; }
  printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecision // "allow"'
}
if [ "$GUARDS_TONGUE" = codex ]; then
  check "Edit ведомого файла" deny "$(edit_verdict Edit "$MF/x.sh")"
  check "Write ведомого Markdown" deny "$(edit_verdict Write "$MF/r.md")"
  check "Edit своего файла" allow "$(edit_verdict Edit "$MF/own.sh")"
  check "Write нового файла" allow "$(edit_verdict Write "$MF/new.sh")"
  check "Edit по относительному пути" deny "$(cd "$MF" && edit_verdict Edit x.sh)"
fi
check "sed -i ведомого" deny "$(verdict "$MANAGED_GUARD" "sed -i 's/x/y/' $MF/x.sh")"
check "перенаправление в ведомый" deny "$(verdict "$MANAGED_GUARD" "echo y > $MF/x.sh")"
check "tee в ведомый" deny "$(verdict "$MANAGED_GUARD" "echo y | tee -a $MF/r.md")"
check "sed -i своего" allow "$(verdict "$MANAGED_GUARD" "sed -i 's/x/y/' $MF/own.sh")"
check "чтение ведомого" allow "$(verdict "$MANAGED_GUARD" "cat $MF/x.sh; grep -n x $MF/x.sh")"
check "sed без -i" allow "$(verdict "$MANAGED_GUARD" "sed -n 1p $MF/x.sh")"
check "отказ называет путь в шаблоне" yes \
  "$(reason "$MANAGED_GUARD" "sed -i 's/x/y/' $MF/x.sh" | grep -q 'template/guards/x.sh' && echo yes || echo no)"
fi

if section format "Сторож форматирования" "$FMT_GUARD"; then

check "не PR — не трогается" allow "$(verdict "$FMT_GUARD" 'ls -la')"

# Репозиторий без объявления проверки в CI: сторож мягкий и пропускает.
mkdir -p "$TMP/norepo" && (cd "$TMP/norepo" && git init -q .)
check "репозиторий без CI-проверки" allow "$(cd "$TMP/norepo" && verdict "$FMT_GUARD" 'gh pr create --repo x')"

# Проверка формата выключена в CI — сторож молчит.
mkdir -p "$TMP/nofmt/.github/workflows" && (cd "$TMP/nofmt" && git init -q .)
printf 'jobs:\n  x:\n    with:\n      format: false\n      working_directory: .\n' \
  > "$TMP/nofmt/.github/workflows/static-analysis.yml"
check "формат в CI выключен" allow "$(cd "$TMP/nofmt" && verdict "$FMT_GUARD" 'gh pr create --repo x')"

# Формат включён: кривой код обязан получить «нет», ровный — пройти.
mkdir -p "$TMP/broken/.github/workflows" && (cd "$TMP/broken" && git init -q .)
printf 'jobs:\n  x:\n    with:\n      format: true\n      working_directory: .\n      ruff_version: "0.16.0"\n' \
  > "$TMP/broken/.github/workflows/static-analysis.yml"
if command -v uvx >/dev/null 2>&1; then
  printf 'def x(  a,b ):\n    return   a+b\n' > "$TMP/broken/bad.py"
  check "кривой формат" deny "$(cd "$TMP/broken" && verdict "$FMT_GUARD" 'gh pr create --repo x')"
  printf 'def x(a, b):\n    return a + b\n' > "$TMP/broken/bad.py"
  check "ровный формат" allow "$(cd "$TMP/broken" && verdict "$FMT_GUARD" 'gh pr create --repo x')"
else
  echo "  — uvx нет, два случая пропущены"
fi
fi

if section worktree "Место рабочего дерева" "$WT_GUARD"; then

check "не про дерево — не трогается" allow "$(verdict "$WT_GUARD" 'git status')"

# Вне репозитория сторож молчит: корня нет, считать конвенцию не от чего.
mkdir -p "$TMP/nogit"
check "вне репозитория" allow "$(cd "$TMP/nogit" && verdict "$WT_GUARD" 'git worktree add /tmp/somewhere')"

mkdir -p "$TMP/wt" && (cd "$TMP/wt" && git init -q .)
check "мимо конвенции" deny "$(cd "$TMP/wt" && verdict "$WT_GUARD" 'git worktree add /tmp/somewhere')"
check "мимо конвенции, относительный путь" deny \
  "$(cd "$TMP/wt" && verdict "$WT_GUARD" 'git worktree add ../elsewhere')"
check "по конвенции" allow \
  "$(cd "$TMP/wt" && verdict "$WT_GUARD" 'git worktree add .claude/worktrees/ws-1')"
# `-b` съедает своё значение: без этого именем ветки считался бы путь, и дерево
# по конвенции получало бы отказ из-за имени ветки рядом с ним.
check "по конвенции с новой веткой" allow \
  "$(cd "$TMP/wt" && verdict "$WT_GUARD" 'git worktree add -b ws-1/work .claude/worktrees/ws-1 origin/dev')"
check "мимо конвенции с новой веткой" deny \
  "$(cd "$TMP/wt" && verdict "$WT_GUARD" 'git worktree add -b ws-1/work /tmp/ws-1')"
fi

echo
# Счётчик решений: вызов и отказ гейта ложатся строками, guards-stats считает
# долю (ws#764). Гейт и отказ — сторож дерева мимо конвенции.
if [ -n "${WT_GUARD:-}" ] && [ -f "$WT_GUARD" ]; then
  T1="$TMP/tally-$GUARDS_TONGUE.tsv"
  (cd "$TMP/wt" && GUARDS_TALLY_FILE="$T1" verdict "$WT_GUARD" 'git worktree add /tmp/somewhere' >/dev/null)
  (cd "$TMP/wt" && GUARDS_TALLY_FILE="$T1" verdict "$WT_GUARD" 'git status' >/dev/null)
  wt=$(basename "$WT_GUARD" .sh)
  check "счётчик: два вызова" 2 "$(awk -F'\t' -v g="$wt" '$2==g && $3=="seen"' "$T1" | wc -l | tr -d ' ')"
  check "счётчик: один отказ" 1 "$(awk -F'\t' -v g="$wt" '$2==g && $3=="deny"' "$T1" | wc -l | tr -d ' ')"
  check "guards-stats: доля 50%" yes \
    "$("$(dirname "${BASH_SOURCE[0]}")/guards-stats" --file "$T1" | grep -qE "^$wt +2 +1 +0 +50\.0%" && echo yes || echo no)"
fi

if [ "$fail" -eq 0 ]; then
  echo "Договор $GUARDS_TONGUE: сошлось $pass проверок."
else
  echo "Договор $GUARDS_TONGUE: провалено $fail из $((pass + fail))." >&2
fi

# Второй заход — тем же набором, но на языке Cursor. Гейт, отвечающий только
# одному харнессу, у второго пропускает всё молча: у Cursor неразобранный ответ
# читается как «разрешено», и сторож выглядит стоящим.
if [ "$GUARDS_TONGUE" = codex ]; then
  echo
  GUARDS_TONGUE=cursor "$0" || fail=$((fail + 1))
fi

[ "$fail" -eq 0 ] && exit 0
exit 1
