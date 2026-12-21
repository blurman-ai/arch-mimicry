"""#032 frozen control cases for the complex_condition kind.

This test IS the freeze contract: the detector must classify every case here
exactly as marked, in all three languages.  Cases mirror the freeze card
(docs/research/jev_kind_card_complex_condition_w2_032.md).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from archmimicry.debt_kinds_w2 import KIND, complex_of  # noqa: E402
from archmimicry.parsing import parse_file  # noqa: E402


def occurrences(path: str, text: str):
    return complex_of(parse_file(path, text))


def wrap_py(cond: str, keyword: str = "if") -> str:
    return f"{keyword} {cond}:\n    pass\n"


def wrap_c_like(cond: str, language: str) -> str:
    if language == "java":
        return f"class A {{ void f() {{ if ({cond}) {{ x(); }} }} }}\n"
    return f"function f() {{ if ({cond}) {{ x(); }} }}\n"


PYTHON_CASES = [
    # (condition, dirty?, why)
    ("x > low and x < high and x != 0", False, "range over one variable"),
    ("status == 'a' or status == 'b' or status == 'c' or status == 'd'", False,
     "multi-check over one variable"),
    ("user.admin and user.active or override and not banned", True,
     "interaction of independent flags"),
    ("a and b and c or d", True, "four independent operands"),
    ("kind == Token.OPERAND or kind == Token.FUNC and subtype == OPEN or kind == Token.CLOSE",
     True, "mixed kind/subtype precedence trap"),
    ("x", False, "trivial condition"),
    ("x > 0 and y > 0", False, "only two boolean operands"),
    ("low < x < high", False, "chained comparison, no boolops"),
]

TS_CASES = [
    ("x > low && x < high && x !== 0", False, "range over one variable"),
    ("status === 'a' || status === 'b' || status === 'c' || status === 'd'", False,
     "multi-check over one variable"),
    ("user.admin && user.active || override && !banned", True,
     "interaction of independent flags"),
    ("kind === Token.OPERAND || kind === Token.FUNC && subtype === OPEN || kind === Token.CLOSE",
     True, "mixed kind/subtype precedence trap"),
    ("x", False, "trivial condition"),
    ("x > 0 && y > 0", False, "only two boolean operands"),
]

JAVA_CASES = [
    ("x > low && x < high && x != 0", False, "range over one variable"),
    ("status == Status.A || status == Status.B || status == Status.C || status == Status.D",
     False, "equals dispatch over one variable"),
    ("user.admin && user.active || override && !banned", True,
     "interaction of independent flags"),
    ("x", False, "trivial condition"),
    ("x > 0 && y > 0", False, "only two boolean operands"),
]


def test_python_control_cases():
    for cond, dirty, why in PYTHON_CASES:
        occs = occurrences("m.py", wrap_py(cond))
        assert bool(occs) == dirty, f"python {why}: {cond} -> {len(occs)}"


def test_python_while_counts():
    occs = occurrences("m.py", wrap_py("a and b and c or d", keyword="while"))
    assert len(occs) == 1, "while conditions are branch conditions"


def test_ts_control_cases():
    for cond, dirty, why in TS_CASES:
        occs = occurrences("m.ts", wrap_c_like(cond, "ts"))
        assert bool(occs) == dirty, f"ts {why}: {cond} -> {len(occs)}"


def test_js_control_cases():
    cond = "user.admin && user.active || override && !banned"
    occs = occurrences("m.js", wrap_c_like(cond, "js"))
    assert len(occs) == 1, "js shares the ts semantics"


def test_java_control_cases():
    for cond, dirty, why in JAVA_CASES:
        occs = occurrences("M.java", wrap_c_like(cond, "java"))
        assert bool(occs) == dirty, f"java {why}: {cond} -> {len(occs)}"


def test_fingerprint_stable_and_structural():
    text1 = wrap_py("user.admin and user.active or override and not banned")
    text2 = wrap_py("user.admin and user.active or override and not banned")
    occ1 = occurrences("a.py", text1)[0]
    occ2 = occurrences("b.py", text2)[0]
    assert occ1.fingerprint == occ2.fingerprint
    other = occurrences("c.py", wrap_py("a or b or c or d"))[0]
    assert occ1.fingerprint != other.fingerprint


def test_kind_name_frozen():
    assert KIND == "complex_condition"
