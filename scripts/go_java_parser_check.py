#!/usr/bin/env python3
"""Check tree-sitter Go/Java parsing and own-code classification on #021 repos.

Reads every accepted repository at its catalog head through git (read-only,
lazy fetch disabled), classifies code files with the active config, parses own
files with #020 tree-sitter extractors, and compares own-file counts, LOC,
parse/syntax errors and signal occurrences with the cached #021 screen_bundle.

Usage:
  PYTHONPATH=src python scripts/go_java_parser_check.py \
      --db tmp/wave4_021/catalog.sqlite --cache tmp/wave4_021/cache/repos \
      --repos tmp/wave4_021/exports/accepted_candidates.csv \
      --config configs/go_java.yaml \
      --out-json data/mimicry/go_java_2026-12-20_parser_check.json \
      --out-csv data/mimicry/go_java_2026-12-20_parser_check.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import multiprocessing
import posixpath
import sqlite3
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from archmimicry import git_ops  # noqa: E402
from archmimicry.config import Config, load_config  # noqa: E402
from archmimicry.owncode import (  # noqa: E402
    LANG_EXTENSIONS, OWN, Category, classify_file,
)
from archmimicry.parsing import parse_file  # noqa: E402
from archmimicry.signals import analyze_parsed_files  # noqa: E402

CSV_COLUMNS = [
    "repo_id", "full_name", "lang_group", "head_sha",
    "own_files", "own_loc", "parse_errors", "syntactic_errors",
    "swallowed_occurrences", "deep_if_occurrences", "dep_cycle_cycles",
    "unresolved_imports", "external_imports",
    "bundle_match", "mismatch_fields", "missing_blobs", "error",
]
_GLOBALS: dict[str, Any] = {}


def _init_worker(config_path: str, timeout: int) -> None:
    _GLOBALS["cfg"] = load_config(Path(config_path))
    _GLOBALS["timeout"] = timeout


def _bundle_for(db_path: Path, repo_id: int) -> dict[str, Any] | None:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT value_json FROM measurements WHERE repo_id = ? AND key = 'screen_bundle'",
            (repo_id,),
        ).fetchone()
        if row is None:
            return None
        return json.loads(row["value_json"])
    finally:
        conn.close()


def _nonempty_lines(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.strip())


def check_repo(task: dict[str, Any]) -> dict[str, Any]:
    cfg: Config = _GLOBALS["cfg"]
    timeout: int = _GLOBALS["timeout"]
    repo_id = int(task["id"])
    full_name = task["full_name"]
    lang_group = task["lang_group"]
    head_sha = task["head_sha"]
    repo_dir = Path(task["cache"]) / str(repo_id)
    base: dict[str, Any] = {
        "repo_id": repo_id, "full_name": full_name, "lang_group": lang_group,
        "head_sha": head_sha, "own_files": 0, "own_loc": 0,
        "parse_errors": 0, "syntactic_errors": 0,
        "swallowed_occurrences": 0, "deep_if_occurrences": 0,
        "dep_cycle_cycles": 0, "unresolved_imports": 0,
        "external_imports": 0, "missing_blobs": 0, "error": None,
    }
    if not repo_dir.exists():
        base["error"] = f"clone cache missing: {repo_dir}"
        return base
    try:
        tree = git_ops.list_tree_blobs(repo_dir, head_sha, timeout)
        exts = set(LANG_EXTENSIONS[lang_group])
        candidates = [
            (path, blob) for path, blob in tree
            if posixpath.splitext(path)[1].lower() in exts
        ]
        contents = git_ops.show_blobs(
            repo_dir, [blob for _, blob in candidates], timeout, lazy_fetch=False,
        )
        own_paths: set[str] = set()
        parsed = {}
        for path, blob in candidates:
            raw = contents.get(blob)
            if raw is None:
                base["missing_blobs"] += 1
                content = None
            else:
                content = raw.decode("utf-8", errors="replace")
            cls = classify_file(cfg, full_name, path, content=content)
            if cls.category != OWN:
                continue
            own_paths.add(path)
            base["own_files"] += 1
            base["own_loc"] += _nonempty_lines(content) if content is not None else 0
            if content is not None:
                parsed[path] = parse_file(path, content)
        signals = analyze_parsed_files(parsed, own_paths)
        base.update({
            "parse_errors": signals.parse_errors,
            "syntactic_errors": signals.syntactic_errors,
            "swallowed_occurrences": len(signals.swallowed),
            "deep_if_occurrences": len(signals.deep_if),
            "dep_cycle_cycles": len(signals.cycles),
            "unresolved_imports": signals.unresolved_imports,
            "external_imports": signals.external_imports,
        })
        return base
    except Exception as exc:  # explicit per-repo error; run continues
        base["error"] = f"{type(exc).__name__}: {exc}"
        return base


def _compare(result: dict[str, Any], bundle: dict[str, Any] | None) -> tuple[bool, list[str], dict[str, Any]]:
    if bundle is None:
        return False, ["screen_bundle_missing"], {}
    expected = {
        "own_files": bundle["own_files"],
        "own_loc": bundle["own_loc"],
        "parse_errors": bundle["parse_errors"],
        "syntactic_errors": bundle["syntactic_errors"],
        "swallowed_occurrences": bundle["signals"]["swallowed_error"]["occurrences"],
        "deep_if_occurrences": bundle["signals"]["deep_if"]["occurrences"],
        "dep_cycle_cycles": bundle["signals"]["dep_cycle"]["cycles"],
        "unresolved_imports": bundle["unresolved_imports"],
        "external_imports": bundle["external_imports"],
    }
    mismatches = {
        field: {"check": result[field], "bundle": value}
        for field, value in expected.items() if result[field] != value
    }
    if bundle.get("head_sha") != result["head_sha"]:
        mismatches["head_sha"] = {
            "check": result["head_sha"], "bundle": bundle.get("head_sha"),
        }
    return not mismatches, sorted(mismatches), mismatches


def run(args: argparse.Namespace) -> dict[str, Any]:
    db_path = Path(args.db)
    repos = [
        row for row in csv.DictReader(Path(args.repos).open(encoding="utf-8", newline=""))
        if row["status"] == "accepted"
    ]
    tasks = []
    for row in repos:
        tasks.append({
            "id": row["id"], "full_name": row["full_name"],
            "lang_group": row["lang_group"], "head_sha": row["head_sha"],
            "cache": args.cache,
        })
    workers = max(1, args.workers)
    if workers == 1:
        _init_worker(args.config, args.timeout)
        results = [check_repo(task) for task in tasks]
    else:
        context = multiprocessing.get_context("fork")
        with ProcessPoolExecutor(
            max_workers=workers, mp_context=context,
            initializer=_init_worker, initargs=(args.config, args.timeout),
        ) as pool:
            futures = [pool.submit(check_repo, task) for task in tasks]
            results = [future.result() for future in as_completed(futures)]
    results.sort(key=lambda item: int(item["repo_id"]))
    detail: list[dict[str, Any]] = []
    all_mismatches: list[dict[str, Any]] = []
    for result in results:
        bundle = _bundle_for(db_path, int(result["repo_id"]))
        match, fields, mismatch_detail = _compare(result, bundle)
        result["bundle_match"] = match
        result["mismatch_fields"] = fields
        if mismatch_detail:
            all_mismatches.append({
                "repo_id": result["repo_id"], "full_name": result["full_name"],
                "lang_group": result["lang_group"], "fields": mismatch_detail,
            })
        detail.append(result)
    by_lang: dict[str, Any] = {}
    for lang in ("go", "java"):
        subset = [item for item in detail if item["lang_group"] == lang]
        by_lang[lang] = {
            "repos": len(subset),
            "own_files": sum(item["own_files"] for item in subset),
            "own_loc": sum(item["own_loc"] for item in subset),
            "parse_errors": sum(item["parse_errors"] for item in subset),
            "syntactic_errors": sum(item["syntactic_errors"] for item in subset),
            "swallowed_occurrences": sum(item["swallowed_occurrences"] for item in subset),
            "deep_if_occurrences": sum(item["deep_if_occurrences"] for item in subset),
            "dep_cycle_cycles": sum(item["dep_cycle_cycles"] for item in subset),
            "unresolved_imports": sum(item["unresolved_imports"] for item in subset),
            "external_imports": sum(item["external_imports"] for item in subset),
            "missing_blobs": sum(item["missing_blobs"] for item in subset),
            "bundle_match_repos": sum(1 for item in subset if item["bundle_match"]),
        }
    summary = {
        "accepted_repos": len(repos),
        "repos_checked": len(detail),
        "repos_bundle_match": sum(1 for item in detail if item["bundle_match"]),
        "repos_with_errors": [item["repo_id"] for item in detail if item["error"]],
        "missing_blobs": sum(item["missing_blobs"] for item in detail),
        "by_lang": by_lang,
        "mismatches": all_mismatches,
    }
    out_json = Path(args.out_json)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "inputs": {
            "db": str(db_path),
            "cache": str(Path(args.cache)),
            "repos": str(Path(args.repos)),
            "config": str(Path(args.config)),
            "accepted_repos_sha256": _sha256(Path(args.repos)),
        },
        "summary": summary,
        "repos": detail,
    }
    out_json.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if args.out_csv:
        out_csv = Path(args.out_csv)
        out_csv.parent.mkdir(parents=True, exist_ok=True)
        with out_csv.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            for item in detail:
                row = {column: item.get(column) for column in CSV_COLUMNS}
                row["mismatch_fields"] = ",".join(item.get("mismatch_fields") or [])
                writer.writerow(row)
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return summary


def _sha256(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--cache", required=True)
    parser.add_argument("--repos", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--out-csv", default=None)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=120)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    summary = run(args)
    return 0 if not summary["repos_with_errors"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
