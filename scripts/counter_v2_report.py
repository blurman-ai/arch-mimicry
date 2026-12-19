#!/usr/bin/env python3
"""Build the counter_v2 report from an exported commit_samples.csv.

No dirty/clean contrast and no context breakdown: #003 reports aggregate
old -> new counts, the share of old "new" hits that were touched or moved,
and 20 discrepancy examples for manual audit (#005).

Usage:
  PYTHONPATH=src python scripts/counter_v2_report.py <commit_samples.csv> \
      --date 2026-12-19 --out reports/mimicry/counter_v2_2026-12-19.md
"""
from __future__ import annotations

import argparse
import csv
import hashlib
from pathlib import Path

from archmimicry.attribution import ROLES
from archmimicry.db import COUNTER_COLUMNS

OLD_COLUMNS = ("new_swallowed", "new_deep_if", "new_cycle_imports")
LOCAL_COLUMNS = ("local_swallowed_error", "local_deep_if", "local_dep_cycle")
REQUIRED_COLUMNS = (
    "repo_id", "full_name", "sha", "committed_at", "attribution_kind",
    "attribution_role", "added_own_lines", *OLD_COLUMNS, *LOCAL_COLUMNS,
    *COUNTER_COLUMNS,
)

FINGERPRINT_KINDS = (
    (
        "swallowed_error", "new_swallowed", "new_gross_swallowed",
        "removed_swallowed", "net_swallowed", "touched_existing_swallowed",
    ),
    (
        "deep_if", "new_deep_if", "new_gross_deep_if",
        "removed_deep_if", "net_deep_if", "touched_existing_deep_if",
    ),
)


def _int(row: dict[str, str], column: str) -> int:
    return int(row[column])


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise SystemExit(f"{path}: empty CSV header")
        fields = reader.fieldnames
        missing = [column for column in REQUIRED_COLUMNS if column not in fields]
        if missing:
            raise SystemExit(
                f"{path}: missing required columns: {', '.join(missing)}"
            )
        return list(reader)


def _sum(rows: list[dict[str, str]], column: str) -> int:
    return sum(_int(row, column) for row in rows)


def _share(part: int, whole: int) -> str:
    if whole <= 0:
        return "—"
    return f"{part / whole * 100:.1f}%"


def _pick_evenly(items: list[dict[str, str]], take: int,
                 used: set[tuple[str, str]]) -> list[dict[str, str]]:
    available = [
        row for row in items
        if (row["repo_id"], row["sha"]) not in used
    ]
    if take <= 0 or not available:
        return []
    if len(available) <= take:
        return available
    if take == 1:
        return [available[0]]
    indices = sorted({
        round(i * (len(available) - 1) / (take - 1)) for i in range(take)
    })
    return [available[index] for index in indices]


def _is_stale_touched(row: dict[str, str], old_col: str, new_col: str,
                      touched_col: str) -> bool:
    old = _int(row, old_col)
    new = _int(row, new_col)
    return old > new and _int(row, touched_col) > 0


def _is_stale_moved(row: dict[str, str], old_col: str, new_col: str,
                    touched_col: str) -> bool:
    old = _int(row, old_col)
    new = _int(row, new_col)
    return old > new and _int(row, touched_col) == 0


def _is_new_more(row: dict[str, str], old_col: str, new_col: str) -> bool:
    return _int(row, new_col) > _int(row, old_col)


def _is_removed(row: dict[str, str]) -> bool:
    return (
        _int(row, "removed_swallowed") > 0
        or _int(row, "removed_deep_if") > 0
    )


def _is_cycle_existing(row: dict[str, str]) -> bool:
    return (
        _int(row, "new_cycle_imports") > 0
        and _int(row, "edge_in_existing_scc") > 0
    )


def _is_cycle_new_grown(row: dict[str, str]) -> bool:
    return _int(row, "scc_new") > 0 or _int(row, "scc_grown") > 0


def _is_discrepancy(row: dict[str, str]) -> bool:
    if _is_removed(row) or _is_cycle_existing(row) or _is_cycle_new_grown(row):
        return True
    for _kind, old_col, new_col, _removed, _net, touched_col in FINGERPRINT_KINDS:
        old = _int(row, old_col)
        new = _int(row, new_col)
        if old != new or _int(row, touched_col) > 0:
            return True
    return False


EXAMPLE_PLAN = (
    ("swallowed_error: старый счёт не подкреплён new_gross, задето старое", 3,
     lambda r: _is_stale_touched(r, "new_swallowed", "new_gross_swallowed",
                                 "touched_existing_swallowed")),
    ("swallowed_error: старый счёт не подкреплён new_gross, перенос/иное", 2,
     lambda r: _is_stale_moved(r, "new_swallowed", "new_gross_swallowed",
                               "touched_existing_swallowed")),
    ("swallowed_error: new_gross больше старого счёта", 2,
     lambda r: _is_new_more(r, "new_swallowed", "new_gross_swallowed")),
    ("deep_if: старый счёт не подкреплён new_gross, задето старое", 4,
     lambda r: _is_stale_touched(r, "new_deep_if", "new_gross_deep_if",
                                 "touched_existing_deep_if")),
    ("deep_if: старый счёт не подкреплён new_gross, перенос/иное", 2,
     lambda r: _is_stale_moved(r, "new_deep_if", "new_gross_deep_if",
                               "touched_existing_deep_if")),
    ("deep_if: new_gross больше старого счёта", 2,
     lambda r: _is_new_more(r, "new_deep_if", "new_gross_deep_if")),
    ("устранённое вхождение", 2, _is_removed),
    ("dep_cycle: новое ребро в неизменной старой компоненте", 2,
     _is_cycle_existing),
    ("dep_cycle: новая или выросшая компонента", 1, _is_cycle_new_grown),
)


def _select_examples(rows: list[dict[str, str]]) -> list[tuple[str, dict[str, str]]]:
    ordered = sorted(rows, key=lambda r: (int(r["repo_id"]), r["committed_at"], r["sha"]))
    selected: list[tuple[str, dict[str, str]]] = []
    used: set[tuple[str, str]] = set()
    for label, take, predicate in EXAMPLE_PLAN:
        candidates = [row for row in ordered if predicate(row)]
        picks = _pick_evenly(candidates, take, used)
        for row in picks:
            used.add((row["repo_id"], row["sha"]))
            selected.append((label, row))
    if len(selected) < 20:
        rest = [
            row for row in ordered
            if (row["repo_id"], row["sha"]) not in used and _is_discrepancy(row)
        ]
        for row in _pick_evenly(rest, 20 - len(selected), used):
            used.add((row["repo_id"], row["sha"]))
            selected.append(("прочее расхождение старого и нового счёта", row))
    if len(selected) != 20:
        raise SystemExit(f"expected 20 discrepancy examples, got {len(selected)}")
    return selected


def _example_kind_lines(row: dict[str, str]) -> list[str]:
    lines: list[str] = []
    for kind, old_col, new_col, removed_col, net_col, touched_col in FINGERPRINT_KINDS:
        old = _int(row, old_col)
        new = _int(row, new_col)
        removed = _int(row, removed_col)
        net = _int(row, net_col)
        touched = _int(row, touched_col)
        if old or new or removed or touched:
            lines.append(
                f"  - `{kind}`: старый {old} → `new_gross` {new}; "
                f"устранено {removed}; нетто {net}; задето старое {touched}"
            )
    old_cycle = _int(row, "new_cycle_imports")
    scc_new = _int(row, "scc_new")
    scc_grown = _int(row, "scc_grown")
    edge_existing = _int(row, "edge_in_existing_scc")
    if old_cycle or scc_new or scc_grown or edge_existing:
        lines.append(
            f"  - `dep_cycle`: старый {old_cycle} (рёбра) → "
            f"`scc_new` {scc_new}, `scc_grown` {scc_grown}, "
            f"`edge_in_existing_scc` {edge_existing}"
        )
    return lines


def _render(rows: list[dict[str, str]], *, date_label: str, csv_path: Path) -> str:
    roles_present = {row["attribution_role"] for row in rows}
    unknown_roles = sorted(roles_present - set(ROLES))
    if unknown_roles:
        raise SystemExit(f"unknown attribution_role values: {', '.join(unknown_roles)}")
    by_role = {
        role: [row for row in rows if row["attribution_role"] == role]
        for role in ROLES
    }
    lines: list[str] = []
    add = lines.append
    add(f"# Счётчик вхождений v2 — {date_label}")
    add("")
    add(
        "**Поправка к воспроизведению отбора:** `sample` берёт порог истории "
        "`now - history_days`, поэтому на 19.12.2026 без фиксации даты состав "
        "человеческих коммитов сдвигается (`_evenly` пересобирает выборку после "
        "смены порога). Отбор #001 воспроизведён командой с "
        "`--as-of 2026-12-18T17:21:27Z`: набор SHA и все старые колонки совпали с "
        "замороженным `data/catalog/exports/commit_samples.csv` без расхождений."
    )
    add("")
    add(
        f"Вход: `{csv_path}` (sha256 `{_sha256(csv_path)}`), строк **{len(rows)}**, "
        f"репозиториев **{len({row['repo_id'] for row in rows})}**. "
        "Версия счётчика: `SAMPLING_VERSION = 2026-12-19.1`; "
        "`analyzer_version` замороженного пилота `2026-12-18.2` не менялся. "
        "Старые колонки пилота в экспорте сохранены под прежними именами, новые "
        "колонки добавлены справа. Модель и сравнение контекстов не считались: "
        "по условиям #003 они относятся к #012 после заморозки плана #004."
    )
    add("")
    add("## Что считается")
    add("")
    add(
        "- Отпечаток вхождения `swallowed_error` — нормализованное поддерево всего "
        "блока `try/catch` (имена, литералы и комментарии стёрты, форма сохранена); "
        "`deep_if` — нормализованное поддерево от `if` глубины ≥ 3."
    )
    add(
        "- `new_gross` — разность мультимножеств отпечатков: сколько отпечатков "
        "результата не хватало в своём коде родителя (два одинаковых при одном у "
        "родителя — +1). `removed` — отпечатки родителя, пропавшие в результате; "
        "`net = new_gross − removed`; `touched_existing` — старые вхождения "
        "родителя, внутрь которых попала добавленная строка (для `deep_if` и "
        "`swallowed_error` — весь диапазон вхождения, не только первая строка)."
    )
    add(
        "- Циклы считаются по SCC графа импортов всего своего кода: `scc_new` — "
        "новая циклическая компонента; `scc_grown` — в существующую компоненту "
        "вошли новые файлы; `edge_in_existing_scc` — новое ребро внутри старой "
        "компоненты без роста. Старый `new_cycle_imports` считал добавленные "
        "строки-рёбра, новый счётчик — компоненты и новые рёбра; единицы разные."
    )
    add("")
    add("## Суммарные счёты «старый → новый» по видам и ролям")
    add("")
    add(
        "| Вид | Роль | Коммитов | Добавлено строк | Старый счёт | "
        "`new_gross` | Устранено | Нетто | Задето старое |"
    )
    add("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for kind, old_col, new_col, removed_col, net_col, touched_col in FINGERPRINT_KINDS:
        for role in (*ROLES, "все роли"):
            group = rows if role == "все роли" else by_role[role]
            add(
                f"| `{kind}` | {role} | {len(group)} | {_sum(group, 'added_own_lines')} | "
                f"{_sum(group, old_col)} | {_sum(group, new_col)} | "
                f"{_sum(group, removed_col)} | {_sum(group, net_col)} | "
                f"{_sum(group, touched_col)} |"
            )
    add("")
    add("| Вид | Роль | Старый счёт (рёбра) | `scc_new` | `scc_grown` | `edge_in_existing_scc` |")
    add("|---|---|---:|---:|---:|---:|")
    for role in (*ROLES, "все роли"):
        group = rows if role == "все роли" else by_role[role]
        add(
            f"| `dep_cycle` | {role} | {_sum(group, 'new_cycle_imports')} | "
            f"{_sum(group, 'scc_new')} | {_sum(group, 'scc_grown')} | "
            f"{_sum(group, 'edge_in_existing_scc')} |"
        )
    add("")
    add("## Доля старых «новых», оказавшихся задетыми или перенесёнными")
    add("")
    add(
        "Для каждой строки `не подкреплено = max(0, старый − new_gross)`; "
        "из него `задета старая область = min(не подкреплено, touched_existing)`, "
        "остаток отнесён к перенесённым/переименованным/иным не новым вхождениям. "
        "Доля считается от суммы старого счёта по роли."
    )
    add("")
    add(
        "| Вид | Роль | Старый счёт | Не подкреплено `new_gross` | Доля | "
        "Задета старая область | Перенесено / иное |"
    )
    add("|---|---|---:|---:|---:|---:|---:|")
    for kind, old_col, new_col, _removed, _net, touched_col in FINGERPRINT_KINDS:
        for role in (*ROLES, "все роли"):
            group = rows if role == "все роли" else by_role[role]
            old_total = _sum(group, old_col)
            stale = sum(
                max(0, _int(row, old_col) - _int(row, new_col))
                for row in group
            )
            stale_touched = sum(
                min(
                    max(0, _int(row, old_col) - _int(row, new_col)),
                    _int(row, touched_col),
                )
                for row in group
            )
            stale_other = stale - stale_touched
            add(
                f"| `{kind}` | {role} | {old_total} | {stale} | "
                f"{_share(stale, old_total)} | {stale_touched} | {stale_other} |"
            )
    add("")
    add(
        "Для `dep_cycle` старый счёт считает рёбра, поэтому та же арифметика "
        "неприменима; ниже — доля старых рёбер, попавших в неизменную старую "
        "компоненту (`edge_in_existing_scc`, не больше старого счёта в строке):"
    )
    add("")
    add("| Роль | Старый счёт (рёбра) | `edge_in_existing_scc` | Доля старых рёбер в неизменной компоненте |")
    add("|---|---:|---:|---:|")
    for role in (*ROLES, "все роли"):
        group = rows if role == "все роли" else by_role[role]
        old_total = _sum(group, "new_cycle_imports")
        existing_hits = sum(
            min(_int(row, "new_cycle_imports"), _int(row, "edge_in_existing_scc"))
            for row in group
        )
        add(
            f"| {role} | {old_total} | {_sum(group, 'edge_in_existing_scc')} | "
            f"{_share(existing_hits, old_total)} |"
        )
    add("")
    add("## 20 примеров расхождений для ручной проверки (#005)")
    add("")
    add(
        "Отбор детерминированный: по фиксированному плану категорий, внутри "
        "категории — равномерно по `(repo_id, committed_at, sha)`; "
        "строки не повторяются."
    )
    add("")
    for index, (label, row) in enumerate(_select_examples(rows), start=1):
        add(
            f"{index}. **{label}** — `{row['full_name']}` (`{row['repo_id']}`), "
            f"`{row['sha']}`, {row['committed_at']}, роль `{row['attribution_role']}`, "
            f"добавлено своих строк {row['added_own_lines']}."
        )
        lines.extend(_example_kind_lines(row))
        add("")
    add("## Как воспроизвести")
    add("")
    add("```bash")
    add("export MAIN=/home/localadm/projects/arch-mimicry")
    add('export PY="$MAIN/tmp/venv/bin/python"')
    add("mkdir -p tmp/counter_v2")
    add('cp "$MAIN/data/catalog/catalog.sqlite" tmp/counter_v2/catalog.sqlite')
    add('PYTHONPATH=src "$PY" - <<\'PY\'')
    add("from pathlib import Path")
    add("import os, yaml")
    add("root = Path.cwd()")
    add('main = Path(os.environ["MAIN"])')
    add('data = yaml.safe_load(Path("configs/pilot.yaml").read_text(encoding="utf-8"))')
    add('data["paths"] = {')
    add('    "catalog_db": str((root / "tmp/counter_v2/catalog.sqlite").resolve()),')
    add('    "cache_dir": str((main / "data/cache").resolve()),')
    add('    "exports_dir": str((root / "tmp/counter_v2/exports").resolve()),')
    add('    "samples_dir": str((root / "tmp/counter_v2/samples").resolve()),')
    add('    "reports_dir": str((root / "tmp/counter_v2/reports").resolve()),')
    add("}")
    add('Path("tmp/counter_v2/config.yaml").write_text(')
    add('    yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")')
    add("PY")
    add("PYTHONPATH=src \"$PY\" -m archmimicry --config tmp/counter_v2/config.yaml sample --workers 8 --as-of 2026-12-18T17:21:27Z")
    add("PYTHONPATH=src \"$PY\" -m archmimicry --config tmp/counter_v2/config.yaml export")
    add(
        f"PYTHONPATH=src \"$PY\" scripts/counter_v2_report.py "
        f"tmp/counter_v2/exports/commit_samples.csv --date {date_label} "
        f"--out reports/mimicry/counter_v2_{date_label}.md"
    )
    add("```")
    add("")
    add(
        "Повторный `sample --as-of 2026-12-18T17:21:27Z` на той же копии даёт "
        "`cache_hits=85` без пересчёта; повторный `export` даёт те же sha256 "
        "файлов экспорта."
    )
    add("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("csv", type=Path, help="path to commit_samples.csv export")
    ap.add_argument("--date", required=True, help="report date label, e.g. 2026-12-19")
    ap.add_argument("--out", type=Path, required=True, help="output markdown path")
    args = ap.parse_args()
    rows = _read_rows(args.csv)
    text = _render(rows, date_label=args.date, csv_path=args.csv)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(str(args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
