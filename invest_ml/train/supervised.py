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
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..feature.build import FeatureSpec, build_features
from ..feature.enrich import (
    ENRICH_RAW_COLUMNS,
    OBSERVED_COLS,
    PANEL_ONLY,
    enrich_panel,
    enrich_sources_for,
    spec_capability,
)
from ..feature.normalize import TrainFitScaler
from ..feature.tradability import (
    attach_short_suspension,
    short_tradability_mask,
    tradability_mask,
)

_SYMBOL = "_"  # placeholder single-symbol label for the panel wrapper

# A scorer maps a 2-D feature array (rows = bars) to a 1-D array of
# P(favorable move) in [0, 1].  An sklearn/lightgbm classifier is adapted to
# this by :func:`proba_scorer`.
Scorer = Callable[[np.ndarray], np.ndarray]


class SingleSymbolPathError(ValueError):
    """The single-symbol ``signals(df)`` path cannot rebuild this model safely."""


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
    enrich_window / enrich_data_root:
        PIT window and data root forwarded to :func:`enrich_panel` when the
        single-symbol path needs out-of-band source columns.

    Cross-sectional models
    ----------------------
    ``signals(df)`` fails closed for ``kind="panel"`` features.  To score such
    features honestly, use :meth:`panel_entry_mask` on the multi-symbol panel
    and adjudicate the frozen per-symbol slice with
    :class:`PrecomputedSignalModel`.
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
        enrich_window: tuple[str, str] | None = None,
        enrich_data_root: str | Path | None = None,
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
        self.enrich_window = enrich_window
        self.enrich_data_root = enrich_data_root

    # ── SignalModel protocol ─────────────────────────────────────────────

    def signals(self, df: pd.DataFrame) -> tuple[pd.Series, pd.Series | None]:
        capability = spec_capability(self.spec)
        if capability == PANEL_ONLY:
            raise SingleSymbolPathError(
                f"{type(self).__name__}.signals(df) cannot score this spec on a "
                "single symbol: it contains cross-sectional kind='panel' "
                "features that require the real multi-symbol universe. Score "
                "with panel_entry_mask() on an enrich_panel()'d panel, freeze "
                "the per-symbol mask, and adjudicate it with "
                "PrecomputedSignalModel; route by the artifact "
                "single_symbol_capability before calling signals()."
            )

        symbol = self._symbol_from_attrs(df)
        needed_enrich = self._needed_enrich_columns()
        missing_enrich = sorted(needed_enrich.difference(df.columns))
        short_gap = self.direction == "short" and "short_suspended" not in df.columns
        if (missing_enrich or short_gap) and symbol is None:
            raise SingleSymbolPathError(
                self._missing_single_symbol_message(missing_enrich, short_gap)
            )

        panel = self._as_panel(df, symbol=symbol or _SYMBOL)
        if missing_enrich and symbol is not None:
            panel = self._with_enrich(panel, missing_enrich)
        if short_gap and symbol is not None:
            panel = attach_short_suspension(panel, data_root=self.enrich_data_root)
        self._require_single_symbol_scoreable_rows(panel)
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
        missing_required = [col for col in need if col not in x.columns]
        if missing_required:
            raise ValueError(
                f"{type(self).__name__}.panel_entry_mask(panel) cannot score: "
                f"required_columns were not built: {missing_required}. This "
                "usually means enrich_panel was not attached, warm-up/source "
                "coverage is insufficient, or the feature spec does not match "
                "the supplied panel."
            )
        required = x[need]
        scoreable = required.notna().all(axis=1)
        x = x[scoreable]
        out = pd.Series(False, index=panel.index)
        if x.empty:
            all_nan = [col for col in need if required[col].isna().all()]
            raise ValueError(
                f"{type(self).__name__}.panel_entry_mask(panel) built features "
                "but no row is scoreable after the required feature gate "
                f"{list(need)}; required_columns that are all NaN: {all_nan}. "
                "This is a data/feature-coverage problem, not a valid "
                "zero-signal model output. Check that enrich_panel was attached, "
                "warm-up coverage is sufficient, and the feature spec matches "
                "the supplied panel."
            )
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

    @staticmethod
    def _symbol_from_attrs(df: pd.DataFrame) -> str | None:
        symbol = df.attrs.get("symbol")
        if isinstance(symbol, str) and symbol.strip():
            return symbol.strip()
        return None

    def _needed_enrich_columns(self) -> set[str]:
        return {
            col
            for feature in self.spec.features
            for col in feature.columns
            if col in ENRICH_RAW_COLUMNS
        }

    def _missing_single_symbol_message(
        self, missing_enrich: list[str], short_gap: bool
    ) -> str:
        missing: list[str] = list(missing_enrich)
        if short_gap:
            missing.append("short_suspended")
        return (
            f"{type(self).__name__}.signals(df) cannot rebuild required "
            f"single-symbol inputs without a verified df.attrs['symbol']; "
            f"missing columns: {missing}. The spec needs enrich_panel sources "
            "and/or the short-suspension sidecar, but this entry point has no "
            "real ticker to load. Provide df.attrs['symbol'] through the "
            "adjudicate run/run_pooled wrapper, or score the real panel with "
            "panel_entry_mask(), freeze the per-symbol mask, and adjudicate "
            "with PrecomputedSignalModel if this artifact only supports the "
            "panel path."
        )

    def _with_enrich(
        self, panel: pd.DataFrame, missing_enrich: list[str]
    ) -> pd.DataFrame:
        # Preserve any source columns the caller already supplied; enrich only
        # contributes columns absent from the original single-symbol frame.
        overlap = [c for c in (*ENRICH_RAW_COLUMNS, *OBSERVED_COLS) if c in panel.columns]
        base = panel.drop(columns=overlap) if overlap else panel
        enriched = enrich_panel(
            base,
            window=self.enrich_window,
            data_root=self.enrich_data_root,
            **enrich_sources_for(self.spec),
        )
        additions = [c for c in enriched.columns if c not in panel.columns]
        out = panel.join(enriched[additions]) if additions else panel
        still_missing = sorted(set(missing_enrich).difference(out.columns))
        if still_missing:
            raise SingleSymbolPathError(
                f"enrich_panel did not provide required columns {still_missing}; "
                "check the feature spec/source mapping and data_root."
            )
        all_nan = [
            col
            for col in missing_enrich
            if col in out.columns and out[col].isna().all()
        ]
        if all_nan:
            symbols = out.index.get_level_values("symbol").unique().tolist()
            symbol = symbols[0] if len(symbols) == 1 else symbols
            raise SingleSymbolPathError(
                "enrich_panel produced all-NaN required enrich columns for "
                f"symbol={symbol!r}: {all_nan}; data_root={self.enrich_data_root!r}. "
                "This means the symbol has no usable rows for the requested "
                "source/window, not a model that simply emitted zero signals."
            )
        return out

    def _require_single_symbol_scoreable_rows(self, panel: pd.DataFrame) -> None:
        x = build_features(panel, self.spec)
        cols = self.feature_columns or list(x.columns)
        need = self.required_columns or cols
        scoreable = x[need].notna().all(axis=1)
        if scoreable.any():
            return
        symbols = panel.index.get_level_values("symbol").unique().tolist()
        symbol = symbols[0] if len(symbols) == 1 else symbols
        raise SingleSymbolPathError(
            f"{type(self).__name__}.signals(df) built features for "
            f"symbol={symbol!r}, but no row is scoreable after the required "
            f"feature gate {list(need)}. This is a data/feature-coverage "
            "problem, not a valid zero-signal model output; provide enough "
            "warm-up/source coverage or route this artifact through the panel "
            "mask path."
        )

    def _as_panel(self, df: pd.DataFrame, *, symbol: str = _SYMBOL) -> pd.DataFrame:
        d = df.copy()
        d.index = d.index.rename("date")
        panel = pd.concat({symbol: d}, names=["symbol"]).swaplevel(0, 1).sort_index()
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
    "SingleSymbolPathError",
    "SupervisedSignalModel",
    "proba_scorer",
]
