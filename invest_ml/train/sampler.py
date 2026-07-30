"""Panel episode sampler (T3) — cross-symbol episodes for panel RL.

A single TW name has ~5000 daily bars — far below what an RL policy needs to
generalise (§6.2).  So the policy is shared across the whole universe and trained
on episodes drawn from all 2303 symbols × 20 years.  This sampler turns a
``(date, symbol)`` panel into those episodes: pick a symbol, pick a contiguous
window of its usable bars, hand back a slice ready to become a
:class:`~invest_ml.train.env.TradingEnv`.

Usable bars
-----------
A bar is usable when every feature is finite AND the fill price is finite/positive
(a NaN observation is rejected by the env).  Because feature warm-up produces a
leading NaN block, each symbol's usable bars are taken as its **longest
contiguous valid run** — so an episode never silently splices a return across a
data hole.

生死線
------
The sampler samples whatever panel it is given; it does NOT know about splits.
Pass the **train (or select) segment only** — never the hold-out.  Cut the panel
with ``feature.split.split_train_select_holdout`` first.

Survivorship (§6.5): panel RL amplifies survivorship bias — a policy learns "how
to trade names that survived".  Include delisted symbols in the panel if you have
them; the sampler weights by available windows and will draw from them.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .cost import TwCostModel
from .env import TradingEnv

PANEL_INDEX_NAMES = ("date", "symbol")


class SamplerError(ValueError):
    """A panel or configuration that cannot yield episodes.  Fail-closed."""


@dataclass(frozen=True)
class Episode:
    """One sampled ``(symbol, window)`` slice, ready to build an env."""

    symbol: str
    features: pd.DataFrame  # DatetimeIndex, no NaN
    fill_price: pd.Series
    tradable: pd.Series

    @property
    def start(self) -> pd.Timestamp:
        return self.features.index[0]

    @property
    def end(self) -> pd.Timestamp:
        return self.features.index[-1]

    def __len__(self) -> int:
        return len(self.features)

    def make_env(self, cost_model: TwCostModel, **env_kwargs) -> TradingEnv:
        return TradingEnv(
            self.features, self.fill_price, self.tradable, cost_model, **env_kwargs
        )


def _longest_true_run(mask: np.ndarray) -> tuple[int, int]:
    """``(start, end_exclusive)`` of the longest contiguous True run (empty → (0, 0))."""
    best_len = best_start = 0
    run_start = None
    for i, ok in enumerate(mask):
        if ok:
            if run_start is None:
                run_start = i
            run_len = i - run_start + 1
            if run_len > best_len:
                best_len, best_start = run_len, run_start
        else:
            run_start = None
    return best_start, best_start + best_len


@dataclass(frozen=True)
class _SymbolData:
    features: pd.DataFrame
    fill_price: pd.Series
    tradable: pd.Series


class PanelEpisodeSampler:
    """Draw fixed- or variable-length episodes from a multi-symbol panel.

    Parameters
    ----------
    x:
        ``(date, symbol)`` feature panel (already built; scaled if desired).
    fill_price, tradable:
        ``(date, symbol)`` Series aligned to *x* — execution price
        (``next_open_ref``) and the M9 tradability gate.
    episode_length:
        Bars per episode: an ``int`` (fixed) or an ``(lo, hi)`` inclusive range
        sampled per episode.  Minimum 2 (an env needs one forward return).
    min_length:
        Minimum usable bars for a symbol to be eligible; defaults to the fixed
        length or ``lo``.
    feature_columns:
        Subset/order of feature columns; default all, in panel order.
    weighting:
        ``"by_windows"`` (default) draws a symbol ∝ its number of valid start
        positions (uniform over all possible episodes); ``"uniform"`` gives every
        eligible symbol equal weight; ``"by_bars"`` weights by usable-bar count.
    seed:
        Seeds the internal RNG for reproducible sampling.
    """

    def __init__(
        self,
        x: pd.DataFrame,
        fill_price: pd.Series,
        tradable: pd.Series,
        *,
        episode_length: int | tuple[int, int],
        min_length: int | None = None,
        feature_columns: list[str] | None = None,
        weighting: str = "by_windows",
        seed: int = 0,
    ) -> None:
        if list(x.index.names) != list(PANEL_INDEX_NAMES):
            raise SamplerError(
                f"x must be a {PANEL_INDEX_NAMES} MultiIndex panel"
            )
        if weighting not in ("by_windows", "uniform", "by_bars"):
            raise SamplerError(f"unknown weighting {weighting!r}")
        if isinstance(episode_length, tuple):
            lo, hi = episode_length
            if not (2 <= lo <= hi):
                raise SamplerError(
                    f"episode_length range must be 2 <= lo <= hi, got {episode_length}"
                )
        else:
            if episode_length < 2:
                raise SamplerError(
                    f"episode_length must be >= 2, got {episode_length}"
                )
            lo = hi = episode_length
        self._lo, self._hi = lo, hi
        self._fixed = lo == hi
        self._min_length = min_length if min_length is not None else lo
        if self._min_length < lo:
            raise SamplerError(
                f"min_length {self._min_length} < shortest episode {lo}"
            )
        self._cols = list(feature_columns or x.columns)
        self._weighting = weighting
        self._rng = np.random.default_rng(seed)

        missing = [c for c in self._cols if c not in x.columns]
        if missing:
            raise SamplerError(f"feature_columns not in x: {missing}")

        self._by_symbol = self._prepare(x, fill_price, tradable)
        if not self._by_symbol:
            raise SamplerError(
                f"no symbol has >= {self._min_length} contiguous usable bars — "
                "check warm-up pruning and the fill/tradable alignment"
            )
        self._symbols = list(self._by_symbol)
        self._weights = self._symbol_weights()

    # ── build ─────────────────────────────────────────────────────────────

    def _prepare(
        self, x: pd.DataFrame, fill_price: pd.Series, tradable: pd.Series
    ) -> dict[str, _SymbolData]:
        out: dict[str, _SymbolData] = {}
        for sym, group in x.groupby(level="symbol", sort=False):
            feats = group.droplevel("symbol")[self._cols].sort_index()
            fill = fill_price.xs(sym, level="symbol").reindex(feats.index)
            trad = tradable.xs(sym, level="symbol").reindex(feats.index)

            finite_fill = fill.to_numpy(dtype="float64")
            usable = (
                feats.notna().all(axis=1).to_numpy()
                & np.isfinite(finite_fill)
                & (finite_fill > 0)
            )
            start, end = _longest_true_run(usable)
            if end - start < self._min_length:
                continue
            idx = feats.index[start:end]
            out[str(sym)] = _SymbolData(
                features=feats.loc[idx],
                fill_price=fill.loc[idx].astype(float),
                tradable=trad.loc[idx].fillna(False).astype(bool),
            )
        return out

    def _symbol_weights(self) -> np.ndarray:
        if self._weighting == "uniform":
            w = np.ones(len(self._symbols))
        elif self._weighting == "by_bars":
            w = np.array([len(self._by_symbol[s].features) for s in self._symbols])
        else:  # by_windows — number of valid starts at the shortest length
            w = np.array(
                [
                    len(self._by_symbol[s].features) - self._lo + 1
                    for s in self._symbols
                ]
            )
        return w / w.sum()

    # ── sample ────────────────────────────────────────────────────────────

    @property
    def eligible_symbols(self) -> list[str]:
        return list(self._symbols)

    @property
    def n_eligible(self) -> int:
        return len(self._symbols)

    def stats(self) -> dict[str, float]:
        lengths = np.array([len(d.features) for d in self._by_symbol.values()])
        return {
            "n_eligible": int(len(lengths)),
            "total_usable_bars": int(lengths.sum()),
            "min_bars": int(lengths.min()),
            "median_bars": float(np.median(lengths)),
            "max_bars": int(lengths.max()),
        }

    def sample(self, rng: np.random.Generator | None = None) -> Episode:
        rng = rng or self._rng
        sym = str(rng.choice(self._symbols, p=self._weights))
        data = self._by_symbol[sym]
        n = len(data.features)
        length = self._lo if self._fixed else int(rng.integers(self._lo, min(self._hi, n) + 1))
        start = int(rng.integers(0, n - length + 1))
        sl = slice(start, start + length)
        return Episode(
            symbol=sym,
            features=data.features.iloc[sl],
            fill_price=data.fill_price.iloc[sl],
            tradable=data.tradable.iloc[sl],
        )

    def sample_env(
        self, cost_model: TwCostModel, *, rng: np.random.Generator | None = None, **env_kwargs
    ) -> TradingEnv:
        return self.sample(rng).make_env(cost_model, **env_kwargs)

    def episodes(
        self, n: int, rng: np.random.Generator | None = None
    ) -> Iterator[Episode]:
        for _ in range(n):
            yield self.sample(rng)


__all__ = ["Episode", "PanelEpisodeSampler", "SamplerError"]
