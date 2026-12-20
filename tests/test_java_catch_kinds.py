from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


JK = _load("java_catch_kinds", ROOT / "scripts" / "java_catch_kinds.py")


def test_java_cards_load_separately_and_keep_wave1_cards():
    cards = JK.load_java_cards()
    assert set(cards.cards) == set(JK.NEW_KINDS)
    assert "K4. Caught but not rethrown" in cards.cards["caught_not_rethrown"]
    assert "K5. Broad catch" in cards.cards["broad_catch"]
    assert "```java" in cards.cards["caught_not_rethrown"]
    assert "```java" in cards.cards["broad_catch"]
    old = (ROOT / "docs" / "research" / "jev_kind_cards.md").read_text(encoding="utf-8")
    assert "## K1. Swallowed error" in old
    assert "## K2. Deeply nested if" in old
    assert "## K3. New import cycle" in old


def test_candidate_sampling_uses_seed_order_and_caps():
    pools = {
        kind: [
            {"stratum": kind, "key": f"{kind}-{i}"}
            for i in range(30)
        ]
        for kind in JK.NEW_KINDS
    }
    pools["control"] = [
        {"stratum": "control", "key": f"control-{i}"} for i in range(15)
    ]
    selected = JK._sample_candidates(pools)
    triggers = [item for item in selected if item["stratum"] != "control"]
    controls = [item for item in selected if item["stratum"] == "control"]
    assert len(triggers) == 40 and len(controls) == 10
    for kind in JK.NEW_KINDS:
        expected = sorted(
            [item for item in pools[kind]],
            key=lambda item: (
                hashlib.sha256(f"{JK.SEED}:{kind}:{item['key']}".encode()).hexdigest(),
                item["key"],
            ),
        )[:20]
        got = [item for item in triggers if item["stratum"] == kind]
        assert [item["key"] for item in got] == [item["key"] for item in expected]
    expected_controls = sorted(
        pools["control"],
        key=lambda item: (
            hashlib.sha256(f"{JK.SEED}:control:{item['key']}".encode()).hexdigest(),
            item["key"],
        ),
    )[:10]
    assert [item["key"] for item in controls] == [item["key"] for item in expected_controls]


def test_jev_summary_agreement_and_controls():
    rows = []
    for i in range(12):
        rows.append({
            "stratum": "caught_not_rethrown", "kind": "caught_not_rethrown",
            "model_label": "dirty" if i < 9 else ("clean" if i < 11 else "unclear"),
        })
    for i in range(10):
        rows.append({
            "stratum": "control", "kind": "caught_not_rethrown",
            "model_label": "clean" if i < 9 else "unclear",
        })
    for i in range(4):
        rows.append({
            "stratum": "broad_catch", "kind": "broad_catch",
            "model_label": "dirty" if i < 3 else "clean",
        })
    summary = JK.summarize_jev(rows)
    caught = summary["by_kind"]["caught_not_rethrown"]
    assert (caught["dirty"], caught["clean"], caught["unclear"],
            caught["decisive"]) == (9, 2, 1, 11)
    assert abs(caught["agreement"] - 9 / 11) < 1e-12
    assert caught["meets_accuracy_rule"] is True
    broad = summary["by_kind"]["broad_catch"]
    assert broad["decisive"] == 4 and broad["agreement"] == 0.75
    assert broad["meets_accuracy_rule"] is False
    control = summary["controls"]["caught_not_rethrown"]
    assert (control["dirty"], control["clean"], control["unclear"]) == (0, 9, 1)
    assert control["dirty_share"] == 0.0
