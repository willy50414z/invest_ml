"""Tradability sidecar / action mask (M9).

Not a feature.  This is the sidecar the env reads to blank out *illegal* actions
on a bar: a policy that learns to "buy at the limit-up lock" backtests
beautifully and fills nothing live.  It is kept out of ``X`` on purpose (§3.4 of
the RL dataset design): masks gate actions, they are not observations.

Timing / causality
------------------
Every flag reflects end-of-bar-*t* status (limit lock, disposition, liquidity
all known at *t*'s close).  Gate an order **placed at t for execution at t+1**
with ``mask.loc[t]`` — that is causal, no look-ahead.  Do NOT shift these
forward to "peek" at t+1's disposition state.

Column encodings (TW daily feathers)
-------------------------------------
- ``limit_status``: ``'+'`` closed limit-up, ``'-'`` closed limit-down, NaN
  normal.  A locked close means the next session is hard to transact at will.
- ``disposition_stock`` / ``full_delivery`` / ``attention_stock``: sparse flags,
  non-null = flagged.  處置 (disposition) forces call-auction / prepayment and
  全額交割 (full delivery) restricts the broker set → both block by default;
  注意 (attention) is informational and does NOT block.
- ``value``: turnover in thousands of NTD (千元); ``min_value`` gates illiquid
  names where slippage is unmodelable.
- ``volume``: matched shares/contracts.  ``volume <= 0``, NaN, or dirty negative
  values are reported as ``zero_volume`` and always block trading: there was no
  positive成交量 on that bar.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from invest_lab.market_data.tw_stock import (
    MissingSymbolError,
    load_short_suspension,
    short_suspension_mask,
)

PANEL_INDEX_NAMES = ("date", "symbol")

_FLAG_COLS = ("disposition_stock", "attention_stock", "full_delivery")
_LIMIT_LOCKED = frozenset({"+", "-"})


def _flagged(series: pd.Series) -> pd.Series:
    """Non-null (and non-empty-string) → True."""
    filled = series.astype("object").where(series.notna(), None)
    return filled.apply(lambda v: v is not None and str(v).strip() != "")


def tradability_mask(
    panel: pd.DataFrame,
    *,
    min_value: float | None = None,
    block_full_delivery: bool = True,
) -> pd.DataFrame:
    """Per-bar tradability flags + an overall ``tradable`` gate.

    Parameters
    ----------
    min_value:
        Minimum turnover in 千元 to count as liquid; ``None`` disables the
        liquidity gate (the unit is dataset-specific, so there is no safe
        hard-coded default — set it explicitly for your universe).
    block_full_delivery:
        Treat 全額交割 as untradable (default).  Set ``False`` if the strategy
        can post the prepayment.

    Returns
    -------
    pd.DataFrame
        ``(date, symbol)`` boolean frame: ``limit_locked``, ``is_disposition``,
        ``is_attention``, ``is_full_delivery``, ``illiquid``, ``zero_volume``,
        and ``tradable`` (the AND of "not blocked by any hard condition").
        ``is_attention`` is reported but excluded from ``tradable`` — attention
        names trade normally.

    Notes
    -----
    ``volume`` is required and missing it raises.  This is intentionally louder
    than optional sidecar flags such as ``limit_status`` or
    ``disposition_stock``: those columns add protection when present, but
    ``zero_volume`` is an unconditional hard gate.  Silently treating a missing
    ``volume`` column as "all tradable" would preserve the Q-6 failure mode
    (suspended zero-volume bars becoming fake low-risk entries).  ``volume`` is
    also a core OHLCV column on the production ``load_joined`` /
    ``load_universe_frames`` paths, so missing it is a fixture/schema error, and
    failing closed follows the repo's current direction away from silent
    degradation.

    The flag is named ``zero_volume`` for diagnostics, but its definition is
    "not positive volume": literal zero, NaN, and negative dirty values all block.
    """
    if list(panel.index.names) != list(PANEL_INDEX_NAMES):
        raise ValueError(
            f"tradability_mask expects a {PANEL_INDEX_NAMES} MultiIndex panel"
        )
    if "volume" not in panel.columns:
        raise ValueError(
            "tradability_mask requires a 'volume' column: the zero-volume gate "
            "is unconditional and cannot degrade silently (see Q-6)."
        )

    idx = panel.index
    if "limit_status" in panel.columns:
        limit_locked = panel["limit_status"].isin(_LIMIT_LOCKED)
    else:
        limit_locked = pd.Series(False, index=idx)

    flags: dict[str, pd.Series] = {}
    for col in _FLAG_COLS:
        key = {
            "disposition_stock": "is_disposition",
            "attention_stock": "is_attention",
            "full_delivery": "is_full_delivery",
        }[col]
        flags[key] = _flagged(panel[col]) if col in panel.columns else pd.Series(
            False, index=idx
        )

    if min_value is not None and "value" in panel.columns:
        illiquid = panel["value"] < min_value
    else:
        illiquid = pd.Series(False, index=idx)

    volume = pd.to_numeric(panel["volume"], errors="coerce")
    zero_volume = ~(volume > 0)

    blocked = limit_locked | flags["is_disposition"] | illiquid | zero_volume
    if block_full_delivery:
        blocked = blocked | flags["is_full_delivery"]

    out = pd.DataFrame(
        {
            "limit_locked": limit_locked,
            "is_disposition": flags["is_disposition"],
            "is_attention": flags["is_attention"],
            "is_full_delivery": flags["is_full_delivery"],
            "illiquid": illiquid,
            "zero_volume": zero_volume,
            "tradable": ~blocked,
        },
        index=idx,
    )
    return out.astype(bool)


def short_tradability_mask(
    panel: pd.DataFrame,
    *,
    min_value: float | None = None,
    block_full_delivery: bool = True,
) -> pd.DataFrame:
    """Short-side tradability sidecar (B2 (a)).

    Shorting a TW name is NOT the mirror of going long — extra frictions gate it.
    This starts from the long :func:`tradability_mask` floor (limit-lock,
    disposition, full-delivery, liquidity all block a short too) and adds the
    short-specific constraints the daily data *can* speak to:

    - ``no_short_credit``: the name carries no 融券 (margin-short) balance/quota
      (``short_balance``/``short_balance_amt`` NaN) → it is effectively outside
      the borrow system, so it cannot be shorted via the retail margin route.
      A positive/zero-but-present balance means the name IS in the 融券 system.
    - ``is_short_suspended`` / ``short_suspension_verified``: forced-cover
      suspension windows (rights/dividend, AGM book-closure) expanded from the
      ``short_suspended`` sidecar column.  These periods are scheduled ahead and
      are therefore known at bar *t* without shifting.  Missing suspension data
      is reported as unverified and fails closed.

    What the daily data CANNOT gate — surfaced as caveats, never silently assumed
    tradable (see ``notes/.../short-tradability-notes.md``):

    - **平盤下不得放空 (uptick rule)**: a per-security intraday regulatory state,
      not derivable from daily bars.  Historically blocked most names below the
      prior close — a real, unmodelled short constraint.
    - **借券成本 / 券源稀缺**: borrow fees and hard-to-borrow scarcity are not in
      the data and are NOT in the flat 0.5% cost → any short ``net@0.5%`` is an
      OPTIMISTIC lower bound.

    Timing is causal exactly as the long mask: every flag is end-of-bar-*t*
    status; gate a t→t+1 order with ``mask.loc[t]`` — do NOT shift forward.

    Returns the long flags plus ``short_credit_verified``, ``no_short_credit``,
    ``short_suspension_verified``, ``is_short_suspended``, and
    ``short_tradable`` (the long ``tradable`` AND has verified short credit AND
    verified not suspended).
    """
    base = tradability_mask(
        panel,
        min_value=min_value,
        block_full_delivery=block_full_delivery,
    )

    idx = panel.index
    # Eligibility proxy: the name is in the 融券 system if it carries a
    # short-balance row at all (a *present* balance, even zero — zero means
    # "eligible, no current short interest", still shortable).  NaN means outside
    # the margin/short system → not shortable via the retail route.
    # ``short_usage_ratio`` (balance / quota) is a fallback signal that a quota
    # exists.
    credit_col = next(
        (
            c
            for c in ("short_balance", "short_balance_amt", "short_usage_ratio")
            if c in panel.columns
        ),
        None,
    )
    if credit_col is not None:
        bal = pd.to_numeric(panel[credit_col], errors="coerce")
        no_short_credit = bal.isna()
        short_credit_verified = pd.Series(True, index=idx)
    else:
        # No 融券 columns at all → cannot assert credit, so fail closed through
        # ``short_credit_verified`` without conflating that with observed
        # ``no_short_credit`` rows.
        no_short_credit = pd.Series(False, index=idx)
        short_credit_verified = pd.Series(False, index=idx)

    if "short_suspended" in panel.columns:
        short_suspended = panel["short_suspended"].astype("boolean")
        short_suspension_verified = short_suspended.notna()
        is_short_suspended = short_suspended.fillna(False).astype(bool)
    else:
        short_suspension_verified = pd.Series(False, index=idx)
        is_short_suspended = pd.Series(False, index=idx)

    out = base.copy()
    out["short_credit_verified"] = short_credit_verified.astype(bool)
    out["no_short_credit"] = no_short_credit.astype(bool)
    out["short_suspension_verified"] = short_suspension_verified.astype(bool)
    out["is_short_suspended"] = is_short_suspended.astype(bool)
    out["short_tradable"] = (
        base["tradable"]
        & short_credit_verified
        & ~no_short_credit.reindex(idx).fillna(True)
        & short_suspension_verified
        & ~is_short_suspended
    ).astype(bool)
    return out


def attach_short_suspension(
    panel: pd.DataFrame,
    *,
    data_root: str | Path | None = None,
) -> pd.DataFrame:
    """Attach nullable ``short_suspended`` sidecar flags to a price/chip panel.

    The returned frame is a copy of ``panel`` with ``short_suspended`` using
    pandas' nullable boolean dtype:

    - ``True``: this bar is inside a known forced-cover suspension interval.
    - ``False``: suspension data exists for the symbol and this bar is outside
      all known intervals.
    - ``pd.NA``: no short-suspension source file exists for the symbol, so this
      axis is unverified and :func:`short_tradability_mask` will fail closed.

    Suspension intervals are scheduled ahead of time, so the expanded flag is
    the bar-*t* state and is not shifted.
    """
    if list(panel.index.names) != list(PANEL_INDEX_NAMES):
        raise ValueError(
            f"attach_short_suspension expects a {PANEL_INDEX_NAMES} "
            "MultiIndex panel"
        )

    short_suspended = pd.Series(pd.NA, index=panel.index, dtype="boolean")
    for symbol, group in panel.groupby(level="symbol", sort=False):
        price_index = pd.DatetimeIndex(group.index.get_level_values("date"))
        try:
            periods = load_short_suspension(str(symbol), data_root=data_root)
        except MissingSymbolError:
            continue
        mask = short_suspension_mask(periods, price_index)
        short_suspended.loc[group.index] = pd.array(mask.to_numpy(), dtype="boolean")

    out = panel.copy()
    out["short_suspended"] = short_suspended
    return out


__all__ = [
    "attach_short_suspension",
    "tradability_mask",
    "short_tradability_mask",
]
