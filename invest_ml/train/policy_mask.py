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

Cross-sectional policies
------------------------
``signals(df)`` reconstructs features from a single symbol, so a policy that
depends on cross-sectional features (sector RS, peer rank) would see them go NaN
and be adjudicated as a different (near-flat) policy than it was trained as.  Use
:meth:`PolicyToMask.panel_signals` on the multi-symbol panel to roll the policy
with panel-computed features, then freeze the per-symbol masks and adjudicate
them via :class:`~invest_ml.train.supervised.PrecomputedSignalModel`.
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


def _with_symbol(s: pd.Series, sym: str) -> pd.Series:
    """Tag a ``date``-indexed Series with a ``symbol`` level → ``(date, symbol)``."""
    mi = pd.MultiIndex.from_product([s.index, [sym]], names=["date", "symbol"])
    return pd.Series(s.to_numpy(), index=mi)


def _act(policy: Any, obs: np.ndarray, action_mask: np.ndarray | None = None) -> int:
    """Greedy action from a bare callable or an SB3-style ``.predict`` policy.

    When the policy is action-mask-aware (sb3-contrib ``MaskablePPO``) and a mask
    is available, it is forwarded so the adjudication rollout picks actions under
    the same legality constraint the policy was trained with.  Non-maskable
    ``.predict`` policies and bare callables fall back cleanly.
    """
    if hasattr(policy, "predict"):
        action = None
        if action_mask is not None:
            try:
                action = policy.predict(obs, action_masks=action_mask, deterministic=True)
            except TypeError:
                action = None
        if action is None:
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
        if x.empty:
            return pd.Series(False, index=df.index), None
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
        positions = self._positions(feats, fill, tradable)
        return self._to_masks(positions, df.index)

    def panel_signals(
        self, panel: pd.DataFrame
    ) -> tuple[pd.Series, pd.Series | None]:
        """Roll the policy through EACH symbol using PANEL-computed features.

        The honest boundary for a **cross-sectional** RL policy.  ``signals(df)``
        builds features from one symbol, so a cross-sectional feature (sector
        relative strength, peer rank) cannot be reconstructed and drops out — the
        adjudicated policy would differ from the trained one.  ``panel_signals``
        instead builds features once on the whole ``(date, symbol)`` panel (where
        those features are valid) and rolls the policy through each symbol's env
        slice.

        Returns ``(entry_mask, exit_mask)`` as ``(date, symbol)`` panel Series
        (``exit_mask`` is ``None`` when no symbol ever exits).  Freeze these into
        the artifact and adjudicate the frozen slices — per symbol via
        :class:`PrecomputedSignalModel`, or as a basket via
        ``adjudicate.adjudicate_masks_pooled`` — so invest_lab still sees only
        masks and nothing is recomputed on the ML runtime at verdict time.
        """
        x_panel = build_features(panel, self.spec)
        trad_panel = tradability_mask(panel, min_value=self.min_value)["tradable"]
        entry_parts: list[pd.Series] = []
        exit_parts: list[pd.Series] = []
        any_exit = False
        for sym in panel.index.get_level_values("symbol").unique():
            sym_df = panel.xs(sym, level="symbol")
            full_index = sym_df.index
            x = x_panel.xs(sym, level="symbol").dropna()
            entry = pd.Series(False, index=full_index)
            exit_ = pd.Series(False, index=full_index)
            if not x.empty:
                feats = self.scaler.transform(x[self.scaler.columns_]) if self.scaler else x
                fill = self._resolve_fill(sym_df).reindex(feats.index)
                if fill.isna().any():
                    fill = fill.ffill().bfill()
                tradable = (
                    trad_panel.xs(sym, level="symbol")
                    .reindex(feats.index)
                    .fillna(False)
                    .astype(bool)
                )
                positions = self._positions(feats, fill, tradable)
                entry, ex = self._to_masks(positions, full_index)
                if ex is not None:
                    exit_, any_exit = ex, True
            entry_parts.append(_with_symbol(entry, str(sym)))
            exit_parts.append(_with_symbol(exit_, str(sym)))
        entry_panel = pd.concat(entry_parts).sort_index()
        exit_panel = pd.concat(exit_parts).sort_index() if any_exit else None
        return entry_panel, exit_panel

    # ── internals ─────────────────────────────────────────────────────────

    def _positions(
        self, feats: pd.DataFrame, fill: pd.Series, tradable: pd.Series
    ) -> pd.Series:
        env = TradingEnv(
            feats,
            fill.astype(float),
            tradable,
            self.cost_model,
            allow_short=self.allow_short,
        )
        return self._rollout(env, feats.index)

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
            action = _act(self.policy, obs, env.action_mask())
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
