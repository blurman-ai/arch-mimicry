"""Shape distance and repository-cluster bootstrap for precedent similarity (#008)."""
from __future__ import annotations

import math
import random
import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from typing import Sequence

METRIC_VERSION = "tree-token-lev-1"
SIZE_TOLERANCE = 0.20
SIZE_TOLERANCE_MIN = 2

# Normalized shapes contain tree-sitter unnamed token text as well as AST labels
# and punctuation, so every non-whitespace single punctuation char is a token.
_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[^\sA-Za-z0-9_]")


@dataclass(frozen=True)
class PoolOccurrence:
    repo_id: int
    kind: str
    language: str
    path: str
    line: int
    block_line: int
    block_end_line: int
    fingerprint: str
    size: int


@dataclass(frozen=True)
class BootstrapCI:
    n: int
    repos: int
    estimate: float
    low: float
    high: float


def tokenize_shape(shape: str) -> tuple[str, ...]:
    if not shape:
        raise ValueError("occurrence shape is empty")
    tokens = tuple(_TOKEN_RE.findall(shape))
    if not tokens:
        raise ValueError("occurrence shape has no tokens")
    return tokens


def _levenshtein(a: Sequence[str], b: Sequence[str], max_edits: int | None) -> int:
    la, lb = len(a), len(b)
    if max_edits is not None and abs(la - lb) > max_edits:
        return max_edits + 1
    if not a:
        return lb
    if not b:
        return la
    if max_edits is None:
        prev = list(range(lb + 1))
        for i, ca in enumerate(a, 1):
            curr = [i] + [0] * lb
            for j, cb in enumerate(b, 1):
                curr[j] = min(
                    prev[j] + 1,
                    curr[j - 1] + 1,
                    prev[j - 1] + (ca != cb),
                )
            prev = curr
        return prev[lb]
    inf = max_edits + 1
    prev = [inf] * (lb + 1)
    for j in range(min(lb, max_edits) + 1):
        prev[j] = j
    for i in range(1, la + 1):
        lo = max(1, i - max_edits)
        hi = min(lb, i + max_edits)
        curr = [inf] * (lb + 1)
        if i <= max_edits:
            curr[0] = i
        row_min = inf
        for j in range(lo, hi + 1):
            value = min(
                prev[j] + 1,
                curr[j - 1] + 1,
                prev[j - 1] + (a[i - 1] != b[j - 1]),
            )
            curr[j] = value
            if value < row_min:
                row_min = value
        if row_min > max_edits:
            return inf
        prev = curr
    return prev[lb]


def normalized_distance(tokens_a: Sequence[str], tokens_b: Sequence[str]) -> float:
    if not tokens_a or not tokens_b:
        raise ValueError("distance requires non-empty token sequences")
    if tuple(tokens_a) == tuple(tokens_b):
        return 0.0
    max_len = max(len(tokens_a), len(tokens_b))
    return _levenshtein(tokens_a, tokens_b, None) / max_len


def distance_below(tokens_a: Sequence[str], tokens_b: Sequence[str], limit: float) -> float:
    """Return exact normalized distance when it is < limit, otherwise limit."""
    if limit <= 0.0:
        return limit
    if tuple(tokens_a) == tuple(tokens_b):
        return 0.0
    max_len = max(len(tokens_a), len(tokens_b))
    cutoff = math.ceil(limit * max_len) - 1
    if cutoff < 0:
        return limit
    edits = _levenshtein(tokens_a, tokens_b, cutoff)
    if edits > cutoff:
        return limit
    return edits / max_len


def size_tolerance(size: int) -> int:
    if size < 1:
        raise ValueError("occurrence size must be positive")
    return max(SIZE_TOLERANCE_MIN, round(size * SIZE_TOLERANCE))


class PoolIndex:
    """Pre-sorted occurrence pool for repeated size-band draws."""

    def __init__(self, entries: Sequence[PoolOccurrence]):
        self.entries = sorted(entries, key=lambda item: (
            item.size, item.repo_id, item.path, item.line, item.block_line,
            item.block_end_line, item.fingerprint,
        ))
        self.sizes = [item.size for item in self.entries]

    def __len__(self) -> int:
        return len(self.entries)

    def pick(self, rng: random.Random, target_size: int) -> PoolOccurrence | None:
        if not self.entries:
            return None
        tolerance = size_tolerance(target_size)
        start = bisect_left(self.sizes, target_size - tolerance)
        end = bisect_right(self.sizes, target_size + tolerance)
        if start < end:
            return self.entries[rng.randrange(start, end)]
        position = bisect_left(self.sizes, target_size)
        differences: list[int] = []
        if position > 0:
            differences.append(abs(self.sizes[position - 1] - target_size))
        if position < len(self.sizes):
            differences.append(abs(self.sizes[position] - target_size))
        nearest = min(differences)
        start = bisect_left(self.sizes, target_size - nearest)
        end = bisect_right(self.sizes, target_size + nearest)
        return self.entries[rng.randrange(start, end)]


def pick_size_matched(
    rng: random.Random,
    query_size: int,
    pool: Sequence[PoolOccurrence],
    excluded_repo_id: int,
) -> PoolOccurrence | None:
    eligible = [item for item in pool if item.repo_id != excluded_repo_id]
    if not eligible:
        return None
    tolerance = size_tolerance(query_size)
    band = [item for item in eligible if abs(item.size - query_size) <= tolerance]
    if not band:
        nearest = min(abs(item.size - query_size) for item in eligible)
        band = [item for item in eligible if abs(item.size - query_size) == nearest]
    return rng.choice(band)


def percentile(values: Sequence[float], q: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[low]
    weight = position - low
    return ordered[low] + (ordered[high] - ordered[low]) * weight


def bootstrap_share(
    rows: Sequence[tuple[int, bool]],
    *,
    n_boot: int,
    seed: int,
) -> BootstrapCI:
    """Cluster bootstrap by repo_id for the share of True flags."""
    by_repo: dict[int, list[int]] = {}
    for repo_id, flag in rows:
        counts = by_repo.setdefault(int(repo_id), [0, 0])
        counts[0] += 1
        if flag:
            counts[1] += 1
    total = sum(counts[0] for counts in by_repo.values())
    hits = sum(counts[1] for counts in by_repo.values())
    if total == 0:
        return BootstrapCI(0, 0, float("nan"), float("nan"), float("nan"))
    repo_ids = sorted(by_repo)
    rng = random.Random(seed)
    estimates: list[float] = []
    for _ in range(n_boot):
        n_sum = 0
        hit_sum = 0
        for _ in range(len(repo_ids)):
            counts = by_repo[rng.choice(repo_ids)]
            n_sum += counts[0]
            hit_sum += counts[1]
        estimates.append(hit_sum / n_sum)
    return BootstrapCI(
        n=total,
        repos=len(repo_ids),
        estimate=hits / total,
        low=percentile(estimates, 0.025),
        high=percentile(estimates, 0.975),
    )
