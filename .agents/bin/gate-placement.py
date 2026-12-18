#!/usr/bin/env python3
# ведомый файл baseline: template/bin/gate-placement.py; правка — в dgtls/baseline, здесь затирается накатом
"""Размещение гейта в workflow: быстрый на PR, полный на мерже, выкладка ждёт набор.

    .agents/bin/gate-placement.py              проверить по GATE_* из .agents/guards.conf
    .agents/bin/gate-placement.py --workflow <файл> --branch <ветка> \\
        --fast <джоб> --full <джоб> --deploy <джоб> [--deploy <джоб>] [--suite <команда>]
    .agents/bin/gate-placement.py --selftest   контрольные случаи, в сеть не ходит

Код 0 — свойства на месте, 1 — есть нарушение, 2 — не настроено. Правило —
`.agents/rules/15-gate-placement.md`.

YAML читается отступами, без внешних библиотек: из workflow нужны `on`,
`concurrency`, а у джобов `name`, `if`, `needs` и `concurrency`. Выражения
не вычисляются — ищутся формы, которыми правило записывается.

`--suite` — строка шага, запускающего набор: быстрый джоб её не содержит,
полный содержит. Совпадение по границе слова: `make check` не находится в
`make check-fast`. Не задана — это свойство не проверяется, о чём печатается строка.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import re
import sys
import tempfile
from pathlib import Path

KEY = re.compile(r"""^( *)(?:"([^"]+)"|'([^']+)'|([\w.-]+)):(?:\s+(.*))?$""")
UNIQUE = re.compile(r"github\.(run_id|run_number|run_attempt|sha)\b")
IGNORES_CANCEL = re.compile(r"\b(always|cancelled|failure)\(\)")
CONF_KEYS = ("GATE_WORKFLOW", "GATE_BRANCH", "GATE_FAST_JOB", "GATE_FULL_JOB",
             "GATE_DEPLOY_JOBS", "GATE_SUITE")


def strip_comment(line: str) -> str:
    quote = ""
    for i, ch in enumerate(line):
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i].rstrip()
    return line.rstrip()


def indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def fields(lines: list[str]) -> dict[str, tuple[str, list[str]]]:
    """Ключи самого мелкого отступа: значение в строке и тело под ключом."""
    body = [ln for ln in lines if ln.strip()]
    if not body:
        return {}
    level = min(indent(ln) for ln in body)
    out: dict[str, tuple[str, list[str]]] = {}
    current = None
    for ln in body:
        m = KEY.match(ln)
        if indent(ln) == level and m:
            current = m.group(2) or m.group(3) or m.group(4)
            out[current] = ((m.group(5) or "").strip(), [])
        elif indent(ln) > level and current is not None:
            out[current][1].append(ln)
        elif indent(ln) <= level:
            current = None
    return out


def text(field: tuple[str, list[str]] | None) -> str:
    if field is None:
        return ""
    return "\n".join([field[0], *field[1]])


def items(field: tuple[str, list[str]] | None) -> list[str]:
    """Список YAML: `[a, b]`, скаляр или строки `- a`."""
    if field is None:
        return []
    inline, body = field
    if inline.startswith("["):
        return [x.strip().strip("'\"") for x in inline.strip("[]").split(",") if x.strip()]
    if inline:
        return [inline.strip("'\"")]
    return [ln.strip()[1:].strip().strip("'\"") for ln in body if ln.strip().startswith("-")]


def concurrency(field: tuple[str, list[str]] | None) -> tuple[str, str] | None:
    """(группа, cancel-in-progress) или None, если группы нет."""
    if field is None:
        return None
    inline, body = field
    if inline:
        return inline, "false"
    sub = fields(body)
    return text(sub.get("group")).strip(), text(sub.get("cancel-in-progress")).strip().lower()


def parse(workflow: str) -> tuple[dict, dict[str, dict]]:
    lines = [strip_comment(ln) for ln in workflow.splitlines()]
    top = fields(lines)
    jobs = {name: fields(body) for name, (_, body) in fields(top.get("jobs", ("", []))[1]).items()}
    return top, jobs


def job_named(jobs: dict[str, dict], context: str) -> str | None:
    """Обязательный контекст — это `name:` джоба, а без него его ключ."""
    for key, job in jobs.items():
        if text(job.get("name")).strip().strip("'\"") == context:
            return key
    return context if context in jobs and "name" not in jobs[context] else None


def waits_for(jobs: dict[str, dict], job: str, target: str, seen: frozenset = frozenset()) -> bool:
    """Отмена `target` пропускает `job`: путь по needs без always()/cancelled()."""
    for need in items(jobs[job].get("needs")):
        if need == target:
            return True
        if need in jobs and need not in seen and not IGNORES_CANCEL.search(text(jobs[need].get("if"))) \
                and waits_for(jobs, need, target, seen | {job}):
            return True
    return False


def runs_suite(job: dict, suite: str) -> bool:
    body = "\n".join(text(v) for v in job.values())
    return re.search(re.escape(suite) + r"(?![\w-])", body) is not None


def check(workflow: str, branch: str, fast: str, full: str, deploys: list[str],
          suite: str = "") -> list[str]:
    top, jobs = parse(workflow)
    bad: list[str] = []
    on = top.get("on")
    events = text(on)
    if not re.search(r"\bpull_request\b", events):
        bad.append("workflow не запускается на pull_request")
    # После мержа — push, а при автомерже из workflow — workflow_dispatch.
    if not re.search(r"\b(push|workflow_dispatch)\b", events):
        bad.append("workflow не запускается после мержа: нет ни push, ни workflow_dispatch")

    group = concurrency(top.get("concurrency"))
    if group and not re.search(r"github\.run_id\b", group[0]):
        bad.append("группа workflow без github.run_id: новый прогон ждёт старый, отмена набора опаздывает")

    fast_key = job_named(jobs, fast)
    if fast_key is None:
        bad.append(f"контекст {fast} не приходит ни от одного джоба — PR встанет навсегда")
    elif not re.search(r"event_name\s*==\s*['\"]pull_request['\"]", text(jobs[fast_key].get("if"))):
        bad.append(f"{fast}: if не ограничивает джоб событием pull_request")

    if full not in jobs:
        bad.append(f"нет джоба {full}")
    else:
        job = jobs[full]
        cond = text(job.get("if"))
        push_branches = items(fields(fields(on[1]).get("push", ("", []))[1]).get("branches")) if on else []
        on_branch = re.search(rf"github\.ref\s*==\s*['\"]refs/heads/{re.escape(branch)}['\"]", cond) or (
            re.search(r"event_name\s*==\s*['\"]push['\"]", cond) and push_branches == [branch])
        if not on_branch:
            bad.append(f"{full}: if не ограничивает джоб веткой {branch}")
        if re.search(r"event_name\s*==\s*['\"]pull_request['\"]", cond):
            bad.append(f"{full}: набор запускается на pull_request")
        cc = concurrency(job.get("concurrency"))
        if cc is None or cc[1] != "true":
            bad.append(f"{full}: нет своей группы с cancel-in-progress: true — мерж не вытесняет прогон")
        elif UNIQUE.search(cc[0]):
            bad.append(f"{full}: группа уникальна на прогон — вытеснять нечего")

    if suite:
        if fast_key and runs_suite(jobs[fast_key], suite):
            bad.append(f"{fast}: набор ({suite}) запускается на PR")
        if full in jobs and not runs_suite(jobs[full], suite):
            bad.append(f"{full}: набор ({suite}) не запускается")

    for deploy in deploys:
        if deploy not in jobs:
            bad.append(f"нет джоба {deploy}")
            continue
        job = jobs[deploy]
        if IGNORES_CANCEL.search(text(job.get("if"))) or (full in jobs and not waits_for(jobs, deploy, full)):
            bad.append(f"{deploy}: не ждёт {full} — вытесненный или красный мерж выкладывается")
        cc = concurrency(job.get("concurrency"))
        if cc is None or cc[1] != "false":
            bad.append(f"{deploy}: нет своей группы с cancel-in-progress: false — выкладку прервёт следующая")
        elif UNIQUE.search(cc[0]):
            bad.append(f"{deploy}: группа уникальна на прогон — выкладки идут одновременно")
    return bad


# --- контрольные случаи --------------------------------------------------------

GOOD = """\
name: gate
on:
  push:
    branches: [trunk]
  pull_request:
concurrency:
  group: gate-${{ github.ref }}-${{ github.ref == 'refs/heads/trunk' && github.run_id || 'shared' }}
  cancel-in-progress: ${{ github.ref != 'refs/heads/trunk' }}
jobs:
  fast:
    if: github.event_name == 'pull_request'   # контекст fast требуется набором
    runs-on: ubuntu-latest
    steps:
      - run: make check-fast
  full:
    if: github.event_name == 'push' && github.ref == 'refs/heads/trunk'
    concurrency:
      group: full-${{ github.ref }}
      cancel-in-progress: true
    runs-on: ubuntu-latest
    steps:
      - run: make check
  deploy:
    needs: [full]
    if: github.event_name == 'push'
    concurrency:
      group: deploy-${{ github.ref }}
      cancel-in-progress: false
    runs-on: ubuntu-latest
    steps:
      - run: ./deploy
"""

BUILD = "\n  build:\n    needs:\n      - full\n    runs-on: ubuntu-latest\n"

# (что меняется, замены «откуда → куда», None — обязан пропустить, иначе кусок отказа)
MUTATIONS: list[tuple[str, list[tuple[str, str]], str | None]] = [
    ("образец", [], None),
    ("группы workflow нет вовсе", [("concurrency:\n  group: gate-", "x-concurrency:\n  group: gate-")], None),
    ("выкладка ждёт через промежуточный джоб",
     [("needs: [full]", "needs: build"), ("./deploy\n", "./deploy\n" + BUILD)], None),
    ("контекст назван полем name", [("  fast:\n    if:", "  quick:\n    name: fast\n    if:")], None),
    ("выкладка не ждёт набор", [("    needs: [full]\n", "")], "deploy: не ждёт full"),
    ("выкладка ждёт через always()",
     [("if: github.event_name == 'push'\n    concurrency:\n      group: deploy",
       "if: always()\n    concurrency:\n      group: deploy")], "deploy: не ждёт full"),
    ("промежуточный джоб с !cancelled()",
     [("needs: [full]", "needs: build"),
      ("./deploy\n", "./deploy\n" + BUILD.replace("    needs:", "    if: ${{ !cancelled() }}\n    needs:"))],
     "deploy: не ждёт full"),
    ("выкладка прерывается", [("deploy-${{ github.ref }}\n      cancel-in-progress: false",
                               "deploy-${{ github.ref }}\n      cancel-in-progress: true")], "выкладку прервёт"),
    ("выкладки одновременно", [("deploy-${{ github.ref }}", "deploy-${{ github.run_id }}")],
     "выкладки идут одновременно"),
    ("группа workflow общая", [("&& github.run_id ||", "&& 'trunk' ||")], "группа workflow без github.run_id"),
    ("набор не вытесняется", [("cancel-in-progress: true", "cancel-in-progress: false")], "мерж не вытесняет"),
    ("группа набора на прогон", [("full-${{ github.ref }}", "full-${{ github.sha }}")], "вытеснять нечего"),
    ("набор на PR", [("github.event_name == 'push' && github.ref == 'refs/heads/trunk'",
                      "github.event_name == 'pull_request'")], "набор запускается на pull_request"),
    ("быстрый на push", [("if: github.event_name == 'pull_request'   #", "if: true   #")],
     "fast: if не ограничивает"),
    ("контекст переименован", [("  fast:\n", "  lint:\n")], "контекст fast не приходит"),
    ("набор в быстром джобе", [("make check-fast", "make check")], "fast: набор (make check)"),
    ("набор не запускается", [("make check\n", "make lint\n")], "full: набор (make check) не запускается"),
    ("набор по dispatch от автомержа",
     [("  push:\n    branches: [trunk]\n", "  workflow_dispatch:\n"),
      ("github.event_name == 'push' && github.ref", "github.event_name == 'workflow_dispatch' && github.ref"),
      ("needs: [full]\n    if: github.event_name == 'push'", "needs: [full]\n    if: github.event_name == 'workflow_dispatch'")],
     None),
    ("dispatch без ветки", [("  push:\n    branches: [trunk]\n", "  workflow_dispatch:\n"),
                            ("github.event_name == 'push' && github.ref == 'refs/heads/trunk'",
                             "github.event_name == 'workflow_dispatch'")],
     "full: if не ограничивает джоб веткой trunk"),
    ("ни push, ни dispatch", [("  push:\n    branches: [trunk]\n", "")], "нет ни push, ни workflow_dispatch"),
]


def selftest() -> int:
    failed = 0
    for what, edits, expected in MUTATIONS:
        workflow = GOOD
        for old, new in edits:
            if old not in workflow:
                break
            workflow = workflow.replace(old, new, 1)
        else:
            old = ""
        if old:
            failed += 1
            print(f"✗ {what}: заготовка не содержит заменяемого куска")
            continue
        report = check(workflow, "trunk", "fast", "full", ["deploy"], "make check")
        if expected is None and report:
            failed += 1
            print(f"✗ {what}: обязан пропустить, отбит — {report}")
        elif expected is not None and not any(expected in line for line in report):
            failed += 1
            print(f"✗ {what}: обязан отбить «{expected}», сказал — {report}")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / ".agents").mkdir()
        (root / ".agents" / "guards.conf").write_text("GATE_WORKFLOW=''\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            code = run([], root)
        if code != 2:
            failed += 1
            print("✗ ненастроенный проект не отвечает кодом 2")
    total = len(MUTATIONS) + 1
    if failed:
        print(f"gate-placement: провалено {failed} из {total}")
        return 1
    print(f"✓ gate-placement: {total} контрольных случаев")
    return 0


def read_conf(root: Path) -> dict[str, str]:
    conf = root / ".agents" / "guards.conf"
    if not conf.is_file():
        return {}
    pattern = re.compile(r"""^(GATE_\w+)=(?:'([^']*)'|"([^"]*)"|(\S*))\s*$""")
    out = {}
    for line in conf.read_text(encoding="utf-8").splitlines():
        m = pattern.match(line)
        if m and m.group(1) in CONF_KEYS:
            out[m.group(1)] = next(g for g in m.groups()[1:] if g is not None)
    return out


def run(argv: list[str], root: Path) -> int:
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--workflow")
    ap.add_argument("--branch")
    ap.add_argument("--fast")
    ap.add_argument("--full")
    ap.add_argument("--deploy", action="append")
    ap.add_argument("--suite")
    args = ap.parse_args(argv)
    conf = read_conf(root)
    workflow = args.workflow or conf.get("GATE_WORKFLOW", "")
    branch = args.branch or conf.get("GATE_BRANCH", "")
    fast = args.fast or conf.get("GATE_FAST_JOB", "")
    full = args.full or conf.get("GATE_FULL_JOB", "")
    deploys = args.deploy or conf.get("GATE_DEPLOY_JOBS", "").split()
    suite = args.suite if args.suite is not None else conf.get("GATE_SUITE", "")
    if not (workflow and branch and fast and full):
        print("gate-placement: не настроено — GATE_WORKFLOW, GATE_BRANCH, GATE_FAST_JOB, "
              "GATE_FULL_JOB в .agents/guards.conf")
        return 2
    path = Path(workflow) if Path(workflow).is_absolute() else root / workflow
    if not path.is_file():
        print(f"✗ нет workflow {workflow}")
        return 1
    report = check(path.read_text(encoding="utf-8"), branch, fast, full, deploys, suite)
    for line in report:
        print(f"✗ {line}")
    if not deploys:
        print("  выкладка не названа (GATE_DEPLOY_JOBS) — её ожидание набора не проверено")
    if not suite:
        print("  команда набора не названа (GATE_SUITE) — что набор не на PR, не проверено")
    if report:
        return 1
    print(f"✓ {workflow}: гейт размещён по .agents/rules/15-gate-placement.md")
    return 0


def main(argv: list[str]) -> int:
    if argv[1:2] == ["--selftest"]:
        return selftest()
    return run(argv[1:], Path(__file__).resolve().parents[2])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
