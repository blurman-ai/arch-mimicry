#!/usr/bin/env python3
"""#059 every #054 smell rule over the #058 corpus, file by file.

Corpus: the 845 repositories of #058 -- 444 wave-1 clones, 121 #047 clones and
280 clones in ``tmp/058/clones`` (outside git).  For every repository the agent
commits are classified by the project rule (marked commits plus unmarked ones
after the first agent signature) and sampled exactly like #058 (8 commits
spread over the agent history), so the file set is the #058 corpus.

For every source file the agent added, the pass reads the adding commit and
the parent revision once, runs all 85 #054 detectors on the new file and on
every own-code source file of the parent, and records:

    own      smell -> [hits, first line, the source line]   (for the audit)
    places   smell -> number of places where it could appear (smell_places_059)
    ndir     files in the same directory in the parent
    nrole    files of the same role in other directories in the parent
    dir      smell -> how many directory neighbours have it
    role     smell -> how many role neighbours have it

The statistics pass turns this into a/b (majority of neighbours dirty) against
c/d (no neighbour dirty), the bootstrap interval over repositories, and the
difference adjusted for the number of places where the smell could appear.
#063 adds the clean pass: generated/build files and copies of parent files are
dropped before a file enters the corpus, and --base-corpus can pin the file set
to an earlier corpus.  No model is called.
"""
from __future__ import annotations

import argparse
import gzip
import json
import multiprocessing
from pathlib import Path, PurePosixPath

from arch_052_corpus import (
    CLONES_047, WAVE1_REPOS, _all_commits, _git, _selected, _source_path,
    _tree_entries, added_paths_with_excluded,
)
from archmimicry.attribution import AttributionClassifier, AttributionKind
from archmimicry.clean_corpus_063 import (
    exclusion_reason, meaningful_lines, most_similar, similarity_index,
)
from archmimicry.config import load_config
from archmimicry.smell_places_059 import opportunities
from archmimicry.smells_054 import detect

ROOT = Path(__file__).resolve().parents[1]
SOURCE_052 = ROOT / "data/experiments/052"
SOURCE_058 = ROOT / "data/experiments/058"
NEW_CLONES = Path(
    "/home/localadm/.bb-machines/blurman-bot73-default-string.getbb.app/plugins/"
    "environment-git-worktree/host-data/worktrees/thr_5c26mqya8x-1/arch-mimicry/"
    "tmp/058/clones"
)
OUT = ROOT / "data/experiments/059/corpus.jsonl.gz"
MAX_FILE_BYTES = 1_000_000
MAX_REPO_BYTES = 120_000_000
CACHE_LIMIT = 8_000
COMMITS_PER_REPO = 8

_GLOBALS: dict = {}


def _classes(commits, classifier) -> dict[str, str]:
    """Project rule: marked agent, unmarked after the first signature, human."""
    results = {commit.sha: classifier.classify(commit) for commit in commits}
    direct = [commit.timestamp for commit in commits
              if results[commit.sha].is_direct_agent]
    if not direct:
        direct = [commit.timestamp for commit in commits
                  if results[commit.sha].is_agent]
    first = min(direct) if direct else None
    out: dict[str, str] = {}
    for commit in commits:
        result = results[commit.sha]
        if result.is_agent:
            out[commit.sha] = "marked_agent"
        elif result.kind == AttributionKind.NON_AI_AUTOMATION:
            out[commit.sha] = "automation"
        elif first is not None and commit.timestamp >= first:
            out[commit.sha] = "unmarked_post"
        else:
            out[commit.sha] = "human_pre"
    return out


ROLE_SEGMENTS = {
    "test": {"tests", "test", "__tests__", "spec", "specs"},
    "config": {"config", "configs", "settings", "env", "configuration"},
    "model": {"models", "model", "entities", "entity", "schemas", "schema"},
    "route": {"routes", "route", "views", "view", "handlers", "handler",
              "controllers", "controller", "api", "endpoints", "endpoint",
              "resolvers", "resolver"},
    "service": {"services", "service", "usecases", "usecase", "domain"},
    "util": {"utils", "util", "helpers", "helper", "lib", "common"},
    "entry": {"entrypoints", "entrypoint", "cmd", "bin"},
}
ENTRY_STEMS = {"index", "main", "app", "server", "manage", "wsgi", "asgi",
               "__init__", "conftest", "setup"}


def role_of(path: str) -> str:
    parts = [part.lower() for part in PurePosixPath(path).parts[:-1]]
    stem = PurePosixPath(path).stem.lower()
    if any(part in ROLE_SEGMENTS["test"] for part in parts) \
            or stem.startswith("test_") or stem.endswith(("_test", ".test", ".spec")) \
            or stem in ("conftest",):
        return "test"
    for role in ("config", "model", "route", "service", "util", "entry"):
        if any(part in ROLE_SEGMENTS[role] for part in parts):
            return role
    if stem in ENTRY_STEMS:
        return "entry"
    suffix = PurePosixPath(path).suffix.lower()
    if suffix in (".tsx", ".jsx") or (stem[:1].isupper() and suffix in (".ts", ".js")):
        return "component"
    return "other"


def _lang(path: str) -> str:
    suffix = PurePosixPath(path).suffix.lower()
    return "python" if suffix == ".py" else "ts"


def read_revision(repo: Path, rev: str, cfg, full_name: str, cache: dict,
                  stats: dict) -> tuple[dict[str, dict[str, int]],
                                        dict[str, object]]:
    """Own-code source files at a revision: smell counts and meaningful lines."""
    entries = _tree_entries(repo, rev)
    oid_of = dict(entries)
    selected = _selected([path for path, _ in entries], cfg, full_name)
    stats["selected"] += len(selected)
    needed = [(path, oid_of[path]) for path in selected
              if (path, oid_of[path]) not in cache]
    if needed:
        request = "".join(f"{rev}:{p}\n" for p, _ in needed).encode()
        out = _git(repo, ["cat-file", "--batch"], input_data=request)
        pos = 0
        total = stats.get("bytes", 0)
        for path, _oid in needed:
            end = out.index(b"\n", pos)
            header = out[pos:end].decode("utf-8", "replace")
            pos = end + 1
            parts = header.split()
            if len(parts) < 3 or parts[-2] != "blob":
                stats["missing"] += 1
                cache[(path, _oid)] = None
                continue
            size = int(parts[-1])
            blob = out[pos:pos + size]
            pos += size + 1
            if size > MAX_FILE_BYTES or total + size > MAX_REPO_BYTES:
                stats["large"] += 1
                cache[(path, _oid)] = None
                continue
            if b"\x00" in blob[:4096]:
                stats["binary"] += 1
                cache[(path, _oid)] = None
                continue
            total += size
            stats["bytes"] = total
            text = blob.decode("utf-8", "replace")
            try:
                counted = detect(path, text).counts()
            except Exception:
                stats["errors"] += 1
                counted = None
            if len(cache) > CACHE_LIMIT:
                cache.clear()
            cache[(path, _oid)] = (counted, meaningful_lines(text))
    facts: dict[str, dict[str, int]] = {}
    lines_by_path: dict[str, object] = {}
    for path in selected:
        item = cache.get((path, oid_of[path]))
        if item is None:
            continue
        counts, lines = item
        if counts is not None:
            facts[path] = counts
        lines_by_path[path] = lines
    return facts, lines_by_path


def _added_smells(repo: Path, added: dict[str, dict], cfg, full_name: str,
                  stats: dict) -> tuple[dict[str, dict], list[dict]]:
    """Own smells/places for kept added files; reasons for excluded ones."""
    out: dict[str, dict] = {}
    excluded: list[dict] = []
    request = "".join(f"{info['commit']}:{path}\n"
                      for path, info in sorted(added.items())).encode()
    if not request:
        return out, excluded
    data = _git(repo, ["cat-file", "--batch"], input_data=request)
    pos = 0
    for path, info in sorted(added.items()):
        end = data.index(b"\n", pos)
        header = data[pos:end].decode("utf-8", "replace")
        pos = end + 1
        parts = header.split()
        if len(parts) < 3 or parts[-2] != "blob":
            stats["missing"] += 1
            continue
        size = int(parts[-1])
        blob = data[pos:pos + size]
        pos += size + 1
        if size > MAX_FILE_BYTES or b"\x00" in blob[:4096]:
            stats["large" if size > MAX_FILE_BYTES else "binary"] += 1
            continue
        text = blob.decode("utf-8", "replace")
        reason = exclusion_reason(cfg, full_name, path, text)
        if reason:
            stats["excluded"] += 1
            excluded.append({
                "path": path, "commit": info["commit"][:12],
                "author": info["author"], "reason": reason,
            })
            continue
        try:
            result = detect(path, text)
        except Exception:
            stats["errors"] += 1
            continue
        lines = text.splitlines()
        own: dict[str, list] = {}
        for smell, hits in result.hits.items():
            if not hits:
                continue
            first = hits[0]
            line = first.line
            snippet = ""
            if 1 <= line <= len(lines):
                snippet = lines[line - 1].strip()
            if not snippet:
                snippet = first.detail
            own[smell] = [len(hits), line, snippet[:160]]
        out[path] = {"own": own,
                     "places": opportunities(path, text),
                     "lines": meaningful_lines(text)}
        stats["read"] += 1
    return out, excluded


def _repo_record(repo: Path, full_name: str, source: str, key: str, cfg,
                 classifier, commits_per_repo: int,
                 base_paths: set[str] | None = None) -> dict:
    record: dict = {
        "source": source, "repo": key, "full_name": full_name,
        "history": 0, "agent_commits": 0, "sampled_agent_commits": 0,
        "agent_files": 0, "langs": {},
        "parent_read": {"groups": 0, "analyzed": 0, "errors": 0,
                        "selected": 0, "missing": 0, "large": 0,
                        "binary": 0, "bytes": 0},
        "added_read": {"read": 0, "missing": 0, "large": 0, "binary": 0,
                       "errors": 0, "excluded": 0},
        "files": [], "errors": [], "excluded": [],
    }
    commits = _all_commits(repo)
    record["history"] = len(commits)
    classes = _classes(commits, classifier)
    agent = [commit for commit in commits
             if classes.get(commit.sha) in ("marked_agent", "unmarked_post")]
    record["agent_commits"] = len(agent)
    # Same deterministic sample as #058: 8 commits spread over the history.
    if len(agent) > commits_per_repo:
        step = len(agent) / commits_per_repo
        agent = [agent[int(index * step)] for index in range(commits_per_repo)]
    record["sampled_agent_commits"] = len(agent)
    added: dict[str, dict] = {}
    seen_excluded: set[str] = set()
    for commit in sorted(agent, key=lambda item: item.timestamp):
        paths, git_excluded = added_paths_with_excluded(repo, commit.sha)
        for item in git_excluded:
            path = item["path"]
            if not _source_path(path) or path in added or path in seen_excluded:
                continue
            if base_paths is not None and path not in base_paths:
                continue
            seen_excluded.add(path)
            record["excluded"].append({
                "path": path, "commit": commit.sha[:12],
                "author": classes[commit.sha], "reason": item["reason"],
                "status": item["status"],
            })
        for path in paths:
            if not _source_path(path) or path in added:
                continue
            if base_paths is not None and path not in base_paths:
                continue
            added[path] = {"commit": commit.sha,
                           "parent": commit.parents[0] if commit.parents else "",
                           "author": classes[commit.sha]}
    if not added:
        return record
    cache: dict = {}
    own_by_path, excluded = _added_smells(repo, added, cfg, full_name,
                                          record["added_read"])
    record["excluded"].extend(excluded)
    groups: dict[str, list[str]] = {}
    for path, info in added.items():
        if info["parent"] and path in own_by_path:
            groups.setdefault(info["parent"], []).append(path)
    record["parent_read"]["groups"] = len(groups)
    for parent, paths in sorted(groups.items()):
        try:
            snapshot, parent_lines = read_revision(
                repo, parent, cfg, full_name, cache, record["parent_read"])
        except Exception as exc:
            record["parent_read"]["errors"] += 1
            record["errors"].append(f"{parent[:12]}: {type(exc).__name__}: {exc}")
            continue
        record["parent_read"]["analyzed"] += 1
        index = similarity_index(parent_lines)
        kept: list[str] = []
        for path in sorted(paths):
            match = most_similar(own_by_path[path]["lines"], index)
            if match is not None:
                parent_path, share = match
                record["excluded"].append({
                    "path": path, "commit": added[path]["commit"][:12],
                    "author": added[path]["author"],
                    "reason": f"similar:{parent_path}:{share:.2f}",
                })
                own_by_path.pop(path, None)
                record["added_read"]["excluded"] += 1
            else:
                kept.append(path)
        paths = kept
        if not paths:
            continue
        role_index: dict[str, list[str]] = {}
        for other in snapshot:
            role_index.setdefault(role_of(other), []).append(other)
        for path in sorted(paths):
            info = added[path]
            own = own_by_path[path]
            directory = str(PurePosixPath(path).parent)
            dir_neighbors = [other for other in snapshot
                             if str(PurePosixPath(other).parent) == directory
                             and other != path]
            role_neighbors = [other for other in role_index.get(role_of(path), [])
                              if other != path
                              and str(PurePosixPath(other).parent) != directory]
            dir_with: dict[str, int] = {}
            for other in dir_neighbors:
                for smell in snapshot.get(other, {}):
                    dir_with[smell] = dir_with.get(smell, 0) + 1
            role_with: dict[str, int] = {}
            for other in role_neighbors:
                for smell in snapshot.get(other, {}):
                    role_with[smell] = role_with.get(smell, 0) + 1
            record["agent_files"] += 1
            record["langs"][_lang(path)] = record["langs"].get(_lang(path), 0) + 1
            record["files"].append({
                "path": path, "commit": info["commit"][:12],
                "author": info["author"], "lang": _lang(path),
                "own": own["own"], "places": own["places"],
                "ndir": len(dir_neighbors), "nrole": len(role_neighbors),
                "dir": dir_with, "role": role_with,
            })
    return record


def _init_worker(cfg, classifier, commits: int) -> None:
    _GLOBALS.update(cfg=cfg, classifier=classifier, commits=commits)


def _job(job: dict) -> dict:
    try:
        return _repo_record(
            Path(job["repo_dir"]), job["full_name"], job["source"],
            job["repo"], _GLOBALS["cfg"], _GLOBALS["classifier"],
            _GLOBALS["commits"], job["base_paths"])
    except Exception as exc:
        return {"source": job["source"], "repo": job["repo"],
                "full_name": job.get("full_name", ""),
                "error": f"{type(exc).__name__}: {exc}"}


def _existing() -> list[dict]:
    jobs = []
    for name, source, base in (
        ("wave1_repos.jsonl.gz", "wave1", WAVE1_REPOS),
        ("clones047_repos.jsonl.gz", "047", CLONES_047),
    ):
        path = SOURCE_052 / name
        if not path.exists():
            continue
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            for line in handle:
                record = json.loads(line)
                if "error" in record:
                    continue
                repo_dir = base / record["repo"]
                if repo_dir.exists():
                    jobs.append({"source": source, "repo": record["repo"],
                                 "repo_dir": str(repo_dir),
                                 "full_name": record["full_name"]})
    return jobs


def _new(new_clones: Path) -> list[dict]:
    jobs = []
    path = SOURCE_058 / "repos.jsonl"
    if not path.exists():
        return jobs
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        repo_dir = new_clones / item["repo"]
        if repo_dir.exists():
            jobs.append({"source": "new", "repo": item["repo"],
                         "repo_dir": str(repo_dir),
                         "full_name": item["full_name"]})
    return jobs


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--source", choices=("wave1", "047", "new"))
    parser.add_argument("--commits-per-repo", type=int, default=COMMITS_PER_REPO)
    parser.add_argument("--new-clones", type=Path, default=NEW_CLONES)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--only-repo", action="append", default=[],
                        help="limit to source:repo keys (repeatable)")
    parser.add_argument("--base-corpus", type=Path,
                        help="keep only files present in this earlier corpus")
    args = parser.parse_args()
    cfg = load_config(ROOT / "configs/pilot.yaml")
    jobs = _existing() + _new(args.new_clones)
    if args.base_corpus:
        base: dict[tuple[str, str], set[str]] = {}
        with gzip.open(args.base_corpus, "rt", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                item = json.loads(line)
                base[(item["source"], item["repo"])] = {
                    entry["path"] for entry in item.get("files", [])}
        for job in jobs:
            job["base_paths"] = base.get((job["source"], job["repo"]), set())
    else:
        for job in jobs:
            job["base_paths"] = None
    if args.source:
        jobs = [job for job in jobs if job["source"] == args.source]
    if args.only_repo:
        wanted = set(args.only_repo)
        jobs = [job for job in jobs
                if f"{job['source']}:{job['repo']}" in wanted]
    jobs.sort(key=lambda job: (job["source"], job["repo"]))
    if args.limit:
        jobs = jobs[:args.limit]
    print(json.dumps({"jobs": len(jobs)}), flush=True)
    records = []
    with multiprocessing.Pool(args.workers, initializer=_init_worker,
                              initargs=(cfg, AttributionClassifier(cfg.attribution),
                                        args.commits_per_repo)) as pool:
        for index, record in enumerate(pool.imap_unordered(_job, jobs), 1):
            records.append(record)
            if index % 25 == 0:
                print(f"{index}/{len(jobs)}", flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(args.out, "wt", encoding="utf-8") as handle:
        for record in sorted(records,
                             key=lambda item: (item["source"], item["repo"])):
            handle.write(json.dumps(record, ensure_ascii=False,
                                    sort_keys=True) + "\n")
    errors = [record for record in records if "error" in record]
    files = sum(record.get("agent_files", 0) for record in records
                if "error" not in record)
    print(json.dumps({"repos": len(records), "errors": len(errors),
                      "agent_files": files, "out": str(args.out)}))
    for record in errors[:10]:
        print("ERROR", record["repo"], record["error"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
