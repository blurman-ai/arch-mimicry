"""Parse tree extraction for Python, TypeScript/JavaScript and C++ files."""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Iterable

from tree_sitter import Language, Parser
import tree_sitter_cpp
import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript

LANG_PY = Language(tree_sitter_python.language())
LANG_TS = Language(tree_sitter_typescript.language_typescript())
LANG_TSX = Language(tree_sitter_typescript.language_tsx())
LANG_JS = Language(tree_sitter_javascript.language())
LANG_CPP = Language(tree_sitter_cpp.language())

PARSER_KEYS = {
    "ts": LANG_TS,
    "tsx": LANG_TSX,
    "js": LANG_JS,
    "jsx": LANG_JS,
    "cpp": LANG_CPP,
}


def _parser_for(parser_key: str) -> Parser:
    # Tree-sitter Parser objects are stateful; one per call keeps calls thread-safe.
    return Parser(PARSER_KEYS[parser_key])


@dataclass(frozen=True)
class Occurrence:
    line: int
    end_line: int
    detail: str = ""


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
    raise KeyError(f"unsupported source extension: {path}")


def parse_file(path: str, text: str) -> ParsedFile:
    language = language_of(path)
    if language == "python":
        return _parse_python(path, text)
    if language == "cpp":
        return _parse_treesitter(path, text, "cpp")
    return _parse_treesitter(path, text, language)


# ----------------------------------------------------------------- Python

def _parse_python(path: str, text: str) -> ParsedFile:
    result = ParsedFile(path=path, language="python")
    try:
        tree = ast.parse(text, filename=path)
    except SyntaxError as exc:
        result.parse_error = f"SyntaxError: {exc.msg}"
        result.syntactic_error = True
        return result

    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if _empty_python_body(node.body):
                result.swallowed.append(Occurrence(
                    line=node.lineno, end_line=node.end_lineno or node.lineno,
                    detail="empty_except",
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
            result.deep_if.append(Occurrence(
                line=node.lineno, end_line=node.lineno, detail=f"depth={own_depth}",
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


def _parse_treesitter(path: str, text: str, parser_key: str) -> ParsedFile:
    result = ParsedFile(path=path, language=parser_key)
    parser = _parser_for(parser_key)
    source = text.encode("utf-8", errors="replace")
    tree = parser.parse(source)
    result.syntactic_error = tree.root_node.has_error

    def visit(node, depth: int) -> None:
        kind = node.type
        if kind in FUNCTION_SCOPE_KINDS:
            depth = 0
        if kind == "catch_clause":
            body = node.child_by_field_name("body")
            if body is None:
                for child in node.named_children:
                    if child.type in ("statement_block", "compound_statement"):
                        body = child
                        break
            if body is not None:
                substantive = [
                    ch for ch in body.named_children
                    if ch.type not in ("comment", "empty_statement")
                ]
                if not substantive:
                    result.swallowed.append(Occurrence(
                        line=node.start_point[0] + 1,
                        end_line=node.end_point[0] + 1,
                        detail="empty_catch",
                    ))
        if kind == "if_statement":
            own_depth = depth + 1
            if own_depth >= 3:
                result.deep_if.append(Occurrence(
                    line=node.start_point[0] + 1, end_line=node.start_point[0] + 1,
                    detail=f"depth={own_depth}",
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
        for child in node.named_children:
            visit(child, depth)

    visit(tree.root_node, 0)
    return result
