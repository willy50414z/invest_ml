"""invest_ml.feature.enrich — source enrichment + stationary transforms (M13)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_ml.feature.build import build_features
from invest_ml.feature.enrich import (
    big_holder_chg_20,
    broker_net_norm,
    div_cash_yield,
    enrich_panel,
    full_feature_spec,
    fund_roe,
    lending_intensity,
)
from invest_ml.train.artifact import _spec_description

UTC = "UTC"


def _sym_df(rows: dict[str, list], dates: list[str]) -> pd.DataFrame:
    return pd.DataFrame(rows, index=pd.to_datetime(dates, utc=True))


# ── stationary transforms ────────────────────────────────────────────


def test_fund_roe_passthrough_coerces() -> None:
    df = _sym_df({"roe": ["5.0", None, "6.5"]},
                 ["2022-01-03", "2022-01-04", "2022-01-05"])
    out = fund_roe(df)
    assert out.name == "fund_roe"
    assert out.tolist()[0] == 5.0 and np.isnan(out.tolist()[1]) and out.tolist()[2] == 6.5


def test_div_cash_yield_is_payout_over_close() -> None:
    df = _sym_df(
        {"cash_dividend_earnings_per_share": [10.0, 10.0], "close": [500.0, 200.0]},
        ["2022-06-01", "2022-06-02"],
    )
    out = div_cash_yield(df)
    # falling price lifts the yield on the same payout
    assert out.iloc[0] == pytest.approx(0.02)
    assert out.iloc[1] == pytest.approx(0.05)


def test_div_cash_yield_zero_close_is_nan() -> None:
    df = _sym_df({"cash_dividend_earnings_per_share": [1.0], "close": [0.0]},
                 ["2022-06-01"])
    assert np.isnan(div_cash_yield(df).iloc[0])


def test_lending_intensity_zero_when_flat() -> None:
    # constant volume → log ratio to its own trailing mean is ~0
    n = 80
    df = _sym_df({"lending_txn_volume": [1000.0] * n},
                 pd.date_range("2022-01-01", periods=n, tz=UTC).strftime("%Y-%m-%d").tolist())
    out = lending_intensity(df, window=60)
    assert abs(out.dropna().iloc[-1]) < 1e-9


def test_big_holder_chg_20_is_diff() -> None:
    vals = list(np.linspace(80.0, 82.0, 25))
    df = _sym_df({"big_holder_pct": vals},
                 pd.date_range("2022-01-01", periods=25, tz=UTC).strftime("%Y-%m-%d").tolist())
    out = big_holder_chg_20(df, periods=20)
    assert out.iloc[20] == pytest.approx(vals[20] - vals[0])
    assert np.isnan(out.iloc[19])  # warm-up


def test_broker_net_norm_scales_by_volume() -> None:
    n = 70
    df = _sym_df(
        {"broker_top15_net": [1000.0] * n, "volume": [2000.0] * n},
        pd.date_range("2021-07-01", periods=n, tz=UTC).strftime("%Y-%m-%d").tolist(),
    )
    out = broker_net_norm(df, window=60)
    assert out.dropna().iloc[-1] == pytest.approx(0.5)


# ── spec shape + provenance safety ───────────────────────────────────


def test_full_feature_spec_adds_six_source_features() -> None:
    spec = full_feature_spec()
    names = {f.name for f in spec.features}
    # the existing enriched block survives …
    assert {"foreign_net_ratio", "sector_rs_20"} <= names
    # … plus the new-source features
    assert {
        "fund_roe", "fund_net_margin", "fund_revenue_growth", "fund_debt_to_equity",
        "div_cash_yield", "lending_fee", "lending_intensity",
        "big_holder_pct", "big_holder_chg_20", "broker_net_norm",
    } <= names
    assert spec.shift == 1


def test_full_spec_description_is_json_serialisable() -> None:
    blob = json.dumps(_spec_description(full_feature_spec()), sort_keys=True)
    assert "<lambda>" not in blob  # every func is a named callable
    assert "broker_net_norm" in blob


# ── real-data smoke ──────────────────────────────────────────────────

_REAL = Path("/home/willy/code/invest_lab/data/tw_stock/1d")
_has_all = all(
    (_REAL / k / "2330.feather").exists()
    for k in ("price", "chip", "financial_statements", "dividends", "lending", "holding")
)


@pytest.mark.skipif(not _has_all, reason="ingested sources absent")
def test_real_enrich_then_build_features() -> None:
    from invest_ml.feature.panel import build_panel

    panel = build_panel(["2330"], start="2022-01-01", end="2022-12-31", data_root=_REAL)
    enriched = enrich_panel(panel, data_root=_REAL)
    # raw source columns joined on
    for c in ("roe", "big_holder_pct", "lending_txn_volume"):
        assert c in enriched.columns
    x = build_features(enriched, full_feature_spec())
    x2330 = x.xs("2330", level="symbol")
    # the new features actually populate (not an all-NaN column)
    for f in ("fund_roe", "div_cash_yield", "big_holder_pct"):
        assert x2330[f].notna().sum() > 200
    # TSMC 2022 net margin is a high, plausible level
    assert 30 < x2330["fund_net_margin"].dropna().iloc[-1] < 55
