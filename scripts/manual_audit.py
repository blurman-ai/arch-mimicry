#!/usr/bin/env python3
"""Prepare and score the manual audit sheets for #005.

Human annotation is separate: every sheet has an empty ``human_label`` column
that only a person fills.  Model labels are preliminary, live in ``model_label``
(next to ``model_score``), and never replace ``human_label``.

Sheets written under ``data/annotations/audit_2026-12``:
  attribution.csv      40 direct_agent + 40 inferred_agent + 40 human_proxy
                       commits sampled from the frozen #001 commit_samples.csv.
  owncode_files.csv    20 random current-head file_classifications rows.
  owncode_trees.csv    10 disputed trees: 5 largest vendor+generated trees and
                       5 largest own trees in non-standard layouts.
  new_occurrences.csv  template header only until #003 publishes its export
                       and report; ``new-occurrences`` builds it from those.

Usage:
  PYTHONPATH=src python scripts/manual_audit.py build --seed 20261219
  PYTHONPATH=src python scripts/manual_audit.py label --model jev-1.16
  PYTHONPATH=src python scripts/manual_audit.py metrics
  PYTHONPATH=src python scripts/manual_audit.py new-occurrences \\
      --discrepancies-csv ... --occurrences-csv ...
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import math
import os
import random
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROBE_PATH = Path(__file__).resolve().with_name("jev_attribution_probe.py")


def _load_probe():
    spec = importlib.util.spec_from_file_location("jev_attribution_probe", PROBE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PROBE = _load_probe()

DEFAULT_SEED = 20261219
DEFAULT_OUT = Path("data/annotations/audit_2026-12")
DEFAULT_CACHE = Path("data/cache/repos")
DEFAULT_CONFIG = Path("configs/pilot.yaml")
DEFAULT_EXPORTS = Path("data/catalog/exports")
DEFAULT_MANIFEST = Path("data/samples/pilot_manifest.csv")
ROLES = ("direct_agent", "inferred_agent", "human_proxy")
ROLE_SAMPLE = 40
OWNC0DE_FILES_SAMPLE = 20
OWNC0DE_TREES = 10
NEW_OCCURRENCES_SAMPLE = 30
NEW_OCCURRENCES_DISCREPANCIES = 20
TREE_VENDOR_GENERATED = 5
TREE_OWN_NONSTANDARD = 5
# DECISION 2026-12-19: non-standard layout means >=25% of own files sit under
# top-level directories outside the conventional roots below; owner not confirmed.
STANDARD_LAYOUT_ROOTS = frozenset({
    "src", "app", "apps", "lib", "packages", "pkg", "server", "client", "web",
    "frontend", "backend", "api", "core", "modules", "services", "internal",
    "cmd", "include", "components", "scripts", "resources", "res", "test",
    "tests", "docs", "doc", "examples", "example", "tools", "bin", "plugins",
    "themes", "public", "static", "assets", "migrations", "proto", "deploy",
    "infra", "config", "configs", "shared", "common", "utils", "hooks",
    "evals", "renderer", "main", "preload",
})
NONSTANDARD_MIN_SHARE = 0.25
DEFAULT_MODEL = "jev-1.16"
MODEL_PROMPT_VERSION = "audit-005-v1"
HUMAN_PLACEHOLDER = ""
JEV_KEY_FILE = PROBE.KEY_FILE

ATTR_COLUMNS = [
    "annotation_id", "stratum", "seed", "repo_id", "full_name", "sha",
    "committed_at", "phase", "attribution_role", "attribution_kind", "evidence",
    "commit_subject", "commit_message", "added_own_lines", "model_label",
    "model_score", "human_label", "comment",
]
FILE_COLUMNS = [
    "annotation_id", "stratum", "seed", "repo_id", "full_name", "sha", "path",
    "category", "reason", "bytes", "loc", "model_label", "model_score",
    "human_label", "comment",
]
TREE_COLUMNS = [
    "annotation_id", "stratum", "seed", "repo_id", "full_name", "sha",
    "selection_reason", "own_files", "own_bytes", "own_loc", "vendor_files",
    "vendor_bytes", "generated_files", "generated_bytes", "other_files",
    "other_bytes", "nonstandard_own_share", "top_paths", "model_label",
    "model_score", "human_label", "comment",
]
NEW_OCC_COLUMNS = [
    "annotation_id", "sheet", "stratum", "seed", "repo_id", "full_name", "sha",
    "path", "kind", "old_count", "new_count", "fingerprint", "evidence",
    "source_report", "model_label", "model_score", "human_label", "comment",
]

FILE_QUESTION = {
    "category": {
        "type": "choice",
        "question": "Which category should this file have in the project's own-code classification?",
        "criteria": {
            "own": "Project source code maintained by the project developers (not vendored or generated).",
            "test": "Test, spec, fixture or test data file.",
            "vendor": "Third-party or vendored code, or build output copied under vendor/build/dist.",
            "generated": "Generated, minified or auto-produced file.",
            "docs": "Documentation or prose file.",
            "config": "Configuration, lockfile, manifest or settings file.",
            "example": "Example, demo, sample or playground file.",
            "unclear": "The supplied material is not enough to decide.",
        },
    }
}
TREE_QUESTION = {
    "verdict": {
        "type": "choice",
        "question": "Does the file classification summary of this repository tree look correct?",
        "criteria": {
            "ok": "The assigned categories look consistent with the paths and reasons; no large block of project source is misclassified as vendor/generated or vice versa.",
            "wrong": "A substantial part of the tree is likely misclassified: e.g. project source classified as vendor/generated/test/config or third-party/generated code classified as own.",
            "unclear": "The summary is not enough to decide.",
        },
    }
}
NEW_OCCURRENCE_QUESTION = {
    "novelty": {
        "type": "choice",
        "question": "How should this occurrence from the #003 counter_v2 new_occurrence sheet be classified for the manual audit?",
        "criteria": {
            "new": "Genuinely new code introduced by this commit: the occurrence was not present in the parent revision and is not a move, copy or edit of an existing occurrence.",
            "moved": "Moved, copied or renamed from another place in the parent revision: the same or nearly the same occurrence existed elsewhere before this commit.",
            "edited_old": "An edit or continuation of an existing occurrence at the same place in the parent revision; its normalized shape changed because the old block was modified.",
            "unclear": "The supplied diff/context is not enough to decide.",
        },
    }
}


def rng_for(seed: int, label: str) -> random.Random:
    return random.Random(f"{seed}:{label}")


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def write_sheet(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in columns})


def guard_existing_annotations(path: Path, force: bool) -> None:
    if force or not path.exists():
        return
    rows = read_csv(path)
    if any((row.get("human_label") or "").strip() or (row.get("comment") or "").strip() for row in rows):
        raise SystemExit(f"refusing to overwrite human annotations in {path}; use --force")


def load_manifest(path: Path) -> dict[str, dict[str, str]]:
    return {row["id"]: row for row in read_csv(path)}


def load_heads(path: Path) -> dict[str, str]:
    rows = read_csv(path)
    heads = {row["id"]: row.get("head_sha", "") for row in rows if row.get("status") == "accepted"}
    return heads


def ensure_commit(cache: Path, repo_id: str, sha: str, seen: set[tuple[str, str]]) -> None:
    key = (repo_id, sha)
    if key in seen:
        return
    repo = cache / repo_id
    if not (repo / ".git").exists() and not (repo / "HEAD").exists():
        raise ValueError(f"cache clone missing for repo {repo_id}: {repo}")
    proc = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "cat-file", "-t", sha],
        cwd=repo, capture_output=True, text=True, timeout=60,
        env={"PATH": "/usr/bin:/bin", "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"},
    )
    if proc.returncode != 0 or proc.stdout.strip() != "commit":
        raise ValueError(f"commit {sha} not found in cached clone {repo_id}: {proc.stderr.strip()[:200]}")
    seen.add(key)


def select_attribution(rows: list[dict[str, str]], seed: int) -> list[dict[str, str]]:
    selected: list[dict[str, str]] = []
    for role in ROLES:
        pool = sorted(
            (row for row in rows if row["attribution_role"] == role),
            key=lambda row: (row["repo_id"], row["committed_at"], row["sha"]),
        )
        if len(pool) < ROLE_SAMPLE:
            raise ValueError(f"not enough {role} rows: {len(pool)} < {ROLE_SAMPLE}")
        picked = rng_for(seed, f"attribution:{role}").sample(pool, ROLE_SAMPLE)
        selected.extend(picked)
    return selected


def _parse_iso_z(value: str) -> float:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def _classifier(config_path: Path):
    from archmimicry.attribution import AttributionClassifier
    from archmimicry.config import load_config

    return AttributionClassifier(load_config(config_path).attribution)


def repo_log_info(repo_dir: Path, classifier) -> dict:
    from archmimicry.git_ops import log_commits

    commits = [c for c in log_commits(repo_dir, 600) if len(c.parents) == 1]
    commits.sort(key=lambda c: (c.timestamp, c.sha))
    info: dict[str, dict] = {}
    last: dict[str, int] = {}
    first_direct: int | None = None
    for commit in commits:
        if first_direct is None and classifier.classify(commit).is_direct_agent:
            first_direct = commit.timestamp
        prev = last.get(commit.author_email)
        last[commit.author_email] = commit.timestamp
        lines = commit.body.strip().splitlines()
        info[commit.sha] = {
            "msg": commit.body,
            "subject": lines[0] if lines else "",
            "ts": commit.timestamp,
            "gap": (commit.timestamp - prev) / 60 if prev else None,
        }
    return {"commits": info, "first_direct": first_direct}


def phase_for(committed_at: str, first_direct: int | None) -> str:
    if first_direct is None:
        return "no_direct_marker"
    ts = _parse_iso_z(committed_at)
    return "pre_marker" if ts < first_direct else "post_marker"


def attribution_columns(row: dict[str, str], index: int, seed: int,
                        info: dict, first_direct: int | None) -> dict[str, str]:
    commit = info.get(row["sha"], {})
    return {
        "annotation_id": f"attr-{index:03d}",
        "stratum": row["attribution_role"],
        "seed": str(seed),
        "repo_id": row["repo_id"],
        "full_name": row["full_name"],
        "sha": row["sha"],
        "committed_at": row["committed_at"],
        "phase": phase_for(row["committed_at"], first_direct),
        "attribution_role": row["attribution_role"],
        "attribution_kind": row["attribution_kind"],
        "evidence": row["evidence_json"],
        "commit_subject": commit.get("subject", ""),
        "commit_message": commit.get("msg", ""),
        "added_own_lines": row.get("added_own_lines", ""),
        "model_label": "",
        "model_score": "",
        "human_label": HUMAN_PLACEHOLDER,
        "comment": "",
    }


def _tree_stats(rows: list[dict[str, str]]) -> dict[str, dict[str, int]]:
    stats: dict[str, dict[str, int]] = defaultdict(lambda: {"files": 0, "bytes": 0, "loc": 0})
    for row in rows:
        cat = row["category"]
        stats[cat]["files"] += 1
        stats[cat]["bytes"] += int(row.get("bytes") or 0)
        stats[cat]["loc"] += int(row.get("loc") or 0)
    return stats


def select_owncode_files(rows: list[dict[str, str]], seed: int) -> list[dict[str, str]]:
    pool = sorted(rows, key=lambda row: (row["repo_id"], row["sha"], row["path"]))
    if len(pool) < OWNC0DE_FILES_SAMPLE:
        raise ValueError(f"not enough current-head file rows: {len(pool)}")
    return rng_for(seed, "owncode_files").sample(pool, OWNC0DE_FILES_SAMPLE)


def _format_top_paths(rows: list[dict[str, str]], cap: int = 24) -> str:
    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        groups[row["category"]].append(row)
    picked: list[dict[str, str]] = []
    for cat in ("vendor", "generated"):
        picked.extend(sorted(groups[cat], key=lambda r: (-int(r["bytes"] or 0), r["path"]))[:8])
    picked.extend(sorted(groups["own"], key=lambda r: (-int(r["loc"] or 0), r["path"]))[:8])
    seen: set[str] = set()
    lines = []
    for row in picked:
        if row["path"] in seen:
            continue
        seen.add(row["path"])
        lines.append(
            f"{row['path']} [{row['category']}:{row['reason']}; "
            f"bytes={row['bytes']}; loc={row['loc']}]"
        )
        if len(lines) >= cap:
            break
    return "\n".join(lines)


def select_disputed_trees(rows: list[dict[str, str]], manifest: dict[str, dict[str, str]],
                          seed: int) -> list[dict[str, str]]:
    by_repo: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        by_repo[row["repo_id"]].append(row)
    trees = []
    for repo_id, repo_rows in by_repo.items():
        stats = _tree_stats(repo_rows)
        own_rows = [r for r in repo_rows if r["category"] == "own"]
        top_dirs = Counter(
            (r["path"].split("/", 1)[0].lower() if "/" in r["path"] else "<root>")
            for r in own_rows
        )
        nonstandard = sum(v for k, v in top_dirs.items() if k not in STANDARD_LAYOUT_ROOTS)
        share = nonstandard / len(own_rows) if own_rows else 0.0
        sha = repo_rows[0]["sha"]
        trees.append({
            "repo_id": repo_id,
            "full_name": manifest.get(repo_id, {}).get("full_name", ""),
            "sha": sha,
            "rows": repo_rows,
            "stats": stats,
            "own_loc": stats["own"]["loc"],
            "own_bytes": stats["own"]["bytes"],
            "vendor_bytes": stats["vendor"]["bytes"],
            "generated_bytes": stats["generated"]["bytes"],
            "nonstandard_share": share,
        })

    def pick(candidates, reason):
        if len(candidates) < 1:
            return []
        picked = candidates[:TREE_VENDOR_GENERATED if reason == "largest_vendor_generated" else TREE_OWN_NONSTANDARD]
        out = []
        for tree in picked:
            stats = tree["stats"]
            out.append({
                "stratum": "disputed_tree",
                "seed": str(seed),
                "repo_id": tree["repo_id"],
                "full_name": tree["full_name"],
                "sha": tree["sha"],
                "selection_reason": reason,
                "own_files": str(stats["own"]["files"]),
                "own_bytes": str(stats["own"]["bytes"]),
                "own_loc": str(stats["own"]["loc"]),
                "vendor_files": str(stats["vendor"]["files"]),
                "vendor_bytes": str(stats["vendor"]["bytes"]),
                "generated_files": str(stats["generated"]["files"]),
                "generated_bytes": str(stats["generated"]["bytes"]),
                "other_files": str(sum(v["files"] for k, v in stats.items() if k not in {"own", "vendor", "generated"})),
                "other_bytes": str(sum(v["bytes"] for k, v in stats.items() if k not in {"own", "vendor", "generated"})),
                "nonstandard_own_share": f"{tree['nonstandard_share']:.3f}",
                "top_paths": _format_top_paths(tree["rows"]),
                "model_label": "",
                "model_score": "",
                "human_label": HUMAN_PLACEHOLDER,
                "comment": "",
            })
        return out

    vendor_pool = sorted(trees, key=lambda t: (-(t["vendor_bytes"] + t["generated_bytes"]), t["repo_id"]))
    picked = pick(vendor_pool, "largest_vendor_generated")
    used = {t["repo_id"] for t in picked}
    own_pool = sorted(
        (t for t in trees if t["nonstandard_share"] >= NONSTANDARD_MIN_SHARE and t["repo_id"] not in used),
        key=lambda t: (-t["own_loc"], t["repo_id"]),
    )
    picked.extend(pick(own_pool, "largest_own_nonstandard_layout"))
    if len(picked) != OWNC0DE_TREES:
        raise ValueError(f"expected {OWNC0DE_TREES} disputed trees, got {len(picked)}")
    for i, row in enumerate(picked, 1):
        row["annotation_id"] = f"ownt-{i:03d}"
    return picked


def build(args) -> None:
    seed = args.seed
    out_dir = Path(args.out)
    cache = Path(args.cache)
    exports = Path(args.exports)
    manifest = load_manifest(Path(args.manifest))
    heads = load_heads(exports / "repos.csv")
    config_path = Path(args.config)
    classifier = _classifier(config_path)

    samples = read_csv(exports / "commit_samples.csv")
    picked_attr = select_attribution(samples, seed)
    log_cache: dict[str, dict] = {}

    def logs_for(repo_id: str) -> dict:
        if repo_id not in log_cache:
            log_cache[repo_id] = repo_log_info(cache / repo_id, classifier)
        return log_cache[repo_id]

    attr_rows: list[dict[str, str]] = []
    seen_commits: set[tuple[str, str]] = set()
    for index, row in enumerate(
        sorted(picked_attr, key=lambda r: (ROLES.index(r["attribution_role"]), r["repo_id"], r["committed_at"], r["sha"])),
        1,
    ):
        ensure_commit(cache, row["repo_id"], row["sha"], seen_commits)
        logs = logs_for(row["repo_id"])
        attr_rows.append(attribution_columns(row, index, seed, logs["commits"], logs["first_direct"]))

    file_rows_all = read_csv(exports / "file_classifications.csv")
    current_files = [
        row for row in file_rows_all
        if row["repo_id"] in manifest and row.get("sha") == heads.get(row["repo_id"])
    ]
    current_keys = {(r["repo_id"], r["sha"], r["path"]) for r in current_files}
    stale_files = [
        row for row in file_rows_all
        if (row["repo_id"], row["sha"], row["path"]) not in current_keys
    ]
    stale_repos = sorted({row["repo_id"] for row in stale_files})
    picked_files = select_owncode_files(current_files, seed)
    file_rows: list[dict[str, str]] = []
    for index, row in enumerate(
        sorted(picked_files, key=lambda r: (r["repo_id"], r["path"])), 1,
    ):
        ensure_commit(cache, row["repo_id"], row["sha"], seen_commits)
        file_rows.append({
            "annotation_id": f"ownf-{index:03d}",
            "stratum": "random_file",
            "seed": str(seed),
            "repo_id": row["repo_id"],
            "full_name": manifest[row["repo_id"]]["full_name"],
            "sha": row["sha"],
            "path": row["path"],
            "category": row["category"],
            "reason": row["reason"],
            "bytes": row["bytes"],
            "loc": row["loc"],
            "model_label": "",
            "model_score": "",
            "human_label": HUMAN_PLACEHOLDER,
            "comment": "",
        })

    tree_rows = select_disputed_trees(current_files, manifest, seed)
    for row in tree_rows:
        ensure_commit(cache, row["repo_id"], row["sha"], seen_commits)

    out_dir.mkdir(parents=True, exist_ok=True)
    for name, columns, rows in (
        ("attribution.csv", ATTR_COLUMNS, attr_rows),
        ("owncode_files.csv", FILE_COLUMNS, file_rows),
        ("owncode_trees.csv", TREE_COLUMNS, tree_rows),
    ):
        path = out_dir / name
        guard_existing_annotations(path, args.force)
        write_sheet(path, columns, rows)
    new_occ_path = out_dir / "new_occurrences.csv"
    if not new_occ_path.exists():
        write_sheet(new_occ_path, NEW_OCC_COLUMNS, [])
        new_occ_note = "template 0 rows (fill with new-occurrences)"
    else:
        new_occ_note = f"kept {len(read_csv(new_occ_path))} rows"

    print(f"seed {seed}; sheets in {out_dir}")
    print(f"attribution {len(attr_rows)} rows ({', '.join(f'{r}: {sum(x['stratum'] == r for x in attr_rows)}' for r in ROLES)})")
    print(f"owncode_files {len(file_rows)} rows")
    print(f"owncode_trees {len(tree_rows)} rows: "
          f"{sum(r['selection_reason'] == 'largest_vendor_generated' for r in tree_rows)} largest vendor+generated, "
          f"{sum(r['selection_reason'] == 'largest_own_nonstandard_layout' for r in tree_rows)} largest own non-standard")
    print(f"new_occurrences {new_occ_note}")
    print(f"file_classifications: {len(current_files)} current-head rows; "
          f"{len(stale_files)} stale rows from {len(stale_repos)} repos excluded "
          f"({', '.join(manifest.get(rid, {}).get('full_name', rid) for rid in stale_repos)})")


def _probe_state(row: dict[str, str], cache: Path, manifest: dict[str, dict[str, str]],
                 logs: dict) -> str:
    repo_id = row["repo_id"]
    sha = row["sha"]
    lang = manifest.get(repo_id, {}).get("lang_group", "")
    info = logs["commits"].get(sha, {})
    msg = info.get("msg", row.get("commit_message", ""))
    state = None
    if lang in PROBE.EXTS:
        state = PROBE.make_state({
            "repo_dir": str(cache / repo_id),
            "repo_id": repo_id,
            "sha": sha,
            "lang": lang,
            "msg": msg,
            "gap": info.get("gap"),
        }, 12000)
    if state:
        return state
    clean = PROBE.clean_message(msg)
    return (
        f"Commit message:\n{clean}\n\n"
        "Own-code diff is not available in the cached clone.\n"
    )[:12000]


def _file_state(row: dict[str, str], cache: Path) -> str:
    from archmimicry import git_ops

    content = None
    try:
        data = git_ops.run_git(
            ["show", f"{row['sha']}:{row['path']}"], cache / row["repo_id"], 60, lazy_fetch=False,
        )
        content = data.decode("utf-8", errors="replace")
    except git_ops.GitError:
        content = None
    excerpt = content[:3000] if content is not None else "(content not materialized in the cached clone)"
    return (
        f"File path: {row['path']}\n"
        f"Size: {row['bytes']} bytes; non-empty lines: {row['loc']}\n"
        f"First lines of content:\n{excerpt}\n"
    )


def _tree_state(row: dict[str, str]) -> str:
    return (
        f"Repository: {row['full_name']}\n"
        f"Commit tree: {row['sha']}\n"
        "Category totals (files, bytes, loc):\n"
        f"- own: {row['own_files']} files, {row['own_bytes']} bytes, {row['own_loc']} loc\n"
        f"- vendor: {row['vendor_files']} files, {row['vendor_bytes']} bytes\n"
        f"- generated: {row['generated_files']} files, {row['generated_bytes']} bytes\n"
        f"- other (test/docs/config/example): {row['other_files']} files, {row['other_bytes']} bytes\n"
        f"Non-standard own files share: {row['nonstandard_own_share']}\n"
        f"Top paths:\n{row['top_paths'][:8000]}\n"
    )


def _new_occ_state(row: dict[str, str], cache: Path) -> str:
    from archmimicry import git_ops

    repo_dir = cache / row["repo_id"]
    evidence = row["evidence"]
    parts = {}
    for item in evidence.split("; "):
        if "=" in item:
            key, value = item.split("=", 1)
            parts[key] = value
    parent = parts["parent_sha"]
    block = parts["block"] if "block" in parts else None
    lines = [
        f"Sheet: {row['sheet']}",
        f"Repository: {row['full_name']}",
        f"Commit: {row['sha']}",
        f"Parent: {parent}",
        f"File: {row['path']}",
        f"Kind: {row['kind']}",
        f"Counts: old_count={row['old_count']}, new_count={row['new_count']}",
    ]
    if row["fingerprint"]:
        lines.append(f"Fingerprint: {row['fingerprint']}")
    lines.append(f"Evidence: {evidence}")
    try:
        diff = git_ops.run_git_text(
            ["show", "--no-renames", "--format=", "--unified=4", row["sha"], "--", row["path"]],
            repo_dir, 60, lazy_fetch=False,
        )
    except git_ops.GitError:
        diff = "(file diff not available in the cached clone)"
    lines.append("Commit diff of this file (author and message omitted):")
    lines.append(diff[:6000] + ("\n[... diff truncated ...]" if len(diff) > 6000 else ""))
    if parent:
        snippet = _parent_snippet(repo_dir, parent, row["path"], block, git_ops)
        lines.append("Parent file context (same path):")
        lines.append(snippet)
    return "\n".join(lines) + "\n"


def _parent_snippet(repo_dir: Path, parent: str, path: str, block: str | None, git_ops) -> str:
    try:
        text = git_ops.run_git_text(["show", f"{parent}:{path}"], repo_dir, 60, lazy_fetch=False)
    except git_ops.GitError:
        return "(file not present in the parent revision)"
    source_lines = text.splitlines()
    if block and "-" in block:
        start_text, end_text = block.split("-", 1)
        start, end = int(start_text), int(end_text)
        low = max(1, start - 12)
        high = min(len(source_lines), end + 12)
        selected = source_lines[low - 1:high]
        prefix = f"Lines {low}-{high}:\n"
    else:
        selected = source_lines[:100]
        prefix = "First 100 lines:\n"
    snippet = "\n".join(f"{index}: {line}" for index, line in enumerate(selected, low if block and "-" in block else 1))
    return prefix + snippet[:3000] + ("\n[... parent snippet truncated ...]" if len(snippet) > 3000 else "")


def _jev_call(model: str, state: str, questions: dict, key: str) -> dict:
    endpoint = PROBE.MODELS[model][0]
    body = json.dumps({"model": model, "state": state, "questions": questions}).encode()
    for attempt in range(3):
        req = urllib.request.Request(endpoint, data=body, method="POST", headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json",
            "User-Agent": "opencode-ai/1.0", "Accept": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:200].decode(errors="replace")
            if exc.code == 429:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                try:
                    wait = int(retry_after or 5)
                except ValueError:
                    wait = 5
                if wait > 60:
                    return {"_error": f"429 retry-after {wait}: {detail}"}
                time.sleep(wait)
                continue
            if exc.code >= 500:
                time.sleep(2 ** attempt)
                continue
            return {"_error": f"http {exc.code}: {detail}"}
        except Exception as exc:
            time.sleep(2 ** attempt)
            last = f"{type(exc).__name__}: {exc}"
    return {"_error": last if 'last' in locals() else "retries exhausted"}


def _jev_key(model: str) -> str:
    env_name = PROBE.MODELS[model][1]
    for line in JEV_KEY_FILE.read_text().splitlines():
        if line.startswith(env_name + "="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit(f"{env_name} missing in {JEV_KEY_FILE}")


def _cache_key(task: str, model: str, repo_id: str, sha: str, path: str) -> str:
    return "|".join((MODEL_PROMPT_VERSION, task, model, repo_id, sha, path))


def _sheet_cache_key(task: str, model: str, row: dict[str, str]) -> str:
    if task == "new_occurrence":
        return "|".join((
            MODEL_PROMPT_VERSION, task, model, row["repo_id"], row["sha"], row["path"],
            row["kind"], row["fingerprint"], row["annotation_id"],
        ))
    return _cache_key(task, model, row["repo_id"], row["sha"], row.get("path", ""))


def _load_response_cache(path: Path) -> dict[str, dict]:
    cache: dict[str, dict] = {}
    if not path.exists():
        return cache
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        if rec.get("ok") and "key" in rec:
            cache[rec["key"]] = rec
    return cache


def _label_row(task: str, row: dict[str, str], cache: Path,
               manifest: dict[str, dict[str, str]], logs: dict, model: str) -> str:
    if task == "attribution":
        return _probe_state(row, cache, manifest, logs)
    if task == "owncode_file":
        return _file_state(row, cache)
    return _tree_state(row)


def label(args) -> None:
    out_dir = Path(args.dir)
    cache_dir = Path(args.cache)
    manifest = load_manifest(Path(args.manifest))
    model = args.model
    if model not in PROBE.MODELS:
        raise SystemExit(f"unknown model {model!r}; expected one of {sorted(PROBE.MODELS)}")
    responses_path = Path(args.responses)
    responses_path.parent.mkdir(parents=True, exist_ok=True)
    response_cache = _load_response_cache(responses_path)
    classifier = _classifier(Path(args.config))
    log_cache: dict[str, dict] = {}

    def logs_for(repo_id: str) -> dict:
        if repo_id not in log_cache:
            log_cache[repo_id] = repo_log_info(cache_dir / repo_id, classifier)
        return log_cache[repo_id]

    sheets = [
        ("attribution.csv", ATTR_COLUMNS, "attribution", lambda r: _probe_state(r, cache_dir, manifest, logs_for(r["repo_id"]))),
        ("owncode_files.csv", FILE_COLUMNS, "owncode_file", lambda r: _file_state(r, cache_dir)),
        ("owncode_trees.csv", TREE_COLUMNS, "disputed_tree", lambda r: _tree_state(r)),
        ("new_occurrences.csv", NEW_OCC_COLUMNS, "new_occurrence", lambda r: _new_occ_state(r, cache_dir)),
    ]
    key = _jev_key(model)
    jobs: list[tuple[str, list[str], str, str, str, dict[str, str], dict]] = []
    sheet_rows: dict[str, list[dict[str, str]]] = {}
    for name, columns, task, state_fn in sheets:
        path = out_dir / name
        if not path.exists():
            continue
        rows = read_csv(path)
        sheet_rows[name] = rows
        for row in rows:
            if not args.relabel and (row.get("model_label") or "").strip() not in ("", "unavailable"):
                continue
            repo_id, sha, rel_path = row["repo_id"], row["sha"], row.get("path", "")
            ckey = _sheet_cache_key(task, model, row)
            state = state_fn(row)
            jobs.append((name, columns, task, repo_id, sha, row, {"key": ckey, "state": state}))

    pending = []
    for job in jobs:
        name, columns, task, repo_id, sha, row, meta = job
        rec = response_cache.get(meta["key"])
        if rec is not None:
            _apply_answer(row, task, rec)
            continue
        pending.append(job)
    print(f"label: cache hits {len(jobs) - len(pending)}, calls {len(pending)} on {model}")

    with responses_path.open("a", encoding="utf-8") as fh:
        for i, (name, columns, task, repo_id, sha, row, meta) in enumerate(pending, 1):
            questions = {
                "attribution": PROBE.QUESTION,
                "owncode_file": FILE_QUESTION,
                "disputed_tree": TREE_QUESTION,
                "new_occurrence": NEW_OCCURRENCE_QUESTION,
            }[task]
            answer = _jev_call(model, meta["state"], questions, key)
            if "_error" in answer:
                row["model_label"] = "unavailable"
                row["model_score"] = ""
                rec = {"key": meta["key"], "task": task, "model": model, "ok": False,
                       "error": answer["_error"]}
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fh.flush()
                print(f"  error {i}/{len(pending)} {task} {sha[:10]}: {answer['_error']}", flush=True)
                if "429" in answer["_error"]:
                    break
                continue
            rec = _answer_record(meta["key"], task, model, answer)
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
            response_cache[meta["key"]] = rec
            _apply_answer(row, task, rec)
            if i % 25 == 0:
                print(f"  {i}/{len(pending)}", flush=True)
    for name, columns, task, _state_fn in sheets:
        if name in sheet_rows:
            write_sheet(out_dir / name, columns, sheet_rows[name])


def _answer_record(key: str, task: str, model: str, answer: dict) -> dict:
    rec = {"key": key, "task": task, "model": model, "ok": True}
    answers = answer.get("answers") or {}
    if task == "attribution":
        p = ((answers.get("agent") or {}).get("noul"))
        if isinstance(p, bool) or not isinstance(p, (int, float)):
            return {"key": key, "task": task, "model": model, "ok": False,
                    "error": f"missing noul: {str(answers)[:160]}"}
        rec["p_agent"] = float(p)
    else:
        qname = {
            "owncode_file": "category", "disputed_tree": "verdict",
            "new_occurrence": "novelty",
        }[task]
        q = answers.get(qname) or {}
        choice = q.get("choice")
        probs = q.get("probabilities") or {}
        if not isinstance(choice, str):
            return {"key": key, "task": task, "model": model, "ok": False,
                    "error": f"missing choice: {str(answers)[:160]}"}
        rec["choice"] = choice
        rec["probabilities"] = probs
    rec["usage"] = answer.get("usage")
    return rec


def _apply_answer(row: dict[str, str], task: str, rec: dict) -> None:
    if not rec.get("ok"):
        return
    if task == "attribution":
        p = float(rec["p_agent"])
        row["model_label"] = "agent" if p >= 0.5 else "human"
        row["model_score"] = f"{p:.4f}"
    else:
        choice = rec["choice"]
        probs = rec.get("probabilities") or {}
        score = probs.get(choice)
        row["model_label"] = choice
        row["model_score"] = f"{float(score):.4f}" if isinstance(score, (int, float)) else ""


def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n <= 0:
        return None
    p = successes / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def _count_human(rows: list[dict[str, str]]) -> int:
    return sum(1 for row in rows if (row.get("human_label") or "").strip())


def _check_labels(rows: list[dict[str, str]], allowed: set[str], name: str) -> None:
    for row in rows:
        value = (row.get("human_label") or "").strip()
        if value and value not in allowed:
            raise ValueError(f"{name}: unknown human_label {value!r} in {row.get('annotation_id')}")


def _fmt_share(successes: int, n: int) -> str:
    if n <= 0:
        return "n=0"
    ci = wilson(successes, n)
    return f"{successes}/{n} = {successes / n:.3f} CI95 [{ci[0]:.3f}, {ci[1]:.3f}]"


def metrics(args) -> None:
    directory = Path(args.dir)
    total_human = 0
    if (directory / "attribution.csv").exists():
        rows = read_csv(directory / "attribution.csv")
        allowed = {"agent", "human", "unclear"}
        _check_labels(rows, allowed, "attribution.csv")
        labeled = _count_human(rows)
        total_human += labeled
        print(f"attribution: rows {len(rows)}, human labeled {labeled}")
        groups = [(role, [r for r in rows if r["stratum"] == role]) for role in ROLES]
        post = [r for r in rows if r["stratum"] == "human_proxy" and r.get("phase") == "post_marker"]
        pre = [r for r in rows if r["stratum"] == "human_proxy" and r.get("phase") == "pre_marker"]
        groups += [("human_proxy:post_marker", post), ("human_proxy:pre_marker", pre)]
        print("  group | labeled | decisive(agent+human) | agents | share with CI | unclear")
        for name, group_rows in groups:
            labels = [r["human_label"].strip() for r in group_rows if r["human_label"].strip()]
            decisions = [v for v in labels if v in ("agent", "human")]
            agents = decisions.count("agent")
            unclear = labels.count("unclear")
            print(f"  {name} | {len(labels)} | {len(decisions)} | {agents} | "
                  f"{_fmt_share(agents, len(decisions))} | {unclear}")
    if (directory / "owncode_files.csv").exists():
        rows = read_csv(directory / "owncode_files.csv")
        allowed = {"own", "test", "docs", "config", "vendor", "generated", "binary", "example", "data", "unclear"}
        _check_labels(rows, allowed, "owncode_files.csv")
        labeled = _count_human(rows)
        total_human += labeled
        print(f"owncode_files: rows {len(rows)}, human labeled {labeled}")
        decisions = [r for r in rows if r["human_label"].strip() not in ("", "unclear")]
        correct = sum(r["human_label"].strip() == r["category"] for r in decisions)
        print(f"  system classification correct: {_fmt_share(correct, len(decisions))}")
    if (directory / "owncode_trees.csv").exists():
        rows = read_csv(directory / "owncode_trees.csv")
        _check_labels(rows, {"ok", "wrong", "unclear"}, "owncode_trees.csv")
        labeled = _count_human(rows)
        total_human += labeled
        print(f"owncode_trees: rows {len(rows)}, human labeled {labeled}")
        decisions = [r for r in rows if r["human_label"].strip() not in ("", "unclear")]
        ok = sum(r["human_label"].strip() == "ok" for r in decisions)
        print(f"  tree classification ok: {_fmt_share(ok, len(decisions))}")
    if (directory / "new_occurrences.csv").exists():
        rows = read_csv(directory / "new_occurrences.csv")
        _check_labels(rows, {"new", "moved", "edited_old", "unclear"}, "new_occurrences.csv")
        labeled = _count_human(rows)
        total_human += labeled
        print(f"new_occurrences: rows {len(rows)}, human labeled {labeled}")
        if not rows:
            print("  waiting for #003 (counter_v2 report/export); no rows to score")
        else:
            for sheet in sorted({r.get("sheet", "") for r in rows}):
                group = [r for r in rows if r.get("sheet", "") == sheet]
                labels = [r["human_label"].strip() for r in group if r["human_label"].strip()]
                print(f"  {sheet}: rows {len(group)}, labeled {len(labels)}, "
                      "new/moved/edited_old/unclear = "
                      f"{labels.count('new')}/{labels.count('moved')}/{labels.count('edited_old')}/{labels.count('unclear')}")
    print(f"human labeled total: {total_human}")


def _read_part(path: Path) -> list[dict[str, str]]:
    return read_csv(path)


def _occ_row(base: dict[str, str], sheet: str, index: int, seed: int,
             source_report: str) -> dict[str, str]:
    return {
        "annotation_id": f"occ-{index:03d}",
        "sheet": sheet,
        "stratum": base.get("kind", ""),
        "seed": str(seed),
        "repo_id": base.get("repo_id", ""),
        "full_name": base.get("full_name", ""),
        "sha": base.get("sha", ""),
        "path": base.get("path", ""),
        "kind": base.get("kind", ""),
        "old_count": base.get("old_count", ""),
        "new_count": base.get("new_count", ""),
        "fingerprint": base.get("fingerprint", ""),
        "evidence": base.get("evidence", ""),
        "source_report": base.get("source_report", "").strip() or source_report,
        "model_label": "",
        "model_score": "",
        "human_label": HUMAN_PLACEHOLDER,
        "comment": "",
    }


def new_occurrences(args) -> None:
    out = Path(args.out)
    guard_existing_annotations(out, args.force)
    discrepancies = _read_part(Path(args.discrepancies_csv))
    occurrences = _read_part(Path(args.occurrences_csv))
    if len(discrepancies) != NEW_OCCURRENCES_DISCREPANCIES:
        raise SystemExit(
            f"expected {NEW_OCCURRENCES_DISCREPANCIES} discrepancy rows from #003, got {len(discrepancies)}"
        )
    if len(occurrences) < NEW_OCCURRENCES_SAMPLE:
        raise SystemExit(
            f"expected at least {NEW_OCCURRENCES_SAMPLE} new occurrences from #003, got {len(occurrences)}"
        )
    required = {"repo_id", "full_name", "sha", "path", "kind"}
    for name, rows in (("discrepancies", discrepancies), ("occurrences", occurrences)):
        missing = required - set(rows[0].keys())
        if missing:
            raise SystemExit(f"{name}: missing columns {sorted(missing)}")
    ordered = sorted(occurrences, key=lambda r: (
        r.get("repo_id", ""), r.get("sha", ""), r.get("path", ""), r.get("kind", ""),
        r.get("fingerprint", ""), json.dumps(r, sort_keys=True),
    ))
    picked = rng_for(args.seed, "new_occurrences").sample(ordered, NEW_OCCURRENCES_SAMPLE)
    rows = [_occ_row(r, "discrepancy", i, args.seed, args.discrepancies_csv)
            for i, r in enumerate(discrepancies, 1)]
    rows += [_occ_row(r, "new_occurrence", i, args.seed, args.occurrences_csv)
             for i, r in enumerate(picked, len(discrepancies) + 1)]
    write_sheet(out, NEW_OCC_COLUMNS, rows)
    print(f"wrote {len(rows)} rows to {out} (seed {args.seed})")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--seed", type=int, default=DEFAULT_SEED)
    b.add_argument("--out", default=str(DEFAULT_OUT))
    b.add_argument("--cache", default=str(DEFAULT_CACHE))
    b.add_argument("--exports", default=str(DEFAULT_EXPORTS))
    b.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    b.add_argument("--config", default=str(DEFAULT_CONFIG))
    b.add_argument("--force", action="store_true")
    b.set_defaults(func=build)

    l = sub.add_parser("label")
    l.add_argument("--dir", default=str(DEFAULT_OUT))
    l.add_argument("--cache", default=str(DEFAULT_CACHE))
    l.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    l.add_argument("--config", default=str(DEFAULT_CONFIG))
    l.add_argument("--model", default=DEFAULT_MODEL)
    l.add_argument("--responses", default="tmp/manual_audit/responses.jsonl")
    l.add_argument("--relabel", action="store_true")
    l.set_defaults(func=label)

    m = sub.add_parser("metrics")
    m.add_argument("--dir", default=str(DEFAULT_OUT))
    m.set_defaults(func=metrics)

    n = sub.add_parser("new-occurrences")
    n.add_argument("--discrepancies-csv", required=True)
    n.add_argument("--occurrences-csv", required=True)
    n.add_argument("--seed", type=int, default=DEFAULT_SEED)
    n.add_argument("--out", default=str(DEFAULT_OUT / "new_occurrences.csv"))
    n.add_argument("--force", action="store_true")
    n.set_defaults(func=new_occurrences)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
