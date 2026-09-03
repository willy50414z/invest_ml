"""Point-in-time liquidity universe (R1b / MVP-L).

The frozen ``tw_long_tb_v1`` universe is ``sorted(price ∩ chip, no ETF)[:300]``
— a lexicographic truncation of ticker *strings*, i.e. a convenience sample
(codes 1101–2063, no 2330; see ``docs/07`` V-1).  This module ranks by
**liquidity** instead, and does it point-in-time: membership for calendar year
``Y`` is derived only from bars dated strictly before ``Y-01-01``, so no future
information can reach the selection.

Delisted names are deliberately **retained**.  A symbol qualifies on its
prior-year turnover and simply runs out of bars when it delists; requiring it to
survive would reintroduce exactly the survivorship bias U2 had to rule out.

This is a NEW module and adds no behaviour to the frozen path.
``feature.universe.build_universe_members()`` and ``universe/*.json`` are
untouched: nine drivers (including the booked finalist) resolve membership
through ``train.universe_input.resolve_universe()``, and changing that would
silently move every existing result.

Fail-closed, deliberately
-------------------------
A selection year with no usable prior-year bars raises rather than returning an
empty tier.  "We found nothing" and "there is nothing" are different claims, and
this project has been bitten three times by code that treated the first as the
second.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

import pandas as pd

from .panel import available_symbols, is_etf

SCHEMA = "invest_ml.pit_liquidity_universe/v1"
DEFAULT_SOURCES = ("price", "chip")

#: A symbol must trade at least this many bars in the ranking year to be
#: eligible.  Without a floor, a name that traded twice on a spike outranks
#: continuously-liquid names on mean turnover alone.
DEFAULT_MIN_BARS = 60


class PitUniverseError(RuntimeError):
    """The requested membership cannot be established from the data at hand."""


@dataclass(frozen=True)
class Tier:
    """A contiguous, 1-based, inclusive slice of the liquidity ranking."""

    name: str
    rank_lo: int
    rank_hi: int

    def __post_init__(self) -> None:
        if self.rank_lo < 1 or self.rank_hi < self.rank_lo:
            raise ValueError(f"invalid tier bounds: {self.rank_lo}..{self.rank_hi}")

    def slice_of(self, ranked: list[str]) -> list[str]:
        return ranked[self.rank_lo - 1 : self.rank_hi]


def eligible_symbols(
    *,
    data_root: str | Path | None = None,
    sources: Iterable[str] = DEFAULT_SOURCES,
    exclude_etf: bool = True,
) -> list[str]:
    """Names present in every source, ETFs dropped.  Same intersection rule as
    the frozen universe, so the two differ only in how they *rank*."""
    sources = tuple(sources)
    if not sources:
        raise ValueError("sources must be non-empty")
    common: set[str] | None = None
    for source in sources:
        present = set(available_symbols(source=source, data_root=data_root))
        common = present if common is None else (common & present)
    return sorted(s for s in (common or set()) if not (exclude_etf and is_etf(s)))


def annual_turnover(
    symbols: Iterable[str],
    *,
    data_root: str | Path | None = None,
) -> pd.DataFrame:
    """``(symbol, year) -> (adv, bars)`` from the daily ``value`` column.

    ``value`` is turnover in TWD and is a same-bar observable, so bucketing by
    calendar year introduces no look-ahead on its own; the point-in-time
    guarantee comes from :func:`members_for_year`, which only ever reads the
    year *before* the one it is selecting for.
    """
    from invest_lab.market_data.tw_stock import resolve_data_root

    root = Path(resolve_data_root(data_root)) / "price"
    rows: list[dict[str, Any]] = []
    for symbol in symbols:
        path = root / f"{symbol}.feather"
        if not path.exists():
            continue
        frame = pd.read_feather(path, columns=["date", "value"])
        if frame.empty:
            continue
        year = pd.to_datetime(frame["date"], utc=True).dt.year
        value = pd.to_numeric(frame["value"], errors="coerce")
        grouped = value.groupby(year)
        for y, adv in grouped.mean().items():
            bars = int(grouped.size().loc[y])
            if pd.isna(adv):
                continue
            rows.append(
                {"symbol": symbol, "year": int(y), "adv": float(adv), "bars": bars}
            )
    if not rows:
        raise PitUniverseError("no turnover rows built; refusing to rank on nothing")
    return pd.DataFrame(rows).set_index(["symbol", "year"]).sort_index()


def members_for_year(
    turnover: pd.DataFrame,
    year: int,
    tier: Tier,
    *,
    min_bars: int = DEFAULT_MIN_BARS,
) -> list[str]:
    """Tier membership for calendar *year*, ranked on year ``year - 1``.

    Only the prior year is read, so every bar behind this decision is dated
    before ``year-01-01``.  Ties break on ticker so the result is deterministic.
    """
    ranking_year = year - 1
    try:
        slice_ = turnover.xs(ranking_year, level="year")
    except KeyError as exc:  # pragma: no cover - exercised via test_pit_universe
        raise PitUniverseError(
            f"no turnover rows for ranking year {ranking_year}"
        ) from exc
    qualified = slice_[slice_["bars"] >= min_bars]
    if qualified.empty:
        raise PitUniverseError(
            f"no symbol cleared min_bars={min_bars} in ranking year {ranking_year}"
        )
    ordered = qualified.sort_values(
        ["adv", "symbol"], ascending=[False, True], kind="mergesort"
    )
    return tier.slice_of(list(ordered.index))


def build_tier_descriptor(
    tier: Tier,
    years: Iterable[int],
    turnover: pd.DataFrame,
    *,
    min_bars: int = DEFAULT_MIN_BARS,
    sources: Iterable[str] = DEFAULT_SOURCES,
) -> dict[str, Any]:
    """A content-addressed record of one tier's per-year membership.

    The schema is deliberately NOT ``invest_ml.universe/v1``: ``load_universe()``
    must not be able to read this, so a PIT tier can never be mistaken for the
    frozen artifact a booked verdict depends on.
    """
    membership = {
        str(year): members_for_year(turnover, year, tier, min_bars=min_bars)
        for year in sorted(years)
    }
    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "tier": tier.name,
        "rank_lo": tier.rank_lo,
        "rank_hi": tier.rank_hi,
        "min_bars": min_bars,
        "sources": list(sources),
        "ranking_rule": "mean daily price.value over calendar year (year - 1)",
        "membership": membership,
    }
    payload["members_sha256"] = _digest(payload)
    return payload


def union_members(descriptor: Mapping[str, Any]) -> list[str]:
    """Every name the tier holds in any year — the set whose frames must load."""
    out: set[str] = set()
    for names in descriptor["membership"].values():
        out.update(names)
    return sorted(out)


def _digest(payload: Mapping[str, Any]) -> str:
    material = {k: v for k, v in payload.items() if k != "members_sha256"}
    encoded = json.dumps(
        material, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


__all__ = [
    "DEFAULT_MIN_BARS",
    "DEFAULT_SOURCES",
    "PitUniverseError",
    "SCHEMA",
    "Tier",
    "annual_turnover",
    "build_tier_descriptor",
    "eligible_symbols",
    "members_for_year",
    "union_members",
]
