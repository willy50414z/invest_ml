"""Taiwan-stock transaction cost model (T2).

The daily swing edge this whole project chases is often the same order of
magnitude as round-trip cost (~0.44%–0.6%), so a wrong cost constant can flip
the sign of every reward and train the policy backwards (§3.5 of the RL dataset
design).  This model is the single source of truth for that number.

TW cash-equity costs, per side unless noted:

- **手續費 (commission)**: 0.1425% of notional × broker discount, both sides.
  Brokers floor it at NT$20 per trade — an absolute floor that only bites tiny
  orders, so it lives on :meth:`cost` (absolute NTD) and NOT on :meth:`rate`
  (fraction of notional, used by the env in return-space).
- **證交稅 (transaction tax)**: 0.3% on the **sell** only; halved to 0.15% for
  day trades (現沖).
- **滑價 (slippage)**: a modelled per-side fraction, default 0.
"""

from __future__ import annotations

from dataclasses import dataclass

_SIDES = ("buy", "sell")


@dataclass(frozen=True)
class TwCostModel:
    """Immutable TW cost parameters.  Rates are fractions of notional."""

    commission_rate: float = 0.001425
    broker_discount: float = 1.0
    sell_tax_rate: float = 0.003
    day_trade_sell_tax_rate: float = 0.0015
    slippage_rate: float = 0.0
    min_commission: float = 20.0

    def __post_init__(self) -> None:
        for name in (
            "commission_rate",
            "sell_tax_rate",
            "day_trade_sell_tax_rate",
            "slippage_rate",
            "min_commission",
        ):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must be >= 0, got {getattr(self, name)}")
        if not 0 < self.broker_discount <= 1:
            raise ValueError(
                f"broker_discount must be in (0, 1], got {self.broker_discount}"
            )

    def rate(self, side: str, *, day_trade: bool = False) -> float:
        """Cost as a fraction of traded notional (no NT$20 floor).

        This is what the env multiplies by turnover to charge a trade in
        return-space.
        """
        if side not in _SIDES:
            raise ValueError(f"side must be 'buy'|'sell', got {side!r}")
        commission = self.commission_rate * self.broker_discount
        tax = 0.0
        if side == "sell":
            tax = self.day_trade_sell_tax_rate if day_trade else self.sell_tax_rate
        return commission + tax + self.slippage_rate

    def round_trip_rate(self, *, day_trade: bool = False) -> float:
        """Buy-side + sell-side rate — the ~0.44%–0.6% swing hurdle."""
        return self.rate("buy", day_trade=day_trade) + self.rate(
            "sell", day_trade=day_trade
        )

    def cost(
        self, side: str, price: float, shares: float, *, day_trade: bool = False
    ) -> float:
        """Absolute cost in NTD for one fill, applying the NT$20 commission floor.

        For realistic share-level backtests; the env uses :meth:`rate` instead.
        """
        if side not in _SIDES:
            raise ValueError(f"side must be 'buy'|'sell', got {side!r}")
        if price < 0 or shares < 0:
            raise ValueError(f"price and shares must be >= 0, got {price}, {shares}")
        if shares == 0:
            return 0.0
        notional = price * shares
        commission = max(
            notional * self.commission_rate * self.broker_discount,
            self.min_commission,
        )
        tax = 0.0
        if side == "sell":
            rate = self.day_trade_sell_tax_rate if day_trade else self.sell_tax_rate
            tax = notional * rate
        slippage = notional * self.slippage_rate
        return commission + tax + slippage


__all__ = ["TwCostModel"]
