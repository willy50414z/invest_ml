"""Executable T1 coverage gate rules.

The tables in this module are the formal T1 readiness thresholds.  They are
kept as data so the smoke driver, the future all-universe T1 driver, and tests
all consume the same rules instead of re-interpreting prose.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

Window = tuple[str, str]

DAILY_CONTINUOUS_SOURCES = ("price", "chip", "holding", "lending", "broker")
EVENT_SOURCES = ("short_suspension",)
PIT_SOURCES = ("revenue", "financial_statements", "financial_ratios", "dividends")

DAILY_IN_SPAN_MISSING_LIMITS = {
    source: {
        "max_missing_bars_in_span": 0,
        "reason": "daily continuous sources must have zero in-span missing bars",
    }
    for source in DAILY_CONTINUOUS_SOURCES
}

PIT_MIN_LISTING_AGE_DAYS = {
    "financial_statements": 500,
    "financial_ratios": 500,
}

EVENT_STATUS_NO_SOURCE_FILE = "no_source_file_assumed_zero_events"
EVENT_STATUS_PRESENT = "present"
EVENT_STATUS_WINDOW_BOUNDS_VIOLATION = "window_bounds_violation"

PIT_STATUS_OK = "ok"
PIT_STATUS_LISTING_AGE_BELOW_FLOOR = "listing_age_below_floor"
PIT_STATUS_LISTING_AGE_UNKNOWN = "listing_age_unknown"
PIT_STATUS_ZERO_EVENTS_AFTER_LISTING_AGE_FLOOR = (
    "zero_events_after_listing_age_floor"
)

UNKNOWN_DAILY_COVERAGE_STATUS = (
    "unknown_no_representative_column_or_observed_flag"
)
BROKER_KNOWN_ABSENT_STATUS = "broker_known_absent_excluded"
LENDING_ZERO_ACTIVITY_STATUS = "lending_zero_activity_full_period"

#: Frozen-universe (``universe/tw_long_tb_v1.json``) members with zero rows in
#: ``finmind.trading_daily_report`` across their *entire* tradable history —
#: verified 2026-08-29 (docs/07 G0) as a genuine source-side absence, not a
#: materialize gap: 25 delisted before FinMind's branch-level (分點) coverage
#: starts (2021-06-30, no overlap with their trading history at all); the
#: 26th (``1592``) traded within the window but had ``avg(value)==0`` across
#: its final 147 sessions before delisting (already separately documented as
#: trailing zero-volume/halted bars in the 缺-停牌 backlog item). Re-running
#: materialize cannot produce data FinMind never recorded.
#:
#: User ruling 2026-08-29: exclude these from the coverage denominator rather
#: than block G0 on an unreachable 300/300. A symbol only belongs in this set
#: once someone has checked its price history against the branch-data start
#: and confirmed there is no reachable data — this is a recorded exemption,
#: not a general-purpose escape hatch (compare the L-2 holding-cadence
#: decision not to freely expand whitelists).
BROKER_KNOWN_ABSENT: frozenset[str] = frozenset({
    "1107", "1262", "1311", "1333", "1469", "1523", "1566", "1573", "1577",
    "1592", "1606", "1613", "1704", "1715", "1716", "1729", "1757", "1787",
    "1794", "1807", "1814", "1816", "1818", "1819", "1902", "2056",
})


def _window_bounds(window: Window) -> tuple[pd.Timestamp, pd.Timestamp]:
    lo = pd.Timestamp(window[0], tz="UTC")
    hi = pd.Timestamp(window[1], tz="UTC")
    if hi <= lo:
        raise ValueError(f"window start must precede end, got {window!r}")
    return lo, hi


def _parse_date(value: Any) -> pd.Timestamp | None:
    if value is None:
        return None
    ts = pd.Timestamp(value)
    if pd.isna(ts):
        return None
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def source_kind(source: str) -> str:
    """Return the T1 coverage class for ``source``."""
    if source in DAILY_CONTINUOUS_SOURCES:
        return "daily"
    if source in EVENT_SOURCES:
        return "event"
    if source in PIT_SOURCES:
        return "pit"
    return "file"


def evaluate_coverage_row(
    row: dict[str, Any],
    *,
    known_absent: frozenset[str] | set[str] = BROKER_KNOWN_ABSENT,
    lending_zero_activity: frozenset[str] | set[str] = frozenset(),
) -> dict[str, Any]:
    """Evaluate one daily-continuous coverage row.

    Broker members listed in ``known_absent`` are excluded with the same
    recorded-exemption semantics as :func:`evaluate_broker_hard_gate`; they are
    not silently passed.
    """
    source = str(row["source"])
    symbol = str(row["symbol"])
    if source not in DAILY_CONTINUOUS_SOURCES:
        return {
            "symbol": symbol,
            "source": source,
            "gate": False,
            "ok": None,
            "coverage_status": "not_daily_continuous",
        }

    if source == "broker" and symbol in frozenset(map(str, known_absent)):
        return {
            "symbol": symbol,
            "source": source,
            "gate": False,
            "ok": None,
            "reason": BROKER_KNOWN_ABSENT_STATUS,
            "coverage_status": BROKER_KNOWN_ABSENT_STATUS,
            "excluded_known_absent": True,
            "missing_bars_in_span": row.get("missing_bars_in_span"),
        }

    if (
        source == "lending"
        and symbol in frozenset(map(str, lending_zero_activity))
        and row.get("source_file_absent") is True
        and row.get("present") is False
        and int(row.get("rows") or 0) == 0
        and row.get("first") is None
        and row.get("last") is None
        and row.get("coverage_status") == UNKNOWN_DAILY_COVERAGE_STATUS
    ):
        return {
            "symbol": symbol,
            "source": source,
            "gate": True,
            "ok": True,
            "reason": LENDING_ZERO_ACTIVITY_STATUS,
            "coverage_status": LENDING_ZERO_ACTIVITY_STATUS,
            "lending_zero_activity": True,
            "missing_bars_in_span": 0,
            "zero_activity_bars_in_span": None,
        }

    missing = row.get("missing_bars_in_span")
    if (
        row.get("coverage_status") == UNKNOWN_DAILY_COVERAGE_STATUS
        or missing is None
    ):
        return {
            "symbol": symbol,
            "source": source,
            "gate": True,
            "ok": False,
            "reason": "unknown_in_span_coverage",
            "coverage_status": UNKNOWN_DAILY_COVERAGE_STATUS,
        }

    missing_int = int(missing)
    limit = int(DAILY_IN_SPAN_MISSING_LIMITS[source]["max_missing_bars_in_span"])
    if missing_int > limit:
        return {
            "symbol": symbol,
            "source": source,
            "gate": True,
            "ok": False,
            "reason": "in_span_missing_bars",
            "coverage_status": "in_span_missing",
            "missing_bars_in_span": missing_int,
            "max_missing_bars_in_span": limit,
        }

    return {
        "symbol": symbol,
        "source": source,
        "gate": True,
        "ok": True,
        "reason": "in_span_complete",
        "coverage_status": "in_span_complete",
        "missing_bars_in_span": missing_int,
        "max_missing_bars_in_span": limit,
    }


def evaluate_event_row(row: dict[str, Any], *, window: Window) -> dict[str, Any]:
    """Classify an event-source row.

    Event source sparsity is informational.  Missing files are distinct from
    present-but-empty files, but neither participates in the coverage gate.
    """
    symbol = str(row["symbol"])
    source = str(row["source"])
    if not bool(row.get("present")):
        return {
            "symbol": symbol,
            "source": source,
            "gate": False,
            "ok": None,
            "event_status": EVENT_STATUS_NO_SOURCE_FILE,
        }

    lo, hi = _window_bounds(window)
    first = _parse_date(row.get("first"))
    last = _parse_date(row.get("last"))
    if first is not None and (first < lo or first >= hi):
        status = EVENT_STATUS_WINDOW_BOUNDS_VIOLATION
    elif last is not None and (last < lo or last >= hi):
        status = EVENT_STATUS_WINDOW_BOUNDS_VIOLATION
    else:
        status = EVENT_STATUS_PRESENT
    return {
        "symbol": symbol,
        "source": source,
        "gate": False,
        "ok": None,
        "event_status": status,
    }


def evaluate_pit_financial_density(
    rows: list[dict[str, Any]], *, window: Window
) -> dict[str, Any]:
    """Evaluate the minimum financial PIT event-density gate."""
    _, hi = _window_bounds(window)
    price_first_by_symbol: dict[str, pd.Timestamp | None] = {}
    for row in rows:
        if row.get("source") == "price":
            price_first_by_symbol[str(row["symbol"])] = _parse_date(row.get("first"))

    row_results = []
    violations = []
    for row in rows:
        source = str(row.get("source"))
        if source not in PIT_MIN_LISTING_AGE_DAYS:
            continue
        symbol = str(row["symbol"])
        price_first = price_first_by_symbol.get(symbol)
        if price_first is None:
            result = {
                "symbol": symbol,
                "source": source,
                "gate": True,
                "ok": False,
                "pit_status": PIT_STATUS_LISTING_AGE_UNKNOWN,
                "listing_age_days": None,
            }
            violations.append(
                {
                    **result,
                    "reason": "pit_listing_age_unknown",
                    "pit_event_count": int(row.get("pit_event_count") or 0),
                }
            )
            row_results.append(result)
            continue

        listing_age_days = int((hi - price_first).days)
        floor = int(PIT_MIN_LISTING_AGE_DAYS[source])
        event_count = int(row.get("pit_event_count") or 0)
        result = {
            "symbol": symbol,
            "source": source,
            "gate": True,
            "ok": True,
            "pit_status": PIT_STATUS_OK,
            "listing_age_days": listing_age_days,
            "min_listing_age_days": floor,
        }
        if listing_age_days < floor:
            result["pit_status"] = PIT_STATUS_LISTING_AGE_BELOW_FLOOR
        elif event_count <= 0:
            result["pit_status"] = PIT_STATUS_ZERO_EVENTS_AFTER_LISTING_AGE_FLOOR
            result["ok"] = False
            violation = {
                **result,
                "reason": "pit_zero_events_after_listing_age_floor",
                "pit_event_count": event_count,
            }
            violations.append(violation)
        row_results.append(result)

    return {"ok": not violations, "violations": violations, "row_results": row_results}


def evaluate_coverage_table(
    rows: list[dict[str, Any]],
    *,
    window: Window,
    known_absent: frozenset[str] | set[str] = BROKER_KNOWN_ABSENT,
    lending_zero_activity: frozenset[str] | set[str] = frozenset(),
) -> dict[str, Any]:
    """Evaluate all gate-bearing coverage rows and return machine-readable detail.

    ``excluded_known_absent`` records broker rows excluded by the same
    ``BROKER_KNOWN_ABSENT`` table used by the hard gate.
    """
    row_results = []
    violations = []
    excluded_known_absent = []
    lending_zero_activity_passed = []
    event_status_by_symbol: dict[str, dict[str, str]] = {}

    for row in rows:
        source = str(row.get("source"))
        if source in DAILY_CONTINUOUS_SOURCES:
            result = evaluate_coverage_row(
                row,
                known_absent=known_absent,
                lending_zero_activity=lending_zero_activity,
            )
            row_results.append(result)
            if result.get("excluded_known_absent") is True:
                excluded_known_absent.append(str(result["symbol"]))
            if result.get("lending_zero_activity") is True:
                lending_zero_activity_passed.append(str(result["symbol"]))
            if result["ok"] is False:
                violations.append(result)
        elif source in EVENT_SOURCES:
            result = evaluate_event_row(row, window=window)
            row_results.append(result)
            event_status_by_symbol.setdefault(str(row["symbol"]), {})[source] = str(
                result["event_status"]
            )

    pit_density = evaluate_pit_financial_density(rows, window=window)
    row_results.extend(pit_density["row_results"])
    violations.extend(pit_density["violations"])
    return {
        "ok": not violations,
        "violations": violations,
        "row_results": row_results,
        "excluded_known_absent": sorted(set(excluded_known_absent)),
        "lending_zero_activity_passed": sorted(set(lending_zero_activity_passed)),
        "event_status_by_symbol": event_status_by_symbol,
    }


def evaluate_broker_hard_gate(
    universe_members: list[str] | tuple[str, ...],
    available_members: list[str] | tuple[str, ...],
    *,
    known_absent: frozenset[str] | set[str] = BROKER_KNOWN_ABSENT,
) -> dict[str, Any]:
    """Require broker coverage for every frozen-universe member that can have it.

    ``known_absent`` members (default :data:`BROKER_KNOWN_ABSENT`) are removed
    from both the denominator and the missing-symbol report before the gate is
    evaluated — they are excluded, not silently passed: :data:`BROKER_KNOWN_ABSENT`
    documents the evidence for each one.
    """
    known_absent_str = frozenset(map(str, known_absent))
    available = set(map(str, available_members))
    required_members = [
        str(symbol) for symbol in universe_members if str(symbol) not in known_absent_str
    ]
    missing = [symbol for symbol in required_members if symbol not in available]
    excluded = sorted(known_absent_str & {str(symbol) for symbol in universe_members})
    return {
        "ok": not missing,
        "required": len(required_members),
        "available": len(required_members) - len(missing),
        "missing_symbols": missing,
        "excluded_known_absent": excluded,
        "message": (
            "broker coverage is complete"
            if not missing
            else f"broker coverage missing {len(missing)} symbols: {', '.join(missing)}"
        ),
    }


__all__ = [
    "BROKER_KNOWN_ABSENT",
    "BROKER_KNOWN_ABSENT_STATUS",
    "LENDING_ZERO_ACTIVITY_STATUS",
    "DAILY_CONTINUOUS_SOURCES",
    "DAILY_IN_SPAN_MISSING_LIMITS",
    "EVENT_SOURCES",
    "EVENT_STATUS_NO_SOURCE_FILE",
    "EVENT_STATUS_PRESENT",
    "EVENT_STATUS_WINDOW_BOUNDS_VIOLATION",
    "PIT_MIN_LISTING_AGE_DAYS",
    "PIT_SOURCES",
    "PIT_STATUS_LISTING_AGE_BELOW_FLOOR",
    "PIT_STATUS_LISTING_AGE_UNKNOWN",
    "PIT_STATUS_OK",
    "PIT_STATUS_ZERO_EVENTS_AFTER_LISTING_AGE_FLOOR",
    "UNKNOWN_DAILY_COVERAGE_STATUS",
    "evaluate_broker_hard_gate",
    "evaluate_coverage_row",
    "evaluate_coverage_table",
    "evaluate_event_row",
    "evaluate_pit_financial_density",
    "source_kind",
]
