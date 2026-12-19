"""Bounded, secret-sanitized context assembly with a stable composition hash."""
from __future__ import annotations

import hashlib
import posixpath
from pathlib import Path
from typing import Any

from .. import git_ops
from ..commits import SAMPLING_VERSION
from ..config import Config as PilotConfig
from ..owncode import LANG_EXTENSIONS, Category, classify_file
from .config import SemanticConfig
from .contract import canonical_json
from .redact import redact_secrets, secret_like_path_reason

CONTEXT_VERSION = "semantic-context-v1"
BLOCK_TYPES = frozenset({"meta", "signals", "diff", "base", "neighbor", "history"})
BLOCK_KEYS = frozenset({"block_id", "type", "path", "line_start", "line_end", "content"})
DOCUMENT_KEYS = frozenset({
    "context_version", "parent_sha", "blocks", "exclusions", "truncations",
    "total_chars", "estimated_tokens", "token_estimate_method", "context_hash",
})
REQUIRED_ROW_COLUMNS = (
    "repo_id", "full_name", "sha", "committed_at", "lang_group", "attribution_role",
    "files_touched", "touched_loc",
    "density_swallowed_error", "density_deep_if", "density_dep_cycle",
    *(f"density_{ring}_{kind}"
      for ring in ("func", "file", "dir", "repo")
      for kind in ("swallowed_error", "deep_if", "dep_cycle")),
)
KINDS = ("swallowed_error", "deep_if", "dep_cycle")
RINGS = ("func", "file", "dir", "repo")


class ContextError(RuntimeError):
    """Context cannot be assembled deterministically from the supplied inputs."""


def estimate_tokens(chars: int, divisor: int) -> int:
    if isinstance(chars, bool) or not isinstance(chars, int) or chars < 0:
        raise ContextError("chars must be a non-negative integer")
    if isinstance(divisor, bool) or not isinstance(divisor, int) or divisor <= 0:
        raise ContextError("token estimate divisor must be a positive integer")
    return (chars + divisor - 1) // divisor


def token_estimate_method(divisor: int) -> str:
    return f"ceil(chars/{divisor})"


def _row_text(row: dict[str, str], key: str) -> str:
    if key not in row:
        raise ContextError(f"row is missing required column {key!r}")
    value = row[key]
    if not isinstance(value, str):
        raise ContextError(f"row column {key!r} must be a string")
    return value


def _row_int(row: dict[str, str], key: str) -> int:
    text = _row_text(row, key)
    try:
        return int(text)
    except ValueError as exc:
        raise ContextError(f"row column {key!r} is not an integer: {text!r}") from exc


def _row_float(row: dict[str, str], key: str) -> float:
    text = _row_text(row, key)
    try:
        return float(text)
    except ValueError as exc:
        raise ContextError(f"row column {key!r} is not a number: {text!r}") from exc


def _git_text(repo_dir: Path, args: list[str], timeout: int) -> str:
    try:
        return git_ops.run_git_text(args, repo_dir, timeout, lazy_fetch=False)
    except git_ops.GitError as exc:
        raise ContextError(f"git {' '.join(args[:3])} failed: {exc.detail[:200]}") from exc


def _git_bytes(repo_dir: Path, args: list[str], timeout: int) -> bytes:
    try:
        return git_ops.run_git(args, repo_dir, timeout, lazy_fetch=False)
    except git_ops.GitError as exc:
        raise ContextError(f"git {' '.join(args[:3])} failed: {exc.detail[:200]}") from exc


def resolve_parent(repo_dir: Path, sha: str, timeout: int) -> str:
    line = _git_text(repo_dir, ["rev-list", "--parents", "-n", "1", sha], timeout).strip()
    parts = line.split()
    if len(parts) != 2 or parts[0] != sha:
        raise ContextError(f"expected a single-parent commit for {sha}, got {parts!r}")
    return parts[1]


def _changed_paths(repo_dir: Path, parent: str, sha: str, timeout: int) -> list[str]:
    raw = _git_bytes(
        repo_dir, ["diff", "--no-color", "--no-renames", "--name-only", "-z", parent, sha],
        timeout,
    )
    return sorted(path for path in raw.decode("utf-8", errors="replace").split("\0") if path)


def _commit_message(repo_dir: Path, sha: str, timeout: int) -> str:
    return _git_text(
        repo_dir, ["log", "-1", "--no-show-signature", "--format=%B", sha], timeout,
    ).strip()


def _show_blob(repo_dir: Path, rev: str, path: str, timeout: int) -> str:
    return _git_bytes(repo_dir, ["cat-file", "-p", f"{rev}:{path}"], timeout).decode(
        "utf-8", errors="replace",
    )


def _show_blob_optional(repo_dir: Path, rev: str, path: str, timeout: int) -> str | None:
    try:
        return _show_blob(repo_dir, rev, path, timeout)
    except ContextError:
        return None


def _classified_own(
    pilot_cfg: PilotConfig,
    full_name: str,
    path: str,
    content: str | None,
    lang_group: str,
) -> bool:
    if lang_group not in LANG_EXTENSIONS:
        raise ContextError(f"unknown lang_group {lang_group!r}")
    if posixpath.splitext(path)[1].lower() not in LANG_EXTENSIONS[lang_group]:
        return False
    return classify_file(pilot_cfg, full_name, path, content=content).category == Category.OWN.value


def _select_own_paths(
    cfg: SemanticConfig,
    pilot_cfg: PilotConfig,
    repo_dir: Path,
    parent: str,
    sha: str,
    row: dict[str, str],
) -> tuple[list[str], list[dict[str, str]]]:
    timeout = cfg.context.git_timeout_seconds
    full_name = _row_text(row, "full_name")
    lang_group = _row_text(row, "lang_group")
    selected: list[str] = []
    exclusions: list[dict[str, str]] = []
    for path in _changed_paths(repo_dir, parent, sha, timeout):
        secret_reason = secret_like_path_reason(path)
        if secret_reason is not None:
            exclusions.append({"path": path, "reason": secret_reason})
            continue
        content = _show_blob_optional(repo_dir, sha, path, timeout)
        if content is None:
            content = _show_blob_optional(repo_dir, parent, path, timeout)
        if not _classified_own(pilot_cfg, full_name, path, content, lang_group):
            continue
        selected.append(path)
    selected.sort()
    if not selected:
        raise ContextError(f"commit {sha} has no changed own-code files in the commit scope")
    if len(selected) > cfg.context.max_files:
        for path in selected[cfg.context.max_files:]:
            exclusions.append({"path": path, "reason": "max_files_limit"})
        selected = selected[:cfg.context.max_files]
    exclusions.sort(key=lambda item: (item["path"], item["reason"]))
    return selected, exclusions


def _clip(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit], True


def _build_meta_block(
    repo_dir: Path,
    sha: str,
    parent: str,
    row: dict[str, str],
    paths: list[str],
    cfg: SemanticConfig,
) -> dict[str, Any]:
    timeout = cfg.context.git_timeout_seconds
    message_raw = redact_secrets(_commit_message(repo_dir, sha, timeout))
    message, _ = _clip(message_raw, cfg.context.max_commit_message_chars)
    lines = [
        f"sha: {sha}",
        f"parent: {parent}",
        f"committed_at: {_row_text(row, 'committed_at')}",
        f"changed_own_files: {canonical_json(paths)}",
        "message:",
        message,
    ]
    return _block("meta", "meta", None, None, None, "\n".join(lines))


def _build_signals_block(row: dict[str, str]) -> dict[str, Any]:
    for column in REQUIRED_ROW_COLUMNS:
        _row_text(row, column)
    baseline = {
        kind: _row_float(row, f"density_{kind}") for kind in KINDS
    }
    rings = {
        ring: {
            kind: _row_float(row, f"density_{ring}_{kind}") for kind in KINDS
        }
        for ring in RINGS
    }
    signals = {
        "sampling_version": SAMPLING_VERSION,
        "files_touched": _row_int(row, "files_touched"),
        "touched_loc": _row_int(row, "touched_loc"),
        "baseline_density_per_kloc": baseline,
        "baseline_ring_density_per_kloc": rings,
    }
    return _block("signals", "signals", None, None, None, canonical_json(signals))


def _build_history_block(
    repo_dir: Path,
    parent: str,
    paths: list[str],
    cfg: SemanticConfig,
) -> dict[str, Any]:
    timeout = cfg.context.git_timeout_seconds
    args = [
        "log", f"-n{cfg.context.max_history_commits}", "--no-show-signature",
        "--format=%H%x1f%ct%x1f%s", parent, "--", *paths,
    ]
    raw = _git_text(repo_dir, args, timeout)
    lines: list[str] = []
    for record in raw.splitlines():
        parts = record.split("\x1f")
        if len(parts) != 3:
            continue
        short_sha, timestamp, subject = parts
        subject = redact_secrets(subject.strip())
        lines.append(f"{short_sha[:12]}\t{timestamp}\t{subject}")
    content = "\n".join(lines) if lines else "(no prior commits for changed own paths)"
    content, _ = _clip(content, cfg.context.max_history_chars)
    return _block("history", "history", None, None, None, content)


def _numbered_lines(
    lines: list[str],
    numbers: list[int],
    *,
    max_chars: int,
) -> tuple[str, int, int, int, bool]:
    rendered_all = [f"{number}: {redact_secrets(line)}" for number, line in zip(numbers, lines)]
    original_chars = sum(len(item) + 1 for item in rendered_all)
    output: list[str] = []
    kept_numbers: list[int] = []
    previous: int | None = None
    used = 0
    truncated = False
    for number, rendered in zip(numbers, rendered_all):
        if previous is not None and number != previous + 1:
            separator = "..."
            if used + len(separator) + 1 > max_chars:
                truncated = True
                break
            output.append(separator)
            used += len(separator) + 1
        if used + len(rendered) + 1 > max_chars:
            remaining = max_chars - used - 1
            if remaining > 0:
                output.append(rendered[:remaining])
                kept_numbers.append(number)
                used += remaining + 1
            truncated = True
            break
        output.append(rendered)
        kept_numbers.append(number)
        used += len(rendered) + 1
        previous = number
    if not kept_numbers:
        raise ContextError("context block has no content within the char limit")
    if len(kept_numbers) < len(numbers):
        truncated = True
    return "\n".join(output), kept_numbers[0], kept_numbers[-1], original_chars, truncated


def _build_base_block(
    repo_dir: Path,
    parent: str,
    sha: str,
    path: str,
    cfg: SemanticConfig,
) -> tuple[dict[str, Any] | None, dict[str, int | str] | None]:
    timeout = cfg.context.git_timeout_seconds
    try:
        content = _show_blob(repo_dir, parent, path, timeout)
    except ContextError:
        return None, None
    lines = content.splitlines()
    if not lines:
        return None, None
    diff_text = _git_text(
        repo_dir,
        ["diff", "--no-color", "--no-renames", "--unified=0", parent, sha, "--", path],
        timeout,
    )
    parsed = git_ops._parse_unified_zero(diff_text)
    if path not in parsed.hunks:
        return None, None
    hunks = parsed.hunks[path]
    chosen: list[int] = []
    seen: set[int] = set()
    line_truncated = False
    for hunk in sorted(hunks, key=lambda item: (item.old_start, item.old_count)):
        if hunk.old_count > 0:
            start = max(1, hunk.old_start - 3)
            end = min(len(lines), hunk.old_start + hunk.old_count - 1 + 3)
        else:
            start = max(1, hunk.old_start - 3)
            end = min(len(lines), hunk.old_start + 3)
        for number in range(start, end + 1):
            if number in seen:
                continue
            if len(chosen) >= cfg.context.max_base_lines:
                line_truncated = True
                break
            seen.add(number)
            chosen.append(number)
        if line_truncated:
            break
    if not chosen:
        return None, None
    chosen.sort()
    numbered = [lines[number - 1] for number in chosen]
    block_content, line_start, line_end, original_chars, char_truncated = _numbered_lines(
        numbered, chosen, max_chars=cfg.context.max_base_chars,
    )
    block = _block(f"base:{path}", "base", path, line_start, line_end, block_content)
    truncation = None
    if line_truncated or char_truncated:
        truncation = {
            "block_id": block["block_id"],
            "original_chars": original_chars,
            "kept_chars": len(block_content),
        }
    return block, truncation


def _parent_tree_paths(repo_dir: Path, parent: str, timeout: int) -> list[str]:
    raw = _git_bytes(
        repo_dir, ["ls-tree", "-r", "--name-only", "-z", parent], timeout,
    )
    return sorted(path for path in raw.decode("utf-8", errors="replace").split("\0") if path)


def _neighbor_candidates(
    all_paths: list[str],
    touched_path: str,
    touched_set: set[str],
    lang_group: str,
    pilot_cfg: PilotConfig,
    full_name: str,
) -> list[str]:
    directory = posixpath.dirname(touched_path)
    touched_suffix = posixpath.splitext(touched_path)[1].lower()
    extensions = LANG_EXTENSIONS[lang_group]
    candidates: list[str] = []
    for path in all_paths:
        if path in touched_set or posixpath.dirname(path) != directory:
            continue
        if posixpath.splitext(path)[1].lower() not in extensions:
            continue
        if secret_like_path_reason(path) is not None:
            continue
        if classify_file(pilot_cfg, full_name, path).category != Category.OWN.value:
            continue
        candidates.append(path)
    candidates.sort(key=lambda item: (
        posixpath.splitext(item)[1].lower() != touched_suffix, item,
    ))
    return candidates


def _build_neighbor_blocks(
    repo_dir: Path,
    parent: str,
    touched_paths: list[str],
    cfg: SemanticConfig,
    pilot_cfg: PilotConfig,
    full_name: str,
    lang_group: str,
) -> tuple[list[dict[str, Any]], list[dict[str, int | str]]]:
    if cfg.context.max_neighbors <= 0:
        return [], []
    timeout = cfg.context.git_timeout_seconds
    all_paths = _parent_tree_paths(repo_dir, parent, timeout)
    touched_set = set(touched_paths)
    used_neighbors: set[str] = set()
    blocks: list[dict[str, Any]] = []
    truncations: list[dict[str, int | str]] = []
    for touched_path in touched_paths:
        if len(blocks) >= cfg.context.max_neighbors:
            break
        candidates = _neighbor_candidates(
            all_paths, touched_path, touched_set, lang_group, pilot_cfg, full_name,
        )
        for candidate in candidates:
            if candidate in used_neighbors:
                continue
            try:
                content = _show_blob(repo_dir, parent, candidate, timeout)
            except ContextError:
                continue
            lines = content.splitlines()
            if not lines:
                continue
            take = lines[:cfg.context.max_neighbor_lines]
            numbers = list(range(1, len(take) + 1))
            rendered, start, end, original_chars, truncated = _numbered_lines(
                take, numbers, max_chars=cfg.context.max_neighbor_chars,
            )
            block = _block(
                f"neighbor:{candidate}", "neighbor", candidate, start, end, rendered,
            )
            blocks.append(block)
            if truncated or len(lines) > len(take):
                truncations.append({
                    "block_id": block["block_id"],
                    "original_chars": original_chars,
                    "kept_chars": len(rendered),
                })
            used_neighbors.add(candidate)
            break
    return blocks, truncations


def _build_diff_block(
    repo_dir: Path,
    parent: str,
    sha: str,
    path: str,
    cfg: SemanticConfig,
) -> tuple[dict[str, Any] | None, dict[str, int | str] | None]:
    timeout = cfg.context.git_timeout_seconds
    diff_text = _git_text(
        repo_dir,
        [
            "diff", "--no-color", "--no-renames", "--no-ext-diff", "--unified=3",
            parent, sha, "--", path,
        ],
        timeout,
    )
    if not diff_text.strip():
        return None, None
    redacted = redact_secrets(diff_text)
    content, clipped = _clip(redacted, cfg.context.max_file_diff_chars)
    block = _block(f"diff:{path}", "diff", path, None, None, content)
    truncation = None
    if clipped:
        truncation = {
            "block_id": block["block_id"],
            "original_chars": len(redacted),
            "kept_chars": len(content),
        }
    return block, truncation


def _block(
    block_id: str,
    block_type: str,
    path: str | None,
    line_start: int | None,
    line_end: int | None,
    content: str,
) -> dict[str, Any]:
    if block_type not in BLOCK_TYPES:
        raise ContextError(f"unknown block type {block_type!r}")
    return {
        "block_id": block_id,
        "type": block_type,
        "path": path,
        "line_start": line_start,
        "line_end": line_end,
        "content": content,
    }


def _apply_global_limit(
    blocks: list[dict[str, Any]],
    cfg: SemanticConfig,
) -> tuple[list[dict[str, Any]], list[dict[str, int | str]]]:
    cap = min(
        cfg.context.max_chars,
        cfg.context.max_estimated_tokens * cfg.context.token_estimate_divisor,
    )
    mandatory = [block for block in blocks if block["type"] in ("meta", "signals")]
    mandatory_chars = sum(len(block["content"]) for block in mandatory)
    if mandatory_chars > cap:
        raise ContextError(
            f"meta+signals blocks need {mandatory_chars} chars, limit is {cap}"
        )
    kept: list[dict[str, Any]] = []
    truncations: list[dict[str, int | str]] = []
    used = 0
    for block in blocks:
        remaining = cap - used
        original = len(block["content"])
        if original <= remaining:
            kept.append(block)
            used += original
            continue
        if remaining <= 0:
            truncations.append({
                "block_id": block["block_id"],
                "original_chars": original,
                "kept_chars": 0,
            })
            continue
        clipped = {**block, "content": block["content"][:remaining]}
        kept.append(clipped)
        used += remaining
        truncations.append({
            "block_id": block["block_id"],
            "original_chars": original,
            "kept_chars": remaining,
        })
    return kept, truncations


def compute_context_hash(blocks: list[dict[str, Any]]) -> str:
    payload = {
        "context_version": CONTEXT_VERSION,
        "blocks": blocks,
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def build_context(
    cfg: SemanticConfig,
    pilot_cfg: PilotConfig,
    repo_dir: Path,
    row: dict[str, str],
) -> dict[str, Any]:
    """Build a deterministic bound context document for one commit row."""
    if not repo_dir.is_dir():
        raise ContextError(f"repository cache directory is missing: {repo_dir}")
    timeout = cfg.context.git_timeout_seconds
    for column in REQUIRED_ROW_COLUMNS:
        _row_text(row, column)
    sha = _row_text(row, "sha")
    parent = resolve_parent(repo_dir, sha, timeout)
    paths, exclusions = _select_own_paths(cfg, pilot_cfg, repo_dir, parent, sha, row)
    blocks: list[dict[str, Any]] = [
        _build_meta_block(repo_dir, sha, parent, row, paths, cfg),
        _build_signals_block(row),
    ]
    block_truncations: list[dict[str, int | str]] = []
    for path in paths:
        diff_block, diff_truncation = _build_diff_block(repo_dir, parent, sha, path, cfg)
        if diff_block is not None:
            blocks.append(diff_block)
        if diff_truncation is not None:
            block_truncations.append(diff_truncation)
        base_block, base_truncation = _build_base_block(repo_dir, parent, sha, path, cfg)
        if base_block is not None:
            blocks.append(base_block)
        else:
            exclusions.append({"path": path, "reason": "no_parent_base_context"})
        if base_truncation is not None:
            block_truncations.append(base_truncation)
    neighbor_blocks, neighbor_truncations = _build_neighbor_blocks(
        repo_dir, parent, paths, cfg, pilot_cfg,
        _row_text(row, "full_name"), _row_text(row, "lang_group"),
    )
    blocks.extend(neighbor_blocks)
    block_truncations.extend(neighbor_truncations)
    blocks.append(_build_history_block(repo_dir, parent, paths, cfg))
    blocks, global_truncations = _apply_global_limit(blocks, cfg)
    truncations = block_truncations + global_truncations
    blocks_index(blocks)
    exclusions.sort(key=lambda item: (item["path"], item["reason"]))
    total_chars = sum(len(block["content"]) for block in blocks)
    divisor = cfg.context.token_estimate_divisor
    return {
        "context_version": CONTEXT_VERSION,
        "parent_sha": parent,
        "blocks": blocks,
        "exclusions": exclusions,
        "truncations": truncations,
        "total_chars": total_chars,
        "estimated_tokens": estimate_tokens(total_chars, divisor),
        "token_estimate_method": token_estimate_method(divisor),
        "context_hash": compute_context_hash(blocks),
    }


def blocks_index(blocks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for block in blocks:
        if not isinstance(block, dict) or set(block) != BLOCK_KEYS:
            raise ContextError("context block has unexpected keys")
        block_id = block["block_id"]
        if not isinstance(block_id, str) or not block_id:
            raise ContextError("context block_id must be a non-empty string")
        if block_id in index:
            raise ContextError(f"duplicate context block_id {block_id!r}")
        if block["type"] not in BLOCK_TYPES:
            raise ContextError(f"unknown context block type {block['type']!r}")
        if block["path"] is not None and not isinstance(block["path"], str):
            raise ContextError(f"block {block_id}: path must be string or null")
        start, end = block["line_start"], block["line_end"]
        if (start is None) != (end is None):
            raise ContextError(f"block {block_id}: line_start/line_end must both be null or ints")
        if start is not None:
            if isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, int) \
                    or not isinstance(end, int) or start < 1 or end < start:
                raise ContextError(f"block {block_id}: invalid line range")
        if not isinstance(block["content"], str):
            raise ContextError(f"block {block_id}: content must be a string")
        index[block_id] = block
    return index


def validate_context_document(document: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(document, dict) or set(document) != DOCUMENT_KEYS:
        raise ContextError("context document has missing or unknown keys")
    if document["context_version"] != CONTEXT_VERSION:
        raise ContextError(
            f"unsupported context_version {document['context_version']!r}"
        )
    if not isinstance(document["parent_sha"], str) or not document["parent_sha"]:
        raise ContextError("context parent_sha must be a non-empty string")
    blocks = document["blocks"]
    if not isinstance(blocks, list):
        raise ContextError("context blocks must be a list")
    blocks_index(blocks)
    if not isinstance(document["exclusions"], list):
        raise ContextError("context exclusions must be a list")
    if not isinstance(document["truncations"], list):
        raise ContextError("context truncations must be a list")
    total_chars = sum(len(block["content"]) for block in blocks)
    if document["total_chars"] != total_chars:
        raise ContextError("context total_chars does not match block contents")
    if not isinstance(document["token_estimate_method"], str) or not document["token_estimate_method"]:
        raise ContextError("context token_estimate_method must be a non-empty string")
    if document["context_hash"] != compute_context_hash(blocks):
        raise ContextError("context_hash does not match block contents")
    return document


def build_context_for_row(
    cfg: SemanticConfig,
    pilot_cfg: PilotConfig,
    repo_cache: Path,
    row: dict[str, str],
) -> dict[str, Any]:
    repo_id = _row_text(row, "repo_id")
    repo_dir = repo_cache / repo_id
    document = build_context(cfg, pilot_cfg, repo_dir, row)
    return validate_context_document(document)
