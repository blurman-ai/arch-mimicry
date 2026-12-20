#!/usr/bin/env python3
"""#029 recount of Java caught_hidden on the #026 model sample.

Subcommands:
  analyze      doses, new_gross, edited_in_place, old-column checks;
  models       #018/#026 FE, Mundlak and placebo for caught_hidden;
  jev-control  synthetic HTTP/empty/log gate; stop if HTTP 404/500 is dirty;
  jev-build    Jev sheet and prompts (seed 20261229);
  jev-label    label the sheet with jev-1.16 through OpenCode Go;
  jev-summary  summarize Jev agreement and controls.

The clone cache and catalog are read-only; git runs with lazy fetch disabled.
#027/#028 artifacts and cards are not rewritten.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import re
import statistics
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Sequence

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
SRC = ROOT / "src"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import edited_in_place as ed  # noqa: E402
import fit_mimicry as fm  # noqa: E402
import java_catch_kinds as jck  # noqa: E402
import java_catch_kinds_full as jcf  # noqa: E402
import jev_prefilter as jp  # noqa: E402
import mimicry_analysis as ma  # noqa: E402
import precedent_similarity as ps  # noqa: E402
import wave1_canonical as wc  # noqa: E402
import within_repo_analysis as wra  # noqa: E402
from archmimicry.commits import RevFiles  # noqa: E402
from archmimicry.config import load_config  # noqa: E402
from archmimicry.owncode import non_code_segments_for_diff  # noqa: E402
from archmimicry.parsing import (  # noqa: E402
    _catch_enclosing_block, _java_catch_is_hidden, _parser_for,
)

TASK = "029"
KIND = "caught_hidden"
NEW_KINDS = (KIND,)
CHECK_KINDS = (
    "swallowed_error", "deep_if", "caught_not_rethrown", "broad_catch", KIND,
)
KIND_ATTR = {
    "swallowed_error": "swallowed",
    "deep_if": "deep_if",
    "caught_not_rethrown": "caught_not_rethrown",
    "broad_catch": "broad_catch",
    KIND: KIND,
}
SEED = 20261229
EXPECTED_ROWS = 1238
EXPECTED_REPOS = 140
DEFAULT_PREFIX = "data/mimicry/java_caught_hidden_2026-12-20"
DEFAULT_WORK = "tmp/wave10_029"
DEFAULT_CACHE = "/home/localadm/projects/arch-mimicry/tmp/wave7_026/cache/repos"
DEFAULT_CATALOG = "/home/localadm/projects/arch-mimicry/tmp/wave7_026/catalog.sqlite"
DEFAULT_CANONICAL = (
    "data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv"
)
DEFAULT_OLD_SUMMARY = (
    "data/mimicry/java_random_extended_2026-12-20_summary.json"
)
DEFAULT_028_ROWS = "data/mimicry/java_catch_kinds_full_2026-12-20_rows.csv"
DEFAULT_CONFIG = "configs/java_random_026.yaml"
DEFAULT_CARDS = ROOT / "docs" / "research" / "jev_kind_cards_java_029.md"
CANONICAL_SHA256 = (
    "c55d2849da768b25a09424947aa259c145c00574014f919c962bcc2a339856b5"
)
REQUIRED_CARD_SECTIONS = (
    "**Search:**", "**Questions", "**Dirty if:**", "**Does not count:**",
    "**Dirty:**", "**Clean:**",
)
ROW_COLUMNS = [
    "repo_id", "full_name", "sha", "committed_at", "added_own_lines",
    "files_touched", "touched_loc", "touched_parent_loc",
    "density_caught_hidden", "flag_caught_hidden",
    "new_gross_caught_hidden", "edited_in_place_caught_hidden",
    "new_gross_without_edited_caught_hidden",
    "check_new_gross_swallowed_error", "check_new_gross_deep_if",
    "check_new_gross_caught_not_rethrown", "check_new_gross_broad_catch",
]
EDIT_COLUMNS = [
    "repo_id", "sha",
    "new_occurrences_caught_hidden", "edited_in_place_caught_hidden",
]
SHEET_COLUMNS = jck.SHEET_COLUMNS
MODEL_COLUMNS = [
    "sensitivity", "section", "estimate", "beta", "rr", "ci_lo", "ci_hi",
    "verdict", "events", "n_obs", "n_repos", "effective_repos",
    "bootstrap_failures", "placebo_median", "placebo_lo", "placebo_hi",
    "placebo_passed", "p_holm", "note",
]
NUMERIC_COLUMNS = (
    "added_own_lines", "files_touched", "touched_loc", "touched_parent_loc",
    "density_caught_hidden", "flag_caught_hidden",
    "new_gross_caught_hidden", "edited_in_place_caught_hidden",
    "new_gross_without_edited_caught_hidden",
    "check_new_gross_swallowed_error", "check_new_gross_deep_if",
    "check_new_gross_caught_not_rethrown", "check_new_gross_broad_catch",
)
CONTROL_CASES = (
    {
        "id": "http-404",
        "expect": "clean",
        "gate": True,
        "after": (
            "try {\n    return repo.load(id);\n"
            "} catch (ResourceNotFoundException e) {\n"
            "    return ResponseEntity.status(404).body(\"missing\");\n"
            "}\n"
        ),
    },
    {
        "id": "http-500",
        "expect": "clean",
        "gate": True,
        "after": (
            "try {\n    return repo.load(id);\n"
            "} catch (Exception e) {\n"
            "    logger.error(\"load failed\", e);\n"
            "    return ResponseEntity.status(500).build();\n"
            "}\n"
        ),
    },
    {
        "id": "empty-catch",
        "expect": "dirty",
        "gate": True,
        "after": "try {\n    send(message);\n} catch (Exception e) {\n}\n",
    },
    {
        "id": "log-return-true",
        "expect": "dirty",
        "gate": True,
        "after": (
            "try {\n    parse(input);\n"
            "} catch (Exception e) {\n"
            "    log.warn(\"parse failed\", e);\n"
            "    return true;\n"
            "}\n"
        ),
    },
)


class HiddenError(RuntimeError):
    """Input data or frozen rule does not allow the #029 step."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _require(row: dict[str, Any], key: str) -> Any:
    if key not in row:
        raise HiddenError(f"missing field {key}")
    return row[key]


def _probability(probs: dict[str, Any], key: str) -> float:
    if key not in probs:
        raise HiddenError(f"Jev probabilities lack {key}")
    return float(probs[key])


def _write_csv(path: Path, columns: Sequence[str],
               rows: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(columns), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({column: _require(row, column) for column in columns})


def load_cards(path: Path = DEFAULT_CARDS) -> jp.Cards:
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
        raise HiddenError(f"{path}: no '## Procedure' section")
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        match = re.match(r"^## ([A-Z]\d+)\. ", line)
        if match:
            card = match.group(1)
            if card in blocks:
                raise HiddenError(f"{path}: card {card} is declared twice")
            current = card
            blocks[card] = [line]
        elif line.startswith("## "):
            current = None
        elif current is not None:
            blocks[current].append(line)
    if set(blocks) != {"K6"}:
        raise HiddenError(f"{path}: cards {sorted(blocks)} != ['K6']")
    body = "\n".join(blocks["K6"]).strip()
    missing = [section for section in REQUIRED_CARD_SECTIONS if section not in body]
    if missing:
        raise HiddenError(f"{path}: card K6 lacks sections: {', '.join(missing)}")
    dirty = body[body.find("**Dirty:**"):body.find("**Clean:**")]
    clean = body[body.find("**Clean:**"):]
    if "```java" not in dirty or "```java" not in clean:
        raise HiddenError(f"{path}: card K6 lacks Java examples")
    declared = re.search(r"\*\*Kind:\*\*\s*`([^`]+)`", body)
    if declared is None or declared.group(1) != KIND:
        raise HiddenError(f"{path}: card K6 kind mismatch")
    return jp.Cards(
        "\n".join(procedure_lines).strip(), {KIND: body},
        hashlib.sha256(text.encode("utf-8")).hexdigest()[:12],
    )


class RepoAnalyzer:
    """Own-code Java occurrences and counters for one repository (read-only)."""

    def __init__(self, repo_dir: Path, cfg: Any, full_name: str, timeout: int):
        self.repo_dir = repo_dir
        self.cfg = cfg
        self.full_name = full_name
        self.timeout = timeout
        self.revfiles = RevFiles(
            repo_dir, cfg, full_name, "java", timeout,
            non_code_segments_for_diff(), lazy_fetch=False,
        )
        self.shapes: dict[str, str] = {}
        self.tokens_by_fp: dict[str, tuple[str, ...]] = {}
        self.patterns: dict[str, ed._MyersPattern] = {}
        self._cache: dict[str, dict[str, Any]] = {}

    def analyze(self, rev: str) -> dict[str, Any]:
        if rev in self._cache:
            return self._cache[rev]
        blobs = self.revfiles.own_blobs(rev)
        self.revfiles.ensure_contents(list(blobs.values()))
        counters = {kind: Counter() for kind in CHECK_KINDS}
        occurrences: dict[str, list[dict[str, Any]]] = {
            kind: [] for kind in CHECK_KINDS
        }
        missing_blobs = 0
        for path in sorted(blobs):
            parsed = self.revfiles.parsed_blob(path, blobs[path])
            if parsed is None:
                missing_blobs += 1
                continue
            for kind in CHECK_KINDS:
                for occ in getattr(parsed, KIND_ATTR[kind]):
                    counters[kind][occ.fingerprint] += 1
                    occurrences[kind].append({
                        "path": path,
                        "language": parsed.language,
                        "end_line": occ.end_line,
                        "line": occ.line,
                        "block_line": occ.block_line,
                        "block_end_line": occ.block_end_line,
                        "detail": occ.detail,
                        "fingerprint": occ.fingerprint,
                        "shape": occ.shape,
                    })
        result = {
            "counters": counters,
            "occurrences": occurrences,
            "blobs": blobs,
            "missing_blobs": missing_blobs,
        }
        self._cache[rev] = result
        return result

    def to_ps_occ(self, occ: dict[str, Any]) -> ps.Occ:
        tokens = ps._register_shape(
            occ["fingerprint"], occ["shape"], self.shapes, self.tokens_by_fp,
        )
        return ps.Occ(
            path=occ["path"], language=occ["language"], line=int(occ["line"]),
            block_line=int(occ["block_line"]),
            block_end_line=int(occ["block_end_line"]),
            detail=occ["detail"], fingerprint=occ["fingerprint"],
            size=len(tokens),
        )


def _added_from_hunks(hunks: Sequence[Any]) -> dict[str, set[int]]:
    return jcf._added_from_hunks(hunks)


def _edited_flags(analyzer: RepoAnalyzer, kind: str,
                  selected: list[dict[str, Any]],
                  pre_occ: list[dict[str, Any]],
                  hunks: dict[str, list[Any]]) -> list[int]:
    if not selected:
        return []
    parent_by_language: dict[str, list[ps.Occ]] = defaultdict(list)
    for occ in pre_occ:
        parent_occ = analyzer.to_ps_occ(occ)
        parent_by_language[parent_occ.language].append(parent_occ)
    flags: list[int] = []
    for occ in selected:
        query = analyzer.to_ps_occ(occ)
        nearest = ed._nearest_for_query_fast(
            kind, query, parent_by_language, analyzer.tokens_by_fp,
            analyzer.patterns,
        )
        edited, _mapped = ed._is_edited_in_place(
            nearest, query.path, query.block_line, query.block_end_line, hunks,
        )
        flags.append(1 if edited else 0)
    return flags


def _candidate(kind: str, row: dict[str, Any], parent: str,
               occ: dict[str, Any], ordinal: int) -> dict[str, Any]:
    candidate = {
        "stratum": kind,
        "kind": kind,
        "repo_id": row["repo_id"],
        "full_name": row["full_name"],
        "sha": row["sha"],
        "parent_sha": parent,
        "committed_at": row["committed_at"],
        "attribution_role": row["attribution_role"],
        "path": occ["path"],
        "language": occ["language"],
        "line": occ["line"],
        "block_line": occ["block_line"],
        "block_end_line": occ["block_end_line"],
        "detail": occ["detail"],
        "fingerprint": occ["fingerprint"],
    }
    candidate["key"] = jck._candidate_key(candidate, ordinal)
    return candidate


def _control_catches(analyzer: RepoAnalyzer, rev: str,
                     added_by_file: dict[str, set[int]]) -> list[dict[str, Any]]:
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
                if body is not None and not _java_catch_is_hidden(body):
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
                            "detail": "throw_or_signal",
                            "fingerprint": fingerprint,
                        })
            stack.extend(node.named_children)
    return out


_GLOBALS: dict[str, Any] = {}


def _init_worker(config_path: str, timeout: int) -> None:
    _GLOBALS["config_path"] = config_path
    _GLOBALS["timeout"] = timeout
    _GLOBALS["cfg"] = load_config(Path(config_path))


def _new_gross(pre: dict[str, Any], post: dict[str, Any], kind: str) -> int:
    return sum((post["counters"][kind] - pre["counters"][kind]).values())


def _analyze_row(row: dict[str, Any], analyzer: RepoAnalyzer,
                 repo_dir: Path, catalog: Path,
                 pools: dict[str, list[dict[str, Any]]],
                 validation: dict[str, list[dict[str, Any]]],
                 old_028: dict[tuple[str, str], dict[str, str]]) -> dict[str, Any]:
    timeout = analyzer.timeout
    repo_id = str(row["repo_id"])
    sha = row["sha"]
    parent = wc._first_parent(repo_dir, sha, timeout)
    pre = analyzer.analyze(parent)
    post = analyzer.analyze(sha)
    hunks = ed._diff_hunks_readonly(repo_dir, sha, "java", timeout)
    added_by_file = _added_from_hunks(hunks)
    touched = jck._touched_files_from_catalog(catalog, repo_id, sha)
    own_parent = analyzer.revfiles.own_blobs(parent)
    touched_parent: set[str] = set()
    touched_parent_loc = 0
    for path in touched:
        if path not in own_parent:
            continue
        parent_text = analyzer.revfiles.content(parent, path)
        if parent_text is None:
            continue
        touched_parent.add(path)
        touched_parent_loc += jck._nonempty_lines(parent_text)
    touched_loc = int(float(row["touched_loc"]))
    if touched_parent_loc != touched_loc:
        validation["touched_loc_mismatches"].append({
            "repo_id": repo_id, "sha": sha,
            "computed": touched_parent_loc, "csv": touched_loc,
        })
    pre_counter = pre["counters"][KIND]
    post_counter = post["counters"][KIND]
    new_count = sum((post_counter - pre_counter).values())
    occ_touched = sum(
        1 for occ in pre["occurrences"][KIND] if occ["path"] in touched_parent
    )
    density = 1000.0 * occ_touched / touched_loc if touched_loc > 0 else 0.0
    selected = jck._select_new_occurrences(
        KIND, post["occurrences"][KIND], pre_counter, post_counter, added_by_file,
    )
    if len(selected) != new_count:
        raise HiddenError(f"candidate count mismatch {repo_id}/{sha}/{KIND}")
    flags = _edited_flags(
        analyzer, KIND, selected, pre["occurrences"][KIND], hunks,
    )
    edited = sum(flags)
    for ordinal, occ in enumerate(selected):
        pools[KIND].append(_candidate(KIND, row, parent, occ, ordinal))
    old_sw = _new_gross(pre, post, "swallowed_error")
    old_deep = _new_gross(pre, post, "deep_if")
    old_caught = _new_gross(pre, post, "caught_not_rethrown")
    old_broad = _new_gross(pre, post, "broad_catch")
    if old_sw != int(float(row["new_gross_swallowed_error"])) or \
            old_deep != int(float(row["new_gross_deep_if"])):
        validation["old_new_gross_mismatches"].append({
            "repo_id": repo_id, "sha": sha,
            "computed": [old_sw, old_deep],
            "csv": [int(float(row["new_gross_swallowed_error"])),
                    int(float(row["new_gross_deep_if"]))],
        })
    prior = old_028.get((repo_id, sha))
    if prior is None:
        validation["old_028_mismatches"].append({
            "repo_id": repo_id, "sha": sha, "reason": "missing #028 row",
        })
    elif (old_caught != int(float(prior["new_gross_caught_not_rethrown"]))
          or old_broad != int(float(prior["new_gross_broad_catch"]))):
        validation["old_028_mismatches"].append({
            "repo_id": repo_id, "sha": sha,
            "computed": [old_caught, old_broad],
            "csv": [int(float(prior["new_gross_caught_not_rethrown"])),
                    int(float(prior["new_gross_broad_catch"]))],
        })
    if pre["missing_blobs"] or post["missing_blobs"]:
        validation["missing_own_blobs"].append({
            "repo_id": repo_id, "sha": sha,
            "parent": pre["missing_blobs"], "post": post["missing_blobs"],
        })
    controls = _control_catches(analyzer, sha, added_by_file)
    for ordinal, occ in enumerate(controls):
        pools["control"].append(_candidate("control", row, parent, occ, ordinal))
    return {
        "repo_id": repo_id,
        "full_name": row["full_name"],
        "sha": sha,
        "committed_at": row["committed_at"],
        "added_own_lines": int(float(row["added_own_lines"])),
        "files_touched": int(float(row["files_touched"])),
        "touched_loc": touched_loc,
        "touched_parent_loc": touched_parent_loc,
        "density_caught_hidden": density,
        "flag_caught_hidden": int(density > 0),
        "new_gross_caught_hidden": new_count,
        "edited_in_place_caught_hidden": edited,
        "new_gross_without_edited_caught_hidden": new_count - edited,
        "check_new_gross_swallowed_error": old_sw,
        "check_new_gross_deep_if": old_deep,
        "check_new_gross_caught_not_rethrown": old_caught,
        "check_new_gross_broad_catch": old_broad,
    }


def _analyze_repo(job: dict[str, Any]) -> dict[str, Any]:
    cfg = _GLOBALS["cfg"]
    timeout = _GLOBALS["timeout"]
    repo_dir = Path(job["cache"]) / job["repo_id"]
    analyzer = RepoAnalyzer(repo_dir, cfg, job["full_name"], timeout)
    pools: dict[str, list[dict[str, Any]]] = {KIND: [], "control": []}
    validation: dict[str, list[dict[str, Any]]] = {
        "touched_loc_mismatches": [],
        "old_new_gross_mismatches": [],
        "old_028_mismatches": [],
        "missing_own_blobs": [],
    }
    old_028 = {
        (str(item["repo_id"]), item["sha"]): item for item in job["old_028"]
    }
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    for row in job["rows"]:
        try:
            rows.append(_analyze_row(
                row, analyzer, repo_dir, Path(job["catalog"]), pools,
                validation, old_028,
            ))
        except Exception as exc:  # recorded per row; non-zero exit on any error
            errors.append(
                f"repo {job['repo_id']} {row['sha']}: {type(exc).__name__}: {exc}"
            )
    return {
        "repo_id": job["repo_id"],
        "rows": rows,
        "pools": pools,
        "validation": validation,
        "errors": errors,
    }


def _by_kind_descriptive(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    dens_key = "density_caught_hidden"
    ev_key = "new_gross_caught_hidden"
    ed_key = "edited_in_place_caught_hidden"
    dense = [r for r in rows if float(r[dens_key]) > 0]
    repo_ids = sorted({r["repo_id"] for r in rows}, key=int)
    ranges = []
    for repo_id in repo_ids:
        subset = [r for r in rows if r["repo_id"] == repo_id]
        values = [float(r[dens_key]) for r in subset]
        ranges.append({
            "repo_id": repo_id, "rows": len(subset),
            "min": min(values), "max": max(values),
            "range": max(values) - min(values),
            "rows_gt_zero": sum(1 for v in values if v > 0),
        })
    new_total = sum(int(r[ev_key]) for r in rows)
    edited_total = sum(int(r[ed_key]) for r in rows)
    return {
        "rows": {
            "density_gt_zero_rows": len(dense),
            "density_gt_zero_share": len(dense) / len(rows),
            "new_gross_events": new_total,
            "event_rows": sum(1 for r in rows if int(r[ev_key]) > 0),
            "event_repos": len({r["repo_id"] for r in rows if int(r[ev_key]) > 0}),
            "edited_in_place": edited_total,
            "edited_share": edited_total / new_total if new_total else None,
            "edited_repos": len({r["repo_id"] for r in rows if int(r[ed_key]) > 0}),
        },
        "range": {
            "repos_with_range_gt_zero": sum(
                1 for item in ranges if item["range"] > 0),
            "max_range": max((item["range"] for item in ranges), default=0.0),
        },
    }


def cmd_analyze(args: argparse.Namespace) -> int:
    canonical_path = Path(args.canonical)
    canonical_sha = _sha256(canonical_path)
    if canonical_sha != CANONICAL_SHA256:
        raise HiddenError(
            f"canonical sha256 {canonical_sha} != frozen {CANONICAL_SHA256}",
        )
    canonical_rows = _read_csv(canonical_path)
    model_rows = [
        row for row in canonical_rows
        if row["attribution_role"] == "direct_agent"
        and int(float(row["touched_loc"])) > 0
    ]
    model_rows.sort(key=lambda r: (int(r["repo_id"]), r["committed_at"], r["sha"]))
    repo_ids = sorted({r["repo_id"] for r in model_rows}, key=int)
    if len(model_rows) != EXPECTED_ROWS or len(repo_ids) != EXPECTED_REPOS:
        raise HiddenError(
            f"model rows {len(model_rows)} / repos {len(repo_ids)} != "
            f"{EXPECTED_ROWS} / {EXPECTED_REPOS}",
        )
    cache = Path(args.cache)
    for repo_id in repo_ids:
        if not (cache / repo_id).is_dir():
            raise HiddenError(f"clone missing: {cache / repo_id}")
    old_028_rows = _read_csv(Path(args.old_028_rows))
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in model_rows:
        grouped[row["repo_id"]].append(row)
    old_grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in old_028_rows:
        old_grouped[str(row["repo_id"])].append(row)
    jobs = [{
        "repo_id": repo_id,
        "full_name": grouped[repo_id][0]["full_name"],
        "rows": grouped[repo_id],
        "old_028": old_grouped[repo_id],
        "cache": str(cache),
        "catalog": str(Path(args.catalog)),
    } for repo_id in repo_ids]
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    config_resolved = str(Path(args.config).resolve())
    timeout = load_config(Path(args.config)).limits.git_timeout_seconds
    if args.workers <= 1:
        _init_worker(config_resolved, timeout)
        results = [_analyze_repo(job) for job in jobs]
    else:
        import multiprocessing
        context = multiprocessing.get_context("fork")
        with ProcessPoolExecutor(
            max_workers=args.workers, mp_context=context,
            initializer=_init_worker, initargs=(config_resolved, timeout),
        ) as pool:
            results = [future.result() for future in as_completed(
                [pool.submit(_analyze_repo, job) for job in jobs]
            )]
    errors = sorted(
        f"repo {res['repo_id']}: {error}"
        for res in results for error in res["errors"]
    )
    row_by_key = {
        (str(r["repo_id"]), r["sha"]): r
        for res in results for r in res["rows"]
    }
    rows_out = [row_by_key[(row["repo_id"], row["sha"])] for row in model_rows]
    validation = {
        "touched_loc_mismatches": [],
        "old_new_gross_mismatches": [],
        "old_028_mismatches": [],
        "missing_own_blobs": [],
    }
    pools: dict[str, list[dict[str, Any]]] = {KIND: [], "control": []}
    for res in results:
        for key in validation:
            validation[key].extend(res["validation"][key])
        for key in pools:
            pools[key].extend(res["pools"][key])
    prefix = Path(args.prefix)
    _write_csv(prefix.with_name(prefix.name + "_rows.csv"), ROW_COLUMNS, rows_out)
    _write_csv(
        prefix.with_name(prefix.name + "_edited_in_place.csv"),
        EDIT_COLUMNS,
        [{
            "repo_id": r["repo_id"], "sha": r["sha"],
            "new_occurrences_caught_hidden": r["new_gross_caught_hidden"],
            "edited_in_place_caught_hidden": r["edited_in_place_caught_hidden"],
        } for r in rows_out],
    )
    summary = {
        "task": TASK,
        "seed": SEED,
        "inputs": {
            "canonical": str(canonical_path),
            "canonical_sha256": canonical_sha,
            "catalog": str(Path(args.catalog)),
            "cache": str(cache),
            "config": str(Path(args.config).resolve()),
            "old_028_rows": str(Path(args.old_028_rows)),
        },
        "sample": {
            "rows": len(rows_out),
            "repos": len(repo_ids),
            "added_own_lines": sum(int(r["added_own_lines"]) for r in rows_out),
            "touched_loc": sum(int(r["touched_loc"]) for r in rows_out),
        },
        "validation": {key: len(value) for key, value in validation.items()},
        "validation_detail": validation,
        "errors": errors,
        "pools": {kind: len(items) for kind, items in pools.items()},
        "caught_hidden": _by_kind_descriptive(rows_out),
    }
    summary_path = prefix.with_name(prefix.name + "_summary.json")
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (work / "candidates.json").write_text(
        json.dumps(pools, ensure_ascii=False, sort_keys=True), encoding="utf-8",
    )
    print(json.dumps({
        "rows": len(rows_out),
        "repos": len(repo_ids),
        "pools": summary["pools"],
        "validation": summary["validation"],
        "errors": len(errors),
        "caught_hidden": summary["caught_hidden"]["rows"],
    }, ensure_ascii=False, indent=2, sort_keys=True))
    hard = any(validation[key] for key in validation) or errors
    return 2 if hard else 0


def _load_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in _read_csv(path):
        row: dict[str, Any] = dict(raw)
        for column in NUMERIC_COLUMNS:
            value = _require(row, column)
            if value == "":
                raise HiddenError(f"empty numeric field {column}")
            row[column] = float(value)
        rows.append(row)
    return rows


def _without_edited(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    output = []
    for row in rows:
        item = dict(row)
        new = float(row["new_gross_caught_hidden"])
        edited = float(row["edited_in_place_caught_hidden"])
        if edited < 0 or new < 0 or edited > new:
            raise HiddenError(
                f"edited_in_place exceeds new_gross for {row['repo_id']}/"
                f"{row['sha']}: {edited} > {new}",
            )
        item["new_gross_caught_hidden"] = new - edited
        output.append(item)
    return output


_PLACEBO_DATA: dict[str, Any] = {}


def _placebo_worker(task: tuple[int, int]) -> dict[str, float | None]:
    replicate, base_seed = task
    data = _PLACEBO_DATA
    rng = random.Random(ma._placebo_seed(base_seed, replicate))
    n_rows = data["n_rows"]
    permuted = [None] * n_rows
    for repo_indices in data["repo_blocks"]:
        order = list(repo_indices)
        rng.shuffle(order)
        for target, source in zip(repo_indices, order):
            permuted[target] = data["raw_density"][source]
    x_common = []
    for index in range(n_rows):
        raw = permuted[index]
        covs = data["covariates"][index]
        x_common.append([math.log1p(raw)] + covs)
    result: dict[str, float | None] = {}
    common_names = ("density_total", "log_files_touched", "log_touched_loc")
    try:
        fit = wra.fit_conditional_poisson_design(
            data["y_common"], x_common, common_names, data["offset"],
            data["repos"],
        )
        beta = fit.coefficient("density_total")
        result["common_rr"] = math.exp(beta * data["gap"])
    except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError,
            OverflowError, KeyError):
        result["common_rr"] = None
    return result


def _analyze_placebo(rows: Sequence[dict[str, Any]], *, gap: float,
                     observed: float | None, replicates: int, seed: int,
                     workers: int) -> dict[str, Any]:
    global _PLACEBO_DATA
    repo_indices: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        repo_indices[str(row["repo_id"])].append(index)
    data = {
        "n_rows": len(rows),
        "repo_blocks": [repo_indices[repo] for repo in sorted(repo_indices)],
        "raw_density": [float(row["density_caught_hidden"]) for row in rows],
        "covariates": [
            [math.log(float(row["files_touched"])),
             math.log(float(row["touched_loc"]))] for row in rows
        ],
        "offset": [math.log(float(row["added_own_lines"])) for row in rows],
        "repos": [str(row["repo_id"]) for row in rows],
        "y_common": [float(row["new_gross_caught_hidden"]) for row in rows],
        "gap": gap,
    }
    _PLACEBO_DATA = data
    tasks = [(replicate, seed) for replicate in range(replicates)]
    try:
        if workers <= 1:
            results = [_placebo_worker(task) for task in tasks]
        else:
            import multiprocessing
            context = multiprocessing.get_context("fork")
            with context.Pool(processes=workers) as pool:
                results = pool.map(_placebo_worker, tasks, chunksize=2)
    finally:
        _PLACEBO_DATA = {}
    values = [float(item["common_rr"]) for item in results
              if item.get("common_rr") is not None]
    failures = replicates - len(values)
    output: dict[str, Any] = {
        "replicates": replicates, "failures": failures, "valid": len(values),
        "observed": observed,
    }
    if not values:
        output.update({"passed": False, "reason": "no valid permutations"})
        return output
    lo, hi = fm.percentile_ci(values)
    median = statistics.median(values)
    passed = None
    reason = "observed unavailable"
    if observed is not None:
        median_ok = 0.90 <= median <= 1.10
        outside = observed < lo or observed > hi
        passed = bool(median_ok and outside)
        reason = "passed" if passed else (
            "median outside [0.90,1.10]"
            if not median_ok else "observed inside central 95%")
    output.update({
        "median": median, "lo": lo, "hi": hi, "passed": passed, "reason": reason,
    })
    return output


def _fit_one(rows: Sequence[dict[str, Any]], *, gap: float, boot: int,
             placebo_replicates: int, seed: int, placebo_seed: int,
             workers: int) -> dict[str, Any]:
    sparse = ma.sparse_info(
        rows, "new_gross_caught_hidden", kinds=NEW_KINDS)
    common = wra.analyze_fe_common(
        rows, gap=gap, boot=boot, seed=seed, workers=workers, kinds=NEW_KINDS,
    )
    if common.get("available"):
        common["gap"] = gap
        if gap == 0:
            common["verdict_ci"] = common.get("verdict")
            common["verdict"] = None
            common["gap_zero"] = True
        if sparse["sparse"]:
            common["verdict"] = None
            common["sparse_outcome"] = True
    mundlak = wra.analyze_mundlak_common(
        rows, gap=gap, boot=boot, seed=seed, workers=workers, kinds=NEW_KINDS,
    )
    observed = common.get("rr") if common.get("available") else None
    placebo = _analyze_placebo(
        rows, gap=gap, observed=observed, replicates=placebo_replicates,
        seed=placebo_seed, workers=workers,
    )
    return {
        "gap": gap, "sparse": sparse, "common": common,
        "mundlak_common": mundlak, "placebo": placebo,
    }


def cmd_models(args: argparse.Namespace) -> int:
    rows = _load_rows(Path(args.rows))
    if len(rows) != EXPECTED_ROWS or len({r["repo_id"] for r in rows}) != EXPECTED_REPOS:
        raise HiddenError(
            f"rows {len(rows)} / repos {len({r['repo_id'] for r in rows})} "
            f"!= {EXPECTED_ROWS} / {EXPECTED_REPOS}",
        )
    rows_without = _without_edited(rows)
    q1, q3 = fm.quartiles(fm.common_exposure(rows, kinds=NEW_KINDS))
    gap = q3 - q1
    primary = _fit_one(
        rows, gap=gap, boot=args.boot,
        placebo_replicates=args.placebo_replicates,
        seed=args.seed, placebo_seed=args.placebo_seed, workers=args.workers,
    )
    without = _fit_one(
        rows_without, gap=gap, boot=args.boot,
        placebo_replicates=args.placebo_replicates,
        seed=args.seed, placebo_seed=args.placebo_seed, workers=args.workers,
    )
    summary_path = Path(args.summary)
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    summary["settings"] = {
        "boot": args.boot,
        "placebo_replicates": args.placebo_replicates,
        "seed": args.seed,
        "placebo_seed": args.placebo_seed,
        "workers": args.workers,
        "kinds": list(NEW_KINDS),
        "equivalence_band": list(fm.EQUIVALENCE_BAND),
        "seed_jev": SEED,
    }
    summary["gap"] = {"q1": q1, "q3": q3, "gap": gap}
    summary["models"] = {"primary": primary, "without_edited": without}
    if args.old_summary:
        summary["old_026"] = jcf._old_026_comparison(Path(args.old_summary))
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    prefix = Path(args.prefix)
    model_rows = []
    for sensitivity, block in (("primary", primary), ("without_edited", without)):
        common = block["common"]
        placebo = block["placebo"]
        model_rows.append({
            "sensitivity": sensitivity, "section": "common",
            "estimate": "caught_hidden",
            "beta": common.get("beta"), "rr": common.get("rr"),
            "ci_lo": (common.get("ci") or {}).get("lo"),
            "ci_hi": (common.get("ci") or {}).get("hi"),
            "verdict": common.get("verdict"), "events": common.get("events"),
            "n_obs": common.get("n_obs"), "n_repos": common.get("n_repos"),
            "effective_repos": common.get("effective_repos"),
            "bootstrap_failures": (common.get("bootstrap") or {}).get("failures"),
            "placebo_median": placebo.get("median"),
            "placebo_lo": placebo.get("lo"), "placebo_hi": placebo.get("hi"),
            "placebo_passed": placebo.get("passed"),
            "p_holm": "",
            "note": "Q3-Q1=0" if common.get("gap_zero") else "",
        })
    _write_csv(prefix.with_name(prefix.name + "_models.csv"), MODEL_COLUMNS, model_rows)
    print(json.dumps({
        "gap": summary["gap"],
        "primary": {
            "rr": primary["common"].get("rr"),
            "ci": primary["common"].get("ci"),
            "verdict": primary["common"].get("verdict"),
            "placebo": primary["placebo"],
        },
        "without_edited": {
            "rr": without["common"].get("rr"),
            "ci": without["common"].get("ci"),
            "verdict": without["common"].get("verdict"),
            "placebo": without["placebo"],
        },
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _sample_candidates(pools: dict[str, list[dict[str, Any]]],
                       seed: int = SEED, per_kind: int = 20,
                       controls: int = 10) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    pool = sorted(
        _require(pools, KIND),
        key=lambda item: (
            hashlib.sha256(f"{seed}:{KIND}:{item['key']}".encode("utf-8")).hexdigest(),
            item["key"],
        ),
    )
    selected.extend(pool[:per_kind])
    controls_sorted = sorted(
        _require(pools, "control"),
        key=lambda item: (
            hashlib.sha256(f"{seed}:control:{item['key']}".encode("utf-8")).hexdigest(),
            item["key"],
        ),
    )
    selected.extend(controls_sorted[:controls])
    return selected


def cmd_jev_control(args: argparse.Namespace) -> int:
    cards = load_cards(Path(args.cards))
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    client = None
    if not args.dry_run:
        client = jp.JevClient(
            args.provider, cache_dir=work / "jev_control",
            key_file=Path(args.key_file), timeout=args.timeout,
            max_attempts=args.max_attempts,
        )
    rows = []
    failed_gate = False
    for case in CONTROL_CASES:
        material = jp.Material(
            commit_message="handle load failure",
            own_diff="+" + case["after"].replace("\n", "\n+"),
            before="try {\n    return repo.load(id);\n} catch (IOException e) {\n    throw e;\n}\n",
            after=case["after"],
            path="src/main/java/example/Handler.java",
        )
        prompt = jp.build_kind_prompt(cards, KIND, material)
        record = {
            "id": case["id"], "expect": case["expect"], "gate": case["gate"],
            "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            "cards_sha": cards.sha,
        }
        if args.dry_run:
            record["label"] = ""
        else:
            answer = client.ask(prompt)
            if answer is None:
                raise HiddenError(f"Jev stopped on control {case['id']}")
            record["label"] = answer["choice"]
            record["p_dirty"] = _probability(answer["probabilities"], "dirty")
            if case["gate"] and case["expect"] == "clean" and answer["choice"] == "dirty":
                failed_gate = True
            if case["gate"] and case["expect"] == "dirty" and answer["choice"] != "dirty":
                failed_gate = True
        rows.append(record)
    out = work / "jev_control.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"cases": rows, "failed_gate": failed_gate},
                     ensure_ascii=False, indent=2, sort_keys=True))
    return 3 if failed_gate else 0


def cmd_jev_build(args: argparse.Namespace) -> int:
    work = Path(args.work)
    pools = json.loads((work / "candidates.json").read_text(encoding="utf-8"))
    selected = _sample_candidates(pools, seed=SEED)
    cards = load_cards(Path(args.cards))
    cfg = load_config(Path(args.config))
    timeout = cfg.limits.git_timeout_seconds
    cache = Path(args.cache)
    sheet_rows: list[dict[str, str]] = []
    prompt_records: list[dict[str, Any]] = []
    for index, candidate in enumerate(selected, start=1):
        material = jck._material_for(
            cache / candidate["repo_id"], candidate["parent_sha"],
            candidate["sha"], candidate, timeout,
        )
        annotation_id = f"jhidden-{index:03d}"
        prompt = jp.build_kind_prompt(cards, KIND, material)
        prompt_sha = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        sheet_rows.append({
            "annotation_id": annotation_id,
            "stratum": candidate["stratum"],
            "kind": KIND,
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
            "kind": KIND,
            "repo_id": candidate["repo_id"],
            "sha": candidate["sha"],
            "prompt_version": "jev-java-caught-hidden-prompt-v1",
            "cards_sha": cards.sha,
            "prompt": prompt,
            "prompt_sha256": prompt_sha,
            "chars": len(prompt),
        })
    _write_csv(Path(args.out_sheet), SHEET_COLUMNS, sheet_rows)
    prompts_path = work / "jev_prompts.jsonl"
    with prompts_path.open("w", encoding="utf-8") as fh:
        for record in prompt_records:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(json.dumps({
        "sheet": str(args.out_sheet),
        "rows": len(sheet_rows),
        "cards_sha": cards.sha,
        "triggers": sum(1 for row in sheet_rows if row["stratum"] == KIND),
        "controls": sum(1 for row in sheet_rows if row["stratum"] == "control"),
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_jev_label(args: argparse.Namespace) -> int:
    sheet_path = Path(args.sheet)
    rows = _read_csv(sheet_path)
    prompts = {}
    for line in Path(args.prompts).read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            prompts[record["annotation_id"]] = record
    missing = [row["annotation_id"] for row in rows if row["annotation_id"] not in prompts]
    if missing:
        raise HiddenError(f"missing prompts for rows: {missing[:3]}")
    if args.dry_run:
        print(json.dumps({"dry_run": True, "rows": len(rows)}, ensure_ascii=False))
        return 0
    client = jp.JevClient(
        args.provider, cache_dir=Path(args.cache_dir),
        key_file=Path(args.key_file), timeout=args.timeout,
        max_attempts=args.max_attempts,
    )
    processed = 0
    for row in rows:
        answer = client.ask(prompts[row["annotation_id"]]["prompt"])
        if answer is None:
            break
        probs = answer["probabilities"]
        row["model_label"] = answer["choice"]
        row["model_score"] = f"{_probability(probs, 'dirty'):.4f}"
        row["model_p_clean"] = f"{_probability(probs, 'clean'):.4f}"
        row["model_p_unclear"] = f"{_probability(probs, 'unclear'):.4f}"
        row["model_provider"] = str(_require(answer, "provider"))
        row["model_name"] = str(_require(answer, "model"))
        processed += 1
    _write_csv(sheet_path, SHEET_COLUMNS, rows)
    print(json.dumps({
        "labeled": processed, "rows": len(rows),
        "summary": client.stats_summary(), "stop_reason": client.stop_reason,
    }, ensure_ascii=False, sort_keys=True))
    return 1 if client.stop_reason else 0


def cmd_jev_summary(args: argparse.Namespace) -> int:
    rows = _read_csv(Path(args.sheet))
    triggers = [r for r in rows if _require(r, "stratum") == KIND]
    controls = [r for r in rows if _require(r, "stratum") == "control"]
    t_labels = Counter(_require(r, "model_label").strip() for r in triggers)
    c_labels = Counter(_require(r, "model_label").strip() for r in controls)
    if "" in t_labels or "" in c_labels:
        raise HiddenError("Jev sheet has empty model_label")
    dirty = t_labels["dirty"] if "dirty" in t_labels else 0
    clean = t_labels["clean"] if "clean" in t_labels else 0
    decisive = dirty + clean
    summary = {
        "triggers": {
            "rows": len(triggers), "dirty": dirty, "clean": clean,
            "unclear": t_labels["unclear"] if "unclear" in t_labels else 0,
            "missing": 0,
            "decisive": decisive,
            "agreement": dirty / decisive if decisive else None,
        },
        "controls": {
            "rows": len(controls),
            "dirty": c_labels["dirty"] if "dirty" in c_labels else 0,
            "clean": c_labels["clean"] if "clean" in c_labels else 0,
            "unclear": c_labels["unclear"] if "unclear" in c_labels else 0,
            "missing": 0,
        },
    }
    path = Path(args.out_json)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")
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
    analyze.add_argument("--old-028-rows", default=DEFAULT_028_ROWS)
    analyze.add_argument("--prefix", default=DEFAULT_PREFIX)
    analyze.add_argument("--work", default=DEFAULT_WORK)
    analyze.add_argument("--workers", type=int, default=10)
    analyze.set_defaults(func=cmd_analyze)

    models = sub.add_parser("models")
    models.add_argument("--rows", default=DEFAULT_PREFIX + "_rows.csv")
    models.add_argument("--summary", default=DEFAULT_PREFIX + "_summary.json")
    models.add_argument("--prefix", default=DEFAULT_PREFIX)
    models.add_argument("--old-summary", default=DEFAULT_OLD_SUMMARY)
    models.add_argument("--boot", type=int, default=1000)
    models.add_argument("--placebo-replicates", type=int, default=1000)
    models.add_argument("--seed", type=int, default=20261219)
    models.add_argument("--placebo-seed", type=int, default=20261220)
    models.add_argument("--workers", type=int, default=10)
    models.set_defaults(func=cmd_models)

    control = sub.add_parser("jev-control")
    control.add_argument("--cards", default=str(DEFAULT_CARDS))
    control.add_argument("--work", default=DEFAULT_WORK)
    control.add_argument("--provider", default="opencode-go-1.16")
    control.add_argument("--key-file", default=str(Path.home() / ".config/jev/jev.env"))
    control.add_argument("--timeout", type=float, default=120.0)
    control.add_argument("--max-attempts", type=int, default=1)
    control.add_argument("--dry-run", action="store_true")
    control.set_defaults(func=cmd_jev_control)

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
