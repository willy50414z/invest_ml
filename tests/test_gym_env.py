"""invest_ml.train SampledTradingEnv — sampler → gym bridge for SB3."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("gymnasium")  # rl extra

from invest_ml.train.cost import TwCostModel
from invest_ml.train.env import STATE_COLS
from invest_ml.train.gym_env import SampledTradingEnv
from invest_ml.train.sampler import PanelEpisodeSampler

pytestmark = pytest.mark.filterwarnings("ignore::UserWarning")  # survivorship ack


def _panel(lengths: dict[str, int]):
    xs, fills, trads = [], [], []
    for sym, n in lengths.items():
        idx = pd.date_range("2015-01-01", periods=n, freq="D", tz="UTC")
        mi = pd.MultiIndex.from_arrays([idx, [sym] * n], names=["date", "symbol"])
        xs.append(pd.DataFrame({"f1": np.arange(n, dtype=float), "f2": np.linspace(0, 1, n)}, index=mi))
        fills.append(pd.Series(100.0 + np.arange(n), index=mi))
        trads.append(pd.Series(True, index=mi))
    return pd.concat(xs).sort_index(), pd.concat(fills).sort_index(), pd.concat(trads).sort_index()


def _sampler(**kw):
    x, fill, trad = _panel({"A": 60, "B": 80})
    return PanelEpisodeSampler(x, fill, trad, episode_length=(10, 20), seed=0, **kw)


def test_spaces_are_stable_and_shaped() -> None:
    env = SampledTradingEnv(_sampler(), TwCostModel())
    assert env.observation_space.shape == (2 + len(STATE_COLS),)  # 2 feats + state
    assert env.action_space.n == 2  # flat/long
    obs, info = env.reset(seed=1)
    assert obs.shape == env.observation_space.shape
    assert "action_mask" in info


def test_reset_resamples_and_step_runs_an_episode() -> None:
    env = SampledTradingEnv(_sampler(), TwCostModel(), settle_on_done=True)
    env.reset(seed=3)
    total, done, steps = 0.0, False, 0
    while not done:
        obs, r, term, trunc, info = env.step(1)  # always long
        total += r
        done = term or trunc
        steps += 1
    assert steps >= 1 and np.isfinite(total)
    # A second reset draws a fresh (possibly different-length) episode.
    env.reset(seed=4)
    assert env.action_masks().shape == (2,)


def test_action_masks_reflect_tradability() -> None:
    # n == episode_length → a single window starting at bar 0, so the episode's
    # bars line up 1:1 with the tradability flags we set.
    x, fill, trad = _panel({"A": 30})
    trad.iloc[5:] = False  # everything from bar 5 on is untradable
    s = PanelEpisodeSampler(
        x, fill, trad, episode_length=30, seed=0, assume_survivorship_ok=True
    )
    env = SampledTradingEnv(s, TwCostModel(), allow_short=True)
    env.reset(seed=0)
    assert env.action_masks().tolist() == [True, True, True]  # bar 0 tradable
    env.step(2)  # go long at bar 0
    for _ in range(5):  # advance to bar 6 (untradable)
        env.step(1)
    m = env.action_masks()
    assert m.sum() == 1  # only "stay in current position" is legal
