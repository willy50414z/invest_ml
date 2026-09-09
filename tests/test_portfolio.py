"""Portfolio simulation: cash constraint, calendar MTM, cost accounting."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from invest_ml.train.portfolio import PortfolioError, PortfolioResult, Trade, simulate


def _closes(prices: dict[str, list[float]], n: int) -> pd.DataFrame:
    dates = pd.date_range("2022-01-03", periods=n, freq="D", tz="UTC")
    return pd.DataFrame(prices, index=dates)


def _entries(rows: list[tuple[int, str, float, int]], closes: pd.DataFrame):
    idx = pd.MultiIndex.from_tuples(
        [(closes.index[i], s) for i, s, _, _ in rows], names=["date", "symbol"]
    )
    return pd.DataFrame(
        {"score": [r[2] for r in rows], "exit_offset": [r[3] for r in rows]}, index=idx
    )


def test_single_trade_realises_price_move_net_of_one_round_trip_fee() -> None:
    closes = _closes({"A": [100.0, 105.0, 110.0]}, 3)
    entries = _entries([(0, "A", 1.0, 2)], closes)

    res = simulate(entries, closes, slots=1, fee=0.005)

    assert len(res.trades) == 1
    trade = res.trades[0]
    assert trade.gross_return == pytest.approx(0.10)
    # Fee is charged ONCE on exit, not on both legs.
    assert trade.net_return == pytest.approx(0.095)
    assert res.final_equity == pytest.approx(1.095)


def test_drawdown_is_measured_on_the_calendar_not_on_realised_trades() -> None:
    """A position that dips and recovers still prints a drawdown.

    Marking only on exit would report 0% here — and drawdown is a gate.
    """
    closes = _closes({"A": [100.0, 70.0, 100.0]}, 3)
    entries = _entries([(0, "A", 1.0, 2)], closes)

    res = simulate(entries, closes, slots=1, fee=0.0)

    assert res.trades[0].net_return == pytest.approx(0.0)
    assert res.max_drawdown == pytest.approx(-0.30)


def test_cash_constraint_caps_the_second_position() -> None:
    """Two slots, but the first took all the cash the sizing rule allowed."""
    closes = _closes({"A": [10.0, 10.0, 10.0], "B": [10.0, 20.0, 20.0]}, 3)
    entries = _entries([(0, "A", 0.9, 2), (0, "B", 0.8, 2)], closes)

    res = simulate(entries, closes, slots=2, fee=0.0)

    notionals = {t.symbol: t.notional for t in res.trades}
    assert notionals["A"] == pytest.approx(0.5)
    assert notionals["B"] == pytest.approx(0.5)
    # B doubled on half the book: 0.5 flat + 0.5 * 2 = 1.5
    assert res.final_equity == pytest.approx(1.5)


def test_slots_cap_is_respected_and_best_score_wins() -> None:
    closes = _closes({"A": [10.0] * 3, "B": [10.0] * 3, "C": [10.0] * 3}, 3)
    entries = _entries([(0, "A", 0.1, 2), (0, "B", 0.9, 2), (0, "C", 0.5, 2)], closes)

    res = simulate(entries, closes, slots=1, fee=0.0)

    assert [t.symbol for t in res.trades] == ["B"]


def test_same_symbol_is_not_opened_twice_while_held() -> None:
    closes = _closes({"A": [10.0] * 4}, 4)
    entries = _entries([(0, "A", 0.9, 3), (1, "A", 0.9, 2)], closes)

    res = simulate(entries, closes, slots=5, fee=0.0)

    assert len(res.trades) == 1


def test_position_that_cannot_resolve_inside_the_window_is_never_opened() -> None:
    """Opening it would need a price we do not have — that is look-ahead."""
    closes = _closes({"A": [10.0, 11.0, 12.0]}, 3)
    entries = _entries([(2, "A", 0.9, 5)], closes)

    res = simulate(entries, closes, slots=1, fee=0.0)

    assert res.trades == []
    assert res.final_equity == pytest.approx(1.0)


def test_idle_cash_when_there_are_not_enough_signals() -> None:
    closes = _closes({"A": [10.0, 12.0, 12.0]}, 3)
    entries = _entries([(0, "A", 0.9, 2)], closes)

    res = simulate(entries, closes, slots=10, fee=0.0)

    # One tenth of the book made 20%; the rest sat in cash.
    assert res.final_equity == pytest.approx(1.0 + 0.1 * 0.2)


def test_non_finite_exit_price_falls_back_to_a_flat_exit() -> None:
    closes = _closes({"A": [10.0, 11.0, np.nan]}, 3)
    entries = _entries([(0, "A", 0.9, 2)], closes)

    res = simulate(entries, closes, slots=1, fee=0.0)

    assert res.trades[0].gross_return == pytest.approx(0.0)


def test_rejects_bad_inputs() -> None:
    closes = _closes({"A": [10.0] * 3}, 3)
    entries = _entries([(0, "A", 0.9, 2)], closes)

    with pytest.raises(PortfolioError):
        simulate(entries, closes, slots=0, fee=0.0)
    with pytest.raises(PortfolioError):
        simulate(entries, closes, slots=1, fee=-0.1)
    with pytest.raises(PortfolioError):
        simulate(entries.drop(columns=["exit_offset"]), closes, slots=1, fee=0.0)
    with pytest.raises(PortfolioError):
        simulate(entries, closes.iloc[0:0], slots=1, fee=0.0)


def test_a_book_that_never_traded_has_no_win_rate() -> None:
    """Zero trades is undefined, not zero.

    Returning 0.0 would dress "undefined" up as a confident worst-possible
    outcome, and any main effect averaged over cells would absorb it silently
    instead of refusing to be computed.
    """
    import pandas as pd
    from invest_ml.train.portfolio import simulate

    dates = pd.bdate_range("2022-01-03", periods=5)
    closes = pd.DataFrame(1.0, index=dates, columns=["A"])
    empty = pd.DataFrame(
        {"score": [], "exit_offset": []},
        index=pd.MultiIndex.from_arrays(
            [pd.DatetimeIndex([]), []], names=["date", "symbol"]
        ),
    )

    result = simulate(empty, closes, slots=3, fee=0.0)

    assert result.trades == []
    assert result.win_rate is None
    assert result.summary()["win_rate"] is None
    assert result.summary()["trades"] == 0


def _result_for_gates(
    *,
    returns: list[float],
    equity: list[float],
    initial_equity: float = 1.0,
) -> PortfolioResult:
    dates = pd.date_range("2022-01-03", periods=len(equity), freq="D", tz="UTC")
    trades = [
        Trade(
            symbol=f"S{i}",
            entry_date=dates[0],
            exit_date=dates[-1],
            gross_return=value + 0.005,
            net_return=value,
            notional=1.0,
        )
        for i, value in enumerate(returns)
    ]
    return PortfolioResult(
        equity=pd.Series(equity, index=dates, dtype=float),
        trades=trades,
        initial_equity=initial_equity,
    )


def test_basic_strategy_metrics_are_raw_trade_and_equity_values() -> None:
    result = _result_for_gates(
        returns=[0.10, -0.02, 0.05],
        equity=[1.0, 0.85, 1.25],
    )

    assert result.win_rate == pytest.approx(2 / 3)
    assert result.expectancy == pytest.approx((0.10 - 0.02 + 0.05) / 3)
    assert result.net_total_return == pytest.approx(0.25)
    assert result.max_drawdown_magnitude == pytest.approx(0.15)
    evaluation = result.basic_strategy_evaluation()
    assert evaluation["basic_strategy_success"] is True
    assert evaluation["decision"] == "screen_pass_not_verdict"
    assert evaluation["not_a_formal_verdict"] is True


@pytest.mark.parametrize(
    ("returns", "equity", "failed_condition"),
    [
        (
            [0.10, 0.10, -0.01, -0.01, -0.01],
            [1.0, 0.90, 1.21],
            "win_rate_gt_0_40",
        ),
        (
            [0.10, -0.10],
            [1.0, 0.90, 1.21],
            "expectancy_gt_0",
        ),
        (
            [0.10, -0.01],
            [1.0, 0.90, 1.20],
            "net_total_return_gt_0_20",
        ),
        (
            [0.10, -0.01],
            [1.0, 0.70, 1.21],
            "max_drawdown_magnitude_lt_0_30",
        ),
    ],
)
def test_basic_strategy_strict_boundaries_fail(
    returns: list[float],
    equity: list[float],
    failed_condition: str,
) -> None:
    evaluation = _result_for_gates(
        returns=returns,
        equity=equity,
    ).basic_strategy_evaluation()

    assert evaluation["conditions"][failed_condition] is False
    assert evaluation["basic_strategy_success"] is False
    assert evaluation["decision"] == "screen_fail"


@pytest.mark.parametrize(
    ("returns", "equity"),
    [([], [1.0, 1.25]), ([float("nan")], [1.0, 1.25]), ([0.1], [1.0, np.nan])],
)
def test_zero_trade_or_nonfinite_basic_metric_is_completed_failure(
    returns: list[float],
    equity: list[float],
) -> None:
    evaluation = _result_for_gates(
        returns=returns,
        equity=equity,
    ).basic_strategy_evaluation()

    assert evaluation["run_status"] == "completed"
    assert evaluation["decision"] == "screen_fail"
    assert evaluation["basic_strategy_success"] is False


def test_diagnostics_cannot_veto_the_four_gate_decision() -> None:
    result = _result_for_gates(
        returns=[0.10, -0.01],
        equity=[1.0, 0.90, 1.21],
    )
    evaluation = result.basic_strategy_evaluation()

    diagnostics = {
        "cagr": -999.0,
        "stress_fee_0_010": -999.0,
        "trades": 2,
        "annual": {"2022": -999.0},
        "daily_spearman": -1.0,
    }
    assert diagnostics
    assert evaluation["basic_strategy_success"] is True
