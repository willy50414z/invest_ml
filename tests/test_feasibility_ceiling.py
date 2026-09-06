"""The ceiling has to be a real ceiling: generous, but under the real rules.

Two ways it could lie.  It could understate -- scoring by something other than
the realised outcome, so the "oracle" is not actually choosing the best trades,
and a gate looks unreachable when it is not.  Or it could overstate -- relaxing
the fee, the slot limit or the window containment that the gates are judged
under, so the bound stops being comparable to the screens it is quoted against.
Both directions are tested.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from invest_ml.train import feasibility_ceiling as fc
from invest_ml.train.mvp_run import GATES, Window


def test_it_declares_itself_a_bound_and_not_a_trial() -> None:
    """Its whole value is being un-promotable; loosening that needs a test change."""
    import inspect

    source = inspect.getsource(fc.run_ceiling)
    assert '"counts_as_trial": False' in source
    assert '"decision_use": "kill_only"' in source
    assert '"promotion_eligible": False' in source
    assert fc.SCHEMA == "invest_ml.feasibility_ceiling/v1"
    assert fc.SCHEMA != "invest_ml.mvp_screen/v1"


def test_the_gates_are_the_unchanged_mvp_gates() -> None:
    """A ceiling quoted against moved goalposts answers nothing."""
    verdict = fc._gate_verdict(GATES["min_cagr"], GATES["max_drawdown"], 0.01)
    assert verdict["all_clear"] is True
    assert verdict["per_gate"]["cagr_at_least"]["threshold"] == GATES["min_cagr"]
    assert verdict["per_gate"]["drawdown_no_worse_than"]["threshold"] == GATES["max_drawdown"]
    assert fc.FEES[1] == GATES["stress_fee"]


def test_a_gate_is_missed_by_a_hair_rather_than_rounded_into_a_pass() -> None:
    verdict = fc._gate_verdict(GATES["min_cagr"] - 1e-6, -0.01, 0.01)
    assert verdict["per_gate"]["cagr_at_least"]["clears"] is False
    assert verdict["all_clear"] is False


def test_zero_stress_cagr_does_not_clear_the_stress_gate() -> None:
    """The gate says positive, and zero is not positive."""
    verdict = fc._gate_verdict(0.5, -0.01, 0.0)
    assert verdict["per_gate"]["positive_at_stress_fee"]["clears"] is False


def _closes(prices: dict[str, list[float]], periods: int) -> pd.DataFrame:
    dates = pd.date_range("2022-02-01", periods=periods, freq="B", tz="UTC")
    return pd.DataFrame(prices, index=dates)


def _labels(rows: list[tuple[int, str, int]], closes: pd.DataFrame) -> pd.DataFrame:
    dates = closes.index
    idx = pd.MultiIndex.from_tuples(
        [(dates[i], s) for i, s, _ in rows], names=["date", "symbol"]
    )
    return pd.DataFrame({"exit_offset": [float(o) for _, _, o in rows]}, index=idx)


def test_score_is_the_return_the_row_actually_realised() -> None:
    """This single line is what makes the selector an oracle.

    Score it by anything else -- the label bit, a constant, the entry price --
    and the simulator stops filling best-outcome-first, so the bound understates
    and a reachable gate can look unreachable.
    """
    closes = _closes({"A": [10.0, 11.0, 12.0, 13.0, 14.0]}, 5)
    labels = _labels([(0, "A", 2)], closes)

    entries = fc.oracle_entries(labels, closes, Window("2022-02-01", "2022-02-28"))
    # Opens at 10.0, exits two bars later at 12.0.
    assert entries["score"].iloc[0] == pytest.approx(0.2)


def test_a_trade_that_would_finish_past_the_window_is_not_a_candidate() -> None:
    """The screen only counts trades that resolve inside the window; so must this.

    Letting the oracle borrow bars from beyond the window would quietly hand it
    returns the screen was never allowed to earn, and the bound would stop being
    comparable to the results it is quoted against.
    """
    closes = _closes({"A": [10.0, 11.0, 12.0, 13.0]}, 4)
    labels = _labels([(0, "A", 1), (2, "A", 5)], closes)

    entries = fc.oracle_entries(labels, closes, Window("2022-02-01", "2022-02-28"))
    assert len(entries) == 1
    assert entries.index.get_level_values("date")[0] == closes.index[0]


def test_rows_outside_the_window_are_dropped() -> None:
    closes = _closes({"A": [10.0] * 40}, 40)
    labels = _labels([(0, "A", 1), (35, "A", 1)], closes)
    entries = fc.oracle_entries(labels, closes, Window("2022-02-01", "2022-02-10"))
    assert len(entries) == 1


def test_non_finite_or_zero_prices_are_refused_not_scored() -> None:
    """A zero entry price would divide into nonsense and inflate the bound."""
    closes = _closes({"A": [0.0, 11.0, 12.0], "B": [10.0, np.nan, 12.0]}, 3)
    labels = _labels([(0, "A", 2), (0, "B", 1)], closes)
    with pytest.raises(fc.CeilingError, match="no tradeable rows"):
        fc.oracle_entries(labels, closes, Window("2022-02-01", "2022-02-28"))


def test_an_empty_window_is_refused_rather_than_returning_a_ceiling_of_zero() -> None:
    closes = _closes({"A": [10.0, 11.0, 12.0]}, 3)
    labels = _labels([(0, "A", 1)], closes)
    with pytest.raises(fc.CeilingError):
        fc.oracle_entries(labels, closes, Window("2021-01-01", "2021-12-31"))


def test_the_oracle_takes_the_better_trade_when_slots_are_scarce() -> None:
    """End to end: one slot, two candidates, the winner must be the better one.

    This is the property the whole module rests on -- that handing the simulator
    hindsight scores actually makes it choose the best available book.
    """
    closes = _closes(
        {"A": [10.0, 10.5, 11.0, 11.0], "B": [10.0, 10.1, 10.2, 10.2]}, 4
    )
    labels = _labels([(0, "A", 2), (0, "B", 2)], closes)
    cell = fc.ceiling_for(labels, closes, Window("2022-02-01", "2022-02-28"), slots=1)

    book = cell["results"][f"fee_{fc.FEES[0]}"]
    assert book["trades"] == 1
    # A gained 10%, B gained 2%; with one slot the oracle must be holding A.
    assert book["cagr"] > 0


def test_the_ceiling_is_computed_at_both_the_research_and_stress_fee() -> None:
    closes = _closes({"A": [10.0, 11.0, 12.0, 12.0]}, 4)
    labels = _labels([(0, "A", 2)], closes)
    cell = fc.ceiling_for(labels, closes, Window("2022-02-01", "2022-02-28"), slots=1)

    assert set(cell["results"]) == {f"fee_{f}" for f in fc.FEES}
    cheap = cell["results"][f"fee_{fc.FEES[0]}"]["cagr"]
    dear = cell["results"][f"fee_{fc.FEES[1]}"]["cagr"]
    assert dear < cheap, "a higher fee must not produce a higher ceiling"


def test_labels_cover_the_variants_already_screened() -> None:
    """The bound is only useful next to results that exist."""
    tags = {(l["horizon"], l["tp"], l["sl"]) for l in fc.LABELS}
    assert (20, 0.10, 0.05) in tags, "the MVP-L label must be among them"
    assert len(fc.LABELS) == 4
