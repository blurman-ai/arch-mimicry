"""#031 extra dirt kinds for Python and TypeScript/JS.

Wave-1 KINDS stay swallowed_error, deep_if and dep_cycle. These kinds are
separate occurrence lists. Empty except/catch stay swallowed_error.
"""
from __future__ import annotations

import ast
import re
from pathlib import PurePosixPath

from tree_sitter import Node

from .parsing import (
    Occurrence,
    ParsedFile,
    _ast_shape,
    _fingerprint,
    _parent_map,
    _parser_for,
    _text,
    _treesitter_shape,
)

PYTHON_KINDS = (
    "bare_except",
    "broad_except_silent",
    "mutable_default",
    "untyped_public",
    "read_default",
    "call_without_deadline",
    "env_in_rule",
)
TS_KINDS = (
    "caught_hidden",
    "explicit_any",
    "as_on_external",
    "non_null_assertion",
    "ts_ignore",
    "read_default",
    "call_without_deadline",
    "env_in_rule",
)
COMMON_KINDS = (
    "read_default",
    "call_without_deadline",
    "env_in_rule",
)
PYTHON_ONLY_KINDS = (
    "bare_except",
    "broad_except_silent",
    "mutable_default",
    "untyped_public",
)
TS_ONLY_KINDS = (
    "caught_hidden",
    "explicit_any",
    "as_on_external",
    "non_null_assertion",
    "ts_ignore",
)

LOG_NAMES = frozenset({
    "debug", "info", "warning", "warn", "error", "exception", "critical", "log",
    "logger", "logging",
})
HTTP_METHODS = frozenset({
    "get", "post", "put", "patch", "delete", "request", "head",
})
HTTP_OWNERS = frozenset({"requests", "httpx"})
SETTINGS_NAMES = frozenset({
    "settings.py", "config.py", "conf.py", "settings.ts", "config.ts",
    "env.ts", "environment.ts",
})
SETTINGS_SEGS = frozenset({"settings", "config", "conf"})
TS_LANGS = frozenset({"ts", "tsx", "js", "jsx"})
FALLBACK_COMPACT = frozenset({
    "returnnull;", "returnnull", "returnundefined;", "returnundefined",
    "return{};", "return{}", "return[];", "return[]", "returnfalse;",
    "returnfalse", "return0;", "return0", "return'';", "return\"\";",
    "return``;",
})
PROMISE_FALLBACK = frozenset({
    "null", "undefined", "{}", "[]", "false", "0", "''", '""', "``",
})
TS_COMMENT_TYPES = frozenset({"comment", "line_comment", "block_comment"})
_TS_FAILURE = re.compile(
    r"\bthrow\b|\bconsole\.(?:error|warn|log)\s*\(|"
    r"\b(?:log|logger)\s*\.\s*(?:error|warn|exception)\s*\(|"
    r"\bstatus\s*\(|ResponseEntity|HttpStatus",
)


def extra_of(parsed: ParsedFile, kind: str) -> list[Occurrence]:
    if kind == "caught_hidden":
        return parsed.caught_hidden
    return parsed.extra.get(kind, [])


def attach_extra_kinds(parsed: ParsedFile, text: str) -> None:
    if parsed.parse_error:
        return
    if parsed.language == "python":
        _attach_python(parsed, text)
        return
    if parsed.language in TS_LANGS:
        _attach_ts(parsed, text)


def _append(parsed: ParsedFile, kind: str, occ: Occurrence) -> None:
    parsed.extra.setdefault(kind, []).append(occ)


def _occ(
    language: str, kind: str, line: int, end_line: int, detail: str,
    shape: str, block_line: int, block_end_line: int,
) -> Occurrence:
    return Occurrence(
        line=line, end_line=end_line, detail=detail,
        fingerprint=_fingerprint(language, kind, shape),
        block_line=block_line, block_end_line=block_end_line, shape=shape,
    )


def _is_settings_path(path: str) -> bool:
    posix = PurePosixPath(path)
    if posix.name.lower() in SETTINGS_NAMES:
        return True
    return any(part.lower() in SETTINGS_SEGS for part in posix.parts[:-1])


# ----------------------------------------------------------------- Python

def _attach_python(parsed: ParsedFile, text: str) -> None:
    try:
        tree = ast.parse(text, filename=parsed.path)
    except SyntaxError:
        return
    parents = _parent_map(tree)
    skip_env = _is_settings_path(parsed.path)
    for node in ast.walk(tree):
        _python_node(parsed, node, parents, skip_env)


def _python_node(
    parsed: ParsedFile, node: ast.AST, parents: dict[ast.AST, ast.AST],
    skip_env: bool,
) -> None:
    if isinstance(node, ast.ExceptHandler):
        _python_except(parsed, node, parents)
    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        _python_function(parsed, node)
    elif isinstance(node, ast.Call):
        _python_call(parsed, node, skip_env)
    elif isinstance(node, ast.Subscript) and not skip_env:
        _python_environ_subscript(parsed, node)


def _python_except(
    parsed: ParsedFile, node: ast.ExceptHandler,
    parents: dict[ast.AST, ast.AST],
) -> None:
    block = _python_try_block(node, parents)
    shape = _ast_shape(block)
    line = node.lineno
    end = node.end_lineno or line
    if node.type is None:
        _append(parsed, "bare_except", _occ(
            "python", "bare_except", line, end, "bare_except", shape,
            block.lineno, block.end_lineno or block.lineno,
        ))
    if _is_broad_except(node) and not _handler_logs_or_raises(node):
        _append(parsed, "broad_except_silent", _occ(
            "python", "broad_except_silent", line, end, "silent", shape,
            block.lineno, block.end_lineno or block.lineno,
        ))
    if _except_returns_value(node):
        _append(parsed, "read_default", _occ(
            "python", "read_default", line, end, "except_return", shape,
            block.lineno, block.end_lineno or block.lineno,
        ))


def _python_try_block(
    node: ast.ExceptHandler, parents: dict[ast.AST, ast.AST],
) -> ast.AST:
    block: ast.AST = node
    while block in parents and not isinstance(block, (ast.Try, ast.TryStar)):
        block = parents[block]
    return block


def _exc_names(node: ast.AST | None) -> tuple[str, ...]:
    if node is None:
        return ()
    if isinstance(node, ast.Name):
        return (node.id,)
    if isinstance(node, ast.Attribute):
        return (node.attr,)
    if isinstance(node, ast.Tuple):
        names: list[str] = []
        for elt in node.elts:
            names.extend(_exc_names(elt))
        return tuple(names)
    return ()


def _is_broad_except(node: ast.ExceptHandler) -> bool:
    return any(name in {"Exception", "BaseException"} for name in _exc_names(node.type))


def _handler_logs_or_raises(handler: ast.ExceptHandler) -> bool:
    for child in ast.walk(handler):
        if isinstance(child, ast.Raise):
            return True
        if isinstance(child, ast.Call) and _call_is_log(child):
            return True
    return False


def _call_is_log(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id in LOG_NAMES
    if isinstance(func, ast.Attribute):
        return func.attr in LOG_NAMES
    return False


def _except_returns_value(handler: ast.ExceptHandler) -> bool:
    if any(isinstance(stmt, ast.Raise) for stmt in handler.body):
        return False
    return any(
        isinstance(stmt, ast.Return) and stmt.value is not None
        for stmt in handler.body
    )


def _python_function(
    parsed: ParsedFile, node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> None:
    shape = _ast_shape(node)
    end = node.end_lineno or node.lineno
    defaults = list(node.args.defaults) + [
        item for item in node.args.kw_defaults if item is not None
    ]
    if any(_is_mutable_default(item) for item in defaults):
        _append(parsed, "mutable_default", _occ(
            "python", "mutable_default", node.lineno, end, node.name, shape,
            node.lineno, end,
        ))
    if not node.name.startswith("_") and _missing_ann(node):
        _append(parsed, "untyped_public", _occ(
            "python", "untyped_public", node.lineno, end, node.name, shape,
            node.lineno, end,
        ))


def _is_mutable_default(node: ast.AST) -> bool:
    if isinstance(node, (ast.List, ast.Dict, ast.Set)):
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return node.func.id in {"list", "dict", "set"}
    return False


def _missing_ann(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    args = list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs)
    if node.args.vararg:
        args.append(node.args.vararg)
    if node.args.kwarg:
        args.append(node.args.kwarg)
    typed_args = [item for item in args if item.arg not in {"self", "cls"}]
    if any(item.annotation is None for item in typed_args):
        return True
    return node.returns is None


def _python_call(parsed: ParsedFile, node: ast.Call, skip_env: bool) -> None:
    shape = _ast_shape(node)
    line = node.lineno
    end = node.end_lineno or line
    if _is_get_default(node) or _is_getattr_default(node):
        _append(parsed, "read_default", _occ(
            "python", "read_default", line, end, "read_default", shape, line, end,
        ))
    if _python_http_without_timeout(node):
        _append(parsed, "call_without_deadline", _occ(
            "python", "call_without_deadline", line, end, "http", shape, line, end,
        ))
    if not skip_env and _python_env_call(node):
        _append(parsed, "env_in_rule", _occ(
            "python", "env_in_rule", line, end, "env", shape, line, end,
        ))


def _is_get_default(node: ast.Call) -> bool:
    return (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and len(node.args) >= 2
    )


def _is_getattr_default(node: ast.Call) -> bool:
    return (
        isinstance(node.func, ast.Name)
        and node.func.id == "getattr"
        and len(node.args) >= 3
    )


def _python_http_without_timeout(node: ast.Call) -> bool:
    func = node.func
    if not isinstance(func, ast.Attribute) or func.attr not in HTTP_METHODS:
        return False
    owner = func.value
    owner_name = owner.id if isinstance(owner, ast.Name) else (
        owner.attr if isinstance(owner, ast.Attribute) else ""
    )
    if owner_name not in HTTP_OWNERS:
        return False
    return not any(kw.arg == "timeout" for kw in node.keywords)


def _python_env_call(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Name) and func.id == "getenv":
        return True
    if not isinstance(func, ast.Attribute):
        return False
    if func.attr == "getenv":
        return True
    return (
        func.attr == "get"
        and isinstance(func.value, ast.Attribute)
        and func.value.attr == "environ"
    )


def _python_environ_subscript(parsed: ParsedFile, node: ast.Subscript) -> None:
    value = node.value
    if not isinstance(value, ast.Attribute) or value.attr != "environ":
        return
    shape = _ast_shape(node)
    line = node.lineno
    end = node.end_lineno or line
    _append(parsed, "env_in_rule", _occ(
        "python", "env_in_rule", line, end, "environ", shape, line, end,
    ))


# ------------------------------------------------------------ TypeScript/JS

def _attach_ts(parsed: ParsedFile, text: str) -> None:
    parser = _parser_for(parsed.language)
    source = text.encode("utf-8", errors="replace")
    tree = parser.parse(source)
    skip_env = _is_settings_path(parsed.path)
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        _ts_node(parsed, node, skip_env)
        stack.extend(reversed(node.children))


def _ts_node(parsed: ParsedFile, node: Node, skip_env: bool) -> None:
    kind = node.type
    if kind == "catch_clause":
        _ts_catch(parsed, node)
    elif kind == "predefined_type" and _text(node) == "any":
        _ts_mark(parsed, "explicit_any", node, "any")
    elif kind in {"as_expression", "type_assertion"}:
        _ts_as_on_external(parsed, node)
    elif kind == "non_null_expression":
        _ts_mark(parsed, "non_null_assertion", node, "non_null")
    elif kind in TS_COMMENT_TYPES:
        _ts_comment(parsed, node)
    elif kind == "call_expression":
        _ts_call(parsed, node)
    elif kind == "binary_expression":
        _ts_nullish_read(parsed, node)
    elif not skip_env and kind == "member_expression":
        _ts_process_env(parsed, node)


def _ts_mark(parsed: ParsedFile, kind: str, node: Node, detail: str) -> None:
    shape = _treesitter_shape(node)
    line = node.start_point[0] + 1
    end = node.end_point[0] + 1
    occ = _occ(parsed.language, kind, line, end, detail, shape, line, end)
    if kind == "caught_hidden":
        parsed.caught_hidden.append(occ)
        return
    _append(parsed, kind, occ)


def _ts_catch(parsed: ParsedFile, node: Node) -> None:
    body = node.child_by_field_name("body")
    if body is None:
        for child in node.named_children:
            if child.type == "statement_block":
                body = child
                break
    if body is None:
        return
    detail = _ts_catch_hidden_detail(body)
    block = node.parent
    while block is not None and block.type != "try_statement":
        block = block.parent
    if block is None:
        block = node
    shape = _treesitter_shape(block)
    line = node.start_point[0] + 1
    end = node.end_point[0] + 1
    if detail is not None:
        parsed.caught_hidden.append(_occ(
            parsed.language, "caught_hidden", line, end, detail, shape,
            block.start_point[0] + 1, block.end_point[0] + 1,
        ))
    if _ts_catch_returns_value(body) and not _ts_body_has_throw(body):
        _append(parsed, "read_default", _occ(
            parsed.language, "read_default", line, end, "catch_return", shape,
            block.start_point[0] + 1, block.end_point[0] + 1,
        ))


def _ts_substantive(body: Node) -> list[Node]:
    return [
        child for child in body.named_children
        if child.type not in TS_COMMENT_TYPES and child.type != "empty_statement"
    ]


def _ts_catch_hidden_detail(body: Node) -> str | None:
    if _ts_body_has_throw(body) or _TS_FAILURE.search(_text(body)):
        return None
    stmts = _ts_substantive(body)
    if not stmts:
        return "empty_catch"
    if len(stmts) == 1 and stmts[0].type == "return_statement":
        compact = re.sub(r"\s+", "", _text(stmts[0]))
        if compact in FALLBACK_COMPACT:
            return "catch_return_fallback"
    return None


def _ts_catch_returns_value(body: Node) -> bool:
    stmts = _ts_substantive(body)
    return (
        len(stmts) == 1
        and stmts[0].type == "return_statement"
        and _text(stmts[0]).strip() not in {"return;", "return"}
    )


def _ts_body_has_throw(body: Node) -> bool:
    stack = [body]
    while stack:
        current = stack.pop()
        if current.type == "throw_statement":
            return True
        stack.extend(current.named_children)
    return False


def _ts_as_on_external(parsed: ParsedFile, node: Node) -> None:
    left = node.child_by_field_name("expression")
    if left is None and node.named_children:
        left = node.named_children[0]
    if left is None:
        return
    left_text = _text(left)
    if ".json(" in left_text or "JSON.parse" in left_text:
        _ts_mark(parsed, "as_on_external", node, "as_external")


def _ts_comment(parsed: ParsedFile, node: Node) -> None:
    text = _text(node)
    if "@ts-ignore" in text or "@ts-nocheck" in text:
        _ts_mark(parsed, "ts_ignore", node, "ts_ignore")


def _ts_call(parsed: ParsedFile, node: Node) -> None:
    fn = node.child_by_field_name("function")
    args = node.child_by_field_name("arguments")
    if fn is None:
        return
    if fn.type == "member_expression":
        prop = fn.child_by_field_name("property")
        if prop is not None and _text(prop) == "catch" and args is not None:
            _ts_promise_catch(parsed, node, args)
    if _text(fn) == "fetch":
        arg_text = _text(args) if args is not None else ""
        if "signal" not in arg_text and "timeout" not in arg_text:
            _ts_mark(parsed, "call_without_deadline", node, "fetch")


def _ts_promise_catch(parsed: ParsedFile, node: Node, args: Node) -> None:
    named = list(args.named_children)
    if not named:
        return
    detail = _ts_arrow_fallback(named[0])
    if detail is None:
        return
    parsed.caught_hidden.append(_occ(
        parsed.language, "caught_hidden",
        node.start_point[0] + 1, node.end_point[0] + 1, detail,
        _treesitter_shape(node),
        node.start_point[0] + 1, node.end_point[0] + 1,
    ))


def _ts_arrow_fallback(node: Node) -> str | None:
    if node.type != "arrow_function":
        return None
    body = node.child_by_field_name("body")
    if body is None:
        return None
    if body.type != "statement_block":
        compact = re.sub(r"\s+", "", _text(body))
        if compact in PROMISE_FALLBACK:
            return "promise_catch_fallback"
        return None
    inner = _ts_substantive(body)
    if not inner:
        return "promise_catch_empty"
    if len(inner) == 1 and inner[0].type == "return_statement":
        compact = re.sub(r"\s+", "", _text(inner[0]))
        if compact in FALLBACK_COMPACT:
            return "promise_catch_fallback"
    return None


def _ts_nullish_read(parsed: ParsedFile, node: Node) -> None:
    op = None
    for child in node.children:
        if child.type == "??":
            op = child
            break
    if op is None:
        return
    left = node.child_by_field_name("left")
    if left is None or left.type not in {
        "member_expression", "subscript_expression", "optional_chain",
    }:
        return
    _ts_mark(parsed, "read_default", node, "nullish_read")


def _ts_process_env(parsed: ParsedFile, node: Node) -> None:
    obj = node.child_by_field_name("object")
    prop = node.child_by_field_name("property")
    if obj is None or prop is None:
        return
    if _text(obj) == "process" and _text(prop) == "env":
        _ts_mark(parsed, "env_in_rule", node, "process_env")
