from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import within_repo_report as rep  # noqa: E402


def _ci(lo: float = 1.2, hi: float = 2.0) -> dict:
    return {"lo": lo, "hi": hi, "n": 10}


def _boot() -> dict:
    return {"replicates": 10, "failures": 0, "ci": {}}


def _common(rr: float = 1.5, verdict: str = "growth") -> dict:
    return {
        "available": True, "n_obs": 10, "n_repos": 3, "events": 12,
        "q1": 0.0, "q3": 1.2, "gap": 1.2, "beta": 0.3, "rr": rr,
        "ci": _ci(), "verdict": verdict, "bootstrap": _boot(),
    }


def _kind(kind: str, rr: float = 1.4) -> dict:
    return {
        "sparse_outcome": False, "available": True,
        "sparse": {"total_events": 5, "event_repos": 3,
                   "cells": {k: {"sparse": False} for k in rep.KINDS}},
        "n_obs": 10, "n_repos": 3, "events": 5,
        "beta": {k: 0.1 for k in rep.KINDS}, "delta": 0.3, "rr": rr,
        "ci": _ci(), "verdict": "growth", "bootstrap": _boot(),
        "bootstrap_p_direction": 0.01, "p_holm": 0.03,
    }


def _placebo(rr: float = 1.5) -> dict:
    out = {}
    for key in ["common_rr"] + [f"kind_{k}_rr" for k in rep.KINDS]:
        out[key] = {
            "observed": rr, "median": 1.0, "lo": 0.9, "hi": 1.1,
            "failures": 0, "valid": 10, "passed": True, "reason": "passed",
        }
    return out


def _block(rr: float = 1.5, verdict: str = "growth",
           between_verdict: str = "growth") -> dict:
    common = _common(rr, verdict)
    kinds = {k: _kind(k, rr) for k in rep.KINDS}
    mundlak_common = {
        "available": True, "beta_within": 0.3, "rr_within": rr,
        "ci_within": _ci(), "verdict_within": verdict,
        "beta_between": 0.4, "rr_between": 2.0,
        "ci_between": _ci(1.5, 2.5), "verdict_between": between_verdict,
    }
    mundlak_kinds = {}
    for kind in rep.KINDS:
        mundlak_kinds[kind] = {
            "sparse_outcome": False, "available": True,
            "sparse": {"cells": {k: {"sparse": False} for k in rep.KINDS}},
            "beta_within": {k: 0.1 for k in rep.KINDS},
            "beta_between": {k: 0.2 for k in rep.KINDS},
            "delta_within": 0.3, "rr_within": rr,
            "ci_within": _ci(), "verdict_within": verdict,
            "delta_between": 0.4, "rr_between": 2.0,
            "ci_between": _ci(1.5, 2.5), "verdict_between": between_verdict,
        }
    return {
        "common": common, "kinds": kinds, "placebo": _placebo(rr),
        "mundlak": {"common": mundlak_common, "kinds": mundlak_kinds},
    }


def _summary(slice_name: str = "main", *, fixed_gap: bool = False,
             rr: float = 1.5, verdict: str = "growth") -> dict:
    return {
        "date": "2026-12-20", "slice": slice_name,
        "inputs": {
            "canonical": "/tmp/canonical.csv",
            "canonical_sha256": "a" * 64,
            "canonical_sha256_after": "a" * 64,
            "edited_counts": "/tmp/counts.csv",
            "edited_counts_sha256": "b" * 64,
            "rows_total": 12, "model_rows": 10, "model_repos": 3,
            "touched_loc_zero": 2,
        },
        "edited_in_place": {"model_rows": {
            "swallowed_error": {"new_occurrences": 5, "edited_in_place": 1,
                                "share": 0.2, "repos": 1},
            "deep_if": {"new_occurrences": 7, "edited_in_place": 2,
                        "share": 2 / 7, "repos": 2},
        }},
        "settings": {
            "boot": 10, "placebo_replicates": 10, "seed": 20261219,
            "placebo_seed": 20261220, "workers": 1, "gap": 1.2,
            "gap_q1": 0.0, "gap_q3": 1.2, "fixed_gap_from_main": fixed_gap,
            "own_q1": 0.0, "own_q3": 1.2, "own_gap": 1.2,
        },
        "models": {
            "primary": _block(rr, verdict),
            "without_edited": _block(rr * 0.9, verdict),
            "languages": {},
        },
    }


def test_render_report_main_and_combined_holdout():
    main = _summary("main", rr=1.5, verdict="growth")
    main["models"]["languages"] = {"python": {
        "settings": {"q1": 0.0, "q3": 1.2, "gap": 1.2, "rows": 10, "repos": 3},
        "primary": _block(1.5, "growth"),
        "without_edited": _block(1.4, "growth"),
    }}
    main_only = rep.render_report(main, None)
    assert "Отложенная выборка в этом коммите не запускалась" in main_only
    assert "Языковые срезы" in main_only
    holdout = _summary("holdout", fixed_gap=True, rr=1.3, verdict="growth")
    holdout["models"]["languages"] = {}
    combined = rep.render_report(main, holdout)
    assert "Отложенная выборка #013" in combined
    assert "Общая часть — внутри (FE)" in combined
    assert "на отложенной выборке внутри" in combined
    assert "Плацебо на отложенной выборке" in combined
    assert "зафиксированный по основной выборке размах" in combined
