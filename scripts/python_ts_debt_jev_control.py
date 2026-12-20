#!/usr/bin/env python3
"""Jev-1.16 dirty/clean control for #031 candidate cards.

A candidate whose dirty example is not dirty, or whose clean example is not
clean, stays out of the kind list. Card text is not rewritten after the run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import jev_prefilter as jp  # noqa: E402

CARDS_PATH = ROOT / "docs/research/jev_kind_cards_python_ts_031.md"
REQUIRED = (
    "**Search:**", "**Questions:**", "**Dirty if:**", "**Does not count:**",
    "**Dirty:**", "**Clean:**",
)

CONTROL_CASES = (
    {"id": "p1-dirty", "card": "P1", "kind": "bare_except", "expect": "dirty",
     "path": "app/work.py", "lang": "python",
     "after": "try:\n    work()\nexcept:\n    recover()\n"},
    {"id": "p1-clean", "card": "P1", "kind": "bare_except", "expect": "clean",
     "path": "app/work.py", "lang": "python",
     "after": "try:\n    work()\nexcept Exception as exc:\n    logger.exception('work failed')\n    raise\n"},
    {"id": "p2-dirty", "card": "P2", "kind": "broad_except_silent", "expect": "dirty",
     "path": "app/load.py", "lang": "python",
     "after": "try:\n    payload = load()\nexcept Exception:\n    payload = {}\n"},
    {"id": "p2-clean", "card": "P2", "kind": "broad_except_silent", "expect": "clean",
     "path": "app/load.py", "lang": "python",
     "after": "try:\n    payload = load()\nexcept Exception:\n    logger.exception('load failed')\n    raise\n"},
    {"id": "p3-dirty", "card": "P3", "kind": "mutable_default", "expect": "dirty",
     "path": "app/bucket.py", "lang": "python",
     "after": "def add_item(item, bucket=[]):\n    bucket.append(item)\n    return bucket\n"},
    {"id": "p3-clean", "card": "P3", "kind": "mutable_default", "expect": "clean",
     "path": "app/bucket.py", "lang": "python",
     "after": "def add_item(item, bucket=None):\n    if bucket is None:\n        bucket = []\n    bucket.append(item)\n    return bucket\n"},
    {"id": "p4-dirty", "card": "P4", "kind": "untyped_public", "expect": "dirty",
     "path": "app/users.py", "lang": "python",
     "after": "def load_user(user_id):\n    return store.get(user_id)\n"},
    {"id": "p4-clean", "card": "P4", "kind": "untyped_public", "expect": "clean",
     "path": "app/users.py", "lang": "python",
     "after": "def load_user(user_id: str) -> User:\n    return store.get(user_id)\n"},
    {"id": "p5-dirty", "card": "P5", "kind": "star_import", "expect": "dirty",
     "path": "app/api.py", "lang": "python",
     "after": "from helpers import *\n"},
    {"id": "p5-clean", "card": "P5", "kind": "star_import", "expect": "clean",
     "path": "app/api.py", "lang": "python",
     "after": "from helpers import load_user, save_user\n"},
    {"id": "p6-dirty", "card": "P6", "kind": "global_write", "expect": "dirty",
     "path": "app/cache.py", "lang": "python",
     "after": "cache = {}\n\ndef remember(key, value):\n    global cache\n    cache[key] = value\n"},
    {"id": "p6-clean", "card": "P6", "kind": "global_write", "expect": "clean",
     "path": "app/cache.py", "lang": "python",
     "after": "def remember(cache, key, value):\n    cache[key] = value\n"},
    {"id": "p7-dirty", "card": "P7", "kind": "open_without_with", "expect": "dirty",
     "path": "app/io.py", "lang": "python",
     "after": "def read_text(path):\n    fh = open(path)\n    return fh.read()\n"},
    {"id": "p7-clean", "card": "P7", "kind": "open_without_with", "expect": "clean",
     "path": "app/io.py", "lang": "python",
     "after": "def read_text(path):\n    with open(path) as fh:\n        return fh.read()\n"},
    {"id": "p8-dirty", "card": "P8", "kind": "eval_exec", "expect": "dirty",
     "path": "app/run.py", "lang": "python",
     "after": "def run_user(code):\n    return eval(code)\n"},
    {"id": "p8-clean", "card": "P8", "kind": "eval_exec", "expect": "clean",
     "path": "app/run.py", "lang": "python",
     "after": "def run_user(code):\n    return ast.literal_eval(code)\n"},
    {"id": "p9-dirty", "card": "P9", "kind": "read_default", "expect": "dirty",
     "path": "app/cfg.py", "lang": "python",
     "after": "def timeout_s(cfg):\n    return cfg.get('timeout_s', 30)\n"},
    {"id": "p9-clean", "card": "P9", "kind": "read_default", "expect": "clean",
     "path": "app/cfg.py", "lang": "python",
     "after": "def timeout_s(cfg):\n    if 'timeout_s' not in cfg:\n        raise ConfigError('timeout_s missing')\n    return cfg['timeout_s']\n"},
    {"id": "t1-dirty", "card": "T1", "kind": "caught_hidden", "expect": "dirty",
     "path": "src/files.ts", "lang": "ts",
     "after": "function findFile(dir: string): string | null {\n  try {\n    return fs.readdirSync(dir)[0] ?? null;\n  } catch (error) {\n    return null;\n  }\n}\n"},
    {"id": "t1-clean", "card": "T1", "kind": "caught_hidden", "expect": "clean",
     "path": "src/files.ts", "lang": "ts",
     "after": "function findFile(dir: string): string {\n  try {\n    return fs.readdirSync(dir)[0];\n  } catch (error) {\n    logger.error('readdir failed', error);\n    throw error;\n  }\n}\n"},
    {"id": "t1-promise-dirty", "card": "T1", "kind": "caught_hidden", "expect": "dirty",
     "path": "src/mail.ts", "lang": "ts",
     "after": "const body = await response.json().catch(() => null);\n"},
    {"id": "t2-dirty", "card": "T2", "kind": "explicit_any", "expect": "dirty",
     "path": "src/greet.ts", "lang": "ts",
     "after": "function greet(props: any) {\n  return props.name;\n}\n"},
    {"id": "t2-clean", "card": "T2", "kind": "explicit_any", "expect": "clean",
     "path": "src/greet.ts", "lang": "ts",
     "after": "function greet(props: { name: string }) {\n  return props.name;\n}\n"},
    {"id": "t3-dirty", "card": "T3", "kind": "as_on_external", "expect": "dirty",
     "path": "src/http.ts", "lang": "ts",
     "after": "const body = (await response.json()) as ServiceBody;\n"},
    {"id": "t3-clean", "card": "T3", "kind": "as_on_external", "expect": "clean",
     "path": "src/http.ts", "lang": "ts",
     "after": "const body = ServiceBody.parse(await response.json());\n"},
    {"id": "t4-dirty", "card": "T4", "kind": "non_null_assertion", "expect": "dirty",
     "path": "src/user.ts", "lang": "ts",
     "after": "const name = user!.name;\n"},
    {"id": "t4-clean", "card": "T4", "kind": "non_null_assertion", "expect": "clean",
     "path": "src/user.ts", "lang": "ts",
     "after": "if (user === undefined) {\n  throw new Error('user missing');\n}\nconst name = user.name;\n"},
    {"id": "t5-dirty", "card": "T5", "kind": "ts_ignore", "expect": "dirty",
     "path": "src/call.ts", "lang": "ts",
     "after": "// @ts-ignore\ncallBroken(value);\n"},
    {"id": "t5-clean", "card": "T5", "kind": "ts_ignore", "expect": "clean",
     "path": "src/call.ts", "lang": "ts",
     "after": "callFixed(value);\n"},
    {"id": "t6-dirty", "card": "T6", "kind": "read_default", "expect": "dirty",
     "path": "src/cfg.ts", "lang": "ts",
     "after": "function timeoutMs(cfg: Config): number {\n  return cfg.timeoutMs ?? 30000;\n}\n"},
    {"id": "t6-clean", "card": "T6", "kind": "read_default", "expect": "clean",
     "path": "src/cfg.ts", "lang": "ts",
     "after": "function timeoutMs(cfg: Config): number {\n  if (cfg.timeoutMs === undefined) {\n    throw new Error('timeoutMs missing');\n  }\n  return cfg.timeoutMs;\n}\n"},
    {"id": "s1-dirty", "card": "S1", "kind": "call_without_deadline", "expect": "dirty",
     "path": "app/rates.py", "lang": "python",
     "after": "def fetch_rate(pair):\n    return requests.get(f'https://rates.example.invalid/{pair}').json()\n"},
    {"id": "s1-clean", "card": "S1", "kind": "call_without_deadline", "expect": "clean",
     "path": "app/rates.py", "lang": "python",
     "after": "def fetch_rate(pair):\n    return requests.get(f'https://rates.example.invalid/{pair}', timeout=(3, 10)).json()\n"},
    {"id": "s2-dirty", "card": "S2", "kind": "env_in_rule", "expect": "dirty",
     "path": "app/refund.py", "lang": "python",
     "after": "def refund_deadline(order):\n    if os.getenv('PAYMENTS_FAST_REFUND') == '1':\n        return 60\n    return 3600\n"},
    {"id": "s2-clean", "card": "S2", "kind": "env_in_rule", "expect": "clean",
     "path": "app/refund.py", "lang": "python",
     "after": "def refund_deadline(order, settings):\n    return settings.fast_refund_seconds\n"},
)


def load_cards(path: Path) -> jp.Cards:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    procedure: list[str] = []
    inside = False
    for line in lines:
        if line.strip() == "## Procedure":
            inside = True
            continue
        if inside and line.strip() == "---":
            break
        if inside:
            procedure.append(line)
    if not "".join(procedure).strip():
        raise ValueError(f"{path}: no Procedure section")
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    kinds: dict[str, str] = {}
    for line in lines:
        match = re.match(r"^## ([A-Z]\d+)\. ", line)
        if match:
            current = match.group(1)
            blocks[current] = [line]
        elif line.startswith("## "):
            current = None
        elif current is not None:
            blocks[current].append(line)
    cards: dict[str, str] = {}
    for card_id, body_lines in blocks.items():
        body = "\n".join(body_lines).strip()
        missing = [section for section in REQUIRED if section not in body]
        if missing:
            raise ValueError(f"{path}: card {card_id} lacks {missing}")
        declared = re.search(r"\*\*Kind:\*\*\s*`([^`]+)`", body)
        if declared is None:
            raise ValueError(f"{path}: card {card_id} has no Kind")
        kinds[card_id] = declared.group(1)
        cards[card_id] = body
    expected = {case["card"] for case in CONTROL_CASES}
    if set(cards) != expected:
        raise ValueError(f"{path}: cards {sorted(cards)} != {sorted(expected)}")
    return jp.Cards(
        "\n".join(procedure).strip(), cards,
        hashlib.sha256(text.encode("utf-8")).hexdigest()[:12],
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cards", default=str(CARDS_PATH))
    parser.add_argument("--work", default=str(ROOT / "tmp/031_inventory/jev_control"))
    parser.add_argument("--provider", default="opencode-go-1.16")
    parser.add_argument("--key-file", default=str(Path.home() / ".config/jev/jev.env"))
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--max-attempts", type=int, default=1)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    cards = load_cards(Path(args.cards))
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    client = None
    if not args.dry_run:
        client = jp.JevClient(
            args.provider, cache_dir=work, key_file=Path(args.key_file),
            timeout=args.timeout, max_attempts=args.max_attempts,
        )
    rows = []
    failed = []
    for case in CONTROL_CASES:
        before = "# previous version\n"
        material = jp.Material(
            commit_message="update handler",
            own_diff="+" + case["after"].replace("\n", "\n+"),
            before=before,
            after=case["after"],
            path=case["path"],
        )
        prompt = jp.build_kind_prompt(cards, case["card"], material)
        record = {
            "id": case["id"],
            "card": case["card"],
            "kind": case["kind"],
            "expect": case["expect"],
            "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            "cards_sha": cards.sha,
        }
        if args.dry_run:
            record["label"] = ""
        else:
            answer = client.ask(prompt)
            if answer is None:
                raise SystemExit(f"Jev stopped on {case['id']}: {client.stop_reason}")
            record["label"] = answer["choice"]
            record["p_dirty"] = float(answer["probabilities"]["dirty"])
            record["p_clean"] = float(answer["probabilities"]["clean"])
            if answer["choice"] != case["expect"]:
                failed.append(case["id"])
        rows.append(record)
        print(json.dumps(record, ensure_ascii=False), flush=True)
    out = work / "jev_control.json"
    payload = {
        "provider": args.provider,
        "model": None if client is None else client.model,
        "live_calls": 0 if client is None else client.live_calls,
        "cache_hits": 0 if client is None else client.cache_hits,
        "failed": failed,
        "cases": rows,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"failed": failed, "n": len(rows)}, ensure_ascii=False), flush=True)
    return 3 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
