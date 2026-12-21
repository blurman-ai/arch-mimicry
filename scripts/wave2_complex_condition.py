#!/usr/bin/env python3
"""#032 frozen wave-2 scan: complex_condition in Python, TS/JS and Java.

Subcommands:
  analyze   extract rows: exposure density, new gross occurrences, edited-in-place
            subtraction and the new/existing file split for every model commit;
  validate  cross-check machinery against canonical wave-1 columns.

Frozen measurement design, identical to #031:
  * occurrence fingerprint = normalized parse-tree shape of the condition,
    names and literals erased;
  * new (gross) = fingerprint multiset excess of commit over parent, occurrences
    preferring those intersecting added diff lines;
  * edited-in-place = nearest parent precedent of the same kind whose block span
    maps through the commit hunks into the new occurrence span — subtracted;
  * exposure density = occurrences in parent versions of touched own files
    per 1000 touched parent lines;
  * wave-2 addition (frozen, validated in exploratory T1): every new occurrence
    is tagged by whether its file existed in the parent — the new/existing split.

The clone caches are read-only; git lazy fetching is disabled.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import multiprocessing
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
import java_catch_kinds as jck  # noqa: E402
import precedent_similarity as ps  # noqa: E402
import wave1_canonical as wc  # noqa: E402
from archmimicry.commits import RevFiles  # noqa: E402
from archmimicry.config import load_config  # noqa: E402
from archmimicry.debt_kinds_w2 import KIND, complex_of  # noqa: E402
from archmimicry.owncode import (  # noqa: E402
    Category, classify_file, non_code_segments_for_diff,
)

TASK = "032"
SEED = 20261221
CHECKPOINT_VERSION = 1
CHECK_KINDS = ("swallowed_error", "deep_if")
KIND_ATTR = {"swallowed_error": "swallowed", "deep_if": "deep_if"}
CONTROL_KINDS = ("swallowed_error", "deep_if")

WAVE1_CACHE = "/home/localadm/projects/arch-mimicry/data/corpora/wave1/data/cache/repos"
WAVE1_CANONICAL = "data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv"
WAVE1_CONFIG = "configs/wave1.yaml"
JAVA_CACHE = "/home/localadm/projects/arch-mimicry/tmp/wave7_026/cache/repos"
JAVA_CANONICAL = "data/mimicry/java_random_extended_2026-12-20_commit_samples_canonical.csv"
JAVA_CONFIG = "configs/java_random_026.yaml"

EXPECTED = {
    "python": (2123, 190),
    "ts_js": (2687, 233),
    "java": (1238, 140),
}

TEXT_COLUMNS = {
    "repo_id", "lang_group", "attribution_role", "sha", "full_name",
    "committed_at", "attribution_kind",
}


class Wave2Error(RuntimeError):
    """Input data or frozen rule does not allow the #032 step."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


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


ROW_COLUMNS = [
    "repo_id", "lang_group", "full_name", "sha", "committed_at",
    "added_own_lines", "files_touched", "touched_loc",
    "touched_parent_loc", "computed_files_touched", "computed_added_own_lines",
    f"density_{KIND}",
    "density_swallowed_error", "density_deep_if",
    f"flag_{KIND}",
    f"new_gross_{KIND}",
    f"edited_in_place_{KIND}",
    f"new_gross_without_edited_{KIND}",
    f"new_file_{KIND}",
    f"existing_file_{KIND}",
    "check_new_gross_swallowed_error", "check_new_gross_deep_if",
]


class RepoAnalyzer:
    """Own-code occurrences of complex_condition and check kinds in one clone."""

    def __init__(self, repo_dir: Path, cfg: Any, full_name: str,
                 lang_group: str, timeout: int):
        self.repo_dir = repo_dir
        self.cfg = cfg
        self.full_name = full_name
        self.lang_group = lang_group
        self.timeout = timeout
        self.revfiles = RevFiles(
            repo_dir, cfg, full_name, lang_group, timeout,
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
        count_kinds = (KIND,) + CHECK_KINDS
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
            by_kind[KIND] = complex_of(parsed)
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
    output = {
        "repo_id": row["repo_id"],
        "lang_group": row["lang_group"],
        "full_name": row["full_name"],
        "sha": sha,
        "committed_at": row["committed_at"],
        "added_own_lines": int(float(row["added_own_lines"])),
        "files_touched": int(float(row["files_touched"])),
        "touched_loc": int(float(row["touched_loc"])),
        "touched_parent_loc": touched_parent_loc,
        "computed_files_touched": len(touched),
        "computed_added_own_lines": added_lines,
    }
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
    if pre["missing_blobs"] or post["missing_blobs"]:
        validation["missing_own_blobs"].append({
            "repo_id": row["repo_id"], "sha": sha,
            "parent": pre["missing_blobs"], "post": post["missing_blobs"],
        })
    # check kinds: recompute and validate against canonical wave-1 columns
    for check_kind in CHECK_KINDS:
        pre_counter = pre["counters"][check_kind]
        post_counter = post["counters"][check_kind]
        check_count = sum((post_counter - pre_counter).values())
        output[f"check_new_gross_{check_kind}"] = check_count
        if check_count != int(float(row[f"new_gross_{check_kind}"])):
            validation["old_new_gross_mismatches"].append({
                "repo_id": row["repo_id"], "sha": sha, "kind": check_kind,
                "computed": check_count,
                "csv": int(float(row[f"new_gross_{check_kind}"])),
            })
        exposed_check = sum(
            1 for occ in pre["occurrences"][check_kind] if occ["path"] in touched_parent
        )
        output[f"density_{check_kind}"] = (
            1000.0 * exposed_check / touched_loc if touched_loc > 0 else 0.0
        )
    # the wave-2 kind
    pre_counter = pre["counters"][KIND]
    post_counter = post["counters"][KIND]
    new_count = sum((post_counter - pre_counter).values())
    exposed = sum(
        1 for occ in pre["occurrences"][KIND] if occ["path"] in touched_parent
    )
    density = 1000.0 * exposed / touched_loc if touched_loc > 0 else 0.0
    selected = jck._select_new_occurrences(
        KIND, post["occurrences"][KIND], pre_counter, post_counter, added_by_file,
    )
    if len(selected) != new_count:
        raise Wave2Error(f"candidate count mismatch {row['repo_id']}/{sha}/{KIND}")
    edited = sum(_edited_flags(
        analyzer, KIND, selected, pre["occurrences"][KIND], hunks,
    ))
    new_file_count = sum(1 for occ in selected if occ["path"] not in pre_blobs)
    output[f"density_{KIND}"] = density
    output[f"flag_{KIND}"] = int(density > 0)
    output[f"new_gross_{KIND}"] = new_count
    output[f"edited_in_place_{KIND}"] = edited
    output[f"new_gross_without_edited_{KIND}"] = new_count - edited
    output[f"new_file_{KIND}"] = new_file_count
    output[f"existing_file_{KIND}"] = new_count - new_file_count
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
    timeout = _GLOBALS["timeout"]
    cfg = _GLOBALS["cfg"]
    repo_dir = Path(job["cache"]) / job["repo_id"]
    analyzer = RepoAnalyzer(
        repo_dir, cfg, job["full_name"], job["lang_group"], timeout,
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


_GLOBALS: dict[str, Any] = {}


def _init_worker(config_path: str, timeout: int) -> None:
    _GLOBALS["config_path"] = config_path
    _GLOBALS["timeout"] = timeout
    _GLOBALS["cfg"] = load_config(Path(config_path))


def _model_rows(canonical_rows: list[dict[str, str]]) -> list[dict[str, str]]:
    rows = [
        row for row in canonical_rows
        if row["attribution_role"] == "direct_agent"
        and int(float(row["touched_loc"])) > 0
    ]
    rows.sort(key=lambda r: (int(r["repo_id"]), r["committed_at"], r["sha"]))
    return rows


def _corpus_jobs(lang: str, root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if lang in ("python", "ts_js"):
        canonical = root / WAVE1_CANONICAL
        cache = WAVE1_CACHE
        config = WAVE1_CONFIG
        rows = [row for row in _read_csv(canonical) if row["lang_group"] == lang]
    elif lang == "java":
        canonical = root / JAVA_CANONICAL
        cache = JAVA_CACHE
        config = JAVA_CONFIG
        rows = _read_csv(canonical)
    else:
        raise Wave2Error(f"unknown language {lang}")
    rows = _model_rows(rows)
    return rows, {"canonical": canonical, "cache": cache, "config": config}


def _run_analyze(args: argparse.Namespace) -> int:
    root = ROOT
    all_rows: list[dict[str, Any]] = []
    summary: dict[str, Any] = {
        "task": TASK, "seed": SEED, "inputs": {}, "by_language": {},
        "validation": {}, "errors": [],
    }
    langs = args.langs.split(",")
    for lang in langs:
        rows, meta = _corpus_jobs(lang, root)
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            grouped[row["repo_id"]].append(row)
        cache = Path(meta["cache"])
        work = Path(args.work) / lang
        work.mkdir(parents=True, exist_ok=True)
        jobs = [{
            "repo_id": repo_id,
            "full_name": grouped[repo_id][0]["full_name"],
            "lang_group": lang,
            "rows": grouped[repo_id],
            "cache": str(cache),
            "work": str(work / "repos"),
        } for repo_id in sorted(grouped, key=int)]
        missing = [job["repo_id"] for job in jobs if not (cache / job["repo_id"]).is_dir()]
        if missing:
            raise Wave2Error(f"{lang}: clones missing for {len(missing)} repos: {missing[:5]}")
        cfg = load_config(root / meta["config"])
        timeout = cfg.limits.git_timeout_seconds
        config_resolved = str((root / meta["config"]).resolve())
        print(f"{lang}: {len(rows)} rows in {len(jobs)} repos, scanning...", flush=True)
        if args.workers <= 1:
            _init_worker(config_resolved, timeout)
            results = [_analyze_repo(job) for job in jobs]
        else:
            context = multiprocessing.get_context("fork")
            with ProcessPoolExecutor(
                max_workers=args.workers, mp_context=context,
                initializer=_init_worker, initargs=(config_resolved, timeout),
            ) as pool:
                futures = {pool.submit(_analyze_repo, job): job for job in jobs}
                results = []
                done = 0
                for future in as_completed(futures):
                    results.append(future.result())
                    done += 1
                    if done % 20 == 0:
                        print(f"{lang}: {done}/{len(jobs)} repos", flush=True)
        errors = sorted(
            f"repo {res['repo_id']}: {error}"
            for res in results for error in res["errors"]
        )
        lang_rows = [item for res in results for item in res["rows"]]
        validation = _validation_bucket()
        for res in results:
            for key in validation:
                validation[key].extend(res["validation"][key])
        canonical_path = Path(meta["canonical"])
        summary["inputs"][lang] = {
            "canonical": str(canonical_path),
            "canonical_sha256": _sha256(canonical_path),
            "cache": str(cache),
            "config": config_resolved,
        }
        summary["by_language"][lang] = {
            "rows": len(lang_rows),
            "repos": len({row["repo_id"] for row in lang_rows}),
            "events": sum(int(r[f"new_gross_{KIND}"]) for r in lang_rows),
            "events_without_edited": sum(
                int(r[f"new_gross_without_edited_{KIND}"]) for r in lang_rows),
            "events_new_file": sum(int(r[f"new_file_{KIND}"]) for r in lang_rows),
            "edited_in_place": sum(int(r[f"edited_in_place_{KIND}"]) for r in lang_rows),
            "validation": {key: len(value) for key, value in validation.items()},
            "errors": len(errors),
        }
        summary["validation"][lang] = {
            key: len(value) for key, value in validation.items()
        }
        summary["errors"].extend(errors[:200])
        all_rows.extend(lang_rows)
        print(f"{lang}: done, {len(lang_rows)} rows, "
              f"{summary['by_language'][lang]['events']} events, "
              f"{len(errors)} errors", flush=True)
    prefix = Path(args.prefix)
    _write_csv(prefix.with_name(prefix.name + "_rows.csv"), ROW_COLUMNS, all_rows)
    summary_path = prefix.with_name(prefix.name + "_summary.json")
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "rows": len(all_rows),
        "by_language": summary["by_language"],
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    analyze = sub.add_parser("analyze")
    analyze.add_argument("--langs", default="python,ts_js,java")
    analyze.add_argument("--work", default="tmp/wave2_032_scan")
    analyze.add_argument("--prefix", default="data/mimicry/wave2_complex_condition_032")
    analyze.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    if args.command == "analyze":
        return _run_analyze(args)
    raise Wave2Error(f"unknown command {args.command}")


if __name__ == "__main__":
    sys.exit(main())
