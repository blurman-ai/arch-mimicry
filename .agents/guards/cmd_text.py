#!/usr/bin/env python3
# ведомый файл baseline: template/guards/cmd_text.py; правка — в dgtls/baseline, здесь затирается накатом
"""Текст команды Bash для сторожей: что она пишет в файлы, присвоения, звенья ssh.

Файл, который та же команда пишет (heredoc в файл и следом вызов, читающий
этот файл), к моменту хука ещё не на диске, и сторож искал его там; `ssh хост
'a | b; c'` резался по разделителям внутри кавычек. Разбор — здесь, один на всех
сторожей (dgtls/baseline#157). Тела heredoc из текста для поиска вызовов
вынимает `guards_bare` в `guards-lib.sh`, а не этот модуль.

    cmd_text.py written <путь>     что команда пишет в <путь> (heredoc или printf/echo); код 1 — не пишет
    cmd_text.py ssh-segments       вызовы ssh по одному на строку, кавычки не режутся
    cmd_text.py remote-parts       звенья удалённой команды ssh: first|pipe<TAB>часть
    cmd_text.py edit-targets       файлы, которые команда правит: sed -i, perl -i, >, >>, tee
    cmd_text.py expand <строка>    раскрыть переменные, присвоенные в команде
    cmd_text.py repro-fields       вызовы repro-field: ссылка<TAB>запись, по одному на строку

Команда — на stdin. Каталог команды для относительных путей — `CMD_TEXT_BASE`.
Контрольные случаи — `.agents/bin/test-guards.sh`.
"""
import os
import re
import sys

HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
TARGET = re.compile(r"(?:>>?|\btee\s+(?:-a\s+)?)\s*(['\"]?)([^\s;&|<>'\"]+)\1")
ASSIGN = re.compile(r"(?:^|[;&|\n(]|&&)\s*([A-Za-z_][A-Za-z0-9_]*)=([^\s;&|$`'\"]+)")
PRINTF = re.compile(
    r"(?:^|[;&|\n(]|&&)\s*(printf|echo)\s+(?:-e\s+)?'([^']*)'[^;&|\n>]*>>?\s*(['\"]?)([^\s;&|<>'\"]+)\3")


LOCAL_REDIRECT = re.compile(r"\d*>&\d+|\d*>>?\s*/dev/null")
SHELLS = {"bash", "sh", "zsh", "dash", "ssh", "sudo"}


def split_heredocs(cmd):
    """(команда без тел heredoc, [(строка с <<, тело)]).

    Тело, поданное в оболочку (`bash <<EOF`, `ssh хост <<EOF`), — команды, а не
    данные: оно остаётся в тексте, и сторожа его судят.
    """
    lines, kept, docs, i = cmd.split("\n"), [], [], 0
    while i < len(lines):
        line = lines[i]
        kept.append(line)
        i += 1
        for _, word in HEREDOC.findall(line):
            body = []
            while i < len(lines) and lines[i].strip() != word:
                body.append(lines[i])
                i += 1
            i += 1
            docs.append((line, "\n".join(body) + "\n"))
            head = re.split(r"[;&|(]", line.split("<<")[0])[-1].split()
            if head and os.path.basename(head[0]) in SHELLS:
                kept.extend(body)
    return "\n".join(kept), docs


def assigned(cmd):
    return dict(ASSIGN.findall(split_heredocs(cmd)[0]))


def expand(cmd, value):
    names = assigned(cmd)
    return re.sub(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", lambda m: names.get(m.group(1), m.group(0)), value)


def norm(cmd, path):
    base = os.environ.get("CMD_TEXT_BASE") or "."
    return os.path.normpath(os.path.join(base, os.path.expanduser(expand(cmd, path))))


def written(cmd):
    """{путь: текст}, который команда пишет heredoc-ом или printf/echo в кавычках."""
    out = {}
    stripped, docs = split_heredocs(cmd)
    for line, body in docs:
        target = TARGET.search(line.split("<<")[0]) or TARGET.search(line)
        if target:
            out[norm(cmd, target.group(2))] = body
    for verb, text, _, path in PRINTF.findall(stripped):
        if verb == "printf" or "\\n" in text:
            text = text.replace("\\n", "\n")
        out[norm(cmd, path)] = text if text.endswith("\n") else text + "\n"
    return out


def ssh_segments(cmd):
    """Каждый вызов ssh целиком: разделители внутри кавычек его не режут."""
    stripped = split_heredocs(cmd)[0]
    segs, cur, quote, i = [], "", None, 0
    while i < len(stripped):
        ch = stripped[i]
        if quote:
            cur += ch
            if ch == "\\" and quote == '"' and i + 1 < len(stripped):
                cur += stripped[i + 1]
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            cur += ch
        elif LOCAL_REDIRECT.match(stripped, i):
            # `2>&1`, `2>/dev/null` вне кавычек — перенаправление локальной
            # оболочки: `&` в нём не разделитель, а в удалённую команду оно не
            # входит.
            i = LOCAL_REDIRECT.match(stripped, i).end()
            continue
        elif ch in ";&|\n":
            segs.append(cur)
            cur = ""
        else:
            cur += ch
        i += 1
    segs.append(cur)
    return [s.strip() for s in segs if re.match(r"\s*(\S+=\S*\s+)*ssh\s", s)]


def remote_parts(text):
    """Звенья удалённой команды: `first<TAB>часть` после ; && || и начала,
    `pipe<TAB>часть` после одиночного `|`. Кавычки звено не режут."""
    parts, cur, kind, quote, i = [], "", "first", None, 0
    while i < len(text):
        ch = text[i]
        if quote:
            cur += ch
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            cur += ch
        elif ch in ";&|\n":
            two = text[i:i + 2]
            parts.append((kind, cur))
            cur = ""
            kind = "pipe" if ch == "|" and two != "||" else "first"
            if two in ("&&", "||"):
                i += 1
        else:
            cur += ch
        i += 1
    parts.append((kind, cur))
    return [(k, c.strip()) for k, c in parts if c.strip()]


def redirect_targets(text):
    """Пути перенаправления `>`/`>>` — только там, где `>` действительно пишет.

    Замер 30.11.2026: регулярное выражение по всему тексту считало правкой
    `docker inspect --format '{{.Source}}->{{.Destination}}'`, SQL
    `settings_json->>'fallback_route'`, `echo "a -> b"` и `grep 'x -> y'` — то
    есть чтение, ради которого сторож и не писался. Поэтому `>` ищется
    посимвольно с учётом кавычек и шаблона `{{ … }}`; `-` перед ним (`->`,
    `->>`), `&`/`<` и цифра (`2>&1`, `2>/dev/null`) — не запись.
    """
    out, quote, in_template = [], None, False
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if in_template:
            if text.startswith("}}", i):
                in_template = False
                i += 2
            else:
                i += 1
            continue
        if quote:
            if ch == "\\" and quote == '"' and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if text.startswith("{{", i):
            in_template = True
            i += 2
            continue
        if ch in "'\"":
            quote = ch
            i += 1
            continue
        if ch != ">":
            i += 1
            continue
        prev = text[i - 1] if i else ""
        # `->`/`->>` (SQL и JSON), `2>&1`, `>&2`: не запись в файл.
        if prev in "-<>&" or prev.isdigit():
            i += 1
            continue
        j = i + 1
        if j < n and text[j] == ">":
            j += 1
        while j < n and text[j] in " \t":
            j += 1
        if j < n and text[j] in "'\"":
            close = text.find(text[j], j + 1)
            close = n if close < 0 else close
            target, i = text[j + 1:close], close + 1
        else:
            k = j
            while k < n and text[k] not in " \t;&|<>'\"\n":
                k += 1
            target, i = text[j:k], k
        if target and target != "/dev/null" and not target.startswith("&"):
            out.append(target)
    return out


def edit_targets(cmd):
    """Файлы, которые команда правит на месте или перезаписывает: `sed -i`,
    `perl -i`, перенаправление `>`/`>>`, `tee`. Пути — как написаны."""
    import shlex
    stripped = split_heredocs(cmd)[0]
    out = redirect_targets(stripped)
    for seg in re.split(r"[;&|\n]", stripped):
        try:
            argv = shlex.split(seg)
        except ValueError:
            continue
        if not argv:
            continue
        name = os.path.basename(argv[0])
        if name in ("sed", "perl") and any(a.startswith("-i") or a == "--in-place" or a.startswith("-pi") for a in argv[1:]):
            files, skip = [], False
            script_seen = any(a in ("-e", "--expression") for a in argv[1:])
            for a in argv[1:]:
                if skip:
                    skip = False
                    continue
                if a in ("-e", "--expression", "-f"):
                    skip = True
                    continue
                if a.startswith("-"):
                    continue
                if not script_seen:
                    script_seen = True
                    continue
                files.append(a)
            out.extend(files)
        elif name == "tee":
            out.extend(a for a in argv[1:] if not a.startswith("-"))
    return out


def repro_fields(cmd):
    """[(ссылка, запись)] из вызовов `repro-field <ссылка> <запись…>` в команде.

    Прибор пишет поле в файл задачи, но в связке `repro-field … && gh pr create`
    к моменту хука файл ещё прежний: гейт судит поле по самому вызову, как тело
    PR по heredoc той же команды (dgtls/baseline#157).
    """
    import shlex
    lex = shlex.shlex(split_heredocs(cmd)[0], posix=True, punctuation_chars=";&|()")
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        toks = list(lex)
    except ValueError:
        return []
    out, i = [], 0
    while i < len(toks):
        if os.path.basename(toks[i]) == "repro-field":
            args, j = [], i + 1
            while j < len(toks) and not set(toks[j]) <= set(";&|()"):
                args.append(toks[j])
                j += 1
            if len(args) >= 2 and not args[0].startswith("-"):
                out.append((args[0], " ".join(args[1:])))
            i = j
        else:
            i += 1
    return out


def main(argv):
    cmd = sys.stdin.read()
    if argv[:1] == ["written"] and len(argv) == 2:
        text = written(cmd).get(norm(cmd, argv[1]))
        if text is None:
            return 1
        sys.stdout.write(text)
    elif argv[:1] == ["ssh-segments"]:
        for seg in ssh_segments(cmd):
            print(seg.replace("\n", " "))
    elif argv[:1] == ["remote-parts"]:
        for kind, part in remote_parts(cmd):
            print(f"{kind}\t{part}")
    elif argv[:1] == ["edit-targets"]:
        for path in edit_targets(cmd):
            print(norm(cmd, path))
    elif argv[:1] == ["repro-fields"]:
        for ref, text in repro_fields(cmd):
            print(f"{ref}\t{text}".replace("\n", " "))
    elif argv[:1] == ["expand"] and len(argv) == 2:
        sys.stdout.write(expand(cmd, argv[1]))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
