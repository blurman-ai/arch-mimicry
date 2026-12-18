from __future__ import annotations

from archmimicry.parsing import parse_file
from archmimicry.signals import analyze_parsed_files, scc_cycles


def test_python_swallowed_and_deep_if(cfg):
    text = '''def f(x):
    if x:                      # depth 1
        if x > 1:              # depth 2
            if x > 2:          # depth 3
                pass
        elif x < 0:            # same depth 2, no increase
            if x < -1:         # depth 3
                pass
    try:
        g()
    except Exception:
        pass
    except ValueError:
        return 1
    # if inside a comment does not count
    s = "catch (e) {}"
    return s
'''
    parsed = parse_file("app.py", text)
    assert [o.line for o in parsed.swallowed] == [11]
    assert {o.line for o in parsed.deep_if} == {4, 7}
    signals = analyze_parsed_files({"app.py": parsed}, {"app.py"})
    assert len(signals.swallowed) == 1
    assert len(signals.deep_if) == 2


def test_typescript_catch_and_if_parse_tree():
    text = '''export function f(x: number) {
  if (x) {
    if (x > 1) {
      if (x > 2) { return 1; }
    }
  } else if (x < 0) {
    return 2;
  }
  // if (a) { if (b) { if (c) {} } }
  const s = "catch (e) {}";
  try { g(); } catch (e) {}
  try { g(); } catch (e) { /* comment */ }
  try { g(); } catch (e) { log(e); }
}
'''
    parsed = parse_file("app.ts", text)
    assert len(parsed.swallowed) == 2
    assert len(parsed.deep_if) == 1
    assert parsed.deep_if[0].line == 4


def test_cpp_catch_and_preprocessor_ignored():
    text = '''#include "b.h"
#if 1
#if 2
#if 3
#endif
#endif
#endif
void f(int a) {
  if (a) {
    if (a > 1) {
      if (a > 2) { }
    }
  } else if (a < 0) {
    return;
  }
  try { g(); } catch (...) {}
  try { g(); } catch (...) { handle(); }
}
'''
    parsed = parse_file("a.cpp", text)
    assert len(parsed.swallowed) == 1
    assert len(parsed.deep_if) == 1
    assert parsed.imports[0].source == "b.h"


def test_python_import_cycle_and_src_layout():
    files = {
        "src/app/__init__.py": "from . import service\n",
        "src/app/service.py": "import app.util\n",
        "src/app/util.py": "from app import service\n",
        "src/app/clean.py": "import os\n",
    }
    parsed = {path: parse_file(path, text) for path, text in files.items()}
    signals = analyze_parsed_files(parsed, set(files))
    assert len(signals.cycles) == 1
    assert set(signals.cycles[0]) == {"src/app/__init__.py", "src/app/service.py", "src/app/util.py"}
    assert len(signals.cyclic_files) == 3


def test_typescript_import_cycle_and_external_ignored():
    files = {
        "src/a.ts": 'import { b } from "./b";\n',
        "src/b.ts": 'import { a } from "./a";\nimport React from "react";\n',
        "src/c.ts": 'import { a } from "./a";\n',
    }
    parsed = {path: parse_file(path, text) for path, text in files.items()}
    signals = analyze_parsed_files(parsed, set(files))
    assert signals.external_imports == 1
    assert len(signals.cycles) == 1
    assert set(signals.cycles[0]) == {"src/a.ts", "src/b.ts"}


def test_cpp_include_cycle():
    files = {
        "include/a.h": '#include "b.h"\n',
        "include/b.h": '#include "../include/a.h"\n',
    }
    parsed = {path: parse_file(path, text) for path, text in files.items()}
    signals = analyze_parsed_files(parsed, set(files))
    assert len(signals.cycles) == 1
    assert set(signals.cycles[0]) == {"include/a.h", "include/b.h"}


def test_scc_detects_self_loop():
    assert scc_cycles({"a.py": {"a.py"}}) == [["a.py"]]
    assert scc_cycles({"a.py": {"b.py"}, "b.py": set()}) == []
