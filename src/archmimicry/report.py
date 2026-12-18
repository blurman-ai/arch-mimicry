"""Pilot report generated from catalog and commit samples."""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any

from . import budget
from .attribution import ROLES, role_for_kind
from .config import Config, resolve
from .export import _repo_rows
from .selection import KINDS


def _rate(hits: int, lines: int) -> str:
    if lines <= 0:
        return "—"
    return f"{hits / lines * 1000:.2f}"


def _checker_present(bundle: dict[str, Any] | None) -> bool:
    if not bundle:
        return False
    checkers = bundle["checkers"]
    return any(bool(checkers[name]["present"])
               for name in ("eslint", "ruff", "clang_tidy", "ci_workflow"))


def generate_report(conn: sqlite3.Connection, cfg: Config, *, date_label: str) -> Path:
    repos = _repo_rows(conn, cfg)
    by_id = {int(item["id"]): item for item in repos}
    accepted = [item for item in repos if item["status"] == "accepted"]
    by_status: dict[str, int] = defaultdict(int)
    by_reason_rejected: dict[str, int] = defaultdict(int)
    by_reason_failed: dict[str, int] = defaultdict(int)
    lang_accepted: dict[str, int] = defaultdict(int)
    lang_total: dict[str, int] = defaultdict(int)
    cohort_total: dict[str, int] = defaultdict(int)
    for item in repos:
        lang = item["lang_group"]
        if not isinstance(lang, str) or not lang:
            raise ValueError(f"repo {item['id']} has no lang_group")
        by_status[item["status"]] += 1
        lang_total[lang] += 1
        cohort_total[item["cohort"]] += 1
        if item["status"] == "rejected":
            by_reason_rejected[item["status_reason"]] += 1
        if item["status"] == "failed":
            by_reason_failed[item["status_reason"]] += 1
    for item in accepted:
        lang_accepted[item["lang_group"]] += 1

    cells: dict[str, dict[str, dict[str, int]]] = defaultdict(
        lambda: {kind: {"present": 0, "absent": 0} for kind in KINDS}
    )
    for item in accepted:
        lang = item["lang_group"]
        for kind in KINDS:
            cells[lang][kind]["present" if item[f"cell_{kind}"] else "absent"] += 1

    sample_rows = conn.execute(
        """
        SELECT s.*, r.lang_group, r.cohort FROM commit_samples s
          JOIN repos r ON r.id = s.repo_id ORDER BY s.repo_id, s.committed_at, s.sha
        """
    ).fetchall()
    agg: dict[tuple[str, str, str, bool], dict[str, int]] = defaultdict(
        lambda: {"hits": 0, "lines": 0, "commits": 0}
    )
    repo_sets: dict[tuple[str, str, str, bool], set[int]] = defaultdict(set)
    checker_agg: dict[tuple[str, str, bool], dict[str, int]] = defaultdict(
        lambda: {"hits": 0, "lines": 0, "commits": 0}
    )
    role_counts = defaultdict(int)
    kind_counts = defaultdict(int)
    for row in sample_rows:
        sample_kind = row["attribution_kind"]
        role = role_for_kind(sample_kind, cfg.attribution.human_proxy_kind)
        role_counts[role] += 1
        kind_counts[sample_kind] += 1
        ctx = json.loads(row["local_context_json"])
        lang = row["lang_group"]
        if not isinstance(lang, str) or not lang:
            raise ValueError(f"repo {row['repo_id']} has no lang_group")
        repo = by_id[int(row["repo_id"])]
        has_checker = _checker_present(repo["bundle"])
        for kind_name, column in (
            ("swallowed_error", "new_swallowed"),
            ("deep_if", "new_deep_if"),
            ("dep_cycle", "new_cycle_imports"),
        ):
            dirty = bool(ctx[kind_name])
            for scope in (lang, "all"):
                key = (scope, kind_name, role, dirty)
                agg[key]["hits"] += int(row[column])
                agg[key]["lines"] += int(row["added_own_lines"])
                agg[key]["commits"] += 1
                repo_sets[key].add(int(row["repo_id"]))
            if has_checker:
                key2 = (kind_name, role, dirty)
                checker_agg[key2]["hits"] += int(row[column])
                checker_agg[key2]["lines"] += int(row["added_own_lines"])
                checker_agg[key2]["commits"] += 1

    select_stats = None
    select_row = conn.execute(
        "SELECT stats_json FROM analysis_runs WHERE command = 'select' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if select_row:
        select_stats = json.loads(select_row["stats_json"])
    api_total = conn.execute("SELECT COUNT(*) AS c FROM api_usage").fetchone()["c"]
    api_rows = conn.execute(
        "SELECT resource, status, COUNT(*) AS c FROM api_usage GROUP BY resource, status ORDER BY resource, status"
    ).fetchall()
    search_ok = conn.execute("SELECT COUNT(*) AS c FROM search_runs WHERE status = 'ok'").fetchone()["c"]
    search_err = conn.execute("SELECT COUNT(*) AS c FROM search_runs WHERE status = 'error'").fetchone()["c"]
    disk = budget.disk_status(cfg, conn)
    parse_errors = unresolved = 0
    for item in accepted:
        if not isinstance(item["parse_errors"], int) or not isinstance(item["unresolved_imports"], int):
            raise ValueError(f"accepted repo {item['id']} has no screen bundle")
        parse_errors += item["parse_errors"]
        unresolved += item["unresolved_imports"]
    direct_total = sum(int(item["direct_agent_commits"]) for item in accepted)
    inferred_total = sum(int(item["inferred_agent_commits"]) for item in accepted)
    non_ai_total = sum(int(item["non_ai_automation_commits"]) for item in accepted)
    sampling_rows = conn.execute(
        "SELECT COUNT(*) AS c FROM measurements WHERE key = 'commit_sampling' AND status = 'ok'"
    ).fetchone()["c"]

    lines: list[str] = []
    add = lines.append
    add(f"# Пилот discovery и скрининга — {date_label}")
    add("")
    add("Отчёт собран из `data/catalog/catalog.sqlite` командой `archmimicry report`; "
        "повторяемые числа лежат в `data/catalog/exports/` и `data/samples/pilot_manifest.json`.")
    add("")
    add("## Сводка каталога")
    add("")
    add(f"- Всего репозиториев в каталоге: **{len(repos)}**. Статусы: " +
        ", ".join(f"`{k}` {v}" for k, v in sorted(by_status.items())) + ".")
    add(f"- Принято в выборку: **{len(accepted)}** из цели {cfg.limits.target_repos}; "
        f"по языкам: " + ", ".join(f"{k} {lang_accepted[k]}" for k in sorted(lang_total)) + ".")
    add(f"- Коммитов за год в принятых репозиториях: прямых агентских {direct_total}, "
        f"косвенно атрибутированных {inferred_total}, не-AI автоматизации {non_ai_total}.")
    add(f"- Поисковых прогонов: ok {search_ok}, error {search_err}. "
        f"Запросов к API GitHub за всё время: {api_total} (" +
        ", ".join(f"{r['resource']}/{r['status']}={r['c']}" for r in api_rows) + ").")
    add(f"- Диск: {disk['used_bytes'] / (1024 ** 3):.3f} GiB из "
        f"{disk['limit_bytes'] / (1024 ** 3):.1f} GiB; клонов на диске: {disk['repo_count']}.")
    add("")
    add("### Исключения и отказы")
    add("")
    add("- Отказы (`rejected`) по причинам: " + ", ".join(
        f"`{k}` {v}" for k, v in sorted(by_reason_rejected.items())) + ".")
    add("- Сбои (`failed`) по причинам: " + (
        ", ".join(f"`{k}` {v}" for k, v in sorted(by_reason_failed.items()))
        if by_reason_failed else "нет") + ".")
    add("- Когорты в каталоге: " + ", ".join(
        f"`{k}` {v}" for k, v in sorted(cohort_total.items())) + ".")
    add("- Когорты принятых: " + ", ".join(
        f"`{k}` {sum(1 for x in accepted if x['cohort'] == k)}" for k in sorted(cohort_total)) + ".")
    add("")
    add("## Заполнение клеток выборки")
    add("")
    add("| Язык | Принято | swallowed_error есть | нет | deep_if есть | нет | dep_cycle есть | нет |")
    add("|---|---:|---:|---:|---:|---:|---:|---:|")
    for lang in sorted(lang_total):
        if lang not in cells and lang_accepted[lang] == 0:
            continue
        row = [lang, str(lang_accepted[lang])]
        for kind in KINDS:
            row += [str(cells[lang][kind]["present"]), str(cells[lang][kind]["absent"])]
        add("| " + " | ".join(row) + " |")
    add("")
    if select_stats:
        gaps = select_stats["gaps"]
        add("Дыры квот (не добивались ослаблением определений): " +
            (", ".join(gaps) if gaps else "нет") + ".")
        add("")
    add("### Проверка правил исключения")
    add("")
    add("В знаменатели метрик входят только файлы категории `own` из "
        "`file_classifications.csv`. Агрегаты исключённого по принятым репозиториям:")
    add("")
    excluded_totals: dict[str, dict[str, int]] = defaultdict(
        lambda: {"bytes": 0, "loc": 0, "files": 0, "unknown_size_files": 0}
    )
    for item in accepted:
        bundle = item["bundle"]
        if not bundle:
            continue
        for key, values in bundle["excluded_by_reason"].items():
            excluded_totals[key]["bytes"] += values["bytes"]
            excluded_totals[key]["loc"] += values["loc"]
            excluded_totals[key]["files"] += values["files"]
            excluded_totals[key]["unknown_size_files"] += values["unknown_size_files"]
    if excluded_totals:
        unknown_files = sum(v["unknown_size_files"] for v in excluded_totals.values())
        if unknown_files:
            add(f"Файлов с неизвестным размером (не материализованы sparse-checkout): "
                f"{unknown_files}; их байты в суммы не входят, LOC=0.")
            add("")
        add("| Категория:причина | Файлов | Байт | LOC | Из них без размера |")
        add("|---|---:|---:|---:|---:|")
        for key in sorted(excluded_totals, key=lambda k: -excluded_totals[k]["bytes"])[:15]:
            v = excluded_totals[key]
            add(f"| `{key}` | {v['files']} | {v['bytes']} | {v['loc']} | "
                f"{v['unknown_size_files']} |")
    else:
        add("(нет данных об исключениях)")
    add("")
    add("## Контраст по видам долга")
    add("")
    add("Новые вхождения вида на 1000 добавленных непустых собственных строк. "
        "`грязный` — в затронутом модуле до коммита вид уже был, `чистый` — его не было. "
        "`direct_agent` — коммит с прямым маркером (бот-автор, `Co-authored-by` агента "
        "или явный трейлер инструмента); `inferred_agent` — косвенная эвристика по длине и "
        "структуре тела сообщения, показывается отдельно и не смешивается с прямым срезом; "
        "`human_proxy` — коммиты без маркеров, не подпавшие под эвристику и не-AI автоматизацию "
        "(прокси, не доказательство отсутствия AI).")
    add("")
    add(f"Всего строк в выборке коммитов: {len(sample_rows)} "
        f"(direct_agent {role_counts['direct_agent']}, "
        f"inferred_agent {role_counts['inferred_agent']}, "
        f"human_proxy {role_counts['human_proxy']}); "
        f"репозиториев с посчитанными коммитами: {sampling_rows}.")
    if kind_counts:
        add("Виды атрибуции в выборке: " + ", ".join(
            f"`{k}` {v}" for k, v in sorted(kind_counts.items())) + ".")
    add("")
    for kind in KINDS:
        add(f"### {kind}")
        add("")
        add("| Язык | Роль | Контекст | Коммитов | Репозиториев | Добавлено строк | Новых вхождений | На 1000 строк |")
        add("|---|---|---|---:|---:|---:|---:|---:|")
        for lang in ["all"] + sorted(lang_total):
            for role in ROLES:
                for dirty in (True, False):
                    key = (lang, kind, role, dirty)
                    if key not in agg:
                        continue
                    data = agg[key]
                    add(f"| {lang} | {role} | {'грязный' if dirty else 'чистый'} | "
                        f"{data['commits']} | {len(repo_sets[key])} | {data['lines']} | "
                        f"{data['hits']} | {_rate(data['hits'], data['lines'])} |")
        add("")
    add("## Срез: в репозитории объявлен чекер")
    add("")
    add("Срез по репозиториям, где есть хотя бы один из файлов/блоков eslint, ruff, "
        "clang-tidy или workflow CI. Это не факт запуска чекера.")
    add("")
    add("| Вид | Роль | Контекст | Коммитов | Добавлено строк | Новых вхождений | На 1000 строк |")
    add("|---|---|---|---:|---:|---:|---:|")
    for kind in KINDS:
        for role in ROLES:
            for dirty in (True, False):
                key = (kind, role, dirty)
                if key not in checker_agg:
                    continue
                data = checker_agg[key]
                add(f"| {kind} | {role} | {'грязный' if dirty else 'чистый'} | {data['commits']} | "
                    f"{data['lines']} | {data['hits']} | {_rate(data['hits'], data['lines'])} |")
    add("")
    add("## Слабые места данных")
    add("")
    add(f"- Синтаксические ошибки разбора в принятых репозиториях: {parse_errors}; "
        f"неразрешённых локальных импортов: {unresolved}. Импорты с алиасами tsconfig "
        "не разрешаются и считаются неразрешёнными.")
    add("- Маркер отсутствия AI у людей — прокси; коммиты без маркера могли быть сделаны агентом. "
        "Косвенно атрибутированные (эвристика по длине и структуре тела сообщения, уверенность "
        "`medium`) вынесены в отдельную роль `inferred_agent`, а не-AI автоматизация исключена "
        "из человеческого прокси.")
    add("- Отбор в выборку идёт по прямым маркерам в git-истории (бот-автор, `Co-authored-by` "
        "агента или явный трейлер инструмента); репозитории с агентом без метаданных "
        "в каталог-выборку не попадают. Порог отбора не ослаблялся косвенной эвристикой.")
    add("- Косвенная эвристика не доказывает авторство: на размеченном прямом корпусе и "
        "контрольной выборке она выделяет длинные структурированные тела сообщений, которые "
        "встречаются и у людей; поэтому её срез нельзя смешивать с `direct_agent`.")
    add("- Глубина истории ограничена последним годом (`--shallow-since`), глубина выборки "
        "коммитов — не больше 20 агентских и 20 человеческих на репозиторий.")
    add("- Проверка C++ циклов использует разбор include-директив тем же парсером, "
        "не archcheck; include через системные пути и неоднозначные basename не разрешаются.")
    add("")
    add("## Следующий шаг")
    add("")
    add("1. Добрать пул кандидатов и выборку до квот, если в таблице заполнения есть дыры; "
        "не ослабляя определения видов.")
    add("2. По принятым репозиториям с заполненными клетками подготовить семантический слой "
        "и контролируемый эксперимент по `docs/incoming/RESEARCH_TASK.md` §10 — без запуска "
        "платных LLM из сборщика.")
    add("3. Ручной аудит 10–20 случайных классификаций файлов и 5–10 спорных деревьев "
        "вендора/генерации; добавить project-specific overrides в `configs/pilot.yaml`.")
    add("")
    out_dir = resolve(cfg, cfg.paths.reports_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"pilot_{date_label}.md"
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path
