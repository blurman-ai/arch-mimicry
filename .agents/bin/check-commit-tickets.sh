#!/bin/sh
# ведомый файл baseline: template/bin/check-commit-tickets.sh; правка — в dgtls/baseline, здесь затирается накатом
# Проверяет, что каждый коммит в диапазоне ссылается на задачу и помечен как
# агентский строкой Co-Authored-By.
#
#     .agents/bin/check-commit-tickets.sh origin/dev            # origin/dev..HEAD
#     .agents/bin/check-commit-tickets.sh origin/main my-branch
#     BASE=origin/dev HEAD_REF=HEAD .agents/bin/check-commit-tickets.sh
#     QUALIFIED=1 .agents/bin/check-commit-tickets.sh origin/main
#
# QUALIFIED=1 требует межрепозиторную форму ссылки — `org/repo#8` вместо голого
# `#8`. Нужна там, где работа почти всегда про чужой репозиторий: голый номер
# GitHub разрешает в задачу того репозитория, где лежит коммит, и ссылка молча
# уводит не туда. В рабочем пространстве над repos/ включено.
#
# Код возврата: 0 — все коммиты годны, 1 — есть без ссылки или без пометки,
# 2 — ошибка вызова.
#
# ВАЖНО: тело между метками ниже дословно повторено шагом workflow
# .github/workflows/commit-ticket-gate.yml — в CI доступа к этому файлу нет до
# checkout, а второй реализации правила быть не должно. Совпадение копий
# проверяет .agents/bin/test-commit-gate.sh: разошлись — тест падает.
# >>> check-commit-tickets >>>
set -eu

BASE_REF="${BASE:-${1:-}}"
HEAD_REF="${HEAD_REF:-${2:-HEAD}}"
[ -n "$BASE_REF" ] || { echo "нужен диапазон: check-commit-tickets.sh <база> [<вершина>]" >&2; exit 2; }

# Какая ссылка засчитывается. Голый номер разрешается в задачу того репозитория,
# где лежит коммит, — в рабочем пространстве это почти всегда не та задача.
# Форма task-250 годится в обеих: так помечается задача, которой в трекере нет.
LOCAL_RE='task-[0-9]+'

if [ "${QUALIFIED:-0}" = "1" ]; then
  TICKET_RE="([A-Za-z0-9._-]+/[A-Za-z0-9._-]+#[0-9]+|$LOCAL_RE)"
  TICKET_WHAT="межрепозиторной ссылки на задачу"
  TICKET_EXAMPLE="org/repo#8"
else
  TICKET_RE="(#[0-9]+|$LOCAL_RE)"
  TICKET_WHAT="номера задачи"
  TICKET_EXAMPLE="#123"
fi

# >>> closing-words >>>
# Слово, по которому GitHub закрывает задачу сам: closes/fixes/resolves и ссылка
# сразу за ним. Отбивается там, где проект объявил порядок закрытия, — задан
# PR_CLOSING_NOTE в `.agents/guards.conf` или модулем; не задан — молчит. Тот же
# регэксп у сторожа агента, совпадение сверяет test-commit-gate.sh.
CLOSING_RE='(^|[^[:alnum:]])([Cc]lose[sd]?|[Ff]ix(e[sd])?|[Rr]esolve[sd]?)[[:space:]]*:?[[:space:]]+([A-Za-z0-9._-]+/[A-Za-z0-9._-]+)?#[0-9]+'
closing_note() {
  _root="$(git rev-parse --show-toplevel 2>/dev/null)" || return 0
  for _conf in "$_root/.agents/guards.conf" "$_root"/.agents/modules/*/guards.conf; do
    [ -f "$_conf" ] || continue
    _note="$(sh -c '. "$1" >/dev/null 2>&1; printf "%s" "${PR_CLOSING_NOTE:-}"' sh "$_conf" 2>/dev/null)"
    [ -n "$_note" ] && { printf '%s\n' "$_note"; return 0; }
  done
  return 0
}
# <<< closing-words <<<

# Ревизии проверяем до дела: с несуществующей вершиной список коммитов выйдет
# пустым и проверка молча скажет «всё хорошо» — худший из возможных ответов.
for ref in "$BASE_REF" "$HEAD_REF"; do
  git rev-parse --verify -q "$ref^{commit}" >/dev/null || { echo "нет такой ревизии: $ref" >&2; exit 2; }
done

# От точки расхождения, а не от вершины базы: пока PR живёт, база уходит вперёд,
# и её собственные коммиты в счёт этой ветки идти не должны.
base_sha="$(git merge-base "$BASE_REF" "$HEAD_REF")" || base_sha="$BASE_REF"

commits="$(git rev-list --no-merges "$base_sha..$HEAD_REF")" \
  || { echo "не удалось перечислить коммиты $base_sha..$HEAD_REF" >&2; exit 2; }

# Боты, чьи коммиты задачи не называют и не могут: обновление зависимостей
# приходит само, раз в неделю, задачи под него нет. Без пропуска PR бота красный
# всегда — первый же dependabot в новом проекте. Адрес с числовым id: имя
# бота ставится любым, адрес — только им самим.
BOT_AUTHORS='49699333+dependabot[bot]@users.noreply.github.com'

note="$(closing_note)"
bad=""
closing=""
no_trailer=""
for sha in $commits; do
  subject="$(git log -1 --format=%s "$sha")"

  author="$(git log -1 --format=%ae "$sha")"
  case " $BOT_AUTHORS " in *" $author "*) continue ;; esac

  # Автосклейка уедет в исходный коммит при rebase и ссылку унаследует оттуда.
  case "$subject" in
    "fixup! "*|"squash! "*|"amend! "*) continue ;;
    "Revert \"Merge "*) continue ;;
  esac

  msg="$(git log -1 --format=%B "$sha")"

  if [ -n "$note" ] && printf '%s\n' "$msg" | grep -qE "$CLOSING_RE"; then
    closing="$closing$sha "
  fi

  # Пометку агента требуем у всех, кроме служебных автокоммитов — отката и
  # снимка трекера — и коммитов с явной пометкой Agent-Env: ...=manual:
  # собственноручный коммит в настроенном клоне помечается ею.
  trailer_ok=""
  case "$subject" in
    "Revert \""*|*": снимок трекера "*|*": чужой снимок трекера "*) trailer_ok=1 ;;
  esac
  if [ -z "$trailer_ok" ] \
     && ! printf '%s\n' "$msg" | grep -qE '^Agent-Env: .*(route|harness)=manual' \
     && ! printf '%s\n' "$msg" | grep -qiE '^Co-Authored-By:[[:space:]]+[^<]+<[^>]+>'; then
    no_trailer="$no_trailer$sha "
  fi

  if printf '%s\n' "$msg" | grep -qE "$TICKET_RE"; then
    continue
  fi
  bad="$bad$sha "
done

# Тело PR: по слову в нём GitHub закрывает задачу при мерже так же, как по
# коммиту. Тело приходит переменной PR_BODY из события PR; вне CI его нет.
body_closing=""
if [ -n "$note" ] && [ -n "${PR_BODY:-}" ] && printf '%s\n' "$PR_BODY" | grep -qE "$CLOSING_RE"; then
  body_closing="описание PR"
fi

[ -n "$bad$closing$body_closing$no_trailer" ] || exit 0

if [ -n "$closing$body_closing" ]; then
  for sha in $closing; do
    line="$(git log -1 --format='%h %s' "$sha")"
    if [ -n "${GITHUB_ACTIONS:-}" ]; then
      echo "::error::слово-закрыватель в коммите: $line"
    fi
    echo "  ✗ $line" >&2
  done
  if [ -n "$body_closing" ]; then
    if [ -n "${GITHUB_ACTIONS:-}" ]; then
      echo "::error::слово-закрыватель в описании PR"
    fi
    echo "  ✗ $body_closing" >&2
  fi
  cat >&2 <<EOF

  Слово closes/fixes/resolves перед ссылкой на задачу.
  $note

EOF
fi
[ -n "$bad$no_trailer" ] || exit 1

for sha in $no_trailer; do
  line="$(git log -1 --format='%h %s' "$sha")"
  if [ -n "${GITHUB_ACTIONS:-}" ]; then
    echo "::error::коммит без Co-Authored-By: $line"
  fi
  echo "  ✗ $line" >&2
done

if [ -n "$no_trailer" ]; then
  cat >&2 <<EOF

  Коммитов без Co-Authored-By: $(echo "$no_trailer" | wc -w).
  Пометка показывает, что коммит сделан агентом, а не человеком: по ней видно,
  где в истории работал агент. Строку дописывает prepare-commit-msg сам, если
  задан agent.trailer.

  Задать один раз на клон, кем подписываться:

    git config agent.trailer 'Claude Opus 5 <noreply@anthropic.com>'

  Починить уже накоммиченную ветку:

    git rebase $BASE_REF --exec 'git commit --amend --no-edit'

  Собственноручный коммит в клоне с настройкой помечается в теле:
    Agent-Env: route=manual

EOF
fi

[ -n "$bad" ] || exit 1

for sha in $bad; do
  line="$(git log -1 --format='%h %s' "$sha")"
  if [ -n "${GITHUB_ACTIONS:-}" ]; then
    echo "::error::коммит без $TICKET_WHAT: $line"
  fi
  echo "  ✗ $line" >&2
done

cat >&2 <<EOF

  Коммитов без $TICKET_WHAT: $(echo "$bad" | wc -w).
  Ссылка в описании PR живёт только на GitHub — в git log и git blame её нет,
  при переносе репозитория она теряется вместе с площадкой.

  Годится ссылка вида: $TICKET_EXAMPLE

  Как починить всю ветку одной строкой (ссылку подставьте свою):

    git ticket '$TICKET_EXAMPLE' && git rebase $BASE_REF --exec 'git commit --amend --no-edit'

  Хуков ещё нет — поставить: .agents/bin/install-githooks.sh
  Руками годится тоже: "Короткий заголовок ($TICKET_EXAMPLE)" в сообщении коммита.

  Проверка сама пропускает: мержи, откаты, fixup!/squash!, снимки трекера,
  коммиты dependabot и релизные PR dev → main.

EOF
exit 1
# <<< check-commit-tickets <<<
