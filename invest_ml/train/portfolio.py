"""Cash-constrained portfolio simulation with calendar mark-to-market (MVP).

Why this exists
---------------
``invest_lab``'s ``compute_metrics`` is the single source of truth for *trade
sequence* statistics — it cumulates ``(1 + returns)`` along the trade axis and
annualises Sharpe as ``×√365``, i.e. one trade per day.  That is the right
object for adjudication, and this module does not replace it.

But it cannot answer the question the MVP gate asks.  A trade sequence has no
notion of *simultaneous* positions, of running out of money, or of a calendar
month in which the book fell 20%.  Max drawdown along a trade index is not
max drawdown in time.  So this layer adds, in this repo only:

* a fixed number of slots, filled highest-score-first, one position per symbol;
* an explicit cash constraint — a slot is only opened if the cash is there;
* **daily** mark-to-market, so drawdown is measured on the calendar.

It computes no p-value, no null pool, no verdict.  It is an inner-loop screen.

Exit is not decided here
------------------------
``feature.labels.make_labels`` owns first-passage exit (``exit_offset``,
``label_return``, ``exit_reason``).  This module consumes that and never
re-derives a fill price, so the simulation and the training target can never
disagree about when a trade ended.

Execution clock
---------------
``entries`` is indexed by the bar the position is *opened* on, and the caller is
responsible for having shifted signals forward: a score computed from bar ``t``
must be handed in under ``t+1``.  Keeping the shift at the caller means this
function has one unambiguous reading of its own index.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

import numpy as np
import pandas as pd


class PortfolioError(RuntimeError):
    """The simulation cannot proceed on the inputs as given."""


@dataclass(frozen=True)
class Trade:
    symbol: str
    entry_date: pd.Timestamp
    exit_date: pd.Timestamp
    gross_return: float
    net_return: float
    notional: float


@dataclass
class PortfolioResult:
    equity: pd.Series
    trades: list[Trade] = field(default_factory=list)
    initial_equity: float = 1.0

    @property
    def final_equity(self) -> float:
        return float(self.equity.iloc[-1]) if len(self.equity) else 1.0

    @property
    def cagr(self) -> float:
        if len(self.equity) < 2:
            return 0.0
        span_days = (self.equity.index[-1] - self.equity.index[0]).days
        if span_days <= 0:
            return 0.0
        years = span_days / 365.25
        final = self.final_equity
        if final <= 0:
            return -1.0
        return float(final ** (1.0 / years) - 1.0)

    @property
    def max_drawdown(self) -> float:
        """Calendar max drawdown as a negative fraction (-0.2 == -20%)."""
        if self.equity.empty:
            return 0.0
        peak = self.equity.cummax()
        return float((self.equity / peak - 1.0).min())

    @property
    def win_rate(self) -> float | None:
        """Fraction of trades that made money, or ``None`` when there were none.

        A book that never traded has no win rate.  Returning ``0.0`` there
        would dress "undefined" up as a confident zero, and any average taken
        over cells would silently absorb it as the worst possible outcome
        rather than refusing to be computed.
        """
        if not self.trades:
            return None
        wins = sum(1 for t in self.trades if t.net_return > 0)
        return wins / len(self.trades)

    @property
    def expectancy(self) -> float | None:
        """Arithmetic mean of closed-trade net returns, trade weighted."""
        if not self.trades:
            return None
        return float(np.mean([trade.net_return for trade in self.trades]))

    @property
    def net_total_return(self) -> float:
        """Cumulative portfolio return for the whole evaluation window."""
        return float(self.final_equity / self.initial_equity - 1.0)

    @property
    def max_drawdown_magnitude(self) -> float:
        """Non-negative calendar drawdown magnitude (0.3 means 30%)."""
        return float(-min(self.max_drawdown, 0.0))

    def basic_strategy_evaluation(self) -> dict[str, Any]:
        """Evaluate the four and only four financial-screen success gates.

        Comparisons deliberately use the raw properties above.  Rounded values
        in :meth:`summary` are for display and serialization only.
        """
        values: dict[str, float | None] = {
            "win_rate": self.win_rate,
            "expectancy": self.expectancy,
            "net_total_return": self.net_total_return,
            "max_drawdown_magnitude": self.max_drawdown_magnitude,
        }

        def finite(name: str) -> float | None:
            value = values[name]
            if value is None or not math.isfinite(value):
                return None
            return value

        conditions = {
            "win_rate_gt_0_40": (
                finite("win_rate") is not None and finite("win_rate") > 0.40
            ),
            "expectancy_gt_0": (
                finite("expectancy") is not None and finite("expectancy") > 0.0
            ),
            "net_total_return_gt_0_20": (
                finite("net_total_return") is not None
                and finite("net_total_return") > 0.20
            ),
            "max_drawdown_magnitude_lt_0_30": (
                finite("max_drawdown_magnitude") is not None
                and finite("max_drawdown_magnitude") < 0.30
            ),
        }
        success = bool(self.trades) and all(conditions.values())
        return {
            "run_status": "completed",
            "decision": "screen_pass_not_verdict" if success else "screen_fail",
            "basic_strategy_success": success,
            "not_a_formal_verdict": True,
            "metrics": values,
            "conditions": conditions,
        }

    def summary(self) -> dict[str, Any]:
        win_rate = self.win_rate
        expectancy = self.expectancy
        return {
            "final_equity": round(self.final_equity, 6),
            "cagr": round(self.cagr, 6),
            "max_drawdown": round(self.max_drawdown, 6),
            "max_drawdown_magnitude": round(self.max_drawdown_magnitude, 6),
            "net_total_return": round(self.net_total_return, 6),
            "trades": len(self.trades),
            "win_rate": None if win_rate is None else round(win_rate, 6),
            "expectancy": None if expectancy is None else round(expectancy, 6),
        }


def simulate(
    entries: pd.DataFrame,
    closes: pd.DataFrame,
    *,
    slots: int,
    fee: float,
    initial_equity: float = 1.0,
) -> PortfolioResult:
    """Run the book forward one trading day at a time.

    Parameters
    ----------
    entries:
        ``(date, symbol)`` MultiIndex with ``score`` and ``exit_offset``.  The
        date is the bar the position opens on (see *Execution clock*).
    closes:
        Wide ``date × symbol`` close prices covering every entry and its exit.
    slots:
        Maximum simultaneous positions.  Each new position is sized at
        ``equity / slots`` and skipped when cash is short.
    fee:
        Round-trip cost as a fraction of notional (``0.005`` == 0.5%), charged
        once on exit so the entry and exit legs are never double-counted.
    """
    if slots < 1:
        raise PortfolioError(f"slots must be >= 1, got {slots}")
    if fee < 0:
        raise PortfolioError(f"fee must be >= 0, got {fee}")
    required = {"score", "exit_offset"}
    missing = required - set(entries.columns)
    if missing:
        raise PortfolioError(f"entries missing columns: {sorted(missing)}")
    if closes.empty:
        raise PortfolioError("closes is empty; refusing to simulate on no prices")

    dates = pd.DatetimeIndex(closes.index).sort_values()
    position_of_date = {d: i for i, d in enumerate(dates)}

    cash = float(initial_equity)
    open_positions: dict[str, dict[str, Any]] = {}
    trades: list[Trade] = []
    equity_points: list[float] = []

    by_date: dict[pd.Timestamp, pd.DataFrame] = {}
    if not entries.empty:
        for date, chunk in entries.groupby(level=0):
            by_date[pd.Timestamp(date)] = chunk.droplevel(0).sort_values(
                "score", ascending=False, kind="mergesort"
            )

    for idx, today in enumerate(dates):
        # 1. Close everything that first-passage says ends today.
        for symbol in [s for s, p in open_positions.items() if p["exit_idx"] == idx]:
            pos = open_positions.pop(symbol)
            exit_price = closes.iat[idx, closes.columns.get_loc(symbol)]
            if not np.isfinite(exit_price) or exit_price <= 0:
                exit_price = pos["entry_price"]  # untradeable tail: flat exit
            gross = float(exit_price / pos["entry_price"] - 1.0)
            net = gross - fee
            cash += pos["notional"] * (1.0 + net)
            trades.append(
                Trade(
                    symbol=symbol,
                    entry_date=pos["entry_date"],
                    exit_date=today,
                    gross_return=gross,
                    net_return=net,
                    notional=pos["notional"],
                )
            )

        # 2. Mark the book, then size new positions off THAT equity.
        held = 0.0
        for symbol, pos in open_positions.items():
            price = closes.iat[idx, closes.columns.get_loc(symbol)]
            if not np.isfinite(price) or price <= 0:
                price = pos["entry_price"]
            held += pos["notional"] * (price / pos["entry_price"])
        equity = cash + held
        equity_points.append(equity)

        # 3. Fill free slots, best score first, cash permitting.
        todays = by_date.get(today)
        if todays is None or len(open_positions) >= slots:
            continue
        target = equity / slots
        for symbol, row in todays.iterrows():
            if len(open_positions) >= slots:
                break
            if symbol in open_positions or symbol not in closes.columns:
                continue
            offset = row["exit_offset"]
            if not np.isfinite(offset):
                continue
            exit_idx = idx + int(offset)
            if exit_idx >= len(dates):
                continue  # would not resolve inside the window: do not open it
            entry_price = closes.iat[idx, closes.columns.get_loc(symbol)]
            if not np.isfinite(entry_price) or entry_price <= 0:
                continue
            notional = min(target, cash)
            if notional <= 0:
                break
            cash -= notional
            open_positions[symbol] = {
                "entry_date": today,
                "entry_price": float(entry_price),
                "exit_idx": exit_idx,
                "notional": float(notional),
            }

    equity_series = pd.Series(equity_points, index=dates, name="equity")
    return PortfolioResult(
        equity=equity_series,
        trades=trades,
        initial_equity=float(initial_equity),
    )


__all__ = ["PortfolioError", "PortfolioResult", "Trade", "simulate"]
