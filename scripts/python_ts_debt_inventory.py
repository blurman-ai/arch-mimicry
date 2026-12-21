#!/usr/bin/env python3
"""#031 inventory of Python and TypeScript/JS dirt candidates.

This is a candidate inventory, not a detector. Frozen wave-1 kinds are not
changed. Config files missing from sparse checkouts are read from git HEAD.

Subcommands:
  rules   local checker configs of wave-1 model repositories
  head    HEAD frequencies of candidate signs
  all     rules, then head
"""
from __future__ import annotations

import argparse
import ast
import csv
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Iterable

from tree_sitter import Language, Parser
import tree_sitter_javascript
import tree_sitter_typescript

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from archmimicry.owncode import (  # noqa: E402
    BUILD_SEGMENTS,
    DOCS_SEGMENTS,
    EXAMPLE_SEGMENTS,
    TEST_SEGMENTS,
    VENDOR_SEGMENTS,
)

CANONICAL = ROOT / "data/samples/wave1_commit_samples_canonical_overrides_2026-12-20.csv"
CLONES = Path("/home/localadm/projects/arch-mimicry/data/corpora/wave1/data/cache/repos")
DEFAULT_OUT = ROOT / "tmp/031_inventory"

LANG_TS = Language(tree_sitter_typescript.language_typescript())
LANG_TSX = Language(tree_sitter_typescript.language_tsx())
LANG_JS = Language(tree_sitter_javascript.language())

TS_EXTS = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}
SKIP_SEGS = (
    VENDOR_SEGMENTS | BUILD_SEGMENTS | TEST_SEGMENTS | EXAMPLE_SEGMENTS | DOCS_SEGMENTS
    | {".git", "venv", ".venv"}
)
LOG_NAMES = frozenset({
    "debug", "info", "warning", "warn", "error", "exception", "critical", "log",
    "logger", "logging",
})
MUTABLE_DEFAULT_TYPES = (ast.List, ast.Dict, ast.Set)
TRAILING_COMMA = re.compile(r",\s*([}\]])")
TSCONFIG_NAME = re.compile(r"(^|/)tsconfig[^/]*\.json$")
ESLINT_NAME = re.compile(
    r"(^|/)(eslint\.config\.[^/]+|\.eslintrc(\.[^/]+)?)$"
)
PY_CONFIG_NAME = re.compile(
    r"(^|/)(pyproject\.toml|setup\.cfg|ruff\.toml|\.ruff\.toml|"
    r"mypy\.ini|\.mypy\.ini|pyrightconfig\.json|tox\.ini|setup\.py)$"
)
RULE_OFF = re.compile(
    r"""['"]?(?:@typescript-eslint/)?(no-explicit-any|ban-ts-comment|"""
    r"""no-floating-promises|no-non-null-assertion|no-empty)['"]?\s*:\s*"""
    r"""(?:['"]off['"]|0|\[\s*(?:['"]off['"]|0))""",
    re.I,
)


def model_repos(lang_group: str) -> list[str]:
    repos: set[str] = set()
    with CANONICAL.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row["lang_group"] != lang_group:
                continue
            if row["attribution_role"] != "direct_agent":
                continue
            if float(row["touched_loc"] or 0) <= 0:
                continue
            repos.add(row["repo_id"])
    return sorted(repos)


def git_text(repo: Path, args: list[str], timeout: int = 60) -> str:
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


def git_tree(repo: Path) -> list[str]:
    out = git_text(repo, ["ls-tree", "-r", "--name-only", "HEAD"], timeout=120)
    return [line for line in out.splitlines() if line]


def git_show(repo: Path, path: str) -> str | None:
    disk = repo / path
    if disk.is_file():
        try:
            return disk.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    try:
        return git_text(repo, ["show", f"HEAD:{path}"], timeout=60)
    except (RuntimeError, subprocess.TimeoutExpired):
        return None


def strip_jsonc(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    escape = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in "\r\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i = min(n, i + 2)
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def loads_jsonc(text: str) -> Any:
    stripped = TRAILING_COMMA.sub(r"\1", strip_jsonc(text))
    return json.loads(stripped)


def skip_source(rel: str, suffixes: set[str]) -> bool:
    path = rel.replace("\\", "/")
    parts = path.split("/")
    base = parts[-1]
    suffix = Path(base).suffix.lower()
    if suffix not in suffixes:
        return True
    if base.endswith(".d.ts") or base.endswith(".min.js"):
        return True
    if any(seg in SKIP_SEGS for seg in parts[:-1]):
        return True
    if base.startswith("test_") or ".test." in base or ".spec." in base:
        return True
    if base.endswith(("_test.py", "_test.js", "_test.ts")):
        return True
    return False


def disk_sources(repo: Path, suffixes: set[str]) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = [d for d in dirnames if d not in SKIP_SEGS and d != ".git"]
        rel_dir = os.path.relpath(dirpath, repo)
        for name in filenames:
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            if skip_source(rel, suffixes):
                continue
            out.append(Path(dirpath) / name)
    return out


def flag_in_text(text: str, needle: str) -> bool:
    return needle.lower() in text.lower()


def parse_tsconfig(text: str) -> dict[str, Any]:
    try:
        data = loads_jsonc(text)
    except (json.JSONDecodeError, ValueError):
        return {"parse_ok": False}
    if not isinstance(data, dict):
        return {"parse_ok": False}
    opts = data.get("compilerOptions") or {}
    if not isinstance(opts, dict):
        opts = {}
    extends = data.get("extends")
    return {
        "parse_ok": True,
        "extends": extends if isinstance(extends, str) else None,
        "strict": opts.get("strict") is True,
        "noImplicitAny": opts.get("noImplicitAny") is True,
        "strictNullChecks": opts.get("strictNullChecks") is True,
        "allowJs": opts.get("allowJs") is True,
        "checkJs": opts.get("checkJs") is True,
    }


def merge_tsconfig(base: dict[str, Any], child: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in child.items():
        if key == "extends":
            continue
        if value is True or key not in out:
            out[key] = value
    return out


def resolve_tsconfig(
    repo: Path, path: str, cache: dict[str, dict[str, Any]], seen: set[str]
) -> dict[str, Any]:
    if path in cache:
        return cache[path]
    if path in seen:
        return {"parse_ok": False, "cycle": True}
    seen.add(path)
    text = git_show(repo, path)
    if text is None:
        result = {"parse_ok": False, "missing": True}
        cache[path] = result
        return result
    parsed = parse_tsconfig(text)
    extends = parsed.get("extends")
    if parsed.get("parse_ok") and isinstance(extends, str) and not extends.startswith("@"):
        parent = str((Path(path).parent / extends).as_posix())
        if not parent.endswith(".json"):
            parent = parent + ".json"
        parent = str(Path(parent))
        parent_parsed = resolve_tsconfig(repo, parent, cache, seen)
        if parent_parsed.get("parse_ok"):
            parsed = merge_tsconfig(parent_parsed, parsed)
    cache[path] = parsed
    return parsed


def eslint_flags(text: str) -> dict[str, bool]:
    low = text.lower()
    return {
        "eslint_recommended": (
            "eslint:recommended" in low
            or "js.configs.recommended" in low
            or "@eslint/js" in low
        ),
        "tseslint_recommended": (
            "plugin:@typescript-eslint/recommended" in low
            or "tseslint.configs.recommended" in low
            or "typescript-eslint/recommended" in low
        ),
        "tseslint_type_checked": (
            "recommended-type-checked" in low
            or "recommendedtypechecked" in low
            or "strict-type-checked" in low
            or "stricttypechecked" in low
        ),
        "tseslint_strict": (
            "plugin:@typescript-eslint/strict" in low
            or "tseslint.configs.strict" in low
        ),
        "rule_no_explicit_any": "no-explicit-any" in low,
        "rule_ban_ts_comment": "ban-ts-comment" in low,
        "rule_no_floating_promises": "no-floating-promises" in low,
        "rule_no_non_null_assertion": "no-non-null-assertion" in low,
        "rule_no_empty": "no-empty" in low,
        "turns_off_candidate_rule": bool(RULE_OFF.search(text)),
    }


def package_flags(text: str) -> dict[str, bool]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = {}
    blob = text.lower()
    eslint_cfg = data.get("eslintConfig") if isinstance(data, dict) else None
    extra = json.dumps(eslint_cfg).lower() if eslint_cfg is not None else ""
    blob = blob + "\n" + extra
    return {
        "has_typescript": "\"typescript\"" in blob,
        "has_typescript_eslint": "typescript-eslint" in blob,
        "has_eslint": "\"eslint\"" in blob,
        "eslintconfig_recommended": "recommended" in extra,
    }


def python_config_flags(path: str, text: str) -> dict[str, bool]:
    low = text.lower()
    name = Path(path).name.lower()
    typed = (
        "disallow_untyped_defs" in low and "true" in low.split("disallow_untyped_defs", 1)[1][:40]
    ) or (
        "disallow_incomplete_defs" in low
        and "true" in low.split("disallow_incomplete_defs", 1)[1][:40]
    )
    strict = bool(re.search(r"(?m)^\s*strict\s*=\s*true\s*$", text, re.I)) or (
        '"strict": true' in low or "'strict': true" in low
    )
    pyright_strict = "typecheckingmode" in low and "strict" in low
    ann = bool(re.search(r"\bANN\b|\bANN00[0-9]\b|\bANN2[0-9]{2}\b", text))
    ruff = name in {"ruff.toml", ".ruff.toml"} or "[tool.ruff" in low or "ruff" in low
    mypy = "mypy" in low or name in {"mypy.ini", ".mypy.ini"}
    pyright = "pyright" in low or name == "pyrightconfig.json"
    return {
        "typed_defs": typed or (name in {"mypy.ini", ".mypy.ini"} and strict) or pyright_strict,
        "mypy_or_pyright": mypy or pyright,
        "ruff": ruff,
        "selects_ann": ann,
        "strict_flag": strict or pyright_strict,
    }


def scan_rules_repo(repo_id: str, lang_group: str) -> dict[str, Any]:
    repo = CLONES / repo_id
    row: dict[str, Any] = {
        "repo_id": repo_id,
        "lang_group": lang_group,
        "clone_present": repo.is_dir(),
        "tree_ok": False,
        "error": None,
    }
    if not repo.is_dir():
        row["error"] = "clone_missing"
        return row
    try:
        tree = git_tree(repo)
        row["tree_ok"] = True
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        row["error"] = f"ls_tree:{exc}"
        return row

    if lang_group == "ts_js":
        tsconfigs = [p for p in tree if TSCONFIG_NAME.search(p)]
        eslint = [p for p in tree if ESLINT_NAME.search(p)]
        packages = [p for p in tree if p == "package.json" or p.endswith("/package.json")]
        disk_ts = sum(1 for p in tsconfigs if (repo / p).is_file())
        row.update({
            "tree_tsconfig": len(tsconfigs),
            "disk_tsconfig": disk_ts,
            "tree_eslint": len(eslint),
            "disk_eslint": sum(1 for p in eslint if (repo / p).is_file()),
            "tree_package_json": len(packages),
            "ts_files_tree": sum(1 for p in tree if p.endswith((".ts", ".tsx"))),
            "js_files_tree": sum(1 for p in tree if p.endswith((".js", ".jsx", ".mjs", ".cjs"))),
        })
        merged = {
            "strict": False,
            "noImplicitAny": False,
            "strictNullChecks": False,
            "allowJs": False,
            "checkJs": False,
            "parse_ok": False,
        }
        parse_fail = 0
        missing_blob = 0
        cache: dict[str, dict[str, Any]] = {}
        for path in tsconfigs:
            parsed = resolve_tsconfig(repo, path, cache, set())
            if parsed.get("missing"):
                missing_blob += 1
                continue
            if not parsed.get("parse_ok"):
                parse_fail += 1
                continue
            merged["parse_ok"] = True
            for key in ("strict", "noImplicitAny", "strictNullChecks", "allowJs", "checkJs"):
                merged[key] = merged[key] or bool(parsed.get(key))
        row["tsconfig_parse_fail"] = parse_fail
        row["tsconfig_missing_blob"] = missing_blob
        row.update({f"ts_{k}": v for k, v in merged.items()})

        eflags = Counter()
        eslint_read = 0
        for path in eslint[:20]:
            text = git_show(repo, path)
            if text is None:
                continue
            eslint_read += 1
            for key, value in eslint_flags(text).items():
                if value:
                    eflags[key] += 1
        row["eslint_read"] = eslint_read
        for key in (
            "eslint_recommended", "tseslint_recommended", "tseslint_type_checked",
            "tseslint_strict", "rule_no_explicit_any", "rule_ban_ts_comment",
            "rule_no_floating_promises", "rule_no_non_null_assertion", "rule_no_empty",
            "turns_off_candidate_rule",
        ):
            row[key] = eflags[key] > 0

        pkg_flags = Counter()
        pkg_read = 0
        for path in packages[:30]:
            text = git_show(repo, path)
            if text is None:
                continue
            pkg_read += 1
            for key, value in package_flags(text).items():
                if value:
                    pkg_flags[key] += 1
        row["package_read"] = pkg_read
        for key in (
            "has_typescript", "has_typescript_eslint", "has_eslint",
            "eslintconfig_recommended",
        ):
            row[key] = pkg_flags[key] > 0
        row["requires_typed"] = bool(
            row.get("ts_strict") or row.get("ts_noImplicitAny")
            or row.get("tseslint_recommended") or row.get("rule_no_explicit_any")
        )
        return row

    configs = [p for p in tree if PY_CONFIG_NAME.search(p)]
    disk_cfg = sum(1 for p in configs if (repo / p).is_file())
    row.update({
        "tree_py_config": len(configs),
        "disk_py_config": disk_cfg,
        "tree_mypy_ini": sum(1 for p in configs if Path(p).name.lower() in {"mypy.ini", ".mypy.ini"}),
        "disk_mypy_ini": sum(
            1 for p in configs
            if Path(p).name.lower() in {"mypy.ini", ".mypy.ini"} and (repo / p).is_file()
        ),
        "tree_pyrightconfig": sum(1 for p in configs if Path(p).name == "pyrightconfig.json"),
        "disk_pyrightconfig": sum(
            1 for p in configs if Path(p).name == "pyrightconfig.json" and (repo / p).is_file()
        ),
        "py_files_tree": sum(1 for p in tree if p.endswith(".py")),
    })
    flags = Counter()
    read_ok = 0
    missing_blob = 0
    for path in configs:
        text = git_show(repo, path)
        if text is None:
            missing_blob += 1
            continue
        read_ok += 1
        for key, value in python_config_flags(path, text).items():
            if value:
                flags[key] += 1
    row["py_config_read"] = read_ok
    row["py_config_missing_blob"] = missing_blob
    for key in ("typed_defs", "mypy_or_pyright", "ruff", "selects_ann", "strict_flag"):
        row[key] = flags[key] > 0
    row["requires_typed"] = bool(row["typed_defs"] or row["selects_ann"])
    return row


def _exc_name(node: ast.AST | None) -> str | None:
    if node is None:
        return None
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Tuple):
        names = [_exc_name(elt) for elt in node.elts]
        return ",".join(n for n in names if n)
    return None


def _is_mutable_default(node: ast.AST) -> bool:
    if isinstance(node, MUTABLE_DEFAULT_TYPES):
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return node.func.id in {"list", "dict", "set"}
    return False


def _handler_logs(handler: ast.ExceptHandler) -> bool:
    for child in ast.walk(handler):
        if isinstance(child, ast.Call):
            func = child.func
            if isinstance(func, ast.Name) and func.id in LOG_NAMES:
                return True
            if isinstance(func, ast.Attribute) and func.attr in LOG_NAMES:
                return True
        if isinstance(child, ast.Raise):
            return True
    return False


def _is_empty_handler(handler: ast.ExceptHandler) -> bool:
    body = [
        stmt for stmt in handler.body
        if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)
                and isinstance(stmt.value.value, str))
    ]
    if not body:
        return True
    return len(body) == 1 and isinstance(body[0], ast.Pass)


def _public_func(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return not node.name.startswith("_")


def _missing_ann(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    args = list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs)
    if node.args.vararg:
        args.append(node.args.vararg)
    if node.args.kwarg:
        args.append(node.args.kwarg)
    typed_args = [a for a in args if a.arg not in {"self", "cls"}]
    if any(a.annotation is None for a in typed_args):
        return True
    return node.returns is None


def scan_python_file(text: str) -> tuple[Counter, int]:
    counts: Counter = Counter()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return counts, 1
    counts["files"] = 1
    with_open_ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.With):
            for item in node.items:
                for child in ast.walk(item.context_expr):
                    if isinstance(child, ast.Call):
                        with_open_ids.add(id(child))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if _public_func(node):
                counts["public_func"] += 1
                if _missing_ann(node):
                    counts["untyped_public"] += 1
            defaults = list(node.args.defaults) + [
                d for d in node.args.kw_defaults if d is not None
            ]
            if any(_is_mutable_default(d) for d in defaults):
                counts["mutable_default"] += 1
        if isinstance(node, ast.ExceptHandler):
            counts["except"] += 1
            name = _exc_name(node.type)
            empty = _is_empty_handler(node)
            if node.type is None:
                counts["bare_except"] += 1
            if empty:
                counts["empty_except"] += 1
            broad = name in {"Exception", "BaseException"} or (
                name is not None and ("Exception" in name.split(",") or "BaseException" in name.split(","))
            )
            if broad:
                counts["broad_except"] += 1
                if empty:
                    counts["broad_empty"] += 1
                if not _handler_logs(node):
                    counts["broad_no_raise_no_log"] += 1
            returns_default = any(
                isinstance(stmt, ast.Return) and stmt.value is not None
                and not isinstance(stmt.value, ast.Name)
                for stmt in node.body
            ) or any(
                isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Constant)
                for stmt in node.body
            )
            if returns_default and not any(isinstance(stmt, ast.Raise) for stmt in node.body):
                counts["except_return_default"] += 1
        if isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names):
            counts["star_import"] += 1
        if isinstance(node, ast.Global):
            counts["global"] += 1
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in {"eval", "exec"}:
                counts["eval_exec"] += 1
            if isinstance(func, ast.Name) and func.id == "open":
                counts["open"] += 1
                if id(node) not in with_open_ids:
                    counts["open_without_with"] += 1
            if isinstance(func, ast.Attribute) and func.attr == "get" and len(node.args) >= 2:
                counts["get_default"] += 1
            if isinstance(func, ast.Name) and func.id == "getattr" and len(node.args) >= 3:
                counts["getattr_default"] += 1
            if isinstance(func, ast.Attribute) and func.attr in {
                "get", "post", "put", "patch", "delete", "request", "urlopen",
            }:
                owner = func.value
                owner_name = owner.id if isinstance(owner, ast.Name) else (
                    owner.attr if isinstance(owner, ast.Attribute) else ""
                )
                if owner_name in {"requests", "httpx", "request", "urllib"}:
                    has_timeout = any(kw.arg == "timeout" for kw in node.keywords)
                    if not has_timeout:
                        counts["call_without_timeout"] += 1
            if isinstance(func, ast.Attribute) and func.attr == "getenv":
                counts["env_read"] += 1
            if isinstance(func, ast.Name) and func.id == "getenv":
                counts["env_read"] += 1
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or) and len(node.values) >= 2:
            counts["or_default"] += 1
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in {"now", "utcnow"}:
                counts["clock_now"] += 1
            if (
                isinstance(node.func.value, ast.Name)
                and node.func.value.id == "time"
                and node.func.attr == "time"
            ):
                counts["clock_now"] += 1
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute):
            if node.value.attr == "environ":
                counts["env_read"] += 1
    return counts, 0


def _parser_for(path: str) -> Parser:
    suffix = Path(path).suffix.lower()
    if suffix == ".tsx":
        return Parser(LANG_TSX)
    if suffix == ".ts":
        return Parser(LANG_TS)
    return Parser(LANG_JS)


def _text(node, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _is_empty_catch_body(body) -> bool:
    substantive = [
        ch for ch in body.named_children
        if ch.type not in ("comment", "line_comment", "block_comment", "empty_statement")
    ]
    return not substantive


def _catch_returns_fallback(body, source: bytes) -> str | None:
    substantive = [
        ch for ch in body.named_children
        if ch.type not in ("comment", "line_comment", "block_comment", "empty_statement")
    ]
    if len(substantive) != 1:
        return None
    stmt = substantive[0]
    text = _text(stmt, source).strip()
    if stmt.type != "return_statement":
        return None
    compact = re.sub(r"\s+", "", text)
    if compact in {"returnnull;", "returnnull", "returnundefined;", "returnundefined"}:
        return "catch_return_null"
    if compact.startswith("return") and compact not in {"return;", "return"}:
        return "catch_return_value"
    return None


def _arrow_fallback(node, source: bytes) -> str | None:
    if node.type != "arrow_function":
        return None
    body = node.child_by_field_name("body")
    if body is None:
        return None
    text = re.sub(r"\s+", "", _text(body, source))
    if body.type == "statement_block":
        inner = [
            ch for ch in body.named_children
            if ch.type not in ("comment", "line_comment", "block_comment")
        ]
        if not inner:
            return "promise_catch_empty"
        if len(inner) == 1 and inner[0].type == "return_statement":
            ret = re.sub(r"\s+", "", _text(inner[0], source))
            if ret in {"returnnull;", "returnnull", "returnundefined;", "returnundefined"}:
                return "promise_catch_null"
        return None
    if text in {"null", "undefined", "{}", "[]", "false", "0", "''", '""'}:
        return "promise_catch_null"
    return None


def scan_ts_file(path: str, text: str) -> tuple[Counter, int]:
    counts: Counter = Counter()
    source = text.encode("utf-8", errors="replace")
    parser = _parser_for(path)
    tree = parser.parse(source)
    parse_fail = 1 if tree.root_node.has_error else 0
    counts["files"] = 1
    suffix = Path(path).suffix.lower()
    is_js = suffix in {".js", ".jsx", ".mjs", ".cjs"}
    if is_js:
        counts["js_files"] = 1

    def visit(node) -> None:
        kind = node.type
        if kind == "catch_clause":
            counts["catch"] += 1
            body = node.child_by_field_name("body")
            if body is None:
                for child in node.named_children:
                    if child.type == "statement_block":
                        body = child
                        break
            if body is not None:
                if _is_empty_catch_body(body):
                    counts["empty_catch"] += 1
                fallback = _catch_returns_fallback(body, source)
                if fallback:
                    counts[fallback] += 1
        if kind == "predefined_type" and _text(node, source) == "any":
            counts["explicit_any"] += 1
        if kind in {"as_expression", "type_assertion", "satisfies_expression"}:
            counts["as_assertion"] += 1
            left = node.child_by_field_name("expression") or (
                node.named_children[0] if node.named_children else None
            )
            left_text = _text(left, source) if left is not None else ""
            if ".json(" in left_text or "JSON.parse" in left_text:
                counts["as_on_external"] += 1
        if kind == "non_null_expression":
            counts["non_null_assertion"] += 1
        if kind in {"comment", "line_comment", "block_comment"}:
            ctext = _text(node, source)
            if "@ts-ignore" in ctext:
                counts["ts_ignore"] += 1
            if "@ts-nocheck" in ctext:
                counts["ts_nocheck"] += 1
            if "@ts-expect-error" in ctext:
                counts["ts_expect_error"] += 1
        if kind == "call_expression":
            fn = node.child_by_field_name("function")
            args = node.child_by_field_name("arguments")
            if fn is not None and fn.type == "member_expression":
                prop = fn.child_by_field_name("property")
                if prop is not None and _text(prop, source) == "catch" and args is not None:
                    named = [ch for ch in args.named_children]
                    if named:
                        label = _arrow_fallback(named[0], source)
                        if label:
                            counts[label] += 1
                        elif named[0].type == "arrow_function":
                            counts["promise_catch_handler"] += 1
            if fn is not None and _text(fn, source) in {"fetch"}:
                arg_text = _text(args, source) if args is not None else ""
                if "signal" not in arg_text and "timeout" not in arg_text:
                    counts["fetch_without_deadline"] += 1
        if kind == "ternary_expression":
            pass
        if kind == "binary_expression":
            op = None
            for child in node.children:
                if child.type in {"??", "||"}:
                    op = child.type
                    break
            if op == "??":
                counts["nullish_default"] += 1
            elif op == "||":
                counts["or_default"] += 1
        if kind == "member_expression":
            obj = node.child_by_field_name("object")
            prop = node.child_by_field_name("property")
            if obj is not None and prop is not None:
                if _text(obj, source) == "process" and _text(prop, source) == "env":
                    counts["env_read"] += 1
        if kind == "subscript_expression":
            obj = node.child_by_field_name("object")
            if obj is not None and _text(obj, source) in {"process.env"}:
                counts["env_read"] += 1
        if is_js and kind in {"function_declaration", "method_definition", "function"}:
            counts["js_function"] += 1
            has_type = any(
                ch.type in {"type_annotation", "type_parameters"}
                for ch in node.children
            )
            if not has_type:
                counts["js_untyped_function"] += 1

    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        visit(node)
        stack.extend(reversed(node.children))
    if "@ts-ignore" in text:
        counts["ts_ignore_text"] = text.count("@ts-ignore")
    if "Date.now(" in text or "new Date(" in text:
        counts["clock_now"] += text.count("Date.now(") + text.count("new Date(")
    if "Math.random(" in text:
        counts["math_random"] += text.count("Math.random(")
    return counts, parse_fail


def scan_head_repo(repo_id: str, lang_group: str) -> dict[str, Any]:
    repo = CLONES / repo_id
    row: dict[str, Any] = {"repo_id": repo_id, "lang_group": lang_group, "error": None}
    if not repo.is_dir():
        row["error"] = "clone_missing"
        return row
    suffixes = {".py"} if lang_group == "python" else TS_EXTS
    files = disk_sources(repo, suffixes)
    totals: Counter = Counter()
    parse_fail = 0
    examples: dict[str, str] = {}
    for path in files:
        rel = str(path.relative_to(repo))
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            parse_fail += 1
            continue
        try:
            if lang_group == "python":
                counts, failed = scan_python_file(text)
            else:
                counts, failed = scan_ts_file(rel, text)
        except Exception:
            parse_fail += 1
            continue
        parse_fail += failed
        totals.update(counts)
        for key, value in counts.items():
            if value and key not in examples and key not in {"files", "public_func", "js_files", "js_function"}:
                examples[key] = rel
    row["files"] = totals.get("files", 0)
    row["parse_fail"] = parse_fail
    row["counts"] = dict(totals)
    row["examples"] = examples
    return row


def run_pool(fn, jobs: list[tuple], workers: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if workers <= 1:
        for job in jobs:
            rows.append(fn(*job))
        return rows
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(fn, *job) for job in jobs]
        for fut in as_completed(futs):
            rows.append(fut.result())
    rows.sort(key=lambda r: (r.get("lang_group", ""), r.get("repo_id", "")))
    return rows


def summarize_rules(rows: list[dict[str, Any]], lang_group: str) -> dict[str, Any]:
    ok = [r for r in rows if r.get("tree_ok")]
    summary: dict[str, Any] = {
        "lang_group": lang_group,
        "repos": len(rows),
        "tree_ok": len(ok),
        "errors": dict(Counter(r.get("error") or "ok" for r in rows)),
    }
    if lang_group == "ts_js":
        keys_sum = [
            "tree_tsconfig", "disk_tsconfig", "tree_eslint", "disk_eslint",
            "tsconfig_parse_fail", "tsconfig_missing_blob",
        ]
        keys_any = [
            "ts_strict", "ts_noImplicitAny", "ts_strictNullChecks", "ts_allowJs",
            "ts_checkJs", "eslint_recommended", "tseslint_recommended",
            "tseslint_type_checked", "tseslint_strict", "rule_no_explicit_any",
            "rule_ban_ts_comment", "rule_no_floating_promises",
            "rule_no_non_null_assertion", "has_typescript", "has_typescript_eslint",
            "has_eslint", "requires_typed", "turns_off_candidate_rule",
        ]
        for key in keys_sum:
            summary[key] = sum(int(r.get(key) or 0) for r in ok)
        summary["repos_with_tree_tsconfig"] = sum(1 for r in ok if r.get("tree_tsconfig"))
        summary["repos_with_disk_tsconfig"] = sum(1 for r in ok if r.get("disk_tsconfig"))
        summary["repos_with_tree_eslint"] = sum(1 for r in ok if r.get("tree_eslint"))
        for key in keys_any:
            summary[f"repos_{key}"] = sum(1 for r in ok if r.get(key))
        summary["repos_tsconfig_unread"] = sum(
            1 for r in ok if r.get("tree_tsconfig") and not r.get("ts_parse_ok")
        )
    else:
        for key in (
            "tree_py_config", "disk_py_config", "tree_mypy_ini", "disk_mypy_ini",
            "tree_pyrightconfig", "disk_pyrightconfig", "py_config_read",
            "py_config_missing_blob",
        ):
            summary[key] = sum(int(r.get(key) or 0) for r in ok)
        for key in (
            "typed_defs", "mypy_or_pyright", "ruff", "selects_ann", "strict_flag",
            "requires_typed",
        ):
            summary[f"repos_{key}"] = sum(1 for r in ok if r.get(key))
        summary["repos_with_tree_config"] = sum(1 for r in ok if r.get("tree_py_config"))
        summary["repos_disk_config_lt_tree"] = sum(
            1 for r in ok if int(r.get("disk_py_config") or 0) < int(r.get("tree_py_config") or 0)
        )
    return summary


def summarize_head(rows: list[dict[str, Any]], lang_group: str) -> dict[str, Any]:
    ok = [r for r in rows if not r.get("error")]
    totals: Counter = Counter()
    repos_with: Counter = Counter()
    examples: dict[str, str] = {}
    files = 0
    parse_fail = 0
    for row in ok:
        files += int(row.get("files") or 0)
        parse_fail += int(row.get("parse_fail") or 0)
        counts = row.get("counts") or {}
        for key, value in counts.items():
            totals[key] += int(value)
            if value:
                repos_with[key] += 1
        for key, path in (row.get("examples") or {}).items():
            examples.setdefault(key, f"{row['repo_id']}:{path}")
    return {
        "lang_group": lang_group,
        "repos": len(rows),
        "repos_ok": len(ok),
        "files": files,
        "parse_fail": parse_fail,
        "totals": dict(totals),
        "repos_with": dict(repos_with),
        "examples": examples,
        "errors": dict(Counter(r.get("error") or "ok" for r in rows)),
    }


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def cmd_rules(args: argparse.Namespace) -> None:
    out = Path(args.out)
    for lang in ("python", "ts_js"):
        jobs = [(repo_id, lang) for repo_id in model_repos(lang)]
        print(f"rules {lang} repos {len(jobs)}", flush=True)
        rows = run_pool(scan_rules_repo, jobs, args.workers)
        write_json(out / f"rules_{lang}.json", rows)
        summary = summarize_rules(rows, lang)
        write_json(out / f"rules_{lang}_summary.json", summary)
        print(json.dumps(summary, ensure_ascii=False), flush=True)


def cmd_head(args: argparse.Namespace) -> None:
    out = Path(args.out)
    langs = ("python", "ts_js") if args.lang == "both" else (args.lang,)
    for lang in langs:
        jobs = [(repo_id, lang) for repo_id in model_repos(lang)]
        print(f"head {lang} repos {len(jobs)}", flush=True)
        rows = run_pool(scan_head_repo, jobs, args.workers)
        write_json(out / f"head_{lang}.json", rows)
        summary = summarize_head(rows, lang)
        write_json(out / f"head_{lang}_summary.json", summary)
        print(json.dumps({
            "lang_group": lang,
            "repos_ok": summary["repos_ok"],
            "files": summary["files"],
            "parse_fail": summary["parse_fail"],
            "totals": summary["totals"],
            "repos_with": summary["repos_with"],
        }, ensure_ascii=False), flush=True)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("rules", "head", "all"))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--lang", choices=("python", "ts_js", "both"), default="both")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.command in {"rules", "all"}:
        cmd_rules(args)
    if args.command in {"head", "all"}:
        cmd_head(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
