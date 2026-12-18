#!/usr/bin/env bash
# ведомый файл baseline: template/bin/branch-rules.sh; правка — в dgtls/baseline, здесь затирается накатом
# Правила защищённых веток в GitHub, заданные файлом, а не кликами.
#
#   .agents/bin/branch-rules.sh           сверить с правилом, ничего не менять
#   .agents/bin/branch-rules.sh --apply   привести к правилу
#
# Что считается правилом — .agents/branch-rules.conf. Причина каждого условия —
# .agents/rules/08-merge-rules.md.
#
# Задаётся rulesets, а не классической branch protection: rulesets читает любой
# участник с read (`gh api repos/<org>/<repo>/rules/branches/main`), classic
# protection — только администратор репозитория. Условие мержа, которое не
# читается тем, кого оно останавливает, и есть исходная проблема: в проекте-источнике до
# 14.08.2026 разбор «почему не мержится» был недоступен никому, кроме владельца
# организации.
#
# Два механизма на одной ветке складываются, а не заменяют друг друга. Пока
# классическая защита не снята, сверка показывает `+classic` — правило неполно.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
CONF="${AGENT_BRANCH_RULES_CONF:-$ROOT/.agents/branch-rules.conf}"
MODE="${1:-check}"

case "$MODE" in
  check|--check|--apply) ;;
  *) echo "usage: branch-rules.sh [--check|--apply]" >&2; exit 2 ;;
esac

[ -f "$CONF" ] || { echo "нет файла правил: $CONF" >&2; exit 2; }
command -v gh >/dev/null || { echo "нужен gh — GitHub CLI" >&2; exit 2; }

ORG="$(sed -n 's/^org:[[:space:]]*//p' "$CONF" | head -1)"
PREFIX="$(sed -n 's/^prefix:[[:space:]]*//p' "$CONF" | head -1)"
[ -n "$ORG" ] || { echo "в $CONF не задана строка org:" >&2; exit 2; }
PREFIX="${PREFIX:-baseline}"

ruleset_json() {
  python3 - "$1" "$2" "$3" "$4" "${5:-}" "${6:-}" <<'PY'
import json
import sys

branch, checks, profile, prefix = sys.argv[1], [c for c in sys.argv[2].split(",") if c], sys.argv[3], sys.argv[4]
# Два необязательных поля строки правил.
strict = len(sys.argv) > 5 and sys.argv[5] == "strict" and branch == "dev"
# Аварийный выход. `admin-pr` — роль администратора репозитория (actor_id 5) в
# режиме `pull_request`: прямой push в защищённую ветку закрыт и для неё тоже,
# продавить можно только заклинивший pull request, и в нём остаётся след.
# Роль, а не список имён: список фамилий протухает молча — ушедший остаётся в
# выходе, пришедший в него не попадает. Замер 21.08.2026: выход стоял в режиме
# `always`, то есть прямой push администратору был открыт, а обход не оставлял
# следа.
bypass = ([{"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "pull_request"}]
          if len(sys.argv) > 6 and sys.argv[6] == "admin-pr" else [])

# commit_message_pattern сюда не входит намеренно. Замер 14.08.2026 на
# репозитории проекта-источника: правило с regex на ссылку, enforcement=active,
# bypass_actors пуст — два коммита без ссылки ушли в защищённую ветку без
# единого возражения (и созданием ветки, и пушем в существующую).
# required_signatures в том же ruleset отказ даёт: неподписанный коммит отбит с
# «push declined due to repository rule violations». Правило, которое ничего не
# останавливает, из набора убрано, чтобы не выдавать себя за защиту. Связь
# коммита с задачей держат хук и гейт на PR.
rules = [
    {"type": "deletion"},
    {"type": "non_fast_forward"},
]
# Профиль archive — репозиторий только на чтение: подпись требовать не с кого,
# истории в нём уже лежат чужие.
if profile != "archive":
    rules.append({"type": "required_signatures"})
if profile not in ("workspace", "archive"):
    rules.append({
        "type": "pull_request",
        "parameters": {
            "required_approving_review_count": 0,
            "dismiss_stale_reviews_on_push": False,
            "require_code_owner_review": False,
            "require_last_push_approval": False,
            # Ревью-условий в наборе нет: PR нужен ради проверок, а не ради
            # чужого глаза. Условие, которое некому исполнить, не защищает —
            # оно только копит незакрытые PR.
            #
            # `require_extra_approval_for_unattributed_changes` GitHub включает
            # сам, новым полем, в наборах, заведённых до его появления. Замер
            # 04.09.2026: коммит агента подписан ключом человека, но авторство
            # GitHub не сопоставляет и считает изменение неатрибутированным —
            # условие требовало одобрения на каждом агентском PR, то есть на
            # всех. Поле пишется явно, иначе оно вернётся при следующем PUT.
            "required_review_thread_resolution": False,
            "require_extra_approval_for_unattributed_changes": False,
            "allowed_merge_methods": ["merge", "squash", "rebase"],
        },
    })
if checks:
    rules.append({
        "type": "required_status_checks",
        "parameters": {
            # `strict` на `dev`: без него pull request судится против старого
            # `dev`, мержится чисто и выкладывает сочетание, которого никто не
            # прогонял (замер 20.08.2026).
            "strict_required_status_checks_policy": strict,
            "do_not_enforce_on_create": False,
            "required_status_checks": [{"context": c} for c in checks],
        },
    })

print(json.dumps({
    "name": f"{prefix} {branch}",
    "target": "branch",
    "enforcement": "active",
    "bypass_actors": bypass,
    "conditions": {"ref_name": {"include": [f"refs/heads/{branch}"], "exclude": []}},
    "rules": rules,
}, ensure_ascii=False))
PY
}

# Расхождение существующего ruleset с желаемым, одной строкой. Пусто — совпал.
diff_rules() {
  python3 - "$1" "$2" <<'PY'
import json
import sys

want = json.loads(sys.argv[1])
have = json.loads(sys.argv[2])


def norm(rs):
    out = {}
    for r in rs.get("rules", []):
        out[r["type"]] = r.get("parameters", {})
    return out


bad = []
if have.get("enforcement") != want["enforcement"]:
    bad.append(f"enforcement={have.get('enforcement')}")
# Исключения сверяются с объявленными, а не запрещаются: аварийный выход может
# быть частью правила. Лишнее исключение — расхождение, объявленное — нет.
def actors(rs):
    return sorted((a.get("actor_type"), a.get("actor_id"), a.get("bypass_mode"))
                  for a in rs.get("bypass_actors") or [])


if actors(have) != actors(want):
    bad.append(f"исключений: {len(have.get('bypass_actors') or [])}, объявлено {len(want.get('bypass_actors') or [])}")
if sorted(have.get("conditions", {}).get("ref_name", {}).get("include", [])) != \
        sorted(want["conditions"]["ref_name"]["include"]):
    bad.append("другая ветка")

w, h = norm(want), norm(have)
for t in sorted(set(w) - set(h)):
    bad.append(f"нет {t}")
for t in sorted(set(h) - set(w)):
    bad.append(f"лишнее {t}")
for t in sorted(set(w) & set(h)):
    for k, v in w[t].items():
        if h[t].get(k) != v:
            bad.append(f"{t}.{k}={h[t].get(k)!r}")

print("; ".join(bad))
PY
}

fail=0
while IFS='|' read -r repo checks branches profile strict exit_mode; do
  case "${repo// /}" in ''|'#'*|org:*|prefix:*) continue ;; esac
  repo="$(echo "$repo" | tr -d ' ')"
  profile="$(echo "${profile:-product}" | tr -d ' ')"
  strict="$(echo "${strict:-}" | tr -d ' ')"
  exit_mode="$(echo "${exit_mode:-}" | tr -d ' ')"
  read -r -a BRANCHES <<< "$branches"

  perm=$(gh api "repos/$ORG/$repo" -q .permissions.admin 2>/dev/null || echo "?")
  existing=$(gh api "repos/$ORG/$repo/rulesets" 2>/dev/null || echo "[]")

  # Авто-мерж — настройка репозитория, а не ветки, поэтому спрашивается один раз
  # на репозиторий. Без неё `gh pr merge --auto` отвечает отказом, и слияние
  # приходится возвращать человеку после каждой зелёной проверки.
  #
  # Настройка только разрешает флаг; сама она ничего не мержит. Профиль archive
  # её не касается: PR там нет.
  if [ "$profile" != "archive" ] && [ "$perm" = "true" ]; then
    auto=$(gh api "repos/$ORG/$repo" -q .allow_auto_merge 2>/dev/null || echo "?")
    if [ "$auto" != "true" ]; then
      printf '%-24s %-5s ' "$repo" "auto"
      if [ "$MODE" = "--apply" ]; then
        if gh api -X PATCH "repos/$ORG/$repo" -F allow_auto_merge=true >/dev/null 2>&1; then
          echo "исправлено: авто-мерж разрешён"
        else
          echo "не исправить: авто-мерж не включается"
          fail=1
        fi
      else
        echo "расходится: авто-мерж запрещён"
        fail=1
      fi
    fi
  fi

  for branch in "${BRANCHES[@]}"; do
    printf '%-24s %-5s ' "$repo" "$branch"

    # Ветку спрашиваем дважды разными путями: REST-ручка `/branches` бывает
    # недоступна при том, что репозиторий читается — 17.08.2026 она отвечала 404
    # на все репозитории организации, пока `git ls-remote` показывал и `main`, и
    # `dev`. Без второго вопроса прибор печатал «ветки нет» пятнадцать раз и
    # выходил кодом 0: молчаливое «всё хорошо» там, где не измерено ничего.
    if ! gh api "repos/$ORG/$repo/branches/$branch" -q .name >/dev/null 2>&1; then
      if git ls-remote --exit-code --heads "https://github.com/$ORG/$repo" "$branch" \
           >/dev/null 2>&1; then
        echo "не спрошено: ветка есть, но ручка branches недоступна"
      else
        echo "ветки нет"
      fi
      fail=1
      continue
    fi

    # `.protected` у ветки поднимается и от ruleset тоже; отличить одно от
    # другого умеет только эта ручка, и только у администратора: 404 «Branch
    # not protected» — классической защиты нет.
    classic=""
    if [ "$perm" = "true" ] && gh api "repos/$ORG/$repo/branches/$branch/protection" >/dev/null 2>&1; then
      classic=" +classic"
    fi

    want=$(ruleset_json "$branch" "$checks" "$profile" "$PREFIX" "$strict" "$exit_mode")
    id=$(printf '%s' "$existing" | python3 -c "
import json, sys
name = sys.argv[1] + ' ' + sys.argv[2]
print(next((str(r['id']) for r in json.load(sys.stdin) if r['name'] == name), ''))
" "$PREFIX" "$branch")

    # Классическая защита снимается только после того, как ruleset уже стоит:
    # иначе между двумя вызовами ветка остаётся без правил вовсе.
    drop_classic() {
      [ -z "$classic" ] && return 0
      if gh api -X DELETE "repos/$ORG/$repo/branches/$branch/protection" >/dev/null 2>&1; then
        classic=" -classic"
      else
        classic=" +classic не снята"
        fail=1
      fi
    }

    if [ -z "$id" ]; then
      if [ "$MODE" = "--apply" ]; then
        if out=$(printf '%s' "$want" | gh api -X POST "repos/$ORG/$repo/rulesets" --input - 2>&1); then
          drop_classic
          echo "создано${classic}"
        else
          echo "не создать: $(printf '%s' "$out" | head -1)"
          fail=1
        fi
      else
        echo "правила нет${classic}"
        fail=1
      fi
      continue
    fi

    have=$(gh api "repos/$ORG/$repo/rulesets/$id" 2>/dev/null || echo '{}')
    delta=$(diff_rules "$want" "$have")

    if [ -z "$delta" ]; then
      if [ "$MODE" = "--apply" ]; then
        drop_classic
        echo "совпадает${classic}"
        continue
      fi
      echo "совпадает${classic}"
      [ -n "$classic" ] && fail=1
      continue
    fi

    if [ "$MODE" = "--apply" ]; then
      if out=$(printf '%s' "$want" | gh api -X PUT "repos/$ORG/$repo/rulesets/$id" --input - 2>&1); then
        drop_classic
        echo "исправлено: $delta${classic}"
      else
        echo "не исправить: $(printf '%s' "$out" | head -1)"
        fail=1
      fi
    else
      echo "расходится: $delta${classic}"
      fail=1
    fi
  done

  if [ "$perm" != "true" ]; then
    printf '%-24s %s\n' "$repo" "admin нет — правило нельзя ни прочитать целиком, ни изменить"
  fi
done < "$CONF"

exit "$fail"
