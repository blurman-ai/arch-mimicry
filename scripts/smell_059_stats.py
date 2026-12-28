#!/usr/bin/env python3
"""#059 aggregate: new agent file vs dirty / clean neighbours, per smell.

Input is ``data/experiments/059/corpus.jsonl.gz`` (one record per repository,
see ``measure_059_smells.py``).  For every smell of ``smells_054.SPECS`` and
every new file whose language the smell applies to:

    neighbours dirty  (majority of directory + role neighbours has it): a / b
    neighbours clean  (no neighbour has it):                            c / d
    difference = a/b - c/d

The interval is a bootstrap over repositories (2000 draws, seed 59).

Places: when ``smell_places_059`` defines where the smell could appear, the
difference is also computed inside strata of that count and averaged with
weights (b + d) of the stratum -- so a file with ten ``try`` blocks is compared
with neighbours of a file with ten ``try`` blocks, not with a one-function
script.  Smells without a defined place count get no adjusted number.

No model is called.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import gzip
import json
from pathlib import Path

import numpy as np

from archmimicry.smell_places_059 import PLACE_COUNTER
from archmimicry.smells_054 import SPECS

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "data/experiments/059/corpus.jsonl.gz"
OUT_JSON = ROOT / "data/experiments/059/summary.json"
OUT_CSV = ROOT / "data/experiments/059/smells.csv"
PRECISION = ROOT / "data/experiments/059/precision.json"
BOOTSTRAP = 2000
SEED = 59
EDGES = [0, 1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 48, 64, 96, 128,
         192, 256, 384, 512]


def _bin(places: int) -> int:
    return bisect.bisect_right(EDGES, places)


def _applicable(smell: str, lang: str) -> bool:
    languages = SPECS[smell].languages
    if lang == "python":
        return "python" in languages
    return any(item in languages for item in ("ts", "tsx", "js", "jsx"))


def _load(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def _rows(records: list[dict]) -> dict[str, list[dict]]:
    """smell -> rows [{repo, own, n_with, n_total, places}] over applicable files."""
    rows: dict[str, list[dict]] = {smell: [] for smell in SPECS}
    for record in records:
        if "error" in record:
            continue
        repo = f"{record['source']}/{record['repo']}"
        for item in record.get("files", []):
            lang = item["lang"]
            n_total = item["ndir"] + item["nrole"]
            if n_total == 0:
                continue
            dir_with = item.get("dir", {})
            role_with = item.get("role", {})
            own = item.get("own", {})
            places = item.get("places", {})
            for smell in SPECS:
                if not _applicable(smell, lang):
                    continue
                with_smell = dir_with.get(smell, 0) + role_with.get(smell, 0)
                rows[smell].append({
                    "repo": repo,
                    "own": int(smell in own),
                    "n_with": with_smell,
                    "n_total": n_total,
                    "places": places.get(smell, 0)
                    if smell in PLACE_COUNTER else None,
                })
    return rows


def _cells(rows: list[dict]) -> list[int]:
    a = b = c = d = 0
    for row in rows:
        dirty = row["n_with"] * 2 > row["n_total"]
        if dirty:
            b += 1
            a += row["own"]
        elif row["n_with"] == 0:
            d += 1
            c += row["own"]
    return [a, b, c, d]


def _diff(cell: list[int]) -> float | None:
    a, b, c, d = cell
    if b == 0 or d == 0:
        return None
    return a / b - c / d


def _adjusted(rows: list[dict]) -> float | None:
    """Stratified by place count, weighted by the files in each stratum."""
    strata: dict[int, list[dict]] = {}
    for row in rows:
        strata.setdefault(_bin(row["places"]), []).append(row)
    numerator = 0.0
    weight = 0
    for items in strata.values():
        a, b, c, d = _cells(items)
        if b == 0 or d == 0:
            continue
        numerator += (b + d) * (a / b - c / d)
        weight += b + d
    return numerator / weight if weight else None


def _repo_arrays(rows: list[dict]) -> tuple[list[str], np.ndarray, np.ndarray]:
    """repo -> [a, b, c, d] and repo -> [strata, a, b, c, d] for the bootstrap."""
    repos = sorted({row["repo"] for row in rows})
    index = {repo: position for position, repo in enumerate(repos)}
    plain = np.zeros((len(repos), 4))
    n_strata = _bin(10 ** 9) + 1
    stratified = np.zeros((len(repos), n_strata, 4))
    for row in rows:
        position = index[row["repo"]]
        places = row["places"] if row["places"] is not None else 0
        dirty = row["n_with"] * 2 > row["n_total"]
        if dirty:
            plain[position, 1] += 1
            plain[position, 0] += row["own"]
            stratified[position, _bin(places), 1] += 1
            stratified[position, _bin(places), 0] += row["own"]
        elif row["n_with"] == 0:
            plain[position, 3] += 1
            plain[position, 2] += row["own"]
            stratified[position, _bin(places), 3] += 1
            stratified[position, _bin(places), 2] += row["own"]
    return repos, plain, stratified


def _bootstrap(rows: list[dict], generator: np.random.Generator,
               draws: int) -> tuple[list[float | None], list[float | None]]:
    repos, plain, stratified = _repo_arrays(rows)
    if not repos:
        return [], []
    samples = generator.integers(0, len(repos), size=(draws, len(repos)))
    plain_diffs: list[float | None] = []
    adjusted_diffs: list[float | None] = []
    for sample in samples:
        cell = plain[sample].sum(axis=0)
        plain_diffs.append(_diff(cell))
        per_stratum = stratified[sample].sum(axis=0)
        numerator = 0.0
        weight = 0.0
        for a, b, c, d in per_stratum:
            if b == 0 or d == 0:
                continue
            numerator += (b + d) * (a / b - c / d)
            weight += b + d
        adjusted_diffs.append(numerator / weight if weight else None)
    return plain_diffs, adjusted_diffs


def _interval(values: list[float | None]) -> list[float] | None:
    clean = np.array([value for value in values if value is not None])
    if len(clean) < 20:
        return None
    return [float(np.percentile(clean, 2.5)), float(np.percentile(clean, 97.5))]


def _language(smell: str) -> str:
    languages = SPECS[smell].languages
    if "python" in languages and len(languages) > 1:
        return "Python+TS"
    return "Python" if "python" in languages else "TS/JS"


def _precision() -> dict:
    if PRECISION.exists():
        return json.loads(PRECISION.read_text(encoding="utf-8"))
    return {}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--out-json", type=Path, default=OUT_JSON)
    parser.add_argument("--out-csv", type=Path, default=OUT_CSV)
    parser.add_argument("--bootstrap", type=int, default=BOOTSTRAP)
    parser.add_argument("--min-denom", type=int, default=10)
    args = parser.parse_args()
    records = _load(args.corpus)
    rows = _rows(records)
    generator = np.random.default_rng(SEED)
    precision = _precision()
    summary: dict[str, dict] = {}
    for smell in SPECS:
        items = rows[smell]
        cell = _cells(items)
        repos = len({row["repo"] for row in items
                     if row["n_with"] * 2 > row["n_total"]
                     or row["n_with"] == 0})
        plain_draws, adjusted_draws = _bootstrap(items, generator,
                                                args.bootstrap)
        adjusted = _adjusted(items) if smell in PLACE_COUNTER else None
        summary[smell] = {
            "title": SPECS[smell].title,
            "language": _language(smell),
            "a": cell[0], "b": cell[1], "c": cell[2], "d": cell[3],
            "x": cell[0] / cell[1] if cell[1] else None,
            "y": cell[2] / cell[3] if cell[3] else None,
            "diff": _diff(cell),
            "diff_ci": _interval(plain_draws),
            "adjusted": adjusted,
            "adjusted_ci": _interval(adjusted_draws)
            if smell in PLACE_COUNTER else None,
            "place_defined": smell in PLACE_COUNTER,
            "place_counter": PLACE_COUNTER.get(smell),
            "repos": repos,
            "files": len(items),
            "precision": precision.get(smell),
        }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(summary, ensure_ascii=False, indent=1,
                                        sort_keys=True), encoding="utf-8")
    with args.out_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["smell", "language", "a", "b", "c", "d", "x", "y",
                         "diff", "diff_lo", "diff_hi", "adjusted",
                         "adjusted_lo", "adjusted_hi", "place_defined",
                         "repos", "files", "precision_correct",
                         "precision_total"])
        ordered = sorted(summary.items(), key=lambda item: -(
            item[1]["adjusted"] if item[1]["adjusted"] is not None
            else item[1]["diff"] if item[1]["diff"] is not None else -9))
        for smell, item in ordered:
            ci = item["diff_ci"] or [None, None]
            aci = item["adjusted_ci"] or [None, None]
            prec = item["precision"] or {}
            writer.writerow([
                smell, item["language"], item["a"], item["b"], item["c"],
                item["d"],
                "" if item["x"] is None else round(item["x"], 4),
                "" if item["y"] is None else round(item["y"], 4),
                "" if item["diff"] is None else round(item["diff"], 4),
                "" if ci[0] is None else round(ci[0], 4),
                "" if ci[1] is None else round(ci[1], 4),
                "" if item["adjusted"] is None else round(item["adjusted"], 4),
                "" if aci[0] is None else round(aci[0], 4),
                "" if aci[1] is None else round(aci[1], 4),
                item["place_defined"], item["repos"], item["files"],
                prec.get("correct", ""), prec.get("total", ""),
            ])
    print(f"{len(records)} repos, {sum(item['files'] for item in summary.values())}"
          f" file-smell rows")
    print(f"| smell | language | dirty a/b | clean c/d | diff [ci] | adjusted [ci] |"
          f" repos | precision |")
    print("|---|---|---:|---:|---:|---:|---:|---|")
    for smell, item in sorted(
            summary.items(),
            key=lambda pair: -(pair[1]["adjusted"]
                               if pair[1]["adjusted"] is not None
                               else pair[1]["diff"] if pair[1]["diff"] is not None
                               else -9)):
        if item["b"] < args.min_denom or item["d"] < args.min_denom:
            continue
        ci = item["diff_ci"]
        aci = item["adjusted_ci"]
        precision = item["precision"] or {}
        print(
            f"| {smell} | {item['language']} | {item['a']}/{item['b']} = "
            f"{item['x']:.2f} | {item['c']}/{item['d']} = {item['y']:.2f} | "
            f"{item['diff']:.2f}"
            + (f" [{ci[0]:.2f}; {ci[1]:.2f}]" if ci else " [—]")
            + " | "
            + (f"{item['adjusted']:.2f}"
               + (f" [{aci[0]:.2f}; {aci[1]:.2f}]" if aci else " [—]")
               if item["adjusted"] is not None else "—")
            + f" | {item['repos']} | "
            + (f"{precision['correct']}/{precision['total']}"
               if precision else "—")
            + " |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
