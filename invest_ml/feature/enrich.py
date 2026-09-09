"""Enrich the ``(date, symbol)`` panel with the out-of-band sources (M13).

``build_panel`` only carries price + chip (the sources ``load_joined`` merges).
The other six feathers — financials, dividends, securities-lending, TDCC
holding, broker-branch flow — arrive on their own cadence and are joined here,
**point-in-time**, onto each symbol's daily axis so ``build_features`` can then
transform them like any other per-symbol column.

Leakage discipline (生死線):

- Financials / dividends become knowable only on their ``announce_date`` — joined
  with :func:`invest_lab.indicators.align_pit` (backward as-of on ``pit_date``).
- Lending / broker are daily post-close series — joined ``"exact"`` on the trade
  date (an absent day is genuinely no activity, not a stale carry-forward), and
  the two reasons a day can be absent are kept apart (see below).
- TDCC holding is joined ``"backward"`` (step-held) with cadence-aware
  tolerance.  The frozen-300 ``invest_ml.train.holding_cadence`` audit must
  classify each adjacent release gap before the join can consume it:
  classified gaps may extend the tolerance window, while ``unclassified`` gaps
  and the tail after the last release stay fail-closed at the flat 14-day
  tolerance.  Tolerance expresses source disclosure cadence, not a data quality
  threshold.

Missing semantics for the daily sources (C1-6).  A NaN used to mean two very
different things: *no activity that day* (the name simply had no lending
transactions) and *no coverage* (broker data only starts 2021-06; a name may
have no feather at all).  Conflating them lets the model read source coverage —
effectively a calendar indicator — as if it were flow.  So, per symbol and
source, ``[first row, last row]`` is treated as the coverage span:

- **inside** the span, an absent day is real zero activity → the flow columns
  (``lending_txn_volume``, ``broker_top15_net``) are filled with 0.0, while a
  rate that is undefined without a transaction (``lending_txn_fee_w``) stays
  NaN;
- **outside** the span (or with no feather at all) every column stays NaN =
  unknown.

Each daily source also contributes a ``<source>_observed`` flag (1.0 observed /
0.0 in-span but no rows / NaN out of coverage).  It is a **diagnostic sidecar**
for coverage reports — deliberately *not* a feature, since it is close to a pure
date indicator.

Every column added here is **unshifted**; the single causal ``.shift`` that
guards after-close / next-day disclosure is applied once by ``build_features``.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from invest_lab.indicators import align_by_date, align_pit
from invest_lab.market_data.tw_stock import (
    DataGapError,
    load_broker,
    load_dividends,
    load_financials,
    load_holding,
    load_lending,
)

from .build import Feature, FeatureSpec, default_feature_spec
from .enriched import enriched_feature_spec

# Raw source columns joined onto the panel (feature transforms read these).
_FIN_COLS = ("roe", "net_margin", "revenue_growth", "debt_to_equity")
_DIV_COLS = ("cash_dividend_earnings_per_share",)
_LEND_COLS = ("lending_txn_volume", "lending_txn_fee_w")
_HOLD_COLS = ("big_holder_pct",)
_BROKER_COLS = ("broker_top15_net",)

HOLD_CADENCE_CUTOVER = pd.Timestamp("2015-05-08", tz="UTC")
HOLD_TOLERANCE_MONTHLY = pd.Timedelta("40D")
HOLD_TOLERANCE_WEEKLY = pd.Timedelta("14D")
#: Each entry is ``(symbol, prev_release, next_release, tolerance)``.  A
#: ``symbol`` of ``None`` applies market-wide (the 2016 Lunar New Year entry —
#: TDCC's whole disclosure calendar pauses, not an issuer-specific event); a
#: specific ``symbol`` scopes the entry to that member only. The 2026-08-29
#: ruling (notes/reviews/2026-08-29-l2-holding-cadence-full-universe-ruling.md)
#: is explicit that the two upstream-outage clusters below must be
#: symbol-scoped exact release-pairs, not a general tolerance widening: each
#: pair is evidenced by *multiple unrelated symbols* sharing the exact same
#: recovery date, which reads as a real TDCC/FinMind-side disclosure outage
#: for that name — not proof that any OTHER symbol's same-length gap is safe.
#: Everything else the 2026-08-29 audit found (32 gaps <=28D including the
#: 21D-heavy cluster, the 1538 59D monthly-era gap, and 5 further large
#: single-symbol gaps) is deliberately left unclassified/fail-closed — the
#: ruling rejected widening 14D weekly tolerance generally (G3) on those
#: grounds; see the ruling doc for what evidence would be needed to revisit.
HOLD_WHITELIST_GAPS = (
    (
        None,
        pd.Timestamp("2016-02-03", tz="UTC"),
        pd.Timestamp("2016-02-19", tz="UTC"),
        pd.Timedelta("16D"),
    ),
    # "2019-03-29 recovery" cluster (ruling §Ruling 2, recovery date 1 of 2)
    ("1469", pd.Timestamp("2018-07-13", tz="UTC"), pd.Timestamp("2019-03-29", tz="UTC"), pd.Timedelta("259D")),
    ("1613", pd.Timestamp("2017-04-07", tz="UTC"), pd.Timestamp("2019-03-29", tz="UTC"), pd.Timedelta("721D")),
    ("1729", pd.Timestamp("2017-05-19", tz="UTC"), pd.Timestamp("2019-03-29", tz="UTC"), pd.Timedelta("679D")),
    ("2025", pd.Timestamp("2018-09-14", tz="UTC"), pd.Timestamp("2019-03-29", tz="UTC"), pd.Timedelta("196D")),
    # "2020-05-08 recovery" cluster (ruling §Ruling 2, recovery date 2 of 2)
    ("1107", pd.Timestamp("2019-04-03", tz="UTC"), pd.Timestamp("2020-05-08", tz="UTC"), pd.Timedelta("401D")),
    ("1469", pd.Timestamp("2019-04-03", tz="UTC"), pd.Timestamp("2020-05-08", tz="UTC"), pd.Timedelta("401D")),
    ("1606", pd.Timestamp("2019-03-29", tz="UTC"), pd.Timestamp("2020-05-08", tz="UTC"), pd.Timedelta("406D")),
    ("1613", pd.Timestamp("2019-04-03", tz="UTC"), pd.Timestamp("2020-05-08", tz="UTC"), pd.Timedelta("401D")),
    ("1729", pd.Timestamp("2019-04-03", tz="UTC"), pd.Timestamp("2020-05-08", tz="UTC"), pd.Timedelta("401D")),
)
_HOLD_TOLERANCE = HOLD_TOLERANCE_WEEKLY
Window = tuple[str, str]

# Daily sources: value to use inside the coverage span on a day with no row.
# A flow of "no transactions" is 0; a volume-weighted rate is undefined (NaN).
_DAILY_ZERO_FILL = {
    "lending_txn_volume": 0.0,
    "broker_top15_net": 0.0,
}
LENDING_OBSERVED = "lending_observed"
BROKER_OBSERVED = "broker_observed"
OBSERVED_COLS = (LENDING_OBSERVED, BROKER_OBSERVED)
"""Coverage sidecar columns — diagnostics, never features (see module docstring)."""

_SOURCE_COLS = {
    "financials": _FIN_COLS,
    "dividends": _DIV_COLS,
    "lending": _LEND_COLS,
    "holding": _HOLD_COLS,
    "broker": _BROKER_COLS,
}
PIT_WARMUP_FLOOR_DAYS = {
    "financials": 500,
    "dividends": 400,
}
"""Minimum load-window warm-up, keyed by ``enrich_sources_for`` vocabulary."""

ENRICH_SOURCE_TO_MANIFEST_SOURCES = {
    "financials": ("financial_statements", "financial_ratios"),
    "dividends": ("dividends",),
    "lending": ("lending",),
    "holding": ("holding",),
    "broker": ("broker",),
}
"""Vocabulary bridge from enrich source keys to coverage manifest sources."""

ENRICH_RAW_COLUMNS = frozenset(
    col for cols in _SOURCE_COLS.values() for col in cols
)

SINGLE_SYMBOL_NATIVE = "single_symbol_native"
SINGLE_SYMBOL_ENRICH = "single_symbol_enrich"
PANEL_ONLY = "panel_only"
SINGLE_SYMBOL_CAPABILITIES = frozenset(
    {SINGLE_SYMBOL_NATIVE, SINGLE_SYMBOL_ENRICH, PANEL_ONLY}
)


def _spec_raw_columns(spec: FeatureSpec) -> set[str]:
    return {col for feature in spec.features for col in feature.columns}


def enrich_sources_for(spec: FeatureSpec) -> dict[str, bool]:
    """Return the ``enrich_panel`` source flags required by ``spec``."""
    used = _spec_raw_columns(spec)
    return {
        source: bool(used.intersection(cols))
        for source, cols in _SOURCE_COLS.items()
    }


def spec_capability(spec: FeatureSpec) -> str:
    """Classify how a ``FeatureSpec`` can be scored on ``signals(df)``.

    Any cross-sectional feature requires the real panel and is therefore
    panel-only, even if the same spec also uses per-symbol enrich sources.
    """
    if any(feature.kind == "panel" for feature in spec.features):
        return PANEL_ONLY
    if _spec_raw_columns(spec).intersection(ENRICH_RAW_COLUMNS):
        return SINGLE_SYMBOL_ENRICH
    return SINGLE_SYMBOL_NATIVE


def _safe_load(loader, symbol: str, data_root):
    """Load one source for one symbol, or ``None`` if that feather is absent.

    A symbol missing a fundamental/chip feather is normal (coverage differs by
    source); it must yield all-NaN columns, never abort the panel build.
    """
    try:
        return loader(symbol, data_root=data_root)
    except DataGapError:
        return None


def _window_bounds(window: Window | None) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    if window is None:
        return None
    lo = pd.Timestamp(window[0], tz="UTC")
    hi = pd.Timestamp(window[1], tz="UTC")
    if hi <= lo:
        raise ValueError(f"window start must precede end, got {window!r}")
    return lo, hi


class EnrichWindowBoundaryError(ValueError):
    """``enrich_window`` right edge does not match the segment boundary."""

    def __init__(
        self,
        message: str,
        *,
        reason: str,
        window: Window,
        segment_end_exclusive: str,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.window = window
        self.segment_end_exclusive = segment_end_exclusive


class EnrichWindowTooShortError(ValueError):
    """``enrich_window`` does not include enough PIT warm-up history."""

    def __init__(
        self,
        message: str,
        *,
        violations: list[dict[str, int | str]],
    ) -> None:
        super().__init__(message)
        self.violations = violations


def validate_enrich_window(
    window: Window,
    *,
    segment_start: str,
    segment_end_exclusive: str,
    sources: dict[str, bool],
) -> None:
    """Validate caller-chosen ``enrich_window`` semantics.

    ``hi`` must equal the segment end-exclusive boundary exactly.  ``lo`` may
    be earlier than required, but for enabled PIT enrich sources it must be at
    least the floor in :data:`PIT_WARMUP_FLOOR_DAYS` before ``segment_start``.
    """
    bounds = _window_bounds(window)
    assert bounds is not None
    lo, hi = bounds
    segment_start_ts = pd.Timestamp(segment_start, tz="UTC")
    segment_end_ts = pd.Timestamp(segment_end_exclusive, tz="UTC")

    if hi > segment_end_ts:
        raise EnrichWindowBoundaryError(
            (
                f"enrich_window hi {window[1]} is after segment end "
                f"{segment_end_exclusive}"
            ),
            reason="hi_after_segment_end",
            window=window,
            segment_end_exclusive=segment_end_exclusive,
        )
    if hi < segment_end_ts:
        raise EnrichWindowBoundaryError(
            (
                f"enrich_window hi {window[1]} is before segment end "
                f"{segment_end_exclusive}"
            ),
            reason="hi_before_segment_end",
            window=window,
            segment_end_exclusive=segment_end_exclusive,
        )

    actual_warmup_days = int((segment_start_ts - lo).days)
    violations = []
    for source, enabled in sources.items():
        if not enabled or source not in PIT_WARMUP_FLOOR_DAYS:
            continue
        floor = int(PIT_WARMUP_FLOOR_DAYS[source])
        if actual_warmup_days < floor:
            violations.append(
                {
                    "source": source,
                    "required_warmup_days": floor,
                    "actual_warmup_days": actual_warmup_days,
                    "days_short": floor - actual_warmup_days,
                }
            )
    if violations:
        sources_text = ", ".join(
            f"{v['source']} short by {v['days_short']}d" for v in violations
        )
        raise EnrichWindowTooShortError(
            f"enrich_window lo {window[0]} lacks PIT warm-up: {sources_text}",
            violations=violations,
        )


def _date_values(frame: pd.DataFrame, column: str) -> pd.Series | pd.DatetimeIndex:
    if column in frame.columns:
        return pd.to_datetime(frame[column], utc=True)
    if column == "pit_date" and "announce_date" in frame.columns:
        return pd.to_datetime(frame["announce_date"], utc=True)
    if column == "date" and isinstance(frame.index, pd.DatetimeIndex):
        return pd.to_datetime(frame.index, utc=True)
    raise ValueError(f"cannot window source frame: missing {column!r}")


def _clip_window(
    frame: pd.DataFrame | None,
    window: Window | None,
    *,
    date_column: str,
) -> pd.DataFrame | None:
    """Clip a loaded source to ``[lo, hi)`` before any alignment/statistics.

    This is intentionally load-then-clip rather than a windowed read:
    invest_lab's enrichment loaders have no date parameters
    (``invest_lab/lib/invest_lab/market_data/tw_stock.py:249-334``).  Changing
    that API is outside invest_ml's boundary.  The leak guard is the ordering:
    this helper runs immediately after load and before any as-of alignment,
    coverage aggregation, manifest hash, feature fit, or model fit, so values
    outside the window cannot enter X or any reported readiness table.  The
    invariant is pinned by
    ``tests/test_t1_smoke.py::test_enrich_window_clips_sources_before_alignment``.
    """
    if frame is None or window is None:
        return frame
    lo, hi = _window_bounds(window)
    dates = _date_values(frame, date_column)
    mask = (dates >= lo) & (dates < hi)
    return frame.loc[mask].copy()


def _align_daily(
    idx: pd.DatetimeIndex,
    frame: pd.DataFrame | None,
    columns: tuple[str, ...],
    flag: str,
) -> pd.DataFrame:
    """Exact-date align a daily source, separating "no activity" from "no data".

    See the module docstring (C1-6).  Returns the requested columns plus the
    ``flag`` coverage indicator.
    """
    cols = list(columns)
    if frame is None or frame.empty:
        out = pd.DataFrame(np.nan, index=idx, columns=cols)
        out[flag] = np.nan
        return out

    out = align_by_date(idx, frame, cols, direction="exact")
    src_dates = pd.to_datetime(frame.index, utc=True)
    in_span = (idx >= src_dates.min()) & (idx <= src_dates.max())
    observed = out[cols].notna().any(axis=1)

    for col in cols:
        fill = _DAILY_ZERO_FILL.get(col)
        if fill is not None:
            out[col] = out[col].mask(in_span & out[col].isna(), fill)
    out[flag] = np.where(in_span, observed.astype(float), np.nan)
    return out


def _whitelisted_holding_tolerance(
    symbol: str,
    prev_release: pd.Timestamp,
    next_release: pd.Timestamp,
) -> pd.Timedelta:
    """Return the exact tolerance attached to a classified whitelist gap."""
    for wl_symbol, start, end, tolerance in HOLD_WHITELIST_GAPS:
        if wl_symbol is not None and wl_symbol != symbol:
            continue
        if prev_release == start and next_release == end:
            return tolerance
    raise ValueError(
        "classified holding whitelist gap is missing from HOLD_WHITELIST_GAPS: "
        f"{symbol} {prev_release.date()}->{next_release.date()}"
    )


def _holding_gap_tolerance(
    symbol: str,
    prev_release: pd.Timestamp,
    next_release: pd.Timestamp,
) -> pd.Timedelta:
    """Map ``holding_cadence.classify_gap`` to the join tolerance for one gap."""
    from invest_ml.train.holding_cadence import classify_gap

    classification = classify_gap(symbol, prev_release, next_release)
    if classification == "weekly_normal":
        return HOLD_TOLERANCE_WEEKLY
    if classification == "monthly_normal":
        return HOLD_TOLERANCE_MONTHLY
    if classification in {"holiday_whitelisted", "outage_whitelisted"}:
        return _whitelisted_holding_tolerance(symbol, prev_release, next_release)
    if classification == "unclassified":
        return HOLD_TOLERANCE_WEEKLY
    raise ValueError(
        f"unknown holding gap classification {classification!r} for {symbol}"
    )


def _align_holding_cadence_aware(
    idx: pd.DatetimeIndex,
    symbol: str,
    hold: pd.DataFrame,
    columns: tuple[str, ...],
) -> pd.DataFrame:
    """Backward-align TDCC holding while failing closed on unclassified gaps."""
    cols = list(columns)
    hold_sorted = hold.copy()
    hold_sorted.index = pd.DatetimeIndex(pd.to_datetime(hold_sorted.index, utc=True))
    hold_sorted = hold_sorted.sort_index()

    out = align_by_date(
        idx, hold_sorted, cols, direction="backward", tolerance=None
    )
    release_dates = pd.DatetimeIndex(hold_sorted.index)
    if release_dates.empty:
        return pd.DataFrame(np.nan, index=idx, columns=cols)

    tolerances = [HOLD_TOLERANCE_WEEKLY] * len(release_dates)
    for i, (prev_release, next_release) in enumerate(
        zip(release_dates[:-1], release_dates[1:])
    ):
        tolerances[i] = _holding_gap_tolerance(symbol, prev_release, next_release)

    idx_dates = pd.DatetimeIndex(pd.to_datetime(idx, utc=True))
    positions = release_dates.searchsorted(idx_dates, side="right") - 1
    matched = positions >= 0
    allowed = np.zeros(len(idx_dates), dtype=bool)
    for row_pos, release_pos in enumerate(positions):
        if not matched[row_pos]:
            continue
        age = idx_dates[row_pos] - release_dates[release_pos]
        allowed[row_pos] = age <= tolerances[release_pos]
    return out.where(pd.Series(allowed, index=out.index), np.nan)


def _symbol_extra(
    idx: pd.DatetimeIndex,
    symbol: str,
    *,
    financials: bool,
    dividends: bool,
    lending: bool,
    holding: bool,
    broker: bool,
    data_root,
    window: Window | None,
) -> pd.DataFrame:
    """All requested source columns for one symbol, aligned onto its ``idx``."""
    cols: list[pd.DataFrame] = []
    if financials:
        fin = _clip_window(
            _safe_load(load_financials, symbol, data_root),
            window,
            date_column="pit_date",
        )
        cols.append(
            align_pit(idx, fin, list(_FIN_COLS))
            if fin is not None and not fin.empty
            else pd.DataFrame(np.nan, index=idx, columns=list(_FIN_COLS))
        )
    if dividends:
        div = _clip_window(
            _safe_load(load_dividends, symbol, data_root),
            window,
            date_column="pit_date",
        )
        cols.append(
            align_pit(idx, div, list(_DIV_COLS))
            if div is not None and not div.empty
            else pd.DataFrame(np.nan, index=idx, columns=list(_DIV_COLS))
        )
    if lending:
        lend = _clip_window(
            _safe_load(load_lending, symbol, data_root),
            window,
            date_column="date",
        )
        cols.append(_align_daily(idx, lend, _LEND_COLS, LENDING_OBSERVED))
    if holding:
        hold = _clip_window(
            _safe_load(load_holding, symbol, data_root),
            window,
            date_column="date",
        )
        cols.append(
            _align_holding_cadence_aware(idx, symbol, hold, _HOLD_COLS)
            if hold is not None and not hold.empty
            else pd.DataFrame(np.nan, index=idx, columns=list(_HOLD_COLS))
        )
    if broker:
        brk = _clip_window(
            _safe_load(load_broker, symbol, data_root),
            window,
            date_column="date",
        )
        cols.append(_align_daily(idx, brk, _BROKER_COLS, BROKER_OBSERVED))
    return pd.concat(cols, axis=1) if cols else pd.DataFrame(index=idx)


def enrich_panel(
    panel: pd.DataFrame,
    *,
    financials: bool = True,
    dividends: bool = True,
    lending: bool = True,
    holding: bool = True,
    broker: bool = True,
    window: Window | None = None,
    data_root: str | Path | None = None,
) -> pd.DataFrame:
    """Return *panel* with the requested source columns point-in-time joined on.

    The new columns are raw (unshifted) aligned values; feature transforms in
    this module turn them into stationary features and ``build_features`` owns
    the shift.  A symbol lacking a given source contributes NaN for its columns.
    Lending/broker additionally carry their ``*_observed`` coverage sidecar —
    see the module docstring for the missing-vs-zero contract (C1-6).
    ``window=(lo, hi)`` clips each loaded source to the half-open interval
    immediately after load and before any as-of alignment or coverage span is
    computed.  PIT sources are clipped by ``pit_date``.
    """
    _window_bounds(window)
    if panel.empty:
        return panel
    parts: list[pd.DataFrame] = []
    for sym, group in panel.groupby(level="symbol", sort=False):
        idx = group.index.get_level_values("date")
        extra = _symbol_extra(
            pd.DatetimeIndex(idx), sym,
            financials=financials, dividends=dividends, lending=lending,
            holding=holding, broker=broker, data_root=data_root, window=window,
        )
        extra = pd.concat({sym: extra}, names=["symbol"]).swaplevel(0, 1)
        parts.append(extra)
    extra_panel = pd.concat(parts).sort_index()
    extra_panel.index.names = ["date", "symbol"]
    return panel.join(extra_panel)


# ── stationary feature transforms (unshifted; build_features shifts) ─────


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce")


def fund_roe(df: pd.DataFrame) -> pd.Series:
    """Return on equity (%), the pass-through quarterly profitability level."""
    return _num(df["roe"]).rename("fund_roe")


def fund_net_margin(df: pd.DataFrame) -> pd.Series:
    return _num(df["net_margin"]).rename("fund_net_margin")


def fund_revenue_growth(df: pd.DataFrame) -> pd.Series:
    return _num(df["revenue_growth"]).rename("fund_revenue_growth")


def fund_debt_to_equity(df: pd.DataFrame) -> pd.Series:
    return _num(df["debt_to_equity"]).rename("fund_debt_to_equity")


def div_cash_yield(df: pd.DataFrame) -> pd.Series:
    """Last announced cash dividend per share / close — a trailing yield proxy.

    ``cash_dividend_earnings_per_share`` is step-held from its ``announce_date``;
    dividing by the current close makes it scale-free and moves inversely with
    price (a falling price lifts the yield on the same payout).
    """
    yld = _num(df["cash_dividend_earnings_per_share"]) / _num(df["close"])
    return yld.replace([np.inf, -np.inf], np.nan).rename("div_cash_yield")


def lending_fee(df: pd.DataFrame) -> pd.Series:
    """Volume-weighted securities-lending fee rate (already stationary)."""
    return _num(df["lending_txn_fee_w"]).rename("lending_fee")


def lending_intensity(df: pd.DataFrame, window: int = 60) -> pd.Series:
    """Lending turnover relative to its own trailing mean (log ratio).

    ``log1p(volume) − mean(log1p(volume))`` over *window* bars: a scale-free
    burst detector that ignores the name's baseline lending level.
    """
    lv = np.log1p(_num(df["lending_txn_volume"]).clip(lower=0))
    base = lv.rolling(window, min_periods=window // 2).mean()
    return (lv - base).rename("lending_intensity")


def big_holder_pct(df: pd.DataFrame) -> pd.Series:
    """TDCC >400-張 big-holder share of float (%, bounded, stationary)."""
    return _num(df["big_holder_pct"]).rename("big_holder_pct")


def big_holder_chg_20(df: pd.DataFrame, periods: int = 20) -> pd.Series:
    """Change in big-holder % over ``periods`` bars (~4 weekly snapshots).

    Rising = concentration / accumulation by large holders.  A daily diff on the
    step-held weekly series is 0 within a week and jumps on each new snapshot.
    """
    return _num(df["big_holder_pct"]).diff(periods).rename("big_holder_chg_20")


def broker_net_norm(df: pd.DataFrame, window: int = 60) -> pd.Series:
    """Main-force top-15 net / trailing average volume — scale-free flow.

    Normalising the concentrated-branch net by the name's own ~quarterly average
    volume makes it comparable across names of very different turnover.
    """
    vol = _num(df["volume"]).rolling(window, min_periods=window // 2).mean()
    net = _num(df["broker_top15_net"])
    return (net / vol.where(vol > 0)).replace([np.inf, -np.inf], np.nan).rename(
        "broker_net_norm"
    )


# ── feature spec builders ────────────────────────────────────────────


def _fundamental_features() -> tuple[Feature, ...]:
    return (
        Feature("fund_roe", fund_roe, ("roe",)),
        Feature("fund_net_margin", fund_net_margin, ("net_margin",)),
        Feature("fund_revenue_growth", fund_revenue_growth, ("revenue_growth",)),
        Feature("fund_debt_to_equity", fund_debt_to_equity, ("debt_to_equity",)),
    )


def _dividend_features() -> tuple[Feature, ...]:
    return (Feature("div_cash_yield", div_cash_yield,
                    ("cash_dividend_earnings_per_share", "close")),)


def _chip_ext_features() -> tuple[Feature, ...]:
    return (
        Feature("lending_fee", lending_fee, ("lending_txn_fee_w",)),
        Feature("lending_intensity", lending_intensity, ("lending_txn_volume",)),
        Feature("big_holder_pct", big_holder_pct, ("big_holder_pct",)),
        Feature("big_holder_chg_20", big_holder_chg_20, ("big_holder_pct",)),
        Feature("broker_net_norm", broker_net_norm, ("broker_top15_net", "volume")),
    )


# Which enrich_panel sources each block needs joined on.
FUNDAMENTAL_SOURCES = dict(
    financials=True, dividends=False, lending=False, holding=False, broker=False
)
CHIP_EXT_SOURCES = dict(
    financials=False, dividends=False, lending=True, holding=True, broker=True
)
ALL_ENRICH_SOURCES = dict(
    financials=True, dividends=True, lending=True, holding=True, broker=True
)
FINANCIAL_LEVEL_SOURCES = dict(
    financials=True, dividends=True, lending=False, holding=False, broker=False
)


def full_feature_spec() -> FeatureSpec:
    """Price + chip + sector (enriched) plus the six new-source features.

    Requires a panel enriched via :func:`enrich_panel` with **all** sources.
    Column order: the existing enriched block first, then fundamentals,
    dividends, and the extended-chip (lending / holding / broker) block — the
    order a downstream scaler freezes against.
    """
    base = enriched_feature_spec().features
    extra = _fundamental_features() + _dividend_features() + _chip_ext_features()
    return FeatureSpec(features=base + extra, shift=1)


def financial_level_feature_spec() -> FeatureSpec:
    """Frozen MVP candidate: eleven price features plus five PIT levels."""
    base = default_feature_spec()
    return FeatureSpec(
        features=base.features + _fundamental_features() + _dividend_features(),
        shift=1,
    )


__all__ = [
    "ALL_ENRICH_SOURCES",
    "BROKER_OBSERVED",
    "ENRICH_SOURCE_TO_MANIFEST_SOURCES",
    "ENRICH_RAW_COLUMNS",
    "EnrichWindowBoundaryError",
    "EnrichWindowTooShortError",
    "HOLD_CADENCE_CUTOVER",
    "HOLD_TOLERANCE_MONTHLY",
    "HOLD_TOLERANCE_WEEKLY",
    "HOLD_WHITELIST_GAPS",
    "LENDING_OBSERVED",
    "OBSERVED_COLS",
    "PANEL_ONLY",
    "PIT_WARMUP_FLOOR_DAYS",
    "CHIP_EXT_SOURCES",
    "FUNDAMENTAL_SOURCES",
    "FINANCIAL_LEVEL_SOURCES",
    "SINGLE_SYMBOL_CAPABILITIES",
    "SINGLE_SYMBOL_ENRICH",
    "SINGLE_SYMBOL_NATIVE",
    "big_holder_chg_20",
    "big_holder_pct",
    "broker_net_norm",
    "div_cash_yield",
    "enrich_panel",
    "enrich_sources_for",
    "full_feature_spec",
    "financial_level_feature_spec",
    "fund_debt_to_equity",
    "fund_net_margin",
    "fund_revenue_growth",
    "fund_roe",
    "lending_fee",
    "lending_intensity",
    "spec_capability",
    "validate_enrich_window",
]
