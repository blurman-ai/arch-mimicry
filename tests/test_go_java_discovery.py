from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from archmimicry import db, discovery, export, report, screening, selection, status
from archmimicry.config import ConfigError, Strategy, load_config
from archmimicry.lifecycle import Reason, RepoState, transition
from archmimicry.owncode import Category, classify_file

from .conftest import REPO_ROOT, repo_metadata
from .test_screening import _git


def _strategy_test_cfg(cfg):
    return dataclasses.replace(
        cfg,
        strategies=(
            Strategy(
                name="go_server_apps", lang_group="go",
                query="language:Go topic:server is:public archived:false fork:false "
                      "size:30..120000 pushed:>=2026-01-01",
            ),
            Strategy(
                name="java_server_apps", lang_group="java",
                query="language:Java topic:server is:public archived:false fork:false "
                      "size:30..120000 pushed:>=2026-01-01",
            ),
        ),
    )


def test_go_java_config_has_strategies_and_quotas():
    cfg = load_config(REPO_ROOT / "configs" / "go_java.yaml")
    assert cfg.limits.target_by_lang == {"go": 20, "java": 20}
    assert cfg.limits.target_repos == 40
    names = {strategy.name for strategy in cfg.strategies}
    for name in (
        "go_server_apps", "go_cli_apps", "go_business_apps",
        "go_claude_code", "go_vibe_coding",
        "java_server_apps", "java_cli_apps", "java_business_apps",
        "java_claude_code", "java_vibe_coding",
    ):
        assert name in names
    by_group: dict[str, set[str]] = {}
    for strategy in cfg.strategies:
        assert strategy.lang_group in ("go", "java")
        assert "pushed:>=2026-01-01" in strategy.query
        assert "archived:false" in strategy.query
        assert "fork:false" in strategy.query
        assert "size:30..120000" in strategy.query
        assert "is:public" in strategy.query
        assert "language:Go " in strategy.query if strategy.lang_group == "go" \
            else "language:Java " in strategy.query
        by_group.setdefault(strategy.lang_group, set()).add(strategy.name)
    assert len(by_group["go"]) >= 4 and len(by_group["java"]) >= 4


def test_unknown_target_language_is_error(tmp_path: Path):
    text = (REPO_ROOT / "configs" / "pilot.yaml").read_text(encoding="utf-8")
    text = text.replace("    cpp: 20\n", "    rust: 20\n", 1)
    bad = tmp_path / "configs" / "pilot.yaml"
    bad.parent.mkdir(parents=True)
    bad.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match="target_by_lang.rust unknown language group"):
        load_config(bad)


def test_language_mapping_for_go_and_java():
    assert discovery._lang_group_for(repo_metadata(1, "acme/go", language="Go"), "ts_js") == "go"
    assert discovery._lang_group_for(repo_metadata(2, "acme/java", language="Java"), "ts_js") == "java"
    assert discovery._lang_group_for(repo_metadata(3, "acme/none", language=None), "go") == "go"
    with pytest.raises(ValueError, match="unsupported repository language"):
        discovery._lang_group_for(repo_metadata(4, "acme/rust", language="Rust"), "go")


def test_sparse_patterns_include_go_and_java_build_and_test_files():
    go_patterns = screening.sparse_patterns("go")
    for pattern in ("*.go", "go.mod", "go.sum", "*_test.go"):
        assert pattern in go_patterns
    assert "pom.xml" not in go_patterns
    assert "!vendor/" in go_patterns

    java_patterns = screening.sparse_patterns("java")
    for pattern in (
        "*.java", "pom.xml", "build.gradle*", "settings.gradle*",
        "src/test/java/**", "*Test.java", "*Tests.java",
    ):
        assert pattern in java_patterns
    assert "go.mod" not in java_patterns
    assert "!target/" in java_patterns

    python_patterns = screening.sparse_patterns("python")
    assert "go.mod" not in python_patterns
    assert "pom.xml" not in python_patterns
    assert "package.json" in python_patterns


def test_go_java_build_and_test_file_classification(cfg):
    cases = {
        "go.mod": (Category.CONFIG, "non_code_extension"),
        "go.sum": (Category.CONFIG, "non_code_extension"),
        "pom.xml": (Category.CONFIG, "config_extension_or_name"),
        "build.gradle": (Category.CONFIG, "non_code_extension"),
        "build.gradle.kts": (Category.CONFIG, "non_code_extension"),
        "settings.gradle": (Category.CONFIG, "non_code_extension"),
        "settings.gradle.kts": (Category.CONFIG, "non_code_extension"),
        "internal/store/store.go": (Category.OWN, "code_extension"),
        "src/main/java/com/acme/App.java": (Category.OWN, "code_extension"),
        "internal/store/store_test.go": (Category.TEST, "test_path_or_name"),
        "src/test/java/com/acme/AppTest.java": (Category.TEST, "test_path_or_name"),
        "src/main/java/com/acme/AppTests.java": (Category.TEST, "test_path_or_name"),
    }
    for path, (category, reason) in cases.items():
        cls = classify_file(cfg, "acme/app", path)
        assert (cls.category, cls.reason) == (category.value, reason), path
    assert classify_file(cfg, "acme/app", "target/generated/Api.java").category \
        == Category.VENDOR.value


def test_discovery_ingests_go_and_java_lang_groups(cfg):
    cfg = _strategy_test_cfg(cfg)

    class FakeClient:
        requests_made = 0

        def search_repositories(self, query, page, per_page):
            self.requests_made += 1
            if "language:Go " in query:
                return {
                    "total_count": 1,
                    "items": [repo_metadata(7101, "acme/goapp", language="Go")],
                }
            return {
                "total_count": 1,
                "items": [repo_metadata(7102, "acme/javaapp", language="Java")],
            }

    conn = db.connect(cfg)
    stats = discovery.run_discovery(conn, cfg, client=FakeClient())
    assert stats.hits == 2
    assert stats.new_repos == 2
    assert stats.rejected_new == 0
    rows = {
        row["id"]: (row["language"], row["lang_group"], row["status"])
        for row in conn.execute("SELECT * FROM repos")
    }
    assert rows == {
        7101: ("Go", "go", "candidate"),
        7102: ("Java", "java", "candidate"),
    }
    conn.close()


def _make_go_java_repo(repo: Path) -> str:
    repo.mkdir(parents=True)
    _git(repo, ["init", "-q", "-b", "main"])
    _git(repo, ["config", "user.name", "Fixture"])
    _git(repo, ["config", "user.email", "fixture@example.com"])
    (repo / "go.mod").write_text("module example.com/acme\n\ngo 1.23\n", encoding="utf-8")
    (repo / "go.sum").write_text("example.com/dep v1.0.0 h1:abc\n", encoding="utf-8")
    go_lines = ["package main", "", "func check() error { return nil }", "", "func f(x int) error {"]
    for i in range(80):
        go_lines += [
            f"    if x > {i} {{",
            "        if x > 1 {",
            "            if x > 2 { return nil }",
            "        }",
            "    }",
        ]
    go_lines += ["    if err := check(); err != nil {", "    }", "    return nil", "}", ""]
    (repo / "main.go").write_text("\n".join(go_lines), encoding="utf-8")
    (repo / "main_test.go").write_text(
        "package main\n\nimport \"testing\"\n\nfunc TestCheck(t *testing.T) {}\n",
        encoding="utf-8",
    )
    (repo / "pom.xml").write_text("<project></project>\n", encoding="utf-8")
    (repo / "build.gradle").write_text("plugins {}\n", encoding="utf-8")
    (repo / "settings.gradle").write_text("rootProject.name = 'app'\n", encoding="utf-8")
    java = ["package com.acme;", "", "public class App {"]
    for i in range(80):
        java += ["    void f(int x) {", "        try { g(); } catch (Exception e) {", "        }",
                 "        if (x > 0) {", "            if (x > 1) {", "                if (x > 2) { return; }",
                 "            }", "        }", "    }"]
    java += ["}", ""]
    (repo / "src/main/java/com/acme").mkdir(parents=True)
    (repo / "src/main/java/com/acme/App.java").write_text("\n".join(java), encoding="utf-8")
    (repo / "src/test/java/com/acme").mkdir(parents=True)
    (repo / "src/test/java/com/acme/AppTest.java").write_text(
        "package com.acme;\npublic class AppTest {}\n", encoding="utf-8",
    )
    _git(repo, ["add", "-A"])
    _git(repo, ["commit", "-q", "-m", "initial"])
    return _git(repo, ["rev-parse", "HEAD"])


def test_analyze_worktree_measures_go_and_java_own_code_and_signals(cfg, tmp_path):
    repo = tmp_path / "repo"
    head = _make_go_java_repo(repo)
    conn = db.connect(cfg)
    go_bundle, go_classes = screening._analyze_worktree(
        conn, cfg, 1, "acme/gojava", "go", repo, head,
    )
    assert go_bundle["own_files"] == 1
    assert go_bundle["own_loc"] > 200
    assert go_bundle["signals"]["swallowed_error"]["present"] is True
    assert go_bundle["signals"]["deep_if"]["present"] is True
    assert go_bundle["signals"]["dep_cycle"]["present"] is False
    assert {path: (cat, reason) for path, cat, reason, _size, _loc in go_classes} == {
        "main.go": ("own", "code_extension"),
        "main_test.go": ("test", "test_path_or_name"),
    }

    java_bundle, java_classes = screening._analyze_worktree(
        conn, cfg, 2, "acme/gojava", "java", repo, head,
    )
    assert java_bundle["own_files"] == 1
    assert java_bundle["own_loc"] > 200
    assert java_bundle["signals"]["swallowed_error"]["present"] is True
    assert java_bundle["signals"]["deep_if"]["present"] is True
    assert {path: (cat, reason) for path, cat, reason, _size, _loc in java_classes} == {
        "src/main/java/com/acme/App.java": ("own", "code_extension"),
        "src/test/java/com/acme/AppTest.java": ("test", "test_path_or_name"),
    }
    conn.close()


def _screened_go_java(conn, cfg, repo_id: int, lang_group: str, signals: dict[str, bool]):
    language = "Go" if lang_group == "go" else "Java"
    db.insert_repo(
        conn, repo_metadata(repo_id, f"acme/r{repo_id}", language=language),
        lang_group=lang_group, cohort="ai_native", cohort_evidence="test",
        inclusion_reason="test", queue_priority=0,
    )
    transition(conn, repo_id, RepoState.SCREENING, Reason.SCREEN_CLAIM, bump_attempts=True)
    transition(conn, repo_id, RepoState.SCREENED, Reason.SCREENED_ELIGIBLE)
    bundle = {
        "analyzer_version": cfg.limits.analyzer_version,
        "config_fingerprint": screening.config_fingerprint(cfg),
        "agent_commits": {
            "direct": 6, "bot_author": 6, "coauthor_trailer": 0,
            "message_marker": 0, "inferred": 0, "non_ai": 0,
        },
        "own_loc": 500,
        "own_files": 10,
        "parse_errors": 0,
        "unresolved_imports": 0,
        "excluded_by_reason": {},
        "signals": {kind: {"present": signals[kind]} for kind in selection.KINDS},
        "checkers": {
            "eslint": {"present": False}, "ruff": {"present": False},
            "clang_tidy": {"present": False}, "ci_workflow": {"present": True},
        },
    }
    db.put_measurement(
        conn, repo_id, "screen_bundle", "k", "ok", bundle, cfg.limits.analyzer_version,
    )


def test_selection_export_report_and_status_with_go_java_quotas(cfg):
    limits = dataclasses.replace(
        cfg.limits, min_cell_repos=1, target_repos=4,
        target_by_lang={"go": 2, "java": 2},
    )
    cfg = dataclasses.replace(cfg, limits=limits)
    conn = db.connect(cfg)
    for rid, lang, signals in (
        (8101, "go", {"swallowed_error": True, "deep_if": True, "dep_cycle": False}),
        (8102, "go", {"swallowed_error": False, "deep_if": False, "dep_cycle": False}),
        (8103, "java", {"swallowed_error": True, "deep_if": False, "dep_cycle": True}),
        (8104, "java", {"swallowed_error": False, "deep_if": True, "dep_cycle": False}),
    ):
        _screened_go_java(conn, cfg, rid, lang, signals)
    conn.commit()
    result = selection.select_deterministic(conn, cfg)
    assert result.selected == [8101, 8102, 8103, 8104]
    assert result.lang_counts == {"go": 2, "java": 2}
    assert result.gaps == []

    out = export.export_all(conn, cfg)
    assert out["accepted"] == 4
    manifest = json.loads((cfg.paths.samples_dir / "pilot_manifest.json").read_text())
    assert manifest["target_by_lang"] == {"go": 2, "java": 2}
    assert {item["lang_group"] for item in manifest["repos"]} == {"go", "java"}

    report_path = report.generate_report(conn, cfg, date_label="2026-12-20")
    text = report_path.read_text(encoding="utf-8")
    assert "| go |" in text and "| java |" in text
    state = status.collect_status(conn, cfg)
    assert set(state["by_language"]) == {"go", "java"}
    conn.close()
