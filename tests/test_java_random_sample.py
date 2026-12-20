from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import java_random_sample as sample  # noqa: E402


def test_largest_remainder_allocation_respects_caps_and_group():
    remaining = {
        "mark=1|cohort=ai_native|size=small|activity=recent": 5,
        "mark=1|cohort=ai_native|size=medium|activity=recent": 3,
        "mark=0|cohort=vibe_small|size=small|activity=earlier": 2,
        "mark=0|cohort=mature_human|size=large|activity=earlier": 4,
    }
    group_of = {
        "mark=1|cohort=ai_native|size=small|activity=recent": "target",
        "mark=1|cohort=ai_native|size=medium|activity=recent": "target",
        "mark=0|cohort=vibe_small|size=small|activity=earlier": "target",
        "mark=0|cohort=mature_human|size=large|activity=earlier": "general",
    }
    quotas = sample._allocate(remaining, group_of, "target", 7)
    assert quotas == {
        "mark=0|cohort=vibe_small|size=small|activity=earlier": 1,
        "mark=1|cohort=ai_native|size=medium|activity=recent": 2,
        "mark=1|cohort=ai_native|size=small|activity=recent": 4,
    }
    assert sample._allocate(remaining, group_of, "general", 10) == {
        "mark=0|cohort=mature_human|size=large|activity=earlier": 4,
    }
    assert sample._allocate(remaining, group_of, "general", 0) == {}


def test_plan_module_constants_are_pre_registered():
    assert sample.SEED == 20261225
    assert sample.TARGET_ACCEPTED == 130
    assert sample.MAX_ATTEMPTS == 800
    assert sample.BATCHES == 8
    assert sample.BATCH_SIZE == 100
    assert sample.TARGET_SLOTS == 90
    assert sample.GENERAL_SLOTS == 10


def _synthetic_frame():
    import hashlib

    specs = [
        (101, "ai_native", "small", "recent"),
        (102, "ai_native", "small", "recent"),
        (103, "ai_native", "small", "earlier"),
        (104, "ai_native", "medium", "recent"),
        (105, "ai_native", "medium", "earlier"),
        (106, "ai_native", "large", "recent"),
        (107, "vibe_small", "small", "recent"),
        (108, "vibe_small", "small", "recent"),
        (109, "vibe_small", "small", "earlier"),
        (110, "vibe_small", "medium", "recent"),
        (111, "vibe_small", "medium", "earlier"),
        (112, "vibe_small", "large", "recent"),
        (201, "young_other", "large", "recent"),
        (202, "young_other", "large", "earlier"),
        (203, "young_other", "medium", "recent"),
        (204, "young_other", "small", "recent"),
    ]
    rows = []
    for repo_id, cohort, size_bin, activity in specs:
        target = cohort in sample.TARGET_COHORTS
        marker = 1 if cohort in ("ai_native", "ai_later") else 0
        stratum = f"mark={marker}|cohort={cohort}|size={size_bin}|activity={activity}"
        rows.append({
            "repo_id": str(repo_id),
            "full_name": f"owner/repo{repo_id}",
            "cohort": cohort,
            "agent_mark": str(marker),
            "size_bin": size_bin,
            "activity": activity,
            "group": "target" if target else "general",
            "stratum": stratum,
            "hash_rank": hashlib.sha256(
                f"{sample.SEED}:{repo_id}".encode("utf-8")
            ).hexdigest(),
            "size_kb": "100",
            "stars": "0",
            "created_at": "2025-01-01T00:00:00Z",
            "pushed_at": "2026-12-01T00:00:00Z",
            "inclusion_strategy": "java_r025_cli_2025Q1",
            "inclusion_reason": "java_r025_cli_2025Q1:hit",
        })
    return rows


def test_plan_continuation_matches_second_batch_of_full_plan():
    frame = _synthetic_frame()
    kwargs = dict(
        seed=sample.SEED, batch_size=4, target_slots=3, general_slots=1,
    )
    full_rows, full_batches, _remaining = sample._allocate_plan_rows(
        frame, set(), batches=2, start_rank=0, start_batch=0, **kwargs,
    )
    first_rows, first_batches, _ = sample._allocate_plan_rows(
        frame, set(), batches=1, start_rank=0, start_batch=0, **kwargs,
    )
    assert len(full_rows) == 8 == len(first_rows) + 4
    existing_ids, info = sample._validate_existing_plan(frame, first_rows)
    assert info is not None
    assert info["size"] == 4 and info["rank_max"] == 4 and info["batch_max"] == 1
    second_rows, second_batches, _ = sample._allocate_plan_rows(
        frame, existing_ids, batches=1,
        start_rank=info["rank_max"], start_batch=info["batch_max"], **kwargs,
    )
    assert second_batches == [full_batches[1]] or (
        second_batches[0]["size"] == full_batches[1]["size"]
        and second_batches[0]["group_counts"] == full_batches[1]["group_counts"]
    )
    assert second_batches[0]["size"] == 4
    assert [row["repo_id"] for row in second_rows] == [
        row["repo_id"] for row in full_rows[4:]
    ]
    assert {row["rank"] for row in second_rows} == {5, 6, 7, 8}
    assert {row["batch"] for row in second_rows} == {2}
    assert not (set(existing_ids) & {str(row["repo_id"]) for row in second_rows})


def test_validate_existing_plan_rejects_foreign_or_duplicate_ids():
    frame = _synthetic_frame()
    rows, _, _ = sample._allocate_plan_rows(
        frame, set(), batches=1, seed=sample.SEED,
        batch_size=4, target_slots=3, general_slots=1,
        start_rank=0, start_batch=0,
    )
    duplicate = [rows[0], dict(rows[1], repo_id=rows[0]["repo_id"])]
    try:
        sample._validate_existing_plan(frame, duplicate)
    except ValueError as exc:
        assert "duplicate" in str(exc)
    else:
        raise AssertionError("duplicate repo_id accepted")
    foreign = [dict(rows[0], repo_id=999999)]
    try:
        sample._validate_existing_plan(frame, foreign)
    except ValueError as exc:
        assert "not in frame" in str(exc)
    else:
        raise AssertionError("foreign repo_id accepted")
