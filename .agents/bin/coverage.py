#!/usr/bin/env python3
# ведомый файл baseline: template/bin/coverage.py; правка — в dgtls/baseline, здесь затирается накатом
"""Что в проекте закрыто, а что забыто: состояние двадцати двух областей.

    .agents/bin/coverage.py             показать состояние
    .agents/bin/coverage.py --open      только незакрытое, по порядку
    .agents/bin/coverage.py --strict    код 1, пока есть незакрытые области
    .agents/bin/coverage.py --selftest  контрольные случаи, без сети

Карта областей — `.agents/checklist/ARCHITECTURE.md`, состояние —
`.agents/coverage.yaml`. Прибор сверяет их между собой и отбивает три вещи,
каждая из которых превращает список в украшение: область, которой нет в
состоянии; «закрыто» без названного доказательства; область в состоянии,
которой нет в карте.

Код возврата: 0 — расхождений нет, 1 — есть (или `--strict` при незакрытых),
2 — ошибка вызова.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CHECKLIST = ROOT / ".agents" / "checklist" / "ARCHITECTURE.md"
STATE = ROOT / ".agents" / "coverage.yaml"

STATES = ("закрыто", "частично", "нет")


def domains_from_checklist(text: str) -> list[tuple[str, str]]:
    """Порядок и имена областей задаёт карта, а не второй список в коде."""
    out = []
    for m in re.finditer(r"^## ([A-Z]{3}) — (.+)$", text, re.M):
        out.append((m.group(1), m.group(2).strip()))
    return out


def audit(order: list[tuple[str, str]], state: dict) -> tuple[list[str], dict]:
    """Расхождения карты и состояния. Возвращает список бед и разбор по состояниям."""
    bad = []
    domains = (state or {}).get("domains") or {}
    known = {code for code, _ in order}

    for code, title in order:
        item = domains.get(code)
        if item is None:
            bad.append(f"{code} — есть в карте, нет в coverage.yaml ({title})")
            continue
        st = str(item.get("state", "")).strip()
        if st not in STATES:
            bad.append(f"{code} — state «{st or 'пусто'}», ожидается одно из: "
                       f"{', '.join(STATES)}")
            continue
        if st == "закрыто" and not str(item.get("proof", "")).strip():
            bad.append(f"{code} — «закрыто» без proof: чем доказано?")

    for code in domains:
        if code not in known:
            bad.append(f"{code} — есть в coverage.yaml, нет в карте областей")

    buckets = {s: [] for s in STATES}
    for code, title in order:
        item = domains.get(code) or {}
        st = str(item.get("state", "")).strip()
        if st in buckets:
            buckets[st].append((code, title, item))
    return bad, buckets


def show(order, buckets, bad, only_open: bool) -> None:
    total = len(order)
    if not only_open:
        for st in STATES:
            for code, title, item in buckets[st]:
                mark = {"закрыто": "ok", "частично": " ~", "нет": " ✗"}[st]
                tail = item.get("proof") or item.get("note") or ""
                print(f"  {mark} {code}  {title[:38]:<38} {tail}")
        print()
    else:
        for st in ("частично", "нет"):
            for code, title, item in buckets[st]:
                print(f"  {code}  {title}")
                note = item.get("note") or ""
                task = item.get("task")
                if note:
                    print(f"        {note}")
                if task:
                    print(f"        задача: {task}")
        print()
    print(f"закрыто {len(buckets['закрыто'])} из {total}, "
          f"частично {len(buckets['частично'])}, нет {len(buckets['нет'])}")
    if bad:
        print("\nрасхождения карты и состояния:")
        for b in bad:
            print(f"  ✗ {b}")


def selftest() -> int:
    order = [("OBS", "наблюдаемость"), ("DEL", "выкладка")]

    ok = {"domains": {"OBS": {"state": "закрыто", "proof": "прибор, 17.08"},
                      "DEL": {"state": "нет"}}}
    bad, buckets = audit(order, ok)
    if bad or len(buckets["закрыто"]) != 1 or len(buckets["нет"]) != 1:
        print(f"ПАДЕНИЕ: чистое состояние признано плохим — {bad}", file=sys.stderr)
        return 1
    print("контрольный случай: заполненное состояние не тревожит")

    for name, state, want in [
        ("«закрыто» без доказательства",
         {"domains": {"OBS": {"state": "закрыто"}, "DEL": {"state": "нет"}}},
         "без proof"),
        ("область пропущена",
         {"domains": {"DEL": {"state": "нет"}}},
         "нет в coverage.yaml"),
        ("лишняя область",
         {"domains": {"OBS": {"state": "нет"}, "DEL": {"state": "нет"},
                      "ZZZ": {"state": "нет"}}},
         "нет в карте"),
        ("непонятное состояние",
         {"domains": {"OBS": {"state": "почти"}, "DEL": {"state": "нет"}}},
         "ожидается одно из"),
    ]:
        bad, _ = audit(order, state)
        if not any(want in b for b in bad):
            print(f"ПАДЕНИЕ: не замечено — {name}: {bad}", file=sys.stderr)
            return 1
        print(f"контрольный случай: замечено — {name}")

    # Порядок и состав областей задаёт карта: разбор её заголовков обязан
    # выдерживать соседний текст.
    got = domains_from_checklist("# карта\n\n## OBS — наблюдаемость\n\ntext\n"
                                 "## Порядок первого часа\n\n## DEL — выкладка\n")
    if got != [("OBS", "наблюдаемость"), ("DEL", "выкладка")]:
        print(f"ПАДЕНИЕ: разбор карты дал {got}", file=sys.stderr)
        return 1
    print("контрольный случай: раздел без кода области не считается областью")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="coverage", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--open", action="store_true", dest="only_open",
                    help="только незакрытые области")
    ap.add_argument("--strict", action="store_true",
                    help="код 1, пока есть незакрытые области")
    ap.add_argument("--selftest", action="store_true", help="контрольные случаи")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    for path, what in ((CHECKLIST, "карты областей"), (STATE, "состояния")):
        if not path.exists():
            print(f"нет {what}: {path} — накатить baseline", file=sys.stderr)
            return 2

    order = domains_from_checklist(CHECKLIST.read_text(encoding="utf-8"))
    if not order:
        print(f"в {CHECKLIST} не нашлось ни одной области", file=sys.stderr)
        return 2
    state = yaml.safe_load(STATE.read_text(encoding="utf-8")) or {}

    bad, buckets = audit(order, state)
    show(order, buckets, bad, args.only_open)

    if bad:
        return 1
    if args.strict and (buckets["нет"] or buckets["частично"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
