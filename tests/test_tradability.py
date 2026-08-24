"""Tradability sidecar tests for Q-6 zero-volume bars."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_lab.market_data.tw_stock import load_joined
from invest_ml.feature.tradability import short_tradability_mask, tradability_mask
from invest_ml.train.cost import TwCostModel
from invest_ml.train.env import TradingEnv

_REAL = Path("/home/willy/code/invest_lab/data/tw_stock/1d")
_REAL_TAIL_SYMBOLS = ("1592", "1507", "1258")
real_only = pytest.mark.skipif(
    not all(
        (_REAL / source / f"{symbol}.feather").exists()
        for symbol in _REAL_TAIL_SYMBOLS
        for source in ("price", "chip")
    ),
    reason="ingested tw_stock data absent",
)


def _panel(symbol: str, df: pd.DataFrame) -> pd.DataFrame:
    out = pd.concat({symbol: df}, names=["symbol"]).swaplevel(0, 1).sort_index()
    out.index.names = ["date", "symbol"]
    return out


def _dates(n: int) -> pd.DatetimeIndex:
    return pd.date_range("2024-01-01", periods=n, freq="D", tz="UTC")


def _clean_df(volume: list[float], *, value: list[float] | None = None) -> pd.DataFrame:
    n = len(volume)
    return pd.DataFrame(
        {
            "limit_status": [None] * n,
            "disposition_stock": [None] * n,
            "attention_stock": [None] * n,
            "full_delivery": [None] * n,
            "value": value if value is not None else [1_000_000.0] * n,
            "volume": volume,
        },
        index=_dates(n),
    )


def test_zero_volume_alone_blocks_trading() -> None:
    df = _clean_df([100.0, 0.0])
    mask = tradability_mask(_panel("X", df), min_value=None).xs("X", level="symbol")
    assert not mask.loc[df.index[0], "zero_volume"]
    assert mask.loc[df.index[0], "tradable"]
    assert mask.loc[df.index[1], "zero_volume"]
    assert not mask.loc[df.index[1], "tradable"]


def test_zero_volume_is_not_illiquid() -> None:
    df = _clean_df([0.0], value=[0.0])
    row = tradability_mask(_panel("X", df), min_value=None).iloc[0]
    assert row["zero_volume"]
    assert not row["illiquid"]
    assert not row["tradable"]


def test_zero_volume_gate_ignores_min_value() -> None:
    df = _clean_df([0.0, 100.0], value=[0.0, 10.0])
    no_liq_gate = tradability_mask(_panel("X", df), min_value=None).xs("X", level="symbol")
    strict_liq_gate = tradability_mask(_panel("X", df), min_value=1e9).xs("X", level="symbol")
    assert no_liq_gate.loc[df.index[0], "zero_volume"]
    assert strict_liq_gate.loc[df.index[0], "zero_volume"]
    assert not no_liq_gate.loc[df.index[0], "tradable"]
    assert not strict_liq_gate.loc[df.index[0], "tradable"]


def test_nan_and_negative_volume_block() -> None:
    df = _clean_df([np.nan, -10.0, 1.0])
    mask = tradability_mask(_panel("X", df)).xs("X", level="symbol")
    assert mask["zero_volume"].tolist() == [True, True, False]
    assert mask["tradable"].tolist() == [False, False, True]


def test_missing_volume_column_raises() -> None:
    df = _clean_df([1.0]).drop(columns=["volume"])
    with pytest.raises(ValueError, match="volume"):
        tradability_mask(_panel("X", df))


def test_short_mask_inherits_zero_volume() -> None:
    df = _clean_df([100.0, 0.0])
    mask = short_tradability_mask(_panel("X", df)).xs("X", level="symbol")
    assert mask.loc[df.index[1], "zero_volume"]
    assert not mask.loc[df.index[1], "tradable"]
    assert not mask.loc[df.index[1], "short_tradable"]


def test_mask_is_not_shifted() -> None:
    df = _clean_df([100.0, 0.0, 100.0])
    mask = tradability_mask(_panel("X", df)).xs("X", level="symbol")
    assert mask["zero_volume"].tolist() == [False, True, False]
    assert mask["tradable"].tolist() == [True, False, True]


@real_only
def test_real_suspended_tail_is_untradable() -> None:
    for symbol, expected_tail in {"1592": 157, "1507": 5, "1258": 6}.items():
        df = load_joined(symbol, on_gap="log", data_root=_REAL)
        volume = pd.to_numeric(df["volume"], errors="coerce")
        positive_pos = np.flatnonzero((volume > 0).to_numpy())
        assert len(positive_pos) > 0
        last_positive = positive_pos[-1]
        assert len(df) - last_positive - 1 == expected_tail

        mask = tradability_mask(_panel(symbol, df)).xs(symbol, level="symbol")
        tail_idx = df.index[-expected_tail:]
        assert mask.loc[tail_idx, "zero_volume"].all()
        assert not mask.loc[tail_idx, "tradable"].any()
        last_positive_mask = mask.loc[df.index[last_positive]]
        assert not last_positive_mask["zero_volume"]
        other_blockers = (
            last_positive_mask["limit_locked"]
            or last_positive_mask["is_disposition"]
            or last_positive_mask["is_full_delivery"]
            or last_positive_mask["illiquid"]
        )
        assert bool(last_positive_mask["tradable"]) is (not other_blockers)


def test_suspended_tail_locks_position_until_terminal_settle() -> None:
    dates = _dates(5)
    df = _clean_df([100.0, 0.0, 0.0, 0.0, 0.0], value=[1_000_000.0, 0.0, 0.0, 0.0, 0.0])
    df["close"] = [100.0] * len(df)
    tradable = tradability_mask(_panel("X", df))["tradable"].xs("X", level="symbol")

    features = pd.DataFrame({"f": np.arange(len(dates), dtype=float)}, index=dates)
    fill = pd.Series(df["close"].to_numpy(dtype=float), index=dates)
    cost_model = TwCostModel()
    env = TradingEnv(features, fill, tradable, cost_model)

    _, info = env.reset()
    assert info["action_mask"].tolist() == [True, True]

    _, reward, term, trunc, info = env.step(1)
    total = reward
    assert not term and not trunc
    assert env.position == 1.0
    assert info["action_mask"].tolist() == [False, True]

    final_reward = None
    done = False
    while not done:
        _, reward, term, trunc, info = env.step(0)
        total += reward
        done = term or trunc
        final_reward = reward
        assert env.position == 1.0

    assert final_reward == pytest.approx(-cost_model.rate("sell"))
    assert total == pytest.approx(-cost_model.round_trip_rate())
