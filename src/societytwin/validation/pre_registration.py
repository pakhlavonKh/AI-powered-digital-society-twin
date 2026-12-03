"""Cryptographic SHA-256 Prospective Pre-Registration Forecast Ledger.

Supports tamper-evident registration of ex-ante point and conformal-interval forecasts
before official TÜİK, ÖSYM, or university retention outcomes are released, plus post-release scoring.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from societytwin.common import canonical_hash, new_id, utc_now


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS forecast_registrations (
            record_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            domain TEXT NOT NULL,
            as_of_year INTEGER NOT NULL,
            target_year INTEGER NOT NULL,
            model_id TEXT NOT NULL,
            model_version TEXT NOT NULL,
            hypothesis TEXT NOT NULL,
            code_commit TEXT,
            metrics_json TEXT NOT NULL,
            commitment_sha256 TEXT NOT NULL,
            status TEXT NOT NULL,
            scored_at TEXT,
            actuals_json TEXT,
            scoring_json TEXT
        )
        """
    )
    conn.commit()
    return conn


def _normalize_metrics(metrics: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not metrics:
        raise ValueError("At least one forecast metric item is required for pre-registration.")
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(metrics):
        metric_name = str(item.get("metric_name") or "").strip()
        if not metric_name:
            raise ValueError(f"Metric item at index {idx} is missing non-empty 'metric_name'.")
        entity_id = str(item.get("entity_id") or "national").strip()
        point = float(item["point"])
        if not math.isfinite(point):
            raise ValueError(f"Metric '{metric_name}' point forecast must be finite.")
        lower_raw = item.get("lower")
        upper_raw = item.get("upper")
        lower = float(lower_raw) if lower_raw is not None else None
        upper = float(upper_raw) if upper_raw is not None else None
        if lower is not None and upper is not None and lower > upper:
            raise ValueError(f"Metric '{metric_name}' lower ({lower}) cannot exceed upper ({upper}).")
        alpha = float(item.get("alpha", 0.10))
        normalized.append(
            {
                "metric_name": metric_name,
                "entity_id": entity_id,
                "point": round(point, 6),
                "lower": round(lower, 6) if lower is not None else None,
                "upper": round(upper, 6) if upper is not None else None,
                "alpha": round(alpha, 4),
            }
        )
    normalized.sort(key=lambda m: (m["metric_name"], m["entity_id"]))
    return normalized


def _compute_commitment_hash(payload: Mapping[str, Any]) -> str:
    return canonical_hash(
        {
            "created_at": payload["created_at"],
            "domain": payload["domain"],
            "as_of_year": int(payload["as_of_year"]),
            "target_year": int(payload["target_year"]),
            "model_id": payload["model_id"],
            "model_version": payload["model_version"],
            "hypothesis": payload["hypothesis"],
            "code_commit": payload.get("code_commit"),
            "metrics": payload["metrics"],
        }
    )


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    metrics = json.loads(row["metrics_json"])
    payload = {
        "record_id": row["record_id"],
        "created_at": row["created_at"],
        "domain": row["domain"],
        "as_of_year": int(row["as_of_year"]),
        "target_year": int(row["target_year"]),
        "model_id": row["model_id"],
        "model_version": row["model_version"],
        "hypothesis": row["hypothesis"],
        "code_commit": row["code_commit"],
        "metrics": metrics,
        "commitment_sha256": row["commitment_sha256"],
        "status": row["status"],
        "scored_at": row["scored_at"],
        "actuals": json.loads(row["actuals_json"]) if row["actuals_json"] else None,
        "scoring": json.loads(row["scoring_json"]) if row["scoring_json"] else None,
    }
    expected = _compute_commitment_hash(payload)
    payload["integrity_verified"] = expected == row["commitment_sha256"]
    return payload


def register_prospective_forecast(
    db_path: Path,
    *,
    domain: str,
    as_of_year: int,
    target_year: int,
    model_id: str,
    model_version: str = "1.0",
    metrics: Sequence[Mapping[str, Any]],
    hypothesis: str = "",
    code_commit: str | None = None,
) -> dict[str, Any]:
    """Commit an ex-ante forecast bundle with SHA-256 tamper-evident digest."""
    if int(target_year) < int(as_of_year):
        raise ValueError(
            f"Prospective target_year ({target_year}) must be >= as_of_year ({as_of_year})."
        )
    norm_metrics = _normalize_metrics(metrics)
    record_id = new_id("prereg")
    created_at = utc_now()
    commitment_payload = {
        "created_at": created_at,
        "domain": str(domain).strip(),
        "as_of_year": int(as_of_year),
        "target_year": int(target_year),
        "model_id": str(model_id).strip(),
        "model_version": str(model_version).strip(),
        "hypothesis": str(hypothesis).strip(),
        "code_commit": str(code_commit).strip() if code_commit else None,
        "metrics": norm_metrics,
    }
    commitment_sha256 = _compute_commitment_hash(commitment_payload)

    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO forecast_registrations (
                record_id, created_at, domain, as_of_year, target_year, model_id, model_version,
                hypothesis, code_commit, metrics_json, commitment_sha256, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record_id,
                created_at,
                commitment_payload["domain"],
                commitment_payload["as_of_year"],
                commitment_payload["target_year"],
                commitment_payload["model_id"],
                commitment_payload["model_version"],
                commitment_payload["hypothesis"],
                commitment_payload["code_commit"],
                json.dumps(norm_metrics, ensure_ascii=False, sort_keys=True),
                commitment_sha256,
                "registered",
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM forecast_registrations WHERE record_id = ?",
            (record_id,),
        ).fetchone()
    return _row_to_dict(row)


def get_prospective_forecast(db_path: Path, record_id: str) -> dict[str, Any] | None:
    if not db_path.is_file():
        return None
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM forecast_registrations WHERE record_id = ?",
            (record_id,),
        ).fetchone()
    return _row_to_dict(row) if row is not None else None


def list_prospective_forecasts(
    db_path: Path,
    *,
    domain: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """List pre-registered forecasts and summarize integrity & scored coverage."""
    if not db_path.is_file():
        return {
            "items": [],
            "total": 0,
            "registered_count": 0,
            "scored_count": 0,
            "integrity_verified_all": True,
        }
    query = "SELECT * FROM forecast_registrations WHERE 1=1"
    params: list[Any] = []
    if domain:
        query += " AND domain = ?"
        params.append(domain)
    if status:
        query += " AND status = ?"
        params.append(status)
    query += " ORDER BY created_at DESC"

    with _connect(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
    items = [_row_to_dict(r) for r in rows]
    return {
        "items": items,
        "total": len(items),
        "registered_count": sum(1 for it in items if it["status"] == "registered"),
        "scored_count": sum(1 for it in items if it["status"] == "scored"),
        "integrity_verified_all": all(bool(it["integrity_verified"]) for it in items),
    }


def score_prospective_forecast(
    db_path: Path,
    record_id: str,
    observed_actuals: Sequence[Mapping[str, Any]] | Mapping[str, float],
    *,
    actuals_source: str = "official_release",
) -> dict[str, Any]:
    """Verify SHA-256 commitment integrity and score registered forecasts against published actuals."""
    existing = get_prospective_forecast(db_path, record_id)
    if existing is None:
        raise KeyError(f"Unknown pre-registration record '{record_id}'.")
    if not existing["integrity_verified"]:
        raise ValueError(
            f"Pre-registration commitment integrity check failed for '{record_id}'; refusing to score tampered forecast."
        )

    actual_lookup: dict[tuple[str, str], float] = {}
    fallback_metric_lookup: dict[str, float] = {}
    if isinstance(observed_actuals, Mapping):
        for k, v in observed_actuals.items():
            val = float(v)
            if not math.isfinite(val):
                raise ValueError(f"Observed actual for '{k}' must be finite.")
            if "::" in k:
                m_name, ent = k.split("::", 1)
                actual_lookup[(m_name.strip(), ent.strip())] = val
            else:
                fallback_metric_lookup[str(k).strip()] = val
    else:
        for item in observed_actuals:
            m_name = str(item.get("metric_name") or "").strip()
            ent = str(item.get("entity_id") or "national").strip()
            val = float(item["value"] if "value" in item else item["actual"])
            if not math.isfinite(val):
                raise ValueError(f"Observed actual for '{m_name}' must be finite.")
            actual_lookup[(m_name, ent)] = val
            fallback_metric_lookup.setdefault(m_name, val)

    matched_rows: list[dict[str, Any]] = []
    abs_errors: list[float] = []
    sq_errors: list[float] = []
    signed_errors: list[float] = []
    covered_flags: list[bool] = []
    widths: list[float] = []

    for m in existing["metrics"]:
        key = (m["metric_name"], m["entity_id"])
        actual_val = actual_lookup.get(key)
        if actual_val is None and m["entity_id"] == "national":
            actual_val = fallback_metric_lookup.get(m["metric_name"])
        if actual_val is None:
            continue
        point = float(m["point"])
        err = actual_val - point
        abs_err = abs(err)
        abs_errors.append(abs_err)
        sq_errors.append(err * err)
        signed_errors.append(err)

        lower = m.get("lower")
        upper = m.get("upper")
        covered: bool | None = None
        width: float | None = None
        if lower is not None and upper is not None:
            covered = (lower - 1e-12) <= actual_val <= (upper + 1e-12)
            width = max(0.0, float(upper) - float(lower))
            covered_flags.append(covered)
            widths.append(width)

        matched_rows.append(
            {
                "metric_name": m["metric_name"],
                "entity_id": m["entity_id"],
                "point": point,
                "lower": lower,
                "upper": upper,
                "actual": round(actual_val, 6),
                "signed_error": round(err, 6),
                "abs_error": round(abs_err, 6),
                "covered": covered,
                "interval_width": round(width, 6) if width is not None else None,
            }
        )

    if not matched_rows:
        raise ValueError("No registered metrics matched any keys in observed_actuals.")

    scored_at = utc_now()
    scoring_summary = {
        "actuals_source": actuals_source,
        "matched_metrics": len(matched_rows),
        "total_registered_metrics": len(existing["metrics"]),
        "mae": round(math.fsum(abs_errors) / len(abs_errors), 6),
        "rmse": round(math.sqrt(math.fsum(sq_errors) / len(sq_errors)), 6),
        "mean_signed_bias": round(math.fsum(signed_errors) / len(signed_errors), 6),
        "interval_count": len(covered_flags),
        "picp": round(sum(1 for c in covered_flags if c) / len(covered_flags), 6) if covered_flags else None,
        "mpiw": round(math.fsum(widths) / len(widths), 6) if widths else None,
        "per_metric": matched_rows,
    }
    normalized_actuals = [{"metric_name": r["metric_name"], "entity_id": r["entity_id"], "actual": r["actual"]} for r in matched_rows]

    with _connect(db_path) as conn:
        conn.execute(
            """
            UPDATE forecast_registrations
            SET status = 'scored', scored_at = ?, actuals_json = ?, scoring_json = ?
            WHERE record_id = ?
            """,
            (
                scored_at,
                json.dumps(normalized_actuals, ensure_ascii=False),
                json.dumps(scoring_summary, ensure_ascii=False),
                record_id,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM forecast_registrations WHERE record_id = ?",
            (record_id,),
        ).fetchone()
    return _row_to_dict(row)
