#!/usr/bin/env bash
# ведомый файл baseline: template/bin/check-git-identity.sh; правка — в dgtls/baseline, здесь затирается накатом
# Сверяет, каким адресом и ключом подписываются коммиты в этом проекте и в
# клонах repos/, если они есть.
#
#   .agents/bin/check-git-identity.sh            проверить; код 1 — расхождения
#   .agents/bin/check-git-identity.sh --selftest контрольный случай, без сети
#
# Зачем отдельный прибор. Локально подпись всегда выглядит исправной: `git log
# --format=%G?` отвечает «G», если ключ известен. GitHub же засчитывает подпись
# только когда адрес автора принадлежит владельцу ключа, иначе verified=false с
# причиной no_user. Разойтись эти два ответа могут надолго и молча: 02.08.2026
# три коммита ушли в main с адресом заблокированного аккаунта, а
# обнаружилось это 04.08, когда они заблокировали возврат main в dev.
#
# Проверяется три вещи, все локально:
#   1. user.email годится — совпадает с agent.commitEmail либо, если тот не
#      задан, имеет вид <id>+<логин>@users.noreply.github.com;
#   2. подпись включена — commit.gpgsign=true и user.signingkey задан;
#   3. хук identity-gate на месте.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
HOOKS_SRC="$HERE/../githooks"
MARK="agentkit-identity-gate"

# Адрес годен, если его признаёт та же логика, что и хук. Объявлена один раз
# здесь; хук читает ту же настройку agent.commitEmail.
email_ok() {
  local email="$1" want="$2"
  if [ -n "$want" ]; then
    [ "$email" = "$want" ]
  else
    [[ "$email" == *@users.noreply.github.com ]]
  fi
}

check_repo() {
  local repo="$1" name problems=""
  name="$(basename "$repo")"

  local email want key sign hook git_dir
  email="$(git -C "$repo" config --get user.email || true)"
  want="$(git -C "$repo" config --get agent.commitEmail || true)"
  key="$(git -C "$repo" config --get user.signingkey || true)"
  sign="$(git -C "$repo" config --get commit.gpgsign || true)"

  [ -n "$email" ] || problems="$problems user.email-не-задан"
  [ -n "$email" ] && ! email_ok "$email" "$want" && problems="$problems адрес:$email"
  [ "$sign" = "true" ] || problems="$problems подпись-выключена"
  [ -n "$key" ] || problems="$problems ключ-не-задан"

  git_dir="$(git -C "$repo" rev-parse --git-common-dir 2>/dev/null)" || { echo "не git-репозиторий"; return 1; }
  case "$git_dir" in /*) ;; *) git_dir="$repo/$git_dir" ;; esac

  # Где искать хук. При заданном core.hooksPath он поставлен цепочкой: наш файл
  # называется agentkit-pre-commit, а вызывается из чужого pre-commit.
  local custom hooks_dir
  custom="$(git -C "$repo" config --get core.hooksPath || true)"
  if [ -n "$custom" ]; then
    case "$custom" in /*) hooks_dir="$custom" ;; *) hooks_dir="$repo/$custom" ;; esac
    hook="$git_dir/hooks/agentkit-pre-commit"
    { [ -f "$hooks_dir/pre-commit" ] && grep -q "agentkit-hook-chain" "$hooks_dir/pre-commit"; } \
      || problems="$problems вызова-нет"
  else
    hook="$git_dir/hooks/pre-commit"
  fi
  { [ -f "$hook" ] && grep -q "$MARK" "$hook"; } || problems="$problems хука-нет"

  printf '%-22s' "$name"
  if [ -z "$problems" ]; then
    echo "в порядке — $email"
    return 0
  fi
  echo "✗$problems"
  return 1
}

# --- контрольный случай -----------------------------------------------------
# Проверка, которая ни на каком входе не говорит «нет», не проверка. Здесь оба
# направления: годный адрес обязан пройти, негодный — обязан быть отвергнут.
selftest() {
  local tmp rc=0
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' RETURN

  git init -q "$tmp/repo"
  git -C "$tmp/repo" config commit.gpgsign false
  git -C "$tmp/repo" config user.name "Проба"
  mkdir -p "$tmp/repo/.git/hooks"
  install -m 0755 "$HOOKS_SRC/pre-commit" "$tmp/repo/.git/hooks/pre-commit"
  echo x > "$tmp/repo/f"; git -C "$tmp/repo" add f

  # 1. Негодный адрес — хук обязан отказать.
  git -C "$tmp/repo" config user.email "someone@gmail.com"
  if git -C "$tmp/repo" commit -q -m "проба #1" >/dev/null 2>&1; then
    echo "✗ хук пропустил адрес, не связанный с аккаунтом"; rc=1
  else
    echo "✓ адрес без аккаунта отвергнут"
  fi

  # 2. Годный адрес — обязан пройти.
  git -C "$tmp/repo" config user.email "1+кто-то@users.noreply.github.com"
  if git -C "$tmp/repo" commit -q -m "проба #2" >/dev/null 2>&1; then
    echo "✓ noreply-адрес пропущен"
  else
    echo "✗ хук отверг годный noreply-адрес"; rc=1
  fi

  # 3. Явно заданный agent.commitEmail строже паттерна.
  git -C "$tmp/repo" config agent.commitEmail "999+иной@users.noreply.github.com"
  echo y > "$tmp/repo/g"; git -C "$tmp/repo" add g
  if git -C "$tmp/repo" commit -q -m "проба #3" >/dev/null 2>&1; then
    echo "✗ хук пропустил чужой noreply при заданном agent.commitEmail"; rc=1
  else
    echo "✓ при заданном agent.commitEmail чужой адрес отвергнут"
  fi

  return $rc
}

if [ "${1:-}" = "--selftest" ]; then
  selftest; exit $?
fi

fail=0
[ -e "$ROOT/.git" ] && { check_repo "$ROOT" || fail=1; }
for d in "$ROOT"/repos/*/; do
  [ -e "$d/.git" ] || continue
  check_repo "${d%/}" || fail=1
done

if [ "$fail" -ne 0 ]; then
  echo
  echo "Починить в клоне:  git config user.email '<id>+<логин>@users.noreply.github.com'"
  echo "Закрепить адрес:   git config agent.commitEmail '<тот же адрес>'"
  echo "Включить подпись:  git config commit.gpgsign true && git config user.signingkey <путь к ключу>"
  echo "Поставить хуки:    .agents/bin/install-githooks.sh"
fi
exit $fail
