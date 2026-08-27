"""Boundary smoke test: model -> masks -> invest_lab verdict.

Proves the cross-repo seam actually works — a trivial rule-based "model" emits
masks, and invest_lab's pure adjudication entry returns a verdict — WITHOUT
pulling langgraph into the ML process.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

from invest_ml.adjudicate import SignalModel, adjudicate_masks, run, run_pooled
from invest_ml.adjudicate.provenance import sha256_file
from invest_ml.feature.build import Feature, FeatureSpec
from invest_ml.feature.enrich import fund_roe
from invest_ml.train.artifact import freeze_artifact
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


class PerSymbolEntryExitModel:
    """Synthetic panel model whose masks are easy to compare after freezing."""

    def signals(
        self, df: pd.DataFrame
    ) -> tuple[pd.Series, pd.Series | None]:
        symbol = df.attrs.get("symbol")
        entry = pd.Series(False, index=df.index)
        exit_ = pd.Series(False, index=df.index)
        step = 17 if symbol == "AAA" else 19
        entry.iloc[::step] = True
        exit_.iloc[5::step] = True
        return entry, exit_


class AllFalseModel:
    """A legitimate model that emits a non-empty all-False entry sequence."""

    def signals(
        self, df: pd.DataFrame
    ) -> tuple[pd.Series, pd.Series | None]:
        return pd.Series(False, index=df.index), None


def _freeze_smoke_artifact(tmp_path: Path, name: str = "artifact"):
    policy_file = tmp_path / f"{name}.bin"
    policy_file.write_bytes(b"fake-supervised-policy-weights")
    return freeze_artifact(
        tmp_path / name,
        policy_path=policy_file,
        spec=_fund_roe_spec(),
        train_range=("2020-01-01", "2021-12-31"),
        select_range=("2022-01-01", "2022-12-31"),
        holdout_range=ADJ_RANGE,
        signal_id=name,
        allow_ephemeral=True,
    )


def _encoded_mask_payload(series: pd.Series) -> dict[str, object]:
    sorted_series = series.sort_index().astype(bool)
    return {
        "index_ns": [int(ts.value) for ts in sorted_series.index],
        "values": [bool(v) for v in sorted_series.to_numpy(dtype=bool)],
    }


def _stub_pooled_adjudicator(captured: dict[str, object]):
    def fake_adjudicate_external_signal_pooled(
        frames,
        entry_masks,
        *,
        horizon,
        adjudicate_range,
        seed,
        direction="long",
        signal_id="",
        exit_masks=None,
        take_profit=None,
        stop_loss=None,
        b=10_000,
        fee_rate=0.0005,
        terminal_fill=False,
    ):
        captured["entry_masks"] = {
            sym: mask.copy() for sym, mask in entry_masks.items()
        }
        captured["exit_masks"] = {
            sym: mask.copy() for sym, mask in (exit_masks or {}).items()
        }
        return {
            "evaluated": True,
            "signal_id": signal_id,
            "p_value": 0.5,
            "horizon": horizon,
            "direction": direction,
            "n": int(sum(mask.astype(bool).sum() for mask in entry_masks.values())),
            "observed_mean": 0.0,
            "null_mean": 0.0,
            "null_std": 0.0,
            "metrics": {},
            "exit_managed": bool(exit_masks),
            "n_symbols": len(frames),
            "terminal_symbols": [],
        }

    return fake_adjudicate_external_signal_pooled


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
        phase="holdout", holdout_range=ADJ_RANGE,
    )

    assert result["evaluated"] is True
    assert set(model.seen) == set(frames)
    assert {symbol: dict(df.attrs) for symbol, df in frames.items()} == before_attrs


def test_run_pooled_new_finalist_attaches_masks_before_manifest_hash(
    tmp_path: Path, monkeypatch
) -> None:
    adjudicate_run = importlib.import_module("invest_ml.adjudicate.run")
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        adjudicate_run,
        "adjudicate_external_signal_pooled",
        _stub_pooled_adjudicator(captured),
    )
    frames = {
        "AAA": _holdout_ohlcv(seed=21),
        "BBB": _holdout_ohlcv(seed=22),
    }
    art = _freeze_smoke_artifact(tmp_path, name="new-finalist")
    before_hash = sha256_file(art.manifest_path)

    result = run_pooled(
        PerSymbolEntryExitModel(),
        frames,
        horizon=HORIZON,
        adjudicate_range=ADJ_RANGE,
        seed=7,
        direction="long",
        mode="dry",
        phase="holdout", holdout_range=ADJ_RANGE,
        model_artifact_path=art.manifest_path,
        is_new_finalist_holdout=True,
        allow_ephemeral=True,
    )

    after_hash = sha256_file(art.manifest_path)
    manifest = json.loads(art.manifest_path.read_text(encoding="utf-8"))
    ref = manifest["holdout_mask"]
    mask_path = art.dir / ref["path"]
    payload = json.loads(mask_path.read_text(encoding="utf-8"))

    assert after_hash != before_hash
    assert result["manifest"]["model"]["sha256"] == after_hash
    assert ref["sha256"] == sha256_file(mask_path)
    assert ref["symbols"] == sorted(frames)
    assert ref["has_exit"] is True
    assert payload["format"] == "invest_ml.holdout_mask.v1"
    entry_masks = captured["entry_masks"]
    exit_masks = captured["exit_masks"]
    assert isinstance(entry_masks, dict)
    assert isinstance(exit_masks, dict)
    for symbol in frames:
        assert payload["entry"][symbol] == _encoded_mask_payload(entry_masks[symbol])
        assert payload["exit"][symbol] == _encoded_mask_payload(exit_masks[symbol])


def test_run_pooled_default_does_not_write_existing_artifact(
    tmp_path: Path, monkeypatch
) -> None:
    adjudicate_run = importlib.import_module("invest_ml.adjudicate.run")
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        adjudicate_run,
        "adjudicate_external_signal_pooled",
        _stub_pooled_adjudicator(captured),
    )
    frames = {
        "AAA": _holdout_ohlcv(seed=31),
        "BBB": _holdout_ohlcv(seed=32),
    }
    art = _freeze_smoke_artifact(tmp_path, name="existing-artifact")
    before_hash = sha256_file(art.manifest_path)

    result = run_pooled(
        PerSymbolEntryExitModel(),
        frames,
        horizon=HORIZON,
        adjudicate_range=ADJ_RANGE,
        seed=7,
        direction="long",
        mode="dry",
        phase="holdout", holdout_range=ADJ_RANGE,
        model_artifact_path=art.manifest_path,
    )

    manifest = json.loads(art.manifest_path.read_text(encoding="utf-8"))
    assert result["evaluated"] is True
    assert "holdout_mask" not in manifest
    assert sha256_file(art.manifest_path) == before_hash


def test_run_pooled_new_finalist_attach_failures_raise_before_adjudication(
    tmp_path: Path, monkeypatch
) -> None:
    adjudicate_run = importlib.import_module("invest_ml.adjudicate.run")

    def fail_if_adjudicated(*args, **kwargs):
        raise AssertionError("adjudication should not run after attach failure")

    monkeypatch.setattr(
        adjudicate_run,
        "adjudicate_external_signal_pooled",
        fail_if_adjudicated,
    )
    frames = {"AAA": _holdout_ohlcv(seed=41)}
    art = _freeze_smoke_artifact(tmp_path, name="attach-failures")

    with pytest.raises(ValueError, match="model_artifact_path"):
        run_pooled(
            EveryNthModel(),
            frames,
            horizon=HORIZON,
            adjudicate_range=ADJ_RANGE,
            seed=7,
            mode="dry",
            phase="holdout",
            holdout_range=ADJ_RANGE,
            is_new_finalist_holdout=True,
            allow_ephemeral=True,
        )

    with pytest.raises(ValueError, match="at least one mask"):
        run_pooled(
            EveryNthModel(),
            {},
            horizon=HORIZON,
            adjudicate_range=ADJ_RANGE,
            seed=7,
            mode="dry",
            phase="holdout", holdout_range=ADJ_RANGE,
            model_artifact_path=art.manifest_path,
            is_new_finalist_holdout=True,
            allow_ephemeral=True,
        )

    with pytest.raises(
        ValueError, match="temporary/scratchpad|allow_ephemeral|resolve_artifact_dir"
    ):
        run_pooled(
            EveryNthModel(),
            frames,
            horizon=HORIZON,
            adjudicate_range=ADJ_RANGE,
            seed=7,
            mode="dry",
            phase="holdout", holdout_range=ADJ_RANGE,
            model_artifact_path=art.manifest_path,
            is_new_finalist_holdout=True,
        )


def test_run_pooled_new_finalist_accepts_all_false_entry_mask(
    tmp_path: Path, monkeypatch
) -> None:
    adjudicate_run = importlib.import_module("invest_ml.adjudicate.run")
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        adjudicate_run,
        "adjudicate_external_signal_pooled",
        _stub_pooled_adjudicator(captured),
    )
    frames = {"AAA": _holdout_ohlcv(seed=51)}
    art = _freeze_smoke_artifact(tmp_path, name="all-false")

    result = run_pooled(
        AllFalseModel(),
        frames,
        horizon=HORIZON,
        adjudicate_range=ADJ_RANGE,
        seed=7,
        direction="long",
        mode="dry",
        phase="holdout", holdout_range=ADJ_RANGE,
        model_artifact_path=art.manifest_path,
        is_new_finalist_holdout=True,
        allow_ephemeral=True,
    )

    manifest = json.loads(art.manifest_path.read_text(encoding="utf-8"))
    payload = json.loads((art.dir / manifest["holdout_mask"]["path"]).read_text(
        encoding="utf-8"
    ))
    assert result["evaluated"] is True
    assert manifest["holdout_mask"]["has_exit"] is False
    assert payload["entry"]["AAA"]["values"]
    assert not any(payload["entry"]["AAA"]["values"])


def test_ml_process_stays_langgraph_free() -> None:
    """Adjudicating from the ML side must not drag the graph runtime in."""
    assert "langgraph" not in sys.modules
