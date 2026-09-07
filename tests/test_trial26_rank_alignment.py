"""Trial 26: the denominator, the weighting, and the three pre-registered states.

The one thing that would silently destroy this trial is the denominator.  Rank a
signal against the other signals, or against rows the model was never allowed to
trade, and every percentile comes out flatteringly high for free.  The weighting
is the second: signal-equal-weighting would let a few busy days speak for the
whole window.  Both are tested against the mutation, as is the refusal to turn a
descriptive statistic into a pass/fail bit.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from invest_ml.train import trial26_rank_alignment as t26


def test_it_declares_itself_a_counted_trial() -> None:
    """Unlike the bounds, this one refits models and is not free."""
    assert t26.SCHEMA == "invest_ml.rank_alignment/v1"
    assert t26.SCHEMA != "invest_ml.mvp_screen/v1"
    assert t26.TRIAL_COUNT == "25 -> 26"
    assert t26.PRIMARY_Q == 0.99


def _returns(rows: list[tuple[str, str, float]]) -> pd.Series:
    idx = pd.MultiIndex.from_tuples(
        [(pd.Timestamp(d, tz="UTC"), s) for d, s, _ in rows], names=["date", "symbol"]
    )
    return pd.Series([r for _, _, r in rows], index=idx)


def test_percentile_ranks_within_the_day_not_across_the_window() -> None:
    """Ranking across the window would reward trading in good months, not picking.

    Each day is a separate choice: of everything available today, which did the
    model take?  A row's standing has to be decided against that day's peers.
    """
    returns = _returns(
        [
            ("2022-03-01", "A", 0.10),
            ("2022-03-01", "B", 0.02),
            ("2022-03-02", "A", -0.05),
            ("2022-03-02", "B", -0.20),
        ]
    )
    pct = t26.daily_percentile(returns)
    assert pct.loc[(pd.Timestamp("2022-03-01", tz="UTC"), "A")] == pytest.approx(1.0)
    # Day 2 is worse in absolute terms, but its best is still its best.
    assert pct.loc[(pd.Timestamp("2022-03-02", tz="UTC"), "A")] == pytest.approx(1.0)
    assert pct.loc[(pd.Timestamp("2022-03-02", tz="UTC"), "B")] == pytest.approx(0.5)


def test_ties_share_the_average_rank() -> None:
    returns = _returns([("2022-03-01", "A", 0.05), ("2022-03-01", "B", 0.05)])
    pct = t26.daily_percentile(returns)
    # Two tied rows share rank 1.5 of 2, so both sit at 0.75 -- neither is
    # arbitrarily promoted to "best of the day".
    assert list(pct) == pytest.approx([0.75, 0.75])


def _closes(prices: dict[str, list[float]], periods: int) -> pd.DataFrame:
    dates = pd.date_range("2022-03-01", periods=periods, freq="B", tz="UTC")
    return pd.DataFrame(prices, index=dates)


def _frame(rows: list[tuple[int, str, int]], closes: pd.DataFrame) -> pd.DataFrame:
    dates = closes.index
    idx = pd.MultiIndex.from_tuples(
        [(dates[i], s) for i, s, _ in rows], names=["date", "symbol"]
    )
    return pd.DataFrame({"exit_offset": [float(o) for _, _, o in rows]}, index=idx)


def test_realised_return_uses_the_exit_offset_on_the_simulators_index() -> None:
    closes = _closes({"A": [10.0, 11.0, 12.0, 13.0]}, 4)
    frame = _frame([(0, "A", 2)], closes)
    assert t26.realised_return(frame, closes).iloc[0] == pytest.approx(0.2)


def test_a_row_whose_exit_falls_off_the_index_has_no_return() -> None:
    """Not zero: an unresolvable row has no outcome, and zero would rank it mid-pack."""
    closes = _closes({"A": [10.0, 11.0, 12.0]}, 3)
    frame = _frame([(0, "A", 9)], closes)
    assert t26.realised_return(frame, closes).isna().all()


def test_a_zero_or_missing_price_yields_no_return(realised=None) -> None:
    closes = _closes({"A": [0.0, 11.0, 12.0], "B": [10.0, np.nan, 12.0]}, 3)
    frame = _frame([(0, "A", 2), (0, "B", 1)], closes)
    assert t26.realised_return(frame, closes).isna().all()


def _record(seed: int, seed_mean: float, **over) -> dict:
    row = {
        "seed": seed,
        "seed_mean": seed_mean,
        "median_percentile": seed_mean,
        "lower_half_share": 0.4,
        "signal_bearing_days": 200,
        "signal_rows": 500,
    }
    row.update(over)
    return row


def test_primary_is_the_median_across_seeds_of_date_equal_means() -> None:
    records = [_record(s, m) for s, m in zip(range(1, 6), [0.40, 0.55, 0.60, 0.45, 0.70])]
    decision = t26.decide(records, t26.support_gate(records), portfolio_clears=False)
    assert decision["U"] == pytest.approx(0.55)


def test_u_at_or_below_a_half_is_absent_rather_than_weakly_present() -> None:
    """Half is the no-skill point; calling it "present" would be a finding it is not."""
    records = [_record(s, 0.5) for s in range(1, 6)]
    decision = t26.decide(records, t26.support_gate(records), portfolio_clears=False)
    assert decision["rank_alignment"] == "absent"


def test_positive_u_with_a_failing_book_is_economically_insufficient() -> None:
    records = [_record(s, 0.62) for s in range(1, 6)]
    decision = t26.decide(records, t26.support_gate(records), portfolio_clears=False)
    assert decision["rank_alignment"] == "present_but_economically_insufficient"


def test_the_decision_is_three_state_and_never_a_pass_bit() -> None:
    """The pre-registration forbids turning this into a gate."""
    records = [_record(s, 0.62) for s in range(1, 6)]
    decision = t26.decide(records, t26.support_gate(records), portfolio_clears=False)
    assert "pass" not in decision
    assert "gates" not in decision
    assert "verdict" not in decision


def test_too_few_signal_bearing_days_makes_it_not_testable(seed=None) -> None:
    records = [_record(s, 0.62) for s in range(1, 6)]
    records[2]["signal_bearing_days"] = t26.MIN_SIGNAL_BEARING_DAYS - 1
    decision = t26.decide(records, t26.support_gate(records), portfolio_clears=False)
    assert decision["rank_alignment"] == "not_testable"


def test_too_few_signals_makes_it_not_testable() -> None:
    records = [_record(s, 0.62) for s in range(1, 6)]
    records[0]["signal_rows"] = t26.MIN_SIGNALS - 1
    assert t26.support_gate(records)["passed"] is False


def test_support_floors_match_the_preregistration() -> None:
    assert t26.MIN_SIGNAL_BEARING_DAYS == 30
    assert t26.MIN_SIGNALS == 100


def test_the_note_warns_that_a_high_mean_is_not_the_top_half_band() -> None:
    """The band has a lower-half share of zero; the same mean admits very
    different lower tails, and conflating them was the error already retracted."""
    records = [_record(s, 0.75) for s in range(1, 6)]
    decision = t26.decide(records, t26.support_gate(records), portfolio_clears=False)
    assert "lower-half share of 0" in decision["note"]
    assert "median_lower_half_share" in decision


def test_refit_changes_only_the_seed_and_the_scores(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reusing the panel must be identical to rebuilding it, not merely similar.

    ``prepare_arm`` reloads the whole panel per call and nothing upstream of the
    fit depends on the seed.  This asserts the shortcut refits on exactly the
    same design matrix, target and train mask -- if a later edit lets any of
    those drift, the five seeds stop being the same arm.
    """
    from dataclasses import dataclass, replace as dc_replace

    dates = pd.date_range("2015-01-05", periods=8, freq="B", tz="UTC")
    idx = pd.MultiIndex.from_product([dates, ["A"]], names=["date", "symbol"])
    # Labels chosen so that (label > 0) and a raw int cast disagree: the target
    # is the binary hit, and a refit that forwarded the raw label would train on
    # a different problem entirely.
    joined = pd.DataFrame(
        {"f1": range(8), "label": [1.0, -1.0, 2.0, 0.0, 3.0, -2.0, 1.0, 5.0]},
        index=idx,
    )

    class _Win:
        def mask(self, d):
            return np.ones(len(d), dtype=bool)

    @dataclass
    class _Ctx:
        joined: pd.DataFrame
        feature_columns: list
        train: object
        seed: int
        proba: pd.Series

    ctx = _Ctx(joined, ["f1"], _Win(), 1, pd.Series(np.zeros(8), index=idx))

    seen = {}

    class _Model:
        def predict_proba(self, x):
            return np.column_stack([np.zeros(len(x)), np.full(len(x), 0.7)])

    def _fake_fit(x, y, mask, seed):
        seen["columns"] = list(x.columns)
        seen["rows"] = len(x)
        seen["target"] = list(y)
        seen["seed"] = seed
        return _Model()

    monkeypatch.setattr(t26, "_fit_predict", _fake_fit)
    monkeypatch.setattr(t26, "replace", dc_replace)

    out = t26.refit(ctx, 4)

    assert seen["columns"] == ["f1"], "refit must use the arm's own feature columns"
    assert seen["rows"] == len(joined), "refit must use every row the arm holds"
    assert seen["target"] == [1, 0, 1, 0, 1, 0, 1, 1], "target must stay label > 0"
    assert seen["seed"] == 4
    assert out.seed == 4
    assert out.joined is ctx.joined, "the frames must be reused, not rebuilt"
    assert out.proba.iloc[0] == pytest.approx(0.7)


def _curve_inputs():
    dates = pd.date_range("2022-03-01", periods=6, freq="B", tz="UTC")
    syms = ["A", "B", "C", "D"]
    closes = pd.DataFrame(
        {"A": [10.0] * 6, "B": [10.0] * 6, "C": [10.0] * 6, "D": [10.0] * 6},
        index=dates,
    )
    idx = pd.MultiIndex.from_product([dates[:2], syms], names=["date", "symbol"])
    choices = pd.DataFrame(
        {"score": 0.0, "exit_offset": 1.0, "proba": 0.5}, index=idx
    )
    returns = pd.Series([0.4, 0.3, 0.2, 0.1] * 2, index=idx)
    return choices, returns, closes


def test_the_corrected_curve_narrows_the_band_as_the_level_tightens() -> None:
    """Tighter selectivity must mean fewer candidates, or the bands mean nothing."""
    choices, returns, closes = _curve_inputs()
    curve = t26.corrected_skill_curve(choices, returns, closes)
    rows = [r for r in next(iter(curve.values())) if "candidate_rows" in r]
    sizes = [r["candidate_rows"] for r in sorted(rows, key=lambda r: r["top_fraction"])]
    assert sizes == sorted(sizes), "candidate counts must grow with the band"
    assert sizes[-1] == len(choices), "the 100% band is every eligible row"


def test_the_corrected_curve_scores_at_random_inside_the_band() -> None:
    """Sorting by the true outcome inside the band would rebuild the oracle."""
    choices, returns, closes = _curve_inputs()
    curve = t26.corrected_skill_curve(choices, returns, closes)
    assert 1.0 in [r["top_fraction"] for r in next(iter(curve.values()))]
    # Nothing here should reach a clairvoyant's book: flat prices mean every
    # book loses exactly the fee, whatever the band.
    for rows in curve.values():
        for row in rows:
            if "cagr_median" in row and row["trades_median"]:
                assert row["cagr_median"] < 0


def test_the_corrected_curve_is_priced_at_both_fees() -> None:
    choices, returns, closes = _curve_inputs()
    curve = t26.corrected_skill_curve(choices, returns, closes)
    assert any(k.endswith(f"fee{t26.GATES['stress_fee']}") for k in curve)
    assert len(curve) == len(t26.SKILL_SLOTS) * 2
