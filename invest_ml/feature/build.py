"""Declarative feature assembly (M2).

``build_features`` turns a raw ``(date, symbol)`` panel into a model-input
matrix ``X`` by running a list of :class:`Feature` declarations and applying one
uniform causal ``.shift`` to *every* output column.

Two invariants this module exists to guarantee:

1. **One shift, applied per symbol.**  Every feature is shifted by ``spec.shift``
   (default 1) *within each symbol* — so the first row of symbol B never inherits
   the last row of symbol A, and a feature author can never forget to shift.  The
   primitives in ``invest_lab.indicators`` are deliberately unshifted for exactly
   this reason: the shift is owned here, once.
2. **No cross-sectional leakage at the boundary.**  Per-symbol features are
   computed on each symbol's own time series in isolation; panel features get the
   whole frame but are expected to be point-in-time within a date.

The heavy market maths is NOT here — features call
``invest_lab.indicators`` primitives (shared, point-in-time).  This module is
only the assembly + shift discipline.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import pandas as pd

from invest_lab.indicators import (
    atr,
    bear_structure_recent,
    broke_prev_high_recent,
    bull_structure_recent,
    ma,
    macd,
    rsi,
)

PANEL_INDEX_NAMES = ("date", "symbol")

FeatureFunc = Callable[..., "pd.Series | pd.DataFrame"]


class FeatureSpecError(ValueError):
    """A spec or panel that cannot be assembled safely.  Fail-closed."""


@dataclass(frozen=True)
class Feature:
    """One feature declaration.

    Parameters
    ----------
    name:
        Output column name when ``func`` returns a Series.  Ignored for a
        DataFrame result — its own column names are kept (e.g. ``macd`` →
        ``macd`` / ``macd_signal`` / ``macd_histogram``).
    func:
        Callable applied to a single symbol's OHLCV(+chip) frame (``kind
        == "per_symbol"``) or to the whole panel (``kind == "panel"``).  Returns
        a Series or DataFrame indexed like its input.
    columns:
        Panel columns ``func`` reads; validated up front so a missing column
        fails loudly here instead of deep inside a groupby.
    params:
        Keyword arguments forwarded to ``func``.
    kind:
        ``"per_symbol"`` (default) computes on each symbol independently;
        ``"panel"`` receives the full ``(date, symbol)`` frame for
        cross-sectional primitives.
    """

    name: str
    func: FeatureFunc
    columns: tuple[str, ...] = ()
    params: dict = field(default_factory=dict)
    kind: str = "per_symbol"

    def __post_init__(self) -> None:
        if self.kind not in ("per_symbol", "panel"):
            raise FeatureSpecError(
                f"Feature {self.name!r}: kind must be 'per_symbol' or 'panel', "
                f"got {self.kind!r}"
            )


@dataclass(frozen=True)
class FeatureSpec:
    """An ordered set of features plus the single causal shift for all of them."""

    features: tuple[Feature, ...]
    shift: int = 1

    def __post_init__(self) -> None:
        if not self.features:
            raise FeatureSpecError("FeatureSpec needs at least one feature")
        if self.shift < 0:
            raise FeatureSpecError(f"shift must be >= 0, got {self.shift}")
        names = [f.name for f in self.features]
        if len(set(names)) != len(names):
            dupes = sorted({n for n in names if names.count(n) > 1})
            raise FeatureSpecError(f"duplicate feature names: {dupes}")


def _validate_panel(panel: pd.DataFrame) -> None:
    idx = panel.index
    if not isinstance(idx, pd.MultiIndex) or idx.nlevels != 2:
        raise FeatureSpecError(
            "build_features expects a (date, symbol) MultiIndex panel"
        )
    if list(idx.names) != list(PANEL_INDEX_NAMES):
        raise FeatureSpecError(
            f"panel index names must be {PANEL_INDEX_NAMES}, got {tuple(idx.names)}"
        )
    if not isinstance(idx.get_level_values("date"), pd.DatetimeIndex):
        raise FeatureSpecError("panel 'date' level must be a DatetimeIndex")


def _require_columns(df: pd.DataFrame, columns: tuple[str, ...], who: str) -> None:
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise FeatureSpecError(f"feature {who!r} needs missing columns: {missing}")


def _as_frame(res: "pd.Series | pd.DataFrame", name: str) -> pd.DataFrame:
    if isinstance(res, pd.Series):
        return res.rename(name).to_frame()
    if isinstance(res, pd.DataFrame):
        return res
    raise FeatureSpecError(
        f"feature {name!r} returned {type(res).__name__}, expected Series/DataFrame"
    )


def build_features(panel: pd.DataFrame, spec: FeatureSpec) -> pd.DataFrame:
    """Assemble the model-input matrix ``X`` from *panel* per *spec*.

    Returns a ``(date, symbol)`` DataFrame with one column per feature output,
    every column shifted by ``spec.shift`` within its symbol.  Column order
    follows the spec (per-symbol features first, then panel features), which is
    also the order downstream scalers freeze against.
    """
    _validate_panel(panel)

    per_symbol = [f for f in spec.features if f.kind == "per_symbol"]
    panel_level = [f for f in spec.features if f.kind == "panel"]

    parts: list[pd.DataFrame] = []

    if per_symbol:
        for f in per_symbol:
            _require_columns(panel, f.columns, f.name)
        sym_frames: list[pd.DataFrame] = []
        for sym, group in panel.groupby(level="symbol", sort=False):
            gd = group.droplevel("symbol").sort_index()
            cols: list[pd.DataFrame] = []
            for f in per_symbol:
                cols.append(_as_frame(f.func(gd, **f.params), f.name))
            sub = pd.concat(cols, axis=1)
            sub = pd.concat({sym: sub}, names=["symbol"]).swaplevel(0, 1)
            sym_frames.append(sub)
        combined = pd.concat(sym_frames)
        combined.index.names = list(PANEL_INDEX_NAMES)
        parts.append(combined)

    for f in panel_level:
        _require_columns(panel, f.columns, f.name)
        parts.append(_as_frame(f.func(panel, **f.params), f.name))

    x = parts[0] if len(parts) == 1 else pd.concat(parts, axis=1)
    x = x.sort_index()

    if spec.shift:
        x = x.groupby(level="symbol", sort=False).shift(spec.shift)

    return x


# ── A usable starter spec (price-only → whole universe, all stationary) ──


def _bias(df: pd.DataFrame, period: int) -> pd.Series:
    """Deviation from the SMA: ``close / MA(period) - 1`` (stationary)."""
    return df["close"] / ma(df, period=period) - 1.0


def _ret_ln_cum(df: pd.DataFrame, window: int) -> pd.Series:
    """``window``-bar cumulative log return of close."""
    import numpy as np

    log_close = np.log(df["close"])
    return log_close - log_close.shift(window)


def _atr_pct(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """ATR normalised by price → a scale-free volatility feature."""
    return atr(df, period=period) / df["close"]


def _macd_hist_norm(df: pd.DataFrame) -> pd.Series:
    """MACD histogram divided by ATR — scale-free momentum impulse."""
    hist = macd(df)["macd_histogram"]
    return hist / atr(df, period=14)


def default_feature_spec() -> FeatureSpec:
    """A small, price-only, all-stationary starter feature set.

    Works on the whole universe (no chip columns required).  Chip / sector /
    market features are added by the caller for the live-stock universe — see
    ``invest_lab.indicators.{chip,sector,market}``.
    """
    ohlc = ("open", "high", "low", "close")
    return FeatureSpec(
        features=(
            Feature("ret_1", _ret_ln_cum, ("close",), {"window": 1}),
            Feature("ret_5", _ret_ln_cum, ("close",), {"window": 5}),
            Feature("ret_20", _ret_ln_cum, ("close",), {"window": 20}),
            Feature("bias_20", _bias, ("close",), {"period": 20}),
            Feature("bias_60", _bias, ("close",), {"period": 60}),
            Feature("rsi_14", rsi, ("close",), {"period": 14}),
            Feature("atr_pct_14", _atr_pct, ("high", "low", "close")),
            Feature("macd_hist_norm", _macd_hist_norm, ("high", "low", "close")),
            Feature("bull_struct", bull_structure_recent, ("high", "low")),
            Feature("bear_struct", bear_structure_recent, ("high", "low")),
            Feature("broke_prev_high", broke_prev_high_recent, ("high", "close")),
        ),
        shift=1,
    )


__all__ = [
    "Feature",
    "FeatureSpec",
    "FeatureSpecError",
    "build_features",
    "default_feature_spec",
]
