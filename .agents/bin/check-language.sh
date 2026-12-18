#!/usr/bin/env bash
# ведомый файл baseline: template/bin/check-language.sh; правка — в dgtls/baseline, здесь затирается накатом
# Измеряет накопленную кириллицу в репозиториях, объявленных английскими.
#
#   .agents/bin/check-language.sh            проверить; код 1 — есть находки
#   .agents/bin/check-language.sh --selftest контрольный случай, без сети
#
# Английским репозиторий объявляется настройкой клона:
#     git config agent.language english
# Прибор измеряет накопленное; прирост останавливает хук pre-commit — он смотрит
# только добавляемые строки. Это разные работы: требовать переписать накопленное
# в момент коммита значит получить хук, снятый в первый же день.
#
# Осторожно с прочтением: первый замер этого правила в источнике дал «0 файлов» и был
# неверен — grep по списку путей искал относительно текущего каталога, а не
# проверяемого клона, и молча не находил ничего. Отсюда git grep ниже.
#
# Где у репозитория своя проверка языка (tools/check_language.py) — вызывается
# она, второй реализации того же правила не заводится.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
# Кириллица ищется питоном, а не `grep -P`: PCRE2 в `git grep` не принимает
# кодпойнты выше 0xFF (`\x{0400}` → «character code point value is too large»),
# и `[А-Яа-я]` без `-P` падает на локали («Invalid collation character»).
# Замер 30.11.2026: контрольные случаи самого прибора краснели на любом хосте,
# хотя кириллица в файлах была.
CYR='[\u0400-\u04FF\u0500-\u052F]'

# Строки stdin, где встречается кириллица. Код возврата — 0, если нашлась хотя бы
# одна: так вызывающему не нужен разбор вывода.
cyr_lines() {
  python3 -c '
import re, sys
pattern = re.compile(r"[\u0400-\u04FF\u0500-\u052F]")
found = False
for line in sys.stdin:
    text = line.rstrip("\n")
    if pattern.search(text):
        print(text)
        found = True
sys.exit(0 if found else 1)
'
}

# Файлы из индекса репозитория `$1`, в содержимом которых есть кириллица.
# Список приходит на stdin через NUL: имена с кириллицей иначе ломаются.
# Файл читается из индекса, а не с диска: проверка обязана видеть закоммиченное.
cyr_paths() { # <репозиторий>
  python3 -c '
import re, subprocess, sys
repo = sys.argv[1]
pattern = re.compile(r"[\u0400-\u04FF\u0500-\u052F]")
names = sys.stdin.buffer.read().split(b"\0")
hits = False
for raw in names:
    if not raw:
        continue
    rel = raw.decode("utf-8", "surrogateescape")
    blob = subprocess.run(
        ["git", "-C", repo, "show", ":" + rel],
        capture_output=True,
    ).stdout
    if pattern.search(blob.decode("utf-8", "ignore")):
        print(rel)
        hits = True
sys.exit(0 if hits else 1)
' "$1"
}

# Второй аргумент — каталог внутри репозитория. В монорепозитории код и рабочие
# документы лежат рядом, и «английский» верно для первого и неверно для второго:
# область объявляется списком каталогов в `agent.languageDirs`.
check_repo() {
  local repo="$1" name found own
  name="$(basename "$repo")${2:+/$2}"

  if [ "$(git -C "$repo" config --get agent.language 2>/dev/null || true)" != "english" ]; then
    printf '%-22s%s\n' "$name" "не проверяется — язык не объявлен английским"
    return 0
  fi

  printf '%-22s' "$name"

  own="$repo/${2:+$2/}tools/check_language.py"
  if [ -f "$own" ]; then
    if out=$( cd "$repo/${2:-.}" && python3 tools/check_language.py 2>&1 ); then
      echo "в порядке — своя проверка (${2:+$2/}tools/check_language.py)"
      return 0
    fi
    echo "✗ своя проверка нашла:"
    printf '%s\n' "$out" | head -5 | sed 's/^/                       /'
    return 1
  fi

  # Имена файлов и содержимое — отдельно: имя не попадает ни в одну строку.
  # `core.quotePath=false` обязателен: иначе git отдаёт имя как `\320\236…` и
  # кириллица в нём не находится вовсе. Содержимое читается из индекса
  # (`git show :<файл>`), а не с диска: проверка обязана видеть то, что
  # закоммичено, и не зависеть от незакоммиченных правок.
  local names lines files
  files=$(mktemp)
  git -C "$repo" -c core.quotePath=false ls-files -z -- "${2:-.}" > "$files"
  names=$(tr '\0' '\n' < "$files" | cyr_lines || true)
  lines=$(cyr_paths "$repo" < "$files")
  rm -f "$files"

  if [ -z "$names$lines" ]; then
    echo "в порядке — $(git -C "$repo" ls-files -- "${2:-.}" | wc -l) файлов, кириллицы нет"
    return 0
  fi

  found=$(printf '%s\n%s\n' "$names" "$lines" | grep -c . || true)
  echo "✗ кириллица в $found файлах:"
  printf '%s\n%s\n' "$names" "$lines" | grep . | head -5 | sed 's/^/                       /'
  return 1
}

# --- контрольный случай -----------------------------------------------------
selftest() {
  local tmp rc=0
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' RETURN

  seed() { # <каталог> <файл> <содержимое>
    git init -q "$1"
    git -C "$1" config agent.language english
    printf '%s\n' "$3" > "$1/$2"
    git -C "$1" add -A
    git -C "$1" -c commit.gpgsign=false -c user.email=t@e -c user.name=t commit -qm "seed" --no-verify
  }

  seed "$tmp/clean" "README.md" "plain english text"
  if check_repo "$tmp/clean" >/dev/null; then ok=1; else ok=0; fi
  [ "$ok" = 1 ] && echo "✓ английский репозиторий проходит" || { echo "✗ английский репозиторий отвергнут"; rc=1; }

  seed "$tmp/dirty" "README.md" "заголовок по-русски"
  if check_repo "$tmp/dirty" >/dev/null; then echo "✗ кириллица в содержимом не найдена"; rc=1; else echo "✓ кириллица в содержимом найдена"; fi

  seed "$tmp/named" "Описание.md" "ok"
  if check_repo "$tmp/named" >/dev/null; then echo "✗ кириллица в имени файла не найдена"; rc=1; else echo "✓ кириллица в имени файла найдена"; fi

  # Монорепозиторий: кириллица в коде обязана находиться, в рабочих документах
  # рядом — нет. Проверка на весь репозиторий эту границу не видит.
  mkdir -p "$tmp/mono/server" "$tmp/mono/docs"
  git init -q "$tmp/mono"
  git -C "$tmp/mono" config agent.language english
  printf 'plain english\n' > "$tmp/mono/server/main.py"
  printf 'по-русски и так и надо\n' > "$tmp/mono/docs/plan.md"
  git -C "$tmp/mono" add -A
  git -C "$tmp/mono" -c commit.gpgsign=false -c user.email=t@e -c user.name=t commit -qm seed --no-verify
  if check_repo "$tmp/mono" server >/dev/null; then
    echo "✓ каталог кода проходит, документы рядом не мешают"
  else
    echo "✗ каталог кода отвергнут из-за русского в соседнем каталоге"; rc=1
  fi
  printf 'заголовок по-русски\n' > "$tmp/mono/server/readme.md"
  git -C "$tmp/mono" add -A
  git -C "$tmp/mono" -c commit.gpgsign=false -c user.email=t@e -c user.name=t commit -qm two --no-verify
  if check_repo "$tmp/mono" server >/dev/null; then
    echo "✗ кириллица внутри каталога кода не найдена"; rc=1
  else
    echo "✓ кириллица внутри каталога кода найдена"
  fi

  # Репозиторий без объявленного языка обязан проходить молча: правило
  # включается настройкой, а не наличием прибора.
  git init -q "$tmp/unset"
  printf 'по-русски\n' > "$tmp/unset/README.md"
  git -C "$tmp/unset" add -A
  git -C "$tmp/unset" -c commit.gpgsign=false -c user.email=t@e -c user.name=t commit -qm "seed" --no-verify
  if check_repo "$tmp/unset" >/dev/null; then echo "✓ репозиторий без объявленного языка не проверяется"; else echo "✗ проверен репозиторий, язык которого не объявлен"; rc=1; fi

  return $rc
}

if [ "${1:-}" = "--selftest" ]; then
  selftest; exit $?
fi

fail=0
# Область объявлена списком каталогов — проверяется каждый по отдельности:
# у каталога может быть своя проверка языка, и назвать надо тот, где нашлось.
lang_dirs="$(git -C "$ROOT" config --get agent.languageDirs 2>/dev/null || true)"
if [ -e "$ROOT/.git" ]; then
  if [ -n "$lang_dirs" ]; then
    for d in $lang_dirs; do check_repo "$ROOT" "$d" || fail=1; done
  else
    check_repo "$ROOT" || fail=1
  fi
fi
for d in "$ROOT"/repos/*/; do
  [ -e "$d/.git" ] || continue
  check_repo "${d%/}" || fail=1
done

if [ "$fail" -ne 0 ]; then
  echo
  echo "Граница языка и её причина — .agents/rules/10-language.md"
fi
exit $fail
