"""T1-smoke readiness driver invariants."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from invest_lab.indicators import align_by_date
from invest_lab.market_data.tw_stock import load_holding

from invest_ml.feature.audit import build_windowed_data_manifest
from invest_ml.feature.build import Feature, FeatureSpec
from invest_ml.feature import enrich as enrich_mod
from invest_ml.train import t1_smoke as t1
from invest_ml.train import coverage_gate as gate
from invest_ml.train.coverage_gate import evaluate_coverage_row
from invest_ml.train.ledger import TrialLedger
from invest_ml.train.universe_input import UniverseSelection

_REAL = Path("/home/willy/code/invest_lab/data/tw_stock/1d")
_REAL_HOLDING_OUTAGE_SYMBOL = "1613"
_REAL_HOLDING_UNCLASSIFIED_SYMBOL = "1213"
_REAL_MISSING_HOLDING_SYMBOLS = ("1523", "1716", "1757")
_REAL_HOLDING_CASE_SYMBOLS = (
    _REAL_HOLDING_OUTAGE_SYMBOL,
    _REAL_HOLDING_UNCLASSIFIED_SYMBOL,
    *_REAL_MISSING_HOLDING_SYMBOLS,
)
_has_real_holding_cases = (
    all(
        (_REAL / source / f"{symbol}.feather").exists()
        for symbol in _REAL_HOLDING_CASE_SYMBOLS
        for source in ("price", "chip")
    )
    and all(
        (_REAL / "holding" / f"{symbol}.feather").exists()
        for symbol in (_REAL_HOLDING_OUTAGE_SYMBOL, _REAL_HOLDING_UNCLASSIFIED_SYMBOL)
    )
    and all(
        not (_REAL / "holding" / f"{symbol}.feather").exists()
        for symbol in _REAL_MISSING_HOLDING_SYMBOLS
    )
)


def _one_symbol_panel(dates: list[str]) -> pd.DataFrame:
    idx = pd.MultiIndex.from_product(
        [pd.to_datetime(dates, utc=True), ["1111"]], names=["date", "symbol"]
    )
    return pd.DataFrame(
        {
            "open": 10.0,
            "high": 11.0,
            "low": 9.0,
            "close": 10.0,
            "volume": 1000.0,
        },
        index=idx,
    )


def _source(dates: list[str], *, pit: bool = False) -> pd.DataFrame:
    idx = pd.to_datetime(dates, utc=True)
    df = pd.DataFrame(
        {
            "date": idx,
            "announce_date": idx,
            "pit_date": idx,
            "roe": 1.0,
            "cash_dividend_earnings_per_share": 1.0,
            "lending_txn_volume": 10.0,
            "lending_txn_fee_w": 0.5,
            "big_holder_pct": 60.0,
            "broker_top15_net": 5.0,
        },
        index=idx,
    )
    if pit:
        # The period is inside the window, but disclosure is not.
        df["date"] = pd.to_datetime(["2021-12-31"] * len(df), utc=True)
    return df


def test_enrich_window_clips_sources_before_alignment(monkeypatch: pytest.MonkeyPatch) -> None:
    panel = _one_symbol_panel(["2021-12-30", "2021-12-31"])
    hi = pd.Timestamp("2022-01-01", tz="UTC")
    seen: dict[str, pd.DataFrame] = {}

    def fake_align_pit(idx, frame, cols):
        seen[f"pit:{tuple(cols)}"] = frame.copy()
        return pd.DataFrame(1.0, index=idx, columns=cols)

    def fake_align_by_date(idx, frame, cols, **kwargs):
        seen["holding"] = frame.copy()
        return pd.DataFrame(1.0, index=idx, columns=cols)

    def fake_align_daily(idx, frame, cols, flag):
        seen[flag] = frame.copy()
        out = pd.DataFrame(1.0, index=idx, columns=cols)
        out[flag] = 1.0
        return out

    monkeypatch.setattr(enrich_mod, "align_pit", fake_align_pit)
    monkeypatch.setattr(enrich_mod, "align_by_date", fake_align_by_date)
    monkeypatch.setattr(enrich_mod, "_align_daily", fake_align_daily)
    monkeypatch.setattr(
        enrich_mod,
        "load_financials",
        lambda symbol, data_root=None: _source(["2021-12-31", "2022-01-03"]),
    )
    monkeypatch.setattr(
        enrich_mod,
        "load_dividends",
        lambda symbol, data_root=None: _source(["2022-02-01"], pit=True),
    )
    monkeypatch.setattr(
        enrich_mod,
        "load_lending",
        lambda symbol, data_root=None: _source(["2021-12-30", "2022-01-02"]),
    )
    monkeypatch.setattr(
        enrich_mod,
        "load_holding",
        lambda symbol, data_root=None: _source(["2021-12-30", "2022-01-02"]),
    )
    monkeypatch.setattr(
        enrich_mod,
        "load_broker",
        lambda symbol, data_root=None: _source(["2021-12-31", "2026-01-01"]),
    )

    out = enrich_mod.enrich_panel(panel, window=("2021-12-30", "2022-01-01"))

    assert seen["pit:('roe', 'net_margin', 'revenue_growth', 'debt_to_equity')"][
        "pit_date"
    ].max() < hi
    # The dividend row has period/ex-date in-window but pit_date outside, so it
    # must be excluded and leave only unknown aligned values.
    assert "pit:('cash_dividend_earnings_per_share',)" not in seen
    assert out["cash_dividend_earnings_per_share"].isna().all()
    assert seen[enrich_mod.LENDING_OBSERVED].index.max() < hi
    assert seen["holding"].index.max() < hi
    assert seen[enrich_mod.BROKER_OBSERVED].index.max() < hi


def _write_source(root: Path, source: str, symbol: str, dates: list[str]) -> None:
    path = root / source
    path.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {
            "date": pd.to_datetime(dates, utc=True),
            "symbol": symbol,
            "value": range(len(dates)),
        }
    ).to_feather(path / f"{symbol}.feather")


def test_windowed_manifest_hash_ignores_rows_after_window(tmp_path: Path) -> None:
    _write_source(tmp_path, "price", "1111", ["2021-12-30", "2022-01-02"])
    before = build_windowed_data_manifest(
        ["1111"], ("2021-01-01", "2022-01-01"), data_root=tmp_path, sources=("price",)
    )
    _write_source(
        tmp_path,
        "price",
        "1111",
        ["2021-12-30", "2022-01-02", "2026-01-01"],
    )
    after = build_windowed_data_manifest(
        ["1111"], ("2021-01-01", "2022-01-01"), data_root=tmp_path, sources=("price",)
    )

    entry = before["symbols"]["1111"]["price"]
    assert entry["rows"] == 1
    assert entry["first"] == "2021-12-30"
    assert before["combined_sha256"] == after["combined_sha256"]


def test_windowed_manifest_pit_sources_use_announce_date(tmp_path: Path) -> None:
    path = tmp_path / "financial_statements"
    path.mkdir()
    pd.DataFrame(
        {
            "date": pd.to_datetime(["2021-12-31"], utc=True),
            "announce_date": pd.to_datetime(["2022-02-01"], utc=True),
            "symbol": "1111",
            "roe": 1.0,
        }
    ).to_feather(path / "1111.feather")

    manifest = build_windowed_data_manifest(
        ["1111"],
        ("2021-01-01", "2022-01-01"),
        data_root=tmp_path,
        sources=("financial_statements",),
    )

    entry = manifest["symbols"]["1111"]["financial_statements"]
    assert entry["rows"] == 0
    assert entry["window_column"] == "announce_date"


def test_subset_selection_is_deterministic_and_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(t1, "available_symbols", lambda **kwargs: ["0003", "0001", "0002"])
    subset, meta = t1.select_deterministic_subset(
        ["0002", "0004", "0001", "0003"], subset_size=2
    )
    assert subset == ["0001", "0002"]
    assert meta["subset_selection_method"]
    assert meta["subset_size"] == 2
    assert meta["broker_available_count"] == 3

    with pytest.raises(t1.T1SmokeError, match="broker coverage intersection"):
        t1.select_deterministic_subset(["0001"], subset_size=2)


def test_coverage_table_reports_daily_rates_and_pit_events() -> None:
    idx = pd.MultiIndex.from_product(
        [pd.date_range("2021-12-27", periods=4, tz="UTC"), ["1111"]],
        names=["date", "symbol"],
    )
    enriched = pd.DataFrame(
        {
            "close": [10.0, 10.1, 10.2, 10.3],
            "foreign_net_chg": [1.0, np.nan, 3.0, 4.0],
            t1.LENDING_OBSERVED: [1.0, 0.0, np.nan, 1.0],
            t1.BROKER_OBSERVED: [np.nan, np.nan, 1.0, 1.0],
            "big_holder_pct": [np.nan, 60.0, 60.0, np.nan],
        },
        index=idx,
    )
    manifest = {
        "symbols": {
            "1111": {
                "price": {"rows": 4, "first": "2021-12-27", "last": "2021-12-30"},
                "chip": {"rows": 4, "first": "2021-12-27", "last": "2021-12-30"},
                "lending": {"rows": 2, "first": "2021-12-27", "last": "2021-12-30"},
                "broker": {"rows": 2, "first": "2021-12-29", "last": "2021-12-30"},
                "holding": {"rows": 1, "first": "2021-12-28", "last": "2021-12-28"},
                "short_suspension": {
                    "rows": 1,
                    "first": "2021-12-29",
                    "last": "2021-12-29",
                },
                "financial_statements": {
                    "rows": 2,
                    "first": "2021-08-13",
                    "last": "2021-11-12",
                },
                "dividends": {"rows": 0, "first": None, "last": None},
            }
        }
    }

    rows = {
        (row["symbol"], row["source"]): row
        for row in t1.coverage_table(manifest, enriched)["rows"]
    }

    price = rows[("1111", "price")]
    assert price["source_kind"] == "daily"
    assert price["coverage_denominator"] == 4
    assert price["observed_bars"] == 4
    assert price["missing_bars"] == 0
    assert price["coverage_rate"] == 1.0

    lending = rows[("1111", "lending")]
    assert lending["coverage_rate"] == 0.5
    assert lending["missing_bars"] == 2
    assert lending["missing_bars_in_span"] == 1
    assert lending["zero_activity_bars_in_span"] == 1
    assert lending["out_of_coverage_bars"] == 0

    broker = rows[("1111", "broker")]
    assert broker["coverage_rate"] == 0.5
    assert broker["missing_bars"] == 2
    assert broker["missing_bars_in_span"] == 0
    assert broker["zero_activity_bars_in_span"] == 0
    assert broker["out_of_coverage_bars"] == 2

    holding = rows[("1111", "holding")]
    assert holding["coverage_denominator"] == 4
    assert holding["observed_bars"] == 2
    assert holding["missing_bars"] == 2
    assert holding["missing_bars_in_span"] == 0
    assert holding["zero_activity_bars_in_span"] is None
    assert holding["out_of_coverage_bars"] == 2

    suspension = rows[("1111", "short_suspension")]
    assert suspension["source_kind"] == "event"
    assert suspension["gate"] is False
    assert suspension["coverage_rate"] is None
    assert suspension["missing_bars"] is None
    assert suspension["event_status"] == "present"

    pit = rows[("1111", "financial_statements")]
    assert pit["source_kind"] == "pit"
    assert pit["coverage_rate"] is None
    assert pit["missing_bars"] is None
    assert pit["pit_event_count"] == 2
    assert pit["last_pit_date"] == "2021-11-12"


def _observed_flag_coverage_table(
    source: str,
    flag: str,
    values: list[float],
    *,
    symbol: str = "1111",
    first: str | None = "2021-12-27",
    last: str | None = "2021-12-30",
) -> dict[str, Any]:
    idx = pd.MultiIndex.from_product(
        [pd.date_range("2021-12-27", periods=len(values), tz="UTC"), [symbol]],
        names=["date", "symbol"],
    )
    enriched = pd.DataFrame({flag: values}, index=idx)
    manifest = {
        "symbols": {
            symbol: {
                source: {
                    "rows": sum(value == 1.0 for value in values),
                    "first": first,
                    "last": last,
                },
            }
        }
    }
    return t1.coverage_table(manifest, enriched)


def _real_holding_enriched(symbols: list[str]) -> pd.DataFrame:
    from invest_ml.feature.panel import build_panel

    panel = build_panel(
        symbols,
        start=t1.PANEL_START,
        end=t1.PANEL_END_EXCLUSIVE,
        data_root=_REAL,
    )
    return enrich_mod.enrich_panel(
        panel,
        financials=False,
        dividends=False,
        lending=False,
        holding=True,
        broker=False,
        window=(t1.PANEL_START, t1.PANEL_END_EXCLUSIVE),
        data_root=_REAL,
    )


def _holding_row(table: dict[str, Any], symbol: str) -> dict[str, Any]:
    rows = [
        row
        for row in table["rows"]
        if row["symbol"] == symbol and row["source"] == "holding"
    ]
    assert len(rows) == 1
    return rows[0]


def _with_flat_weekly_holding(enriched: pd.DataFrame, symbol: str) -> pd.DataFrame:
    out = enriched.copy()
    one = out.xs(symbol, level="symbol")
    hold = load_holding(symbol, data_root=_REAL)
    dates = pd.DatetimeIndex(pd.to_datetime(hold.index, utc=True))
    lo = pd.Timestamp(t1.PANEL_START, tz="UTC")
    hi = pd.Timestamp(t1.PANEL_END_EXCLUSIVE, tz="UTC")
    hold = hold.loc[(dates >= lo) & (dates < hi)].copy()
    aligned = align_by_date(
        pd.DatetimeIndex(one.index),
        hold,
        ["big_holder_pct"],
        direction="backward",
        tolerance=enrich_mod.HOLD_TOLERANCE_WEEKLY,
    )
    out.loc[pd.IndexSlice[:, symbol], "big_holder_pct"] = aligned[
        "big_holder_pct"
    ].to_numpy()
    return out


# ── real-data holding coverage integration ───────────────────────────


@pytest.mark.skipif(
    not _has_real_holding_cases,
    reason="real holding coverage fixtures absent or changed",
)
def test_real_holding_coverage_outage_whitelist_missing_declines() -> None:
    symbol = _REAL_HOLDING_OUTAGE_SYMBOL
    window = (t1.PANEL_START, t1.PANEL_END_EXCLUSIVE)
    manifest = build_windowed_data_manifest([symbol], window, data_root=_REAL)
    enriched = _real_holding_enriched([symbol])
    old_enriched = _with_flat_weekly_holding(enriched, symbol)

    new_row = _holding_row(t1.coverage_table(manifest, enriched, window=window), symbol)
    old_row = _holding_row(t1.coverage_table(manifest, old_enriched, window=window), symbol)

    assert new_row["missing_bars_in_span"] < old_row["missing_bars_in_span"]
    assert evaluate_coverage_row(new_row)["ok"] is True


@pytest.mark.skipif(
    not _has_real_holding_cases,
    reason="real holding coverage fixtures absent or changed",
)
def test_real_holding_coverage_missing_feathers_still_fail_unknown() -> None:
    symbols = list(_REAL_MISSING_HOLDING_SYMBOLS)
    window = (t1.PANEL_START, t1.PANEL_END_EXCLUSIVE)
    manifest = build_windowed_data_manifest(symbols, window, data_root=_REAL)
    enriched = _real_holding_enriched(symbols)
    table = t1.coverage_table(manifest, enriched, window=window)

    for symbol in symbols:
        row = _holding_row(table, symbol)
        assert row["coverage_status"] == t1.UNKNOWN_DAILY_COVERAGE_STATUS
        assert evaluate_coverage_row(row)["ok"] is False


@pytest.mark.skipif(
    not _has_real_holding_cases,
    reason="real holding coverage fixtures absent or changed",
)
def test_real_holding_coverage_unclassified_gap_still_fails() -> None:
    symbol = _REAL_HOLDING_UNCLASSIFIED_SYMBOL
    window = (t1.PANEL_START, t1.PANEL_END_EXCLUSIVE)
    manifest = build_windowed_data_manifest([symbol], window, data_root=_REAL)
    enriched = _real_holding_enriched([symbol])
    table = t1.coverage_table(manifest, enriched, window=window)
    row = _holding_row(table, symbol)
    evaluation = t1.evaluate_coverage_table([row], window=window)

    assert row["missing_bars_in_span"] > 0
    assert evaluation["ok"] is False


@pytest.mark.parametrize(
    ("source", "flag"),
    [("lending", t1.LENDING_OBSERVED), ("broker", t1.BROKER_OBSERVED)],
)
def test_coverage_table_lending_and_broker_true_missing_in_span_fails_closed(
    source: str,
    flag: str,
) -> None:
    table = _observed_flag_coverage_table(source, flag, [1.0, np.nan, 1.0, 1.0])
    row = table["rows"][0]

    assert table["ok"] is False
    assert row["source"] == source
    assert row["coverage_status"] == "in_span_missing"
    assert row["missing_bars_in_span"] == 1
    assert row["zero_activity_bars_in_span"] == 0
    assert row["out_of_coverage_bars"] == 0
    assert table["violations"] == [
        {
            "symbol": "1111",
            "source": source,
            "gate": True,
            "ok": False,
            "reason": "in_span_missing_bars",
            "coverage_status": "in_span_missing",
            "missing_bars_in_span": 1,
            "max_missing_bars_in_span": 0,
        }
    ]


@pytest.mark.parametrize(
    ("source", "flag"),
    [("lending", t1.LENDING_OBSERVED), ("broker", t1.BROKER_OBSERVED)],
)
def test_coverage_table_zero_activity_days_are_not_missing_lending_and_broker(
    source: str,
    flag: str,
) -> None:
    table = _observed_flag_coverage_table(source, flag, [1.0, 0.0, 0.0, 1.0])
    row = table["rows"][0]

    assert table["ok"] is True
    assert row["coverage_status"] == "in_span_complete"
    assert row["missing_bars_in_span"] == 0
    assert row["zero_activity_bars_in_span"] == 2
    assert row["out_of_coverage_bars"] == 0
    assert table["violations"] == []


def test_coverage_table_lending_unknown_manifest_span_fails_closed() -> None:
    table = _observed_flag_coverage_table(
        "lending",
        t1.LENDING_OBSERVED,
        [1.0, 1.0, 1.0, 1.0],
        first=None,
        last=None,
    )
    row = table["rows"][0]

    assert table["ok"] is False
    assert row["coverage_status"] == t1.UNKNOWN_DAILY_COVERAGE_STATUS
    assert row["missing_bars_in_span"] is None
    assert row["zero_activity_bars_in_span"] is None
    assert row["out_of_coverage_bars"] is None
    assert table["violations"] == [
        {
            "symbol": "1111",
            "source": "lending",
            "gate": True,
            "ok": False,
            "reason": "unknown_in_span_coverage",
            "coverage_status": t1.UNKNOWN_DAILY_COVERAGE_STATUS,
        }
    ]


def test_coverage_table_excludes_broker_known_absent_missing_feather() -> None:
    symbol = sorted(gate.BROKER_KNOWN_ABSENT)[0]
    table = _observed_flag_coverage_table(
        "broker",
        t1.BROKER_OBSERVED,
        [1.0, 1.0, 1.0, 1.0],
        symbol=symbol,
        first=None,
        last=None,
    )
    row = table["rows"][0]

    assert table["ok"] is True
    assert table["violations"] == []
    assert table["excluded_known_absent"] == [symbol]
    assert row["coverage_status"] == gate.BROKER_KNOWN_ABSENT_STATUS
    assert row["excluded_known_absent"] is True


def test_coverage_table_lending_missing_feather_still_fails_for_known_absent_symbol() -> None:
    symbol = sorted(gate.BROKER_KNOWN_ABSENT)[0]
    table = _observed_flag_coverage_table(
        "lending",
        t1.LENDING_OBSERVED,
        [1.0, 1.0, 1.0, 1.0],
        symbol=symbol,
        first=None,
        last=None,
    )
    row = table["rows"][0]

    assert table["ok"] is False
    assert row["coverage_status"] == t1.UNKNOWN_DAILY_COVERAGE_STATUS
    assert row["missing_bars_in_span"] is None
    assert row["zero_activity_bars_in_span"] is None
    assert row["out_of_coverage_bars"] is None
    assert table["excluded_known_absent"] == []
    assert table["violations"] == [
        {
            "symbol": symbol,
            "source": "lending",
            "gate": True,
            "ok": False,
            "reason": "unknown_in_span_coverage",
            "coverage_status": t1.UNKNOWN_DAILY_COVERAGE_STATUS,
        }
    ]


def test_coverage_table_broker_missing_feather_outside_known_absent_fails_closed() -> None:
    table = _observed_flag_coverage_table(
        "broker",
        t1.BROKER_OBSERVED,
        [1.0, 1.0, 1.0, 1.0],
        symbol="1111",
        first=None,
        last=None,
    )
    row = table["rows"][0]

    assert table["ok"] is False
    assert row["coverage_status"] == t1.UNKNOWN_DAILY_COVERAGE_STATUS
    assert table["excluded_known_absent"] == []
    assert table["violations"] == [
        {
            "symbol": "1111",
            "source": "broker",
            "gate": True,
            "ok": False,
            "reason": "unknown_in_span_coverage",
            "coverage_status": t1.UNKNOWN_DAILY_COVERAGE_STATUS,
        }
    ]


def test_coverage_table_marks_unwired_daily_source_unknown() -> None:
    idx = pd.MultiIndex.from_product(
        [pd.date_range("2021-12-27", periods=4, tz="UTC"), ["1111"]],
        names=["date", "symbol"],
    )
    enriched = pd.DataFrame({"close": [10.0, 10.1, 10.2, 10.3]}, index=idx)
    manifest = {
        "symbols": {
            "1111": {
                "price": {"rows": 4, "first": "2021-12-27", "last": "2021-12-30"},
                "lending": {"rows": 2, "first": "2021-12-27", "last": "2021-12-30"},
            }
        }
    }

    table = t1.coverage_table(manifest, enriched)
    rows = {(row["symbol"], row["source"]): row for row in table["rows"]}
    lending = rows[("1111", "lending")]

    assert table["ok"] is False
    assert lending["coverage_rate"] is None
    assert lending["observed_bars"] is None
    assert lending["coverage_status"] == "unknown_no_representative_column_or_observed_flag"
    assert table["violations"][0]["reason"] == "unknown_in_span_coverage"


def test_coverage_table_fails_holding_in_span_nan_without_sidecar() -> None:
    idx = pd.MultiIndex.from_product(
        [pd.date_range("2021-12-27", periods=6, tz="UTC"), ["1111"]],
        names=["date", "symbol"],
    )
    enriched = pd.DataFrame(
        {
            "big_holder_pct": [60.0, 61.0, np.nan, np.nan, 62.0, 63.0],
        },
        index=idx,
    )
    manifest = {
        "symbols": {
            "1111": {
                "holding": {"rows": 4, "first": "2021-12-28", "last": "2021-12-31"},
            }
        }
    }

    table = t1.coverage_table(manifest, enriched)
    row = table["rows"][0]

    assert table["ok"] is False
    assert row["source"] == "holding"
    assert row["coverage_status"] == "in_span_missing"
    assert row["missing_bars"] == 2
    assert row["missing_bars_in_span"] == 2
    assert row["out_of_coverage_bars"] == 0
    assert table["violations"] == [
        {
            "symbol": "1111",
            "source": "holding",
            "gate": True,
            "ok": False,
            "reason": "in_span_missing_bars",
            "coverage_status": "in_span_missing",
            "missing_bars_in_span": 2,
            "max_missing_bars_in_span": 0,
        }
    ]


def test_coverage_table_fails_holding_41d_gap_fixture() -> None:
    idx = pd.MultiIndex.from_product(
        [
            pd.to_datetime(["2014-06-30", "2014-08-10", "2014-08-15"], utc=True),
            ["1111"],
        ],
        names=["date", "symbol"],
    )
    enriched = pd.DataFrame(
        {"big_holder_pct": [60.0, np.nan, 61.0]},
        index=idx,
    )
    manifest = {
        "symbols": {
            "1111": {
                "holding": {"rows": 2, "first": "2014-06-30", "last": "2014-08-15"},
            }
        }
    }

    table = t1.coverage_table(manifest, enriched)
    evaluation = t1.evaluate_coverage_table(
        table["rows"], window=(t1.PANEL_START, t1.PANEL_END_EXCLUSIVE)
    )

    assert table["ok"] is False
    assert evaluation["ok"] is False
    assert table["rows"][0]["missing_bars_in_span"] == 1
    assert table["violations"][0]["reason"] == "in_span_missing_bars"


def test_coverage_table_fails_holding_raw_nan_release_fixture() -> None:
    idx = pd.MultiIndex.from_product(
        [pd.to_datetime(["2014-06-30", "2014-07-01"], utc=True), ["1111"]],
        names=["date", "symbol"],
    )
    enriched = pd.DataFrame({"big_holder_pct": [np.nan, np.nan]}, index=idx)
    manifest = {
        "symbols": {
            "1111": {
                "holding": {"rows": 1, "first": "2014-06-30", "last": "2014-06-30"},
            }
        }
    }

    table = t1.coverage_table(manifest, enriched)
    evaluation = t1.evaluate_coverage_table(table["rows"], window=(t1.PANEL_START, t1.PANEL_END_EXCLUSIVE))

    assert table["ok"] is False
    assert evaluation["ok"] is False
    assert table["rows"][0]["missing_bars_in_span"] == 1
    assert table["violations"][0]["source"] == "holding"


class _FakeLoad:
    def __init__(self, panel: pd.DataFrame) -> None:
        self._panel = panel

    def require_complete(self, **kwargs):
        return self

    def to_panel(self) -> pd.DataFrame:
        return self._panel


def _patch_light_run(monkeypatch: pytest.MonkeyPatch, panel: pd.DataFrame) -> None:
    x = pd.DataFrame({"ret_1": [np.nan, 0.1, 0.2]}, index=panel.index[:3])
    monkeypatch.setattr(
        t1,
        "resolve_universe",
        lambda **kwargs: UniverseSelection(
            members=["1111"],
            source="frozen",
            name="u",
            combined_sha256="abc",
            path="universe.json",
            verified=True,
        ),
    )
    monkeypatch.setattr(
        t1,
        "select_deterministic_subset",
        lambda members, data_root=None: (
            ["1111"],
            {
                "subset_selection_method": "fixed",
                "subset_size": 1,
                "subset_symbols": ["1111"],
                "broker_available_count": 1,
            },
        ),
    )

    def fake_load(universe, load_window, **kwargs):
        assert load_window == (t1.PANEL_START, t1.PANEL_END_EXCLUSIVE)
        return _FakeLoad(panel)

    def fake_enrich(p, *, window, **kwargs):
        assert window == (t1.PANEL_START, t1.PANEL_END_EXCLUSIVE)
        out = p.copy()
        out[t1.LENDING_OBSERVED] = 1.0
        out[t1.BROKER_OBSERVED] = 1.0
        return out

    monkeypatch.setattr(t1, "load_universe_frames", fake_load)
    monkeypatch.setattr(t1, "enrich_panel", fake_enrich)
    monkeypatch.setattr(t1, "build_features", lambda panel, spec: x)
    monkeypatch.setattr(
        t1,
        "build_windowed_data_manifest",
        lambda *args, **kwargs: {
            "symbols": {"1111": {"price": {"rows": 3, "first": "2021-01-01", "last": "2021-01-03"}}},
            "combined_sha256": "def",
            "window": [t1.PANEL_START, t1.PANEL_END_EXCLUSIVE],
        },
    )
    monkeypatch.setattr(t1, "gather_repo_states", lambda: [])
    monkeypatch.setattr(t1, "coverage_table", lambda *args, **kwargs: {"ok": True, "rows": []})
    monkeypatch.setattr(
        t1,
        "boundary_warmup_table",
        lambda *args, **kwargs: {
            "ok": True,
            "rows": [{"feature": "ret_1", "budget_understated": False}],
        },
    )
    monkeypatch.setattr(t1, "nan_table", lambda *args, **kwargs: {"ok": True, "rows": []})


def test_run_refuses_universe_overrides(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("UNIVERSE_DYNAMIC_N", "5")
    with pytest.raises(t1.T1SmokeError, match="UNIVERSE_DYNAMIC_N"):
        t1.run_t1_smoke(runs_root=tmp_path / "runs", ledger_path=tmp_path / "ledger.jsonl")
    monkeypatch.delenv("UNIVERSE_DYNAMIC_N")

    monkeypatch.setenv("UNIVERSE_FILE", str(tmp_path / "other_universe.json"))
    with pytest.raises(t1.T1SmokeError, match="UNIVERSE_FILE"):
        t1.run_t1_smoke(runs_root=tmp_path / "runs", ledger_path=tmp_path / "ledger.jsonl")


def test_leakage_failure_stops_before_report_or_ledger(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    panel = _one_symbol_panel(["2021-01-01", "2021-01-02", "2021-01-03"])
    _patch_light_run(monkeypatch, panel)
    called = {"leakage": False}

    def fail_leakage(*args, **kwargs):
        called["leakage"] = True
        raise t1.T1SmokeError("leakage failed")

    monkeypatch.setattr(t1, "leakage_table", fail_leakage)

    with pytest.raises(t1.T1SmokeError, match="leakage failed"):
        t1.run_t1_smoke(
            runs_root=tmp_path / "runs",
            ledger_path=tmp_path / "trials.jsonl",
            run_id="r",
        )

    assert called["leakage"] is True
    assert not (tmp_path / "runs" / "r" / "report.json").exists()
    assert not (tmp_path / "trials.jsonl").exists()


def test_training_failure_writes_fail_closed_report_without_ledger(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    panel = _one_symbol_panel(["2021-01-01", "2021-01-02", "2021-01-03"])
    _patch_light_run(monkeypatch, panel)
    monkeypatch.setattr(
        t1,
        "leakage_table",
        lambda *args, **kwargs: {"ok": True, "audited_boundary": "train_to_select", "checks": []},
    )
    monkeypatch.setattr(
        t1,
        "fit_readiness_model",
        lambda *args, **kwargs: (_ for _ in ()).throw(t1.T1SmokeError("fit failed")),
    )

    with pytest.raises(t1.T1SmokeError, match="fit failed"):
        t1.run_t1_smoke(
            runs_root=tmp_path / "runs",
            ledger_path=tmp_path / "trials.jsonl",
            run_id="r",
        )

    report = json.loads((tmp_path / "runs" / "r" / "report.json").read_text(encoding="utf-8"))
    assert report["schema"] == "invest_ml.t1_smoke/v2"
    assert report["gate_tables"] == [
        "coverage",
        "nan",
        "leakage",
        "boundary_warmup",
        "training",
    ]
    assert report["informational_tables"] == ["manifest"]
    assert report["all_ok"] is False
    assert report["blocked_at"] == "training"
    assert report["training"]["ok"] is False
    assert not (tmp_path / "trials.jsonl").exists()


def test_successful_run_records_readiness_ledger_entry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    panel = _one_symbol_panel(["2021-01-01", "2021-01-02", "2021-01-03"])
    _patch_light_run(monkeypatch, panel)
    monkeypatch.setattr(
        t1,
        "leakage_table",
        lambda *args, **kwargs: {"ok": True, "audited_boundary": "train_to_select", "checks": []},
    )
    monkeypatch.setattr(
        t1,
        "fit_readiness_model",
        lambda *args, **kwargs: {"ok": True, "train_rows": 2, "select_rows": 1},
    )

    report, report_path = t1.run_t1_smoke(
        runs_root=tmp_path / "runs",
        ledger_path=tmp_path / "trials.jsonl",
        run_id="r",
    )

    assert report["all_ok"] is True
    assert report["readiness_outcome"] == "clean_pass"
    assert report["residual_gate"]["reason"] == "not_needed_for_clean_pass"
    assert "holding_cadence_residual_audit" not in report
    assert report["schema"] == "invest_ml.t1_smoke/v2"
    assert "ok" not in report["manifest"]
    assert report["gate_tables"] == [
        "coverage",
        "nan",
        "leakage",
        "boundary_warmup",
        "training",
    ]
    assert report["informational_tables"] == ["manifest"]
    assert report["manifest"]["subset_selection_method"] == "fixed"
    trial = TrialLedger(tmp_path / "trials.jsonl").all()[0]
    assert trial.booked is False
    assert trial.inner_metric["kind"] == "readiness"
    assert trial.inner_metric["holdout_look"] is False
    assert trial.inner_metric["readiness_outcome"] == "clean_pass"
    assert trial.inner_metric["all_ok"] is True
    assert trial.inner_metric["report_path"] == str(report_path)
    assert len(trial.inner_metric["report_sha256"]) == 64


def test_qualified_run_records_readiness_ledger_without_turning_gate_green(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    panel = _one_symbol_panel(["2021-01-01", "2021-01-02", "2021-01-03"])
    _patch_light_run(monkeypatch, panel)
    holding_violation = {
        "source": "holding",
        "symbol": "1213",
        "ok": False,
        "reason": "in_span_missing_bars",
        "missing_bars_in_span": 106,
    }
    readiness = {
        "readiness_outcome": "qualified_pass",
        "all_ok": False,
        "residual_gate": {
            "ok": True,
            "reason": "exact_match",
            "manifest_id": "t1-holding-residual-20260829-v1",
        },
        "ledger_fields": {
            "residual_manifest_id": "t1-holding-residual-20260829-v1",
            "residual_manifest_sha256": "a" * 64,
            "residual_report_path": "runs/holding_cadence_audit/20260829T032957Z/report.json",
            "affected_symbols": 21,
            "residual_violation_count": 42,
            "allowed_for": ["T2_select_only", "T3_single_holdout_verdict"],
            "new_residuals_require": "HUMAN_REQUIRED",
        },
    }
    monkeypatch.setattr(
        t1,
        "coverage_table",
        lambda *args, **kwargs: {
            "ok": False,
            "rows": [{"source": "holding", "symbol": "1213", "ok": False}],
            "violations": [holding_violation],
        },
    )
    monkeypatch.setattr(
        t1,
        "leakage_table",
        lambda *args, **kwargs: {"ok": True, "audited_boundary": "train_to_select", "checks": []},
    )
    monkeypatch.setattr(
        t1,
        "fit_readiness_model",
        lambda *args, **kwargs: {"ok": True, "train_rows": 2, "select_rows": 1},
    )
    monkeypatch.setattr(
        t1,
        "run_holding_cadence_audit",
        lambda *args, **kwargs: {
            "schema": "invest_ml.holding_cadence_audit/v1",
            "ok": False,
            "window": [t1.PANEL_START, t1.PANEL_END_EXCLUSIVE],
            "symbol_count": 299,
            "classification_counts": {"unclassified": 39},
            "excluded_known_absent": ["1311"],
            "violations": [{"kind": "unclassified_gap", "symbol": "1213"}],
        },
    )
    monkeypatch.setattr(
        t1,
        "evaluate_readiness_outcome",
        lambda report, holding_audit: readiness,
    )

    report, report_path = t1.run_t1_smoke(
        runs_root=tmp_path / "runs",
        ledger_path=tmp_path / "trials.jsonl",
        run_id="r",
    )

    assert report["all_ok"] is False
    assert report["coverage"]["ok"] is False
    assert report["coverage"]["violations"] == [holding_violation]
    assert report["readiness_outcome"] == "qualified_pass"
    assert report["residual_gate"]["ok"] is True
    trial = TrialLedger(tmp_path / "trials.jsonl").all()[0]
    assert trial.inner_metric["readiness_outcome"] == "qualified_pass"
    assert trial.inner_metric["all_ok"] is False
    assert trial.inner_metric["report_path"] == str(report_path)
    assert trial.inner_metric["residual_manifest_id"] == "t1-holding-residual-20260829-v1"
    assert trial.inner_metric["residual_manifest_sha256"] == "a" * 64
    assert trial.inner_metric["residual_report_path"] == (
        "runs/holding_cadence_audit/20260829T032957Z/report.json"
    )
    assert trial.inner_metric["affected_symbols"] == 21
    assert trial.inner_metric["residual_violation_count"] == 42
    assert trial.inner_metric["allowed_for"] == ["T2_select_only", "T3_single_holdout_verdict"]
    assert trial.inner_metric["new_residuals_require"] == "HUMAN_REQUIRED"


def test_nan_table_keeps_true_missing_out_of_warmup() -> None:
    dates = pd.date_range("2021-01-01", periods=5, tz="UTC")
    idx = pd.MultiIndex.from_product([dates, ["1111"]], names=["date", "symbol"])
    x = pd.DataFrame({"lending_fee": [np.nan, 0.5, np.nan, 0.6, 0.7]}, index=idx)
    panel = pd.DataFrame({t1.LENDING_OBSERVED: [1.0, 0.0, 1.0, 1.0, 1.0]}, index=idx)
    spec = FeatureSpec((Feature("lending_fee", lambda df: df["x"]),), shift=1)
    boundary = {"rows": [{"feature": "lending_fee", "budget_understated": False}]}

    table = t1.nan_table(x, panel, spec, {"lending_fee": 1}, boundary)
    row = table["rows"][0]

    assert row["ok"] is True
    assert row["nan_count_warmup"] == 1
    assert row["nan_count_true_missing_or_undefined"] == 1
    assert row["buckets"]["undefined_no_activity"] == 1


def test_boundary_warmup_late_source_is_not_failure() -> None:
    dates = pd.date_range("2021-01-25", periods=12, tz="UTC")
    idx = pd.MultiIndex.from_product([dates, ["1111"]], names=["date", "symbol"])
    x = pd.DataFrame({"broker_net_norm": np.nan}, index=idx)
    panel = pd.DataFrame({t1.BROKER_OBSERVED: np.nan}, index=idx)
    spec = FeatureSpec((Feature("broker_net_norm", lambda df: df["x"]),), shift=1)

    table = t1.boundary_warmup_table(x, panel, spec, {"broker_net_norm": 1})
    row = table["rows"][0]

    assert table["ok"] is True
    assert row["coverage_status_at_select_start"] == "source_not_started"
    assert row["warmup_satisfied_before_select"] is True


def test_boundary_warmup_overlong_lookback_fails() -> None:
    dates = pd.date_range("2021-01-25", periods=12, tz="UTC")
    idx = pd.MultiIndex.from_product([dates, ["1111"]], names=["date", "symbol"])
    x = pd.DataFrame({"ret_1": 1.0}, index=idx)
    panel = pd.DataFrame(index=idx)
    spec = FeatureSpec((Feature("ret_1", lambda df: df["x"]),), shift=1)

    table = t1.boundary_warmup_table(x, panel, spec, {"ret_1": 999})

    assert table["ok"] is False
    assert table["rows"][0]["warmup_satisfied_before_select"] is False


def test_boundary_warmup_is_per_symbol_for_late_listings() -> None:
    early = pd.bdate_range("2021-01-25", periods=12, tz="UTC")
    late_1293 = pd.bdate_range("2021-10-29", periods=6, tz="UTC")
    late_1343 = pd.bdate_range("2021-03-25", periods=6, tz="UTC")
    index = pd.MultiIndex.from_tuples(
        [(day, "1111") for day in early]
        + [(day, "1293") for day in late_1293]
        + [(day, "1343") for day in late_1343],
        names=["date", "symbol"],
    )
    values = []
    for _, symbol in index:
        position = sum(1 for _, seen in index[: len(values)] if seen == symbol)
        values.append(np.nan if position < 2 else float(position))
    x = pd.DataFrame({"ret_1": values}, index=index)
    panel = pd.DataFrame({"close": 1.0}, index=index)
    spec = FeatureSpec((Feature("ret_1", lambda df: df["close"]),), shift=1)

    table = t1.boundary_warmup_table(x, panel, spec, {"ret_1": 2})
    row = table["rows"][0]
    eligibility = {item["symbol"]: item for item in row["symbol_eligibility"]}

    assert table["ok"] is True
    assert row["bars_before_select_min"] == 0
    assert eligibility["1293"]["eligible_from"].startswith("2021-11-02")
    assert eligibility["1343"]["eligible_from"].startswith("2021-03-29")
    assert eligibility["1293"]["excluded_rows_before_eligible"] == 2
    assert eligibility["1343"]["excluded_rows_before_eligible"] == 2


def test_apply_eligibility_mask_blocks_early_values_and_allows_later_rows() -> None:
    dates = pd.date_range("2021-10-29", periods=5, tz="UTC")
    index = pd.MultiIndex.from_product([dates, ["1293"]], names=["date", "symbol"])
    x = pd.DataFrame({"ret_1": [9.0, 9.0, 1.0, 2.0, 3.0]}, index=index)
    boundary = {
        "rows": [
            {
                "feature": "ret_1",
                "symbol_eligibility": [
                    {"symbol": "1293", "eligible_from": dates[2].isoformat()}
                ],
            }
        ]
    }

    masked = t1.apply_eligibility_mask(x, boundary)

    assert masked.iloc[:2, 0].isna().all()
    assert masked.iloc[2:, 0].tolist() == [1.0, 2.0, 3.0]


def test_boundary_warmup_outcome_blind_fixture_keeps_all_300_members() -> None:
    dates = pd.bdate_range("2021-01-29", periods=4, tz="UTC")
    symbols = [f"{1000 + value}" for value in range(300)]
    index = pd.MultiIndex.from_product([dates, symbols], names=["date", "symbol"])
    # MultiIndex.from_product is date-major; set the first date to NaN and all
    # later dates valid without creating labels or outcome columns.
    values = np.ones(len(index), dtype=float)
    values[index.get_level_values("date") == dates[0]] = np.nan
    x = pd.DataFrame({"ret_1": values}, index=index)
    panel = pd.DataFrame({"close": 1.0}, index=index)
    spec = FeatureSpec((Feature("ret_1", lambda df: df["close"]),), shift=1)

    table = t1.boundary_warmup_table(x, panel, spec, {"ret_1": 1})
    masked = t1.apply_eligibility_mask(x, table)

    assert table["ok"] is True
    assert len(table["rows"][0]["symbol_eligibility"]) == 300
    assert masked.index.get_level_values("symbol").nunique() == 300
    assert len(masked) == len(x)
