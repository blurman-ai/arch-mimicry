#!/usr/bin/env python3
"""Pilot #027: Java catch kinds on 10 frozen repositories.

Subcommands:
  analyze       compute doses/new occurrences on 143 model rows, HEAD frequency,
                raw event contrast and descriptive #018 FE (only if dose varies);
                writes row/HEAD CSV, summary JSON and the Jev candidate pools.
  jev-build     build the Jev sheet and exact prompts from the candidate pools.
  jev-label     label the sheet with jev-1.16 through OpenCode Go (cached).
  jev-summary   summarize Jev agreement and controls into JSON.

The clone cache and catalog are read-only; git runs with lazy fetch disabled.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import posixpath
import random
import re
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
SRC = ROOT / "src"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import fit_mimicry as fm  # noqa: E402
import jev_prefilter as jp  # noqa: E402
import wave1_canonical as wc  # noqa: E402
import within_repo_analysis as wra  # noqa: E402
from archmimicry import git_ops  # noqa: E402
from archmimicry.commits import RevFiles  # noqa: E402
from archmimicry.config import Config, load_config  # noqa: E402
from archmimicry.owncode import (  # noqa: E402
    Category, classify_file, non_code_segments_for_diff,
)
from archmimicry.parsing import (  # noqa: E402
    JAVA_BROAD_CATCH_TYPES, _catch_enclosing_block, _contains_throw,
    _java_catch_type_names, _parser_for,
)

TASK = "027"
NEW_KINDS = ("caught_not_rethrown", "broad_catch")
OLD_KINDS = ("swallowed_error", "deep_if")
ALL_KINDS = OLD_KINDS + NEW_KINDS
KIND_ATTR = {
    "swallowed_error": "swallowed",
    "deep_if": "deep_if",
    "caught_not_rethrown": "caught_not_rethrown",
    "broad_catch": "broad_catch",
}
SEED = 20261227
PILOT_REPOS = (
    ("1200527426", "HUFS-Capstone-Project/backend"),
    ("1452572794", "iamakhileshmishra/StudentBook"),
    ("1426611043", "aliakay/TroiaOS-Launcher"),
    ("1291644417", "Cheapguy/hfmp-ykt-public"),
    ("1401848619", "martiaaguilera/quantarun"),
    ("1290247011", "restxop/restxop"),
    ("1412191675", "BozhidarBoyadzhiev/TiP"),
    ("1290118740", "kaifuu/kaidata"),
    ("1058916159", "Manu-code-all/Medicity"),
    ("1205657564", "Yitin-tsai/eap-order"),
)
PILOT_IDS = {repo_id for repo_id, _ in PILOT_REPOS}
PILOT_NAMES = dict(PILOT_REPOS)
CARD_IDS = {"caught_not_rethrown": "K4", "broad_catch": "K5"}
CARD_KINDS = {card: kind for kind, card in CARD_IDS.items()}
DEFAULT_CARDS = ROOT / "docs" / "research" / "jev_kind_cards_java_027.md"
DEFAULT_PREFIX = "data/mimicry/java_catch_kinds_pilot_2026-12-20"
DEFAULT_WORK = "tmp/wave8_027"
DEFAULT_CACHE = "/home/localadm/projects/arch-mimicry/tmp/wave7_026/cache/repos"
DEFAULT_CATALOG = "/home/localadm/projects/arch-mimicry/tmp/wave7_026/catalog.sqlite"
DEFAULT_CANONICAL = (
    "data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv"
)
DEFAULT_PARSER_CHECK = (
    "data/mimicry/java_random_extended_2026-12-20_parser_check.csv"
)
DEFAULT_CONFIG = "configs/java_random_026.yaml"
REQUIRED_CARD_SECTIONS = (
    "**Search:**", "**Questions", "**Dirty if:**", "**Does not count:**",
    "**Dirty:**", "**Clean:**",
)
ROW_COLUMNS = [
    "repo_id", "full_name", "sha", "committed_at", "added_own_lines",
    "files_touched", "touched_loc",
    "density_caught_not_rethrown", "density_broad_catch",
    "flag_caught_not_rethrown", "flag_broad_catch",
    "new_gross_caught_not_rethrown", "new_gross_broad_catch",
    "check_new_gross_swallowed_error", "check_new_gross_deep_if",
    "touched_parent_loc",
]
HEAD_COLUMNS = [
    "repo_id", "full_name", "head_sha", "own_files", "own_loc",
    "caught_not_rethrown", "broad_catch",
    "caught_not_rethrown_per_kloc", "broad_catch_per_kloc",
]
SHEET_COLUMNS = [
    "annotation_id", "stratum", "kind", "seed", "repo_id", "full_name", "sha",
    "parent_sha", "committed_at", "attribution_role", "language", "path",
    "line", "block_line", "block_end_line", "detail", "fingerprint",
    "model_provider", "model_name", "model_label", "model_score",
    "model_p_clean", "model_p_unclear", "prompt_sha256", "comment",
]


class PilotError(RuntimeError):
    """Input data or frozen rule does not allow the pilot step."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _write_csv(path: Path, columns: Sequence[str], rows: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(columns), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row.get(column, "") for column in columns})


# ----------------------------------------------------------------- Cards

def load_java_cards(path: Path = DEFAULT_CARDS) -> jp.Cards:
    text = Path(path).read_text(encoding="utf-8")
    lines = text.splitlines()
    procedure_lines: list[str] = []
    inside = False
    for line in lines:
        if line.strip() == "## Procedure":
            inside = True
            continue
        if inside and line.strip() == "---":
            break
        if inside:
            procedure_lines.append(line)
    if not "".join(procedure_lines).strip():
        raise PilotError(f"{path}: no '## Procedure' section")
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        match = re.match(r"^## ([A-Z]\d+)\. ", line)
        if match:
            card = match.group(1)
            if card in blocks:
                raise PilotError(f"{path}: card {card} is declared twice")
            current = card
            blocks[card] = [line]
        elif line.startswith("## "):
            current = None
        elif current is not None:
            blocks[current].append(line)
    if set(blocks) != set(CARD_IDS.values()):
        raise PilotError(
            f"{path}: cards {sorted(blocks)} != expected {sorted(CARD_IDS.values())}")
    cards: dict[str, str] = {}
    for kind, card_id in CARD_IDS.items():
        body = "\n".join(blocks[card_id]).strip()
        missing = [section for section in REQUIRED_CARD_SECTIONS if section not in body]
        if missing:
            raise PilotError(
                f"{path}: card {card_id} lacks sections: {', '.join(missing)}")
        dirty = body[body.find("**Dirty:**"):body.find("**Clean:**")]
        clean = body[body.find("**Clean:**"):]
        if "```java" not in dirty or "```java" not in clean:
            raise PilotError(f"{path}: card {card_id} lacks Java examples")
        declared = re.search(r"\*\*Kind:\*\*\s*`([^`]+)`", body)
        if declared is None or declared.group(1) != kind:
            raise PilotError(f"{path}: card {card_id} kind mismatch")
        cards[kind] = body
    return jp.Cards(
        "\n".join(procedure_lines).strip(), cards,
        hashlib.sha256(text.encode("utf-8")).hexdigest()[:12],
    )


# ------------------------------------------------------------- Git helpers

def _diff_added(repo: Path, sha: str, timeout: int) -> dict[str, set[int]]:
    specs = git_ops._pathspecs(
        [".java"], non_code_segments_for_diff(),
    )
    text = git_ops.run_git_text(
        ["diff", "--no-color", "--no-renames", "--unified=0", f"{sha}^", sha,
         "--", *specs],
        repo, timeout, lazy_fetch=False,
    )
    return git_ops._parse_unified_zero(text).added


def _own_diff_text(repo: Path, parent: str, sha: str, paths: list[str],
                   timeout: int, limit: int = jp.MAX_DIFF_CHARS) -> str:
    if not paths:
        return ""
    text = git_ops.run_git_text(
        ["diff", "--no-color", "--no-renames", "-U2", parent, sha, "--", *paths[:40]],
        repo, timeout, lazy_fetch=False,
    )
    text = jp.EMAIL_RE.sub("<email>", text)
    if len(text) > limit:
        text = text[:limit] + "\n[... diff truncated ...]"
    return text


# ---------------------------------------------------------- Revision analysis

class RepoAnalyzer:
    def __init__(self, repo_dir: Path, cfg: Config, full_name: str, timeout: int):
        self.repo_dir = repo_dir
        self.cfg = cfg
        self.full_name = full_name
        self.timeout = timeout
        self.revfiles = RevFiles(
            repo_dir, cfg, full_name, "java", timeout,
            non_code_segments_for_diff(), lazy_fetch=False,
        )
        self._cache: dict[str, dict[str, Any]] = {}

    def analyze(self, rev: str) -> dict[str, Any]:
        if rev in self._cache:
            return self._cache[rev]
        blobs = self.revfiles.own_blobs(rev)
        self.revfiles.ensure_contents(list(blobs.values()))
        counters = {kind: Counter() for kind in ALL_KINDS}
        occurrences: dict[str, list[dict[str, Any]]] = {kind: [] for kind in NEW_KINDS}
        missing_blobs = 0
        for path in sorted(blobs):
            parsed = self.revfiles.parsed_blob(path, blobs[path])
            if parsed is None:
                missing_blobs += 1
                continue
            for kind in ALL_KINDS:
                for occ in getattr(parsed, KIND_ATTR[kind]):
                    counters[kind][occ.fingerprint] += 1
                    if kind in NEW_KINDS:
                        occurrences[kind].append({
                            "path": path,
                            "language": parsed.language,
                            "end_line": occ.end_line,
                            "line": occ.line,
                            "block_line": occ.block_line,
                            "block_end_line": occ.block_end_line,
                            "detail": occ.detail,
                            "fingerprint": occ.fingerprint,
                        })
        result = {
            "counters": counters, "occurrences": occurrences,
            "blobs": blobs, "missing_blobs": missing_blobs,
        }
        self._cache[rev] = result
        return result


def _select_new_occurrences(
    kind: str,
    post: list[dict[str, Any]],
    pre_counter: Counter[str],
    post_counter: Counter[str],
    added_by_file: dict[str, set[int]],
) -> list[dict[str, Any]]:
    diff_counts = post_counter - pre_counter
    total = sum(diff_counts.values())
    selected: list[dict[str, Any]] = []
    for fingerprint in sorted(diff_counts):
        needed = diff_counts[fingerprint]
        matches = [occ for occ in post if occ["fingerprint"] == fingerprint]
        matches.sort(key=lambda occ: (
            0 if any(
                int(occ["line"]) <= n <= int(occ.get("end_line", occ["line"]))
                for n in added_by_file.get(occ["path"], set())
            ) else 1,
            occ["path"], int(occ["line"]), int(occ["block_line"]),
            occ["detail"],
        ))
        if len(matches) < needed:
            raise PilotError(
                f"new occurrence selection underflow for {kind}: {fingerprint}")
        selected.extend(matches[:needed])
    if len(selected) != total:
        raise PilotError(f"new occurrence selection mismatch for {kind}")
    return selected


def _control_catches(
    analyzer: RepoAnalyzer, rev: str, added_by_file: dict[str, set[int]],
) -> list[dict[str, Any]]:
    own = analyzer.revfiles.own_blobs(rev)
    out: list[dict[str, Any]] = []
    for path in sorted(added_by_file):
        if path not in own:
            continue
        added = added_by_file[path]
        if not added:
            continue
        text = analyzer.revfiles.content(rev, path)
        if text is None:
            continue
        tree = _parser_for("java").parse(text.encode("utf-8", errors="replace"))
        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            if node.type == "catch_clause":
                body = node.child_by_field_name("body")
                if body is None:
                    for child in node.named_children:
                        if child.type == "block":
                            body = child
                            break
                if body is not None and _contains_throw(body):
                    types = _java_catch_type_names(node)
                    if types and not any(t in JAVA_BROAD_CATCH_TYPES for t in types):
                        line = node.start_point[0] + 1
                        end_line = node.end_point[0] + 1
                        if any(line <= n <= end_line for n in added):
                            block = _catch_enclosing_block(node)
                            fingerprint = hashlib.sha256(
                                f"control\n{path}\n{line}\n{end_line}".encode("utf-8")
                            ).hexdigest()
                            out.append({
                                "path": path,
                                "language": "java",
                                "line": line,
                                "block_line": block.start_point[0] + 1,
                                "block_end_line": block.end_point[0] + 1,
                                "detail": "throw_narrow",
                                "fingerprint": fingerprint,
                            })
            stack.extend(node.named_children)
    return out


def _touched_files_from_catalog(
    catalog: Path, repo_id: str, sha: str,
) -> list[str]:
    conn = sqlite3.connect(f"file:{catalog}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "SELECT diff_meta_json FROM commit_samples WHERE repo_id = ? AND sha = ?",
            (int(repo_id), sha),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise PilotError(f"commit_samples missing {repo_id}/{sha}")
    meta = json.loads(row[0]) if isinstance(row[0], str) else row[0]
    files = meta.get("touched_files")
    if not isinstance(files, list):
        raise PilotError(f"commit_samples {repo_id}/{sha}: no touched_files")
    return [str(item) for item in files]


def _nonempty_lines(text: str | None) -> int:
    if text is None:
        return 0
    return sum(1 for line in text.splitlines() if line.strip())


def _candidate_key(candidate: dict[str, Any], ordinal: int = 0) -> str:
    return (
        f"{candidate['repo_id']}:{candidate['sha']}:{candidate['path']}:"
        f"{candidate['line']}:{candidate['block_line']}:{candidate['detail']}:"
        f"{candidate['fingerprint']}:{ordinal}"
    )


def _sort_hash(prefix: str, key: str) -> str:
    return hashlib.sha256(f"{prefix}:{key}".encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ Analyze

def _fit_single_kind_fe(rows: Sequence[dict[str, Any]], kind: str,
                        bootstrap: int = 1000, seed: int = 20261219) -> dict[str, Any]:
    try:
        y, x, names, offset, repos = fm._build_design(
            rows, [f"new_gross_{kind}"],
            [(f"density_{kind}", (f"density_{kind}",))],
            include_covariates=True,
        )
        x_no_int = [row[1:] for row in x]
        names_no_int = tuple(names[1:])
        fit = wra.fit_conditional_poisson_design(
            y, x_no_int, names_no_int, offset, repos)
        beta = fit.coefficient(f"density_{kind}")
    except Exception as exc:  # descriptive model only; record why unavailable
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}
    result: dict[str, Any] = {
        "available": True, "n_obs": fit.n_obs, "n_repos": len(set(repos)),
        "effective_repos": fit.n_effective_repos, "events": int(fit.events),
        "beta": beta, "rr_per_log1p": math.exp(beta), "converged": fit.converged,
        "bootstrap_replicates": bootstrap, "bootstrap_seed": seed,
        "verdict": None,
    }
    grouped: dict[str, list[int]] = defaultdict(list)
    for index, repo in enumerate(repos):
        grouped[repo].append(index)
    repo_order = sorted(grouped)
    groups = [
        ([y[i] for i in grouped[r]], [x_no_int[i] for i in grouped[r]],
         [offset[i] for i in grouped[r]])
        for r in repo_order
    ]
    rng = random.Random(seed)
    betas: list[float] = []
    failures = 0
    for draw in range(bootstrap):
        chosen = [rng.randrange(len(groups)) for _ in groups]
        by: list[float] = []
        bx: list[list[float]] = []
        bo: list[float] = []
        br: list[str] = []
        for copy_idx, block_idx in enumerate(chosen):
            gy, gx, go = groups[block_idx]
            new_id = f"{repo_order[block_idx]}#{draw}_{copy_idx}"
            by.extend(gy)
            bx.extend(gx)
            bo.extend(go)
            br.extend([new_id] * len(gy))
        try:
            bfit = wra.fit_conditional_poisson_design(
                by, bx, names_no_int, bo, br)
            betas.append(bfit.coefficient(f"density_{kind}"))
        except Exception:
            failures += 1
    result["bootstrap_failures"] = failures
    if failures / bootstrap <= 0.025 and len(betas) >= 2:
        values = sorted(betas)
        lo = values[int(0.025 * (len(values) - 1))]
        hi = values[int(0.975 * (len(values) - 1))]
        result["ci_rr_per_log1p"] = [math.exp(lo), math.exp(hi)]
    else:
        result["ci_rr_per_log1p"] = None
    return result


def cmd_analyze(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.config))
    timeout = cfg.limits.git_timeout_seconds
    cache = Path(args.cache)
    catalog = Path(args.catalog)
    prefix = Path(args.prefix)
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    canonical_path = Path(args.canonical)
    parser_check_path = Path(args.parser_check)
    canonical_rows = _read_csv(canonical_path)
    parser_rows = {row["repo_id"]: row for row in _read_csv(parser_check_path)}
    model_rows = [
        row for row in canonical_rows
        if row["repo_id"] in PILOT_IDS
        and row["attribution_role"] == "direct_agent"
        and int(float(row["touched_loc"])) > 0
    ]
    model_rows.sort(key=lambda r: (int(r["repo_id"]), r["committed_at"], r["sha"]))
    if len(model_rows) != 143 or {r["repo_id"] for r in model_rows} != PILOT_IDS:
        raise PilotError(
            f"pilot model rows {len(model_rows)} / "
            f"{len({r['repo_id'] for r in model_rows})} != 143 / 10")
    for repo_id in PILOT_IDS:
        if repo_id not in parser_rows:
            raise PilotError(f"parser check missing repo {repo_id}")
        if parser_rows[repo_id]["full_name"] != PILOT_NAMES[repo_id]:
            raise PilotError(f"repo name mismatch for {repo_id}")

    analyzers: dict[str, RepoAnalyzer] = {}
    rows_out: list[dict[str, Any]] = []
    candidate_pools: dict[str, list[dict[str, Any]]] = {
        **{kind: [] for kind in NEW_KINDS}, "control": [],
    }
    validation = {
        "touched_loc_mismatches": [],
        "old_new_gross_mismatches": [],
        "missing_own_blobs": [],
    }
    for row in model_rows:
        repo_id = row["repo_id"]
        full_name = row["full_name"]
        sha = row["sha"]
        repo_dir = cache / repo_id
        if not repo_dir.exists():
            raise PilotError(f"clone missing: {repo_dir}")
        analyzer = analyzers.get(repo_id)
        if analyzer is None:
            analyzer = RepoAnalyzer(repo_dir, cfg, full_name, timeout)
            analyzers[repo_id] = analyzer
        parent = wc._first_parent(repo_dir, sha, timeout)
        pre = analyzer.analyze(parent)
        post = analyzer.analyze(sha)
        added_by_file = _diff_added(repo_dir, sha, timeout)
        touched = _touched_files_from_catalog(catalog, repo_id, sha)
        # touched parent LOC validation and density counts
        touched_parent = set()
        touched_parent_loc = 0
        for path in touched:
            parent_text = analyzer.revfiles.content(parent, path)
            if parent_text is None:
                continue
            if path not in analyzer.revfiles.own_blobs(parent):
                continue
            touched_parent.add(path)
            touched_parent_loc += _nonempty_lines(parent_text)
        touched_loc = int(float(row["touched_loc"]))
        if touched_parent_loc != touched_loc:
            validation["touched_loc_mismatches"].append({
                "repo_id": repo_id, "sha": sha,
                "computed": touched_parent_loc, "csv": touched_loc,
            })
        # new_gross and occurrence counts
        densities = {}
        new_gross = {}
        for kind in NEW_KINDS:
            diff_counts = post["counters"][kind] - pre["counters"][kind]
            new_count = sum(diff_counts.values())
            new_gross[kind] = new_count
            occ_touched = sum(
                1 for occ in pre["occurrences"][kind]
                if occ["path"] in touched_parent
            )
            densities[kind] = 1000.0 * occ_touched / touched_loc if touched_loc > 0 else 0.0
        old_sw = sum((post["counters"]["swallowed_error"]
                      - pre["counters"]["swallowed_error"]).values())
        old_deep = sum((post["counters"]["deep_if"]
                        - pre["counters"]["deep_if"]).values())
        if old_sw != int(float(row["new_gross_swallowed_error"])) or \
                old_deep != int(float(row["new_gross_deep_if"])):
            validation["old_new_gross_mismatches"].append({
                "repo_id": repo_id, "sha": sha,
                "computed": [old_sw, old_deep],
                "csv": [int(float(row["new_gross_swallowed_error"])),
                        int(float(row["new_gross_deep_if"]))],
            })
        if pre["missing_blobs"] or post["missing_blobs"]:
            validation["missing_own_blobs"].append({
                "repo_id": repo_id, "sha": sha,
                "parent": pre["missing_blobs"], "post": post["missing_blobs"],
            })
        rows_out.append({
            "repo_id": repo_id,
            "full_name": full_name,
            "sha": sha,
            "committed_at": row["committed_at"],
            "added_own_lines": int(float(row["added_own_lines"])),
            "files_touched": int(float(row["files_touched"])),
            "touched_loc": touched_loc,
            "density_caught_not_rethrown": densities["caught_not_rethrown"],
            "density_broad_catch": densities["broad_catch"],
            "flag_caught_not_rethrown": int(densities["caught_not_rethrown"] > 0),
            "flag_broad_catch": int(densities["broad_catch"] > 0),
            "new_gross_caught_not_rethrown": new_gross["caught_not_rethrown"],
            "new_gross_broad_catch": new_gross["broad_catch"],
            "check_new_gross_swallowed_error": old_sw,
            "check_new_gross_deep_if": old_deep,
            "touched_parent_loc": touched_parent_loc,
        })
        # candidate pools for Jev
        for kind in NEW_KINDS:
            selected = _select_new_occurrences(
                kind, post["occurrences"][kind],
                pre["counters"][kind], post["counters"][kind], added_by_file,
            )
            if len(selected) != new_gross[kind]:
                raise PilotError(f"candidate count mismatch {repo_id}/{sha}/{kind}")
            for ordinal, occ in enumerate(selected):
                candidate = {
                    "stratum": kind,
                    "kind": kind,
                    "repo_id": repo_id,
                    "full_name": full_name,
                    "sha": sha,
                    "parent_sha": parent,
                    "committed_at": row["committed_at"],
                    "attribution_role": row["attribution_role"],
                    **occ,
                }
                candidate["key"] = _candidate_key(candidate, ordinal)
                candidate_pools[kind].append(candidate)
        controls = _control_catches(analyzer, sha, added_by_file)
        for ordinal, occ in enumerate(controls):
            candidate = {
                "stratum": "control",
                "kind": "control",
                "repo_id": repo_id,
                "full_name": full_name,
                "sha": sha,
                "parent_sha": parent,
                "committed_at": row["committed_at"],
                "attribution_role": row["attribution_role"],
                **occ,
            }
            candidate["key"] = _candidate_key(candidate, ordinal)
            candidate_pools["control"].append(candidate)

    # HEAD frequency: owncode classification with content (as parser_check #026),
    # so generated-content files are excluded from own files and own_loc.
    head_rows: list[dict[str, Any]] = []
    for repo_id, full_name in PILOT_REPOS:
        info = parser_rows[repo_id]
        head_sha = info["head_sha"]
        analyzer = analyzers.get(repo_id)
        repo_dir = cache / repo_id
        if analyzer is None:
            analyzer = RepoAnalyzer(repo_dir, cfg, full_name, timeout)
        own_files = 0
        own_loc = 0
        counts = {kind: 0 for kind in NEW_KINDS}
        tree_blobs = analyzer.revfiles.tree_blobs(head_sha)
        for path, blob in sorted(tree_blobs.items()):
            if not path.lower().endswith(".java"):
                continue
            text = analyzer.revfiles.content(head_sha, path)
            if text is None:
                continue
            if classify_file(cfg, full_name, path, content=text).category != Category.OWN.value:
                continue
            own_files += 1
            own_loc += _nonempty_lines(text)
            parsed = analyzer.revfiles.parsed_blob(path, blob)
            if parsed is None:
                continue
            for kind in NEW_KINDS:
                counts[kind] += len(getattr(parsed, KIND_ATTR[kind]))
        head_rows.append({
            "repo_id": repo_id,
            "full_name": full_name,
            "head_sha": head_sha,
            "own_files": own_files,
            "own_loc": own_loc,
            "caught_not_rethrown": counts["caught_not_rethrown"],
            "broad_catch": counts["broad_catch"],
            "caught_not_rethrown_per_kloc": (
                1000.0 * counts["caught_not_rethrown"] / own_loc if own_loc else 0.0),
            "broad_catch_per_kloc": (
                1000.0 * counts["broad_catch"] / own_loc if own_loc else 0.0),
        })

    # summary numbers and descriptive model
    summary: dict[str, Any] = {
        "task": TASK,
        "seed": SEED,
        "inputs": {
            "canonical": str(canonical_path),
            "canonical_sha256": _sha256(canonical_path),
            "parser_check": str(parser_check_path),
            "parser_check_sha256": _sha256(parser_check_path),
            "catalog": str(catalog),
            "cache": str(cache),
            "config": str(args.config),
        },
        "pilot_repos": [
            {"repo_id": repo_id, "full_name": full_name}
            for repo_id, full_name in PILOT_REPOS
        ],
        "rows_total": len(rows_out),
        "repos_total": len(PILOT_REPOS),
        "validation": validation,
        "pools": {kind: len(list_) for kind, list_ in candidate_pools.items()},
        "head": head_rows,
        "by_kind": {},
    }
    for kind in NEW_KINDS:
        dens_key = f"density_{kind}"
        ev_key = f"new_gross_{kind}"
        # head
        repos_with_head = sum(1 for row in head_rows if int(row[kind]) > 0)
        head_occ = sum(int(row[kind]) for row in head_rows)
        head_loc = sum(int(row["own_loc"]) for row in head_rows)
        # rows density
        dense_rows = [r for r in rows_out if float(r[dens_key]) > 0]
        # ranges per repo
        ranges = []
        for repo_id, full_name in PILOT_REPOS:
            subset = [r for r in rows_out if r["repo_id"] == repo_id]
            values = [float(r[dens_key]) for r in subset]
            ranges.append({
                "repo_id": repo_id, "full_name": full_name, "rows": len(subset),
                "min": min(values), "max": max(values), "range": max(values) - min(values),
                "rows_gt_zero": sum(1 for v in values if v > 0),
            })
        repos_range_pos = sum(1 for item in ranges if item["range"] > 0)
        # raw contrast
        pos_rows = dense_rows
        zero_rows = [r for r in rows_out if float(r[dens_key]) == 0]
        def rate(rows_subset):
            events = sum(int(r[ev_key]) for r in rows_subset)
            lines = sum(int(r["added_own_lines"]) for r in rows_subset)
            return {
                "rows": len(rows_subset), "events": events,
                "added_own_lines": lines,
                "events_per_1000_added": 1000.0 * events / lines if lines else 0.0,
            }
        pos = rate(pos_rows)
        zero = rate(zero_rows)
        raw_ratio = (
            pos["events_per_1000_added"] / zero["events_per_1000_added"]
            if zero["events_per_1000_added"] > 0 else None
        )
        model = _fit_single_kind_fe(rows_out, kind) if repos_range_pos > 0 else {
            "available": False, "skipped": "dose does not vary within repository",
        }
        summary["by_kind"][kind] = {
            "head": {
                "repos_with_any": repos_with_head,
                "occurrences": head_occ,
                "own_loc": head_loc,
                "per_kloc": 1000.0 * head_occ / head_loc if head_loc else 0.0,
            },
            "rows": {
                "density_gt_zero_rows": len(dense_rows),
                "density_gt_zero_share": len(dense_rows) / len(rows_out),
                "new_gross_events": sum(int(r[ev_key]) for r in rows_out),
                "event_rows": sum(1 for r in rows_out if int(r[ev_key]) > 0),
                "event_repos": len({r["repo_id"] for r in rows_out if int(r[ev_key]) > 0}),
            },
            "range": {
                "repos_with_range_gt_zero": repos_range_pos,
                "max_range": max((item["range"] for item in ranges), default=0.0),
                "by_repo": ranges,
            },
            "raw_contrast": {
                "exposed": pos, "unexposed": zero, "raw_rate_ratio": raw_ratio,
            },
            "model_018_descriptive": model,
            "threshold": {
                "head_ge_6_of_10": repos_with_head >= 6,
                "range_gt_zero_ge_4_of_10": repos_range_pos >= 4,
                "jev_agreement_ge_0_70_and_10_decisive": None,
                "full_recalc_opened": None,
            },
        }

    _write_csv(prefix.with_name(prefix.name + "_rows.csv"), ROW_COLUMNS, rows_out)
    _write_csv(prefix.with_name(prefix.name + "_head.csv"), HEAD_COLUMNS, head_rows)
    summary_path = prefix.with_name(prefix.name + "_summary.json")
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (work / "candidates.json").write_text(
        json.dumps(candidate_pools, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    print(json.dumps({
        "rows": len(rows_out),
        "pools": {kind: len(list_) for kind, list_ in candidate_pools.items()},
        "validation": {
            "touched_loc_mismatches": len(validation["touched_loc_mismatches"]),
            "old_new_gross_mismatches": len(validation["old_new_gross_mismatches"]),
            "missing_own_blobs": len(validation["missing_own_blobs"]),
        },
        "by_kind": {
            kind: {
                "head_repos": summary["by_kind"][kind]["head"]["repos_with_any"],
                "head_occurrences": summary["by_kind"][kind]["head"]["occurrences"],
                "density_gt_zero_rows": summary["by_kind"][kind]["rows"]["density_gt_zero_rows"],
                "range_repos": summary["by_kind"][kind]["range"]["repos_with_range_gt_zero"],
                "new_gross_events": summary["by_kind"][kind]["rows"]["new_gross_events"],
            }
            for kind in NEW_KINDS
        },
    }, ensure_ascii=False, indent=2, sort_keys=True))
    hard = (
        validation["touched_loc_mismatches"]
        or validation["old_new_gross_mismatches"]
        or validation["missing_own_blobs"]
    )
    return 2 if hard else 0


# ---------------------------------------------------------------- Jev build

def _sample_candidates(pools: dict[str, list[dict[str, Any]]],
                       per_kind: int = 20, controls: int = 10) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for kind in NEW_KINDS:
        pool = sorted(
            pools.get(kind, []),
            key=lambda item: (_sort_hash(f"{SEED}:{kind}", item["key"]), item["key"]),
        )
        selected.extend(pool[:per_kind])
    controls_sorted = sorted(
        pools.get("control", []),
        key=lambda item: (_sort_hash(f"{SEED}:control", item["key"]), item["key"]),
    )
    selected.extend(controls_sorted[:controls])
    return selected


def _material_for(repo_dir: Path, parent: str, sha: str, candidate: dict[str, Any],
                  timeout: int) -> jp.Material:
    cfg = load_config(Path(DEFAULT_CONFIG))
    revfiles = RevFiles(
        repo_dir, cfg, candidate["full_name"], "java", timeout,
        non_code_segments_for_diff(), lazy_fetch=False,
    )
    message = git_ops.run_git_text(
        ["log", "-1", "--format=%B", sha], repo_dir, timeout, lazy_fetch=False)
    changed: set[str] = set()
    pre = revfiles.own_blobs(parent)
    post = revfiles.own_blobs(sha)
    for path in set(pre) | set(post):
        if pre.get(path) != post.get(path):
            changed.add(path)
    changed.add(candidate["path"])
    diff = _own_diff_text(repo_dir, parent, sha, sorted(changed), timeout)
    before_text = revfiles.content(parent, candidate["path"])
    after_text = revfiles.content(sha, candidate["path"])
    before, before_range = jp.fragment_slice(
        before_text, int(candidate["block_line"]), int(candidate["block_end_line"]))
    after, after_range = jp.fragment_slice(
        after_text, int(candidate["block_line"]), int(candidate["block_end_line"]))
    return jp.Material(
        commit_message=jp.clean_message(message),
        own_diff=diff,
        before=before,
        after=after,
        path=candidate["path"],
        before_range=before_range,
        after_range=after_range,
    )


def cmd_jev_build(args: argparse.Namespace) -> int:
    work = Path(args.work)
    pools = json.loads((work / "candidates.json").read_text(encoding="utf-8"))
    selected = _sample_candidates(pools)
    cards = load_java_cards(Path(args.cards))
    cfg = load_config(Path(args.config))
    timeout = cfg.limits.git_timeout_seconds
    cache = Path(args.cache)
    sheet_rows: list[dict[str, str]] = []
    prompt_records: list[dict[str, Any]] = []
    index = 0
    for candidate in selected:
        if candidate["stratum"] == "control":
            card_kinds = list(NEW_KINDS)
        else:
            card_kinds = [candidate["stratum"]]
        material = _material_for(
            cache / candidate["repo_id"], candidate["parent_sha"],
            candidate["sha"], candidate, timeout,
        )
        for kind in card_kinds:
            index += 1
            annotation_id = f"jcatch-{index:03d}"
            prompt = jp.build_kind_prompt(cards, kind, material)
            prompt_sha = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
            sheet_rows.append({
                "annotation_id": annotation_id,
                "stratum": candidate["stratum"],
                "kind": kind,
                "seed": str(SEED),
                "repo_id": candidate["repo_id"],
                "full_name": candidate["full_name"],
                "sha": candidate["sha"],
                "parent_sha": candidate["parent_sha"],
                "committed_at": candidate["committed_at"],
                "attribution_role": candidate["attribution_role"],
                "language": candidate["language"],
                "path": candidate["path"],
                "line": str(candidate["line"]),
                "block_line": str(candidate["block_line"]),
                "block_end_line": str(candidate["block_end_line"]),
                "detail": candidate["detail"],
                "fingerprint": candidate["fingerprint"],
                "model_provider": "opencode-go-1.16",
                "model_name": "jev-1.16",
                "model_label": "",
                "model_score": "",
                "model_p_clean": "",
                "model_p_unclear": "",
                "prompt_sha256": prompt_sha,
                "comment": "",
            })
            prompt_records.append({
                "annotation_id": annotation_id,
                "stratum": candidate["stratum"],
                "kind": kind,
                "repo_id": candidate["repo_id"],
                "sha": candidate["sha"],
                "prompt_version": "jev-java-catch-prompt-v1",
                "cards_sha": cards.sha,
                "prompt": prompt,
                "prompt_sha256": prompt_sha,
                "chars": len(prompt),
            })
    _write_csv(Path(args.out_sheet), SHEET_COLUMNS, sheet_rows)
    prompts_path = work / "jev_prompts.jsonl"
    prompts_path.parent.mkdir(parents=True, exist_ok=True)
    with prompts_path.open("w", encoding="utf-8") as fh:
        for record in prompt_records:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    counts = Counter((row["stratum"], row["kind"]) for row in sheet_rows)
    print(json.dumps({
        "sheet": str(args.out_sheet),
        "rows": len(sheet_rows),
        "cards_sha": cards.sha,
        "counts": {f"{s}/{k}": v for (s, k), v in sorted(counts.items())},
        "prompt_chars_total": sum(int(r["chars"]) for r in prompt_records),
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_jev_label(args: argparse.Namespace) -> int:
    sheet_path = Path(args.sheet)
    rows = _read_csv(sheet_path)
    prompts_path = Path(args.prompts)
    prompts: dict[str, dict[str, Any]] = {}
    for line in prompts_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            prompts[record["annotation_id"]] = record
    missing = [row["annotation_id"] for row in rows if row["annotation_id"] not in prompts]
    if missing:
        raise PilotError(f"missing prompts for rows: {missing[:3]}")
    if args.dry_run:
        print(json.dumps({
            "dry_run": True,
            "rows": len(rows),
            "provider": args.provider,
            "model": jp.jev_judge.PROVIDERS[args.provider]["model"],
        }, ensure_ascii=False))
        return 0
    client = jp.JevClient(
        args.provider, cache_dir=Path(args.cache_dir), key_file=Path(args.key_file),
        timeout=args.timeout, max_attempts=args.max_attempts,
    )
    processed = 0
    for row in rows:
        record = prompts[row["annotation_id"]]
        answer = client.ask(record["prompt"])
        if answer is None:
            break
        probs = answer["probabilities"]
        row["model_label"] = answer["choice"]
        row["model_score"] = f"{float(probs.get('dirty', 0.0)):.4f}"
        row["model_p_clean"] = f"{float(probs.get('clean', 0.0)):.4f}"
        row["model_p_unclear"] = f"{float(probs.get('unclear', 0.0)):.4f}"
        row["model_provider"] = str(answer.get("provider", args.provider))
        row["model_name"] = str(answer.get("model", "jev-1.16"))
        processed += 1
    _write_csv(sheet_path, SHEET_COLUMNS, rows)
    print(json.dumps({
        "labeled": processed,
        "rows": len(rows),
        "summary": client.stats_summary(),
        "stop_reason": client.stop_reason,
    }, ensure_ascii=False, sort_keys=True))
    return 1 if client.stop_reason else 0


def summarize_jev(sheet_rows: list[dict[str, str]]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "by_kind": {},
        "controls": {},
        "overall": {"rows": len(sheet_rows)},
    }
    for kind in NEW_KINDS:
        triggers = [
            r for r in sheet_rows
            if r.get("stratum") == kind and r.get("kind") == kind
        ]
        labels = Counter((r.get("model_label") or "").strip() or "missing" for r in triggers)
        dirty = labels.get("dirty", 0)
        clean = labels.get("clean", 0)
        unclear = labels.get("unclear", 0)
        decisive = dirty + clean
        controls = [
            r for r in sheet_rows
            if r.get("stratum") == "control" and r.get("kind") == kind
        ]
        control_labels = Counter(
            (r.get("model_label") or "").strip() or "missing" for r in controls)
        cdirty = control_labels.get("dirty", 0)
        cclean = control_labels.get("clean", 0)
        cdecisive = cdirty + cclean
        out["by_kind"][kind] = {
            "trigger_rows": len(triggers),
            "dirty": dirty, "clean": clean, "unclear": unclear,
            "missing": labels.get("missing", 0),
            "decisive": decisive,
            "agreement": dirty / decisive if decisive > 0 else None,
            "meets_accuracy_rule": bool(decisive >= 10 and decisive > 0
                                        and dirty / decisive >= 0.70),
        }
        out["controls"][kind] = {
            "rows": len(controls),
            "dirty": cdirty, "clean": cclean,
            "unclear": control_labels.get("unclear", 0),
            "missing": control_labels.get("missing", 0),
            "decisive": cdecisive,
            "dirty_share": cdirty / cdecisive if cdecisive > 0 else None,
        }
    return out


def cmd_jev_summary(args: argparse.Namespace) -> int:
    rows = _read_csv(Path(args.sheet))
    summary = summarize_jev(rows)
    path = Path(args.out_json)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    analyze = sub.add_parser("analyze")
    analyze.add_argument("--config", default=DEFAULT_CONFIG)
    analyze.add_argument("--cache", default=DEFAULT_CACHE)
    analyze.add_argument("--catalog", default=DEFAULT_CATALOG)
    analyze.add_argument("--canonical", default=DEFAULT_CANONICAL)
    analyze.add_argument("--parser-check", default=DEFAULT_PARSER_CHECK)
    analyze.add_argument("--prefix", default=DEFAULT_PREFIX)
    analyze.add_argument("--work", default=DEFAULT_WORK)
    analyze.set_defaults(func=cmd_analyze)

    build = sub.add_parser("jev-build")
    build.add_argument("--work", default=DEFAULT_WORK)
    build.add_argument("--config", default=DEFAULT_CONFIG)
    build.add_argument("--cache", default=DEFAULT_CACHE)
    build.add_argument("--cards", default=str(DEFAULT_CARDS))
    build.add_argument("--out-sheet", default=DEFAULT_PREFIX + "_jev.csv")
    build.set_defaults(func=cmd_jev_build)

    label = sub.add_parser("jev-label")
    label.add_argument("--sheet", default=DEFAULT_PREFIX + "_jev.csv")
    label.add_argument("--prompts", default=DEFAULT_WORK + "/jev_prompts.jsonl")
    label.add_argument("--cache-dir", default=DEFAULT_WORK + "/jev")
    label.add_argument("--provider", default="opencode-go-1.16")
    label.add_argument("--key-file", default=str(Path.home() / ".config/jev/jev.env"))
    label.add_argument("--timeout", type=float, default=120.0)
    label.add_argument("--max-attempts", type=int, default=1)
    label.add_argument("--dry-run", action="store_true")
    label.set_defaults(func=cmd_jev_label)

    summary = sub.add_parser("jev-summary")
    summary.add_argument("--sheet", default=DEFAULT_PREFIX + "_jev.csv")
    summary.add_argument("--out-json", default=DEFAULT_PREFIX + "_jev_summary.json")
    summary.set_defaults(func=cmd_jev_summary)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
