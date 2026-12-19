"""Exploratory: ask Jev (OpenCode) whether a commit was written by an AI coding agent.

Groups inside pilot repositories (commit_samples rows only, their blobs are on disk):
  M      direct_agent commits (markers stripped before sending)
  U_pre  unmarked commits before the repository's first direct_agent commit
  U_post unmarked commits after it
Human controls (pre-agent, human by construction):
  H_2018_2020  20 mature repositories, commits in 2018-2020
  H_young      small applications created in 2018-2020, commits in the first 180 days
What is sent: commit message without trailers, with agent/tool names masked; own-code diff
(language extensions, agent config files dropped, names masked), truncated; counts and the gap
since the same author's previous commit. No author names or emails.
Modes: `full` (message + diff + counts + gap, attr-v1), `message` (masked message only,
attr-message-v1), `diff` (masked own-code diff only, attr-diff-v1). The same commits are used
in every mode.

Network: OpenCode inference only. Keys: ~/.config/jev/jev.env (never printed); --model picks the
endpoint and key (jev-1.13-free: free tier; jev-1.16 / jev-1.14: OpenCode Go).
Resumable: responses cached in tmp/jev_attr/responses-<model>.jsonl by (sha, prompt_version, rep).
On 429/limit the run stops cleanly without retrying.

Usage:
  PYTHONPATH=src python scripts/jev_attribution_probe.py run --model jev-1.16 --per-group 450 \
      --per-repo-cap 10 --human-era 30 --young 15 --mode full
  PYTHONPATH=src python scripts/jev_attribution_probe.py analyze --model jev-1.16
"""
from __future__ import annotations

import argparse
import calendar
import csv
import json
import math
import random
import re
import statistics
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime
from pathlib import Path

from archmimicry.attribution import AttributionClassifier, role_for_kind
from archmimicry.config import load_config
from archmimicry.git_ops import log_commits

MODELS = {  # model -> (endpoint, key variable in ~/.config/jev/jev.env)
    "jev-1.13-free": ("https://opencode.ai/inference/systemone/v1/systemone", "JEV_FREE_API_KEY"),
    "jev-1.16": ("https://opencode.ai/inference/go/systemone/v1/systemone", "JEV_GO_API_KEY"),
    "jev-1.14": ("https://opencode.ai/inference/go/systemone/v1/systemone", "JEV_GO_API_KEY"),
}
KEY_FILE = Path.home() / ".config" / "jev" / "jev.env"
MODEL = "jev-1.13-free"  # set from --model in main()
PROMPT_VERSIONS = {"full": "attr-v1", "message": "attr-message-v1", "diff": "attr-diff-v1"}
MODE_BY_PROMPT = {v: k for k, v in PROMPT_VERSIONS.items()}
PROMPT_VERSION = "attr-v1"
RESP_NAME = "responses.jsonl"
OUT = Path("tmp/jev_attr")
CACHE_DIR = Path("data/cache/repos")
HUMAN_ERA_DIR = Path("tmp/human_era")
YOUNG_DIR = Path("tmp/human_young")

EXTS = {
    "ts_js": (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"),
    "python": (".py",),
    "cpp": (".cpp", ".cc", ".cxx", ".c", ".h", ".hpp", ".hh"),
}
AGENT_FILES = re.compile(r"(^|/)(CLAUDE\.md|AGENTS\.md|GEMINI\.md|\.cursorrules|\.cursor/|\.claude/|"
                         r"\.github/copilot-instructions\.md|\.windsurf|\.codex/|\.agents/)", re.I)
NAMES = re.compile(r"\b(claude(?:[ -]code)?|anthropic|cursor(?:\.com)?|copilot|codex|devin|opencode|"
                   r"gemini|chatgpt|gpt-?\d[\w.-]*|openai|jules|windsurf|aider|cline|kiro|qwen|"
                   r"deepseek|sonnet|opus|haiku|llm|ai[- ]generated|generated with)\b", re.I)
TRAILER = re.compile(r"^\s*[A-Za-z][\w-]{1,40}:\s+\S")
EMOJI_ROBOT = re.compile("\U0001F916")
QUESTION = {
    "agent": {
        "type": "noul",
        "instructions": (
            "Decide whether this commit (its code changes and message) was produced by an AI coding "
            "agent (such as Claude Code, Cursor, Codex or a Copilot agent) rather than written by a human "
            "developer. Trailers, author identity and tool names have been removed or masked; judge from "
            "the code, the message, and the size and rhythm of the change."
        ),
    }
}

HUMAN_ERA_REPOS = [
    "modoboa/modoboa", "Django-CRM/Django-CRM", "Cloud-CV/EvalAI", "mozilla/pontoon", "blackholll/loonflow",
    "cam-inc/viron", "OpenUserJS/OpenUserJS.org", "djangopackages/djangopackages", "nusmodifications/nusmods",
    "erwindon/SaltGUI", "djaodjin/djaodjin-saas", "DIAGNijmegen/rse-grand-challenge", "bustimes/bustimes.org",
    "zulip/zulipbot", "metabrainz/critiquebrainz", "apluslms/a-plus", "EcrituresNumeriques/stylo",
    "brick-a-brack/eagle-animation", "hartwork/wnpp.debian.net", "amitmerchant1990/notepad",
]

# Applications created in 2018-2020 (catalog rows), chosen before any Jev answer:
# Python/JS/TS apps/services/bots/CLI; excluded libraries, docs, templates, lists.
# Size at HEAD in the 2026 catalog: 0.1-49 MB (median small); early commits are the young project.
YOUNG_REPOS = [
    "alextselegidis/questionful", "dawidbudzynski-archive/gameweb_python_django",
    "devmount/you-can-quit", "recite/countpy", "dawidbudzynski-archive/simplesocial_python_django",
    "dawidbudzynski-archive/restaurant_finder_python_django", "canterbury-air-patrol/search-management-map",
    "ZhnZhn/ta-chart", "diegomais/meetapp", "UniversitaDellaCalabria/uniTicket", "pehala/song-book",
    "LVTD-LLC/builtwithdjango", "heritagemap/frontend-pwa", "etalab/monitor-consolidation",
    "Abhiek187/makereddit", "mataroablog/mataroa", "MIDA-group/CytoBrowser", "sgb-io/codehawk-cli",
    "y-yamamoto-yworks/VasyworksLIST", "mentee-global/mentee", "emibcn/covid",
    "basxsoftwareassociation/basxconnect", "NWUCA/NWU.ICU", "raadu/financial-aggregator",
    "emibcn/Rac1.js", "ZhnZhn/notes", "ZhnZhn/words", "cmdalbem/ciclomapa",
]

ERA_WINDOWS = {
    "H_2018_2020": (1514764800, 1609459200),   # 2018-01-01 .. 2020-12-31, before Copilot preview
    "R_2023": (1672531200, 1704067200),        # 2023, chat assistants but no agentic CLIs
    "R_2025_2026": (1735689600, 1798761600),   # 2025-01-01 .. 2026-12-31, same mature repos
}
YOUNG_WINDOW_DAYS = 180
COPILOT_PREVIEW_TS = 1622505600  # 2021-06-01, safely before Copilot technical preview (29.06.2021)


def git(repo: Path, *args: str, timeout: int = 120, lazy: bool = False) -> str:
    env = {"PATH": "/usr/bin:/bin", "GIT_TERMINAL_PROMPT": "0"}
    if not lazy:
        env["GIT_NO_LAZY_FETCH"] = "1"
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=repo, capture_output=True,
                          text=True, timeout=timeout, errors="replace", env=env).stdout


def clean_message(msg: str) -> str:
    keep = []
    for line in msg.strip().splitlines():
        if TRAILER.match(line) and keep and not keep[0] == line:
            continue
        if EMOJI_ROBOT.search(line):
            continue
        keep.append(NAMES.sub("<name>", line))
    return "\n".join(keep).strip()


def own_diff(repo: Path, sha: str, lang: str, limit: int, lazy: bool = False) -> tuple[str, int, int]:
    names = [p for p in git(repo, "show", "--no-renames", "--name-only", "--format=", sha, lazy=lazy).splitlines()
             if p.endswith(EXTS[lang]) and not AGENT_FILES.search(p)
             and not re.search(r"(^|/)(node_modules|vendor|dist|build|third_party)/", p)]
    if not names:
        return "", 0, 0
    diff = git(repo, "show", "--no-renames", "--format=", "-U2", sha, "--", *names[:40], lazy=lazy)
    added = sum(1 for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))
    diff = NAMES.sub("<name>", diff)
    if len(diff) > limit:
        diff = diff[:limit] + "\n[... diff truncated ...]"
    return diff, len(names), added


def build_rows(cfg_path: str, per_group: int, seed: int, per_repo_cap: int) -> list[dict]:
    cfg = load_config(Path(cfg_path))
    clf = AttributionClassifier(cfg.attribution)
    samples = list(csv.DictReader(open("data/catalog/exports/commit_samples.csv", encoding="utf-8")))
    manifest = {str(r["id"]): r for r in csv.DictReader(open("data/samples/pilot_manifest.csv", encoding="utf-8"))}
    by_repo = defaultdict(list)
    for r in samples:
        by_repo[r["repo_id"]].append(r)
    rows = []
    for repo_id, rs in sorted(by_repo.items()):
        repo = CACHE_DIR / repo_id
        if not repo.exists():
            continue
        commits = sorted((c for c in log_commits(repo, 600) if len(c.parents) == 1), key=lambda c: c.timestamp)
        info, t0, last = {}, None, {}
        for c in commits:
            try:
                role = role_for_kind(clf.classify(c).kind.value, "no_agent_marker")
            except ValueError:
                role = "automation"
            if role == "direct_agent" and t0 is None:
                t0 = c.timestamp
            prev = last.get(c.author_email)
            last[c.author_email] = c.timestamp
            info[c.sha] = {"ts": c.timestamp, "gap": (c.timestamp - prev) / 60 if prev else None, "msg": c.body}
        if t0 is None:
            continue
        lang = (manifest.get(repo_id) or {}).get("lang_group") or rs[0].get("lang_group") or ""
        for r in rs:
            meta = info.get(r["sha"])
            if not meta:
                continue
            if r["attribution_role"] == "direct_agent":
                group = "M"
            elif r["attribution_role"] == "human_proxy":
                group = "U_pre" if meta["ts"] < t0 else "U_post"
            else:
                continue
            rows.append({"repo_id": repo_id, "sha": r["sha"], "group": group, "lang": lang, **meta})
    rng = random.Random(seed)
    picked = []
    for g in ("M", "U_pre", "U_post"):
        pool = [r for r in rows if r["group"] == g]
        rng.shuffle(pool)
        per_repo = defaultdict(int)
        count = 0
        for r in pool:
            if per_repo[r["repo_id"]] >= per_repo_cap:
                continue
            per_repo[r["repo_id"]] += 1
            picked.append(r)
            count += 1
            if count >= per_group:
                break
    return picked


def parse_created(ts: str) -> int | None:
    try:
        return calendar.timegm(datetime.fromisoformat(ts.replace("Z", "+00:00")).utctimetuple())
    except (TypeError, ValueError):
        return None


def clone_missing(repo: Path, url: str) -> bool:
    if repo.exists():
        return True
    repo.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", "-q", "--bare", "--filter=blob:none", "--no-tags", url, str(repo)],
                   env={"PATH": "/usr/bin:/bin", "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"},
                   timeout=600, capture_output=True)
    return repo.exists()


def collect_control_rows(repo: Path, repo_name: str, meta: dict, clf: AttributionClassifier,
                         lo: int, hi: int, group: str, rng: random.Random, per_repo: int) -> list[dict]:
    commits = sorted((c for c in log_commits(repo, 600) if len(c.parents) == 1), key=lambda c: c.timestamp)
    last, pool = {}, []
    for c in commits:
        prev = last.get(c.author_email)
        last[c.author_email] = c.timestamp
        if not (lo <= c.timestamp < hi):
            continue
        try:
            role = role_for_kind(clf.classify(c).kind.value, "no_agent_marker")
        except ValueError:
            continue
        if role != "human_proxy":
            continue
        pool.append({"repo_id": "Y" + meta["id"] if group == "H_young" else "H" + meta["id"],
                     "repo_dir": str(repo), "sha": c.sha, "group": group, "lang": meta["lang_group"],
                     "ts": c.timestamp, "gap": (c.timestamp - prev) / 60 if prev else None, "msg": c.body})
    rng.shuffle(pool)
    return pool[:per_repo]


def human_era_rows(per_repo: int, seed: int, window: str = "H_2018_2020") -> list[dict]:
    """Mature repositories, window H_2018_2020 or later eras; bare blobless clones under HUMAN_ERA_DIR."""
    cfg = load_config(Path("configs/pilot.yaml"))
    clf = AttributionClassifier(cfg.attribution)
    repos = {r["full_name"]: r for r in csv.DictReader(open("data/catalog/exports/repos.csv", encoding="utf-8"))}
    HUMAN_ERA_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    rows = []
    lo, hi = ERA_WINDOWS[window]
    for name in HUMAN_ERA_REPOS:
        meta = repos.get(name)
        if not meta:
            continue
        repo = HUMAN_ERA_DIR / meta["id"]
        if not clone_missing(repo, f"https://github.com/{name}.git"):
            continue
        rows.extend(collect_control_rows(repo, name, meta, clf, lo, hi, window, rng, per_repo))
    return rows


def young_rows(per_repo: int, seed: int) -> list[dict]:
    """Small apps created 2018-2020, first 180 days of history (before Copilot preview)."""
    cfg = load_config(Path("configs/pilot.yaml"))
    clf = AttributionClassifier(cfg.attribution)
    repos = {r["full_name"]: r for r in csv.DictReader(open("data/catalog/exports/repos.csv", encoding="utf-8"))}
    YOUNG_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    rows = []
    for name in YOUNG_REPOS:
        meta = repos.get(name)
        if not meta or not meta.get("created_at"):
            continue
        created = parse_created(meta["created_at"])
        if created is None:
            continue
        repo = YOUNG_DIR / meta["id"]
        if not clone_missing(repo, f"https://github.com/{name}.git"):
            continue
        hi = min(created + YOUNG_WINDOW_DAYS * 86400, COPILOT_PREVIEW_TS)
        rows.extend(collect_control_rows(repo, name, meta, clf, created, hi, "H_young", rng, per_repo))
    return rows


def make_state(row: dict, limit: int, mode: str = "full") -> str | None:
    repo = Path(row["repo_dir"]) if row.get("repo_dir") else CACHE_DIR / row["repo_id"]
    if row["lang"] not in EXTS:
        return None
    lazy = bool(row.get("repo_dir"))
    diff, nfiles, added = own_diff(repo, row["sha"], row["lang"], limit, lazy=lazy)
    if not diff:
        return None
    message = clean_message(row["msg"])
    if mode == "message":
        return f"Commit message:\n{message}"
    if mode == "diff":
        return f"Diff (own code only):\n{diff}"
    gap = "unknown (first commit of this author in the window)" if row["gap"] is None else f"{row['gap']:.0f}"
    return (f"Commit message:\n{message}\n\n"
            f"Changed own-code files: {nfiles}; added lines: {added}; minutes since the same author's previous commit: {gap}\n\n"
            f"Diff (own code only):\n{diff}")


def load_key() -> str:
    var = MODELS[MODEL][1]
    for line in KEY_FILE.read_text().splitlines():
        if line.startswith(var + "="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit(f"{var} missing in {KEY_FILE}")


def call(key: str, state: str) -> dict:
    body = json.dumps({"model": MODEL, "state": state, "questions": QUESTION}).encode()
    last_err = "no attempt"
    for attempt in range(3):
        req = urllib.request.Request(MODELS[MODEL][0], data=body, method="POST", headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json",
            "User-Agent": "opencode-ai/1.0", "Accept": "application/json"})
        t = time.time()
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                d = json.load(r)
                d["_latency"] = time.time() - t
                return d
        except urllib.error.HTTPError as e:
            excerpt = e.read()[:300].decode(errors="replace")
            # DECISION 2026-12-19: 429 and auth/payment failures stop the run; no retry/sleep bypass.
            if e.code in (401, 402, 403, 429):
                return {"_error": f"http {e.code}: {excerpt}", "_limit": True}
            if e.code >= 500:
                last_err = f"http {e.code}: {excerpt}"
                time.sleep(2 ** attempt)
                continue
            return {"_error": f"http {e.code}: {excerpt}"}
        except Exception as e:  # network
            last_err = str(e)
            time.sleep(2 ** attempt)
    return {"_error": f"retries exhausted: {last_err}"}


def cached_done(path: Path) -> set[tuple[str, str, int]]:
    done: set[tuple[str, str, int]] = set()
    if not path.exists():
        return done
    for line in path.open():
        d = json.loads(line)
        if "p_agent" in d:
            done.add((d["sha"], d.get("prompt_version", "attr-v1"), d.get("rep", 0)))
    return done


def ordered_jobs(rows: list[dict], repeat: int, seed: int) -> list[tuple[dict, int]]:
    """Round-robin over groups so a limit-hit leaves every group represented; repeats last."""
    rng = random.Random(seed)
    groups: dict[str, list[dict]] = {}
    for g in ("M", "U_pre", "U_post", "H_2018_2020", "H_young", "R_2023", "R_2025_2026"):
        rs = [r for r in rows if r["group"] == g]
        rng.shuffle(rs)
        groups[g] = rs
    repeat_rows = groups["M"][:repeat]
    jobs, active = [], [g for g, rs in groups.items() if rs]
    while active:
        nxt = []
        for g in active:
            jobs.append((groups[g].pop(0), 0))
            if groups[g]:
                nxt.append(g)
        active = nxt
    jobs += [(r, 1) for r in repeat_rows]
    return jobs


def run(args) -> None:
    global CACHE_DIR, HUMAN_ERA_DIR, YOUNG_DIR, PROMPT_VERSION
    CACHE_DIR = Path(args.cache)
    HUMAN_ERA_DIR = Path(args.human_dir)
    YOUNG_DIR = Path(args.young_dir)
    PROMPT_VERSION = PROMPT_VERSIONS[args.mode]
    OUT.mkdir(parents=True, exist_ok=True)
    resp_path = OUT / RESP_NAME
    done = cached_done(resp_path)
    rows = build_rows(args.config, args.per_group, args.seed, args.per_repo_cap)
    if args.human_era:
        for window in args.windows.split(","):
            rows += human_era_rows(args.human_era, args.seed, window)
    if args.young:
        rows += young_rows(args.young, args.seed)
    jobs = ordered_jobs(rows, args.repeat, args.seed)
    jobs = [(r, k) for r, k in jobs if (r["sha"], PROMPT_VERSION, k) not in done]
    if args.max_new:
        jobs = jobs[: args.max_new]
    groups = ("M", "U_pre", "U_post", "H_2018_2020", "H_young", "R_2023", "R_2025_2026")
    counts = {g: sum(r["group"] == g for r in rows) for g in groups}
    print(f"mode {args.mode} ({PROMPT_VERSION}); rows {len(rows)}; by group {counts}; calls to make {len(jobs)}", flush=True)
    if args.dry_run:
        if rows:
            print(make_state(rows[0], args.diff_chars, args.mode)[:3000])
        return
    key = load_key()
    stop_event = threading.Event()

    def work(job):
        r, rep = job
        if stop_event.is_set():
            return None
        state = make_state(r, args.diff_chars, args.mode)
        if state is None:
            return {"sha": r["sha"], "rep": rep, "repo_id": r["repo_id"], "group": r["group"],
                    "prompt_version": PROMPT_VERSION, "model": MODEL, "mode": args.mode, "skip": "no own-code diff"}
        d = call(key, state)
        out = {"sha": r["sha"], "rep": rep, "repo_id": r["repo_id"], "group": r["group"], "lang": r["lang"],
               "prompt_version": PROMPT_VERSION, "model": MODEL, "mode": args.mode, "state_chars": len(state)}
        if "_error" in d:
            out["error"] = d["_error"]
            out["_limit"] = bool(d.get("_limit"))
        else:
            out["p_agent"] = d["answers"]["agent"]["noul"]
            out["usage"] = d.get("usage")
            out["latency"] = round(d["_latency"], 3)
            out["model_version"] = d.get("model_version") or d.get("model")
        return out

    written = 0
    limit_hit = None
    with ThreadPoolExecutor(max_workers=args.workers) as ex, resp_path.open("a") as f:
        pending = set()
        iterator = iter(jobs)
        while True:
            while len(pending) < args.workers * 2 and not stop_event.is_set():
                try:
                    job = next(iterator)
                except StopIteration:
                    break
                pending.add(ex.submit(work, job))
            if not pending:
                break
            done_futs, pending = wait(pending, return_when=FIRST_COMPLETED)
            for fut in done_futs:
                out = fut.result()
                if out is None:
                    continue
                f.write(json.dumps(out) + "\n")
                f.flush()
                written += 1
                if "error" in out:
                    print("error:", out["error"][:300], flush=True)
                    if out.get("_limit"):
                        limit_hit = out["error"][:300]
                        stop_event.set()
                if written % 25 == 0:
                    print(f"{written}/{len(jobs)}", flush=True)
    print(f"written {written}, limit_hit {limit_hit}", flush=True)


def auc_fast(pos: list[float], neg: list[float]) -> float:
    if not pos or not neg:
        return float("nan")
    combined = sorted([(p, 1) for p in pos] + [(p, 0) for p in neg], key=lambda x: x[0])
    rank_sum = 0.0
    i = 0
    n = len(combined)
    while i < n:
        j = i
        while j < n and combined[j][0] == combined[i][0]:
            j += 1
        avg_rank = (i + 1 + j) / 2.0
        count_pos = sum(1 for k in range(i, j) if combined[k][1] == 1)
        rank_sum += avg_rank * count_pos
        i = j
    npos, nneg = len(pos), len(neg)
    return (rank_sum - npos * (npos + 1) / 2.0) / (npos * nneg)


def quantile(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    s = sorted(values)
    idx = min(max(int(q * len(s)), 0), len(s) - 1)
    if q >= 0.975:
        idx = min(max(int(q * len(s)) - 1, 0), len(s) - 1)
    return s[idx]


def mean_ci(rows: list[dict], n_boot: int, seed: int) -> dict:
    by_repo = defaultdict(list)
    for r in rows:
        by_repo[r["repo_id"]].append(r["p_agent"])
    repos = sorted(by_repo)
    ps = [r["p_agent"] for r in rows]
    point = statistics.fmean(ps) if ps else float("nan")
    share = sum(p >= 0.5 for p in ps) / len(ps) if ps else float("nan")
    rng = random.Random(seed)
    bm, bs = [], []
    for _ in range(n_boot):
        sample = [by_repo[rng.choice(repos)] for _ in range(len(repos))]
        vals = [p for group in sample for p in group]
        if vals:
            bm.append(statistics.fmean(vals))
            bs.append(sum(p >= 0.5 for p in vals) / len(vals))
    return {"n": len(ps), "repos": len(repos), "mean": point, "mean_ci": (quantile(bm, .025), quantile(bm, .975)),
            "share50": share, "share50_ci": (quantile(bs, .025), quantile(bs, .975)),
            "median": statistics.median(ps) if ps else float("nan")}


def boot_auc(rows_a: list[dict], rows_b: list[dict], n_boot: int, seed: int) -> tuple[float, tuple[float, float]]:
    by_a, by_b = defaultdict(list), defaultdict(list)
    for r in rows_a:
        by_a[r["repo_id"]].append(r["p_agent"])
    for r in rows_b:
        by_b[r["repo_id"]].append(r["p_agent"])
    repos_a, repos_b = sorted(by_a), sorted(by_b)
    point = auc_fast([r["p_agent"] for r in rows_a], [r["p_agent"] for r in rows_b])
    if not repos_a or not repos_b:
        return point, (float("nan"), float("nan"))
    rng = random.Random(seed)
    vals = []
    for _ in range(n_boot):
        a = [p for _ in repos_a for p in by_a[rng.choice(repos_a)]]
        b = [p for _ in repos_b for p in by_b[rng.choice(repos_b)]]
        vals.append(auc_fast(a, b))
    return point, (quantile(vals, .025), quantile(vals, .975))


def boot_diff_means(rows_a: list[dict], rows_b: list[dict], n_boot: int, seed: int) -> tuple[float, tuple[float, float]]:
    by_a, by_b = defaultdict(list), defaultdict(list)
    for r in rows_a:
        by_a[r["repo_id"]].append(r["p_agent"])
    for r in rows_b:
        by_b[r["repo_id"]].append(r["p_agent"])
    repos_a, repos_b = sorted(by_a), sorted(by_b)
    point = statistics.fmean(r["p_agent"] for r in rows_a) - statistics.fmean(r["p_agent"] for r in rows_b)
    if not repos_a or not repos_b:
        return point, (float("nan"), float("nan"))
    rng = random.Random(seed)
    vals = []
    for _ in range(n_boot):
        a = [p for _ in repos_a for p in by_a[rng.choice(repos_a)]]
        b = [p for _ in repos_b for p in by_b[rng.choice(repos_b)]]
        vals.append(statistics.fmean(a) - statistics.fmean(b))
    return point, (quantile(vals, .025), quantile(vals, .975))


def pi_from_means(m, u, h) -> float | None:
    den = m - h
    if den <= 0.02:
        return None
    return (u - h) / den


def point_pi(rows: list[dict], control_groups=("H_2018_2020", "H_young")) -> float | None:
    by = defaultdict(list)
    for r in rows:
        by[r["group"]].append(r["p_agent"])
    m = by["M"]; u = by["U_post"]; h = [p for g in control_groups for p in by[g]]
    if not (m and u and h):
        return None
    return pi_from_means(statistics.fmean(m), statistics.fmean(u), statistics.fmean(h))


def boot_pi(rows: list[dict], control_groups=("H_2018_2020", "H_young"), n_boot: int = 2000,
            seed: int = 2026) -> tuple[float | None, tuple[float, float], int]:
    by_g = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by_g[r["group"]][r["repo_id"]].append(r["p_agent"])
    point = point_pi(rows, control_groups)
    pilot_groups = [g for g in ("M", "U_pre", "U_post") if by_g[g]]
    pilot_repos = sorted({rid for g in pilot_groups for rid in by_g[g]})
    ctrl_repos = {g: sorted(by_g[g]) for g in control_groups}
    rng = random.Random(seed)

    def resample_pilot():
        chosen = [rng.choice(pilot_repos) for _ in pilot_repos]
        return {g: [p for rid in chosen for p in by_g[g].get(rid, [])] for g in pilot_groups}

    def resample_control(g):
        vals = []
        repos = ctrl_repos[g]
        for _ in repos:
            vals.extend(by_g[g][rng.choice(repos)])
        return vals

    vals = []
    for _ in range(n_boot):
        pilot = resample_pilot()
        m, u = pilot.get("M", []), pilot.get("U_post", [])
        h = []
        for g in control_groups:
            h.extend(resample_control(g))
        if m and u and h:
            v = pi_from_means(statistics.fmean(m), statistics.fmean(u), statistics.fmean(h))
            if v is not None:
                vals.append(v)
    ci = (quantile(vals, .025), quantile(vals, .975)) if vals else (float("nan"), float("nan"))
    return point, ci, len(vals)


def load_answered(path: Path) -> list[dict]:
    if not path.exists():
        return []
    seen = {}
    for line in path.open():
        d = json.loads(line)
        if "p_agent" not in d or d.get("rep", 0) != 0:
            continue
        d["mode"] = MODE_BY_PROMPT.get(d.get("prompt_version", "attr-v1"), d.get("prompt_version", "attr-v1"))
        key = (d["sha"], d.get("prompt_version", "attr-v1"))
        seen[key] = d
    return list(seen.values())


def pearson(x: list[float], y: list[float]) -> float:
    if len(x) < 2:
        return float("nan")
    mx, my = statistics.fmean(x), statistics.fmean(y)
    num = sum((a - mx) * (b - my) for a, b in zip(x, y))
    den = math.sqrt(sum((a - mx) ** 2 for a in x) * sum((b - my) ** 2 for b in y))
    return num / den if den else float("nan")


def ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    res = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j < len(order) and values[order[j]] == values[order[i]]:
            j += 1
        avg = (i + 1 + j) / 2.0
        for k in range(i, j):
            res[order[k]] = avg
        i = j
    return res


def spearman(x: list[float], y: list[float]) -> float:
    return pearson(ranks(x), ranks(y))


def fmt_ci(ci: tuple[float, float]) -> str:
    return f"[{ci[0]:.2f}, {ci[1]:.2f}]" if ci and not math.isnan(ci[0]) else "[nan, nan]"


def analyze_mode(rows: list[dict], mode: str, n_boot: int, seed: int) -> dict:
    print(f"\n=== mode {mode} (answers {len(rows)}) ===")
    by = {g: [r for r in rows if r["group"] == g] for g in sorted({r["group"] for r in rows})}
    stats = {}
    for g, rs in by.items():
        s = mean_ci(rs, n_boot, seed + len(stats))
        stats[g] = s
        tag = "FPR" if g.startswith("H_") else ("recall" if g == "M" else "share p>=.5")
        print(f"  {g:12s} n={s['n']:4d} repos={s['repos']:3d} mean p={s['mean']:.3f} {fmt_ci(s['mean_ci'])} "
              f"median={s['median']:.3f} {tag}@.5={s['share50']:.3f} {fmt_ci(s['share50_ci'])}")
    human_pool = by.get("H_2018_2020", []) + by.get("H_young", [])
    comparisons = []
    for name, a, b in (
        ("M vs H_2018_2020", "M", "H_2018_2020"), ("M vs H_young", "M", "H_young"),
        ("M vs H_pool", "M", None), ("U_post vs H_2018_2020", "U_post", "H_2018_2020"),
        ("U_post vs H_young", "U_post", "H_young"), ("U_post vs H_pool", "U_post", None),
        ("U_pre vs H_2018_2020", "U_pre", "H_2018_2020"), ("U_pre vs H_young", "U_pre", "H_young"),
        ("U_post vs M", "U_post", "M"), ("U_post vs U_pre", "U_post", "U_pre"),
        ("H_young vs H_2018_2020", "H_young", "H_2018_2020"),
    ):
        if a not in by or (b is not None and b not in by):
            continue
        rows_b = human_pool if b is None else by[b]
        if not by[a] or not rows_b:
            continue
        auc_v, ci = boot_auc(by[a], rows_b, n_boot, seed + 500 + len(comparisons))
        comparisons.append((name, auc_v, ci, len(by[a]), len(rows_b)))
        print(f"  AUC {name:25s} {auc_v:.3f} {fmt_ci(ci)} (n {len(by[a])}/{len(rows_b)})")
    pi_results = {}
    for label, groups in (("pooled", ("H_2018_2020", "H_young")), ("mature", ("H_2018_2020",)),
                          ("young", ("H_young",))):
        if not all(g in by for g in groups):
            continue
        point, ci, n_valid = boot_pi(rows, groups, n_boot, seed)
        pi_results[label] = {"point": point, "ci": ci, "n_valid": n_valid}
        if point is not None:
            print(f"  pi ({label}): {point:.3f} {fmt_ci(ci)} (valid reps {n_valid}/{n_boot})")
    return {"stats": stats, "comparisons": comparisons, "pi": pi_results}


def compare_versions(cur_rows: list[dict], old_path: Path) -> None:
    old_rows = [r for r in load_answered(old_path) if r["mode"] == "full"]
    old = {r["sha"]: r for r in old_rows}
    cur = {r["sha"]: r for r in cur_rows if r["mode"] == "full"}
    common = sorted(set(old) & set(cur))
    print(f"\n=== model comparison on same commits: {len(common)} matched (old {len(old)}, current {len(cur)}) ===")
    if not common:
        return
    groups = sorted({cur[s]["group"] for s in common})
    for g in groups + ["ALL"]:
        shas = common if g == "ALL" else [s for s in common if cur[s]["group"] == g]
        if not shas:
            continue
        a = [old[s]["p_agent"] for s in shas]
        b = [cur[s]["p_agent"] for s in shas]
        diffs = [y - x for x, y in zip(a, b)]
        agree = sum((x >= .5) == (y >= .5) for x, y in zip(a, b)) / len(shas)
        print(f"  {g:12s} n={len(shas):4d} mean 1.13={statistics.fmean(a):.3f} mean current={statistics.fmean(b):.3f} "
              f"diff={statistics.fmean(diffs):+.3f} mean|dp|={statistics.fmean(abs(d) for d in diffs):.3f} "
              f"r={pearson(a, b):.3f} rho={spearman(a, b):.3f} agree@.5={agree:.2f}")


def verdict_line(mode_results: dict) -> str:
    full = mode_results.get("full")
    if not full or "pooled" not in full["pi"]:
        return "итог: нет полного режима для итоговой строки"
    pi = full["pi"]["pooled"]
    point, (lo, hi) = pi["point"], pi["ci"]
    stats = full["stats"]
    # DECISION 2026-12-19: pre-named bands and verdict rule are registered in backlog #015.
    control_ok = False
    if "H_young" in stats and "H_2018_2020" in stats:
        ym = stats["H_young"]["mean"] - stats["H_2018_2020"]["mean"]
        yci = stats["H_young"].get("diff_mature_ci")
        ys = stats["H_young"]["share50"] - stats["H_2018_2020"]["share50"]
        ysci = stats["H_young"].get("share_diff_mature_ci")
        control_ok = (yci is not None and abs(ym) <= 0.10 and yci[0] >= -0.10 and yci[1] <= 0.10
                      and ysci is not None and abs(ys) <= 0.10 and ysci[0] >= -0.10 and ysci[1] <= 0.10)
    robust_ok = False
    if "message" in mode_results and "diff" in mode_results:
        pm = mode_results["message"]["pi"].get("pooled", {}).get("point")
        pd = mode_results["diff"]["pi"].get("pooled", {}).get("point")
        robust_ok = (pm is not None and pd is not None and point is not None
                     and abs(pm - point) <= 0.15 and abs(pd - point) <= 0.15)
    working = False
    if "M vs H_pool" in {c[0] for c in full["comparisons"]}:
        c = next(x for x in full["comparisons"] if x[0] == "M vs H_pool")
        working = c[2][0] > 0.5
    if point is None:
        word = "не различается"
    elif control_ok and robust_ok and working and lo > 0.5:
        word = "подтверждена"
    elif working and hi < 0.5:
        word = "опровергнута"
    else:
        word = "не различается"
    return (f"итог: {word} — pi={point:.3f} {fmt_ci((lo, hi))}, контроль типа проекта "
            f"{'снят' if control_ok else 'не снят'}, полоса режимов {'выполнена' if robust_ok else 'не выполнена'}, "
            f"контроль Jev {'работает' if working else 'не работает'}")


def analyze(args) -> None:
    n_boot, seed = args.boot, args.seed
    rows = load_answered(OUT / RESP_NAME)
    mode_results = {}
    for mode in ("full", "message", "diff"):
        mrows = [r for r in rows if r["mode"] == mode]
        if not mrows:
            continue
        res = analyze_mode(mrows, mode, n_boot, seed)
        # difference CIs for verdict control check
        by = {g: [r for r in mrows if r["group"] == g] for g in ("H_2018_2020", "H_young")}
        if by["H_2018_2020"] and by["H_young"]:
            diff, dci = boot_diff_means(by["H_young"], by["H_2018_2020"], n_boot, seed + 77)
            res["stats"]["H_young"]["diff_mature_ci"] = dci
            print(f"  diff H_young - H_2018_2020 mean p: {diff:+.3f} {fmt_ci(dci)}")
            a = [r["p_agent"] >= 0.5 for r in by["H_young"]]
            b = [r["p_agent"] >= 0.5 for r in by["H_2018_2020"]]
            share_diff = (sum(a) / len(a)) - (sum(b) / len(b)) if a and b else float("nan")
            # bootstrap share diff on repos
            ra = defaultdict(list); rb = defaultdict(list)
            for r in by["H_young"]: ra[r["repo_id"]].append(r["p_agent"] >= 0.5)
            for r in by["H_2018_2020"]: rb[r["repo_id"]].append(r["p_agent"] >= 0.5)
            ka, kb = sorted(ra), sorted(rb)
            rng = random.Random(seed + 78)
            vals = []
            for _ in range(n_boot):
                xa = [v for _ in ka for v in ra[rng.choice(ka)]]
                xb = [v for _ in kb for v in rb[rng.choice(kb)]]
                vals.append(sum(xa) / len(xa) - sum(xb) / len(xb))
            res["stats"]["H_young"]["share_diff_mature_ci"] = (quantile(vals, .025), quantile(vals, .975))
            print(f"  diff H_young - H_2018_2020 share@.5: {share_diff:+.3f} "
                  f"{fmt_ci(res['stats']['H_young']['share_diff_mature_ci'])}")
        mode_results[mode] = res
    if args.compare_file and mode_results:
        compare_versions(rows, Path(args.compare_file))
    if mode_results:
        print()
        print(verdict_line(mode_results))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "analyze"])
    ap.add_argument("--config", default="configs/pilot.yaml")
    ap.add_argument("--per-group", type=int, default=60)
    ap.add_argument("--per-repo-cap", type=int, default=3)
    ap.add_argument("--repeat", type=int, default=20)
    ap.add_argument("--max-new", type=int, default=0, help="cap new calls in this invocation (0 = no cap)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--boot", type=int, default=2000)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--diff-chars", type=int, default=12000)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--model", default="jev-1.13-free", choices=sorted(MODELS))
    ap.add_argument("--mode", default="full", choices=sorted(PROMPT_VERSIONS))
    ap.add_argument("--human-era", type=int, default=0, help="commits per repo from the mature-repo era windows")
    ap.add_argument("--windows", default="H_2018_2020", help="comma list of ERA_WINDOWS keys")
    ap.add_argument("--young", type=int, default=0, help="commits per repo from the young small-app control")
    ap.add_argument("--cache", default="data/cache/repos")
    ap.add_argument("--human-dir", default="tmp/human_era")
    ap.add_argument("--young-dir", default="tmp/human_young")
    ap.add_argument("--compare-file", default="tmp/jev_attr/responses.jsonl")
    args = ap.parse_args()
    global MODEL, RESP_NAME, OUT
    MODEL = args.model
    RESP_NAME = "responses.jsonl" if MODEL == "jev-1.13-free" else f"responses-{MODEL}.jsonl"
    if args.cmd == "run":
        run(args)
    else:
        analyze(args)


if __name__ == "__main__":
    main()
