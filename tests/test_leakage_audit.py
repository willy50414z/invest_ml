"""invest_ml.feature.leakage — the automated 生死線 gatekeeper (M11)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from invest_ml.feature.leakage import LeakageError, leakage_audit
from invest_ml.feature.normalize import TrainFitScaler


def _panel(n_days: int, symbols=("A", "B"), *, shift: int = 1) -> pd.DataFrame:
    """A clean, properly-shifted (date, symbol) feature panel."""
    dates = pd.date_range("2020-01-01", periods=n_days, freq="D", tz="UTC")
    rng = np.random.default_rng(0)
    parts = []
    for s in symbols:
        raw = pd.DataFrame(
            {"f1": rng.normal(size=n_days), "f2": rng.normal(size=n_days)},
            index=dates,
        )
        if shift:
            raw = raw.shift(shift)  # head → NaN, mimicking build_features
        sub = pd.concat({s: raw}, names=["symbol"]).swaplevel(0, 1)
        parts.append(sub)
    out = pd.concat(parts).sort_index()
    out.index.names = ["date", "symbol"]
    return out


TRAIN = ("2020-01-01", "2020-03-31")
SELECT = ("2020-05-01", "2020-06-30")
HOLDOUT = ("2020-08-01", "2020-09-30")


def test_clean_panel_passes() -> None:
    x = _panel(300)
    rep = leakage_audit(
        x,
        train_range=TRAIN,
        select_range=SELECT,
        holdout_range=HOLDOUT,
        embargo="14D",
    )
    assert rep.ok
    rep.raise_if_failed()  # does not raise
    assert not rep.failed


def test_overlapping_ranges_flag_segment_and_rows() -> None:
    x = _panel(300)
    rep = leakage_audit(
        x,
        train_range=("2020-01-01", "2020-06-30"),
        holdout_range=("2020-06-01", "2020-09-30"),  # overlaps train
        embargo="0D",
    )
    assert not rep.ok
    names = {c.name for c in rep.failed}
    assert "segment_ranges" in names
    assert "row_overlap" in names
    with pytest.raises(LeakageError, match="overlap"):
        rep.raise_if_failed()


def test_embargo_too_short_flags_segment() -> None:
    x = _panel(300)
    rep = leakage_audit(
        x,
        train_range=("2020-01-01", "2020-03-31"),
        holdout_range=("2020-04-05", "2020-06-30"),  # only ~5-day gap
        embargo="30D",
    )
    seg = next(c for c in rep.checks if c.name == "segment_ranges")
    assert not seg.passed and "embargo" in seg.detail
    assert not rep.ok


def test_unshifted_column_is_warning_not_critical() -> None:
    x = _panel(300, shift=0)  # NOT shifted → first bar per symbol is finite
    rep = leakage_audit(
        x, train_range=TRAIN, select_range=SELECT, holdout_range=HOLDOUT, embargo="0D"
    )
    shift_check = next(c for c in rep.checks if c.name == "feature_shift")
    assert not shift_check.passed
    assert shift_check.severity == "warning"
    assert rep.ok  # warning alone does not flip ok
    rep.raise_if_failed()  # critical-only → no raise
    with pytest.raises(LeakageError):
        rep.raise_if_failed(strict=True)  # strict raises on the warning


def test_scaler_fit_on_train_passes() -> None:
    x = _panel(300)
    train = x[x.index.get_level_values("date") <= TRAIN[1]]
    scaler = TrainFitScaler(method="robust").fit(train)
    rep = leakage_audit(
        x,
        train_range=TRAIN,
        holdout_range=HOLDOUT,
        embargo="0D",
        scaler=scaler,
    )
    sc = next(c for c in rep.checks if c.name == "scaler_train_only")
    assert sc.passed and rep.ok


def test_scaler_fit_on_full_sample_is_flagged() -> None:
    x = _panel(300)
    # Deliberate contamination: fit on the WHOLE panel, not just train.
    scaler = TrainFitScaler(method="robust").fit(x)
    rep = leakage_audit(
        x,
        train_range=TRAIN,
        holdout_range=HOLDOUT,
        embargo="0D",
        scaler=scaler,
    )
    sc = next(c for c in rep.checks if c.name == "scaler_train_only")
    assert not sc.passed
    assert not rep.ok
    with pytest.raises(LeakageError, match="train-only"):
        rep.raise_if_failed()


def test_report_to_frame_and_str() -> None:
    x = _panel(300)
    rep = leakage_audit(x, train_range=TRAIN, holdout_range=HOLDOUT, embargo="0D")
    frame = rep.to_frame()
    assert {"passed", "severity", "detail"} <= set(frame.columns)
    assert "LeakageReport" in str(rep)


def _panel_with_late_source(n_days: int = 300) -> pd.DataFrame:
    """Panel whose ``f_late`` column only has data after the train segment.

    Mimics a source such as broker flow (coverage starts 2021-06) entering a
    2015–2020 train window: legitimate, all-NaN on train.
    """
    x = _panel(n_days)
    dates = x.index.get_level_values("date")
    late = pd.Series(np.nan, index=x.index)
    late[dates > pd.Timestamp(HOLDOUT[0], tz="UTC")] = 1.5
    x["f_late"] = late
    return x


def test_all_nan_train_column_is_not_a_leak() -> None:
    # C1-1: both the audited scaler and the audit's re-fit get center=NaN for a
    # column that is all-NaN on train; equal_nan=False used to call that a leak.
    x = _panel_with_late_source()
    train = x[x.index.get_level_values("date") <= TRAIN[1]]
    scaler = TrainFitScaler(method="robust").fit(train)
    assert np.isnan(scaler.center_["f_late"])  # the legitimate all-NaN case
    rep = leakage_audit(
        x, train_range=TRAIN, holdout_range=HOLDOUT, embargo="0D", scaler=scaler
    )
    sc = next(c for c in rep.checks if c.name == "scaler_train_only")
    assert sc.passed and rep.ok


def test_full_sample_fit_still_flagged_with_late_source() -> None:
    # …and the fix must not blunt the check: a scaler that saw the hold-out gets
    # a finite center for f_late where a train-only fit gets NaN.
    x = _panel_with_late_source()
    scaler = TrainFitScaler(method="robust").fit(x)
    rep = leakage_audit(
        x, train_range=TRAIN, holdout_range=HOLDOUT, embargo="0D", scaler=scaler
    )
    sc = next(c for c in rep.checks if c.name == "scaler_train_only")
    assert not sc.passed and not rep.ok
