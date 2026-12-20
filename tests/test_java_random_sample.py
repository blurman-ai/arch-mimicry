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
