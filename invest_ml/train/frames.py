"""Load a frozen universe into per-symbol frames, fail-closed (C1-3).

Every pooled driver used to inline the same loop::

    for sym in universe:
        try:
            df = load_joined(sym, require_chip=True)
        except Exception:
            continue
        ...

which is fail-*open*: a wrong data root, a corrupt feather, or a loader bug
silently shrinks the pooled universe and the run still prints a p-value.  A
verdict pooled over 250 of a nominal 300 names is a different experiment — the
matched-N null, the coverage, and the p-value all move — and nothing said so.

This module makes the shrink explicit and separates the two reasons a name can
be absent:

``missing``
    The loader raised :class:`DataGapError` (no feather, bad schema, price gap).
    A **data failure** — fatal for anything whose number gets reported.
``out_of_window``
    The symbol loaded fine but has too few bars inside the requested window —
    e.g. a name delisted before the hold-out starts.  **Legitimate**, and part
    of what "31 of the 300 are delisted" means; recorded and reported, never
    silently dropped.

Anything that is not a ``DataGapError`` propagates: an unexpected exception is a
bug, not a coverage fact.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Collection, Iterable

import pandas as pd

from invest_lab.market_data.tw_stock import DataGapError


class UniverseCoverageError(RuntimeError):
    """The loaded frames do not cover the frozen universe.  Fail-closed."""


@dataclass(frozen=True)
class FrameLoad:
    """Frames for a universe plus a full account of who is not in them."""

    frames: dict[str, pd.DataFrame]
    universe: list[str]
    missing: dict[str, str] = field(default_factory=dict)
    out_of_window: dict[str, int] = field(default_factory=dict)

    @property
    def n_loaded(self) -> int:
        return len(self.frames)

    def summary(self) -> str:
        return (
            f"frames {self.n_loaded}/{len(self.universe)}  "
            f"out_of_window={len(self.out_of_window)}  missing={len(self.missing)}"
        )

    def require_complete(
        self, *, allow_missing: Collection[str] = (), context: str = ""
    ) -> "FrameLoad":
        """Raise unless every universe member either loaded or is excused.

        ``out_of_window`` names are always excused (they are a property of the
        window, not of the data); ``missing`` names must be listed explicitly in
        *allow_missing* — an allowlist someone had to write down — or this
        raises :class:`UniverseCoverageError`.  Returns ``self`` so it can be
        chained onto the load.
        """
        unexcused = {s: r for s, r in self.missing.items() if s not in allow_missing}
        if unexcused:
            head = ", ".join(f"{s}: {r}" for s, r in list(unexcused.items())[:5])
            more = f" (+{len(unexcused) - 5} more)" if len(unexcused) > 5 else ""
            where = f" [{context}]" if context else ""
            raise UniverseCoverageError(
                f"{len(unexcused)} of {len(self.universe)} universe members failed "
                f"to load{where} — the pooled universe would silently shrink to "
                f"{self.n_loaded}. Fix the data or pass an explicit allowlist. "
                f"{head}{more}"
            )
        return self


def load_universe_frames(
    universe: Iterable[str],
    load_window: tuple[str, str] | None = None,
    *,
    require_chip: bool = True,
    min_bars: int = 50,
    data_root: str | Path | None = None,
    loader: Callable[..., pd.DataFrame] | None = None,
) -> FrameLoad:
    """Load each universe member, clipped to *load_window*, accounting for gaps.

    *load_window* is ``(start, end)`` as half-open UTC timestamps (the data-load
    span: adjudication range + feature warm-up + horizon tail).  A symbol with
    ``<= min_bars`` bars inside it lands in ``out_of_window`` rather than in the
    pooled frames — too short to build features on, and for a delisted name that
    is the honest answer, not an error.
    """
    load = loader
    if load is None:  # imported lazily: keeps the module importable without data
        from invest_lab.market_data.tw_stock import load_joined as load

    members = list(universe)
    lo = pd.Timestamp(load_window[0], tz="UTC") if load_window else None
    hi = pd.Timestamp(load_window[1], tz="UTC") if load_window else None

    frames: dict[str, pd.DataFrame] = {}
    missing: dict[str, str] = {}
    out_of_window: dict[str, int] = {}
    for sym in members:
        try:
            df = load(sym, require_chip=require_chip, data_root=data_root)
        except DataGapError as exc:  # a data fact; anything else is a bug
            missing[sym] = str(exc)
            continue
        if lo is not None:
            df = df[(df.index >= lo) & (df.index < hi)]
        if len(df) <= min_bars:
            out_of_window[sym] = int(len(df))
            continue
        frames[sym] = df

    return FrameLoad(
        frames=frames, universe=members, missing=missing, out_of_window=out_of_window
    )


__all__ = ["FrameLoad", "UniverseCoverageError", "load_universe_frames"]
