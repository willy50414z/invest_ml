"""invest_ml.train T1 TradingEnv + T2 TwCostModel."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from invest_ml.train.cost import TwCostModel
from invest_ml.train.env import STATE_COLS, TradingEnv


# ── T2 cost model ──────────────────────────────────────────────────────────


def test_cost_rates_default() -> None:
    c = TwCostModel()
    assert c.rate("buy") == pytest.approx(0.001425)
    assert c.rate("sell") == pytest.approx(0.001425 + 0.003)
    assert c.rate("sell", day_trade=True) == pytest.approx(0.001425 + 0.0015)
    # Round trip lands in the §3.5 0.44%–0.6% band.
    assert 0.0044 <= c.round_trip_rate() <= 0.006


def test_cost_broker_discount_and_slippage() -> None:
    c = TwCostModel(broker_discount=0.6, slippage_rate=0.001)
    assert c.rate("buy") == pytest.approx(0.001425 * 0.6 + 0.001)
    assert c.rate("sell") == pytest.approx(0.001425 * 0.6 + 0.003 + 0.001)


def test_cost_absolute_min_commission_floor() -> None:
    c = TwCostModel()
    # notional 1000 → 1.425 commission, floored to 20.
    assert c.cost("buy", price=10.0, shares=100) == pytest.approx(20.0)
    # Large sell: commission above floor + 0.3% tax.
    big = c.cost("sell", price=100.0, shares=1000)
    assert big == pytest.approx(100000 * 0.001425 + 100000 * 0.003)
    assert c.cost("buy", price=100.0, shares=0) == 0.0


def test_cost_invalid_inputs_raise() -> None:
    with pytest.raises(ValueError, match="side"):
        TwCostModel().rate("hold")
    with pytest.raises(ValueError, match="broker_discount"):
        TwCostModel(broker_discount=1.5)
    with pytest.raises(ValueError, match=">= 0"):
        TwCostModel(sell_tax_rate=-0.1)


# ── T1 env helpers ──────────────────────────────────────────────────────────


def _env(fills, tradable=None, *, allow_short=False, settle=False, cost=None, feats=None):
    n = len(fills)
    idx = pd.date_range("2024-01-01", periods=n, freq="D", tz="UTC")
    if feats is None:
        feats = pd.DataFrame({"f": np.linspace(0.0, 1.0, n)}, index=idx)
    fill = pd.Series(fills, index=idx, dtype=float)
    trad = pd.Series(True if tradable is None else tradable, index=idx)
    return TradingEnv(
        feats,
        fill,
        trad,
        cost or TwCostModel(),
        allow_short=allow_short,
        settle_on_done=settle,
    )


# ── T1 mechanics ────────────────────────────────────────────────────────────


def test_reset_obs_shape_and_gym_tuple() -> None:
    env = _env([100.0, 110.0, 121.0])
    obs, info = env.reset()
    assert obs.shape == (1 + len(STATE_COLS),)  # 1 feature + position state
    assert info["action_mask"].tolist() == [True, True]  # flat/long both legal
    assert env.n_steps == 2


def test_long_reward_is_return_minus_entry_cost() -> None:
    env = _env([100.0, 110.0, 121.0], settle=False)
    env.reset()
    _, r0, term0, trunc0, _ = env.step(1)  # go long, fills at 100
    _, r1, term1, trunc1, _ = env.step(1)  # hold, no turnover
    rate_buy = TwCostModel().rate("buy")
    assert r0 == pytest.approx(0.10 - rate_buy)  # +10% move, one buy
    assert r1 == pytest.approx(0.10)  # +10%, no new cost
    assert not term0 and not trunc0
    assert trunc1 and not term1  # end of data = truncation


def test_settle_on_done_charges_exit() -> None:
    env = _env([100.0, 110.0, 121.0], settle=True)
    env.reset()
    env.step(1)
    _, r1, _, trunc1, _ = env.step(1)
    rate_sell = TwCostModel().rate("sell")
    assert trunc1
    assert r1 == pytest.approx(0.10 - rate_sell)  # forced liquidation cost


def test_position_state_injected_into_obs() -> None:
    env = _env([100.0, 110.0, 121.0])
    env.reset()
    obs, *_ = env.step(1)  # enter long at 100; next obs is at fill=110
    pos, unreal, bars = obs[-3], obs[-2], obs[-1]
    assert pos == pytest.approx(1.0)
    assert unreal == pytest.approx(0.10)  # 110/100 - 1
    assert bars == pytest.approx(1.0)


def test_untradable_bar_masks_and_forces_hold() -> None:
    # Long OK at bar0; bar1 not tradable → cannot exit.
    env = _env([100.0, 110.0, 121.0], tradable=[True, False, True])
    env.reset()
    env.step(1)  # long
    _, info = env._obs(), env._info()
    assert info["action_mask"].tolist() == [False, True]  # only 'stay long' legal
    _, r1, _, _, _ = env.step(0)  # try to go flat — masked, stays long
    assert env._position == 1.0
    assert r1 == pytest.approx(0.10)  # still earns the long return, no turnover


def test_short_earns_in_falling_market() -> None:
    env = _env([100.0, 90.0, 81.0], allow_short=True, settle=False)
    obs, info = env.reset()
    assert info["action_mask"].tolist() == [True, True, True]  # short/flat/long
    _, r0, *_ = env.step(0)  # action 0 → target -1 (short)
    rate_sell = TwCostModel().rate("sell")
    assert r0 == pytest.approx(0.10 - rate_sell)  # -1 * -10% = +10%, minus a sell


def test_env_rejects_bad_construction() -> None:
    idx = pd.date_range("2024-01-01", periods=3, freq="D", tz="UTC")
    good = pd.DataFrame({"f": [0.1, 0.2, 0.3]}, index=idx)
    fill = pd.Series([100.0, 110.0, 121.0], index=idx)
    trad = pd.Series(True, index=idx)
    cm = TwCostModel()
    # NaN feature
    bad = good.copy()
    bad.iloc[0, 0] = np.nan
    with pytest.raises(ValueError, match="NaN"):
        TradingEnv(bad, fill, trad, cm)
    # non-positive fill price
    with pytest.raises(ValueError, match="fill_price"):
        TradingEnv(good, pd.Series([100.0, 0.0, 121.0], index=idx), trad, cm)
    # single bar
    with pytest.raises(ValueError, match="at least 2 bars"):
        TradingEnv(good.iloc[:1], fill.iloc[:1], trad.iloc[:1], cm)


def test_step_after_done_raises() -> None:
    env = _env([100.0, 110.0])  # n_steps = 1
    env.reset()
    _, _, _, trunc, _ = env.step(1)
    assert trunc
    with pytest.raises(RuntimeError, match="finished episode"):
        env.step(0)
