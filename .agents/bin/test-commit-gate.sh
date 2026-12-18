#!/usr/bin/env bash
# ведомый файл baseline: template/bin/test-commit-gate.sh; правка — в dgtls/baseline, здесь затирается накатом
# Самопроверка гейта «коммит ссылается на задачу».
#
#   .agents/bin/test-commit-gate.sh
#
# Работает в одноразовом репозитории во временном каталоге, в сеть не ходит,
# ничего в рабочем пространстве не трогает. Проверяет три вещи:
#
#   1. хуки: на чём обязаны упасть и что обязаны пропустить;
#   2. проверку диапазона .agents/bin/check-commit-tickets.sh — то же самое;
#   3. что копия правила в workflow дословно совпадает с самим правилом.
#
# У каждой проверки есть контрольный случай, на котором она обязана сказать
# «нет»: проверка, которая ни на каком входе не падает, — не проверка.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
HOOKS="$HERE/../githooks"
CHECK="$HERE/check-commit-tickets.sh"
# Прибор живёт и в шаблоне, и в накатанном проекте: в первом workflow лежит
# рядом в template/github/workflows, во втором — в .github/workflows проекта.
if [ -n "${WORKFLOW:-}" ]; then :
elif [ -f "$ROOT/.github/workflows/commit-ticket-gate.yml" ]; then
  WORKFLOW="$ROOT/.github/workflows/commit-ticket-gate.yml"
else
  WORKFLOW="$HERE/../github/workflows/commit-ticket-gate.yml"
fi
CHAIN_MARK="agentkit-hook-chain"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/commit-gate-test.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

# Тест сам запускается из-под агента, а хуки на это смотрят. Признаки снимаются,
# чтобы проверки тикета шли в условиях человека; пометка агента проверяется
# отдельно, с явно выставленным окружением (блок 5).
unset CLAUDECODE AI_AGENT CODEX_SANDBOX CODEX_CI CODEX_THREAD_ID \
      CURSOR_TRACE_ID CURSOR_VERSION CURSOR_PROJECT_DIR \
      ANTIGRAVITY_AGENT AGY_ENABLE_HUB QWEN_CODE \
      DGTLU_MANUAL_COMMIT AGENT_MANUAL_COMMIT

pass=0; fail=0
ok()   { pass=$((pass+1)); printf '  ok   %s\n' "$1"; }
bad()  { fail=$((fail+1)); printf '  ПАДЕНИЕ %s\n' "$1"; [ -n "${2:-}" ] && printf '       %s\n' "$2"; }

# --- 1. хуки -----------------------------------------------------------------

repo="$TMP/repo"
git init -q "$repo"
# origin нужен git-ticket: он разворачивает голый номер в полную ссылку по нему.
git -C "$repo" remote add origin https://github.com/org/repo.git
git -C "$repo" config user.email t@example.com
git -C "$repo" config user.name Тест
git -C "$repo" config commit.gpgsign false
# Форма ссылки у шаблона переключаемая; блок проверяет межрепозиторную —
# ту, где голый номер разрешается не в ту задачу. Голая форма проверяется
# в блоке 2.
git -C "$repo" config agent.ticketStyle qualified
# Настроенный трейлер: коммиты, сделанные через хуки, помечаются сами. Гейт
# диапазона теперь требует Co-Authored-By, и без этой настройки падали бы все
# его контрольные случаи, где коммит сделан не через --no-verify.
git -C "$repo" config agent.trailer 'Тест Агент <agent@example.com>'
for h in commit-msg prepare-commit-msg git-ticket; do
  install -m 0755 "$HOOKS/$h" "$repo/.git/hooks/$h"
done
git -C "$repo" config alias.ticket '!"$(git rev-parse --git-common-dir)"/hooks/git-ticket'

touch_commit() { # <сообщение> → код возврата git commit
  local msg="$1" name="f$RANDOM$RANDOM"
  : > "$repo/$name"
  git -C "$repo" add -A
  git -C "$repo" commit -q -m "$msg" >"$TMP/out" 2>&1
}

echo "хуки:"

if touch_commit "Первый коммит без номера"; then
  bad "коммит без номера обязан быть отклонён (контрольный случай)"
else
  grep -q "нет межрепозиторной ссылки" "$TMP/out" && ok "коммит без номера отклонён, с подсказкой" \
    || bad "коммит отклонён, но без внятного сообщения" "$(head -3 "$TMP/out")"
fi

if touch_commit "Заголовок работы (org/repo#123)"; then
  ok "коммит с номером проходит"
else
  bad "коммит с номером обязан пройти" "$(head -5 "$TMP/out")"
fi

git -C "$repo" ticket 279 >/dev/null
if touch_commit "Заголовок без номера, номер задан заранее"; then
  subject="$(git -C "$repo" log -1 --format=%s)"
  [ "$subject" = "Заголовок без номера, номер задан заранее (org/repo#279)" ] \
    && ok "git ticket 279 развернулся в полную ссылку сам: $subject" \
    || bad "номер подставлен не так" "$subject"
else
  bad "с заданным git ticket коммит обязан пройти" "$(head -5 "$TMP/out")"
fi

if git -C "$repo" ticket | grep -q '#279'; then ok "git ticket показывает текущий номер"; else bad "git ticket без аргумента молчит"; fi
git -C "$repo" ticket --clear >/dev/null
[ -f "$repo/.git/ticket" ] && bad "git ticket --clear не убрал номер" || ok "git ticket --clear убирает номер"

if touch_commit "fixup! Заголовок работы (org/repo#123)"; then
  subject="$(git -C "$repo" log -1 --format=%s)"
  [ "$subject" = "fixup! Заголовок работы (org/repo#123)" ] \
    && ok "fixup! проходит и заголовок не испорчен" \
    || bad "заголовок fixup! изменён — git commit --fixup перестанет находить исходный коммит" "$subject"
else
  bad "fixup! обязан проходить" "$(head -5 "$TMP/out")"
fi

git -C "$repo" ticket 279 >/dev/null
if touch_commit "fixup! Заголовок работы (org/repo#123)"; then
  [ "$(git -C "$repo" log -1 --format=%s)" = "fixup! Заголовок работы (org/repo#123)" ] \
    && ok "при заданном git ticket заголовок fixup! тоже не тронут" \
    || bad "номер дописан к fixup!" "$(git -C "$repo" log -1 --format=%s)"
else
  bad "fixup! при заданном git ticket обязан проходить"
fi
git -C "$repo" ticket --clear >/dev/null

# Задача — у дерева, а не у клона: у связанных рабочих деревьев своя. Замер
# 10.12.2026 в проекте-источнике: общий файл .git/ticket переписала параллельная
# сессия (#1453 поверх #1406), и мерж ушёл с чужой ссылкой. На старом устройстве (файл
# один на клон, пишет последний) оба коммита ниже получили бы номер дерева —
# этот блок на нём красный.
echo "изоляция задач рабочих деревьев:"

wtree="$TMP/wtree"
git -C "$repo" worktree add -q "$wtree" -b wtree-test 2>"$TMP/out" \
  || bad "worktree add обязан работать" "$(head -3 "$TMP/out")"
git -C "$repo" ticket 100 >/dev/null
git -C "$wtree" ticket 200 >/dev/null

if git -C "$repo" ticket | grep -q '#100'; then
  ok "запись в дереве не переписала задачу главного"
else
  bad "задача главного переписана из дерева (контрольный случай)" "$(git -C "$repo" ticket 2>&1 | head -1)"
fi
if git -C "$wtree" ticket | grep -q '#200'; then
  ok "дерево читает свою задачу"
else
  bad "дерево не видит свою задачу" "$(git -C "$wtree" ticket 2>&1 | head -1)"
fi

: > "$repo/main-file"; git -C "$repo" add -A
if git -C "$repo" commit -q -m "Работа в главном" >"$TMP/out" 2>&1; then
  subject="$(git -C "$repo" log -1 --format=%s)"
  [ "$subject" = "Работа в главном (org/repo#100)" ] \
    && ok "коммит главного несёт задачу главного: $subject" \
    || bad "коммит главного несёт чужую задачу (контрольный случай)" "$subject"
else
  bad "коммит главного обязан пройти" "$(head -5 "$TMP/out")"
fi

: > "$wtree/wt-file"; git -C "$wtree" add -A
if git -C "$wtree" commit -q -m "Работа в дереве" >"$TMP/out" 2>&1; then
  subject="$(git -C "$wtree" log -1 --format=%s)"
  [ "$subject" = "Работа в дереве (org/repo#200)" ] \
    && ok "коммит дерева несёт задачу дерева: $subject" \
    || bad "коммит дерева несёт чужую задачу (контрольный случай)" "$subject"
else
  bad "коммит дерева обязан пройти" "$(head -5 "$TMP/out")"
fi

# Дерево без своей задачи не наследует чужую молча: отказ — правильный выход,
# подсказка в нём говорит задать номер. На старом устройстве коммит молча
# получал бы задачу соседнего дерева — тот самый случай из замера.
wtree2="$TMP/wtree2"
git -C "$repo" worktree add -q "$wtree2" -b wtree-test-2 2>"$TMP/out" \
  || bad "второй worktree add обязан работать" "$(head -3 "$TMP/out")"
: > "$wtree2/wt2-file"; git -C "$wtree2" add -A
if git -C "$wtree2" commit -q -m "Работа без заданной задачи" >"$TMP/out" 2>&1; then
  bad "коммит в дереве без задачи обязан быть отклонён, а не нести чужую (контрольный случай)"
else
  grep -q "git ticket" "$TMP/out" && ok "дерево без своей задачи отказано, с подсказкой" \
    || bad "отклонено, но без подсказки" "$(head -3 "$TMP/out")"
fi

git -C "$repo" worktree remove --force "$wtree" 2>/dev/null || true
git -C "$repo" worktree remove --force "$wtree2" 2>/dev/null || true
git -C "$repo" ticket --clear >/dev/null

# Слово-закрыватель: отбивается только там, где проект объявил порядок
# закрытия. Без объявления — обычный коммит, иначе хук отбивал бы норму
# проектов, где задачу закрывает мерж.
if touch_commit "Работа. Closes org/repo#123"; then
  ok "без объявленного порядка closes проходит"
else
  bad "без PR_CLOSING_NOTE closes обязан проходить" "$(head -5 "$TMP/out")"
fi
mkdir -p "$repo/.agents/modules/acceptance"
printf "PR_CLOSING_NOTE=''\n" > "$repo/.agents/guards.conf"
printf "PR_CLOSING_NOTE='Задачу закрывает доказательство.'\n" > "$repo/.agents/modules/acceptance/guards.conf"
if touch_commit "Работа по задаче. Fixes org/repo#123"; then
  bad "closes при объявленном модулем порядке обязан быть отклонён (контрольный случай)"
else
  grep -q "Задачу закрывает доказательство" "$TMP/out" && ok "closes отклонён, отказ — текстом модуля" \
    || bad "отклонено, но не словом-закрывателем" "$(head -5 "$TMP/out")"
fi
if touch_commit "Fix delegated audit (org/repo#210)"; then
  ok "Fix, отделённый от ссылки, — не слово-закрыватель"
else
  bad "обычный заголовок со словом Fix обязан проходить" "$(head -5 "$TMP/out")"
fi
rm -rf "$repo/.agents"
touch_commit "Снять подставной порядок закрытия (org/repo#123)" || bad "не снялся подставной порядок" "$(head -3 "$TMP/out")"

git -C "$repo" checkout -q -b side
: > "$repo/side-file"; git -C "$repo" add -A
git -C "$repo" commit -q -m "Работа в ветке (org/repo#321)"
git -C "$repo" checkout -q -
if git -C "$repo" merge --no-ff -q side -m "Merge branch 'side'" >"$TMP/out" 2>&1; then
  ok "мерж проходит без номера задачи"
else
  bad "мерж обязан проходить" "$(head -5 "$TMP/out")"
fi

: > "$repo/bypass"; git -C "$repo" add -A
if git -C "$repo" commit -q --no-verify -m "Без номера, в обход" >"$TMP/out" 2>&1; then
  ok "--no-verify обходит хук (за это и отвечает CI)"
else
  bad "--no-verify обязан обходить хук"
fi

# Настройка проекта из дерева: .agents/git.conf действует, пока клон не задал своё.
rc="$TMP/repoconf"
git init -q "$rc"
git -C "$rc" remote add origin https://github.com/org/repo.git
git -C "$rc" config user.email t@example.com
git -C "$rc" config user.name Тест
git -C "$rc" config commit.gpgsign false
for h in commit-msg prepare-commit-msg; do install -m 0755 "$HOOKS/$h" "$rc/.git/hooks/$h"; done
mkdir -p "$rc/.agents"
printf '[agent]\n\tticketStyle = qualified\n\tticketOrg = org\n' > "$rc/.agents/git.conf"
rc_commit() { : > "$rc/f$RANDOM$RANDOM"; git -C "$rc" add -A; git -C "$rc" commit -q -m "$1" >"$TMP/out" 2>&1; }
if rc_commit "Работа (#5)"; then
  bad "голый номер при ticketStyle=qualified из .agents/git.conf обязан быть отклонён"
else
  ok "настройка из .agents/git.conf действует без git config клона"
fi
git -C "$rc" config agent.ticketStyle bare
if rc_commit "Работа (#5)"; then ok "git config клона перекрывает .agents/git.conf"
else bad "настройка клона обязана перекрыть файл репозитория" "$(head -3 "$TMP/out")"; fi

# Подпись агента сверяется по адресу: сменилась модель — вторая строка не нужна.
git -C "$rc" config agent.trailer 'Claude Новая <noreply@anthropic.com>'
: > "$rc/f$RANDOM"; git -C "$rc" add -A
if CLAUDECODE=1 git -C "$rc" commit -q -m "$(printf 'Работа (#6)\n\nCo-Authored-By: Claude Старая <noreply@anthropic.com>')" >"$TMP/out" 2>&1; then
  n=$(git -C "$rc" log -1 --format=%B | grep -ci '^Co-Authored-By:.*<noreply@anthropic.com>')
  [ "$n" = 1 ] && ok "подпись того же адреса не дублируется" || bad "подписей с тем же адресом: $n"
else
  bad "коммит с подписью обязан пройти" "$(head -3 "$TMP/out")"
fi

# Готовый Co-Authored-By другой модели: вторая строка дописывается в тот же
# блок трейлеров, без пустой строки между ними. Иначе git interpret-trailers
# видит только последнюю строку, и первый соавтор пропадает (19.11.2026).
: > "$rc/f$RANDOM"; git -C "$rc" add -A
if CLAUDECODE=1 git -C "$rc" commit -q \
     -m "$(printf 'Работа (#7)\n\nCo-Authored-By: Model A <a@example.com>')" >"$TMP/out" 2>&1; then
  n=$(git -C "$rc" log -1 --format=%B | git -C "$rc" interpret-trailers --parse | grep -ci '^Co-Authored-By:')
  [ "$n" = 2 ] && ok "Co-Authored-By другой модели дописан в тот же блок" \
    || bad "git interpret-trailers видит $n Co-Authored-By из 2 — блок разорван" "$(git -C "$rc" log -1 --format=%B)"
else
  bad "коммит с готовым Co-Authored-By обязан пройти" "$(head -3 "$TMP/out")"
fi

# --- 2. проверка диапазона ---------------------------------------------------

echo "проверка диапазона:"

git -C "$repo" branch -q base-ok HEAD~1 2>/dev/null || true
base="$(git -C "$repo" rev-parse HEAD~1)"

out="$(cd "$repo" && "$CHECK" "$base" HEAD 2>&1)"; code=$?
if [ "$code" -eq 1 ]; then
  echo "$out" | grep -q "Без номера, в обход" \
    && ok "коммит, пролезший мимо хука, найден в диапазоне (контрольный случай)" \
    || bad "код 1, но виноватый коммит не назван" "$(echo "$out" | head -3)"
else
  bad "проверка обязана упасть на коммите без номера, код был $code"
fi

echo "$out" | grep -q "git rebase" && ok "в сообщении есть готовая строка для вставки" \
  || bad "в сообщении нет готовой строки для вставки"

git -C "$repo" reset -q --hard HEAD~1   # убрать протащенный коммит
out="$(cd "$repo" && "$CHECK" "$base" HEAD 2>&1)"; code=$?
[ "$code" -eq 0 ] && ok "диапазон из мержа и коммита с номером проходит" \
  || bad "чистый диапазон обязан проходить, код $code" "$(echo "$out" | head -5)"

# База ушла вперёд своим коммитом без номера — он не наш и в счёт не идёт.
git -C "$repo" checkout -q -b feature
: > "$repo/feature-file"; git -C "$repo" add -A
git -C "$repo" commit -q -m "Работа по задаче (org/repo#777)"
git -C "$repo" checkout -q -
: > "$repo/base-file"; git -C "$repo" add -A
git -C "$repo" commit -q --no-verify -m "Чужой коммит в базе без номера"
base_moved="$(git -C "$repo" rev-parse HEAD)"
out="$(cd "$repo" && "$CHECK" "$base_moved" feature 2>&1)"; code=$?
[ "$code" -eq 0 ] && ok "коммиты ушедшей вперёд базы не засчитываются ветке" \
  || bad "чужой коммит базы засчитан ветке, код $code" "$(echo "$out" | head -5)"

# Обновление зависимостей от dependabot задачи не называет. Пропуск — по
# адресу автора: тот же заголовок от человека обязан падать.
git -C "$repo" checkout -q -b bump "$base_moved"
bump_base="$(git -C "$repo" rev-parse HEAD)"
: > "$repo/bump-file"; git -C "$repo" add -A
git -C "$repo" -c user.name='dependabot[bot]' \
  -c user.email='49699333+dependabot[bot]@users.noreply.github.com' \
  commit -q --no-verify -m "Bump the actions group with 3 updates"
out="$(cd "$repo" && "$CHECK" "$bump_base" HEAD 2>&1)"; code=$?
[ "$code" -eq 0 ] && ok "коммит dependabot без номера проходит" \
  || bad "коммит dependabot обязан проходить, код $code" "$(echo "$out" | head -5)"
git -C "$repo" commit -q --amend --no-edit --reset-author --no-verify
out="$(cd "$repo" && "$CHECK" "$bump_base" HEAD 2>&1)"; code=$?
[ "$code" -eq 1 ] && ok "тот же заголовок от человека отбит (контрольный случай)" \
  || bad "коммит человека без номера обязан падать, код $code"
git -C "$repo" checkout -q -

out="$(cd "$repo" && "$CHECK" 2>&1)"; code=$?
[ "$code" -eq 2 ] && ok "вызов без диапазона — код 2" || bad "вызов без диапазона обязан давать код 2, был $code"

# Та самая строка, которую проверка предлагает вставить. Если она не чинит
# ветку — подсказка врёт, и гейт умрёт за неделю.
echo "починка одной строкой:"
git -C "$repo" checkout -q -b broken
for n in 1 2; do
  : > "$repo/broken-$n"; git -C "$repo" add -A
  git -C "$repo" commit -q --no-verify -m "Работа без номера, часть $n"
done
broken_base="$(git -C "$repo" rev-parse broken~2)"
(cd "$repo" && "$CHECK" "$broken_base" HEAD >/dev/null 2>&1) && bad "ветка без номеров обязана падать до починки"
(
  cd "$repo" || exit 1
  git ticket 555 >/dev/null
  git rebase "$broken_base" --exec 'git commit --amend --no-edit' >"$TMP/rebase" 2>&1
) || bad "rebase --exec упал" "$(tail -5 "$TMP/rebase")"
out="$(cd "$repo" && "$CHECK" "$broken_base" HEAD 2>&1)"; code=$?
if [ "$code" -eq 0 ]; then
  ok "git ticket 555 && git rebase --exec проставил номера: $(git -C "$repo" log -1 --format=%s)"
else
  bad "предложенная строка ветку не починила" "$(echo "$out" | head -5)"
fi
git -C "$repo" ticket --clear >/dev/null

# Пометка агента в диапазоне — отдельный клон: коммит через --no-verify её не
# получил, гейт обязан отбить именно это, а не только ссылку на задачу. Строка
# починки — та же, что в отказе.
echo "пометка Co-Authored-By в диапазоне:"
tr="$TMP/trailer"
git init -q "$tr"
git -C "$tr" config user.email t@example.com
git -C "$tr" config user.name Тест
git -C "$tr" config commit.gpgsign false
for h in commit-msg prepare-commit-msg; do
  install -m 0755 "$HOOKS/$h" "$tr/.git/hooks/$h"
done
git -C "$tr" commit -q --allow-empty -m "База (#1)"
trbase="$(git -C "$tr" rev-parse HEAD)"
printf x > "$tr/work"; git -C "$tr" add -A
git -C "$tr" commit -q --no-verify -m "Работа без пометки (#2)"
out="$(cd "$tr" && "$CHECK" "$trbase" HEAD 2>&1)"; code=$?
if [ "$code" -eq 1 ] && echo "$out" | grep -q "Co-Authored-By" \
   && echo "$out" | grep -q "Работа без пометки"; then
  ok "коммит со ссылкой, но без Co-Authored-By, отбит и назван (контрольный случай)"
else
  bad "коммит без Co-Authored-By обязан падать с его именем, код $code" "$(echo "$out" | head -5)"
fi

git -C "$tr" config agent.trailer 'Тест Агент <agent@example.com>'
git -C "$tr" rebase "$trbase" --exec 'git commit --amend --no-edit' >"$TMP/out" 2>&1 \
  || bad "rebase --exec из отказа упал" "$(tail -3 "$TMP/out")"
out="$(cd "$tr" && "$CHECK" "$trbase" HEAD 2>&1)"; code=$?
[ "$code" -eq 0 ] && ok "agent.trailer и rebase --exec --amend починили диапазон" \
  || bad "предложенная починка пометки не сработала, код $code" "$(echo "$out" | head -5)"

# Исключения без Co-Authored-By — отдельный клон без agent.trailer: --no-verify
# не отменяет prepare-commit-msg, и в настроенном клоне она бы сама всё пометила.
ex="$TMP/exempt"
git init -q "$ex"
git -C "$ex" config user.email t@example.com
git -C "$ex" config user.name Тест
git -C "$ex" config commit.gpgsign false
for h in commit-msg prepare-commit-msg; do
  install -m 0755 "$HOOKS/$h" "$ex/.git/hooks/$h"
done
git -C "$ex" commit -q --allow-empty -m "База (#1)"
exbase="$(git -C "$ex" rev-parse HEAD)"
# Ссылку на задачу исключения несут — падать им не на чем.
git -C "$ex" commit -q --allow-empty --no-verify -m 'Revert "Работа (#3)"'
git -C "$ex" commit -q --allow-empty --no-verify -m "Сводка (#4): снимок трекера org/repo"
git -C "$ex" commit -q --allow-empty --no-verify -m "Сводка (#5): чужой снимок трекера org/repo"
git -C "$ex" commit -q --allow-empty --no-verify -m "Ручная правка (#6)" \
  -m "Agent-Env: route=manual"
git -C "$ex" commit -q --allow-empty --no-verify -m "Ручная правка (#7)" \
  -m "Agent-Env: harness=manual"
out="$(cd "$ex" && "$CHECK" "$exbase" HEAD 2>&1)"; code=$?
[ "$code" -eq 0 ] && ok "откат, снимок трекера и Agent-Env: *manual проходят без пометки" \
  || bad "исключения обязаны проходить без пометки, код $code" "$(echo "$out" | head -5)"

# Слово-закрыватель в диапазоне и в описании PR — отдельный клон: здесь в
# рабочем дереве лежит объявленный порядок закрытия, и соседним случаям он
# мешал бы.
echo "слово-закрыватель в диапазоне:"
cl="$TMP/closing"
git init -q "$cl"
git -C "$cl" config user.email t@example.com
git -C "$cl" config user.name Тест
git -C "$cl" config commit.gpgsign false
git -C "$cl" commit -q --allow-empty -m "База (#1)"
clbase="$(git -C "$cl" rev-parse HEAD)"
git -C "$cl" commit -q --allow-empty \
  -m "Работа. Closes #5" \
  -m "Co-Authored-By: Тест Агент <agent@example.com>"
out="$(cd "$cl" && "$CHECK" "$clbase" HEAD 2>&1)"; code=$?
[ "$code" -eq 0 ] && ok "без объявленного порядка closes в диапазоне проходит" \
  || bad "без PR_CLOSING_NOTE диапазон обязан проходить, код $code" "$(echo "$out" | head -5)"
mkdir -p "$cl/.agents"
printf "PR_CLOSING_NOTE='Порядок проекта.'\n" > "$cl/.agents/guards.conf"
out="$(cd "$cl" && "$CHECK" "$clbase" HEAD 2>&1)"; code=$?
if [ "$code" -eq 1 ] && echo "$out" | grep -q "Работа. Closes #5" && echo "$out" | grep -q "Порядок проекта"; then
  ok "closes в коммите диапазона отклонён и назван (контрольный случай)"
else
  bad "closes в диапазоне обязан падать с именем коммита, код $code" "$(echo "$out" | head -5)"
fi
git -C "$cl" reset -q --hard HEAD~1
git -C "$cl" commit -q --allow-empty \
  -m "Работа (#5)" \
  -m "Co-Authored-By: Тест Агент <agent@example.com>"
out="$(cd "$cl" && PR_BODY="Описание. Resolves #5" "$CHECK" "$clbase" HEAD 2>&1)"; code=$?
[ "$code" -eq 1 ] && echo "$out" | grep -q "описание PR" \
  && ok "closes в описании PR отклонён (контрольный случай)" \
  || bad "closes в описании PR обязан падать, код $code" "$(echo "$out" | head -5)"
out="$(cd "$cl" && PR_BODY="Работа по #5

Тест несёт org/app#5" "$CHECK" "$clbase" HEAD 2>&1)"; code=$?
[ "$code" -eq 0 ] && ok "описание со ссылками без закрывающего слова проходит" \
  || bad "ссылка без закрывающего слова обязана проходить, код $code" "$(echo "$out" | head -5)"

echo "один регэксп слова-закрывателя:"
block() { # <файл> → блок closing-words без общего отступа
  awk '/# >>> closing-words >>>/{on=1;next} /# <<< closing-words <<</{on=0} on' "$1" \
  | python3 -c 'import sys,textwrap; sys.stdout.write(textwrap.dedent(sys.stdin.read()))'
}
GUARD="$HERE/../guards/github-write-guard.sh"
block "$CHECK" > "$TMP/cw"
if [ -s "$TMP/cw" ] && diff -u "$TMP/cw" <(block "$HOOKS/commit-msg") > "$TMP/diff"; then
  ok "блок closing-words в хуке дословно совпадает с проверкой диапазона"
else
  bad "блоки closing-words разошлись" "$(head -20 "$TMP/diff")"
fi
if [ -f "$GUARD" ]; then
  [ "$(grep -m1 '^CLOSING_RE=' "$GUARD")" = "$(grep -m1 '^CLOSING_RE=' "$TMP/cw")" ] \
    && ok "у сторожа агента тот же регэксп" \
    || bad "регэксп сторожа разошёлся с хуком и гейтом" "$(grep -m1 '^CLOSING_RE=' "$GUARD")"
else
  printf '  пропуск  сторож агента не рядом: %s\n' "$GUARD"
fi

# --- 2б. межрепозиторная форма ссылки ----------------------------------------
#
# В рабочем пространстве голый #8 разрешается в задачу самого рабочего
# пространства, а работа тут про чужие репозитории. Контрольный случай именно
# на это: коммит с голым номером обязан упасть, с полной ссылкой — пройти.

echo "межрепозиторная форма (QUALIFIED=1):"

git -C "$repo" checkout -q -b qualified
qbase="$(git -C "$repo" rev-parse HEAD)"
: > "$repo/q-bare"; git -C "$repo" add -A
# --no-verify: голый номер отбивает и локальный хук, а здесь проверяется гейт
# на стороне GitHub — коммит должен доехать до него. Пометка агента дописана
# сама: проверяется форма ссылки, а не она.
git -C "$repo" commit -q --no-verify \
  -m "Работа с голым номером (#8)" \
  -m "Co-Authored-By: Тест Агент <agent@example.com>"

out="$(cd "$repo" && QUALIFIED=1 "$CHECK" "$qbase" HEAD 2>&1)"; code=$?
if [ "$code" -eq 1 ]; then
  echo "$out" | grep -q "межрепозиторной ссылки" \
    && ok "голый #8 отклонён, сказано чем именно плох (контрольный случай)" \
    || bad "код 1, но причина не названа" "$(echo "$out" | head -3)"
else
  bad "голый #8 обязан падать при QUALIFIED=1, код был $code"
fi

out="$(cd "$repo" && "$CHECK" "$qbase" HEAD 2>&1)"; code=$?
[ "$code" -eq 0 ] && ok "тот же коммит без QUALIFIED проходит — режим не протёк в остальные репозитории" \
  || bad "обычный режим обязан принимать голый номер, код $code"

: > "$repo/q-full"; git -C "$repo" add -A
git -C "$repo" commit -q -m "Работа со ссылкой (org/repo#8)"
git -C "$repo" reset -q --hard HEAD~2 2>/dev/null || true
git -C "$repo" checkout -q -b qualified-ok "$qbase" 2>/dev/null
: > "$repo/q-full2"; git -C "$repo" add -A
git -C "$repo" commit -q -m "Работа со ссылкой (org/repo#8)"
out="$(cd "$repo" && QUALIFIED=1 "$CHECK" "$qbase" HEAD 2>&1)"; code=$?
[ "$code" -eq 0 ] && ok "полная ссылка org/repo#8 проходит" \
  || bad "полная ссылка обязана проходить, код $code" "$(echo "$out" | head -5)"

# Хук требует ту же форму, что и гейт CI, и не смотрит на origin: выбор по имени
# remote исчез вместе с четырьмя репозиториями (org/repo#157). Отдельный клон —
# чтобы отказ проверялся там, где нет заранее заданного git ticket.
wsrepo="$TMP/ws"
git init -q "$wsrepo"
git -C "$wsrepo" config user.email t@example.com
git -C "$wsrepo" config user.name Тест
git -C "$wsrepo" config commit.gpgsign false
git -C "$wsrepo" remote add origin https://github.com/org/repo.git
# Здесь проверяется межрепозиторная форма — та, ради которой профиль workspace.
git -C "$wsrepo" config agent.ticketStyle qualified
for h in commit-msg prepare-commit-msg git-ticket; do
  install -m 0755 "$HOOKS/$h" "$wsrepo/.git/hooks/$h"
done
git -C "$wsrepo" config alias.ticket '!"$(git rev-parse --git-common-dir)"/hooks/git-ticket'

ws_commit() { local name="f$RANDOM$RANDOM"; : > "$wsrepo/$name"; git -C "$wsrepo" add -A
              git -C "$wsrepo" commit -q -m "$1" >"$TMP/out" 2>&1; }

if ws_commit "Работа с голым номером (#8)"; then
  bad "голый #8 обязан быть отклонён (контрольный случай)"
else
  grep -q "межрепозиторной ссылки" "$TMP/out" && ok "хук отклонил голый #8" \
    || bad "хук отклонил, но не сказал почему" "$(head -3 "$TMP/out")"
fi

if ws_commit "Работа со ссылкой (org/repo#8)"; then
  ok "хук пропустил полную ссылку"
else
  bad "полная ссылка обязана проходить через хук" "$(head -5 "$TMP/out")"
fi

git -C "$wsrepo" ticket 'org/repo#8' >/dev/null
if ws_commit "Заголовок без ссылки, ссылка задана заранее"; then
  subject="$(git -C "$wsrepo" log -1 --format=%s)"
  [ "$subject" = "Заголовок без ссылки, ссылка задана заранее (org/repo#8)" ] \
    && ok "git ticket подставил ссылку целиком: $subject" \
    || bad "ссылка подставлена не так" "$subject"
else
  bad "с заданной ссылкой коммит обязан пройти" "$(head -5 "$TMP/out")"
fi

# --- 2в. задача, которой нет в GitHub ----------------------------------------
#
# Часть работы какое-то время ведётся по задачам-файлам. Форма task-250 нарочно
# не похожа на ссылку GitHub: `#250` разрешился бы в чужую задачу с тем же
# числом. Контрольный случай — task без числа: форма обязана оставаться узкой.

echo "задача-файл (task-N):"

git -C "$repo" checkout -q -b local-task "$qbase" 2>/dev/null
: > "$repo/lt-ok"; git -C "$repo" add -A
if git -C "$repo" commit -q -m "Работа по задаче-файлу (task-250)" >"$TMP/out" 2>&1; then
  ok "хук пропустил task-250"
else
  bad "task-250 обязан проходить через хук" "$(head -5 "$TMP/out")"
fi

out="$(cd "$repo" && QUALIFIED=1 "$CHECK" "$qbase" HEAD 2>&1)"; code=$?
[ "$code" -eq 0 ] && ok "task-250 проходит и в межрепозиторном режиме" \
  || bad "task-250 обязан проходить при QUALIFIED=1, код $code" "$(echo "$out" | head -5)"

: > "$repo/lt-bad"; git -C "$repo" add -A
if git -C "$repo" commit -q -m "Работа по задаче без числа (task-опись)" >"$TMP/out" 2>&1; then
  bad "task без числа обязан быть отклонён (контрольный случай)"
  git -C "$repo" reset -q --hard HEAD~1
else
  ok "task без числа отклонён — форма осталась узкой"
  git -C "$repo" reset -q --hard
fi

if ws_commit "Работа по задаче-файлу в рабочем пространстве (task-250)"; then
  ok "в рабочем пространстве task-250 тоже проходит"
else
  bad "task-250 обязан проходить в рабочем пространстве" "$(head -5 "$TMP/out")"
fi

git -C "$wsrepo" ticket task-250 >/dev/null
if ws_commit "Заголовок без ссылки, задача-файл задана заранее"; then
  subject="$(git -C "$wsrepo" log -1 --format=%s)"
  [ "$subject" = "Заголовок без ссылки, задача-файл задана заранее (task-250)" ] \
    && ok "git ticket task-250 подставил форму как есть: $subject" \
    || bad "задача-файл подставлена не так" "$subject"
else
  bad "с заданной задачей-файлом коммит обязан пройти" "$(head -5 "$TMP/out")"
fi
git -C "$wsrepo" ticket --clear >/dev/null

git -C "$repo" checkout -q - 2>/dev/null || git -C "$repo" checkout -q broken

# --- 3. копия правила в workflow ---------------------------------------------

echo "копия правила в workflow:"

extract() { # <файл> → тело между метками, без общего отступа
  awk '/# >>> check-commit-tickets >>>/{on=1;next} /# <<< check-commit-tickets <<</{on=0} on' "$1" \
  | python3 -c 'import sys,textwrap; sys.stdout.write(textwrap.dedent(sys.stdin.read()))'
}

if [ -f "$WORKFLOW" ]; then
  if diff -u <(extract "$CHECK") <(extract "$WORKFLOW") > "$TMP/diff"; then
    ok "правило в workflow дословно совпадает с .agents/bin/check-commit-tickets.sh"
  else
    bad "копии правила разошлись" "$(head -20 "$TMP/diff")"
  fi
  if python3 -c 'import yaml,sys; yaml.safe_load(open(sys.argv[1]))' "$WORKFLOW" 2>/dev/null; then
    ok "workflow разбирается как YAML"
  else
    printf '  пропуск  разбор YAML (нет модуля yaml)\n'
  fi

  # То же тело, но вызванное так, как его вызовет CI: без аргументов, через
  # переменные окружения, в bash. Диапазон берём заведомо плохой.
  extract "$WORKFLOW" > "$TMP/ci-body.sh"
  out="$(cd "$repo" && BASE="$broken_base" HEAD_REF="$(git rev-parse broken@{1} 2>/dev/null || echo HEAD)" bash "$TMP/ci-body.sh" 2>&1)"; code=$?
  [ "$code" -eq 0 ] || [ "$code" -eq 1 ] \
    && ok "тело из workflow отрабатывает так, как его вызовет CI (код $code)" \
    || bad "тело из workflow не отработало, код $code" "$(echo "$out" | head -5)"

  out="$(cd "$repo" && BASE="$broken_base" HEAD_REF=broken_before bash "$TMP/ci-body.sh" 2>&1)"; code=$?
  [ "$code" -ne 0 ] && ok "на несуществующей вершине тело из workflow не молчит (код $code)" \
    || bad "тело из workflow приняло несуществующую вершину за успех"
else
  bad "не найден workflow $WORKFLOW"
fi

# --- 4. установка в чужой core.hooksPath -------------------------------------
#
# Соседние репозитории могут держать в .githooks собственную проверку языка.
# Git вызывает ровно один хук на событие, поэтому наш идёт цепочкой. Проверяем
# оба направления: наш отказ работает, чужой не пропал.

echo "цепочка в чужом core.hooksPath:"

# Подставной проект с нашей обвязкой: установщик и хуки на своих местах.
# Цепочка нужна там, где core.hooksPath уже занят чужими проверками.
ws="$TMP/fakeroot"
mkdir -p "$ws/.agents/bin" "$ws/.agents/githooks"
cp "$HERE/install-githooks.sh" "$ws/.agents/bin/install-githooks.sh"
chmod +x "$ws/.agents/bin/install-githooks.sh"
cp "$HOOKS"/* "$ws/.agents/githooks/"

probe="$ws"
git init -q "$probe"
git -C "$probe" config user.email t@example.com
git -C "$probe" config user.name Тест
git -C "$probe" config commit.gpgsign false
# Здесь проверяется цепочка, а не годность адреса: identity-gate поставят те же
# файлы, и его собственный контрольный случай живёт в check-git-identity.sh.
git -C "$probe" config agent.commitEmail t@example.com
mkdir -p "$probe/.githooks"
git -C "$probe" config core.hooksPath .githooks
# Фикстура по-английски намеренно: этот файл лежит в рабочем дереве, а гейт
# языка запрещает вносить кириллицу в репозиторий с кодом — ровно тот случай,
# ради которого тела наших хуков сюда и не кладутся.
cat > "$probe/.githooks/commit-msg" <<'SH'
#!/bin/sh
# foreign check: the message must not contain the word "draft"
grep -qi 'draft' "$1" && { echo "foreign hook: draft" >&2; exit 1; }
exit 0
SH
chmod +x "$probe/.githooks/commit-msg"

"$ws/.agents/bin/install-githooks.sh" >/dev/null 2>&1

# Заглушки, созданные этим же заходом, спрятаны сразу: видна только чужая
# commit-msg, которую фикстура не закоммитила.
left=$(git -C "$probe" status --porcelain -- .githooks | grep -v 'commit-msg$' || true)
[ -z "$left" ] && ok "заглушки цепочки спрятаны с первого захода" \
  || bad "после первой установки клон «грязный»" "$left"

probe_commit() { local name="f$RANDOM$RANDOM"; : > "$probe/$name"; git -C "$probe" add -A
                 git -C "$probe" commit -q -m "$1" >"$TMP/out" 2>&1; }

if probe_commit "Работа без номера"; then
  bad "в репозитории с чужим core.hooksPath наш хук не сработал (контрольный случай)"
else
  grep -qE "нет (межрепозиторной ссылки|номера задачи)" "$TMP/out" \
    && ok "наш хук вызван цепочкой из чужого" \
    || bad "коммит отклонён, но не нашим правилом" "$(head -3 "$TMP/out")"
fi

if probe_commit "Draft article (org/repo#42)"; then
  bad "чужая проверка пропала после установки (контрольный случай)"
else
  grep -q "foreign hook" "$TMP/out" && ok "чужая проверка на месте и работает" \
    || bad "отклонено, но не чужой проверкой" "$(head -3 "$TMP/out")"
fi

if probe_commit "Работа по задаче (org/repo#42)"; then
  ok "коммит, годный для обеих проверок, проходит"
else
  bad "годный коммит обязан пройти" "$(head -5 "$TMP/out")"
fi

# Строка-делегат уезжает в историю чужого репозитория: у соседа каталог
# .githooks под git. У того, кто клонировал его без наших хуков, тела нет —
# вызов несуществующего файла отбивал бы каждый его коммит.
mv "$probe/.git/hooks/agentkit-commit-msg" "$TMP/agentkit-commit-msg.away"
if probe_commit "Коммит того, кто наших хуков не ставил"; then
  ok "без нашего тела делегат не мешает — чужой репозиторий живёт как жил"
else
  bad "делегат отбил коммит там, где нашего хука нет (контрольный случай)" "$(head -3 "$TMP/out")"
fi
mv "$TMP/agentkit-commit-msg.away" "$probe/.git/hooks/agentkit-commit-msg"

if probe_commit "Снова без номера, тело вернулось"; then
  bad "после возврата тела проверка обязана снова держать коммит"
else
  ok "тело вернулось — проверка снова на месте"
fi

out="$("$ws/.agents/bin/install-githooks.sh" --check 2>&1)"; code=$?
[ "$code" -eq 0 ] && echo "$out" | grep -q "цепочкой" \
  && ok "--check видит установку цепочкой" || bad "--check не подтвердил установку" "$out"

"$ws/.agents/bin/install-githooks.sh" --remove >/dev/null 2>&1
if probe_commit "Снова без номера"; then
  ok "--remove вернул чужой хук в исходное состояние"
else
  bad "после --remove наша проверка всё ещё держит коммит" "$(head -3 "$TMP/out")"
fi
[ -f "$probe/.githooks/agentkit-commit-msg" ] && bad "--remove не убрал наши файлы из чужого каталога" \
  || ok "--remove убрал наши файлы"
grep -q "$CHAIN_MARK" "$probe/.githooks/commit-msg" 2>/dev/null \
  && bad "--remove оставил строку-делегат в чужом хуке" \
  || ok "--remove убрал строку-делегат, чужой хук цел"

# --- 5. пометка агентского коммита -------------------------------------------
#
# История обязана показывать, где работал агент. Признак берётся из окружения,
# которое выставляет сам инструмент. Контрольный случай — человек: без этих
# переменных пометки быть не должно, иначе она перестанет что-либо означать.

echo "пометка агентского коммита:"

agent="$TMP/agent"
git init -q "$agent"
git -C "$agent" config user.email t@example.com
git -C "$agent" config user.name Тест
git -C "$agent" config commit.gpgsign false
git -C "$agent" config agent.commitEmail t@example.com
git -C "$agent" config agent.trailer 'Проба Модель <agent@example.com>'
for h in commit-msg prepare-commit-msg pre-commit git-ticket; do
  install -m 0755 "$HOOKS/$h" "$agent/.git/hooks/$h"
done

agent_commit() { # <окружение как строка env> <сообщение>
  local name="f$RANDOM$RANDOM"
  : > "$agent/$name"; git -C "$agent" add -A
  env $1 git -C "$agent" commit -q -m "$2" >"$TMP/out" 2>&1
}

if agent_commit "CLAUDECODE=1" "Работа агента (org/repo#11)"; then
  body="$(git -C "$agent" log -1 --format=%B)"
  echo "$body" | grep -qF "Co-Authored-By: Проба Модель <agent@example.com>" \
    && ok "коммит из-под агента помечен Co-Authored-By" \
    || bad "пометки нет" "$body"
  [ "$(echo "$body" | grep -ci '^Co-Authored-By:')" = 1 ] \
    && ok "строка ровно одна" || bad "строк Co-Authored-By больше одной" "$body"
  echo "$body" | git -C "$agent" interpret-trailers --parse | grep -qi 'Co-authored-by' \
    && ok "git видит её как trailer, а не как текст" \
    || bad "строка не распознаётся как trailer — GitHub соавтора не покажет" "$body"
else
  bad "агентский коммит обязан пройти" "$(head -5 "$TMP/out")"
fi

# Повторная правка сообщения не должна плодить строки.
if env CLAUDECODE=1 git -C "$agent" commit -q --amend --no-edit >"$TMP/out" 2>&1; then
  [ "$(git -C "$agent" log -1 --format=%B | grep -ci '^Co-Authored-By:')" = 1 ] \
    && ok "--amend не дублирует пометку" \
    || bad "после --amend пометок стало больше" "$(git -C "$agent" log -1 --format=%B)"
else
  bad "--amend обязан пройти" "$(head -5 "$TMP/out")"
fi

# Клон настроен, переменных окружения нет: агент запускает git commit из
# оболочки без своих переменных — пометка всё равно ставится по agent.trailer.
if agent_commit "" "Работа агента без переменных окружения (org/repo#12)"; then
  git -C "$agent" log -1 --format=%B | grep -qF "Co-Authored-By: Проба Модель <agent@example.com>" \
    && ok "agent.trailer помечает коммит и без переменных окружения" \
    || bad "agent.trailer без окружения не подставился" "$(git -C "$agent" log -1 --format=%B)"
else
  bad "коммит в настроенном клоне обязан пройти" "$(head -5 "$TMP/out")"
fi

# Собственноручный коммит в том же клоне: обход снимает и пометку, и требование.
# Маршрут при этом обязан остаться `manual` в `Agent-Env`: гейт диапазона
# исключает из требования Co-Authored-By только его, и без трейлера тот же
# коммит краснел в CI.
man_base="$(git -C "$agent" rev-parse HEAD)"
for off in AGENT_MANUAL_COMMIT DGTLU_MANUAL_COMMIT; do
  if agent_commit "$off=1" "Работа человека в настроенном клоне (org/repo#12)"; then
    body="$(git -C "$agent" log -1 --format=%B)"
    printf '%s\n' "$body" | grep -qi '^Co-Authored-By:' \
      && bad "$off=1 не снял пометку" \
      || ok "$off=1 снимает пометку при заданном agent.trailer"
    printf '%s\n' "$body" | grep -qE '^Agent-Env: .*route=manual' \
      && ok "$off=1 пишет Agent-Env: route=manual" \
      || bad "$off=1 не назвал ручной маршрут" "$body"
    if (cd "$agent" && "$CHECK" "$man_base" HEAD) >"$TMP/out" 2>&1; then
      ok "коммит с $off=1 проходит check-commit-tickets.sh"
    else
      bad "коммит с $off=1 отбит check-commit-tickets.sh" "$(head -5 "$TMP/out")"
    fi
  else
    bad "собственноручный коммит при $off=1 обязан пройти" "$(head -5 "$TMP/out")"
  fi
done

# Контрольный случай: человек в клоне без agent.trailer и без агентских
# переменных. Пометка, которая ставится всем, ничего не значит.
human="$TMP/human"
git init -q "$human"
git -C "$human" config user.email t@example.com
git -C "$human" config user.name Тест
git -C "$human" config commit.gpgsign false
git -C "$human" config agent.ticketStyle qualified
for h in commit-msg prepare-commit-msg; do
  install -m 0755 "$HOOKS/$h" "$human/.git/hooks/$h"
done
: > "$human/f"; git -C "$human" add -A
if git -C "$human" commit -q -m "Работа человека (org/repo#12)" >"$TMP/out" 2>&1; then
  human_body="$(git -C "$human" log -1 --format=%B)"
  printf '%s\n' "$human_body" | grep -qi '^Co-Authored-By:' \
    && bad "коммит человека помечен как агентский (контрольный случай)" \
    || ok "коммит человека не помечен: ни окружения, ни agent.trailer"
  printf '%s\n' "$human_body" | grep -q '^Agent-Env:' \
    && bad "коммит человека получил Agent-Env (контрольный случай)" "$human_body" \
    || ok "коммит человека без Agent-Env: флаг ручного коммита не выставлен"
else
  bad "коммит человека обязан пройти" "$(head -5 "$TMP/out")"
fi

# Сообщение без пометки: сам гейт обязан отказать. Проверяется вызовом хука на
# готовом файле — через git commit сюда не добраться, там пометку успевает
# дописать prepare-commit-msg, и это правильный порядок.
printf 'Работа агента мимо заготовки (org/repo#13)\n' > "$TMP/msg"
if (cd "$agent" && env CLAUDECODE=1 .git/hooks/commit-msg "$TMP/msg") >"$TMP/out" 2>&1; then
  bad "агентский коммит без пометки обязан быть отклонён (контрольный случай)"
else
  grep -q "не помечен как агентский" "$TMP/out" \
    && ok "гейт отклоняет сообщение без пометки, с подсказкой" \
    || bad "отклонено, но не по этой причине" "$(head -3 "$TMP/out")"
fi

# И тот же гейт обязан пропустить сообщение с пометкой — иначе он просто
# запрещает всё подряд.
printf 'Работа агента с пометкой (org/repo#13)\n\nCo-Authored-By: Проба <a@example.com>\n' > "$TMP/msg"
if (cd "$agent" && env CLAUDECODE=1 .git/hooks/commit-msg "$TMP/msg") >"$TMP/out" 2>&1; then
  ok "сообщение с пометкой гейт пропускает"
else
  bad "сообщение с пометкой обязано проходить" "$(head -3 "$TMP/out")"
fi

# Без настройки agent.trailer подставляется имя инструмента из окружения.
git -C "$agent" config --unset agent.trailer
if agent_commit "CLAUDECODE=1" "Работа агента без настройки (org/repo#14)"; then
  git -C "$agent" log -1 --format=%B | grep -qF "Co-Authored-By: Claude Code <noreply@anthropic.com>" \
    && ok "без agent.trailer берётся значение по умолчанию" \
    || bad "умолчание не подставилось" "$(git -C "$agent" log -1 --format=%B)"
else
  bad "коммит без настройки обязан пройти" "$(head -5 "$TMP/out")"
fi

# Остальные харнессы видны по своим переменным, умолчание — имя инструмента.
for probe in "CODEX_SANDBOX=1|Codex <noreply@openai.com>" \
             "CURSOR_TRACE_ID=x|Cursor <cursoragent@cursor.com>" \
             "ANTIGRAVITY_AGENT=1|Antigravity <noreply@google.com>" \
             "QWEN_CODE=1|Qwen-Coder <qwen-coder@alibabacloud.com>" \
             "AI_AGENT=qwen_1_agent|qwen <agent@localhost>"; do
  envstr="${probe%%|*}"; want="${probe#*|}"
  if agent_commit "$envstr" "Работа агента ($envstr) (org/repo#15)"; then
    git -C "$agent" log -1 --format=%B | grep -qF "Co-Authored-By: $want" \
      && ok "$envstr: умолчание $want" \
      || bad "$envstr: умолчание не подставилось" "$(git -C "$agent" log -1 --format=%B)"
  else
    bad "$envstr: коммит обязан пройти" "$(head -5 "$TMP/out")"
  fi
done

# --- 6. язык репозитория -----------------------------------------------------
#
# Английский в репозиториях с кодом, русский в рабочем пространстве. Гейт смотрит
# только добавляемое: накопленных 189 файлов он не требует переписывать.

echo "язык репозитория:"

lang="$TMP/lang"
git init -q "$lang"
git -C "$lang" config user.email t@example.com
git -C "$lang" config user.name Тест
git -C "$lang" config commit.gpgsign false
git -C "$lang" config agent.commitEmail t@example.com
# Правило языка включается настройкой, а область — списком каталогов: рабочие
# документы в корне остаются русскими.
git -C "$lang" config agent.language english
git -C "$lang" config agent.languageDirs 'frontend infra' 
# Граница языка — каталоги, а не имя remote (org/repo#157): файлы фикстур
# ложатся во frontend/, потому что проверяется именно он и infra/.
git -C "$lang" remote add origin https://github.com/org/repo.git
for h in commit-msg prepare-commit-msg pre-commit git-ticket; do
  install -m 0755 "$HOOKS/$h" "$lang/.git/hooks/$h"
done

lang_commit() { # <файл в frontend/> <содержимое> → код возврата
  mkdir -p "$(dirname "$lang/frontend/$1")"
  printf '%s\n' "$2" > "$lang/frontend/$1"
  git -C "$lang" add -A
  git -C "$lang" commit -q -m "Work (org/repo#5)" >"$TMP/out" 2>&1
}

if lang_commit "app.py" "value = 1  # plain english"; then
  ok "английская правка проходит"
else
  bad "английская правка обязана проходить" "$(head -5 "$TMP/out")"
fi

if lang_commit "handler.py" 'msg = "Документ не найден"'; then
  bad "кириллица в добавляемой строке обязана быть отклонена (контрольный случай)"
else
  grep -q "вносится кириллица" "$TMP/out" && ok "кириллица в строке отклонена" \
    || bad "отклонено, но не гейтом языка" "$(head -3 "$TMP/out")"
fi
git -C "$lang" reset -q; rm -f "$lang/frontend/handler.py"

if lang_commit "Описание.md" "english text under a russian name"; then
  bad "кириллица в имени файла обязана быть отклонена (контрольный случай)"
else
  grep -q "вносится кириллица" "$TMP/out" && ok "кириллица в имени файла отклонена" \
    || bad "отклонено, но не гейтом языка" "$(head -3 "$TMP/out")"
fi
git -C "$lang" reset -q; rm -f "$lang/Описание.md"

# Накопленное не мешает править соседнюю строку: гейт смотрит только добавленное.
printf 'old = "старое"\n' > "$lang/legacy.py"
git -C "$lang" add -A
git -C "$lang" commit -q --no-verify -m "Legacy (#6)" >/dev/null 2>&1
printf 'old = "старое"\nnew = "english"\n' > "$lang/legacy.py"
git -C "$lang" add -A
if git -C "$lang" commit -q -m "Add english line (org/repo#7)" >"$TMP/out" 2>&1; then
  ok "английская строка рядом с накопленной кириллицей проходит"
else
  bad "гейт смотрит весь файл вместо добавленного" "$(head -5 "$TMP/out")"
fi

# Рабочее пространство ведётся по-русски — там гейта нет.
ws2="$TMP/ws2"
git init -q "$ws2"
git -C "$ws2" config user.email t@example.com
git -C "$ws2" config user.name Тест
git -C "$ws2" config commit.gpgsign false
git -C "$ws2" config agent.commitEmail t@example.com
# Пространство узнаётся не по remote, а по каталогу: файл лежит вне server/,
# frontend/ и infra/, и проверка языка до него не доходит (org/repo#157).
git -C "$ws2" remote add origin https://github.com/org/repo.git
install -m 0755 "$HOOKS/pre-commit" "$ws2/.git/hooks/pre-commit"
install -m 0755 "$HOOKS/commit-msg" "$ws2/.git/hooks/commit-msg"
mkdir -p "$ws2/docs"
printf 'Замер по-русски\n' > "$ws2/docs/doc.md"
git -C "$ws2" add -A
if git -C "$ws2" commit -q -m "Документ (org/repo#8)" >"$TMP/out" 2>&1; then
  ok "вне каталогов кода кириллица проходит"
else
  bad "гейт языка сработал в рабочем пространстве" "$(head -5 "$TMP/out")"
fi

# Где есть своя проверка — молчим, чтобы не держать две реализации правила.
mkdir -p "$lang/tools"; printf '#!/usr/bin/env python3\n' > "$lang/tools/check_language.py"
git -C "$lang" add -A
git -C "$lang" commit -q --no-verify -m "Own checker (#8)" >/dev/null 2>&1
printf 'msg = "Своя проверка разберётся"\n' > "$lang/own.py"
git -C "$lang" add -A
if git -C "$lang" commit -q -m "With own checker (org/repo#9)" >"$TMP/out" 2>&1; then
  ok "при tools/check_language.py наш гейт молчит"
else
  bad "две реализации правила сразу" "$(head -5 "$TMP/out")"
fi

# --- 7. линтеры на файлах коммита ----------------------------------------------
#
# Хук гоняет ruff только там, где его гоняет CI. Контрольные случаи в обе
# стороны: без вызова static-analysis неотформатированный файл проходит, с
# вызовом и `format: true` — отбивается; закомментированный пример вызовом не
# считается. Без uvx проверять нечем — так и печатаем, а не молчим.
echo
echo "линтеры на файлах коммита:"
if command -v uvx >/dev/null 2>&1 && uvx ruff@0.16.0 --version >/dev/null 2>&1; then
  lint="$TMP/lint"
  git init -q "$lint"
  git -C "$lint" config user.email t@example.com
  git -C "$lint" config user.name Test
  git -C "$lint" config commit.gpgsign false
  git -C "$lint" config agent.commitEmail t@example.com
  install -m 0755 "$HOOKS/pre-commit" "$lint/.git/hooks/pre-commit"
  mkdir -p "$lint/backend" "$lint/.github/workflows"
  lint_commit() { printf 'x   =  1\n' > "$lint/backend/m$RANDOM.py"; git -C "$lint" add -A; git -C "$lint" commit -q -m "Probe (org/repo#7)" >"$TMP/out" 2>&1; }

  if lint_commit; then ok "без вызова static-analysis ruff не требуется"
  else bad "хук требует ruff, которого нет в CI" "$(head -5 "$TMP/out")"; fi

  printf 'jobs:\n  s:\n    # uses: ./.github/workflows/baseline-static-analysis.yml\n    # format: true\n' > "$lint/.github/workflows/gate.yml"
  if lint_commit; then ok "закомментированный пример вызовом не считается"
  else bad "пример в комментарии принят за вызов" "$(head -5 "$TMP/out")"; fi

  printf 'jobs:\n  s:\n    uses: ./.github/workflows/baseline-static-analysis.yml\n    with:\n      format: true\n' > "$lint/.github/workflows/gate.yml"
  if lint_commit; then bad "неотформатированный файл прошёл при format: true в CI"
  elif grep -q "Форматирование питона" "$TMP/out"; then ok "при format: true в CI неотформатированный файл отбит"
  else bad "отказ не тот" "$(head -5 "$TMP/out")"; fi
  git -C "$lint" reset -q

  # Монорепозиторий: ruff стоит на backend/, файл обвязки вне его CI не судит.
  printf 'jobs:\n  s:\n    uses: ./.github/workflows/baseline-static-analysis.yml\n    with:\n      working_directory: backend\n      format: true\n  t:\n    runs-on: x\n' > "$lint/.github/workflows/gate.yml"
  git -C "$lint" add .github; git -C "$lint" commit -q --no-verify -m "Gate (org/repo#7)"
  mkdir -p "$lint/tools"; printf 'y   =  2\n' > "$lint/tools/t.py"; git -C "$lint" add tools
  if git -C "$lint" commit -q -m "Tool (org/repo#7)" >"$TMP/out" 2>&1; then ok "файл вне working_directory CI хук не судит"
  else bad "хук судит файл, которого не проверяет CI" "$(head -5 "$TMP/out")"; fi
  if lint_commit; then bad "файл в working_directory прошёл мимо format: true"
  elif grep -q "Форматирование питона" "$TMP/out"; then ok "файл в working_directory отбит"
  else bad "отказ не тот" "$(head -5 "$TMP/out")"; fi
else
  echo "  пропущено: нет uvx или ruff 0.16.0 — хук в такой среде тоже молчит"
fi

echo
echo "прошло: $pass, упало: $fail"
[ "$fail" -eq 0 ]
