#!/usr/bin/env python3
"""Export clean-contour evidence_audit findings over the pilot commit sample.

The script scans the parent and result snapshots of every row of the frozen
`commit_samples.csv` with the clean-contour detectors (`tools/evidence_audit.py`,
C4/C5/C6/C9/C22/C23/C24/C25/C26/C27/C29), compares the findings with the tool's
own key semantics (`card`, `file`, `symbol`, `detail_key`), and writes per-row
outcomes, events with the full finding payload, coverage and unmeasured files.

Commands:
  scan    scan all sampled repositories and write tmp/debt_kinds artifacts
  report  build reports/mimicry/debt_kinds_<date>.md and CSV/JSON artifacts

Definitions, the 0.30 correlation threshold and slices are registered in
backlog/wip/007_maj_more_debt_kinds.md before the first scan.
"""
from __future__ import annotations

import argparse
import ast
import copy
import csv
import gzip
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CLEAN_CONTOUR = Path("/home/localadm/projects/clean-contour")
DEFAULT_EXPORT = ROOT / "data/catalog/exports/commit_samples.csv"
DEFAULT_REPOS = ROOT / "data/catalog/exports/repos.csv"
DEFAULT_CACHE_REPOS = Path("/home/localadm/projects/arch-mimicry/data/cache/repos")
DEFAULT_WORK_DIR = ROOT / "tmp/debt_kinds"

CARDS = ("C4", "C5", "C6", "C9", "C22", "C23", "C24", "C25", "C26", "C27", "C29")
PILOT_KINDS = ("swallowed_error", "deep_if", "dep_cycle")
PILOT_COLUMNS = {
    "swallowed_error": "local_swallowed_error",
    "deep_if": "local_deep_if",
    "dep_cycle": "local_dep_cycle",
}
GATE = 0.30
ROLES = ("direct_agent", "inferred_agent", "human_proxy")

_CC = None


def load_cc(clean_contour: Path):
    """Import clean-contour tools from the read-only checkout."""
    global _CC
    if _CC is not None and _CC["path"] == clean_contour:
        return _CC
    tools = clean_contour / "tools"
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    import detectors  # noqa: PLC0415
    import evidence_audit  # noqa: PLC0415
    import search  # noqa: PLC0415
    import ts_ast  # noqa: PLC0415
    _CC = {
        "path": clean_contour,
        "detectors": detectors,
        "evidence_audit": evidence_audit,
        "search": search,
        "ts_ast": ts_ast,
    }
    return _CC


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _git_stdout(args: list[str], *, cwd: Path | None = None, timeout: int = 300) -> str:
    proc = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip()[-300:])
    return proc.stdout.strip()


def clean_contour_meta(clean_contour: Path, cc: dict) -> dict:
    commit = _git_stdout(["rev-parse", "HEAD"], cwd=clean_contour)
    branch = _git_stdout(["branch", "--show-current"], cwd=clean_contour)
    status = _git_stdout(["status", "--porcelain", "--untracked-files=no"],
                         cwd=clean_contour)
    versions = {}
    for name in ("tree-sitter", "tree-sitter-typescript"):
        try:
            from importlib import metadata  # noqa: PLC0415
            versions[name] = metadata.version(name)
        except Exception:
            versions[name] = None
    return {
        "path": str(clean_contour.resolve()),
        "commit": commit,
        "branch": branch,
        "dirty": bool(status),
        "schema_version": cc["evidence_audit"].SCHEMA_VERSION,
        "tool_version": cc["detectors"].TOOL_VERSION,
        "cards": list(CARDS),
        "supported_cards": list(cc["detectors"].SUPPORTED_CARDS),
        "tree_sitter_available": bool(cc["ts_ast"].AVAILABLE),
        "python": sys.version.split()[0],
        "tree_sitter": versions,
    }


def _run_git(repo: Path, args: list[str], *, lazy: bool = False,
             timeout: int = 600, input_bytes: bytes | None = None) -> bytes:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    if lazy:
        env.pop("GIT_NO_LAZY_FETCH", None)
    else:
        env["GIT_NO_LAZY_FETCH"] = "1"
    proc = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.quotepath=false",
         "-C", str(repo), *args],
        input=input_bytes,
        capture_output=True,
        env=env,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", errors="replace").strip()[-300:]
        raise RuntimeError(f"git {args[0]} failed: {detail}")
    return proc.stdout


def read_blobs(repo: Path, oids: list[str], timeout: int = 1800) -> dict[str, bytes | None]:
    """Read blobs with lazy promisor fetch enabled (read-only object access)."""
    if not oids:
        return {}
    unique = sorted(set(oids))
    payload = "".join(f"{oid}\n" for oid in unique).encode("utf-8")
    out = _run_git(repo, ["cat-file", "--batch"], lazy=True, timeout=timeout,
                   input_bytes=payload)
    result: dict[str, bytes | None] = {}
    pos = 0
    for oid in unique:
        nl = out.find(b"\n", pos)
        if nl < 0:
            raise RuntimeError("truncated cat-file --batch output")
        header = out[pos:nl].decode("utf-8", errors="replace")
        pos = nl + 1
        parts = header.split()
        if len(parts) >= 2 and parts[1] == "missing":
            result[oid] = None
            continue
        if len(parts) < 3 or parts[1] != "blob" or not parts[2].isdigit():
            raise RuntimeError(f"unexpected cat-file header: {header[:200]}")
        size = int(parts[2])
        result[oid] = out[pos:pos + size]
        pos += size + 1
    return result


def tree_entries(repo: Path, sha: str, lang: str, cards: tuple[str, ...],
                 cc: dict, signs: dict, exts: tuple[str, ...]) -> tuple[dict, int]:
    """Return {path: (oid, kind, ext)} and skipped count like collect_files()."""
    raw = _run_git(repo, ["ls-tree", "-r", "-z", sha])
    skip_rx = cc["search"].skip_regex(signs, lang)
    entries: dict[str, tuple[str, str, str]] = {}
    skipped = 0
    for record in raw.split(b"\0"):
        if not record:
            continue
        meta, path_b = record.split(b"\t", 1)
        cols = meta.decode("utf-8", errors="replace").split()
        if len(cols) < 3 or cols[1] != "blob":
            continue
        path = path_b.decode("utf-8", errors="replace")
        matched = next((ext for ext in exts if path.endswith(ext)), None)
        if matched is None:
            continue
        if "C29" in cards and cc["detectors"].is_instrument_test_path(path):
            entries[path] = (cols[2], "c29", matched)
        elif skip_rx.search(path):
            skipped += 1
        else:
            entries[path] = (cols[2], "production", matched)
    return entries, skipped


def _py_spans(text: str) -> list[tuple[int, int]]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    spans: list[tuple[int, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            end = getattr(node, "end_lineno", None) or node.lineno
            spans.append((node.lineno, int(end)))
    return spans


_TS_SPAN_TYPES = {
    "function_declaration", "function_expression", "arrow_function",
    "method_definition", "generator_function_declaration", "generator_function",
    "class_declaration", "class",
}


def _ts_spans(text: str, rel: str, cc: dict) -> list[tuple[int, int]]:
    ts = cc["ts_ast"]
    if not ts.AVAILABLE:
        return []
    ext = Path(rel).suffix.lower()
    try:
        parser = ts.Parser(ts._TSX if ext in {".tsx", ".jsx"} else ts._TS)
        tree = parser.parse(text.encode("utf-8"))
        root = tree.root_node
        if root.has_error:
            return []
    except Exception:
        return []
    spans: list[tuple[int, int]] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type in _TS_SPAN_TYPES:
            spans.append((node.start_point[0] + 1, node.end_point[0] + 1))
        stack.extend(node.children)
    return spans


def pick_span(spans: list[tuple[int, int]], line: int, symbol: str) -> tuple[int, int]:
    if not symbol or symbol == "<module>":
        return (line, line)
    best: tuple[int, int] | None = None
    for start, end in spans:
        if start <= line <= end and (best is None or (end - start) < (best[1] - best[0])):
            best = (start, end)
    return best if best is not None else (line, line)


def span_touched(start: int, end: int, hunks) -> bool:
    """Same rule as archmimicry.commits._span_touched (#003)."""
    for hunk in hunks:
        if hunk.new_count <= 0:
            continue
        if hunk.old_count > 0:
            old_end = hunk.old_start + hunk.old_count - 1
            if hunk.old_start <= end and old_end >= start:
                return True
        elif start <= hunk.old_start < end:
            return True
    return False


class RepoAnalyzer:
    """Content-addressed per-file analysis and snapshot building for one repo."""

    def __init__(self, task: dict):
        self.repo = Path(task["repo_dir"])
        self.lang = task["lang"]
        self.cards = tuple(task["cards"])
        self.cc = load_cc(Path(task["cc_path"]))
        self.signs = self.cc["search"].load_signs()
        self.exts = tuple(self.signs["extensions"][self.lang])
        self.blobs: dict[str, bytes | None] = {}
        self.cache_dir = Path(task["work_dir"]) / "analysis_cache"
        self.analysis_cache: dict[tuple, dict] = {}
        self.span_cache: dict[tuple[str, str], list[tuple[int, int]]] = {}
        self.entries_by_sha: dict[str, dict] = {}
        self._non_c29 = [c for c in self.cards if c != "C29"]
        if not self._non_c29:
            self._non_c29 = list(self.cards)

    def _cache_path(self, key: str) -> Path:
        return self.cache_dir / key[:2] / f"{key}.json"

    def analyze_file(self, rel: str, oid: str, file_cards: list[str]) -> dict:
        mem_key = (rel, oid, tuple(file_cards))
        if mem_key in self.analysis_cache:
            return self.analysis_cache[mem_key]
        raw = self.blobs.get(oid)
        if raw is None:
            rec = {"unmeasured": True, "reason": "read_error: missing_blob",
                   "loc": 0}
            self.analysis_cache[mem_key] = rec
            return rec
        if b"\x00" in raw[:4096]:
            rec = {"unmeasured": True, "reason": "binary_file", "loc": 0}
            self.analysis_cache[mem_key] = rec
            return rec
        text = raw.decode("utf-8", errors="replace")
        loc = sum(1 for line in text.splitlines() if line.strip())
        sha = hashlib.sha256(raw).hexdigest()
        det = self.cc["detectors"]
        raw_key = f"{det.TOOL_VERSION}|{self.lang}|{rel}|{','.join(sorted(file_cards))}|{sha}"
        key = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        cache_path = self._cache_path(key)
        payload = None
        if cache_path.exists():
            try:
                payload = json.loads(cache_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                payload = None
        if payload is None:
            if self.lang == "py":
                result = det.analyze_python(rel, text, file_cards)
            else:
                result = det.analyze_ts(rel, text, file_cards)
            payload = {
                "observations": [asdict(o) for o in result.observations],
                "error": result.error,
                "fallback": result.ts_ast_fallback,
                "fallback_detail": result.ts_ast_fallback_detail,
            }
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache_path.with_name(f"{cache_path.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, cache_path)
        obs = [det.Observation(**item) for item in payload.get("observations", [])]
        rec = {
            "unmeasured": False,
            "loc": loc,
            "observations": obs,
            "error": payload.get("error"),
            "fallback": payload.get("fallback"),
            "fallback_detail": payload.get("fallback_detail"),
        }
        self.analysis_cache[mem_key] = rec
        return rec

    def build_snapshot(self, sha: str, entries: dict, skipped: int,
                       meta_repo: str) -> dict:
        ev = self.cc["evidence_audit"]
        det = self.cc["detectors"]
        observations = []
        unmeasured: list[dict] = []
        fallback_files: list[dict] = []
        own_files = own_loc = test_files = test_loc = 0
        ordered: list[tuple[str, tuple[str, str, str]]] = []
        for kind in ("production", "c29"):
            for ext in self.exts:
                paths = sorted(p for p, item in entries.items()
                               if item[1] == kind and item[2] == ext)
                for rel in paths:
                    ordered.append((rel, entries[rel]))
        for rel, (oid, kind, _ext) in ordered:
            file_cards = ["C29"] if kind == "c29" else self._non_c29
            is_test = kind == "c29"
            rec = self.analyze_file(rel, oid, file_cards)
            if rec.get("unmeasured"):
                unmeasured.append({"file": rel, "language": self.lang,
                                   "status": "unmeasured",
                                   "reason": rec["reason"]})
                continue
            loc = rec["loc"]
            if is_test:
                test_files += 1
                test_loc += loc
            else:
                own_files += 1
                own_loc += loc
            if rec.get("error"):
                unmeasured.append({"file": rel, "language": self.lang,
                                   "status": "unmeasured", "reason": rec["error"]})
                continue
            observations.extend(copy.deepcopy(rec["observations"]))
            if rec.get("fallback"):
                fallback_files.append({"file": rel, "reason": rec["fallback"],
                                       "detail": rec.get("fallback_detail") or ""})
        all_obs = observations
        if "C9" in self.cards:
            all_obs = ev._pair_c9(all_obs)
        if "C5" in self.cards:
            all_obs = ev._pair_c5(all_obs)
        by_key: dict[tuple, object] = {}
        for obs in all_obs:
            key = (obs.card, obs.file, obs.symbol, obs.detail_key)
            old = by_key.get(key)
            if old is None:
                by_key[key] = obs
                continue
            if ev.STATUS_RANK.get(ev._status_of(obs), 0) > ev.STATUS_RANK.get(ev._status_of(old), 0):
                by_key[key] = obs
        deduped = list(by_key.values())
        findings = [o.as_finding() for o in deduped if o.verdict != "clean"]
        findings.sort(key=lambda f: (int(f["card"][1:]), f["file"], f["line"],
                                     f["symbol"], f["detail_key"]))
        fallback_files.sort(key=lambda item: (item["file"], item["reason"], item["detail"]))
        fallback_by_reason = {reason: 0 for reason in det.TS_AST_FALLBACK_REASONS}
        for item in fallback_files:
            fallback_by_reason[item["reason"]] = fallback_by_reason.get(item["reason"], 0) + 1
        per_card = {card: {"opportunities": 0, "confirmed": 0, "candidate": 0,
                           "unclear": 0, "clean": 0} for card in self.cards}
        for obs in deduped:
            slot = per_card[obs.card]
            slot["opportunities"] += 1
            status = ev._status_of(obs)
            if status in slot:
                slot[status] += 1
        result = {
            "schema_version": ev.SCHEMA_VERSION,
            "tool": "evidence_audit",
            "tool_version": det.TOOL_VERSION,
            "snapshot": {
                "repo": meta_repo,
                "ref": sha,
                "sha": sha,
                "dirty": None,
                "snapshot_id": f"git:{sha}",
            },
            "languages": [self.lang],
            "cards": list(self.cards),
            "coverage": {
                "eligible_own_files": own_files,
                "eligible_own_loc": own_loc,
                "test_files_scanned": test_files,
                "test_loc": test_loc,
                "excluded_files_by_language": ({self.lang: skipped} if skipped else {}),
                "unmeasured_files": len(unmeasured),
                "incomplete": bool(unmeasured),
                "measured_cards": list(self.cards),
                "unmeasured_cards": [
                    c for c in self.cards if c not in det.SUPPORTED_CARDS
                ],
                "cache_hits": 0,
                "cache_misses": 0,
                "ts_ast_fallback": {
                    "count": len(fallback_files),
                    "by_reason": fallback_by_reason,
                    "files": fallback_files,
                },
                "per_card": per_card,
            },
            "findings": findings,
            "unmeasured": unmeasured,
        }
        return result

    def spans_for(self, sha: str, rel: str) -> list[tuple[int, int]]:
        entry = self.entries_by_sha.get(sha, {}).get(rel)
        if entry is None:
            return []
        oid = entry[0]
        key = (rel, oid)
        if key in self.span_cache:
            return self.span_cache[key]
        raw = self.blobs.get(oid)
        if raw is None:
            spans: list[tuple[int, int]] = []
        else:
            text = raw.decode("utf-8", errors="replace")
            spans = _py_spans(text) if self.lang == "py" else _ts_spans(text, rel, self.cc)
        self.span_cache[key] = spans
        return spans

    def span_at(self, parent_sha: str, finding: dict) -> tuple[int, int]:
        spans = self.spans_for(parent_sha, finding["file"])
        return pick_span(spans, int(finding["line"]), str(finding.get("symbol", "")))

    def loc_for_parent(self, parent_sha: str, touched_paths: set[str]) -> int:
        entries = self.entries_by_sha.get(parent_sha, {})
        total = 0
        for rel in touched_paths:
            item = entries.get(rel)
            if item is None or item[1] != "production":
                continue
            rec = self.analyze_file(rel, item[0], self._non_c29)
            if not rec.get("unmeasured"):
                total += int(rec.get("loc", 0))
        return total


def empty_card_stats() -> dict:
    keys = (
        "new_confirmed", "new_candidate", "new_unclear", "new_all",
        "removed_confirmed", "removed_candidate", "removed_unclear", "removed_all",
        "moved_confirmed", "moved_all", "changed_confirmed", "changed_all",
        "parent_confirmed", "parent_all", "parent_touched_confirmed", "presence",
        "touched_confirmed", "touched_all",
    )
    return {key: 0 for key in keys}


def _status_bucket(stats: dict, prefix: str, status: str) -> None:
    stats[f"{prefix}_all"] += 1
    if status in ("confirmed", "candidate", "unclear"):
        stats[f"{prefix}_{status}"] += 1


def summarize_compare(compare: dict, before: dict, after: dict,
                      hunks_by_file: dict, touched_paths: set[str],
                      span_for, cards: tuple[str, ...] = CARDS):
    """Aggregate one commit pair by card, keeping #003-like outcomes.

    `new`/`removed` are `compare_findings` added/removed; `touched` is an old
    confirmed finding whose key survives in the result and whose enclosing
    symbol span in the parent file is hit by an added line.
    """
    stats = {card: empty_card_stats() for card in cards}
    for finding in before.get("findings", []):
        card = finding["card"]
        if card not in stats:
            continue
        slot = stats[card]
        slot["parent_all"] += 1
        if finding.get("status") == "confirmed":
            slot["parent_confirmed"] += 1
            if finding["file"] in touched_paths:
                slot["parent_touched_confirmed"] += 1
                slot["presence"] = 1
    for finding in compare.get("added", []):
        card = finding["card"]
        if card in stats:
            _status_bucket(stats[card], "new", finding.get("status", ""))
    for finding in compare.get("removed", []):
        card = finding["card"]
        if card in stats:
            _status_bucket(stats[card], "removed", finding.get("status", ""))
    for item in compare.get("moved", []):
        card = item["card"]
        if card not in stats:
            continue
        slot = stats[card]
        slot["moved_all"] += 1
        if item["before"].get("status") == "confirmed" and item["after"].get("status") == "confirmed":
            slot["moved_confirmed"] += 1
    for item in compare.get("changed", []):
        card = item["card"]
        if card not in stats:
            continue
        slot = stats[card]
        slot["changed_all"] += 1
        if (item["before"].get("status") == "confirmed"
                or item["after"].get("status") == "confirmed"):
            slot["changed_confirmed"] += 1
    after_keys = {(f["card"], f["file"], f["symbol"], f.get("detail_key", ""))
                  for f in after.get("findings", [])}
    touched_events: list[dict] = []
    for finding in before.get("findings", []):
        card = finding["card"]
        if card not in stats:
            continue
        key = (finding["card"], finding["file"], finding["symbol"],
               finding.get("detail_key", ""))
        if key not in after_keys:
            continue
        hunks = hunks_by_file.get(finding["file"])
        if not hunks:
            continue
        start, end = span_for(finding)
        if not span_touched(start, end, hunks):
            continue
        stats[card]["touched_all"] += 1
        if finding.get("status") == "confirmed":
            stats[card]["touched_confirmed"] += 1
            touched_events.append(finding)
    return stats, touched_events


def aggregate_coverage(snapshots: dict[str, dict]) -> dict:
    agg = {
        "snapshots": len(snapshots),
        "eligible_own_files_sum": 0,
        "eligible_own_loc_sum": 0,
        "test_files_scanned_sum": 0,
        "test_loc_sum": 0,
        "excluded_files_by_language": defaultdict(int),
        "incomplete_snapshots": 0,
        "per_card": {card: {"opportunities": 0, "confirmed": 0, "candidate": 0,
                            "unclear": 0, "clean": 0} for card in CARDS},
        "ts_ast_fallback_by_reason": defaultdict(int),
    }
    unmeasured_counts: dict[tuple[str, str, str], int] = defaultdict(int)
    fallback_counts: dict[tuple[str, str, str], int] = defaultdict(int)
    for snap in snapshots.values():
        cov = snap["coverage"]
        agg["eligible_own_files_sum"] += cov["eligible_own_files"]
        agg["eligible_own_loc_sum"] += cov["eligible_own_loc"]
        agg["test_files_scanned_sum"] += cov["test_files_scanned"]
        agg["test_loc_sum"] += cov["test_loc"]
        for lang, count in cov["excluded_files_by_language"].items():
            agg["excluded_files_by_language"][lang] += count
        if cov["incomplete"]:
            agg["incomplete_snapshots"] += 1
        for card, slot in cov["per_card"].items():
            target = agg["per_card"].setdefault(
                card, {"opportunities": 0, "confirmed": 0, "candidate": 0,
                       "unclear": 0, "clean": 0})
            for key in ("opportunities", "confirmed", "candidate", "unclear", "clean"):
                target[key] += slot.get(key, 0)
        for item in snap.get("unmeasured", []):
            unmeasured_counts[(item["file"], item["language"], item["reason"])] += 1
        fb = cov.get("ts_ast_fallback", {})
        for reason, count in fb.get("by_reason", {}).items():
            agg["ts_ast_fallback_by_reason"][reason] += count
        for item in fb.get("files", []):
            fallback_counts[(item["file"], item["reason"], item["detail"])] += 1
    agg["excluded_files_by_language"] = dict(agg["excluded_files_by_language"])
    agg["ts_ast_fallback_by_reason"] = dict(agg["ts_ast_fallback_by_reason"])
    agg["unmeasured_files"] = [
        {"file": file, "language": lang, "reason": reason, "occurrences": count}
        for (file, lang, reason), count in sorted(unmeasured_counts.items())
    ]
    agg["ts_ast_fallback_files"] = [
        {"file": file, "reason": reason, "detail": detail, "occurrences": count}
        for (file, reason, detail), count in sorted(fallback_counts.items())
    ]
    return agg


def _record_and_events(repo_id: int, full_name: str, lang_group: str, row: dict,
                       before: dict, after: dict, changes, analyzer: RepoAnalyzer,
                       cc: dict) -> tuple[dict, list[dict]]:
    touched_paths = {path for path, lines in changes.added.items() if lines}
    span_for = lambda finding: analyzer.span_at(row["_parent_sha"], finding)
    compare = cc["evidence_audit"].compare_findings(before, after)
    stats, touched_findings = summarize_compare(
        compare, before, after, changes.hunks, touched_paths, span_for, analyzer.cards)
    touched_loc = analyzer.loc_for_parent(row["_parent_sha"], touched_paths)
    presence = {card: stats[card]["presence"] for card in analyzer.cards}
    record = {
        "repo_id": repo_id,
        "full_name": full_name,
        "lang_group": lang_group,
        "sha": row["sha"],
        "committed_at": row["committed_at"],
        "attribution_kind": row["attribution_kind"],
        "attribution_role": row["attribution_role"],
        "added_own_lines": int(row["added_own_lines"]),
        "touched_loc": touched_loc,
        "touched_files": len(touched_paths),
        "local_swallowed_error": int(row["local_swallowed_error"]),
        "local_deep_if": int(row["local_deep_if"]),
        "local_dep_cycle": int(row["local_dep_cycle"]),
        "presence": presence,
        "cards": {
            card: {k: v for k, v in stats[card].items() if k != "presence"}
            for card in analyzer.cards
        },
    }
    base = {
        "repo_id": repo_id, "full_name": full_name, "sha": row["sha"],
        "committed_at": row["committed_at"],
        "attribution_role": row["attribution_role"], "lang_group": lang_group,
    }
    events: list[dict] = []
    for finding in compare.get("added", []):
        events.append({**base, "card": finding["card"], "outcome": "new",
                       "status": finding.get("status"), "finding": finding})
    for finding in compare.get("removed", []):
        events.append({**base, "card": finding["card"], "outcome": "removed",
                       "status": finding.get("status"), "finding": finding})
    for finding in touched_findings:
        events.append({**base, "card": finding["card"], "outcome": "touched",
                       "status": finding.get("status"), "finding": finding})
    return record, events


def _scan_repo(task: dict) -> dict:
    started = time.time()
    repo_id = int(task["repo_id"])
    full_name = task["full_name"]
    lang_group = task["lang_group"]
    lang = task["lang"]
    work_dir = Path(task["work_dir"])
    cc = load_cc(Path(task["cc_path"]))
    repo = Path(task["repo_dir"])
    rows = task["rows"]
    summary = {
        "repo_id": repo_id, "full_name": full_name, "lang_group": lang_group,
        "measured": True, "lang": lang, "rows": len(rows), "error": None,
    }
    try:
        analyzer = RepoAnalyzer(task)
        signs = analyzer.signs
        exts = analyzer.exts
        row_refs: list[tuple[dict, str, str]] = []
        revisions: set[str] = set()
        for row in rows:
            sha = row["sha"].strip()
            parent = _run_git(repo, ["rev-parse", f"{sha}^1"]).decode().strip()
            row_refs.append((row, sha, parent))
            revisions.add(sha)
            revisions.add(parent)
        for sha in sorted(revisions):
            entries, skipped = tree_entries(repo, sha, lang, analyzer.cards, cc,
                                            signs, exts)
            analyzer.entries_by_sha[sha] = entries
            analyzer._skipped_by_sha = getattr(analyzer, "_skipped_by_sha", {})
            analyzer._skipped_by_sha[sha] = skipped
        needed = sorted({oid for entries in analyzer.entries_by_sha.values()
                         for oid, _kind, _ext in entries.values()})
        analyzer.blobs = read_blobs(repo, needed, timeout=900)
        snapshots: dict[str, dict] = {}
        for sha in sorted(revisions):
            snapshots[sha] = analyzer.build_snapshot(
                sha, analyzer.entries_by_sha[sha],
                analyzer._skipped_by_sha[sha], str(repo.resolve()))
        summary["coverage"] = aggregate_coverage(snapshots)
        rec_path = work_dir / "records" / f"{repo_id}.jsonl"
        ev_path = work_dir / "events" / f"{repo_id}.jsonl"
        rec_path.parent.mkdir(parents=True, exist_ok=True)
        ev_path.parent.mkdir(parents=True, exist_ok=True)
        from archmimicry import git_ops  # noqa: PLC0415
        from archmimicry.owncode import (  # noqa: PLC0415
            LANG_EXTENSIONS, non_code_segments_for_diff,
        )
        extensions = list(LANG_EXTENSIONS[lang_group])
        excluded = non_code_segments_for_diff()
        with rec_path.open("w", encoding="utf-8") as rec_fh, \
                ev_path.open("w", encoding="utf-8") as ev_fh:
            for row, sha, parent in row_refs:
                changes = git_ops.diff_changes(
                    repo, sha, extensions, excluded, task.get("timeout", 600))
                row_ctx = {**row, "_parent_sha": parent}
                record, events = _record_and_events(
                    repo_id, full_name, lang_group, row_ctx, snapshots[parent],
                    snapshots[sha], changes, analyzer, cc)
                rec_fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
                for event in events:
                    ev_fh.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
        summary["seconds"] = round(time.time() - started, 1)
        return summary
    except Exception as exc:  # per-repo failure is recorded, run continues
        summary["error"] = f"{type(exc).__name__}: {exc}"
        summary["seconds"] = round(time.time() - started, 1)
        return summary


def _read_export(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _read_repos(path: Path) -> dict[str, dict]:
    return {row["id"]: row for row in _read_export(path)}


def cmd_scan(args: argparse.Namespace) -> int:
    started = _utc_now()
    work_dir = Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    for sub in ("records", "events"):
        (work_dir / sub).mkdir(parents=True, exist_ok=True)
    cc_path = Path(args.clean_contour)
    cc = load_cc(cc_path)
    meta = {
        "clean_contour": clean_contour_meta(cc_path, cc),
        "export": str(Path(args.export).resolve()),
        "export_sha256": _sha256_file(Path(args.export)),
        "repos": str(Path(args.repos).resolve()),
        "repos_sha256": _sha256_file(Path(args.repos)),
        "cache_repos": str(Path(args.cache_repos).resolve()),
        "started": started,
        "threshold": GATE,
        "pilot_kinds": list(PILOT_KINDS),
        "cards": list(CARDS),
        "workers": args.workers,
    }
    rows = _read_export(Path(args.export))
    repos = _read_repos(Path(args.repos))
    by_repo: dict[int, list[dict]] = defaultdict(list)
    for row in rows:
        by_repo[int(row["repo_id"])].append(row)
    tasks = []
    cpp_repos = []
    for repo_id in sorted(by_repo):
        repo_row = repos[str(repo_id)]
        lang_group = repo_row["lang_group"]
        if lang_group == "python":
            lang = "py"
        elif lang_group == "ts_js":
            lang = "ts"
        else:
            cpp_repos.append({
                "repo_id": repo_id, "full_name": repo_row["full_name"],
                "lang_group": lang_group, "measured": False,
                "lang": None, "rows": len(by_repo[repo_id]),
                "error": "unmeasured_route_language",
            })
            continue
        repo_dir = Path(args.cache_repos) / str(repo_id)
        if not repo_dir.exists():
            tasks.append({
                "repo_id": repo_id, "full_name": repo_row["full_name"],
                "lang_group": lang_group, "lang": lang,
                "rows": by_repo[repo_id], "repo_dir": str(repo_dir),
                "work_dir": str(work_dir.resolve()), "cc_path": str(cc_path.resolve()),
                "cards": list(CARDS), "timeout": args.timeout,
                "_missing": True,
            })
            continue
        tasks.append({
            "repo_id": repo_id, "full_name": repo_row["full_name"],
            "lang_group": lang_group, "lang": lang,
            "rows": by_repo[repo_id], "repo_dir": str(repo_dir),
            "work_dir": str(work_dir.resolve()), "cc_path": str(cc_path.resolve()),
            "cards": list(CARDS), "timeout": args.timeout,
        })
    summaries: list[dict] = []
    if args.workers <= 1:
        for task in tasks:
            summary = _scan_repo(task) if not task.get("_missing") else {
                "repo_id": task["repo_id"], "full_name": task["full_name"],
                "lang_group": task["lang_group"], "measured": True,
                "lang": task["lang"], "rows": len(task["rows"]),
                "error": "missing_clone",
            }
            summaries.append(summary)
            print(json.dumps(summary, ensure_ascii=False), flush=True)
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futures = {}
            for task in tasks:
                if task.get("_missing"):
                    summaries.append({
                        "repo_id": task["repo_id"], "full_name": task["full_name"],
                        "lang_group": task["lang_group"], "measured": True,
                        "lang": task["lang"], "rows": len(task["rows"]),
                        "error": "missing_clone",
                    })
                    continue
                futures[pool.submit(_scan_repo, task)] = task["repo_id"]
            for future in as_completed(futures):
                repo_id = futures[future]
                try:
                    summary = future.result()
                except Exception as exc:
                    summary = {"repo_id": repo_id, "measured": True,
                               "error": f"{type(exc).__name__}: {exc}"}
                summaries.append(summary)
                print(json.dumps({
                    "repo_id": summary.get("repo_id"),
                    "full_name": summary.get("full_name"),
                    "rows": summary.get("rows"),
                    "seconds": summary.get("seconds"),
                    "error": summary.get("error"),
                }, ensure_ascii=False), flush=True)
    summaries.extend(cpp_repos)
    summaries.sort(key=lambda item: int(item["repo_id"]))
    (work_dir / "repo_summaries.jsonl").write_text(
        "".join(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n"
                for item in summaries), encoding="utf-8")
    measured_ids = {int(s["repo_id"]) for s in summaries
                    if s.get("measured") and s.get("error") is None}
    with (work_dir / "records.jsonl").open("w", encoding="utf-8") as out:
        for repo_id in sorted(measured_ids):
            part = work_dir / "records" / f"{repo_id}.jsonl"
            if part.exists():
                out.write(part.read_text(encoding="utf-8"))
    with (work_dir / "events.jsonl").open("w", encoding="utf-8") as out:
        for repo_id in sorted(measured_ids):
            part = work_dir / "events" / f"{repo_id}.jsonl"
            if part.exists():
                out.write(part.read_text(encoding="utf-8"))
    meta["finished"] = _utc_now()
    meta["repos_measured_ok"] = len(measured_ids)
    meta["repos_failed"] = [s for s in summaries
                            if s.get("measured") and s.get("error")]
    meta["repos_unmeasured"] = cpp_repos
    (work_dir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    print(json.dumps({"finished": meta["finished"],
                      "measured_ok": len(measured_ids),
                      "failed": len(meta["repos_failed"]),
                      "unmeasured_repos": len(cpp_repos)}, ensure_ascii=False))
    return 0


def pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    dx = [x - mx for x in xs]
    dy = [y - my for y in ys]
    denom = math.sqrt(sum(v * v for v in dx) * sum(v * v for v in dy))
    if denom == 0:
        return None
    return sum(a * b for a, b in zip(dx, dy)) / denom


def presence_vectors(rows: list[dict]) -> dict[str, list[float]]:
    vectors: dict[str, list[float]] = {kind: [] for kind in PILOT_KINDS}
    vectors.update({card: [] for card in CARDS})
    for row in rows:
        for kind, column in PILOT_COLUMNS.items():
            vectors[kind].append(float(int(row[column])))
        for card in CARDS:
            vectors[card].append(float(row["presence"][card]))
    return vectors


def correlation_matrix(rows: list[dict]) -> dict[str, dict[str, float | None]]:
    vectors = presence_vectors(rows)
    kinds = [*PILOT_KINDS, *CARDS]
    return {a: {b: pearson(vectors[a], vectors[b]) for b in kinds} for a in kinds}


def complexity_correlations(rows: list[dict]) -> dict[str, float | None]:
    vectors = presence_vectors(rows)
    log_loc = [math.log1p(row["touched_loc"]) for row in rows]
    return {kind: pearson(values, log_loc) for kind, values in vectors.items()}


def select_cards(metrics: dict[str, dict], matrix: dict[str, dict],
                 complexity: dict[str, float | None], threshold: float = GATE):
    """Apply the pre-registered selection rule on the Python slice."""
    details: dict[str, dict] = {}
    passing: list[str] = []
    for card in CARDS:
        pilot_r = {kind: matrix[card][kind] for kind in PILOT_KINDS}
        loc_r = complexity.get(card)
        max_r = max(abs(v) for v in [*pilot_r.values(), loc_r]
                    if v is not None) if any(
            v is not None for v in [*pilot_r.values(), loc_r]) else None
        ok = all(v is not None and abs(v) < threshold
                 for v in [*pilot_r.values(), loc_r])
        details[card] = {"pilot_r": pilot_r, "complexity_r": loc_r,
                         "max_abs_r": max_r, "passes": ok}
        if ok:
            passing.append(card)
    passing.sort(key=lambda card: (
        -metrics[card]["parent_confirmed"],
        details[card]["max_abs_r"] if details[card]["max_abs_r"] is not None else 9,
        card))
    selected: list[str] = []
    for card in passing:
        if len(selected) >= 5:
            break
        if all(matrix[card][other] is not None
               and abs(matrix[card][other]) < threshold for other in selected):
            selected.append(card)
    return selected, details, passing


def _card_metrics(rows: list[dict]) -> dict[str, dict]:
    added = sum(int(row["added_own_lines"]) for row in rows)
    metrics: dict[str, dict] = {}
    for card in CARDS:
        slots = [row["cards"][card] for row in rows]
        item = {
            "commits": len(rows),
            "added_own_lines": added,
            "parent_confirmed": sum(int(s["parent_confirmed"]) for s in slots),
            "parent_touched_confirmed": sum(int(s["parent_touched_confirmed"]) for s in slots),
            "presence_commits": sum(int(row["presence"][card]) for row in rows),
            "new_confirmed": sum(int(s["new_confirmed"]) for s in slots),
            "new_commits": sum(1 for s in slots if int(s["new_confirmed"]) > 0),
            "removed_confirmed": sum(int(s["removed_confirmed"]) for s in slots),
            "touched_confirmed": sum(int(s["touched_confirmed"]) for s in slots),
            "moved_confirmed": sum(int(s["moved_confirmed"]) for s in slots),
            "changed_confirmed": sum(int(s["changed_confirmed"]) for s in slots),
            "new_all": sum(int(s["new_all"]) for s in slots),
            "removed_all": sum(int(s["removed_all"]) for s in slots),
            "touched_all": sum(int(s["touched_all"]) for s in slots),
        }
        item["new_per_1000"] = (1000.0 * item["new_confirmed"] / added) if added else None
        item["presence_share"] = (item["presence_commits"] / len(rows)) if rows else None
        metrics[card] = item
    return metrics


def _fmt_num(value, digits: int = 3) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}"


def _fmt_pct(value) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.1f}%"


def _corr_table(rows: list[dict], matrix: dict[str, dict]) -> list[str]:
    kinds = [*PILOT_KINDS, *CARDS]
    headers = ["вид"] + kinds
    lines = ["| " + " | ".join(headers) + " |",
             "|" + "|".join(["---"] * len(headers)) + "|"]
    for row_kind in kinds:
        cells = [row_kind] + [_fmt_num(matrix[row_kind][col], 2) for col in kinds]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def _metrics_table(rows: list[dict], metrics: dict[str, dict],
                   matrix: dict[str, dict], complexity: dict[str, float | None],
                   details: dict[str, dict] | None, selected: list[str],
                   title: str) -> list[str]:
    lines = [
        f"### {title}",
        "",
        "| Карточка | Находок родителя | Присутствие в строках | Новое | Устранено | Задето | Перенесено | Новое на 1000 строк | r со swallowed | r с deep_if | r с dep_cycle | r с log(touched_loc) | max abs r | Порог | Выбрана |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for card in CARDS:
        m = metrics[card]
        r_sw = matrix[card]["swallowed_error"]
        r_di = matrix[card]["deep_if"]
        r_dc = matrix[card]["dep_cycle"]
        r_loc = complexity.get(card)
        det = details[card] if details else None
        max_r = det["max_abs_r"] if det else None
        passes = det["passes"] if det else None
        lines.append(
            "| `{}` | {} | {} ({}) | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
                card, m["parent_confirmed"],
                m["presence_commits"], _fmt_pct(m["presence_share"]),
                m["new_confirmed"], m["removed_confirmed"], m["touched_confirmed"],
                m["moved_confirmed"], _fmt_num(m["new_per_1000"], 2),
                _fmt_num(r_sw), _fmt_num(r_di), _fmt_num(r_dc), _fmt_num(r_loc),
                _fmt_num(max_r),
                ("пройден" if passes else "не пройден") if passes is not None else "—",
                ("да" if card in selected else "нет") if selected else "—",
            )
        )
    return lines


def _role_outcomes(rows: list[dict], card: str) -> list[list[str]]:
    out = []
    for role in (*ROLES, "all"):
        subset = rows if role == "all" else [r for r in rows if r["attribution_role"] == role]
        added = sum(int(r["added_own_lines"]) for r in subset)
        new = sum(int(r["cards"][card]["new_confirmed"]) for r in subset)
        removed = sum(int(r["cards"][card]["removed_confirmed"]) for r in subset)
        touched = sum(int(r["cards"][card]["touched_confirmed"]) for r in subset)
        out.append([
            role, str(len(subset)), str(added), str(new), str(removed), str(touched),
            _fmt_num(1000.0 * new / added if added else None, 2),
        ])
    return out


def _render_report(meta: dict, summaries: list[dict], rows: list[dict],
                   events_count: dict, export_rows: list[dict]) -> str:
    py_rows = [r for r in rows if r["lang_group"] == "python"]
    ts_rows = [r for r in rows if r["lang_group"] == "ts_js"]
    py_matrix = correlation_matrix(py_rows)
    ts_matrix = correlation_matrix(ts_rows)
    py_complexity = complexity_correlations(py_rows)
    ts_complexity = complexity_correlations(ts_rows)
    py_metrics = _card_metrics(py_rows)
    ts_metrics = _card_metrics(ts_rows)
    selected, details, passing = select_cards(py_metrics, py_matrix, py_complexity)
    cc_meta = meta["clean_contour"]
    lines: list[str] = []
    lines.append("# Дополнительные виды долга clean-contour на пилоте — 2026-12-19")
    lines.append("")
    cpp_repos = meta.get("repos_unmeasured", [])
    cpp_rows = sum(int(item.get("rows", 0)) for item in cpp_repos)
    lines.append(
        "**Противоречие постановки и данных:** не обнаружено; "
        f"{len(cpp_repos)} C++ репозиториев ({cpp_rows} строк выборки) маршрут "
        "`evidence_audit` не измеряет (языки `py,ts`) и вынесены в неизмеренные, "
        "как записано в пороге до просмотра исходов."
    )
    lines.append("")
    lines.append(
        "**Поправка к тексту регистрации (2026-12-19):** в зарегистрированном тексте "
        "указан sha256 `ef6f376e27bdce2551f5ae5f10e0868c79a25f61c4b62f2c040feb640ba76062` — "
        "это хеш пересобранного экспорта #003 с новыми колонками "
        "(`tmp/counter_v2/exports/commit_samples.csv`); фактический замороженный "
        f"`data/catalog/exports/commit_samples.csv` имеет sha256 `{meta['export_sha256']}` "
        "(2475 строк, 85 репозиториев; по отчёту #003 набор SHA совпал). "
        "Определения, срезы и порог не менялись."
    )
    lines.append("")
    lines.append("## Версии и воспроизведение")
    lines.append("")
    lines.append(
        f"- clean-contour: путь `{cc_meta['path']}`, коммит `{cc_meta['commit']}` "
        f"(ветка `{cc_meta['branch']}`, dirty: {cc_meta['dirty']}); "
        f"`tools/evidence_audit.py` schema `{cc_meta['schema_version']}`, "
        f"`tools/detectors.py` `TOOL_VERSION = {cc_meta['tool_version']}`; "
        "карточки: " + ", ".join(cc_meta["cards"]) + "."
    )
    lines.append(
        f"- tree-sitter: доступен {cc_meta['tree_sitter_available']}, версии "
        f"{cc_meta['tree_sitter']}; Python {cc_meta['python']}."
    )
    lines.append(
        f"- выборка: `{meta['export']}`, sha256 `{meta['export_sha256']}`; "
        f"репозитории: `{meta['repos']}`, sha256 `{meta['repos_sha256']}`; "
        f"строк в выборке {len(export_rows)}, репозиториев {len({r['repo_id'] for r in export_rows})}."
    )
    lines.append(
        f"- прогон: {meta['started']} — {meta['finished']}, workers {meta['workers']}; "
        f"репозиториев измерено {meta['repos_measured_ok']}, ошибок "
        f"{len(meta['repos_failed'])}, неизмеренных репозиториев {len(meta['repos_unmeasured'])}."
    )
    lines.append(
        "- определения, срезы и порог зарегистрированы до просмотра исходов коммитами "
        "`0889b76` и `d09698d` в `backlog/wip/007_maj_more_debt_kinds.md`: "
        f"подтверждённые находки, ключ `(card, file, symbol, detail_key)`, "
        f"порог слабой связи |r| < {GATE:.2f}."
    )
    lines.append("")
    lines.append("```bash")
    lines.append(
        "PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python "
        "scripts/debt_kinds_audit.py scan \\"
    )
    lines.append(
        "  --clean-contour /home/localadm/projects/clean-contour \\"
    )
    lines.append(
        "  --cache-repos /home/localadm/projects/arch-mimicry/data/cache/repos \\"
    )
    lines.append(
        "  --export data/catalog/exports/commit_samples.csv "
        "--repos data/catalog/exports/repos.csv \\"
    )
    lines.append("  --work-dir tmp/debt_kinds --workers 8")
    lines.append(
        "PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python "
        "scripts/debt_kinds_audit.py report \\"
    )
    lines.append(
        "  --work-dir tmp/debt_kinds "
        "--out-md reports/mimicry/debt_kinds_2026-12-19.md \\"
    )
    lines.append(
        "  --out-coverage reports/mimicry/debt_kinds_coverage_2026-12-19.json \\"
    )
    lines.append(
        "  --out-rows-csv reports/mimicry/debt_kinds_2026-12-19.csv \\"
    )
    lines.append(
        "  --out-events-gz reports/mimicry/debt_kinds_events_2026-12-19.jsonl.gz"
    )
    lines.append("PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/pytest -q")
    lines.append("```")
    lines.append("")
    lines.append("## Покрытие и неизмеренные файлы")
    lines.append("")
    summary_by_lang = defaultdict(list)
    for summary in summaries:
        if summary.get("measured"):
            summary_by_lang[summary.get("lang_group")].append(summary)
    lines.append(
        "| Срез | Репозиториев | Строк | Уникальных снимков | Своих файлов (сумма по снимкам) | Своих строк (сумма) | Тестовых файлов (C29) | Исключено путей | Снимков с unmeasured | Отдельных unmeasured файлов | TS fallback |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for lang_group in ("python", "ts_js"):
        group_summaries = summary_by_lang.get(lang_group, [])
        covs = [s.get("coverage") for s in group_summaries if s.get("coverage")]
        row_count = sum(1 for r in rows if r["lang_group"] == lang_group)
        lines.append(
            "| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
                lang_group, len(group_summaries), row_count,
                sum(c["snapshots"] for c in covs),
                sum(c["eligible_own_files_sum"] for c in covs),
                sum(c["eligible_own_loc_sum"] for c in covs),
                sum(c["test_files_scanned_sum"] for c in covs),
                sum(sum(c["excluded_files_by_language"].values()) for c in covs),
                sum(c["incomplete_snapshots"] for c in covs),
                len({item["file"] for c in covs for item in c["unmeasured_files"]}),
                sum(c["ts_ast_fallback_by_reason"].get("invalid_syntax", 0)
                    + c["ts_ast_fallback_by_reason"].get("parse_error", 0)
                    + c["ts_ast_fallback_by_reason"].get("exception", 0)
                    + c["ts_ast_fallback_by_reason"].get("unavailable", 0)
                    for c in covs),
            )
        )
    lines.append("")
    lines.append(
        "Покрытие по карточкам (сумма по уникальным снимкам всех измеренных репозиториев):"
    )
    lines.append("")
    lines.append("| Карточка | Opportunities | Confirmed | Candidate | Unclear | Clean |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    card_sums = {card: {"opportunities": 0, "confirmed": 0, "candidate": 0,
                        "unclear": 0, "clean": 0} for card in CARDS}
    for summary in summaries:
        cov = summary.get("coverage") if summary.get("measured") else None
        if not cov:
            continue
        for card in CARDS:
            slot = cov["per_card"].get(card, {})
            for key in card_sums[card]:
                card_sums[card][key] += int(slot.get(key, 0))
    for card in CARDS:
        slot = card_sums[card]
        lines.append(
            f"| `{card}` | {slot['opportunities']} | {slot['confirmed']} | "
            f"{slot['candidate']} | {slot['unclear']} | {slot['clean']} |"
        )
    lines.append("")
    lines.append("Неизмеренные файлы clean-contour (уникальные пути, все снимки):")
    lines.append("")
    unmeasured: dict[tuple, int] = defaultdict(int)
    for summary in summaries:
        cov = summary.get("coverage") if summary.get("measured") else None
        if not cov:
            continue
        for item in cov["unmeasured_files"]:
            unmeasured[(summary["full_name"], item["file"], item["language"],
                        item["reason"])] += int(item["occurrences"])
    if unmeasured:
        lines.append("| Репозиторий | Файл | Язык | Причина | Снимков |")
        lines.append("|---|---|---|---|---:|")
        for (full_name, file, language, reason), count in sorted(unmeasured.items()):
            lines.append(f"| `{full_name}` | `{file}` | {language} | `{reason}` | {count} |")
    else:
        lines.append("Нет записей `unmeasured` в снимках.")
    lines.append("")
    cpp_text = ", ".join(
        f"`{item['full_name']}` ({item['rows']} строк)" for item in meta["repos_unmeasured"]
    )
    lines.append(
        "Неизмеренные репозитории маршрута: C++ — " + (cpp_text or "нет") +
        ". Языки Go/Kotlin/C# в выборке отсутствуют."
    )
    lines.append("")
    fallbacks: dict[tuple, int] = defaultdict(int)
    for summary in summaries:
        cov = summary.get("coverage") if summary.get("measured") else None
        if not cov:
            continue
        for item in cov.get("ts_ast_fallback_files", []):
            fallbacks[(summary["full_name"], item["file"], item["reason"],
                       item["detail"])] += int(item["occurrences"])
    if fallbacks:
        lines.append("Fallback TypeScript AST на лексический путь:")
        lines.append("")
        lines.append("| Репозиторий | Файл | Причина | Деталь | Снимков |")
        lines.append("|---|---|---|---|---:|")
        for (full_name, file, reason, detail), count in sorted(fallbacks.items()):
            lines.append(
                f"| `{full_name}` | `{file}` | `{reason}` | `{detail}` | {count} |"
            )
        lines.append("")
    lines.append("## Частота, связь и отбор (Python-срез, основной)")
    lines.append("")
    lines.append(
        "Срез: 40 python-репозиториев, строк выборки 1096; подтверждённые находки "
        "из `.py`, полевая точность подтверждённых 0,80 (#41). Присутствие вида — "
        "≥1 подтверждённая находка в файлах, изменённых коммитом, в снимке родителя; "
        "для трёх видов пилота — замороженные колонки `local_*`."
    )
    lines.append("")
    lines.extend(_metrics_table(py_rows, py_metrics, py_matrix, py_complexity,
                                details, selected, "Карточки Python-среза"))
    lines.append("")
    lines.append(
        f"Порог |r| < {GATE:.2f} прошли {len(passing)} карточек: "
        + (", ".join(f"`{c}`" for c in passing) if passing else "нет") +
        ". Отобраны (не более 5, с попарным порогом): " +
        (", ".join(f"`{c}`" for c in selected) if selected else "нет") + "."
    )
    if len(selected) < 3:
        lines.append(
            "Прошедших порог меньше трёх: порог после просмотра исходов не менялся."
        )
    lines.append("")
    lines.append("Матрица корреляции присутствия (Python-срез, все виды пилота и карточки):")
    lines.append("")
    lines.extend(_corr_table(py_rows, py_matrix))
    lines.append("")
    lines.append(
        "Корреляция с `log1p(touched_loc)` (Python-срез): "
        + ", ".join(f"`{kind}` {_fmt_num(py_complexity[kind])}"
                    for kind in [*PILOT_KINDS, *CARDS])
        + "."
    )
    lines.append("")
    lines.append("## Частота, связь и исходы (TypeScript-срез, отдельно)")
    lines.append("")
    lines.append(
        "Срез: 40 ts_js-репозиториев, строк выборки 1220; подтверждённые находки "
        "из `.ts/.tsx/.js/.jsx`, полевая точность подтверждённых 0,43 (#41). "
        "В отбор видов не входит."
    )
    lines.append("")
    lines.extend(_metrics_table(ts_rows, ts_metrics, ts_matrix, ts_complexity,
                                None, [], "Карточки TypeScript-среза"))
    lines.append("")
    lines.append("Матрица корреляции присутствия (TypeScript-срез):")
    lines.append("")
    lines.extend(_corr_table(ts_rows, ts_matrix))
    lines.append("")
    lines.append(
        "Корреляция с `log1p(touched_loc)` (TypeScript-срез): "
        + ", ".join(f"`{kind}` {_fmt_num(ts_complexity[kind])}"
                    for kind in [*PILOT_KINDS, *CARDS])
        + "."
    )
    lines.append("")
    lines.append("## Исходы по видам (Python-срез)")
    lines.append("")
    lines.append(
        "`new`, `removed` — `added`/`removed` из `compare_findings` по ключу "
        "`(card, file, symbol, detail_key)` (ключа не было в снимке родителя); "
        "`touched` — старая подтверждённая находка, ключ которой есть после коммита, "
        "а диапазон охватывающего символа в файле родителя задет добавленной строкой. "
        "`moved` — совпавший ключ с другой строкой; `new_all`/`removed_all` включают "
        "`candidate` и `unclear`."
    )
    lines.append("")
    lines.append(
        "| Карточка | `new` | `removed` | `net` | `touched` | `moved` | `changed` | "
        "`new_all` | `removed_all` | `new` на 1000 строк |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for card in CARDS:
        m = py_metrics[card]
        lines.append(
            f"| `{card}` | {m['new_confirmed']} | {m['removed_confirmed']} | "
            f"{m['new_confirmed'] - m['removed_confirmed']} | {m['touched_confirmed']} | "
            f"{m['moved_confirmed']} | {m['changed_confirmed']} | {m['new_all']} | "
            f"{m['removed_all']} | {_fmt_num(m['new_per_1000'], 2)} |"
        )
    lines.append("")
    lines.append(
        f"Добавлено своих строк в Python-срезе: {sum(int(r['added_own_lines']) for r in py_rows)}; "
        f"в TypeScript-срезе: {sum(int(r['added_own_lines']) for r in ts_rows)}."
    )
    lines.append("")
    lines.append("### Отобранные виды по ролям (Python-срез)")
    lines.append("")
    for card in selected:
        lines.append(f"`{card}`")
        lines.append("")
        lines.append("| Роль | Коммитов | Добавлено строк | `new` | `removed` | `touched` | `new` на 1000 строк |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|")
        for role_row in _role_outcomes(py_rows, card):
            lines.append("| " + " | ".join(role_row) + " |")
        lines.append("")
    lines.append("## Исходы по видам (TypeScript-срез, отдельно)")
    lines.append("")
    lines.append(
        "| Карточка | `new` | `removed` | `net` | `touched` | `moved` | `changed` | "
        "`new_all` | `removed_all` | `new` на 1000 строк |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for card in CARDS:
        m = ts_metrics[card]
        lines.append(
            f"| `{card}` | {m['new_confirmed']} | {m['removed_confirmed']} | "
            f"{m['new_confirmed'] - m['removed_confirmed']} | {m['touched_confirmed']} | "
            f"{m['moved_confirmed']} | {m['changed_confirmed']} | {m['new_all']} | "
            f"{m['removed_all']} | {_fmt_num(m['new_per_1000'], 2)} |"
        )
    lines.append("")
    lines.append("### Отобранные виды по ролям (TypeScript-срез)")
    lines.append("")
    for card in selected:
        lines.append(f"`{card}`")
        lines.append("")
        lines.append("| Роль | Коммитов | Добавлено строк | `new` | `removed` | `touched` | `new` на 1000 строк |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|")
        for role_row in _role_outcomes(ts_rows, card):
            lines.append("| " + " | ".join(role_row) + " |")
        lines.append("")
    lines.append("## События и происхождение находок")
    lines.append("")
    lines.append(
        f"Артефакт событий `reports/mimicry/debt_kinds_events_2026-12-19.jsonl.gz` "
        f"содержит {sum(events_count.values())} записей `new`/`removed`/`touched` с "
        "полными полями clean-contour `finding` (`card`, `file`, `line`, `symbol`, "
        "`verdict`, `status`, `method`, `method_version`, `evidence`, `detail_key`), "
        "а также `repo_id`, `sha`, `attribution_role`, `outcome`. Сводка событий: "
        + ", ".join(f"`{key}`={value}" for key, value in sorted(events_count.items()))
        + "."
    )
    lines.append("")
    lines.append("## Ограничения")
    lines.append("")
    lines.append(
        "- Анализ счётов и корреляций — описательный, по замороженной выборке пилота; "
        "контраст грязный/чистый и модель #012 в #007 не считались."
    )
    lines.append(
        "- Полевая точность карточек по отдельности не переоценена: в #41 подтверждённая "
        "точность измерена по языкам (Python 0,80, TypeScript 0,43) на малой выборке; "
        "TypeScript вынесен в отдельный срез."
    )
    lines.append(
        "- `touched` определён через диапазон охватывающего символа в AST родителя "
        "(для `<module>` — строка находки); `evidence_audit` не хранит диапазон блока."
    )
    lines.append(
        "- Присутствие видов пилота взято из замороженных колонок `local_*` #001; "
        "присутствие карточек — из снимка родителя."
    )
    lines.append(
        "- Отбор и корреляции считаны по всем строкам выборки (включая `human_proxy`): "
        "1096 строк Python и 1220 строк TypeScript; исходы по ролям приведены отдельно, "
        "сравнение с людьми не выполнялось."
    )
    lines.append(
        "- В подтверждённых находках нет C29 ни в одном срезе (только `candidate` 58) "
        "и нет C9 в TypeScript (лексический путь даёт `candidate`, `new_all` 32); "
        "в отбор эти карточки не попали."
    )
    lines.append("")
    return "\n".join(lines)


def cmd_report(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir)
    meta = json.loads((work_dir / "meta.json").read_text(encoding="utf-8"))
    summaries = [json.loads(line) for line in
                 (work_dir / "repo_summaries.jsonl").read_text(encoding="utf-8").splitlines()
                 if line.strip()]
    rows = [json.loads(line) for line in
            (work_dir / "records.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()]
    export_rows = _read_export(Path(args.export)) if args.export else _read_export(
        Path(meta["export"]))
    events_count: dict[str, int] = defaultdict(int)
    events_path = work_dir / "events.jsonl"
    if events_path.exists():
        with events_path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                event = json.loads(line)
                key = f"{event['outcome']}:{event.get('status')}"
                events_count[key] += 1
    report = _render_report(meta, summaries, rows, events_count, export_rows)
    out_md = Path(args.out_md) if args.out_md else work_dir / "report.md"
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(report, encoding="utf-8")
    if args.out_coverage:
        coverage = {
            "meta": meta,
            "repos": [
                {k: v for k, v in s.items() if k != "coverage"}
                | {"coverage": s.get("coverage")}
                for s in summaries
            ],
            "events": dict(sorted(events_count.items())),
        }
        Path(args.out_coverage).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out_coverage).write_text(
            json.dumps(coverage, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")
    if args.out_rows_csv:
        field_names = [
            "repo_id", "full_name", "lang_group", "sha", "committed_at",
            "attribution_kind", "attribution_role", "added_own_lines",
            "touched_loc", "touched_files", "local_swallowed_error",
            "local_deep_if", "local_dep_cycle",
        ]
        for card in CARDS:
            field_names.append(f"presence_{card}")
        for card in CARDS:
            for key in ("new_confirmed", "removed_confirmed", "touched_confirmed",
                        "moved_confirmed", "changed_confirmed", "parent_confirmed",
                        "parent_touched_confirmed", "new_all", "removed_all"):
                field_names.append(f"{card}_{key}")
        out_csv = Path(args.out_rows_csv)
        out_csv.parent.mkdir(parents=True, exist_ok=True)
        with out_csv.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=field_names)
            writer.writeheader()
            for row in sorted(rows, key=lambda r: (int(r["repo_id"]), r["committed_at"], r["sha"])):
                flat = {key: row[key] for key in field_names[:13]}
                for card in CARDS:
                    flat[f"presence_{card}"] = row["presence"][card]
                for card in CARDS:
                    for key in ("new_confirmed", "removed_confirmed", "touched_confirmed",
                                "moved_confirmed", "changed_confirmed", "parent_confirmed",
                                "parent_touched_confirmed", "new_all", "removed_all"):
                        flat[f"{card}_{key}"] = row["cards"][card][key]
                writer.writerow(flat)
    if args.out_events_gz and events_path.exists():
        out_gz = Path(args.out_events_gz)
        out_gz.parent.mkdir(parents=True, exist_ok=True)
        with events_path.open("rb") as src, gzip.open(out_gz, "wb") as dst:
            dst.write(src.read())
    print(json.dumps({"report": str(out_md), "rows": len(rows),
                      "events": sum(events_count.values())}, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("scan")
    p.add_argument("--clean-contour", default=str(DEFAULT_CLEAN_CONTOUR))
    p.add_argument("--cache-repos", default=str(DEFAULT_CACHE_REPOS))
    p.add_argument("--export", default=str(DEFAULT_EXPORT))
    p.add_argument("--repos", default=str(DEFAULT_REPOS))
    p.add_argument("--work-dir", default=str(DEFAULT_WORK_DIR))
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--timeout", type=int, default=600)
    p.set_defaults(func=cmd_scan)
    p = sub.add_parser("report")
    p.add_argument("--work-dir", default=str(DEFAULT_WORK_DIR))
    p.add_argument("--export", default=None)
    p.add_argument("--out-md", default=None)
    p.add_argument("--out-coverage", default=None)
    p.add_argument("--out-rows-csv", default=None)
    p.add_argument("--out-events-gz", default=None)
    p.set_defaults(func=cmd_report)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
