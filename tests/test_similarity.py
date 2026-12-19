from __future__ import annotations

import random

import pytest

from archmimicry.parsing import parse_file
from archmimicry.similarity import (
    PoolIndex,
    PoolOccurrence,
    bootstrap_share,
    distance_below,
    normalized_distance,
    pick_size_matched,
    size_tolerance,
    tokenize_shape,
)


def test_occurrence_keeps_normalized_shape():
    first = parse_file(
        "a.py",
        "def f(x):\n    try:\n        return int(x)\n    except Exception:\n        pass\n",
    )
    second = parse_file(
        "b.py",
        "def g(y):\n    try:\n        return other(y)\n    except ValueError:\n        pass\n",
    )
    assert first.swallowed[0].shape
    assert first.swallowed[0].shape == second.swallowed[0].shape
    assert first.swallowed[0].fingerprint == second.swallowed[0].fingerprint
    assert "ExceptHandler" in first.swallowed[0].shape

    ts_first = parse_file(
        "a.ts",
        "function f(x) { try { return g(x); } catch (e) { } }\n",
    )
    ts_second = parse_file(
        "b.ts",
        "function h(y) { try { return k(y); } catch (err) { } }\n",
    )
    assert ts_first.swallowed[0].shape == ts_second.swallowed[0].shape
    assert ts_first.swallowed[0].fingerprint == ts_second.swallowed[0].fingerprint
    assert tokenize_shape(ts_first.swallowed[0].shape)


def test_shape_tokens_and_normalized_distance():
    a = tokenize_shape("(try_statement try (statement_block { }))")
    b = tokenize_shape("(try_statement try (statement_block { ; }))")
    assert normalized_distance(a, a) == 0.0
    assert 0.0 < normalized_distance(a, b) < 1.0
    assert normalized_distance(("alpha", "beta"), ("gamma", "delta")) == 1.0
    assert normalized_distance(a, b) == normalized_distance(b, a)


def test_distance_below_matches_exact_or_returns_limit():
    a = tokenize_shape("(Try body=[(Expr)])")
    b = tokenize_shape("(Try body=[(Return)])")
    exact = normalized_distance(a, b)
    assert distance_below(a, b, 1.0) == exact
    assert distance_below(a, b, exact) == exact
    assert distance_below(a, b, exact / 2) == exact / 2
    with pytest.raises(ValueError):
        tokenize_shape("")
    with pytest.raises(ValueError):
        normalized_distance((), a)


def _pool(repo_id: int, size: int, fingerprint: str) -> PoolOccurrence:
    return PoolOccurrence(
        repo_id=repo_id, kind="deep_if", language="python", path=f"r{repo_id}.py",
        line=1, block_line=1, block_end_line=2, fingerprint=fingerprint, size=size,
    )


def test_pick_size_matched_excludes_repo_and_matches_size():
    pool = [
        _pool(1, 10, "own"),
        _pool(2, 20, "too_big"),
        _pool(3, 11, "near"),
        _pool(4, 9, "near2"),
        _pool(5, 35, "far"),
    ]
    chosen = pick_size_matched(random.Random(7), 10, pool, excluded_repo_id=1)
    assert chosen is not None
    assert chosen.repo_id != 1
    assert chosen.fingerprint in {"near", "near2"}
    assert size_tolerance(10) == 2
    assert size_tolerance(100) == 20

    fallback = pick_size_matched(
        random.Random(1), 10, [_pool(2, 20, "big"), _pool(3, 14, "small")], 1,
    )
    assert fallback is not None and fallback.fingerprint == "small"
    assert pick_size_matched(random.Random(1), 10, [_pool(1, 10, "own")], 1) is None

    index = PoolIndex(pool[1:])
    rng = random.Random(7)
    picks = [index.pick(rng, 10) for _ in range(40)]
    assert all(item is not None and item.fingerprint in {"near", "near2"} for item in picks)
    assert {item.fingerprint for item in picks} == {"near", "near2"}
    nearest = PoolIndex([_pool(2, 20, "big"), _pool(3, 14, "small")])
    assert nearest.pick(random.Random(3), 10).fingerprint == "small"
    assert PoolIndex([]).pick(random.Random(1), 10) is None


def test_bootstrap_share_resamples_repositories_and_is_seeded():
    rows = [(10, True), (10, True), (20, False), (20, False)]
    first = bootstrap_share(rows, n_boot=200, seed=5)
    second = bootstrap_share(rows, n_boot=200, seed=5)
    assert first == second
    assert first.n == 4 and first.repos == 2
    assert first.estimate == 0.5
    assert 0.0 <= first.low <= 0.5 <= first.high <= 1.0

    single = bootstrap_share([(10, True), (10, True)], n_boot=50, seed=1)
    assert single.estimate == 1.0
    assert single.low == 1.0 and single.high == 1.0
    empty = bootstrap_share([], n_boot=10, seed=1)
    assert empty.n == 0 and empty.repos == 0
