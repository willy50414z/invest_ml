"""Outcome-blind DB/Feather audit for Trial 31 financial dynamics.

This module deliberately has no label, score, portfolio, or return imports.
It establishes only source identity, point-in-time clocks, natural keys, and
whether the twelve preregistered dynamics can be produced causally.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime
import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from invest_ml.feature.trial31_financial import prepare_financial_events
from invest_ml.train.financial_audit import ENRICH_WINDOW
from invest_ml.train.trial28_financial_eligibility import (
    validate_eligibility_artifact,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_ROOT = Path("/home/willy/code/invest_lab/data/tw_stock/1d")
DEFAULT_ENV_FILE = Path("/home/willy/code/invest_lab/.env")
ELIGIBILITY_RELATIVE = Path(
    "evidence/trial28_financial_eligibility_user_ruling/eligibility.json"
)
DEFAULT_AUDIT_RELATIVE = Path("evidence/trial31-financial-dynamics/audit.json")
SCHEMA = "invest_ml.trial31_financial_dynamics_audit/v1"
RAW_RATIO_FIELDS = (
    "roa",
    "roe",
    "gross_margin",
    "operating_margin",
    "op_income_growth",
    "net_income_growth",
    "cash_flow_ratio",
    "debt_ratio",
    "interest_coverage",
)
DELTA_COLUMNS = (
    "roe_qoq_delta",
    "gross_margin_qoq_delta",
    "operating_margin_qoq_delta",
    "debt_ratio_qoq_delta",
)


class Trial31AuditError(RuntimeError):
    """The outcome-blind source contract could not be established."""


def canonical_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _canonical_cell(value: Any) -> Any:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, (date, datetime, pd.Timestamp)):
        return pd.Timestamp(value).date().isoformat()
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return str(value)
    if not math.isfinite(number):
        return None
    return 0.0 if number == 0 else number


def _normalise_projection(
    frame: pd.DataFrame,
    *,
    source: str,
    value_fields: Sequence[str],
) -> tuple[dict[tuple[str, str], dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    if not isinstance(frame, pd.DataFrame):
        raise Trial31AuditError(f"{source} projection must be a DataFrame")
    symbol_col = "company_id" if "company_id" in frame.columns else "symbol"
    period_col = "period_end_date" if "period_end_date" in frame.columns else "date"
    required = {symbol_col, period_col, "announce_date", *value_fields}
    missing = sorted(required - set(frame.columns))
    if missing:
        return {}, {"rows": int(len(frame)), "missing_columns": missing}, [
            {"source": source, "reason": "missing_columns", "columns": missing}
        ]

    lo = pd.Timestamp(ENRICH_WINDOW[0], tz="UTC")
    hi = pd.Timestamp(ENRICH_WINDOW[1], tz="UTC")
    records: dict[tuple[str, str], dict[str, Any]] = {}
    counts: dict[tuple[str, str], int] = {}
    violations: list[dict[str, Any]] = []
    finite = {field: 0 for field in value_fields}
    native_nan = {field: 0 for field in value_fields}
    nonfinite = {field: 0 for field in value_fields}
    in_window = 0

    for raw in frame.to_dict("records"):
        symbol_raw = raw.get(symbol_col)
        symbol = None if symbol_raw is None or pd.isna(symbol_raw) else str(symbol_raw)
        period = pd.to_datetime(raw.get(period_col), utc=True, errors="coerce")
        announce = pd.to_datetime(raw.get("announce_date"), utc=True, errors="coerce")
        if pd.isna(period) or pd.isna(announce):
            violations.append(
                {
                    "source": source,
                    "reason": "invalid_period_or_announce_date",
                    "symbol": symbol,
                }
            )
            continue
        if announce < period:
            violations.append(
                {
                    "source": source,
                    "reason": "announce_precedes_period_end",
                    "symbol": symbol,
                    "period_end_date": pd.Timestamp(period).date().isoformat(),
                }
            )
            continue
        if not (lo <= announce < hi):
            continue
        if not symbol:
            violations.append({"source": source, "reason": "blank_symbol"})
            continue
        in_window += 1
        period_iso = pd.Timestamp(period).date().isoformat()
        key = (symbol, period_iso)
        counts[key] = counts.get(key, 0) + 1
        row: dict[str, Any] = {
            "symbol": symbol,
            "period_end_date": period_iso,
            "announce_date": pd.Timestamp(announce).date().isoformat(),
        }
        for field in value_fields:
            value = raw.get(field)
            if value is None or pd.isna(value):
                native_nan[field] += 1
                row[field] = None
                continue
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                nonfinite[field] += 1
                row[field] = None
                continue
            if not math.isfinite(number):
                nonfinite[field] += 1
                row[field] = None
            else:
                finite[field] += 1
                row[field] = 0.0 if number == 0 else number
        records[key] = row

    duplicates = sorted(key for key, count in counts.items() if count > 1)
    for symbol, period_end in duplicates:
        violations.append(
            {
                "source": source,
                "reason": "duplicate_natural_key",
                "symbol": symbol,
                "period_end_date": period_end,
            }
        )
        records.pop((symbol, period_end), None)
    stats = {
        "rows": int(len(frame)),
        "in_window_rows": in_window,
        "canonical_rows": len(records),
        "duplicate_natural_keys": len(duplicates),
        "finite": finite,
        "native_nan": native_nan,
        "nonfinite_to_nan": nonfinite,
    }
    return records, stats, violations


def compare_projections(
    db_statements: pd.DataFrame,
    db_ratios: pd.DataFrame,
    feather_statements: pd.DataFrame,
    feather_ratios: pd.DataFrame,
    *,
    missing_files: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """Compare only identities and the nine preregistered raw ratio fields."""
    sources = {
        "db_statements": (db_statements, "financial_statements", ()),
        "db_ratios": (db_ratios, "financial_ratios", RAW_RATIO_FIELDS),
        "feather_statements": (
            feather_statements,
            "financial_statements",
            (),
        ),
        "feather_ratios": (feather_ratios, "financial_ratios", RAW_RATIO_FIELDS),
    }
    canonical: dict[str, dict[tuple[str, str], dict[str, Any]]] = {}
    stats: dict[str, Any] = {}
    violations: list[dict[str, Any]] = []
    for name, (frame, source, fields) in sources.items():
        rows, source_stats, source_violations = _normalise_projection(
            frame, source=f"{name}:{source}", value_fields=fields
        )
        canonical[name] = rows
        stats[name] = source_stats
        violations.extend(source_violations)

    statement_match = canonical["db_statements"] == canonical["feather_statements"]
    ratio_match = canonical["db_ratios"] == canonical["feather_ratios"]
    db_key_match = set(canonical["db_statements"]) == set(canonical["db_ratios"])
    feather_key_match = set(canonical["feather_statements"]) == set(
        canonical["feather_ratios"]
    )
    missing = {
        source: sorted(map(str, symbols))
        for source, symbols in (missing_files or {}).items()
        if symbols
    }
    reasons: list[str] = []
    if violations:
        reasons.append("projection_contract_violation")
    if missing:
        reasons.append("missing_feather_files")
    if not statement_match:
        reasons.append("statement_projection_mismatch")
    if not ratio_match:
        reasons.append("ratio_projection_mismatch")
    if not db_key_match:
        reasons.append("db_cross_table_key_mismatch")
    if not feather_key_match:
        reasons.append("feather_cross_table_key_mismatch")

    return {
        "decision": "no_go" if reasons else "go",
        "reasons": reasons,
        "stats": stats,
        "missing_files": missing,
        "projection_equal": {
            "financial_statements": statement_match,
            "financial_ratios": ratio_match,
            "db_cross_table_keys": db_key_match,
            "feather_cross_table_keys": feather_key_match,
        },
        "projection_sha256": {
            name: canonical_sha256(
                [rows[key] for key in sorted(rows)]
            )
            for name, rows in canonical.items()
        },
        "violation_count": len(violations),
        "violations": violations[:100],
    }


def _read_feathers(
    data_root: Path, symbols: Sequence[str]
) -> tuple[dict[str, pd.DataFrame], dict[str, list[str]], dict[str, Any]]:
    frames: dict[str, list[pd.DataFrame]] = {
        "financial_statements": [],
        "financial_ratios": [],
    }
    missing = {source: [] for source in frames}
    identities: list[dict[str, Any]] = []
    for source in frames:
        columns = ["date", "symbol", "announce_date"]
        if source == "financial_ratios":
            columns.extend(RAW_RATIO_FIELDS)
        for symbol in sorted(set(map(str, symbols))):
            path = data_root / source / f"{symbol}.feather"
            if path.is_symlink() or not path.is_file():
                missing[source].append(symbol)
                continue
            frame = pd.read_feather(path, columns=columns)
            frames[source].append(frame)
            identities.append(
                {
                    "path": path.relative_to(data_root).as_posix(),
                    "size": path.stat().st_size,
                    "sha256": sha256_file(path),
                }
            )
    combined = {
        source: pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
        for source, parts in frames.items()
    }
    manifest = {
        "file_count": len(identities),
        "files_sha256": canonical_sha256(identities),
    }
    return combined, missing, manifest


def _read_db(conn: Any, symbols: Sequence[str], *, repeatable_read: Any) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    members = sorted(set(map(str, symbols)))
    conn.read_only = True
    conn.isolation_level = repeatable_read
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                "SELECT current_setting('transaction_isolation'), "
                "current_setting('transaction_read_only'), "
                "txid_current_snapshot()::text"
            )
            isolation, read_only, snapshot_id = cur.fetchone()
            if str(isolation).lower() != "repeatable read" or str(read_only).lower() != "on":
                raise Trial31AuditError("database snapshot is not read-only repeatable-read")
            table_stats: dict[str, Any] = {}
            for table in ("financial_statements", "financial_ratios"):
                cur.execute(
                    f"""
                    SELECT count(*)::bigint,
                           count(DISTINCT (company_id, period_end_date))::bigint,
                           count(*) FILTER (WHERE announce_date IS NULL)::bigint
                    FROM public.{table}
                    WHERE company_id = ANY(%s)
                    """,
                    (members,),
                )
                total, natural, null_announce = cur.fetchone()
                table_stats[table] = {
                    "rows": int(total),
                    "natural_keys": int(natural),
                    "duplicate_natural_keys": int(total) - int(natural),
                    "null_announce_dates": int(null_announce),
                }
            cur.execute(
                """
                SELECT company_id, period_end_date, announce_date
                FROM public.financial_statements
                WHERE company_id = ANY(%s)
                ORDER BY company_id, period_end_date
                """,
                (members,),
            )
            statements = pd.DataFrame.from_records(
                cur.fetchall(),
                columns=["company_id", "period_end_date", "announce_date"],
            )
            fields_sql = ", ".join(RAW_RATIO_FIELDS)
            cur.execute(
                f"""
                SELECT company_id, period_end_date, announce_date, {fields_sql}
                FROM public.financial_ratios
                WHERE company_id = ANY(%s)
                ORDER BY company_id, period_end_date
                """,
                (members,),
            )
            ratios = pd.DataFrame.from_records(
                cur.fetchall(),
                columns=[
                    "company_id",
                    "period_end_date",
                    "announce_date",
                    *RAW_RATIO_FIELDS,
                ],
            )
    metadata = {
        "snapshot_id": str(snapshot_id),
        "isolation_level": "repeatable read",
        "read_only": True,
        "table_stats": table_stats,
    }
    return statements, ratios, metadata


def _delta_stats(feather_ratios: pd.DataFrame) -> dict[str, Any]:
    frame = feather_ratios.copy()
    if frame.empty:
        return {column: {"finite": 0, "native_nan": 0} for column in DELTA_COLUMNS}
    if "symbol" not in frame.columns or "date" not in frame.columns:
        raise Trial31AuditError("ratio feathers lack symbol/date for delta audit")
    totals = {column: {"finite": 0, "native_nan": 0} for column in DELTA_COLUMNS}
    for _, group in frame.groupby(frame["symbol"].astype(str), sort=False):
        events = group.set_index(pd.DatetimeIndex(pd.to_datetime(group["date"], utc=True)))
        prepared = prepare_financial_events(events)
        for column in DELTA_COLUMNS:
            values = pd.to_numeric(prepared[column], errors="coerce")
            totals[column]["finite"] += int(np.isfinite(values.to_numpy(dtype=float)).sum())
            totals[column]["native_nan"] += int(values.isna().sum())
    return totals


def build_audit_report(
    *,
    db_statements: pd.DataFrame,
    db_ratios: pd.DataFrame,
    feather_statements: pd.DataFrame,
    feather_ratios: pd.DataFrame,
    symbols: Sequence[str],
    db_metadata: Mapping[str, Any],
    file_manifest: Mapping[str, Any],
    missing_files: Mapping[str, Sequence[str]],
    eligibility_sha256: str,
) -> dict[str, Any]:
    comparison = compare_projections(
        db_statements,
        db_ratios,
        feather_statements,
        feather_ratios,
        missing_files=missing_files,
    )
    table_stats = db_metadata.get("table_stats", {})
    global_table_violation = any(
        int(value.get("duplicate_natural_keys", 0)) > 0
        or int(value.get("null_announce_dates", 0)) > 0
        for value in table_stats.values()
    )
    reasons = list(comparison["reasons"])
    if global_table_violation:
        reasons.append("global_table_identity_violation")
    decision = "no_go" if reasons else "go"
    report: dict[str, Any] = {
        "schema": SCHEMA,
        "decision": decision,
        "holdout_look": False,
        "forbidden_inputs_read": [],
        "window": list(ENRICH_WINDOW),
        "symbols": len(set(map(str, symbols))),
        "eligibility_set_sha256": eligibility_sha256,
        "raw_ratio_fields": list(RAW_RATIO_FIELDS),
        "delta_columns": list(DELTA_COLUMNS),
        "db": dict(db_metadata),
        "feather_manifest": dict(file_manifest),
        "comparison": comparison,
        "delta_stats": _delta_stats(feather_ratios),
        "reasons": sorted(set(reasons)),
    }
    report["report_sha256"] = canonical_sha256(report)
    return report


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise Trial31AuditError(f"cannot read JSON: {path}") from exc
    if not isinstance(value, dict):
        raise Trial31AuditError(f"JSON root is not an object: {path}")
    return value


def load_eligibility(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    artifact = _read_json(repo_root / ELIGIBILITY_RELATIVE)
    validate_eligibility_artifact(artifact)
    retained = artifact.get("retained_symbols")
    if not isinstance(retained, list) or len(retained) != 861:
        raise Trial31AuditError("frozen eligibility must contain 861 retained symbols")
    return artifact


def run_audit(
    conn: Any,
    *,
    repeatable_read: Any,
    repo_root: Path = REPO_ROOT,
    data_root: Path = DEFAULT_DATA_ROOT,
) -> dict[str, Any]:
    eligibility = load_eligibility(repo_root)
    symbols = sorted(map(str, eligibility["retained_symbols"]))
    db_statements, db_ratios, db_metadata = _read_db(
        conn, symbols, repeatable_read=repeatable_read
    )
    feathers, missing, manifest = _read_feathers(data_root, symbols)
    return build_audit_report(
        db_statements=db_statements,
        db_ratios=db_ratios,
        feather_statements=feathers["financial_statements"],
        feather_ratios=feathers["financial_ratios"],
        symbols=symbols,
        db_metadata=db_metadata,
        file_manifest=manifest,
        missing_files=missing,
        eligibility_sha256=str(eligibility["set_sha256"]),
    )


def write_audit(path: Path, report: Mapping[str, Any]) -> None:
    data = canonical_bytes(dict(report))
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
            raise Trial31AuditError(f"existing audit differs: {path}")
        return
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(path, flags, 0o644)
    try:
        os.write(descriptor, data)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def validate_audit(path: Path) -> dict[str, Any]:
    report = _read_json(path)
    digest = report.get("report_sha256")
    unsigned = dict(report)
    unsigned.pop("report_sha256", None)
    if (
        report.get("schema") != SCHEMA
        or report.get("holdout_look") is not False
        or report.get("forbidden_inputs_read") != []
        or digest != canonical_sha256(unsigned)
    ):
        raise Trial31AuditError("Trial 31 audit identity is invalid")
    return report


def _env_value(path: Path, name: str) -> str:
    direct = os.environ.get(name, "").strip()
    if direct:
        return direct
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == name:
            return value.strip().strip('"').strip("'")
    raise Trial31AuditError(f"{name} is unavailable")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA_ROOT)
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    parser.add_argument(
        "--output", type=Path, default=REPO_ROOT / DEFAULT_AUDIT_RELATIVE
    )
    args = parser.parse_args(argv)
    import psycopg

    dsn = _env_value(args.env_file, "REGISTRY_DB_URL")
    with psycopg.connect(dsn) as conn:
        report = run_audit(
            conn,
            repeatable_read=psycopg.IsolationLevel.REPEATABLE_READ,
            data_root=args.data_root,
        )
    write_audit(args.output, report)
    print(
        json.dumps(
            {
                "decision": report["decision"],
                "report_sha256": report["report_sha256"],
                "output": str(args.output),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0 if report["decision"] == "go" else 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = [
    "DEFAULT_AUDIT_RELATIVE",
    "DELTA_COLUMNS",
    "RAW_RATIO_FIELDS",
    "SCHEMA",
    "Trial31AuditError",
    "build_audit_report",
    "canonical_bytes",
    "canonical_sha256",
    "compare_projections",
    "load_eligibility",
    "run_audit",
    "sha256_file",
    "validate_audit",
    "write_audit",
]
