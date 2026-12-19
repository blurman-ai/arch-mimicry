"""Git operations on untrusted repositories: metadata and sparse materialization only.

Never runs repository hooks, installs or builds; all git invocations disable
interactive prompts and LFS smudging.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator


class GitError(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def _git_env(lazy_fetch: bool = False) -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    if lazy_fetch:
        env.pop("GIT_NO_LAZY_FETCH", None)
    else:
        # Blobless clones must not silently download every blob for a metadata call.
        env["GIT_NO_LAZY_FETCH"] = "1"
    return env


def run_git(args: list[str], cwd: Path | None, timeout: int, *,
            lazy_fetch: bool = False, input_data: bytes | None = None) -> bytes:
    cmd = ["git", "-c", "core.quotepath=false", *args]
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd) if cwd is not None else None,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_git_env(lazy_fetch),
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(input=input_data, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.communicate()
        raise GitError("timeout", f"git timed out after {timeout}s")
    if proc.returncode != 0:
        detail = err.decode("utf-8", errors="replace").strip()[-800:]
        raise GitError("failed", detail)
    return out


def run_git_text(args: list[str], cwd: Path | None, timeout: int, *,
                 lazy_fetch: bool = False) -> str:
    return run_git(args, cwd, timeout, lazy_fetch=lazy_fetch).decode("utf-8", errors="replace")


def clone_shallow_blobless(url: str, dest: Path, since: str, timeout: int) -> None:
    """Clone into a temporary sibling, then atomically rename."""
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    if part.exists():
        shutil.rmtree(part, ignore_errors=True)
    try:
        run_git(
            ["clone", "--filter=blob:none", "--no-checkout", f"--shallow-since={since}",
             "--no-tags", "--quiet", url, str(part)],
            None, timeout,
        )
        os.replace(part, dest)
    except GitError:
        if part.exists():
            shutil.rmtree(part, ignore_errors=True)
        raise


def materialize_sparse(dest: Path, patterns: list[str], timeout: int) -> None:
    args = ["sparse-checkout", "set", "--no-cone", *patterns]
    run_git(args, dest, timeout, lazy_fetch=True)
    run_git(["checkout", "--quiet", "HEAD"], dest, timeout, lazy_fetch=True)


def head_sha(repo_dir: Path, timeout: int) -> str:
    return run_git_text(["rev-parse", "HEAD"], repo_dir, timeout).strip()


def is_shallow_repository(repo_dir: Path, timeout: int) -> bool:
    out = run_git_text(["rev-parse", "--is-shallow-repository"], repo_dir, timeout).strip()
    if out not in ("true", "false"):
        raise GitError("failed", f"unexpected shallow flag: {out!r}")
    return out == "true"


def _check_branch(repo_dir: Path, branch: str, timeout: int) -> str:
    out = run_git_text(["check-ref-format", "--branch", branch], repo_dir, timeout).strip()
    if not out:
        raise GitError("failed", f"invalid branch name: {branch!r}")
    return out


def _fetch_branch(repo_dir: Path, branch: str, timeout: int, extra: list[str]) -> str:
    branch = _check_branch(repo_dir, branch, timeout)
    refspec = f"+refs/heads/{branch}:refs/remotes/origin/{branch}"
    run_git(["fetch", "--filter=blob:none", "--no-tags", *extra, "origin", refspec],
            repo_dir, timeout)
    remote = run_git_text(
        ["rev-parse", f"refs/remotes/origin/{branch}"], repo_dir, timeout
    ).strip()
    run_git(["update-ref", f"refs/heads/{branch}", remote], repo_dir, timeout)
    return remote


def fetch_branch_blobless(repo_dir: Path, branch: str, timeout: int) -> tuple[str, str]:
    """Fetch new commits of a branch without blobs or checkout; returns (old, new) heads."""
    old = head_sha(repo_dir, timeout)
    new = _fetch_branch(repo_dir, branch, timeout, [])
    return old, new


def deepen_history_blobless(
    repo_dir: Path, branch: str, commits: int, timeout: int,
) -> tuple[str, str]:
    """Deepen a shallow history by commits without pulling blobs or checking out."""
    if commits <= 0:
        raise GitError("failed", f"deepen commits must be positive: {commits}")
    old = head_sha(repo_dir, timeout)
    new = _fetch_branch(repo_dir, branch, timeout, [f"--deepen={commits}"])
    return old, new


def count_commits_between(repo_dir: Path, old: str, new: str, timeout: int) -> int:
    if old == new:
        return 0
    out = run_git_text(["rev-list", "--count", f"{old}..{new}"], repo_dir, timeout).strip()
    return int(out)


def list_tree(repo_dir: Path, rev: str, timeout: int) -> list[str]:
    out = run_git_text(["ls-tree", "-r", "--name-only", rev], repo_dir, timeout)
    return [line for line in out.splitlines() if line]


def list_tree_blobs(repo_dir: Path, rev: str, timeout: int) -> list[tuple[str, str]]:
    out = run_git_text(["ls-tree", "-r", rev], repo_dir, timeout)
    entries: list[tuple[str, str]] = []
    for line in out.splitlines():
        if "\t" not in line:
            continue
        meta, path = line.split("\t", 1)
        cols = meta.split()
        if len(cols) >= 3 and cols[1] == "blob":
            entries.append((path, cols[2]))
    return entries


def show_file(repo_dir: Path, rev: str, path: str, timeout: int, *,
              lazy_fetch: bool = False) -> str:
    data = run_git(["show", f"{rev}:{path}"], repo_dir, timeout, lazy_fetch=lazy_fetch)
    return data.decode("utf-8", errors="replace")


def show_blobs(repo_dir: Path, object_ids: list[str], timeout: int, *,
               lazy_fetch: bool = False) -> dict[str, bytes | None]:
    if not object_ids:
        return {}
    payload = "".join(f"{oid}\n" for oid in object_ids).encode("utf-8")
    out = run_git(["cat-file", "--batch"], repo_dir, timeout, lazy_fetch=lazy_fetch,
                  input_data=payload)
    result: dict[str, bytes | None] = {}
    pos = 0
    while pos < len(out):
        nl = out.find(b"\n", pos)
        if nl < 0:
            raise GitError("failed", "cat-file --batch returned a truncated header")
        header = out[pos:nl].decode("utf-8", errors="replace")
        pos = nl + 1
        parts = header.split()
        if len(parts) >= 2 and parts[1] == "missing":
            result[parts[0]] = None
            continue
        if len(parts) < 3 or parts[1] != "blob" or not parts[2].isdigit():
            raise GitError("failed", f"unexpected cat-file header: {header[-200:]}")
        size = int(parts[2])
        end = pos + size
        if end > len(out):
            raise GitError("failed", f"cat-file blob is truncated: {parts[0]}")
        result[parts[0]] = out[pos:end]
        pos = end + 1
    missing = [oid for oid in object_ids if oid not in result]
    if missing:
        raise GitError("failed", f"cat-file omitted {len(missing)} objects")
    return result


@dataclass(frozen=True)
class GitCommit:
    sha: str
    parents: tuple[str, ...]
    timestamp: int
    author_name: str
    author_email: str
    body: str


def log_commits(repo_dir: Path, timeout: int) -> list[GitCommit]:
    fmt = "%H%x1f%P%x1f%ct%x1f%an%x1f%ae%x1f%B%x1e"
    raw = run_git_text(["log", f"--format={fmt}"], repo_dir, timeout)
    commits: list[GitCommit] = []
    for record in raw.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        parts = record.split("\x1f")
        if len(parts) < 6:
            continue
        sha, parents_s, ts_s, an, ae = parts[0], parts[1], parts[2], parts[3], parts[4]
        body = "\x1f".join(parts[5:])
        if not ts_s.isdigit():
            continue
        parents = tuple(parents_s.split()) if parents_s.strip() else ()
        commits.append(GitCommit(sha.strip(), parents, int(ts_s), an, ae, body))
    return commits


def _pathspecs(extensions: list[str], excluded_segments: list[str]) -> list[str]:
    specs = [f":(glob)**/*{ext}" for ext in extensions]
    specs += [f":(glob)*{ext}" for ext in extensions]
    for seg in excluded_segments:
        specs.append(f":(exclude,glob)**/{seg}/**")
        specs.append(f":(exclude,glob){seg}/**")
    return specs


@dataclass(frozen=True)
class DiffHunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int


@dataclass
class DiffResult:
    added: dict[str, set[int]]
    hunks: dict[str, list[DiffHunk]]


HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _parse_unified_zero(diff_text: str) -> DiffResult:
    added: dict[str, set[int]] = {}
    hunks: dict[str, list[DiffHunk]] = {}
    current: str | None = None
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            target = line[4:]
            if target == "/dev/null":
                current = None
                continue
            if target.startswith("b/"):
                target = target[2:]
            current = target
            added.setdefault(current, set())
            hunks.setdefault(current, [])
        elif line.startswith("@@ ") and current is not None:
            match = HUNK_HEADER.match(line)
            if match is None:
                raise GitError("failed", f"unparseable diff hunk header: {line[:200]}")
            old_count = int(match.group(2)) if match.group(2) is not None else 1
            new_count = int(match.group(4)) if match.group(4) is not None else 1
            hunks[current].append(DiffHunk(
                old_start=int(match.group(1)), old_count=old_count,
                new_start=int(match.group(3)), new_count=new_count,
            ))
            start = int(match.group(3))
            for n in range(start, start + new_count):
                added[current].add(n)
    return DiffResult(added=added, hunks=hunks)


def diff_changes(
    repo_dir: Path,
    sha: str,
    extensions: list[str],
    excluded_segments: list[str],
    timeout: int,
) -> DiffResult:
    specs = _pathspecs(extensions, excluded_segments)
    args = ["diff", "--no-color", "--no-renames", "--unified=0", f"{sha}^", sha, "--", *specs]
    text = run_git_text(args, repo_dir, timeout, lazy_fetch=True)
    return _parse_unified_zero(text)


def diff_added_lines(
    repo_dir: Path,
    sha: str,
    extensions: list[str],
    excluded_segments: list[str],
    timeout: int,
) -> dict[str, set[int]]:
    return diff_changes(repo_dir, sha, extensions, excluded_segments, timeout).added


def diff_numstat(
    repo_dir: Path,
    sha: str,
    extensions: list[str],
    excluded_segments: list[str],
    timeout: int,
) -> int:
    specs = _pathspecs(extensions, excluded_segments)
    text = run_git_text(["diff", "--no-renames", "--numstat", f"{sha}^", sha, "--", *specs],
                        repo_dir, timeout, lazy_fetch=True)
    total = 0
    for line in text.splitlines():
        cols = line.split("\t")
        if len(cols) >= 3 and cols[0].isdigit():
            total += int(cols[0])
    return total


def iter_files(root: Path) -> Iterator[Path]:
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        for name in sorted(filenames):
            yield Path(dirpath) / name
