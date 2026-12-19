#!/usr/bin/env python3
"""Import cpparch's semantic mimicry labels (read-only) and recompute full results.

Source: ~/projects/cpparch/experiments/llm_mimicry_2026-12/data
  - agent200_sample.tsv, agent_ext_sample.tsv, sample_ext2.tsv (post_agent rows)
  - labels/sonnet + base_labels (Sonnet judge, agent200 + agent_ext)
  - labels/deepseek_flash_v2 + base_labels_deepseek_flash_v2 (DeepSeek v2 full-context judge)

The two judge series overlap on 85 commits: they are repeated evaluations of
the same commits, not independent observations.  They are reported separately
and never pooled into one estimate.  Only full judge results are used: no
per-family choice of the higher of two judges (the blog/article table's max
rule) enters this script.  Duplication is reported separately and excluded
from the main "debt without duplication" outcomes, matching cpparch's own
semantic reports and the #004 research-task rule against mixing cloning with
the main mimicry metric.

Pure standard library: the project venv has no numpy/pandas/statsmodels.
Bootstrap resamples repositories with replacement (cluster bootstrap).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Sequence

FAMILIES = (
    ("duplication", r"duplicat|clone|copy_paste|copy|redundant_api|repeated"),
    ("swallowed_errors", r"swallow|silent|ignored_err|fake_error|lost_diag|error_handling|unchecked"),
    ("boundary_leak", r"layer_leak|leaky|platform_leak|hidden_coupling|global|coupling|god_header|io_in|in_core|singleton|leak_"),
    ("flags_state", r"flag|state_in|bool|tribool|scattered_state|state_encoded|scattered"),
    ("complexity", r"long_|nested|nesting|god_|complex|dispatch|switch"),
    ("hack_todo", r"todo|hack|workaround|fixme"),
    ("magic", r"magic|hardcoded"),
    ("dead_debug", r"dead|debug|commented|unused|lint"),
    ("unsafe", r"unsafe|lifetime|ownership|race|lock|cast|buffer|overflow|null"),
)
FAMILY_NAMES = tuple(name for name, _ in FAMILIES) + ("other",)
NON_DUP = tuple(name for name in FAMILY_NAMES if name != "duplication")
JUDGES = {
    "sonnet": {
        "label": "Sonnet",
        "review": "labels/sonnet",
        "base": "base_labels",
        "sources": ("agent200", "agent_ext"),
    },
    "deepseek_v2": {
        "label": "DeepSeek v2",
        "review": "labels/deepseek_flash_v2",
        "base": "base_labels_deepseek_flash_v2",
        "sources": ("agent200", "agent_ext", "agent_ext2"),
    },
}
ALL_ORIGINS = ("copied", "extended", "novel", "unknown")
INHERITED = ("copied", "extended")
NOVEL = ("novel",)


def family_of(category: Any) -> str:
    text = str(category or "").lower()
    for name, pattern in FAMILIES:
        if re.search(pattern, text):
            return name
    return "other"


def _read_samples(data_dir: Path) -> dict[str, dict[str, Any]]:
    samples: dict[str, dict[str, Any]] = {}
    for filename, src in (
        ("agent200_sample.tsv", "agent200"),
        ("agent_ext_sample.tsv", "agent_ext"),
        ("sample_ext2.tsv", "agent_ext2"),
    ):
        path = data_dir / filename
        if not path.exists():
            raise FileNotFoundError(f"missing cpparch sample file: {path}")
        with path.open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                if row.get("period") != "post_agent":
                    continue
                key = f"{row['slug']}__{row['sha'][:12]}"
                samples[key] = {
                    "key": key, "slug": row["slug"], "sha": row["sha"],
                    "added": int(row["added"]), "src": src,
                }
    return samples


def _load_json_dir(path: Path) -> dict[str, Any]:
    if not path.is_dir():
        raise FileNotFoundError(f"missing cpparch labels directory: {path}")
    result: dict[str, Any] = {}
    for file in sorted(path.glob("*.json")):
        try:
            result[file.stem] = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
    return result


def load_judge(
    data_dir: Path,
    judge_key: str,
    samples: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    meta = JUDGES[judge_key]
    review = _load_json_dir(data_dir / meta["review"])
    base = _load_json_dir(data_dir / meta["base"])
    rows: list[dict[str, Any]] = []
    drop: Counter[str] = Counter()
    for key, rv in review.items():
        if key not in samples:
            drop["not_in_samples"] += 1
            continue
        bs = base.get(key)
        if not isinstance(rv, dict):
            drop["bad_review"] += 1
            continue
        if rv.get("vendored"):
            drop["vendored"] += 1
            continue
        if not isinstance(bs, dict) or bs.get("debt_score") is None:
            drop["no_base"] += 1
            continue
        sample = samples[key]
        if int(sample["added"]) < 10:
            drop["added_lt_10"] += 1
            continue
        places = [p for p in (rv.get("places") or []) if isinstance(p, dict)]
        constructions = [c for c in (bs.get("constructions") or []) if isinstance(c, dict)]
        agent = {fam: {"all": 0, "inh": 0, "nov": 0, "places": 0, "n": 0} for fam in FAMILY_NAMES}
        origin_other = 0
        for place in places:
            origin = place.get("origin")
            if origin not in ALL_ORIGINS:
                origin_other += 1
            fam = family_of(place.get("category"))
            sev = int(place.get("severity", 1))
            agent[fam]["n"] += 1
            if origin in ALL_ORIGINS:
                agent[fam]["all"] += sev
                agent[fam]["places"] += 1
            if origin in INHERITED:
                agent[fam]["inh"] += sev
            if origin in NOVEL:
                agent[fam]["nov"] += sev
        base_sev = {fam: 0 for fam in FAMILY_NAMES}
        for construction in constructions:
            fam = family_of(construction.get("category"))
            base_sev[fam] += int(construction.get("severity", 1))
        # Main cpparch semantic outcomes: severity of added debt without duplication.
        nodup = {origin: sum(agent[fam][origin] for fam in NON_DUP)
                 for origin in ("all", "inh", "nov")}
        all_outcomes = {origin: sum(agent[fam][origin] for fam in FAMILY_NAMES)
                        for origin in ("all", "inh", "nov")}
        rows.append({
            "key": key, "slug": sample["slug"], "src": sample["src"],
            "added": int(sample["added"]),
            "base_score": float(bs["debt_score"]),
            "base_quality": rv.get("base_quality"),
            "agent": agent,
            "base_severity": base_sev,
            "severity": {
                "nodup": nodup, "all": all_outcomes,
            },
            "origin_other": origin_other,
        })
    rows.sort(key=lambda row: row["key"])
    info = {
        "judge": judge_key, "label": meta["label"],
        "review_files": len(review), "base_files": len(base),
        "usable_commits": len(rows),
        "usable_repos": len({row["slug"] for row in rows}),
        "added_lines": sum(row["added"] for row in rows),
        "dropped": dict(drop),
        "by_source": dict(Counter(row["src"] for row in rows)),
        "repos_by_source": {
            src: len({row["slug"] for row in rows if row["src"] == src})
            for src in sorted({row["src"] for row in rows})
        },
        "origin_nonstandard_places": sum(row["origin_other"] for row in rows),
        "severity_without_duplication": {
            origin: sum(row["severity"]["nodup"][origin] for row in rows)
            for origin in ("all", "inh", "nov")
        },
        "severity_with_duplication": {
            origin: sum(row["severity"]["all"][origin] for row in rows)
            for origin in ("all", "inh", "nov")
        },
    }
    return rows, info


def _bootstrap_by_repo(
    per_repo: list[tuple[float, ...]],
    statistic,
    *,
    replicates: int,
    seed: int,
) -> dict[str, Any]:
    rng = random.Random(seed)
    n = len(per_repo)
    values: list[float] = []
    failures = 0
    for _ in range(replicates):
        sample = [per_repo[rng.randrange(n)] for _ in range(n)]
        value = statistic(sample)
        if value is None or not math.isfinite(value) or value <= 0:
            failures += 1
        else:
            values.append(value)
    values.sort()
    ci = None
    if values:
        lo = values[int(0.025 * (len(values) - 1))]
        hi = values[int(0.975 * (len(values) - 1))]
        ci = {"lo": lo, "hi": hi, "n": len(values)}
    median = values[len(values) // 2] if values else None
    return {
        "replicates": replicates, "failures": failures, "valid": len(values),
        "median": median, "ci": ci, "values": values,
    }


def _ratio_stat(cols: Sequence[int]):
    # tuple indices: yhi, ahi, ylo, alo
    def stat(sample: Sequence[tuple[float, ...]]) -> float | None:
        yh = sum(item[cols[0]] for item in sample)
        ah = sum(item[cols[1]] for item in sample)
        yl = sum(item[cols[2]] for item in sample)
        al = sum(item[cols[3]] for item in sample)
        if yh <= 0 or yl <= 0 or ah <= 0 or al <= 0:
            return None
        return (yh / ah) / (yl / al)
    return stat


def dirty_clean_estimate(
    rows: list[dict[str, Any]],
    outcome: str,
    origin: str,
    *,
    replicates: int,
    seed: int,
) -> dict[str, Any]:
    """Rate ratio: base_score >= 6 vs base_score <= 4 (severity per added line)."""
    high = [r for r in rows if r["base_score"] >= 6]
    low = [r for r in rows if r["base_score"] <= 4]
    # Support both nodup/all outcome structures.
    def value(row: dict[str, Any]) -> float:
        sev = row["severity"]
        if outcome == "nodup":
            return float(sev["nodup"][origin])
        return float(sev["all"][origin])
    yh = sum(value(r) for r in high)
    ah = sum(r["added"] for r in high)
    yl = sum(value(r) for r in low)
    al = sum(r["added"] for r in low)
    point = (yh / ah) / (yl / al) if yh > 0 and yl > 0 and ah > 0 and al > 0 else None
    slugs = sorted({r["slug"] for r in rows})
    by_repo: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_repo[row["slug"]].append(row)
    per_repo: list[tuple[float, ...]] = []
    for slug in slugs:
        repo_rows = by_repo[slug]
        per_repo.append((
            sum(value(r) for r in repo_rows if r["base_score"] >= 6),
            float(sum(r["added"] for r in repo_rows if r["base_score"] >= 6)),
            sum(value(r) for r in repo_rows if r["base_score"] <= 4),
            float(sum(r["added"] for r in repo_rows if r["base_score"] <= 4)),
        ))
    boot = _bootstrap_by_repo(per_repo, _ratio_stat((0, 1, 2, 3)),
                              replicates=replicates, seed=seed)
    return {
        "outcome": outcome, "origin": origin,
        "rate_no_per1000": 1000.0 * yl / al if al else None,
        "rate_yes_per1000": 1000.0 * yh / ah if ah else None,
        "ratio": point, "n_yes": len(high), "n_no": len(low),
        "repos_yes": len({r["slug"] for r in high}),
        "repos_no": len({r["slug"] for r in low}),
        "added_yes": ah, "added_no": al,
        "severity_yes": yh, "severity_no": yl,
        "bootstrap": {k: v for k, v in boot.items() if k != "values"},
    }


def family_estimates(
    rows: list[dict[str, Any]],
    *,
    replicates: int,
    seed: int,
) -> list[dict[str, Any]]:
    """Full per-family table for one judge (no cherry-picking across judges)."""
    slugs = sorted({r["slug"] for r in rows})
    by_repo: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_repo[row["slug"]].append(row)
    result = []
    for fam in FAMILY_NAMES:
        has = lambda r: r["base_severity"][fam] > 0
        y_yes = sum(r["agent"][fam]["all"] for r in rows if has(r))
        a_yes = sum(r["added"] for r in rows if has(r))
        y_no = sum(r["agent"][fam]["all"] for r in rows if not has(r))
        a_no = sum(r["added"] for r in rows if not has(r))
        point = ((y_yes / a_yes) / (y_no / a_no)
                 if y_yes > 0 and y_no > 0 and a_yes > 0 and a_no > 0 else None)
        per_repo = []
        for slug in slugs:
            repo_rows = by_repo[slug]
            per_repo.append((
                float(sum(r["agent"][fam]["all"] for r in repo_rows if has(r))),
                float(sum(r["added"] for r in repo_rows if has(r))),
                float(sum(r["agent"][fam]["all"] for r in repo_rows if not has(r))),
                float(sum(r["added"] for r in repo_rows if not has(r))),
            ))
        boot = _bootstrap_by_repo(per_repo, _ratio_stat((0, 1, 2, 3)),
                                  replicates=replicates, seed=seed)
        result.append({
            "family": fam,
            "n_yes": sum(1 for r in rows if has(r)),
            "n_no": sum(1 for r in rows if not has(r)),
            "rate_no_per1000": 1000.0 * y_no / a_no if a_no else None,
            "rate_yes_per1000": 1000.0 * y_yes / a_yes if a_yes else None,
            "ratio": point,
            "severity_no": y_no, "severity_yes": y_yes,
            "bootstrap": {k: v for k, v in boot.items() if k != "values"},
        })
    return result


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def analyze_cpparch(
    data_dir: Path,
    *,
    replicates: int = 2000,
    seed: int = 20261219,
) -> dict[str, Any]:
    samples = _read_samples(data_dir)
    judges: dict[str, Any] = {}
    usable_keys: dict[str, set[str]] = {}
    for judge_key in JUDGES:
        rows, info = load_judge(data_dir, judge_key, samples)
        usable_keys[judge_key] = {row["key"] for row in rows}
        primary = {
            "nodup_all": dirty_clean_estimate(rows, "nodup", "all", replicates=replicates, seed=seed),
            "nodup_inherited": dirty_clean_estimate(rows, "nodup", "inh", replicates=replicates, seed=seed),
            "nodup_novel": dirty_clean_estimate(rows, "nodup", "nov", replicates=replicates, seed=seed),
            "with_dup_all": dirty_clean_estimate(rows, "all", "all", replicates=replicates, seed=seed),
            "with_dup_inherited": dirty_clean_estimate(rows, "all", "inh", replicates=replicates, seed=seed),
            "with_dup_novel": dirty_clean_estimate(rows, "all", "nov", replicates=replicates, seed=seed),
        }
        families = family_estimates(rows, replicates=replicates, seed=seed)
        judges[judge_key] = {
            "info": info,
            "primary": primary,
            "families": families,
        }
    sonnet = usable_keys["sonnet"]
    deepseek = usable_keys["deepseek_v2"]
    union = sonnet | deepseek
    overlap = sonnet & deepseek
    # The two judges are repeated ratings of overlapping commits, not independent
    # observations; no pooled estimate is computed.
    union_repos = {
        samples[key]["slug"] for key in union if key in samples
    }
    coverage = {
        "sample_post_agent_commits": len(samples),
        "sample_post_agent_repos": len({row["slug"] for row in samples.values()}),
        "sonnet_commits": len(sonnet),
        "sonnet_repos": judges["sonnet"]["info"]["usable_repos"],
        "deepseek_commits": len(deepseek),
        "deepseek_repos": judges["deepseek_v2"]["info"]["usable_repos"],
        "overlap_commits": len(overlap),
        "overlap_repos": len({samples[key]["slug"] for key in overlap if key in samples}),
        "union_commits": len(union),
        "union_repos": len(union_repos),
        "union_by_source": dict(Counter(samples[key]["src"] for key in union if key in samples)),
    }
    files = {}
    for path in sorted(data_dir.glob("*_sample.tsv")) + sorted(data_dir.glob("sample_ext2.tsv")):
        if path.name not in files:
            files[path.name] = {"sha256": _sha256(path), "path": str(path)}
    published = data_dir / "mimicry_abs" / "mimicry_source_data.tsv"
    if published.exists():
        files["mimicry_abs/mimicry_source_data.tsv"] = {
            "sha256": _sha256(published), "path": str(published),
        }
    try:
        git_head = subprocess.run(
            ["git", "-C", str(data_dir), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        git_head = "unknown"
    return {
        "source_dir": str(data_dir.resolve()),
        "source_git_head": git_head,
        "source_files": files,
        "coverage": coverage,
        "judges": judges,
        "seeds": {"bootstrap": seed, "replicates": replicates},
        "note": (
            "Sonnet and DeepSeek v2 are separate judges with 85 overlapping commits; "
            "they are reported side by side and never pooled. Duplication is "
            "excluded from primary nodup outcomes and shown separately in the family table."
        ),
    }


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--replicates", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=20261219)
    parser.add_argument("--out", default=None)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    result = analyze_cpparch(Path(args.data_dir), replicates=args.replicates, seed=args.seed)
    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
