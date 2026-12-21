"""#032 frozen wave-2 kind: complex_condition (convoluted branch conditions).

Frozen semantics, identical to the exploratory R1 refinement validated in
tmp/newfiles branch scan chain (audit precision 65-74%, control cases exact):

A complex_condition is a test of an if/while/do statement where

- the test contains **3 or more boolean operators** (and/or, &&/||),
  counted over the whole test expression, and
- the test references **2 or more distinct subject roots** — the subjects
  (left sides) of comparisons, or bare names/member accesses used as boolean
  operands; the root is the final attribute component.

The distinct-roots rule is what separates convolution (a decision over the
interaction of independent conditions) from repetition over one variable:
`low < x < high`-style ranges and multi-checks of one object stay clean,
multi-flag and multi-key validation stays dirty.

Ladders (elif chains) are deliberately NOT part of the wave-2 kind: wild
ladders are parser state machines and dispatch in ~90% of cases (three audit
rounds), and the killer flag-space ladders of the contour history are too
rare in the wild to measure (~1 per 30 repositories).
"""
from __future__ import annotations

import ast

from tree_sitter import Node

from .parsing import (
    Occurrence,
    ParsedFile,
    _ast_shape,
    _fingerprint,
    _parser_for,
    _treesitter_shape,
)

KIND = "complex_condition"
TS_LANGS = frozenset({"ts", "tsx", "js", "jsx"})
TS_BOOL_OPS = frozenset({"&&", "||"})
TS_EQ_OPS = frozenset({"===", "=="})
MAX_ROOT_LEN = 40


def complex_of(parsed: ParsedFile) -> list[Occurrence]:
    return parsed.extra.get(KIND, [])


def attach_w2(parsed: ParsedFile, text: str) -> None:
    if parsed.parse_error or parsed.syntactic_error:
        return
    if parsed.language == "python":
        _attach_python(parsed, text)
    elif parsed.language in TS_LANGS or parsed.language == "java":
        _attach_treesitter(parsed, text)


def _append(parsed: ParsedFile, occ: Occurrence) -> None:
    parsed.extra.setdefault(KIND, []).append(occ)


# ------------------------------------------------------------------ Python

def _py_count_boolops(node: ast.AST) -> int:
    n = 0
    for sub in ast.walk(node):
        if isinstance(sub, ast.BoolOp):
            n += len(sub.values) - 1
    return n


def _py_subjects(n: ast.AST):
    if isinstance(n, ast.Compare):
        yield n.left
    elif isinstance(n, ast.BoolOp):
        for value in n.values:
            yield from _py_subjects(value)
    elif isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
        yield from _py_subjects(n.operand)
    elif isinstance(n, (ast.Name, ast.Attribute)):
        yield n


def _py_root(n: ast.AST) -> str | None:
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute):
        return n.attr
    return None


def _py_distinct_roots(test: ast.AST) -> set[str]:
    roots = set()
    for subject in _py_subjects(test):
        root = _py_root(subject)
        if root and len(root) <= MAX_ROOT_LEN:
            roots.add(root)
    return roots


def _attach_python(parsed: ParsedFile, text: str) -> None:
    try:
        tree = ast.parse(text, filename=parsed.path)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return
    for node in ast.walk(tree):
        if not isinstance(node, (ast.If, ast.While)):
            continue
        test = node.test
        if _py_count_boolops(test) < 3:
            continue
        if len(_py_distinct_roots(test)) < 2:
            continue
        shape = _ast_shape(test)
        line = node.lineno
        end = node.end_lineno or line
        _append(parsed, Occurrence(
            line=line, end_line=end, detail="complex_condition",
            fingerprint=_fingerprint("python", KIND, shape),
            block_line=line, block_end_line=end, shape=shape,
        ))


# ------------------------------------------------------------- tree-sitter

def _ts_count_boolops(node: Node) -> int:
    n = 0
    stack = [node]
    while stack:
        cur = stack.pop()
        if cur.type == "binary_expression":
            op = cur.child_by_field_name("operator")
            if op is not None and op.type in TS_BOOL_OPS:
                n += 1
        stack.extend(cur.children)
    return n


def _ts_root_text(node: Node) -> str | None:
    txt = node.text.decode()
    if "." in txt:
        txt = txt.split(".")[-1]
    if len(txt) <= MAX_ROOT_LEN:
        return txt
    return None


def _ts_subject_roots(node: Node) -> set[str]:
    roots: set[str] = set()

    def rec(cur: Node | None) -> None:
        if cur is None:
            return
        if cur.type == "parenthesized_expression" and cur.named_child_count == 1:
            rec(cur.named_children[0])
        elif cur.type == "binary_expression":
            op = cur.child_by_field_name("operator")
            if op is not None and op.type in TS_BOOL_OPS:
                rec(cur.child_by_field_name("left"))
                rec(cur.child_by_field_name("right"))
            else:
                left = cur.child_by_field_name("left")
                if left is not None and left.type in (
                    "identifier", "member_expression", "field_access",
                ):
                    root = _ts_root_text(left)
                    if root:
                        roots.add(root)
        elif cur.type == "unary_expression":
            for child in cur.named_children:
                rec(child)
        elif cur.type in ("identifier", "member_expression", "field_access"):
            root = _ts_root_text(cur)
            if root:
                roots.add(root)

    rec(node)
    return roots


def _attach_treesitter(parsed: ParsedFile, text: str) -> None:
    parser = _parser_for(parsed.language)
    source = text.encode("utf-8", errors="replace")
    root = parser.parse(source).root_node

    def walk(node: Node) -> None:
        if node.type in ("if_statement", "while_statement", "do_statement"):
            cond = node.child_by_field_name("condition")
            if (
                cond is not None
                and _ts_count_boolops(cond) >= 3
                and len(_ts_subject_roots(cond)) >= 2
            ):
                shape = _treesitter_shape(cond)
                line = node.start_point[0] + 1
                end = node.end_point[0] + 1
                _append(parsed, Occurrence(
                    line=line, end_line=end, detail="complex_condition",
                    fingerprint=_fingerprint(parsed.language, KIND, shape),
                    block_line=line, block_end_line=end, shape=shape,
                ))
        for child in node.children:
            walk(child)

    walk(root)
