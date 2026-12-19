"""Static signals over parsed own-code files: swallowed errors, deep ifs, import cycles."""
from __future__ import annotations

import posixpath
from dataclasses import dataclass, field

from .parsing import ImportRef, Occurrence, ParsedFile, language_of
from .owncode import LANG_EXTENSIONS

JS_RESOLVE_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
CPP_EXTENSIONS = LANG_EXTENSIONS["cpp"]
# Go import cycles are rejected by the compiler at package level; #020 does not
# build dep_cycle for Go. Java import cycles (package cycles) are built.
DEP_CYCLE_LANGUAGES = frozenset({"python", "ts", "tsx", "js", "jsx", "cpp", "java"})


@dataclass
class ModuleIndex:
    all_paths: frozenset[str]
    python_modules: dict[str, str] = field(default_factory=dict)
    python_collisions: int = 0
    cpp_by_basename: dict[str, list[str]] = field(default_factory=dict)
    cpp_by_suffix: dict[str, list[str]] = field(default_factory=dict)
    java_by_package: dict[str, list[str]] = field(default_factory=dict)
    java_by_fqcn: dict[str, str] = field(default_factory=dict)

    @classmethod
    def build(cls, all_paths: set[str] | frozenset[str]) -> "ModuleIndex":
        paths = frozenset(all_paths)
        index = cls(all_paths=paths)
        for path in sorted(paths):
            if path.endswith(".py"):
                stem = path[:-3]
                parts = stem.split("/")
                if parts and parts[-1] == "__init__":
                    parts = parts[:-1]
                if parts:
                    module = ".".join(parts)
                    _register_py(index, module, path)
                if len(parts) > 1 and parts[0] in ("src", "lib"):
                    module = ".".join(parts[1:])
                    _register_py(index, module, path)
            suffix = posixpath.splitext(path)[1].lower()
            if suffix in CPP_EXTENSIONS:
                base = posixpath.basename(path)
                index.cpp_by_basename.setdefault(base, []).append(path)
                parts = path.split("/")
                for i in range(len(parts)):
                    suffix_path = "/".join(parts[i:])
                    index.cpp_by_suffix.setdefault(suffix_path, []).append(path)
            if suffix == ".java":
                package = java_package_from_path(path)
                stem = posixpath.basename(path)[:-5]
                index.java_by_package.setdefault(package, []).append(path)
                fqcn = f"{package}.{stem}" if package else stem
                index.java_by_fqcn.setdefault(fqcn, path)
        return index


def java_package_from_path(path: str) -> str:
    dirs = path.split("/")[:-1]
    for i, part in enumerate(dirs):
        if part != "java":
            continue
        if i == 0 or dirs[i - 1] == "src" or (
                i >= 2 and dirs[i - 2] == "src" and dirs[i - 1] in ("main", "test")):
            return ".".join(dirs[i + 1:])
    if dirs and dirs[0] in ("src", "lib"):
        dirs = dirs[1:]
    return ".".join(dirs)


def _register_py(index: ModuleIndex, module: str, path: str) -> None:
    existing = index.python_modules.get(module)
    if existing is None:
        index.python_modules[module] = path
    elif existing != path:
        index.python_collisions += 1


@dataclass
class Resolution:
    targets: set[str]
    edges: list[tuple[int, str]]
    unresolved: int
    external: int


def _resolve_python(path: str, ref: ImportRef, index: ModuleIndex) -> Resolution:
    targets: set[str] = set()
    edges: list[tuple[int, str]] = []
    unresolved = 0
    if ref.kind == "py_import":
        module = ref.source
        parts = module.split(".")
        found = None
        for i in range(len(parts), 0, -1):
            cand = ".".join(parts[:i])
            if cand in index.python_modules:
                found = index.python_modules[cand]
                break
        if found is None:
            unresolved += 1
        else:
            targets.add(found)
            edges.append((ref.line, found))
        return Resolution(targets, edges, unresolved, 0)

    raw_parts = path[:-3].split("/")
    package_parts = raw_parts[:-1]
    if path.endswith("/__init__.py") or path == "__init__.py":
        package_parts = [p for p in raw_parts if p != "__init__"]
    base = ref.source
    if ref.level > 0:
        climb = ref.level - 1
        rel_parts = package_parts[:-climb] if climb > 0 else package_parts[:]
        if climb > len(package_parts):
            unresolved += 1
            return Resolution(set(), [], unresolved, 0)
        if rel_parts and rel_parts[0] in ("src", "lib"):
            rel_parts = rel_parts[1:]
        base = ".".join(rel_parts + ([x for x in ref.source.split(".") if x] if ref.source else []))
    cand_modules: list[str] = []
    if base:
        cand_modules.append(base)
    for name in ref.names:
        if name == "*":
            continue
        cand_modules.append(f"{base}.{name}" if base else name)
    resolved_any = False
    for candidate in cand_modules:
        target = index.python_modules.get(candidate)
        if target is not None and target != path:
            if target not in targets:
                targets.add(target)
                edges.append((ref.line, target))
            resolved_any = True
    if not resolved_any:
        # Maybe from . import x where x itself resolves as a module in stripped layout.
        unresolved += 1
    return Resolution(targets, edges, unresolved, 0)


def _resolve_js(path: str, ref: ImportRef, index: ModuleIndex) -> Resolution:
    source = ref.source
    if not source.startswith((".", "/")):
        return Resolution(set(), [], 0, 1)
    base_dir = posixpath.dirname(path)
    if source.startswith("/"):
        candidate_base = source.lstrip("/")
    else:
        candidate_base = posixpath.normpath(posixpath.join(base_dir, source))
    if candidate_base.startswith("../"):
        return Resolution(set(), [], 1, 0)
    candidates = [candidate_base]
    for ext in JS_RESOLVE_EXTENSIONS:
        candidates.append(candidate_base + ext)
        candidates.append(posixpath.join(candidate_base, "index" + ext))
    for candidate in candidates:
        if candidate in index.all_paths and candidate != path:
            return Resolution({candidate}, [(ref.line, candidate)], 0, 0)
    return Resolution(set(), [], 1, 0)


def _resolve_cpp(path: str, ref: ImportRef, index: ModuleIndex) -> Resolution:
    inc = ref.source
    base_dir = posixpath.dirname(path)
    candidates = [
        posixpath.normpath(posixpath.join(base_dir, inc)),
        inc,
    ]
    for candidate in candidates:
        if candidate in index.all_paths and candidate != path:
            return Resolution({candidate}, [(ref.line, candidate)], 0, 0)
    by_base = index.cpp_by_basename.get(posixpath.basename(inc), [])
    if len(by_base) == 1 and by_base[0] != path:
        return Resolution({by_base[0]}, [(ref.line, by_base[0])], 0, 0)
    suffix_matches = index.cpp_by_suffix.get(inc, [])
    if len(suffix_matches) == 1 and suffix_matches[0] != path:
        return Resolution({suffix_matches[0]}, [(ref.line, suffix_matches[0])], 0, 0)
    return Resolution(set(), [], 1, 0)


def _resolve_java(path: str, ref: ImportRef, index: ModuleIndex) -> Resolution:
    source = ref.source.strip()
    if not source:
        return Resolution(set(), [], 1, 0)
    wildcard = "wildcard" in ref.names
    is_static = ref.kind == "java_import_static" or "static" in ref.names
    files: list[str] = []
    if wildcard:
        files = list(index.java_by_package.get(source, []))
    else:
        parts = source.split(".")
        candidates = [source]
        if is_static or len(parts) > 1:
            for cut in range(len(parts) - 1, 0, -1):
                candidates.append(".".join(parts[:cut]))
        for candidate in candidates:
            target = index.java_by_fqcn.get(candidate)
            if target is not None:
                files = [target]
                break
            if is_static and candidate in index.java_by_package:
                files = list(index.java_by_package[candidate])
                break
    source_package = java_package_from_path(path)
    targets: set[str] = set()
    edges: list[tuple[int, str]] = []
    for target in files:
        if target == path or java_package_from_path(target) == source_package:
            continue
        if target not in targets:
            targets.add(target)
            edges.append((ref.line, target))
    if not targets and not files:
        return Resolution(set(), [], 0, 1)
    return Resolution(targets, edges, 0, 0)


def resolve_imports(path: str, parsed: ParsedFile, index: ModuleIndex) -> Resolution:
    lang = language_of(path)
    targets: set[str] = set()
    edges: list[tuple[int, str]] = []
    unresolved = external = 0
    for ref in parsed.imports:
        if lang == "python":
            res = _resolve_python(path, ref, index)
        elif lang == "cpp":
            res = _resolve_cpp(path, ref, index)
        elif lang == "java":
            res = _resolve_java(path, ref, index)
        elif lang == "go":
            # Go import cycles are impossible in a compiled package graph (#020).
            res = Resolution(set(), [], 0, 0)
        else:
            res = _resolve_js(path, ref, index)
        targets.update(res.targets)
        edges.extend(res.edges)
        unresolved += res.unresolved
        external += res.external
    return Resolution(targets, edges, unresolved, external)


def scc_cycles(edges: dict[str, set[str]]) -> list[list[str]]:
    """Tarjan SCC; returns only components that contain a cycle (size > 1 or self loop)."""
    index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    low: dict[str, int] = {}
    cyclic: list[list[str]] = []

    def strongconnect(node: str) -> None:
        nonlocal index
        indices[node] = low[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)
        for nxt in sorted(edges[node] if node in edges else set()):
            if nxt not in indices:
                strongconnect(nxt)
                low[node] = min(low[node], low[nxt])
            elif nxt in on_stack:
                low[node] = min(low[node], indices[nxt])
        if low[node] == indices[node]:
            component: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                component.append(w)
                if w == node:
                    break
            if len(component) > 1 or (node in edges and node in edges[node]):
                cyclic.append(sorted(component))

    for node in sorted(edges):
        if node not in indices:
            strongconnect(node)
    cyclic.sort()
    return cyclic


def cycle_outcomes(
    pre_edges: dict[str, set[str]],
    pre_cycles: list[list[str]],
    post_edges: dict[str, set[str]],
    post_cycles: list[list[str]],
) -> dict[str, int]:
    """Compare cyclic SCCs of parent and commit graphs by component sets.

    An unchanged component contributes only new internal edges. A post component
    that contains a complete pre component grew; any other cyclic component is new.
    DECISION 2026-12-19: merged old components count as one grown component;
    edge_in_existing_scc counts new graph edges (source, target), not import lines.
    """
    pre_sets = [frozenset(component) for component in pre_cycles]
    pre_lookup = set(pre_sets)
    scc_new = scc_grown = edge_in_existing_scc = 0
    for component in post_cycles:
        members = frozenset(component)
        if members in pre_lookup:
            for source in component:
                if source not in post_edges:
                    continue
                old_targets = pre_edges[source] if source in pre_edges else set()
                for target in post_edges[source]:
                    if target in members and target not in old_targets:
                        edge_in_existing_scc += 1
        elif any(pre_set <= members for pre_set in pre_sets):
            scc_grown += 1
        else:
            scc_new += 1
    return {
        "scc_new": scc_new,
        "scc_grown": scc_grown,
        "edge_in_existing_scc": edge_in_existing_scc,
    }


@dataclass
class RepoSignals:
    swallowed: list[tuple[str, Occurrence]] = field(default_factory=list)
    deep_if: list[tuple[str, Occurrence]] = field(default_factory=list)
    cycles: list[list[str]] = field(default_factory=list)
    cyclic_files: set[str] = field(default_factory=set)
    cycle_edges: set[tuple[str, int]] = field(default_factory=set)
    parse_errors: int = 0
    syntactic_errors: int = 0
    unresolved_imports: int = 0
    external_imports: int = 0
    edges: dict[str, set[str]] = field(default_factory=dict)


def analyze_parsed_files(
    parsed_files: dict[str, ParsedFile],
    all_own_paths: set[str],
) -> RepoSignals:
    index = ModuleIndex.build(all_own_paths | set(parsed_files))
    result = RepoSignals()
    file_edges: dict[str, list[tuple[int, str]]] = {}
    for path in sorted(parsed_files):
        parsed = parsed_files[path]
        if parsed.parse_error is not None:
            result.parse_errors += 1
        if parsed.syntactic_error:
            result.syntactic_errors += 1
        for occ in parsed.swallowed:
            result.swallowed.append((path, occ))
        for occ in parsed.deep_if:
            result.deep_if.append((path, occ))
        res = resolve_imports(path, parsed, index)
        result.unresolved_imports += res.unresolved
        result.external_imports += res.external
        if res.targets:
            result.edges[path] = set(res.targets)
        for line, target in res.edges:
            file_edges.setdefault(path, []).append((line, target))
    result.cycles = scc_cycles(result.edges)
    for component in result.cycles:
        result.cyclic_files.update(component)
    cyclic_set = set(result.cyclic_files)
    for path, elist in file_edges.items():
        for line, target in elist:
            if path in cyclic_set and target in cyclic_set:
                # Edge lies on a cycle if target can reach path; within one SCC it always can.
                if _same_scc(result.cycles, path, target):
                    result.cycle_edges.add((path, line))
    return result


def _same_scc(cycles: list[list[str]], a: str, b: str) -> bool:
    for comp in cycles:
        if a in comp and b in comp:
            return True
    return False


def file_has_kind(parsed: ParsedFile, kind: str, in_cycle: bool) -> bool:
    if kind == "swallowed_error":
        return bool(parsed.swallowed)
    if kind == "deep_if":
        return bool(parsed.deep_if)
    if kind == "dep_cycle":
        return in_cycle
    raise KeyError(f"unknown kind: {kind}")


def new_occurrences_in_added_lines(
    path: str,
    parsed: ParsedFile,
    added_lines: set[int],
    cycle_lines: set[int],
) -> dict[str, int]:
    swallowed = sum(
        1 for occ in parsed.swallowed
        if any(occ.line <= line <= occ.end_line for line in added_lines)
    )
    deep_if = sum(1 for occ in parsed.deep_if if occ.line in added_lines)
    cycles = sum(1 for line in cycle_lines if line in added_lines)
    return {"swallowed_error": swallowed, "deep_if": deep_if, "dep_cycle": cycles}
