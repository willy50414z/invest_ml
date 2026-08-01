"""Revenue-surprise cross-sectional signal (B3).

The B3 research branch bets on post-announcement drift (PAD): the market does
not instantly fully price a monthly-revenue surprise, leaving a tradable drift
in the days after disclosure.  The signal is a pure cross-sectional ranking —
each day, go long the top-K names by the latest *known* YoY revenue growth.

Leakage discipline (生死線) — the make-or-break of this branch:

- **pit_date, not report month.**  ``load_revenue`` indexes rows by the month
  the revenue *refers to*; the disclosure date lives in ``pit_date`` (real
  release where known, statutory next-month-10th deadline otherwise).
  :func:`align_rev_yoy_daily` joins on ``pit_date`` with a *backward* as-of,
  so trading day ``t`` only sees revenue whose ``pit_date <= t``.
- **Announced after the close.**  Monthly revenue is published in the afternoon
  / evening, so bar ``t``'s close does NOT embed a revenue released on ``t``.
  A raw backward as-of would still hand it to bar ``t`` (a ~half-day look-ahead).
  We therefore ``shift(1)``: a revenue disclosed on ``t`` only enters the ranking
  from ``t+1``'s decision.  This is the single explicit shift for this branch —
  B3 v0 does NOT go through ``build_features`` (no shift is applied twice).

This module only produces boolean masks.  Returns / null / p-values are
invest_lab's job (see ``invest_ml.adjudicate``).
"""

from __future__ import annotations

import pandas as pd

from invest_lab.indicators.revenue import align_revenue

_REV_YOY_SRC = "monthly_revenue_growth_rate_pct"
_REV_YOY = "rev_yoy"


def align_rev_yoy_daily(
    price_index: pd.DatetimeIndex,
    revenue: pd.DataFrame,
    *,
    shift: int = 1,
) -> pd.Series:
    """Pit-safe daily YoY revenue growth for one symbol.

    ``align_revenue`` does the ``pit_date`` backward as-of join; the extra
    ``shift`` guards the after-close disclosure timing (see module docstring).
    Returns a Series named :data:`_REV_YOY` on ``price_index``.
    """
    aligned = align_revenue(price_index, revenue, columns=[_REV_YOY_SRC], rename=True)
    yoy = aligned[_REV_YOY]
    if shift:
        yoy = yoy.shift(shift)
    return yoy.rename(_REV_YOY)


def monthly_yoy_accel(revenue: pd.DataFrame, *, window: int = 12, min_periods: int = 6) -> pd.Series:
    """YoY *acceleration*: this month's YoY minus its trailing-``window`` mean.

    A de-beta variant (B3 M3): subtracting each name's own recent YoY level
    strips the standing growth premium and market beta that plain ``rev_yoy``
    rides, leaving the surprise *relative to the name's own trend*.  Computed on
    the monthly frame (report-period order) so the trailing window is calendar
    months, not step-held daily values.  Leak-safety comes later, from the
    ``pit_date`` as-of join + ``shift(1)`` in :func:`align_rev_yoy_daily`.
    """
    yoy = revenue[_REV_YOY_SRC].astype(float)
    trailing = yoy.rolling(window, min_periods=min_periods).mean()
    return (yoy - trailing).rename("rev_accel")


def sector_demean(rev_yoy_wide: pd.DataFrame, sector_map: pd.Series) -> pd.DataFrame:
    """Same-day sector-relative surprise: subtract each row's sector median.

    A de-beta variant (B3 M3): removes sector-level revenue seasonality /
    rotation (electronics Q3 peak, construction year-end), so the ranking bets
    on *within-sector* revenue strength rather than being a disguised sector
    bet.  Columns whose symbol has no sector become NaN (dropped from ranking).
    The subtraction is strictly same-day (cross-sectional), so no look-ahead is
    introduced beyond what is already in ``rev_yoy_wide``.
    """
    sectors = sector_map.reindex(rev_yoy_wide.columns)
    out = pd.DataFrame(index=rev_yoy_wide.index, columns=rev_yoy_wide.columns, dtype=float)
    for sec, syms in sectors.groupby(sectors):
        cols = [c for c in syms.index if c in rev_yoy_wide.columns]
        if not cols:
            continue
        sub = rev_yoy_wide[cols]
        out[cols] = sub.sub(sub.median(axis=1), axis=0)
    # symbols with unknown sector: leave NaN (excluded from top-K)
    return out


def cross_sectional_topk(
    rev_yoy_wide: pd.DataFrame,
    tradable_wide: pd.DataFrame,
    k: int,
) -> pd.DataFrame:
    """Top-K long mask from a ``date × symbol`` YoY-growth table.

    Each row (trading day) is ranked descending by ``rev_yoy`` among the names
    that are (a) tradable that bar and (b) have a known YoY value; the top-``k``
    become ``True``.  Ties are broken by first-occurrence (stable), so ``k`` is
    an exact per-day cap, not "k or more".

    Both inputs must share the same ``date`` index and ``symbol`` columns.
    """
    if k < 1:
        raise ValueError(f"k must be >= 1, got {k}")
    tradable = tradable_wide.reindex_like(rev_yoy_wide).fillna(False)
    eligible = rev_yoy_wide.where(tradable & rev_yoy_wide.notna())
    rank = eligible.rank(axis=1, ascending=False, method="first")
    return (rank <= k).fillna(False)


__all__ = [
    "align_rev_yoy_daily",
    "cross_sectional_topk",
    "monthly_yoy_accel",
    "sector_demean",
]
