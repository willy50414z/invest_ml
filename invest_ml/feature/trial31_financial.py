"""Trial-31-only PIT financial dynamics without changing sealed producers."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from invest_lab.indicators import align_pit
from invest_lab.market_data.tw_stock import DataGapError, load_financials

from .build import Feature, FeatureSpec
from .enrich import enrich_panel, financial_level_feature_spec


FINANCIAL_LEVEL_COLUMNS = (
    "roe",
    "net_margin",
    "revenue_growth",
    "debt_to_equity",
)
FINANCIAL_DYNAMICS_LEVEL_COLUMNS = (
    "roa",
    "gross_margin",
    "operating_margin",
    "op_income_growth",
    "net_income_growth",
    "cash_flow_ratio",
    "debt_ratio",
    "interest_coverage",
)
FINANCIAL_DYNAMICS_DELTA_INPUTS = (
    "roe",
    "gross_margin",
    "operating_margin",
    "debt_ratio",
)
FINANCIAL_DYNAMICS_DELTA_COLUMNS = tuple(
    f"{column}_qoq_delta" for column in FINANCIAL_DYNAMICS_DELTA_INPUTS
)
FINANCIAL_DYNAMICS_RAW_COLUMNS = tuple(
    dict.fromkeys(
        FINANCIAL_LEVEL_COLUMNS
        + FINANCIAL_DYNAMICS_LEVEL_COLUMNS
        + FINANCIAL_DYNAMICS_DELTA_COLUMNS
    )
)


def prepare_financial_events(frame: pd.DataFrame) -> pd.DataFrame:
    """Add causal adjacent-quarter deltas before PIT alignment."""
    if not isinstance(frame, pd.DataFrame):
        raise TypeError("financial events must be a DataFrame")
    out = frame.copy()
    period = pd.DatetimeIndex(pd.to_datetime(out.index, utc=True, errors="coerce"))
    if period.isna().any():
        raise ValueError("financial events contain invalid period-end dates")
    if period.has_duplicates:
        raise ValueError("financial events contain duplicate period-end dates")
    out.index = period
    out = out.sort_index()

    pit_column = "pit_date" if "pit_date" in out.columns else "announce_date"
    if pit_column not in out.columns:
        raise ValueError("financial events require pit_date or announce_date")
    pit = pd.to_datetime(out[pit_column], utc=True, errors="coerce")
    period_series = out.index.to_series(index=out.index)
    gaps = (period_series - period_series.shift(1)).dt.days
    previous_pit = pit.shift(1)
    adjacent = (
        gaps.between(60, 120, inclusive="both")
        & pit.notna()
        & previous_pit.notna()
        & (previous_pit <= pit)
    )

    numeric_columns = tuple(
        dict.fromkeys(
            FINANCIAL_LEVEL_COLUMNS
            + FINANCIAL_DYNAMICS_LEVEL_COLUMNS
            + FINANCIAL_DYNAMICS_DELTA_INPUTS
        )
    )
    for column in numeric_columns:
        if column not in out.columns:
            out[column] = np.nan
        out[column] = pd.to_numeric(out[column], errors="coerce").replace(
            [np.inf, -np.inf], np.nan
        )
    for source, output in zip(
        FINANCIAL_DYNAMICS_DELTA_INPUTS,
        FINANCIAL_DYNAMICS_DELTA_COLUMNS,
        strict=True,
    ):
        out[output] = (out[source] - out[source].shift(1)).where(adjacent)
    return out


def _load_aligned_financials(
    idx: pd.DatetimeIndex,
    symbol: str,
    *,
    window: tuple[str, str],
    data_root: str | Path | None,
) -> pd.DataFrame:
    try:
        events = load_financials(symbol, data_root=data_root)
    except DataGapError:
        events = None
    if events is None or events.empty:
        return pd.DataFrame(
            np.nan, index=idx, columns=list(FINANCIAL_DYNAMICS_RAW_COLUMNS)
        )
    pit_column = "pit_date" if "pit_date" in events.columns else "announce_date"
    if pit_column not in events.columns:
        raise ValueError(f"financial source lacks PIT clock for {symbol}")
    pit = pd.to_datetime(events[pit_column], utc=True, errors="coerce")
    lo, hi = (pd.Timestamp(value, tz="UTC") for value in window)
    events = events.loc[(pit >= lo) & (pit < hi)].copy()
    if events.empty:
        return pd.DataFrame(
            np.nan, index=idx, columns=list(FINANCIAL_DYNAMICS_RAW_COLUMNS)
        )
    prepared = prepare_financial_events(events)
    return align_pit(idx, prepared, list(FINANCIAL_DYNAMICS_RAW_COLUMNS))


def enrich_financial_dynamics_panel(
    panel: pd.DataFrame,
    *,
    window: tuple[str, str],
    data_root: str | Path | None = None,
) -> pd.DataFrame:
    """Join Trial 31 financials and legacy dividends on an isolated path."""
    base = enrich_panel(
        panel,
        financials=False,
        dividends=True,
        lending=False,
        holding=False,
        broker=False,
        window=window,
        data_root=data_root,
    )
    if base.empty:
        return base
    parts: list[pd.DataFrame] = []
    for symbol, group in panel.groupby(level="symbol", sort=False):
        idx = pd.DatetimeIndex(group.index.get_level_values("date"))
        aligned = _load_aligned_financials(
            idx, str(symbol), window=window, data_root=data_root
        )
        aligned = pd.concat({str(symbol): aligned}, names=["symbol"]).swaplevel(0, 1)
        parts.append(aligned)
    financial_panel = pd.concat(parts).sort_index()
    financial_panel.index.names = ["date", "symbol"]
    return base.join(financial_panel)


def _finite_column(frame: pd.DataFrame, source: str, output: str) -> pd.Series:
    return (
        pd.to_numeric(frame[source], errors="coerce")
        .replace([np.inf, -np.inf], np.nan)
        .rename(output)
    )


def _dynamics_features() -> tuple[Feature, ...]:
    definitions = (
        ("fund_roa", "roa"),
        ("fund_gross_margin", "gross_margin"),
        ("fund_operating_margin", "operating_margin"),
        ("fund_op_income_growth", "op_income_growth"),
        ("fund_net_income_growth", "net_income_growth"),
        ("fund_cash_flow_ratio", "cash_flow_ratio"),
        ("fund_debt_ratio", "debt_ratio"),
        ("fund_interest_coverage", "interest_coverage"),
        ("fund_roe_qoq_delta", "roe_qoq_delta"),
        ("fund_gross_margin_qoq_delta", "gross_margin_qoq_delta"),
        ("fund_operating_margin_qoq_delta", "operating_margin_qoq_delta"),
        ("fund_debt_ratio_qoq_delta", "debt_ratio_qoq_delta"),
    )
    return tuple(
        Feature(
            name,
            lambda frame, source=source, name=name: _finite_column(
                frame, source, name
            ),
            (source,),
        )
        for name, source in definitions
    )


def financial_dynamics_feature_spec() -> FeatureSpec:
    """Trial 29's frozen 16 columns followed by 12 Trial 31 dynamics."""
    base = financial_level_feature_spec()
    return FeatureSpec(features=base.features + _dynamics_features(), shift=base.shift)


__all__ = [
    "FINANCIAL_DYNAMICS_DELTA_COLUMNS",
    "FINANCIAL_DYNAMICS_LEVEL_COLUMNS",
    "FINANCIAL_DYNAMICS_RAW_COLUMNS",
    "enrich_financial_dynamics_panel",
    "financial_dynamics_feature_spec",
    "prepare_financial_events",
]
