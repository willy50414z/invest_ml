"""Single-symbol trading environment (T1), Gymnasium API.

One episode = one symbol's contiguous bar sequence within a segment.  Panel-wide
episode sampling across the 2303-name universe is T3's job; this env is the unit
T3 will draw from and T4 will roll a policy through.

Gymnasium API without a hard dependency
----------------------------------------
The env implements ``reset``/``step`` to the Gymnasium contract and subclasses
``gymnasium.Env`` (with typed ``spaces``) *when gymnasium is installed* (the
``rl`` extra).  Without it, it falls back to a plain object with the same
signatures so tests and offline rollouts run headless.

Execution timing — the leak-free contract
------------------------------------------
Features in ``features`` are already ``.shift(1)`` (info through bar *t-1*).  The
agent decides at bar *i* from those features and the order fills at
``fill_price[i]``.  A position held from step *i* to *i+1* earns
``fill_price[i+1]/fill_price[i] - 1``.  The decision reads only information
through *t-1*, so filling at *i* is the execution point, not same-bar look-ahead.

**Pass ``close`` as ``fill_price``** (the default in
:class:`~invest_ml.train.policy_mask.PolicyToMask`) so the reward is a
close-to-close forward return, matching invest_lab's ``compute_outcomes`` (entry
at ``close[t]``, measured close-to-close).  Aligning the training objective with
the adjudication convention is what makes an env-trained policy's reward
comparable to the verdict it will later face.  ``next_open_ref`` (open-to-open)
is an opt-in realism variant for a future live-execution adapter — it optimises a
*different* objective than the verdict, so it is deliberately no longer the
default.

Reward (§6.3): cost-inclusive single-period return, ``position · r - turnover
cost`` — NOT Sharpe (not Markov).  Risk shaping is left to the caller.

Position state (§3.1) — ``position`` / ``unrealized_return`` / ``bars_in_trade``
— is injected into the observation at runtime because it depends on the agent's
own past actions; precomputing it into ``X`` is the classic RL leak.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .cost import TwCostModel

try:  # upgrade to a real gym.Env when the rl extra is present
    import gymnasium as gym
    from gymnasium import spaces

    _HAS_GYM = True
    _Base = gym.Env
except ModuleNotFoundError:  # headless fallback
    _HAS_GYM = False
    spaces = None
    _Base = object

STATE_COLS = ("position", "unrealized_return", "bars_in_trade")


class TradingEnv(_Base):
    """A long(-or-short) single-name trading env over one bar sequence.

    Parameters
    ----------
    features:
        DatetimeIndex frame of model inputs, already shifted, **no NaN** (prune
        warm-up and drop NaN before constructing the env — a NaN observation is
        rejected fail-closed).
    fill_price:
        Execution price per bar aligned to ``features.index`` — pass ``close``
        for the verdict-aligned close-to-close reward (default), or
        ``next_open_ref`` for the open-to-open realism variant.
    tradable:
        Boolean per bar; when False the position cannot change at that bar (limit
        lock / disposition / illiquid, from ``feature.tradability.tradability_mask``).
    cost_model:
        :class:`~invest_ml.train.cost.TwCostModel` charged on every turnover.
    feature_columns:
        Subset/order of feature columns to expose; default all, in frame order.
    allow_short:
        If True the action space is ``{short, flat, long}`` → positions
        ``{-1, 0, 1}``; else ``{flat, long}`` → ``{0, 1}``.
    settle_on_done:
        Charge the sell/buy-back cost of any open position on the final step
        (forced liquidation), so episode P&L reflects a completed round trip.
    """

    metadata = {"render_modes": []}

    def __init__(
        self,
        features: pd.DataFrame,
        fill_price: pd.Series,
        tradable: pd.Series,
        cost_model: TwCostModel,
        *,
        feature_columns: list[str] | None = None,
        allow_short: bool = False,
        settle_on_done: bool = True,
    ) -> None:
        if _HAS_GYM:
            super().__init__()
        cols = list(feature_columns or features.columns)
        missing = [c for c in cols if c not in features.columns]
        if missing:
            raise ValueError(f"feature_columns not in features: {missing}")
        feats = features[cols]
        if len(feats) < 2:
            raise ValueError("need at least 2 bars to form one forward return")
        if not feats.index.equals(fill_price.index) or not feats.index.equals(
            tradable.index
        ):
            raise ValueError("features, fill_price, tradable must share an index")
        if feats.isna().to_numpy().any():
            raise ValueError(
                "features contain NaN — prune warm-up and dropna before the env"
            )
        fp = fill_price.to_numpy(dtype=float)
        if not np.all(np.isfinite(fp)) or np.any(fp <= 0):
            raise ValueError("fill_price must be finite and > 0")

        self._cols = cols
        self._feat = feats.to_numpy(dtype=np.float32)
        self._fill = fp
        self._tradable = tradable.to_numpy(dtype=bool)
        self._dates = feats.index
        self._cost = cost_model
        self._allow_short = allow_short
        self._settle_on_done = settle_on_done

        # Last actionable step is N-2 (it needs fill[i+1]); N-1 is terminal obs.
        self.n_steps = len(feats) - 1
        self._targets = (-1, 0, 1) if allow_short else (0, 1)

        n_obs = len(cols) + len(STATE_COLS)
        if _HAS_GYM:
            self.observation_space = spaces.Box(
                low=-np.inf, high=np.inf, shape=(n_obs,), dtype=np.float32
            )
            self.action_space = spaces.Discrete(len(self._targets))

        self._i = 0
        self._position = 0.0
        self._entry_price = np.nan
        self._bars_in_trade = 0

    # ── helpers ──────────────────────────────────────────────────────────

    @property
    def position(self) -> float:
        """Current executed position (read-only) — what a rollout records."""
        return self._position

    @property
    def current_date(self) -> pd.Timestamp:
        """Date of the bar the env is about to act on."""
        return self._dates[min(self._i, len(self._dates) - 1)]

    def _target(self, action: int) -> float:
        if not 0 <= int(action) < len(self._targets):
            raise ValueError(f"action {action} out of range {self._targets}")
        return float(self._targets[int(action)])

    def action_mask(self) -> np.ndarray:
        """Boolean legality per action at the current bar.

        When the bar is not tradable, only the action that leaves the position
        unchanged is legal.  RL libraries that support masking read this from
        ``info['action_mask']``.
        """
        if self._i >= self.n_steps:
            return np.zeros(len(self._targets), dtype=bool)
        if self._tradable[self._i]:
            return np.ones(len(self._targets), dtype=bool)
        return np.array([t == self._position for t in self._targets], dtype=bool)

    def _unrealized(self, price: float) -> float:
        if self._position == 0.0 or not np.isfinite(self._entry_price):
            return 0.0
        return (price / self._entry_price - 1.0) * self._position

    def _obs(self) -> np.ndarray:
        price = self._fill[self._i]
        state = np.array(
            [self._position, self._unrealized(price), float(self._bars_in_trade)],
            dtype=np.float32,
        )
        return np.concatenate([self._feat[self._i], state]).astype(np.float32)

    def _info(self) -> dict:
        return {
            "action_mask": self.action_mask(),
            "date": self._dates[min(self._i, len(self._dates) - 1)],
            "position": self._position,
        }

    # ── Gymnasium API ────────────────────────────────────────────────────

    def reset(self, *, seed: int | None = None, options: dict | None = None):
        if _HAS_GYM:
            super().reset(seed=seed)
        self._i = 0
        self._position = 0.0
        self._entry_price = np.nan
        self._bars_in_trade = 0
        return self._obs(), self._info()

    def step(self, action: int):
        if self._i >= self.n_steps:
            raise RuntimeError("step() called on a finished episode; call reset()")

        i = self._i
        prev_pos = self._position
        desired = self._target(action)
        executed = desired if self._tradable[i] else prev_pos
        turnover = executed - prev_pos

        cost = 0.0
        if turnover != 0.0:
            side = "buy" if turnover > 0 else "sell"
            cost += self._cost.rate(side) * abs(turnover)

        r = self._fill[i + 1] / self._fill[i] - 1.0
        # Position-state bookkeeping for the NEXT observation.
        if turnover != 0.0:
            if executed == 0.0:
                self._entry_price = np.nan
                self._bars_in_trade = 0
            else:
                self._entry_price = self._fill[i]
                self._bars_in_trade = 1
        elif executed != 0.0:
            self._bars_in_trade += 1

        self._position = executed
        self._i += 1
        truncated = self._i >= self.n_steps

        if truncated and self._settle_on_done and executed != 0.0:
            side = "sell" if executed > 0 else "buy"
            cost += self._cost.rate(side) * abs(executed)

        reward = float(executed * r - cost)
        return self._obs(), reward, False, bool(truncated), self._info()


__all__ = ["STATE_COLS", "TradingEnv"]
