"""Tradability sidecar tests for Q-6 zero-volume bars."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_lab.market_data.tw_stock import load_joined
from invest_ml.feature.tradability import (
    attach_short_suspension,
    short_tradability_mask,
    tradability_mask,
)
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


def _write_short_suspension(
    root: Path,
    symbol: str,
    *,
    start: str = "2021-03-11",
    end: str = "2021-03-16",
) -> None:
    (root / "short_suspension").mkdir(exist_ok=True)
    periods = pd.DataFrame(
        {
            "date": pd.to_datetime([start], utc=True),
            "timestamp": [0],
            "symbol": [symbol],
            "timeframe": ["event"],
            "end_date": pd.to_datetime([end], utc=True),
            "reason": ["除息"],
        }
    )
    periods.to_feather(root / "short_suspension" / f"{symbol}.feather")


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


def test_short_credit_missing_columns_fail_closed() -> None:
    df = _clean_df([100.0, 100.0])
    df["short_suspended"] = pd.array([False, False], dtype="boolean")

    mask = short_tradability_mask(_panel("X", df)).xs("X", level="symbol")

    assert mask["short_credit_verified"].tolist() == [False, False]
    assert mask["no_short_credit"].tolist() == [False, False]
    assert mask["short_suspension_verified"].tolist() == [True, True]
    assert mask["short_tradable"].tolist() == [False, False]


def test_short_balance_zero_is_verified_shortable_credit() -> None:
    df = _clean_df([100.0, 100.0])
    df["short_balance"] = 0.0
    df["short_suspended"] = pd.array([False, False], dtype="boolean")

    mask = short_tradability_mask(_panel("X", df)).xs("X", level="symbol")

    assert mask["short_credit_verified"].tolist() == [True, True]
    assert mask["no_short_credit"].tolist() == [False, False]
    assert mask["short_tradable"].tolist() == [True, True]


def test_tradability_mask_ignores_short_side_columns_bitwise() -> None:
    df = _clean_df([100.0, 0.0, 100.0], value=[1_000_000.0, 0.0, 10.0])
    baseline = tradability_mask(_panel("X", df), min_value=100.0)

    with_short = df.copy()
    with_short["short_balance"] = [np.nan, 0.0, 1.0]
    with_short["short_suspended"] = pd.array([True, False, False], dtype="boolean")
    actual = tradability_mask(_panel("X", with_short), min_value=100.0)

    pd.testing.assert_frame_equal(actual, baseline)


def test_attach_short_suspension_window_inclusive_both_ends(tmp_path: Path) -> None:
    idx = pd.to_datetime(
        ["2021-03-10", "2021-03-11", "2021-03-16", "2021-03-17"], utc=True
    )
    df = _clean_df([100.0] * len(idx))
    df.index = idx
    df["short_balance"] = 0.0
    panel = _panel("TST", df)
    _write_short_suspension(tmp_path, "TST")

    attached = attach_short_suspension(panel, data_root=tmp_path)
    suspension = attached["short_suspended"].xs("TST", level="symbol")
    assert suspension.tolist() == [False, True, True, False]

    mask = short_tradability_mask(attached).xs("TST", level="symbol")
    assert mask["short_suspension_verified"].tolist() == [True] * len(idx)
    assert mask["is_short_suspended"].tolist() == [False, True, True, False]
    assert mask["short_tradable"].tolist() == [True, False, False, True]


def test_attach_short_suspension_marks_symbols_independently(tmp_path: Path) -> None:
    idx = pd.to_datetime(["2021-03-10", "2021-03-11"], utc=True)
    tradable_df = _clean_df([100.0] * len(idx))
    tradable_df.index = idx
    tradable_df["short_balance"] = 0.0
    missing_df = tradable_df.copy()
    panel = pd.concat(
        [_panel("TST", tradable_df), _panel("MISS", missing_df)]
    ).sort_index()
    _write_short_suspension(tmp_path, "TST", start="2021-03-11", end="2021-03-11")

    attached = attach_short_suspension(panel, data_root=tmp_path)
    tst = attached["short_suspended"].xs("TST", level="symbol")
    miss = attached["short_suspended"].xs("MISS", level="symbol")
    assert tst.tolist() == [False, True]
    assert miss.isna().all()

    mask = short_tradability_mask(attached)
    assert mask["short_tradable"].xs("TST", level="symbol").tolist() == [True, False]
    assert mask["short_tradable"].xs("MISS", level="symbol").tolist() == [False, False]


def test_attach_short_suspension_missing_feather_is_unverified(
    tmp_path: Path,
) -> None:
    (tmp_path / "short_suspension").mkdir()
    df = _clean_df([100.0, 100.0, 100.0])
    df["short_balance"] = 0.0
    panel = _panel("MISS", df)

    attached = attach_short_suspension(panel, data_root=tmp_path)
    suspension = attached["short_suspended"].xs("MISS", level="symbol")
    assert str(attached["short_suspended"].dtype) == "boolean"
    assert suspension.isna().all()

    mask = short_tradability_mask(attached).xs("MISS", level="symbol")
    assert mask["short_suspension_verified"].tolist() == [False, False, False]
    assert mask["is_short_suspended"].tolist() == [False, False, False]
    assert mask["no_short_credit"].tolist() == [False, False, False]
    assert mask["short_tradable"].tolist() == [False, False, False]


def test_attach_short_suspension_absent_column_is_unverified() -> None:
    df = _clean_df([100.0, 100.0, 100.0])
    df["short_balance"] = 0.0
    mask = short_tradability_mask(_panel("X", df)).xs("X", level="symbol")
    assert mask["short_suspension_verified"].tolist() == [False, False, False]
    assert mask["is_short_suspended"].tolist() == [False, False, False]
    assert mask["no_short_credit"].tolist() == [False, False, False]
    assert mask["short_tradable"].tolist() == [False, False, False]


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
