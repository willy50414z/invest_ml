"""Policy → entry/exit masks (T4) — the glue back to the invest_lab verdict.

``PolicyToMask`` implements the ``invest_ml.adjudicate.SignalModel`` protocol:
``signals(df)`` takes a hold-out OHLCV frame and returns ``(entry_mask,
exit_mask)`` boolean Series aligned to ``df``.  All ML runtime — feature build,
frozen train-fit scaling, the env rollout — happens INSIDE this call, so
invest_lab still only ever sees masks (never a model).

Position → mask rule (also frozen into the artifact metadata, §6.4)
-------------------------------------------------------------------
The policy is rolled greedily through :class:`~invest_ml.train.env.TradingEnv`
to produce a per-bar position.  For the adjudicated ``direction``:

- **entry_mask[t]** = the position *enters* the direction at bar *t* (e.g.
  ``0 → +1`` for long);
- **exit_mask[t]**  = it *leaves* the direction (``+1 → 0`` or a flip).

Every decision at env-step *t* uses ``shift(1)`` features (information ≤ *t-1*)
and is marked at bar *t* — causal, no look-ahead.  ``exit_mask`` is ``None`` when
the policy never exits (invest_lab then runs pure horizon outcomes).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd

from ..feature.build import FeatureSpec, build_features
from ..feature.normalize import TrainFitScaler
from ..feature.tradability import tradability_mask
from .cost import TwCostModel
from .env import TradingEnv

Policy = Callable[[np.ndarray], int]
_SYMBOL = "_"  # placeholder single-symbol label for the panel wrappers


def _act(policy: Any, obs: np.ndarray) -> int:
    """Greedy action from a bare callable or an SB3-style ``.predict`` policy."""
    if hasattr(policy, "predict"):
        try:
            action = policy.predict(obs, deterministic=True)
        except TypeError:
            action = policy.predict(obs)
        if isinstance(action, tuple):
            action = action[0]
    else:
        action = policy(obs)
    return int(np.asarray(action).reshape(-1)[0])


class PolicyToMask:
    """Resolve a trained policy to hold-out entry/exit masks (SignalModel)."""

    def __init__(
        self,
        policy: Policy,
        spec: FeatureSpec,
        *,
        scaler: TrainFitScaler | None = None,
        cost_model: TwCostModel | None = None,
        allow_short: bool = False,
        direction: str = "long",
        fill_col: str = "close",
        min_value: float | None = None,
    ) -> None:
        if direction not in ("long", "short"):
            raise ValueError(f"direction must be 'long'|'short', got {direction!r}")
        if direction == "short" and not allow_short:
            raise ValueError("direction='short' requires allow_short=True")
        self.policy = policy
        self.spec = spec
        self.scaler = scaler
        self.cost_model = cost_model or TwCostModel()
        self.allow_short = allow_short
        self.direction = direction
        self.fill_col = fill_col
        self.min_value = min_value

    # ── SignalModel protocol ─────────────────────────────────────────────

    def signals(
        self, df: pd.DataFrame
    ) -> tuple[pd.Series, pd.Series | None]:
        panel = self._as_panel(df)
        x = build_features(panel, self.spec).dropna()
        empty = pd.Series(False, index=df.index)
        if x.empty:
            return empty, None
        if self.scaler is not None:
            x = self.scaler.transform(x[self.scaler.columns_])
        feats = x.droplevel("symbol")

        fill = self._resolve_fill(df).reindex(feats.index)
        if fill.isna().any():
            fill = fill.ffill().bfill()
        tradable = (
            tradability_mask(panel, min_value=self.min_value)["tradable"]
            .droplevel("symbol")
            .reindex(feats.index)
            .fillna(False)
            .astype(bool)
        )

        env = TradingEnv(
            feats,
            fill.astype(float),
            tradable,
            self.cost_model,
            allow_short=self.allow_short,
        )
        positions = self._rollout(env, feats.index)
        return self._to_masks(positions, df.index)

    # ── internals ─────────────────────────────────────────────────────────

    def _as_panel(self, df: pd.DataFrame) -> pd.DataFrame:
        d = df.copy()
        d.index = d.index.rename("date")
        panel = pd.concat({_SYMBOL: d}, names=["symbol"]).swaplevel(0, 1).sort_index()
        panel.index.names = ["date", "symbol"]
        return panel

    def _resolve_fill(self, df: pd.DataFrame) -> pd.Series:
        # Default fill_col="close" → close-to-close reward, aligned with
        # invest_lab's compute_outcomes (entry at close[t]).  Pass
        # fill_col="next_open_ref" for the open-to-open realism variant.
        if self.fill_col in df.columns:
            return df[self.fill_col].astype(float)
        if self.fill_col == "next_open_ref" and "open" in df.columns:
            # Decision at t fills at t+1's open; last bar falls back to its close.
            return df["open"].shift(-1).fillna(df["close"]).astype(float)
        return df["close"].astype(float)

    def _rollout(self, env: TradingEnv, index: pd.Index) -> pd.Series:
        obs, _ = env.reset()
        pos: dict[pd.Timestamp, float] = {}
        for step in range(env.n_steps):
            action = _act(self.policy, obs)
            obs, _r, terminated, truncated, _info = env.step(action)
            pos[index[step]] = env.position
            if terminated or truncated:
                break
        return pd.Series(pos, dtype=float)

    def _to_masks(
        self, positions: pd.Series, full_index: pd.Index
    ) -> tuple[pd.Series, pd.Series | None]:
        target = 1.0 if self.direction == "long" else -1.0
        entries: list[pd.Timestamp] = []
        exits: list[pd.Timestamp] = []
        prev = 0.0
        for date, p in positions.items():
            on, was_on = (p == target), (prev == target)
            if on and not was_on:
                entries.append(date)
            elif was_on and not on:
                exits.append(date)
            prev = p

        entry_mask = pd.Series(False, index=full_index)
        if entries:
            entry_mask.loc[entries] = True
        exit_mask = pd.Series(False, index=full_index)
        if exits:
            exit_mask.loc[exits] = True
        return entry_mask, (exit_mask if exits else None)


__all__ = ["Policy", "PolicyToMask"]
