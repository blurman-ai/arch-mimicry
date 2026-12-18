#!/usr/bin/env bash
# ведомый файл baseline: template/bin/test-private-guard.sh; правка — в dgtls/baseline, здесь затирается накатом
# Самопроверка гейта «непубличное не уходит в коммит» из template/githooks/pre-commit.
#
#   .agents/bin/test-private-guard.sh
#
# Одноразовый репозиторий во временном каталоге, в сеть не ходит. Пары «обязан
# пропустить» / «обязан отбить»: гейт, пропускающий всё, провалит вторую
# половину; гейт, отбивающий всё, — первую.
#
# Универсальный набор (CLAUDE.local.md, .claude/settings.local.json, *.secret)
# проверяется без настройки; проектные добавки — через agent.privatePaths.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Хук ищем в шаблоне (запуск из baseline) либо накатанным (запуск в проекте).
HOOK="${HOOK:-}"
if [ -z "$HOOK" ]; then
  for h in "$ROOT/template/githooks/pre-commit" "$ROOT/githooks/pre-commit" "$ROOT/../.git/hooks/pre-commit"; do
    [ -f "$h" ] && { HOOK="$h"; break; }
  done
fi
[ -f "$HOOK" ] || { echo "pre-commit не найден; назовите его в HOOK." >&2; exit 1; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/private-guard-test.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

pass=0; fail=0
ok()  { pass=$((pass+1)); printf '  ok   %s\n' "$1"; }
bad() { fail=$((fail+1)); printf '  ПАДЕНИЕ %s\n' "$1"; [ -n "${2:-}" ] && printf '       %s\n' "$2"; }

repo="$TMP/repo"
git init -q "$repo"
git -C "$repo" config user.email '1+qa@users.noreply.github.com'
git -C "$repo" config user.name 'Test'
git -C "$repo" config commit.gpgsign false
# Проектная добавка: docs/private — типичный непубличный каталог проекта.
git -C "$repo" config agent.privatePaths 'docs/private'
install -m 0755 "$HOOK" "$repo/.git/hooks/pre-commit"

mkdir -p "$repo/docs/shared"
echo 'seed' > "$repo/docs/shared/seed.md"
git -C "$repo" add -A
git -C "$repo" commit -q -m 'seed' --no-verify

commit_try() {
  git -C "$repo" add -A >/dev/null 2>&1
  if git -C "$repo" commit -q -m 'probe' >/dev/null 2>&1; then echo passed; else echo blocked; fi
  git -C "$repo" reset -q --hard HEAD >/dev/null 2>&1
  git -C "$repo" clean -fdxq >/dev/null 2>&1
}

echo "гейт непубличного:"

# --- обязан ОТБИТЬ (универсальный набор) ---
echo 'x' > "$repo/CLAUDE.local.md"
[ "$(commit_try)" = blocked ] && ok "CLAUDE.local.md" || bad "CLAUDE.local.md пропущен"

mkdir -p "$repo/.claude"; echo '{}' > "$repo/.claude/settings.local.json"
[ "$(commit_try)" = blocked ] && ok ".claude/settings.local.json" || bad "settings.local.json пропущен"

echo 'KEY=val' > "$repo/config-prod.secret"
[ "$(commit_try)" = blocked ] && ok "файл *.secret" || bad "*.secret пропущен"

# --- обязан ОТБИТЬ (проектная добавка docs/private) ---
mkdir -p "$repo/docs/private"; echo 'секрет' > "$repo/docs/private/notes.md"
[ "$(commit_try)" = blocked ] && ok "файл под docs/private/ (agent.privatePaths)" || bad "docs/private пропущен"

ln -s /home/whoever/proj/docs/private "$repo/docs/private"
[ "$(commit_try)" = blocked ] && ok "симлинк docs/private (сам инцидент)" || bad "симлинк docs/private пропущен"

ln -s /home/whoever/proj/CLAUDE.local.md "$repo/link.md"
[ "$(commit_try)" = blocked ] && ok "симлинк с target в непубличное" || bad "симлинк-target пропущен"

# --- обязан ПРОПУСТИТЬ ---
echo 'public' > "$repo/docs/shared/note.md"
[ "$(commit_try)" = passed ] && ok "обычный публичный файл" || bad "обычный файл отбит — гейт слишком широк"

ln -s docs/shared/seed.md "$repo/link-to-public"
[ "$(commit_try)" = passed ] && ok "симлинк в публичное" || bad "симлинк в публичное отбит зря"

echo
if [ "$fail" -eq 0 ]; then echo "все $pass прошли"; else echo "провалов: $fail (из $((pass+fail)))"; exit 1; fi
