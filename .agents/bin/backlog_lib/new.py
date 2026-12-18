#!/usr/bin/env python3
# ведомый файл baseline: template/bin/backlog_lib/new.py; правка — в dgtls/baseline, здесь затирается накатом
"""Завести задачу из локального черновика, не потеряв разбор.

Исследование пишет черновик в `docs/tasks/draft-<что-нибудь>.md` в том же
формате, что и остальные файлы задач: сверху текст, который уедет в трекер,
снизу под меткой — наше (чем возобновлять, что опровергнуто, тупики).

    .agents/bin/backlog new docs/tasks/draft-repo-hygiene.md --repo la
        показывает, что будет заведено, и выходит с кодом 1

    .agents/bin/backlog new docs/tasks/draft-repo-hygiene.md --repo la --confirm
        заводит задачу, переименовывает файл в la-0332.md, верх подтягивает
        из трекера, низ оставляет байт в байт

Без `--confirm` не создаётся ничего. Правило проекта — новая задача заводится
только по явному приказу владельца, а «предложил» не равно «разрешили».
Здесь это сделано механикой, а не памятью агента: у Claude Code есть хук на
`gh issue create`, у Codex и Cursor его нет.

Тип задачи — `--type Bug|Feature|Task`, обязателен: вид задачи хранится в
одном месте, в типе issue, и метки его не повторяют. Метки — только
технические (`security`, `infra`, `tech-debt`); `Status` не трогаем, доска
ставит `Backlog`; `Priority` только на утверждённые блокеры пилота;
исполнитель — только на себя и только там, где делаешь сам.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
#: Номер доски Projects V2 из манифеста (`tracker_project`). Карточка
#: вешается через `gh project item-add`, не через `gh issue create --project`:
#: тот флаг ходит в Projects (classic), у организации уже отключён
#: (отказ GraphQL 06.11.2026, dgtls/baseline#199).
PROJECT_NUMBER = 0
#: Попытки `gh issue create`: таймаут 180 с на доске Projects случается и при
#: успешном создании (замер 30.11.2026), поэтому одна попытка не показатель.
CREATE_ATTEMPTS = 2
#: Название доски для превью. На привязку не влияет — только номер выше.
BOARD_TITLE = ""


def load_sibling(name: str):
    """Соседний модуль по пути: пакет не установлен, относительный импорт не
    работает — new.py сам подгружается через importlib."""
    path = Path(__file__).resolve().parent / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"backlog_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_sync():
    """Формат файла задачи описан в sync.py — берём оттуда, не копируем."""
    path = Path(__file__).resolve().parent / "sync.py"
    spec = importlib.util.spec_from_file_location("sync_tasks", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


S = load_sync()

#: Типы issue, которые заводит `new`. Вид задачи — одно значение отсюда.
ISSUE_TYPES = ("Bug", "Feature", "Task")
#: Метки, которые повторяют тип. Второй источник вида расходится с первым:
#: в проекте-источнике к 04.11.2026 тип стоял у 4 задач из 556, вид жил в
#: метках `bug`/`enhancement` у части задач и нигде у остальных.
KIND_LABELS = frozenset({"bug", "enhancement", "feature", "task"})


def args_ready(args) -> bool:
    """Черновик, репозиторий и тип — без любого из них задача не заводится."""
    return bool(args.draft and args.repo and args.type)


def kind_label_refusal(labels: list[str] | None) -> str | None:
    """Метка, которая повторяет тип, — отказ с причиной; иначе None."""
    bad = [lb for lb in labels or [] if lb.strip().lower() in KIND_LABELS]
    if not bad:
        return None
    return (f"метка {', '.join(bad)} повторяет тип задачи. Вид задачи — только "
            f"в --type ({'|'.join(ISSUE_TYPES)}), метки — технические")


#: Метка низа, набранная похоже, но не точно. Разделение при этом молча не
#: срабатывает, и наш разбор уезжает в трекер целиком — так вышло в источнике
#: 10.09.2026: агент взял метку из текста правила, где она была напечатана
#: короче настоящей. Отказ здесь дешевле правки уже заведённой задачи.
NEAR_MARK = re.compile(r"<!--[^>]*ниже наше[^>]*-->")


def split_draft(path: Path) -> tuple[str, str, str]:
    """Черновик → заголовок, тело для трекера, наша половина (с меткой)."""
    text = path.read_text(encoding="utf-8")
    if S.MARK not in text and NEAR_MARK.search(text):
        sys.exit(f"{path}: метка низа не та. Ровно эта строка, посимвольно:\n{S.MARK}")
    if S.MARK in text:
        top, tail = text.split(S.MARK, 1)
        ours = S.MARK + tail
    else:
        top, ours = text, S.TEMPLATE
    lines = top.strip().splitlines()
    if not lines or not lines[0].startswith("# "):
        sys.exit(f"{path}: первая строка должна быть заголовком «# Название задачи»")
    title = lines[0][2:].strip()
    body = "\n".join(lines[1:]).strip()
    if not title:
        sys.exit(f"{path}: пустой заголовок")
    return title, body, ours


def preview(repo: str, title: str, body: str, args) -> None:
    # Сито на голос печатается ДО тела: пометка, увиденная после простыни
    # текста, приходит уже после того, как взгляд по нему скользнул.
    load_sibling("spec_voice").report(body)
    print(f"репозиторий : {repo}")
    print(f"заголовок   : {title}")
    print(f"метки       : {', '.join(args.label) if args.label else '—'}")
    print(f"веха        : {args.milestone or '—'}")
    print(f"исполнитель : {'@me' if args.assign_me else '—'}")
    board = (
        f"{BOARD_TITLE or 'доска'} #{PROJECT_NUMBER}"
        if PROJECT_NUMBER
        else "— (tracker_project в манифесте не задан)"
    )
    print(f"доска       : {board}")
    print(f"тип         : {args.type}")
    print("--- тело ---")
    print(body if len(body) < 1200 else body[:1200] + "\n…")
    print("--- конец ---")


def issue_create_cmd(
    owner: str, repo: str, title: str, body: str, args
) -> list[str]:
    """Команда создания issue: без `--project` (classic API)."""
    cmd = ["gh", "issue", "create", "-R", f"{owner}/{repo}",
           "--title", title, "--body", body, "--type", args.type]
    for lb in args.label or []:
        cmd += ["--label", lb]
    if args.milestone:
        cmd += ["--milestone", args.milestone]
    if args.assign_me:
        cmd += ["--assignee", "@me"]
    return cmd


def project_item_add_cmd(
    owner: str, project_number: int, issue_url: str
) -> list[str]:
    """Карточка на Projects V2 по номеру доски из манифеста."""
    return [
        "gh", "project", "item-add", str(project_number),
        "--owner", owner, "--url", issue_url,
    ]


def create_issue(owner: str, repo: str, title: str, body: str, args) -> int:
    """Создать issue и повесить карточку; таймаут не выдаётся за отказ.

    Замер 30.11.2026: `gh issue create` подвисал на 180 с (`TimeoutExpired`), а
    задача при этом создавалась — повтор заводил дубль, а оператор видел отказ.
    Поэтому на таймауте ищем задачу по заголовку прежде, чем отказать.
    """
    cmd = issue_create_cmd(owner, repo, title, body, args)
    proc = None
    last_error = ""
    for attempt in range(1, CREATE_ATTEMPTS + 1):
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        except subprocess.TimeoutExpired:
            last_error = f"gh issue create не ответил за 180 с (попытка {attempt})"
            found = find_issue_by_title(owner, repo, title)
            if found:
                print(
                    f"{last_error}, но задача завелась: {owner}/{repo}#{found}"
                    " — продолжаю с ней, дубль не заказываю"
                )
                return attach_and_report(owner, repo, found)
            continue
        if proc.returncode != 0:
            sys.exit(f"gh issue create: {proc.stderr.strip()}")
        break
    else:
        sys.exit(
            f"{last_error}. Задача могла создаться — проверьте "
            f"`gh issue list -R {owner}/{repo} --search \"{title}\"` "
            "прежде чем заводить снова"
        )
    m = re.search(r"/issues/(\d+)", proc.stdout)
    if not m:
        sys.exit(f"не разобрал номер задачи из ответа: {proc.stdout.strip()!r}")
    print(proc.stdout.strip())
    return attach_and_report(owner, repo, int(m.group(1)))


def find_issue_by_title(owner: str, repo: str, title: str) -> int | None:
    """Номер открытой задачи с тем же заголовком; None — не нашли."""
    try:
        proc = subprocess.run(
            ["gh", "issue", "list", "-R", f"{owner}/{repo}", "--state", "open",
             "--search", f'"{title}" in:title', "--json", "number,title", "--limit", "10"],
            capture_output=True, text=True, timeout=60,
        )
    except subprocess.TimeoutExpired:
        return None
    if proc.returncode != 0:
        return None
    try:
        found = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        return None
    for issue in found:
        if str(issue.get("title", "")).strip() == title.strip():
            return int(issue["number"])
    return None


def attach_and_report(owner: str, repo: str, number: int) -> int:
    """Карточка на доске; отказ на ней задачу не отменяет."""
    if not PROJECT_NUMBER:
        return number
    url = f"https://github.com/{owner}/{repo}/issues/{number}"
    try:
        attach = subprocess.run(
            project_item_add_cmd(owner, PROJECT_NUMBER, url),
            capture_output=True, text=True, timeout=180,
        )
    except subprocess.TimeoutExpired:
        print(
            f"{repo}#{number} создана, но на доску #{PROJECT_NUMBER} не встала "
            "за 180 с — доска руками",
            file=sys.stderr,
        )
        return number
    if attach.returncode != 0:
        print(
            f"{repo}#{number} создана, но на доску #{PROJECT_NUMBER} "
            f"не встала: {attach.stderr.strip()}",
            file=sys.stderr,
        )
    return number


def check_type(owner: str, repo: str, number: int, expected: str) -> None:
    """Тип читается обратно: успешный ответ `create` не доказывает, что
    трекер его сохранил (в репозитории тип может быть не включён)."""
    proc = subprocess.run(["gh", "issue", "view", str(number), "-R", f"{owner}/{repo}",
                           "--json", "issueType", "--jq", ".issueType.name"],
                          capture_output=True, text=True, timeout=60)
    got = proc.stdout.strip()
    if got != expected:
        sys.exit(f"{repo}#{number}: тип в трекере «{got or '—'}», ожидался «{expected}». "
                 f"Включить типы issue в организации и поставить тип руками.")


def land(draft: Path, short: str, number: int, ours: str, out_dir: Path) -> Path:
    """Черновик становится файлом задачи: пока только наша половина.

    Верх допишет `backlog sync` — он же пишет его всем остальным, поэтому
    второго места, где собирается шапка, не появляется.
    """
    target = out_dir / f"{short}-{number:04d}.md"
    if target.exists():
        sys.exit(f"{target} уже существует — разбирайся руками, ничего не трогаю")
    target.write_text(ours if ours.endswith("\n") else ours + "\n", encoding="utf-8")
    draft.unlink()
    return target


def selftest() -> int:
    """Низ должен пережить приземление байт в байт. Сеть не нужна."""
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        ours_text = (S.MARK + "\n\n## Что опровергнуто\n\n"
                     "Гипотеза X убита замером 31.07: 27 из 132.\n")
        draft = d / "draft-proba.md"
        draft.write_text("# Название задачи\n\nТело для трекера.\n\n" + ours_text,
                         encoding="utf-8")

        title, body, ours = split_draft(draft)
        assert title == "Название задачи", title
        assert body == "Тело для трекера.", repr(body)

        target = land(draft, "la", 332, ours, d)
        assert not draft.exists(), "черновик должен исчезнуть"
        assert target.name == "la-0332.md", target.name
        assert target.read_text(encoding="utf-8") == ours_text, "низ изменился"

        # верх дописывается тем же кодом, что и у остальных задач
        stub = {"number": 332, "title": "Название задачи", "state": "OPEN",
                "url": "https://example.invalid/332", "body": "Тело для трекера.",
                "comments": [], "labels": [], "assignees": [], "author": None,
                "createdAt": None, "updatedAt": None, "closedAt": None,
                "milestone": None, "stateReason": None}
        S.REPOS = {"demo_backend": "app"}
        merged = S.upper_half("demo_backend", stub, {}, "тест") + S.split_ours(target)
        target.write_text(merged, encoding="utf-8")
        assert S.split_ours(target) == ours_text, "низ не пережил дописывание верха"
        assert merged.startswith("# app#332 — Название задачи"), merged[:40]

        # черновик без метки не должен терять тело
        d2 = d / "draft-bez-metki.md"
        d2.write_text("# Второй\n\nтолько тело\n", encoding="utf-8")
        t2, b2, o2 = split_draft(d2)
        assert b2 == "только тело" and S.MARK in o2

        # черновик с меткой, набранной по памяти: разбор под ней наружу не
        # уходит — прибор отказывает и печатает метку, какой она должна быть
        d3 = d / "draft-korotkaya-metka.md"
        d3.write_text(
            "# Третий\n\nТело для трекера.\n\n" + S.SHORT_MARK
            + "\n\n## Тупики\n\nНаружу не надо.\n",
            encoding="utf-8",
        )
        try:
            split_draft(d3)
        except SystemExit as stop:
            assert S.MARK in str(stop), "отказ не называет настоящую метку"
        else:
            raise AssertionError("черновик с короткой меткой принят — разбор уехал бы в трекер")

        # метка, повторяющая тип, — отказ; технические проходят
        assert kind_label_refusal(["Bug"]), "метка Bug прошла"
        assert kind_label_refusal(["infra", "enhancement"]), "метка enhancement прошла"
        assert kind_label_refusal(["infra", "tech-debt"]) is None, "техническая метка отклонена"
        assert kind_label_refusal(None) is None

        # без --type задача не заводится, неизвестный тип не принимается
        ap = build_parser()
        assert not args_ready(ap.parse_args(["d.md", "--repo", "la"])), "без --type принято"
        assert args_ready(ap.parse_args(["d.md", "--repo", "la", "--type", "Bug"]))

        # строка «Тип» в верхней половине
        stub2 = dict(stub, issueType={"name": "Bug"})
        assert "| **Тип** | Bug |" in S.upper_half("demo_backend", stub2, {}, "тест")
        assert "| **Тип** | — |" in S.upper_half("demo_backend", stub, {}, "тест")

        # доска — Projects V2 item-add, не classic --project у issue create
        ns = argparse.Namespace(
            type="Task", label=["infra"], milestone=None, assign_me=False,
        )
        create_cmd = issue_create_cmd("acme", "app", "T", "B", ns)
        assert "--project" not in create_cmd, create_cmd
        assert "--type" in create_cmd and "Task" in create_cmd
        add_cmd = project_item_add_cmd(
            "acme", 5, "https://github.com/acme/app/issues/1",
        )
        assert add_cmd == [
            "gh", "project", "item-add", "5",
            "--owner", "acme",
            "--url", "https://github.com/acme/app/issues/1",
        ], add_cmd

    print("самопроверка: низ переживает приземление и дописывание верха, "
          "черновик без метки разбирается, короткая метка не публикует разбор, "
          "без типа и с меткой вида задача не заводится, тип виден в верхе, "
          "доска через project item-add без classic --project")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="backlog new", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("draft", nargs="?", help="файл docs/tasks/draft-*.md")
    ap.add_argument("--repo", help="короткое имя (short) из манифеста репозиториев")
    ap.add_argument("--type", choices=ISSUE_TYPES,
                    help="тип задачи, обязателен — единственное место, где хранится её вид")
    ap.add_argument("--label", action="append", help="метка, можно несколько")
    ap.add_argument("--milestone", help="веха, например «Пилот»")
    ap.add_argument("--assign-me", action="store_true", help="назначить на себя")
    ap.add_argument("--confirm", action="store_true",
                    help="действительно завести задачу; без него только показ")
    ap.add_argument("--selftest", action="store_true", help="проверка без сети")
    return ap


def main() -> int:
    ap = build_parser()
    args = ap.parse_args()

    if args.selftest:
        return selftest()
    if not args_ready(args):
        ap.error("нужны файл черновика, --repo и --type "
                 f"({'|'.join(ISSUE_TYPES)}): вид задачи хранится только в типе")

    draft = Path(args.draft).resolve()
    if not draft.exists():
        sys.exit(f"нет файла {args.draft}")

    owner, project_number, repos, board = S.load_manifest()
    global BOARD_TITLE, PROJECT_NUMBER
    BOARD_TITLE = board
    PROJECT_NUMBER = project_number
    by_short = {v: k for k, v in repos.items()}
    if args.repo not in by_short:
        sys.exit(f"--repo {args.repo}: в манифесте такого нет, есть "
                 f"{', '.join(sorted(by_short))}")
    repo = by_short[args.repo]

    refusal = kind_label_refusal(args.label)
    if refusal:
        sys.exit(refusal)

    title, body, ours = split_draft(draft)

    leaks = S.scan_secrets("черновик", title + "\n" + body)
    if leaks:
        print("В черновике похоже на секреты — наружу это отправлять нельзя:")
        for l in leaks:
            print(f"  {l}")
        return 2

    preview(repo, title, body, args)

    if not args.confirm:
        print("\nНичего не заведено. Повторить с --confirm, "
              "получив явное разрешение владельца на эту задачу.")
        return 1

    number = create_issue(owner, repo, title, body, args)
    check_type(owner, repo, number, args.type)
    target = land(draft, args.repo, number, ours, S.OUT)
    print(f"черновик приземлился в {target.relative_to(ROOT)}")

    sync = subprocess.run([sys.executable, str(Path(__file__).parent / "sync.py")],
                          capture_output=True, text=True, timeout=300)
    print(sync.stdout.strip() or sync.stderr.strip())
    print("`Status` не трогаем: доска ставит `Backlog`.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
