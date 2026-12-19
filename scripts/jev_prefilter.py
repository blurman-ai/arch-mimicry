#!/usr/bin/env python3
"""Jev prefilter for pilot debt kinds (#017).

Cards for the three pilot kinds of #003 (`swallowed_error`, `deep_if`,
`dep_cycle`) live in `docs/research/jev_kind_cards.md` in the clean-contour
format.  For a candidate from the #003 v2 export the material is the commit
message, the own-code diff lines, the fragment before and the fragment after;
the question to Jev is a `choice` over `{dirty, clean, unclear}`.

The adapter itself is `scripts/jev_judge.py` (clean-contour `tools/jev_judge.py`
at 17b905d plus OpenCode Go providers).  This tool adds:

  build-sheet   extract new candidates from the canonical v2 export and cached
                pilot clones, write the annotation sheet (human_label empty)
                and the exact prompts to a work directory;
  label         call jev-1.16 through OpenCode Go for a sheet, cache responses
                and per-call stats, stop cleanly on 429, never substitute
                model columns for human_label;
  eval          score human-labeled rows per kind: AUC, recall, false share and
                dropped share at a threshold with the number of labeled rows.
                Labels come only from `human_label` in {dirty, clean, unclear};
                `model_label` and agent review columns are never read as truth;
  accounting    summarize calls, errors/429 and usage from stats/cache;
  check-cards   validate the card format and examples.

Metric definitions in `eval` (threshold T, clean is dropped when p_clean >= T,
everything else is escalated to a stronger model):

  AUC          Mann-Whitney AUC of p_dirty (model_score) against human
               dirty=1 / clean=0; ties count 0.5; undefined if one class absent.
  recall@T     share of human dirty rows escalated (not dropped as clean).
  false@T      share of human clean rows escalated (false alarms passed on).
  dropped@T    share of all decisive labeled rows dropped as clean.
  judge_false  share of human clean rows whose argmax label is dirty.
  n_labeled    all non-empty human_label rows; decisive = dirty + clean;
               unclear rows are reported separately and excluded from AUC and
               shares.

The default threshold 0.85 is the clean-contour baseline, not a threshold
chosen on the pilot labels.  Acceptance #017 is blocked while human_label is
empty: eval prints n=0 and no invented numbers.

Commands (run from the worktree root with the project venv and PYTHONPATH=src):

  PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python \
      scripts/jev_prefilter.py check-cards

  PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python \
      scripts/jev_prefilter.py label --sheet SHEET --prompts PROMPTS.jsonl \
      --cache-dir /home/localadm/projects/arch-mimicry/tmp/wave3_017/jev \
      --provider opencode-go-1.16 --max-calls 50

  PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python \
      scripts/jev_prefilter.py eval --sheet SHEET --threshold 0.85

  PYTHONPATH=src /home/localadm/projects/arch-mimicry/tmp/venv/bin/python \
      scripts/jev_prefilter.py accounting --cache-dir \
      /home/localadm/projects/arch-mimicry/tmp/wave3_017/jev
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import random
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import jev_judge  # noqa: E402

KINDS = ("swallowed_error", "deep_if", "dep_cycle")
CARD_ID_TO_KIND = {"K1": "swallowed_error", "K2": "deep_if", "K3": "dep_cycle"}
KIND_TO_CARD = {kind: card for card, kind in CARD_ID_TO_KIND.items()}
REQUIRED_SECTIONS = (
    "**Search:**", "**Questions", "**Dirty if:**", "**Does not count:**",
    "**Dirty:**", "**Clean:**",
)
EXAMPLE_LANGS = ("python", "ts", "cpp")
PROMPT_VERSION = "jev-kind-prompt-v1"
DEFAULT_CARDS = ROOT / "docs" / "research" / "jev_kind_cards.md"
DEFAULT_PROVIDER = "opencode-go-1.16"
DEFAULT_KEY_FILE = Path.home() / ".config" / "jev" / "jev.env"
DEFAULT_THRESHOLD = 0.85
VERDICT_LABELS = ("dirty", "clean", "unclear")
HUMAN_LABELS = frozenset(VERDICT_LABELS)
DEFAULT_SEED = 20261219
MAX_MESSAGE_CHARS = 2000
MAX_DIFF_CHARS = 12000
MAX_FRAGMENT_LINES = 80
FRAGMENT_CONTEXT = 12

SHEET_COLUMNS = [
    "annotation_id", "stratum", "seed", "repo_id", "full_name", "sha",
    "parent_sha", "committed_at", "attribution_role", "kind", "language",
    "path", "line", "block_line", "block_end_line", "detail", "fingerprint",
    "model_label", "model_score", "model_p_clean", "model_p_unclear",
    "human_label", "comment",
]


# --------------------------------------------------------------------------
# Cards and prompts
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Cards:
    procedure: str
    cards: dict[str, str]
    sha: str

    def card_for(self, kind: str) -> str:
        if kind not in self.cards:
            raise ValueError(f"no card for kind {kind!r}")
        return self.cards[kind]


def _section_examples(card_text: str, start_marker: str, end_marker: str | None) -> set[str]:
    start = card_text.find(start_marker)
    if start < 0:
        return set()
    body = card_text[start + len(start_marker):]
    if end_marker is not None:
        end = body.find(end_marker)
        if end >= 0:
            body = body[:end]
    return set(re.findall(r"```([A-Za-z0-9_+-]+)", body))


def load_cards(path: Path | None = None) -> Cards:
    path = Path(path) if path is not None else DEFAULT_CARDS
    text = path.read_text(encoding="utf-8")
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
        raise ValueError(f"{path}: no '## Procedure' section")
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        match = re.match(r"^## ([A-Z]\d+)\. ", line)
        if match:
            card = match.group(1)
            if card in blocks:
                raise ValueError(f"{path}: card {card} is declared twice")
            current = card
            blocks[card] = [line]
        elif line.startswith("## "):
            current = None
        elif current is not None:
            blocks[current].append(line)
    cards: dict[str, str] = {}
    for card_id, body_lines in blocks.items():
        if card_id not in CARD_ID_TO_KIND:
            raise ValueError(f"{path}: unexpected card {card_id}; expected {sorted(CARD_ID_TO_KIND)}")
        body = "\n".join(body_lines).strip()
        missing = [section for section in REQUIRED_SECTIONS if section not in body]
        if missing:
            raise ValueError(f"{path}: card {card_id} lacks sections: {', '.join(missing)}")
        dirty_langs = _section_examples(body, "**Dirty:**", "**Clean:**")
        clean_langs = _section_examples(body, "**Clean:**", None)
        for label, langs in (("Dirty", dirty_langs), ("Clean", clean_langs)):
            absent = [lang for lang in EXAMPLE_LANGS if lang not in langs]
            if absent:
                raise ValueError(
                    f"{path}: card {card_id} {label} examples lack languages: {', '.join(absent)}"
                )
        kind = CARD_ID_TO_KIND[card_id]
        declared = re.search(r"\*\*Kind:\*\*\s*`([^`]+)`", body)
        if declared and declared.group(1) != kind:
            raise ValueError(
                f"{path}: card {card_id} declares kind {declared.group(1)!r}, expected {kind!r}"
            )
        cards[kind] = body
    missing_kinds = [kind for kind in KINDS if kind not in cards]
    if missing_kinds:
        raise ValueError(f"{path}: missing cards for kinds: {', '.join(missing_kinds)}")
    return Cards("\n".join(procedure_lines).strip(), cards,
                  hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])


@dataclass(frozen=True)
class Material:
    commit_message: str
    own_diff: str
    before: str
    after: str
    path: str = ""
    before_range: str = ""
    after_range: str = ""


def _fenced(label: str, text: str, lang: str = "") -> str:
    fence = "~~~"
    while fence in text:
        fence += "~"
    return f"{label}:\n{fence}{lang}\n{text.rstrip()}\n{fence}\n"


def build_kind_prompt(cards: Cards, kind: str, material: Material) -> str:
    card = cards.card_for(kind)
    before_label = "Fragment before the change"
    after_label = "Fragment after the change"
    if material.path:
        before_label += f" (file {material.path}"
        if material.before_range:
            before_label += f", lines {material.before_range}"
        before_label += ")"
        after_label += f" (file {material.path}"
        if material.after_range:
            after_label += f", lines {material.after_range}"
        after_label += ")"
    parts = [
        "You check one code change against one card of dirty-contour signs. "
        "The search (step 1 of the procedure) is already done: the candidate below "
        "is the place it found.",
        "",
        "# Procedure",
        "",
        cards.procedure,
        "",
        "# Card",
        "",
        card,
        "",
        "# Material",
        "",
        _fenced("Commit message", material.commit_message or "(empty)"),
        _fenced("Own-code diff lines", material.own_diff or "(no own-code diff lines)", "diff"),
        _fenced(before_label, material.before or "(not available)"),
        _fenced(after_label, material.after or "(not available)"),
        "# Task",
        "",
        "Run steps 2-5 of the procedure on the fragment after the change, using the "
        "fragment before, the own-code diff and the commit message as evidence of "
        "what this change did. Answer with ONE line in the output format: "
        "`file:line | K<number> | answers, comma separated | verdict | one sentence`. "
        "The verdict is exactly one of three words: dirty, clean, unclear. "
        "No other lines, no markdown, no reasoning.",
        "",
    ]
    return "\n".join(parts)


# --------------------------------------------------------------------------
# Git material
# --------------------------------------------------------------------------

EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+")
TRAILER_RE = re.compile(r"^(Co-authored-by|Signed-off-by|Reviewed-by|Acked-by|Tested-by):", re.I)


def clean_message(message: str) -> str:
    keep: list[str] = []
    for line in message.strip().splitlines():
        if TRAILER_RE.match(line.strip()):
            continue
        keep.append(EMAIL_RE.sub("<email>", line))
    text = "\n".join(keep).strip()
    if len(text) > MAX_MESSAGE_CHARS:
        text = text[:MAX_MESSAGE_CHARS] + "\n[... message truncated ...]"
    return text


def fragment_slice(text: str | None, start: int, end: int, *,
                   context: int = FRAGMENT_CONTEXT,
                   max_lines: int = MAX_FRAGMENT_LINES) -> tuple[str, str]:
    if text is None:
        return "(file did not exist before this change)", ""
    lines = text.splitlines()
    if not lines:
        return "(empty file)", ""
    total = len(lines)
    start = max(1, min(int(start), total))
    end = max(start, min(int(end), total))
    first = max(1, start - context)
    last = min(total, end + context)
    if last - first + 1 > max_lines:
        first = max(1, start - 2)
        last = min(total, first + max_lines - 1)
    label = f"{first}-{last} of {total}"
    return "\n".join(lines[first - 1:last]), label


def _first_parent(repo_dir: Path, sha: str, timeout: int) -> str:
    from archmimicry import git_ops

    text = git_ops.run_git_text(["rev-list", "--parents", "-n", "1", sha], repo_dir, timeout).strip()
    parts = text.split()
    if len(parts) != 2:
        raise ValueError(f"expected a single-parent commit for {sha}, got {parts!r}")
    return parts[1]


def own_diff_text(repo_dir: Path, parent: str, sha: str, paths: list[str],
                  timeout: int, limit: int = MAX_DIFF_CHARS) -> str:
    from archmimicry import git_ops

    if not paths:
        return ""
    text = git_ops.run_git_text(
        ["diff", "--no-color", "--no-renames", "-U2", parent, sha, "--", *paths[:40]],
        repo_dir, timeout, lazy_fetch=True,
    )
    text = EMAIL_RE.sub("<email>", text)
    if len(text) > limit:
        text = text[:limit] + "\n[... diff truncated ...]"
    return text


def _changed_own_paths(revfiles: Any, parent: str, sha: str, added_by_file: dict[str, set[int]]) -> list[str]:
    pre = revfiles.own_blobs(parent)
    post = revfiles.own_blobs(sha)
    changed = set(added_by_file)
    for path in set(pre) | set(post):
        if pre.get(path) != post.get(path):
            changed.add(path)
    return sorted(changed)


def material_for_candidate(repo_dir: Path, revfiles: Any, parent: str, sha: str,
                           candidate: dict[str, Any], changed_paths: list[str],
                           timeout: int) -> Material:
    from archmimicry import git_ops

    message = git_ops.run_git_text(["log", "-1", "--format=%B", sha], repo_dir, timeout)
    diff = own_diff_text(repo_dir, parent, sha, changed_paths, timeout)
    path = candidate["path"]
    before_text = revfiles.content(parent, path)
    after_text = revfiles.content(sha, path)
    before, before_range = fragment_slice(
        before_text, int(candidate["block_line"]), int(candidate["block_end_line"])
    )
    after, after_range = fragment_slice(
        after_text, int(candidate["block_line"]), int(candidate["block_end_line"])
    )
    return Material(
        commit_message=clean_message(message),
        own_diff=diff,
        before=before,
        after=after,
        path=path,
        before_range=before_range,
        after_range=after_range,
    )


# --------------------------------------------------------------------------
# Candidate extraction from the canonical v2 export
# --------------------------------------------------------------------------

def _occurrences(revfiles: Any, rev: str, kind: str) -> list[dict[str, Any]]:
    blobs = revfiles.own_blobs(rev)
    revfiles.ensure_contents(list(blobs.values()))
    out: list[dict[str, Any]] = []
    for path in sorted(blobs):
        parsed = revfiles.parsed_blob(path, blobs[path])
        if parsed is None:
            continue
        occurrences = parsed.swallowed if kind == "swallowed_error" else parsed.deep_if
        for occ in occurrences:
            out.append({
                "path": path, "language": parsed.language, "line": occ.line,
                "block_line": occ.block_line, "block_end_line": occ.block_end_line,
                "detail": occ.detail, "fingerprint": occ.fingerprint,
            })
    return out


def _span_touched(occ: dict[str, Any], added_by_file: dict[str, set[int]]) -> bool:
    lines = added_by_file.get(occ["path"])
    if not lines:
        return False
    return any(int(occ["block_line"]) <= n <= int(occ["block_end_line"]) for n in lines)


def _select_new_occurrences(kind: str, post: list[dict[str, Any]],
                            pre_counter: Counter[str], post_counter: Counter[str],
                            expected: int, added_by_file: dict[str, set[int]]) -> list[dict[str, Any]]:
    diff_counts = post_counter - pre_counter
    total = sum(diff_counts.values())
    if total != expected:
        raise ValueError(f"new_gross {kind} mismatch: extracted {total} != export {expected}")
    selected: list[dict[str, Any]] = []
    for fingerprint in sorted(diff_counts):
        needed = diff_counts[fingerprint]
        matches = [occ for occ in post if occ["fingerprint"] == fingerprint]
        matches.sort(key=lambda occ: (
            0 if _span_touched(occ, added_by_file) else 1,
            occ["path"], int(occ["block_line"]), int(occ["line"]), occ["detail"],
        ))
        if len(matches) < needed:
            raise ValueError(f"selection underflow for {kind}: {fingerprint}")
        selected.extend(matches[:needed])
    return selected


def _dep_cycle_candidates(revfiles: Any, parent: str, sha: str,
                          expected: int, added_by_file: dict[str, set[int]]) -> list[dict[str, Any]]:
    from archmimicry.parsing import language_of

    pre_analysis = revfiles.analysis(parent)
    post_analysis = revfiles.analysis(sha)
    pre_sets = [frozenset(component) for component in pre_analysis.cycles]
    pre_lookup = set(pre_sets)
    new_components: list[list[str]] = []
    for component in post_analysis.cycles:
        members = frozenset(component)
        if members in pre_lookup:
            continue
        if any(old <= members for old in pre_sets):
            continue
        new_components.append(component)
    if len(new_components) != expected:
        raise ValueError(
            f"new_gross dep_cycle mismatch: extracted {len(new_components)} != export {expected}"
        )
    out: list[dict[str, Any]] = []
    for component in sorted(new_components):
        files = sorted(component)
        focus_path = files[0]
        focus_line = 1
        best: tuple[int, int, str] | None = None
        for path in files:
            added = added_by_file.get(path) or set()
            if not added:
                continue
            parsed = revfiles.parsed(sha, path)
            import_lines = {imp.line for imp in parsed.imports} if parsed is not None else set()
            candidates = sorted(import_lines & added) or sorted(added)
            line = candidates[0]
            rank = (0 if line in import_lines else 1, line, path)
            if best is None or rank < best:
                best = rank
                focus_path, focus_line = path, line
        if best is None:
            for path in files:
                if added_by_file.get(path):
                    focus_path = path
                    focus_line = min(added_by_file[path])
                    break
        fingerprint = hashlib.sha256(
            f"dep_cycle\n{','.join(files)}".encode("utf-8")
        ).hexdigest()
        out.append({
            "path": focus_path,
            "language": language_of(focus_path),
            "line": focus_line,
            "block_line": focus_line,
            "block_end_line": focus_line,
            "detail": f"scc_new_files={len(files)}",
            "fingerprint": fingerprint,
        })
    return out


def candidates_for_row(row: dict[str, str], kind: str, revfiles: Any,
                       repo_dir: Path, timeout: int) -> list[dict[str, Any]]:
    from archmimicry import git_ops
    from archmimicry.owncode import LANG_EXTENSIONS, non_code_segments_for_diff

    sha = row["sha"]
    parent = _first_parent(repo_dir, sha, timeout)
    changes = git_ops.diff_changes(
        repo_dir, sha, list(LANG_EXTENSIONS[row["lang_group"]]),
        non_code_segments_for_diff(), timeout,
    )
    added_by_file = changes.added
    column = {
        "swallowed_error": "new_gross_swallowed_error",
        "deep_if": "new_gross_deep_if",
        "dep_cycle": "new_gross_dep_cycle",
    }[kind]
    expected = int(float(row.get(column) or 0))
    if expected <= 0:
        return []
    if kind == "dep_cycle":
        candidates = _dep_cycle_candidates(revfiles, parent, sha, expected, added_by_file)
    else:
        pre = _occurrences(revfiles, parent, kind)
        post = _occurrences(revfiles, sha, kind)
        selected = _select_new_occurrences(
            kind, post,
            Counter(occ["fingerprint"] for occ in pre),
            Counter(occ["fingerprint"] for occ in post),
            expected, added_by_file,
        )
        candidates = selected
    changed_paths = _changed_own_paths(revfiles, parent, sha, added_by_file)
    out = []
    for candidate in candidates:
        out.append({
            "repo_id": row["repo_id"],
            "full_name": row["full_name"],
            "sha": sha,
            "parent_sha": parent,
            "committed_at": row["committed_at"],
            "attribution_role": row["attribution_role"],
            "kind": kind,
            "changed_paths": changed_paths,
            "repo_dir": repo_dir,
            "revfiles": revfiles,
            "timeout": timeout,
            **candidate,
        })
    return out


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise SystemExit(f"{path}: empty CSV header")
        return list(reader)


def _write_csv(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row.get(column, "") for column in columns})


def _guard_sheet(path: Path, force: bool) -> None:
    if force or not path.exists():
        return
    rows = _read_csv(path)
    if any((row.get("human_label") or "").strip() or (row.get("comment") or "").strip() for row in rows):
        raise SystemExit(f"refusing to overwrite human annotations in {path}; use --force")


def _parse_counts(per_kind: int, raw: str | None) -> dict[str, int]:
    counts = {kind: per_kind for kind in KINDS}
    if raw:
        for item in raw.split(","):
            if "=" not in item:
                raise SystemExit(f"bad --counts item {item!r}; expected kind=N")
            kind, value = item.split("=", 1)
            if kind not in counts:
                raise SystemExit(f"unknown kind {kind!r} in --counts; expected {', '.join(KINDS)}")
            counts[kind] = int(value)
    return counts


def cmd_check_cards(args: argparse.Namespace) -> int:
    cards = load_cards(Path(args.cards))
    print(f"cards ok: {Path(args.cards)}; sha {cards.sha}; kinds {', '.join(KINDS)}")
    for kind in KINDS:
        card = cards.card_for(kind)
        print(f"  {KIND_TO_CARD[kind]} {kind}: {len(card)} chars, "
              f"dirty/clean examples {sorted(EXAMPLE_LANGS)}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    from archmimicry.commits import RevFiles
    from archmimicry.config import load_config
    from archmimicry.owncode import non_code_segments_for_diff

    export_rows = _read_csv(Path(args.export))
    required = {
        "repo_id", "full_name", "sha", "committed_at", "attribution_role",
        "lang_group", "new_gross_swallowed_error", "new_gross_deep_if",
        "new_gross_dep_cycle",
    }
    missing = required - set(export_rows[0].keys() if export_rows else [])
    if missing:
        raise SystemExit(f"{args.export}: missing columns {sorted(missing)}")
    manifest = {row["id"]: row for row in _read_csv(Path(args.manifest))}
    allowed_repos = set(manifest)
    if args.repo_ids:
        wanted = {item.strip() for item in args.repo_ids.split(",") if item.strip()}
        unknown = wanted - allowed_repos
        if unknown:
            raise SystemExit(f"--repo-ids not in manifest: {sorted(unknown)}")
        allowed_repos = wanted
    cards = load_cards(Path(args.cards))
    counts = _parse_counts(args.per_kind, args.counts)
    cache_dir = Path(args.cache)
    config_path = Path(args.config)
    cfg = load_config(config_path)
    timeout = cfg.limits.git_timeout_seconds
    excluded = non_code_segments_for_diff()

    selected_by_kind: dict[str, list[dict[str, Any]]] = {}
    revfiles_cache: dict[str, RevFiles] = {}
    for kind in KINDS:
        column = {
            "swallowed_error": "new_gross_swallowed_error",
            "deep_if": "new_gross_deep_if",
            "dep_cycle": "new_gross_dep_cycle",
        }[kind]
        pool = [
            row for row in export_rows
            if row["repo_id"] in allowed_repos
            and (cache_dir / row["repo_id"]).exists()
            and int(float(row.get(column) or 0)) > 0
        ]
        pool.sort(key=lambda row: (row["repo_id"], row["sha"]))
        rng = random.Random(f"{args.seed}:{kind}:rows")
        rng.shuffle(pool)
        collected: list[dict[str, Any]] = []
        for row in pool:
            if len(collected) >= counts[kind]:
                break
            repo_id = row["repo_id"]
            repo_dir = cache_dir / repo_id
            revfiles = revfiles_cache.get(repo_id)
            if revfiles is None:
                revfiles = RevFiles(
                    repo_dir, cfg, row["full_name"], row["lang_group"], timeout, excluded,
                )
                revfiles_cache[repo_id] = revfiles
            candidates = candidates_for_row(row, kind, revfiles, repo_dir, timeout)
            collected.extend(candidates)
        if len(collected) > counts[kind]:
            collected = collected[:counts[kind]]
        if len(collected) < counts[kind]:
            print(f"warning: {kind}: only {len(collected)} candidates available "
                  f"(requested {counts[kind]})", file=sys.stderr)
        selected_by_kind[kind] = collected

    sheet_rows: list[dict[str, str]] = []
    prompt_records: list[dict[str, Any]] = []
    index = 0
    for kind in KINDS:
        for candidate in selected_by_kind[kind]:
            index += 1
            annotation_id = f"kpref-{index:03d}"
            material = material_for_candidate(
                candidate["repo_dir"], candidate["revfiles"],
                candidate["parent_sha"], candidate["sha"], candidate,
                candidate["changed_paths"], candidate["timeout"],
            )
            prompt = build_kind_prompt(cards, kind, material)
            row = {
                "annotation_id": annotation_id,
                "stratum": kind,
                "seed": str(args.seed),
                "repo_id": candidate["repo_id"],
                "full_name": candidate["full_name"],
                "sha": candidate["sha"],
                "parent_sha": candidate["parent_sha"],
                "committed_at": candidate["committed_at"],
                "attribution_role": candidate["attribution_role"],
                "kind": kind,
                "language": candidate["language"],
                "path": candidate["path"],
                "line": str(candidate["line"]),
                "block_line": str(candidate["block_line"]),
                "block_end_line": str(candidate["block_end_line"]),
                "detail": candidate["detail"],
                "fingerprint": candidate["fingerprint"],
                "model_label": "",
                "model_score": "",
                "model_p_clean": "",
                "model_p_unclear": "",
                "human_label": "",
                "comment": "",
            }
            sheet_rows.append(row)
            prompt_records.append({
                "annotation_id": annotation_id,
                "kind": kind,
                "repo_id": candidate["repo_id"],
                "sha": candidate["sha"],
                "prompt_version": PROMPT_VERSION,
                "cards_sha": cards.sha,
                "prompt": prompt,
                "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                "chars": len(prompt),
            })

    sheet_path = Path(args.out_sheet)
    _guard_sheet(sheet_path, args.force)
    _write_csv(sheet_path, SHEET_COLUMNS, sheet_rows)
    prompts_path = Path(args.out_prompts)
    prompts_path.parent.mkdir(parents=True, exist_ok=True)
    with prompts_path.open("w", encoding="utf-8") as fh:
        for record in prompt_records:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    counts_now = Counter(row["kind"] for row in sheet_rows)
    print(f"wrote {len(sheet_rows)} candidates to {sheet_path}: "
          + ", ".join(f"{kind}={counts_now.get(kind, 0)}" for kind in KINDS))
    print(f"wrote {len(prompt_records)} prompts to {prompts_path} (cards sha {cards.sha})")
    return 0


# --------------------------------------------------------------------------
# Jev client: cache, accounting, stop on 429
# --------------------------------------------------------------------------

class JevClient:
    """Thin cache/stats layer over jev_judge.call_with_meta.

    A transport failure (including HTTP 429) is recorded once and sets
    `stop_reason`; callers must stop sending more rows.  The key is read from
    the environment or ~/.config/jev/jev.env, never logged or cached.
    """

    def __init__(self, provider: str = DEFAULT_PROVIDER, *,
                 cache_dir: Path, key_file: Path = DEFAULT_KEY_FILE,
                 timeout: float = 120.0, max_attempts: int = 1,
                 caller: Callable[..., tuple[dict, dict]] | None = None):
        if provider not in jev_judge.PROVIDERS:
            raise ValueError(f"unknown provider {provider!r}; expected {sorted(jev_judge.PROVIDERS)}")
        self.provider = provider
        self.model = jev_judge.PROVIDERS[provider]["model"]
        self.key_file = Path(key_file)
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.cache_path = Path(cache_dir) / "responses.jsonl"
        self.stats_path = Path(cache_dir) / "stats.jsonl"
        self.caller = caller or self._default_caller
        self._key: str | None = None
        self.cache = self._load_cache()
        self.cache_hits = 0
        self.live_calls = 0
        self.error_calls = 0
        self.stop_reason: str | None = None
        self.usage = Counter()
        self.billing: Counter = Counter()

    def _default_caller(self, prompt: str, key: str, timeout: float,
                        questions: dict | None) -> tuple[dict, dict]:
        return jev_judge.call_with_meta(
            prompt, key, timeout, provider=self.provider,
            max_attempts=self.max_attempts, questions=questions,
        )

    def _load_cache(self) -> dict[str, dict]:
        cache: dict[str, dict] = {}
        if not self.cache_path.exists():
            return cache
        for line in self.cache_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            if record.get("key"):
                cache[record["key"]] = record
        return cache

    def _key_value(self) -> str:
        if self._key is not None:
            return self._key
        cfg = jev_judge.PROVIDERS[self.provider]
        for name in cfg["key_envs"]:
            value = os.environ.get(name, "").strip()
            if value:
                self._key = value
                return value
        if self.key_file.exists():
            for line in self.key_file.read_text(encoding="utf-8").splitlines():
                if "=" not in line or line.lstrip().startswith("#"):
                    continue
                name, value = line.split("=", 1)
                if name.strip() in cfg["key_envs"]:
                    cleaned = value.strip().strip('"').strip("'")
                    if cleaned:
                        self._key = cleaned
                        return cleaned
        raise SystemExit(
            f"no key for {self.provider}: none of {', '.join(cfg['key_envs'])} "
            f"is in the environment or {self.key_file}"
        )

    def _append_stats(self, record: dict) -> None:
        self.stats_path.parent.mkdir(parents=True, exist_ok=True)
        with self.stats_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _cache_key(self, prompt: str, questions: dict | None, question_name: str) -> str:
        payload = json.dumps(
            {"model": self.model, "questions": questions, "question": question_name, "state": prompt},
            sort_keys=True, ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def ask(self, prompt: str, questions: dict | None = None,
            question_name: str = "verdict",
            allowed: set[str] | None = None) -> dict | None:
        if self.stop_reason is not None:
            return None
        cache_key = self._cache_key(prompt, questions, question_name)
        cached = self.cache.get(cache_key)
        if cached is not None:
            self.cache_hits += 1
            return {**cached, "cached": True}
        try:
            key = self._key_value()
        except SystemExit as exc:
            self.stop_reason = f"missing_key: {exc}"
            self._append_stats({
                "ts": round(time.time(), 3), "provider": self.provider,
                "model": self.model, "outcome": "error", "error": "missing_key",
            })
            return None
        self.live_calls += 1
        started = time.monotonic()
        try:
            response, meta = self.caller(prompt, key, self.timeout, questions)
        except jev_judge.RequestError as exc:
            self.error_calls += 1
            self.stop_reason = exc.reason
            self._append_stats({
                "ts": round(time.time(), 3), "provider": self.provider,
                "model": self.model, "outcome": "error", "error": exc.reason,
                "attempts": exc.attempts, "retries": exc.retries,
                "latency_ms": exc.latency_ms, "request_ms": exc.request_ms,
            })
            return None
        except Exception as exc:  # recorded; caller stops rather than burning calls
            self.error_calls += 1
            self.stop_reason = f"{type(exc).__name__}: {exc}"
            self._append_stats({
                "ts": round(time.time(), 3), "provider": self.provider,
                "model": self.model, "outcome": "error",
                "error": type(exc).__name__,
                "latency_ms": round((time.monotonic() - started) * 1000.0, 1),
            })
            return None
        answer = (response.get("answers") or {}).get(question_name)
        choice = answer.get("choice") if isinstance(answer, dict) else None
        probs = answer.get("probabilities") if isinstance(answer, dict) else None
        if not isinstance(choice, str) or (allowed is not None and choice not in allowed) \
                or not isinstance(probs, dict) or any(
                    isinstance(value, bool) or not isinstance(value, (int, float))
                    for value in probs.values()
                ):
            self.error_calls += 1
            self.stop_reason = "unparsable"
            self._append_stats({
                "ts": round(time.time(), 3), "provider": self.provider,
                "model": self.model, "outcome": "error", "error": "unparsable",
                "attempts": meta.get("attempts"), "retries": meta.get("retries"),
                "latency_ms": round((time.monotonic() - started) * 1000.0, 1),
            })
            return None
        usage = response.get("usage") if isinstance(response, dict) else None
        cost = usage.get("cost") if isinstance(usage, dict) else None
        opencode = usage.get("opencode") if isinstance(usage, dict) else None
        billing = opencode.get("billing_source") if isinstance(opencode, dict) else None
        input_tokens = int(usage.get("input_tokens") or 0) if isinstance(usage, dict) else 0
        output_tokens = int(usage.get("output_tokens") or 0) if isinstance(usage, dict) else 0
        self.usage["input_tokens"] += input_tokens
        self.usage["output_tokens"] += output_tokens
        if isinstance(cost, (int, float)):
            self.usage["cost"] += float(cost)
        if billing:
            self.billing[billing] += 1
        record = {
            "ts": round(time.time(), 3),
            "provider": self.provider,
            "model": self.model,
            "question": question_name,
            "choice": choice,
            "probabilities": probs,
            "usage": usage,
            "cost": cost,
            "billing_source": billing,
            "attempts": meta.get("attempts"),
            "retries": meta.get("retries"),
            "latency_ms": meta.get("latency_ms"),
            "request_ms": meta.get("request_ms"),
            "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            "prompt_chars": len(prompt),
        }
        self.cache[cache_key] = {"key": cache_key, **record}
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        with self.cache_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"key": cache_key, **record}, ensure_ascii=False) + "\n")
        self._append_stats({"key": cache_key, "outcome": "answer", **record})
        return {**record, "cached": False}

    def stats_summary(self) -> str:
        return (
            f"live calls {self.live_calls}, cached {self.cache_hits}, "
            f"errors {self.error_calls}"
            + (f", stop {self.stop_reason}" if self.stop_reason else "")
            + f", input tokens {self.usage['input_tokens']}, "
            f"output tokens {self.usage['output_tokens']}, cost {self.usage['cost']:.6g}"
            + (f", billing {dict(self.billing)}" if self.billing else "")
        )


def _numeric(value: str | float | None, *, name: str, row_id: str) -> float:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"{row_id}: missing {name}")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{row_id}: non-numeric {name} {value!r}") from None


def cmd_label(args: argparse.Namespace) -> int:
    sheet_path = Path(args.sheet)
    prompts_path = Path(args.prompts)
    rows = _read_csv(sheet_path)
    if not prompts_path.exists():
        raise SystemExit(f"{prompts_path}: prompts file not found; run build-sheet first")
    prompts: dict[str, dict] = {}
    for line in prompts_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        prompts[record["annotation_id"]] = record
    missing = [row["annotation_id"] for row in rows if row["annotation_id"] not in prompts]
    if missing:
        raise SystemExit(f"{prompts_path}: missing prompts for {len(missing)} rows, e.g. {missing[:3]}")

    if args.dry_run:
        print(f"dry-run: {len(rows)} rows, {len(prompts)} prompts, "
              f"provider {args.provider}, model {jev_judge.PROVIDERS[args.provider]['model']}")
        return 0

    client = JevClient(
        args.provider, cache_dir=Path(args.cache_dir), key_file=Path(args.key_file),
        timeout=args.timeout, max_attempts=args.max_attempts,
    )
    processed = 0
    limit_reached = False
    for row in rows:
        record = prompts[row["annotation_id"]]
        kind = record.get("kind") or row.get("kind")
        if kind not in KINDS:
            raise SystemExit(f"{row['annotation_id']}: unknown kind {kind!r}")
        cached = client.cache.get(client._cache_key(record["prompt"], None, "verdict"))
        if cached is None and args.max_calls is not None and client.live_calls >= args.max_calls:
            limit_reached = True
            break
        answer = client.ask(record["prompt"])
        if answer is None:
            break
        probs = answer["probabilities"]
        row["model_label"] = answer["choice"]
        row["model_score"] = f"{float(probs.get('dirty', 0.0)):.4f}"
        row["model_p_clean"] = f"{float(probs.get('clean', 0.0)):.4f}"
        row["model_p_unclear"] = f"{float(probs.get('unclear', 0.0)):.4f}"
        processed += 1
    columns = list(rows[0].keys()) if rows else SHEET_COLUMNS
    _write_csv(sheet_path, columns, rows)
    print(f"labeled {processed}/{len(rows)} rows in {sheet_path} with {client.model}")
    print(client.stats_summary())
    if limit_reached:
        print(f"limit reached: max-calls {args.max_calls}")
    return 1 if client.stop_reason else 0


# --------------------------------------------------------------------------
# Evaluation (human labels only)
# --------------------------------------------------------------------------

def mann_whitney_auc(scores: list[float], labels: list[int]) -> float | None:
    positives = [score for score, label in zip(scores, labels) if label == 1]
    negatives = [score for score, label in zip(scores, labels) if label == 0]
    if not positives or not negatives:
        return None
    wins = 0.0
    for pos in positives:
        for neg in negatives:
            if pos > neg:
                wins += 1.0
            elif pos == neg:
                wins += 0.5
    return wins / (len(positives) * len(negatives))


def _share(count: int, total: int) -> float | None:
    return count / total if total else None


def evaluate_rows(rows: list[dict[str, str]], threshold: float) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        kind = (row.get("kind") or "").strip()
        if kind:
            grouped[kind].append(row)
        else:
            raise ValueError(f"{row.get('annotation_id', '?')}: empty kind")
    results: dict[str, dict[str, Any]] = {}
    for kind in KINDS:
        group = grouped.get(kind, [])
        label_counts = Counter()
        decisive: list[tuple[dict[str, str], int, float, float, float, str]] = []
        for row in group:
            label = (row.get("human_label") or "").strip()
            if not label:
                continue
            if label not in HUMAN_LABELS:
                raise ValueError(
                    f"{row.get('annotation_id', '?')}: unknown human_label {label!r}; "
                    f"expected one of {sorted(HUMAN_LABELS)}"
                )
            label_counts[label] += 1
            if label == "unclear":
                continue
            row_id = row.get("annotation_id", "?")
            score = _numeric(row.get("model_score"), name="model_score", row_id=row_id)
            p_clean = _numeric(row.get("model_p_clean"), name="model_p_clean", row_id=row_id)
            decisive.append((row, 1 if label == "dirty" else 0, score, p_clean, 0.0,
                             (row.get("model_label") or "").strip()))
        n_decisive = len(decisive)
        n_dirty = sum(label for _, label, _, _, _, _ in decisive)
        n_clean = n_decisive - n_dirty
        auc = mann_whitney_auc(
            [item[2] for item in decisive], [item[1] for item in decisive],
        ) if n_decisive else None
        dropped = [item for item in decisive if item[3] >= threshold]
        kept = [item for item in decisive if item[3] < threshold]
        dirty_dropped = sum(1 for item in dropped if item[1] == 1)
        clean_dropped = sum(1 for item in dropped if item[1] == 0)
        judge_false = sum(1 for item in decisive if item[1] == 0 and item[5] == "dirty")
        results[kind] = {
            "rows": len(group),
            "labeled": sum(label_counts.values()),
            "decisive": n_decisive,
            "dirty": n_dirty,
            "clean": n_clean,
            "unclear": label_counts.get("unclear", 0),
            "unlabeled": len(group) - sum(label_counts.values()),
            "auc": auc,
            "recall": _share(n_dirty - dirty_dropped, n_dirty),
            "false": _share(len(kept) - (n_dirty - dirty_dropped), n_clean),
            "dropped": _share(len(dropped), n_decisive),
            "dirty_dropped": _share(dirty_dropped, n_dirty),
            "clean_dropped": _share(clean_dropped, n_clean),
            "judge_false": _share(judge_false, n_clean),
        }
    return results


def _fmt_metric(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.3f}"


def cmd_eval(args: argparse.Namespace) -> int:
    paths = [Path(item) for item in args.sheet]
    rows: list[dict[str, str]] = []
    for path in paths:
        rows.extend(_read_csv(path))
    if rows:
        required = {"annotation_id", "kind", "human_label", "model_score", "model_p_clean", "model_label"}
        need = set(required)
        missing = need - set(rows[0].keys())
        if missing:
            raise SystemExit(f"{paths[0]}: missing columns {sorted(missing)}")
    results = evaluate_rows(rows, args.threshold)
    total_labeled = sum(item["labeled"] for item in results.values())
    if total_labeled == 0:
        print(
            f"BLOCKED: human_label пуст (размечено 0 из {len(rows)} строк) — "
            "метрики #005 не считаются; model_label/agent_review_* не заменяют ручную разметку."
        )
        for kind in KINDS:
            item = results[kind]
            print(f"  {kind}: rows {item['rows']}, labeled 0, n=0")
        return 0
    print(
        f"threshold {args.threshold:.2f} (clean dropped when p_clean >= threshold); "
        "labels only human_label in {dirty, clean, unclear}"
    )
    header = (
        "kind | labeled (dirty/clean/unclear) | AUC | recall@T | false@T | "
        "dropped@T | dirty_dropped | clean_dropped | judge_false"
    )
    print(header)
    for kind in KINDS:
        item = results[kind]
        print(
            f"{kind} | {item['labeled']} ({item['dirty']}/{item['clean']}/{item['unclear']}) | "
            f"{_fmt_metric(item['auc'])} | {_fmt_metric(item['recall'])} | "
            f"{_fmt_metric(item['false'])} | {_fmt_metric(item['dropped'])} | "
            f"{_fmt_metric(item['dirty_dropped'])} | {_fmt_metric(item['clean_dropped'])} | "
            f"{_fmt_metric(item['judge_false'])}"
        )
    return 0


# --------------------------------------------------------------------------
# Call accounting
# --------------------------------------------------------------------------

def summarize_accounting(stats_path: Path, cache_path: Path) -> list[str]:
    records: list[dict] = []
    if stats_path.exists():
        for line in stats_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                records.append(json.loads(line))
    by_model: dict[str, Counter] = defaultdict(Counter)
    by_date: dict[str, Counter] = defaultdict(Counter)
    billing: Counter = Counter()
    for record in records:
        model = record.get("model", "?")
        outcome = record.get("outcome", "?")
        by_model[model][outcome] += 1
        if outcome == "error" and record.get("error"):
            by_model[model][f"error:{record['error']}"] += 1
        ts = record.get("ts")
        if isinstance(ts, (int, float)):
            day = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
            by_date[day][model] += 1
        if record.get("billing_source"):
            billing[record["billing_source"]] += 1
    cache_count = 0
    if cache_path.exists():
        cache_count = sum(
            1 for line in cache_path.read_text(encoding="utf-8").splitlines() if line.strip()
        )
    lines = [
        f"stats {stats_path}: records {len(records)}; responses cache {cache_path}: {cache_count}",
        "calls by model: " + (", ".join(f"{model} {dict(counts)}" for model, counts in sorted(by_model.items())) or "none"),
        "calls by UTC date: " + (", ".join(f"{day} {dict(counts)}" for day, counts in sorted(by_date.items())) or "none"),
        "billing source: " + (", ".join(f"{key} {value}" for key, value in sorted(billing.items())) or "none"),
    ]
    return lines


def cmd_accounting(args: argparse.Namespace) -> int:
    cache_dir = Path(args.cache_dir)
    for line in summarize_accounting(cache_dir / "stats.jsonl", cache_dir / "responses.jsonl"):
        print(line)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    check = sub.add_parser("check-cards", help="validate the card file")
    check.add_argument("--cards", default=str(DEFAULT_CARDS))
    check.set_defaults(func=cmd_check_cards)

    build = sub.add_parser("build-sheet", help="extract candidates and build prompts")
    build.add_argument("--export", required=True)
    build.add_argument("--manifest", default="data/samples/pilot_manifest.csv")
    build.add_argument("--cache", default=str(ROOT / "data" / "cache" / "repos"))
    build.add_argument("--config", default="configs/pilot.yaml")
    build.add_argument("--cards", default=str(DEFAULT_CARDS))
    build.add_argument("--seed", type=int, default=DEFAULT_SEED)
    build.add_argument("--per-kind", type=int, default=2)
    build.add_argument("--counts", default=None, help="e.g. swallowed_error=2,deep_if=2,dep_cycle=2")
    build.add_argument("--repo-ids", default=None, help="comma-separated manifest repo ids")
    build.add_argument("--out-sheet", required=True)
    build.add_argument("--out-prompts", required=True)
    build.add_argument("--force", action="store_true")
    build.set_defaults(func=cmd_build)

    label = sub.add_parser("label", help="call Jev for prompts and update the sheet")
    label.add_argument("--sheet", required=True)
    label.add_argument("--prompts", required=True)
    label.add_argument("--cache-dir", default="tmp/jev_prefilter")
    label.add_argument("--provider", default=DEFAULT_PROVIDER)
    label.add_argument("--key-file", default=str(DEFAULT_KEY_FILE))
    label.add_argument("--timeout", type=float, default=120.0)
    label.add_argument("--max-attempts", type=int, default=1)
    label.add_argument("--max-calls", type=int, default=None)
    label.add_argument("--dry-run", action="store_true")
    label.set_defaults(func=cmd_label)

    evaluate = sub.add_parser("eval", help="score human-labeled sheet per kind")
    evaluate.add_argument("--sheet", nargs="+", required=True)
    evaluate.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    evaluate.set_defaults(func=cmd_eval)

    accounting = sub.add_parser("accounting", help="summarize calls and usage")
    accounting.add_argument("--cache-dir", required=True)
    accounting.set_defaults(func=cmd_accounting)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
