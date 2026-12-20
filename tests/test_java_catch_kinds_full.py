from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


JF = _load("java_catch_kinds_full", SCRIPTS / "java_catch_kinds_full.py")


def test_candidate_sampling_uses_seed_20261228_and_caps():
    pools = {
        kind: [
            {"stratum": kind, "key": f"{kind}-{i}"}
            for i in range(30)
        ]
        for kind in JF.NEW_KINDS
    }
    pools["control"] = [
        {"stratum": "control", "key": f"control-{i}"} for i in range(15)
    ]
    selected = JF._sample_candidates(pools)
    triggers = [item for item in selected if item["stratum"] != "control"]
    controls = [item for item in selected if item["stratum"] == "control"]
    assert len(triggers) == 40 and len(controls) == 10
    assert JF.SEED == 20261228
    for kind in JF.NEW_KINDS:
        expected = sorted(
            pools[kind],
            key=lambda item: (
                hashlib.sha256(
                    f"20261228:{kind}:{item['key']}".encode()
                ).hexdigest(),
                item["key"],
            ),
        )[:20]
        got = [item for item in triggers if item["stratum"] == kind]
        assert [item["key"] for item in got] == [x["key"] for x in expected]
        old = sorted(
            pools[kind],
            key=lambda item: (
                hashlib.sha256(
                    f"20261227:{kind}:{item['key']}".encode()
                ).hexdigest(),
                item["key"],
            ),
        )[:20]
        assert [item["key"] for item in got] != [x["key"] for x in old]
    expected_controls = sorted(
        pools["control"],
        key=lambda item: (
            hashlib.sha256(
                f"20261228:control:{item['key']}".encode()
            ).hexdigest(),
            item["key"],
        ),
    )[:10]
    assert [item["key"] for item in controls] == [
        item["key"] for item in expected_controls
    ]


def test_without_edited_subtracts_both_kinds_and_rejects_negative():
    rows = [{
        "repo_id": "1", "sha": "a",
        "new_gross_caught_not_rethrown": 5.0,
        "edited_in_place_caught_not_rethrown": 2.0,
        "new_gross_broad_catch": 3.0,
        "edited_in_place_broad_catch": 1.0,
    }]
    adjusted = JF._without_edited(rows)
    assert adjusted[0]["new_gross_caught_not_rethrown"] == 3.0
    assert adjusted[0]["new_gross_broad_catch"] == 2.0
    assert rows[0]["new_gross_caught_not_rethrown"] == 5.0
    bad = [dict(rows[0], edited_in_place_broad_catch=4.0)]
    with pytest.raises(JF.FullError):
        JF._without_edited(bad)


def test_old_026_comparison_is_slimmed_to_old_kinds(tmp_path):
    payload = {
        "subsets": {"combined": {
            "sample": {"rows": 1},
            "q1": 0.0, "q3": 0.2, "gap": 0.2,
            "models": {
                sensitivity: {
                    "common": {"available": True, "rr": 1.1, "ci": {"lo": 1.0, "hi": 1.2},
                               "bootstrap": {"replicates": 1000, "failures": 0,
                                             "ci": {"rr": {"lo": 1.0, "hi": 1.2}}}},
                    "kinds": {
                        "swallowed_error": {"available": True, "rr": 1.5},
                        "deep_if": {"available": True, "rr": 2.0},
                        "dep_cycle": {"sparse_outcome": True},
                    },
                    "mundlak_common": {"available": True, "rr_within": 1.1},
                    "placebo": {"common_rr": {"median": 1.0},
                                "kind_swallowed_error_rr": {"median": 1.0},
                                "kind_deep_if_rr": {"median": 1.0},
                                "permuted_columns": ["density_swallowed_error"]},
                }
                for sensitivity in ("primary", "without_edited")
            },
        }}
    }
    path = tmp_path / "old.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    block = JF._old_026_comparison(path)
    assert set(block["models"]["primary"]["kinds"]) == set(JF.OLD_KINDS)
    assert block["models"]["primary"]["common"]["rr"] == 1.1
    assert "ci" not in block["models"]["primary"]["common"]["bootstrap"]
    assert block["models"]["primary"]["placebo"] == {
        "common_rr": {"median": 1.0},
        "kind_swallowed_error_rr": {"median": 1.0},
        "kind_deep_if_rr": {"median": 1.0},
    }
