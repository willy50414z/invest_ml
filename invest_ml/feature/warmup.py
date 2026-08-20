"""Warm-up pruning (M6).

Indicators with a ``period``-bar lookback are not trustworthy until that window
is full.  ``invest_lab.indicators`` returns NaN for the warm-up span (honest);
the v3 ``feature_engine`` fallback instead returns fake partial-window values
(``min_periods=1``) — either way the first rows of a symbol's history must not
reach a model.  ``prune_warmup`` drops the first ``min_bars`` bars of each
symbol so every surviving row has fully-formed features.

Deterministic by design: you pass your longest lookback, not a NaN scan — a
NaN-based prune would silently keep rows whose fake ``min_periods=1`` values are
non-NaN but wrong.
"""

from __future__ import annotations

import pandas as pd

_SYMBOL_LEVEL = "symbol"


def prune_warmup(
    panel: pd.DataFrame, min_bars: int, *, level: str = _SYMBOL_LEVEL
) -> pd.DataFrame:
    """Drop the first ``min_bars`` bars of every symbol's history.

    Parameters
    ----------
    panel:
        Either a ``(date, symbol)`` MultiIndex frame (per-symbol pruning) or a
        single-symbol frame with a ``DatetimeIndex`` (plain head-drop).
    min_bars:
        Number of leading bars to drop per symbol.  Set it to the longest
        lookback used by any feature (e.g. 200 for an MA-200).  ``0`` is a no-op.
    level:
        Index level naming the symbol in a MultiIndex panel.

    Returns
    -------
    pd.DataFrame
        The panel minus each symbol's warm-up span, original row order and
        index preserved.
    """
    if min_bars < 0:
        raise ValueError(f"prune_warmup: min_bars must be >= 0, got {min_bars}")
    if min_bars == 0 or panel.empty:
        return panel

    if isinstance(panel.index, pd.MultiIndex):
        if level not in (panel.index.names or ()):
            raise KeyError(
                f"prune_warmup: panel has no index level {level!r} "
                f"(levels: {list(panel.index.names)})"
            )
        # cumcount counts within each symbol in row order; sort so that order is
        # date-ascending per symbol before counting, then restore the input order.
        ordered = panel.sort_index()
        position = ordered.groupby(level=level).cumcount()
        keep = position >= min_bars
        survivors = ordered.index[keep]
        return panel.loc[panel.index.isin(survivors)]

    # Single-symbol frame: a plain chronological head-drop.
    return panel.sort_index().iloc[min_bars:]


__all__ = ["prune_warmup"]
