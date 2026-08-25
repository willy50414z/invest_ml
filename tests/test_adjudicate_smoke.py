"""Boundary smoke test: model -> masks -> invest_lab verdict.

Proves the cross-repo seam actually works — a trivial rule-based "model" emits
masks, and invest_lab's pure adjudication entry returns a verdict — WITHOUT
pulling langgraph into the ML process.
"""

from __future__ import annotations

from pathlib import Path
import sys

import numpy as np
import pandas as pd

from invest_ml.adjudicate import SignalModel, adjudicate_masks, run, run_pooled
from invest_ml.feature.build import Feature, FeatureSpec
from invest_ml.feature.enrich import fund_roe
from invest_ml.train.supervised import SupervisedSignalModel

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


def _fund_roe_spec() -> FeatureSpec:
    return FeatureSpec(
        features=(Feature("fund_roe", fund_roe, ("roe",)),),
        shift=0,
    )


def _financial_frame(
    periods: list[str],
    announces: list[str],
    roes: list[float],
    *,
    symbol: str = "TST",
) -> pd.DataFrame:
    idx = pd.to_datetime(periods, utc=True)
    n = len(idx)
    return pd.DataFrame(
        {
            "date": idx,
            "symbol": [symbol] * n,
            "timeframe": ["1q"] * n,
            "announce_date": pd.to_datetime(announces, utc=True),
            "quarter": list(range(1, n + 1)),
            "eps": np.arange(n, dtype=float),
            "roe": roes,
            "net_margin": np.asarray(roes, dtype=float) + 1.0,
            "revenue_growth": np.asarray(roes, dtype=float) + 2.0,
            "debt_to_equity": np.asarray(roes, dtype=float) + 3.0,
        }
    )


def _write_financial_sources(root: Path, symbol: str = "TST") -> None:
    for source in ("financial_statements", "financial_ratios"):
        (root / source).mkdir(parents=True, exist_ok=True)
    frame = _financial_frame(
        ["2023-09-30", "2023-12-31", "2024-03-31"],
        ["2023-12-30", "2024-01-05", "2024-01-26"],
        [10.0, 20.0, 99.0],
        symbol=symbol,
    )
    frame.to_feather(root / "financial_statements" / f"{symbol}.feather")
    frame.to_feather(root / "financial_ratios" / f"{symbol}.feather")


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


def test_run_passes_symbol_to_single_symbol_enrich_model(tmp_path: Path) -> None:
    _write_financial_sources(tmp_path)
    df = _holdout_ohlcv()
    model = SupervisedSignalModel(
        lambda x: np.ones(len(x)),
        _fund_roe_spec(),
        feature_columns=["fund_roe"],
        required_columns=["fund_roe"],
        enrich_window=("2024-01-01", "2024-01-20"),
        enrich_data_root=tmp_path,
    )

    result = run(
        model,
        df,
        horizon=HORIZON,
        adjudicate_range=ADJ_RANGE,
        seed=7,
        direction="long",
        mode="dry",
        symbol="TST",
    )

    assert result["evaluated"] is True
    assert result["n"] >= 1


def test_run_pooled_passes_symbol_attrs_without_mutating_inputs() -> None:
    class SpyModel:
        def __init__(self) -> None:
            self.seen: list[str | None] = []

        def signals(
            self, df: pd.DataFrame
        ) -> tuple[pd.Series, pd.Series | None]:
            self.seen.append(df.attrs.get("symbol"))
            entry = pd.Series(False, index=df.index)
            entry.iloc[::17] = True
            return entry, None

    frames = {
        "AAA": _holdout_ohlcv(seed=11),
        "BBB": _holdout_ohlcv(seed=12),
    }
    frames["AAA"].attrs["symbol"] = "ORIGINAL"
    before_attrs = {symbol: dict(df.attrs) for symbol, df in frames.items()}
    model = SpyModel()

    result = run_pooled(
        model,
        frames,
        horizon=HORIZON,
        adjudicate_range=ADJ_RANGE,
        seed=7,
        direction="long",
        mode="dry",
    )

    assert result["evaluated"] is True
    assert set(model.seen) == set(frames)
    assert {symbol: dict(df.attrs) for symbol, df in frames.items()} == before_attrs


def test_ml_process_stays_langgraph_free() -> None:
    """Adjudicating from the ML side must not drag the graph runtime in."""
    assert "langgraph" not in sys.modules
