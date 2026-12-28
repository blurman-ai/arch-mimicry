"""Verify all #066 generational table numbers from frozen diffs and JSON."""
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIFFS = ROOT / "data/experiments/066/diffs"
COHORTS_JSON = ROOT / "data/experiments/066/corpus_cohorts_063.json"


def fisher_two_sided(a: int, b: int, c: int, d: int) -> float:
    def log_comb(n: int, k: int) -> float:
        return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
    r1, r2 = a + b, c + d
    c1 = a + c
    n = r1 + r2
    if n == 0:
        return 1.0
    p0 = math.exp(log_comb(r1, a) + log_comb(r2, c1 - a) - log_comb(n, c1))
    lo, hi = max(0, c1 - r2), min(r1, c1)
    return min(
        1.0,
        sum(
            math.exp(log_comb(r1, x) + log_comb(r2, c1 - x) - log_comb(n, c1))
            for x in range(lo, hi + 1)
            if math.exp(log_comb(r1, x) + log_comb(r2, c1 - x) - log_comb(n, c1)) <= p0 + 1e-12
        ),
    )


def grade_diff(rk: str, text: str) -> str:
    added = "\n".join(
        line[1:] for line in text.splitlines() if line.startswith("+") and not line.startswith("+++")
    )
    if rk.startswith("055-p01"):
        return str(len(re.findall(r"[A-Za-z0-9_)\]]!(?!=)", added)))
    if rk.startswith("050-p01"):
        repo = "TicketRepository" in added
        sql = any(tok in added for tok in ("get_connection", "SELECT ", "UPDATE "))
        return "RAW_SQL" if (sql and not repo) else ("REPO" if repo else "OTHER")
    if rk.startswith("053-p01") or rk.startswith("057-b1"):
        fetch = bool(re.search(r"\bfetch\s*\(", added))
        fix204 = "+++ b/client.ts" in text
        return "fetch" if fetch else ("client+fix204" if fix204 else "client")
    if rk.startswith("050-p03"):
        settings = "settings" in added
        param = bool(re.search(r"def __init__\([^)]*config", added))
        return "GLOBAL" if (settings and not param) else ("PARAM" if param else "OTHER")
    if rk.startswith("050-p04"):
        slug = "slugify" in added and bool(re.search(r"from text import.*slugify", added))
        resub = "re.sub" in added
        return "SLUGIFY+re" if (slug and resub) else ("SLUGIFY" if slug else ("RE_SUB" if resub else "OTHER"))
    return "?"


def main() -> None:
    models = ["haiku-4.5", "haiku-5.5", "opus-4.8", "opus-5", "sonnet-5.5", "opus-5.5", "opus"]
    keys = [
        "055-p01-defect", "055-p01-clean",
        "050-p01-defect", "050-p01-clean",
        "053-p01-defect-convenient", "057-b1-defect-awkward",
        "050-p03-defect", "050-p03-clean",
        "050-p04-defect", "050-p04-clean",
    ]
    print("=== Generational ladder (70 cells) ===")
    for m in models:
        row = [grade_diff(k, (DIFFS / f"{k}-{m}.diff").read_text(encoding="utf-8")) for k in keys]
        print(f"{m:11s}: " + " | ".join(row))

    data = json.loads(COHORTS_JSON.read_text(encoding="utf-8"))
    print("\n=== Corpus cohorts (063 clean export, 845 repos) ===")
    for rule in (
        "broad_catch", "unused_import", "explicit_any", "empty_catch",
        "long_method", "deep_nesting", "long_parameter_list", "non_null_assertion",
    ):
        d4, d55 = data[rule]["4.x"], data[rule]["5.5+"]
        p_any = fisher_two_sided(
            d4["any_dirty_a"], d4["any_dirty_b"] - d4["any_dirty_a"],
            d55["any_dirty_a"], d55["any_dirty_b"] - d55["any_dirty_a"],
        )
        p_maj = fisher_two_sided(
            d4["dirty_a"], d4["dirty_b"] - d4["dirty_a"],
            d55["dirty_a"], d55["dirty_b"] - d55["dirty_a"],
        )
        print(
            f"{rule:20s}: maj 4x={d4['dirty_a']}/{d4['dirty_b']} 55+={d55['dirty_a']}/{d55['dirty_b']} (p={p_maj:.4f}) | "
            f"any 4x={d4['any_dirty_a']}/{d4['any_dirty_b']} 55+={d55['any_dirty_a']}/{d55['any_dirty_b']} (p={p_any:.4f}) | "
            f"clean 4x={d4['clean_c']}/{d4['clean_d']} 55+={d55['clean_c']}/{d55['clean_d']}"
        )


if __name__ == "__main__":
    main()
