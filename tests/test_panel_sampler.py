"""invest_ml.train T3 PanelEpisodeSampler."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from invest_ml.train.cost import TwCostModel
from invest_ml.train.env import TradingEnv
from invest_ml.train.sampler import Episode, PanelEpisodeSampler, SamplerError


def _panel(lengths: dict[str, int], *, warmup: int = 0, hole_at: dict | None = None):
    """{symbol: n_bars} → (x, fill, tradable) panel.  ``warmup`` leading NaN
    feature rows per symbol; ``hole_at`` injects a NaN feature at an interior row."""
    hole_at = hole_at or {}
    xs, fills, trads = [], [], []
    for sym, n in lengths.items():
        idx = pd.date_range("2015-01-01", periods=n, freq="D", tz="UTC")
        f = np.arange(n, dtype=float)
        if warmup:
            f[:warmup] = np.nan
        if sym in hole_at:
            f[hole_at[sym]] = np.nan
        mi = pd.MultiIndex.from_arrays([idx, [sym] * n], names=["date", "symbol"])
        xs.append(pd.DataFrame({"f": f}, index=mi))
        fills.append(pd.Series(100.0 + np.arange(n), index=mi))
        trads.append(pd.Series(True, index=mi))
    x = pd.concat(xs).sort_index()
    return x, pd.concat(fills).sort_index(), pd.concat(trads).sort_index()


def test_episodes_are_fixed_length_contiguous_and_clean() -> None:
    x, fill, trad = _panel({"A": 50, "B": 60}, warmup=5)
    s = PanelEpisodeSampler(x, fill, trad, episode_length=10, seed=0)
    for ep in s.episodes(50):
        assert isinstance(ep, Episode)
        assert len(ep) == 10
        assert not ep.features.isna().to_numpy().any()
        # contiguous: index is a strictly increasing daily run
        assert ep.features.index.is_monotonic_increasing
        assert ep.symbol in ("A", "B")


def test_warmup_prefix_is_excluded() -> None:
    x, fill, trad = _panel({"A": 30}, warmup=8)
    s = PanelEpisodeSampler(x, fill, trad, episode_length=5, seed=1)
    # Usable bars start after the 8-row warm-up → earliest episode start is bar 8.
    earliest = min(ep.start for ep in s.episodes(100))
    assert earliest >= x.xs("A", level="symbol").index[8]


def test_interior_hole_takes_longest_run() -> None:
    # 40 bars, NaN at row 10 → runs are [0..9]=10 and [11..39]=29; the longest
    # (29 bars, after the hole) is kept, never spliced across the hole.
    x, fill, trad = _panel({"A": 40}, hole_at={"A": 10})
    s = PanelEpisodeSampler(x, fill, trad, episode_length=5, seed=0)
    d = s._by_symbol["A"]
    assert len(d.features) == 29
    assert not d.features.isna().to_numpy().any()
    assert d.features.index[0] == x.xs("A", level="symbol").index[11]


def test_short_symbols_are_ineligible() -> None:
    x, fill, trad = _panel({"A": 100, "SHORT": 6})
    s = PanelEpisodeSampler(x, fill, trad, episode_length=20, seed=0)
    assert s.eligible_symbols == ["A"]  # SHORT has < 20 usable bars
    assert s.n_eligible == 1


def test_no_eligible_symbol_raises() -> None:
    x, fill, trad = _panel({"A": 8, "B": 9})
    with pytest.raises(SamplerError, match="no symbol"):
        PanelEpisodeSampler(x, fill, trad, episode_length=50)


def test_determinism_same_seed() -> None:
    x, fill, trad = _panel({"A": 40, "B": 50, "C": 45})
    a = list(PanelEpisodeSampler(x, fill, trad, episode_length=8, seed=7).episodes(20))
    b = list(PanelEpisodeSampler(x, fill, trad, episode_length=8, seed=7).episodes(20))
    assert [(e.symbol, e.start) for e in a] == [(e.symbol, e.start) for e in b]


def test_variable_length_within_range() -> None:
    x, fill, trad = _panel({"A": 80})
    s = PanelEpisodeSampler(x, fill, trad, episode_length=(5, 15), seed=0)
    lens = {len(ep) for ep in s.episodes(60)}
    assert min(lens) >= 5 and max(lens) <= 15
    assert len(lens) > 1  # actually varies


def test_by_windows_weighting_prefers_longer_symbols() -> None:
    # B has ~10x the windows of A → sampled far more often.
    x, fill, trad = _panel({"A": 25, "B": 220})
    s = PanelEpisodeSampler(x, fill, trad, episode_length=20, weighting="by_windows", seed=3)
    syms = [ep.symbol for ep in s.episodes(400)]
    assert syms.count("B") > syms.count("A") * 3


def test_episode_builds_a_working_env() -> None:
    x, fill, trad = _panel({"A": 40}, warmup=3)
    s = PanelEpisodeSampler(x, fill, trad, episode_length=12, seed=0)
    env = s.sample_env(TwCostModel(), allow_short=False)
    assert isinstance(env, TradingEnv)
    obs, info = env.reset()
    assert obs.shape[0] == 1 + 3  # 1 feature + position state
    total = 0.0
    done = False
    while not done:
        obs, r, term, trunc, info = env.step(1)  # always long
        total += r
        done = term or trunc
    assert np.isfinite(total)


def test_stats_and_alignment() -> None:
    x, fill, trad = _panel({"A": 30, "B": 50})
    s = PanelEpisodeSampler(x, fill, trad, episode_length=10, seed=0)
    st = s.stats()
    assert st["n_eligible"] == 2
    assert st["max_bars"] == 50 and st["min_bars"] == 30
    # bad index
    with pytest.raises(SamplerError, match="MultiIndex"):
        PanelEpisodeSampler(
            x.reset_index("symbol"), fill, trad, episode_length=10
        )
