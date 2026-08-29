"""Audit TDCC holding release cadence before enabling relaxed as-of tolerance.

This audit is the evidence layer for ``invest_ml.feature.enrich``'s holding
cadence policy.  It verifies the frozen T1 universe before the feature join is
allowed to rely on monthly-era or holiday-specific tolerance.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from invest_lab.market_data.tw_stock import DataGapError, load_holding

from invest_ml.feature.enrich import (
    HOLD_CADENCE_CUTOVER,
    HOLD_TOLERANCE_MONTHLY,
    HOLD_TOLERANCE_WEEKLY,
    HOLD_WHITELIST_GAPS,
)
from invest_ml.train.universe_input import FROZEN_UNIVERSE_FILE, resolve_universe

PANEL_START = "2014-06-01"
PANEL_END_EXCLUSIVE = "2022-01-01"
RUNS_ROOT = Path("runs/holding_cadence_audit")


class HoldingCadenceAuditError(RuntimeError):
    """Holding cadence audit refused an unsafe caller configuration."""


def _tz(value: str | pd.Timestamp) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def _window_bounds(window: tuple[str, str]) -> tuple[pd.Timestamp, pd.Timestamp]:
    lo = _tz(window[0])
    hi = _tz(window[1])
    if hi <= lo:
        raise ValueError(f"window start must precede end, got {window!r}")
    return lo, hi


def _date(value: pd.Timestamp | None) -> str | None:
    if value is None or pd.isna(value):
        return None
    return _tz(value).date().isoformat()


def _gap_days(prev_release: pd.Timestamp, next_release: pd.Timestamp) -> int:
    return int((_tz(next_release) - _tz(prev_release)) / pd.Timedelta("1D"))


def _timedelta_days(delta: pd.Timedelta) -> int:
    return int(delta / pd.Timedelta("1D"))


#: Frozen-universe holding members with zero rows in ``finmind.holding_shares_per``
#: across their entire tradable history — verified 2026-08-29 (ruling: notes/
#: reviews/2026-08-29-l2-holding-cadence-full-universe-ruling.md, Ruling 1/M2).
#: Only ``1311`` qualifies: its last trading day (2008-04-10) predates the
#: source's global floor (2010-01-29), the same "no reachable overlap" shape as
#: coverage_gate.BROKER_KNOWN_ABSENT. ``1523``/``1716``/``1757`` were
#: DELIBERATELY NOT added — each has a real overlap window with the source
#: floor (7mo / 11mo / ~6yr respectively) and no equivalent zero-overlap
#: evidence, so per the ruling they stay open gate failures pending further
#: source-side evidence. Do not add to this set without a matching ruling.
HOLDING_KNOWN_ABSENT: frozenset[str] = frozenset({"1311"})


def cadence_policy_digest() -> dict[str, Any]:
    """Return a JSON-ready digest of the holding cadence policy."""
    return {
        "cutover": HOLD_CADENCE_CUTOVER.date().isoformat(),
        "monthly_tolerance_days": _timedelta_days(HOLD_TOLERANCE_MONTHLY),
        "weekly_tolerance_days": _timedelta_days(HOLD_TOLERANCE_WEEKLY),
        "whitelist_gaps": [
            {
                "symbol": symbol,
                "prev_release": start.date().isoformat(),
                "next_release": end.date().isoformat(),
                "tolerance_days": _timedelta_days(tolerance),
            }
            for symbol, start, end, tolerance in HOLD_WHITELIST_GAPS
        ],
        "known_absent": sorted(HOLDING_KNOWN_ABSENT),
        "semantics": (
            "tolerance expresses source disclosure cadence, not a data quality "
            "threshold; raw release-row NaN remains a violation"
        ),
    }


def classify_gap(
    symbol: str, prev_release: pd.Timestamp, next_release: pd.Timestamp
) -> str:
    """Classify one adjacent holding release-date gap for ``symbol``."""
    prev = _tz(prev_release)
    nxt = _tz(next_release)
    days = _gap_days(prev, nxt)
    for wl_symbol, start, end, _ in HOLD_WHITELIST_GAPS:
        if wl_symbol is not None and wl_symbol != symbol:
            continue
        if prev == start and nxt == end:
            return "holiday_whitelisted" if wl_symbol is None else "outage_whitelisted"
    if days <= _timedelta_days(HOLD_TOLERANCE_WEEKLY):
        return "weekly_normal"
    if prev < HOLD_CADENCE_CUTOVER and days <= _timedelta_days(HOLD_TOLERANCE_MONTHLY):
        return "monthly_normal"
    return "unclassified"


def _clip_releases(
    hold: pd.DataFrame, window: tuple[str, str]
) -> pd.DataFrame:
    lo, hi = _window_bounds(window)
    out = hold.sort_index()
    idx = pd.DatetimeIndex(pd.to_datetime(out.index, utc=True))
    return out.loc[(idx >= lo) & (idx < hi)].copy()


def audit_symbol(
    symbol: str,
    window: tuple[str, str] = (PANEL_START, PANEL_END_EXCLUSIVE),
    *,
    data_root: str | Path | None = None,
) -> dict[str, Any]:
    """Audit one symbol's clipped holding release cadence."""
    try:
        hold = load_holding(symbol, data_root=data_root)
    except DataGapError as exc:
        return {
            "symbol": symbol,
            "ok": False,
            "status": "no_holding_feather",
            "release_rows": 0,
            "gaps": [],
            "classification_counts": {},
            "violations": [
                {
                    "kind": "missing_holding_feather",
                    "symbol": symbol,
                    "error": str(exc),
                }
            ],
        }

    clipped = _clip_releases(hold, window)
    release_dates = pd.DatetimeIndex(pd.to_datetime(clipped.index, utc=True))
    release_dates = release_dates.sort_values()

    violations: list[dict[str, Any]] = []
    if "big_holder_pct" not in clipped.columns:
        violations.append(
            {
                "kind": "raw_nan_release",
                "symbol": symbol,
                "column": "big_holder_pct",
                "release_date": None,
                "reason": "missing_column",
            }
        )
    else:
        nan_dates = pd.DatetimeIndex(
            pd.to_datetime(clipped.index[clipped["big_holder_pct"].isna()], utc=True)
        )
        for release_date in nan_dates:
            violations.append(
                {
                    "kind": "raw_nan_release",
                    "symbol": symbol,
                    "column": "big_holder_pct",
                    "release_date": _date(release_date),
                }
            )

    gaps: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    for prev_release, next_release in zip(release_dates[:-1], release_dates[1:]):
        days = _gap_days(prev_release, next_release)
        classification = classify_gap(symbol, prev_release, next_release)
        counts[classification] += 1
        gap = {
            "symbol": symbol,
            "prev_release": _date(prev_release),
            "next_release": _date(next_release),
            "gap_days": days,
            "classification": classification,
        }
        gaps.append(gap)
        if classification == "unclassified":
            violations.append({"kind": "unclassified_gap", **gap})

    return {
        "symbol": symbol,
        "ok": not violations,
        "status": "ok" if not violations else "violations",
        "release_rows": int(len(clipped)),
        "first_release": _date(release_dates.min()) if len(release_dates) else None,
        "last_release": _date(release_dates.max()) if len(release_dates) else None,
        "gaps": gaps,
        "classification_counts": dict(sorted(counts.items())),
        "violations": violations,
    }


def _universe_digest(selection, symbols: list[str] | tuple[str, ...]) -> dict[str, Any]:
    if selection is None:
        return {
            "name": None,
            "member_count": len(symbols),
            "path": None,
            "combined_sha256": None,
            "verified": None,
            "members_sha256": None,
        }
    return {
        "name": selection.name,
        "member_count": len(selection.members),
        "path": selection.path,
        "combined_sha256": selection.combined_sha256,
        "verified": selection.verified,
        "members_sha256": selection.members_sha256,
    }


def run_holding_cadence_audit(
    symbols: list[str] | tuple[str, ...],
    window: tuple[str, str] = (PANEL_START, PANEL_END_EXCLUSIVE),
    *,
    data_root: str | Path | None = None,
    universe_selection=None,
    known_absent: frozenset[str] | set[str] = HOLDING_KNOWN_ABSENT,
) -> dict[str, Any]:
    """Audit all symbols and return a JSON-ready report.

    ``known_absent`` members (default :data:`HOLDING_KNOWN_ABSENT`) are
    excluded from the audited set entirely — they contribute no rows and no
    violations, only an ``excluded_known_absent`` entry, mirroring
    ``coverage_gate.evaluate_broker_hard_gate``'s exclusion contract.
    """
    known_absent_str = frozenset(map(str, known_absent))
    all_symbols = [str(symbol) for symbol in symbols]
    excluded = sorted(known_absent_str & set(all_symbols))
    audited_symbols = [s for s in all_symbols if s not in known_absent_str]
    rows = [
        audit_symbol(symbol, window, data_root=data_root)
        for symbol in audited_symbols
    ]
    counts: Counter[str] = Counter()
    violations: list[dict[str, Any]] = []
    for row in rows:
        counts.update(row["classification_counts"])
        violations.extend(row["violations"])
    return {
        "schema": "invest_ml.holding_cadence_audit/v1",
        "ok": not violations,
        "window": [window[0], window[1]],
        "symbol_count": len(audited_symbols),
        "excluded_known_absent": excluded,
        "classification_counts": dict(sorted(counts.items())),
        "violations": violations,
        "cadence_policy_digest": cadence_policy_digest(),
        "universe_digest": _universe_digest(universe_selection, symbols),
        "symbols": rows,
    }


def _json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_ready(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(v) for v in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        value = float(value)
    if isinstance(value, float):
        return value if np.isfinite(value) else None
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    return value


def write_report(report: dict[str, Any], report_path: Path) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(_json_ready(report), indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )


def _assert_frozen_universe_env() -> None:
    if os.environ.get("UNIVERSE_DYNAMIC_N"):
        raise HoldingCadenceAuditError(
            "holding cadence audit refuses UNIVERSE_DYNAMIC_N; use the frozen universe"
        )
    universe_file = os.environ.get("UNIVERSE_FILE")
    if universe_file and Path(universe_file).resolve() != FROZEN_UNIVERSE_FILE.resolve():
        raise HoldingCadenceAuditError(
            "holding cadence audit refuses UNIVERSE_FILE overrides; use "
            f"{FROZEN_UNIVERSE_FILE}"
        )


def main() -> None:
    _assert_frozen_universe_env()
    selection = resolve_universe(
        context="holding_cadence_audit",
        universe_file=FROZEN_UNIVERSE_FILE,
    )
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report_path = RUNS_ROOT / run_id / "report.json"
    report = run_holding_cadence_audit(
        selection.members,
        (PANEL_START, PANEL_END_EXCLUSIVE),
        universe_selection=selection,
    )
    write_report(report, report_path)
    payload = {**report, "report_path": str(report_path)}
    print("=== RESULT_JSON_BEGIN ===")
    print(json.dumps(_json_ready(payload), indent=2, sort_keys=True, ensure_ascii=False))
    print("=== RESULT_JSON_END ===")
    if not report["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
