"""invest_ml.train.frames — fail-closed universe→frames loading (C1-3).

The bug these pin: every pooled driver caught bare ``Exception`` and continued,
so a data failure shrank the adjudicated universe without anything failing.
"""

from __future__ import annotations

import pandas as pd
import pytest
from invest_lab.market_data.tw_stock import DataGapError, MissingSymbolError

from invest_ml.train.frames import (
    Coverage,
    UniverseCoverageError,
    load_universe_frames,
)

UNIVERSE = ["1111", "2222", "3333"]
WINDOW = ("2021-06-01", "2024-03-01")


def _frame(n: int, start: str = "2022-01-03") -> pd.DataFrame:
    idx = pd.date_range(start, periods=n, freq="D", tz="UTC")
    return pd.DataFrame({"close": range(n), "volume": range(n)}, index=idx)


def _loader(behaviour: dict):
    def load(symbol, *, require_chip=True, data_root=None):
        outcome = behaviour[symbol]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return load


def test_all_present_loads_everything() -> None:
    loaded = load_universe_frames(
        UNIVERSE, WINDOW, loader=_loader({s: _frame(200) for s in UNIVERSE})
    )
    assert loaded.n_loaded == 3 and not loaded.missing and not loaded.out_of_window
    loaded.require_complete()  # does not raise


def test_data_gap_is_recorded_and_fatal() -> None:
    behaviour = {s: _frame(200) for s in UNIVERSE}
    behaviour["2222"] = MissingSymbolError("2222", "/data/price/2222.feather")
    loaded = load_universe_frames(UNIVERSE, WINDOW, loader=_loader(behaviour))
    assert set(loaded.missing) == {"2222"}
    assert loaded.n_loaded == 2
    with pytest.raises(UniverseCoverageError, match="silently shrink"):
        loaded.require_complete(context="unit test")


def test_missing_can_be_excused_by_explicit_allowlist() -> None:
    behaviour = {s: _frame(200) for s in UNIVERSE}
    behaviour["2222"] = DataGapError("2222", "corrupt")
    loaded = load_universe_frames(UNIVERSE, WINDOW, loader=_loader(behaviour))
    loaded.require_complete(allow_missing=["2222"])  # written down → allowed


def test_out_of_window_is_legitimate_not_a_failure() -> None:
    # A name delisted before the window: loads fine, has no bars in it.
    behaviour = {s: _frame(200) for s in UNIVERSE}
    behaviour["3333"] = _frame(200, start="2015-01-01")
    loaded = load_universe_frames(UNIVERSE, WINDOW, loader=_loader(behaviour))
    assert loaded.out_of_window == {"3333": 0}
    assert not loaded.missing
    loaded.require_complete()  # window facts never block the run
    assert "out_of_window=1" in loaded.summary()


def test_too_few_bars_counts_as_out_of_window() -> None:
    behaviour = {s: _frame(200) for s in UNIVERSE}
    behaviour["3333"] = _frame(10)
    loaded = load_universe_frames(UNIVERSE, WINDOW, loader=_loader(behaviour))
    assert loaded.out_of_window == {"3333": 10}


def test_unexpected_exception_propagates() -> None:
    # Not a DataGapError → a bug, not a coverage fact.  Must not be swallowed.
    behaviour = {s: _frame(200) for s in UNIVERSE}
    behaviour["1111"] = RuntimeError("loader bug")
    with pytest.raises(RuntimeError, match="loader bug"):
        load_universe_frames(UNIVERSE, WINDOW, loader=_loader(behaviour))


def test_unattempted_symbol_is_not_silently_accepted() -> None:
    coverage = Coverage(
        expected={"1111", "2222"},
        loaded={"1111"},
        missing={},
        out_of_window={},
        kind="revenue",
    )
    with pytest.raises(UniverseCoverageError, match="never accounted"):
        coverage.require_complete(context="unit test")


def test_unexpected_symbol_raises() -> None:
    coverage = Coverage(
        expected={"1111"},
        loaded={"1111", "9999"},
        missing={},
        out_of_window={},
        kind="frames",
    )
    with pytest.raises(UniverseCoverageError, match="unexpected"):
        coverage.require_complete(context="unit test")


def test_min_bars_zero_keeps_positive_bar_symbols() -> None:
    behaviour = {s: _frame(200) for s in UNIVERSE}
    behaviour["3333"] = _frame(3)
    default_loaded = load_universe_frames(
        UNIVERSE, WINDOW, loader=_loader(behaviour)
    )
    assert default_loaded.out_of_window == {"3333": 3}

    min_zero_loaded = load_universe_frames(
        UNIVERSE, WINDOW, min_bars=0, loader=_loader(behaviour)
    )
    assert "3333" in min_zero_loaded.frames
    assert not min_zero_loaded.out_of_window


def test_to_panel_matches_manual_concat() -> None:
    behaviour = {
        "1111": _frame(3, start="2022-01-03"),
        "2222": _frame(3, start="2022-01-01"),
    }
    loaded = load_universe_frames(
        ["2222", "1111"], WINDOW, min_bars=0, loader=_loader(behaviour)
    ).require_complete()

    manual = pd.concat(
        {"2222": behaviour["2222"], "1111": behaviour["1111"]},
        names=["symbol"],
    )
    manual = manual.reorder_levels([1, 0])
    manual.index.names = ["date", "symbol"]
    manual = manual.sort_index()

    pd.testing.assert_frame_equal(loaded.to_panel(), manual)
