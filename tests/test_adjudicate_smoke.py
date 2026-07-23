"""Boundary smoke test: model -> masks -> invest_lab verdict.

Proves the cross-repo seam actually works — a trivial rule-based "model" emits
masks, and invest_lab's pure adjudication entry returns a verdict — WITHOUT
pulling langgraph into the ML process.
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from invest_ml.adjudicate import SignalModel, adjudicate_masks, run

HORIZON = "4h"
ADJ_RANGE = ("2024-01-05", "2024-01-25")


def _holdout_ohlcv(periods: int = 700, seed: int = 3) -> pd.DataFrame:
    idx = pd.date_range("2024-01-01", periods=periods, freq="1h", tz="UTC")
    rng = np.random.default_rng(seed)
    close = pd.Series(
        100 * np.cumprod(1 + rng.normal(0, 0.003, periods)), index=idx
    )
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.002,
            "low": close * 0.998,
            "close": close,
            "volume": 1.0,
        }
    )


class EveryNthModel:
    """Stand-in for a trained model: enters every Nth bar, no exit signal."""

    def __init__(self, every: int = 17) -> None:
        self.every = every

    def signals(
        self, df: pd.DataFrame
    ) -> tuple[pd.Series, pd.Series | None]:
        entry = pd.Series(False, index=df.index)
        entry.iloc[:: self.every] = True
        return entry, None


def test_model_conforms_to_protocol() -> None:
    assert isinstance(EveryNthModel(), SignalModel)


def test_run_returns_verdict() -> None:
    df = _holdout_ohlcv()
    result = run(
        EveryNthModel(),
        df,
        horizon=HORIZON,
        adjudicate_range=ADJ_RANGE,
        seed=7,
        direction="long",
        mode="dry",  # functional smoke; verdict-grade is covered in provenance tests
    )
    assert result["evaluated"] is True
    assert 0.0 <= result["p_value"] <= 1.0
    assert result["n"] >= 1
    assert result["signal_id"] == "EveryNthModel"  # provenance from class name
    assert "profit_factor" in result["metrics"]
    assert result["fdr_eligible"] is False  # dry run never enters the FDR ledger


def test_adjudicate_masks_matches_run() -> None:
    """The one-call run() and the explicit-mask path agree bit-for-bit."""
    df = _holdout_ohlcv(seed=9)
    model = EveryNthModel(every=13)
    entry, exit_mask = model.signals(df)
    via_masks = adjudicate_masks(
        df, entry, horizon=HORIZON, adjudicate_range=ADJ_RANGE, seed=7,
        direction="long", signal_id="EveryNthModel", exit_mask=exit_mask,
        mode="dry",
    )
    via_run = run(
        model, df, horizon=HORIZON, adjudicate_range=ADJ_RANGE, seed=7,
        direction="long", mode="dry",
    )
    assert via_masks["p_value"] == via_run["p_value"]
    assert via_masks["observed_mean"] == via_run["observed_mean"]


def test_ml_process_stays_langgraph_free() -> None:
    """Adjudicating from the ML side must not drag the graph runtime in."""
    assert "langgraph" not in sys.modules
