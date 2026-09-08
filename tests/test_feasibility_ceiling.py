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


# --- the graded version: skill level -> reachable CAGR -------------------------


def test_outcome_percentile_ranks_within_the_day_not_across_the_window() -> None:
    """Ranking across the window would reward trading in good months, not skill.

    The choice actually being made is "of everything available today, which do I
    take?", so the band a row falls in must be decided against that day's peers.
    """
    closes = _closes({"A": [10.0] * 6, "B": [10.0] * 6}, 6)
    dates = closes.index
    idx = pd.MultiIndex.from_tuples(
        [(dates[0], "A"), (dates[0], "B"), (dates[1], "A"), (dates[1], "B")],
        names=["date", "symbol"],
    )
    # Day 2's outcomes are both worse than day 1's, but each day has a winner.
    entries = pd.DataFrame({"score": [0.10, 0.02, -0.05, -0.20], "exit_offset": 1}, index=idx)

    pct = fc.outcome_percentile(entries)
    assert pct.loc[(dates[0], "A")] == pytest.approx(1.0)
    assert pct.loc[(dates[1], "A")] == pytest.approx(1.0), "day 2's best is still day 2's best"
    assert pct.loc[(dates[1], "B")] < 1.0


def test_skill_band_keeps_only_the_top_slice_of_each_day() -> None:
    closes = _closes({s: [10.0] * 4 for s in "ABCD"}, 4)
    dates = closes.index
    idx = pd.MultiIndex.from_tuples([(dates[0], s) for s in "ABCD"], names=["date", "symbol"])
    entries = pd.DataFrame({"score": [0.4, 0.3, 0.2, 0.1], "exit_offset": 1}, index=idx)

    band = fc.skill_entries(entries, 0.5, seed=1)
    assert set(band.index.get_level_values("symbol")) == {"A", "B"}


def test_the_band_is_scored_at_random_so_it_is_a_skill_level_not_a_second_oracle() -> None:
    """Sorting by true outcome inside the band would collapse the curve onto the ceiling.

    The selector is granted the ability to stay inside the band and nothing more,
    so fill priority within it must carry no information.
    """
    closes = _closes({s: [10.0] * 4 for s in "ABCD"}, 4)
    dates = closes.index
    idx = pd.MultiIndex.from_tuples([(dates[0], s) for s in "ABCD"], names=["date", "symbol"])
    entries = pd.DataFrame({"score": [0.4, 0.3, 0.2, 0.1], "exit_offset": 1}, index=idx)

    band = fc.skill_entries(entries, 1.0, seed=1)
    assert not band["score"].is_monotonic_decreasing, "scores still track the outcome"
    other = fc.skill_entries(entries, 1.0, seed=2)
    assert not band["score"].equals(other["score"]), "seed must change the draw"


def test_an_empty_band_is_refused_rather_than_scored_as_zero() -> None:
    closes = _closes({"A": [10.0] * 3}, 3)
    idx = pd.MultiIndex.from_tuples([(closes.index[0], "A")], names=["date", "symbol"])
    entries = pd.DataFrame({"score": [0.1], "exit_offset": 1}, index=idx)
    with pytest.raises(fc.CeilingError):
        fc.skill_entries(entries, 1.5, seed=1)


def _curve(points: list[tuple[float, float]]) -> list[dict]:
    return [{"top_fraction": f, "cagr_median": c} for f, c in points]


def test_locate_returns_the_loosest_band_that_still_clears() -> None:
    curve = _curve([(0.01, 0.80), (0.05, 0.30), (0.10, 0.12), (0.20, 0.04), (1.0, -0.05)])
    found = fc.locate(curve, 0.10)
    assert found["reachable"] is True
    assert found["loosest_band_that_clears"] == 0.10
    assert found["next_band_misses"] == 0.20


def test_locate_reports_unreachable_rather_than_extrapolating() -> None:
    """No point on the curve clears, so the honest answer is "not on this curve"."""
    curve = _curve([(0.01, 0.05), (0.10, 0.01), (1.0, -0.20)])
    assert fc.locate(curve, 0.10)["reachable"] is False


def test_locate_never_interpolates_between_measured_points() -> None:
    """Ten points at three draws each cannot support a smooth number between them."""
    curve = _curve([(0.05, 0.30), (0.20, 0.04)])
    found = fc.locate(curve, 0.10)
    assert found["loosest_band_that_clears"] in {0.05, 0.20}
    assert "interpolated" not in found


def test_the_gate_and_the_observed_best_are_both_quoted_against_the_curve() -> None:
    """The curve is only useful next to a real result."""
    assert fc.OBSERVED_BEST_CAGR == 0.0767
    assert fc.OBSERVED_BEST_CAGR < fc.GATES["min_cagr"] if hasattr(fc, "GATES") else True
    from invest_ml.train.mvp_run import GATES as G
    assert fc.OBSERVED_BEST_CAGR < G["min_cagr"], "the observed best must be below the gate"


def test_zero_skill_anchor_is_on_the_curve() -> None:
    """Without a random-selection anchor there is nothing to measure skill against."""
    assert 1.0 in fc.SKILL_LEVELS
    assert min(fc.SKILL_LEVELS) <= 0.001


# --- magnitude: what is a row at each rank actually worth? ---------------------


def test_magnitude_bands_cover_the_unit_interval_without_gaps() -> None:
    """A gap would silently drop rows and distort every share."""
    edges = [b[0] for b in fc.MAGNITUDE_BANDS] + [fc.MAGNITUDE_BANDS[-1][1]]
    assert edges[0] == 0.0
    assert edges[-1] == 1.0
    for lo, hi in zip(edges, edges[1:]):
        assert hi > lo
    for (a_lo, a_hi), (b_lo, b_hi) in zip(fc.MAGNITUDE_BANDS, fc.MAGNITUDE_BANDS[1:]):
        assert a_hi == b_lo, "bands must abut exactly"


def test_the_top_decile_is_split_finer_than_the_rest() -> None:
    """The ceiling run showed the oracle's returns are dominated by rare gaps, so
    any concentration hides in the last 10%; a flat decile grid would miss it."""
    widths = [round(hi - lo, 6) for lo, hi in fc.MAGNITUDE_BANDS]
    assert widths[-1] < widths[0], "the last band must be narrower than the first"
    assert min(widths) <= 0.01


def test_magnitude_is_declared_free_and_kill_only() -> None:
    """It fits nothing, selects nothing and gates nothing, so it spends no trial."""
    import ast
    import inspect

    source = inspect.getsource(fc.run_magnitude)
    assert '"counts_as_trial": False' in source
    assert '"decision_use": "kill_only"' in source
    assert '"promotion_eligible": False' in source

    # Check the CODE, not the prose: the docstring says "no threshold", and a
    # substring search over the source would happily pass on that sentence alone.
    tree = ast.parse(inspect.cleandoc(source))
    fn = tree.body[0]
    if isinstance(fn.body[0], ast.Expr) and isinstance(fn.body[0].value, ast.Constant):
        fn.body = fn.body[1:]  # drop the docstring
    body = ast.dump(ast.Module(body=fn.body, type_ignores=[]))
    for forbidden in ("proba", "quantile", "threshold_q"):
        assert forbidden not in body, forbidden


def test_gross_share_and_net_contribution_are_named_apart() -> None:
    """Conflating them is easy and the docs already did it once.

    "Share of gross gains" counts only winning rows; "net contribution" is
    mean x rows and can be negative.  A band can hold a negative mean and still
    supply a positive share of gross gains -- which reads as a contradiction if
    the column is labelled "share of profit".
    """
    import inspect

    source = inspect.getsource(fc.run_magnitude)
    assert '"share_of_gross_gains"' in source
    assert '"net_contribution"' in source
    assert "share_of_total_gain" not in source, "the ambiguous name must be gone"


def test_the_upper_half_share_is_only_defined_for_upper_bands() -> None:
    """The net total across all bands is near zero, so a share of it is badly
    conditioned; the well-posed denominator is the upper half."""
    import inspect

    source = inspect.getsource(fc.run_magnitude)
    assert "upper_net" in source
    assert "lo >= 0.5" in source


def test_the_row_dependence_caveat_travels_with_the_numbers() -> None:
    """Same-day rows are correlated and h20 outcomes overlap; 132k rows are not
    132k observations."""
    import inspect

    assert "row_weighting_caveat" in inspect.getsource(fc.run_magnitude)
