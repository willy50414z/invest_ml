"""Outcome-blind source eligibility contract for financial Trial 28.

This module deliberately stops at source availability.  It does not import or
call any label, exit, return, portfolio, fitting, scoring, or adjudication code.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import numbers
import os
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import unquote, urlparse

import pandas as pd


DEPENDENCY_SCHEMA = "invest_ml.trial28_dependency_report/v1"
ELIGIBILITY_SCHEMA = "financial_source_eligible_symbols/v1"
READINESS_SCHEMA = "invest_ml.trial28_financial_readiness/v1"
NO_GO_BLOCKER_SCHEMA = "invest_ml.trial28_financial_no_go_blocker/v1"
READINESS_TRIAL_ID = "financial-levels-trial28"
READINESS_TRIAL_COUNT = "27 -> 28"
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
DIVIDEND_SOURCE_SCHEMA = "invest_ml.trial28_dividend_source_states/v2"
TEJ_GAP_MANIFEST_SCHEMA = "invest_ml.trial28_tej_gap_bundle/v1"
TEJ_STAGING_SCHEMA = "invest_ml.trial28_tej_gap_staging/v1"
TEJ_RECONCILIATION_SCHEMA = "invest_ml.trial28_tej_gap_reconciliation/v1"
DIVIDEND_STATES = (
    "positive_events",
    "attested_zero_events",
    "retained_nan",
    "missing_source_identity",
)
TEJ_STATEMENT_COLUMNS = {
    "現金及約當現金": "cash_and_equivalents",
    "應收帳款及票據": "accounts_receivable",
    "存貨": "inventory",
    "流動資產": "current_assets",
    "不動產廠房及設備": "property_plant_equipment",
    "商譽及無形資產合計": "intangible_assets",
    "非流動資產": "non_current_assets",
    "資產總額": "total_assets",
    "短期借款": "short_term_borrowings",
    "應付帳款及票據": "accounts_payable",
    "流動負債": "current_liabilities",
    "非流動負債": "non_current_liabilities",
    "負債總額": "total_liabilities",
    "普通股股本": "common_stock",
    "資本公積合計": "capital_surplus",
    "保留盈餘": "retained_earnings",
    "母公司股東權益合計": "equity_attributable_to_owners",
    "股東權益總額": "total_equity",
    "營業收入淨額": "net_revenue",
    "營業成本": "cogs",
    "營業毛利": "gross_profit",
    "營業費用": "operating_expenses",
    "研究發展費": "rd_expenses",
    "營業利益": "operating_income",
    "營業外收入及支出": "non_operating_income",
    "稅前淨利": "pretax_income",
    "所得稅費用": "income_tax_expense",
    "歸屬母公司淨利（損）": "net_income_to_parent",
    "本期綜合損益總額": "total_comprehensive_income",
    "稅前息前折舊前淨利": "ebitda",
    "每股盈餘": "eps",
    "加權平均股數": "weighted_average_shares",
    "普通股每股現金股利（盈餘及公積）": "dps_cash",
}
TEJ_RATIO_COLUMNS = {
    "ROA(A)稅後息前": "roa",
    "ROE(A)－稅後": "roe",
    "營業毛利率": "gross_margin",
    "營業利益率": "operating_margin",
    "稅後淨利率": "net_margin",
    "稅前息前折舊前淨利率": "ebitda_margin",
    "營業費用率": "opex_ratio",
    "研究發展費用率": "rd_expense_ratio",
    "每股淨值(B)": "bvps",
    "自由現金流量(D)": "free_cash_flow",
    "營收成長率": "revenue_growth",
    "營業利益成長率": "op_income_growth",
    "稅後淨利成長率": "net_income_growth",
    "淨值成長率": "equity_growth",
    "總資產成長率": "asset_growth",
    "流動比率": "current_ratio",
    "速動比率": "quick_ratio",
    "負債比率": "debt_ratio",
    "總負債/總淨值": "debt_to_equity",
    "利息保障倍數": "interest_coverage",
    "現金流量比率": "cash_flow_ratio",
    "應收帳款週轉次數": "ar_turnover",
    "存貨週轉率（次）": "inventory_turnover",
    "總資產週轉次數": "asset_turnover",
    "固定資產週轉次數": "fixed_asset_turnover",
    "員工人數": "employee_count",
}
TEJ_IDENTITY_COLUMNS = {
    "公司",
    "年月",
    "季別",
    "合併(Y/N)",
    "單季(Q)/單半年(H)",
    "財報發布日",
}
TEJ_REPORT_CATEGORY_COLUMNS = (
    "財報類別（1個別2個體3合併）",
    "財報類別",
)
REPO_ROOT = Path(__file__).resolve().parents[2]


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


@dataclass(frozen=True)
class TejGapStaging:
    """Validated projections that remain isolated from DB/materialized files."""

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


def _canonical_symbols(values: Sequence[str], *, field: str) -> list[str]:
    if isinstance(values, (str, bytes)):
        raise Trial28FinancialEligibilityError(f"{field} must be a symbol sequence")
    symbols = [str(value).strip() for value in values]
    if not symbols or any(not symbol for symbol in symbols):
        raise Trial28FinancialEligibilityError(f"{field} must not be empty")
    if len(symbols) != len(set(symbols)):
        raise Trial28FinancialEligibilityError(f"{field} contains duplicate symbols")
    return sorted(symbols)


def _window_bounds(window: Sequence[str], *, field: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    if isinstance(window, (str, bytes)) or len(window) != 2:
        raise Trial28FinancialEligibilityError(f"{field} must be a half-open date window")
    lo = pd.to_datetime(window[0], utc=True, errors="coerce")
    hi = pd.to_datetime(window[1], utc=True, errors="coerce")
    if pd.isna(lo) or pd.isna(hi) or lo >= hi:
        raise Trial28FinancialEligibilityError(f"{field} is invalid")
    return pd.Timestamp(lo), pd.Timestamp(hi)


def _canonical_cell(value: Any) -> Any:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, (date, datetime, pd.Timestamp)):
        return pd.Timestamp(value).date().isoformat()
    if isinstance(value, bool):
        return value
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, numbers.Real):
        number = float(value)
        if not math.isfinite(number):
            return None
        return 0.0 if number == 0 else number
    return str(value).strip()


def _dividend_frames_by_symbol(
    symbols: Sequence[str],
    dividend_events: Mapping[str, pd.DataFrame | None] | pd.DataFrame,
) -> dict[str, pd.DataFrame | None]:
    if isinstance(dividend_events, pd.DataFrame):
        if "symbol" not in dividend_events.columns:
            raise Trial28FinancialEligibilityError(
                "dividend event frame is missing symbol"
            )
        unexpected = sorted(
            set(dividend_events["symbol"].dropna().astype(str)) - set(symbols)
        )
        if unexpected:
            raise Trial28FinancialEligibilityError(
                f"dividend events escaped the exact symbol set: {unexpected}"
            )
        return {
            symbol: dividend_events[
                dividend_events["symbol"].astype(str).eq(symbol)
            ].copy()
            for symbol in symbols
        }
    if not isinstance(dividend_events, Mapping):
        raise Trial28FinancialEligibilityError(
            "dividend events must be a DataFrame or per-symbol mapping"
        )
    unexpected = sorted(set(map(str, dividend_events)) - set(symbols))
    if unexpected:
        raise Trial28FinancialEligibilityError(
            f"dividend events escaped the exact symbol set: {unexpected}"
        )
    return {symbol: dividend_events.get(symbol) for symbol in symbols}


def build_dividend_source_report(
    symbols: Sequence[str],
    dividend_events: Mapping[str, pd.DataFrame | None] | pd.DataFrame,
    *,
    source_identities: Mapping[str, Mapping[str, Any]],
    negative_attestations: Mapping[str, Mapping[str, Any]] | None = None,
    retained_nan_attestations: Mapping[str, Mapping[str, Any]] | None = None,
    window: tuple[str, str] = ENRICH_WINDOW,
) -> dict[str, Any]:
    """Classify each member without treating an absent file as a zero event.

    A positive event and a zero-event attestation both need a hash-bound source
    identity.  An empty frame by itself proves nothing and therefore remains
    ``missing_source_identity``.
    """
    members = _canonical_symbols(symbols, field="dividend symbols")
    lo, hi = _window_bounds(window, field="dividend window")
    frames = _dividend_frames_by_symbol(members, dividend_events)
    attestations = negative_attestations or {}
    nan_attestations = retained_nan_attestations or {}
    unexpected = sorted(
        (
            set(map(str, source_identities))
            | set(map(str, attestations))
            | set(map(str, nan_attestations))
        )
        - set(members)
    )
    if unexpected:
        raise Trial28FinancialEligibilityError(
            f"dividend identities escaped the exact symbol set: {unexpected}"
        )

    details: dict[str, Any] = {}
    state_sets = {state: [] for state in DIVIDEND_STATES}
    for symbol in members:
        frame = frames[symbol]
        events: list[dict[str, Any]] = []
        if frame is not None:
            if not isinstance(frame, pd.DataFrame):
                raise Trial28FinancialEligibilityError(
                    f"dividend events are not a DataFrame: {symbol}"
                )
            required = {"symbol", "date", "announce_date"}
            missing = sorted(required - set(frame.columns))
            if missing and not frame.empty:
                raise Trial28FinancialEligibilityError(
                    f"dividend events are missing required columns for {symbol}: {missing}"
                )
            if not missing:
                normalised = frame.copy()
                if normalised["symbol"].astype(str).ne(symbol).any():
                    raise Trial28FinancialEligibilityError(
                        f"dividend symbol identity mismatch: {symbol}"
                    )
                normalised["date"] = pd.to_datetime(
                    normalised["date"], utc=True, errors="coerce"
                )
                normalised["announce_date"] = pd.to_datetime(
                    normalised["announce_date"], utc=True, errors="coerce"
                )
                if normalised[["date", "announce_date"]].isna().any().any():
                    raise Trial28FinancialEligibilityError(
                        f"dividend event has an invalid date: {symbol}"
                    )
                duplicate = normalised.duplicated(
                    ["symbol", "date", "announce_date"], keep=False
                )
                if duplicate.any():
                    raise Trial28FinancialEligibilityError(
                        f"dividend event has a duplicate natural key: {symbol}"
                    )
                selected = normalised[
                    normalised["announce_date"].ge(lo)
                    & normalised["announce_date"].lt(hi)
                ]
                events = sorted(
                    [
                        {
                            str(key): _canonical_cell(value)
                            for key, value in row.items()
                        }
                        for row in selected.to_dict("records")
                    ],
                    key=canonical_json_bytes,
                )

        identity = _normalise_identity(source_identities.get(symbol))
        attestation_value = attestations.get(symbol)
        attestation = _normalise_identity(attestation_value)
        attestation_window = (
            list(attestation_value.get("window", []))
            if isinstance(attestation_value, Mapping)
            else []
        )
        attests_zero = bool(
            isinstance(attestation_value, Mapping)
            and attestation_value.get("zero_events") is True
            and attestation_window == list(window)
            and attestation["status"] == "ready"
        )
        nan_value = nan_attestations.get(symbol)
        nan_attestation = _normalise_identity(nan_value)
        attests_nan = bool(
            isinstance(nan_value, Mapping)
            and nan_value.get("feature_value") == "nan"
            and nan_value.get("retained") is True
            and nan_value.get("basis") == "source_not_sustainably_updateable"
            and list(nan_value.get("window", [])) == list(window)
            and nan_attestation["status"] == "ready"
        )
        if attests_zero and attests_nan:
            raise Trial28FinancialEligibilityError(
                f"dividend zero and retained-NaN attestations conflict: {symbol}"
            )
        if events and attests_zero:
            raise Trial28FinancialEligibilityError(
                f"dividend positive events conflict with zero attestation: {symbol}"
            )
        if events and attests_nan:
            raise Trial28FinancialEligibilityError(
                f"dividend positive PIT events conflict with retained-NaN policy: {symbol}"
            )
        if events and identity["status"] == "ready":
            state = "positive_events"
            bound_identity = identity
        elif not events and attests_zero:
            state = "attested_zero_events"
            bound_identity = attestation
        elif not events and attests_nan:
            state = "retained_nan"
            bound_identity = nan_attestation
        else:
            state = "missing_source_identity"
            bound_identity = identity
        state_sets[state].append(symbol)
        details[symbol] = {
            "state": state,
            "event_count": len(events),
            "events_sha256": canonical_sha256(events),
            "source_identity": bound_identity,
        }

    report: dict[str, Any] = {
        "schema": DIVIDEND_SOURCE_SCHEMA,
        "producer": dict(PRODUCER),
        "holdout_look": False,
        "window": list(window),
        "symbols": details,
        "states": state_sets,
        "counts": {state: len(names) for state, names in state_sets.items()},
        "decision": (
            "go" if not state_sets["missing_source_identity"] else "no_go"
        ),
    }
    report["report_sha256"] = _artifact_sha256(report, "report_sha256")
    validate_dividend_source_report(report)
    return report


classify_dividend_sources = build_dividend_source_report


def validate_dividend_source_report(report: Mapping[str, Any]) -> None:
    if report.get("schema") != DIVIDEND_SOURCE_SCHEMA:
        raise Trial28FinancialEligibilityError("dividend source schema mismatch")
    if report.get("producer") != PRODUCER or report.get("holdout_look") is not False:
        raise Trial28FinancialEligibilityError("dividend source report is not outcome-blind")
    digest = report.get("report_sha256")
    if not _is_sha256(digest) or digest != _artifact_sha256(report, "report_sha256"):
        raise Trial28FinancialEligibilityError("dividend source report digest mismatch")
    states = report.get("states")
    details = report.get("symbols")
    if not isinstance(states, Mapping) or set(states) != set(DIVIDEND_STATES):
        raise Trial28FinancialEligibilityError("dividend states are incomplete")
    if not isinstance(details, Mapping):
        raise Trial28FinancialEligibilityError("dividend symbol details are missing")
    flattened: list[str] = []
    for state in DIVIDEND_STATES:
        names = states[state]
        if not isinstance(names, list) or names != sorted(set(names)):
            raise Trial28FinancialEligibilityError("dividend state set is not canonical")
        flattened.extend(names)
        for symbol in names:
            if details.get(symbol, {}).get("state") != state:
                raise Trial28FinancialEligibilityError(
                    f"dividend state detail mismatch: {symbol}"
                )
    if len(flattened) != len(set(flattened)) or set(flattened) != set(details):
        raise Trial28FinancialEligibilityError("dividend state sets do not conserve symbols")
    expected_counts = {state: len(states[state]) for state in DIVIDEND_STATES}
    if report.get("counts") != expected_counts:
        raise Trial28FinancialEligibilityError("dividend state counts mismatch")
    expected_decision = "go" if not states["missing_source_identity"] else "no_go"
    if report.get("decision") != expected_decision:
        raise Trial28FinancialEligibilityError("dividend decision is inconsistent")
    for symbol, detail in details.items():
        event_count = detail.get("event_count")
        if not isinstance(event_count, int) or event_count < 0:
            raise Trial28FinancialEligibilityError(
                f"dividend event count is invalid: {symbol}"
            )
        if detail.get("state") == "positive_events" and event_count == 0:
            raise Trial28FinancialEligibilityError(
                f"positive dividend state has no events: {symbol}"
            )
        if detail.get("state") == "attested_zero_events" and event_count != 0:
            raise Trial28FinancialEligibilityError(
                f"zero dividend state has events: {symbol}"
            )
        if detail.get("state") == "retained_nan" and event_count != 0:
            raise Trial28FinancialEligibilityError(
                f"retained-NaN dividend state has events: {symbol}"
            )
        if not _is_sha256(detail.get("events_sha256")):
            raise Trial28FinancialEligibilityError(
                f"dividend event projection is unbound: {symbol}"
            )
        if detail.get("state") != "missing_source_identity":
            identity = detail.get("source_identity")
            if (
                not isinstance(identity, Mapping)
                or identity.get("status") != "ready"
                or not identity.get("locator")
                or not _is_sha256(identity.get("sha256"))
            ):
                raise Trial28FinancialEligibilityError(
                    f"dividend source identity is unbound: {symbol}"
                )
            if detail.get("state") == "attested_zero_events" and (
                identity.get("zero_events") is not True
                or identity.get("window") != report.get("window")
            ):
                raise Trial28FinancialEligibilityError(
                    f"dividend zero attestation is incomplete: {symbol}"
                )
            if detail.get("state") == "retained_nan" and (
                identity.get("feature_value") != "nan"
                or identity.get("retained") is not True
                or identity.get("basis") != "source_not_sustainably_updateable"
                or identity.get("window") != report.get("window")
            ):
                raise Trial28FinancialEligibilityError(
                    f"dividend retained-NaN attestation is incomplete: {symbol}"
                )


def audit_dividend_source_files(
    data_root: str | Path,
    symbols: Sequence[str],
    *,
    negative_attestations: Mapping[str, Mapping[str, Any]] | None = None,
    retained_nan_attestations: Mapping[str, Mapping[str, Any]] | None = None,
    window: tuple[str, str] = ENRICH_WINDOW,
) -> dict[str, Any]:
    """Read per-symbol feathers while preserving missing-file ambiguity."""
    members = _canonical_symbols(symbols, field="dividend symbols")
    root = Path(data_root)
    frames: dict[str, pd.DataFrame | None] = {}
    identities: dict[str, dict[str, Any]] = {}
    for symbol in members:
        path = root / "dividends" / f"{symbol}.feather"
        if path.is_file():
            frames[symbol] = pd.read_feather(path)
            identities[symbol] = {
                "locator": str(path),
                "sha256": _file_sha256(path),
            }
        else:
            frames[symbol] = None
    return build_dividend_source_report(
        members,
        frames,
        source_identities=identities,
        negative_attestations=negative_attestations,
        retained_nan_attestations=retained_nan_attestations,
        window=window,
    )


def _parse_tej_date(value: Any, *, field: str, position: int) -> str:
    if value is None or pd.isna(value):
        raise Trial28FinancialEligibilityError(
            f"TEJ row {position} has an invalid {field}"
        )
    if isinstance(value, (date, datetime, pd.Timestamp)):
        return pd.Timestamp(value).date().isoformat()
    text = str(value).strip().split(" ", 1)[0]
    for fmt in ("%m/%d/%Y", "%Y/%m/%d", "%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    raise Trial28FinancialEligibilityError(
        f"TEJ row {position} has an invalid {field}"
    )


def _tej_number(value: Any) -> float | None:
    if value is None or pd.isna(value) or str(value).strip() == "":
        return None
    text = str(value).strip().replace(",", "")
    try:
        number = float(text)
    except (TypeError, ValueError, OverflowError) as exc:
        raise Trial28FinancialEligibilityError(
            f"TEJ financial value is not numeric: {value}"
        ) from exc
    if not math.isfinite(number):
        raise Trial28FinancialEligibilityError(
            f"TEJ financial value is not finite: {value}"
        )
    return 0.0 if number == 0 else number


def _tej_raw_projection(frame: pd.DataFrame) -> list[dict[str, Any]]:
    columns = [*TEJ_STATEMENT_COLUMNS, *TEJ_RATIO_COLUMNS]
    rows = [
            {
                "company_id": row["company_id"],
                "company_name": row["company_name"],
                "period_end_date": row["period_end_date"],
                "announce_date": row["announce_date"],
                "quarter": int(row["quarter"]),
                **{column: _tej_number(row[column]) for column in columns},
            }
            for row in frame.to_dict("records")
        ]
    return sorted(
        rows, key=lambda row: (row["company_id"], row["period_end_date"])
    )


def parse_tej_licensed_csv(
    path: str | Path,
    *,
    exact_symbols: Sequence[str],
    window: tuple[str, str],
) -> pd.DataFrame:
    """Read UTF-8/BOM TEJ bytes and fail closed on identity or PIT conflicts."""
    raw_path = Path(path).resolve(strict=True)
    members = _canonical_symbols(exact_symbols, field="TEJ exact symbols")
    lo, hi = _window_bounds(window, field="TEJ query window")
    try:
        with raw_path.open("r", encoding="utf-8-sig", newline="") as handle:
            raw_header = next(csv.reader(handle))
    except (OSError, StopIteration, UnicodeDecodeError) as exc:
        raise Trial28FinancialEligibilityError(f"cannot read TEJ CSV: {exc}") from exc
    header = [str(column).strip() for column in raw_header]
    if not header or any(not column for column in header) or len(header) != len(set(header)):
        raise Trial28FinancialEligibilityError(
            "TEJ headers are empty or collide after whitespace normalization"
        )
    required = TEJ_IDENTITY_COLUMNS | set(TEJ_STATEMENT_COLUMNS) | set(TEJ_RATIO_COLUMNS)
    missing = sorted(required - set(header))
    if missing:
        raise Trial28FinancialEligibilityError(
            f"TEJ CSV is missing required columns: {missing}"
        )
    category_columns = [
        column for column in TEJ_REPORT_CATEGORY_COLUMNS if column in header
    ]
    if len(category_columns) != 1:
        raise Trial28FinancialEligibilityError(
            "TEJ CSV must contain exactly one financial report category column"
        )
    try:
        frame = pd.read_csv(
            raw_path,
            encoding="utf-8-sig",
            dtype=object,
            keep_default_na=False,
        )
    except (OSError, UnicodeDecodeError, pd.errors.ParserError) as exc:
        raise Trial28FinancialEligibilityError(f"cannot parse TEJ CSV: {exc}") from exc
    if len(frame.columns) != len(header):
        raise Trial28FinancialEligibilityError("TEJ header width changed while parsing")
    frame.columns = header
    if frame.empty:
        raise Trial28FinancialEligibilityError("TEJ CSV has no data rows")

    normalised: list[dict[str, Any]] = []
    seen: dict[tuple[str, str], str] = {}
    category_column = category_columns[0]
    for position, row in enumerate(frame.to_dict("records"), 1):
        company = str(row["公司"]).strip()
        parts = re.split(r"\s+", company, maxsplit=1)
        symbol = parts[0] if parts else ""
        name = parts[1].strip() if len(parts) == 2 else ""
        if not re.fullmatch(r"[0-9A-Z]{4,6}", symbol):
            raise Trial28FinancialEligibilityError(
                f"TEJ row {position} has an invalid company id"
            )
        if symbol not in set(members):
            raise Trial28FinancialEligibilityError(
                f"TEJ row {position} escaped the exact symbol set"
            )
        if str(row["合併(Y/N)"]).strip().upper() != "Y":
            raise Trial28FinancialEligibilityError(
                f"TEJ row {position} is not consolidated"
            )
        if str(row["單季(Q)/單半年(H)"]).strip().upper() != "Q":
            raise Trial28FinancialEligibilityError(
                f"TEJ row {position} is not single-quarter"
            )
        category = str(row[category_column]).strip()
        if category not in {"3", "3.0", "合併"} and not category.startswith("3合併"):
            raise Trial28FinancialEligibilityError(
                f"TEJ row {position} does not have consolidated report identity"
            )
        try:
            quarter = int(float(str(row["季別"]).strip()))
        except (TypeError, ValueError) as exc:
            raise Trial28FinancialEligibilityError(
                f"TEJ row {position} has an invalid quarter"
            ) from exc
        if quarter not in {1, 2, 3, 4}:
            raise Trial28FinancialEligibilityError(
                f"TEJ row {position} has an invalid quarter"
            )
        period = _parse_tej_date(row["年月"], field="period_end_date", position=position)
        announce = _parse_tej_date(
            row["財報發布日"], field="announce_date", position=position
        )
        period_ts = pd.Timestamp(period, tz="UTC")
        announce_ts = pd.Timestamp(announce, tz="UTC")
        if not lo <= period_ts < hi:
            raise Trial28FinancialEligibilityError(
                f"TEJ row {position} is outside the exact query window"
            )
        if announce_ts < period_ts:
            raise Trial28FinancialEligibilityError(
                f"TEJ row {position} announce_date precedes period_end_date"
            )
        key = (symbol, period)
        if key in seen:
            if seen[key] != announce:
                raise Trial28FinancialEligibilityError(
                    "revision_history_unknown: duplicate period announcements"
                )
            raise Trial28FinancialEligibilityError("duplicate TEJ financial natural key")
        seen[key] = announce
        normalised.append(
            {
                **{str(key): value for key, value in row.items()},
                "company_id": symbol,
                "company_name": name,
                "period_end_date": period,
                "announce_date": announce,
                "quarter": quarter,
            }
        )
    observed = sorted({row["company_id"] for row in normalised})
    if observed != members:
        raise Trial28FinancialEligibilityError(
            "TEJ CSV does not cover the manifest exact symbol set"
        )
    result = pd.DataFrame(normalised).sort_values(
        ["company_id", "period_end_date"], kind="stable"
    ).reset_index(drop=True)
    result.attrs["raw_columns"] = header
    return result


def _assert_credential_free(value: Any, *, path: str = "request") -> None:
    secret = re.compile(
        r"(?:password|passwd|token|secret|cookie|authorization|credential|dsn)",
        re.IGNORECASE,
    )
    if isinstance(value, Mapping):
        for key, item in value.items():
            if secret.search(str(key)):
                raise Trial28FinancialEligibilityError(
                    f"credential-shaped key is forbidden in {path}: {key}"
                )
            _assert_credential_free(item, path=f"{path}.{key}")
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for index, item in enumerate(value):
            _assert_credential_free(item, path=f"{path}[{index}]")
    elif isinstance(value, str) and re.search(r"\w+://[^/\s:@]+:[^/\s@]+@", value):
        raise Trial28FinancialEligibilityError(
            f"credential-shaped URL is forbidden in {path}"
        )


def build_tej_gap_manifest(
    raw_path: str | Path,
    *,
    exact_symbols: Sequence[str],
    window: tuple[str, str],
    source_version: str,
    query_metadata: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind one repo-external licensed CSV without copying or mutating it."""
    path = Path(raw_path).resolve(strict=True)
    try:
        path.relative_to(REPO_ROOT.resolve())
    except ValueError:
        pass
    else:
        raise Trial28FinancialEligibilityError(
            "licensed TEJ raw file must remain outside the repo"
        )
    if not source_version.strip():
        raise Trial28FinancialEligibilityError("TEJ source version is required")
    _assert_credential_free(query_metadata)
    members = _canonical_symbols(exact_symbols, field="TEJ exact symbols")
    frame = parse_tej_licensed_csv(path, exact_symbols=members, window=window)
    projection = _tej_raw_projection(frame)
    manifest: dict[str, Any] = {
        "schema": TEJ_GAP_MANIFEST_SCHEMA,
        "producer": dict(PRODUCER),
        "holdout_look": False,
        "source": "TEJ licensed financial CSV",
        "source_version": source_version,
        "disposition": "gap_only",
        "redistribution": "licensed",
        "exact_query": {"symbols": members, "window": list(window)},
        "request": dict(query_metadata),
        "raw": {
            "locator": path.as_uri(),
            "sha256": _file_sha256(path),
            "row_count": len(frame),
            "date_range": [
                str(frame["period_end_date"].min()),
                str(frame["period_end_date"].max()),
            ],
            "columns": list(frame.attrs["raw_columns"]),
            "immutable": True,
            "storage": "external_licensed",
        },
        "natural_key": ["company_id", "period_end_date"],
        "keys": [
            [row["company_id"], row["period_end_date"]] for row in projection
        ],
        "projection_sha256": canonical_sha256(projection),
    }
    manifest["manifest_sha256"] = _artifact_sha256(
        manifest, "manifest_sha256"
    )
    validate_tej_gap_manifest(manifest, verify_raw=True)
    return manifest


def _file_uri_path(locator: str) -> Path:
    parsed = urlparse(locator)
    if parsed.scheme != "file" or parsed.netloc not in {"", "localhost"}:
        raise Trial28FinancialEligibilityError("TEJ raw locator is not a local file URI")
    return Path(unquote(parsed.path)).resolve()


def validate_tej_gap_manifest(
    manifest: Mapping[str, Any], *, verify_raw: bool = False
) -> None:
    if manifest.get("schema") != TEJ_GAP_MANIFEST_SCHEMA:
        raise Trial28FinancialEligibilityError("TEJ gap manifest schema mismatch")
    if manifest.get("producer") != PRODUCER or manifest.get("holdout_look") is not False:
        raise Trial28FinancialEligibilityError("TEJ gap manifest is not outcome-blind")
    if manifest.get("disposition") != "gap_only" or manifest.get(
        "redistribution"
    ) != "licensed":
        raise Trial28FinancialEligibilityError("TEJ bundle is not licensed gap-only")
    digest = manifest.get("manifest_sha256")
    if not _is_sha256(digest) or digest != _artifact_sha256(
        manifest, "manifest_sha256"
    ):
        raise Trial28FinancialEligibilityError("TEJ gap manifest digest mismatch")
    exact = manifest.get("exact_query")
    if not isinstance(exact, Mapping):
        raise Trial28FinancialEligibilityError("TEJ exact query is missing")
    members = _canonical_symbols(exact.get("symbols", []), field="TEJ exact symbols")
    if exact.get("symbols") != members:
        raise Trial28FinancialEligibilityError("TEJ exact symbols are not canonical")
    _window_bounds(exact.get("window", []), field="TEJ query window")
    request = manifest.get("request")
    if not isinstance(request, Mapping):
        raise Trial28FinancialEligibilityError("TEJ request metadata is missing")
    _assert_credential_free(request)
    if manifest.get("source") != "TEJ licensed financial CSV" or not isinstance(
        manifest.get("source_version"), str
    ) or not manifest["source_version"].strip():
        raise Trial28FinancialEligibilityError("TEJ source identity is incomplete")
    if manifest.get("natural_key") != ["company_id", "period_end_date"]:
        raise Trial28FinancialEligibilityError("TEJ natural key changed")
    if not _is_sha256(manifest.get("projection_sha256")):
        raise Trial28FinancialEligibilityError("TEJ projection SHA is missing")
    raw = manifest.get("raw")
    if (
        not isinstance(raw, Mapping)
        or raw.get("immutable") is not True
        or raw.get("storage") != "external_licensed"
        or not _is_sha256(raw.get("sha256"))
        or not isinstance(raw.get("locator"), str)
        or not raw["locator"].startswith("file://")
        or not isinstance(raw.get("row_count"), int)
        or raw["row_count"] <= 0
        or not isinstance(raw.get("columns"), list)
        or len(raw["columns"]) != len(set(raw["columns"]))
    ):
        raise Trial28FinancialEligibilityError("TEJ raw identity is incomplete")
    raw_date_range = raw.get("date_range")
    if not isinstance(raw_date_range, list) or len(raw_date_range) != 2:
        raise Trial28FinancialEligibilityError("TEJ raw date range is incomplete")
    raw_lo = pd.to_datetime(raw_date_range[0], utc=True, errors="coerce")
    raw_hi = pd.to_datetime(raw_date_range[1], utc=True, errors="coerce")
    if pd.isna(raw_lo) or pd.isna(raw_hi) or raw_lo > raw_hi:
        raise Trial28FinancialEligibilityError("TEJ raw date range is invalid")
    path = _file_uri_path(raw["locator"])
    try:
        path.relative_to(REPO_ROOT.resolve())
    except ValueError:
        pass
    else:
        raise Trial28FinancialEligibilityError(
            "licensed TEJ raw file must remain outside the repo"
        )
    keys = manifest.get("keys")
    valid_keys = isinstance(keys, list) and all(
        isinstance(key, list)
        and len(key) == 2
        and all(isinstance(item, str) and item for item in key)
        for key in (keys or [])
    )
    if not valid_keys:
        raise Trial28FinancialEligibilityError("TEJ manifest keys are not canonical")
    assert isinstance(keys, list)
    if (
        keys != sorted(keys)
        or len(keys) != len({tuple(key) for key in keys})
        or any(key[0] not in members for key in keys)
    ):
        raise Trial28FinancialEligibilityError("TEJ manifest keys are not canonical")
    if verify_raw:
        if not path.is_file() or _file_sha256(path) != raw["sha256"]:
            raise Trial28FinancialEligibilityError("TEJ licensed raw bytes drifted")
        frame = parse_tej_licensed_csv(
            path,
            exact_symbols=members,
            window=tuple(exact["window"]),
        )
        projection = _tej_raw_projection(frame)
        replay_keys = [
            [row["company_id"], row["period_end_date"]] for row in projection
        ]
        if (
            len(frame) != raw.get("row_count")
            or replay_keys != keys
            or canonical_sha256(projection) != manifest.get("projection_sha256")
            or list(frame.attrs["raw_columns"]) != raw.get("columns")
            or [
                str(frame["period_end_date"].min()),
                str(frame["period_end_date"].max()),
            ]
            != raw_date_range
        ):
            raise Trial28FinancialEligibilityError(
                "TEJ raw projection differs from the immutable manifest"
            )


def write_tej_gap_manifest(manifest: Mapping[str, Any], path: str | Path) -> Path:
    validate_tej_gap_manifest(manifest, verify_raw=True)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("xb") as handle:
            handle.write(canonical_json_bytes(manifest) + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise Trial28FinancialEligibilityError(
            f"TEJ gap manifest already exists: {target}"
        ) from exc
    return target


def stage_tej_gap_bundle(
    manifest: Mapping[str, Any],
    *,
    applicable_symbols: Sequence[str],
    window: tuple[str, str] = ENRICH_WINDOW,
) -> TejGapStaging:
    """Create isolated projections; this function performs no materialization."""
    validate_tej_gap_manifest(manifest, verify_raw=True)
    exact = manifest["exact_query"]
    members = _canonical_symbols(applicable_symbols, field="TEJ applicable symbols")
    if not set(members) <= set(exact["symbols"]):
        raise Trial28FinancialEligibilityError(
            "TEJ staging symbols escaped the manifest exact set"
        )
    lo, hi = _window_bounds(window, field="TEJ staging window")
    query_lo, query_hi = _window_bounds(exact["window"], field="TEJ query window")
    if lo < query_lo or hi > query_hi:
        raise Trial28FinancialEligibilityError(
            "TEJ staging window escaped the manifest query window"
        )
    path = _file_uri_path(manifest["raw"]["locator"])
    frame = parse_tej_licensed_csv(
        path,
        exact_symbols=exact["symbols"],
        window=tuple(exact["window"]),
    )
    announce = pd.to_datetime(frame["announce_date"], utc=True)
    selected = frame[
        frame["company_id"].isin(members) & announce.ge(lo) & announce.lt(hi)
    ].copy()
    if selected.empty:
        raise Trial28FinancialEligibilityError("TEJ staging projection is empty")
    raw_projection = _tej_raw_projection(selected)
    statements = pd.DataFrame(
        [
            {
                "company_id": row["company_id"],
                "period_end_date": row["period_end_date"],
                "announce_date": row["announce_date"],
                "quarter": row["quarter"],
                **{
                    target: row[source]
                    for source, target in TEJ_STATEMENT_COLUMNS.items()
                },
            }
            for row in raw_projection
        ]
    )
    ratios = pd.DataFrame(
        [
            {
                "company_id": row["company_id"],
                "period_end_date": row["period_end_date"],
                "announce_date": row["announce_date"],
                "quarter": row["quarter"],
                **{
                    target: row[source] for source, target in TEJ_RATIO_COLUMNS.items()
                },
            }
            for row in raw_projection
        ]
    )
    keys = [
        [row["company_id"], row["period_end_date"]] for row in raw_projection
    ]
    report: dict[str, Any] = {
        "schema": TEJ_STAGING_SCHEMA,
        "producer": dict(PRODUCER),
        "holdout_look": False,
        "manifest_sha256": manifest["manifest_sha256"],
        "window": list(window),
        "symbols": members,
        "allowed_keys": keys,
        "rows": len(keys),
        "projections": {
            "financial_statements": canonical_sha256(
                _materialization_rows("financial_statements", statements)
            ),
            "financial_ratios": canonical_sha256(
                _materialization_rows("financial_ratios", ratios)
            ),
        },
    }
    report["report_sha256"] = _artifact_sha256(report, "report_sha256")
    staging = TejGapStaging(report, statements, ratios)
    validate_tej_gap_staging(staging)
    return staging


def validate_tej_gap_staging(staging: TejGapStaging) -> None:
    if not isinstance(staging, TejGapStaging):
        raise Trial28FinancialEligibilityError("TEJ staging has an invalid shape")
    report = staging.report
    if report.get("schema") != TEJ_STAGING_SCHEMA:
        raise Trial28FinancialEligibilityError("TEJ staging schema mismatch")
    if report.get("producer") != PRODUCER or report.get("holdout_look") is not False:
        raise Trial28FinancialEligibilityError("TEJ staging is not outcome-blind")
    digest = report.get("report_sha256")
    if not _is_sha256(digest) or digest != _artifact_sha256(report, "report_sha256"):
        raise Trial28FinancialEligibilityError("TEJ staging report digest mismatch")
    if not _is_sha256(report.get("manifest_sha256")):
        raise Trial28FinancialEligibilityError("TEJ staging manifest SHA is missing")
    members = _canonical_symbols(report.get("symbols", []), field="TEJ staging symbols")
    if report.get("symbols") != members:
        raise Trial28FinancialEligibilityError("TEJ staging symbols are not canonical")
    _window_bounds(report.get("window", []), field="TEJ staging window")
    allowed = report.get("allowed_keys")
    if (
        not isinstance(allowed, list)
        or not allowed
        or allowed != sorted(allowed)
        or not all(
            isinstance(key, list)
            and len(key) == 2
            and key[0] in members
            and all(isinstance(item, str) and item for item in key)
            for key in allowed
        )
        or len(allowed) != len({tuple(key) for key in allowed})
        or report.get("rows") != len(allowed)
    ):
        raise Trial28FinancialEligibilityError("TEJ staging keys are not canonical")
    projections = report.get("projections")
    if not isinstance(projections, Mapping) or set(projections) != set(FINANCIAL_TABLES):
        raise Trial28FinancialEligibilityError("TEJ staging projections are incomplete")
    for source in FINANCIAL_TABLES:
        rows = _materialization_rows(source, getattr(staging, source))
        keys = [[row["company_id"], row["period_end_date"]] for row in rows]
        if keys != allowed or canonical_sha256(rows) != projections[source]:
            raise Trial28FinancialEligibilityError(
                f"TEJ staging projection identity mismatch: {source}"
            )


def _materialization_rows(source: str, value: Any) -> list[dict[str, Any]]:
    if source not in FINANCIAL_TABLES:
        raise Trial28FinancialEligibilityError("unknown TEJ materialization source")
    if isinstance(value, pd.DataFrame):
        records = value.to_dict("records")
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        records = [dict(row) for row in value]
    else:
        raise Trial28FinancialEligibilityError(
            f"{source} materialization projection has an invalid shape"
        )
    canonical: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for position, raw in enumerate(records, 1):
        row = dict(raw)
        symbol = row.pop("symbol", row.get("company_id", None))
        row.pop("company_id", None)
        period = row.pop("date", row.get("period_end_date", None))
        row.pop("period_end_date", None)
        symbol_text = "" if symbol is None else str(symbol).strip()
        period_iso = _date_iso(period)
        if not symbol_text or period_iso is None:
            raise Trial28FinancialEligibilityError(
                f"{source} materialization row {position} has an invalid natural key"
            )
        key = (symbol_text, period_iso)
        if key in seen:
            raise Trial28FinancialEligibilityError(
                f"{source} materialization projection has duplicate natural keys"
            )
        seen.add(key)
        value_fields = (
            tuple(TEJ_STATEMENT_COLUMNS.values())
            if source == "financial_statements"
            else tuple(TEJ_RATIO_COLUMNS.values())
        )
        projected = {
            "company_id": symbol_text,
            "period_end_date": period_iso,
            "announce_date": _date_iso(row.get("announce_date")),
            "quarter": _canonical_cell(row.get("quarter")),
        }
        projected.update(
            {field: _canonical_cell(row.get(field)) for field in value_fields}
        )
        canonical.append(projected)
    return sorted(
        canonical,
        key=lambda row: (row["company_id"], row["period_end_date"]),
    )


def reconcile_tej_gap_materialization(
    staging: TejGapStaging,
    *,
    before: Mapping[str, Any],
    database_after: Mapping[str, Any],
    feather_after: Mapping[str, Any],
) -> dict[str, Any]:
    """Prove exact-key mutation and equal DB/feather projections after staging."""
    validate_tej_gap_staging(staging)
    allowed = {tuple(key) for key in staging.report.get("allowed_keys", [])}
    source_reports: dict[str, Any] = {}
    all_changed: set[tuple[str, str]] = set()
    for source in FINANCIAL_TABLES:
        before_rows = _materialization_rows(source, before.get(source, []))
        db_rows = _materialization_rows(source, database_after.get(source, []))
        feather_rows = _materialization_rows(source, feather_after.get(source, []))
        staged_frame = getattr(staging, source)
        staged_rows = _materialization_rows(source, staged_frame)

        def keyed(rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
            return {
                (row["company_id"], row["period_end_date"]): row for row in rows
            }

        before_map = keyed(before_rows)
        db_map = keyed(db_rows)
        feather_map = keyed(feather_rows)
        staged_map = keyed(staged_rows)
        if db_map != feather_map:
            raise Trial28FinancialEligibilityError(
                f"{source} materialization DB/feather projection mismatch"
            )
        if set(staged_map) != allowed:
            raise Trial28FinancialEligibilityError(
                f"{source} staging keys differ from the manifest keys"
            )
        for key, row in staged_map.items():
            if db_map.get(key) != row:
                raise Trial28FinancialEligibilityError(
                    f"{source} materialization differs from validated staging"
                )
        changed = {
            key
            for key in set(before_map) | set(db_map)
            if before_map.get(key) != db_map.get(key)
        }
        escaped = changed - allowed
        if escaped:
            raise Trial28FinancialEligibilityError(
                f"{source} materialization changed keys outside the manifest"
            )
        all_changed.update(changed)
        source_reports[source] = {
            "before_projection_sha256": canonical_sha256(before_rows),
            "database_after_projection_sha256": canonical_sha256(db_rows),
            "feather_after_projection_sha256": canonical_sha256(feather_rows),
            "changed_keys": [list(key) for key in sorted(changed)],
        }
    report: dict[str, Any] = {
        "schema": TEJ_RECONCILIATION_SCHEMA,
        "producer": dict(PRODUCER),
        "holdout_look": False,
        "staging_report_sha256": staging.report["report_sha256"],
        "sources": source_reports,
        "changed_keys": [list(key) for key in sorted(all_changed)],
        "decision": "go",
    }
    report["report_sha256"] = _artifact_sha256(report, "report_sha256")
    return report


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
                "first_bar": (
                    applicable.min().date().isoformat()
                    if len(applicable)
                    else None
                ),
                "last_bar": (
                    applicable.max().date().isoformat()
                    if len(applicable)
                    else None
                ),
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
        first_bar = span.get("first_bar")
        last_bar = span.get("last_bar")
        empty_applicable_span = (
            symbol in excluded and first_bar is None and last_bar is None
        )
        if (
            not isinstance(years, list)
            or years != sorted(set(years))
            or not years
            or not set(years) <= set(membership_years)
            or (
                not empty_applicable_span
                and (not first_bar or not last_bar)
            )
            or (first_bar is None) != (last_bar is None)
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


def _validate_decision_report(
    report: Mapping[str, Any],
    *,
    schema: str,
    label: str,
) -> None:
    """Validate the common identity carried by outcome-blind audit reports."""
    if report.get("schema") != schema:
        raise Trial28FinancialEligibilityError(f"{label} schema mismatch")
    if report.get("producer") != PRODUCER or report.get("holdout_look") is not False:
        raise Trial28FinancialEligibilityError(f"{label} is not outcome-blind")
    digest = report.get("report_sha256")
    if not _is_sha256(digest) or digest != _artifact_sha256(
        report, "report_sha256"
    ):
        raise Trial28FinancialEligibilityError(f"{label} digest mismatch")
    if report.get("decision") not in {"go", "no_go"}:
        raise Trial28FinancialEligibilityError(f"{label} decision is invalid")


def _readiness_identity(
    value: Mapping[str, Any], *, digest_field: str
) -> dict[str, Any]:
    digest = value.get(digest_field)
    return {
        "schema": value.get("schema"),
        "sha256": digest if _is_sha256(digest) else canonical_sha256(value),
    }


def build_readiness_audit(
    dependency_report: Mapping[str, Any],
    eligibility_artifact: Mapping[str, Any],
    financial_reconciliation: Mapping[str, Any],
    dividend_source_report: Mapping[str, Any],
) -> dict[str, Any]:
    """Collapse all Trial-28-only source checks into one GO/NO-GO decision.

    Invalid or incomplete inputs are represented by one aggregate blocker.  The
    function never turns a failed check into an exception merely to avoid
    publishing a useful NO-GO audit; malformed non-mapping inputs remain caller
    errors because they cannot carry a replayable identity.
    """
    inputs = {
        "dependency_report": dependency_report,
        "eligibility_artifact": eligibility_artifact,
        "financial_reconciliation": financial_reconciliation,
        "dividend_source_report": dividend_source_report,
    }
    if any(not isinstance(value, Mapping) for value in inputs.values()):
        raise Trial28FinancialEligibilityError(
            "readiness inputs must be canonical artifact mappings"
        )

    failures: list[str] = []

    def check(code: str, operation: Any) -> None:
        try:
            operation()
        except (KeyError, TypeError, ValueError, Trial28FinancialEligibilityError):
            failures.append(code)

    check(
        "dependency_report_invalid",
        lambda: validate_dependency_report(dependency_report),
    )
    if dependency_report.get("decision") != "go":
        failures.append("dependency_report_no_go")
    check(
        "eligibility_artifact_invalid",
        lambda: validate_eligibility_artifact(eligibility_artifact),
    )
    check(
        "financial_reconciliation_invalid",
        lambda: _validate_decision_report(
            financial_reconciliation,
            schema=DB_RECONCILIATION_SCHEMA,
            label="financial reconciliation",
        ),
    )
    if financial_reconciliation.get("decision") != "go":
        failures.append("financial_reconciliation_no_go")
    check(
        "dividend_source_report_invalid",
        lambda: validate_dividend_source_report(dividend_source_report),
    )
    if dividend_source_report.get("decision") != "go":
        failures.append("dividend_source_report_no_go")

    if eligibility_artifact.get("dependency_report_sha256") != dependency_report.get(
        "report_sha256"
    ):
        failures.append("eligibility_dependency_identity_mismatch")
    if eligibility_artifact.get("full_t1_evidence") != dependency_report.get(
        "full_t1_evidence"
    ):
        failures.append("full_t1_evidence_identity_mismatch")

    dependencies = dependency_report.get("dependencies")
    sources = eligibility_artifact.get("sources")
    if not isinstance(dependencies, Mapping) or not isinstance(sources, Mapping):
        failures.append("eligibility_dependency_fingerprints_invalid")
    else:
        expected_sources = {
            name: dependencies.get(name)
            for name in REQUIRED_DEPENDENCIES
            if name != "descriptor"
        }
        if (
            eligibility_artifact.get("descriptor") != dependencies.get("descriptor")
            or dict(sources) != expected_sources
        ):
            failures.append("eligibility_dependency_fingerprints_mismatch")

    reconciliation_symbols = financial_reconciliation.get("symbols")
    eligibility_symbols = eligibility_artifact.get("symbols")
    if not isinstance(reconciliation_symbols, list) or not isinstance(
        eligibility_symbols, Mapping
    ):
        failures.append("financial_reconciliation_symbol_set_invalid")
    elif set(reconciliation_symbols) != set(eligibility_symbols):
        failures.append("financial_reconciliation_symbol_set_mismatch")

    retained = eligibility_artifact.get("retained_symbols")
    dividend_symbols = dividend_source_report.get("symbols")
    if not isinstance(retained, list) or not isinstance(dividend_symbols, Mapping):
        failures.append("dividend_symbol_set_invalid")
    elif set(retained) != set(dividend_symbols):
        failures.append("dividend_symbol_set_mismatch")

    failures = sorted(set(failures))
    decision = "go" if not failures else "no_go"
    blocker = None
    if failures:
        blocker = {
            "code": "trial28_financial_readiness_not_established",
            "checks": failures,
        }
    audit: dict[str, Any] = {
        "schema": READINESS_SCHEMA,
        "producer": dict(PRODUCER),
        "holdout_look": False,
        "outcome_blind": True,
        "target_population": TARGET_POPULATION,
        "full_t1_status": FULL_T1_STATUS,
        "trial_id": READINESS_TRIAL_ID,
        "trial_count": READINESS_TRIAL_COUNT,
        "counts_as_trial": False,
        "full_t1_evidence": dict(dependency_report.get("full_t1_evidence", {})),
        "artifacts": {
            "dependency_report": _readiness_identity(
                dependency_report, digest_field="report_sha256"
            ),
            "eligibility_artifact": _readiness_identity(
                eligibility_artifact, digest_field="artifact_sha256"
            ),
            "financial_reconciliation": _readiness_identity(
                financial_reconciliation, digest_field="report_sha256"
            ),
            "dividend_source_report": _readiness_identity(
                dividend_source_report, digest_field="report_sha256"
            ),
        },
        "eligibility_set_sha256": eligibility_artifact.get("set_sha256"),
        "decision": decision,
        "blocker": blocker,
    }
    audit["audit_sha256"] = _artifact_sha256(audit, "audit_sha256")
    validate_readiness_audit(audit)
    return audit


produce_readiness_audit = build_readiness_audit


def validate_readiness_audit(
    audit: Mapping[str, Any], *, require_go: bool = False
) -> None:
    if audit.get("schema") != READINESS_SCHEMA:
        raise Trial28FinancialEligibilityError("readiness audit schema mismatch")
    if (
        audit.get("producer") != PRODUCER
        or audit.get("holdout_look") is not False
        or audit.get("outcome_blind") is not True
    ):
        raise Trial28FinancialEligibilityError("readiness audit is not outcome-blind")
    if audit.get("target_population") != TARGET_POPULATION:
        raise Trial28FinancialEligibilityError("readiness audit estimand mismatch")
    if audit.get("full_t1_status") != FULL_T1_STATUS:
        raise Trial28FinancialEligibilityError("readiness audit changed full T1 status")
    if (
        audit.get("trial_id") != READINESS_TRIAL_ID
        or audit.get("trial_count") != READINESS_TRIAL_COUNT
        or audit.get("counts_as_trial") is not False
    ):
        raise Trial28FinancialEligibilityError("readiness audit trial identity mismatch")
    digest = audit.get("audit_sha256")
    if not _is_sha256(digest) or digest != _artifact_sha256(audit, "audit_sha256"):
        raise Trial28FinancialEligibilityError("readiness audit digest mismatch")
    artifacts = audit.get("artifacts")
    expected = {
        "dependency_report": DEPENDENCY_SCHEMA,
        "eligibility_artifact": ELIGIBILITY_SCHEMA,
        "financial_reconciliation": DB_RECONCILIATION_SCHEMA,
        "dividend_source_report": DIVIDEND_SOURCE_SCHEMA,
    }
    if not isinstance(artifacts, Mapping) or set(artifacts) != set(expected):
        raise Trial28FinancialEligibilityError("readiness artifact set is incomplete")
    for name, schema in expected.items():
        identity = artifacts[name]
        if (
            not isinstance(identity, Mapping)
            or identity.get("schema") != schema
            or not _is_sha256(identity.get("sha256"))
        ):
            raise Trial28FinancialEligibilityError(
                f"readiness artifact identity is invalid: {name}"
            )
    decision = audit.get("decision")
    blocker = audit.get("blocker")
    if decision == "go":
        if blocker is not None or not _is_sha256(audit.get("eligibility_set_sha256")):
            raise Trial28FinancialEligibilityError("GO readiness audit is inconsistent")
    elif decision == "no_go":
        if (
            not isinstance(blocker, Mapping)
            or blocker.get("code") != "trial28_financial_readiness_not_established"
            or not isinstance(blocker.get("checks"), list)
            or blocker.get("checks") != sorted(set(blocker.get("checks")))
            or not blocker.get("checks")
        ):
            raise Trial28FinancialEligibilityError(
                "NO-GO readiness audit must contain one canonical blocker"
            )
    else:
        raise Trial28FinancialEligibilityError("readiness decision is invalid")
    if require_go and decision != "go":
        raise Trial28FinancialEligibilityError("readiness audit is not GO")


def validate_readiness_replay(
    audit: Mapping[str, Any],
    dependency_report: Mapping[str, Any],
    eligibility_artifact: Mapping[str, Any],
    financial_reconciliation: Mapping[str, Any],
    dividend_source_report: Mapping[str, Any],
    *,
    require_go: bool = False,
) -> None:
    """Rebuild the audit so a stale GO cannot be paired with changed inputs."""
    validate_readiness_audit(audit, require_go=require_go)
    replay = build_readiness_audit(
        dependency_report,
        eligibility_artifact,
        financial_reconciliation,
        dividend_source_report,
    )
    if canonical_json_bytes(audit) != canonical_json_bytes(replay):
        raise Trial28FinancialEligibilityError(
            "readiness audit differs from current artifact identities"
        )


def build_no_go_blocker(
    readiness_audit: Mapping[str, Any],
    dividend_source_report: Mapping[str, Any],
) -> dict[str, Any]:
    """Build the single Trial-28 blocker without changing the trial ledger."""
    validate_readiness_audit(readiness_audit)
    validate_dividend_source_report(dividend_source_report)
    if readiness_audit.get("decision") != "no_go":
        raise Trial28FinancialEligibilityError("GO readiness cannot publish a blocker")
    if readiness_audit.get("blocker", {}).get("checks") != [
        "dividend_source_report_no_go"
    ]:
        raise Trial28FinancialEligibilityError(
            "NO-GO blocker is not solely attributable to dividend source identity"
        )
    if (
        readiness_audit.get("artifacts", {})
        .get("dividend_source_report", {})
        .get("sha256")
        != dividend_source_report.get("report_sha256")
    ):
        raise Trial28FinancialEligibilityError(
            "NO-GO blocker dividend report identity mismatch"
        )
    missing = dividend_source_report["states"]["missing_source_identity"]
    if not missing:
        raise Trial28FinancialEligibilityError(
            "NO-GO blocker requires an exact missing source identity set"
        )
    blocker: dict[str, Any] = {
        "schema": NO_GO_BLOCKER_SCHEMA,
        "producer": dict(PRODUCER),
        "holdout_look": False,
        "outcome_blind": True,
        "decision": "no_go",
        "trial_id": READINESS_TRIAL_ID,
        "trial_count_before": READINESS_TRIAL_COUNT,
        "trial_count_after": READINESS_TRIAL_COUNT,
        "counts_as_trial": False,
        "readiness_audit_sha256": readiness_audit["audit_sha256"],
        "dividend_source_report_sha256": dividend_source_report["report_sha256"],
        "reason": "dividend_missing_source_identity",
        "symbols": list(missing),
        "forbidden_actions": [
            "amend_preregistration",
            "create_trial28_handoff",
            "exclude_blocked_symbols",
            "fill_missing_as_zero",
            "change_window_or_remove_feature",
            "start_fit_score_or_outcome_access",
        ],
        "legal_next_actions": [
            "authoritative_source_side_negative_attestation",
            "replayable_dividend_event_rows",
            "verified_canonical_alias_mapping",
        ],
    }
    blocker["blocker_sha256"] = _artifact_sha256(blocker, "blocker_sha256")
    validate_no_go_blocker(blocker)
    return blocker


def validate_no_go_blocker(blocker: Mapping[str, Any]) -> None:
    if blocker.get("schema") != NO_GO_BLOCKER_SCHEMA:
        raise Trial28FinancialEligibilityError("NO-GO blocker schema mismatch")
    if (
        blocker.get("producer") != PRODUCER
        or blocker.get("holdout_look") is not False
        or blocker.get("outcome_blind") is not True
        or blocker.get("decision") != "no_go"
        or blocker.get("counts_as_trial") is not False
        or blocker.get("trial_count_before") != READINESS_TRIAL_COUNT
        or blocker.get("trial_count_after") != READINESS_TRIAL_COUNT
    ):
        raise Trial28FinancialEligibilityError("NO-GO blocker boundary changed")
    if blocker.get("reason") != "dividend_missing_source_identity":
        raise Trial28FinancialEligibilityError("NO-GO blocker reason changed")
    if blocker.get("forbidden_actions") != [
        "amend_preregistration",
        "create_trial28_handoff",
        "exclude_blocked_symbols",
        "fill_missing_as_zero",
        "change_window_or_remove_feature",
        "start_fit_score_or_outcome_access",
    ] or blocker.get("legal_next_actions") != [
        "authoritative_source_side_negative_attestation",
        "replayable_dividend_event_rows",
        "verified_canonical_alias_mapping",
    ]:
        raise Trial28FinancialEligibilityError("NO-GO blocker action contract changed")
    symbols = blocker.get("symbols")
    if not isinstance(symbols, list) or symbols != sorted(set(symbols)) or not symbols:
        raise Trial28FinancialEligibilityError("NO-GO blocker symbol set is invalid")
    for field in ("readiness_audit_sha256", "dividend_source_report_sha256"):
        if not _is_sha256(blocker.get(field)):
            raise Trial28FinancialEligibilityError(f"NO-GO blocker {field} is invalid")
    digest = blocker.get("blocker_sha256")
    if not _is_sha256(digest) or digest != _artifact_sha256(
        blocker, "blocker_sha256"
    ):
        raise Trial28FinancialEligibilityError("NO-GO blocker digest mismatch")


def write_readiness_audit(audit: Mapping[str, Any], path: str | Path) -> Path:
    """Write one immutable readiness audit in canonical UTF-8 JSON."""
    validate_readiness_audit(audit)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("xb") as handle:
            handle.write(canonical_json_bytes(audit) + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise Trial28FinancialEligibilityError(
            f"readiness audit already exists: {target}"
        ) from exc
    return target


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
    "DIVIDEND_SOURCE_SCHEMA",
    "DIVIDEND_STATES",
    "ELIGIBILITY_SCHEMA",
    "ENRICH_WINDOW",
    "FINANCIAL_RATIO_FIELDS",
    "FINANCIAL_TABLES",
    "FULL_T1_STATUS",
    "FinancialDbSnapshot",
    "FinancialProjectionReconciliation",
    "NOT_APPLICABLE_DEPENDENCIES",
    "NO_GO_BLOCKER_SCHEMA",
    "PRODUCER",
    "READINESS_SCHEMA",
    "READINESS_TRIAL_COUNT",
    "READINESS_TRIAL_ID",
    "REQUIRED_DEPENDENCIES",
    "SEGMENTS",
    "TARGET_POPULATION",
    "TEJ_GAP_MANIFEST_SCHEMA",
    "TEJ_IDENTITY_COLUMNS",
    "TEJ_RATIO_COLUMNS",
    "TEJ_RECONCILIATION_SCHEMA",
    "TEJ_STAGING_SCHEMA",
    "TEJ_STATEMENT_COLUMNS",
    "TIER_YEARS",
    "TejGapStaging",
    "Trial28FinancialEligibilityError",
    "annual_membership_intersection",
    "audit_db_feather_reconciliation",
    "audit_dividend_source_files",
    "build_annual_candidates",
    "build_dependency_report",
    "build_dividend_source_report",
    "build_eligibility_artifact",
    "build_readiness_audit",
    "build_no_go_blocker",
    "build_tej_gap_manifest",
    "canonical_json_bytes",
    "canonical_sha256",
    "classify_dividend_sources",
    "guard_consumer_sets",
    "produce_dependency_report",
    "produce_financial_source_eligible_symbols",
    "produce_readiness_audit",
    "read_financial_db_snapshot",
    "read_financial_feather_projection",
    "parse_tej_licensed_csv",
    "reconcile_tej_gap_materialization",
    "reconcile_db_feather_projection",
    "stage_tej_gap_bundle",
    "validate_consumer_sets",
    "validate_dependency_report",
    "validate_deterministic_replay",
    "validate_dividend_source_report",
    "validate_eligibility_artifact",
    "validate_readiness_audit",
    "validate_readiness_replay",
    "validate_no_go_blocker",
    "validate_tej_gap_manifest",
    "validate_tej_gap_staging",
    "write_eligibility_artifact",
    "write_readiness_audit",
    "write_tej_gap_manifest",
]
