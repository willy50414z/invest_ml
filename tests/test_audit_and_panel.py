"""Tests for the data audit, manifest, and panel builder (P0.4/P0.5/P0.6)."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from invest_ml.feature.audit import (
    build_data_manifest,
    data_quality_report,
    summarize_report,
    write_data_manifest,
)
from invest_ml.feature.panel import available_symbols, build_panel, is_etf

PRICE_DATES = ["2020-01-0" + d for d in "12356789"] + ["2020-01-10"]  # no Jan 4
CHIP_DATES = ["2020-01-0" + d for d in "123456789"] + ["2020-01-10"]  # has Jan 4


def _price(dates: list[str], symbol: str) -> pd.DataFrame:
    idx = pd.to_datetime(dates, utc=True)
    n = len(idx)
    return pd.DataFrame(
        {
            "date": idx,
            "symbol": [symbol] * n,
            "open": [10.0] * n,
            "high": [11.0] * n,
            "low": [9.0] * n,
            "close": [10.5] * n,
            "volume": list(range(n)),
        }
    )


def _chip(dates: list[str], symbol: str) -> pd.DataFrame:
    idx = pd.to_datetime(dates, utc=True)
    n = len(idx)
    return pd.DataFrame(
        {
            "date": idx,
            "symbol": [symbol] * n,
            "timeframe": ["1d"] * n,
            "foreign_net_chg": list(range(n)),
        }
    )


@pytest.fixture()
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "price").mkdir()
    (tmp_path / "chip").mkdir()
    for sym in ("1111", "2222", "0050"):
        _price(PRICE_DATES, sym).to_feather(tmp_path / "price" / f"{sym}.feather")
        _chip(CHIP_DATES, sym).to_feather(tmp_path / "chip" / f"{sym}.feather")
    monkeypatch.setenv("INVEST_LAB_TW_STOCK_ROOT", str(tmp_path))
    return tmp_path


# ── quality report ───────────────────────────────────────────────────


def test_report_counts_price_gaps(data_root: Path) -> None:
    rep = data_quality_report(["1111", "2222"])
    assert list(rep.index) == ["1111", "2222"]
    assert rep["ok"].all()
    assert (rep["price_gap_count"] == 1).all()  # Jan 4 missing from price
    assert (rep["chip_extra_count"] == 1).all()
    assert rep.loc["1111", "price_gap_first"] == pd.Timestamp("2020-01-04", tz="UTC")


def test_report_records_load_failure_without_aborting(data_root: Path) -> None:
    rep = data_quality_report(["1111", "NOSUCH"])
    assert rep.loc["1111", "ok"]
    assert not rep.loc["NOSUCH", "ok"]
    assert "not found" in rep.loc["NOSUCH", "error"]


def test_report_nan_rates_present(data_root: Path) -> None:
    rep = data_quality_report(["1111"])
    assert rep.loc["1111", "close_nan_rate"] == 0.0
    assert rep.loc["1111", "chip_key_nan_rate"] == 0.0


def test_summarize_report(data_root: Path) -> None:
    summary = summarize_report(data_quality_report(["1111", "2222", "NOSUCH"]))
    assert summary["symbols"] == 3
    assert summary["failed"] == 1
    assert summary["total_price_gaps"] == 2  # one gap each for the two good ones
    assert summary["symbols_with_price_gaps"] == 2


# ── manifest ─────────────────────────────────────────────────────────


def test_manifest_hashes_and_ranges(data_root: Path) -> None:
    man = build_data_manifest(["1111", "2222"])
    assert man["symbol_count"] == 2
    entry = man["symbols"]["1111"]["price"]
    assert len(entry["sha256"]) == 64
    assert entry["rows"] == len(PRICE_DATES)
    assert entry["first"] == "2020-01-01" and entry["last"] == "2020-01-10"
    assert len(man["combined_sha256"]) == 64


def test_manifest_is_content_addressed(data_root: Path) -> None:
    before = build_data_manifest(["1111"])["combined_sha256"]
    # rewrite 1111 with one fewer bar -> digest must change
    _price(PRICE_DATES[:-1], "1111").to_feather(data_root / "price" / "1111.feather")
    after = build_data_manifest(["1111"])["combined_sha256"]
    assert before != after


def test_manifest_records_missing_source(data_root: Path) -> None:
    (data_root / "chip" / "2222.feather").unlink()
    man = build_data_manifest(["2222"])
    assert man["symbols"]["2222"]["chip"] is None
    assert man["symbols"]["2222"]["price"] is not None


def test_write_manifest_utf8_json(data_root: Path, tmp_path: Path) -> None:
    out = tmp_path / "nested" / "data_manifest.json"
    written = write_data_manifest(["1111"], out)
    assert out.exists()
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["combined_sha256"] == written["combined_sha256"]


# ── panel ────────────────────────────────────────────────────────────


def test_is_etf() -> None:
    assert is_etf("0050") and is_etf("00631L")
    assert not is_etf("2330")


def test_build_panel_multiindex(data_root: Path) -> None:
    panel = build_panel(["1111", "2222"], require_chip=False)
    assert list(panel.index.names) == ["date", "symbol"]
    assert panel.index.is_monotonic_increasing
    assert set(panel.index.get_level_values("symbol").unique()) == {"1111", "2222"}
    assert "symbol" not in panel.columns  # folded into the index


def test_build_panel_excludes_etf_by_default(data_root: Path) -> None:
    panel = build_panel(["1111", "0050"], require_chip=False)
    assert set(panel.index.get_level_values("symbol").unique()) == {"1111"}
    kept = build_panel(["1111", "0050"], require_chip=False, exclude_etf=False)
    assert set(kept.index.get_level_values("symbol").unique()) == {"1111", "0050"}


def test_build_panel_joins_chip_when_required(data_root: Path) -> None:
    # synthetic dates are 2020, well after CHIP_START, so nothing is clipped
    panel = build_panel(["1111"], require_chip=True)
    assert "foreign_net_chg" in panel.columns
    assert len(panel) == len(PRICE_DATES)  # price axis, Jan 4 absent


def test_available_symbols(data_root: Path) -> None:
    assert available_symbols() == ["0050", "1111", "2222"]
