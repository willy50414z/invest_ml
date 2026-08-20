"""Chip + sector enriched feature spec (M2 extension).

``default_feature_spec`` is price-only so it runs on the whole universe.  This
module adds the two extra alpha sources for the **live single-name universe**
(names with an ingested chip feather, 2008-forward):

- **Chip** (per-symbol): institutional net flow, holding-ratio change, margin
  build-up, and the already-clean chip ratios.  The ``invest_lab.indicators.chip``
  primitives already take a single symbol's frame and are point-in-time /
  unshifted, so they drop straight in as ``per_symbol`` features — ``build_features``
  owns the one causal ``shift``.
- **Sector** (panel / cross-sectional): a name's trailing return minus its
  sector's, and cross-sector momentum rank.  These need a ``symbol → sector``
  map; it is loaded here from ``load_industry`` (reference data, deterministic)
  rather than passed through ``Feature.params`` — a pandas Series in ``params``
  would break the JSON provenance hash of a frozen artifact.

Leakage note: chip flows / margin balances publish *after* that day's close, so
the uniform ``shift(1)`` in ``build_features`` (feature at bar *t* = data through
*t-1*) is causally sufficient — no per-feature lag needed.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from invest_lab.indicators.chip import (
    chip_passthrough,
    hold_ratio_chg,
    inst_net_ratio,
    margin_balance_chg,
)
from invest_lab.indicators.sector import (
    peer_percentile,
    primary_sector_map,
    sector_momentum_rank,
    sector_relative_strength,
)

from .build import Feature, FeatureSpec, default_feature_spec

# The clean chip ratios worth carrying as-is (subset of CHIP_PASSTHROUGH).
_PASSTHROUGH_COLS = ["margin_usage_ratio", "short_to_margin_ratio", "inst_trend_days"]

# Cache the deterministic symbol → sector map so every panel feature and every
# groupby does not re-load the industry taxonomy.
_SECTOR_MAP: pd.Series | None = None


def _sector_map() -> pd.Series:
    global _SECTOR_MAP
    if _SECTOR_MAP is None:
        from invest_lab.market_data.tw_stock import load_industry

        _SECTOR_MAP = primary_sector_map(load_industry())
    return _SECTOR_MAP


def _panel_log_returns(panel: pd.DataFrame) -> pd.Series:
    """Per-symbol 1-bar log return of close (unshifted; caller shifts)."""
    log_close = np.log(panel["close"])
    return log_close.groupby(level="symbol", sort=False).diff()


def sector_rs(panel: pd.DataFrame, window: int = 20) -> pd.Series:
    """Panel feature: symbol trailing return minus its sector's mean."""
    return sector_relative_strength(_panel_log_returns(panel), _sector_map(), window=window)


def sector_mom_rank(panel: pd.DataFrame, window: int = 20) -> pd.Series:
    """Panel feature: cross-sector momentum rank (0-1) broadcast to each name."""
    return sector_momentum_rank(_panel_log_returns(panel), _sector_map(), window=window)


# ── Sector redo (B2 / M3(b)) cross-sectional features ────────────────────────
# The controlled A/B (裁決報告 §7a) found ``sector_rs_20`` / ``sector_mom_rank_20``
# near-redundant on top of chip — a *design* problem: ``sector_rs`` is collinear
# with a name's own ``ret_20``/``bias`` (both measure "how much this name moved").
# These three replacements are honest cross-sectional dimensions that a
# per-symbol feature cannot carry:
#   1. ``peer_pct_ret_20``  — 20d return's percentile WITHIN date × sector
#      (strips sector-beta, keeps only same-industry relative strength).
#   2. ``peer_pct_chip_20`` — 20d-smoothed foreign net-flow ratio's peer
#      percentile (strips market-wide flow tide, keeps relative accumulation).
#   3. ``sector_rot_accel`` — 5-bar change of the cross-sector momentum rank
#      (rotation *timing*: freshly rotating in vs already topped).
# All are panel-kind, unshifted primitives; ``build_features`` owns the shift(1).
# Small peer groups (< min_peers/min_members) yield NaN — routed natively by the
# tree, never fillna(0) (which would masquerade as a median percentile).


def _panel_cum_log_return(panel: pd.DataFrame, window: int) -> pd.Series:
    """Per-symbol ``window``-bar cumulative log return of close (unshifted)."""
    log_close = np.log(panel["close"])
    return log_close.groupby(level="symbol", sort=False).diff(window)


def _panel_foreign_net_ratio(panel: pd.DataFrame) -> pd.Series:
    """Per-symbol daily foreign net-buy ratio across the whole panel (unshifted).

    Reuses the same per-symbol chip primitive as ``_foreign_net_ratio`` (so the
    provenance/coercion path is identical), reassembled onto the panel index.
    """
    parts: list[pd.Series] = []
    for sym, group in panel.groupby(level="symbol", sort=False):
        gd = group.droplevel("symbol").sort_index()
        s = _foreign_net_ratio(gd)
        s = pd.concat({sym: s}, names=["symbol"]).swaplevel(0, 1)
        parts.append(s)
    out = pd.concat(parts).sort_index()
    out.index.names = ["date", "symbol"]
    return out.rename("foreign_net_ratio")


def _rolling_mean_by_symbol(values: pd.Series, window: int) -> pd.Series:
    """Per-symbol trailing mean over *window* bars (NaN warm-up)."""
    return values.groupby(level="symbol", group_keys=False).apply(
        lambda s: s.rolling(window=window, min_periods=window).mean()
    )


def peer_pct_ret_20(
    panel: pd.DataFrame, window: int = 20, min_peers: int = 5
) -> pd.Series:
    """Panel feature: percentile of ``window``-bar return within date × sector."""
    cum = _panel_cum_log_return(panel, window)
    return peer_percentile(cum, _sector_map(), min_peers=min_peers).rename(
        "peer_pct_ret_20"
    )


def peer_pct_chip_20(
    panel: pd.DataFrame, window: int = 20, min_peers: int = 5
) -> pd.Series:
    """Panel feature: peer percentile of the ``window``-smoothed foreign net-flow.

    The daily foreign net-buy ratio is noisy, so it is trailing-averaged over
    *window* bars before ranking within date × sector — a relative-accumulation
    dimension orthogonal to the per-symbol ``foreign_net_ratio`` level.
    """
    ratio = _panel_foreign_net_ratio(panel)
    smooth = _rolling_mean_by_symbol(ratio, window)
    return peer_percentile(smooth, _sector_map(), min_peers=min_peers).rename(
        "peer_pct_chip_20"
    )


def sector_rot_accel(
    panel: pd.DataFrame, window: int = 20, accel: int = 5, min_members: int = 3
) -> pd.Series:
    """Panel feature: ``accel``-bar change of the cross-sector momentum rank.

    Captures rotation *timing* (the derivative of the rank level), which the
    static ``sector_mom_rank_20`` cannot. Per-symbol diff along the time axis;
    the rank is constant within a sector so this is the sector's own Δrank.
    """
    rank = sector_momentum_rank(
        _panel_log_returns(panel), _sector_map(), window=window, min_members=min_members
    )
    return (
        rank.groupby(level="symbol", sort=False).diff(accel).rename("sector_rot_accel")
    )


def _coerce(df: pd.DataFrame, cols: tuple[str, ...]) -> pd.DataFrame:
    """Force chip columns to float (raw feathers mix in ``None`` → object dtype,
    which breaks ``pct_change`` / arithmetic in the shared chip primitives)."""
    out = df.copy()
    for c in cols:
        if c in out.columns:
            out[c] = pd.to_numeric(out[c], errors="coerce")
    return out


# Named wrappers (stable __qualname__ for the provenance hash) that coerce their
# inputs before delegating to the invest_lab chip primitives.


def _foreign_net_ratio(df: pd.DataFrame) -> pd.Series:
    cols = ("foreign_net_chg", "outstanding_shares_mn")
    return inst_net_ratio(_coerce(df, cols), who="foreign")


def _total_net_ratio(df: pd.DataFrame) -> pd.Series:
    cols = ("total_net_chg", "outstanding_shares_mn")
    return inst_net_ratio(_coerce(df, cols), who="total")


def _foreign_hold_chg_5(df: pd.DataFrame) -> pd.Series:
    return hold_ratio_chg(_coerce(df, ("foreign_hold_ratio",)), who="foreign", periods=5)


def _margin_balance_chg_5(df: pd.DataFrame) -> pd.Series:
    out = margin_balance_chg(_coerce(df, ("margin_balance",)), periods=5)
    return out.replace([np.inf, -np.inf], np.nan)  # 0-balance → inf → missing


def _passthrough(df: pd.DataFrame) -> pd.DataFrame:
    """Per-symbol feature: the already-clean chip ratios, renamed + coerced."""
    return chip_passthrough(_coerce(df, tuple(_PASSTHROUGH_COLS)), columns=_PASSTHROUGH_COLS)


def enriched_feature_spec() -> FeatureSpec:
    """Price + chip + sector features for the live single-name universe.

    Requires a chip-joined panel (``build_panel(..., require_chip=True)``).
    Column order: the price-only starter first, then chip (per-symbol), then
    sector (panel) — the order a downstream scaler freezes against.
    """
    price = default_feature_spec().features
    chip = (
        Feature("foreign_net_ratio", _foreign_net_ratio,
                ("foreign_net_chg", "outstanding_shares_mn")),
        Feature("total_net_ratio", _total_net_ratio,
                ("total_net_chg", "outstanding_shares_mn")),
        Feature("foreign_hold_chg_5", _foreign_hold_chg_5, ("foreign_hold_ratio",)),
        Feature("margin_balance_chg_5", _margin_balance_chg_5, ("margin_balance",)),
        # DataFrame result → its own column names (margin_usage / short_to_margin
        # / inst_trend_days) are kept; the Feature name is only a label here.
        Feature("chip_passthrough", _passthrough, tuple(_PASSTHROUGH_COLS)),
    )
    sector = (
        Feature("sector_rs_20", sector_rs, ("close",), {"window": 20}, kind="panel"),
        Feature(
            "sector_mom_rank_20",
            sector_mom_rank,
            ("close",),
            {"window": 20},
            kind="panel",
        ),
    )
    return FeatureSpec(features=price + chip + sector, shift=1)


def price_chip_feature_spec() -> FeatureSpec:
    """Price + chip only (the per-symbol subset of :func:`enriched_feature_spec`).

    The controlled A/B found sector features near-redundant on top of chip, so
    the finalist uses this 18-feature, purely per-symbol set — which also means
    a single-symbol ``SupervisedSignalModel.signals(df)`` can reconstruct every
    feature at adjudication time (no cross-sectional panel needed).
    """
    per_symbol = tuple(f for f in enriched_feature_spec().features if f.kind != "panel")
    return FeatureSpec(features=per_symbol, shift=1)


def sector_redo_feature_spec() -> FeatureSpec:
    """Price + chip 18 + the three redone cross-sectional sector features (M3(b)).

    The per-symbol price+chip block is the finalist's warm-up gate (a
    ``SupervisedSignalModel`` should set ``required_columns`` to those 18 so the
    new sector columns are allowed to be NaN for small peer groups — routed by
    the tree, never fillna). Column order: price+chip first, then the three new
    panel features, which is the order a downstream scaler would freeze against.
    """
    per_symbol = tuple(f for f in enriched_feature_spec().features if f.kind != "panel")
    sector_new = (
        Feature(
            "peer_pct_ret_20",
            peer_pct_ret_20,
            ("close",),
            {"window": 20, "min_peers": 5},
            kind="panel",
        ),
        Feature(
            "peer_pct_chip_20",
            peer_pct_chip_20,
            ("foreign_net_chg", "outstanding_shares_mn"),
            {"window": 20, "min_peers": 5},
            kind="panel",
        ),
        Feature(
            "sector_rot_accel",
            sector_rot_accel,
            ("close",),
            {"window": 20, "accel": 5, "min_members": 3},
            kind="panel",
        ),
    )
    return FeatureSpec(features=per_symbol + sector_new, shift=1)


__all__ = [
    "enriched_feature_spec",
    "peer_pct_chip_20",
    "peer_pct_ret_20",
    "price_chip_feature_spec",
    "sector_mom_rank",
    "sector_redo_feature_spec",
    "sector_rot_accel",
    "sector_rs",
]
