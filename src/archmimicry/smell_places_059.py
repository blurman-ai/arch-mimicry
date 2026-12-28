"""#059 places where a #054 smell could appear at all, per file.

The #059 table asks whether a new agent file repeats a smell that its
neighbours already have.  A raw share can be driven by the task alone: a file
with ten ``try`` blocks has ten chances to write a broad ``except`` no matter
what the neighbours look like.  So for every smell this module counts the
places in the file where that smell is even possible -- ``try`` blocks for
``broad_catch``, functions for ``long_method``, ``get`` / ``find`` /
``querySelector`` calls and optional chains for ``non_null_assertion`` -- and
the statistics stratify on that count.

``PLACE_COUNTER`` maps a smell id from ``smells_054.SPECS`` to a counter name.
A smell that is not in the map has no defined place count (``debugger
statement`` can appear on any statement); the #059 table marks it instead of
pretending to adjust it.

Everything is pattern matching over the syntax tree; no model is called.
"""
from __future__ import annotations

import ast
import io
import tokenize
from collections import Counter
from pathlib import PurePosixPath

from tree_sitter import Node

from .parsing import _parser_for, language_of
from .smells_054 import FUNCTION_NODES, SPECS

# smell id -> counter name; every other smell has no defined place count.
PLACE_COUNTER: dict[str, str] = {
    "long_method": "functions",
    "long_parameter_list": "functions",
    "too_many_returns": "functions",
    "boolean_parameter": "functions",
    "mutable_default_argument": "functions",
    "import_in_function": "functions",
    "feature_envy": "self_methods",
    "data_class": "classes",
    "large_class": "classes",
    "deep_nesting": "control",
    "magic_number": "numbers",
    "duplicate_string": "strings",
    "todo_comment": "comments",
    "commented_out_code": "comments",
    "shadowed_builtin": "bindings",
    "lambda_assignment": "assignments",
    "empty_catch": "catches",
    "broad_catch": "catches",
    "raise_generic": "raises",
    "raise_without_from": "raises",
    "star_import": "imports",
    "relative_import_deep": "imports",
    "unused_import": "imports",
    "require_in_esm": "calls",
    "sys_path_append": "calls",
    "global_statement": "functions",
    "direct_state_mutation": "assignments",
    "comparison_to_none": "comparisons",
    "type_comparison": "comparisons",
    "len_truth": "comparisons",
    "else_after_return": "ifs",
    "duplicate_branch": "ifs",
    "repeated_condition": "conditions",
    "nested_ternary": "ternaries",
    "loose_equality": "comparisons",
    "typeof_undefined": "comparisons",
    "indexof_compare": "calls",
    "nan_comparison": "comparisons",
    "isnan_global": "calls",
    "range_len_loop": "loops",
    "list_membership": "comparisons",
    "string_concat_in_loop": "loops",
    "await_in_loop": "awaits",
    "async_without_await": "async_functions",
    "return_await": "returns",
    "promise_executor_async": "new_expressions",
    "foreach_async": "calls",
    "floating_then": "calls",
    "http_without_timeout": "calls",
    "shell_injection": "calls",
    "eval_exec": "calls",
    "unsafe_deserialization": "calls",
    "hardcoded_secret": "bindings",
    "hardcoded_host": "strings",
    "debug_print": "calls",
    "open_without_encoding": "calls",
    "datetime_now_naive": "calls",
    "chdir_call": "calls",
    "n_plus_one_query": "loops",
    "assert_in_production": "asserts",
    "conditional_hook": "calls",
    "useeffect_no_deps": "calls",
    "index_as_key": "jsx",
    "missing_key_in_map": "calls",
    "dangerous_html": "html_places",
    "dom_query_in_component": "calls",
    "click_without_key_handler": "jsx",
    "img_without_alt": "jsx",
    "anchor_without_href": "jsx",
    "positive_tabindex": "jsx",
    "switch_without_default": "switches",
    "throw_string": "throws",
    "json_clone": "calls",
    "non_null_assertion": "nullable_access",
    "explicit_any": "type_annotations",
    "as_cast": "as_expressions",
    "ts_ignore": "comments",
    "var_declaration": "variable_declarations",
    "alert_call": "calls",
    "parseint_no_radix": "calls",
    "array_constructor": "new_expressions",
    "delete_operator": "member_expressions",
    "arguments_usage": "functions",
    "new_object": "new_expressions",
}

NULLABLE_CALLS = frozenset({"get", "find", "querySelector", "querySelectorAll",
                           "getElementById"})


def _py_comments(source: str) -> int:
    count = 0
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT:
                count += 1
    except (tokenize.TokenError, IndentationError):
        pass
    return count


def _py_counts(tree: ast.AST, source: str) -> Counter[str]:
    counts: Counter[str] = Counter()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            counts["functions"] += 1
            if isinstance(node, ast.AsyncFunctionDef):
                counts["async_functions"] += 1
            positional = [*node.args.posonlyargs, *node.args.args]
            if positional and positional[0].arg in ("self", "cls"):
                counts["self_methods"] += 1
            counts["arguments"] += 1
        elif isinstance(node, ast.ClassDef):
            counts["classes"] += 1
        elif isinstance(node, ast.ExceptHandler):
            counts["catches"] += 1
        elif isinstance(node, ast.Try):
            counts["control"] += 1
        elif isinstance(node, ast.Raise):
            counts["raises"] += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            counts["imports"] += 1
        elif isinstance(node, ast.If):
            counts["ifs"] += 1
            counts["conditions"] += 1
            counts["control"] += 1
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            counts["loops"] += 1
            counts["control"] += 1
            if isinstance(node, ast.While):
                counts["conditions"] += 1
        elif isinstance(node, ast.Match):
            counts["control"] += 1
        elif isinstance(node, ast.IfExp):
            counts["ternaries"] += 1
        elif isinstance(node, ast.Compare):
            counts["comparisons"] += 1
        elif isinstance(node, ast.Call):
            counts["calls"] += 1
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr in NULLABLE_CALLS:
                counts["nullable_access"] += 1
        elif isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                counts["strings"] += 1
            elif isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                counts["numbers"] += 1
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            counts["assignments"] += 1
            if isinstance(node, ast.AnnAssign):
                counts["type_annotations"] += 1
        elif isinstance(node, ast.Assert):
            counts["asserts"] += 1
        elif isinstance(node, ast.Global):
            counts["globals"] += 1
        elif isinstance(node, ast.Lambda):
            counts["lambdas"] += 1
        elif isinstance(node, ast.Return):
            counts["returns"] += 1
        elif isinstance(node, ast.Await):
            counts["awaits"] += 1
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            counts["withs"] += 1
        elif isinstance(node, ast.BoolOp):
            counts["boolops"] += 1
        elif isinstance(node, ast.Attribute):
            counts["member_expressions"] += 1
        elif isinstance(node, ast.Delete):
            counts["deletes"] += 1
    counts["bindings"] = counts["assignments"] + counts["functions"]
    counts["comments"] = _py_comments(source)
    counts["html_places"] = counts["assignments"]
    counts["variable_declarations"] = counts["assignments"]
    return counts


def _ts_text(node: Node, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", "replace")


def _ts_counts(root: Node, source: bytes) -> Counter[str]:
    counts: Counter[str] = Counter()
    stack = [root]
    while stack:
        node = stack.pop()
        stack.extend(node.children)
        kind = node.type
        if kind in FUNCTION_NODES:
            counts["functions"] += 1
            counts["arguments"] += 1
            if any(child.type == "async" for child in node.children):
                counts["async_functions"] += 1
            if kind == "method_definition":
                counts["self_methods"] += 1
            if kind == "arrow_function":
                counts["lambdas"] += 1
        elif kind in ("class_declaration", "class"):
            counts["classes"] += 1
        elif kind == "catch_clause":
            counts["catches"] += 1
        elif kind == "try_statement":
            counts["control"] += 1
        elif kind == "import_statement":
            counts["imports"] += 1
        elif kind == "if_statement":
            counts["ifs"] += 1
            counts["conditions"] += 1
            counts["control"] += 1
        elif kind in ("for_statement", "for_in_statement", "while_statement",
                      "do_statement"):
            counts["loops"] += 1
            counts["control"] += 1
        elif kind == "switch_statement":
            counts["switches"] += 1
            counts["control"] += 1
        elif kind == "ternary_expression":
            counts["ternaries"] += 1
        elif kind == "binary_expression":
            counts["comparisons"] += 1
        elif kind == "call_expression":
            counts["calls"] += 1
            callee = node.child_by_field_name("function")
            if callee is not None and callee.type == "member_expression":
                prop = callee.child_by_field_name("property")
                if prop is not None and _ts_text(prop, source) in NULLABLE_CALLS:
                    counts["nullable_access"] += 1
        elif kind in ("string", "template_string"):
            counts["strings"] += 1
        elif kind == "number":
            counts["numbers"] += 1
        elif kind == "comment":
            counts["comments"] += 1
        elif kind in ("assignment_expression", "variable_declarator"):
            counts["assignments"] += 1
            if kind == "variable_declarator":
                counts["variable_declarations"] += 1
        elif kind == "return_statement":
            counts["returns"] += 1
        elif kind == "await_expression":
            counts["awaits"] += 1
        elif kind == "throw_statement":
            counts["throws"] += 1
        elif kind in ("jsx_opening_element", "jsx_self_closing_element"):
            counts["jsx"] += 1
        elif kind == "new_expression":
            counts["new_expressions"] += 1
        elif kind == "as_expression":
            counts["as_expressions"] += 1
        elif kind == "type_annotation":
            counts["type_annotations"] += 1
        elif kind == "predefined_type" and _ts_text(node, source) == "any":
            counts["any_types"] += 1
        elif kind == "non_null_expression":
            counts["non_null"] += 1
        elif kind == "optional_chain":
            counts["nullable_access"] += 1
        elif kind in ("member_expression", "subscript_expression"):
            counts["member_expressions"] += 1
        elif kind == "unary_expression" and any(child.type == "delete"
                                               for child in node.children):
            counts["deletes"] += 1
    counts["bindings"] = counts["assignments"] + counts["functions"]
    counts["html_places"] = counts["jsx"] + counts["assignments"]
    return counts


def opportunities(path: str, source: str) -> dict[str, int]:
    """Smell id -> number of places in the file where it could appear.

    Only smells with a defined place count are returned; a smell outside
    ``PLACE_COUNTER`` is left out rather than given a made-up number.
    """
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".py":
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return {}
        counts = _py_counts(tree, source)
        language = "python"
    elif suffix in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"):
        try:
            language = language_of(path)
        except KeyError:
            return {}
        if language not in ("ts", "tsx", "js", "jsx"):
            return {}
        root = _parser_for(language).parse(source.encode("utf-8")).root_node
        counts = _ts_counts(root, source.encode("utf-8"))
    else:
        return {}
    return {smell: counts[counter] for smell, counter in PLACE_COUNTER.items()
            if counts.get(counter, 0) > 0
            and language in SPECS[smell].languages}
