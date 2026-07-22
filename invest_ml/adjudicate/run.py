"""Model -> masks -> invest_lab verdict.

This module is the ONLY place model execution meets the verdict path, and it
lives on the ML side of the repo boundary on purpose: invest_lab never imports
a model, so a trained artifact's opaque runtime (lightgbm/torch/...) never
leaks into the adjudication library.  Only the resolved boolean masks + a
provenance label cross the line.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

import pandas as pd

# The pure verdict entry from invest_lab (invest-lab[adjudication] — no langgraph).
from research_workflow_v3.engine import adjudicate_external_signal


@runtime_checkable
class SignalModel(Protocol):
    """What the verdict path needs from a trained model.

    ``signals`` maps a hold-out OHLCV frame to an entry mask and an optional
    exit mask, both boolean Series index-aligned to ``df``.  Feature building
    and (frozen, train-fit) normalization happen INSIDE this call, on the ML
    side — see ``invest_ml.feature``.
    """

    def signals(
        self, df: pd.DataFrame
    ) -> tuple[pd.Series, pd.Series | None]: ...


def adjudicate_masks(
    df: pd.DataFrame,
    entry_mask: pd.Series,
    *,
    horizon: str,
    adjudicate_range: tuple[str, str],
    seed: int,
    direction: str = "long",
    signal_id: str = "",
    exit_mask: pd.Series | None = None,
    take_profit: float | None = None,
    stop_loss: float | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Pass pre-computed masks straight to invest_lab's verdict entry.

    Use this when the signal is already a mask (e.g. a rule-based baseline, or
    a model whose masks you serialized).  Thin by design — it exists so callers
    never import ``research_workflow_v3`` directly and the boundary stays in one
    file.
    """
    return adjudicate_external_signal(
        df,
        entry_mask,
        horizon=horizon,
        adjudicate_range=adjudicate_range,
        seed=seed,
        direction=direction,
        signal_id=signal_id,
        exit_mask=exit_mask,
        take_profit=take_profit,
        stop_loss=stop_loss,
        **kwargs,
    )


def run(
    model: SignalModel,
    holdout_df: pd.DataFrame,
    *,
    horizon: str,
    adjudicate_range: tuple[str, str],
    seed: int,
    direction: str = "long",
    signal_id: str = "",
    **kwargs: Any,
) -> dict[str, Any]:
    """Resolve a model to masks on the hold-out, then adjudicate.

    ``adjudicate_range`` MUST be the hold-out the model never saw during
    training/selection (the 生死線 in CLAUDE.md) — the caller is responsible for
    passing a frozen, held-out model + range.  ``signal_id`` defaults to the
    model's class name for provenance if not given.
    """
    entry_mask, exit_mask = model.signals(holdout_df)
    return adjudicate_masks(
        holdout_df,
        entry_mask,
        horizon=horizon,
        adjudicate_range=adjudicate_range,
        seed=seed,
        direction=direction,
        signal_id=signal_id or type(model).__name__,
        exit_mask=exit_mask,
        **kwargs,
    )
