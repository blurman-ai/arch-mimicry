"""Replay the clean-contour exam of 2026-11-24 (C1-C17, whole corpus, one answer each) on
jev-1.13-free, resumable across free-tier windows.

The 2026-11-24 run used `jev-latest` through the TypeSafe API: recall 165/188 (87.8%), false
positives 6/189 (3.2%). This replay keeps the cards, corpus and prompt of that date (a detached
clean-contour worktree at de33684) and changes only the model, so the two runs are comparable.

Providers: `opencode` = jev-1.13-free (free tier); `opencode-go-1.14`, `opencode-go-1.16` = models
included in OpenCode Go (added to the jev_judge copy in the replay worktree only).

Per-fragment answers are cached in tmp/jev_replay/answers-<provider>.jsonl; a fragment whose call failed
(429, transport) is not cached and is retried in the next window. Calls stop at the first failure.

Usage (from the arch-mimicry root; keys in ~/.config/jev/jev.env):
  python3 scripts/jev_exam_replay.py run   [--worktree tmp/worktrees/cc-jev-replay]
  python3 scripts/jev_exam_replay.py score
"""
from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

CARDS = [f"C{i}" for i in range(1, 18)]
OUT = Path("tmp/jev_replay")
REFERENCE = {"label": "jev-latest, TypeSafe API, 2026-11-24", "found": 165, "dirty": 188, "flagged": 6, "clean": 189}


def load_exam(worktree: Path):
    path = worktree / "exam" / "bin" / "exam"
    loader = importlib.machinery.SourceFileLoader("cc_exam", str(path))
    spec = importlib.util.spec_from_loader("cc_exam", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["cc_exam"] = mod
    loader.exec_module(mod)
    return mod


def items_and_skill(exam, worktree: Path):
    skill = exam.parse_skill((worktree / "skills" / "clean-contour-check" / "SKILL.md").read_text(encoding="utf-8"))
    items = [it for it in exam.load_corpus(worktree / "exam" / "corpus") if it.card in CARDS]
    return items, skill


KEY_FILE = Path.home() / ".config" / "jev" / "jev.env"   # shared by all agents on the machine, see README there
DEFAULT_KEY_VAR = {"opencode": "JEV_FREE_API_KEY", "opencode-go-1.14": "JEV_GO_API_KEY", "opencode-go-1.16": "JEV_GO_API_KEY"}


def env_with_key() -> dict:
    env = dict(os.environ)
    for line in KEY_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def run(args) -> None:
    worktree = Path(args.worktree)
    exam = load_exam(worktree)
    items, skill = items_and_skill(exam, worktree)
    OUT.mkdir(parents=True, exist_ok=True)
    cache = OUT / f"answers-{args.provider}.jsonl"
    done = {json.loads(l)["id"] for l in cache.open()} if cache.exists() else set()
    todo = [it for it in items if it.id not in done]
    print(f"fragments {len(items)}, cached {len(done)}, to call {len(todo)}", flush=True)
    env = env_with_key()
    key_var = args.key_var or DEFAULT_KEY_VAR[args.provider]
    env["JEV_API_KEY"] = env[key_var]  # jev_judge reads JEV_API_KEY first
    judge = worktree / "tools" / "jev_judge.py"
    with cache.open("a") as f:
        for n, it in enumerate(todo, 1):
            with tempfile.NamedTemporaryFile("r", suffix=".jsonl") as st:
                p = subprocess.run([sys.executable, str(judge), "--provider", args.provider, "--max-attempts", "2",
                                    "--stats-out", st.name], input=exam.build_prompt(skill, it),
                                   capture_output=True, text=True, env=env, timeout=300)
                stats = [json.loads(l) for l in open(st.name) if l.strip()]
            s = stats[-1] if stats else {}
            if s.get("outcome") != "answer":
                print(f"stop at {it.id}: {s.get('error') or p.stderr.strip()[:200]}", flush=True)
                break
            verdict, _ = exam.parse_verdict(p.stdout)
            f.write(json.dumps({"id": it.id, "card": it.card, "expected": it.expected, "verdict": verdict,
                                "probabilities": s.get("probabilities"), "model": s.get("model"),
                                "input_tokens": (s.get("usage") or {}).get("input_tokens")}) + "\n")
            f.flush()
            if n % 25 == 0:
                print(f"{n}/{len(todo)}", flush=True)


def score(args) -> None:
    worktree = Path(args.worktree)
    exam = load_exam(worktree)
    items, _ = items_and_skill(exam, worktree)
    rows = {json.loads(l)["id"]: json.loads(l) for l in (OUT / f"answers-{args.provider}.jsonl").open()}
    answered = [it for it in items if it.id in rows]
    per = exam.score(answered, {i: [r["verdict"]] for i, r in rows.items()})
    print(f"answered {len(answered)}/{len(items)} fragments")
    tot = {k: sum(r[k] for r in per.values()) for k in ("dirty", "found", "clean", "flagged", "unsure")}
    print(f"{'card':5s} {'found':>7s} {'flagged':>8s} {'unsure':>6s}")
    for card in sorted(per, key=exam.sort_key):
        r = per[card]
        print(f"{card:5s} {r['found']:3d}/{r['dirty']:<3d} {r['flagged']:4d}/{r['clean']:<3d} {r['unsure']:6d} {'PASS' if r['pass'] else 'FAIL ' + ','.join(r['why_fail'])}")
    print(f"{args.provider}: recall {tot['found']}/{tot['dirty']} = {tot['found'] / max(tot['dirty'], 1):.1%}, "
          f"false {tot['flagged']}/{tot['clean']} = {tot['flagged'] / max(tot['clean'], 1):.1%}, "
          f"cards passed {sum(r['pass'] for r in per.values())}/{len(per)}")
    ref = REFERENCE
    print(f"paid  {ref['label']}: recall {ref['found']}/{ref['dirty']} = {ref['found'] / ref['dirty']:.1%}, "
          f"false {ref['flagged']}/{ref['clean']} = {ref['flagged'] / ref['clean']:.1%}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "score"])
    ap.add_argument("--worktree", default="tmp/worktrees/cc-jev-replay")
    ap.add_argument("--key-var", default=None, help="variable in ~/.config/jev/jev.env; default by provider (JEV_FREE_API_KEY / JEV_GO_API_KEY)")
    ap.add_argument("--provider", default="opencode", help="opencode (jev-1.13-free) | opencode-go-1.14 | opencode-go-1.16")
    a = ap.parse_args()
    run(a) if a.cmd == "run" else score(a)


if __name__ == "__main__":
    main()
