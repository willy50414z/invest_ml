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
"""

from __future__ import annotations

import pandas as pd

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
        ``is_attention``, ``is_full_delivery``, ``illiquid``, and ``tradable``
        (the AND of "not blocked by any hard condition").  ``is_attention`` is
        reported but excluded from ``tradable`` — attention names trade normally.
    """
    if list(panel.index.names) != list(PANEL_INDEX_NAMES):
        raise ValueError(
            f"tradability_mask expects a {PANEL_INDEX_NAMES} MultiIndex panel"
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

    blocked = limit_locked | flags["is_disposition"] | illiquid
    if block_full_delivery:
        blocked = blocked | flags["is_full_delivery"]

    out = pd.DataFrame(
        {
            "limit_locked": limit_locked,
            "is_disposition": flags["is_disposition"],
            "is_attention": flags["is_attention"],
            "is_full_delivery": flags["is_full_delivery"],
            "illiquid": illiquid,
            "tradable": ~blocked,
        },
        index=idx,
    )
    return out.astype(bool)


__all__ = ["tradability_mask"]
