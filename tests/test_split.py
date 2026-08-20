"""Tests for the 生死線 split tool (P0.3).

Every invariant is fail-closed, so each test asserts a SplitError is raised for
the violation — a permissive split is the one failure mode that silently
produces a false green light downstream.
"""

from __future__ import annotations

import pandas as pd
import pytest

from invest_ml.feature.split import Split, SplitError, split_train_select_holdout

TRAIN = ("2010-01-01", "2017-12-31")
SELECT = ("2018-03-01", "2019-12-31")
HOLDOUT = ("2020-04-01", "2021-12-31")
EMBARGO = "30D"


def _panel(start: str = "2009-01-01", end: str = "2022-12-31") -> pd.DataFrame:
    idx = pd.date_range(start, end, freq="D", tz="UTC")
    return pd.DataFrame({"x": range(len(idx))}, index=idx)


def _multi_panel() -> pd.DataFrame:
    dates = pd.date_range("2009-01-01", "2022-12-31", freq="D", tz="UTC")
    idx = pd.MultiIndex.from_product([dates, ["AAA", "BBB"]], names=["date", "symbol"])
    return pd.DataFrame({"x": range(len(idx))}, index=idx)


def _split(panel: pd.DataFrame | None = None, **kw) -> Split:
    params = dict(
        train_range=TRAIN,
        select_range=SELECT,
        holdout_range=HOLDOUT,
        embargo=EMBARGO,
    )
    params.update(kw)
    return split_train_select_holdout(panel if panel is not None else _panel(), **params)


# ── happy path ───────────────────────────────────────────────────────


def test_returns_three_disjoint_segments() -> None:
    s = _split()
    assert s.train.index.max() < s.select.index.min()
    assert s.select.index.max() < s.holdout.index.min()
    # no row appears in two segments
    assert len(s.train.index.intersection(s.select.index)) == 0
    assert len(s.select.index.intersection(s.holdout.index)) == 0


def test_boundaries_are_inclusive_of_end_day() -> None:
    s = _split()
    assert s.train.index.min() == pd.Timestamp("2010-01-01", tz="UTC")
    assert s.train.index.max() == pd.Timestamp("2017-12-31", tz="UTC")
    assert s.holdout.index.max() == pd.Timestamp("2021-12-31", tz="UTC")


def test_multiindex_panel_supported() -> None:
    s = _split(_multi_panel())
    assert isinstance(s.train.index, pd.MultiIndex)
    assert set(s.train.index.get_level_values("symbol").unique()) == {"AAA", "BBB"}


def test_namedtuple_unpacks_and_records_ranges() -> None:
    s = _split()
    train, select, holdout = s.train, s.select, s.holdout
    assert len(train) and len(select) and len(holdout)
    assert s.train_range == TRAIN and s.holdout_range == HOLDOUT


# ── fail-closed invariants ───────────────────────────────────────────


def test_overlapping_segments_rejected() -> None:
    with pytest.raises(SplitError, match="disjoint"):
        _split(select_range=("2017-06-01", "2019-12-31"))


def test_out_of_order_segments_rejected() -> None:
    # holdout placed before select
    with pytest.raises(SplitError, match="disjoint|before"):
        _split(holdout_range=("2018-01-01", "2018-02-01"))


def test_embargo_too_short_rejected() -> None:
    # select starts one day after train ends -> 1D gap < 30D embargo
    with pytest.raises(SplitError, match="embargo"):
        _split(select_range=("2018-01-01", "2019-12-31"))


def test_embargo_shorter_than_max_lookback_rejected() -> None:
    with pytest.raises(SplitError, match="max_lookback"):
        _split(max_lookback="200D")


def test_embargo_satisfying_max_lookback_accepted() -> None:
    # seams widened to >200D so a 200D embargo actually fits
    s = _split(
        select_range=("2018-08-01", "2019-12-31"),
        holdout_range=("2020-08-01", "2021-12-31"),
        embargo="200D",
        max_lookback="200D",
    )
    assert len(s.train) and len(s.select) and len(s.holdout)


def test_malformed_range_rejected() -> None:
    with pytest.raises(SplitError, match="precede"):
        _split(train_range=("2017-12-31", "2010-01-01"))


def test_empty_segment_rejected() -> None:
    # panel ends 2019; holdout range selects nothing
    with pytest.raises(SplitError, match="zero rows"):
        _split(_panel(end="2019-12-31"))


def test_negative_embargo_rejected() -> None:
    with pytest.raises(SplitError, match="non-negative"):
        _split(embargo="-5D")


def test_non_datetime_index_rejected() -> None:
    panel = pd.DataFrame({"x": [1, 2, 3]})
    with pytest.raises(SplitError, match="datetime-indexed"):
        _split(panel)
