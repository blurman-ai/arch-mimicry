"""Web page for manual labelling of the #005 audit sheets and the #008 precedent pairs.

Shows one item at a time (commit message and diff, file content, code fragments) from the
local clones, hides model labels, and writes `human_label` / comment straight into the CSV.
Standard library only; listens on 127.0.0.1 (expose it with `bb connect expose <port>`).

    python3 scripts/label_server.py --port 8765

Git reads the local blobless clones; blobs missing for a shown commit are fetched once from
the public origin (git only). Arguments come from the sheets and are validated (hex SHA,
repo id digits). `--prefetch` renders every item once so the pages open fast.
"""
from __future__ import annotations

import argparse
import csv
import html
import io
import os
import re
import subprocess
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANN = ROOT / "data" / "annotations"
CLONE_DIRS = [ROOT / "data" / "cache" / "repos", ROOT / "tmp" / "wave2_006" / "data" / "cache" / "repos"]
LOCK = threading.Lock()
SHA = re.compile(r"^[0-9a-f]{7,40}$")

SHEETS = {
    "attr_post": {
        "title": "1. Немаркированные коммиты после прихода агента (главное для #015)",
        "file": "audit_2026-12/attribution.csv", "label": "human_label", "comment": "comment",
        "filter": lambda r: r["attribution_role"] == "human_proxy" and r["phase"] == "post_marker",
        "labels": [("agent", "агент"), ("human", "человек"), ("unclear", "неясно")],
        "hint": "Кто написал этот коммит? Подписи агента нет. Если агент — в комментарии механизм: squash, trailer_removed, edited_after_agent, other.",
        "kind": "commit",
    },
    "pairs": {
        "title": "2. Пары #008: скопирован ли новый код с соседнего",
        "file": "precedent_pairs_2026-12-19.csv", "label": "human_label", "comment": "human_comment",
        "filter": lambda r: True,
        "labels": [("copy", "скопировано / по образцу"), ("self_edit", "правка того же места"), ("not_copy", "не копия"), ("unclear", "неясно")],
        "hint": "Новый фрагмент написан по образцу соседнего (прецедента)? self_edit — это тот же старый блок, просто изменённый.",
        "kind": "pair",
    },
    "occ": {
        "title": "3. Новые вхождения долга: действительно новое?",
        "file": "audit_2026-12/new_occurrences.csv", "label": "human_label", "comment": "comment",
        "filter": lambda r: True,
        "labels": [("new", "новое"), ("moved", "перенос / копия"), ("edited_old", "правка старого"), ("unclear", "неясно")],
        "hint": "Вид долга в этом файле после коммита — новый, перенесённый или это правка старого?",
        "kind": "occurrence",
    },
    "attr_rest": {
        "title": "4. Остальные коммиты аудита атрибуции",
        "file": "audit_2026-12/attribution.csv", "label": "human_label", "comment": "comment",
        "filter": lambda r: not (r["attribution_role"] == "human_proxy" and r["phase"] == "post_marker"),
        "labels": [("agent", "агент"), ("human", "человек"), ("unclear", "неясно")],
        "hint": "Кто написал этот коммит? Подписи агента в сообщении могут быть видны — оценивайте по сути.",
        "kind": "commit",
    },
    "files": {
        "title": "5. Файлы: свой код или нет",
        "file": "audit_2026-12/owncode_files.csv", "label": "human_label", "comment": "comment",
        "filter": lambda r: True,
        "labels": [(x, x) for x in ("own", "test", "vendor", "generated", "docs", "config", "example", "binary", "data", "unclear")],
        "hint": "Истинная категория файла. Если не совпадает с правилом — в комментарии glob и причина.",
        "kind": "file",
    },
    "trees": {
        "title": "6. Спорные деревья: классификация в целом верна?",
        "file": "audit_2026-12/owncode_trees.csv", "label": "human_label", "comment": "comment",
        "filter": lambda r: True,
        "labels": [("ok", "верно"), ("wrong", "есть ошибка"), ("unclear", "неясно")],
        "hint": "При «есть ошибка» — в комментарии пути или glob'ы и нужная категория.",
        "kind": "tree",
    },
}
HIDDEN = {"model_label", "model_score", "agent_review_label", "agent_review_note", "closer_than_null",
          "local_distance", "null_distance"}


def read_sheet(name):
    s = SHEETS[name]
    with open(ANN / s["file"], newline="", encoding="utf-8") as f:
        rd = csv.DictReader(f)
        return rd.fieldnames, list(rd)


def items(name):
    _, rows = read_sheet(name)
    return [r for r in rows if SHEETS[name]["filter"](r)]


def save(name, key_field, key, label, comment):
    s = SHEETS[name]
    path = ANN / s["file"]
    with LOCK:
        fields, rows = read_sheet(name)
        for r in rows:
            if r[key_field] == key:
                r[s["label"]] = label
                r[s["comment"]] = comment
                break
        else:
            raise KeyError(key)
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=fields)  # same dialect as the generator: \r\n
        w.writeheader()
        w.writerows(rows)
        tmp = path.with_suffix(".csv.tmp")
        tmp.write_bytes(buf.getvalue().encode("utf-8"))
        os.replace(tmp, path)


def key_of(name, r):
    return ("pair_id", r["pair_id"]) if name == "pairs" else ("annotation_id", r["annotation_id"])


def clone(repo_id):
    if not str(repo_id).isdigit():
        return None
    for d in CLONE_DIRS:
        p = d / str(repo_id)
        if p.exists():
            return p
    return None


def _run_git(repo, args, lazy):
    env = {"PATH": "/usr/bin:/bin", "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"}
    if not lazy:
        env["GIT_NO_LAZY_FETCH"] = "1"
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=repo, capture_output=True,
                          text=True, errors="replace", timeout=180 if lazy else 30, env=env)


def git(repo, *args, limit=60000):
    """Local first; if blobs of this commit are missing in the blobless clone, fetch them
    from the public origin (git only, nothing from the repository is executed)."""
    try:
        out = _run_git(repo, args, lazy=False)
        if out.returncode != 0 and "promisor remote" in out.stderr:
            out = _run_git(repo, args, lazy=True)
        text = out.stdout if out.returncode == 0 else (out.stdout + out.stderr)
    except subprocess.TimeoutExpired:
        text = "(git: таймаут — попробуйте обновить страницу)"
    return text if len(text) <= limit else text[:limit] + "\n… (обрезано)"


def pre(text, cls=""):
    return f'<pre class="{cls}">{html.escape(text)}</pre>'


def diff_html(text):
    out = []
    for line in html.escape(text).splitlines():
        c = "add" if line.startswith("+") and not line.startswith("+++") else "del" if line.startswith("-") and not line.startswith("---") else ""
        out.append(f'<span class="{c}">{line}</span>')
    return '<pre class="diff">' + "\n".join(out) + "</pre>"


def render_item(name, r):
    kind = SHEETS[name]["kind"]
    repo = clone(r.get("repo_id", ""))
    sha = r.get("sha", "")
    parts = [f'<p class="meta">{html.escape(r.get("full_name", ""))} · <code>{html.escape(sha[:12])}</code> · {html.escape(r.get("committed_at", ""))}</p>']
    if kind == "commit":
        parts.append(f'<p class="meta">добавлено своих строк: {html.escape(r.get("added_own_lines", ""))}</p>')
        parts.append("<h3>Сообщение коммита</h3>" + pre(r.get("commit_message", "")))
        if repo and SHA.match(sha):
            parts.append("<h3>Изменения</h3>" + pre(git(repo, "show", "--stat", "--format=", sha, limit=6000)))
            parts.append(diff_html(git(repo, "show", "--format=", "-U3", sha)))
        else:
            parts.append("<p>Клон не найден.</p>")
    elif kind == "occurrence":
        parts.append(f'<p class="meta">файл <code>{html.escape(r["path"])}</code> · вид <b>{html.escape(r["kind"])}</b> · было {html.escape(r["old_count"])} → стало {html.escape(r["new_count"])}</p>')
        parts.append(pre(r.get("evidence", ""), "small"))
        if repo and SHA.match(sha):
            parts.append(diff_html(git(repo, "show", "--format=", "-U8", sha, "--", r["path"])))
    elif kind == "pair":
        parts.append(f'<p class="meta">вид <b>{html.escape(r["kind"])}</b> · язык {html.escape(r["language"])}</p>')
        parts.append(f'<div class="cols"><div><h3>Новый фрагмент</h3><p class="meta">{html.escape(r["new_path"])}:{html.escape(r["new_line"])}</p>{pre(r["new_code"])}</div>'
                     f'<div><h3>Соседний прецедент (у родителя)</h3><p class="meta">{html.escape(r["precedent_path"])}:{html.escape(r["precedent_line"])}</p>{pre(r["precedent_code"])}</div></div>')
        if repo and SHA.match(sha):
            parts.append("<details><summary>Дифф коммита по файлу нового фрагмента</summary>" + diff_html(git(repo, "show", "--format=", "-U5", sha, "--", r["new_path"])) + "</details>")
    elif kind == "file":
        parts.append(f'<p class="meta">файл <code>{html.escape(r["path"])}</code> · правило: <b>{html.escape(r["category"])}</b> ({html.escape(r["reason"])}) · {html.escape(r["loc"])} строк</p>')
        if repo and SHA.match(sha):
            parts.append(pre(git(repo, "show", f"{sha}:{r['path']}", limit=20000)))
    elif kind == "tree":
        parts.append(f'<p class="meta">свой код: {html.escape(r["own_files"])} файлов, {html.escape(r["own_loc"])} строк · vendor: {html.escape(r["vendor_files"])} · generated: {html.escape(r["generated_files"])} · причина отбора: {html.escape(r["selection_reason"])}</p>')
        parts.append("<h3>Крупнейшие пути</h3>" + pre(r.get("top_paths", "")))
    return "\n".join(parts)


CSS = """body{font-family:system-ui,sans-serif;margin:0;padding:12px;max-width:1200px}
pre{background:#f6f8fa;padding:8px;overflow:auto;font-size:12px;white-space:pre-wrap;word-break:break-word}
pre.small{font-size:11px}.diff .add{background:#e6ffec;display:block}.diff .del{background:#ffebe9;display:block}
.meta{color:#555;font-size:13px}.cols{display:grid;grid-template-columns:1fr 1fr;gap:8px}
@media(max-width:800px){.cols{grid-template-columns:1fr}}
.bar{position:sticky;top:0;background:#fff;padding:8px 0;border-bottom:1px solid #ddd;z-index:2}
button{font-size:15px;padding:8px 12px;margin:3px;border-radius:6px;border:1px solid #888;background:#fff}
button.sel{background:#1f6feb;color:#fff;border-color:#1f6feb}textarea{width:100%;height:44px}
a{color:#0969da}.done{color:#1a7f37}"""


def page(title, body):
    return f'<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title><style>{CSS}</style></head><body>{body}</body></html>'


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/":
            rows = []
            for name, s in SHEETS.items():
                its = items(name)
                done = sum(1 for r in its if r[s["label"]].strip())
                first = next((i for i, r in enumerate(its) if not r[s["label"]].strip()), 0)
                rows.append(f'<li><a href="/item?s={name}&i={first}">{html.escape(s["title"])}</a> — <span class="{"done" if done == len(its) else ""}">{done} / {len(its)}</span></li>')
            body = "<h2>Ручная разметка arch-mimicry</h2><p>Порядок важности сверху вниз. Ответы сохраняются сразу в CSV.</p><ul>" + "".join(rows) + "</ul>"
            return self.send(200, page("Разметка", body))
        if u.path == "/item":
            name = q.get("s", [""])[0]
            if name not in SHEETS:
                return self.send(404, "no sheet")
            its = items(name)
            i = max(0, min(int(q.get("i", ["0"])[0] or 0), len(its) - 1))
            r = its[i]
            s = SHEETS[name]
            kf, kv = key_of(name, r)
            cur = r[s["label"]].strip()
            done = sum(1 for x in its if x[s["label"]].strip())
            btns = "".join(f'<button name="label" value="{v}" class="{"sel" if v == cur else ""}">{n + 1}. {html.escape(t)}</button>'
                           for n, (v, t) in enumerate(s["labels"]))
            nav = (f'<a href="/">← все листы</a> · {html.escape(s["title"])} · пункт {i + 1} из {len(its)} · размечено {done}'
                   f' · <a href="/item?s={name}&i={max(i - 1, 0)}">назад</a> · <a href="/item?s={name}&i={min(i + 1, len(its) - 1)}">вперёд</a>')
            form = (f'<form method="post" action="/save"><input type="hidden" name="s" value="{name}"><input type="hidden" name="i" value="{i}">'
                    f'<input type="hidden" name="k" value="{html.escape(kv)}"><p>{html.escape(s["hint"])}</p>{btns}'
                    f'<textarea name="comment" placeholder="комментарий (необязательно)">{html.escape(r[s["comment"]])}</textarea></form>')
            keys = ("<script>document.addEventListener('keydown',e=>{if(e.target.tagName==='TEXTAREA')return;"
                    "const b=document.querySelectorAll('button[name=label]')[parseInt(e.key)-1];if(b)b.click();});</script>")
            body = f'<div class="bar">{nav}{form}</div>{render_item(name, r)}{keys}'
            return self.send(200, page(s["title"], body))
        self.send(404, "not found")

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        q = urllib.parse.parse_qs(self.rfile.read(n).decode())
        name = q.get("s", [""])[0]
        if self.path != "/save" or name not in SHEETS:
            return self.send(404, "not found")
        label = q.get("label", [""])[0]
        if label not in {v for v, _ in SHEETS[name]["labels"]}:
            return self.send(400, "bad label")
        i = int(q.get("i", ["0"])[0])
        kf = "pair_id" if name == "pairs" else "annotation_id"
        save(name, kf, q.get("k", [""])[0], label, q.get("comment", [""])[0][:2000])
        self.send_response(303)
        self.send_header("Location", f"/item?s={name}&i={i + 1 if i + 1 < len(items(name)) else i}")
        self.end_headers()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--prefetch", action="store_true", help="render all items once (fetches missing blobs) and exit")
    a = ap.parse_args()
    if a.prefetch:
        bad = 0
        for name in SHEETS:
            for r in items(name):
                out = render_item(name, r)
                if "fatal:" in out or "таймаут" in out:
                    bad += 1
                    print("still failing:", name, r.get("annotation_id") or r.get("pair_id"), r.get("full_name"))
        print("prefetch done, failing items:", bad)
        return
    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
