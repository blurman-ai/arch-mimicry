"""Generate the wave-1 corpus report (#006) from the catalog database and exports."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Sequence

from archmimicry import budget, db
from archmimicry.attribution import role_for_kind
from archmimicry.config import Config, load_config, resolve
from archmimicry.export import _repo_rows
from archmimicry.selection import KINDS, PARTITION_MEASUREMENT_KEY

OLD_TARGET = {
    "source": "#004 (19.12.2026, старые ставки пилота)",
    "repos": 2159,
    "commits": 24205,
    "common": (10, 109),
    "deep_if": (755, 8460),
    "swallowed_error": (2159, 24205),
    "dep_cycle": (None, None),
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _partition(conn: sqlite3.Connection, repo_id: int) -> str | None:
    row = db.get_measurement(conn, repo_id, PARTITION_MEASUREMENT_KEY)
    if row is None or row["status"] != "ok":
        return None
    return json.loads(row["value_json"])["partition"]


def _load_power(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _sorted_langs(*dicts: dict[str, int]) -> list[str]:
    return sorted({key for item in dicts for key in item})


def _power_section(power: dict[str, Any] | None) -> list[str]:
    lines = ["## Расчёт мощности", ""]
    lines.append(
        "Повтор на пересчитанном счётчике #003: `scripts/power_sim.py` по "
        "`commit_samples.csv`, `accepted_candidates.csv`, `measurements.jsonl` "
        "после `sample --as-of 2026-12-18T17:21:27Z`."
    )
    lines.append("")
    lines.append("| Источник | Часть / вид | Нужно репозиториев | Нужно коммитов |")
    lines.append("|---|---|---:|---:|")
    lines.append(
        f"| {OLD_TARGET['source']} | общая | {OLD_TARGET['common'][0]} | "
        f"{OLD_TARGET['common'][1]} |"
    )
    for kind in fm_order():
        pair = OLD_TARGET.get(kind, (None, None))
        repos = "—" if pair[0] is None else pair[0]
        commits = "—" if pair[1] is None else pair[1]
        lines.append(f"| {OLD_TARGET['source']} | `{kind}` | {repos} | {commits} |")
    if power is None:
        lines.append("")
        lines.append("(JSON пересчёта не передан; числа #004 выше — старые ставки.)")
        return lines
    meta = power["empirical"]
    lines.append("")
    lines.append(
        f"Пересчёт: seed={power['seed']}, reps={power['reps']}, "
        f"outcome_source={meta.get('outcome_source')}, "
        f"mean_commits_per_repo={meta['mean_commits_per_repo']:.4f}."
    )
    lines.append("")
    lines.append("| Часть / вид | Мощность на сетке | Нужно репозиториев | Нужно коммитов |")
    lines.append("|---|---|---:|---:|")
    common = power["common"]
    grid = ", ".join(
        f"{int(k)}: {v['power']:.3f}" for k, v in sorted(
            common["points"].items(), key=lambda item: int(item[0])
        )
    )
    needed = common["needed"]
    lines.append(
        f"| общая | {grid} | {needed.get('repos', '—')} | {needed.get('commits', '—')} |"
    )
    for kind, entry in power["kind"]["by_kind"].items():
        points = entry["points"]
        grid = ", ".join(
            f"{int(k)}: {v['power']:.3f}" for k, v in sorted(
                points.items(), key=lambda item: int(item[0])
            )
        )
        need = entry["needed"]
        if need["status"] == "above_grid":
            repos = f">{need['max_grid_repos']}"
            commits = f">{need['max_grid_commits']}"
        else:
            repos = need.get("repos", "—")
            commits = need.get("commits", "—")
        lines.append(f"| `{kind}` | {grid} | {repos} | {commits} |")
    rates = meta["clean_rate_per_1000_lines"]
    lines.append("")
    lines.append(
        "Чистые ставки `new_gross` на 1000 строк (прямые агентские коммиты): " +
        ", ".join(f"`{kind}` {rates[kind]:.4f}" for kind in fm_order()) + "."
    )
    return lines


def fm_order() -> tuple[str, ...]:
    return KINDS


def _catalog_lines(repos: list[dict[str, Any]], conn: sqlite3.Connection) -> list[str]:
    by_status = Counter(item["status"] for item in repos)
    by_lang_status: dict[str, Counter] = defaultdict(Counter)
    for item in repos:
        by_lang_status[item["lang_group"]][item["status"]] += 1
    search_ok = conn.execute(
        "SELECT COUNT(*) AS c FROM search_runs WHERE status = 'ok'"
    ).fetchone()["c"]
    search_err = conn.execute(
        "SELECT COUNT(*) AS c FROM search_runs WHERE status = 'error'"
    ).fetchone()["c"]
    api_total = conn.execute("SELECT COUNT(*) AS c FROM api_usage").fetchone()["c"]
    wave_api = conn.execute(
        "SELECT COUNT(*) AS c FROM api_usage WHERE ts >= '2026-12-19T00:00:00Z'"
    ).fetchone()["c"]
    lines = ["## Каталог и API", ""]
    lines.append(
        f"- Репозиториев в каталоге: **{len(repos)}**; статусы: " +
        ", ".join(f"`{k}` {v}" for k, v in sorted(by_status.items())) + "."
    )
    lines.append(
        "- По языкам и статусам: " + "; ".join(
            f"`{lang}` " + ", ".join(
                f"{status} {count}" for status, count in sorted(by_lang_status[lang].items())
            )
            for lang in sorted(by_lang_status)
        ) + "."
    )
    lines.append(
        f"- Поисковых прогонов: ok {search_ok}, error {search_err}; запросов GitHub API "
        f"всего {api_total}, из них {wave_api} в волне 1 (19.12.2026)."
    )
    return lines


def _corpus_lines(
    cfg: Config,
    conn: sqlite3.Connection,
    repos: list[dict[str, Any]],
    power: dict[str, Any] | None,
) -> tuple[list[str], dict[str, Any]]:
    accepted = [item for item in repos if item["status"] == "accepted"]
    wave = cfg.manifest.holdout_fraction > 0.0
    main: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    for item in accepted:
        part = _partition(conn, int(item["id"])) if wave else "main"
        if part == "main":
            main.append(item)
        elif part == "deferred":
            deferred.append(item)
        else:
            raise ValueError(f"accepted repo {item['id']} has no partition")
    main_lang = Counter(item["lang_group"] for item in main)
    deferred_lang = Counter(item["lang_group"] for item in deferred)
    targets = cfg.limits.target_by_lang
    langs = _sorted_langs(dict(main_lang), dict(deferred_lang), targets)
    sample_rows = conn.execute(
        "SELECT s.attribution_kind, r.lang_group FROM commit_samples s "
        "JOIN repos r ON r.id = s.repo_id"
    ).fetchall()
    role_lang: dict[str, Counter] = defaultdict(Counter)
    for row in sample_rows:
        role = role_for_kind(row["attribution_kind"], cfg.attribution.human_proxy_kind)
        role_lang[role][row["lang_group"]] += 1
    direct_lang = role_lang["direct_agent"]
    total_direct = sum(direct_lang.values())
    samples_per_repo = conn.execute(
        "SELECT repo_id, COUNT(*) AS c FROM commit_samples s "
        "WHERE s.attribution_kind LIKE 'direct_%' GROUP BY repo_id"
    ).fetchall()
    max_direct_repo = max((int(row["c"]) for row in samples_per_repo), default=0)
    sampling_rows = conn.execute(
        "SELECT value_json FROM measurements WHERE key = 'commit_sampling' AND status = 'ok'"
    ).fetchall()
    agent_sampled = [
        int(json.loads(row["value_json"]).get("agent_sampled", 0))
        for row in sampling_rows
    ]
    max_agent_repo = max(agent_sampled, default=0)
    lines = ["## Выборка волны 1 и цель", ""]
    old_total = OLD_TARGET["repos"]
    old_commits = OLD_TARGET["commits"]
    new_repos = None
    new_commits = None
    if power is not None:
        needed_kind = power["kind"]["by_kind"]["swallowed_error"]["needed"]
        new_repos = needed_kind.get("repos")
        new_commits = needed_kind.get("commits")
    lines.append(
        f"- Главная (без отложенной части): **{len(main)}** репозиториев, "
        f"прямых агентских коммитов в выборке **{total_direct}**; "
        f"цель #004 — {old_total} / {old_commits}" +
        (f", пересчёт #003 — {new_repos} / {new_commits}." if new_repos else ".")
    )
    lines.append(
        f"- Отложено для #013: **{len(deferred)}** репозиториев "
        f"(доля {cfg.manifest.holdout_fraction:g}, seed {cfg.manifest.seed}); "
        f"строк `commit_samples` у отложенных: {_deferred_samples(conn, deferred)}."
    )
    lines.append(
        f"- Потолок выборки на репозиторий: `max_agent_commits_sample` = "
        f"{cfg.limits.max_agent_commits_sample}; факт максимум agent_sampled = "
        f"{max_agent_repo}, максимум прямых строк на репозиторий = {max_direct_repo}."
    )
    lines.append("")
    lines.append("| Язык | Цель (main) | Main | Отложено | Прямых коммитов | Цель коммитов (пропорц.) |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    commit_share_target = cfg.manifest.target_agent_commits or 0
    total_target_repos = sum(targets.values()) or 1
    for lang in langs:
        if cfg.manifest.target_agent_commits is None:
            target_commits_text = "—"
        else:
            target_commits = round(
                commit_share_target * targets.get(lang, 0) / total_target_repos
            )
            target_commits_text = str(target_commits)
        lines.append(
            f"| {lang} | {targets.get(lang, 0)} | {main_lang.get(lang, 0)} | "
            f"{deferred_lang.get(lang, 0)} | {direct_lang.get(lang, 0)} | "
            f"{target_commits_text} |"
        )
    lines.append(
        f"| all | {sum(targets.values())} | {len(main)} | {len(deferred)} | "
        f"{total_direct} | {cfg.manifest.target_agent_commits or '—'} |"
    )
    lines.append("")
    gaps = []
    for lang in langs:
        have = main_lang.get(lang, 0)
        need = targets.get(lang, 0)
        if have < need:
            gaps.append(f"`{lang}` {have}/{need}")
    lines.append(
        "Не достигнуто по репозиториям (main): " + (", ".join(gaps) if gaps else "нет") + "."
    )
    rows_by_lang = Counter(
        row["lang_group"] for row in conn.execute(
            "SELECT lang_group FROM measurements m JOIN repos r ON r.id = m.repo_id "
            "WHERE m.key = 'screen_bundle' AND m.status = 'ok'"
        )
    )
    candidate_rest = Counter(
        item["lang_group"] for item in repos if item["status"] == "candidate"
    )
    lines.append("")
    lines.append(
        "Проскринировано репозиториев (`screen_bundle`, все прогоны): " +
        ", ".join(f"`{lang}` {rows_by_lang.get(lang, 0)}" for lang in langs) +
        "; осталось `candidate`: " +
        ", ".join(f"`{lang}` {candidate_rest.get(lang, 0)}" for lang in langs) + "."
    )
    meta = {"main": len(main), "deferred": len(deferred),
            "direct": total_direct, "langs": langs,
            "main_lang": dict(main_lang), "deferred_lang": dict(deferred_lang),
            "direct_lang": dict(direct_lang)}
    return lines, meta


def _deferred_samples(conn: sqlite3.Connection, deferred: list[dict[str, Any]]) -> int:
    if not deferred:
        return 0
    ids = [int(item["id"]) for item in deferred]
    total = 0
    for chunk_start in range(0, len(ids), 500):
        chunk = ids[chunk_start:chunk_start + 500]
        placeholders = ",".join("?" for _ in chunk)
        total += int(conn.execute(
            f"SELECT COUNT(*) AS c FROM commit_samples WHERE repo_id IN ({placeholders})",
            chunk,
        ).fetchone()["c"])
    return total


def _cpp_lines(cfg: Config, conn: sqlite3.Connection, repos: list[dict[str, Any]]) -> list[str]:
    cpp = [item for item in repos if item["lang_group"] == "cpp"]
    by_status = Counter(item["status"] for item in cpp)
    decisions: Counter[str] = Counter()
    for item in cpp:
        row = db.get_measurement(conn, int(item["id"]), "screen_bundle")
        if row is None or row["status"] != "ok":
            continue
        bundle = json.loads(row["value_json"])
        decisions[bundle["decision"]["reason"]] += 1
    accepted_main = [
        item for item in cpp if item["status"] == "accepted"
        and _partition(conn, int(item["id"])) in ("main", None)
    ]
    accepted_deferred = [
        item for item in cpp if item["status"] == "accepted"
        and _partition(conn, int(item["id"])) == "deferred"
    ]
    direct_total = int(conn.execute(
        "SELECT COUNT(*) AS c FROM commit_samples s JOIN repos r ON r.id = s.repo_id "
        "WHERE r.lang_group = 'cpp' AND s.attribution_kind LIKE 'direct_%'"
    ).fetchone()["c"])
    lines = ["## C++", ""]
    lines.append(
        f"- В каталоге C++: {len(cpp)}; статусы: " +
        ", ".join(f"`{k}` {v}" for k, v in sorted(by_status.items())) + "."
    )
    lines.append(
        "- Решения скрининга C++ (`screen_bundle`): " + (
            ", ".join(f"`{k}` {v}" for k, v in sorted(decisions.items()))
            if decisions else "нет данных"
        ) + "."
    )
    lines.append(
        f"- Принято C++ (main): {len(accepted_main)} из цели "
        f"{cfg.limits.target_by_lang.get('cpp', 0)}; отложено: {len(accepted_deferred)}; "
        f"прямых агентских коммитов C++ в выборке: {direct_total}."
    )
    return lines


def _disk_lines(cfg: Config, conn: sqlite3.Connection) -> list[str]:
    disk = budget.disk_status(cfg, conn)
    used_gib = disk["used_bytes"] / (1024 ** 3)
    limit_gib = disk["limit_bytes"] / (1024 ** 3)
    lines = ["## Диск", ""]
    lines.append(
        f"- Кеш клонов: **{used_gib:.3f} GiB** из {limit_gib:.1f} GiB; "
        f"каталогов клонов: {disk['repo_count']}."
    )
    for item in disk["top_repos"][:5]:
        lines.append(
            f"- {item['bytes'] / (1024 ** 2):.2f} MiB: `{item['full_name']}` "
            f"(`{item['status']}`)."
        )
    return lines


def _hash_lines(cfg: Config, conn: sqlite3.Connection) -> list[str]:
    samples = resolve(cfg, cfg.paths.samples_dir)
    exports = resolve(cfg, cfg.paths.exports_dir)
    paths = [
        samples / f"{cfg.manifest.name}_manifest.json",
        samples / f"{cfg.manifest.name}_manifest.csv",
    ]
    if cfg.manifest.holdout_fraction > 0:
        paths += [
            samples / f"{cfg.manifest.name}_holdout.json",
            samples / f"{cfg.manifest.name}_holdout.csv",
        ]
    paths += [
        exports / "repos.csv",
        exports / "accepted_candidates.csv",
        exports / "commit_samples.csv",
        exports / "measurements.jsonl",
        exports / "file_classifications.csv",
    ]
    lines = ["## Файлы и sha256", ""]
    lines.append("| Файл | sha256 |")
    lines.append("|---|---|")
    for path in paths:
        if not path.exists():
            lines.append(f"| `{_rel(cfg, path)}` | (нет файла) |")
            continue
        lines.append(f"| `{_rel(cfg, path)}` | `{_sha256(path)}` |")
    return lines


def _rel(cfg: Config, path: Path) -> str:
    try:
        return str(path.relative_to(cfg.root))
    except ValueError:
        return str(path)


def _display_path(path: str | None, workspace: str | None) -> str | None:
    if path is None or workspace is None:
        return path
    try:
        rel = Path(path).resolve().relative_to(Path(workspace).resolve())
    except ValueError:
        return path
    return "$W/" + str(rel)


def _cli_command(config_arg: str, row: sqlite3.Row) -> str:
    params = json.loads(row["params_json"])
    command = row["command"]
    base = f"PYTHONPATH=src python -m archmimicry --config {config_arg} {command}"
    if command == "screen":
        parts = []
        if params.get("cohorts"):
            parts.append("--cohorts " + ",".join(params["cohorts"]))
        if params.get("langs"):
            parts.append("--langs " + ",".join(params["langs"]))
        if params.get("limit") is not None:
            parts.append(f"--limit {params['limit']}")
        if params.get("workers") is not None:
            parts.append(f"--workers {params['workers']}")
        return base + (" " + " ".join(parts) if parts else "")
    if command == "sample":
        parts = []
        if params.get("workers") is not None:
            parts.append(f"--workers {params['workers']}")
        as_of = params.get("as_of", "now")
        if as_of != "now":
            parts.append(f"--as-of {as_of}")
        return base + (" " + " ".join(parts) if parts else "")
    return base


def _commands_section(
    cfg: Config,
    conn: sqlite3.Connection,
    config_arg: str,
    power_arg: str | None,
    workspace: str | None,
    runs_since: str,
) -> list[str]:
    shown_config = _display_path(config_arg, workspace) or config_arg
    shown_power = _display_path(power_arg, workspace) or power_arg
    lines = ["## Команды повтора", ""]
    if workspace:
        lines.append(f"Рабочая копия замороженной БД и кеша: `W={workspace}`.")
        lines.append("")
    sample_row = conn.execute(
        "SELECT params_json FROM analysis_runs WHERE command = 'sample' "
        "AND started_at >= ? ORDER BY id DESC LIMIT 1",
        (runs_since,),
    ).fetchone()
    sample_as_of = "now"
    if sample_row is not None:
        sample_as_of = json.loads(sample_row["params_json"]).get("as_of", "now")
    lines.append("```bash")
    lines.append(f"W={workspace or '<путь к копии>'}")
    lines.append(f"PYTHONPATH=src python -m archmimicry --config {shown_config} discover")
    lines.append(f"PYTHONPATH=src python -m archmimicry --config {shown_config} select")
    lines.append(
        f"PYTHONPATH=src python -m archmimicry --config {shown_config} sample "
        f"--workers 12 --as-of {sample_as_of}"
    )
    lines.append(f"PYTHONPATH=src python -m archmimicry --config {shown_config} export")
    lines.append(f"PYTHONPATH=src python -m archmimicry --config {shown_config} status")
    lines.append("```")
    rows = conn.execute(
        "SELECT command, params_json, stats_json, finished_at FROM analysis_runs "
        "WHERE started_at >= ? ORDER BY id ASC",
        (runs_since,),
    ).fetchall()
    if rows:
        lines.append("")
        lines.append(f"Фактические прогоны волны 1 (с {runs_since}):")
        lines.append("")
        for row in rows:
            if row["command"] not in ("discover", "screen", "select", "sample", "export"):
                continue
            suffix = "" if row["finished_at"] is not None else " — прерван, незавершённые возвращены в очередь"
            lines.append(f"- `{_cli_command(shown_config, row)}`{suffix}")
    if power_arg:
        lines.append("")
        lines.append("Пересчёт мощности на пилотном экспорте #003:")
        lines.append("")
        lines.append("```bash")
        if workspace:
            export_path = "$W/data/catalog/exports/commit_samples.csv"
            repos_path = "$W/data/catalog/exports/accepted_candidates.csv"
            measurements_path = "$W/data/catalog/exports/measurements.jsonl"
        else:
            export_path, repos_path, measurements_path = (
                "<v2 commit_samples.csv>", "<accepted_candidates.csv>",
                "<measurements.jsonl>",
            )
        lines.append(
            "PYTHONPATH=src python scripts/power_sim.py "
            f"--export {export_path} --repos {repos_path} "
            f"--measurements {measurements_path} --reps 200 --seed 20261219 "
            f"--workers 8 --out {shown_power}"
        )
        lines.append("```")
    return lines


def generate(args: argparse.Namespace) -> Path:
    cfg = load_config(Path(args.config).resolve())
    conn = db.connect(cfg, readonly=True)
    try:
        repos = _repo_rows(conn, cfg)
        power = _load_power(Path(args.power_json) if args.power_json else None)
        catalog_lines = _catalog_lines(repos, conn)
        corpus_lines, meta = _corpus_lines(cfg, conn, repos, power)
        langs = meta["langs"]
        lang_text = ", ".join(
            f"{lang} {meta['main_lang'].get(lang, 0)}" for lang in langs
        )
        headline = (
            f"Итог: волна 1 (main) — **{meta['main']}** репозиториев ({lang_text}) "
            f"и **{meta['direct']}** прямых агентских коммитов; отложено для #013 — "
            f"**{meta['deferred']}**. "
        )
        new_repos = new_commits = None
        if power is not None:
            needed = power["kind"]["by_kind"]["swallowed_error"]["needed"]
            new_repos, new_commits = needed.get("repos"), needed.get("commits")
        headline += (
            f"Цель #004 — {OLD_TARGET['repos']}/{OLD_TARGET['commits']} репозиториев/коммитов"
        )
        if new_repos:
            headline += f", пересчёт #003 — {new_repos}/{new_commits}"
        headline += "."
        if args.reason:
            headline += " " + args.reason
        lines: list[str] = [f"# Корпус волны 1 — {args.date}", "", headline, ""]
        lines += catalog_lines
        lines.append("")
        lines += corpus_lines
        lines.append("")
        lines += _cpp_lines(cfg, conn, repos)
        lines.append("")
        lines += _disk_lines(cfg, conn)
        lines.append("")
        lines += _power_section(power)
        lines.append("")
        lines += _hash_lines(cfg, conn)
        lines.append("")
        lines += _commands_section(
            cfg, conn, args.config, args.power_json,
            args.workspace, args.runs_since,
        )
        lines.append("")
        if args.out:
            out_path = Path(args.out)
        else:
            out_path = resolve(cfg, cfg.paths.reports_dir) / f"wave1_{args.date}.md"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return out_path
    finally:
        conn.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--date", required=True)
    parser.add_argument("--power-json", default=None)
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--runs-since", default="2026-12-19T00:00:00Z")
    parser.add_argument("--reason", default=None)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    path = generate(args)
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
