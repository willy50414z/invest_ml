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
    load_chip,
    load_industry,
    load_joined,
    load_panel,
    load_price,
    load_revenue,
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
