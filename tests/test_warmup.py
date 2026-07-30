"""Unit tests for invest_ml.feature.warmup.prune_warmup (M6)."""

from __future__ import annotations

import pandas as pd
import pytest

from invest_ml.feature.warmup import prune_warmup


def _panel(symbols: dict[str, int]) -> pd.DataFrame:
    """Build a (date, symbol) MultiIndex panel; each symbol gets ``n`` bars."""
    frames = []
    for sym, n in symbols.items():
        dates = pd.date_range("2020-01-01", periods=n, freq="D", tz="UTC")
        frames.append(
            pd.DataFrame(
                {"date": dates, "symbol": sym, "feat": range(n)}
            )
        )
    df = pd.concat(frames, ignore_index=True)
    return df.set_index(["date", "symbol"]).sort_index()


def test_drops_first_min_bars_per_symbol() -> None:
    panel = _panel({"AAA": 10, "BBB": 8})
    out = prune_warmup(panel, 5)
    counts = out.groupby(level="symbol").size()
    assert counts["AAA"] == 5  # 10 - 5
    assert counts["BBB"] == 3  # 8 - 5


def test_prunes_each_symbol_independently() -> None:
    # The earliest surviving date per symbol is its own 6th bar, not a global one.
    panel = _panel({"AAA": 10, "BBB": 8})
    out = prune_warmup(panel, 5)
    for sym in ("AAA", "BBB"):
        sym_dates = out.xs(sym, level="symbol").index
        assert sym_dates.min() == pd.Timestamp("2020-01-06", tz="UTC")


def test_symbol_shorter_than_min_bars_is_fully_dropped() -> None:
    panel = _panel({"AAA": 10, "TINY": 3})
    out = prune_warmup(panel, 5)
    assert "TINY" not in out.index.get_level_values("symbol")
    assert set(out.index.get_level_values("symbol")) == {"AAA"}


def test_zero_min_bars_is_noop() -> None:
    panel = _panel({"AAA": 10})
    out = prune_warmup(panel, 0)
    assert out.equals(panel)


def test_negative_min_bars_raises() -> None:
    panel = _panel({"AAA": 10})
    with pytest.raises(ValueError, match="must be >= 0"):
        prune_warmup(panel, -1)


def test_missing_symbol_level_raises() -> None:
    # A MultiIndex whose symbol level is named differently must fail loud rather
    # than silently skip per-symbol pruning.
    panel = _panel({"AAA": 10}).rename_axis(index={"symbol": "ticker"})
    with pytest.raises(KeyError, match="no index level"):
        prune_warmup(panel, 5)


def test_single_symbol_datetimeindex_head_drop() -> None:
    dates = pd.date_range("2020-01-01", periods=10, freq="D", tz="UTC")
    frame = pd.DataFrame({"feat": range(10)}, index=dates)
    out = prune_warmup(frame, 4)
    assert len(out) == 6
    assert out.index.min() == pd.Timestamp("2020-01-05", tz="UTC")


def test_preserves_column_values() -> None:
    panel = _panel({"AAA": 6})
    out = prune_warmup(panel, 2)
    # AAA's feat counted 0..5; dropping 2 warm-up bars leaves 2,3,4,5.
    assert out.xs("AAA", level="symbol")["feat"].tolist() == [2, 3, 4, 5]
