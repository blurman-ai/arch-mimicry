"""Git operations on untrusted repositories: metadata and sparse materialization only.

Never runs repository hooks, installs or builds; all git invocations disable
interactive prompts and LFS smudging.
"""
from __future__ import annotations

import os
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
            lazy_fetch: bool = False) -> bytes:
    cmd = ["git", "-c", "core.quotepath=false", *args]
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd) if cwd is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_git_env(lazy_fetch),
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(timeout=timeout)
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


def list_tree(repo_dir: Path, rev: str, timeout: int) -> list[str]:
    out = run_git_text(["ls-tree", "-r", "--name-only", rev], repo_dir, timeout)
    return [line for line in out.splitlines() if line]


def show_file(repo_dir: Path, rev: str, path: str, timeout: int, *,
              lazy_fetch: bool = False) -> str:
    data = run_git(["show", f"{rev}:{path}"], repo_dir, timeout, lazy_fetch=lazy_fetch)
    return data.decode("utf-8", errors="replace")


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


def _parse_unified_zero(diff_text: str) -> dict[str, set[int]]:
    added: dict[str, set[int]] = {}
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
        elif line.startswith("@@ ") and current is not None:
            # @@ -a,b +c,d @@
            plus = line.split("+", 1)[1].split(" ", 1)[0]
            if "," in plus:
                start_s, count_s = plus.split(",", 1)
                start, count = int(start_s), int(count_s)
            else:
                start, count = int(plus), 1
            for n in range(start, start + count):
                added[current].add(n)
    return added


def diff_added_lines(
    repo_dir: Path,
    sha: str,
    extensions: list[str],
    excluded_segments: list[str],
    timeout: int,
) -> dict[str, set[int]]:
    specs = _pathspecs(extensions, excluded_segments)
    args = ["diff", "--no-color", "--no-renames", "--unified=0", f"{sha}^", sha, "--", *specs]
    text = run_git_text(args, repo_dir, timeout, lazy_fetch=True)
    return _parse_unified_zero(text)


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
