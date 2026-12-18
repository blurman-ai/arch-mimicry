#!/usr/bin/env python3
# ведомый файл baseline: template/bin/backlog_lib/sync.py; правка — в dgtls/baseline, здесь затирается накатом
"""Одна папка задач: поля из трекера обновляются, наша работа — никогда.

`docs/tasks/la-0279.md` состоит из двух половин, разделённых меткой:

    ┌ верх — из трекера. Состояние, колонка доски, исполнитель, описание,
    │        комментарии. Каждый запуск перезаписывает целиком.
    ├ <!-- ↓↓↓ ниже наше: скрипт эту часть не трогает ↓↓↓ -->
    └ низ  — наше: чем возобновлять, что опровергнуто, тупики, ход работы.
             Скрипт этой части не касается вообще.

Метка одна, и написание у неё длинное. Короткое — `<!-- ↓↓↓ ниже наше ↓↓↓ -->` —
набирают по памяти, и границей оно не служит: текст под ним лежит в верхней
части файла, которую прогон перезаписывает. Стирать его нельзя — замер в
источнике 13.09.2026: так ушли 70 строк записей в одном файле задачи. Поэтому
`rescue_from_top` вынимает такой текст и кладёт под настоящую метку, а прогон
об этом говорит.

Зачем так, а не отдельным зеркалом: искать надо одним `grep` по всему
пространству, не помня ни про какой особый инструмент. Поиск GitHub
сличает словоформы и по-русски находит примерно каждую пятую задачу —
замер 31.07.2026, 27 задач из 132.

    .agents/bin/backlog sync              # обновить верх у всех задач
    .agents/bin/backlog sync --check      # ничего не писать, показать, что разошлось
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "docs" / "tasks"

#: Где ищется манифест. Первый найденный и берётся: в зонтичном проекте он уже
#: лежит в repos/ и служит ещё и для восстановления клонов, в одиночном
#: репозитории заводится шаблоном в .agents/. Второго списка репозиториев быть
#: не должно — он разошёлся бы с первым молча.
def _named_manifest() -> Path | None:
    """Путь к манифесту, названный проектом в `.agents/guards.conf`.

    Место манифеста — один факт, и объявлено оно там же, откуда его читает гейт
    на PR. Второе объявление здесь разошлось бы с первым молча.
    """
    conf = ROOT / ".agents" / "guards.conf"
    if not conf.exists():
        return None
    m = re.search(r"^\s*TASKS_MANIFEST=['\"]?([^'\"\n#]+)", conf.read_text(encoding="utf-8"), re.M)
    named = (m.group(1).strip() if m else "")
    return ROOT / named if named else None


MANIFEST_CANDIDATES = tuple(
    p for p in (_named_manifest(), ROOT / "repos" / "repos.yaml", ROOT / ".agents" / "repos.yaml")
    if p is not None
)
MANIFEST = next((p for p in MANIFEST_CANDIDATES if p.exists()), MANIFEST_CANDIDATES[-1])

# Заполняются из манифеста в main(); в коде списка репозиториев нет.
OWNER = ""
PROJECT_NUMBER = 0
BOARD_TITLE = ""
REPOS: dict[str, str] = {}

FIELDS = (
    "number,title,state,stateReason,issueType,labels,assignees,milestone,"
    "createdAt,updatedAt,closedAt,author,body,comments,url"
)

MARK = "<!-- ↓↓↓ ниже наше: скрипт эту часть не трогает ↓↓↓ -->"

#: Короткое написание метки. Границей не служит: так метку набирают по памяти,
#: и текст, записанный под ней в верхней части файла, следующий прогон стёр бы
#: вместе с верхом. Нужно здесь ровно затем, чтобы такой текст найти и спасти.
SHORT_MARK = "<!-- ↓↓↓ ниже наше ↓↓↓ -->"

TEMPLATE = f"""{MARK}

## Чем возобновлять

_Первое, что делать, вернувшись: команда, файл, следующий шаг с условием
«сработает — закрываем, нет — идём туда-то»._

## Что установлено

_Проверенное, со ссылкой на код или замер и датой._

## Что опровергнуто

_Гипотеза — чем убита — когда. Не восстанавливается ничем, кроме этой строки._

## Тупики

_Куда не ходить и почему._

## Ход работы

_Хронология по горячему следу; числа с вердиктом._
"""


def load_manifest() -> tuple[str, int, dict[str, str], str]:
    """Список репозиториев берётся из манифеста, а не из кода.

    Второй список тех же репозиториев разошёлся бы с манифестом молча:
    добавили ещё один — скрипт просто не увидел бы его задач.
    """
    if not MANIFEST.exists():
        sys.exit("нет манифеста: " + " или ".join(
            str(p.relative_to(ROOT)) for p in MANIFEST_CANDIDATES))
    raw = MANIFEST.read_text(encoding="utf-8")
    # Заготовка, которую положил шаблон, ловится до сети: иначе первый же запуск
    # уходит в GitHub и возвращает «Could not resolve to a Repository with the
    # name 'org/ЗАПОЛНИТЬ'» — ответ про чужую систему вместо ответа про свой файл.
    if "ЗАПОЛНИТЬ" in raw:
        sys.exit(f"манифест {MANIFEST.relative_to(ROOT)} не заполнен: "
                 f"в нём остались метки ЗАПОЛНИТЬ. Нужны url, short и "
                 f"tracker_project — .agents/rules/11-backlog.md")
    data = yaml.safe_load(raw)

    owners, repos = set(), {}
    listed = (data.get("repos") or []) + (data.get("tracker_extra_repos") or [])
    for entry in listed:
        url = entry.get("url") or ""
        name = entry.get("name") or url
        short = entry.get("short")
        if not short:
            sys.exit(f"{name}: в манифесте нет поля short — "
                     f"по нему строится имя файла задачи ({MANIFEST.name}: "
                     f"short: la → docs/tasks/la-0279.md)")
        m = re.match(r"https://github\.com/([^/]+)/([^/]+?)(?:\.git)?$", url)
        if not m:
            sys.exit(f"{name}: url не разобрался как адрес GitHub: {url!r}")
        owners.add(m.group(1))
        repos[m.group(2)] = short

    if len(owners) != 1:
        sys.exit(f"репозитории в разных организациях: {sorted(owners)}")
    project = data.get("tracker_project")
    if not project:
        sys.exit("в манифесте нет tracker_project — номера доски задач")
    # Доска пишется и номером, и ссылкой: github.com/orgs/<org>/projects/3.
    # Разбирать обе формы дешевле, чем требовать одну и получить молчаливый
    # отказ на второй.
    m = re.search(r"(\d+)\s*$", str(project))
    if not m:
        sys.exit(f"tracker_project не разобрался как номер доски: {project!r}")
    return owners.pop(), int(m.group(1)), repos, str(data.get("tracker_board") or "")


# Скрипт затягивает чужой текст в общий репозиторий, поэтому обязан уметь
# сказать «нет». Правило 5 в AGENTS.md: появившийся секрет считается
# скомпрометированным. Список заведомо неполон — это сито, а не гарантия.
SECRET_PATTERNS = [
    (r"gh[pousr]_[A-Za-z0-9]{30,}", "токен GitHub"),
    (r"sk-[A-Za-z0-9]{24,}", "ключ вида sk-…"),
    (r"AKIA[0-9A-Z]{16}", "ключ AWS"),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY", "приватный ключ"),
    (r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}", "JWT"),
    (r"(?i)(password|passwd|пароль)\s*[:=]\s*\S{8,}", "пароль в присвоении"),
    (r"(?i)(secret|api[_-]?key)\s*[:=]\s*\S{12,}", "секрет в присвоении"),
    (r"postgres(ql)?://[^\s:]+:[^\s@]+@", "строка подключения с паролем"),
]


def scan_secrets(label: str, text: str) -> list[str]:
    return [f"{label}: {why}" for pat, why in SECRET_PATTERNS
            if re.search(pat, text or "")]


def selftest() -> int:
    """Сито обязано ловить образцы и не ловить обычный текст."""
    must_catch = [
        "ghp_" + "a" * 36,
        "postgresql://user:hunter2hunter2@10.0.0.1:5432/b2b",
        "PASSWORD=correcthorsebattery",
        "-----BEGIN OPENSSH PRIVATE KEY-----",
    ]
    must_pass = [
        "Покупка тОкенов (back)",
        "видимый баланс токенов списывают две операции",
        "нужно передать token в заголовке — см. документацию",
    ]
    bad = [s for s in must_catch if not scan_secrets("x", s)]
    noise = [s for s in must_pass if scan_secrets("x", s)]
    for s in bad:
        print(f"НЕ ПОЙМАНО: {s[:40]}")
    for s in noise:
        print(f"ЛОЖНАЯ ТРЕВОГА: {s[:40]}")
    if bad or noise:
        return 1
    print(f"сито секретов: {len(must_catch)} образцов поймано, "
          f"{len(must_pass)} обычных строк пропущено")
    return selftest_dropped()


def selftest_dropped() -> int:
    """У «не будем делать» текста быть не должно, у остальных — должен.

    Оба случая, а не один: проверка, которая только смотрит, что текст
    исчез, проходит и на скрипте, выкинувшем описание у всех задач подряд.
    """
    global REPOS
    saved, REPOS = REPOS, {"demo_infra": "infra"}
    body = "Постановка, от которой отказались"
    issue = {
        "number": 49, "title": "Заголовок", "state": "CLOSED", "body": body,
        "comments": [{"author": {"login": "kto"}, "createdAt": "2026-08-05T13:31:00Z",
                      "body": "Комментарий отменённой задачи"}],
        "url": "https://github.com/x/y/issues/49",
    }
    try:
        gone = upper_half("demo_infra", {**issue, "stateReason": "NOT_PLANNED"}, {}, "—")
        dupe = upper_half("demo_infra", {**issue, "stateReason": "DUPLICATE"}, {}, "—")
        kept = upper_half("demo_infra", {**issue, "stateReason": "COMPLETED"}, {}, "—")
    finally:
        REPOS = saved

    bad = []
    if body in gone or "Комментарий" in gone:
        bad.append("текст «не будем делать» остался в файле")
    if body in dupe or "Комментарий" in dupe:
        bad.append("текст задачи, закрытой дублем, остался в файле")
    for must in ("Заголовок", "infra#49", "issues/49", "NOT_PLANNED"):
        if must not in gone:
            bad.append(f"из заглушки пропало обязательное: {must}")
    if body not in kept or "Комментарий" not in kept:
        bad.append("у обычной закрытой задачи пропал текст — выкинуто лишнее")
    for b in bad:
        print(f"ЗАГЛУШКА: {b}")
    if bad:
        return 1
    print("отменённые и дубли: текст снят, поля и ссылка на месте, "
          "у завершённых текст сохранён")
    return selftest_skip()


def selftest_skip() -> int:
    """Отменённой без файла файл не заводится — а всем остальным заводится.

    Обе половины, а не одна: проверка «файла нет» проходит и на скрипте,
    который перестал заводить файлы вообще. И указатель: строка про задачу
    без файла обязана вести в трекер, иначе ссылка битая.
    """
    global REPOS, OUT
    saved_repos, saved_out = REPOS, OUT
    REPOS = {"demo_infra": "infra"}
    url = "https://github.com/org/demo_infra/issues/49"
    gone = {"number": 49, "title": "Отменённая", "state": "CLOSED",
            "stateReason": "NOT_PLANNED", "url": url, "updatedAt": "2026-08-09T00:00:00Z"}
    done = {"number": 50, "title": "Завершённая", "state": "CLOSED",
            "stateReason": "COMPLETED", "url": url, "updatedAt": "2026-08-09T00:00:00Z"}
    live = {"number": 51, "title": "Открытая", "state": "OPEN",
            "url": url, "updatedAt": "2026-08-09T00:00:00Z"}

    bad = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            OUT = Path(tmp)
            if not skip_file(gone, OUT / "infra-0049.md"):
                bad.append("отменённая без файла всё-таки заводится")
            for issue, why in ((done, "завершённая"), (live, "открытая")):
                if skip_file(issue, OUT / f"infra-{issue['number']:04d}.md"):
                    bad.append(f"{why} задача осталась без файла — выкинуто лишнее")

            # Уже заведённый файл отменённой не выбрасывается: под меткой разбор.
            existing = OUT / "infra-0052.md"
            existing.write_text(MARK + "\nразбор\n", encoding="utf-8")
            if skip_file({**gone, "number": 52}, existing):
                bad.append("у отменённой стёрся уже заведённый файл с разбором")

            (OUT / "infra-0050.md").write_text(MARK + "\n", encoding="utf-8")
            page = index_page({"demo_infra": [gone, done]}, {}, "—")
            if f"[infra#49]({url})" not in page:
                bad.append("в указателе ссылка на задачу без файла не ведёт в трекер")
            if "[infra#50](infra-0050.md)" not in page:
                bad.append("в указателе ссылка на задачу с файлом уехала в трекер")
    finally:
        REPOS, OUT = saved_repos, saved_out

    for b in bad:
        print(f"ОТМЕНЁННЫЕ: {b}")
    if bad:
        return 1
    print("отменённые без файла: не заводятся, заведённые сохранены, "
          "указатель ведёт в трекер")
    return selftest_mark_in_body()


def selftest_mark_in_body() -> int:
    """Метка, утёкшая в тело тикета, не должна плодить копии низа (замер в источнике).

    Затравка — файл, уже несущий одну настоящую копию низа, как застаёт
    реальный репозиторий до починки: тело тикета в трекере тоже несёт метку
    (заведено руками, старой версией `new`, или к нему успели приклеиться
    дубли). Два прогона «sync» подряд — `new = upper_half(...) + split_ours(...)`,
    та же строка, что и в `main()`, — не должны прибавлять вторую метку и не
    должны терять текст, который был под первой.
    """
    global REPOS
    saved, REPOS = REPOS, {"demo_infra": "infra"}
    body = ("Постановка.\n\n" + MARK + "\n\n## Что установлено\n\nСтарая копия низа.\n")
    issue = {
        "number": 70, "title": "Утечка метки", "state": "OPEN", "body": body,
        "comments": [], "labels": [], "assignees": [], "author": None,
        "createdAt": None, "updatedAt": None, "closedAt": None,
        "milestone": None, "stateReason": None,
        "url": "https://github.com/x/y/issues/70",
    }
    bad = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "infra-0070.md"
            path.write_text(MARK + "\n\n## Что установлено\n\nНижний текст.\n",
                             encoding="utf-8")

            for i in (1, 2):
                new = upper_half("demo_infra", issue, {}, "—") + split_ours(path)
                path.write_text(new, encoding="utf-8")
                n = new.count(MARK)
                if n != 1:
                    bad.append(f"после прогона {i} меток в файле: {n}")
            if "Нижний текст." not in path.read_text(encoding="utf-8"):
                bad.append("низ потерян")
            if MARK in upper_half("demo_infra", issue, {}, "—"):
                bad.append("upper_half не срезал метку, утёкшую в тело")
    finally:
        REPOS = saved

    for b in bad:
        print(f"МЕТКА В ТЕЛЕ: {b}")
    if bad:
        return 1
    print("метка, утёкшая в тело тикета: не плодит копии низа, текст не потерян")
    return selftest_rescue()


def selftest_rescue() -> int:
    """Текст под короткой меткой спасается; тело задачи не размножается.

    Обе стороны, иначе проверка бесполезна: спасалка, которая тащит вниз всё
    подряд, при каждой правке тела задачи дописывала бы в файл копию — потеря
    другая, а цена та же.
    """
    bad = []

    old = (
        "# app#1 — Проба\n\n## Описание из трекера\n\nТело задачи.\n\n"
        f"{SHORT_MARK}\n\n## Чем возобновлять\n\nЗапись руками.\n\n"
        f"{MARK}\n\n## Тупики\n\nСтарый низ.\n"
    )
    fresh_top = "# app#1 — Проба\n\n## Описание из трекера\n\nТело задачи.\n\n"

    rescued = rescue_from_top(old, fresh_top)
    if "Запись руками" not in rescued:
        bad.append("запись под короткой меткой не спасена — она бы стёрлась")
    if "Старый низ" in rescued:
        bad.append("спасалка залезла ниже настоящей метки")

    ours = with_rescued(MARK + old.split(MARK, 1)[1], rescued, "2026-09-13")
    if ours.count(MARK) != 1:
        bad.append("метка в низе размножилась")
    if "Запись руками" not in ours or "Старый низ" not in ours:
        bad.append("низ после переноса потерял половину")

    # Короткая метка внутри тела задачи: и она сама, и текст под ней приехали
    # из трекера. Спасать нечего — иначе в файле заведётся вторая копия тела.
    from_tracker = (
        f"# app#2 — Проба\n\n## Описание из трекера\n\nТело.\n\n{SHORT_MARK}\n\n"
        f"## Чем возобновлять\n\nТекст из трекера.\n\n{MARK}\n\n## Тупики\n\nниз\n"
    )
    tracker_top = (
        f"# app#2 — Проба\n\n## Описание из трекера\n\nТело.\n\n{SHORT_MARK}\n\n"
        "## Чем возобновлять\n\nТекст из трекера.\n\n"
    )
    if rescue_from_top(from_tracker, tracker_top):
        bad.append("тело задачи принято за нашу запись — файл получил бы копию")

    for b in bad:
        print(f"КОРОТКАЯ МЕТКА: {b}")
    if bad:
        return 1
    print("короткая метка: запись руками спасена, тело задачи не размножено")
    return selftest_moved()


def selftest_moved() -> int:
    """Перенесённая задача получает новое место и состояние, без чужого текста.

    И вторая сторона: задача, которая есть в выдаче, по номеру не
    запрашивается, а задача, оставшаяся в своём репозитории, перенесённой не
    считается.
    """
    global OWNER, REPOS, OUT
    saved = OWNER, REPOS, OUT
    asked: list[int] = []
    redirect = {
        "html_url": "https://github.com/org/other/issues/1051", "title": "Запись",
        "state": "closed", "state_reason": "completed", "body": "Чужой текст",
        "closed_at": "2026-10-20T10:00:00Z", "user": {"login": "kto"},
    }

    def lookup(repo: str, number: int) -> dict | None:
        asked.append(number)
        if number == 17:
            return redirect
        if number == 18:
            return {**redirect, "html_url": "https://github.com/org/app/issues/18"}
        return None

    bad = []
    with tempfile.TemporaryDirectory() as tmp:
        OWNER, REPOS, OUT = "org", {"app": "app"}, Path(tmp)
        try:
            for n in (5, 17, 18, 19):
                (OUT / f"app-{n:04d}.md").write_text("x", encoding="utf-8")
            issues = {"app": [{"number": 5, "title": "На месте", "state": "OPEN"}]}
            lost = fetch_moved(issues, lookup)
            moved = [i for i in issues["app"] if i.get("movedTo")]
            top = upper_half("app", moved[0], {}, "—") if moved else ""
            index = index_page(issues, {}, "—")
        finally:
            OWNER, REPOS, OUT = saved
    if 5 in asked:
        bad.append("задача из выдачи запрошена по номеру — лишний вызов на каждую")
    if [i["number"] for i in moved] != [17]:
        bad.append(f"перенесённой признана не та задача: {[i['number'] for i in moved]}")
    for must in ("org/other#1051", "CLOSED (COMPLETED)", "issues/1051", "app#17"):
        if must not in top:
            bad.append(f"в верху перенесённой нет: {must}")
    if "Чужой текст" in top:
        bad.append("текст другого репозитория попал в файл")
    if lost != ["app-0018.md", "app-0019.md"]:
        bad.append(f"ненайденные названы не так: {lost}")
    if "перенесена в org/other#1051" not in index:
        bad.append("в INDEX.md перенесённая не помечена")
    for b in bad:
        print(f"ПЕРЕНОС: {b}")
    if bad:
        return 1
    print("перенесённые: новое место и состояние, чужой текст не зеркалится, "
          "задачи из выдачи по номеру не запрашиваются")
    return selftest_marks()


def selftest_marks() -> int:
    """Влитый закрывающий PR и переоткрытие видны в файле и в INDEX.md.

    Невлитый PR пометки не даёт, закрытая задача — тоже; PR другого
    репозитория называется с репозиторием.
    """
    global OWNER, REPOS, OUT
    saved = OWNER, REPOS, OUT

    def node(number, prs, reopened=None):
        return {
            "number": number,
            "closedByPullRequestsReferences": {"nodes": [
                {"number": n, "mergedAt": m, "repository": {"nameWithOwner": w}}
                for n, m, w in prs]},
            "timelineItems": {"nodes": [reopened] if reopened else []},
        }

    issues = [
        {"number": 1, "title": "Влита", "state": "OPEN"},
        {"number": 2, "title": "PR не влит", "state": "OPEN"},
        {"number": 3, "title": "Переоткрыта", "state": "OPEN"},
        {"number": 4, "title": "Закрыта", "state": "CLOSED"},
        {"number": 5, "title": "Чужой PR", "state": "OPEN"},
    ]
    nodes = [
        node(1, [(418, "2026-11-07T09:28:58Z", "org/app")]),
        node(2, [(500, None, "org/app")]),
        node(3, [], {"createdAt": "2026-11-09T23:30:00Z", "actor": {"login": "bot"}}),
        node(4, [(410, "2026-11-01T00:00:00Z", "org/app")]),
        node(5, [(7, "2026-11-02T00:00:00Z", "org/baseline")]),
    ]
    bad = []
    with tempfile.TemporaryDirectory() as tmp:
        OWNER, REPOS, OUT = "org", {"app": "app"}, Path(tmp)
        try:
            apply_marks("app", issues, nodes)
            tops = {i["number"]: upper_half("app", i, {}, "—") for i in issues}
            index = index_page({"app": issues}, {}, "—")
        finally:
            OWNER, REPOS, OUT = saved
    if "**Влит закрывающий PR** | #418 (2026-11-07)" not in tops[1]:
        bad.append("влитый закрывающий PR не показан в файле задачи")
    if "Влит закрывающий" in tops[2] or "Влит закрывающий" in tops[4]:
        bad.append("пометка у невлитого PR или у закрытой задачи")
    if "**Переоткрыта** | 2026-11-09 23:30, bot" not in tops[3]:
        bad.append("переоткрытие не показано в файле задачи")
    if "org/baseline#7" not in tops[5]:
        bad.append("PR другого репозитория назван без репозитория")
    for must in ("открыта, влит #418", "переоткрыта 2026-11-09"):
        if must not in index:
            bad.append(f"в INDEX.md нет: {must}")
    for b in bad:
        print(f"ПОМЕТКИ: {b}")
    if bad:
        return 1
    print("пометки: влитый закрывающий PR и переоткрытие видны в файле и INDEX.md")
    return 0


def gh(*args: str) -> str:
    proc = subprocess.run(("gh",) + args, capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        sys.exit(f"gh {' '.join(args[:3])}…: {proc.stderr.strip()}")
    return proc.stdout


def fetch_issues() -> dict[str, list[dict]]:
    return {
        repo: json.loads(gh(
            "issue", "list", "-R", f"{OWNER}/{repo}", "--state", "all",
            "--limit", "1000", "--json", FIELDS,
        ))
        for repo in REPOS
    }


#: Адрес задачи в ответе GitHub: перенесённую он отдаёт с нового места.
ISSUE_URL = re.compile(r"github\.com/([^/]+/[^/]+)/issues/(\d+)")


def gh_api_issue(repo: str, number: int) -> dict | None:
    """Задача по номеру. Нет её или нет доступа — None, а не выход: файл остаётся как есть."""
    proc = subprocess.run(("gh", "api", f"repos/{OWNER}/{repo}/issues/{number}"),
                          capture_output=True, text=True, timeout=60)
    return json.loads(proc.stdout) if proc.returncode == 0 else None


def moved_issue(repo: str, number: int, raw: dict) -> dict | None:
    """Ответ REST → поля как у `issue list`; None, если задача в своём репозитории.

    Метки, веха и доска принадлежат новому репозиторию и здесь не значат
    ничего; текст и комментарии — тоже его, на диск они не идут.
    """
    found = ISSUE_URL.search(raw.get("html_url") or "")
    if not found or found.group(1).lower() == f"{OWNER}/{repo}".lower():
        return None
    return {
        "number": number, "title": raw.get("title") or "",
        "state": (raw.get("state") or "").upper(),
        "stateReason": (raw.get("state_reason") or "").upper() or None,
        "createdAt": raw.get("created_at"), "updatedAt": raw.get("updated_at"),
        "closedAt": raw.get("closed_at"), "author": raw.get("user"),
        "assignees": raw.get("assignees") or [], "labels": [], "milestone": None,
        "url": raw.get("html_url"), "movedTo": f"{found.group(1)}#{found.group(2)}",
    }


def fetch_moved(issues: dict[str, list[dict]], lookup=gh_api_issue) -> list[str]:
    """Файлы, которых нет в выдаче `issue list`, — запрос по номеру.

    Перенесённая в другой репозиторий задача из `issue list` пропадает, и без
    этого шага её файл навсегда остаётся снимком до переноса: случай
    05.11.2026 — пять задач, перенесённых 19.10, на диске OPEN, на новом месте
    закрыты. Перенесённые дописываются в `issues`; остальные — в ответ строкой.
    """
    lost = []
    for repo, lst in issues.items():
        listed = {i["number"] for i in lst}
        for path in sorted(OUT.glob(f"{REPOS[repo]}-[0-9][0-9][0-9][0-9].md")):
            number = int(path.stem.rsplit("-", 1)[1])
            if number in listed:
                continue
            raw = lookup(repo, number)
            moved = moved_issue(repo, number, raw) if raw else None
            if moved:
                lst.append(moved)
            else:
                lost.append(path.name)
    return lost


#: Открытые задачи: какие PR их закрывают (влит ли) и когда переоткрыта.
#: `issue list` этого не отдаёт: у `closedByPullRequestsReferences` там нет
#: `mergedAt`, а событий ленты нет вовсе.
MARKS_QUERY = """
query($owner: String!, $repo: String!, $endCursor: String) {
  repository(owner: $owner, name: $repo) {
    issues(states: OPEN, first: 50, after: $endCursor) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number
        closedByPullRequestsReferences(first: 10, includeClosedPrs: true) {
          nodes { number mergedAt repository { nameWithOwner } }
        }
        timelineItems(itemTypes: [REOPENED_EVENT], last: 1) {
          nodes { ... on ReopenedEvent { createdAt actor { login } } }
        }
      }
    }
  }
}
"""


def fetch_marks(repo: str) -> list[dict]:
    raw = gh("api", "graphql", "--paginate", "-f", f"query={MARKS_QUERY}",
             "-F", f"owner={OWNER}", "-F", f"repo={repo}",
             "--jq", ".data.repository.issues.nodes[]")
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def apply_marks(repo: str, lst: list[dict], nodes: list[dict]) -> None:
    """Открытой задаче — влитые закрывающие PR и последнее переоткрытие.

    Случай 10.11.2026: две задачи стояли открытыми с влитым PR — у одной
    `Closes` был, но мерж токеном Actions задачу не закрыл, — и агент назвал
    их несделанными. Переоткрытая сценарием задача тоже должна быть видна
    сразу: «переоткрыта» значит «была сделана и сломалась», а не «не начата».
    """
    by_number = {n["number"]: n for n in nodes}
    here = f"{OWNER}/{repo}".lower()
    for issue in lst:
        node = by_number.get(issue["number"])
        if issue.get("state") != "OPEN" or node is None:
            continue
        merged = []
        for pr in node["closedByPullRequestsReferences"]["nodes"]:
            if not pr["mergedAt"]:
                continue
            where = pr["repository"]["nameWithOwner"]
            ref = f"#{pr['number']}" if where.lower() == here else f"{where}#{pr['number']}"
            merged.append({"ref": ref, "mergedAt": pr["mergedAt"]})
        issue["mergedClosers"] = merged
        events = node["timelineItems"]["nodes"]
        issue["reopened"] = (
            {"at": events[-1]["createdAt"], "by": name(events[-1]["actor"])}
            if events else None
        )


def merged_note(issue: dict) -> str:
    return ", ".join(f"{m['ref']} ({when(m['mergedAt'])[:10]})"
                     for m in issue.get("mergedClosers") or [])


def fetch_board() -> dict[tuple[str, int], dict]:
    raw = gh("project", "item-list", str(PROJECT_NUMBER),
             "--owner", OWNER, "--limit", "1000", "--format", "json")
    board = {}
    for item in json.loads(raw).get("items", []):
        c = item.get("content") or {}
        repo = (c.get("repository") or "").split("/")[-1]
        if repo and c.get("number"):
            board[(repo, c["number"])] = {
                "status": item.get("status"),
                "priority": item.get("priority"),
                "size": item.get("size"),
            }
    return board


def name(user) -> str:
    if isinstance(user, dict):
        return user.get("login") or user.get("name") or "—"
    return str(user) if user else "—"


def joined(items, key="name") -> str:
    if not items:
        return "—"
    out = []
    for i in items:
        out.append(i.get(key) or i.get("login") or "—" if isinstance(i, dict) else str(i))
    return ", ".join(out)


def when(value: str | None) -> str:
    return value.replace("T", " ")[:16] if value else "—"


#: Причины закрытия, после которых текста задачи на диске не остаётся. `duplicate`
#: здесь по той же причине, что и `not_planned`: дубль — это вторая копия живой
#: постановки, и в поиске она отдаётся наравне с канонической.
DROPPED_REASONS = {"NOT_PLANNED", "DUPLICATE"}


def dropped(issue: dict) -> bool:
    """Закрыта как «не будем делать» или дублем — текста на диске не держим.

    Решение владельца 06.08.2026: отменённая постановка находится тем же
    `grep`, что и живая, и читается как действующая. Замер того же дня:
    дубль при поиске «Grafana стоимость» отдавался наравне с
    канонической постановкой, и обе постановки прочитывались целиком. Поля и
    ссылка остаются — по ним видно, что задача была; текст берётся в
    трекере. Наша половина файла не затрагивается: разбор дороже постановки.
    """
    return (issue.get("stateReason") or "").upper() in DROPPED_REASONS


def skip_file(issue: dict, path: Path) -> bool:
    """Отменённая задача, которой у нас ещё нет, файла и не заводит.

    Продолжение решения от 06.08.2026: у «не будем делать» текста на диске
    нет, а без текста файл — одни поля и ссылка, то есть строка INDEX.md,
    переписанная в отдельный файл. Заводить его на каждый дубль и на каждую
    пробу бота значит засорять каталог тем, что никто не откроет: удалённый
    руками файл возвращался следующей же синхронизацией.

    Уже заведённый файл остаётся и обновляется как заглушка — под меткой
    может лежать наш разбор, а он дороже постановки.
    """
    return dropped(issue) and not path.exists()


def upper_half(repo: str, issue: dict, card: dict, stamp: str) -> str:
    """Всё, что приходит из трекера. Перезаписывается каждый запуск."""
    prefix = REPOS[repo]
    lines = [
        f"# {prefix}#{issue['number']} — {issue['title']}",
        "",
        f"> Верх файла — из трекера, снят {stamp}, правки руками сотрутся."
        f" Наша работа — ниже метки. Состояние стареет быстрее содержания:"
        f" прежде чем утверждать «открыта» или называть колонку — сверить.",
        "",
        "| Поле | Значение |",
        "|------|----------|",
        f"| **Репозиторий** | {repo} |",
        f"| **Состояние** | {issue.get('state', '')}"
        + (f" ({issue['stateReason']})" if issue.get("stateReason") else "") + " |",
        *([f"| **Перенесена** | {issue['movedTo']} |"] if issue.get("movedTo") else []),
        *([f"| **Влит закрывающий PR** | {merged_note(issue)} — задача открыта:"
           " закрыть или записать, что осталось |"]
          if issue.get("mergedClosers") else []),
        *([f"| **Переоткрыта** | {when(issue['reopened']['at'])},"
           f" {issue['reopened']['by']} |"] if issue.get("reopened") else []),
        f"| **Доска** | {card.get('status') or '—'} |",
        f"| **Приоритет** | {card.get('priority') or '—'} |",
        f"| **Размер** | {card.get('size') or '—'} |",
        f"| **Тип** | {(issue.get('issueType') or {}).get('name') or '—'} |",
        f"| **Метки** | {joined(issue.get('labels'))} |",
        f"| **Веха** | {(issue.get('milestone') or {}).get('title', '—')} |",
        f"| **Автор** | {name(issue.get('author'))} |",
        f"| **Исполнитель** | {joined(issue.get('assignees'), 'login')} |",
        f"| **Создана** | {when(issue.get('createdAt'))} |",
        f"| **Обновлена** | {when(issue.get('updatedAt'))} |",
        f"| **Закрыта** | {when(issue.get('closedAt'))} |",
        f"| **Ссылка** | {issue.get('url')} |",
        "",
    ]
    if issue.get("movedTo"):
        lines += [
            "## Описание из трекера",
            "",
            f"_Не зеркалится: задача перенесена в {issue['movedTo']}. Текст и"
            " комментарии принадлежат тому репозиторию — читать по ссылке._",
            "",
        ]
        return "\n".join(lines)
    if dropped(issue):
        lines += [
            "## Описание из трекера",
            "",
            "_Не зеркалится: задача закрыта как «не будем делать». Отменённая"
            " постановка на диске читается как действующая, поэтому здесь"
            " только поля и ссылка — текст и комментарии в трекере._",
            "",
        ]
        return "\n".join(lines)

    body = (issue.get("body") or "").strip()
    # Защита от тела, заведённого руками или другим инструментом: метка и всё
    # ниже неё в теле тикета — это чужой низ, не постановка. Не срезать его
    # здесь — он бы каждый sync приклеивался поверх настоящего низа на диске:
    # `split_ours` находит первую метку, а после такой утечки первой оказалась
    # бы метка внутри тела, и всё от неё, включая старую копию низа, ушло бы
    # в «наше» ещё раз (тот же баг, тот же приём двух половин).
    mark_at = body.find(MARK)
    if mark_at >= 0:
        body = body[:mark_at].rstrip()
    lines += [
        "## Описание из трекера",
        "",
        body or "_пусто_",
        "",
    ]
    comments = issue.get("comments") or []
    if comments:
        lines += ["## Комментарии из трекера", ""]
        for c in comments:
            lines += [
                f"### {name(c.get('author'))} — {when(c.get('createdAt'))}",
                "",
                (c.get("body") or "").strip(),
                "",
            ]
    return "\n".join(lines)


def split_ours(path: Path) -> str:
    """Наша половина существующего файла — от метки и до конца, как есть.

    Метка ищется первая, не последняя. `upper_half` гарантирует, что метки
    в верхней, трекерной части больше не бывает (см. её защиту от чужого
    тела) — значит первая метка в файле снова настоящая граница. Последняя
    была бы надёжнее только против уже случившегося дубля, но ломает случай,
    ради которого метка вообще существует: если в самом низу кто-то
    процитирует эту же строку — например, разбирая этот самый баг в «Ходе
    работы», — от последней метки всё между настоящей границей и цитатой
    ушло бы в верх и стёрлось следующим sync. Первая метка ничего не теряет:
    от неё до конца файла берётся всё целиком.
    """
    if not path.exists():
        return TEMPLATE
    text = path.read_text(encoding="utf-8")
    idx = text.find(MARK)
    if idx == -1:
        # Метки нет: файл заведён руками. Не гадаем, где чьё, — сохраняем целиком.
        return MARK + "\n\n" + text.strip() + "\n"
    return text[idx:]


def rescue_from_top(old: str, new_top: str) -> str:
    """Текст, написанный под короткой меткой, — вернуть, чтобы не стереть.

    Ищется только в верхе и только под коротким написанием: остальное в верхе
    принадлежит трекеру, и правка тела задачи не должна плодить копии. Блок,
    который в новом верхе есть, спасать не надо — это и есть тело задачи,
    приехавшее вместе с короткой меткой внутри.
    """
    top = old.split(MARK, 1)[0] if MARK in old else old
    if SHORT_MARK not in top:
        return ""
    region = top.split(SHORT_MARK, 1)[1]
    squash = lambda t: " ".join(t.split())
    fresh = squash(new_top)
    lost = [
        block.strip()
        for block in re.split(r"\n(?=## )", region)
        if squash(block) and squash(block) not in fresh
    ]
    return "\n\n".join(lost)


def with_rescued(ours: str, rescued: str, stamp: str) -> str:
    """Спасённое кладётся сразу под настоящую метку и называет себя."""
    note = (
        f"<!-- спасено из верха {stamp}: текст стоял под коротким написанием "
        "метки, границей оно не служит -->"
    )
    rest = ours[len(MARK):].lstrip("\n") if ours.startswith(MARK) else ours
    return f"{MARK}\n\n{note}\n\n{rescued}\n\n{rest}"


def index_page(issues, board, stamp: str) -> str:
    flat = [(r, i) for r, lst in issues.items() for i in lst]
    open_n = sum(1 for _, i in flat if i.get("state") == "OPEN")
    lines = [
        "# Задачи",
        "",
        f"**Верх файлов снят:** {stamp} · **задач:** {len(flat)} "
        f"(открытых {open_n}, закрытых {len(flat) - open_n})",
        "",
        "Один файл на задачу. Сверху — поля, описание и комментарии из трекера, "
        "их обновляет `.agents/bin/backlog sync`. Снизу, под меткой, — наша работа: "
        "чем возобновлять, что опровергнуто, тупики. Скрипт низа не касается.",
        "",
        "Искать обычным `grep` по пространству — `gh search issues` сличает "
        "словоформы и по-русски находит примерно каждую пятую задачу.",
        "",
        "| Задача | Состояние | Доска | Название | Разбор |",
        "|---|---|---|---|---|",
    ]
    for repo, i in sorted(flat, key=lambda x: x[1].get("updatedAt") or "", reverse=True):
        prefix = REPOS[repo]
        fname = f"{prefix}-{i['number']:04d}.md"
        card = board.get((repo, i["number"]), {})
        ours = "есть" if has_ours(OUT / fname) else "—"
        title = i["title"].replace("|", "\\|")
        state = "открыта" if i.get("state") == "OPEN" else "закрыта"
        if i.get("movedTo"):
            state = f"перенесена в {i['movedTo']}, {state}"
        if i.get("reopened"):
            state = f"переоткрыта {when(i['reopened']['at'])[:10]}"
        if i.get("mergedClosers"):
            state += f", влит {merged_note(i)}"
        # Файла может не быть — отменённые задачи мы не заводим. Тогда ссылка
        # ведёт в трекер: строка в указателе остаётся, битой ссылки нет.
        target = fname if (OUT / fname).exists() else (i.get("url") or fname)
        lines.append(
            f"| [{prefix}#{i['number']}]({target}) | {state} "
            f"| {card.get('status') or '—'} | {title} | {ours} |"
        )
    return "\n".join(lines) + "\n"


def has_ours(path: Path) -> bool:
    """Есть ли под меткой что-то, кроме нетронутого каркаса.

    Сравнением с самим каркасом, а не эвристикой по строкам: первая версия
    считала «содержимым» вторую строку двухстрочного курсивного пояснения
    и показывала разбор у всех 181 задачи.
    """
    if not path.exists():
        return False
    squash = lambda t: " ".join(t.split())
    return squash(split_ours(path)) != squash(TEMPLATE)


def main() -> int:
    ap = argparse.ArgumentParser(prog="backlog sync", description=__doc__)
    ap.add_argument("--check", action="store_true",
                    help="не писать; перечислить задачи, у которых верх разошёлся")
    ap.add_argument("--selftest", action="store_true",
                    help="проверить сито секретов на образцах, в сеть не ходить")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    global OWNER, PROJECT_NUMBER, REPOS, BOARD_TITLE
    OWNER, PROJECT_NUMBER, REPOS, BOARD_TITLE = load_manifest()

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    issues = fetch_issues()
    lost = fetch_moved(issues)
    for repo, lst in issues.items():
        apply_marks(repo, lst, fetch_marks(repo))
    board = fetch_board()

    leaks = []
    for repo, lst in issues.items():
        for issue in lst:
            tag = f"{REPOS[repo]}#{issue['number']}"
            leaks += scan_secrets(f"{tag} тело", issue.get("body") or "")
            for c in issue.get("comments") or []:
                leaks += scan_secrets(f"{tag} комментарий", c.get("body") or "")
    if leaks:
        print("В трекере похоже на секреты — в репозиторий это класть нельзя:")
        for l in leaks[:20]:
            print(f"  {l}")
        print("Убрать из задачи и сменить доступ, потом синхронизировать.")
        return 2

    OUT.mkdir(parents=True, exist_ok=True)
    changed, created, kept, skipped = [], [], 0, 0
    rescued_files: list[str] = []

    for repo, lst in issues.items():
        for issue in lst:
            path = OUT / f"{REPOS[repo]}-{issue['number']:04d}.md"
            if skip_file(issue, path):
                skipped += 1
                continue
            card = board.get((repo, issue["number"]), {})
            ours = split_ours(path)
            top = upper_half(repo, issue, card, stamp)
            if path.exists():
                rescued = rescue_from_top(path.read_text(encoding="utf-8"), top)
                if rescued:
                    ours = with_rescued(ours, rescued, stamp.split()[0])
                    rescued_files.append(path.name)
            new = top + ours

            if path.exists():
                old = path.read_text(encoding="utf-8")
                # Строка со временем снимка меняется всегда — сравниваем без неё.
                strip = lambda t: "\n".join(
                    l for l in t.splitlines() if not l.startswith("> Верх файла")
                )
                if strip(old) == strip(new):
                    kept += 1
                    continue
                changed.append(path.name)
            else:
                created.append(path.name)

            if not args.check:
                path.write_text(new, encoding="utf-8")

    if not args.check:
        (OUT / "INDEX.md").write_text(index_page(issues, board, stamp), encoding="utf-8")

    verb = "разошлось" if args.check else "обновлено"
    tail = f", отменённых без файла: {skipped}" if skipped else ""
    print(f"без изменений: {kept}, {verb}: {len(changed)}, "
          f"заведено: {len(created)}{tail}")
    for n in (changed + created)[:20]:
        print(f"  {n}")
    if lost:
        print(f"\nфайлы без задачи в трекере — не найдена по номеру или нет доступа, "
              f"не тронуты: {len(lost)}")
        for n in lost[:20]:
            print(f"  {n}")

    tag = lambda r, i: f"{REPOS[r]}#{i['number']}"
    merged_open = [(r, i) for r, lst in issues.items() for i in lst if i.get("mergedClosers")]
    if merged_open:
        print(f"\nоткрыты, хотя закрывающий PR влит — закрыть или записать, "
              f"что осталось: {len(merged_open)}")
        for r, i in merged_open:
            print(f"  {tag(r, i)} ← {merged_note(i)}  {i['title'][:60]}")
    reopened = [(r, i) for r, lst in issues.items() for i in lst if i.get("reopened")]
    if reopened:
        print(f"\nпереоткрыты — были сделаны, сейчас нет: {len(reopened)}")
        for r, i in reopened:
            print(f"  {tag(r, i)} {when(i['reopened']['at'])} "
                  f"{i['reopened']['by']}  {i['title'][:60]}")

    if rescued_files:
        was = "нашлось" if args.check else "перенесено"
        print(f"\nтекст под короткой меткой {was} и принадлежит низу — "
              f"файлов {len(rescued_files)}:")
        for n in rescued_files:
            print(f"  {n}")
        print("Короткая метка границей не служит: писать под длинной, "
              "«скрипт эту часть не трогает».")
    if args.check:
        return 1 if (changed or created) else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
