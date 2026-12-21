from __future__ import annotations

from archmimicry.commits import KINDS
from archmimicry.debt_kinds_031 import extra_of
from archmimicry.parsing import parse_file


def test_wave1_kinds_stay_three():
    assert KINDS == ("swallowed_error", "deep_if", "dep_cycle")


def test_python_old_empty_except_unchanged():
    parsed = parse_file(
        "a.py",
        "def f(x):\n    try:\n        return int(x)\n    except Exception:\n        pass\n",
    )
    assert [occ.detail for occ in parsed.swallowed] == ["empty_except"]
    assert extra_of(parsed, "broad_except_silent")
    assert extra_of(parsed, "bare_except") == []


def test_python_card_dirty():
    dirty = parse_file("dirty.py", "\n".join([
        "def add_item(item, bucket=[]):",
        "    bucket.append(item)",
        "    return bucket",
        "def load_user(user_id):",
        "    return store.get(user_id)",
        "def timeout_s(cfg):",
        "    return cfg.get('timeout_s', 30)",
        "def fetch_rate(pair):",
        "    return requests.get(f'https://rates.example.invalid/{pair}').json()",
        "def refund_deadline(order):",
        "    if os.getenv('PAYMENTS_FAST_REFUND') == '1':",
        "        return 60",
        "    return 3600",
        "try:",
        "    work()",
        "except:",
        "    recover()",
        "try:",
        "    payload = load()",
        "except Exception:",
        "    payload = {}",
    ]))
    assert extra_of(dirty, "mutable_default")
    assert extra_of(dirty, "untyped_public")
    assert extra_of(dirty, "read_default")
    assert extra_of(dirty, "call_without_deadline")
    assert extra_of(dirty, "env_in_rule")
    assert extra_of(dirty, "bare_except")
    assert extra_of(dirty, "broad_except_silent")


def test_python_card_clean():
    clean = parse_file("clean.py", "\n".join([
        "def add_item(item, bucket=None):",
        "    if bucket is None:",
        "        bucket = []",
        "    bucket.append(item)",
        "    return bucket",
        "def load_user(user_id: str) -> User:",
        "    return store[user_id]",
        "def timeout_s(cfg):",
        "    if 'timeout_s' not in cfg:",
        "        raise ConfigError('timeout_s missing')",
        "    return cfg['timeout_s']",
        "def fetch_rate(pair):",
        "    return requests.get(",
        "        f'https://rates.example.invalid/{pair}', timeout=(3, 10)",
        "    ).json()",
        "def refund_deadline(order, settings):",
        "    return settings.fast_refund_seconds",
        "try:",
        "    work()",
        "except Exception as exc:",
        "    logger.exception('work failed')",
        "    raise",
        "value = flag or default",
    ]))
    typed = parse_file(
        "typed.py",
        "def load_user(user_id: str) -> User:\n    return store[user_id]\n",
    )
    assert extra_of(clean, "mutable_default") == []
    assert extra_of(typed, "untyped_public") == []
    assert extra_of(clean, "read_default") == []
    assert extra_of(clean, "call_without_deadline") == []
    assert extra_of(clean, "env_in_rule") == []
    assert extra_of(clean, "bare_except") == []
    assert extra_of(clean, "broad_except_silent") == []


def test_python_or_default_is_not_read_default():
    parsed = parse_file("a.py", "value = flag or default\n")
    assert extra_of(parsed, "read_default") == []


def test_python_settings_env_is_not_env_in_rule():
    parsed = parse_file("settings.py", "TOKEN = os.getenv('TOKEN')\n")
    assert extra_of(parsed, "env_in_rule") == []


def test_ts_old_empty_catch_unchanged_and_hidden():
    parsed = parse_file("a.ts", "function f(x) { try { return g(x); } catch (e) { } }\n")
    assert [occ.detail for occ in parsed.swallowed] == ["empty_catch"]
    assert [occ.detail for occ in parsed.caught_hidden] == ["empty_catch"]


def test_ts_card_dirty():
    dirty = parse_file("dirty.ts", "\n".join([
        "function findFile(dir: string): string | null {",
        "  try {",
        "    return fs.readdirSync(dir)[0];",
        "  } catch (error) {",
        "    return null;",
        "  }",
        "}",
        "function greet(props: any) {",
        "  return props.name;",
        "}",
        "const body = (await response.json()) as ServiceBody;",
        "const name = user!.name;",
        "// @ts-ignore",
        "callBroken(value);",
        "function timeoutMs(cfg: Config): number {",
        "  return cfg.timeoutMs ?? 30000;",
        "}",
        "fetch('/rates');",
        "const token = process.env.TOKEN;",
        "load().catch(() => {});",
    ]))
    assert dirty.caught_hidden
    assert extra_of(dirty, "explicit_any")
    assert extra_of(dirty, "as_on_external")
    assert extra_of(dirty, "non_null_assertion")
    assert extra_of(dirty, "ts_ignore")
    assert extra_of(dirty, "read_default")
    assert extra_of(dirty, "call_without_deadline")
    assert extra_of(dirty, "env_in_rule")


def test_ts_card_clean():
    clean = parse_file("clean.ts", "\n".join([
        "function findFile(dir: string): string {",
        "  try {",
        "    return fs.readdirSync(dir)[0];",
        "  } catch (error) {",
        "    logger.error('readdir failed', error);",
        "    throw error;",
        "  }",
        "}",
        "function greet(props: { name: string }) {",
        "  return props.name;",
        "}",
        "const body = ServiceBody.parse(await response.json());",
        "if (user === undefined) {",
        "  throw new Error('user missing');",
        "}",
        "const name = user.name;",
        "callFixed(value);",
        "function timeoutMs(cfg: Config): number {",
        "  if (cfg.timeoutMs === undefined) {",
        "    throw new Error('timeoutMs missing');",
        "  }",
        "  return cfg.timeoutMs;",
        "}",
        "fetch('/rates', { signal });",
        "const token = settings.token;",
        "const flag = left || right;",
    ]))
    assert clean.caught_hidden == []
    assert extra_of(clean, "explicit_any") == []
    assert extra_of(clean, "as_on_external") == []
    assert extra_of(clean, "non_null_assertion") == []
    assert extra_of(clean, "ts_ignore") == []
    assert extra_of(clean, "read_default") == []
    assert extra_of(clean, "call_without_deadline") == []
    assert extra_of(clean, "env_in_rule") == []


def test_ts_or_is_not_read_default():
    parsed = parse_file("a.ts", "const flag = left || right;\n")
    assert extra_of(parsed, "read_default") == []


def test_js_untyped_function_is_not_a_kind():
    parsed = parse_file("a.js", "function greet(props) { return props.name; }\n")
    assert extra_of(parsed, "explicit_any") == []
    assert extra_of(parsed, "untyped_public") == []


def test_java_caught_hidden_stays_java_rule():
    parsed = parse_file(
        "A.java",
        "class A { void f() { try { a(); } catch (Exception e) { return; } } }\n",
    )
    assert parsed.caught_hidden
    assert extra_of(parsed, "explicit_any") == []
