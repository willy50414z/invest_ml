"""Raw ``(date, symbol)`` panel assembly (P0.6).

Thin ML-side wrapper over ``invest_lab.market_data.tw_stock.load_panel``: turns
the long per-symbol frames into the MultiIndex wide table every downstream
feature builder consumes.  Deliberately does NO feature work — no shifting, no
normalization, no derived columns.  This is the raw substrate; leakage
discipline starts one layer up in ``build_features``.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from invest_lab.market_data.tw_stock import CHIP_START, load_panel

PANEL_INDEX_NAMES = ("date", "symbol")

# 00xxxx tickers are ETFs / ETNs: their return-generating process is a basket
# rebalance, not a company, so they do not belong in a single-name model's
# universe unless the caller explicitly asks for them.
_ETF_PREFIX = "00"


def is_etf(symbol: str) -> bool:
    """TW ETF/ETN ticker heuristic (leading ``00``, e.g. 0050, 00631L)."""
    return symbol.startswith(_ETF_PREFIX)


def build_panel(
    symbols: list[str],
    *,
    start: str | None = None,
    end: str | None = None,
    require_chip: bool = True,
    exclude_etf: bool = True,
    on_gap: str = "log",
    data_root: str | Path | None = None,
) -> pd.DataFrame:
    """Build the raw ``(date, symbol)`` MultiIndex panel.

    Parameters
    ----------
    symbols:
        Tickers to load.  Missing files raise ``MissingSymbolError`` from the
        loader — a silently-absent symbol would quietly shrink the universe.
    require_chip:
        Clip to :data:`CHIP_START` (2008-01-02) and join the chip columns.
        ``False`` keeps the full 2006-forward price history with no chip.
    exclude_etf:
        Drop ``00``-prefixed tickers (default).  See :func:`is_etf`.
    on_gap:
        Forwarded to the loader; defaults to ``"log"`` so one symbol's ETL hole
        does not abort a bulk panel build.  Surface gaps with
        ``invest_ml.feature.audit.data_quality_report`` instead.

    Returns
    -------
    pd.DataFrame
        Sorted MultiIndex ``(date, symbol)`` frame.  The redundant ``symbol``
        column is folded into the index.
    """
    wanted = [s for s in symbols if not (exclude_etf and is_etf(s))]
    if not wanted:
        return pd.DataFrame()

    long = load_panel(
        wanted,
        start=start,
        end=end,
        require_chip=require_chip,
        on_gap=on_gap,
        data_root=data_root,
    )
    if long.empty:
        return long

    panel = long.set_index("symbol", append=True)
    panel.index.names = list(PANEL_INDEX_NAMES)
    return panel.sort_index()


def available_symbols(
    *, source: str = "price", data_root: str | Path | None = None
) -> list[str]:
    """Every ticker with an ingested feather for *source*, sorted.

    Convenience for universe construction; pair with ``exclude_etf`` in
    :func:`build_panel` rather than filtering here.
    """
    from invest_lab.market_data.tw_stock import resolve_data_root

    root = resolve_data_root(data_root) / source
    return sorted(p.stem for p in root.glob("*.feather"))


__all__ = [
    "CHIP_START",
    "PANEL_INDEX_NAMES",
    "available_symbols",
    "build_panel",
    "is_etf",
]
