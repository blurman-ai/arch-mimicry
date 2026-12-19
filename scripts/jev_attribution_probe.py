"""Exploratory: ask Jev (OpenCode free tier) whether a commit was written by an AI coding agent.

Groups inside each pilot repository (one-year history, commit_samples rows only, their blobs
are on disk):
  M      direct_agent commits (markers stripped before sending)
  U_pre  unmarked commits before the repository's first direct_agent commit
  U_post unmarked commits after it
What is sent: commit message without trailers, with agent/tool names masked; own-code diff
(language extensions, agent config files dropped, names masked), truncated; counts and the gap
since the same author's previous commit. No author names or emails.

Network: OpenCode inference only. Keys: ~/.config/jev/jev.env (never printed); --model picks the
endpoint and key (jev-1.13-free: free tier; jev-1.16 / jev-1.14: OpenCode Go).
Resumable: responses cached in tmp/jev_attr/responses.jsonl by sha + prompt version.

Usage:
  PYTHONPATH=src python scripts/jev_attribution_probe.py run --per-group 60
  PYTHONPATH=src python scripts/jev_attribution_probe.py analyze
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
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
PROMPT_VERSION = "attr-v1"
OUT = Path("tmp/jev_attr")  # responses file is per model: responses-<model>.jsonl (1.13 run: responses.jsonl)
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


def git(repo: Path, *args: str, timeout: int = 60) -> str:
    env = {"PATH": "/usr/bin:/bin", "GIT_TERMINAL_PROMPT": "0"}
    if "tmp/human_era" not in str(repo):
        env["GIT_NO_LAZY_FETCH"] = "1"  # pilot clones: never fetch; human-era clones fetch picked blobs
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=repo, capture_output=True,
                          text=True, timeout=timeout, errors="replace", env=env).stdout


def clean_message(msg: str) -> str:
    keep = []
    for line in msg.strip().splitlines():
        if TRAILER.match(line) and keep and not keep[0] == line:
            # trailer-style lines (Co-authored-by:, Signed-off-by:, Made-with:, ...) are dropped
            continue
        if EMOJI_ROBOT.search(line):
            continue
        keep.append(NAMES.sub("<name>", line))
    return "\n".join(keep).strip()


def own_diff(repo: Path, sha: str, lang: str, limit: int) -> tuple[str, int, int]:
    names = [p for p in git(repo, "show", "--no-renames", "--name-only", "--format=", sha).splitlines()
             if p.endswith(EXTS[lang]) and not AGENT_FILES.search(p)
             and not re.search(r"(^|/)(node_modules|vendor|dist|build|third_party)/", p)]
    if not names:
        return "", 0, 0
    diff = git(repo, "show", "--no-renames", "--format=", "-U2", sha, "--", *names[:40])
    added = sum(1 for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))
    diff = NAMES.sub("<name>", diff)
    if len(diff) > limit:
        diff = diff[:limit] + "\n[... diff truncated ...]"
    return diff, len(names), added


def build_rows(cfg_path: str, per_group: int, seed: int) -> list[dict]:
    cfg = load_config(Path(cfg_path))
    clf = AttributionClassifier(cfg.attribution)
    samples = list(csv.DictReader(open("data/catalog/exports/commit_samples.csv", encoding="utf-8")))
    manifest = {str(r["id"]): r for r in csv.DictReader(open("data/samples/pilot_manifest.csv", encoding="utf-8"))}
    by_repo = defaultdict(list)
    for r in samples:
        by_repo[r["repo_id"]].append(r)
    rows = []
    for repo_id, rs in sorted(by_repo.items()):
        repo = Path("data/cache/repos") / repo_id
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
        for r in pool:
            if per_repo[r["repo_id"]] >= 3:
                continue
            per_repo[r["repo_id"]] += 1
            picked.append(r)
            if sum(per_repo.values()) >= per_group:
                break
    return picked


HUMAN_ERA_REPOS = [
    "modoboa/modoboa", "Django-CRM/Django-CRM", "Cloud-CV/EvalAI", "mozilla/pontoon", "blackholll/loonflow",
    "cam-inc/viron", "OpenUserJS/OpenUserJS.org", "djangopackages/djangopackages", "nusmodifications/nusmods",
    "erwindon/SaltGUI", "djaodjin/djaodjin-saas", "DIAGNijmegen/rse-grand-challenge", "bustimes/bustimes.org",
    "zulip/zulipbot", "metabrainz/critiquebrainz", "apluslms/a-plus", "EcrituresNumeriques/stylo",
    "brick-a-brack/eagle-animation", "hartwork/wnpp.debian.net", "amitmerchant1990/notepad",
]
HUMAN_ERA_DIR = Path("tmp/human_era")


ERA_WINDOWS = {
    "H_2018_2020": (1514764800, 1609459200),   # 2018-01-01 .. 2020-12-31, before Copilot preview
    "R_2023": (1672531200, 1704067200),        # 2023, chat assistants but no agentic CLIs
    "R_2025_2026": (1735689600, 1798761600),   # 2025-01-01 .. 2026-12-31, same mature repos
}


def human_era_rows(per_repo: int, seed: int, window: str = "H_2018_2020") -> list[dict]:
    """Commits from 2018-01-01..2020-12-31 (before Copilot preview, June 2021): human by construction.

    Blobless clones without checkout under tmp/human_era; diffs of the picked commits are fetched lazily.
    Bots and automation are excluded with the same classifier as the pilot."""
    cfg = load_config(Path("configs/pilot.yaml"))
    clf = AttributionClassifier(cfg.attribution)
    repos = {r["full_name"]: r for r in csv.DictReader(open("data/catalog/exports/repos.csv", encoding="utf-8"))}
    HUMAN_ERA_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    rows = []
    for name in HUMAN_ERA_REPOS:
        meta = repos.get(name)
        if not meta:
            continue
        repo = HUMAN_ERA_DIR / meta["id"]
        if not repo.exists():
            subprocess.run(["git", "clone", "-q", "--bare", "--filter=blob:none", "--no-tags",
                            f"https://github.com/{name}.git", str(repo)],
                           env={"PATH": "/usr/bin:/bin", "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"},
                           timeout=600, capture_output=True)
        if not repo.exists():
            continue
        commits = sorted((c for c in log_commits(repo, 600) if len(c.parents) == 1), key=lambda c: c.timestamp)
        last, pool = {}, []
        for c in commits:
            prev = last.get(c.author_email)
            last[c.author_email] = c.timestamp
            lo, hi = ERA_WINDOWS[window]
            if not (lo <= c.timestamp < hi):
                continue
            try:
                role = role_for_kind(clf.classify(c).kind.value, "no_agent_marker")
            except ValueError:
                continue
            if role != "human_proxy":
                continue
            pool.append({"repo_id": "H" + meta["id"], "repo_dir": str(repo), "sha": c.sha, "group": window,
                         "lang": meta["lang_group"], "ts": c.timestamp,
                         "gap": (c.timestamp - prev) / 60 if prev else None, "msg": c.body})
        rng.shuffle(pool)
        rows.extend(pool[:per_repo])
    return rows


def make_state(row: dict, limit: int) -> str | None:
    repo = Path(row["repo_dir"]) if row.get("repo_dir") else Path("data/cache/repos") / row["repo_id"]
    if row["lang"] not in EXTS:
        return None
    diff, nfiles, added = own_diff(repo, row["sha"], row["lang"], limit)
    if not diff:
        return None
    gap = "unknown (first commit of this author in the window)" if row["gap"] is None else f"{row['gap']:.0f}"
    return (f"Commit message:\n{clean_message(row['msg'])}\n\n"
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
    for attempt in range(4):
        req = urllib.request.Request(MODELS[MODEL][0], data=body, method="POST", headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json",
            "User-Agent": "opencode-ai/1.0", "Accept": "application/json"})
        t = time.time()
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                d = json.load(r)
                d["_latency"] = time.time() - t
                return d
        except urllib.error.HTTPError as e:
            if e.code == 429:
                ra = int(e.headers.get("Retry-After") or 5)
                if ra > 120:
                    return {"_error": f"429 retry-after {ra}: {e.read()[:200].decode(errors='replace')}"}
                time.sleep(ra)
                continue
            if e.code >= 500:
                time.sleep(2 ** attempt)
                continue
            return {"_error": f"http {e.code}: {e.read()[:200].decode(errors='replace')}"}
        except Exception as e:  # network
            time.sleep(2 ** attempt)
            err = str(e)
    return {"_error": "retries exhausted"}


def run(args) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    resp_path = OUT / RESP_NAME
    done = {}
    if resp_path.exists():
        for line in resp_path.open():
            d = json.loads(line)
            if "p_agent" in d:
                done[(d["sha"], d["rep"])] = d
    rows = build_rows(args.config, args.per_group, args.seed)
    if args.human_era:
        for window in args.windows.split(","):
            rows += human_era_rows(args.human_era, args.seed, window)
    jobs = [(r, 0) for r in rows] + [(r, 1) for r in rows if r["group"] == "M"][: args.repeat]
    jobs = [(r, k) for r, k in jobs if (r["sha"], k) not in done]
    print(f"rows {len(rows)} (by group: {dict((g, sum(r['group'] == g for r in rows)) for g in ('M', 'U_pre', 'U_post', 'H_2018_2020', 'R_2023', 'R_2025_2026'))}), calls to make {len(jobs)}", flush=True)
    if args.dry_run:
        r = rows[0]
        print(make_state(r, args.diff_chars)[:3000])
        return
    key = load_key()

    def work(job):
        r, rep = job
        state = make_state(r, args.diff_chars)
        if state is None:
            return {"sha": r["sha"], "rep": rep, "skip": "no own-code diff"}
        d = call(key, state)
        out = {"sha": r["sha"], "rep": rep, "repo_id": r["repo_id"], "group": r["group"], "lang": r["lang"],
               "prompt_version": PROMPT_VERSION, "model": MODEL, "state_chars": len(state)}
        if "_error" in d:
            out["error"] = d["_error"]
        else:
            out["p_agent"] = d["answers"]["agent"]["noul"]
            out["usage"] = d.get("usage")
            out["latency"] = round(d["_latency"], 3)
            out["model_version"] = d.get("model_version") or d.get("model")
        return out

    stop = False
    with ThreadPoolExecutor(max_workers=args.workers) as ex, resp_path.open("a") as f:
        for i, out in enumerate(ex.map(work, jobs), 1):
            f.write(json.dumps(out) + "\n")
            f.flush()
            if "error" in out and "429" in out["error"] and not stop:
                print("rate limit:", out["error"], flush=True)
                stop = True
            if i % 25 == 0:
                print(f"{i}/{len(jobs)}", flush=True)


def auc(pos: list[float], neg: list[float]) -> float:
    s = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return s / (len(pos) * len(neg))


def analyze(args) -> None:
    rows = [json.loads(l) for l in (OUT / RESP_NAME).open()]
    ok = [r for r in rows if "p_agent" in r and r["rep"] == 0]
    errs = [r for r in rows if "error" in r]
    print(f"answers {len(ok)}, errors {len(errs)}, skipped {sum('skip' in r for r in rows)}")
    g = {k: [r for r in ok if r["group"] == k] for k in ("M", "U_pre", "U_post", "H_2018_2020", "R_2023", "R_2025_2026")}
    for k, rs in g.items():
        ps = [r["p_agent"] for r in rs]
        if ps:
            print(f"  {k:7s} n={len(ps):3d} repos={len({r['repo_id'] for r in rs}):3d} mean p={statistics.fmean(ps):.3f} "
                  f"median={statistics.median(ps):.3f} share p>=0.5: {sum(p >= .5 for p in ps) / len(ps):.2f}")
    if g["M"] and g["U_pre"]:
        print(f"AUC M vs U_pre: {auc([r['p_agent'] for r in g['M']], [r['p_agent'] for r in g['U_pre']]):.3f}")
    if g["H_2018_2020"]:
        h = [r["p_agent"] for r in g["H_2018_2020"]]
        for k in ("M", "U_pre", "U_post", "R_2023", "R_2025_2026"):
            if g[k]:
                print(f"AUC {k} vs H_2018_2020 (human by construction): {auc([r['p_agent'] for r in g[k]], h):.3f}")
    if g["U_post"] and g["U_pre"]:
        print(f"AUC U_post vs U_pre: {auc([r['p_agent'] for r in g['U_post']], [r['p_agent'] for r in g['U_pre']]):.3f}")

    def pi(sample_repos):
        m = [r["p_agent"] for rid in sample_repos for r in by_repo[rid] if r["group"] == "M"]
        a = [r["p_agent"] for rid in sample_repos for r in by_repo[rid] if r["group"] == "U_pre"]
        b = [r["p_agent"] for rid in sample_repos for r in by_repo[rid] if r["group"] == "U_post"]
        if not (m and a and b):
            return None
        den = statistics.fmean(m) - statistics.fmean(a)
        return None if den <= 0.02 else (statistics.fmean(b) - statistics.fmean(a)) / den
    by_repo = defaultdict(list)
    for r in ok:
        by_repo[r["repo_id"]].append(r)
    repos = sorted(by_repo)
    point = pi(repos)
    rng = random.Random(1)
    boot = sorted(v for v in (pi([rng.choice(repos) for _ in repos]) for _ in range(1000)) if v is not None)
    if point is not None and boot:
        print(f"mixture share of agent-like in U_post: {point:.2f}  CI95 [{boot[int(.025 * len(boot))]:.2f}, "
              f"{boot[int(.975 * len(boot)) - 1]:.2f}] (repo bootstrap, n_valid={len(boot)})")
    reps = {}
    for r in rows:
        if "p_agent" in r:
            reps.setdefault(r["sha"], {})[r["rep"]] = r["p_agent"]
    pairs = [(v[0], v[1]) for v in reps.values() if 0 in v and 1 in v]
    if pairs:
        print(f"repeat stability on {len(pairs)} commits: mean |dp|={statistics.fmean(abs(a - b) for a, b in pairs):.3f}, "
              f"max |dp|={max(abs(a - b) for a, b in pairs):.3f}")
    lat = [r["latency"] for r in ok if r.get("latency")]
    toks = [r["usage"].get("input_tokens", 0) for r in ok if r.get("usage")]
    if lat:
        print(f"latency median {statistics.median(lat):.2f}s; input tokens median {statistics.median(toks):.0f}, total {sum(toks)}")
    for lang in sorted({r["lang"] for r in ok}):
        m = [r["p_agent"] for r in g["M"] if r["lang"] == lang]
        a = [r["p_agent"] for r in g["U_pre"] if r["lang"] == lang]
        if m and a:
            print(f"  {lang}: AUC M vs U_pre {auc(m, a):.3f} (n {len(m)}/{len(a)})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "analyze"])
    ap.add_argument("--config", default="configs/pilot.yaml")
    ap.add_argument("--per-group", type=int, default=60)
    ap.add_argument("--repeat", type=int, default=20)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--diff-chars", type=int, default=12000)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--model", default="jev-1.13-free", choices=sorted(MODELS))
    ap.add_argument("--human-era", type=int, default=0, help="commits per repo from the mature-repo era windows")
    ap.add_argument("--windows", default="H_2018_2020", help="comma list of ERA_WINDOWS keys")
    args = ap.parse_args()
    global MODEL, RESP_NAME
    MODEL = args.model
    RESP_NAME = "responses.jsonl" if MODEL == "jev-1.13-free" else f"responses-{MODEL}.jsonl"
    run(args) if args.cmd == "run" else analyze(args)


if __name__ == "__main__":
    main()
