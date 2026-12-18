#!/usr/bin/env python3
# ведомый файл baseline: template/bin/mockup-inventory.py; правка — в dgtls/baseline, здесь затирается накатом
"""Черновая опись HTML-макета для разбора по `.agents/rules/14-specs.md`.

    .agents/bin/mockup-inventory.py <макет.html>     опись в stdout
    .agents/bin/mockup-inventory.py --selftest       контрольные случаи

Прибор читает файл как текст и собирает видимые разметкой элементы: заголовки,
кнопки, ссылки и поля. В HTML-прототипах часть экранов лежит внутри JS-строк —
они тоже попадают в черновик. Это не доказательство полноты: скрытые состояния,
критерии приёмки и справочники человек дописывает в `items` руками, а лишнее
демонстрационное удаляет. Готовая опись называется полем `inventory` в записи
макета, и её полноту против `gap_table` проверяет `specs-check.py`.
"""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path

import yaml

PAIRED = re.compile(
    r"<(?P<tag>button|a|textarea|select|h[1-3])\b(?P<attrs>[^>]*)>(?P<body>.*?)</(?P=tag)>",
    re.IGNORECASE | re.DOTALL,
)
SINGLE = re.compile(r"<input\b(?P<attrs>[^>]*)/?>", re.IGNORECASE | re.DOTALL)
ATTR = r"\b{name}\s*=\s*([\"'])(.*?)\1"
TAGS = re.compile(r"<[^>]+>")
SPACE = re.compile(r"\s+")
INTERPOLATION = re.compile(r"\$\{[^{}]*\}")

KIND = {
    "button": "action",
    "a": "action",
    "input": "field",
    "textarea": "field",
    "select": "field",
}


def attribute(attrs: str, name: str) -> str:
    found = re.search(ATTR.format(name=re.escape(name)), attrs, re.IGNORECASE | re.DOTALL)
    return html.unescape(found.group(2)).strip() if found else ""


def clean(text: str) -> str:
    text = INTERPOLATION.sub(" ", text)
    text = TAGS.sub(" ", text)
    return SPACE.sub(" ", html.unescape(text)).strip()[:120]


def label(tag: str, attrs: str, body: str) -> str:
    text = clean(body)
    if text:
        return text
    for name in ("aria-label", "placeholder", "title", "name", "value"):
        if value := attribute(attrs, name):
            return clean(value)
    return tag


def parse(text: str) -> list[dict[str, str]]:
    """Машинные кандидаты в опись; повтор одного элемента шаблона даёт одну строку."""
    found: list[tuple[int, str, str, str]] = []
    for match in PAIRED.finditer(text):
        tag = match.group("tag").lower()
        found.append((match.start(), tag, match.group("attrs"), match.group("body")))
    for match in SINGLE.finditer(text):
        found.append((match.start(), "input", match.group("attrs"), ""))

    items = []
    seen = set()
    for _, tag, attrs, body in sorted(found):
        name = label(tag, attrs, body)
        key = (tag, name)
        if key in seen:
            continue
        seen.add(key)
        items.append({"kind": "screen" if tag.startswith("h") else KIND[tag], "label": name})
    return [
        {"id": f"M{no:03d}", **item, "source": "machine"}
        for no, item in enumerate(items, 1)
    ]


def selftest() -> int:
    sample = """
    <h1>Экран запуска</h1><button class="btn">Запустить</button>
    <input placeholder="Название ролика"><textarea>Текст брифа</textarea>
    <script>const x = `<button>Взять в производство</button><h2>Пакет сценария</h2>`</script>
    <button>Запустить</button>
    """
    items = parse(sample)
    labels = {item["label"] for item in items}
    expected = {"Экран запуска", "Запустить", "Название ролика", "Текст брифа", "Взять в производство", "Пакет сценария"}
    missing = expected - labels
    duplicates = len([item for item in items if item["label"] == "Запустить"]) != 1
    bad_ids = len({item["id"] for item in items}) != len(items)
    bad_source = any(item["source"] != "machine" for item in items)
    if missing or duplicates or bad_ids or bad_source:
        print(f"✗ mockup-inventory: missing={sorted(missing)}, duplicates={duplicates}, bad_ids={bad_ids}, bad_source={bad_source}")
        return 1
    print("✓ mockup-inventory: контрольные случаи")
    return 0


def main(argv: list[str]) -> int:
    if argv[1:2] == ["--selftest"]:
        return selftest()
    if len(argv) != 2:
        print(__doc__.strip().splitlines()[3].strip(), file=sys.stderr)
        return 2
    path = Path(argv[1])
    if not path.is_file():
        print(f"нет файла: {path}", file=sys.stderr)
        return 2
    items = parse(path.read_text(encoding="utf-8"))
    print("# Черновик описи: убрать демонстрационное, добавить скрытые состояния и критерии.")
    print("# id можно переименовать в предметные; source: manual ставится у строк, добавленных руками.")
    print(yaml.safe_dump({"items": items}, allow_unicode=True, sort_keys=False), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
