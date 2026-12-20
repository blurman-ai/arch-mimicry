from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
SRC = ROOT / "src"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from archmimicry.parsing import parse_file  # noqa: E402


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


JH = _load("java_caught_hidden", SCRIPTS / "java_caught_hidden.py")

JAVA_HIDDEN = '''class Hidden {
    Object notFound(String id) {
        try { return repo.load(id); }
        catch (ResourceNotFoundException e) {
            return ResponseEntity.status(404).body("missing");
        }
    }
    Object serverError() {
        try { return repo.load(1); }
        catch (Exception e) {
            logger.error("failed", e);
            return ResponseEntity.status(500).build();
        }
    }
    void empty() {
        try { a(); } catch (Exception e) {}
    }
    boolean logReturnTrue() {
        try { a(); } catch (Exception e) { log.warn("x", e); return true; }
    }
    void logOnly() {
        try { a(); } catch (Exception e) { logger.error("failed", e); }
    }
    Object fallback() {
        try { a(); } catch (Exception e) { return fallback; }
    }
    void rethrow() {
        try { a(); } catch (Exception e) { throw e; }
    }
    void interrupt() {
        try { a(); } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }
    void jaxrs() {
        try { a(); } catch (Exception e) { return Response.status(404).build(); }
    }
}
'''


def test_http_handlers_are_not_caught_hidden():
    parsed = parse_file("src/main/java/com/example/a/Hidden.java", JAVA_HIDDEN)
    assert not parsed.syntactic_error
    hidden_lines = [occ.line for occ in parsed.caught_hidden]
    assert hidden_lines == [16, 19, 22, 25]
    assert all(occ.detail == "hidden" for occ in parsed.caught_hidden)
    # Empty catch stays swallowed_error and also enters caught_hidden.
    assert [occ.line for occ in parsed.swallowed] == [16]
    # #027 field still counts HTTP handlers without throw.
    assert [occ.line for occ in parsed.caught_not_rethrown] == [
        4, 10, 16, 19, 22, 25, 31, 36,
    ]
    js = parse_file("app.js", "try { run(); } catch (e) {}\n")
    # DECISION 2026-12-20 (#031): empty JS catch is TS/JS caught_hidden.
    assert [occ.detail for occ in js.caught_hidden] == ["empty_catch"]


def test_cards_load_k6_and_keep_old_cards():
    cards = JH.load_cards()
    assert set(cards.cards) == {"caught_hidden"}
    assert "K6. Caught hidden" in cards.cards["caught_hidden"]
    assert "```java" in cards.cards["caught_hidden"]
    old = (ROOT / "docs" / "research" / "jev_kind_cards_java_027.md").read_text(
        encoding="utf-8")
    assert "## K4. Caught but not rethrown" in old
    wave1 = (ROOT / "docs" / "research" / "jev_kind_cards.md").read_text(
        encoding="utf-8")
    assert "## K1. Swallowed error" in wave1


def test_candidate_sampling_uses_seed_20261229_and_caps():
    pools = {
        "caught_hidden": [
            {"stratum": "caught_hidden", "key": f"caught_hidden-{i}"}
            for i in range(30)
        ],
        "control": [
            {"stratum": "control", "key": f"control-{i}"} for i in range(15)
        ],
    }
    selected = JH._sample_candidates(pools)
    triggers = [item for item in selected if item["stratum"] != "control"]
    controls = [item for item in selected if item["stratum"] == "control"]
    assert len(triggers) == 20 and len(controls) == 10
    assert JH.SEED == 20261229
    expected = sorted(
        pools["caught_hidden"],
        key=lambda item: (
            hashlib.sha256(
                f"20261229:caught_hidden:{item['key']}".encode()
            ).hexdigest(),
            item["key"],
        ),
    )[:20]
    assert [item["key"] for item in triggers] == [x["key"] for x in expected]


def test_without_edited_subtracts_and_rejects_negative():
    rows = [{
        "repo_id": "1", "sha": "a",
        "new_gross_caught_hidden": 5.0,
        "edited_in_place_caught_hidden": 2.0,
    }]
    adjusted = JH._without_edited(rows)
    assert adjusted[0]["new_gross_caught_hidden"] == 3.0
    assert rows[0]["new_gross_caught_hidden"] == 5.0
    bad = [dict(rows[0], edited_in_place_caught_hidden=6.0)]
    try:
        JH._without_edited(bad)
    except JH.HiddenError:
        return
    raise AssertionError("expected HiddenError")


def test_missing_jev_probability_is_refusal():
    try:
        JH._probability({"clean": 1.0}, "dirty")
    except JH.HiddenError:
        return
    raise AssertionError("expected HiddenError")
