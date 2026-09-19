"""Outcome-blind source eligibility contract for financial Trial 28.

This module deliberately stops at source availability.  It does not import or
call any label, exit, return, portfolio, fitting, scoring, or adjudication code.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd


DEPENDENCY_SCHEMA = "invest_ml.trial28_dependency_report/v1"
ELIGIBILITY_SCHEMA = "financial_source_eligible_symbols/v1"
PRODUCER = {
    "name": "invest_ml.train.trial28_financial_eligibility",
    "version": 1,
}
ENRICH_WINDOW = ("2013-08-19", "2024-01-01")
SEGMENTS = {
    "train": ("2015-01-01", "2021-01-01"),
    "select": ("2021-01-01", "2022-01-01"),
    "screen": ("2022-02-01", "2024-01-01"),
}
TIER_YEARS = tuple(range(2015, 2024))
TARGET_POPULATION = "TEJ source-covered mid_small"
FULL_T1_STATUS = "no_go_unchanged"
REQUIRED_DEPENDENCIES = (
    "price",
    "descriptor",
    "financial_statements",
    "financial_ratios",
    "dividends",
    "execution_clock",
)
NOT_APPLICABLE_DEPENDENCIES = ("holding", "broker", "lending")
_SHA256_LENGTH = 64
FINANCIAL_TABLES = ("financial_statements", "financial_ratios")
FINANCIAL_RATIO_FIELDS = (
    "roe",
    "net_margin",
    "revenue_growth",
    "debt_to_equity",
)
DB_RECONCILIATION_SCHEMA = "invest_ml.trial28_financial_db_reconciliation/v1"


class Trial28FinancialEligibilityError(RuntimeError):
    """A Trial 28 identity or eligibility invariant was not established."""


@dataclass(frozen=True)
class FinancialDbSnapshot:
    """Financial rows captured by one read-only repeatable-read transaction."""

    locator: dict[str, Any]
    table_stats: dict[str, dict[str, Any]]
    statements: pd.DataFrame
    ratios: pd.DataFrame
    statement_count: int


@dataclass(frozen=True)
class FinancialProjectionReconciliation:
    """Canonical reconciliation plus the periods allowed to count as coverage."""

    report: dict[str, Any]
    financial_statements: pd.DataFrame
    financial_ratios: pd.DataFrame


def canonical_json_bytes(value: Any) -> bytes:
    """Serialize one canonical JSON value using the change-wide convention."""
    try:
        return json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise Trial28FinancialEligibilityError(
            f"value is not canonical-JSON serializable: {exc}"
        ) from exc


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _artifact_sha256(value: Mapping[str, Any], digest_field: str) -> str:
    return canonical_sha256(
        {key: item for key, item in value.items() if key != digest_field}
    )


def _is_sha256(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != _SHA256_LENGTH:
        return False
    return all(character in "0123456789abcdefABCDEF" for character in value)


def _date_iso(value: Any) -> str | None:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, (date, datetime, pd.Timestamp)):
        return pd.Timestamp(value).date().isoformat()
    parsed = pd.to_datetime(value, errors="coerce")
    return None if pd.isna(parsed) else pd.Timestamp(parsed).date().isoformat()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _rows_frame(rows: Sequence[Sequence[Any]], columns: Sequence[str]) -> pd.DataFrame:
    return pd.DataFrame.from_records(rows, columns=list(columns))


def read_financial_db_snapshot(
    conn: Any,
    symbols: Sequence[str],
    *,
    repeatable_read: Any,
) -> FinancialDbSnapshot:
    """Read both financial tables in one verified read-only snapshot.

    The connection is injected so the operator entry point can use psycopg
    without making the outcome-blind eligibility module depend on a driver.
    No SQL statement in this function mutates database state.
    """
    members = sorted({str(symbol) for symbol in symbols})
    if (
        isinstance(symbols, (str, bytes))
        or not members
        or len(members) != len(symbols)
    ):
        raise Trial28FinancialEligibilityError(
            "DB snapshot symbols must be a non-empty unique sequence"
        )

    statement_count = 0
    conn.read_only = True
    conn.isolation_level = repeatable_read
    table_stats: dict[str, dict[str, Any]] = {}
    frames: dict[str, pd.DataFrame] = {}

    with conn.transaction():
        with conn.cursor() as cur:

            def execute(sql: str, params: Any = None) -> None:
                nonlocal statement_count
                if params is None:
                    cur.execute(sql)
                else:
                    cur.execute(sql, params)
                statement_count += 1

            execute(
                "SELECT current_setting('transaction_isolation'), "
                "current_setting('transaction_read_only'), "
                "txid_current_snapshot()::text"
            )
            isolation, read_only_setting, snapshot_id = cur.fetchone()
            isolation_text = str(isolation).lower()
            read_only = str(read_only_setting).lower() == "on"
            if isolation_text != "repeatable read" or not read_only:
                raise Trial28FinancialEligibilityError(
                    "database did not establish read-only repeatable-read transaction"
                )

            for table in FINANCIAL_TABLES:
                execute(
                    f"""
                    SELECT count(*)::bigint,
                           count(DISTINCT (company_id, period_end_date))::bigint,
                           count(*) FILTER (WHERE announce_date IS NULL)::bigint,
                           min(period_end_date),
                           max(period_end_date),
                           min(announce_date),
                           max(announce_date)
                    FROM public.{table}
                    """
                )
                (
                    row_count,
                    natural_key_count,
                    null_announce_count,
                    period_first,
                    period_last,
                    announce_first,
                    announce_last,
                ) = cur.fetchone()
                table_stats[table] = {
                    "rows": int(row_count),
                    "natural_keys": int(natural_key_count),
                    "duplicate_natural_keys": int(row_count) - int(natural_key_count),
                    "null_announce_dates": int(null_announce_count),
                    "period_first": _date_iso(period_first),
                    "period_last": _date_iso(period_last),
                    "announce_first": _date_iso(announce_first),
                    "announce_last": _date_iso(announce_last),
                }

            execute(
                """
                SELECT company_id, period_end_date, announce_date
                FROM public.financial_statements
                WHERE company_id = ANY(%s)
                ORDER BY company_id, period_end_date
                """,
                (members,),
            )
            frames["financial_statements"] = _rows_frame(
                cur.fetchall(),
                ("company_id", "period_end_date", "announce_date"),
            )

            execute(
                """
                SELECT company_id, period_end_date, announce_date,
                       roe, net_margin, revenue_growth, debt_to_equity
                FROM public.financial_ratios
                WHERE company_id = ANY(%s)
                ORDER BY company_id, period_end_date
                """,
                (members,),
            )
            frames["financial_ratios"] = _rows_frame(
                cur.fetchall(),
                (
                    "company_id",
                    "period_end_date",
                    "announce_date",
                    *FINANCIAL_RATIO_FIELDS,
                ),
            )

    locator = {
        "tables": [f"public.{table}" for table in FINANCIAL_TABLES],
        "snapshot_id": str(snapshot_id),
        "isolation_level": isolation_text,
        "read_only": read_only,
        "symbols": members,
    }
    return FinancialDbSnapshot(
        locator=locator,
        table_stats=table_stats,
        statements=frames["financial_statements"],
        ratios=frames["financial_ratios"],
        statement_count=statement_count,
    )


def read_financial_feather_projection(
    data_root: str | Path,
    symbols: Sequence[str],
) -> tuple[dict[str, pd.DataFrame], dict[str, Any]]:
    """Read the existing per-symbol feathers and bind every file by SHA-256."""
    root = Path(data_root)
    frames: dict[str, pd.DataFrame] = {}
    files: dict[str, list[dict[str, Any]]] = {}
    for source in FINANCIAL_TABLES:
        parts: list[pd.DataFrame] = []
        source_files: list[dict[str, Any]] = []
        for symbol in sorted({str(value) for value in symbols}):
            path = root / source / f"{symbol}.feather"
            if not path.is_file():
                source_files.append(
                    {
                        "path": str(path),
                        "sha256": None,
                        "present": False,
                        "symbol": symbol,
                    }
                )
                continue
            frame = pd.read_feather(path)
            parts.append(frame)
            source_files.append(
                {
                    "path": str(path),
                    "sha256": _file_sha256(path),
                    "present": True,
                    "rows": int(len(frame)),
                    "symbol": symbol,
                }
            )
        frames[source] = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
        files[source] = source_files
    manifest: dict[str, Any] = {"files": files}
    manifest["manifest_sha256"] = canonical_sha256(manifest)
    return frames, manifest


@dataclass(frozen=True)
class _Projection:
    rows: list[dict[str, Any]]
    rows_by_key: dict[tuple[str, str], dict[str, Any]]
    valid_keys: frozenset[tuple[str, str]]
    duplicate_keys: frozenset[tuple[str, str]]
    violations: list[dict[str, Any]]
    ratio_stats: dict[str, dict[str, int]]
    outside_window_rows: int


def _canonical_ratio(value: Any) -> tuple[Any, str]:
    if value is None or pd.isna(value):
        return None, "null"
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return f"__non_finite__:{value}", "non_finite"
    if not math.isfinite(number):
        return f"__non_finite__:{number}", "non_finite"
    return (0.0 if number == 0 else number), "finite"


def _canonical_projection(
    source: str,
    frame: pd.DataFrame,
    *,
    window: tuple[str, str],
) -> _Projection:
    if not isinstance(frame, pd.DataFrame):
        raise Trial28FinancialEligibilityError(f"{source} projection must be a DataFrame")
    symbol_column = "company_id" if "company_id" in frame.columns else "symbol"
    period_column = (
        "period_end_date" if "period_end_date" in frame.columns else "date"
    )
    required = {symbol_column, period_column, "announce_date"}
    if source == "financial_ratios":
        required.update(FINANCIAL_RATIO_FIELDS)
    missing = sorted(required - set(frame.columns))
    if missing:
        if frame.empty:
            frame = pd.DataFrame(columns=sorted(required))
        else:
            raise Trial28FinancialEligibilityError(
                f"{source} projection is missing required columns: {missing}"
            )

    lo = pd.Timestamp(window[0], tz="UTC")
    hi = pd.Timestamp(window[1], tz="UTC")
    rows: list[dict[str, Any]] = []
    key_counts: dict[tuple[str, str], int] = {}
    raw_validity: list[bool] = []
    violations: list[dict[str, Any]] = []
    outside_window_rows = 0
    ratio_stats = {
        field: {"finite": 0, "null": 0, "non_finite": 0}
        for field in FINANCIAL_RATIO_FIELDS
    }

    for raw in frame.to_dict("records"):
        symbol_value = raw.get(symbol_column)
        symbol = None if symbol_value is None or pd.isna(symbol_value) else str(symbol_value)
        period = pd.to_datetime(raw.get(period_column), utc=True, errors="coerce")
        announce = pd.to_datetime(raw.get("announce_date"), utc=True, errors="coerce")
        period_iso = None if pd.isna(period) else pd.Timestamp(period).date().isoformat()
        announce_iso = (
            None if pd.isna(announce) else pd.Timestamp(announce).date().isoformat()
        )

        # Valid announcements outside the frozen enrich window are not part of
        # this projection. Invalid clocks with an in-window period remain in
        # scope so they cannot silently disappear from the audit.
        period_in_window = not pd.isna(period) and lo <= period < hi
        announce_in_window = not pd.isna(announce) and lo <= announce < hi
        invalid_clock_in_window = period_in_window and (
            pd.isna(announce) or announce < period
        )
        if not announce_in_window and not invalid_clock_in_window:
            outside_window_rows += 1
            continue

        row: dict[str, Any] = {
            "company_id": symbol,
            "period_end_date": period_iso,
            "announce_date": announce_iso,
        }
        if source == "financial_ratios":
            for field in FINANCIAL_RATIO_FIELDS:
                value, classification = _canonical_ratio(raw.get(field))
                row[field] = value
                ratio_stats[field][classification] += 1
        rows.append(row)

        valid = True
        if not symbol or period_iso is None:
            valid = False
            violations.append(
                {
                    "source": source,
                    "reason": "invalid_natural_key",
                    "company_id": symbol,
                    "period_end_date": period_iso,
                }
            )
        if announce_iso is None:
            valid = False
            violations.append(
                {
                    "source": source,
                    "reason": "null_announce_date",
                    "company_id": symbol,
                    "period_end_date": period_iso,
                }
            )
        elif period_iso is not None and announce < period:
            valid = False
            violations.append(
                {
                    "source": source,
                    "reason": "announce_date_precedes_period_end",
                    "company_id": symbol,
                    "period_end_date": period_iso,
                }
            )
        raw_validity.append(valid)
        if symbol and period_iso is not None:
            key = (symbol, period_iso)
            key_counts[key] = key_counts.get(key, 0) + 1

    order = sorted(
        range(len(rows)),
        key=lambda index: canonical_json_bytes(rows[index]),
    )
    rows = [rows[index] for index in order]
    raw_validity = [raw_validity[index] for index in order]
    duplicate_keys = frozenset(key for key, count in key_counts.items() if count > 1)
    for symbol, period_end_date in sorted(duplicate_keys):
        violations.append(
            {
                "source": source,
                "reason": "duplicate_natural_key",
                "company_id": symbol,
                "period_end_date": period_end_date,
            }
        )
    rows_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    valid_keys: set[tuple[str, str]] = set()
    for row, valid in zip(rows, raw_validity, strict=True):
        key_values = (row["company_id"], row["period_end_date"])
        if None in key_values or key_values in duplicate_keys:
            continue
        key = (str(key_values[0]), str(key_values[1]))
        rows_by_key[key] = row
        if valid:
            valid_keys.add(key)
    return _Projection(
        rows=rows,
        rows_by_key=rows_by_key,
        valid_keys=frozenset(valid_keys),
        duplicate_keys=duplicate_keys,
        violations=sorted(violations, key=canonical_json_bytes),
        ratio_stats=ratio_stats,
        outside_window_rows=outside_window_rows,
    )


def _cross_source_legal_keys(
    projections: Mapping[str, _Projection],
    *,
    layer: str,
) -> tuple[set[tuple[str, str]], list[dict[str, Any]]]:
    statements = projections["financial_statements"]
    ratios = projections["financial_ratios"]
    keys = set(statements.rows_by_key) | set(ratios.rows_by_key)
    legal: set[tuple[str, str]] = set()
    conflicts: list[dict[str, Any]] = []
    for key in sorted(keys):
        statement = statements.rows_by_key.get(key)
        ratio = ratios.rows_by_key.get(key)
        reason: str | None = None
        if statement is None:
            reason = "missing_financial_statements_key"
        elif ratio is None:
            reason = "missing_financial_ratios_key"
        elif key not in statements.valid_keys or key not in ratios.valid_keys:
            reason = "invalid_source_clock"
        elif statement["announce_date"] != ratio["announce_date"]:
            reason = "cross_source_announce_date_mismatch"
        if reason is None:
            legal.add(key)
        else:
            conflicts.append(
                {
                    "layer": layer,
                    "reason": reason,
                    "company_id": key[0],
                    "period_end_date": key[1],
                }
            )
    return legal, conflicts


def _coverage_frame(
    projection: _Projection,
    keys: set[tuple[str, str]],
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for key in sorted(keys):
        row = dict(projection.rows_by_key[key])
        row["symbol"] = row.pop("company_id")
        row["date"] = row.pop("period_end_date")
        for field in FINANCIAL_RATIO_FIELDS:
            value = row.get(field)
            if isinstance(value, str) and value.startswith("__non_finite__:"):
                row[field] = float("nan")
        rows.append(row)
    columns = ["symbol", "date", "announce_date"]
    if projection.rows and any(field in projection.rows[0] for field in FINANCIAL_RATIO_FIELDS):
        columns.extend(FINANCIAL_RATIO_FIELDS)
    return pd.DataFrame(rows, columns=columns)


def reconcile_db_feather_projection(
    snapshot: FinancialDbSnapshot,
    feather_frames: Mapping[str, pd.DataFrame],
    *,
    symbols: Sequence[str],
    feather_manifest: Mapping[str, Any] | None = None,
    window: tuple[str, str] = ENRICH_WINDOW,
) -> FinancialProjectionReconciliation:
    """Reconcile canonical DB and feather projections period by period.

    Only periods legal in both layers and byte-equivalent after canonical
    projection are returned as coverage inputs. A conflict is therefore never
    silently counted. Readiness is NO-GO when ambiguity would turn a symbol
    with in-window source rows into structural zero coverage, or when a natural
    key is duplicated.
    """
    members = sorted({str(symbol) for symbol in symbols})
    if (
        isinstance(symbols, (str, bytes))
        or not members
        or len(members) != len(symbols)
    ):
        raise Trial28FinancialEligibilityError(
            "reconciliation symbols must be a non-empty unique sequence"
        )
    if snapshot.locator.get("symbols") != members:
        raise Trial28FinancialEligibilityError(
            "DB snapshot symbol identity differs from reconciliation symbols"
        )
    if snapshot.locator.get("read_only") is not True or (
        snapshot.locator.get("isolation_level") != "repeatable read"
    ):
        raise Trial28FinancialEligibilityError(
            "DB snapshot is not read-only repeatable-read"
        )

    db = {
        "financial_statements": _canonical_projection(
            "financial_statements", snapshot.statements, window=window
        ),
        "financial_ratios": _canonical_projection(
            "financial_ratios", snapshot.ratios, window=window
        ),
    }
    feather = {
        source: _canonical_projection(
            source,
            feather_frames.get(source, pd.DataFrame()),
            window=window,
        )
        for source in FINANCIAL_TABLES
    }
    db_legal, db_conflicts = _cross_source_legal_keys(db, layer="db")
    feather_legal, feather_conflicts = _cross_source_legal_keys(
        feather, layer="feather"
    )

    member_set = set(members)
    unexpected_symbols = sorted(
        {
            key[0]
            for projection in (*db.values(), *feather.values())
            for key in projection.rows_by_key
            if key[0] not in member_set
        }
    )

    projection_conflicts: list[dict[str, Any]] = []
    equal_keys: dict[str, set[tuple[str, str]]] = {}
    for source in FINANCIAL_TABLES:
        db_rows = db[source].rows_by_key
        feather_rows = feather[source].rows_by_key
        source_equal: set[tuple[str, str]] = set()
        for key in sorted(set(db_rows) | set(feather_rows)):
            if key not in db_rows:
                reason = "feather_key_absent_from_db"
            elif key not in feather_rows:
                reason = "db_key_absent_from_feather"
            elif db_rows[key] != feather_rows[key]:
                reason = "canonical_row_mismatch"
            else:
                source_equal.add(key)
                continue
            projection_conflicts.append(
                {
                    "layer": "db_feather",
                    "source": source,
                    "reason": reason,
                    "company_id": key[0],
                    "period_end_date": key[1],
                }
            )
        equal_keys[source] = source_equal

    coverage_keys = (
        db_legal
        & feather_legal
        & equal_keys["financial_statements"]
        & equal_keys["financial_ratios"]
    )
    coverage_keys = {key for key in coverage_keys if key[0] in member_set}
    observed_keys = set().union(
        *(set(projection.rows_by_key) for projection in (*db.values(), *feather.values()))
    )
    candidate_counts = {
        symbol: sum(key[0] == symbol for key in observed_keys) for symbol in members
    }
    coverage_counts = {
        symbol: sum(key[0] == symbol for key in coverage_keys) for symbol in members
    }
    retained_identity_affected = sorted(
        symbol
        for symbol in members
        if candidate_counts[symbol] > 0 and coverage_counts[symbol] == 0
    )
    duplicate_keys = sorted(
        set().union(
            *(projection.duplicate_keys for projection in (*db.values(), *feather.values()))
        )
    )
    violations = sorted(
        [
            *(item for projection in db.values() for item in projection.violations),
            *(item for projection in feather.values() for item in projection.violations),
            *db_conflicts,
            *feather_conflicts,
            *projection_conflicts,
            *(
                {
                    "layer": "db_feather",
                    "reason": "symbol_outside_reconciliation_set",
                    "company_id": symbol,
                }
                for symbol in unexpected_symbols
            ),
        ],
        key=canonical_json_bytes,
    )
    decision = (
        "no_go"
        if retained_identity_affected or duplicate_keys or unexpected_symbols
        else "go"
    )

    projections: dict[str, Any] = {}
    for source in FINANCIAL_TABLES:
        projections[source] = {
            "db": {
                "rows": len(db[source].rows),
                "outside_window_rows": db[source].outside_window_rows,
                "projection_sha256": canonical_sha256(db[source].rows),
            },
            "feather": {
                "rows": len(feather[source].rows),
                "outside_window_rows": feather[source].outside_window_rows,
                "projection_sha256": canonical_sha256(feather[source].rows),
            },
            "projection_equal": db[source].rows == feather[source].rows,
        }
        if source == "financial_ratios":
            projections[source]["db"]["ratio_stats"] = db[source].ratio_stats
            projections[source]["feather"]["ratio_stats"] = feather[source].ratio_stats

    report: dict[str, Any] = {
        "schema": DB_RECONCILIATION_SCHEMA,
        "producer": dict(PRODUCER),
        "holdout_look": False,
        "window": list(window),
        "symbols": members,
        "snapshot": dict(snapshot.locator),
        "table_stats": snapshot.table_stats,
        "statement_count": snapshot.statement_count,
        "feather_manifest": dict(feather_manifest or {}),
        "projections": projections,
        "canonical_projection_sha256": canonical_sha256(
            {
                source: db[source].rows
                for source in FINANCIAL_TABLES
            }
        ),
        "coverage": {
            "legal_periods": len(coverage_keys),
            "periods_by_symbol": coverage_counts,
            "keys_sha256": canonical_sha256(
                [list(key) for key in sorted(coverage_keys)]
            ),
        },
        "conflicts": violations,
        "retained_identity_affected_symbols": retained_identity_affected,
        "decision": decision,
    }
    report["report_sha256"] = _artifact_sha256(report, "report_sha256")
    return FinancialProjectionReconciliation(
        report=report,
        financial_statements=_coverage_frame(db["financial_statements"], coverage_keys),
        financial_ratios=_coverage_frame(db["financial_ratios"], coverage_keys),
    )


def audit_db_feather_reconciliation(
    conn: Any,
    symbols: Sequence[str],
    *,
    data_root: str | Path,
    repeatable_read: Any,
    window: tuple[str, str] = ENRICH_WINDOW,
) -> FinancialProjectionReconciliation:
    """Run the complete read-only DB/feather reconciliation."""
    snapshot = read_financial_db_snapshot(
        conn,
        symbols,
        repeatable_read=repeatable_read,
    )
    frames, manifest = read_financial_feather_projection(data_root, symbols)
    return reconcile_db_feather_projection(
        snapshot,
        frames,
        symbols=symbols,
        feather_manifest=manifest,
        window=window,
    )


def _normalise_identity(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {"locator": None, "sha256": None, "status": "unverifiable"}
    locator = value.get("locator", value.get("path", value.get("source_locator")))
    digest = value.get("sha256", value.get("digest"))
    extras = {
        str(key): item
        for key, item in value.items()
        if key
        not in {
            "locator",
            "path",
            "source_locator",
            "sha256",
            "digest",
            "role",
            "status",
        }
    }
    identity = {
        "locator": str(locator) if locator not in (None, "") else None,
        "sha256": str(digest).lower() if _is_sha256(digest) else None,
        **extras,
    }
    identity["status"] = (
        "ready"
        if identity["locator"] is not None and identity["sha256"] is not None
        else "unverifiable"
    )
    return identity


def build_dependency_report(
    source_identities: Mapping[str, Mapping[str, Any]],
    *,
    full_t1_evidence: Mapping[str, Any],
) -> dict[str, Any]:
    """Build the closed Trial-28 dependency projection.

    Keys outside ``REQUIRED_DEPENDENCIES`` are intentionally not copied.  In
    particular, changing holding, broker, lending, or raw-chip identities does
    not change this report.  The frozen descriptor bytes are the chip boundary.
    """
    dependencies = {
        name: {
            "role": "required",
            **_normalise_identity(source_identities.get(name)),
        }
        for name in REQUIRED_DEPENDENCIES
    }
    dependencies.update(
        {
            name: {
                "role": "not_applicable_to_trial28",
                "status": "not_applicable_to_trial28",
            }
            for name in NOT_APPLICABLE_DEPENDENCIES
        }
    )
    dependencies["raw_chip"] = {
        "role": "descriptor_identity_only",
        "status": "not_read_unless_descriptor_rebuild_is_requested",
    }
    decision = (
        "go"
        if all(
            dependencies[name]["status"] == "ready"
            for name in REQUIRED_DEPENDENCIES
        )
        else "no_go"
    )
    report: dict[str, Any] = {
        "schema": DEPENDENCY_SCHEMA,
        "producer": dict(PRODUCER),
        "holdout_look": False,
        "target_population": TARGET_POPULATION,
        "full_t1_status": FULL_T1_STATUS,
        "full_t1_evidence": _normalise_identity(full_t1_evidence),
        "dependencies": dependencies,
        "decision": decision,
    }
    report["report_sha256"] = _artifact_sha256(report, "report_sha256")
    return report


produce_dependency_report = build_dependency_report


def validate_dependency_report(
    report: Mapping[str, Any], *, require_go: bool = False
) -> None:
    if report.get("schema") != DEPENDENCY_SCHEMA:
        raise Trial28FinancialEligibilityError("dependency report schema mismatch")
    if report.get("holdout_look") is not False:
        raise Trial28FinancialEligibilityError("dependency report is not outcome-blind")
    if report.get("producer") != PRODUCER:
        raise Trial28FinancialEligibilityError("dependency report producer mismatch")
    if report.get("target_population") != TARGET_POPULATION:
        raise Trial28FinancialEligibilityError("dependency report estimand mismatch")
    if report.get("full_t1_status") != FULL_T1_STATUS:
        raise Trial28FinancialEligibilityError("full T1 status was changed")
    full_t1_evidence = report.get("full_t1_evidence")
    if (
        not isinstance(full_t1_evidence, Mapping)
        or full_t1_evidence.get("status") != "ready"
        or not full_t1_evidence.get("locator")
        or not _is_sha256(full_t1_evidence.get("sha256"))
    ):
        raise Trial28FinancialEligibilityError("full T1 evidence is not hash-bound")
    dependencies = report.get("dependencies")
    if not isinstance(dependencies, Mapping):
        raise Trial28FinancialEligibilityError("dependency report has no dependencies")
    expected_names = {
        *REQUIRED_DEPENDENCIES,
        *NOT_APPLICABLE_DEPENDENCIES,
        "raw_chip",
    }
    if set(dependencies) != expected_names:
        raise Trial28FinancialEligibilityError("dependency report is not a closed set")
    for name in REQUIRED_DEPENDENCIES:
        identity = dependencies.get(name)
        if not isinstance(identity, Mapping) or identity.get("role") != "required":
            raise Trial28FinancialEligibilityError(
                f"dependency report is missing required identity: {name}"
            )
        expected_status = (
            "ready"
            if identity.get("locator") and _is_sha256(identity.get("sha256"))
            else "unverifiable"
        )
        if identity.get("status") != expected_status:
            raise Trial28FinancialEligibilityError(
                f"dependency status is inconsistent: {name}"
            )
    for name in NOT_APPLICABLE_DEPENDENCIES:
        identity = dependencies.get(name)
        if not isinstance(identity, Mapping) or identity != {
            "role": "not_applicable_to_trial28",
            "status": "not_applicable_to_trial28",
        }:
            raise Trial28FinancialEligibilityError(
                f"{name} must remain not_applicable_to_trial28"
            )
    raw_chip = dependencies.get("raw_chip")
    if raw_chip != {
        "role": "descriptor_identity_only",
        "status": "not_read_unless_descriptor_rebuild_is_requested",
    }:
        raise Trial28FinancialEligibilityError("raw chip dependency boundary changed")
    actual_decision = (
        "go"
        if all(
            dependencies[name].get("status") == "ready"
            for name in REQUIRED_DEPENDENCIES
        )
        else "no_go"
    )
    if report.get("decision") != actual_decision:
        raise Trial28FinancialEligibilityError("dependency decision is inconsistent")
    digest = report.get("report_sha256")
    if not _is_sha256(digest) or digest != _artifact_sha256(
        report, "report_sha256"
    ):
        raise Trial28FinancialEligibilityError("dependency report digest mismatch")
    if require_go and actual_decision != "go":
        raise Trial28FinancialEligibilityError("dependency report is not GO")


def _normalise_membership(
    descriptor: Mapping[str, Any], *, expected_years: Sequence[int] | None
) -> dict[str, list[str]]:
    if descriptor.get("tier") != "mid_small":
        raise Trial28FinancialEligibilityError(
            "Trial 28 requires the frozen mid_small descriptor; fallback is forbidden"
        )
    raw = descriptor.get("membership")
    if not isinstance(raw, Mapping) or not raw:
        raise Trial28FinancialEligibilityError("descriptor membership is missing")
    membership: dict[str, list[str]] = {}
    for year_value, names_value in raw.items():
        try:
            year = int(year_value)
        except (TypeError, ValueError) as exc:
            raise Trial28FinancialEligibilityError(
                f"invalid membership year: {year_value!r}"
            ) from exc
        if str(year) in membership:
            raise Trial28FinancialEligibilityError(
                f"descriptor repeats normalized membership year: {year}"
            )
        if not isinstance(names_value, Sequence) or isinstance(names_value, (str, bytes)):
            raise Trial28FinancialEligibilityError(
                f"membership {year} must be a symbol sequence"
            )
        names = [str(name) for name in names_value]
        if any(not name for name in names) or len(names) != len(set(names)):
            raise Trial28FinancialEligibilityError(
                f"membership {year} contains blank or duplicate symbols"
            )
        membership[str(year)] = sorted(names)
    membership = dict(sorted(membership.items(), key=lambda pair: int(pair[0])))
    if expected_years is not None and tuple(map(int, membership)) != tuple(expected_years):
        raise Trial28FinancialEligibilityError(
            "descriptor years do not match the frozen Trial 28 years"
        )
    return membership


def annual_membership_intersection(
    descriptor: Mapping[str, Any],
    retained_symbols: Sequence[str],
) -> dict[str, list[str]]:
    """Intersect every frozen annual membership with one frozen retained set."""
    membership = _normalise_membership(descriptor, expected_years=TIER_YEARS)
    retained = [str(symbol) for symbol in retained_symbols]
    if len(retained) != len(set(retained)):
        raise Trial28FinancialEligibilityError("retained symbols contain duplicates")
    universe = set().union(*(set(names) for names in membership.values()))
    unexpected = sorted(set(retained) - universe)
    if unexpected:
        raise Trial28FinancialEligibilityError(
            f"retained symbols are outside frozen membership: {unexpected}"
        )
    retained_set = set(retained)
    return {
        year: sorted(set(names) & retained_set)
        for year, names in membership.items()
    }


build_annual_candidates = annual_membership_intersection


def _utc(values: Any) -> pd.Series:
    return pd.to_datetime(values, utc=True, errors="coerce")


def _normalise_financial_frame(name: str, frame: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame):
        raise Trial28FinancialEligibilityError(f"{name} must be a DataFrame")
    period_column = "period_end_date" if "period_end_date" in frame else "date"
    required = {"symbol", period_column, "announce_date"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise Trial28FinancialEligibilityError(
            f"{name} is missing required columns: {missing}"
        )
    out = frame.copy()
    if period_column != "period_end_date":
        out = out.rename(columns={period_column: "period_end_date"})
    if out["symbol"].isna().any():
        raise Trial28FinancialEligibilityError(f"{name} contains null symbols")
    out["symbol"] = out["symbol"].astype(str)
    out["period_end_date"] = _utc(out["period_end_date"])
    out["announce_date"] = _utc(out["announce_date"])
    duplicate = out.duplicated(["symbol", "period_end_date"], keep=False)
    if duplicate.any():
        keys = (
            out.loc[duplicate, ["symbol", "period_end_date"]]
            .astype(str)
            .drop_duplicates()
            .to_dict("records")
        )
        raise Trial28FinancialEligibilityError(
            f"{name} has duplicate natural keys: {keys[:5]}"
        )
    return out


def _normalise_calendar(symbol: str, values: Any) -> pd.DatetimeIndex:
    calendar = pd.DatetimeIndex(pd.to_datetime(values, utc=True, errors="coerce"))
    calendar = calendar[calendar.notna()].sort_values().unique()
    if len(calendar) == 0:
        raise Trial28FinancialEligibilityError(
            f"missing execution calendar for membership symbol {symbol}"
        )
    return calendar


def _lifecycle_bounds(
    symbol: str, lifecycle: Mapping[str, Mapping[str, Any]] | None
) -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
    if not lifecycle or symbol not in lifecycle:
        return None, None
    value = lifecycle[symbol]
    if not isinstance(value, Mapping):
        raise Trial28FinancialEligibilityError(f"invalid lifecycle for {symbol}")
    start_value = value.get("listed_at", value.get("start"))
    end_value = value.get("delisted_at", value.get("end"))
    start = pd.to_datetime(start_value, utc=True, errors="coerce")
    end = pd.to_datetime(end_value, utc=True, errors="coerce")
    start = None if start_value in (None, "") else pd.Timestamp(start)
    end = None if end_value in (None, "") else pd.Timestamp(end)
    if (start_value not in (None, "") and pd.isna(start)) or (
        end_value not in (None, "") and pd.isna(end)
    ):
        raise Trial28FinancialEligibilityError(f"invalid lifecycle date for {symbol}")
    if start is not None and end is not None and start > end:
        raise Trial28FinancialEligibilityError(f"inverted lifecycle for {symbol}")
    return start, end


def _first_shifted_bar(
    announce_date: pd.Timestamp, calendar: pd.DatetimeIndex
) -> pd.Timestamp | None:
    mapped = int(calendar.searchsorted(announce_date, side="left"))
    shifted = mapped + 1
    return calendar[shifted] if shifted < len(calendar) else None


def _segment_counts(
    membership: Mapping[str, Sequence[str]],
    retained: set[str],
    segments: Mapping[str, tuple[str, str]],
) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {}
    for name, (lo_value, hi_value) in segments.items():
        lo = pd.Timestamp(lo_value, tz="UTC")
        hi = pd.Timestamp(hi_value, tz="UTC")
        members: set[str] = set()
        for year, names in membership.items():
            year_lo = pd.Timestamp(f"{year}-01-01", tz="UTC")
            year_hi = pd.Timestamp(f"{int(year) + 1}-01-01", tz="UTC")
            if year_lo < hi and year_hi > lo:
                members.update(names)
        counts[name] = {
            "membership_symbols": len(members),
            "retained_symbols": len(members & retained),
            "excluded_symbols": len(members - retained),
        }
    return counts


def build_eligibility_artifact(
    descriptor: Mapping[str, Any],
    financial_statements: pd.DataFrame,
    financial_ratios: pd.DataFrame,
    trading_calendars: Mapping[str, Any],
    dependency_report: Mapping[str, Any],
    *,
    lifecycle: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Produce the canonical fixed symbol set without inspecting outcomes."""
    validate_dependency_report(dependency_report, require_go=True)
    membership = _normalise_membership(descriptor, expected_years=TIER_YEARS)
    dependencies = dependency_report["dependencies"]
    descriptor_identity = dependencies["descriptor"]
    statements = _normalise_financial_frame(
        "financial_statements", financial_statements
    )
    ratios = _normalise_financial_frame("financial_ratios", financial_ratios)
    joined = statements[
        ["symbol", "period_end_date", "announce_date"]
    ].merge(
        ratios[["symbol", "period_end_date", "announce_date"]],
        on=["symbol", "period_end_date"],
        how="inner",
        suffixes=("_statements", "_ratios"),
        validate="one_to_one",
    )
    lo = pd.Timestamp(ENRICH_WINDOW[0], tz="UTC")
    hi = pd.Timestamp(ENRICH_WINDOW[1], tz="UTC")
    universe = sorted(set().union(*(set(names) for names in membership.values())))
    rows: dict[str, dict[str, Any]] = {}
    retained: list[str] = []
    excluded: list[str] = []

    for symbol in universe:
        years = [int(year) for year, names in membership.items() if symbol in names]
        calendar = _normalise_calendar(symbol, trading_calendars.get(symbol, []))
        listed_at, delisted_at = _lifecycle_bounds(symbol, lifecycle)
        applicable = calendar[
            calendar.year.astype(int).isin(years)
        ]
        if listed_at is not None:
            applicable = applicable[applicable >= listed_at]
        if delisted_at is not None:
            applicable = applicable[applicable <= delisted_at]
        if len(applicable) == 0:
            raise Trial28FinancialEligibilityError(
                f"no applicable membership/lifecycle bars for {symbol}"
            )

        symbol_joined = joined[joined["symbol"] == symbol]
        clock_valid = symbol_joined[
            symbol_joined["announce_date_statements"].notna()
            & symbol_joined["announce_date_ratios"].notna()
            & symbol_joined["period_end_date"].notna()
            & symbol_joined["announce_date_statements"].eq(
                symbol_joined["announce_date_ratios"]
            )
            & symbol_joined["announce_date_statements"].ge(
                symbol_joined["period_end_date"]
            )
            & symbol_joined["announce_date_statements"].ge(lo)
            & symbol_joined["announce_date_statements"].lt(hi)
        ]
        legal_periods: list[dict[str, str]] = []
        for period in clock_valid.itertuples(index=False):
            available = _first_shifted_bar(period.announce_date_statements, calendar)
            if available is None or available not in applicable:
                continue
            legal_periods.append(
                {
                    "period_end_date": period.period_end_date.date().isoformat(),
                    "announce_date": period.announce_date_statements.date().isoformat(),
                    "available_date": available.date().isoformat(),
                }
            )
        legal_periods.sort(
            key=lambda value: (
                value["period_end_date"],
                value["announce_date"],
                value["available_date"],
            )
        )
        is_retained = bool(legal_periods)
        if is_retained:
            retained.append(symbol)
            reason = "legal_matched_period_present"
            status = "retained"
        else:
            excluded.append(symbol)
            reason = "structural_zero_coverage"
            status = "excluded"
        rows[symbol] = {
            "status": status,
            "reason": reason,
            "effective_membership_span": {
                "years": years,
                "first_bar": applicable.min().date().isoformat(),
                "last_bar": applicable.max().date().isoformat(),
            },
            "coverage": {
                "statement_rows": int((statements["symbol"] == symbol).sum()),
                "ratio_rows": int((ratios["symbol"] == symbol).sum()),
                "matched_periods": int(len(symbol_joined)),
                "valid_clock_window_periods": int(len(clock_valid)),
                "legal_periods": len(legal_periods),
            },
            "legal_periods": legal_periods,
        }

    annual_candidates = {
        year: sorted(set(names) & set(retained))
        for year, names in membership.items()
    }
    annual_counts = {
        year: {
            "membership_symbols": len(names),
            "retained_symbols": len(annual_candidates[year]),
            "excluded_symbols": len(set(names) - set(retained)),
        }
        for year, names in membership.items()
    }
    set_projection = {
        "retained_symbols": retained,
        "excluded_symbols": excluded,
        "annual_candidates": annual_candidates,
    }
    sources = {
        name: dict(dependencies[name])
        for name in REQUIRED_DEPENDENCIES
        if name != "descriptor"
    }
    artifact: dict[str, Any] = {
        "schema": ELIGIBILITY_SCHEMA,
        "producer": dict(PRODUCER),
        "holdout_look": False,
        "outcome_blind": True,
        "target_population": TARGET_POPULATION,
        "full_t1_status": FULL_T1_STATUS,
        "full_t1_evidence": dict(dependency_report["full_t1_evidence"]),
        "enrich_window": list(ENRICH_WINDOW),
        "segments": {name: list(window) for name, window in SEGMENTS.items()},
        "membership_years": [int(year) for year in membership],
        "descriptor": dict(descriptor_identity),
        "sources": sources,
        "dependency_report_sha256": dependency_report["report_sha256"],
        "retained_symbols": retained,
        "excluded_symbols": excluded,
        "symbols": rows,
        "annual_candidates": annual_candidates,
        "counts": {
            "membership_symbols": len(universe),
            "retained_symbols": len(retained),
            "excluded_symbols": len(excluded),
            "annual": annual_counts,
            "segments": _segment_counts(membership, set(retained), SEGMENTS),
        },
        "set_sha256": canonical_sha256(set_projection),
    }
    artifact["artifact_sha256"] = _artifact_sha256(
        artifact, "artifact_sha256"
    )
    validate_eligibility_artifact(artifact)
    return artifact


produce_financial_source_eligible_symbols = build_eligibility_artifact


def validate_eligibility_artifact(artifact: Mapping[str, Any]) -> None:
    if artifact.get("schema") != ELIGIBILITY_SCHEMA:
        raise Trial28FinancialEligibilityError("eligibility artifact schema mismatch")
    if artifact.get("holdout_look") is not False or artifact.get("outcome_blind") is not True:
        raise Trial28FinancialEligibilityError("eligibility artifact is not outcome-blind")
    if artifact.get("producer") != PRODUCER:
        raise Trial28FinancialEligibilityError("eligibility producer mismatch")
    if artifact.get("target_population") != TARGET_POPULATION:
        raise Trial28FinancialEligibilityError("eligibility estimand mismatch")
    if artifact.get("enrich_window") != list(ENRICH_WINDOW):
        raise Trial28FinancialEligibilityError("eligibility window mismatch")
    if artifact.get("segments") != {
        name: list(window) for name, window in SEGMENTS.items()
    }:
        raise Trial28FinancialEligibilityError("eligibility segments mismatch")
    if artifact.get("full_t1_status") != FULL_T1_STATUS:
        raise Trial28FinancialEligibilityError("full T1 status was changed")
    digest = artifact.get("artifact_sha256")
    if not _is_sha256(digest) or digest != _artifact_sha256(
        artifact, "artifact_sha256"
    ):
        raise Trial28FinancialEligibilityError("eligibility artifact digest mismatch")
    retained = artifact.get("retained_symbols")
    excluded = artifact.get("excluded_symbols")
    symbols = artifact.get("symbols")
    annual = artifact.get("annual_candidates")
    membership_years = artifact.get("membership_years")
    if (
        not isinstance(membership_years, list)
        or membership_years != list(TIER_YEARS)
        or any(not isinstance(year, int) for year in membership_years)
    ):
        raise Trial28FinancialEligibilityError("membership years are not canonical")
    if not all(isinstance(value, list) for value in (retained, excluded)):
        raise Trial28FinancialEligibilityError("exact symbol sets are missing")
    if retained != sorted(set(retained)) or excluded != sorted(set(excluded)):
        raise Trial28FinancialEligibilityError("exact symbol sets are not canonical")
    if set(retained) & set(excluded):
        raise Trial28FinancialEligibilityError("retained and excluded sets overlap")
    if not isinstance(symbols, Mapping) or set(symbols) != set(retained) | set(excluded):
        raise Trial28FinancialEligibilityError("symbol details do not close over exact sets")
    for symbol in retained:
        detail = symbols[symbol]
        if detail.get("status") != "retained" or detail.get(
            "reason"
        ) != "legal_matched_period_present":
            raise Trial28FinancialEligibilityError(
                f"retained symbol has invalid reason: {symbol}"
            )
        coverage = detail.get("coverage", {})
        legal_periods = detail.get("legal_periods")
        if (
            not isinstance(legal_periods, list)
            or not legal_periods
            or coverage.get("legal_periods") != len(legal_periods)
        ):
            raise Trial28FinancialEligibilityError(
                f"retained symbol has invalid legal coverage: {symbol}"
            )
    for symbol in excluded:
        detail = symbols[symbol]
        if detail.get("status") != "excluded" or detail.get("reason") != (
            "structural_zero_coverage"
        ):
            raise Trial28FinancialEligibilityError(
                f"excluded symbol has invalid reason: {symbol}"
            )
        if detail.get("coverage", {}).get("legal_periods") != 0:
            raise Trial28FinancialEligibilityError(
                f"excluded symbol has legal coverage: {symbol}"
            )
        if detail.get("legal_periods") != []:
            raise Trial28FinancialEligibilityError(
                f"excluded symbol lists legal periods: {symbol}"
            )
    if not isinstance(annual, Mapping):
        raise Trial28FinancialEligibilityError("annual candidates are missing")
    expected_year_keys = {str(year) for year in membership_years}
    if set(annual) != expected_year_keys:
        raise Trial28FinancialEligibilityError("annual candidate years are incomplete")
    derived_membership: dict[str, list[str]] = {year: [] for year in expected_year_keys}
    for symbol, detail in symbols.items():
        span = detail.get("effective_membership_span")
        if not isinstance(span, Mapping):
            raise Trial28FinancialEligibilityError(
                f"effective membership span is missing: {symbol}"
            )
        years = span.get("years")
        if (
            not isinstance(years, list)
            or years != sorted(set(years))
            or not years
            or not set(years) <= set(membership_years)
            or not span.get("first_bar")
            or not span.get("last_bar")
        ):
            raise Trial28FinancialEligibilityError(
                f"effective membership span is invalid: {symbol}"
            )
        for year in years:
            derived_membership[str(year)].append(symbol)
    derived_membership = {
        year: sorted(names) for year, names in derived_membership.items()
    }
    for year, names in annual.items():
        if names != sorted(set(names)) or not set(names) <= set(retained):
            raise Trial28FinancialEligibilityError(
                f"annual candidate set is invalid for {year}"
            )
        expected = sorted(set(derived_membership[year]) & set(retained))
        if names != expected:
            raise Trial28FinancialEligibilityError(
                f"annual candidate set was recomputed for {year}"
            )
    expected_set_sha = canonical_sha256(
        {
            "retained_symbols": retained,
            "excluded_symbols": excluded,
            "annual_candidates": annual,
        }
    )
    if artifact.get("set_sha256") != expected_set_sha:
        raise Trial28FinancialEligibilityError("eligibility set SHA mismatch")
    counts = artifact.get("counts")
    if not isinstance(counts, Mapping):
        raise Trial28FinancialEligibilityError("eligibility counts are missing")
    expected_overall_counts = {
        "membership_symbols": len(symbols),
        "retained_symbols": len(retained),
        "excluded_symbols": len(excluded),
    }
    if any(counts.get(key) != value for key, value in expected_overall_counts.items()):
        raise Trial28FinancialEligibilityError("overall eligibility counts mismatch")
    expected_annual_counts = {
        year: {
            "membership_symbols": len(names),
            "retained_symbols": len(set(names) & set(retained)),
            "excluded_symbols": len(set(names) - set(retained)),
        }
        for year, names in derived_membership.items()
    }
    if counts.get("annual") != expected_annual_counts:
        raise Trial28FinancialEligibilityError("annual eligibility counts mismatch")
    expected_segment_counts = _segment_counts(
        derived_membership, set(retained), SEGMENTS
    )
    if counts.get("segments") != expected_segment_counts:
        raise Trial28FinancialEligibilityError("segment eligibility counts mismatch")
    sources = artifact.get("sources")
    expected_source_names = set(REQUIRED_DEPENDENCIES) - {"descriptor"}
    if not isinstance(sources, Mapping) or set(sources) != expected_source_names:
        raise Trial28FinancialEligibilityError("artifact source identities are incomplete")
    if not _is_sha256(artifact.get("dependency_report_sha256")):
        raise Trial28FinancialEligibilityError("dependency report SHA is missing")
    full_t1_evidence = artifact.get("full_t1_evidence")
    identities = {"descriptor": artifact.get("descriptor"), **dict(sources)}
    for identity_name, identity in identities.items():
        if not isinstance(identity, Mapping) or identity.get("role") != "required":
            raise Trial28FinancialEligibilityError(
                f"artifact source role is invalid: {identity_name}"
            )
    if isinstance(full_t1_evidence, Mapping):
        identities["full_t1_evidence"] = full_t1_evidence
    else:
        raise Trial28FinancialEligibilityError("full T1 evidence is missing")
    for identity_name, identity in identities.items():
        if not isinstance(identity, Mapping) or identity.get("status") != "ready":
            raise Trial28FinancialEligibilityError(
                f"artifact source is not hash-bound: {identity_name}"
            )
        if not identity.get("locator") or not _is_sha256(identity.get("sha256")):
            raise Trial28FinancialEligibilityError(
                f"artifact source is not hash-bound: {identity_name}"
            )


def guard_consumer_sets(
    artifact: Mapping[str, Any],
    consumers: Mapping[str, Mapping[str, Any]],
) -> None:
    """Require every segment/seed/config consumer to use the frozen annual sets."""
    validate_eligibility_artifact(artifact)
    expected = artifact["annual_candidates"]
    expected_sha = artifact["set_sha256"]
    if not consumers:
        raise Trial28FinancialEligibilityError("no eligibility consumers supplied")
    for consumer, value in consumers.items():
        candidate_sets: Any = value
        if "annual_candidates" in value:
            if value.get("set_sha256") != expected_sha:
                raise Trial28FinancialEligibilityError(
                    f"consumer set SHA mismatch: {consumer}"
                )
            candidate_sets = value["annual_candidates"]
        if not isinstance(candidate_sets, Mapping) or set(candidate_sets) != set(expected):
            raise Trial28FinancialEligibilityError(
                f"consumer years differ from frozen eligibility: {consumer}"
            )
        for year, names_value in candidate_sets.items():
            if not isinstance(names_value, Sequence) or isinstance(
                names_value, (str, bytes)
            ):
                raise Trial28FinancialEligibilityError(
                    f"consumer symbols are invalid: {consumer}/{year}"
                )
            names = [str(name) for name in names_value]
            if len(names) != len(set(names)) or set(names) != set(expected[year]):
                raise Trial28FinancialEligibilityError(
                    f"consumer changed frozen set: {consumer}/{year}"
                )


validate_consumer_sets = guard_consumer_sets


def validate_deterministic_replay(
    reference: Mapping[str, Any], replay: Mapping[str, Any]
) -> None:
    """Fail closed unless two independently produced artifacts are identical."""
    validate_eligibility_artifact(reference)
    validate_eligibility_artifact(replay)
    if canonical_json_bytes(reference) != canonical_json_bytes(replay):
        raise Trial28FinancialEligibilityError(
            "eligibility replay differs from the frozen artifact"
        )


def write_eligibility_artifact(
    artifact: Mapping[str, Any], path: str | Path
) -> Path:
    """Write one canonical artifact without overwriting an existing identity."""
    validate_eligibility_artifact(artifact)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("xb") as handle:
            handle.write(canonical_json_bytes(artifact) + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise Trial28FinancialEligibilityError(
            f"eligibility artifact already exists: {target}"
        ) from exc
    return target


__all__ = [
    "DB_RECONCILIATION_SCHEMA",
    "DEPENDENCY_SCHEMA",
    "ELIGIBILITY_SCHEMA",
    "ENRICH_WINDOW",
    "FINANCIAL_RATIO_FIELDS",
    "FINANCIAL_TABLES",
    "FULL_T1_STATUS",
    "FinancialDbSnapshot",
    "FinancialProjectionReconciliation",
    "NOT_APPLICABLE_DEPENDENCIES",
    "PRODUCER",
    "REQUIRED_DEPENDENCIES",
    "SEGMENTS",
    "TARGET_POPULATION",
    "TIER_YEARS",
    "Trial28FinancialEligibilityError",
    "annual_membership_intersection",
    "audit_db_feather_reconciliation",
    "build_annual_candidates",
    "build_dependency_report",
    "build_eligibility_artifact",
    "canonical_json_bytes",
    "canonical_sha256",
    "guard_consumer_sets",
    "produce_dependency_report",
    "produce_financial_source_eligible_symbols",
    "read_financial_db_snapshot",
    "read_financial_feather_projection",
    "reconcile_db_feather_projection",
    "validate_consumer_sets",
    "validate_dependency_report",
    "validate_deterministic_replay",
    "validate_eligibility_artifact",
    "write_eligibility_artifact",
]
