"""Holding cadence audit invariants."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from invest_ml.train import holding_cadence as hc

UTC = "UTC"


def _holding_frame(
    dates: list[str],
    values: list[float],
    *,
    symbol: str = "1111",
) -> pd.DataFrame:
    idx = pd.to_datetime(dates, utc=True)
    return pd.DataFrame(
        {
            "date": idx,
            "timestamp": idx.astype("int64") // 10**9,
            "symbol": [symbol] * len(idx),
            "timeframe": ["1w"] * len(idx),
            "big_holder_pct": values,
            "retail_holder_pct": [5.0] * len(idx),
            "total_holders": [1000] * len(idx),
        },
        index=idx,
    )


def _write_holding(root: Path, symbol: str, dates: list[str], values: list[float]) -> None:
    path = root / "holding"
    path.mkdir(parents=True, exist_ok=True)
    _holding_frame(dates, values, symbol=symbol).to_feather(path / f"{symbol}.feather")


@pytest.mark.parametrize(
    ("prev_release", "next_release", "expected"),
    [
        ("2021-01-01", "2021-01-15", "weekly_normal"),
        ("2014-06-30", "2014-08-09", "monthly_normal"),
        ("2014-06-30", "2014-08-10", "unclassified"),
        ("2016-02-03", "2016-02-19", "holiday_whitelisted"),
    ],
)
def test_classify_gap_boundaries(prev_release: str, next_release: str, expected: str) -> None:
    assert (
        hc.classify_gap(
            pd.Timestamp(prev_release, tz=UTC),
            pd.Timestamp(next_release, tz=UTC),
        )
        == expected
    )


def test_non_exact_holiday_pair_is_not_whitelisted() -> None:
    assert (
        hc.classify_gap(
            pd.Timestamp("2016-02-02", tz=UTC),
            pd.Timestamp("2016-02-19", tz=UTC),
        )
        == "unclassified"
    )


def test_missing_holding_feather_is_a_violation(tmp_path: Path) -> None:
    (tmp_path / "holding").mkdir()

    row = hc.audit_symbol("1111", data_root=tmp_path)

    assert row["ok"] is False
    assert row["status"] == "no_holding_feather"
    assert row["violations"][0]["kind"] == "missing_holding_feather"


def test_raw_nan_release_is_a_violation(tmp_path: Path) -> None:
    _write_holding(tmp_path, "1111", ["2014-06-30", "2014-07-30"], [60.0, float("nan")])

    report = hc.run_holding_cadence_audit(["1111"], data_root=tmp_path)

    assert report["ok"] is False
    assert report["violations"][0]["kind"] == "raw_nan_release"
    assert report["violations"][0]["symbol"] == "1111"
    assert report["violations"][0]["release_date"] == "2014-07-30"


def test_unclassified_gap_is_a_violation_with_symbol_and_gap_detail(tmp_path: Path) -> None:
    _write_holding(tmp_path, "1111", ["2015-05-08", "2015-05-29"], [70.0, 71.0])

    report = hc.run_holding_cadence_audit(["1111"], data_root=tmp_path)

    assert report["ok"] is False
    violation = report["violations"][0]
    assert violation["kind"] == "unclassified_gap"
    assert violation["symbol"] == "1111"
    assert violation["prev_release"] == "2015-05-08"
    assert violation["next_release"] == "2015-05-29"
    assert violation["gap_days"] == 21


def test_known_monthly_and_holiday_cadence_fixture_passes(tmp_path: Path) -> None:
    _write_holding(
        tmp_path,
        "1111",
        ["2014-06-30", "2014-07-30"],
        [60.0, 61.0],
    )
    _write_holding(
        tmp_path,
        "2222",
        ["2016-02-03", "2016-02-19"],
        [80.0, 81.0],
    )

    report = hc.run_holding_cadence_audit(["1111", "2222"], data_root=tmp_path)

    assert report["ok"] is True
    assert report["violations"] == []
    assert report["classification_counts"] == {
        "holiday_whitelisted": 1,
        "monthly_normal": 1,
    }


def test_main_refuses_dynamic_universe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UNIVERSE_DYNAMIC_N", "5")

    with pytest.raises(hc.HoldingCadenceAuditError, match="UNIVERSE_DYNAMIC_N"):
        hc.main()


def test_main_refuses_non_frozen_universe_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("UNIVERSE_DYNAMIC_N", raising=False)
    monkeypatch.setenv("UNIVERSE_FILE", str(tmp_path / "other.json"))

    with pytest.raises(hc.HoldingCadenceAuditError, match="UNIVERSE_FILE"):
        hc.main()
