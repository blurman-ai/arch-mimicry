#!/usr/bin/env python3
# ведомый файл baseline: template/guards/owned-dirs.py; правка — в dgtls/baseline, здесь затирается накатом
"""Сессия удаляет только те каталоги, которые создала сама.

PreToolUse для Bash и Write, одним входом два дела:

1. Учёт. `mkdir` в команде Bash и `Write` в несуществующий каталог записывают
   в реестр сессии верхний каталог, которого ещё нет: его создаст этот вызов.
2. Сторож. `rm -r`/`-R`/`--recursive` и `rmdir` пропускаются без вопроса, только
   если каждая цель лежит внутри каталога из реестра этой сессии или внутри её
   scratchpad. Иначе — отказ: это место прежнего `deny` в settings.json.
   Исключение (23.10.2026): `rmdir` без `-p`, все цели которого — пустые
   каталоги, пропускается и для чужих: данных он не теряет.

Каталог из реестра засчитывается, только если родился не раньше записи
(birth time): имя, записанное до неудачного `mkdir` и занятое потом чужим
каталогом, владения не даёт.

Ошибка сторожа на команде с удалением — отказ, не пропуск. На прочих командах
сторож молчит, чтобы собственный сбой не останавливал всю работу.

Зовут три харнесса через `owned-dirs-guard.sh`: Claude Code и Codex
(`tool_input.command`, `session_id`), Cursor (`command`, `conversation_id`,
ответ `permission`). Write есть только у Claude Code; в Codex и Cursor учёт
ведёт `mkdir` в команде. Перенесён из личного хука одной машины 25.10.2026,
чтобы работал в трёх харнессах и на любой машине (dgtls/baseline#157).

Контрольные случаи: .agents/bin/test-owned-dirs.sh.
"""

import json
import os
import re
import shlex
import subprocess
import sys
import time

STATE = os.environ.get("OWNED_DIRS_STATE") or os.path.expanduser("~/.claude/state/owned-dirs")
BIRTH_SLACK = 2.0  # секунды: запись в реестр идёт раньше mkdir
SUBST = set("$`*?[]{}")
DELETE_RE = re.compile(r"(^|[\s;&|(])(sudo\s+)?(rm|rmdir)(\s|$)")
WRAPPERS = {"xargs", "env", "bash", "sh", "zsh", "find", "timeout", "nice", "nohup",
            "command", "exec", "parallel", "watch"}
WRAPPED_DELETE_RE = re.compile(r"(^|[\s;&|'\"(])(rm\s+(-\S*[rR]|--recursive)|rmdir(\s|$))")
REDIRECT_RE =re.compile(r"\d*>&\d+|\d*&?>{1,2}\s*[^\s;&|]+|\d*<\s*[^\s;&|]+")
# Рекурсивное удаление на месте команды; `docker rm -f`, `git rm -r`, `rmdir` в
# тексте сообщения его не дают.
RECURSIVE_RE = re.compile(r"(^|[;&|(]|&&|\|\|)\s*(sudo\s+)?(rm\s+(-\S*[rR]|--recursive)|rmdir\s)", re.M)
HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
SHELLS = {"bash", "sh", "zsh", "ssh"}


def strip_heredocs(cmd):
    """Команда без тел heredoc и тела, которые уйдут в оболочку.

    Тело heredoc — данные: апостроф в тексте ломал shlex, и сторож отказывал по
    любому `rm` в строке (43 отказа «команду не разобрать» за две недели в проекте-потребителе,
    dgtls/baseline#157). Тело, поданное в `bash`/`sh`/`ssh`, — команды;
    оно возвращается отдельно и судится как обёртка.
    """
    lines, kept, fed, i = cmd.split("\n"), [], [], 0
    while i < len(lines):
        line = lines[i]
        kept.append(line)
        marks = HEREDOC_RE.findall(line)
        i += 1
        for _, word in marks:
            body = []
            while i < len(lines) and lines[i].strip() != word:
                body.append(lines[i])
                i += 1
            i += 1
            head = re.split(r"[;&|]", line.split("<<")[0])[-1].split()
            if head and os.path.basename(head[0]) in SHELLS:
                fed.append("\n".join(body))
    return "\n".join(kept), fed


DIALECT = "codex"


def out(decision, reason):
    if DIALECT == "cursor":
        print(json.dumps({"permission": decision, "user_message": reason,
                          "agent_message": reason}, ensure_ascii=False))
    else:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }}, ensure_ascii=False))
    sys.exit(0)


def registry(session):
    return os.path.join(STATE, f"{session}.list")


def record(session, path):
    os.makedirs(STATE, exist_ok=True)
    with open(registry(session), "a", encoding="utf-8") as f:
        f.write(f"{time.time():.3f}\t{path}\n")


def owned_roots(session):
    roots = []
    try:
        with open(registry(session), encoding="utf-8") as f:
            for line in f:
                ts, _, path = line.rstrip("\n").partition("\t")
                if path:
                    roots.append((float(ts), path))
    except FileNotFoundError:
        pass
    return roots


def topmost_missing(path):
    """Верхний несуществующий каталог на пути к `path`; None, если путь уже есть."""
    path = os.path.abspath(path)
    top = None
    while not os.path.lexists(path):
        top = path
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return top


def split_commands(cmd):
    cmd = REDIRECT_RE.sub(" ", cmd.replace("\n", " ; "))
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=";&|()")
    lex.whitespace_split = True
    lex.commenters = ""
    cur, cmds = [], []
    for tok in lex:
        if set(tok) <= set(";&|()"):
            if cur:
                cmds.append(cur)
            cur = []
        else:
            cur.append(tok)
    if cur:
        cmds.append(cur)
    return cmds


def resolve(base, arg):
    """Абсолютный путь или None, если цель заранее не известна."""
    if base is None or SUBST & set(arg):
        return None
    if arg == "~" or arg.startswith("~/"):
        arg = os.path.expanduser(arg)
    elif arg.startswith("~"):
        return None
    return os.path.normpath(os.path.join(base, arg))


def operands(argv):
    res, opts_done = [], False
    for a in argv[1:]:
        if not opts_done and a == "--":
            opts_done = True
        elif not opts_done and a.startswith("-") and a != "-":
            continue
        else:
            res.append(a)
    return res


def recursive(argv):
    for a in argv[1:]:
        if a == "--":
            return False
        if a == "--recursive":
            return True
        if a.startswith("-") and not a.startswith("--") and ("r" in a or "R" in a):
            return True
    return False


def parents(argv):
    """`rmdir -p`/`--parents` удаляет и родителей — их пустота заранее не видна."""
    for a in argv[1:]:
        if a == "--":
            return False
        if a == "--parents" or (a.startswith("-") and not a.startswith("--") and "p" in a):
            return True
    return False


def empty_dir(path):
    return bool(path) and os.path.isdir(path) and not os.path.islink(path) and not os.listdir(path)


def birth(path):
    """Время рождения каталога; 0 — ФС его не хранит; None — каталога нет.

    Python 3.12 на Linux `st_birthtime` не отдаёт, statx есть у `stat -c %W`.
    """
    if not os.path.lexists(path):
        return None
    # macOS и BSD отдают время рождения прямо в stat; `stat -c` там нет вовсе.
    born = getattr(os.stat(path), "st_birthtime", None)
    if born is not None:
        return float(born)
    r = subprocess.run(["stat", "-c", "%W", path], capture_output=True, text=True)
    try:
        return float(r.stdout.strip() or 0)
    except ValueError:
        return 0.0


def owned(path, session, roots):
    # Сравниваются физические пути с обеих сторон: на macOS /tmp и /var —
    # симлинки на /private/…, и цель после realpath иначе не совпала бы с корнем.
    real = os.path.realpath(path)
    if real.startswith(("/tmp/claude-", "/private/tmp/claude-")) \
            and f"/{session}/" in real + "/":
        return True  # scratchpad этой сессии
    for ts, root in roots:
        root = os.path.realpath(root)
        if real != root and not real.startswith(root.rstrip("/") + "/"):
            continue
        born = birth(root)
        if born is None:
            continue
        if not born or born >= ts - BIRTH_SLACK:
            return True
    return False


def bash(data, session):
    cmd = (data.get("tool_input") or {}).get("command") or data.get("command") or ""
    base = data.get("cwd") or os.getcwd()
    cmd, fed = strip_heredocs(cmd)
    gated, checks = False, []
    for body in fed:
        if WRAPPED_DELETE_RE.search(body):
            gated = True
            checks.append((None, "удаление в heredoc оболочки"))
    try:
        cmds = split_commands(cmd)
    except ValueError:
        if RECURSIVE_RE.search(cmd):
            out("deny", "Рекурсивное удаление: команду не разобрать, цели не известны.")
        cmds = []

    for argv in cmds:
        sudo = bool(argv) and argv[0] == "sudo"
        if sudo:
            argv = argv[1:]
        if not argv:
            continue
        name = os.path.basename(argv[0])
        if name == "cd":
            base = resolve(base, argv[1]) if len(argv) > 1 else os.path.expanduser("~")
        elif name == "mkdir":
            for t in operands(argv):
                p = resolve(base, t)
                top = p and topmost_missing(p)
                if top:
                    record(session, top)
        elif name in WRAPPERS and WRAPPED_DELETE_RE.search(" ".join(argv[1:])):
            # Цель у обёртки становится известна только при исполнении.
            gated = True
            checks.append((None, f"удаление через {name}"))
        elif name == "rmdir" and not sudo and not parents(argv) and operands(argv) and all(
            empty_dir(resolve(base, t)) for t in operands(argv)
        ):
            # Решение владельца 23.10.2026: `rmdir` пустого каталога без `-p`
            # данных не теряет — пропускается и для чужого.
            gated = True
        elif (name == "rm" and recursive(argv)) or name == "rmdir":
            gated = True
            targets = operands(argv)
            if sudo or not targets:
                checks.append((None, "sudo" if sudo else "цель не названа"))
            for t in targets:
                checks.append((resolve(base, t), t))

    if not gated:
        return
    roots = owned_roots(session)
    foreign = [shown for p, shown in checks if p is None or not owned(p, session, roots)]
    if foreign:
        out("deny", "Рекурсивно удалять можно только каталоги, созданные этой сессией. "
                    f"Не её: {', '.join(foreign)}. Реестр: {registry(session)}. "
                    "Удалить руками владельцу — назвать это строкой в отчёте.")
    out("allow", "Каталог создан этой сессией — удаление в пределах владения.")


def main(data):
    global DIALECT
    if "tool_input" not in data and "command" in data:
        DIALECT = "cursor"
    session = data.get("session_id") or data.get("conversation_id") or ""
    if not session:
        return
    tool = data.get("tool_name") or ("Bash" if DIALECT == "cursor" else "")
    if tool == "Write":
        fp = (data.get("tool_input") or {}).get("file_path") or ""
        if fp:
            cwd = data.get("cwd") or os.getcwd()
            top = topmost_missing(os.path.dirname(os.path.join(cwd, fp)))
            if top:
                record(session, top)
    elif tool == "Bash":
        bash(data, session)


if __name__ == "__main__":
    raw = sys.stdin.read()
    try:
        main(json.loads(raw))
    except SystemExit:
        raise
    except Exception as e:
        if DELETE_RE.search(raw):
            out("deny", f"Сторож владения каталогами упал ({type(e).__name__}: {e}); удаление не пропущено.")
