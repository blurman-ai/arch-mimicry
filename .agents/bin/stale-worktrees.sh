#!/usr/bin/env bash
# ведомый файл baseline: template/bin/stale-worktrees.sh; правка — в dgtls/baseline, здесь затирается накатом
# Рабочие деревья в .claude/worktrees/, которые пора снять: ветка смержена,
# незакоммиченных правок нет, процессов внутри нет.
#
#   .agents/bin/stale-worktrees.sh             список; код 1 — есть что снять
#   .agents/bin/stale-worktrees.sh --selftest  контрольный случай, без сети
#
# Смержена — значит входит в основную ветку по истории либо по ней смержен PR
# (squash-мерж историю не сохраняет, его видно только через gh). Снимается
# дерево по п. 17 правил: session-context.sh --unlink, затем git worktree remove.
#
# Замер 27.09.2026: в одном клоне скопились 32 дерева, 28 из них смержены;
# с копиями node_modules и .venv — 59 тыс. каталогов при 170 своих. Наблюдатели
# редактора исчерпали лимит inotify (65 536), и расширение не смогло открыться.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Каталоги, в которых сейчас работает хоть один процесс. Только Linux; где
# /proc нет, список пуст и занятость не проверяется.
busy_dirs() {
  local p
  for p in /proc/[0-9]*/cwd; do readlink "$p" 2>/dev/null; done | sort -u
}

scan() {
  local root base merged_prs busy path branch n
  # Физический путь: git worktree list отдаёт его, а /var на macOS — симлинк на
  # /private/var, и логический путь не совпал бы ни с одним деревом.
  root="$(cd "$1" && pwd -P)"
  base="$(git -C "$root" symbolic-ref -q --short refs/remotes/origin/HEAD || true)"
  [ -n "$base" ] || base=origin/main
  git -C "$root" rev-parse -q --verify "$base" >/dev/null || base=main
  merged_prs=""
  if [ -z "${STALE_NO_GH:-}" ] && command -v gh >/dev/null 2>&1; then
    merged_prs="$(cd "$root" && timeout 30 gh pr list --state merged --limit 300 \
                    --json headRefName -q '.[].headRefName' 2>/dev/null || true)"
  fi
  busy="$(busy_dirs)"
  n=0
  while IFS= read -r path; do
    case "$path" in "$root"/.claude/worktrees/*) ;; *) continue ;; esac
    [ -d "$path" ] || continue
    branch="$(git -C "$path" branch --show-current)"
    [ -z "$(git -C "$path" status --porcelain)" ] || continue
    if ! git -C "$path" merge-base --is-ancestor HEAD "$base" 2>/dev/null \
       && ! { [ -n "$branch" ] && grep -qxF "$branch" <<<"$merged_prs"; }; then
      continue
    fi
    grep -q "^$path\(/\|$\)" <<<"$busy" && continue
    echo "  ${path#"$root"/}  (${branch:-без ветки})"
    n=$((n + 1))
  done < <(git -C "$root" worktree list --porcelain | sed -n 's/^worktree //p')
  [ "$n" -eq 0 ]
}

selftest() {
  local tmp rc=0 out
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' RETURN
  git init -q -b main "$tmp/r"
  git -C "$tmp/r" -c user.name=t -c user.email=t@t -c commit.gpgsign=false \
    commit -q --allow-empty -m base
  for w in done dirty open; do
    git -C "$tmp/r" worktree add -q -b "agent/$w" "$tmp/r/.claude/worktrees/$w" main
  done
  echo x > "$tmp/r/.claude/worktrees/dirty/f"
  git -C "$tmp/r/.claude/worktrees/open" -c user.name=t -c user.email=t@t \
    -c commit.gpgsign=false commit -q --allow-empty -m work

  out="$(STALE_NO_GH=1 scan "$tmp/r")"
  if grep -q 'worktrees/done ' <<<"$out"; then
    echo "✓ смерженное чистое дерево названо"
  else
    echo "✗ смерженное чистое дерево не названо"; rc=1
  fi
  if grep -q 'worktrees/dirty ' <<<"$out"; then
    echo "✗ названо дерево с незакоммиченной правкой"; rc=1
  else
    echo "✓ дерево с незакоммиченной правкой пропущено"
  fi
  if grep -q 'worktrees/open ' <<<"$out"; then
    echo "✗ названо дерево с несмерженной веткой"; rc=1
  else
    echo "✓ дерево с несмерженной веткой пропущено"
  fi
  return "$rc"
}

if [ "${1:-}" = "--selftest" ]; then
  selftest
  exit
fi
# Деревья лежат в общем клоне, а запустить прибор могут и из дерева.
common="$(git -C "$HERE" rev-parse --path-format=absolute --git-common-dir)" || exit 2
scan "$(dirname "$common")"
