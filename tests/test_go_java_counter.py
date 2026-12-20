from __future__ import annotations

import time
from pathlib import Path

from archmimicry import commits, db
from archmimicry.lifecycle import Reason, RepoState, transition
from archmimicry.owncode import Category, classify_file
from archmimicry.parsing import language_of, parse_file
from archmimicry.signals import (
    DEP_CYCLE_LANGUAGES, analyze_parsed_files, java_package_from_path,
)

from .conftest import repo_metadata
from .test_screening import _git


def _commit(repo: Path, message: str, *, author: str | None = None) -> str:
    ts = f"{int(time.time())} +0000"
    env = {"GIT_AUTHOR_DATE": ts, "GIT_COMMITTER_DATE": ts}
    if author is not None:
        env.update({
            "GIT_AUTHOR_NAME": author,
            "GIT_AUTHOR_EMAIL": "copilot@users.noreply.github.com",
            "GIT_COMMITTER_NAME": author,
            "GIT_COMMITTER_EMAIL": "copilot@users.noreply.github.com",
        })
    _git(repo, ["add", "-A"], env=env)
    _git(repo, ["commit", "-q", "-m", message], env=env)
    return _git(repo, ["rev-parse", "HEAD"])


def _bot_change(cfg, repo_id: int, lang_group: str,
                base_files: dict[str, str], new_files: dict[str, str]):
    repo = cfg.paths.cache_dir / "repos" / str(repo_id)
    repo.mkdir(parents=True)
    _git(repo, ["init", "-q", "-b", "main"])
    _git(repo, ["config", "user.name", "Human"])
    _git(repo, ["config", "user.email", "human@example.com"])
    for rel, text in base_files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    _commit(repo, "initial")
    for rel, text in new_files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    sha = _commit(repo, "bot: change", author="copilot-swe-agent[bot]")
    head = _git(repo, ["rev-parse", "HEAD"])
    conn = db.connect(cfg)
    rid, created = db.insert_repo(
        conn, repo_metadata(repo_id, f"acme/counter{repo_id}"), lang_group=lang_group,
        cohort="ai_native", cohort_evidence="test", inclusion_reason="test",
        queue_priority=0,
    )
    assert created and rid == repo_id
    conn.execute("UPDATE repos SET head_sha = ? WHERE id = ?", (head, repo_id))
    transition(conn, repo_id, RepoState.SCREENING, Reason.SCREEN_CLAIM, bump_attempts=True)
    transition(conn, repo_id, RepoState.SCREENED, Reason.SCREENED_ELIGIBLE)
    transition(conn, repo_id, RepoState.ACCEPTED, Reason.SELECTION_ACCEPTED)
    conn.commit()
    commits.sample_repo_commits(conn, cfg, repo_id)
    row = conn.execute(
        "SELECT * FROM commit_samples WHERE repo_id = ? AND sha = ?", (repo_id, sha)
    ).fetchone()
    assert row is not None
    return conn, row


GO_SAMPLE = '''package main

import "fmt"

func save() error { return nil }

func f(x int) error {
    if err := save(); err != nil {
    }
    if err != nil { /* comment-only */ }
    err = save()
    _ = err
    _ = fmt.Errorf("x")
    save()
    if err != nil {
        return err
    }
    if x != nil {
    }
    if x > 0 {
        if x > 1 {
            if x > 2 {
                return nil
            }
        }
    } else if x < 0 {
        if x < -1 {
            if x < -2 { return nil }
        }
    }
    return nil
}
'''

GO_CLEAN = '''package main

import "fmt"

func value() int { return 1 }

func f(x int) error {
    if err := check(x); err != nil {
        return err
    }
    if x == 0 {
        return nil
    }
    _ = fmt.Sprintf("x")
    value()
    return nil
}

func check(x int) error { return nil }
'''


def test_go_swallowed_forms_and_depth_boundary():
    parsed = parse_file("app.go", GO_SAMPLE)
    assert not parsed.syntactic_error
    details = [(occ.line, occ.detail) for occ in parsed.swallowed]
    assert [d for _, d in details] == [
        "empty_error_check", "empty_error_check", "blank_error_assignment",
        "blank_error_assignment", "ignored_returned_error",
    ]
    assert [line for line, _ in details] == [8, 10, 12, 13, 14]
    assert {occ.detail for occ in parsed.swallowed} == {
        "empty_error_check", "blank_error_assignment", "ignored_returned_error",
    }
    # Else-if stays at the same depth; three nested ifs are one depth-3 occurrence each.
    assert [occ.line for occ in parsed.deep_if] == [22, 28]
    assert all(occ.detail == "depth=3" for occ in parsed.deep_if)
    assert parsed.imports[0].source == "fmt"
    assert parsed.imports[0].kind == "go_import"


def test_go_clean_file_has_no_occurrences_and_no_cycle_support():
    parsed = parse_file("clean.go", GO_CLEAN)
    assert parsed.swallowed == []
    assert parsed.deep_if == []
    assert "go" not in DEP_CYCLE_LANGUAGES
    files = {
        "pkg/a/a.go": 'package a\nimport "example.com/b"\n',
        "pkg/b/b.go": 'package b\nimport "example.com/a"\n',
    }
    parsed_files = {path: parse_file(path, text) for path, text in files.items()}
    signals = analyze_parsed_files(parsed_files, set(files))
    assert signals.cycles == []
    assert signals.cyclic_files == set()


JAVA_SAMPLE = '''package com.example.a;
import com.example.b.B;
import com.example.c.*;
import java.util.List;

public class A {
    void f(int x) {
        try { g(); } catch (Exception e) {
        }
        try { g(); } catch (Exception e) { /* comment */ }
        try { g(); } catch (Exception e) { log(e); }
        try (AutoCloseable c = open()) { g(); } catch (Exception e) {}
        if (x > 0) {
            if (x > 1) {
                if (x > 2) { return; }
            }
        } else if (x < 0) {
            if (x < -1) {
                if (x < -2) { return; }
            }
        }
    }
}
'''

JAVA_CLEAN = '''package com.example.a;
import java.util.List;

public class Clean {
    void f(int x) {
        try { g(); } catch (RuntimeException e) { log(e); }
        if (x > 0) {
            if (x > 1) { return; }
        }
    }
}
'''


def test_java_empty_catch_and_depth_boundary():
    parsed = parse_file("src/main/java/com/example/a/A.java", JAVA_SAMPLE)
    assert not parsed.syntactic_error
    assert [(occ.line, occ.detail) for occ in parsed.swallowed] == [
        (8, "empty_catch"), (10, "empty_catch"), (12, "empty_catch"),
    ]
    assert [occ.line for occ in parsed.deep_if] == [15, 19]
    imports = [(ref.source, ref.kind, ref.names) for ref in parsed.imports]
    assert imports == [
        ("com.example.b.B", "java_import", ()),
        ("com.example.c", "java_import", ("wildcard",)),
        ("java.util.List", "java_import", ()),
    ]
    clean = parse_file("src/main/java/com/example/a/Clean.java", JAVA_CLEAN)
    assert clean.swallowed == [] and clean.deep_if == []


JAVA_CATCH_KINDS = '''class CatchKinds {
    void empty() {
        try { a(); } catch (Exception e) {}
    }
    void commentOnly() {
        try { a(); } catch (Exception e) { /* ignore */ }
    }
    void logOnly() {
        try { a(); } catch (Exception e) { log(e); }
    }
    void printStackTraceOnly() {
        try { a(); } catch (Exception e) { e.printStackTrace(); }
    }
    void ret() {
        try { a(); } catch (Exception e) { return; }
    }
    void fallback() {
        try { a(); } catch (IOException e) { x = 1; }
    }
    void rethrowSame() {
        try { a(); } catch (Exception e) { throw e; }
    }
    void rethrowNew() throws Exception {
        try { a(); } catch (IOException e) { throw new RuntimeException(e); }
    }
    void narrowLog() {
        try { a(); } catch (IOException e) { log(e); }
    }
    void throwableEmpty() {
        try { a(); } catch (Throwable e) {}
    }
    void qualified() {
        try { a(); } catch (java.lang.RuntimeException e) { log(e); }
    }
    void multiBroad() {
        try { a(); } catch (IOException | java.lang.Exception e) { log(e); }
    }
    void multiNarrow() {
        try { a(); } catch (IOException | SQLException e) { log(e); }
    }
}
'''


def test_java_catch_not_rethrown_and_broad_catch():
    parsed = parse_file("src/main/java/com/example/a/CatchKinds.java", JAVA_CATCH_KINDS)
    assert not parsed.syntactic_error
    # Empty and comment-only catches stay swallowed_error; log(e) without
    # throw is not swallowed_error (existing rule unchanged).
    assert [occ.line for occ in parsed.swallowed] == [3, 6, 30]
    assert [occ.line for occ in parsed.caught_not_rethrown] == [
        3, 6, 9, 12, 15, 18, 27, 30, 33, 36, 39,
    ]
    assert [occ.line for occ in parsed.broad_catch] == [
        3, 6, 9, 12, 15, 21, 30, 33, 36,
    ]
    assert all(occ.detail == "no_throw" for occ in parsed.caught_not_rethrown)
    assert all(occ.detail == "broad_type" for occ in parsed.broad_catch)
    # The old "clean" fixture catches RuntimeException and logs without throw:
    # swallowed_error stays empty, both new Java kinds see it.
    clean = parse_file("src/main/java/com/example/a/Clean.java", JAVA_CLEAN)
    assert clean.swallowed == []
    assert [occ.line for occ in clean.caught_not_rethrown] == [6]
    assert [occ.line for occ in clean.broad_catch] == [6]
    js = parse_file("app.js", "try { run(); } catch (e) {}\n")
    assert js.caught_not_rethrown == [] and js.broad_catch == []


def test_java_package_cycle_and_clean_external_imports():
    files = {
        "src/main/java/com/example/a/A.java":
            "package com.example.a;\nimport com.example.b.B;\nclass A { B b; }\n",
        "src/main/java/com/example/b/B.java":
            "package com.example.b;\nimport com.example.a.A;\nclass B { A a; }\n",
        "src/main/java/com/example/c/C.java":
            "package com.example.c;\nimport java.util.List;\nclass C { List<String> x; }\n",
    }
    parsed = {path: parse_file(path, text) for path, text in files.items()}
    signals = analyze_parsed_files(parsed, set(files))
    assert len(signals.cycles) == 1
    assert set(signals.cycles[0]) == {
        "src/main/java/com/example/a/A.java",
        "src/main/java/com/example/b/B.java",
    }
    assert signals.external_imports == 1
    assert java_package_from_path("src/main/java/com/example/a/A.java") == "com.example.a"
    assert java_package_from_path("com/example/a/A.java") == "com.example.a"


def test_go_and_java_classification_and_language(cfg):
    assert language_of("x.go") == "go"
    assert language_of("x.java") == "java"
    assert classify_file(cfg, "acme/app", "internal/store/store.go").category == Category.OWN.value
    assert classify_file(cfg, "acme/app", "src/main/java/com/acme/A.java").category == Category.OWN.value
    assert classify_file(cfg, "acme/app", "internal/store/store_test.go").category == Category.TEST.value
    assert classify_file(cfg, "acme/app", "src/test/java/com/acme/ATest.java").category == Category.TEST.value
    assert classify_file(cfg, "acme/app", "src/main/java/com/acme/ApiTest.java").category == Category.TEST.value


GO_DEEP_FUNCTION = """func deep(value int) int {
    if value > 0 {
        if value > 1 {
            if value > 2 {
                return value
            }
        }
    }
    return 0
}
"""


def test_go_moved_function_is_not_new(cfg):
    conn, row = _bot_change(
        cfg, 951, "go",
        {
            "a.go": "package main\n\n" + GO_DEEP_FUNCTION + "\nfunc other() int { return 1 }\n",
            "b.go": "package main\n\nfunc placeholder() int { return 0 }\n",
        },
        {
            "a.go": "package main\n\nfunc other() int { return 1 }\n",
            "b.go": "package main\n\nfunc placeholder() int { return 0 }\n\n" + GO_DEEP_FUNCTION,
        },
    )
    assert row["new_deep_if"] == 1
    assert row["new_gross_deep_if"] == 0
    assert row["removed_deep_if"] == 0
    conn.close()


def test_java_moved_function_is_not_new(cfg):
    method = """    void deep(int value) {
        if (value > 0) {
            if (value > 1) {
                if (value > 2) {
                    return;
                }
            }
        }
    }
"""
    base = "class A {\n" + method + "    void other() {}\n}\n"
    conn, row = _bot_change(cfg, 952, "java",
                            {"src/main/java/A.java": base},
                            {"src/main/java/A.java": "class A {\n    void other() {}\n}\n",
                             "src/main/java/B.java": "class B {\n" + method + "}\n"})
    assert row["new_deep_if"] == 1
    assert row["new_gross_deep_if"] == 0
    assert row["removed_deep_if"] == 0
    conn.close()


def test_go_edit_in_place_is_touched_existing_and_new_line(cfg):
    base = """package main

func f(x int) error {
    if err := check(x); err != nil {
    }
    return nil
}

func check(x int) error { return nil }
"""
    after = base.replace("if err := check(x); err != nil {",
                         "if err := save(x); err != nil {")
    conn, row = _bot_change(cfg, 953, "go",
                            {"app.go": base}, {"app.go": after})
    assert row["new_swallowed"] == 1
    assert row["new_gross_swallowed"] == 0
    assert row["touched_existing_swallowed"] == 1
    conn.close()


def test_java_edit_in_place_is_touched_existing_and_new_line(cfg):
    base = """class App {
    void f(int x) {
        try { g(); } catch (RuntimeException e) {
        }
    }
}
"""
    after = base.replace("try { g(); }", "try { h(); }")
    conn, row = _bot_change(cfg, 954, "java",
                            {"src/main/java/App.java": base},
                            {"src/main/java/App.java": after})
    assert row["new_swallowed"] == 1
    assert row["new_gross_swallowed"] == 0
    assert row["touched_existing_swallowed"] == 1
    conn.close()
