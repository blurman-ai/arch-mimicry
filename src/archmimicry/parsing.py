"""Parse tree extraction for Python, TypeScript/JavaScript, C++, Go and Java files."""
from __future__ import annotations

import ast
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Iterable

from tree_sitter import Language, Parser
import tree_sitter_cpp
import tree_sitter_go
import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript

LANG_PY = Language(tree_sitter_python.language())
LANG_TS = Language(tree_sitter_typescript.language_typescript())
LANG_TSX = Language(tree_sitter_typescript.language_tsx())
LANG_JS = Language(tree_sitter_javascript.language())
LANG_CPP = Language(tree_sitter_cpp.language())
LANG_GO = Language(tree_sitter_go.language())
LANG_JAVA = Language(tree_sitter_java.language())

PARSER_KEYS = {
    "ts": LANG_TS,
    "tsx": LANG_TSX,
    "js": LANG_JS,
    "jsx": LANG_JS,
    "cpp": LANG_CPP,
    "go": LANG_GO,
    "java": LANG_JAVA,
}


def _parser_for(parser_key: str) -> Parser:
    # Tree-sitter Parser objects are stateful; one per call keeps calls thread-safe.
    return Parser(PARSER_KEYS[parser_key])


FINGERPRINT_VERSION = "1"
TS_COMMENT_TYPES = frozenset({"comment", "line_comment", "block_comment"})


def _fingerprint(language: str, kind: str, shape: str) -> str:
    payload = f"{FINGERPRINT_VERSION}\n{language}\n{kind}\n{shape}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _ast_shape(value: object) -> str:
    if isinstance(value, ast.AST):
        parts = [type(value).__name__]
        for field_name, child in ast.iter_fields(value):
            parts.append(f"{field_name}={_ast_shape(child)}")
        return "(" + " ".join(parts) + ")"
    if isinstance(value, list):
        return "[" + " ".join(_ast_shape(item) for item in value) + "]"
    # Names, literals and scalar flags are erased; node classes preserve the form.
    return "_"


def _treesitter_shape(node) -> str:
    if node.type in TS_COMMENT_TYPES:
        return ""
    if node.is_named:
        parts = [node.type]
        for child in node.children:
            shaped = _treesitter_shape(child)
            if shaped:
                parts.append(shaped)
        return "(" + " ".join(parts) + ")"
    return node.type


def _parent_map(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    parents: dict[ast.AST, ast.AST] = {}
    stack = [tree]
    while stack:
        node = stack.pop()
        for child in ast.iter_child_nodes(node):
            parents[child] = node
            stack.append(child)
    return parents


@dataclass(frozen=True)
class Occurrence:
    line: int
    end_line: int
    detail: str
    fingerprint: str
    block_line: int
    block_end_line: int
    shape: str = ""


@dataclass(frozen=True)
class ImportRef:
    source: str
    line: int
    kind: str
    names: tuple[str, ...] = ()
    level: int = 0


@dataclass
class ParsedFile:
    path: str
    language: str
    swallowed: list[Occurrence] = field(default_factory=list)
    deep_if: list[Occurrence] = field(default_factory=list)
    # DECISION 2026-12-20 (#027): Java-only catch kinds, separate from wave-1 KINDS.
    caught_not_rethrown: list[Occurrence] = field(default_factory=list)
    broad_catch: list[Occurrence] = field(default_factory=list)
    # DECISION 2026-12-20 (#029): hidden catch, separate from #027 fields.
    caught_hidden: list[Occurrence] = field(default_factory=list)
    # DECISION 2026-12-20 (#031): extra Python/TS kinds, separate from KINDS.
    extra: dict[str, list[Occurrence]] = field(default_factory=dict)
    imports: list[ImportRef] = field(default_factory=list)
    parse_error: str | None = None
    syntactic_error: bool = False


def language_of(path: str) -> str:
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".py":
        return "python"
    if suffix in (".ts", ".mts", ".cts"):
        return "ts"
    if suffix == ".tsx":
        return "tsx"
    if suffix in (".js", ".mjs", ".cjs"):
        return "js"
    if suffix == ".jsx":
        return "jsx"
    if suffix in (".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"):
        return "cpp"
    if suffix == ".go":
        return "go"
    if suffix == ".java":
        return "java"
    raise KeyError(f"unsupported source extension: {path}")


def parse_file(path: str, text: str) -> ParsedFile:
    language = language_of(path)
    if language == "python":
        result = _parse_python(path, text)
    else:
        result = _parse_treesitter(path, text, language)
    from .debt_kinds_031 import attach_extra_kinds
    attach_extra_kinds(result, text)
    # DECISION 2026-12-21 (#032): frozen wave-2 complex_condition kind,
    # attached here so every parsed blob carries it like the #031 kinds.
    from .debt_kinds_w2 import attach_w2
    attach_w2(result, text)
    return result


# ----------------------------------------------------------------- Python

def _parse_python(path: str, text: str) -> ParsedFile:
    result = ParsedFile(path=path, language="python")
    try:
        tree = ast.parse(text, filename=path)
    except SyntaxError as exc:
        result.parse_error = f"SyntaxError: {exc.msg}"
        result.syntactic_error = True
        return result

    parents = _parent_map(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if _empty_python_body(node.body):
                block = parents[node]
                while not isinstance(block, (ast.Try, ast.TryStar)):
                    block = parents[block]
                shape = _ast_shape(block)
                result.swallowed.append(Occurrence(
                    line=node.lineno, end_line=node.end_lineno or node.lineno,
                    detail="empty_except",
                    fingerprint=_fingerprint("python", "swallowed_error", shape),
                    block_line=block.lineno,
                    block_end_line=block.end_lineno or block.lineno,
                    shape=shape,
                ))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                result.imports.append(ImportRef(
                    source=alias.name, line=node.lineno, kind="py_import", names=("",),
                ))
        elif isinstance(node, ast.ImportFrom):
            source = "" if node.module is None else node.module
            result.imports.append(ImportRef(
                source=source, line=node.lineno, kind="py_from",
                names=tuple(alias.name for alias in node.names), level=node.level,
            ))

    def visit_body(stmts: Iterable[ast.stmt], depth: int) -> None:
        for stmt in stmts:
            visit_stmt(stmt, depth)

    def visit_stmt(stmt: ast.stmt, depth: int) -> None:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            visit_body(stmt.body, 0)
            return
        if isinstance(stmt, ast.If):
            visit_if(stmt, depth)
            return
        for child in ast.iter_child_nodes(stmt):
            if isinstance(child, ast.stmt):
                visit_stmt(child, depth)
            elif isinstance(child, ast.excepthandler):
                for sub in child.body:
                    visit_stmt(sub, depth)
            elif isinstance(child, ast.match_case):
                for sub in child.body:
                    visit_stmt(sub, depth)

    def visit_if(node: ast.If, enclosing: int) -> None:
        own_depth = enclosing + 1
        if own_depth >= 3:
            shape = _ast_shape(node)
            result.deep_if.append(Occurrence(
                line=node.lineno, end_line=node.lineno, detail=f"depth={own_depth}",
                fingerprint=_fingerprint("python", "deep_if", shape),
                block_line=node.lineno,
                block_end_line=node.end_lineno or node.lineno,
                shape=shape,
            ))
        visit_body(node.body, own_depth)
        if len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If):
            visit_if(node.orelse[0], enclosing)
        else:
            visit_body(node.orelse, own_depth)

    visit_body(tree.body, 0)
    return result


def _empty_python_body(body: list[ast.stmt]) -> bool:
    if not body:
        return True
    for stmt in body:
        if isinstance(stmt, ast.Pass):
            continue
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) \
                and stmt.value.value is Ellipsis:
            continue
        return False
    return True


# ------------------------------------------------------------ Tree-sitter

FUNCTION_SCOPE_KINDS = frozenset({
    "function_declaration", "function_expression", "arrow_function",
    "method_definition", "generator_function_declaration", "function_definition",
    "lambda_expression", "function", "method", "constructor",
    "method_declaration", "constructor_declaration", "func_literal",
})
CLASS_SCOPE_KINDS = frozenset({"class_declaration", "class_definition", "class_specifier"})


def _text(node) -> str:
    return node.text.decode("utf-8", errors="replace")


def _string_content(node) -> str | None:
    for child in node.named_children:
        if child.type in ("string_fragment", "string_content"):
            return _text(child)
    raw = _text(node)
    if len(raw) >= 2 and raw[0] in "\"'`" and raw[-1] == raw[0]:
        return raw[1:-1]
    return None


_GO_ERROR_COND_RE = re.compile(
    r"^\s*(?:(?P<left>[A-Za-z_][A-Za-z0-9_.]*)\s*!=\s*nil|nil\s*!=\s*(?P<right>[A-Za-z_][A-Za-z0-9_.]*))\s*$"
)


def _go_error_like_name(text: str) -> bool:
    name = text.strip().split(".")[-1]
    if not name:
        return False
    low = name.lower()
    return (
        low in ("err", "error")
        or low.startswith("err")
        or low.endswith("err")
        or low.endswith("error")
    )


def _go_expr_mentions_error(text: str, error_funcs: set[str]) -> bool:
    for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text):
        if word in error_funcs or _go_error_like_name(word):
            return True
    return False


def _go_is_empty_block(block) -> bool:
    for child in block.named_children:
        if child.type in ("comment", "line_comment", "block_comment"):
            continue
        return False
    return True


def _enclosing_function(node):
    current = node.parent
    while current is not None:
        if current.type in FUNCTION_SCOPE_KINDS:
            return current
        current = current.parent
    return node


def _collect_go_error_funcs(root) -> set[str]:
    names: set[str] = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type in ("function_declaration", "method_declaration"):
            result_node = node.child_by_field_name("result")
            name_node = node.child_by_field_name("name")
            if result_node is not None and name_node is not None \
                    and re.search(r"\berror\b", _text(result_node)):
                names.add(_text(name_node))
        stack.extend(node.named_children)
    return names


def _collect_go_swallowed(node, result: ParsedFile, error_funcs: set[str]) -> None:
    kind = node.type
    if kind == "if_statement":
        condition = node.child_by_field_name("condition")
        consequence = node.child_by_field_name("consequence")
        if condition is not None and consequence is not None \
                and consequence.type == "block" and _go_is_empty_block(consequence):
            match = _GO_ERROR_COND_RE.match(_text(condition))
            if match is not None:
                ident = match.group("left") or match.group("right")
                if _go_error_like_name(ident):
                    shape = _treesitter_shape(node)
                    result.swallowed.append(Occurrence(
                        line=node.start_point[0] + 1,
                        end_line=node.end_point[0] + 1,
                        detail="empty_error_check",
                        fingerprint=_fingerprint("go", "swallowed_error", shape),
                        block_line=node.start_point[0] + 1,
                        block_end_line=node.end_point[0] + 1,
                        shape=shape,
                    ))
        return
    if kind in ("assignment_statement", "short_var_declaration"):
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        if left is not None and right is not None:
            left_text = _text(left)
            if re.search(r"(?:^|[\s,(\[])_(?=$|[\s,)\]])", left_text) \
                    and _go_expr_mentions_error(_text(right), error_funcs):
                block = _enclosing_function(node)
                shape = _treesitter_shape(block)
                result.swallowed.append(Occurrence(
                    line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    detail="blank_error_assignment",
                    fingerprint=_fingerprint("go", "swallowed_error", shape),
                    block_line=block.start_point[0] + 1,
                    block_end_line=block.end_point[0] + 1,
                    shape=shape,
                ))
        return
    if kind == "expression_statement" and node.named_children:
        call = node.named_children[0]
        if call.type == "call_expression":
            fn = call.child_by_field_name("function")
            if fn is not None:
                callee = _text(fn).split(".")[-1]
                if callee in error_funcs:
                    block = _enclosing_function(node)
                    shape = _treesitter_shape(block)
                    result.swallowed.append(Occurrence(
                        line=node.start_point[0] + 1,
                        end_line=node.end_point[0] + 1,
                        detail="ignored_returned_error",
                        fingerprint=_fingerprint("go", "swallowed_error", shape),
                        block_line=block.start_point[0] + 1,
                        block_end_line=block.end_point[0] + 1,
                        shape=shape,
                    ))


JAVA_BROAD_CATCH_TYPES = frozenset({"Exception", "Throwable", "RuntimeException"})


def _java_catch_type_names(node) -> tuple[str, ...]:
    for child in node.named_children:
        if child.type != "catch_formal_parameter":
            continue
        for part in child.named_children:
            if part.type != "catch_type":
                continue
            names: list[str] = []
            for raw in _text(part).split("|"):
                token = raw.strip()
                if not token:
                    continue
                names.append(token.split(".")[-1].strip())
            return tuple(names)
    return ()


def _contains_throw(node) -> bool:
    stack = [node]
    while stack:
        current = stack.pop()
        if current.type == "throw_statement":
            return True
        stack.extend(current.named_children)
    return False


# DECISION 2026-12-20 (#029): logger.error is logging, not the error( signal.
_JAVA_LOGGER_ERROR = re.compile(
    r"\b(?:log|logger|LOG|LOGGER)\s*\.\s*error\s*\(",
)
_JAVA_FAILURE_SIGNAL = re.compile(
    r"ResponseEntity"
    r"|Response\.status"
    r"|HttpStatus"
    r"|sendError"
    r"|onError"
    r"|badRequest"
    r"|notFound"
    r"|\bFAILED\b"
    r"|state\s*=\s*[\"']error[\"']"
    r"|Thread\.currentThread\(\)\.interrupt\(\)"
    r"|\berror\s*\("
)
_JAVA_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_JAVA_LINE_COMMENT = re.compile(r"//.*?$", re.MULTILINE)


def _java_catch_body_without_comments(body) -> str:
    text = _JAVA_BLOCK_COMMENT.sub(" ", _text(body))
    return _JAVA_LINE_COMMENT.sub(" ", text)


def _java_catch_has_failure_signal(body) -> bool:
    text = _JAVA_LOGGER_ERROR.sub("LOG_ERROR(", _java_catch_body_without_comments(body))
    return _JAVA_FAILURE_SIGNAL.search(text) is not None


def _java_catch_is_hidden(body) -> bool:
    if _contains_throw(body):
        return False
    return not _java_catch_has_failure_signal(body)


def _catch_enclosing_block(node):
    block = node.parent
    while block is not None and block.type not in (
            "try_statement", "try_with_resources_statement"):
        block = block.parent
    if block is None:
        # DECISION 2026-12-19: error-recovered catch outside try still gets
        # its own clause shape instead of failing parse.
        return node
    return block


def _parse_treesitter(path: str, text: str, parser_key: str) -> ParsedFile:
    result = ParsedFile(path=path, language=parser_key)
    parser = _parser_for(parser_key)
    source = text.encode("utf-8", errors="replace")
    tree = parser.parse(source)
    result.syntactic_error = tree.root_node.has_error
    go_error_funcs = _collect_go_error_funcs(tree.root_node) if parser_key == "go" else set()

    def visit(node, depth: int) -> None:
        kind = node.type
        if kind in FUNCTION_SCOPE_KINDS:
            depth = 0
        if kind == "catch_clause":
            body = node.child_by_field_name("body")
            if body is None:
                for child in node.named_children:
                    if child.type in ("statement_block", "compound_statement", "block"):
                        body = child
                        break
            if body is not None:
                substantive = [
                    ch for ch in body.named_children
                    if ch.type not in ("comment", "line_comment", "block_comment",
                                       "empty_statement")
                ]
                if not substantive:
                    block = _catch_enclosing_block(node)
                    shape = _treesitter_shape(block)
                    result.swallowed.append(Occurrence(
                        line=node.start_point[0] + 1,
                        end_line=node.end_point[0] + 1,
                        detail="empty_catch",
                        fingerprint=_fingerprint(parser_key, "swallowed_error", shape),
                        block_line=block.start_point[0] + 1,
                        block_end_line=block.end_point[0] + 1,
                        shape=shape,
                    ))
                if parser_key == "java":
                    # DECISION 2026-12-20 (#027): Java-only catch columns.
                    # Empty catch stays swallowed_error and also enters
                    # caught_not_rethrown; throw anywhere in the body excludes it.
                    block = _catch_enclosing_block(node)
                    shape = _treesitter_shape(block)
                    if not _contains_throw(body):
                        result.caught_not_rethrown.append(Occurrence(
                            line=node.start_point[0] + 1,
                            end_line=node.end_point[0] + 1,
                            detail="no_throw",
                            fingerprint=_fingerprint(
                                parser_key, "caught_not_rethrown", shape),
                            block_line=block.start_point[0] + 1,
                            block_end_line=block.end_point[0] + 1,
                            shape=shape,
                        ))
                    type_names = _java_catch_type_names(node)
                    if any(name in JAVA_BROAD_CATCH_TYPES for name in type_names):
                        result.broad_catch.append(Occurrence(
                            line=node.start_point[0] + 1,
                            end_line=node.end_point[0] + 1,
                            detail="broad_type",
                            fingerprint=_fingerprint(parser_key, "broad_catch", shape),
                            block_line=block.start_point[0] + 1,
                            block_end_line=block.end_point[0] + 1,
                            shape=shape,
                        ))
                    # DECISION 2026-12-20 (#029): hidden = no throw and no
                    # outward failure signal. HTTP 404/500 is not hidden.
                    if _java_catch_is_hidden(body):
                        result.caught_hidden.append(Occurrence(
                            line=node.start_point[0] + 1,
                            end_line=node.end_point[0] + 1,
                            detail="hidden",
                            fingerprint=_fingerprint(
                                parser_key, "caught_hidden", shape),
                            block_line=block.start_point[0] + 1,
                            block_end_line=block.end_point[0] + 1,
                            shape=shape,
                        ))
        if parser_key == "go":
            _collect_go_swallowed(node, result, go_error_funcs)
        if kind == "if_statement":
            own_depth = depth + 1
            if own_depth >= 3:
                shape = _treesitter_shape(node)
                result.deep_if.append(Occurrence(
                    line=node.start_point[0] + 1, end_line=node.start_point[0] + 1,
                    detail=f"depth={own_depth}",
                    fingerprint=_fingerprint(parser_key, "deep_if", shape),
                    block_line=node.start_point[0] + 1,
                    block_end_line=node.end_point[0] + 1,
                    shape=shape,
                ))
            for child in node.named_children:
                if child.type == "comment":
                    continue
                if child.type in ("else_clause", "alternative"):
                    subs = [c for c in child.named_children if c.type != "comment"]
                    if len(subs) == 1 and subs[0].type == "if_statement":
                        visit(subs[0], depth)
                    else:
                        visit(child, own_depth)
                elif child.type == "if_statement" and child == node.child_by_field_name("alternative"):
                    visit(child, depth)
                else:
                    visit(child, own_depth)
            return
        if parser_key in ("ts", "tsx", "js", "jsx"):
            if kind == "import_statement":
                src = node.child_by_field_name("source")
                if src is not None:
                    content = _string_content(src)
                    if content is not None:
                        result.imports.append(ImportRef(
                            source=content, line=node.start_point[0] + 1, kind="js_import",
                        ))
            elif kind == "export_statement":
                src = node.child_by_field_name("source")
                if src is not None:
                    content = _string_content(src)
                    if content is not None:
                        result.imports.append(ImportRef(
                            source=content, line=node.start_point[0] + 1, kind="js_export",
                        ))
            elif kind == "call_expression":
                fn = node.child_by_field_name("function")
                args = node.child_by_field_name("arguments")
                if fn is not None and args is not None and _text(fn) in ("require", "import"):
                    str_args = [c for c in args.named_children if c.type == "string"]
                    if len(str_args) == 1:
                        content = _string_content(str_args[0])
                        if content is not None:
                            result.imports.append(ImportRef(
                                source=content, line=node.start_point[0] + 1, kind="js_require",
                            ))
        if parser_key == "cpp" and kind == "preproc_include":
            path_node = node.child_by_field_name("path")
            if path_node is not None and path_node.type == "string_literal":
                raw = _text(path_node)
                if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
                    result.imports.append(ImportRef(
                        source=raw[1:-1], line=node.start_point[0] + 1, kind="cpp_include",
                    ))
        if parser_key == "java":
            if kind == "import_declaration":
                raw = _text(node).strip()
                body = raw[len("import"):].strip() if raw.startswith("import") else raw
                body = body.rstrip(";").strip()
                is_static = body.startswith("static ")
                if is_static:
                    body = body[len("static"):].strip()
                wildcard = body.endswith(".*")
                if wildcard:
                    body = body[:-2]
                names: tuple[str, ...] = ()
                if wildcard:
                    names = ("wildcard",)
                elif is_static:
                    names = ("static",)
                result.imports.append(ImportRef(
                    source=body,
                    line=node.start_point[0] + 1,
                    kind="java_import_static" if is_static else "java_import",
                    names=names,
                ))
        if parser_key == "go" and kind == "import_spec":
            path_node = node.child_by_field_name("path")
            if path_node is not None:
                raw = _text(path_node)
                if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
                    raw = raw[1:-1]
                name_node = node.child_by_field_name("name")
                alias = _text(name_node) if name_node is not None else ""
                result.imports.append(ImportRef(
                    source=raw,
                    line=node.start_point[0] + 1,
                    kind="go_import",
                    names=(alias,) if alias else (),
                ))
        for child in node.named_children:
            visit(child, depth)

    visit(tree.root_node, 0)
    return result
