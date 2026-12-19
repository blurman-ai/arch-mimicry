"""Point 4 of #015: does the appearance of an assistant file mark a break in Jev p?

Event without a signature: the first commit in a pilot repository that adds any
assistant file listed in `attribution.assistant_files` of `configs/pilot.yaml`
(CLAUDE.md, AGENTS.md, .cursorrules, .cursor/rules, .github/copilot-instructions.md,
GEMINI.md).  Full blobless bare clones live in the persistent main-clone tmp
(`/home/localadm/projects/arch-mimicry/tmp/jev_marker/<repo_id>`), not in the worktree.

PREREGISTERED 2026-12-19 (committed before the first jev-1.16 call of this probe):
  Repositories: 85 pilot repos whose screen_bundle at HEAD has non-empty
    `assistant_files` (60 of 85); no Jev answer is used for selection.
  Event: earliest commit (committer timestamp) adding an exact assistant-file path
    (`path == marker` or `path.startswith(marker.rstrip('/') + '/')`), full default
    branch history, `--full-history --no-renames --diff-filter=A`.
  Commits: single-parent commits only, `AttributionClassifier` role `human_proxy`
    (`no_agent_marker`), timestamp != event timestamp, and the changed-file list
    contains own code for the repo language (`EXTS[lang_group]`, excluding
    `AGENT_FILES` and vendored paths).  Merges, signed/inferred-agent commits,
    docs-only commits and the event commit itself are excluded.
  Authors: same `author_email` has >= 1 eligible commit strictly before T0 and >= 1
    strictly after T0 (sensitivity set); primary set = >= 2 on each side.
  Sample: up to K = 6 eligible commits closest to T0 on each side per author.
  Jev state: same as `jev_attribution_probe.py` full mode (`attr-v1`): masked message
    without trailers/robot emoji/agent-tool names, masked own-code diff (<= 12000
    chars), changed files, added lines, gap since same author's previous single-parent
    commit.  No author names or emails are sent.  Model `jev-1.16` (OpenCode Go).
  Budget: at most 800 new API calls; on 401/402/403/429 stop immediately, keep cache
    and record the remaining unscheduled calls.  Responses cached in
    `tmp/jev_attr/responses-jev-1.16-marker.jsonl`; wave-1 1.16 cache is read-only
    and reused by (sha, prompt_version, rep).
  Break: per author Delta = mean(p after) - mean(p before) over answered commits.
  Placebo false dates: on the same sampled commits, split the pre-event commits into
    chronological halves (first floor(n/2) vs the rest) and compute the same contrast
    within them; same for post-event commits.  The post split is valid only when no
    other assistant-file addition commit timestamp falls inside the sampled post-event
    span.  Author placebo = mean of available valid pre/post placebo contrasts;
    DiD = mean(Delta - placebo).  Placebo absence band: both placebo 95% intervals
    lie inside [-0.10, +0.10] and both point means satisfy |mean| <= 0.05.
  Inference: mean over authors; primary 95% CI is 2000-replicate cluster bootstrap by
    repository (seed 2026), secondary 95% CI resamples authors (seed 2026).
  Verdict: "перелом в дату события" when lower 95% CI of Delta > 0, lower 95% CI of
    DiD > 0 and placebo absence holds; "не различается" when no positive/negative
    break; numbers are printed regardless.

Usage:
  PYTHONPATH=src:scripts python scripts/jev_marker_probe.py prepare
  PYTHONPATH=src:scripts python scripts/jev_marker_probe.py select
  PYTHONPATH=src:scripts python scripts/jev_marker_probe.py run --dry-run
  PYTHONPATH=src:scripts python scripts/jev_marker_probe.py run --model jev-1.16
  PYTHONPATH=src:scripts python scripts/jev_marker_probe.py analyze
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import random
import re
import shutil
import statistics
import subprocess
import threading
import time
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path

import jev_attribution_probe as probe
from archmimicry.attribution import AttributionClassifier, role_for_kind
from archmimicry.config import load_config
from archmimicry.git_ops import log_commits

MODEL = "jev-1.16"
PROMPT_VERSION = "attr-v1"
MAIN_TMP = Path("/home/localadm/projects/arch-mimicry/tmp")
MARKER_DIR = MAIN_TMP / "jev_marker"
CACHE_FILE = MAIN_TMP / "jev_attr" / "responses-jev-1.16-marker.jsonl"
OLD_CACHE_FILE = MAIN_TMP / "jev_attr" / "responses-jev-1.16.jsonl"
K_PER_SIDE = 6
MIN_SIDE_PRIMARY = 2
MIN_SIDE_SENS = 1
MAX_NEW_CALLS = 800
BOOT = 2000
SEED = 2026
DIFF_CHARS = 12000
WORKERS = 4
PLACEBO_BAND = 0.10
PLACEBO_POINT_BAND = 0.05
VENDOR = re.compile(r"(^|/)(node_modules|vendor|dist|build|third_party)/")


def git_env(lazy: bool = False) -> dict[str, str]:
    env = {
        "PATH": "/usr/bin:/bin",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_LFS_SKIP_SMUDGE": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    if not lazy:
        env["GIT_NO_LAZY_FETCH"] = "1"
    return env


def git_text(repo: Path, *args: str, timeout: int = 600, lazy: bool = False) -> str:
    proc = subprocess.run(
        ["git", "-c", "core.quotepath=false", "-c", "core.hooksPath=/dev/null", "-C", str(repo), *args],
        capture_output=True, text=True, timeout=timeout, errors="replace", env=git_env(lazy),
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:4])} failed in {repo}: {proc.stderr[-300:]}")
    return proc.stdout


def candidate_repos(manifest: Path, measurements: Path) -> list[dict]:
    pilot = list(csv.DictReader(open(manifest, encoding="utf-8")))
    bundles: dict[str, dict] = {}
    for line in open(measurements, encoding="utf-8"):
        if not line.strip():
            continue
        rec = json.loads(line)
        if rec.get("key") == "screen_bundle" and rec.get("status") == "ok":
            bundles[str(rec["repo_id"])] = rec["value"]
    result = []
    for row in pilot:
        rid = str(row["id"])
        bundle = bundles.get(rid)
        if bundle is None:
            raise RuntimeError(f"no screen_bundle for pilot repo {rid} {row.get('full_name')}")
        files = bundle.get("assistant_files") or []
        if files:
            result.append({
                "repo_id": rid, "full_name": row["full_name"], "lang": row["lang_group"],
                "head_assistant_files": list(files),
            })
    return sorted(result, key=lambda r: r["full_name"])


def is_assistant_path(path: str, patterns: list[str]) -> bool:
    for marker in patterns:
        if path == marker or path.startswith(marker.rstrip("/") + "/"):
            return True
    return False


def assistant_additions(repo: Path, patterns: list[str]) -> list[dict]:
    raw = git_text(
        repo, "log", "--full-history", "--no-renames", "--diff-filter=A",
        "--name-status", "--format=%x1e%H%x1f%ct", "--", *patterns,
    )
    events = []
    for chunk in raw.split("\x1e"):
        if not chunk.strip():
            continue
        lines = chunk.splitlines()
        head = lines[0].split("\x1f")
        if len(head) < 2 or not head[0] or not head[1].isdigit():
            continue
        paths = []
        for line in lines[1:]:
            if not line.startswith("A\t"):
                continue
            path = line.split("\t", 1)[1]
            if is_assistant_path(path, patterns):
                paths.append(path)
        if paths:
            events.append({"sha": head[0], "ts": int(head[1]), "paths": sorted(paths)})
    return sorted(events, key=lambda e: (e["ts"], e["sha"]))


def names_by_commit(repo: Path) -> dict[str, list[str]]:
    raw = git_text(repo, "log", "--no-merges", "--no-renames", "--name-only", "--format=@@%H")
    result: dict[str, list[str]] = {}
    sha, buf = None, []
    for line in raw.splitlines():
        if line.startswith("@@"):
            if sha is not None:
                result[sha] = buf
            sha, buf = line[2:], []
        elif line.strip():
            buf.append(line)
    if sha is not None:
        result[sha] = buf
    return result


def own_code_names(names: list[str], lang: str) -> list[str]:
    exts = probe.EXTS[lang]
    return [p for p in names if p.endswith(exts) and not probe.AGENT_FILES.search(p) and not VENDOR.search(p)]


def author_key(email: str) -> str:
    return hashlib.sha1(email.encode("utf-8")).hexdigest()[:12]


def commit_meta(commits) -> dict[str, dict]:
    """Gap to the same author's previous single-parent commit in full history."""
    ordered = sorted(commits, key=lambda c: (c.timestamp, c.sha))
    last: dict[str, int] = {}
    meta = {}
    for c in ordered:
        prev = last.get(c.author_email)
        meta[c.sha] = {
            "ts": c.timestamp,
            "gap": (c.timestamp - prev) / 60 if prev is not None else None,
            "msg": c.body,
            "author_key": author_key(c.author_email),
        }
        last[c.author_email] = c.timestamp
    return meta


def select_repo(repo: dict, repo_dir: Path, patterns: list[str], clf: AttributionClassifier,
                cfg) -> dict | None:
    adds = assistant_additions(repo_dir, patterns)
    if not adds:
        return None
    event = adds[0]
    t0 = event["ts"]
    commits = [c for c in log_commits(repo_dir, 600) if len(c.parents) == 1]
    meta = commit_meta(commits)
    names = names_by_commit(repo_dir)
    by_author: dict[str, dict[str, list[dict]]] = defaultdict(lambda: {"pre": [], "post": []})
    n_human = {"pre": 0, "post": 0}
    for c in commits:
        try:
            role = role_for_kind(clf.classify(c).kind.value, "no_agent_marker")
        except ValueError:
            role = "automation"
        if role != "human_proxy" or c.timestamp == t0:
            continue
        if not own_code_names(names.get(c.sha, []), repo["lang"]):
            continue
        side = "pre" if c.timestamp < t0 else "post"
        m = meta[c.sha]
        by_author[m["author_key"]][side].append({
            "repo_id": repo["repo_id"], "full_name": repo["full_name"], "lang": repo["lang"],
            "author_key": m["author_key"], "sha": c.sha, "ts": c.timestamp,
            "gap": m["gap"], "msg": m["msg"], "side": side,
            "event_sha": event["sha"], "event_ts": t0,
        })
        n_human[side] += 1
    authors = []
    rows = []
    for akey in sorted(by_author):
        sides = by_author[akey]
        pre = sorted(sides["pre"], key=lambda r: (r["ts"], r["sha"]))
        post = sorted(sides["post"], key=lambda r: (r["ts"], r["sha"]))
        if len(pre) < MIN_SIDE_SENS or len(post) < MIN_SIDE_SENS:
            continue
        primary = len(pre) >= MIN_SIDE_PRIMARY and len(post) >= MIN_SIDE_PRIMARY
        picked_pre = pre[-K_PER_SIDE:]
        picked_post = post[:K_PER_SIDE]
        for r in picked_pre + picked_post:
            r["primary"] = primary
            r["n_pre_total"] = len(pre)
            r["n_post_total"] = len(post)
            rows.append(r)
        authors.append({
            "author_key": akey, "n_pre": len(pre), "n_post": len(post), "primary": primary,
            "selected_pre": [r["sha"] for r in picked_pre], "selected_post": [r["sha"] for r in picked_post],
        })
    return {
        "repo_id": repo["repo_id"], "full_name": repo["full_name"], "lang": repo["lang"],
        "event_sha": event["sha"], "event_ts": t0,
        "event_date": datetime.fromtimestamp(t0, timezone.utc).date().isoformat(),
        "event_paths": event["paths"], "add_events": adds, "n_human": n_human,
        "authors": authors, "rows": rows,
    }


def build_selection(cfg_path: str, marker_dir: Path, manifest: Path, measurements: Path) -> dict:
    cfg = load_config(Path(cfg_path))
    clf = AttributionClassifier(cfg.attribution)
    patterns = list(cfg.attribution.assistant_files)
    candidates = candidate_repos(manifest, measurements)
    events = []
    all_rows = []
    missing = []
    for repo in candidates:
        repo_dir = marker_dir / repo["repo_id"]
        if not (repo_dir / "HEAD").exists():
            missing.append(repo["repo_id"])
            continue
        selected = select_repo(repo, repo_dir, patterns, clf, cfg)
        if selected is None:
            continue
        events.append(selected)
        all_rows.extend(selected["rows"])
    if missing:
        raise RuntimeError(f"missing marker clones in {marker_dir}: {missing}; run prepare first")
    return {
        "registered": {
            "model": MODEL, "prompt_version": PROMPT_VERSION, "k_per_side": K_PER_SIDE,
            "min_side_primary": MIN_SIDE_PRIMARY, "min_side_sens": MIN_SIDE_SENS,
            "max_new_calls": MAX_NEW_CALLS, "boot": BOOT, "seed": SEED,
            "diff_chars": DIFF_CHARS, "placebo_band": PLACEBO_BAND,
            "placebo_point_band": PLACEBO_POINT_BAND,
        },
        "candidates": len(candidates), "events": events, "rows": all_rows,
    }


def public_selection(sel: dict) -> dict:
    events = []
    for ev in sel["events"]:
        events.append({
            "repo_id": ev["repo_id"], "full_name": ev["full_name"], "lang": ev["lang"],
            "event_sha": ev["event_sha"], "event_ts": ev["event_ts"], "event_date": ev["event_date"],
            "event_paths": ev["event_paths"], "add_events": ev["add_events"],
            "n_human": ev["n_human"], "authors": ev["authors"],
        })
    rows = [{k: v for k, v in r.items() if k not in ("msg", "gap")} for r in sel["rows"]]
    return {**sel, "events": events, "rows": rows}


def selection_counts(sel: dict) -> dict:
    rows = sel["rows"]
    authors_primary = {(r["repo_id"], r["author_key"]) for r in rows if r["primary"]}
    authors_all = {(r["repo_id"], r["author_key"]) for r in rows}
    return {
        "candidates": sel["candidates"], "event_repos": len(sel["events"]),
        "event_repos_with_authors": len({ev["repo_id"] for ev in sel["events"] if ev["authors"]}),
        "authors_all": len(authors_all), "authors_primary": len(authors_primary),
        "repos_with_authors": len({r["repo_id"] for r in rows}),
        "repos_primary": len({r["repo_id"] for r in rows if r["primary"]}),
        "rows": len(rows), "rows_primary": sum(1 for r in rows if r["primary"]),
        "rows_pre": sum(1 for r in rows if r["side"] == "pre"),
        "rows_post": sum(1 for r in rows if r["side"] == "post"),
    }


def cmd_prepare(args) -> None:
    args.marker_dir.mkdir(parents=True, exist_ok=True)
    candidates = candidate_repos(Path(args.pilot_manifest), Path(args.measurements))
    for repo in candidates:
        dest = args.marker_dir / repo["repo_id"]
        if (dest / "HEAD").exists():
            continue
        part = args.marker_dir / (repo["repo_id"] + ".part")
        if part.exists():
            shutil.rmtree(part)
        proc = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "clone", "-q", "--bare",
             "--filter=blob:none", "--no-tags", "--single-branch",
             f"https://github.com/{repo['full_name']}.git", str(part)],
            capture_output=True, text=True, timeout=600, env=git_env(),
        )
        if proc.returncode != 0:
            shutil.rmtree(part, ignore_errors=True)
            raise RuntimeError(f"clone failed for {repo['full_name']}: {proc.stderr[-300:]}")
        os.replace(part, dest)
        print("cloned", repo["repo_id"], repo["full_name"], flush=True)
    print(f"candidates {len(candidates)}, clones ready in {args.marker_dir}")


def cmd_select(args) -> None:
    sel = build_selection(args.config, args.marker_dir, Path(args.pilot_manifest), Path(args.measurements))
    public = public_selection(sel)
    args.marker_dir.mkdir(parents=True, exist_ok=True)
    (args.marker_dir / "selection.json").write_text(json.dumps(public, ensure_ascii=False, indent=1))
    counts = selection_counts(sel)
    print(json.dumps(counts, ensure_ascii=False, indent=1))
    print("repos with author(s):")
    for ev in sel["events"]:
        if ev["authors"]:
            print(f"  {ev['repo_id']:>12} {ev['full_name']:42s} {ev['event_date']} "
                  f"{','.join(ev['event_paths'])[:45]:45s} authors={len(ev['authors'])} "
                  f"pre/post human={ev['n_human']['pre']}/{ev['n_human']['post']}")
    skipped = [ev for ev in sel["events"] if not ev["authors"]]
    print(f"repos with event but no spanning author after own-code filter: {len(skipped)}")


def cached_keys(*paths: Path) -> set[tuple[str, str, int]]:
    done: set[tuple[str, str, int]] = set()
    for path in paths:
        if not path.exists():
            continue
        for line in path.open():
            if not line.strip():
                continue
            rec = json.loads(line)
            if "p_agent" in rec:
                done.add((rec["sha"], rec.get("prompt_version", "attr-v1"), rec.get("rep", 0)))
    return done


def row_for_state(row: dict, marker_dir: Path) -> dict:
    return {
        "repo_dir": str(marker_dir / row["repo_id"]),
        "repo_id": row["repo_id"], "sha": row["sha"], "lang": row["lang"],
        "msg": row["msg"], "gap": row["gap"], "group": row["side"],
        "author_key": row["author_key"], "primary": row["primary"],
    }


def cmd_run(args) -> None:
    global MODEL
    MODEL = args.model
    probe.MODEL = MODEL
    sel = build_selection(args.config, args.marker_dir, Path(args.pilot_manifest), Path(args.measurements))
    public = public_selection(sel)
    args.marker_dir.mkdir(parents=True, exist_ok=True)
    (args.marker_dir / "selection.json").write_text(json.dumps(public, ensure_ascii=False, indent=1))
    counts = selection_counts(sel)
    print(f"selection: {json.dumps(counts, ensure_ascii=False)}", flush=True)
    done = cached_keys(args.cache_file, args.read_cache)
    rows = sel["rows"]
    # Primary authors first so a 429 stop cannot starve the primary set.
    rows = sorted(rows, key=lambda r: (not r["primary"], r["repo_id"], r["author_key"],
                                       r["side"], r["ts"], r["sha"]))
    jobs = [r for r in rows if (r["sha"], PROMPT_VERSION, 0) not in done]
    cached_hits = len(rows) - len(jobs)
    max_new = min(args.max_new, MAX_NEW_CALLS) if args.max_new else MAX_NEW_CALLS
    if args.dry_run:
        print(f"rows {len(rows)}, cached hits {cached_hits}, calls to make {len(jobs)}, max_new {max_new}")
        if jobs:
            state = probe.make_state(row_for_state(jobs[0], args.marker_dir), args.diff_chars, "full")
            print("first state chars:", len(state) if state else None)
            if state:
                print(state[:1500])
        return
    key = probe.load_key()
    args.cache_file.parent.mkdir(parents=True, exist_ok=True)
    stop_event = threading.Event()

    def work(job):
        if stop_event.is_set():
            return None
        state = probe.make_state(row_for_state(job, args.marker_dir), args.diff_chars, "full")
        out = {
            "sha": job["sha"], "rep": 0, "repo_id": job["repo_id"],
            "author_key": job["author_key"], "side": job["side"], "primary": job["primary"],
            "prompt_version": PROMPT_VERSION, "model": MODEL, "mode": "full",
        }
        if state is None:
            out["skip"] = "no own-code diff"
            return out
        out["state_chars"] = len(state)
        d = probe.call(key, state)
        if "_error" in d:
            out["error"] = d["_error"]
            out["_limit"] = bool(d.get("_limit"))
        else:
            out["p_agent"] = d["answers"]["agent"]["noul"]
            out["usage"] = d.get("usage")
            out["latency"] = round(d["_latency"], 3)
            out["model_version"] = d.get("model_version") or d.get("model")
        return out

    written = new_calls = answered = errors = skipped = 0
    limit_hit = None
    with ThreadPoolExecutor(max_workers=args.workers) as ex, args.cache_file.open("a") as f:
        pending = set()
        iterator = iter(jobs)
        while True:
            while (len(pending) < args.workers * 2 and not stop_event.is_set()
                   and new_calls < max_new):
                try:
                    job = next(iterator)
                except StopIteration:
                    break
                new_calls += 1
                pending.add(ex.submit(work, job))
            if not pending:
                break
            done_futs, pending = wait(pending, return_when=FIRST_COMPLETED)
            for fut in done_futs:
                out = fut.result()
                if out is None:
                    continue
                f.write(json.dumps(out, ensure_ascii=False) + "\n")
                f.flush()
                written += 1
                if "p_agent" in out:
                    answered += 1
                elif "skip" in out:
                    skipped += 1
                if "error" in out:
                    errors += 1
                    print("error:", out["error"][:300], flush=True)
                    if out.get("_limit"):
                        limit_hit = out["error"][:300]
                        stop_event.set()
                if written % 25 == 0:
                    print(f"{written}/{len(jobs)} new_calls={new_calls} answered={answered}", flush=True)
    remaining = sum(1 for r in rows if (r["sha"], PROMPT_VERSION, 0) not in cached_keys(args.cache_file, args.read_cache))
    status = {
        "model": MODEL, "rows": len(rows), "cached_hits": cached_hits,
        "jobs_submitted": new_calls, "answered_new": answered, "skipped": skipped,
        "errors": errors, "limit_hit": limit_hit, "remaining_calls": remaining,
        "budget_new_calls": max_new,
    }
    (args.marker_dir / "run_status.json").write_text(json.dumps(status, ensure_ascii=False, indent=1))
    print(json.dumps(status, ensure_ascii=False, indent=1), flush=True)


def load_p_map(paths: list[Path]) -> dict[str, float]:
    answers: dict[str, float] = {}
    for path in reversed(paths):
        if not path.exists():
            continue
        for line in path.open():
            if not line.strip():
                continue
            rec = json.loads(line)
            if "p_agent" not in rec or rec.get("rep", 0) != 0:
                continue
            if rec.get("prompt_version", "attr-v1") != PROMPT_VERSION:
                continue
            if rec.get("model") != MODEL:
                continue
            answers[rec["sha"]] = float(rec["p_agent"])
    return answers


def split_halves(commits: list[dict]) -> tuple[list[dict], list[dict]]:
    ordered = sorted(commits, key=lambda r: (r["ts"], r["sha"]))
    cut = len(ordered) // 2
    return ordered[:cut], ordered[cut:]


def split_is_clean_post(commits: list[dict], other_add_ts: list[int]) -> bool:
    if not commits:
        return False
    lo = min(r["ts"] for r in commits)
    hi = max(r["ts"] for r in commits)
    return not any(lo <= ts <= hi for ts in other_add_ts)


def value_for(commits: list[dict], p_map: dict[str, float], field: str = "p") -> list[float]:
    if field == "p":
        return [p_map[r["sha"]] for r in commits if r["sha"] in p_map]
    return []


def author_metrics(ev: dict, rows: list[dict], p_map: dict[str, float]) -> list[dict]:
    by_author: dict[str, dict[str, list[dict]]] = defaultdict(lambda: {"pre": [], "post": []})
    for r in rows:
        by_author[r["author_key"]][r["side"]].append(r)
    other_add_ts = [e["ts"] for e in ev["add_events"] if e["sha"] != ev["event_sha"]]
    result = []
    for akey in sorted(by_author):
        sides = by_author[akey]
        pre, post = sides["pre"], sides["post"]
        p_pre = value_for(pre, p_map)
        p_post = value_for(post, p_map)
        if not p_pre or not p_post:
            continue
        rec = {
            "repo_id": ev["repo_id"], "full_name": ev["full_name"], "author_key": akey,
            "primary": bool(pre[0].get("primary")),
            "n_pre": len(p_pre), "n_post": len(p_post),
            "mean_pre": statistics.fmean(p_pre), "mean_post": statistics.fmean(p_post),
            "delta": statistics.fmean(p_post) - statistics.fmean(p_pre),
            "placebo_pre": None, "placebo_post": None,
        }
        early, late = split_halves(pre)
        if early and late:
            pe, pl = value_for(early, p_map), value_for(late, p_map)
            if pe and pl:
                rec["placebo_pre"] = statistics.fmean(pl) - statistics.fmean(pe)
        if split_is_clean_post(post, other_add_ts):
            early, late = split_halves(post)
            if early and late:
                pe, pl = value_for(early, p_map), value_for(late, p_map)
                if pe and pl:
                    rec["placebo_post"] = statistics.fmean(pl) - statistics.fmean(pe)
        vals = [v for v in (rec["placebo_pre"], rec["placebo_post"]) if v is not None]
        rec["placebo"] = statistics.fmean(vals) if vals else None
        rec["did"] = rec["delta"] - rec["placebo"] if rec["placebo"] is not None else None
        result.append(rec)
    return result


def boot_mean(values_by_cluster: dict[str, list[float]], n_boot: int, seed: int,
              by_authors: bool = False) -> tuple[float, tuple[float, float]]:
    vals = [v for group in values_by_cluster.values() for v in group]
    point = statistics.fmean(vals)
    keys = sorted(values_by_cluster)
    if not keys:
        return float("nan"), (float("nan"), float("nan"))
    rng = random.Random(seed)
    draws = []
    if by_authors:
        flat = [v for k in keys for v in values_by_cluster[k]]
        n = len(flat)
        for _ in range(n_boot):
            draws.append(statistics.fmean(rng.choice(flat) for _ in range(n)))
    else:
        for _ in range(n_boot):
            chosen = [rng.choice(keys) for _ in keys]
            sample = [v for k in chosen for v in values_by_cluster[k]]
            draws.append(statistics.fmean(sample))
    return point, (probe.quantile(draws, .025), probe.quantile(draws, .975))


def summarize(records: list[dict], field: str) -> dict:
    vals = [(r["repo_id"], r["author_key"], r[field]) for r in records if r.get(field) is not None]
    if not vals:
        return {"n": 0, "repos": 0, "mean": float("nan"), "ci_repo": (float("nan"), float("nan")),
                "ci_author": (float("nan"), float("nan")), "median": float("nan")}
    by_repo: dict[str, list[float]] = defaultdict(list)
    by_author: dict[str, list[float]] = defaultdict(list)
    for repo, akey, val in vals:
        by_repo[repo].append(val)
        by_author[f"{repo}:{akey}"].append(val)
    point, ci_repo = boot_mean(by_repo, BOOT, SEED)
    _, ci_author = boot_mean(by_author, BOOT, SEED, by_authors=True)
    return {
        "n": len(vals), "repos": len(by_repo), "mean": point,
        "ci_repo": ci_repo, "ci_author": ci_author,
        "median": statistics.median(v for _, _, v in vals),
        "share_pos": sum(v > 0 for _, _, v in vals) / len(vals),
    }


def fmt_ci(ci: tuple[float, float]) -> str:
    if not ci or math.isnan(ci[0]):
        return "[nan, nan]"
    return f"[{ci[0]:.3f}, {ci[1]:.3f}]"


def analyze_records(records: list[dict], label: str) -> dict:
    print(f"\n=== {label} (authors {len(records)}) ===")
    stats = {}
    for field, name in (
        ("delta", "Delta pre->post"),
        ("placebo_pre", "placebo pre split"),
        ("placebo_post", "placebo post split"),
        ("placebo", "placebo author mean"),
        ("did", "Delta - placebo"),
    ):
        s = summarize(records, field)
        stats[field] = s
        print(f"  {name:22s} n={s['n']:3d} repos={s['repos']:2d} mean={s['mean']:+.3f} "
              f"ci_repo={fmt_ci(s['ci_repo'])} ci_author={fmt_ci(s['ci_author'])} "
              f"median={s.get('median', float('nan')):+.3f} share>0={s.get('share_pos', float('nan')):.2f}")
    pre_vals = [r["mean_pre"] for r in records]
    post_vals = [r["mean_post"] for r in records]
    if pre_vals and post_vals:
        print(f"  mean of author means pre={statistics.fmean(pre_vals):.3f} "
              f"post={statistics.fmean(post_vals):.3f}")
    return stats


def verdict(primary_stats: dict) -> str:
    d = primary_stats["delta"]
    did = primary_stats["did"]
    pp = primary_stats["placebo_pre"]
    pq = primary_stats["placebo_post"]
    dlo, dhi = d["ci_repo"]
    ilo, ihi = did["ci_repo"]
    break_pos = dlo > 0 and ilo > 0
    break_neg = dhi < 0 and ihi < 0
    def absent(s):
        if s["n"] == 0 or math.isnan(s["mean"]):
            return False
        lo, hi = s["ci_repo"]
        return abs(s["mean"]) <= PLACEBO_POINT_BAND and lo >= -PLACEBO_BAND and hi <= PLACEBO_BAND
    placebo_ok = absent(pp) and absent(pq)
    if break_pos and placebo_ok:
        word = "перелом в дату события"
    elif break_neg and placebo_ok:
        word = "обратный перелом в дату события"
    elif break_pos or break_neg:
        word = "перелом есть, плацебо не в полосе"
    else:
        word = "не различается"
    return (f"итог: {word} — Delta={d['mean']:+.3f} {fmt_ci(d['ci_repo'])}, "
            f"DiD={did['mean']:+.3f} {fmt_ci(did['ci_repo'])}, "
            f"плацебо pre={pp['mean']:+.3f} {fmt_ci(pp['ci_repo'])}, "
            f"post={pq['mean']:+.3f} {fmt_ci(pq['ci_repo'])}, "
            f"плацебо в полосе ±{PLACEBO_BAND:.2f}: {'да' if placebo_ok else 'нет'}")


def print_author_table(records: list[dict]) -> None:
    for r in sorted(records, key=lambda x: (x["full_name"], -x["delta"])):
        pp = f"{r['placebo_pre']:+.2f}" if r["placebo_pre"] is not None else "  na"
        pq = f"{r['placebo_post']:+.2f}" if r["placebo_post"] is not None else "  na"
        print(f"  {r['repo_id']:>12} {r['full_name'][:36]:36s} {r['author_key']} "
              f"n={r['n_pre']}/{r['n_post']} pre={r['mean_pre']:.2f} post={r['mean_post']:.2f} "
              f"d={r['delta']:+.2f} pp={pp} pq={pq}")


def cmd_analyze(args) -> None:
    global MARKER_DIR
    MARKER_DIR = args.marker_dir
    path = args.marker_dir / "selection.json"
    if args.rebuild_selection or not path.exists():
        sel = build_selection(args.config, args.marker_dir, Path(args.pilot_manifest), Path(args.measurements))
        public = public_selection(sel)
        path.write_text(json.dumps(public, ensure_ascii=False, indent=1))
    else:
        public = json.loads(path.read_text())
    p_map = load_p_map([args.cache_file, args.read_cache])
    print(f"answers loaded for {len(p_map)} shas; selection rows {len(public['rows'])}")
    rows_by_repo: dict[str, list[dict]] = defaultdict(list)
    for row in public["rows"]:
        rows_by_repo[row["repo_id"]].append(row)
    records = []
    for ev in public["events"]:
        recs = author_metrics(ev, rows_by_repo.get(ev["repo_id"], []), p_map)
        for r in recs:
            r["event_date"] = ev["event_date"]
            r["event_paths"] = ev["event_paths"]
        records.extend(recs)
    primary = [r for r in records if r["primary"]]
    sens = records
    print(f"repos in selection: {len(public['events'])}; answered authors all {len(sens)}, primary {len(primary)}")
    stats_all = analyze_records(sens, "all spanning authors (>=1 each side)")
    stats_primary = analyze_records(primary, "primary authors (>=2 each side)")
    if args.authors:
        print("\nper-author contrasts (primary):")
        print_author_table(primary)
    print()
    print(verdict(stats_primary))
    out = {"all": stats_all, "primary": stats_primary,
           "authors_primary": primary, "authors_all": sens}
    args.marker_dir.mkdir(parents=True, exist_ok=True)
    (args.marker_dir / "analysis.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))


def main() -> None:
    global MODEL
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "select", "run", "analyze"])
    ap.add_argument("--config", default="configs/pilot.yaml")
    ap.add_argument("--pilot-manifest", default="data/samples/pilot_manifest.csv")
    ap.add_argument("--measurements", default="data/catalog/exports/measurements.jsonl")
    ap.add_argument("--marker-dir", type=Path, default=MARKER_DIR)
    ap.add_argument("--cache-file", type=Path, default=CACHE_FILE)
    ap.add_argument("--read-cache", type=Path, default=OLD_CACHE_FILE)
    ap.add_argument("--model", default=MODEL, choices=sorted(probe.MODELS))
    ap.add_argument("--max-new", type=int, default=0)
    ap.add_argument("--workers", type=int, default=WORKERS)
    ap.add_argument("--diff-chars", type=int, default=DIFF_CHARS)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--authors", action="store_true")
    ap.add_argument("--rebuild-selection", action="store_true")
    args = ap.parse_args()
    MODEL = args.model
    if args.cmd == "prepare":
        cmd_prepare(args)
    elif args.cmd == "select":
        cmd_select(args)
    elif args.cmd == "run":
        cmd_run(args)
    else:
        cmd_analyze(args)


if __name__ == "__main__":
    main()
