"""Supervised classifier → entry mask (T7) — the SignalModel for a scorer.

``PolicyToMask`` (T4) is the boundary wrapper for an *RL policy* that acts
sequentially inside :class:`~invest_ml.train.env.TradingEnv`, so its observation
carries position state.  A **supervised classifier** is a different animal: it
scores each bar independently — ``P(favorable move | features_t)`` — and the
natural signal is "enter when the score clears a threshold".  Forcing that
through the env rollout would be wrong (the classifier never saw position
state), so it gets its own thin ``SignalModel``.

``signals(df)`` builds the same leakage-disciplined features (``shift(1)`` owned
in ``build_features``), scores them, and emits ``entry_mask[t] = score_t >=
threshold AND tradable_t``.  ``exit_mask`` is ``None`` — invest_lab then runs
pure first-passage horizon outcomes (or ``take_profit``/``stop_loss`` passed to
the adjudicate call).  Only masks cross the repo boundary; invest_lab never sees
the booster.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd

from ..feature.build import FeatureSpec, build_features
from ..feature.normalize import TrainFitScaler
from ..feature.tradability import short_tradability_mask, tradability_mask

_SYMBOL = "_"  # placeholder single-symbol label for the panel wrapper

# A scorer maps a 2-D feature array (rows = bars) to a 1-D array of
# P(favorable move) in [0, 1].  An sklearn/lightgbm classifier is adapted to
# this by :func:`proba_scorer`.
Scorer = Callable[[np.ndarray], np.ndarray]


def proba_scorer(estimator: Any, *, positive_label: int = 1) -> Scorer:
    """Adapt an sklearn-style ``predict_proba`` estimator to a :data:`Scorer`.

    Picks the column for ``positive_label`` from ``classes_`` so the score is
    always ``P(y == positive_label)`` regardless of class ordering.
    """
    classes = list(getattr(estimator, "classes_", [0, 1]))
    col = classes.index(positive_label) if positive_label in classes else -1

    def score(x: np.ndarray) -> np.ndarray:
        return np.asarray(estimator.predict_proba(x))[:, col]

    return score


class SupervisedSignalModel:
    """Threshold a per-bar classifier score into an entry mask (SignalModel).

    Parameters
    ----------
    scorer:
        Maps the (scaled) feature matrix to ``P(favorable move)`` per bar.
        Build one from a fitted estimator with :func:`proba_scorer`.
    spec:
        The SAME :class:`FeatureSpec` used to train — feature order and the
        ``shift`` are pinned by it.
    feature_columns:
        Column order fed to ``scorer``.  Defaults to every built feature column
        (after optional scaling), sorted as ``build_features`` returns them.
    threshold:
        Enter when ``score >= threshold``.  Tuned on the SELECT segment, never
        on hold-out.
    direction:
        Provenance label forwarded to the verdict; the scorer is assumed already
        trained to score the favorable move for this direction.
    min_value:
        Liquidity floor (千元) for :func:`tradability_mask`; ``None`` keeps it off.
    scaler:
        Frozen train-fit scaler applied before scoring.  ``None`` for tree models
        (they need no scaling).
    required_columns:
        Feature columns that MUST be non-NaN for a bar to be scoreable (warm-up
        gate).  Other feature columns may carry NaN — a tree model (LightGBM /
        XGBoost) routes missing values natively, which is how cross-sectional
        features (e.g. ``sector_rs``) legitimately go missing for small peer
        groups.  ``None`` requires every feature column (right for a dense
        price-only model).

    Cross-sectional models
    ----------------------
    ``signals(df)`` scores a single symbol via a placeholder panel, so a
    cross-sectional feature (sector relative strength) cannot be reconstructed
    from one name and will be NaN — routed by the tree.  To score such features
    honestly, use :meth:`panel_entry_mask` on the multi-symbol panel and
    adjudicate the frozen per-symbol slice with :class:`PrecomputedSignalModel`.
    """

    def __init__(
        self,
        scorer: Scorer,
        spec: FeatureSpec,
        *,
        feature_columns: list[str] | None = None,
        threshold: float = 0.5,
        direction: str = "long",
        min_value: float | None = None,
        scaler: TrainFitScaler | None = None,
        required_columns: list[str] | None = None,
    ) -> None:
        if direction not in ("long", "short"):
            raise ValueError(f"direction must be 'long'|'short', got {direction!r}")
        if not 0.0 <= threshold <= 1.0:
            raise ValueError(f"threshold must be in [0, 1], got {threshold}")
        self.scorer = scorer
        self.spec = spec
        self.feature_columns = feature_columns
        self.threshold = threshold
        self.direction = direction
        self.min_value = min_value
        self.scaler = scaler
        self.required_columns = required_columns

    # ── SignalModel protocol ─────────────────────────────────────────────

    def signals(self, df: pd.DataFrame) -> tuple[pd.Series, pd.Series | None]:
        panel = self._as_panel(df)
        entry = self.panel_entry_mask(panel).droplevel("symbol")
        return entry.reindex(df.index).fillna(False).astype(bool), None

    def panel_entry_mask(self, panel: pd.DataFrame) -> pd.Series:
        """Score a full ``(date, symbol)`` panel → boolean entry mask.

        The scoreable rows are those with every :attr:`required_columns` present
        (warm-up done); their score is thresholded and gated by tradability.
        Cross-sectional features stay in the matrix (NaN routed by the tree), so
        this is the correct entry point for a sector-aware model.
        """
        x = build_features(panel, self.spec)
        cols = self.feature_columns or list(x.columns)
        need = self.required_columns or cols
        scoreable = x[need].notna().all(axis=1)
        x = x[scoreable]
        out = pd.Series(False, index=panel.index)
        if x.empty:
            return out
        if self.scaler is not None:
            x = x.copy()
            x[self.scaler.columns_] = self.scaler.transform(x[self.scaler.columns_])
        scores = np.asarray(self.scorer(x[cols].to_numpy()), dtype=float)
        fires = pd.Series(scores >= self.threshold, index=x.index)

        if self.direction == "short":
            tradable = (
                short_tradability_mask(panel, min_value=self.min_value)[
                    "short_tradable"
                ]
                .reindex(x.index)
                .fillna(False)
                .astype(bool)
            )
        else:
            tradable = (
                tradability_mask(panel, min_value=self.min_value)["tradable"]
                .reindex(x.index)
                .fillna(False)
                .astype(bool)
            )
        out.loc[x.index] = (fires & tradable).to_numpy()
        return out

    # ── internals ─────────────────────────────────────────────────────────

    def _as_panel(self, df: pd.DataFrame) -> pd.DataFrame:
        d = df.copy()
        d.index = d.index.rename("date")
        panel = pd.concat({_SYMBOL: d}, names=["symbol"]).swaplevel(0, 1).sort_index()
        panel.index.names = ["date", "symbol"]
        return panel


class PrecomputedSignalModel:
    """Adjudicate a frozen entry-mask sequence (SignalModel).

    The honest boundary for a **cross-sectional** finalist: the ML side scores
    the whole panel (where sector/peer features exist), freezes the resulting
    per-symbol signal sequence — exactly the "訊號序列" CLAUDE.md wants frozen
    into the artifact — and hands invest_lab only the mask.  ``signals(df)``
    aligns that mask to the adjudicated symbol's frame; nothing is recomputed.

    Parameters
    ----------
    entry_mask:
        Boolean Series.  Either a single-symbol series (``date`` index) or a
        ``(date, symbol)`` panel series carrying many names; in the panel case,
        pass ``symbol`` to select the one being adjudicated.
    exit_mask:
        Optional frozen exit series with the same shape/convention as
        ``entry_mask`` — for an exit-managed policy (e.g. an RL policy that leaves
        the position).  ``None`` (default) → pure horizon outcomes.
    symbol:
        Which name to slice from a panel mask.  Ignored for a plain single-symbol
        series.
    """

    def __init__(
        self,
        entry_mask: pd.Series,
        *,
        exit_mask: pd.Series | None = None,
        symbol: str | None = None,
    ) -> None:
        self._mask = self._slice(entry_mask, symbol)
        self._exit = self._slice(exit_mask, symbol) if exit_mask is not None else None
        self.symbol = symbol

    @staticmethod
    def _slice(mask: pd.Series, symbol: str | None) -> pd.Series:
        if isinstance(mask.index, pd.MultiIndex):
            if symbol is None:
                raise ValueError("panel mask requires a symbol to slice")
            mask = mask.xs(symbol, level="symbol")
        return mask.astype(bool)

    def signals(self, df: pd.DataFrame) -> tuple[pd.Series, pd.Series | None]:
        entry = self._mask.reindex(df.index).fillna(False).astype(bool)
        exit_ = (
            None
            if self._exit is None
            else self._exit.reindex(df.index).fillna(False).astype(bool)
        )
        return entry, exit_


__all__ = [
    "PrecomputedSignalModel",
    "Scorer",
    "SupervisedSignalModel",
    "proba_scorer",
]
