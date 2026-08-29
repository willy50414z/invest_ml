"""invest_ml.feature.enrich — source enrichment + stationary transforms (M13)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_ml.feature import audit as audit_mod
from invest_ml.feature import enrich as enrich_mod
from invest_ml.feature.build import build_features
from invest_ml.feature.enrich import (
    BROKER_OBSERVED,
    ENRICH_SOURCE_TO_MANIFEST_SOURCES,
    HOLD_CADENCE_CUTOVER,
    HOLD_TOLERANCE_MONTHLY,
    HOLD_TOLERANCE_WEEKLY,
    HOLD_WHITELIST_GAPS,
    LENDING_OBSERVED,
    PIT_WARMUP_FLOOR_DAYS,
    _align_daily,
    big_holder_chg_20,
    broker_net_norm,
    div_cash_yield,
    enrich_panel,
    enrich_sources_for,
    full_feature_spec,
    fund_roe,
    lending_intensity,
    validate_enrich_window,
)
from invest_ml.train import coverage_gate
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


def _enrich_one_holding(
    monkeypatch: pytest.MonkeyPatch,
    panel_dates: list[str],
    holding: pd.DataFrame,
    *,
    symbol: str = "1111",
    window: tuple[str, str] = ("2014-06-01", "2016-03-01"),
) -> pd.DataFrame:
    idx = pd.MultiIndex.from_product(
        [pd.to_datetime(panel_dates, utc=True), [symbol]],
        names=["date", "symbol"],
    )
    panel = pd.DataFrame({"close": 10.0}, index=idx)
    monkeypatch.setattr(enrich_mod, "load_holding", lambda symbol, data_root=None: holding)
    return enrich_panel(
        panel,
        financials=False,
        dividends=False,
        lending=False,
        holding=True,
        broker=False,
        window=window,
    ).xs(symbol, level="symbol")


def test_holding_cadence_policy_constants_are_exported() -> None:
    assert HOLD_CADENCE_CUTOVER == pd.Timestamp("2015-05-08", tz=UTC)
    assert HOLD_TOLERANCE_MONTHLY == pd.Timedelta("40D")
    assert HOLD_TOLERANCE_WEEKLY == pd.Timedelta("14D")
    # entry 0 is the market-wide (symbol=None) 2016 Lunar New Year pause;
    # entries 1-9 are the 2026-08-29 ruling's symbol-scoped outage-cluster
    # whitelist (notes/reviews/2026-08-29-l2-holding-cadence-full-universe-ruling.md)
    assert HOLD_WHITELIST_GAPS[0] == (
        None,
        pd.Timestamp("2016-02-03", tz=UTC),
        pd.Timestamp("2016-02-19", tz=UTC),
        pd.Timedelta("16D"),
    )
    assert len(HOLD_WHITELIST_GAPS) == 10
    scoped_symbols = {entry[0] for entry in HOLD_WHITELIST_GAPS[1:]}
    assert scoped_symbols == {"1469", "1613", "1729", "2025", "1107", "1606"}
    assert all(entry[0] is not None for entry in HOLD_WHITELIST_GAPS[1:])


def test_holding_cadence_keeps_values_across_monthly_normal_gap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    holding = _sym_df(
        {"big_holder_pct": [60.0, 61.0, 70.0, 71.0]},
        ["2014-06-30", "2014-07-30", "2015-05-08", "2015-05-15"],
    )
    enriched = _enrich_one_holding(
        monkeypatch,
        [
            "2014-06-30",
            "2014-07-14",
            "2014-07-15",
            "2014-07-30",
            "2015-05-08",
            "2015-05-14",
            "2015-05-15",
            "2015-05-16",
        ],
        holding,
    )

    assert enriched.loc[pd.Timestamp("2014-07-14", tz=UTC), "big_holder_pct"] == 60.0
    assert enriched.loc[pd.Timestamp("2014-07-15", tz=UTC), "big_holder_pct"] == 60.0
    assert enriched.loc[pd.Timestamp("2014-07-30", tz=UTC), "big_holder_pct"] == 61.0
    assert enriched.loc[pd.Timestamp("2015-05-14", tz=UTC), "big_holder_pct"] == 70.0
    assert enriched.loc[pd.Timestamp("2015-05-16", tz=UTC), "big_holder_pct"] == 71.0


def test_holding_cadence_keeps_values_across_outage_whitelisted_gap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    holding = _sym_df(
        {"big_holder_pct": [72.0, 73.0]},
        ["2017-04-07", "2019-03-29"],
    )
    enriched = _enrich_one_holding(
        monkeypatch,
        ["2017-04-21", "2018-06-01", "2019-03-29"],
        holding,
        symbol="1613",
        window=("2017-01-01", "2019-04-01"),
    )

    assert enriched.loc[pd.Timestamp("2017-04-21", tz=UTC), "big_holder_pct"] == 72.0
    assert enriched.loc[pd.Timestamp("2018-06-01", tz=UTC), "big_holder_pct"] == 72.0
    assert enriched.loc[pd.Timestamp("2019-03-29", tz=UTC), "big_holder_pct"] == 73.0


def test_holding_monthly_era_41d_age_has_no_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    holding = _sym_df(
        {"big_holder_pct": [60.0, 61.0]},
        ["2014-06-30", "2014-08-15"],
    )
    enriched = _enrich_one_holding(monkeypatch, ["2014-08-10"], holding)

    assert pd.isna(enriched.loc[pd.Timestamp("2014-08-10", tz=UTC), "big_holder_pct"])


def test_holding_weekly_era_non_whitelisted_15d_gap_has_no_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    holding = _sym_df(
        {"big_holder_pct": [70.0, 71.0]},
        ["2015-05-08", "2015-05-29"],
    )
    enriched = _enrich_one_holding(monkeypatch, ["2015-05-23"], holding)

    assert pd.isna(enriched.loc[pd.Timestamp("2015-05-23", tz=UTC), "big_holder_pct"])


def test_holding_holiday_date_range_without_exact_pair_has_no_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    holding = _sym_df(
        {"big_holder_pct": [80.0, 81.0]},
        ["2016-02-02", "2016-02-19"],
    )
    enriched = _enrich_one_holding(monkeypatch, ["2016-02-18"], holding)

    assert pd.isna(enriched.loc[pd.Timestamp("2016-02-18", tz=UTC), "big_holder_pct"])


def test_holding_raw_nan_release_stays_nan_inside_allowed_cadence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    holding = _sym_df(
        {"big_holder_pct": [np.nan, 61.0]},
        ["2014-06-30", "2014-07-30"],
    )
    enriched = _enrich_one_holding(monkeypatch, ["2014-07-15"], holding)

    assert pd.isna(enriched.loc[pd.Timestamp("2014-07-15", tz=UTC), "big_holder_pct"])


def test_broker_net_norm_scales_by_volume() -> None:
    n = 70
    df = _sym_df(
        {"broker_top15_net": [1000.0] * n, "volume": [2000.0] * n},
        pd.date_range("2021-07-01", periods=n, tz=UTC).strftime("%Y-%m-%d").tolist(),
    )
    out = broker_net_norm(df, window=60)
    assert out.dropna().iloc[-1] == pytest.approx(0.5)


# ── C1-6 daily missing semantics: no activity vs no coverage ─────────


def _daily_idx(start: str, n: int) -> pd.DatetimeIndex:
    return pd.date_range(start, periods=n, freq="D", tz=UTC)


def test_daily_gap_inside_coverage_is_zero_activity() -> None:
    idx = _daily_idx("2022-01-03", 5)
    # source has rows on day 0 and day 4 only → days 1–3 are inside the span
    src = _sym_df(
        {"broker_top15_net": [100.0, -50.0]},
        ["2022-01-03", "2022-01-07"],
    )
    out = _align_daily(idx, src, ("broker_top15_net",), BROKER_OBSERVED)
    assert out["broker_top15_net"].tolist() == [100.0, 0.0, 0.0, 0.0, -50.0]
    assert out[BROKER_OBSERVED].tolist() == [1.0, 0.0, 0.0, 0.0, 1.0]


def test_days_outside_coverage_stay_unknown() -> None:
    idx = _daily_idx("2021-06-28", 6)  # 3 days before the source starts
    src = _sym_df({"broker_top15_net": [7.0]}, ["2021-07-01"])
    out = _align_daily(idx, src, ("broker_top15_net",), BROKER_OBSERVED)
    assert out["broker_top15_net"].iloc[:3].isna().all()  # unknown, not 0
    assert out[BROKER_OBSERVED].iloc[:3].isna().all()
    assert out["broker_top15_net"].iloc[3] == 7.0
    assert out[BROKER_OBSERVED].iloc[4:].isna().all()  # after the last row


def test_undefined_rate_is_not_zero_filled() -> None:
    idx = _daily_idx("2022-01-03", 3)
    src = _sym_df(
        {"lending_txn_volume": [1000.0, 500.0], "lending_txn_fee_w": [0.4, 0.5]},
        ["2022-01-03", "2022-01-05"],
    )
    out = _align_daily(idx, src, ("lending_txn_volume", "lending_txn_fee_w"),
                       LENDING_OBSERVED)
    # no transactions that day: volume is genuinely 0, the weighted fee is undefined
    assert out["lending_txn_volume"].iloc[1] == 0.0
    assert np.isnan(out["lending_txn_fee_w"].iloc[1])
    assert out[LENDING_OBSERVED].iloc[1] == 0.0


def test_absent_source_is_all_nan_including_the_flag() -> None:
    idx = _daily_idx("2022-01-03", 3)
    out = _align_daily(idx, None, ("broker_top15_net",), BROKER_OBSERVED)
    assert out["broker_top15_net"].isna().all()
    assert out[BROKER_OBSERVED].isna().all()  # never "no activity" — just unknown


# ── enrich_window caller-side validation ─────────────────────────────


def test_enrich_source_to_manifest_sources_covers_every_enrich_key() -> None:
    assert set(ENRICH_SOURCE_TO_MANIFEST_SOURCES) == set(enrich_mod._SOURCE_COLS)
    manifest_sources = {
        source
        for sources in ENRICH_SOURCE_TO_MANIFEST_SOURCES.values()
        for source in sources
    }
    assert manifest_sources <= set(audit_mod.ALL_SOURCES)
    assert "revenue" not in manifest_sources


def test_pit_warmup_floor_matches_coverage_gate_listing_age_floor() -> None:
    assert PIT_WARMUP_FLOOR_DAYS["financials"] == 500
    assert coverage_gate.PIT_MIN_LISTING_AGE_DAYS["financial_statements"] == 500
    assert coverage_gate.PIT_MIN_LISTING_AGE_DAYS["financial_ratios"] == 500


def test_enrich_window_equal_to_adjudicate_range_is_rejected() -> None:
    sources = enrich_sources_for(full_feature_spec())

    with pytest.raises(enrich_mod.EnrichWindowTooShortError) as exc:
        validate_enrich_window(
            ("2024-06-01", "2024-12-31"),
            segment_start="2024-06-01",
            segment_end_exclusive="2024-12-31",
            sources=sources,
        )

    assert {v["source"] for v in exc.value.violations} == {"financials", "dividends"}


def test_validate_enrich_window_accepts_enrich_sources_for_shape_directly() -> None:
    sources = enrich_sources_for(full_feature_spec())

    with pytest.raises(enrich_mod.EnrichWindowTooShortError) as exc:
        validate_enrich_window(
            ("2023-12-01", "2024-12-31"),
            segment_start="2024-01-01",
            segment_end_exclusive="2024-12-31",
            sources=sources,
        )

    assert exc.value.violations[0]["source"] == "financials"


def test_enrich_window_hi_before_segment_end_is_rejected() -> None:
    sources = enrich_sources_for(full_feature_spec())

    with pytest.raises(enrich_mod.EnrichWindowBoundaryError) as exc:
        validate_enrich_window(
            ("2022-01-01", "2024-06-01"),
            segment_start="2024-01-01",
            segment_end_exclusive="2024-12-31",
            sources=sources,
        )

    assert exc.value.reason == "hi_before_segment_end"


def test_enrich_window_hi_equal_to_segment_end_passes_boundary_check() -> None:
    validate_enrich_window(
        ("2022-01-01", "2024-12-31"),
        segment_start="2024-01-01",
        segment_end_exclusive="2024-12-31",
        sources=enrich_sources_for(full_feature_spec()),
    )


def test_enrich_window_hi_after_segment_end_is_rejected() -> None:
    sources = enrich_sources_for(full_feature_spec())

    with pytest.raises(enrich_mod.EnrichWindowBoundaryError) as exc:
        validate_enrich_window(
            ("2022-01-01", "2025-01-01"),
            segment_start="2024-01-01",
            segment_end_exclusive="2024-12-31",
            sources=sources,
        )

    assert exc.value.reason == "hi_after_segment_end"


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
_BROKER_SYMS = ("2330", "1101", "2317")
_has_broker = _has_all and all(
    (_REAL / k / f"{s}.feather").exists()
    for k in ("broker", "lending")
    for s in _BROKER_SYMS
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


@pytest.mark.skipif(not _has_broker, reason="broker/lending feathers absent")
def test_real_enrich_covers_broker_and_lending() -> None:
    """C1-7: the two sources the enrich integration test never actually exercised.

    Loader-level tests pass while ``enrich_panel`` still mis-aligns or drops
    them, so this walks the real path end to end and asserts coverage rather
    than mere presence.  The window straddles the broker coverage start
    (2021-06), which is also the C1-6 contract on real data: before it, broker
    columns must be *unknown* (NaN), not "no activity" (0).
    """
    from invest_ml.feature.panel import build_panel

    panel = build_panel(
        list(_BROKER_SYMS), start="2021-01-01", end="2022-12-31", data_root=_REAL
    )
    enriched = enrich_panel(panel, data_root=_REAL)
    for c in ("broker_top15_net", "lending_txn_volume", "lending_txn_fee_w",
              BROKER_OBSERVED, LENDING_OBSERVED):
        assert c in enriched.columns

    x = build_features(enriched, full_feature_spec())
    coverage = {
        f: float(x[f].notna().mean())
        for f in ("broker_net_norm", "lending_fee", "lending_intensity")
    }
    # broker starts 2021-06 → roughly the second three-quarters of the window,
    # minus the 60-bar volume warm-up; well over half the rows must populate.
    assert coverage["broker_net_norm"] > 0.5, coverage
    assert coverage["lending_fee"] > 0.3, coverage
    assert coverage["lending_intensity"] > 0.5, coverage

    # C1-6 on real data: pre-coverage broker days are unknown, not zero.
    one = enriched.xs("2330", level="symbol")
    pre = one.loc[one.index < pd.Timestamp("2021-05-01", tz=UTC)]
    assert pre[BROKER_OBSERVED].isna().all()
    assert pre["broker_top15_net"].isna().all()
    post = one.loc[one.index > pd.Timestamp("2021-08-01", tz=UTC)]
    assert post[BROKER_OBSERVED].notna().all()  # in coverage: 1.0 or 0.0, never NaN
