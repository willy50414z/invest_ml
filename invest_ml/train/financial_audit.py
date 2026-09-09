"""Outcome-blind PIT feasibility audit for the frozen financial MVP screen.

This module deliberately has no dependency on labels, exits, realised returns,
portfolio simulation, CAGR, or a model.  It answers only whether the three PIT
sources can be aligned causally on the two pre-declared liquidity tiers.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pandas as pd

from invest_lab.market_data.tw_stock import resolve_data_root

from invest_ml.feature.build import build_features, default_feature_spec
from invest_ml.feature.enrich import (
    FINANCIAL_LEVEL_SOURCES,
    enrich_panel,
    financial_level_feature_spec,
)
from invest_ml.feature.panel import build_panel
from invest_ml.feature.pit_universe import (
    DEFAULT_MIN_BARS,
    Tier,
    annual_turnover,
    build_tier_descriptor,
    eligible_symbols,
    union_members,
)
from invest_ml.train.coverage_gate import evaluate_pit_financial_density
from invest_ml.train.ledger import feature_spec_id

SCHEMA = "invest_ml.financial_feasibility/v1"
ENRICH_WINDOW = ("2013-08-19", "2024-01-01")
SEGMENTS = {
    "train": ("2015-01-01", "2021-01-01"),
    "select": ("2021-01-01", "2022-01-01"),
    "screen": ("2022-02-01", "2024-01-01"),
}
TIER_YEARS = tuple(range(2015, 2024))
TIER_SOURCES = ("price", "chip")
TIERS = {
    "large": Tier("large", 1, 150),
    "mid_small": Tier("mid_small", 151, 450),
}
TARGET_TIER = "mid_small"
AUDIT_ROOT = Path(__file__).resolve().parents[2] / "notes" / "mvp-runs"

SOURCE_REQUIRED_COLUMNS = {
    "financial_statements": ("date", "symbol", "announce_date"),
    "financial_ratios": (
        "date",
        "symbol",
        "announce_date",
        "roe",
        "net_margin",
        "revenue_growth",
        "debt_to_equity",
    ),
    "dividends": (
        "date",
        "symbol",
        "announce_date",
        "cash_dividend_earnings_per_share",
    ),
}
FINANCIAL_FEATURES = (
    "fund_roe",
    "fund_net_margin",
    "fund_revenue_growth",
    "fund_debt_to_equity",
    "div_cash_yield",
)


class FinancialAuditError(RuntimeError):
    """The audit could not establish a replayable answer."""


def _compact_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _json_sha256(value: Any) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _utc(values: Any) -> pd.Series:
    return pd.to_datetime(values, utc=True, errors="coerce")


def _source_path(root: Path, source: str, symbol: str) -> Path:
    return root / source / f"{symbol}.feather"


def _read_source(path: Path) -> pd.DataFrame | None:
    return pd.read_feather(path) if path.is_file() else None


def _normalise_source(
    source: str,
    symbol: str,
    frame: pd.DataFrame | None,
    *,
    path: Path,
) -> tuple[pd.DataFrame | None, dict[str, Any], list[dict[str, Any]]]:
    violations: list[dict[str, Any]] = []
    if frame is None:
        return None, {
            "source": source,
            "symbol": symbol,
            "present": False,
            "path": str(path),
            "sha256": None,
            "rows": 0,
        }, [{"source": source, "symbol": symbol, "reason": "missing_source_file"}]

    required = SOURCE_REQUIRED_COLUMNS[source]
    missing = [column for column in required if column not in frame.columns]
    if missing:
        violations.append(
            {
                "source": source,
                "symbol": symbol,
                "reason": "missing_required_columns",
                "columns": missing,
            }
        )
        return frame, {
            "source": source,
            "symbol": symbol,
            "present": True,
            "path": str(path),
            "sha256": _sha256(path),
            "rows": int(len(frame)),
            "columns": list(frame.columns),
        }, violations

    out = frame.copy()
    out["date"] = _utc(out["date"])
    out["announce_date"] = _utc(out["announce_date"])
    bad_symbol = out["symbol"].astype(str).ne(symbol)
    if bad_symbol.any():
        violations.append(
            {
                "source": source,
                "symbol": symbol,
                "reason": "symbol_identity_mismatch",
                "rows": int(bad_symbol.sum()),
            }
        )

    if source == "dividends":
        natural_key = ["symbol", "date", "announce_date"]
    else:
        natural_key = ["symbol", "date"]
    duplicate = out.duplicated(natural_key, keep=False)
    if duplicate.any():
        violations.append(
            {
                "source": source,
                "symbol": symbol,
                "reason": "duplicate_natural_key",
                "rows": int(duplicate.sum()),
                "natural_key": natural_key,
            }
        )

    null_announce = out["announce_date"].isna()
    if null_announce.any():
        violations.append(
            {
                "source": source,
                "symbol": symbol,
                "reason": "null_announce_date",
                "rows": int(null_announce.sum()),
            }
        )

    lo, hi = map(lambda value: pd.Timestamp(value, tz="UTC"), ENRICH_WINDOW)
    clipped = out[(out["announce_date"] >= lo) & (out["announce_date"] < hi)].copy()
    identity = {
        "source": source,
        "symbol": symbol,
        "present": True,
        "path": str(path),
        "sha256": _sha256(path),
        "rows": int(len(frame)),
        "window_rows": int(len(clipped)),
        "announce_first": (
            clipped["announce_date"].min().date().isoformat() if len(clipped) else None
        ),
        "announce_last": (
            clipped["announce_date"].max().date().isoformat() if len(clipped) else None
        ),
        "columns": list(frame.columns),
        "natural_key": natural_key,
        "announce_distribution": {
            str(key): int(value)
            for key, value in clipped["announce_date"]
            .dt.strftime("%Y-%m")
            .value_counts()
            .sort_index()
            .items()
        },
    }
    return clipped, identity, violations


def validate_symbol_sources(
    symbol: str,
    frames: Mapping[str, pd.DataFrame | None],
    *,
    paths: Mapping[str, Path],
) -> dict[str, Any]:
    """Validate source identity before the existing loader can merge clocks."""
    normalised: dict[str, pd.DataFrame | None] = {}
    identities: dict[str, Any] = {}
    violations: list[dict[str, Any]] = []
    for source in SOURCE_REQUIRED_COLUMNS:
        frame, identity, problems = _normalise_source(
            source, symbol, frames.get(source), path=paths[source]
        )
        normalised[source] = frame
        identities[source] = identity
        violations.extend(problems)

    statements = normalised.get("financial_statements")
    ratios = normalised.get("financial_ratios")
    if (
        statements is not None
        and ratios is not None
        and {"date", "announce_date"} <= set(statements.columns)
        and {"date", "announce_date"} <= set(ratios.columns)
    ):
        left = statements[["date", "announce_date"]].rename(
            columns={"announce_date": "statement_announce_date"}
        )
        right = ratios[["date", "announce_date"]].rename(
            columns={"announce_date": "ratio_announce_date"}
        )
        matched = left.merge(right, on="date", how="inner", validate="many_to_many")
        mismatch = (
            matched["statement_announce_date"].isna()
            | matched["ratio_announce_date"].isna()
            | matched["statement_announce_date"].ne(matched["ratio_announce_date"])
        )
        if mismatch.any():
            violations.append(
                {
                    "source": "financial_statements+financial_ratios",
                    "symbol": symbol,
                    "reason": "cross_source_announce_date_mismatch",
                    "rows": int(mismatch.sum()),
                    "examples": [
                        {
                            "period_end_date": row.date.date().isoformat(),
                            "statement_announce_date": (
                                row.statement_announce_date.date().isoformat()
                                if pd.notna(row.statement_announce_date)
                                else None
                            ),
                            "ratio_announce_date": (
                                row.ratio_announce_date.date().isoformat()
                                if pd.notna(row.ratio_announce_date)
                                else None
                            ),
                        }
                        for row in matched[mismatch].head(5).itertuples(index=False)
                    ],
                }
            )

    return {
        "symbol": symbol,
        "ok": not violations,
        "identities": identities,
        "violations": violations,
        "pit_event_counts": {
            source: int(len(frame)) if frame is not None else 0
            for source, frame in normalised.items()
        },
    }


def pit_available_on(
    announce_dates: pd.Series | pd.DatetimeIndex,
    trading_dates: pd.DatetimeIndex,
) -> pd.DatetimeIndex:
    """First symbol trading bar after the mapped announcement bar."""
    calendar = pd.DatetimeIndex(pd.to_datetime(trading_dates, utc=True)).sort_values()
    announced = pd.DatetimeIndex(pd.to_datetime(announce_dates, utc=True))
    out: list[pd.Timestamp | pd.NaT] = []
    for announce in announced:
        mapped = int(calendar.searchsorted(announce, side="left"))
        available = mapped + 1
        out.append(calendar[available] if available < len(calendar) else pd.NaT)
    return pd.DatetimeIndex(out)


def eligible_denominator(
    panel: pd.DataFrame,
    price_features: pd.DataFrame,
    descriptor: Mapping[str, Any],
) -> pd.Series:
    """Outcome-free candidate rows for availability-rate denominators."""
    if not panel.index.equals(price_features.index):
        price_features = price_features.reindex(panel.index)
    dates = pd.DatetimeIndex(panel.index.get_level_values("date"))
    symbols = panel.index.get_level_values("symbol").astype(str)
    membership = {int(year): set(map(str, names)) for year, names in descriptor["membership"].items()}
    in_tier = np.array(
        [symbol in membership.get(date.year, set()) for date, symbol in zip(dates, symbols)]
    )
    price_complete = np.isfinite(price_features.to_numpy(dtype=float)).all(axis=1)
    next_open = pd.to_numeric(panel["open"], errors="coerce").groupby(
        level="symbol", sort=False
    ).shift(-1)
    next_tradeable = np.isfinite(next_open.to_numpy(dtype=float)) & (
        next_open.to_numpy(dtype=float) > 0
    )
    current_open = pd.to_numeric(panel["open"], errors="coerce").to_numpy(dtype=float)
    current_tradeable = np.isfinite(current_open) & (current_open > 0)
    return pd.Series(
        in_tier & price_complete & current_tradeable & next_tradeable,
        index=panel.index,
        name="eligible",
    )


def _segment_mask(index: pd.MultiIndex, window: tuple[str, str]) -> np.ndarray:
    dates = pd.DatetimeIndex(index.get_level_values("date"))
    lo = pd.Timestamp(window[0], tz="UTC")
    hi = pd.Timestamp(window[1], tz="UTC")
    return (dates >= lo) & (dates < hi)


def _tier_availability(
    panel: pd.DataFrame,
    candidate_features: pd.DataFrame,
    price_features: pd.DataFrame,
    descriptor: Mapping[str, Any],
) -> dict[str, Any]:
    eligible = eligible_denominator(panel, price_features, descriptor)
    segments: dict[str, Any] = {}
    for name, window in SEGMENTS.items():
        mask = eligible.to_numpy() & _segment_mask(panel.index, window)
        denominator = int(mask.sum())
        feature_stats: dict[str, Any] = {}
        for feature in FINANCIAL_FEATURES:
            values = pd.to_numeric(candidate_features[feature], errors="coerce").to_numpy()
            finite = int(np.isfinite(values[mask]).sum()) if denominator else 0
            feature_stats[feature] = {
                "finite": finite,
                "missing": denominator - finite,
                "finite_rate": finite / denominator if denominator else None,
            }
        segments[name] = {
            "window": list(window),
            "eligible_rows": denominator,
            "features": feature_stats,
        }
    return segments


def build_descriptors(*, data_root: str | Path | None = None) -> dict[str, Any]:
    symbols = eligible_symbols(sources=TIER_SOURCES, data_root=data_root)
    turnover = annual_turnover(symbols, data_root=data_root)
    return {
        name: build_tier_descriptor(
            tier,
            TIER_YEARS,
            turnover,
            min_bars=DEFAULT_MIN_BARS,
            sources=TIER_SOURCES,
        )
        for name, tier in TIERS.items()
    }


def run_audit(*, data_root: str | Path | None = None) -> dict[str, Any]:
    """Run the outcome-blind audit in memory; this function never writes."""
    descriptors = build_descriptors(data_root=data_root)
    members = sorted(
        set().union(*(set(union_members(descriptor)) for descriptor in descriptors.values()))
    )
    root = Path(resolve_data_root(data_root))
    symbol_reports: dict[str, Any] = {}
    for symbol in members:
        paths = {
            source: _source_path(root, source, symbol)
            for source in SOURCE_REQUIRED_COLUMNS
        }
        frames = {source: _read_source(path) for source, path in paths.items()}
        symbol_reports[symbol] = validate_symbol_sources(symbol, frames, paths=paths)

    panel = build_panel(
        members,
        start=ENRICH_WINDOW[0],
        end=ENRICH_WINDOW[1],
        require_chip=False,
        data_root=data_root,
    )
    if panel.empty:
        raise FinancialAuditError("price panel is empty")
    dates = pd.DatetimeIndex(panel.index.get_level_values("date"))
    panel = panel[dates < pd.Timestamp(ENRICH_WINDOW[1], tz="UTC")]
    for symbol in members:
        trading_dates = pd.DatetimeIndex(
            panel.xs(symbol, level="symbol").index
        ).sort_values()
        for source in SOURCE_REQUIRED_COLUMNS:
            identity = symbol_reports[symbol]["identities"][source]
            path = Path(identity["path"])
            frame = _read_source(path)
            if frame is None or "announce_date" not in frame:
                identity["pit_available_first"] = None
                identity["pit_available_last"] = None
                identity["pit_available_null"] = 0
                continue
            announce = _utc(frame["announce_date"])
            lo = pd.Timestamp(ENRICH_WINDOW[0], tz="UTC")
            hi = pd.Timestamp(ENRICH_WINDOW[1], tz="UTC")
            announce = announce[(announce >= lo) & (announce < hi)]
            available = pit_available_on(announce, trading_dates)
            finite = available[available.notna()]
            identity["pit_available_first"] = (
                finite.min().date().isoformat() if len(finite) else None
            )
            identity["pit_available_last"] = (
                finite.max().date().isoformat() if len(finite) else None
            )
            identity["pit_available_null"] = int(available.isna().sum())
    enriched = enrich_panel(
        panel,
        window=ENRICH_WINDOW,
        data_root=data_root,
        **FINANCIAL_LEVEL_SOURCES,
    )
    price_features = build_features(enriched, default_feature_spec())
    candidate_features = build_features(enriched, financial_level_feature_spec())

    tier_reports: dict[str, Any] = {}
    for tier_name, descriptor in descriptors.items():
        tier_members = set(union_members(descriptor))
        source_violations = [
            violation
            for symbol in sorted(tier_members)
            for violation in symbol_reports[symbol]["violations"]
        ]
        density_rows: list[dict[str, Any]] = []
        for symbol in sorted(tier_members):
            symbol_price = panel.xs(symbol, level="symbol", drop_level=False)
            first = symbol_price.index.get_level_values("date").min()
            density_rows.append(
                {"symbol": symbol, "source": "price", "first": first}
            )
            for source in ("financial_statements", "financial_ratios"):
                density_rows.append(
                    {
                        "symbol": symbol,
                        "source": source,
                        "pit_event_count": symbol_reports[symbol]["pit_event_counts"][source],
                    }
                )
        density = evaluate_pit_financial_density(density_rows, window=ENRICH_WINDOW)
        availability = _tier_availability(
            panel, candidate_features, price_features, descriptor
        )
        availability_ok = all(
            segment["eligible_rows"] > 0
            and all(stats["finite"] > 0 for stats in segment["features"].values())
            for segment in availability.values()
        )
        tier_ok = not source_violations and density["ok"] and availability_ok
        tier_reports[tier_name] = {
            "role": "candidate" if tier_name == TARGET_TIER else "availability_only",
            "descriptor": descriptor,
            "descriptor_sha256": _json_sha256(descriptor),
            "members": len(tier_members),
            "availability": availability,
            "source_violations": source_violations,
            "density": density,
            "ok": tier_ok,
        }

    target_ok = bool(tier_reports[TARGET_TIER]["ok"])
    source_fingerprint = _json_sha256(
        {
            symbol: {
                source: report["sha256"]
                for source, report in symbol_reports[symbol]["identities"].items()
            }
            for symbol in sorted(symbol_reports)
        }
    )
    return {
        "schema": SCHEMA,
        "created_at": _compact_utc(),
        "counts_as_trial": False,
        "outcome_blind": True,
        "target_tier": TARGET_TIER,
        "enrich_window": list(ENRICH_WINDOW),
        "segments": {name: list(window) for name, window in SEGMENTS.items()},
        "feature_spec_id": feature_spec_id(financial_level_feature_spec()),
        "source_required_columns": {
            source: list(columns) for source, columns in SOURCE_REQUIRED_COLUMNS.items()
        },
        "source_reports": symbol_reports,
        "source_sha256": source_fingerprint,
        "data_sha256": _json_sha256(
            {
                "source_sha256": source_fingerprint,
                "descriptors": {
                    name: report["descriptor_sha256"]
                    for name, report in tier_reports.items()
                },
                "enrich_window": ENRICH_WINDOW,
            }
        ),
        "tiers": tier_reports,
        "decision": "go" if target_ok else "data_feasibility_fail",
    }


def write_audit_artifact(record: Mapping[str, Any], *, root: Path = AUDIT_ROOT) -> Path:
    """Publish one immutable audit artifact; never overwrite an earlier audit."""
    root.mkdir(parents=True, exist_ok=True)
    created = str(record["created_at"])
    path = root / f"{created}-financial-feasibility.json"
    payload = json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True)
    try:
        with path.open("x", encoding="utf-8", newline="") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise FinancialAuditError(f"audit artifact already exists: {path}") from exc
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", default=None)
    parser.add_argument("--output-root", default=None)
    args = parser.parse_args(argv)
    record = run_audit(data_root=args.data_root)
    path = write_audit_artifact(
        record,
        root=Path(args.output_root) if args.output_root else AUDIT_ROOT,
    )
    print(json.dumps({"decision": record["decision"], "path": str(path)}, ensure_ascii=False))
    return 0 if record["decision"] == "go" else 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = [
    "AUDIT_ROOT",
    "ENRICH_WINDOW",
    "FINANCIAL_FEATURES",
    "FinancialAuditError",
    "SCHEMA",
    "SEGMENTS",
    "SOURCE_REQUIRED_COLUMNS",
    "TARGET_TIER",
    "build_descriptors",
    "eligible_denominator",
    "main",
    "pit_available_on",
    "run_audit",
    "validate_symbol_sources",
    "write_audit_artifact",
]
