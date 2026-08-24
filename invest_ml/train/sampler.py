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
(a NaN observation is rejected by the env).  Feature warm-up produces a leading
NaN block, but later NaN/data-hole blocks can split a symbol into multiple usable
runs.  The sampler keeps **every** run with at least ``min_length`` bars instead
of only the longest one, so a shorter terminal run can still expose a delisted
symbol's final close to the RL env (Q-6).  Runs are additionally cut at any
impossible single-bar price jump (``max_bar_return``), so an episode never
silently splices a return across a data hole, whether the hole is a NaN block or
an absent-day gap (``build_panel`` uses ``on_gap="log"``, which simply drops gap
days — e.g. the 2013 price hole — leaving the neighbouring bars positionally
adjacent).

``tradable`` is deliberately NOT part of the usable-run definition.  Usability
controls episode/window boundaries; tradability controls whether the agent may
change position on a bar.  Mixing them would cut suspended zero-volume tails out
of the episode and lose the last-close settlement path Q-6 needs.

生死線
------
The sampler samples whatever panel it is given.  Pass the **train (or select)
segment only** — never the hold-out — by cutting the panel with
``feature.split.split_train_select_holdout`` first.  As a structural backstop,
also pass ``valid_range=(train_lo, train_hi)``: bars outside it become ineligible,
so an episode can never be drawn from the hold-out even if it leaks into the panel
(this sampler is the one place the split is otherwise the caller's responsibility).

Survivorship (§6.5): panel RL amplifies survivorship bias — a policy learns "how
to trade names that survived".  Include delisted symbols in the panel if you have
them; the sampler weights by available windows and will draw from them.
"""

from __future__ import annotations

import warnings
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


@dataclass(frozen=True)
class SegmentInfo:
    """One prepared usable run — public introspection for tests and probes."""

    symbol: str
    seg_idx: int
    start: pd.Timestamp
    end: pd.Timestamp
    n_bars: int
    n_starts: int


def _true_runs(
    mask: np.ndarray, cut: np.ndarray | None = None
) -> list[tuple[int, int]]:
    """All ``(start, end_exclusive)`` contiguous True runs.

    ``cut[i] = True`` forces a new run to *start* at ``i`` even when ``i`` and
    ``i-1`` are both usable — used to break a run across a data hole (a price
    jump / spliced calendar gap) without discarding the post-hole bar itself.
    """
    runs: list[tuple[int, int]] = []
    run_start: int | None = None
    for i, ok in enumerate(mask):
        if ok:
            if run_start is None:
                run_start = i
            elif cut is not None and cut[i]:
                runs.append((run_start, i))
                run_start = i
        else:
            if run_start is not None:
                runs.append((run_start, i))
            run_start = None
    if run_start is not None:
        runs.append((run_start, len(mask)))
    return runs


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
        ``(date, symbol)`` Series aligned to *x* — execution price (``close`` for
        the verdict-aligned close-to-close reward; see
        :class:`~invest_ml.train.policy_mask.PolicyToMask`) and the M9
        tradability gate.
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
        With multiple segments per symbol, sampling is two-stage: first choose a
        symbol, then choose one of its segments.  ``by_windows`` uses
        ``sum(n_starts)`` at the symbol layer and ``n_starts`` inside a symbol;
        ``by_bars`` uses ``sum(n_bars)`` and ``n_bars``; ``uniform`` is symbol
        equal-weight and then uses ``n_starts`` inside the symbol.  Uniform is
        intentionally not segment equal-weight, so splitting one symbol into many
        fragments does not make that symbol more important.
    valid_range:
        ``(lo, hi)`` inclusive date bounds (生死線 guard).  When set, only bars
        within ``[lo, hi]`` are eligible, so an episode can NEVER be drawn from
        outside the segment — pass the **train (or select) range** here as a
        structural fail-closed backstop even if the panel accidentally carries
        hold-out bars.  ``None`` (default) trusts the caller to have pre-cut the
        panel with ``feature.split.split_train_select_holdout``.
    max_bar_return:
        Break a symbol's usable run at any single-bar ``fill_price`` return whose
        magnitude exceeds this (default ``0.25``).  A real TW session cannot move
        more than the daily price limit (≤10%), so a larger jump is a data hole —
        an absent-day splice (``build_panel`` uses ``on_gap="log"``, dropping gap
        days) or an ETL artifact — and booking its fabricated return would poison
        training.  ``None`` disables the guard.  This complements the NaN-hole
        handling so an episode never silently splices a return across ANY hole.
    assume_survivorship_ok:
        Panel RL amplifies survivorship bias — a shared policy learns "how to
        trade names that survived" (§6.5).  Unless the panel includes delisted
        symbols, the learned behaviour (and any later verdict) overstates live
        performance.  This is a data-quality caveat, not a leak: the matched-N
        null draws from the SAME universe, so FDR integrity is preserved.  Left
        ``False`` (default) the sampler emits a ``UserWarning`` so the assumption
        is never silent; pass ``True`` to acknowledge it and suppress the warning.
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
        valid_range: tuple[str, str] | None = None,
        max_bar_return: float | None = 0.25,
        assume_survivorship_ok: bool = False,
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
        if max_bar_return is not None and max_bar_return <= 0:
            raise SamplerError(f"max_bar_return must be > 0 or None, got {max_bar_return}")
        self._max_bar_return = max_bar_return
        self._range = self._range_bounds(x.index.get_level_values("date"), valid_range)
        self._rng = np.random.default_rng(seed)

        missing = [c for c in self._cols if c not in x.columns]
        if missing:
            raise SamplerError(f"feature_columns not in x: {missing}")

        self._segments, self._segments_by_symbol = self._prepare(x, fill_price, tradable)
        if not self._segments:
            hint = "" if self._range is None else " within valid_range"
            raise SamplerError(
                f"no symbol has >= {self._min_length} contiguous usable bars"
                f"{hint} — check warm-up pruning, the fill/tradable alignment, "
                "and any valid_range / max_bar_return that further restricts bars"
            )
        self._symbols = list(self._segments_by_symbol)
        self._weights = self._symbol_weights()
        self._seg_weights = self._segment_weights()
        if not assume_survivorship_ok:
            warnings.warn(
                f"PanelEpisodeSampler drew {len(self._symbols)} symbols: panel RL "
                "amplifies survivorship bias unless delisted names are included "
                "(§6.5). Include delisted symbols, or pass "
                "assume_survivorship_ok=True to acknowledge and silence this.",
                UserWarning,
                stacklevel=2,
            )

    # ── build ─────────────────────────────────────────────────────────────

    @staticmethod
    def _range_bounds(
        index: pd.Index, valid_range: tuple[str, str] | None
    ) -> tuple[pd.Timestamp, pd.Timestamp] | None:
        """Normalise ``valid_range`` to ``(lo, hi_exclusive)`` matching *index* tz.

        ``hi`` is treated as an inclusive end-of-day, so the returned upper bound
        is exclusive at ``hi + 1 day`` (same convention as the split ranges).
        """
        if valid_range is None:
            return None
        tz = getattr(index, "tz", None)
        lo = pd.Timestamp(valid_range[0])
        hi = pd.Timestamp(valid_range[1])
        if tz is not None:
            lo = lo.tz_localize(tz) if lo.tz is None else lo.tz_convert(tz)
            hi = hi.tz_localize(tz) if hi.tz is None else hi.tz_convert(tz)
        return lo, hi + pd.Timedelta("1D")

    def _prepare(
        self, x: pd.DataFrame, fill_price: pd.Series, tradable: pd.Series
    ) -> tuple[dict[tuple[str, int], _SymbolData], dict[str, list[tuple[str, int]]]]:
        segments: dict[tuple[str, int], _SymbolData] = {}
        by_symbol: dict[str, list[tuple[str, int]]] = {}
        for sym, group in x.groupby(level="symbol", sort=False):
            sym_str = str(sym)
            feats = group.droplevel("symbol")[self._cols].sort_index()
            fill = fill_price.xs(sym, level="symbol").reindex(feats.index)
            trad = tradable.xs(sym, level="symbol").reindex(feats.index)

            finite_fill = fill.to_numpy(dtype="float64")
            usable = (
                feats.notna().all(axis=1).to_numpy()
                & np.isfinite(finite_fill)
                & (finite_fill > 0)
            )
            # 生死線 guard: keep only bars inside the allowed segment.
            if self._range is not None:
                lo, hi = self._range
                usable &= np.asarray(feats.index >= lo) & np.asarray(feats.index < hi)
            # Data-hole guard: cut the run at an impossible single-bar jump so an
            # episode never books a fabricated return across a spliced gap.
            cut = None
            if self._max_bar_return is not None:
                with np.errstate(divide="ignore", invalid="ignore"):
                    ratio = finite_fill[1:] / finite_fill[:-1]
                cut = np.zeros(len(usable), dtype=bool)
                cut[1:] = np.isfinite(ratio) & (np.abs(ratio - 1.0) > self._max_bar_return)
            seg_idx = 0
            for start, end in _true_runs(usable, cut):
                if end - start < self._min_length:
                    continue
                idx = feats.index[start:end]
                key = (sym_str, seg_idx)
                segments[key] = _SymbolData(
                    features=feats.loc[idx],
                    fill_price=fill.loc[idx].astype(float),
                    tradable=trad.loc[idx].fillna(False).astype(bool),
                )
                by_symbol.setdefault(sym_str, []).append(key)
                seg_idx += 1
        return segments, by_symbol

    def _symbol_weights(self) -> np.ndarray:
        if self._weighting == "uniform":
            w = np.ones(len(self._symbols))
        elif self._weighting == "by_bars":
            w = np.array(
                [
                    sum(len(self._segments[k].features) for k in self._segments_by_symbol[s])
                    for s in self._symbols
                ],
                dtype=float,
            )
        else:  # by_windows — number of valid starts at the shortest length
            w = np.array(
                [
                    sum(
                        len(self._segments[k].features) - self._lo + 1
                        for k in self._segments_by_symbol[s]
                    )
                    for s in self._symbols
                ],
                dtype=float,
            )
        return w / w.sum()

    def _segment_weights(self) -> dict[str, np.ndarray]:
        out: dict[str, np.ndarray] = {}
        for sym, keys in self._segments_by_symbol.items():
            if self._weighting == "by_bars":
                w = np.array([len(self._segments[k].features) for k in keys], dtype=float)
            else:
                w = np.array(
                    [len(self._segments[k].features) - self._lo + 1 for k in keys],
                    dtype=float,
                )
            out[sym] = w / w.sum()
        return out

    # ── sample ────────────────────────────────────────────────────────────

    @property
    def eligible_symbols(self) -> list[str]:
        return list(self._symbols)

    @property
    def n_eligible(self) -> int:
        return len(self._symbols)

    def stats(self) -> dict[str, float]:
        lengths = np.array([len(d.features) for d in self._segments.values()])
        return {
            "n_eligible": int(len(self._symbols)),
            "n_segments": int(len(lengths)),
            "total_usable_bars": int(lengths.sum()),
            "min_bars": int(lengths.min()),
            "median_bars": float(np.median(lengths)),
            "max_bars": int(lengths.max()),
        }

    def segments(self) -> list[SegmentInfo]:
        """Prepared usable segments, sorted by ``(symbol, seg_idx)``."""
        infos: list[SegmentInfo] = []
        for sym, seg_idx in sorted(self._segments):
            data = self._segments[(sym, seg_idx)]
            n_bars = len(data.features)
            infos.append(
                SegmentInfo(
                    symbol=sym,
                    seg_idx=seg_idx,
                    start=data.features.index[0],
                    end=data.features.index[-1],
                    n_bars=n_bars,
                    n_starts=n_bars - self._lo + 1,
                )
            )
        return infos

    def sample(self, rng: np.random.Generator | None = None) -> Episode:
        rng = rng or self._rng
        sym = str(rng.choice(self._symbols, p=self._weights))
        keys = self._segments_by_symbol[sym]
        seg_pos = int(rng.choice(len(keys), p=self._seg_weights[sym]))
        data = self._segments[keys[seg_pos]]
        n = len(data.features)
        length = self._lo if self._fixed else int(rng.integers(self._lo, min(self._hi, n) + 1))
        start = int(rng.integers(0, n - length + 1))
        sl = slice(start, start + length)
        ep = Episode(
            symbol=sym,
            features=data.features.iloc[sl],
            fill_price=data.fill_price.iloc[sl],
            tradable=data.tradable.iloc[sl],
        )
        if self._range is not None:  # 生死線 defense-in-depth: never leave the segment
            lo, hi = self._range
            if not (ep.start >= lo and ep.end < hi):
                raise SamplerError(
                    f"episode {ep.symbol} [{ep.start}..{ep.end}] escaped valid_range"
                )
        return ep

    def sample_env(
        self, cost_model: TwCostModel, *, rng: np.random.Generator | None = None, **env_kwargs
    ) -> TradingEnv:
        return self.sample(rng).make_env(cost_model, **env_kwargs)

    def episodes(
        self, n: int, rng: np.random.Generator | None = None
    ) -> Iterator[Episode]:
        for _ in range(n):
            yield self.sample(rng)


__all__ = ["Episode", "PanelEpisodeSampler", "SamplerError", "SegmentInfo"]
