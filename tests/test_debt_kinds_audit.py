from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

from archmimicry.git_ops import DiffHunk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import debt_kinds_audit as dka  # noqa: E402

CLEAN_CONTOUR = Path("/home/localadm/projects/clean-contour")


def test_pearson_and_select_cards_threshold():
    assert dka.pearson([1, 2, 3], [2, 4, 6]) == pytest.approx(1.0)
    assert dka.pearson([1, 1, 1], [1, 2, 3]) is None
    kinds = [*dka.PILOT_KINDS, *dka.CARDS]
    matrix = {a: {b: 0.0 for b in kinds} for a in kinds}
    complexity = {k: 0.0 for k in kinds}
    metrics = {card: {"parent_confirmed": 1, "new_confirmed": 1} for card in dka.CARDS}
    metrics["C6"] = {"parent_confirmed": 20, "new_confirmed": 5}
    metrics["C22"] = {"parent_confirmed": 10, "new_confirmed": 3}
    # C6 passes and is ranked first; C22 passes the individual gate but is
    # rejected as pairwise-correlated with C6; C4 fails through one pilot kind.
    matrix["C22"]["C6"] = matrix["C6"]["C22"] = 0.35
    matrix["C4"]["deep_if"] = 0.30
    selected, details, passing = dka.select_cards(
        metrics, matrix, complexity, threshold=0.30)
    assert details["C6"]["passes"] is True
    assert details["C22"]["passes"] is True
    assert details["C4"]["passes"] is False
    assert set(passing) >= {"C6", "C22"}
    assert "C4" not in passing
    assert selected[0] == "C6"
    assert "C22" not in selected
    assert len(selected) == 5


def test_span_touched_rules():
    assert dka.span_touched(10, 20, [DiffHunk(15, 0, 16, 1)]) is True
    assert dka.span_touched(10, 20, [DiffHunk(20, 0, 21, 1)]) is False
    assert dka.span_touched(10, 20, [DiffHunk(19, 3, 19, 3)]) is True
    assert dka.span_touched(10, 20, [DiffHunk(5, 2, 5, 0)]) is False


def test_pick_span_uses_module_line_and_innermost_node():
    spans = [(1, 30), (10, 17)]
    assert dka.pick_span(spans, 12, "Cls.run") == (10, 17)
    assert dka.pick_span(spans, 5, "Cls.other") == (1, 30)
    assert dka.pick_span(spans, 12, "<module>") == (12, 12)
    assert dka.pick_span([], 8, "f") == (8, 8)


def _git(repo: Path, args: list[str]) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True)
    return proc.stdout.strip()


def _commit(repo: Path, message: str) -> str:
    _git(repo, ["add", "-A"])
    env = {
        "GIT_AUTHOR_NAME": "Human", "GIT_AUTHOR_EMAIL": "human@example.com",
        "GIT_COMMITTER_NAME": "Human", "GIT_COMMITTER_EMAIL": "human@example.com",
    }
    proc = subprocess.run(
        ["git", "-C", str(repo), "commit", "-q", "-m", message],
        check=True, capture_output=True, text=True,
        env={**__import__("os").environ, **env},
    )
    del proc
    return _git(repo, ["rev-parse", "HEAD"])


@pytest.mark.skipif(not (CLEAN_CONTOUR / "tools/evidence_audit.py").exists(),
                    reason="clean-contour checkout is not available")
def test_scan_fixture_repo_new_removed_touched_and_unmeasured(tmp_path: Path):
    repo = tmp_path / "cache" / "repos" / "101"
    repo.mkdir(parents=True)
    _git(repo, ["init", "-q", "-b", "main"])
    _git(repo, ["config", "user.name", "Human"])
    _git(repo, ["config", "user.email", "human@example.com"])
    base = (
        "import requests\n"
        "\n"
        "def fetch(url):\n"
        "    data = requests.get(url)\n"
        "    return data\n"
        "\n"
        "def gone(url):\n"
        "    return requests.get(url + '/old')\n"
    )
    (repo / "app.py").write_text(base, encoding="utf-8")
    (repo / "broken.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
    first = _commit(repo, "initial")
    changed = (
        "import requests\n"
        "\n"
        "def fetch(url):\n"
        "    print('touch')\n"
        "    data = requests.get(url)\n"
        "    return data\n"
        "\n"
        "def fresh(url):\n"
        "    return requests.get(url + '/new')\n"
    )
    (repo / "app.py").write_text(changed, encoding="utf-8")
    second = _commit(repo, "change")
    assert first != second
    export = tmp_path / "commit_samples.csv"
    with export.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "repo_id", "full_name", "sha", "committed_at", "attribution_kind",
            "attribution_role", "evidence_json", "added_own_lines",
            "new_swallowed", "new_deep_if", "new_cycle_imports",
            "local_swallowed_error", "local_deep_if", "local_dep_cycle",
        ])
        writer.writerow([
            "101", "acme/fixture", second, "2026-01-02T00:00:00Z",
            "direct_coauthor_trailer", "direct_agent", "[]", "5",
            "0", "0", "0", "0", "0", "0",
        ])
    repos = tmp_path / "repos.csv"
    with repos.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "full_name", "language", "lang_group", "status"])
        writer.writerow(["101", "acme/fixture", "Python", "python", "accepted"])
    work = tmp_path / "work"
    rc = dka.main([
        "scan", "--clean-contour", str(CLEAN_CONTOUR),
        "--cache-repos", str(tmp_path / "cache" / "repos"),
        "--export", str(export), "--repos", str(repos),
        "--work-dir", str(work), "--workers", "1",
    ])
    assert rc == 0
    records = [json.loads(line) for line in
               (work / "records.jsonl").read_text(encoding="utf-8").splitlines()
               if line.strip()]
    assert len(records) == 1
    row = records[0]
    c22 = row["cards"]["C22"]
    assert c22["new_confirmed"] >= 1
    assert c22["removed_confirmed"] >= 1
    assert c22["touched_confirmed"] >= 1
    assert c22["moved_confirmed"] >= 1
    meta = json.loads((work / "meta.json").read_text(encoding="utf-8"))
    assert meta["clean_contour"]["tool_version"]
    cc = dka.load_cc(CLEAN_CONTOUR)
    analyzer = dka.RepoAnalyzer({
        "repo_dir": str(repo), "lang": "py", "cards": list(dka.CARDS),
        "cc_path": str(CLEAN_CONTOUR), "work_dir": str(work),
    })
    entries, skipped = dka.tree_entries(
        repo, second, "py", tuple(dka.CARDS), cc, analyzer.signs, analyzer.exts)
    analyzer.entries_by_sha[second] = entries
    analyzer.blobs = dka.read_blobs(
        repo, sorted({item[0] for item in entries.values()}))
    snap = analyzer.build_snapshot(second, entries, skipped, str(repo))
    reference = cc["evidence_audit"].scan_repo(
        repo, ref=second, langs=["py"], cards=list(dka.CARDS))
    assert snap["findings"] == reference["findings"]
    for key in ("eligible_own_files", "eligible_own_loc", "test_files_scanned",
                "test_loc", "excluded_files_by_language", "unmeasured_files",
                "incomplete", "per_card", "ts_ast_fallback"):
        assert snap["coverage"][key] == reference["coverage"][key]
    assert snap["unmeasured"] == reference["unmeasured"]
    summaries = [json.loads(line) for line in
                 (work / "repo_summaries.jsonl").read_text(encoding="utf-8").splitlines()]
    coverage = summaries[0]["coverage"]
    assert coverage["eligible_own_files_sum"] >= 2
    assert coverage["incomplete_snapshots"] >= 1
    assert any(item["file"] == "broken.py"
               and item["reason"].startswith("python parse error")
               for item in coverage["unmeasured_files"])
    events = [json.loads(line) for line in
              (work / "events.jsonl").read_text(encoding="utf-8").splitlines()
              if line.strip()]
    assert {e["outcome"] for e in events if e["card"] == "C22"} >= {
        "new", "removed", "touched"}
    assert all("evidence" in e["finding"] and "method" in e["finding"]
               for e in events)
    md = tmp_path / "report.md"
    cov_json = tmp_path / "coverage.json"
    rows_csv = tmp_path / "rows.csv"
    gz = tmp_path / "events.jsonl.gz"
    assert dka.main([
        "report", "--work-dir", str(work), "--export", str(export),
        "--out-md", str(md), "--out-coverage", str(cov_json),
        "--out-rows-csv", str(rows_csv), "--out-events-gz", str(gz),
    ]) == 0
    text = md.read_text(encoding="utf-8")
    assert "Покрытие и неизмеренные файлы" in text
    assert "Матрица корреляции присутствия" in text
    assert "C22" in text
    assert rows_csv.exists() and rows_csv.stat().st_size > 0
    assert gz.exists() and gz.stat().st_size > 0
    json.loads(cov_json.read_text(encoding="utf-8"))
