"""Trial 25: the purge, the five-point exact test, and the raw-row boundary.

Three things would quietly invalidate this trial: a fold whose labels reach past
its own segment, a p-value that is not the exact one it claims to be, and any
portfolio quantity leaking into a mechanism estimand whose whole point is to
avoid allocation effects.  Each is tested against the mutation.
"""

from __future__ import annotations

import ast
import pathlib
from itertools import permutations

import numpy as np
import pandas as pd
import pytest

from invest_ml.train import trial25_scarcity_mechanism as t25
from invest_ml.train.mvp_run import Window


def test_folds_match_the_preregistered_schedule() -> None:
    """Expanding train, previous year selects, that year evaluates."""
    years = [f[0] for f in t25.FOLDS]
    assert years == [2017, 2018, 2019, 2020, 2021]
    for year, train, select, evaluate in t25.FOLDS:
        assert train.as_dict() == {"start": "2015-01-01", "end": f"{year - 2}-12-31"}
        assert select.as_dict() == {
            "start": f"{year - 1}-01-01",
            "end": f"{year - 1}-12-31",
        }
        assert evaluate.as_dict() == {"start": f"{year}-01-01", "end": f"{year}-12-31"}


def test_constants_match_the_preregistration() -> None:
    assert t25.SEEDS == (1, 2, 3, 4, 5)
    assert t25.PRIMARY_Q == 0.99
    assert t25.MIN_SIGNAL_ROWS == 30
    assert t25.ALPHA == 0.05
    assert t25.SCHEMA == "invest_ml.scarcity_mechanism/v1"
    assert t25.SCHEMA != "invest_ml.mvp_screen/v1"


def test_the_mechanism_layer_never_touches_the_portfolio() -> None:
    """The estimand is a raw-row proportion; allocation is collinear with the axis.

    On scarce days nearly every signal fills, on abundant days slot competition
    keeps only the top scores -- so a portfolio win rate would mix the pattern's
    decay with fill dynamics.  Importing the simulator at all is the first step
    toward that mistake.
    """
    tree = ast.parse(pathlib.Path(t25.__file__).read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
            imported += [f"{node.module}.{a.name}" for a in node.names]

    assert not [m for m in imported if "portfolio" in m], imported
    assert not [m for m in imported if m.endswith(".simulate")], imported


def _panel(symbols: list[str], periods: int) -> pd.DataFrame:
    dates = pd.date_range("2015-01-05", periods=periods, freq="B", tz="UTC")
    idx = pd.MultiIndex.from_product([dates, symbols], names=["date", "symbol"])
    return pd.DataFrame({"close": 1.0}, index=idx).sort_index()


def test_resolution_date_is_lookahead_bars_ahead_on_the_symbols_own_calendar() -> None:
    panel = _panel(["A"], 10)
    resolves = t25.resolution_dates(panel, 3)
    dates = panel.index.get_level_values("date")
    assert resolves.iloc[0] == dates[3]
    assert resolves.iloc[6] == dates[9]
    # The last three rows have no bar three ahead, so they resolve nowhere.
    assert resolves.iloc[7:].isna().all()


def test_resolution_uses_each_symbols_own_bars_not_the_panel_calendar() -> None:
    """A symbol that did not trade on a day never had that bar to resolve on."""
    dates = pd.date_range("2015-01-05", periods=6, freq="B", tz="UTC")
    rows = [(d, "A") for d in dates] + [(d, "B") for d in dates[::2]]
    idx = pd.MultiIndex.from_tuples(sorted(rows), names=["date", "symbol"])
    panel = pd.DataFrame({"close": 1.0}, index=idx)

    resolves = t25.resolution_dates(panel, 2)
    assert resolves.loc[(dates[0], "A")] == dates[2]
    # B trades every other day, so two of ITS bars ahead is four calendar bars.
    assert resolves.loc[(dates[0], "B")] == dates[4]


def test_segment_excludes_a_row_whose_label_path_leaves_the_segment() -> None:
    """The boundary leak a walk-forward exists to close.

    Without this, a fold's training labels are partly drawn from bars that belong
    to the next fold's select or evaluate year -- the same class of error as the
    execution-clock look-ahead.
    """
    panel = _panel(["A"], 12)
    dates = pd.DatetimeIndex(panel.index.get_level_values("date"))
    resolves = t25.resolution_dates(panel, 3)
    window = Window(str(dates[0].date()), str(dates[5].date()))

    mask = t25.segment_mask(dates, resolves, window)
    kept = dates[mask]

    assert list(kept) == list(dates[:3])
    # dates[3..5] are inside the window by decision date but resolve past its end.
    assert dates[3] not in set(kept)


def test_segment_excludes_rows_that_never_resolve() -> None:
    panel = _panel(["A"], 6)
    dates = pd.DatetimeIndex(panel.index.get_level_values("date"))
    resolves = t25.resolution_dates(panel, 4)
    window = Window(str(dates[0].date()), str(dates[-1].date()))
    mask = t25.segment_mask(dates, resolves, window)
    assert mask.sum() == 2


def test_spearman_is_one_on_a_perfect_ordering_and_handles_ties() -> None:
    assert t25.spearman_rho([1, 2, 3, 4, 5], [10, 20, 30, 40, 50]) == pytest.approx(1.0)
    assert t25.spearman_rho([1, 2, 3, 4, 5], [50, 40, 30, 20, 10]) == pytest.approx(-1.0)
    tied = t25.spearman_rho([1, 1, 3, 4, 5], [10, 20, 30, 40, 50])
    assert -1.0 < tied < 1.0


def test_a_constant_series_makes_the_correlation_undefined_not_zero() -> None:
    """Reporting 0.0 would read as "no relationship", which is a finding."""
    with pytest.raises(t25.Trial25Error, match="constant"):
        t25.spearman_rho([1, 1, 1, 1, 1], [1, 2, 3, 4, 5])


def test_exact_p_enumerates_all_120_orderings() -> None:
    result = t25.exact_one_sided_p([1, 2, 3, 4, 5], [1, 2, 3, 4, 5])
    assert result["permutations"] == 120
    assert result["rho_observed"] == pytest.approx(1.0)
    # A perfect ordering is beaten by none and matched only by itself.
    assert result["p_exact"] == pytest.approx(1 / 120)


def test_exact_p_is_one_sided_in_the_preregistered_direction() -> None:
    """Perfectly inverted ranks must be the least significant result, not the most."""
    inverted = t25.exact_one_sided_p([1, 2, 3, 4, 5], [5, 4, 3, 2, 1])
    assert inverted["rho_observed"] == pytest.approx(-1.0)
    assert inverted["p_exact"] == pytest.approx(1.0)


def test_exact_p_matches_a_brute_force_count() -> None:
    x = [0.010, 0.004, 0.009, 0.001, 0.007]
    y = [0.17, 0.05, 0.12, 0.002, 0.09]
    observed = t25.spearman_rho(x, y)
    expected = sum(
        1 for p in permutations(y) if t25.spearman_rho(x, list(p)) >= observed - 1e-12
    ) / 120
    assert t25.exact_one_sided_p(x, y)["p_exact"] == pytest.approx(expected)


def _record(year: int, seed: int, breadth: float, lift: float, rows: int = 100) -> dict:
    return {
        "year": year,
        "seed": seed,
        "by_q": {
            "q99": {
                "annual_breadth": breadth,
                "annual_lift": lift,
                "signal_rows": rows,
                "high_score_success": 0.4,
                "threshold_value": 0.5,
            }
        },
    }


def _monotone_records(rows: int = 100) -> list[dict]:
    out = []
    for i, year in enumerate((2017, 2018, 2019, 2020, 2021)):
        for seed in t25.SEEDS:
            out.append(_record(year, seed, 0.002 * (i + 1), 0.01 * (i + 1), rows))
    return out


def test_aggregate_takes_an_unweighted_median_per_year() -> None:
    records = [
        _record(2017, 1, 0.001, 0.01),
        _record(2017, 2, 0.002, 0.05),
        _record(2017, 3, 0.003, 0.02),
        _record(2017, 4, 0.004, 0.03),
        _record(2017, 5, 0.005, 0.04),
    ]
    out = t25.aggregate(records, "q99")
    assert out[2017]["breadth_year"] == pytest.approx(0.003)
    assert out[2017]["lift_year"] == pytest.approx(0.03)


def test_aggregate_does_not_round_before_taking_the_median() -> None:
    """Rounding first would let a display choice move the estimate."""
    records = [_record(2017, s, 0.001, 0.0104 + s * 1e-6) for s in t25.SEEDS]
    assert t25.aggregate(records, "q99")[2017]["lift_year"] != pytest.approx(0.01, abs=1e-9)


def test_support_gate_fails_when_any_seed_fold_is_below_the_floor() -> None:
    records = _monotone_records()
    records[7]["by_q"]["q99"]["signal_rows"] = t25.MIN_SIGNAL_ROWS - 1
    gate = t25.support_gate(records, "q99")
    assert gate["passed"] is False
    assert gate["below"][0]["signal_rows"] == t25.MIN_SIGNAL_ROWS - 1


def test_a_thin_fold_makes_the_trial_not_testable_rather_than_failed() -> None:
    """"Not enough signal to measure" is not the same finding as "no relationship"."""
    records = _monotone_records()
    records[0]["by_q"]["q99"]["signal_rows"] = 5
    decision = t25.decide(
        t25.aggregate(records, "q99"), t25.support_gate(records, "q99")
    )
    assert decision["go"] is False
    assert decision["mechanism_status"] == "not_testable"


def test_a_perfectly_monotone_result_passes() -> None:
    records = _monotone_records()
    decision = t25.decide(
        t25.aggregate(records, "q99"), t25.support_gate(records, "q99")
    )
    assert decision["go"] is True
    assert decision["mechanism_status"] == "mechanism_pass"
    assert decision["test"]["p_exact"] == pytest.approx(1 / 120)


def test_one_year_out_of_order_is_enough_to_fail_at_five_points() -> None:
    """Documents the cost of the pre-registered alpha, so nobody relaxes it later.

    With five folds the one-sided exact test needs near-perfect rank agreement.
    That is deliberate, and a run that misses it must be reported as a fail --
    not as a reason to revisit the threshold.
    """
    records = _monotone_records()
    for r in records:
        if r["year"] == 2018:
            r["by_q"]["q99"]["annual_lift"] = 0.05
        if r["year"] == 2021:
            r["by_q"]["q99"]["annual_lift"] = 0.02
    decision = t25.decide(
        t25.aggregate(records, "q99"), t25.support_gate(records, "q99")
    )
    assert decision["go"] is False
    assert decision["mechanism_status"] == "mechanism_fail"
    assert decision["test"]["p_exact"] > t25.ALPHA


def test_flat_breadth_is_disclosed_without_changing_the_bit() -> None:
    """A flat series means there was nothing to test, not that the test failed."""
    records = []
    for i, year in enumerate((2017, 2018, 2019, 2020, 2021)):
        for seed in t25.SEEDS:
            records.append(_record(year, seed, 0.002, 0.01 * (i + 1)))
    decision = t25.decide(
        t25.aggregate(records, "q99"), t25.support_gate(records, "q99")
    )
    assert decision["go"] is False
    assert decision["mechanism_status"] == "not_testable"


def test_breadth_spread_is_reported_on_a_normal_run() -> None:
    decision = t25.decide(
        t25.aggregate(_monotone_records(), "q99"),
        t25.support_gate(_monotone_records(), "q99"),
    )
    assert decision["no_variation_observed"] is False
    assert decision["breadth_spread"] == pytest.approx(0.008)
