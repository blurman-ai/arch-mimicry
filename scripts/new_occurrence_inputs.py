#!/usr/bin/env python3
"""Build the two input CSVs for manual_audit.py new-occurrences (#005 part 3).

Sources:
  * #003 report reports/mimicry/counter_v2_2026-12-19.md: its 20 discrepancy
    examples are re-selected with counter_v2_report._select_examples and checked
    against the numbered list in the report.
  * #003 pilot sample outcomes: the 2475 rows frozen in
    data/catalog/exports/commit_samples.csv are joined by (repo_id, sha) to the
    wave-1 #006 export (which contains the same v2 counter columns) and totals
    are checked against the #003 report.  New_gross occurrences are extracted
    from parent/commit snapshots in the read-only pilot cache with the same
    parser and selection code as #008 (precedent_similarity.py); per-row
    fingerprint multiset differences are checked against the export.
  * #012 canonical export: overlapping direct_agent rows are checked for equal
    new_gross/removed/touched_existing/dep_cycle outcomes (column names differ).

Outputs (in --out-dir):
  discrepancies.csv   20 rows: one representative occurrence for each #003
                      discrepancy example, with kind/path/fingerprint/evidence.
  occurrences.csv     every extracted new_gross occurrence (swallowed_error and
                      deep_if; 344 + 836 = 1180 in #003), one row per occurrence.
  summary.json        counts, input/output hashes, validation totals.

Usage:
  PYTHONPATH=src python scripts/new_occurrence_inputs.py \\
    --pilot-export /home/localadm/projects/arch-mimicry/data/corpora/wave1/data/catalog/exports_wave1/commit_samples.csv \\
    --canonical-export /home/localadm/projects/arch-mimicry/data/corpora/wave1/canonical_012/commit_samples_canonical.csv \\
    --cache /home/localadm/projects/arch-mimicry/data/cache/repos \\
    --out-dir tmp/wave3_005/new_occurrence_inputs
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from archmimicry.commits import RevFiles  # noqa: E402
from archmimicry.config import load_config  # noqa: E402
from archmimicry.owncode import non_code_segments_for_diff  # noqa: E402
from archmimicry.signals import cycle_outcomes  # noqa: E402

import counter_v2_report as cvr  # noqa: E402
import precedent_similarity as ps  # noqa: E402

FINGERPRINT_KINDS = ("swallowed_error", "deep_if")
DISCREPANCY_SOURCE = "reports/mimicry/counter_v2_2026-12-19.md"
OCCURRENCE_SOURCE = (
    "reports/mimicry/counter_v2_2026-12-19.md (new_gross); "
    "export wave2_006/data/catalog/exports_wave1/commit_samples.csv"
)
INPUT_COLUMNS = [
    "repo_id", "full_name", "sha", "path", "kind", "old_count", "new_count",
    "fingerprint", "evidence", "source_report",
]
KIND_COLUMNS = {
    "swallowed_error": {
        "old": "new_swallowed", "gross": "new_gross_swallowed",
        "removed": "removed_swallowed", "touched": "touched_existing_swallowed",
    },
    "deep_if": {
        "old": "new_deep_if", "gross": "new_gross_deep_if",
        "removed": "removed_deep_if", "touched": "touched_existing_deep_if",
    },
}
REPORT_TOTALS = {
    "new_swallowed": 355, "new_deep_if": 771, "new_cycle_imports": 232,
    "new_gross_swallowed": 344, "new_gross_deep_if": 836,
    "removed_swallowed": 137, "removed_deep_if": 411,
    "touched_existing_swallowed": 207, "touched_existing_deep_if": 368,
    "scc_new": 21, "scc_grown": 17, "edge_in_existing_scc": 11,
}
REPORT_NEW_GROSS_BY_ROLE = {
    ("swallowed_error", "direct_agent"): 90,
    ("swallowed_error", "inferred_agent"): 175,
    ("swallowed_error", "human_proxy"): 79,
    ("deep_if", "direct_agent"): 239,
    ("deep_if", "inferred_agent"): 256,
    ("deep_if", "human_proxy"): 341,
}
OLD_COLUMNS = (
    "sha", "committed_at", "attribution_kind", "attribution_role",
    "added_own_lines", "new_swallowed", "new_deep_if", "new_cycle_imports",
)
CANONICAL_CHECKS = (
    ("new_gross_swallowed", "new_gross_swallowed_error"),
    ("new_gross_deep_if", "new_gross_deep_if"),
    ("scc_new", "new_gross_dep_cycle"),
    ("removed_swallowed", "removed_swallowed_error"),
    ("removed_deep_if", "removed_deep_if"),
    ("touched_existing_swallowed", "touched_existing_swallowed_error"),
    ("touched_existing_deep_if", "touched_existing_deep_if"),
    ("scc_grown", "scc_grown"),
    ("edge_in_existing_scc", "edge_in_existing_scc"),
)
_EXAMPLE_RE = re.compile(
    r"^\d+\. \*\*(.+?)\*\* — `(.+?)` \(`(\d+)`\), `([0-9a-f]{40})`", re.M,
)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise SystemExit(f"{path}: empty CSV header")
        return list(reader)


def write_csv(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row[column] for column in columns})


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sum_columns(rows: list[dict[str, str]], columns: tuple[str, ...]) -> dict[str, int]:
    return {column: sum(int(row[column]) for row in rows) for column in columns}


def select_pilot_rows(frozen_path: Path, pilot_export: Path) -> list[dict[str, str]]:
    frozen = read_csv(frozen_path)
    frozen_by_key = {(row["repo_id"], row["sha"]): row for row in frozen}
    export_by_key = {
        (row["repo_id"], row["sha"]): row for row in read_csv(pilot_export)
    }
    selected: list[dict[str, str]] = []
    missing: list[str] = []
    for key, old in frozen_by_key.items():
        row = export_by_key.get(key)
        if row is None:
            missing.append(key[1])
            continue
        mismatched = [column for column in OLD_COLUMNS if old[column] != row[column]]
        if mismatched:
            raise SystemExit(
                f"pilot export row {key} differs from frozen #001 export: {mismatched}"
            )
        selected.append(row)
    if missing:
        raise SystemExit(f"{len(missing)} frozen pilot rows missing from export: {missing[:5]}")
    selected.sort(key=lambda r: (int(r["repo_id"]), r["committed_at"], r["sha"]))
    totals = sum_columns(selected, tuple(REPORT_TOTALS))
    bad = {column: (totals[column], expected)
           for column, expected in REPORT_TOTALS.items() if totals[column] != expected}
    if bad:
        raise SystemExit(f"pilot export totals do not match #003 report: {bad}")
    by_role = Counter()
    for row in selected:
        for kind, column in (("swallowed_error", "new_gross_swallowed"),
                             ("deep_if", "new_gross_deep_if")):
            by_role[(kind, row["attribution_role"])] += int(row[column])
    for key, expected in REPORT_NEW_GROSS_BY_ROLE.items():
        if by_role[key] != expected:
            raise SystemExit(
                f"#003 new_gross mismatch for {key}: {by_role[key]} != {expected}"
            )
    return selected


def verify_canonical(rows: list[dict[str, str]], path: Path) -> dict[str, Any]:
    canonical = read_csv(path)
    by_key = {(row["repo_id"], row["sha"]): row for row in canonical}
    checked = 0
    for row in rows:
        if row["attribution_role"] != "direct_agent":
            continue
        other = by_key.get((row["repo_id"], row["sha"]))
        if other is None:
            raise SystemExit(f"canonical export missing pilot row {row['repo_id']}/{row['sha']}")
        mismatched = [
            (left, row[left], right, other[right])
            for left, right in CANONICAL_CHECKS
            if int(row[left]) != int(other[right])
        ]
        if mismatched:
            raise SystemExit(
                f"canonical mismatch for {row['repo_id']}/{row['sha']}: {mismatched[:3]}"
            )
        checked += 1
    totals = {
        column: sum(int(row[column]) for row in canonical)
        for column in (
            "new_gross_swallowed_error", "new_gross_deep_if", "new_gross_dep_cycle",
        )
    }
    return {
        "canonical_rows": len(canonical),
        "pilot_direct_agent_rows_checked": checked,
        "canonical_totals": totals,
    }


def select_examples(rows: list[dict[str, str]], report: Path) -> list[tuple[str, dict[str, str]]]:
    selected = cvr._select_examples(rows)
    text = report.read_text(encoding="utf-8")
    in_report = _EXAMPLE_RE.findall(text)
    if len(in_report) != 20:
        raise SystemExit(f"expected 20 discrepancy examples in {report}, found {len(in_report)}")
    actual = [(label, row["full_name"], row["repo_id"], row["sha"]) for label, row in selected]
    if in_report != actual:
        raise SystemExit("examples re-selected from export do not match the #003 report list")
    return selected


def focus_kind(label: str, row: dict[str, str]) -> str:
    if label.startswith("swallowed_error"):
        return "swallowed_error"
    if label.startswith("deep_if"):
        return "deep_if"
    if label.startswith("dep_cycle"):
        return "dep_cycle"
    if label.startswith("устранённое"):
        if int(row["removed_deep_if"]) > 0 and int(row["removed_swallowed"]) == 0:
            return "deep_if"
        if int(row["removed_swallowed"]) > 0 and int(row["removed_deep_if"]) == 0:
            return "swallowed_error"
        raise SystemExit(f"ambiguous removed discrepancy kind for {row['sha']}")
    raise SystemExit(f"unknown discrepancy label: {label!r}")


def representative_mode(label: str) -> str:
    body = label.split(": ", 1)[1] if ": " in label else label
    if body.startswith("new_gross больше"):
        return "new_gross"
    if body.startswith("устранённое"):
        return "removed"
    if body.startswith("старый счёт не подкреплён"):
        return "old_counter_hit"
    raise SystemExit(f"unknown discrepancy label: {label!r}")


def _occ_key(occ: Any) -> tuple:
    return (occ.path, occ.block_line, occ.line, occ.detail, occ.fingerprint)


def old_counter_hits(kind: str, revfiles: RevFiles, sha: str,
                     added_by_file: dict[str, set[int]]) -> list[Any]:
    hits = []
    for path in sorted(added_by_file):
        lines = added_by_file[path]
        if not lines:
            continue
        parsed = revfiles.parsed(sha, path)
        if parsed is None:
            continue
        occurrences = parsed.deep_if if kind == "deep_if" else parsed.swallowed
        for occ in occurrences:
            if kind == "deep_if":
                hit = occ.line in lines
            else:
                hit = any(occ.line <= line <= occ.end_line for line in lines)
            if hit:
                hits.append(ps.Occ(
                    path=path, language=parsed.language, line=occ.line,
                    block_line=occ.block_line, block_end_line=occ.block_end_line,
                    detail=occ.detail, fingerprint=occ.fingerprint,
                    size=len(ps.tokenize_shape(occ.shape)),
                ))
    return sorted(hits, key=_occ_key)


def removed_occurrences(pre_occurrences: list[Any],
                        pre_counter: Counter, post_counter: Counter) -> list[Any]:
    removed_fps = set((pre_counter - post_counter).keys())
    return sorted(
        (occ for occ in pre_occurrences if occ.fingerprint in removed_fps),
        key=_occ_key,
    )


def pick_representative(mode: str, kind: str, new_occurrences: list[Any],
                        pre_occurrences: list[Any], pre_counter: Counter,
                        post_counter: Counter, old_hits: list[Any]) -> tuple[str, Any]:
    if mode == "new_gross" and new_occurrences:
        return mode, sorted(new_occurrences, key=_occ_key)[0]
    if mode == "removed":
        removed = removed_occurrences(pre_occurrences, pre_counter, post_counter)
        if removed:
            return mode, removed[0]
    if mode == "old_counter_hit" and old_hits:
        return mode, old_hits[0]
    raise SystemExit(f"no representative occurrence for mode={mode!r} kind={kind}")


def occurrence_evidence(row: dict[str, str], kind: str, occ: Any,
                        parent_sha: str, pre_counter: Counter,
                        post_counter: Counter, touched: bool) -> str:
    parts = [
        ("kind", kind), ("role", row["attribution_role"]), ("language", occ.language),
        ("line", occ.line), ("block", f"{occ.block_line}-{occ.block_end_line}"),
        ("detail", occ.detail), ("size", occ.size),
        ("parent_sha", parent_sha), ("parent_same_fingerprint", pre_counter[occ.fingerprint]),
        ("commit_same_fingerprint", post_counter[occ.fingerprint]),
        ("touched_by_added", "yes" if touched else "no"),
    ]
    return "; ".join(f"{key}={value}" for key, value in parts)


def discrepancy_fingerprint_row(label: str, row: dict[str, str], kind: str,
                                context: dict[str, Any]) -> dict[str, str]:
    columns = KIND_COLUMNS[kind]
    old = int(row[columns["old"]])
    gross = int(row[columns["gross"]])
    removed = int(row[columns["removed"]])
    touched = int(row[columns["touched"]])
    mode = representative_mode(label)
    rep_mode, occ = pick_representative(
        mode, kind, context["new"][kind], context["pre"][kind],
        context["pre_counts"][kind], context["post_counts"][kind],
        context["old_hits"][kind],
    )
    evidence = "; ".join([
        f"label={label}", f"representative={rep_mode}", f"old_counter={old}",
        f"new_gross={gross}", f"removed={removed}", f"touched_existing={touched}",
        f"role={row['attribution_role']}", f"parent_sha={context['parent']}",
        f"line={occ.line}", f"block={occ.block_line}-{occ.block_end_line}",
        f"detail={occ.detail}", f"size={occ.size}",
    ])
    return {
        "repo_id": row["repo_id"], "full_name": row["full_name"],
        "sha": row["sha"], "path": occ.path, "kind": kind,
        "old_count": str(old), "new_count": str(gross),
        "fingerprint": occ.fingerprint, "evidence": evidence,
        "source_report": DISCREPANCY_SOURCE,
    }


def cycle_components(pre_cycles: list[list[str]],
                     post_cycles: list[list[str]]) -> tuple[list, list]:
    pre_sets = [frozenset(component) for component in pre_cycles]
    pre_lookup = set(pre_sets)
    new_components, grown_components = [], []
    for component in post_cycles:
        members = frozenset(component)
        if members in pre_lookup:
            continue
        if any(pre_set <= members for pre_set in pre_sets):
            grown_components.append(sorted(component))
        else:
            new_components.append(sorted(component))
    return sorted(new_components), sorted(grown_components)


def new_internal_edges(pre_edges: dict, pre_cycles: list[list[str]],
                       post_edges: dict, post_cycles: list[list[str]]) -> list[tuple]:
    pre_sets = {frozenset(component) for component in pre_cycles}
    edges = []
    for component in post_cycles:
        members = frozenset(component)
        if members not in pre_sets:
            continue
        for source in sorted(component):
            old_targets = pre_edges.get(source, set())
            for target in sorted(post_edges.get(source, set())):
                if target in members and target not in old_targets:
                    edges.append((source, target, sorted(component)))
    return sorted(edges)


def _pick_component_path(component: list[str], added_by_file: dict) -> str:
    touched = sorted(path for path in component if path in added_by_file)
    return touched[0] if touched else sorted(component)[0]


def discrepancy_cycle_row(label: str, row: dict[str, str], context: dict[str, Any]) -> dict[str, str]:
    pre_edges, pre_cycles, post_edges, post_cycles = context["cycle"]
    outcomes = cycle_outcomes(pre_edges, pre_cycles, post_edges, post_cycles)
    expected = {
        "scc_new": int(row["scc_new"]), "scc_grown": int(row["scc_grown"]),
        "edge_in_existing_scc": int(row["edge_in_existing_scc"]),
    }
    if outcomes != expected:
        raise SystemExit(
            f"dep_cycle recomputation mismatch for {row['repo_id']}/{row['sha']}: "
            f"{outcomes} != {expected}"
        )
    if label.startswith("dep_cycle: новое ребро"):
        edges = new_internal_edges(pre_edges, pre_cycles, post_edges, post_cycles)
        if not edges:
            raise SystemExit(f"no new internal edge for {row['sha']}")
        source, target, component = edges[0]
        path, detail = source, f"edge={source}->{target}; scc_members={','.join(component)}"
    else:
        new_components, grown_components = cycle_components(pre_cycles, post_cycles)
        components = new_components if int(row["scc_new"]) > 0 else grown_components
        if not components:
            raise SystemExit(f"no new/grown cyclic component for {row['sha']}")
        component = components[0]
        path, detail = _pick_component_path(component, context["added"]), (
            f"scc_members={','.join(component)}"
        )
    evidence = "; ".join([
        f"label={label}", f"representative=cycle",
        f"old_counter={row['new_cycle_imports']}", f"new_gross_scc_new={row['scc_new']}",
        f"scc_grown={row['scc_grown']}",
        f"edge_in_existing_scc={row['edge_in_existing_scc']}",
        f"role={row['attribution_role']}", f"parent_sha={context['parent']}",
        detail,
    ])
    return {
        "repo_id": row["repo_id"], "full_name": row["full_name"],
        "sha": row["sha"], "path": path, "kind": "dep_cycle",
        "old_count": row["new_cycle_imports"], "new_count": row["scc_new"],
        "fingerprint": "", "evidence": evidence,
        "source_report": DISCREPANCY_SOURCE,
    }


def build_row_context(row: dict[str, str], repo: dict[str, str], repo_dir: Path,
                      cfg: Any, revfiles: RevFiles, shapes: dict[str, str],
                      tokens: dict[str, tuple[str, ...]], need_cycles: bool) -> dict[str, Any]:
    timeout = cfg.limits.git_timeout_seconds
    parent = ps._first_parent(repo_dir, row["sha"], timeout)
    pre = ps.collect_occurrences(revfiles, parent, shapes, tokens)
    post = ps.collect_occurrences(revfiles, row["sha"], shapes, tokens)
    added = ps._diff_added_lines(repo_dir, row["sha"], repo["lang_group"], timeout)
    pre_counts, post_counts, selected = {}, {}, {}
    for kind in FINGERPRINT_KINDS:
        pre_counts[kind] = Counter(occ.fingerprint for occ in pre[kind])
        post_counts[kind] = Counter(occ.fingerprint for occ in post[kind])
        expected = int(row[KIND_COLUMNS[kind]["gross"]])
        selected[kind] = ps.select_new_occurrences(
            kind, post[kind], pre_counts[kind], post_counts[kind], expected, added,
        )
    context = {
        "parent": parent, "pre": pre, "post": post, "added": added,
        "pre_counts": pre_counts, "post_counts": post_counts, "new": selected,
    }
    if need_cycles:
        context["cycle"] = (
            revfiles.analysis(parent).edges, revfiles.analysis(parent).cycles,
            revfiles.analysis(row["sha"]).edges, revfiles.analysis(row["sha"]).cycles,
        )
    return context


def occurrence_rows(row: dict[str, str], context: dict[str, Any]) -> list[dict[str, str]]:
    rows = []
    for kind in FINGERPRINT_KINDS:
        for occ in context["new"][kind]:
            touched = ps._span_touched(occ, context["added"])
            rows.append({
                "repo_id": row["repo_id"], "full_name": row["full_name"],
                "sha": row["sha"], "path": occ.path, "kind": kind,
                "old_count": str(context["pre_counts"][kind][occ.fingerprint]),
                "new_count": str(context["post_counts"][kind][occ.fingerprint]),
                "fingerprint": occ.fingerprint,
                "evidence": occurrence_evidence(
                    row, kind, occ, context["parent"], context["pre_counts"][kind],
                    context["post_counts"][kind], touched,
                ),
                "source_report": OCCURRENCE_SOURCE,
            })
    return rows


def _repo_row(repos: dict[str, dict[str, str]], row: dict[str, str]) -> dict[str, str]:
    repo = repos.get(row["repo_id"])
    if repo is None:
        raise SystemExit(f"repo {row['repo_id']} is not an accepted pilot repository")
    if repo["full_name"] != row["full_name"]:
        raise SystemExit(f"full_name mismatch for repo {row['repo_id']}")
    return repo


def build_inputs(rows: list[dict[str, str]], examples: list[tuple[str, dict[str, str]]],
                 repos: dict[str, dict[str, str]], cache: Path, cfg_path: Path) -> tuple:
    examples_by_key = {
        (row["repo_id"], row["sha"]): (label, focus_kind(label, row))
        for label, row in examples
    }
    needed = {
        (row["repo_id"], row["sha"]): row for row in rows
        if int(row["new_gross_swallowed"]) > 0 or int(row["new_gross_deep_if"]) > 0
    }
    for label, row in examples:
        needed[(row["repo_id"], row["sha"])] = row
    by_repo: dict[str, list[dict[str, str]]] = defaultdict(list)
    for key, row in needed.items():
        by_repo[row["repo_id"]].append(row)
    cfg = load_config(cfg_path)
    shapes: dict[str, str] = {}
    tokens: dict[str, tuple[str, ...]] = {}
    occurrences: list[dict[str, str]] = []
    occurrence_roles: dict[tuple[str, str], str] = {}
    discrepancies: dict[tuple[str, str], dict[str, str]] = {}
    for repo_id in sorted(by_repo, key=int):
        repo = _repo_row(repos, by_repo[repo_id][0])
        repo_dir = cache / repo_id
        if not repo_dir.exists():
            raise SystemExit(f"pilot cache clone missing for repo {repo_id}: {repo_dir}")
        revfiles = RevFiles(
            repo_dir, cfg, repo["full_name"], repo["lang_group"],
            cfg.limits.git_timeout_seconds, non_code_segments_for_diff(),
        )
        for row in sorted(by_repo[repo_id], key=lambda r: (r["committed_at"], r["sha"])):
            key = (row["repo_id"], row["sha"])
            need_cycles = key in examples_by_key and examples_by_key[key][1] == "dep_cycle"
            context = build_row_context(
                row, repo, repo_dir, cfg, revfiles, shapes, tokens, need_cycles,
            )
            example = examples_by_key.get(key)
            if example is not None and example[1] != "dep_cycle":
                context["old_hits"] = {
                    kind: old_counter_hits(kind, revfiles, row["sha"], context["added"])
                    for kind in FINGERPRINT_KINDS
                }
            occurrence_roles[(row["repo_id"], row["sha"])] = row["attribution_role"]
            occurrences.extend(occurrence_rows(row, context))
            if example is not None:
                label, kind = example
                if kind == "dep_cycle":
                    discrepancies[key] = discrepancy_cycle_row(label, row, context)
                else:
                    discrepancies[key] = discrepancy_fingerprint_row(label, row, kind, context)
    ordered_discrepancies = [
        discrepancies[(row["repo_id"], row["sha"])] for _, row in examples
    ]
    occurrences.sort(key=lambda r: (
        int(r["repo_id"]), r["sha"], r["path"], r["kind"], r["fingerprint"], r["evidence"],
    ))
    occurrence_role_counts = Counter(
        (r["kind"], occurrence_roles[(r["repo_id"], r["sha"])]) for r in occurrences
    )
    return ordered_discrepancies, occurrences, occurrence_role_counts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pilot-frozen", type=Path, default=Path("data/catalog/exports/commit_samples.csv"))
    ap.add_argument("--pilot-export", type=Path, required=True)
    ap.add_argument("--canonical-export", type=Path, required=True)
    ap.add_argument("--repos", type=Path, default=Path("data/catalog/exports/repos.csv"))
    ap.add_argument("--report", type=Path, default=Path("reports/mimicry/counter_v2_2026-12-19.md"))
    ap.add_argument("--cache", type=Path, default=Path("data/cache/repos"))
    ap.add_argument("--config", type=Path, default=Path("configs/pilot.yaml"))
    ap.add_argument("--out-dir", type=Path, default=Path("tmp/wave3_005/new_occurrence_inputs"))
    args = ap.parse_args()

    rows = select_pilot_rows(args.pilot_frozen, args.pilot_export)
    canonical_info = verify_canonical(rows, args.canonical_export)
    examples = select_examples(rows, args.report)
    repos = {
        row["id"]: row for row in read_csv(args.repos) if row["status"] == "accepted"
    }
    discrepancies, occurrences, role_kind_counts = build_inputs(
        rows, examples, repos, args.cache, args.config,
    )
    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    disc_path = out_dir / "discrepancies.csv"
    occ_path = out_dir / "occurrences.csv"
    write_csv(disc_path, INPUT_COLUMNS, discrepancies)
    write_csv(occ_path, INPUT_COLUMNS, occurrences)
    kind_counts = Counter(row["kind"] for row in occurrences)
    summary = {
        "seed_for_sheet": 20261219,
        "pilot_rows": len(rows),
        "pilot_repos": len({row["repo_id"] for row in rows}),
        "discrepancy_rows": len(discrepancies),
        "discrepancy_kinds": dict(sorted(Counter(r["kind"] for r in discrepancies).items())),
        "occurrence_rows": len(occurrences),
        "occurrence_kinds": dict(sorted(kind_counts.items())),
        "occurrence_role_kind": {
            f"{kind}:{role}": count
            for (kind, role), count in sorted(role_kind_counts.items())
        },
        "report_totals": REPORT_TOTALS,
        **canonical_info,
        "pilot_export": str(args.pilot_export),
        "pilot_export_sha256": sha256(args.pilot_export),
        "canonical_export_sha256": sha256(args.canonical_export),
        "discrepancies_sha256": sha256(disc_path),
        "occurrences_sha256": sha256(occ_path),
        "discrepancies_output": str(disc_path),
        "occurrences_output": str(occ_path),
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
