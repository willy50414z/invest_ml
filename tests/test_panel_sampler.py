"""invest_ml.train T3 PanelEpisodeSampler."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from invest_ml.train import rl_train
from invest_ml.train.cost import TwCostModel
from invest_ml.train.env import TradingEnv
from invest_ml.train.sampler import Episode, PanelEpisodeSampler, SamplerError

# These synthetic panels are not about survivorship; acknowledge it once here so
# the §6.5 UserWarning does not spam every construction (a dedicated test below
# asserts the warning itself).
pytestmark = pytest.mark.filterwarnings("ignore::UserWarning")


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


def test_all_usable_runs_are_kept() -> None:
    # 40 bars, NaN at row 10 → runs are [0..9]=10 and [11..39]=29; both are
    # kept, never spliced across the hole.
    x, fill, trad = _panel({"A": 40}, hole_at={"A": 10})
    s = PanelEpisodeSampler(x, fill, trad, episode_length=5, seed=0)
    idx = x.xs("A", level="symbol").index
    segs = s.segments()
    assert [(si.start, si.end, si.n_bars) for si in segs] == [
        (idx[0], idx[9], 10),
        (idx[11], idx[39], 29),
    ]
    for ep in s.episodes(100):
        assert not ep.features.isna().to_numpy().any()
        assert (ep.end <= idx[9]) or (ep.start >= idx[11])


def test_terminal_run_is_kept_even_when_shorter() -> None:
    # A shorter terminal run is still eligible when it reaches min_length.  This
    # is the Q-6 case: the env must be able to see a delisted symbol's last bar.
    x, fill, trad = _panel({"A": 70}, hole_at={"A": 50})
    s = PanelEpisodeSampler(x, fill, trad, episode_length=10, seed=0)
    idx = x.xs("A", level="symbol").index
    segs = s.segments()
    assert [(si.start, si.end, si.n_bars) for si in segs] == [
        (idx[0], idx[49], 50),
        (idx[51], idx[-1], 19),
    ]
    assert any(si.end == idx[-1] for si in segs)


def test_rl_short_terminal_tail_is_intentionally_excluded() -> None:
    """Q6-RL decision: short terminal tails are a known limit, not a bug.

    Change this only with a new RL trial decision that updates the sampling-bias,
    PPO-training-side-effect, and test plan.  A silent "sampler bug fix" must
    fail here first.
    """
    assert rl_train.EPISODE_LEN == (40, 120)
    assert rl_train.MAX_BAR_RETURN == 0.25

    # Final usable run is 30 bars: below the adjudicated RL training floor (40),
    # but long enough to become eligible if someone quietly lowers it to 20.
    x, fill, trad = _panel({"A": 80}, hole_at={"A": 49})
    s = PanelEpisodeSampler(
        x,
        fill,
        trad,
        episode_length=rl_train.EPISODE_LEN,
        max_bar_return=rl_train.MAX_BAR_RETURN,
        seed=0,
    )
    idx = x.xs("A", level="symbol").index
    terminal_run_start = idx[50]
    segs = s.segments()

    assert [(si.start, si.end, si.n_bars) for si in segs] == [
        (idx[0], idx[48], 49),
    ]
    assert not any(si.start == terminal_run_start and si.end == idx[-1] for si in segs)
    assert not any(si.end == idx[-1] for si in segs)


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


def test_max_bar_return_cuts_run_at_price_hole() -> None:
    # Fix 2: an absent-day splice shows up as an impossible single-bar jump in
    # the fill price.  The run must break there (not span the fake return),
    # keeping the post-hole bar as the start of a fresh run.
    x, fill, trad = _panel({"A": 40})
    fill = fill.copy()
    a = fill.xs("A", level="symbol")
    # Bar 15 jumps +36% vs bar 14 (the documented 2013-style hole).  Pre-hole
    # side is 15 bars, post-hole side is 25 → the post-hole run wins.
    hole_pos = 15
    fill.loc[(a.index[hole_pos], "A")] = a.iloc[hole_pos - 1] * 1.36
    # Rebuild the monotone ramp after the hole so only bar 15 is the jump.
    for j in range(hole_pos + 1, len(a)):
        fill.loc[(a.index[j], "A")] = fill.loc[(a.index[j - 1], "A")] + 1.0

    s = PanelEpisodeSampler(x, fill, trad, episode_length=5, max_bar_return=0.25, seed=0)
    idx = x.xs("A", level="symbol").index
    # Both clean runs are kept: pre-hole [0..14] and post-hole [15..39].
    assert [(si.start, si.end, si.n_bars) for si in s.segments()] == [
        (idx[0], idx[hole_pos - 1], 15),
        (idx[hole_pos], idx[-1], 25),
    ]
    # No sampled episode straddles the hole boundary.
    for ep in s.episodes(100):
        rets = ep.fill_price.to_numpy()[1:] / ep.fill_price.to_numpy()[:-1] - 1.0
        assert np.abs(rets).max() <= 0.25

    # Disabling the guard lets the run span the fake jump (old behaviour).
    s2 = PanelEpisodeSampler(x, fill, trad, episode_length=5, max_bar_return=None, seed=0)
    assert [(si.start, si.end, si.n_bars) for si in s2.segments()] == [
        (idx[0], idx[-1], 40),
    ]


def test_valid_range_restricts_episodes_to_segment() -> None:
    # Fix 3: 生死線 backstop — bars outside valid_range are ineligible even if
    # the panel carries them, so an episode can never come from the hold-out.
    idx = pd.date_range("2015-01-01", periods=200, freq="D", tz="UTC")
    mi = pd.MultiIndex.from_arrays([idx, ["A"] * 200], names=["date", "symbol"])
    x = pd.DataFrame({"f": np.arange(200.0)}, index=mi)
    fill = pd.Series(100.0 + np.arange(200), index=mi)
    trad = pd.Series(True, index=mi)

    lo, hi = "2015-02-01", "2015-04-30"
    s = PanelEpisodeSampler(
        x, fill, trad, episode_length=5, valid_range=(lo, hi), max_bar_return=None, seed=0
    )
    lo_ts, hi_ts = pd.Timestamp(lo, tz="UTC"), pd.Timestamp(hi, tz="UTC")
    for ep in s.episodes(200):
        assert ep.start >= lo_ts
        assert ep.end <= hi_ts  # inclusive end-of-day → never past hi


def test_valid_range_still_confines_all_segments() -> None:
    x, fill, trad = _panel({"A": 100}, hole_at={"A": 20})
    lo, hi = "2015-01-10", "2015-02-10"
    s = PanelEpisodeSampler(
        x, fill, trad, episode_length=5, valid_range=(lo, hi), max_bar_return=None, seed=0
    )
    lo_ts, hi_ts = pd.Timestamp(lo, tz="UTC"), pd.Timestamp(hi, tz="UTC")
    segs = s.segments()
    assert len(segs) == 2
    for si in segs:
        assert si.start >= lo_ts
        assert si.end <= hi_ts
    for ep in s.episodes(100):
        assert ep.start >= lo_ts
        assert ep.end <= hi_ts


def test_valid_range_excluding_all_bars_raises() -> None:
    x, fill, trad = _panel({"A": 50})  # dates in 2015-01
    with pytest.raises(SamplerError, match="valid_range"):
        PanelEpisodeSampler(
            x, fill, trad, episode_length=5, valid_range=("2020-01-01", "2020-12-31")
        )


def test_survivorship_warning_fires_by_default() -> None:
    # Fix 6: panel RL amplifies survivorship bias — the assumption must be loud.
    x, fill, trad = _panel({"A": 40, "B": 50})
    with pytest.warns(UserWarning, match="survivorship"):
        PanelEpisodeSampler(x, fill, trad, episode_length=10)


def test_survivorship_ack_silences_warning() -> None:
    import warnings

    x, fill, trad = _panel({"A": 40, "B": 50})
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # any warning would fail the test
        PanelEpisodeSampler(
            x, fill, trad, episode_length=10, assume_survivorship_ok=True
        )


def test_stats_and_alignment() -> None:
    x, fill, trad = _panel({"A": 30, "B": 50})
    s = PanelEpisodeSampler(x, fill, trad, episode_length=10, seed=0)
    st = s.stats()
    assert st["n_eligible"] == 2
    assert st["n_segments"] == 2
    assert st["max_bars"] == 50 and st["min_bars"] == 30
    # bad index
    with pytest.raises(SamplerError, match="MultiIndex"):
        PanelEpisodeSampler(
            x.reset_index("symbol"), fill, trad, episode_length=10
        )


def test_public_api_shapes() -> None:
    x, fill, trad = _panel({"A": 40, "B": 35}, hole_at={"B": 10})
    s = PanelEpisodeSampler(x, fill, trad, episode_length=5, seed=0)
    assert s.eligible_symbols == ["A", "B"]
    assert all(isinstance(sym, str) for sym in s.eligible_symbols)
    assert s.n_eligible == 2
    assert s.stats()["n_segments"] == 3
    assert all(isinstance(si.symbol, str) for si in s.segments())
    assert isinstance(s.sample().symbol, str)


def test_single_segment_distribution_unchanged() -> None:
    x, fill, trad = _panel({"A": 30, "B": 50})
    expected_windows = np.array([21.0, 41.0])
    s_windows = PanelEpisodeSampler(
        x, fill, trad, episode_length=10, weighting="by_windows", seed=0
    )
    np.testing.assert_allclose(s_windows._weights, expected_windows / expected_windows.sum())
    assert s_windows.stats() == {
        "n_eligible": 2,
        "n_segments": 2,
        "total_usable_bars": 80,
        "min_bars": 30,
        "median_bars": 40.0,
        "max_bars": 50,
    }

    s_bars = PanelEpisodeSampler(
        x, fill, trad, episode_length=10, weighting="by_bars", seed=0
    )
    np.testing.assert_allclose(s_bars._weights, np.array([30.0, 50.0]) / 80.0)

    s_uniform = PanelEpisodeSampler(
        x, fill, trad, episode_length=10, weighting="uniform", seed=0
    )
    np.testing.assert_allclose(s_uniform._weights, np.array([0.5, 0.5]))


def test_uniform_weighting_is_symbol_equal_weight() -> None:
    x, fill, trad = _panel({"A": 40, "B": 35})
    b_idx = x.xs("B", level="symbol").index
    x = x.copy()
    x.loc[(b_idx[10], "B"), "f"] = np.nan
    x.loc[(b_idx[20], "B"), "f"] = np.nan

    s = PanelEpisodeSampler(x, fill, trad, episode_length=5, weighting="uniform", seed=0)
    assert [si.symbol for si in s.segments()].count("B") == 3
    np.testing.assert_allclose(s._weights, np.array([0.5, 0.5]))
    np.testing.assert_allclose(s._seg_weights["B"], np.array([6.0, 5.0, 10.0]) / 21.0)
