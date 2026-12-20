#!/usr/bin/env python3
"""#031 recount and models for frozen Python/TypeScript debt kinds.

Subcommands:
  pilot   10 Python + 10 TypeScript/JS repositories frozen in the #031 design;
  analyze full wave-1 Python and TypeScript/JS model rows;
  models  #018-style within-repository FE, Mundlak and placebo models by language.

The wave-1 clone cache is read-only and git lazy fetching is disabled.  The
three frozen wave-1 kinds and the canonical export are inputs, not outputs:
old columns are copied, old new_gross counts are recomputed only as a check.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import multiprocessing
import random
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
import mimicry_analysis as ma  # noqa: E402
import precedent_similarity as ps  # noqa: E402
import wave1_canonical as wc  # noqa: E402
import within_repo_analysis as wra  # noqa: E402
from archmimicry.commits import RevFiles  # noqa: E402
from archmimicry.config import load_config  # noqa: E402
from archmimicry.debt_kinds_031 import (  # noqa: E402
    PYTHON_KINDS, TS_KINDS, extra_of,
)
from archmimicry.owncode import (  # noqa: E402
    Category, classify_file, non_code_segments_for_diff,
)

TASK = "031"
SEED = 20261231
CHECKPOINT_VERSION = 1
OLD_KINDS = ("swallowed_error", "deep_if", "dep_cycle")
CHECK_KINDS = ("swallowed_error", "deep_if")
KIND_ATTR = {
    "swallowed_error": "swallowed",
    "deep_if": "deep_if",
}
NEW_KINDS_BY_LANG = {
    "python": tuple(PYTHON_KINDS),
    "ts_js": tuple(TS_KINDS),
}
COMMON_KINDS_BY_LANG = {
    "python": (
        "bare_except", "broad_except_silent", "deep_if", "dep_cycle",
        "read_default", "call_without_deadline", "env_in_rule",
    ),
    "ts_js": (
        "caught_hidden", "deep_if", "dep_cycle", "read_default",
        "call_without_deadline", "env_in_rule",
    ),
}
FEATURE_KINDS_BY_LANG = {
    lang: tuple(dict.fromkeys(COMMON_KINDS_BY_LANG[lang] + NEW_KINDS_BY_LANG[lang]))
    for lang in NEW_KINDS_BY_LANG
}
PILOT_REPOS = {
    "python": (
        ("1214075621", "webwerkwien/contao-ai-cli"),
        ("1014914884", "vladbrincoveanu/ImmoAgent"),
        ("1109222527", "filthyrake/vlog"),
        ("1187273402", "saisumantatgit/agents-infra"),
        ("1208349863", "yebof/quant-agent"),
        ("1009672325", "tsk-brc/shift-table"),
        ("1200597263", "Graphify-Labs/graphify"),
        ("1151986513", "Hackerdomarketing/Formacao-delta-11"),
        ("1121817726", "EvanParish/notify_api_admin_tool"),
        ("1241778248", "bygama/Ynara"),
    ),
    "ts_js": (
        ("1249780326", "Vibisual/vibisual"),
        ("1226371446", "phantomyard/phantombot"),
        ("1237428154", "sera-cx/sera-agents"),
        ("1046716559", "Wolfe-Jam/faf-cli"),
        ("1246434876", "constructorfabric/gears-frontx"),
        ("1150473818", "helius-labs/core-ai"),
        ("1253808829", "knowledgeislands/ki-agent-backpack"),
        ("1200445909", "funAgent/ai-bubu"),
        ("1253700986", "neural-axis/VibeDoctor"),
        ("936151330", "thedaviddias/llms-txt-hub"),
    ),
}
EXPECTED_FULL = {
    "python": (2123, 190),
    "ts_js": (2687, 233),
}
DEFAULT_CANONICAL = "data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv"
DEFAULT_CACHE = "/home/localadm/projects/arch-mimicry/data/corpora/wave1/data/cache/repos"
DEFAULT_CONFIG = "configs/wave1.yaml"
DEFAULT_RULES_PYTHON = "tmp/031_inventory/rules_python.json"
DEFAULT_OLD_EDITED = "data/mimicry/wave1_main_edited_in_place_overrides_2026-12-20.csv"
TEXT_COLUMNS = {
    "repo_id", "lang_group", "attribution_role", "sha", "full_name",
    "committed_at", "attribution_kind",
}
MODEL_COLUMNS = [
    "language", "sensitivity", "section", "kind", "events", "n_obs", "n_repos",
    "effective_repos", "beta", "delta", "rr", "ci_lo", "ci_hi", "verdict",
    "p_holm", "mundlak_rr_within", "mundlak_ci_within_lo", "mundlak_ci_within_hi",
    "mundlak_verdict_within", "mundlak_rr_between", "mundlak_ci_between_lo",
    "mundlak_ci_between_hi", "mundlak_verdict_between", "placebo_median",
    "placebo_lo", "placebo_hi", "placebo_passed", "bootstrap_failures",
    "design_kinds", "dropped_sparse_cells", "note",
]


class DebtKindsError(RuntimeError):
    """Input data or frozen rule does not allow the #031 step."""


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
        raise DebtKindsError(f"missing field {key}")
    return row[key]


def _write_csv(path: Path, columns: Sequence[str],
               rows: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(columns), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row.get(column, "") for column in columns})


def _nonempty_lines(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.strip())


def _kind_columns(kinds: Sequence[str]) -> list[str]:
    columns: list[str] = []
    for kind in kinds:
        columns.extend([
            f"density_{kind}", f"flag_{kind}", f"new_gross_{kind}",
            f"edited_in_place_{kind}", f"new_gross_without_edited_{kind}",
        ])
    return columns


def _row_columns() -> list[str]:
    columns = list(wc.OUTPUT_COLUMNS)
    columns.extend([
        "touched_parent_loc", "computed_files_touched", "computed_added_own_lines",
        "check_new_gross_swallowed_error", "check_new_gross_deep_if",
    ])
    for kind in OLD_KINDS:
        columns.extend([])
    for kinds in NEW_KINDS_BY_LANG.values():
        for column in _kind_columns(kinds):
            if column not in columns:
                columns.append(column)
    return columns


def _head_columns() -> list[str]:
    columns = [
        "repo_id", "lang_group", "full_name", "head_sha", "own_files", "own_loc",
        "missing_blobs", "requires_typed",
    ]
    seen = set(columns)
    for kinds in NEW_KINDS_BY_LANG.values():
        for kind in kinds:
            for column in (kind, f"{kind}_per_kloc"):
                if column not in seen:
                    columns.append(column)
                    seen.add(column)
    return columns


def load_requires_typed(path: Path) -> set[str]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise DebtKindsError(f"{path}: rules inventory is not a list")
    required = {
        str(row["repo_id"]) for row in rows
        if isinstance(row, dict) and row.get("requires_typed") is True
    }
    if len(required) != 24:
        raise DebtKindsError(f"{path}: requires_typed repos {len(required)} != 24")
    return required


class RepoAnalyzer:
    """Own-code occurrences of old check kinds and #031 kinds in one clone."""

    def __init__(self, repo_dir: Path, cfg: Any, full_name: str,
                 lang_group: str, timeout: int, requires_typed: bool):
        self.repo_dir = repo_dir
        self.cfg = cfg
        self.full_name = full_name
        self.lang_group = lang_group
        self.timeout = timeout
        self.requires_typed = requires_typed
        self.revfiles = RevFiles(
            repo_dir, cfg, full_name, lang_group, timeout,
            non_code_segments_for_diff(), lazy_fetch=False,
        )
        self.kinds = NEW_KINDS_BY_LANG[lang_group]
        self.shapes: dict[str, str] = {}
        self.tokens_by_fp: dict[str, tuple[str, ...]] = {}
        self.patterns: dict[str, ed._MyersPattern] = {}
        self._cache: dict[str, dict[str, Any]] = {}

    def analyze(self, rev: str) -> dict[str, Any]:
        if rev in self._cache:
            return self._cache[rev]
        blobs = self.revfiles.own_blobs(rev)
        self.revfiles.ensure_contents(list(blobs.values()))
        count_kinds = CHECK_KINDS + self.kinds
        counters = {kind: Counter() for kind in count_kinds}
        occurrences: dict[str, list[dict[str, Any]]] = {
            kind: [] for kind in count_kinds
        }
        missing_blobs = 0
        parse_errors = 0
        for path in sorted(blobs):
            parsed = self.revfiles.parsed_blob(path, blobs[path])
            if parsed is None:
                missing_blobs += 1
                continue
            if parsed.parse_error or parsed.syntactic_error:
                parse_errors += 1
            by_kind: dict[str, list[Any]] = {
                kind: getattr(parsed, KIND_ATTR[kind]) for kind in CHECK_KINDS
            }
            for kind in self.kinds:
                if kind == "untyped_public" and not self.requires_typed:
                    by_kind[kind] = []
                else:
                    by_kind[kind] = extra_of(parsed, kind)
            for kind in count_kinds:
                for occ in by_kind[kind]:
                    counters[kind][occ.fingerprint] += 1
                    occurrences[kind].append({
                        "path": path,
                        "language": parsed.language,
                        "line": occ.line,
                        "end_line": occ.end_line,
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
            "parse_errors": parse_errors,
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


def _added_from_hunks(hunks: dict[str, list[Any]]) -> dict[str, set[int]]:
    added: dict[str, set[int]] = {}
    for path, path_hunks in hunks.items():
        lines = {
            line
            for hunk in path_hunks
            if hunk.new_count > 0
            for line in range(hunk.new_start, hunk.new_start + hunk.new_count)
        }
        if lines:
            added[path] = lines
    return added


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


def _select_new(kind: str, post: list[dict[str, Any]],
                pre_counter: Counter[str], post_counter: Counter[str],
                added_by_file: dict[str, set[int]]) -> list[dict[str, Any]]:
    try:
        return jck._select_new_occurrences(
            kind, post, pre_counter, post_counter, added_by_file,
        )
    except Exception as exc:
        raise DebtKindsError(f"new occurrence selection failed for {kind}: {exc}") from exc


def _touched_and_added(repo_dir: Path, sha: str, lang_group: str,
                       analyzer: RepoAnalyzer, timeout: int) -> tuple[list[str], int, Any]:
    changes = wc._diff_offline_changes(repo_dir, sha, lang_group, timeout)
    touched: list[str] = []
    added_lines = 0
    for path, lines in sorted(changes.added.items()):
        if not lines:
            continue
        content = analyzer.revfiles.content(sha, path)
        if content is None:
            continue
        cls = classify_file(analyzer.cfg, analyzer.full_name, path, content=content)
        if cls.category != Category.OWN.value:
            continue
        touched.append(path)
        post_lines = content.splitlines()
        for line_no in lines:
            if 1 <= line_no <= len(post_lines) and post_lines[line_no - 1].strip():
                added_lines += 1
    return touched, added_lines, changes.hunks


def _validation_bucket() -> dict[str, list[dict[str, Any]]]:
    return {
        "touched_loc_mismatches": [],
        "files_touched_mismatches": [],
        "added_own_lines_mismatches": [],
        "old_new_gross_mismatches": [],
        "missing_own_blobs": [],
    }


def _analyze_row(row: dict[str, Any], analyzer: RepoAnalyzer,
                 repo_dir: Path) -> dict[str, Any]:
    timeout = analyzer.timeout
    sha = row["sha"]
    parent = wc._first_parent(repo_dir, sha, timeout)
    pre = analyzer.analyze(parent)
    post = analyzer.analyze(sha)
    touched, added_lines, hunks = _touched_and_added(
        repo_dir, sha, analyzer.lang_group, analyzer, timeout,
    )
    added_by_file = _added_from_hunks(hunks)
    pre_blobs = analyzer.revfiles.own_blobs(parent)
    touched_parent: set[str] = set()
    touched_parent_loc = 0
    for path in touched:
        if path not in pre_blobs:
            continue
        parent_text = analyzer.revfiles.content(parent, path)
        if parent_text is None:
            continue
        touched_parent.add(path)
        touched_parent_loc += _nonempty_lines(parent_text)
    output = dict(row)
    output["touched_parent_loc"] = touched_parent_loc
    output["computed_files_touched"] = len(touched)
    output["computed_added_own_lines"] = added_lines
    validation = _validation_bucket()
    touched_loc = int(float(row["touched_loc"]))
    if touched_parent_loc != touched_loc:
        validation["touched_loc_mismatches"].append({
            "repo_id": row["repo_id"], "sha": sha,
            "computed": touched_parent_loc, "csv": touched_loc,
        })
    if len(touched) != int(float(row["files_touched"])):
        validation["files_touched_mismatches"].append({
            "repo_id": row["repo_id"], "sha": sha,
            "computed": len(touched), "csv": int(float(row["files_touched"])),
        })
    if added_lines != int(float(row["added_own_lines"])):
        validation["added_own_lines_mismatches"].append({
            "repo_id": row["repo_id"], "sha": sha,
            "computed": added_lines, "csv": int(float(row["added_own_lines"])),
        })
    for old_kind in CHECK_KINDS:
        old_count = sum((post["counters"][old_kind] - pre["counters"][old_kind]).values())
        output[f"check_new_gross_{old_kind}"] = old_count
        if old_count != int(float(row[f"new_gross_{old_kind}"])):
            validation["old_new_gross_mismatches"].append({
                "repo_id": row["repo_id"], "sha": sha, "kind": old_kind,
                "computed": old_count,
                "csv": int(float(row[f"new_gross_{old_kind}"])),
            })
    if pre["missing_blobs"] or post["missing_blobs"]:
        validation["missing_own_blobs"].append({
            "repo_id": row["repo_id"], "sha": sha,
            "parent": pre["missing_blobs"], "post": post["missing_blobs"],
        })
    for kind in analyzer.kinds:
        pre_counter = pre["counters"][kind]
        post_counter = post["counters"][kind]
        new_count = sum((post_counter - pre_counter).values())
        exposed = sum(
            1 for occ in pre["occurrences"][kind] if occ["path"] in touched_parent
        )
        density = 1000.0 * exposed / touched_loc if touched_loc > 0 else 0.0
        selected = _select_new(
            kind, post["occurrences"][kind], pre_counter, post_counter, added_by_file,
        )
        if len(selected) != new_count:
            raise DebtKindsError(f"candidate count mismatch {row['repo_id']}/{sha}/{kind}")
        edited = sum(_edited_flags(
            analyzer, kind, selected, pre["occurrences"][kind], hunks,
        ))
        output[f"density_{kind}"] = density
        output[f"flag_{kind}"] = int(density > 0)
        output[f"new_gross_{kind}"] = new_count
        output[f"edited_in_place_{kind}"] = edited
        output[f"new_gross_without_edited_{kind}"] = new_count - edited
    return {"row": output, "validation": validation}


def _analyze_repo(job: dict[str, Any]) -> dict[str, Any]:
    checkpoint = Path(job["work"]) / f"repo_{job['repo_id']}.json"
    if checkpoint.exists():
        try:
            cached = json.loads(checkpoint.read_text(encoding="utf-8"))
            if cached.get("checkpoint_version") == CHECKPOINT_VERSION:
                return cached["result"]
        except (json.JSONDecodeError, OSError):
            pass
    cfg = _GLOBALS["cfg"]
    timeout = _GLOBALS["timeout"]
    repo_dir = Path(job["cache"]) / job["repo_id"]
    analyzer = RepoAnalyzer(
        repo_dir, cfg, job["full_name"], job["lang_group"], timeout,
        requires_typed=job["repo_id"] in job["requires_typed"],
    )
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    validation = _validation_bucket()
    for row in job["rows"]:
        try:
            result = _analyze_row(row, analyzer, repo_dir)
            rows.append(result["row"])
            for key in validation:
                validation[key].extend(result["validation"][key])
        except Exception as exc:
            errors.append(
                f"repo {job['repo_id']} {row['sha']}: {type(exc).__name__}: {exc}"
            )
    result = {
        "repo_id": job["repo_id"],
        "rows": rows,
        "validation": validation,
        "errors": errors,
    }
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_text(json.dumps({
        "checkpoint_version": CHECKPOINT_VERSION,
        "result": result,
    }, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    return result


def _model_rows(canonical_rows: list[dict[str, str]], pilot: bool) -> list[dict[str, str]]:
    rows = [
        row for row in canonical_rows
        if row["lang_group"] in NEW_KINDS_BY_LANG
        and row["attribution_role"] == "direct_agent"
        and int(float(row["touched_loc"])) > 0
    ]
    if pilot:
        pilot_ids = {
            repo_id for pairs in PILOT_REPOS.values() for repo_id, _ in pairs
        }
        rows = [row for row in rows if row["repo_id"] in pilot_ids]
    rows.sort(key=lambda r: (int(r["repo_id"]), r["committed_at"], r["sha"]))
    return rows


def _validate_selection(rows: list[dict[str, str]], pilot: bool) -> None:
    if pilot:
        for lang, pairs in PILOT_REPOS.items():
            subset = [row for row in rows if row["lang_group"] == lang]
            ids = {row["repo_id"] for row in subset}
            expected = {repo_id for repo_id, _ in pairs}
            if ids != expected or not subset:
                raise DebtKindsError(
                    f"pilot {lang}: repos {sorted(ids)} != {sorted(expected)} or no rows"
                )
            for repo_id, full_name in pairs:
                names = {row["full_name"] for row in subset if row["repo_id"] == repo_id}
                if names != {full_name}:
                    raise DebtKindsError(f"pilot repo {repo_id}: names {sorted(names)} != {full_name}")
        return
    for lang, (expected_rows, expected_repos) in EXPECTED_FULL.items():
        subset = [row for row in rows if row["lang_group"] == lang]
        repos = {row["repo_id"] for row in subset}
        if len(subset) != expected_rows or len(repos) != expected_repos:
            raise DebtKindsError(
                f"{lang}: model rows {len(subset)} / repos {len(repos)} != "
                f"{expected_rows} / {expected_repos}"
            )


def _descriptive(rows: Sequence[dict[str, Any]], kinds: Sequence[str]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for kind in kinds:
        dens_key = f"density_{kind}"
        ev_key = f"new_gross_{kind}"
        ed_key = f"edited_in_place_{kind}"
        dense = [r for r in rows if float(r[dens_key]) > 0]
        ranges = []
        for repo_id in sorted({r["repo_id"] for r in rows}, key=int):
            subset = [r for r in rows if r["repo_id"] == repo_id]
            values = [float(r[dens_key]) for r in subset]
            ranges.append({
                "repo_id": repo_id, "rows": len(subset),
                "min": min(values), "max": max(values),
                "range": max(values) - min(values),
                "rows_gt_zero": sum(1 for value in values if value > 0),
            })
        new_total = sum(int(r[ev_key]) for r in rows)
        edited_total = sum(int(r[ed_key]) for r in rows)
        output[kind] = {
            "rows": {
                "density_gt_zero_rows": len(dense),
                "density_gt_zero_share": len(dense) / len(rows) if rows else 0.0,
                "new_gross_events": new_total,
                "event_rows": sum(1 for r in rows if int(r[ev_key]) > 0),
                "event_repos": len({r["repo_id"] for r in rows if int(r[ev_key]) > 0}),
                "edited_in_place": edited_total,
                "edited_share": edited_total / new_total if new_total else None,
                "edited_repos": len({r["repo_id"] for r in rows if int(r[ed_key]) > 0}),
            },
            "range": {
                "repos_with_range_gt_zero": sum(1 for item in ranges if item["range"] > 0),
                "max_range": max((item["range"] for item in ranges), default=0.0),
                "by_repo": ranges,
            },
        }
    return output


def _head_rows(jobs: list[dict[str, Any]], cfg: Any, timeout: int,
               requires_typed: set[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for job in sorted(jobs, key=lambda item: (item["lang_group"], int(item["repo_id"]))):
        analyzer = RepoAnalyzer(
            Path(job["cache"]) / job["repo_id"], cfg, job["full_name"],
            job["lang_group"], timeout,
            requires_typed=job["repo_id"] in requires_typed,
        )
        analysis = analyzer.analyze("HEAD")
        blobs = analysis["blobs"]
        own_loc = 0
        for path, blob in sorted(blobs.items()):
            text = analyzer.revfiles.content("HEAD", path)
            if text is not None:
                own_loc += _nonempty_lines(text)
        row: dict[str, Any] = {
            "repo_id": job["repo_id"],
            "lang_group": job["lang_group"],
            "full_name": job["full_name"],
            "head_sha": "",
            "own_files": len(blobs),
            "own_loc": own_loc,
            "missing_blobs": analysis["missing_blobs"],
            "requires_typed": int(job["repo_id"] in requires_typed),
        }
        for kind in analyzer.kinds:
            count = len(analysis["occurrences"][kind])
            row[kind] = count
            row[f"{kind}_per_kloc"] = 1000.0 * count / own_loc if own_loc else 0.0
        rows.append(row)
    return rows


def _head_sha(repo_dir: Path, timeout: int) -> str:
    return wc._run_git(["rev-parse", "HEAD"], repo_dir, timeout).decode().strip()


def _fill_head_sha(rows: list[dict[str, Any]], cache: Path, timeout: int) -> None:
    for row in rows:
        row["head_sha"] = _head_sha(cache / row["repo_id"], timeout)


def _pilot_thresholds(rows: Sequence[dict[str, Any]],
                      head_rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for lang, kinds in NEW_KINDS_BY_LANG.items():
        lang_rows = [row for row in rows if row["lang_group"] == lang]
        lang_head = [row for row in head_rows if row["lang_group"] == lang]
        for kind in kinds:
            head_occ = sum(int(row.get(kind, 0)) for row in lang_head)
            head_repos = sum(1 for row in lang_head if int(row.get(kind, 0)) > 0)
            ranges = []
            for repo_id in sorted({row["repo_id"] for row in lang_rows}, key=int):
                values = [
                    float(item[f"density_{kind}"])
                    for item in lang_rows if item["repo_id"] == repo_id
                ]
                if values:
                    ranges.append(max(values) - min(values))
            passed = bool(head_occ > 0 and any(value > 0 for value in ranges))
            output[f"{lang}:{kind}"] = {
                "language": lang, "kind": kind,
                "head_occurrences": head_occ,
                "head_repos_with_any": head_repos,
                "repos_with_dose_range_gt_zero": sum(1 for value in ranges if value > 0),
                "control_jev_passed": True,
                "passed": passed,
            }
    return output


def _run_analysis(args: argparse.Namespace, *, pilot: bool) -> int:
    canonical_path = Path(args.canonical)
    canonical_rows = _read_csv(canonical_path)
    rows = _model_rows(canonical_rows, pilot)
    _validate_selection(rows, pilot)
    cache = Path(args.cache)
    requires_typed = load_requires_typed(Path(args.rules_python))
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[row["repo_id"]].append(row)
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    jobs = [{
        "repo_id": repo_id,
        "full_name": grouped[repo_id][0]["full_name"],
        "lang_group": grouped[repo_id][0]["lang_group"],
        "rows": grouped[repo_id],
        "cache": str(cache),
        "work": str(work / "repos"),
        "requires_typed": sorted(requires_typed),
    } for repo_id in sorted(grouped, key=int)]
    for job in jobs:
        if not (cache / job["repo_id"]).is_dir():
            raise DebtKindsError(f"clone missing: {cache / job['repo_id']}")
    cfg = load_config(Path(args.config))
    timeout = cfg.limits.git_timeout_seconds
    config_resolved = str(Path(args.config).resolve())
    if args.workers <= 1:
        _init_worker(config_resolved, timeout)
        results = [_analyze_repo(job) for job in jobs]
    else:
        context = multiprocessing.get_context("fork")
        with ProcessPoolExecutor(
            max_workers=args.workers, mp_context=context,
            initializer=_init_worker, initargs=(config_resolved, timeout),
        ) as pool:
            futures = [pool.submit(_analyze_repo, job) for job in jobs]
            results = [future.result() for future in as_completed(futures)]
    errors = sorted(
        f"repo {res['repo_id']}: {error}"
        for res in results for error in res["errors"]
    )
    row_by_key = {
        (str(item["repo_id"]), item["sha"]): item
        for res in results for item in res["rows"]
    }
    missing_keys = [
        (row["repo_id"], row["sha"]) for row in rows
        if (row["repo_id"], row["sha"]) not in row_by_key
    ]
    rows_out = [
        row_by_key[(row["repo_id"], row["sha"])]
        for row in rows if (row["repo_id"], row["sha"]) in row_by_key
    ]
    validation = _validation_bucket()
    for res in results:
        for key in validation:
            validation[key].extend(res["validation"][key])
    prefix = Path(args.prefix)
    row_columns = _row_columns()
    _write_csv(prefix.with_name(prefix.name + "_rows.csv"), row_columns, rows_out)
    edit_columns = ["repo_id", "sha"]
    for kinds in NEW_KINDS_BY_LANG.values():
        for kind in kinds:
            for column in (f"new_occurrences_{kind}", f"edited_in_place_{kind}"):
                if column not in edit_columns:
                    edit_columns.append(column)
    edit_rows = []
    for row in rows_out:
        item = {"repo_id": row["repo_id"], "sha": row["sha"]}
        for kind in NEW_KINDS_BY_LANG[row["lang_group"]]:
            item[f"new_occurrences_{kind}"] = row[f"new_gross_{kind}"]
            item[f"edited_in_place_{kind}"] = row[f"edited_in_place_{kind}"]
        edit_rows.append(item)
    _write_csv(prefix.with_name(prefix.name + "_edited_in_place.csv"), edit_columns, edit_rows)
    summary: dict[str, Any] = {
        "task": TASK,
        "seed": SEED,
        "mode": "pilot" if pilot else "full",
        "inputs": {
            "canonical": str(canonical_path),
            "canonical_sha256": _sha256(canonical_path),
            "cache": str(cache),
            "config": str(Path(args.config).resolve()),
            "rules_python": str(Path(args.rules_python)),
            "requires_typed_repos": len(requires_typed),
        },
        "sample": {
            "rows": len(rows_out),
            "rows_missing_after_errors": len(missing_keys),
            "repos": len({row["repo_id"] for row in rows_out}),
            "python_rows": sum(1 for row in rows_out if row["lang_group"] == "python"),
            "python_repos": len({row["repo_id"] for row in rows_out if row["lang_group"] == "python"}),
            "ts_js_rows": sum(1 for row in rows_out if row["lang_group"] == "ts_js"),
            "ts_js_repos": len({row["repo_id"] for row in rows_out if row["lang_group"] == "ts_js"}),
        },
        "validation": {key: len(value) for key, value in validation.items()},
        "validation_detail": validation,
        "errors": errors,
        "by_language": {},
    }
    for lang in NEW_KINDS_BY_LANG:
        subset = [row for row in rows_out if row["lang_group"] == lang]
        summary["by_language"][lang] = {
            "rows": len(subset),
            "repos": len({row["repo_id"] for row in subset}),
            "by_kind": _descriptive(subset, NEW_KINDS_BY_LANG[lang]) if subset else {},
        }
    if pilot:
        cfg = load_config(Path(args.config))
        head_rows = _head_rows(jobs, cfg, timeout, requires_typed)
        _fill_head_sha(head_rows, cache, timeout)
        _write_csv(prefix.with_name(prefix.name + "_head.csv"), _head_columns(), head_rows)
        summary["head"] = head_rows
        summary["pilot_repos"] = {
            lang: [{"repo_id": repo_id, "full_name": full_name} for repo_id, full_name in pairs]
            for lang, pairs in PILOT_REPOS.items()
        }
        summary["thresholds"] = _pilot_thresholds(rows_out, head_rows)
    summary_path = prefix.with_name(prefix.name + "_summary.json")
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "mode": summary["mode"],
        "rows": len(rows_out),
        "repos": summary["sample"]["repos"],
        "validation": summary["validation"],
        "errors": len(errors),
        "thresholds_passed": (
            sum(1 for item in summary.get("thresholds", {}).values() if item["passed"])
            if pilot else None
        ),
    }, ensure_ascii=False, indent=2, sort_keys=True))
    hard = any(validation[key] for key in validation) or errors or missing_keys
    return 2 if hard else 0


_GLOBALS: dict[str, Any] = {}


def _init_worker(config_path: str, timeout: int) -> None:
    _GLOBALS["config_path"] = config_path
    _GLOBALS["timeout"] = timeout
    _GLOBALS["cfg"] = load_config(Path(config_path))


# ------------------------------------------------------------------ models


def _load_numeric_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in _read_csv(path):
        row: dict[str, Any] = {}
        for key, value in raw.items():
            if key in TEXT_COLUMNS or value == "":
                row[key] = value
                continue
            try:
                row[key] = float(value)
            except ValueError:
                row[key] = value
        rows.append(row)
    return rows


def _without_edited(rows: Sequence[dict[str, Any]],
                    edited_old: dict[tuple[str, str], dict[str, int]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for row in rows:
        key = (str(row["repo_id"]), str(row["sha"]))
        entry = edited_old.get(key)
        if entry is None:
            raise DebtKindsError(f"missing old edited_in_place counts for {key}")
        item = dict(row)
        expected_deep = int(round(float(row["new_gross_deep_if"])))
        if entry["new_deep_if"] != expected_deep:
            raise DebtKindsError(
                f"{key}: old extracted deep_if {entry['new_deep_if']} != canonical {expected_deep}"
            )
        item["new_gross_deep_if"] = float(row["new_gross_deep_if"]) - entry["edited_deep_if"]
        for kind in NEW_KINDS_BY_LANG[str(row["lang_group"])]:
            new = float(row[f"new_gross_{kind}"])
            edited = float(row[f"edited_in_place_{kind}"])
            if edited < 0 or edited > new:
                raise DebtKindsError(
                    f"edited_in_place exceeds new_gross for {key}/{kind}: {edited} > {new}"
                )
            item[f"new_gross_{kind}"] = new - edited
        output.append(item)
    return output


_PLACEBO_DATA: dict[str, Any] = {}


def _placebo_worker(task: tuple[int, int]) -> dict[str, float | None]:
    replicate, base_seed = task
    data = _PLACEBO_DATA
    rng = random.Random(ma._placebo_seed(base_seed, replicate))
    n_rows = data["n_rows"]
    permuted_density: list[tuple[float, ...] | None] = [None] * n_rows
    for repo_indices in data["repo_blocks"]:
        order = list(repo_indices)
        rng.shuffle(order)
        for target, source in zip(repo_indices, order):
            permuted_density[target] = data["raw_density"][source]
    common_positions = data["common_positions"]
    raw_rows: list[tuple[float, ...]] = []
    x_common: list[list[float]] = []
    for index in range(n_rows):
        raw = permuted_density[index]
        if raw is None:
            raise DebtKindsError("placebo permutation left an empty row")
        raw_rows.append(raw)
        covs = data["covariates"][index]
        x_common.append([
            math.log1p(sum(raw[pos] for pos in common_positions)),
            *covs,
        ])
    result: dict[str, float | None] = {}
    common_names = ("density_total", "log_files_touched", "log_touched_loc")
    if data["fit_common"]:
        try:
            fit = wra.fit_conditional_poisson_design(
                data["y_common"], x_common, common_names, data["offset"], data["repos"],
            )
            result["common_rr"] = math.exp(fit.coefficient("density_total") * data["gap"])
        except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError,
                OverflowError, KeyError, DebtKindsError):
            result["common_rr"] = None
    else:
        result["common_rr"] = None
    for kind in data["fit_kinds"]:
        design_kinds = data["design_kinds"][kind]
        positions = data["design_positions"][kind]
        x_kind = [
            [math.log1p(raw[pos]) for pos in positions] + data["covariates"][index]
            for index, raw in enumerate(raw_rows)
        ]
        kind_names = tuple(f"density_{item}" for item in design_kinds) + (
            "log_files_touched", "log_touched_loc",
        )
        try:
            fit = wra.fit_conditional_poisson_design(
                data["y_kind"][kind], x_kind, kind_names,
                data["offset"], data["repos"],
            )
            own = fit.coefficient(f"density_{kind}")
            share = 1.0 / (len(design_kinds) - 1)
            delta = own - share * sum(
                fit.coefficient(f"density_{other}")
                for other in design_kinds if other != kind
            )
            result[f"kind_{kind}_rr"] = math.exp(delta)
        except (fm.FitError, fm.SchemaError, ValueError, ZeroDivisionError,
                OverflowError, KeyError):
            result[f"kind_{kind}_rr"] = None
    return result


def analyze_placebo(rows: Sequence[dict[str, Any]], *,
                    feature_kinds: Sequence[str], common_kinds: Sequence[str],
                    new_kinds: Sequence[str], gap: float,
                    observed: dict[str, float | None], replicates: int,
                    seed: int, workers: int,
                    design_plan: dict[str, Any] | None = None) -> dict[str, Any]:
    global _PLACEBO_DATA
    if replicates <= 0:
        return {"replicates": 0, "seed": seed}
    feature_kinds = tuple(feature_kinds)
    common_kinds = tuple(common_kinds)
    new_kinds = tuple(new_kinds)
    positions = {kind: index for index, kind in enumerate(feature_kinds)}
    missing = [kind for kind in common_kinds if kind not in positions]
    if missing:
        raise DebtKindsError(f"common kinds absent from feature design: {missing}")
    if design_plan is None:
        design_plan = build_design_plan(
            rows, new_kinds=new_kinds, feature_kinds=feature_kinds,
        )
    fit_kinds = [
        kind for kind in new_kinds
        if observed.get(f"kind_{kind}_rr") is not None
        and design_plan[kind]["status"] == "ok"
    ]
    design_positions = {
        kind: [positions[item] for item in design_plan[kind]["design_kinds"]]
        for kind in fit_kinds
    }
    design_kind_names = {
        kind: tuple(design_plan[kind]["design_kinds"])
        for kind in fit_kinds
    }
    repo_indices: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        repo_indices[str(row["repo_id"])].append(index)
    _PLACEBO_DATA = {
        "n_rows": len(rows),
        "feature_kinds": feature_kinds,
        "common_positions": [positions[kind] for kind in common_kinds],
        "new_kinds": new_kinds,
        "fit_kinds": fit_kinds,
        "design_positions": design_positions,
        "design_kinds": design_kind_names,
        "fit_common": observed.get("common_rr") is not None,
        "repo_blocks": [repo_indices[repo] for repo in sorted(repo_indices)],
        "raw_density": [
            tuple(float(row[f"density_{kind}"]) for kind in feature_kinds)
            for row in rows
        ],
        "covariates": [
            [math.log(float(row["files_touched"])), math.log(float(row["touched_loc"]))]
            for row in rows
        ],
        "offset": [math.log(float(row["added_own_lines"])) for row in rows],
        "repos": [str(row["repo_id"]) for row in rows],
        "y_common": [
            sum(float(row[f"new_gross_{kind}"]) for kind in common_kinds)
            for row in rows
        ],
        "y_kind": {
            kind: [float(row[f"new_gross_{kind}"]) for row in rows]
            for kind in new_kinds
        },
        "gap": gap,
    }
    tasks = [(replicate, seed) for replicate in range(replicates)]
    try:
        if workers <= 1:
            results = [_placebo_worker(task) for task in tasks]
        else:
            context = multiprocessing.get_context("fork")
            with context.Pool(processes=workers) as pool:
                results = pool.map(_placebo_worker, tasks, chunksize=1)
    finally:
        _PLACEBO_DATA = {}
    output: dict[str, Any] = {"replicates": replicates, "seed": seed}
    for key in ["common_rr"] + [f"kind_{kind}_rr" for kind in new_kinds]:
        values = [float(item[key]) for item in results if item.get(key) is not None]
        failures = replicates - len(values)
        observed_value = observed.get(key)
        if not values:
            output[key] = {
                "observed": observed_value, "failures": failures, "valid": 0,
                "passed": None, "reason": "no valid permutations",
            }
            continue
        lo, hi = fm.percentile_ci(values)
        median = statistics.median(values)
        if observed_value is not None:
            median_ok = 0.90 <= median <= 1.10
            outside = observed_value < lo or observed_value > hi
            passed = bool(median_ok and outside)
            reason = "passed" if passed else (
                "median outside [0.90,1.10]" if not median_ok
                else "observed inside central 95%"
            )
        else:
            passed = None
            reason = "observed unavailable"
        output[key] = {
            "observed": observed_value, "median": median, "lo": lo, "hi": hi,
            "failures": failures, "valid": len(values), "passed": passed,
            "reason": reason,
        }
    return output


def _checkpoint_fingerprint(rows: Sequence[dict[str, Any]], *,
                            new_kinds: Sequence[str],
                            feature_kinds: Sequence[str],
                            common_kinds: Sequence[str], gap: float,
                            boot: int, seed: int,
                            placebo_replicates: int,
                            placebo_seed: int) -> str:
    payload = {
        "version": 1, "design_rule": "cell-support-v1", "rows": len(rows),
        "keys": sorted({(str(row["repo_id"]), str(row["sha"])) for row in rows}),
        "row_values": sorted((
            str(row["repo_id"]), str(row["sha"]),
            tuple(float(row[f"new_gross_{kind}"]) for kind in feature_kinds),
            tuple(float(row[f"density_{kind}"]) for kind in feature_kinds),
        ) for row in rows),
        "new_kinds": list(new_kinds), "feature_kinds": list(feature_kinds),
        "common_kinds": list(common_kinds), "gap": gap,
        "boot": boot, "seed": seed,
        "placebo_replicates": placebo_replicates, "placebo_seed": placebo_seed,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _read_model_checkpoint(path: Path | None, fingerprint: str) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    if data.get("fingerprint") != fingerprint:
        return {}
    results = data.get("results")
    return results if isinstance(results, dict) else {}


def _write_model_checkpoint(path: Path | None, fingerprint: str,
                            results: dict[str, Any]) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"fingerprint": fingerprint, "results": results}
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)


def build_design_plan(rows: Sequence[dict[str, Any]], *,
                      new_kinds: Sequence[str],
                      feature_kinds: Sequence[str]) -> dict[str, Any]:
    """Outcome-specific diagonal designs under the frozen small-cell rule.

    A context column enters one outcome model only when rows exposed to that
    context contain at least 10 events of the outcome from at least 5
    repositories.  This is the cell-support rule of the frozen analysis plan;
    enforcing it at design time also prevents exact conditional-Poisson
    separation caused by columns whose exposed rows cannot identify a finite
    coefficient.
    """
    plan: dict[str, Any] = {}
    for target in new_kinds:
        outcome = f"new_gross_{target}"
        support: dict[str, Any] = {}
        retained: list[str] = []
        for feature in feature_kinds:
            selected = [
                row for row in rows if float(row[f"density_{feature}"]) > 0
            ]
            events = sum(float(row[outcome]) for row in selected)
            repos = {
                str(row["repo_id"]) for row in selected
                if float(row[outcome]) > 0
            }
            keep = (
                events >= fm.SPARSE_CELL_EVENTS
                and len(repos) >= fm.SPARSE_CELL_REPOS
            )
            support[feature] = {
                "events_in_exposed": int(events),
                "repos_in_exposed": len(repos),
                "included": keep,
            }
            if keep:
                retained.append(feature)
        if target not in retained:
            status = "target_cell_sparse"
        elif len(retained) < 2:
            status = "too_few_supported_contexts"
        else:
            status = "ok"
        plan[target] = {
            "design_kinds": retained,
            "dropped_sparse_cells": [
                feature for feature in feature_kinds if feature not in retained
            ],
            "support": support,
            "status": status,
        }
    return plan


def _design_unavailable(rows: Sequence[dict[str, Any]], kind: str,
                        plan_entry: dict[str, Any]) -> dict[str, Any]:
    design_kinds = tuple(plan_entry["design_kinds"])
    sparse = ma.sparse_info(
        rows, f"new_gross_{kind}", kinds=design_kinds,
    ) if design_kinds else {
        "total_events": int(sum(float(row[f"new_gross_{kind}"]) for row in rows)),
        "event_repos": len({
            str(row["repo_id"]) for row in rows
            if float(row[f"new_gross_{kind}"]) > 0
        }),
        "sparse": True,
        "cells": {},
    }
    return {
        "sparse": sparse,
        "sparse_outcome": sparse["sparse"],
        "available": False,
        "error": f"diagonal design unavailable: {plan_entry['status']}",
        "design_kinds": list(design_kinds),
        "dropped_sparse_cells": list(plan_entry["dropped_sparse_cells"]),
        "design_status": plan_entry["status"],
    }


def _analyze_sensitivity(rows: Sequence[dict[str, Any]], *,
                         new_kinds: Sequence[str], feature_kinds: Sequence[str],
                         common_kinds: Sequence[str], gap: float,
                         boot: int, seed: int, workers: int,
                         placebo_replicates: int, placebo_seed: int,
                         checkpoint: Path | None = None,
                         design_plan: dict[str, Any] | None = None) -> dict[str, Any]:
    fingerprint = _checkpoint_fingerprint(
        rows, new_kinds=new_kinds, feature_kinds=feature_kinds,
        common_kinds=common_kinds, gap=gap, boot=boot, seed=seed,
        placebo_replicates=placebo_replicates, placebo_seed=placebo_seed,
    )
    results = _read_model_checkpoint(checkpoint, fingerprint)
    if design_plan is None:
        design_plan = build_design_plan(
            rows, new_kinds=new_kinds, feature_kinds=feature_kinds,
        )
    if "common" not in results:
        results["common"] = wra.analyze_fe_common(
            rows, gap=gap, boot=boot, seed=seed, workers=workers,
            kinds=common_kinds,
        )
        _write_model_checkpoint(checkpoint, fingerprint, results)
    common = results["common"]
    kinds: dict[str, Any] = dict(results.get("kinds", {}))
    for kind in new_kinds:
        if kind not in kinds:
            plan_entry = design_plan[kind]
            design_kinds = tuple(plan_entry["design_kinds"])
            if plan_entry["status"] != "ok":
                kinds[kind] = _design_unavailable(rows, kind, plan_entry)
            else:
                kinds[kind] = wra.analyze_fe_kind(
                    rows, kind, boot=boot, seed=seed, workers=workers,
                    kinds=design_kinds, sparse_kinds=design_kinds,
                )
                kinds[kind]["design_kinds"] = list(design_kinds)
                kinds[kind]["dropped_sparse_cells"] = list(
                    plan_entry["dropped_sparse_cells"]
                )
                kinds[kind]["design_status"] = plan_entry["status"]
            results["kinds"] = kinds
            _write_model_checkpoint(checkpoint, fingerprint, results)
    pvals = {kind: kinds[kind].get("bootstrap_p_direction") for kind in new_kinds}
    holm = ma.holm_adjust(pvals, m=len(new_kinds))
    for kind in new_kinds:
        kinds[kind]["p_holm"] = holm.get(kind)
    results["kinds"] = kinds
    mundlak: dict[str, Any] = dict(results.get("mundlak", {}))
    if "common" not in mundlak:
        mundlak["common"] = wra.analyze_mundlak_common(
            rows, gap=gap, boot=boot, seed=seed, workers=workers,
            kinds=common_kinds,
        )
        results["mundlak"] = mundlak
        _write_model_checkpoint(checkpoint, fingerprint, results)
    mundlak_kinds: dict[str, Any] = dict(mundlak.get("kinds", {}))
    for kind in new_kinds:
        if kind not in mundlak_kinds:
            plan_entry = design_plan[kind]
            design_kinds = tuple(plan_entry["design_kinds"])
            if plan_entry["status"] != "ok":
                mundlak_kinds[kind] = _design_unavailable(rows, kind, plan_entry)
            else:
                mundlak_kinds[kind] = wra.analyze_mundlak_kind(
                    rows, kind, boot=boot, seed=seed, workers=workers,
                    kinds=design_kinds, sparse_kinds=design_kinds,
                )
                mundlak_kinds[kind]["design_kinds"] = list(design_kinds)
                mundlak_kinds[kind]["dropped_sparse_cells"] = list(
                    plan_entry["dropped_sparse_cells"]
                )
                mundlak_kinds[kind]["design_status"] = plan_entry["status"]
            mundlak["kinds"] = mundlak_kinds
            results["mundlak"] = mundlak
            _write_model_checkpoint(checkpoint, fingerprint, results)
    mundlak["kinds"] = mundlak_kinds
    results["mundlak"] = mundlak
    observed = {
        "common_rr": common.get("rr") if common.get("available") else None,
    }
    for kind in new_kinds:
        entry = kinds[kind]
        observed[f"kind_{kind}_rr"] = (
            entry.get("rr") if entry.get("available")
            and not entry.get("sparse_outcome") else None
        )
    if "placebo" not in results:
        results["placebo"] = analyze_placebo(
            rows, feature_kinds=feature_kinds, common_kinds=common_kinds,
            new_kinds=new_kinds, gap=gap, observed=observed,
            replicates=placebo_replicates, seed=placebo_seed, workers=workers,
            design_plan=design_plan,
        )
        _write_model_checkpoint(checkpoint, fingerprint, results)
    _write_model_checkpoint(checkpoint, fingerprint, results)
    return {
        "common": common,
        "kinds": kinds,
        "mundlak": {"common": mundlak["common"], "kinds": mundlak_kinds},
        "placebo": results["placebo"],
        "design_plan": design_plan,
    }


def _ci_pair(ci: Any) -> tuple[Any, Any]:
    if not isinstance(ci, dict):
        return None, None
    return ci.get("lo"), ci.get("hi")


def _model_flat_rows(language: str, sensitivity: str,
                     block: dict[str, Any], new_kinds: Sequence[str]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    common = block["common"]
    mundlak_common = block["mundlak"]["common"]
    placebo_common = block["placebo"].get("common_rr", {})
    lo, hi = _ci_pair(common.get("ci"))
    mwi_lo, mwi_hi = _ci_pair(mundlak_common.get("ci_within"))
    mbe_lo, mbe_hi = _ci_pair(mundlak_common.get("ci_between"))
    output.append({
        "language": language, "sensitivity": sensitivity, "section": "common",
        "kind": "common", "events": common.get("events"),
        "n_obs": common.get("n_obs"), "n_repos": common.get("n_repos"),
        "effective_repos": common.get("effective_repos"),
        "beta": common.get("beta"), "delta": "", "rr": common.get("rr"),
        "ci_lo": lo, "ci_hi": hi, "verdict": common.get("verdict"),
        "p_holm": "",
        "mundlak_rr_within": mundlak_common.get("rr_within"),
        "mundlak_ci_within_lo": mwi_lo, "mundlak_ci_within_hi": mwi_hi,
        "mundlak_verdict_within": mundlak_common.get("verdict_within"),
        "mundlak_rr_between": mundlak_common.get("rr_between"),
        "mundlak_ci_between_lo": mbe_lo, "mundlak_ci_between_hi": mbe_hi,
        "mundlak_verdict_between": mundlak_common.get("verdict_between"),
        "placebo_median": placebo_common.get("median"),
        "placebo_lo": placebo_common.get("lo"),
        "placebo_hi": placebo_common.get("hi"),
        "placebo_passed": placebo_common.get("passed"),
        "bootstrap_failures": (common.get("bootstrap") or {}).get("failures"),
        "design_kinds": "", "dropped_sparse_cells": "",
        "note": common.get("error", ""),
    })
    for kind in new_kinds:
        entry = block["kinds"][kind]
        mundlak = block["mundlak"]["kinds"][kind]
        placebo = block["placebo"].get(f"kind_{kind}_rr", {})
        lo, hi = _ci_pair(entry.get("ci"))
        mwi_lo, mwi_hi = _ci_pair(mundlak.get("ci_within"))
        mbe_lo, mbe_hi = _ci_pair(mundlak.get("ci_between"))
        note = entry.get("error", "")
        if entry.get("sparse_outcome"):
            sparse = entry.get("sparse", {})
            sparse_note = (
                f"sparse: {sparse.get('total_events')} events / "
                f"{sparse.get('event_repos')} repos"
            )
            note = f"{sparse_note}; {note}" if note else sparse_note
        output.append({
            "language": language, "sensitivity": sensitivity, "section": "kind",
            "kind": kind, "events": entry.get("events"),
            "n_obs": entry.get("n_obs"), "n_repos": entry.get("n_repos"),
            "effective_repos": entry.get("effective_repos"),
            "beta": json.dumps(entry.get("beta"), sort_keys=True) if entry.get("beta") else "",
            "delta": entry.get("delta"), "rr": entry.get("rr"),
            "ci_lo": lo, "ci_hi": hi, "verdict": entry.get("verdict"),
            "p_holm": entry.get("p_holm"),
            "mundlak_rr_within": mundlak.get("rr_within"),
            "mundlak_ci_within_lo": mwi_lo, "mundlak_ci_within_hi": mwi_hi,
            "mundlak_verdict_within": mundlak.get("verdict_within"),
            "mundlak_rr_between": mundlak.get("rr_between"),
            "mundlak_ci_between_lo": mbe_lo, "mundlak_ci_between_hi": mbe_hi,
            "mundlak_verdict_between": mundlak.get("verdict_between"),
            "placebo_median": placebo.get("median"),
            "placebo_lo": placebo.get("lo"),
            "placebo_hi": placebo.get("hi"),
            "placebo_passed": placebo.get("passed"),
            "bootstrap_failures": (entry.get("bootstrap") or {}).get("failures"),
            "design_kinds": ";".join(entry.get("design_kinds") or []),
            "dropped_sparse_cells": ";".join(entry.get("dropped_sparse_cells") or []),
            "note": note,
        })
    return output


def cmd_models(args: argparse.Namespace) -> int:
    rows_path = Path(args.rows)
    rows = _load_numeric_rows(rows_path)
    _validate_selection([{key: str(value) for key, value in row.items()} for row in rows], pilot=False)
    edited_old = wra.load_edited_counts(Path(args.old_edited))
    rows_without = _without_edited(rows, edited_old)
    summary_path = Path(args.summary) if args.summary else Path(args.prefix).with_name(
        Path(args.prefix).name + "_model_summary.json"
    )
    if summary_path.exists():
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    else:
        summary = {"task": TASK}
    summary.update({
        "task": TASK,
        "inputs": {
            "rows": str(rows_path),
            "rows_sha256": _sha256(rows_path),
            "old_edited": str(Path(args.old_edited)),
            "old_edited_sha256": _sha256(Path(args.old_edited)),
        },
        "settings": {
            "boot": args.boot,
            "placebo_replicates": args.placebo_replicates,
            "seed": args.seed,
            "placebo_seed": args.placebo_seed,
            "workers": args.workers,
            "equivalence_band": list(fm.EQUIVALENCE_BAND),
            "feature_kinds": FEATURE_KINDS_BY_LANG,
            "common_kinds": COMMON_KINDS_BY_LANG,
            "new_kinds": NEW_KINDS_BY_LANG,
        },
        "languages": {},
    })
    flat_rows: list[dict[str, Any]] = []
    for lang in ("python", "ts_js"):
        subset = [row for row in rows if row["lang_group"] == lang]
        subset_without = [row for row in rows_without if row["lang_group"] == lang]
        common_kinds = COMMON_KINDS_BY_LANG[lang]
        feature_kinds = FEATURE_KINDS_BY_LANG[lang]
        new_kinds = NEW_KINDS_BY_LANG[lang]
        design_plan = build_design_plan(
            subset, new_kinds=new_kinds, feature_kinds=feature_kinds,
        )
        q1, q3 = fm.quartiles(fm.common_exposure(subset, kinds=common_kinds))
        gap = q3 - q1
        primary = _analyze_sensitivity(
            subset, new_kinds=new_kinds, feature_kinds=feature_kinds,
            common_kinds=common_kinds, gap=gap, boot=args.boot,
            seed=args.seed, workers=args.workers,
            placebo_replicates=args.placebo_replicates,
            placebo_seed=args.placebo_seed,
            checkpoint=Path(args.model_work) / f"{lang}_primary.json",
            design_plan=design_plan,
        )
        without = _analyze_sensitivity(
            subset_without, new_kinds=new_kinds, feature_kinds=feature_kinds,
            common_kinds=common_kinds, gap=gap, boot=args.boot,
            seed=args.seed, workers=args.workers,
            placebo_replicates=args.placebo_replicates,
            placebo_seed=args.placebo_seed,
            checkpoint=Path(args.model_work) / f"{lang}_without_edited.json",
            design_plan=design_plan,
        )
        summary["languages"][lang] = {
            "rows": len(subset),
            "repos": len({row["repo_id"] for row in subset}),
            "gap": {"q1": q1, "q3": q3, "gap": gap},
            "design_plan": design_plan,
            "primary": primary,
            "without_edited": without,
        }
        flat_rows.extend(_model_flat_rows(lang, "primary", primary, new_kinds))
        flat_rows.extend(_model_flat_rows(lang, "without_edited", without, new_kinds))
    prefix = Path(args.prefix)
    _write_csv(prefix.with_name(prefix.name + "_models.csv"), MODEL_COLUMNS, flat_rows)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "python_common_rr": summary["languages"]["python"]["primary"]["common"].get("rr"),
        "ts_js_common_rr": summary["languages"]["ts_js"]["primary"]["common"].get("rr"),
        "model_rows": len(flat_rows),
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    def add_analysis(name: str, prefix: str, work: str) -> argparse.ArgumentParser:
        cmd = sub.add_parser(name)
        cmd.add_argument("--canonical", default=DEFAULT_CANONICAL)
        cmd.add_argument("--cache", default=DEFAULT_CACHE)
        cmd.add_argument("--config", default=DEFAULT_CONFIG)
        cmd.add_argument("--rules-python", default=DEFAULT_RULES_PYTHON)
        cmd.add_argument("--prefix", default=prefix)
        cmd.add_argument("--work", default=work)
        cmd.add_argument("--workers", type=int, default=10)
        return cmd

    add_analysis(
        "pilot", "data/mimicry/python_ts_debt_kinds_pilot_2026-12-20",
        "tmp/031_pilot",
    )
    add_analysis(
        "analyze", "data/mimicry/python_ts_debt_kinds_2026-12-20",
        "tmp/031_full",
    )
    models = sub.add_parser("models")
    models.add_argument("--rows", default="data/mimicry/python_ts_debt_kinds_2026-12-20_rows.csv")
    models.add_argument("--old-edited", default=DEFAULT_OLD_EDITED)
    models.add_argument("--prefix", default="data/mimicry/python_ts_debt_kinds_2026-12-20")
    models.add_argument("--summary", default="data/mimicry/python_ts_debt_kinds_2026-12-20_model_summary.json")
    models.add_argument("--boot", type=int, default=1000)
    models.add_argument("--placebo-replicates", type=int, default=1000)
    models.add_argument("--seed", type=int, default=20261219)
    models.add_argument("--placebo-seed", type=int, default=20261220)
    models.add_argument("--workers", type=int, default=12)
    models.add_argument("--model-work", default="tmp/031_models")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.command == "pilot":
        return _run_analysis(args, pilot=True)
    if args.command == "analyze":
        return _run_analysis(args, pilot=False)
    if args.command == "models":
        return cmd_models(args)
    raise DebtKindsError(f"unknown command {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
