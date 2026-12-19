from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import cpparch_semantic as cs  # noqa: E402


def test_family_mapping_and_origin_dimensions():
    assert cs.family_of("duplicated_logic") == "duplication"
    assert cs.family_of("swallowed_errors") == "swallowed_errors"
    assert cs.family_of("layer_leak") == "boundary_leak"
    assert cs.family_of("state_in_flags") == "flags_state"
    assert cs.family_of("long_function") == "complexity"
    assert cs.family_of("TODO_HACK") == "hack_todo"
    assert cs.family_of("magic_number") == "magic"
    assert cs.family_of("dead_code") == "dead_debug"
    assert cs.family_of("unsafe_lifetime") == "unsafe"
    assert cs.family_of("unclassified_thing") == "other"
    assert cs.FAMILY_NAMES[-1] == "other"
    assert "duplication" in cs.FAMILY_NAMES
    assert "duplication" not in cs.NON_DUP


def _write_tsv(path: Path, rows: list[dict[str, str]], delimiter: str = "\t") -> None:
    import csv
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]), delimiter=delimiter)
        writer.writeheader()
        writer.writerows(rows)


def _synthetic_cpparch(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    cols = ["cell", "base", "period", "slug", "owner", "name", "sha", "k",
            "added", "klass", "base_rate"]
    _write_tsv(data / "agent200_sample.tsv", [
        {"cell": "clean_post", "base": "clean", "period": "post_agent",
         "slug": "repo__one", "owner": "repo", "name": "one",
         "sha": "1" * 40, "k": "0", "added": "100", "klass": "1", "base_rate": "nan"},
        {"cell": "pre", "base": "clean", "period": "pre_human",
         "slug": "repo__one", "owner": "repo", "name": "one",
         "sha": "0" * 40, "k": "-1", "added": "100", "klass": "0", "base_rate": "nan"},
    ])
    _write_tsv(data / "agent_ext_sample.tsv", [
        {"cell": "ext_agent", "base": "ext", "period": "post_agent",
         "slug": "repo__two", "owner": "repo", "name": "two",
         "sha": "2" * 40, "k": "1", "added": "100", "klass": "1", "base_rate": "nan"},
        {"cell": "ext_agent", "base": "ext", "period": "post_agent",
         "slug": "repo__tiny", "owner": "repo", "name": "tiny",
         "sha": "4" * 40, "k": "1", "added": "5", "klass": "1", "base_rate": "nan"},
    ])
    _write_tsv(data / "sample_ext2.tsv", [
        {"cell": "ext2_agent", "base": "ext2", "period": "post_agent",
         "slug": "repo__three", "owner": "repo", "name": "three",
         "sha": "3" * 40, "k": "1", "added": "200", "klass": "1", "base_rate": "nan"},
    ])
    key1 = "repo__one__111111111111"
    key2 = "repo__two__222222222222"
    key4 = "repo__tiny__444444444444"
    for sub in ("labels/sonnet", "base_labels", "labels/deepseek_flash_v2",
                "base_labels_deepseek_flash_v2"):
        (data / sub).mkdir(parents=True, exist_ok=True)
    review_one = {
        "vendored": False, "places": [
            {"category": "swallowed_errors", "severity": 2, "origin": "novel"},
            {"category": "duplicated_logic", "severity": 1, "origin": "copied"},
            {"category": "dead_code", "severity": 1, "origin": "weird_origin"},
        ], "base_quality": "dirty",
    }
    review_two = {
        "vendored": False, "places": [
            {"category": "dead_code", "severity": 1, "origin": "novel"},
        ], "base_quality": "clean",
    }
    base_high = {
        "debt_score": 8, "kloc_judged": 1.0,
        "constructions": [{"category": "swallowed_errors", "severity": 1}],
    }
    base_low = {
        "debt_score": 2, "kloc_judged": 1.0,
        "constructions": [{"category": "dead_code", "severity": 1}],
    }
    for name, review in ((key1, review_one), (key2, review_two), (key4, review_two)):
        (data / "labels/sonnet" / f"{name}.json").write_text(json.dumps(review), encoding="utf-8")
        (data / "base_labels" / f"{name}.json").write_text(
            json.dumps(base_high if name == key1 else base_low), encoding="utf-8")
    # DeepSeek overlaps only commit one: repeated rating of the same commit, not an extra observation.
    (data / "labels/deepseek_flash_v2" / f"{key1}.json").write_text(
        json.dumps(review_one), encoding="utf-8")
    (data / "base_labels_deepseek_flash_v2" / f"{key1}.json").write_text(
        json.dumps(base_high), encoding="utf-8")
    # A vendored label must be dropped.
    (data / "labels/sonnet" / f"{key4}.json").write_text(
        json.dumps({"vendored": True, "places": []}), encoding="utf-8")
    return data


def test_cpparch_import_counts_dedupes_judges_and_keeps_full_families(tmp_path: Path):
    data = _synthetic_cpparch(tmp_path)
    result = cs.analyze_cpparch(data, replicates=20, seed=7)
    cov = result["coverage"]
    assert cov["sample_post_agent_commits"] == 4
    assert cov["sample_post_agent_repos"] == 4
    # Sonnet: commit one + commit two; tiny commit is <10 added lines / vendored.
    assert cov["sonnet_commits"] == 2
    assert cov["sonnet_repos"] == 2
    assert cov["deepseek_commits"] == 1
    assert cov["deepseek_repos"] == 1
    assert cov["overlap_commits"] == 1
    assert cov["overlap_repos"] == 1
    assert cov["union_commits"] == 2
    assert cov["union_repos"] == 2
    son = result["judges"]["sonnet"]
    assert son["info"]["usable_commits"] == 2
    assert son["info"]["origin_nonstandard_places"] == 1
    # Nonstandard origin 'weird_origin' is not counted in severity totals.
    assert son["info"]["severity_with_duplication"]["all"] == 4
    assert son["info"]["severity_with_duplication"]["inh"] == 1
    assert son["info"]["severity_without_duplication"]["all"] == 3
    assert len(son["families"]) == len(cs.FAMILY_NAMES)
    assert {item["family"] for item in son["families"]} == set(cs.FAMILY_NAMES)
    # DeepSeek is a separate judge series; no pooled estimate across judges exists.
    assert "pooled" not in result
    assert result["judges"]["deepseek_v2"]["info"]["usable_commits"] == 1


def test_cpparch_bootstrap_ratio_is_reproducible(tmp_path: Path):
    data = _synthetic_cpparch(tmp_path)
    first = cs.analyze_cpparch(data, replicates=30, seed=11)
    second = cs.analyze_cpparch(data, replicates=30, seed=11)
    a = first["judges"]["sonnet"]["primary"]["nodup_all"]["bootstrap"]
    b = second["judges"]["sonnet"]["primary"]["nodup_all"]["bootstrap"]
    assert a == b
    assert a["replicates"] == 30
