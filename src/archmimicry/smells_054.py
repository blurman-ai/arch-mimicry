"""#054 broad, deterministic code-smell detectors for Python and TS/JS.

A smell here is a local, syntactic pattern with a named source in the #054
catalog (``docs/research/smell_catalog_054.md``): Fowler/refactoring.guru code
smells, Designite/Arcan design and architecture smells, linter rules (ruff,
pylint, ESLint and its plugins, SonarQube, PMD, Semgrep), framework
anti-patterns (React, Node, Django/FastAPI), test smells and security smells.

Everything is pattern matching over the syntax tree and the source text; no
model is called.  Each detector returns occurrences with a line, so a hit can
be looked at by eye later.

The registry is data: ``SPECS`` maps a smell id to its title, source and
languages.  Detectors fill a dict ``smell id -> [SmellHit, ...]``.
"""
from __future__ import annotations

import ast
import builtins
import io
import re
import tokenize
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from tree_sitter import Node

from .parsing import _parser_for


@dataclass(frozen=True)
class SmellHit:
    line: int
    detail: str = ""


@dataclass
class SmellResult:
    path: str
    language: str
    hits: dict[str, list[SmellHit]] = field(default_factory=dict)
    parse_error: str | None = None

    def counts(self) -> dict[str, int]:
        return {name: len(items) for name, items in sorted(self.hits.items())}


@dataclass(frozen=True)
class SmellSpec:
    title: str
    source: str
    languages: tuple[str, ...]


PY = ("python",)
TS = ("ts", "tsx", "js", "jsx")
BOTH = PY + TS

SPECS: dict[str, SmellSpec] = {
    # -- shape / size (Fowler bloaters, Designite, PMD design) -------------
    "long_method": SmellSpec(
        "Long Method (function over 60 lines)", "Fowler 1999; refactoring.guru; Designite; PMD Design", BOTH),
    "long_parameter_list": SmellSpec(
        "Long Parameter List (over 5 parameters)", "Fowler 1999; refactoring.guru; Designite", BOTH),
    "large_class": SmellSpec(
        "Large Class / God Class (over 20 methods or 300 lines)", "Fowler 1999; Designite; Arcan God Component", BOTH),
    "deep_nesting": SmellSpec(
        "Deep Nesting / Arrow Anti-Pattern (4+ control levels)", "SourceMaking Arrow Antipattern; ESLint max-depth; ruff C901", BOTH),
    "too_many_returns": SmellSpec(
        "Too Many Return Statements (over 5)", "PMD Design; ESLint max-statements", BOTH),
    "boolean_parameter": SmellSpec(
        "Boolean / Flag Parameter (2+ booleans)", "Fowler Flag Argument; flake8-boolean-trap FBT", BOTH),
    "data_class": SmellSpec(
        "Data Class (fields and trivial accessors only)", "Fowler 1999; refactoring.guru; Designite", PY),
    "feature_envy": SmellSpec(
        "Feature Envy (method touches one foreign object more than self)", "Fowler 1999; refactoring.guru", PY),

    # -- literals, naming, comments -----------------------------------------
    "magic_number": SmellSpec(
        "Magic Number (non-trivial numeric literal)", "Fowler; PMD; pylint R2004; Sonar S109", BOTH),
    "duplicate_string": SmellSpec(
        "Duplicate String Literal (same literal 3+ times in a file)", "PMD; Sonar S1192; pylint R0801 cousin", BOTH),
    "todo_comment": SmellSpec(
        "TODO / FIXME / XXX / HACK comment", "ruff TD; pylint W0511; ESLint no-warning-comments", BOTH),
    "commented_out_code": SmellSpec(
        "Commented-Out Code", "Fowler Comments; Sonar S125; ESLint no-commented-out-code cousin", BOTH),
    "shadowed_builtin": SmellSpec(
        "Shadowed Builtin (local list/dict/str/type/id/...)", "pylint W0622; ruff A001/A002; flake8-builtins", PY),
    "lambda_assignment": SmellSpec(
        "Lambda Assigned To A Name", "PEP 8 E731; ruff E731; pylint C3001 cousin", PY),

    # -- exceptions and error handling --------------------------------------
    "empty_catch": SmellSpec(
        "Empty Catch / Except (swallowed error)", "Fowler; Sonar S2486; PMD EmptyCatchBlock; eslint no-empty", BOTH),
    "broad_catch": SmellSpec(
        "Broad Catch (except Exception / bare except / catch any)", "ruff BLE001/E722; pylint W0703/W0702; Sonar S1181", BOTH),
    "raise_generic": SmellSpec(
        "Raise Generic Exception", "pylint W0719; ruff TRY002; Sonar S112", PY),
    "raise_without_from": SmellSpec(
        "Re-raise Loses The Cause (no `from`)", "ruff B904; pylint W0707", PY),

    # -- imports / modules ---------------------------------------------------
    "star_import": SmellSpec(
        "Wildcard Import", "PEP 8; ruff F403; pylint W0401; flake8-star-import", PY),
    "relative_import_deep": SmellSpec(
        "Deep Relative Import (3+ levels up)", "pylint R0402; ruff TID252 cousin", PY),
    "unused_import": SmellSpec(
        "Unused Import", "ruff F401; pylint W0611; ESLint no-unused-vars; TS noUnusedLocals", BOTH),
    "import_in_function": SmellSpec(
        "Import Inside Function", "pylint C0415; Sonar S3203 cousin", PY),
    "require_in_esm": SmellSpec(
        "require() Mixed Into An ES Module", "ESLint @typescript-eslint/no-require-imports; n/no-mixed-requires", TS),
    "sys_path_append": SmellSpec(
        "sys.path Manipulation", "ruff E402 cousin; Sonar S3042", PY),

    # -- state and mutability -----------------------------------------------
    "mutable_default_argument": SmellSpec(
        "Mutable Default Argument", "ruff B006; pylint W0102; flake8-bugbear", PY),
    "global_statement": SmellSpec(
        "Global Statement / Shared Mutable State", "pylint W0603; ruff PLW0603; Sonar S1192 cousin", PY),
    "direct_state_mutation": SmellSpec(
        "Direct State Mutation (this.state.x =, state.x =)", "React anti-pattern; eslint react/no-direct-mutation-state", TS),

    # -- conditions and comparisons -----------------------------------------
    "comparison_to_none": SmellSpec(
        "Comparison To None With ==", "PEP 8 E711; ruff E711; pycodestyle", PY),
    "type_comparison": SmellSpec(
        "Type Comparison (type(x) ==)", "ruff E721; pycodestyle", PY),
    "len_truth": SmellSpec(
        "len(x) Compared To Zero", "ruff PLC1802; Sonar S1155", PY),
    "else_after_return": SmellSpec(
        "Unnecessary Else After Return", "ruff RET505; pylint R1705; ESLint no-else-return", BOTH),
    "duplicate_branch": SmellSpec(
        "Identical If / Else Branches", "Sonar S1871; ESLint no-dupe-else-if cousin", BOTH),
    "repeated_condition": SmellSpec(
        "Repeated Condition In The Same File", "Designite Duplicate Condition; Sonar S1862 cousin", BOTH),
    "nested_ternary": SmellSpec(
        "Nested Ternary", "ESLint no-nested-ternary; Sonar S3358", BOTH),
    "loose_equality": SmellSpec(
        "Loose Equality (== / !=)", "ESLint eqeqeq; Sonar S1440", TS),
    "typeof_undefined": SmellSpec(
        "typeof x === 'undefined'", "ESLint no-undefined; TS strictNullChecks idiom", TS),
    "indexof_compare": SmellSpec(
        "indexOf(...) !== -1 Instead Of includes", "Sonar S4048 cousin; unicorn/prefer-includes", TS),
    "nan_comparison": SmellSpec(
        "x === NaN (always false)", "ESLint use-isnan; Sonar S2688", TS),
    "isnan_global": SmellSpec(
        "Global isNaN Instead Of Number.isNaN", "ESLint prefer-number-properties; unicorn/prefer-number-properties", TS),

    # -- control flow / async -----------------------------------------------
    "range_len_loop": SmellSpec(
        "for i in range(len(x))", "ruff C416 cousin; Sonar S1481 cousin", PY),
    "list_membership": SmellSpec(
        "Membership Test Against A List Literal", "ruff PLR6201; perflint", PY),
    "string_concat_in_loop": SmellSpec(
        "String Concatenation Inside A Loop", "Sonar S1643; PMD Performance", PY),
    "await_in_loop": SmellSpec(
        "await Inside A Loop (no-await-in-loop)", "ESLint no-await-in-loop; Sonar S4634", TS),
    "async_without_await": SmellSpec(
        "async Function Without await", "ESLint require-await; Sonar S1512", TS),
    "return_await": SmellSpec(
        "return await (redundant)", "ESLint no-return-await; Sonar S4324", TS),
    "promise_executor_async": SmellSpec(
        "Async Promise Executor", "ESLint no-async-promise-executor", TS),
    "foreach_async": SmellSpec(
        "forEach With An Async Callback", "ESLint no-misused-promises; Sonar S6673 cousin", TS),
    "floating_then": SmellSpec(
        ".then() Without catch Or await", "ESLint no-floating-promises; Node unhandled rejection", TS),

    # -- calls, resources, security -----------------------------------------
    "http_without_timeout": SmellSpec(
        "HTTP Call Without A Timeout / AbortSignal", "ESLint require-await cousin; Sonar S4830; requests timeouts", BOTH),
    "shell_injection": SmellSpec(
        "Shell Execution (os.system, subprocess shell=True, exec)", "ruff S605/S607; bandit B602/B605; Sonar S4721", BOTH),
    "eval_exec": SmellSpec(
        "eval / exec / new Function", "ruff S307; bandit B307; ESLint no-eval; Sonar S1523", BOTH),
    "unsafe_deserialization": SmellSpec(
        "Unsafe Deserialization (pickle / yaml.load)", "ruff S301/S506; bandit B301/B506; Sonar S2053", PY),
    "hardcoded_secret": SmellSpec(
        "Hard-Coded Secret / Credential", "Semgrep secrets; bandit B105; ESLint no-secrets; Sonar S2068", BOTH),
    "hardcoded_host": SmellSpec(
        "Hard-Coded Host / localhost / IP", "Sonar S1075; ESLint no-hardcoded-url cousin", BOTH),
    "debug_print": SmellSpec(
        "Debug Print In Production Code", "ruff T20; pylint W1515 cousin; ESLint no-console", BOTH),
    "open_without_encoding": SmellSpec(
        "open() Without encoding=", "ruff PLW1514; flake8-encodings; Sonar S1948 cousin", PY),
    "datetime_now_naive": SmellSpec(
        "Naive datetime.now() / utcnow()", "ruff DTZ005/DTZ003; flake8-datetimez", PY),
    "chdir_call": SmellSpec(
        "os.chdir (process-wide cwd change)", "Sonar S2672 cousin; pylint chdir-not-imported", PY),

    # -- framework / domain patterns ---------------------------------------
    "n_plus_one_query": SmellSpec(
        "Database Call Inside A Loop (N+1)", "Django/FastAPI anti-pattern; Sonar S4080 cousin", PY),
    "assert_in_production": SmellSpec(
        "assert In Production Code", "ruff S101; bandit B101; Sonar S3516 cousin", PY),
    "conditional_hook": SmellSpec(
        "Hook Called Conditionally", "eslint-plugin-react-hooks rules-of-hooks", TS),
    "useeffect_no_deps": SmellSpec(
        "useEffect Without Dependency Array", "eslint-plugin-react-hooks exhaustive-deps", TS),
    "index_as_key": SmellSpec(
        "Array Index As React key", "React anti-pattern; eslint react/no-array-index-key", TS),
    "missing_key_in_map": SmellSpec(
        ".map() JSX Without key", "React anti-pattern; eslint react/jsx-key", TS),
    "dangerous_html": SmellSpec(
        "Raw HTML Injection (innerHTML / dangerouslySetInnerHTML)", "ESLint react/no-danger; Sonar S6299", TS),
    "dom_query_in_component": SmellSpec(
        "document.querySelector In A React Component", "React anti-pattern; eslint react/no-find-dom-node cousin", TS),
    "click_without_key_handler": SmellSpec(
        "onClick Without Keyboard Handler / Role", "eslint-plugin-jsx-a11y click-events-have-key-events", TS),
    "img_without_alt": SmellSpec(
        "img Without alt", "eslint-plugin-jsx-a11y img-has-alt", TS),
    "anchor_without_href": SmellSpec(
        "Anchor Without href", "eslint-plugin-jsx-a11y anchor-is-valid", TS),
    "positive_tabindex": SmellSpec(
        "Positive tabIndex", "eslint-plugin-jsx-a11y tabindex-no-positive", TS),
    "switch_without_default": SmellSpec(
        "switch Without default", "ESLint default-case; Sonar S131", TS),
    "throw_string": SmellSpec(
        "throw A String Instead Of An Error", "ESLint no-throw-literal; Sonar S3696", TS),
    "json_clone": SmellSpec(
        "JSON.parse(JSON.stringify(x)) Deep Clone", "ESLint no-restricted-syntax idiom; Sonar S6325 cousin", TS),

    # -- type escapes --------------------------------------------------------
    "non_null_assertion": SmellSpec(
        "Non-Null Assertion x!", "@typescript-eslint/no-non-null-assertion", TS),
    "explicit_any": SmellSpec(
        "Explicit any", "@typescript-eslint/no-explicit-any", TS),
    "as_cast": SmellSpec(
        "Type Assertion as", "@typescript-eslint/consistent-type-assertions cousin", TS),
    "ts_ignore": SmellSpec(
        "@ts-ignore / @ts-nocheck", "@typescript-eslint/ban-ts-comment", TS),
    "var_declaration": SmellSpec(
        "var Declaration", "ESLint no-var; Sonar S3504", TS),

    # -- misc JS -------------------------------------------------------------
    "debugger_statement": SmellSpec(
        "debugger Statement", "ESLint no-debugger", TS),
    "alert_call": SmellSpec(
        "alert()", "ESLint no-alert", TS),
    "parseint_no_radix": SmellSpec(
        "parseInt Without Radix", "ESLint radix; Sonar S2791", TS),
    "array_constructor": SmellSpec(
        "new Array(n) / Array(n) Constructor", "ESLint no-array-constructor; Sonar S3834", TS),
    "delete_operator": SmellSpec(
        "delete Operator", "ESLint no-delete-var; Sonar S2870 cousin", TS),
    "arguments_usage": SmellSpec(
        "arguments Object", "ESLint prefer-rest-params; Sonar S3513", TS),
    "new_object": SmellSpec(
        "new Object() / new Array()", "ESLint no-new-object; Sonar S3834", TS),
}


# =====================================================================
# Python
# =====================================================================

PY_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
CONTROL_PY = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith, ast.Match)
MAGIC_ALLOWED = frozenset({0, 1, 2, -1, 10, 100, 1000, 60, 24, 3600, 0.5, 0.0, 1.0})
BUILTIN_NAMES = frozenset(dir(builtins))
SECRET_NAME = re.compile(
    r"(?i)(password|passwd|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|"
    r"private[_-]?key|auth[_-]?key|credential)")
HOST_RE = re.compile(
    r"(?i)^(?:https?://)?(?:localhost|127\.0\.0\.1|0\.0\.0\.0|10\.\d+\.\d+\.\d+|"
    r"192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)(?::\d+)?(?:/.*)?$")
CODE_COMMENT_RE = re.compile(
    r"^\s*(?:if|for|while|def|class|return|import|from|try|except|with|elif|else|"
    r"[A-Za-z_][\w.]*\s*(?:\(|=|\[))")
HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "head", "request"})
HTTP_OWNERS = frozenset({"requests", "httpx", "session", "client", "aiohttp"})
DB_CALL_TOKENS = frozenset({
    "filter", "exclude", "get", "all", "first", "last", "query", "execute",
    "fetchall", "fetchone", "find", "find_one", "insert", "update_one",
    "delete", "save", "commit", "refresh", "create", "aggregate", "count",
})
TEST_PATH_RE = re.compile(r"(?i)(^|/)(tests?|__tests__|specs?|conftest\.py|test_[^/]*\.py|[^/]*_test\.py)(/|$|\.)")


def _py_docstrings(tree: ast.AST) -> set[int]:
    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, *PY_FUNCTION)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) \
                    and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                out.add(id(body[0].value))
    return out


def _py_scope_walk(node: ast.AST):
    """Descendants of a function body, not entering nested functions/classes."""
    stack = list(ast.iter_child_nodes(node))
    while stack:
        item = stack.pop()
        yield item
        if isinstance(item, (*PY_FUNCTION, ast.ClassDef, ast.Lambda)):
            continue
        stack.extend(ast.iter_child_nodes(item))


def _py_returns(node: ast.AST) -> int:
    return sum(1 for item in _py_scope_walk(node) if isinstance(item, ast.Return))


def _py_max_depth(tree: ast.AST) -> dict[int, int]:
    depth_of: dict[int, int] = {}
    stack: list[tuple[ast.AST, int]] = [(tree, 0)]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, CONTROL_PY):
            depth += 1
            depth_of[id(node)] = max(depth_of.get(id(node), 0), depth)
        for child in ast.iter_child_nodes(node):
            stack.append((child, depth))
    return depth_of


CLI_SEGMENTS = frozenset({
    "scripts", "script", "bin", "cli", "tools", "tool", "examples", "example",
    "bench", "benches", "benchmarks", "benchmark", "devtools", "actions",
    ".github", "migrations", "migration",
})


def _is_test_path(path: str) -> bool:
    return bool(TEST_PATH_RE.search(path))


def _cli_path(path: str) -> bool:
    segments = {part.lower() for part in PurePosixPath(path).parts[:-1]}
    return bool(segments & CLI_SEGMENTS)


def _in_main_block(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    for ancestor in _py_ancestors(node, parents):
        if isinstance(ancestor, ast.If) and isinstance(ancestor.test, ast.Compare) \
                and isinstance(ancestor.test.left, ast.Name) \
                and ancestor.test.left.id == "__name__":
            return True
    return False


def _py_comments(source: str) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT:
                out.append((token.start[0], token.string))
    except (tokenize.TokenError, IndentationError):
        pass
    return out


def _py_data_class(node: ast.ClassDef) -> bool:
    methods = [item for item in node.body if isinstance(item, PY_FUNCTION)]
    fields = [item for item in node.body
              if isinstance(item, (ast.AnnAssign, ast.Assign))]
    if len(fields) < 2 or not methods:
        return False
    trivial = re.compile(r"^(__\w+__|get_\w+|set_\w+|to_\w+|from_\w+)$")
    for method in methods:
        if not trivial.match(method.name):
            return False
        for item in _py_scope_walk(method):
            if isinstance(item, (ast.If, ast.For, ast.While, ast.Try, ast.Return)):
                if isinstance(item, ast.Return):
                    return False
                return False
    return True


SECRET_NAME_SUFFIX = re.compile(
    r"(_name|_id|_ids|_columns?|_class|_method|_field|_type|_prefix|_url|_path|"
    r"_header|_key_id|_endpoint|_file|_dir|_env|_var|_label|_text|_message)$")


def _secret_name(name: str) -> bool:
    low = name.lower()
    if SECRET_NAME_SUFFIX.search(low):
        return False
    return bool(SECRET_NAME.search(low))


def _secret_value(text: str) -> bool:
    if len(text) < 12 or " " in text or "," in text:
        return False
    if not re.fullmatch(r"[A-Za-z0-9_\-+/=.]{12,}", text):
        return False
    if re.fullmatch(r"[0-9a-fA-F-]{16,}", text):  # uuid / hex id
        return False
    if not (re.search(r"\d", text) and re.search(r"[A-Za-z]", text)):
        return False
    low = text.lower()
    if any(word in low for word in (
            "changeme", "change-me", "placeholder", "example", "dummy",
            "not-needed", "your-", "xxx", "test", "sample")):
        return False
    return True


def _py_secret(node: ast.AST) -> str | None:
    if isinstance(node, ast.Assign):
        targets = [target for target in node.targets if isinstance(target, ast.Name)]
        value = node.value
    elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        targets = [node.target]
        value = node.value
    else:
        return None
    if not targets or value is None or not isinstance(value, ast.Constant) \
            or not isinstance(value.value, str):
        return None
    text = value.value
    if not _secret_value(text):
        return None
    for target in targets:
        if _secret_name(target.id):
            return f"{target.id}={text[:20]!r}"
    return None


def detect_python(path: str, source: str) -> SmellResult:
    result = SmellResult(path=path, language="python")
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        result.parse_error = f"SyntaxError: {exc.msg}"
        return result

    hits: dict[str, list[SmellHit]] = defaultdict(list)

    def add(name: str, line: int, detail: str = "") -> None:
        items = hits[name]
        if len(items) < 60:
            items.append(SmellHit(line=line, detail=detail))

    parents: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    depths = _py_max_depth(tree)
    docstrings = _py_docstrings(tree)
    test_file = _is_test_path(path)

    string_counter: Counter[str] = Counter()
    condition_counter: Counter[str] = Counter()
    imported: list[tuple[str, int, str]] = []  # (local name, line, module)
    used_names: set[str] = set()
    exported_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "__all__"
                for target in node.targets):
            for item in ast.walk(node.value):
                if isinstance(item, ast.Constant) and isinstance(item.value, str):
                    exported_names.add(item.value)
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name) \
                and node.target.id == "__all__":
            for item in ast.walk(node.value):
                if isinstance(item, ast.Constant) and isinstance(item.value, str):
                    exported_names.add(item.value)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            used_names.add(node.id)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and id(node) not in docstrings and len(node.value) >= 12:
            string_counter[node.value] += 1

    for node in ast.walk(tree):
        if isinstance(node, CONTROL_PY):
            depth = depths.get(id(node), 0)
            if depth >= 4:
                add("deep_nesting", node.lineno, f"depth={depth}")
        if isinstance(node, PY_FUNCTION):
            span = (node.end_lineno or node.lineno) - node.lineno + 1
            if span > 60:
                add("long_method", node.lineno, f"{node.name}: {span} lines")
            args = node.args
            params = [*args.posonlyargs, *args.args, *args.kwonlyargs]
            params = [item for item in params if item.arg not in ("self", "cls")]
            if len(params) + bool(args.vararg) + bool(args.kwarg) > 5:
                add("long_parameter_list", node.lineno, f"{node.name}: {len(params)}")
            returns = _py_returns(node)
            if returns > 5:
                add("too_many_returns", node.lineno, f"{node.name}: {returns}")
            booleans = 0
            for item in params:
                if isinstance(item.annotation, ast.Name) and item.annotation.id == "bool":
                    booleans += 1
            for default in [*args.defaults, *args.kw_defaults]:
                if isinstance(default, ast.Constant) and isinstance(default.value, bool):
                    booleans += 1
            if booleans >= 2:
                add("boolean_parameter", node.lineno, f"{node.name}: {booleans} bool")
            for item in ast.walk(node.args):
                if isinstance(item, (ast.List, ast.Dict, ast.Set)):
                    add("mutable_default_argument", getattr(item, "lineno", node.lineno))
            for item in _py_scope_walk(node):
                if isinstance(item, (ast.Import, ast.ImportFrom)):
                    add("import_in_function", item.lineno, node.name)
        elif isinstance(node, ast.ClassDef):
            span = (node.end_lineno or node.lineno) - node.lineno + 1
            methods = [item for item in node.body if isinstance(item, PY_FUNCTION)]
            if len(methods) > 20 or span > 300:
                add("large_class", node.lineno, f"{node.name}: {len(methods)} methods")
            if _py_data_class(node):
                add("data_class", node.lineno, node.name)
            for method in methods:
                positional = [*method.args.posonlyargs, *method.args.args]
                if not positional or positional[0].arg not in ("self",):
                    continue
                self_count = 0
                foreign: Counter[str] = Counter()
                for item in _py_scope_walk(method):
                    if isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name):
                        if item.value.id == "self":
                            self_count += 1
                        elif item.value.id not in BUILTIN_NAMES:
                            foreign[item.value.id] += 1
                if foreign:
                    name, count = foreign.most_common(1)[0]
                    if count >= 3 and count > self_count:
                        add("feature_envy", method.lineno,
                            f"{method.name}: {name}.{count} vs self.{self_count}")
        elif isinstance(node, ast.If):
            if node.orelse and ast.dump(ast.Module(body=node.body, type_ignores=[])) \
                    == ast.dump(ast.Module(body=node.orelse, type_ignores=[])):
                add("duplicate_branch", node.lineno)
            if node.orelse and node.body and isinstance(
                    node.body[-1], (ast.Return, ast.Raise, ast.Continue, ast.Break)):
                add("else_after_return", node.lineno)
            segment = ast.get_source_segment(source, node.test) or ""
            if len(segment) >= 25:
                condition_counter[segment] += 1
        elif isinstance(node, ast.IfExp):
            if any(isinstance(item, ast.IfExp)
                   for part in (node.test, node.body, node.orelse)
                   for item in ast.walk(part)):
                add("nested_ternary", node.lineno)
        elif isinstance(node, ast.Compare):
            for operator, comparator in zip(node.ops, node.comparators):
                if isinstance(operator, (ast.Eq, ast.NotEq)) \
                        and isinstance(comparator, ast.Constant) and comparator.value is None:
                    add("comparison_to_none", node.lineno)
                if isinstance(operator, (ast.Eq, ast.Is)) \
                        and isinstance(node.left, ast.Call) \
                        and isinstance(node.left.func, ast.Name) and node.left.func.id == "type":
                    add("type_comparison", node.lineno)
                if isinstance(operator, (ast.Gt, ast.GtE, ast.Eq, ast.NotEq)) \
                        and isinstance(node.left, ast.Call) \
                        and isinstance(node.left.func, ast.Name) and node.left.func.id == "len" \
                        and isinstance(comparator, ast.Constant) and comparator.value == 0:
                    add("len_truth", node.lineno)
                if isinstance(operator, ast.In) and isinstance(comparator, ast.List):
                    add("list_membership", node.lineno)
                if isinstance(comparator, ast.Constant) \
                        and isinstance(comparator.value, (int, float)) \
                        and not isinstance(comparator.value, bool) \
                        and comparator.value not in MAGIC_ALLOWED:
                    add("magic_number", node.lineno, str(comparator.value))
        elif isinstance(node, ast.BinOp):
            for side in (node.left, node.right):
                if isinstance(side, ast.Constant) and isinstance(side.value, (int, float)) \
                        and not isinstance(side.value, bool) \
                        and side.value not in MAGIC_ALLOWED:
                    add("magic_number", node.lineno, str(side.value))
        elif isinstance(node, ast.ExceptHandler):
            empty = not node.body or all(
                isinstance(item, ast.Pass) for item in node.body)
            if empty:
                add("empty_catch", node.lineno)
            if node.type is None:
                add("broad_catch", node.lineno, "bare")
            elif isinstance(node.type, ast.Name) and node.type.id in (
                    "Exception", "BaseException"):
                add("broad_catch", node.lineno, node.type.id)
        elif isinstance(node, ast.Raise):
            if isinstance(node.exc, ast.Call) and isinstance(node.exc.func, ast.Name) \
                    and node.exc.func.id in ("Exception", "BaseException"):
                add("raise_generic", node.lineno)
            if node.exc is not None and node.cause is None \
                    and any(isinstance(item, ast.ExceptHandler) for item in _py_ancestors(node, parents)):
                add("raise_without_from", node.lineno)
        elif isinstance(node, ast.ImportFrom):
            if any(alias.name == "*" for alias in node.names):
                add("star_import", node.lineno, node.module or "")
            if node.level >= 3:
                add("relative_import_deep", node.lineno, f"level={node.level}")
            for alias in node.names:
                if alias.name != "*" and alias.asname != alias.name:
                    imported.append((alias.asname or alias.name, node.lineno,
                                     node.module or "." * node.level))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname == alias.name:
                    continue
                imported.append((alias.asname or alias.name.split(".")[0],
                                 node.lineno, alias.name))
        elif isinstance(node, ast.Call):
            func = node.func
            owner = func.value.id if isinstance(func, ast.Attribute) \
                and isinstance(func.value, ast.Name) else None
            attr = func.attr if isinstance(func, ast.Attribute) else (
                func.id if isinstance(func, ast.Name) else None)
            keywords = {item.arg for item in node.keywords if item.arg}
            if owner in HTTP_OWNERS and attr in HTTP_METHODS and "timeout" not in keywords:
                add("http_without_timeout", node.lineno, f"{owner}.{attr}")
            if owner in ("subprocess",) and ("shell" in keywords or attr in ("getoutput", "getstatusoutput")):
                add("shell_injection", node.lineno, f"subprocess.{attr}")
            if owner in ("os",) and attr in ("system", "popen", "spawnl", "execv", "execvp"):
                add("shell_injection", node.lineno, f"os.{attr}")
            if attr in ("eval", "exec") and isinstance(func, ast.Name):
                add("eval_exec", node.lineno, attr)
            if owner in ("pickle", "marshal", "dill") and attr in ("load", "loads"):
                add("unsafe_deserialization", node.lineno, f"{owner}.{attr}")
            if owner == "yaml" and attr == "load":
                loader = next((item.value for item in node.keywords if item.arg == "Loader"), None)
                loader_name = getattr(loader, "attr", getattr(loader, "id", ""))
                if loader_name not in ("SafeLoader", "CSafeLoader"):
                    add("unsafe_deserialization", node.lineno, "yaml.load")
            if attr == "open" and isinstance(func, ast.Name):
                mode = None
                if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                    mode = node.args[1].value
                mode_kw = next((item.value for item in node.keywords if item.arg == "mode"), None)
                if isinstance(mode_kw, ast.Constant):
                    mode = mode_kw.value
                if "encoding" not in keywords and not (isinstance(mode, str) and "b" in mode):
                    add("open_without_encoding", node.lineno)
            if attr in ("now", "utcnow", "today") and owner == "datetime":
                add("datetime_now_naive", node.lineno, attr)
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Attribute) \
                    and func.value.attr == "path" and isinstance(func.value.value, ast.Name) \
                    and func.value.value.id == "sys" and func.attr in ("append", "insert"):
                add("sys_path_append", node.lineno)
            if owner == "os" and attr == "chdir":
                add("chdir_call", node.lineno)
            if attr == "print" and isinstance(func, ast.Name) and not test_file \
                    and not _cli_path(path) and not _in_main_block(node, parents):
                add("debug_print", node.lineno)
            if isinstance(func, ast.Attribute) and func.attr in DB_CALL_TOKENS:
                receiver = ast.unparse(func.value).lower()
                tokens = (
                    "objects", "session", "cursor", "queryset", "db", "conn",
                    "client", "repo", "collection", "redis", "mongo")
                if func.attr != "get":
                    tokens += ("query", "table", "model")
                dbish = any(token in receiver for token in tokens)
                if dbish:
                    for ancestor in _py_ancestors(node, parents):
                        if isinstance(ancestor, (ast.For, ast.AsyncFor, ast.While)):
                            add("n_plus_one_query", node.lineno, func.attr)
                            break
        elif isinstance(node, ast.For):
            if isinstance(node.iter, ast.Call) and isinstance(node.iter.func, ast.Name) \
                    and node.iter.func.id == "range" and len(node.iter.args) == 1 \
                    and isinstance(node.iter.args[0], ast.Call) \
                    and isinstance(node.iter.args[0].func, ast.Name) \
                    and node.iter.args[0].func.id == "len":
                add("range_len_loop", node.lineno)
            for item in node.body:
                for sub in ast.walk(item):
                    if isinstance(sub, ast.AugAssign) and isinstance(sub.op, ast.Add) \
                            and isinstance(sub.value, (ast.Constant, ast.JoinedStr)):
                        add("string_concat_in_loop", sub.lineno)
        elif isinstance(node, ast.Assign):
            if isinstance(node.value, ast.Lambda):
                add("lambda_assignment", node.lineno)
            secret = _py_secret(node)
            if secret:
                add("hardcoded_secret", node.lineno, secret)
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.value, ast.Lambda):
                add("lambda_assignment", node.lineno)
            secret = _py_secret(node)
            if secret:
                add("hardcoded_secret", node.lineno, secret)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if HOST_RE.match(node.value.strip()):
                add("hardcoded_host", getattr(node, "lineno", 0), node.value[:40])
        elif isinstance(node, ast.Global):
            add("global_statement", node.lineno, ",".join(node.names))
        elif isinstance(node, ast.Assert):
            if not test_file:
                add("assert_in_production", node.lineno)
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str) and id(node.value) not in docstrings:
            pass

    for comment_line, comment in _py_comments(source):
        if re.search(r"\b(TODO|FIXME|XXX|HACK)\b", comment):
            add("todo_comment", comment_line, comment[:80])
        elif CODE_COMMENT_RE.match(comment.lstrip("#").strip()) \
                and not comment.startswith("#!"):
            add("commented_out_code", comment_line, comment[:80])

    for text, count in string_counter.items():
        if count >= 3:
            add("duplicate_string", 0, f"{text[:40]!r} x{count}")
    for text, count in condition_counter.items():
        if count >= 2:
            add("repeated_condition", 0, f"{text[:60]!r} x{count}")
    for name, line, module in imported:
        if name == "*" or module == "__future__" or name in exported_names:
            continue
        if name not in used_names:
            add("unused_import", line, name)

    # Local names shadowing builtins (arguments and assignments).
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, PY_FUNCTION):
            args = node.args
            names = [item.arg for item in [*args.posonlyargs, *args.args, *args.kwonlyargs]]
        elif isinstance(node, ast.Assign):
            names = [target.id for target in node.targets if isinstance(target, ast.Name)]
        for name in names:
            if name in BUILTIN_NAMES and name not in ("id", "type", "input", "format",
                                                     "object", "open", "next", "all", "any",
                                                     "min", "max", "sum", "filter", "map"):
                add("shadowed_builtin", getattr(node, "lineno", 0), name)

    result.hits = dict(hits)
    return result


def _py_ancestors(node: ast.AST, parents: dict[ast.AST, ast.AST]):
    current = parents.get(node)
    while current is not None:
        yield current
        current = parents.get(current)


# =====================================================================
# TypeScript / JavaScript
# =====================================================================

TS_LANG = {
    "ts": "ts", "tsx": "tsx", "js": "js", "jsx": "jsx",
}
FUNCTION_NODES = frozenset({
    "function_declaration", "function_expression", "arrow_function",
    "method_definition", "generator_function", "generator_function_declaration",
})
CONTROL_NODES = frozenset({
    "if_statement", "for_statement", "for_in_statement", "while_statement",
    "do_statement", "switch_statement", "try_statement",
})
NUMBER_ALLOWED = frozenset({"0", "1", "2", "10", "100", "1000", "60", "24", "-1"})
JS_BUILTINS = frozenset({
    "Array", "Object", "String", "Number", "Boolean", "Date", "Math", "JSON",
    "Promise", "Map", "Set", "WeakMap", "WeakSet", "RegExp", "Error", "Symbol",
    "parseInt", "parseFloat", "isNaN", "isFinite", "eval", "Function",
})
REACT_ELEMENTS = frozenset({
    "div", "span", "p", "li", "ul", "ol", "section", "article", "header",
    "footer", "main", "nav", "aside", "form", "h1", "h2", "h3", "h4", "h5",
    "h6", "td", "tr", "table", "tbody", "label", "figure", "figcaption",
})
STATE_SETTER = re.compile(r"^set[A-Z]")


def _ts_text(node: Node, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", "replace")


def _ts_line(node: Node) -> int:
    return node.start_point[0] + 1


def _ts_field(node: Node, name: str) -> Node | None:
    return node.child_by_field_name(name)


def _ts_walk(node: Node):
    stack = [node]
    while stack:
        item = stack.pop()
        yield item
        stack.extend(reversed(item.children))


def _ts_parents(root: Node) -> dict[Node, Node]:
    parents: dict[Node, Node] = {}
    stack = [root]
    while stack:
        node = stack.pop()
        for child in node.children:
            parents[child] = node
            stack.append(child)
    return parents


def _ts_ancestors(node: Node, parents: dict[Node, Node], stop: frozenset[str] = frozenset()):
    current = parents.get(node)
    while current is not None:
        if current.type in stop:
            return
        yield current
        current = parents.get(current)


def _ts_scope_walk(node: Node):
    """Descendants of a function, not entering nested functions/classes."""
    stack = list(reversed(node.children))
    while stack:
        item = stack.pop()
        yield item
        if item.type in FUNCTION_NODES or item.type in ("class_declaration", "class"):
            continue
        stack.extend(reversed(item.children))


def _ts_call_name(node: Node, source: bytes) -> str:
    """Dotted callee name: console.log, axios.get, parseInt."""
    func = _ts_field(node, "function")
    if func is None:
        return ""
    text = _ts_text(func, source)
    return text.replace("?.", ".").strip()


def _ts_property(node: Node) -> str:
    prop = _ts_field(node, "property")
    return prop.text.decode("utf-8", "replace") if prop is not None else ""


def _ts_object_name(node: Node, source: bytes) -> str:
    obj = _ts_field(node, "object")
    if obj is None:
        return ""
    return _ts_text(obj, source).replace("?.", ".")


def _ts_function_name(node: Node, source: bytes) -> str:
    name = _ts_field(node, "name")
    if name is not None:
        return _ts_text(name, source)
    parent = node.parent
    if parent is not None and parent.type in ("variable_declarator", "pair"):
        key = _ts_field(parent, "name") or _ts_field(parent, "key")
        if key is not None:
            return _ts_text(key, source)
    return "<anonymous>"


def _ts_has_token(node: Node, token: str) -> bool:
    return any(child.type == token for child in node.children)


def detect_ts(path: str, source_text: str, language: str) -> SmellResult:
    result = SmellResult(path=path, language=language)
    source = source_text.encode("utf-8")
    try:
        tree = _parser_for(TS_LANG[language]).parse(source)
    except Exception as exc:  # pragma: no cover - parser failures
        result.parse_error = f"{type(exc).__name__}: {exc}"
        return result
    root = tree.root_node
    hits: dict[str, list[SmellHit]] = defaultdict(list)

    def add(name: str, node: Node, detail: str = "") -> None:
        items = hits[name]
        if len(items) < 60:
            items.append(SmellHit(line=_ts_line(node), detail=detail))

    parents = _ts_parents(root)
    depths: dict[int, int] = {}
    stack: list[tuple[Node, int]] = [(root, 0)]
    while stack:
        node, depth = stack.pop()
        if node.type in CONTROL_NODES:
            depth += 1
            depths[id(node)] = depth
        for child in node.children:
            stack.append((child, depth))

    string_counter: Counter[str] = Counter()
    condition_counter: Counter[str] = Counter()
    imported: list[tuple[str, Node]] = []
    used_names: set[str] = set()
    jsx_file = language in ("tsx", "jsx")
    test_file = _is_test_path(path)
    has_import = False

    for node in _ts_walk(root):
        kind = node.type
        if kind == "import_statement":
            has_import = True
            clause = next((child for child in node.children
                           if child.type == "import_clause"), None)
            if clause is not None:
                for child in clause.children:
                    if child.type == "identifier":  # default import
                        imported.append((_ts_text(child, source), child))
                    elif child.type == "namespace_import":
                        target = next((item for item in child.children
                                       if item.type == "identifier"), None)
                        if target is not None:
                            imported.append((_ts_text(target, source), target))
                    elif child.type == "named_imports":
                        for specifier in child.children:
                            if specifier.type != "import_specifier":
                                continue
                            name = _ts_field(specifier, "alias") \
                                or _ts_field(specifier, "name")
                            if name is not None:
                                imported.append((_ts_text(name, source), name))
        elif kind in ("identifier", "property_identifier", "type_identifier", "shorthand_property_identifier"):
            inside_import = False
            for ancestor in _ts_ancestors(node, parents):
                if ancestor.type == "import_statement":
                    inside_import = True
                    break
            if not inside_import:
                used_names.add(_ts_text(node, source))

    for node in _ts_walk(root):
        kind = node.type
        if kind in CONTROL_NODES:
            depth = depths.get(id(node), 0)
            if depth >= 4:
                add("deep_nesting", node, f"depth={depth}")
        if kind in FUNCTION_NODES:
            start, end = node.start_point[0], node.end_point[0]
            span = end - start + 1
            name = _ts_function_name(node, source)
            if span > 60:
                add("long_method", node, f"{name}: {span} lines")
            params = _ts_field(node, "parameters")
            if params is not None:
                named = [child for child in params.named_children
                         if child.type not in (",",)]
                if len(named) > 5:
                    add("long_parameter_list", node, f"{name}: {len(named)}")
                booleans = 0
                for child in _ts_walk(params):
                    text = _ts_text(child, source)
                    if child.type == "type_annotation" and "boolean" in text:
                        booleans += 1
                    elif child.type in ("true", "false"):
                        booleans += 1
                if booleans >= 2:
                    add("boolean_parameter", node, f"{name}: {booleans} bool")
            returns = sum(1 for child in _ts_scope_walk(node)
                          if child.type == "return_statement")
            if returns > 5:
                add("too_many_returns", node, f"{name}: {returns}")
            is_async = _ts_has_token(node, "async")
            if is_async:
                has_await = any(child.type == "await_expression"
                                for child in _ts_scope_walk(node))
                if not has_await:
                    add("async_without_await", node, name)
        elif kind in ("class_declaration", "class"):
            span = node.end_point[0] - node.start_point[0] + 1
            body = _ts_field(node, "body")
            methods = sum(1 for child in _ts_walk(body)
                          if child.type == "method_definition") if body is not None else 0
            if methods > 20 or span > 300:
                add("large_class", node, f"{methods} methods")
        elif kind == "if_statement":
            consequence = _ts_field(node, "consequence")
            alternative = _ts_field(node, "alternative")
            if consequence is not None and alternative is not None:
                alt_body = alternative
                if alt_body.type == "else_clause":
                    alt_body = next(
                        (child for child in alt_body.children
                         if child.type in ("statement_block", "if_statement")),
                        alt_body)
                if _ts_text(consequence, source) == _ts_text(alt_body, source):
                    add("duplicate_branch", node)
                text = _ts_text(consequence, source).rstrip()
                if text.endswith(("return;", "break;", "continue;")) or re.search(
                        r"(return|throw)\b[^;]*;\s*$", text):
                    add("else_after_return", node)
            condition = _ts_field(node, "condition")
            if condition is not None:
                text = _ts_text(condition, source)
                if len(text) >= 25:
                    condition_counter[text] += 1
        elif kind == "ternary_expression":
            if any(child.type == "ternary_expression" for child in _ts_walk(node)
                   if child is not node):
                add("nested_ternary", node)
        elif kind == "binary_expression":
            operator = next((child.type for child in node.children
                             if child.type in ("==", "!=", "===", "!==")), "")
            if operator in ("==", "!="):
                add("loose_equality", node, operator)
            left = _ts_field(node, "left")
            right = _ts_field(node, "right")
            if left is not None and right is not None:
                left_text = _ts_text(left, source)
                right_text = _ts_text(right, source)
                if operator in ("===", "==", "!==", "!=") and "NaN" in (left_text, right_text):
                    add("nan_comparison", node)
                if operator in ("===", "==") and left_text.startswith("typeof ") \
                        and "undefined" in right_text:
                    add("typeof_undefined", node)
                if operator in ("!==", "!=") and left.type == "call_expression":
                    callee = _ts_field(left, "function")
                    if callee is not None and _ts_property(callee) == "indexOf" \
                            and right_text in ("-1", "0"):
                        add("indexof_compare", node)
                for side in (left, right):
                    if side.type == "number" and _ts_text(side, source) not in NUMBER_ALLOWED:
                        add("magic_number", side, _ts_text(side, source))
        elif kind == "number":
            parent = parents.get(node)
            if parent is not None and parent.type == "binary_expression" \
                    and _ts_text(node, source) not in NUMBER_ALLOWED:
                add("magic_number", node, _ts_text(node, source))
        elif kind == "unary_expression":
            if _ts_has_token(node, "delete"):
                add("delete_operator", node)
        elif kind == "non_null_expression":
            add("non_null_assertion", node)
        elif kind == "as_expression":
            text = _ts_text(node, source)
            if " as unknown as " in text:
                add("as_cast", node, "double assertion")
        elif kind == "predefined_type" and _ts_text(node, source) == "any":
            add("explicit_any", node)
        elif kind == "variable_declaration":
            add("var_declaration", node)
        elif kind == "debugger_statement":
            add("debugger_statement", node)
        elif kind == "catch_clause":
            body = _ts_field(node, "body")
            if body is not None and not any(child.type not in ("{", "}") for child in body.children):
                add("empty_catch", node)
            parameter = _ts_field(node, "parameter")
            if parameter is not None and "any" in _ts_text(parameter, source):
                add("broad_catch", node, "any")
        elif kind == "throw_statement":
            argument = next((child for child in node.children
                             if child.type in ("string", "template_string")), None)
            if argument is not None:
                add("throw_string", node)
        elif kind == "return_statement":
            if any(child.type == "await_expression" for child in node.children):
                add("return_await", node)
        elif kind == "await_expression":
            for ancestor in _ts_ancestors(node, parents, FUNCTION_NODES):
                if ancestor.type in ("for_statement", "for_in_statement", "while_statement",
                                     "do_statement"):
                    add("await_in_loop", node)
                    break
        elif kind == "call_expression":
            callee = _ts_field(node, "function")
            name = _ts_call_name(node, source)
            arguments = _ts_field(node, "arguments")
            arg_nodes = list(arguments.named_children) if arguments is not None else []
            if callee is not None and callee.type == "identifier" and name in ("alert",):
                add("alert_call", node)
            if name in ("eval", "Function"):
                add("eval_exec", node, name)
            if name == "parseInt" and len(arg_nodes) == 1:
                add("parseint_no_radix", node)
            if name == "isNaN":
                add("isnan_global", node)
            if name == "require" and has_import:
                add("require_in_esm", node)
            if (name == "console.log" or name == "console.debug") \
                    and not _cli_path(path):
                add("debug_print", node, name)
            if callee is not None and callee.type == "member_expression":
                prop = _ts_property(callee)
                owner = _ts_object_name(callee, source)
                if prop == "forEach":
                    for argument in arg_nodes:
                        if argument.type in ("arrow_function", "function_expression") \
                                and _ts_has_token(argument, "async"):
                            add("foreach_async", node)
                if prop in ("then",) and parents.get(node) is not None \
                        and parents[node].type == "expression_statement":
                    chain = _ts_text(node, source)
                    if ".catch(" not in chain:
                        add("floating_then", node)
                if prop == "filter" and owner in ("Array", "Object"):
                    pass
                if prop == "querySelector" or prop == "querySelectorAll" \
                        or prop == "getElementById":
                    if jsx_file and owner.startswith("document"):
                        add("dom_query_in_component", node, prop)
                if prop in ("innerHTML", "outerHTML"):
                    add("dangerous_html", node, prop)
            if name == "useEffect":
                if len(arg_nodes) == 1:
                    add("useeffect_no_deps", node)
            if name == "JSON.parse" and arg_nodes and arg_nodes[0].type == "call_expression" \
                    and _ts_call_name(arg_nodes[0], source) == "JSON.stringify":
                add("json_clone", node)
            if name.startswith("axios") or name == "axios":
                if not any("timeout" in _ts_text(item, source) for item in arg_nodes):
                    add("http_without_timeout", node, name)
            if name == "fetch":
                if not any("signal" in _ts_text(item, source)
                           or "AbortSignal" in _ts_text(item, source)
                           for item in arg_nodes):
                    add("http_without_timeout", node, name)
            if name in ("exec", "execSync", "spawnSync") or (
                    name.startswith("child_process.") and name.split(".")[-1] in ("exec", "execSync")):
                add("shell_injection", node, name)
            if callee is not None and callee.type == "identifier" \
                    and re.match(r"^use[A-Z]", name):
                for ancestor in _ts_ancestors(node, parents, FUNCTION_NODES):
                    if ancestor.type in ("if_statement", "for_statement", "for_in_statement",
                                         "while_statement", "ternary_expression",
                                         "switch_statement"):
                        add("conditional_hook", node, name)
                        break
            if name == "new Function" or (
                    callee is not None and callee.type == "new_expression"):
                pass
        elif kind == "new_expression":
            constructor = _ts_field(node, "constructor")
            args = _ts_field(node, "arguments")
            arg_nodes = list(args.named_children) if args is not None else []
            ctor = _ts_text(constructor, source) if constructor is not None else ""
            if ctor == "Promise" and any(item.type in ("arrow_function", "function_expression")
                                        and _ts_has_token(item, "async")
                                        for item in arg_nodes):
                add("promise_executor_async", node)
            if ctor == "Array":
                if not arg_nodes:
                    add("new_object", node, "new Array()")
                elif len(arg_nodes) == 1 and arg_nodes[0].type == "number":
                    add("array_constructor", node)
            if ctor == "Object" and not arg_nodes:
                add("new_object", node, "new Object()")
            if ctor == "Function":
                add("eval_exec", node, "new Function")
        elif kind == "assignment_expression":
            left = _ts_field(node, "left")
            if left is not None:
                left_text = _ts_text(left, source)
                if left.type == "member_expression":
                    prop = _ts_property(left)
                    if prop in ("innerHTML", "outerHTML"):
                        add("dangerous_html", node, prop)
                if re.search(r"\.state\.\w+", left_text):
                    for ancestor in _ts_ancestors(node, parents):
                        if ancestor.type in FUNCTION_NODES:
                            if ancestor.type == "method_definition" \
                                    and _ts_function_name(ancestor, source) != "constructor":
                                add("direct_state_mutation", node, left_text[:60])
                            break
        elif kind == "variable_declarator":
            name = _ts_field(node, "name")
            value = _ts_field(node, "value")
            if name is not None and value is not None and value.type == "string":
                name_text = _ts_text(name, source)
                text = _ts_text(value, source).strip("'\"`")
                if _secret_name(name_text) and _secret_value(text):
                    add("hardcoded_secret", node, f"{name_text}={text[:20]!r}")
        elif kind == "pair":
            key = _ts_field(node, "key")
            value = _ts_field(node, "value")
            if key is not None and value is not None and value.type == "string":
                key_text = _ts_text(key, source).strip("'\"")
                text = _ts_text(value, source).strip("'\"`")
                if _secret_name(key_text) and _secret_value(text):
                    add("hardcoded_secret", node, f"{key_text}={text[:20]!r}")
        elif kind == "string":
            text = _ts_text(node, source).strip("'\"`")
            inside_import = any(ancestor.type == "import_statement"
                                for ancestor in _ts_ancestors(node, parents))
            if len(text) >= 12 and not inside_import:
                string_counter[text] += 1
            if HOST_RE.match(text.strip()):
                add("hardcoded_host", node, text[:40])
        elif kind == "comment":
            text = _ts_text(node, source)
            if re.search(r"\b(TODO|FIXME|XXX|HACK)\b", text):
                add("todo_comment", node, text[:80])
            elif CODE_COMMENT_RE.match(re.sub(r"^//+", "", text).strip()):
                add("commented_out_code", node, text[:80])
            if re.search(r"@ts-(ignore|nocheck)", text):
                add("ts_ignore", node, text.strip()[:40])
        elif kind == "arguments":
            if any(_ts_text(child, source) == "arguments" for child in node.named_children):
                add("arguments_usage", node)
        elif kind == "identifier" and _ts_text(node, source) == "arguments":
            parent = parents.get(node)
            if parent is not None and parent.type not in ("member_expression", "property_identifier"):
                add("arguments_usage", node)
        elif kind == "switch_statement":
            body = _ts_field(node, "body") or next(
                (child for child in node.children if child.type == "switch_body"), None)
            if body is not None and not any(child.type == "switch_default"
                                            for child in body.children):
                add("switch_without_default", node)
        elif kind in ("jsx_opening_element", "jsx_self_closing_element"):
            tag_node = _ts_field(node, "name")
            tag = _ts_text(tag_node, source) if tag_node is not None else ""
            attributes = [child for child in node.children if child.type == "jsx_attribute"]
            props = {}
            for attribute in attributes:
                prop = next((child for child in attribute.children
                             if child.type == "property_identifier"), None)
                if prop is not None:
                    props[_ts_text(prop, source)] = attribute
            if "dangerouslySetInnerHTML" in props:
                add("dangerous_html", props["dangerouslySetInnerHTML"], "jsx")
            if tag == "img" and "alt" not in props:
                add("img_without_alt", node)
            if tag == "a" and "href" not in props:
                add("anchor_without_href", node)
            if "tabIndex" in props:
                text = _ts_text(props["tabIndex"], source)
                match = re.search(r"tabIndex\s*=\s*[\"'{]*\s*(\d+)", text)
                if match and int(match.group(1)) > 0:
                    add("positive_tabindex", props["tabIndex"])
            if "onClick" in props and "onKeyDown" not in props \
                    and "onKeyUp" not in props and "onKeyPress" not in props \
                    and "role" not in props and "tabIndex" not in props \
                    and tag in REACT_ELEMENTS:
                add("click_without_key_handler", props["onClick"], tag)
            if "key" in props:
                text = _ts_text(props["key"], source)
                if re.search(r"key\s*=\s*\{\s*(i|idx|index)\s*\}", text) \
                        or re.search(r"key\s*=\s*\{\s*(i|idx|index)\s*[+\-*]", text):
                    add("index_as_key", props["key"], text[:40])

    # .map() JSX without key: check the opening element returned by the callback.
    for node in _ts_walk(root):
        if node.type != "call_expression":
            continue
        callee = _ts_field(node, "function")
        if callee is None or callee.type != "member_expression" or _ts_property(callee) != "map":
            continue
        arguments = _ts_field(node, "arguments")
        if arguments is None or not arguments.named_children:
            continue
        callback = arguments.named_children[0]
        if callback.type not in ("arrow_function", "function_expression"):
            continue
        jsx = [item for item in _ts_walk(callback)
               if item.type in ("jsx_element", "jsx_self_closing_element")]
        if not jsx:
            continue
        opening = jsx[0]
        if opening.type == "jsx_element":
            opening = next((child for child in opening.children
                            if child.type == "jsx_opening_element"), opening)
        has_key = any(child.type == "jsx_attribute"
                      and any(prop.type == "property_identifier"
                              and _ts_text(prop, source) == "key"
                              for prop in child.children)
                      for child in opening.children)
        if not has_key:
            add("missing_key_in_map", node)

    for text, count in string_counter.items():
        if count >= 3:
            add("duplicate_string", root, f"{text[:40]!r} x{count}")
    for text, count in condition_counter.items():
        if count >= 2:
            add("repeated_condition", root, f"{text[:60]!r} x{count}")
    for name, node in imported:
        if name not in used_names:
            add("unused_import", node, name)

    result.hits = dict(hits)
    return result


# =====================================================================
# Entry point
# =====================================================================

def detect(path: str, text: str) -> SmellResult:
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".py":
        return detect_python(path, text)
    if suffix in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"):
        language = {"ts": "ts", "tsx": "tsx", "js": "js", "jsx": "jsx",
                    "mjs": "js", "cjs": "js", "mts": "ts", "cts": "ts"}[suffix[1:]]
        return detect_ts(path, text, language)
    return SmellResult(path=path, language="other")
