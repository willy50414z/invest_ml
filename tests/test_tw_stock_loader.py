"""Unit tests for invest_lab.market_data.tw_stock (P0.1/P0.2).

Synthetic-data tests exercise the on_gap contract, the exception hierarchy, and
the join collision handling with tiny fabricated feathers (via the
INVEST_LAB_TW_STOCK_ROOT env override).  A real-data smoke test pins the
measured 6803 price-gap count when the ingested data is present.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd
import pytest

from invest_lab.market_data.tw_stock import (
    CHIP_START,
    ChipExtraDayError,
    DataGapError,
    IndustryDataError,
    MissingSymbolError,
    PriceGapError,
    SchemaMismatchError,
    load_broker,
    load_chip,
    load_dividends,
    load_financials,
    load_holding,
    load_industry,
    load_joined,
    load_lending,
    load_panel,
    load_price,
    load_revenue,
    load_short_suspension,
    short_suspension_mask,
)

UTC = "UTC"


def _price_frame(
    dates: list[str], *, drop: str | None = None, symbol: str = "TST"
) -> pd.DataFrame:
    idx = pd.to_datetime(dates, utc=True)
    n = len(idx)
    df = pd.DataFrame(
        {
            "date": idx,
            "symbol": [symbol] * n,
            "open": [10.0] * n,
            "high": [11.0] * n,
            "low": [9.0] * n,
            "close": [10.5] * n,
            "volume": list(range(n)),
            "turnover_rate": [1.0] * n,  # collides with a chip column on purpose
        }
    )
    if drop:
        df = df.drop(columns=[drop])
    return df


def _chip_frame(dates: list[str], *, symbol: str = "TST") -> pd.DataFrame:
    idx = pd.to_datetime(dates, utc=True)
    n = len(idx)
    return pd.DataFrame(
        {
            "date": idx,
            "symbol": [symbol] * n,
            "timeframe": ["1d"] * n,
            "foreign_net_chg": list(range(n)),
            "turnover_rate": [2.0] * n,  # name collision -> chip_turnover_rate
        }
    )


@pytest.fixture()
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "price").mkdir()
    (tmp_path / "chip").mkdir()
    (tmp_path / "revenue").mkdir()
    (tmp_path / "financial_statements").mkdir()
    (tmp_path / "financial_ratios").mkdir()
    (tmp_path / "dividends").mkdir()
    (tmp_path / "lending").mkdir()
    (tmp_path / "holding").mkdir()
    (tmp_path / "broker").mkdir()
    (tmp_path / "short_suspension").mkdir()
    monkeypatch.setenv("INVEST_LAB_TW_STOCK_ROOT", str(tmp_path))
    return tmp_path


def _revenue_frame(
    periods: list[str], releases: list[str | None], *, symbol: str = "TST"
) -> pd.DataFrame:
    idx = pd.to_datetime(periods, utc=True)
    n = len(idx)
    return pd.DataFrame(
        {
            "date": idx,  # report_date (monthly period marker)
            "symbol": [symbol] * n,
            "timeframe": ["1mo"] * n,
            "revenue_release_date": pd.to_datetime(releases, utc=True),
            "monthly_revenue_ntd_thousands": list(range(1, n + 1)),
        }
    )


def _write(root: Path, kind: str, symbol: str, df: pd.DataFrame) -> None:
    df.to_feather(root / kind / f"{symbol}.feather")


# ── exception hierarchy ──────────────────────────────────────────────


def test_missing_symbol_raises(data_root: Path) -> None:
    with pytest.raises(MissingSymbolError) as ei:
        load_price("NOPE")
    assert ei.value.symbol == "NOPE"
    assert isinstance(ei.value, DataGapError)


def test_schema_mismatch_raises(data_root: Path) -> None:
    _write(data_root, "price", "TST", _price_frame(["2020-01-01"], drop="close"))
    with pytest.raises(SchemaMismatchError) as ei:
        load_price("TST")
    assert "close" in ei.value.missing
    assert ei.value.kind == "price"


# ── date index shape ─────────────────────────────────────────────────


def test_loaders_set_sorted_utc_index(data_root: Path) -> None:
    _write(data_root, "price", "TST", _price_frame(["2020-01-03", "2020-01-01"]))
    _write(data_root, "chip", "TST", _chip_frame(["2020-01-01", "2020-01-03"]))
    p = load_price("TST")
    assert isinstance(p.index, pd.DatetimeIndex)
    assert str(p.index.tz) == UTC
    assert p.index.is_monotonic_increasing


# ── on_gap contract ──────────────────────────────────────────────────

_PRICE_WITH_HOLE = ["2020-01-0" + d for d in "12356789"] + ["2020-01-10"]  # no Jan 4
_CHIP_FULL = ["2020-01-0" + d for d in "123456789"] + ["2020-01-10"]  # has Jan 4


def _write_hole(root: Path) -> None:
    _write(root, "price", "TST", _price_frame(_PRICE_WITH_HOLE))
    _write(root, "chip", "TST", _chip_frame(_CHIP_FULL))


def test_on_gap_raise(data_root: Path) -> None:
    _write_hole(data_root)
    with pytest.raises(PriceGapError) as ei:
        load_joined("TST", on_gap="raise")
    assert ei.value.gap_count == 1
    assert pd.Timestamp("2020-01-04", tz="UTC") in ei.value.gap_dates


def test_on_gap_warn_returns_panel_on_price_axis(
    data_root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _write_hole(data_root)
    with caplog.at_level(logging.WARNING):
        out = load_joined("TST", on_gap="warn")
    assert len(out) == 9  # price axis: Jan 4 absent
    assert pd.Timestamp("2020-01-04", tz="UTC") not in out.index
    assert any("internal gap" in r.message for r in caplog.records)


def test_join_prefixes_colliding_chip_columns(data_root: Path) -> None:
    _write_hole(data_root)
    out = load_joined("TST", on_gap="log")
    assert out["turnover_rate"].iloc[0] == 1.0  # price's own value kept
    assert out["chip_turnover_rate"].iloc[0] == 2.0  # chip value under prefix
    assert "foreign_net_chg" in out.columns


def test_require_chip_false_skips_gap_detection(data_root: Path) -> None:
    _write_hole(data_root)
    out = load_joined("TST", require_chip=False, on_gap="raise")
    assert len(out) == 9  # no raise despite the hole
    assert "foreign_net_chg" not in out.columns


def test_prelisting_chip_days_are_not_gaps(data_root: Path) -> None:
    # price starts Jan 5; chip covers Jan 1..10. Jan 1-4 are pre-listing.
    _write(data_root, "price", "TST", _price_frame(["2020-01-0" + d for d in "56789"] + ["2020-01-10"]))
    _write(data_root, "chip", "TST", _chip_frame(_CHIP_FULL))
    out = load_joined("TST", on_gap="raise")  # must not raise
    assert len(out) == 6


def test_invalid_on_gap_rejected(data_root: Path) -> None:
    _write_hole(data_root)
    with pytest.raises(ValueError):
        load_joined("TST", on_gap="explode")


# ── load_panel ───────────────────────────────────────────────────────


def test_load_panel_concats_with_symbol_column(data_root: Path) -> None:
    for sym in ("AAA", "BBB"):
        _write(data_root, "price", sym, _price_frame(_CHIP_FULL, symbol=sym))
        _write(data_root, "chip", sym, _chip_frame(_CHIP_FULL, symbol=sym))
    panel = load_panel(["AAA", "BBB"], require_chip=False)
    assert set(panel["symbol"].unique()) == {"AAA", "BBB"}
    assert panel.index.is_monotonic_increasing


def test_load_panel_require_chip_clips_to_chip_start(data_root: Path) -> None:
    # price spans 2007-2008; require_chip must drop everything before CHIP_START.
    dates = ["2007-06-01", "2007-12-31", "2008-01-02", "2008-06-01"]
    _write(data_root, "price", "AAA", _price_frame(dates))
    _write(data_root, "chip", "AAA", _chip_frame(["2008-01-02", "2008-06-01"]))
    panel = load_panel(["AAA"], require_chip=True, on_gap="log")
    assert panel.index.min() >= CHIP_START


# ── load_revenue (monthly fundamental, point-in-time key) ────────────


def test_load_revenue_indexes_report_date(data_root: Path) -> None:
    _write(data_root, "revenue", "TST",
           _revenue_frame(["2013-01-31", "2013-02-28"],
                          ["2013-02-10", "2013-03-10"]))
    rev = load_revenue("TST")
    assert str(rev.index.tz) == UTC
    assert rev.index.name == "date"
    assert rev.index.is_monotonic_increasing
    assert "monthly_revenue_ntd_thousands" in rev.columns


def test_load_revenue_uses_release_date_when_present(data_root: Path) -> None:
    _write(data_root, "revenue", "TST",
           _revenue_frame(["2013-02-28"], ["2013-03-08"]))
    rev = load_revenue("TST")
    assert rev["pit_date"].iloc[0] == pd.Timestamp("2013-03-08", tz="UTC")
    assert not rev["release_date_imputed"].iloc[0]


def test_load_revenue_imputes_statutory_deadline_when_null(data_root: Path) -> None:
    # Pre-2013 rows carry NULL release dates → impute the 10th of next month.
    _write(data_root, "revenue", "TST",
           _revenue_frame(["2012-11-30", "2012-12-28"], [None, None]))
    rev = load_revenue("TST")
    assert rev["release_date_imputed"].all()
    assert rev["pit_date"].tolist() == [
        pd.Timestamp("2012-12-10", tz="UTC"),
        pd.Timestamp("2013-01-10", tz="UTC"),
    ]
    # The point-in-time key must never precede the reporting period end.
    assert (rev["pit_date"] >= rev.index).all()


def test_load_revenue_impute_off_keeps_nat(data_root: Path) -> None:
    _write(data_root, "revenue", "TST", _revenue_frame(["2012-11-30"], [None]))
    rev = load_revenue("TST", impute_release=False)
    assert pd.isna(rev["pit_date"].iloc[0])
    assert rev["release_date_imputed"].iloc[0]


# ── load_financials (quarterly, announce_date = point-in-time key) ───


def _fin_frame(
    periods: list[str], announces: list[str], cols: dict[str, list],
    *, symbol: str = "TST", timeframe: str = "1q",
) -> pd.DataFrame:
    idx = pd.to_datetime(periods, utc=True)
    n = len(idx)
    base = {
        "date": idx,  # period_end_date (fiscal quarter marker)
        "symbol": [symbol] * n,
        "timeframe": [timeframe] * n,
        "announce_date": pd.to_datetime(announces, utc=True),
        "quarter": list(range(1, n + 1)),
    }
    base.update(cols)
    return pd.DataFrame(base)


def test_load_financials_indexes_period_end_pit_is_announce(data_root: Path) -> None:
    _write(data_root, "financial_statements", "TST",
           _fin_frame(["2020-03-31", "2020-06-30"], ["2020-05-14", "2020-08-13"],
                      {"eps": [1.0, 1.2], "net_income_to_parent": [10, 12]}))
    _write(data_root, "financial_ratios", "TST",
           _fin_frame(["2020-03-31", "2020-06-30"], ["2020-05-14", "2020-08-13"],
                      {"roe": [5.0, 6.0]}))
    fin = load_financials("TST")
    assert str(fin.index.tz) == UTC
    assert fin.index.name == "date"
    assert fin.index.is_monotonic_increasing
    # statements + ratio-specific columns both present after the join
    assert "eps" in fin.columns and "roe" in fin.columns
    # PIT key = announce_date, always strictly after the fiscal period end
    assert (fin["pit_date"] > fin.index).all()
    assert fin["pit_date"].iloc[0] == pd.Timestamp("2020-05-14", tz="UTC")


def test_load_financials_without_ratios_omits_ratio_cols(data_root: Path) -> None:
    _write(data_root, "financial_statements", "TST",
           _fin_frame(["2020-03-31"], ["2020-05-14"], {"eps": [1.0]}))
    fin = load_financials("TST", include_ratios=False)
    assert "eps" in fin.columns and "roe" not in fin.columns


# ── load_dividends (corporate actions, announce_date = PIT key) ──────


def _dividend_frame(
    ex_dates: list[str], announces: list[str], *,
    cash: list | None = None, symbol: str = "TST",
) -> pd.DataFrame:
    idx = pd.to_datetime(ex_dates, utc=True)
    n = len(idx)
    return pd.DataFrame(
        {
            "date": idx,  # coalesced ex-date (ingest side)
            "symbol": [symbol] * n,
            "timeframe": ["event"] * n,
            "announce_date": pd.to_datetime(announces, utc=True),
            "ex_dividend_date": idx,
            "cash_dividend_earnings_per_share": cash or list(range(1, n + 1)),
        }
    )


def test_load_dividends_indexes_ex_date_pit_is_announce(data_root: Path) -> None:
    _write(data_root, "dividends", "TST",
           _dividend_frame(["2020-07-15", "2021-07-14"],
                           ["2020-06-10", "2021-06-11"]))
    div = load_dividends("TST")
    assert str(div.index.tz) == UTC
    assert div.index.name == "date"
    assert div.index.is_monotonic_increasing
    assert "cash_dividend_earnings_per_share" in div.columns
    # terms are announced on/before the ex-date, never after
    assert (div["pit_date"] <= div.index).all()
    assert div["pit_date"].iloc[0] == pd.Timestamp("2020-06-10", tz="UTC")


# ── finmind-schema loaders (lending / holding / broker / suspension) ──


def _finmind_daily(kind: str, dates: list[str], cols: dict[str, list],
                   *, symbol: str = "TST", timeframe: str = "1d") -> pd.DataFrame:
    idx = pd.to_datetime(dates, utc=True)
    n = len(idx)
    base = {"date": idx, "timestamp": idx.astype("int64") // 10**9,
            "symbol": [symbol] * n, "timeframe": [timeframe] * n}
    base.update(cols)
    return pd.DataFrame(base)


def test_load_lending_daily(data_root: Path) -> None:
    _write(data_root, "lending", "TST",
           _finmind_daily("lending", ["2021-01-04", "2021-01-05"],
                          {"lending_txn_volume": [100, 200],
                           "lending_txn_fee_w": [1.0, 0.5],
                           "lending_txn_count": [3, 4]}))
    lend = load_lending("TST")
    assert str(lend.index.tz) == UTC and lend.index.name == "date"
    assert lend["lending_txn_volume"].tolist() == [100, 200]


def test_load_holding_weekly(data_root: Path) -> None:
    _write(data_root, "holding", "TST",
           _finmind_daily("holding", ["2021-01-08", "2021-01-15"],
                          {"big_holder_pct": [80.0, 81.0],
                           "retail_holder_pct": [5.0, 4.5],
                           "total_holders": [1000, 1010]},
                          timeframe="1w"))
    hold = load_holding("TST")
    assert hold.index.is_monotonic_increasing
    assert "big_holder_pct" in hold.columns


def test_load_broker_daily(data_root: Path) -> None:
    _write(data_root, "broker", "TST",
           _finmind_daily("broker", ["2021-06-30", "2021-07-01"],
                          {"broker_top15_net": [500, -300],
                           "broker_top15_buy": [800, 200],
                           "broker_top15_sell": [300, 500],
                           "broker_active_count": [40, 42]}))
    brk = load_broker("TST")
    assert brk["broker_top15_net"].tolist() == [500, -300]


def test_short_suspension_mask_expands_intervals(data_root: Path) -> None:
    periods = pd.DataFrame(
        {
            "date": pd.to_datetime(["2021-03-11", "2021-06-05"], utc=True),
            "timestamp": [0, 0],
            "symbol": ["TST", "TST"],
            "timeframe": ["event", "event"],
            "end_date": pd.to_datetime(["2021-03-16", "2021-06-10"], utc=True),
            "reason": ["除息", "除息"],
        }
    )
    _write(data_root, "short_suspension", "TST", periods)
    sus = load_short_suspension("TST")
    assert "end_date" in sus.columns and "reason" in sus.columns
    price_idx = pd.to_datetime(
        ["2021-03-10", "2021-03-11", "2021-03-16", "2021-03-17"], utc=True
    )
    mask = short_suspension_mask(sus, price_idx)
    # inclusive on both ends of [2021-03-11, 2021-03-16]
    assert mask.tolist() == [False, True, True, False]


# ── load_industry (static sector lookup) ─────────────────────────────


def _write_industry(root: Path, cats: pd.DataFrame, mem: pd.DataFrame) -> None:
    (root / "industry").mkdir(exist_ok=True)
    cats.to_feather(root / "industry" / "categories.feather")
    mem.to_feather(root / "industry" / "membership.feather")


def _sample_industry():
    cats = pd.DataFrame(
        {
            "category_id": [2, 607, 24],
            "category_name": ["IC製造", "晶圓代工", "地產"],
            "parent_id": pd.array([None, 2, None], dtype="Int64"),
            "root_id": [2, 2, 24],
            "root_name": ["IC製造", "IC製造", "地產"],
            "is_leaf": [False, True, True],
        }
    )
    mem = pd.DataFrame(
        {"symbol": ["2330", "2330", "9999"], "category_id": [2, 607, 24]}
    )
    return cats, mem


def test_load_industry_enriches_membership_with_sector(data_root: Path) -> None:
    _write_industry(data_root, *_sample_industry())
    ind = load_industry()
    assert list(ind.columns) == [
        "symbol", "category_id", "category_name",
        "parent_id", "root_id", "root_name", "is_leaf",
    ]
    tsmc = ind[ind["symbol"] == "2330"]
    assert set(tsmc["category_id"]) == {2, 607}
    # both TSMC rows roll up to the same top-level sector
    assert set(tsmc["root_name"]) == {"IC製造"}


def test_load_industry_missing_file_fails_loud(data_root: Path) -> None:
    with pytest.raises(IndustryDataError, match="not found"):
        load_industry()


def test_load_industry_orphan_membership_fails_loud(data_root: Path) -> None:
    cats, mem = _sample_industry()
    mem = pd.concat(
        [mem, pd.DataFrame({"symbol": ["1234"], "category_id": [999]})],
        ignore_index=True,
    )
    _write_industry(data_root, cats, mem)
    with pytest.raises(IndustryDataError, match="absent from the tree"):
        load_industry()


# ── real-data smoke (skipped when the ingested data is absent) ────────

_REAL = Path("/home/willy/code/invest_lab/data/tw_stock/1d")
_has_real = (_REAL / "price" / "6803.feather").exists()
real_only = pytest.mark.skipif(not _has_real, reason="ingested tw_stock data absent")


@real_only
def test_real_6803_price_gap_gone_after_2013_backfill() -> None:
    # Was 224 before the 2012-12..2013-12 backfill (P-0a, 2026-07-29); the fill
    # closed the market-wide hole, so 6803 must now join clean with no gap.
    out = load_joined("6803", on_gap="raise", data_root=_REAL)
    assert len(out) == len(load_price("6803", data_root=_REAL))


@real_only
def test_real_2330_has_full_2013_after_backfill() -> None:
    price = load_price("2330", data_root=_REAL)
    y2013 = price.loc["2013-01-01":"2013-12-31"]
    assert len(y2013) >= 240  # ~246 trading days; was 22 before the backfill


@real_only
def test_real_2330_joins_on_price_axis() -> None:
    out = load_joined("2330", on_gap="log", data_root=_REAL)
    price = load_price("2330", data_root=_REAL)
    assert out.index.equals(price.index)
    assert "foreign_net_chg" in out.columns  # chip actually joined


@real_only
def test_real_2330_revenue_pit_key_is_leak_safe() -> None:
    rev = load_revenue("2330", data_root=_REAL)
    assert (rev["pit_date"] >= rev.index).all()  # never known before period end
    assert rev["pit_date"].notna().all()
    # 2006-2012 rows are imputed; 2013+ carry real release dates.
    assert rev.loc[:"2012-12-31", "release_date_imputed"].all()
    assert not rev.loc["2014-01-01":, "release_date_imputed"].any()


_has_financials = (_REAL / "financial_statements" / "2330.feather").exists()
financials_only = pytest.mark.skipif(
    not _has_financials, reason="ingested financials absent"
)


@financials_only
def test_real_2330_financials_pit_key_is_leak_safe() -> None:
    fin = load_financials("2330", data_root=_REAL)
    # announce_date must never precede the fiscal period end (index)
    assert (fin["pit_date"] > fin.index).all()
    assert fin["pit_date"].notna().all()
    # statements + ratios joined onto one quarterly axis
    assert "eps" in fin.columns and "roe" in fin.columns


_has_dividends = (_REAL / "dividends" / "2330.feather").exists()
dividends_only = pytest.mark.skipif(
    not _has_dividends, reason="ingested dividends absent"
)


@dividends_only
def test_real_2330_dividends_ex_date_after_announce() -> None:
    div = load_dividends("2330", data_root=_REAL)
    assert div.index.is_monotonic_increasing
    # every distribution's terms are public (announce_date) by its ex-date
    assert (div["pit_date"] <= div.index).all()
    assert div["pit_date"].notna().all()


_has_lending = (_REAL / "lending" / "2330.feather").exists()


@pytest.mark.skipif(not _has_lending, reason="ingested lending absent")
def test_real_2330_lending_daily() -> None:
    lend = load_lending("2330", data_root=_REAL)
    assert lend.index.is_monotonic_increasing
    assert (lend["lending_txn_volume"] >= 0).all()


_has_holding = (_REAL / "holding" / "2330.feather").exists()


@pytest.mark.skipif(not _has_holding, reason="ingested holding absent")
def test_real_2330_holding_big_holder_pct() -> None:
    hold = load_holding("2330", data_root=_REAL)
    # 2330 is heavily institutionally held → big-holder % is high and bounded
    assert hold["big_holder_pct"].between(0, 100).all()
    assert hold["big_holder_pct"].iloc[-1] > 50


_has_broker = (_REAL / "broker" / "2330.feather").exists()


@pytest.mark.skipif(not _has_broker, reason="ingested broker absent")
def test_real_2330_broker_main_force() -> None:
    brk = load_broker("2330", data_root=_REAL)
    assert brk.index.is_monotonic_increasing
    assert brk.index.min() >= pd.Timestamp("2021-06-01", tz="UTC")  # coverage start
    # net = concentrated buy minus concentrated sell, by construction
    recomputed = brk["broker_top15_buy"] - brk["broker_top15_sell"]
    assert (brk["broker_top15_net"] - recomputed).abs().max() < 1e-6


_has_industry = (_REAL / "industry" / "membership.feather").exists()
industry_only = pytest.mark.skipif(
    not _has_industry, reason="ingested industry lookup absent"
)


@industry_only
def test_real_2330_sector_is_ic_manufacturing() -> None:
    ind = load_industry(data_root=_REAL)
    tsmc = ind[ind["symbol"] == "2330"]
    assert "IC製造" in set(tsmc["root_name"])
    # every membership row resolves to a top-level sector
    assert ind["root_id"].notna().all()
