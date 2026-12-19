"""Compare human calibration labels with cached model claims without mixing them."""
from __future__ import annotations

import csv
import json
import math
import sqlite3
from typing import Any

from .cache import CallState, compute_cache_key, get_call
from .config import SemanticConfig
from .sampling import CALIBRATION_CLAIMS, SamplingError


class CalibrationError(RuntimeError):
    pass


def wilson_interval(successes: int, total: int) -> tuple[float, float] | None:
    if total <= 0:
        return None
    z = 1.96
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return center - margin, center + margin


def answers_from_cache(
    conn: sqlite3.Connection,
    cfg: SemanticConfig,
    manifest: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    answers: dict[str, dict[str, Any]] = {}
    for row in manifest["rows"]:
        key = compute_cache_key(
            sha=row["sha"],
            schema_version=cfg.schema_version,
            analyzer_version=cfg.analyzer_version,
            model=cfg.provider.model,
            prompt_version=cfg.prompt.version,
            context_hash=row["context_hash"],
            attribution_role=row["attribution_role"],
        )
        record = get_call(conn, key)
        if record is None:
            answers[row["annotation_id"]] = {
                "state": "missing",
                "claims": None,
                "refusal_reason": None,
                "response": None,
            }
            continue
        response = None
        if record.response_json is not None:
            response = json.loads(record.response_json)
        claims = response["claims"] if response is not None and response["status"] == "ok" else None
        answers[row["annotation_id"]] = {
            "state": record.state.value,
            "claims": claims,
            "refusal_reason": record.refusal_reason.value
            if record.refusal_reason is not None else None,
            "response": response,
        }
    return answers


def compare_claims(
    sheet_rows: list[dict[str, str]],
    answers_by_annotation: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "rule": (
            "compare human_label with model claim value only when human_label is filled "
            "and not 'uncertain' and the model state is success with a non-uncertain "
            "claim value; refused/timeout/failed/uncertain/missing are reported as "
            "model or human no-decision counts and never counted as agreement"
        ),
        "claims": {},
        "totals": {
            "sheet_rows": len(sheet_rows),
            "human_labeled": 0,
            "human_empty": 0,
            "human_uncertain": 0,
            "model_no_decision": 0,
            "both_decided": 0,
            "matches": 0,
        },
    }
    for claim, allowed in CALIBRATION_CLAIMS.items():
        claim_rows = [row for row in sheet_rows if row["claim"] == claim]
        stats: dict[str, Any] = {
            "allowed_values": list(allowed),
            "rows": len(claim_rows),
            "human_labeled": 0,
            "human_empty": 0,
            "human_uncertain": 0,
            "human_decided": 0,
            "invalid_labels": 0,
            "model_no_decision": 0,
            "model_uncertain": 0,
            "both_decided": 0,
            "matches": 0,
            "agreement": None,
            "wilson_low": None,
            "wilson_high": None,
            "confusion": {},
        }
        for row in claim_rows:
            label = (row["human_label"] or "").strip()
            if not label:
                stats["human_empty"] += 1
                continue
            if label not in allowed:
                stats["invalid_labels"] += 1
                raise CalibrationError(
                    f"{row['annotation_id']}/{claim}: unknown human_label {label!r}; "
                    f"allowed {list(allowed)}"
                )
            stats["human_labeled"] += 1
            if label == "uncertain":
                stats["human_uncertain"] += 1
                continue
            stats["human_decided"] += 1
            if row["annotation_id"] not in answers_by_annotation:
                stats["model_no_decision"] += 1
                continue
            answer = answers_by_annotation[row["annotation_id"]]
            if answer["state"] != CallState.SUCCESS.value or answer["claims"] is None:
                stats["model_no_decision"] += 1
                continue
            model_value = answer["claims"][claim]["value"]
            if model_value == "uncertain":
                stats["model_uncertain"] += 1
                continue
            stats["both_decided"] += 1
            pair = f"{label}->{model_value}"
            if pair not in stats["confusion"]:
                stats["confusion"][pair] = 0
            stats["confusion"][pair] += 1
            if label == model_value:
                stats["matches"] += 1
        if stats["both_decided"] > 0:
            stats["agreement"] = stats["matches"] / stats["both_decided"]
            interval = wilson_interval(stats["matches"], stats["both_decided"])
            if interval is not None:
                stats["wilson_low"], stats["wilson_high"] = interval
        result["claims"][claim] = stats
        result["totals"]["human_labeled"] += stats["human_labeled"]
        result["totals"]["human_empty"] += stats["human_empty"]
        result["totals"]["human_uncertain"] += stats["human_uncertain"]
        result["totals"]["model_no_decision"] += stats["model_no_decision"]
        result["totals"]["both_decided"] += stats["both_decided"]
        result["totals"]["matches"] += stats["matches"]
    if result["totals"]["both_decided"] > 0:
        result["totals"]["agreement"] = (
            result["totals"]["matches"] / result["totals"]["both_decided"]
        )
    else:
        result["totals"]["agreement"] = None
    return result


def read_sheet(sheet_path) -> list[dict[str, str]]:
    with sheet_path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise SamplingError(f"{sheet_path}: empty sheet")
        for required in ("annotation_id", "claim", "allowed_values", "human_label", "human_comment"):
            if required not in reader.fieldnames:
                raise SamplingError(f"{sheet_path}: missing column {required!r}")
        return list(reader)
