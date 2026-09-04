"""invest_ml.feature M-series: build (M2), normalize (M3/M4), tradability (M9),
labels (M12).  Deterministic synthetic panels — no data dependency."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from invest_ml.feature.build import (
    Feature,
    FeatureSpec,
    FeatureSpecError,
    build_features,
)
from invest_ml.feature.labels import LabelError, make_labels
from invest_ml.feature.normalize import (
    ScalerError,
    TrainFitScaler,
    cross_sectional_zscore,
)
from invest_ml.feature.tradability import tradability_mask


def _panel(per_symbol: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """{symbol: DatetimeIndex frame} → (date, symbol) MultiIndex panel."""
    parts = []
    for sym, df in per_symbol.items():
        sub = pd.concat({sym: df}, names=["symbol"]).swaplevel(0, 1)
        parts.append(sub)
    out = pd.concat(parts).sort_index()
    out.index.names = ["date", "symbol"]
    return out


def _dates(n: int) -> pd.DatetimeIndex:
    return pd.date_range("2024-01-01", periods=n, freq="D", tz="UTC")


# ── M2 build_features ─────────────────────────────────────────────────────


def test_build_features_shifts_per_symbol() -> None:
    d = _dates(5)
    a = pd.DataFrame({"close": [1.0, 2, 3, 4, 5]}, index=d)
    b = pd.DataFrame({"close": [10.0, 20, 30, 40, 50]}, index=d)
    panel = _panel({"A": a, "B": b})
    spec = FeatureSpec(
        features=(Feature("c", lambda df: df["close"], ("close",)),), shift=1
    )
    x = build_features(panel, spec)
    # First row of EACH symbol is shifted out → NaN; no cross-symbol bleed.
    assert np.isnan(x.loc[(d[0], "A"), "c"])
    assert np.isnan(x.loc[(d[0], "B"), "c"])
    # B's first real value is B's own t0 (10), never A's last (5).
    assert x.loc[(d[1], "B"), "c"] == 10.0
    assert x.loc[(d[1], "A"), "c"] == 1.0


def test_build_features_dataframe_output_keeps_own_columns() -> None:
    d = _dates(3)
    panel = _panel({"A": pd.DataFrame({"close": [1.0, 2, 3]}, index=d)})

    def two_cols(df: pd.DataFrame) -> pd.DataFrame:
        return pd.DataFrame({"lo": df["close"], "hi": df["close"] * 2}, index=df.index)

    spec = FeatureSpec(
        features=(Feature("ignored", two_cols, ("close",)),), shift=0
    )
    x = build_features(panel, spec)
    assert list(x.columns) == ["lo", "hi"]


def test_build_features_panel_kind_sees_whole_frame() -> None:
    d = _dates(3)
    panel = _panel(
        {
            "A": pd.DataFrame({"close": [1.0, 2, 3]}, index=d),
            "B": pd.DataFrame({"close": [4.0, 5, 6]}, index=d),
        }
    )
    # Cross-sectional rank: needs both symbols present per date.
    def xrank(p: pd.DataFrame) -> pd.Series:
        return p["close"].groupby(level="date").rank(pct=True).rename("r")

    spec = FeatureSpec(
        features=(Feature("r", xrank, ("close",), kind="panel"),), shift=0
    )
    x = build_features(panel, spec)
    assert x.loc[(d[0], "A"), "r"] == 0.5  # A<B → lower rank
    assert x.loc[(d[0], "B"), "r"] == 1.0


def test_build_features_rejects_non_multiindex() -> None:
    df = pd.DataFrame({"close": [1.0, 2]}, index=_dates(2))
    spec = FeatureSpec(features=(Feature("c", lambda d: d["close"], ("close",)),))
    with pytest.raises(FeatureSpecError, match="MultiIndex"):
        build_features(df, spec)


def test_build_features_missing_column_fails_loud() -> None:
    panel = _panel({"A": pd.DataFrame({"close": [1.0, 2]}, index=_dates(2))})
    spec = FeatureSpec(features=(Feature("v", lambda d: d["volume"], ("volume",)),))
    with pytest.raises(FeatureSpecError, match="missing columns"):
        build_features(panel, spec)


def test_feature_spec_rejects_duplicates_and_empty() -> None:
    with pytest.raises(FeatureSpecError, match="duplicate"):
        FeatureSpec(
            features=(
                Feature("x", lambda d: d["close"]),
                Feature("x", lambda d: d["close"]),
            )
        )
    with pytest.raises(FeatureSpecError, match="at least one"):
        FeatureSpec(features=())


# ── M3 TrainFitScaler ─────────────────────────────────────────────────────


def test_scaler_freezes_train_stats_and_clips() -> None:
    train = pd.DataFrame({"a": [1.0, 2, 3, 4, 5]})  # median 3, IQR 2
    sc = TrainFitScaler(method="robust", clip=5.0).fit(train)
    out = sc.transform(pd.DataFrame({"a": [3.0, 5.0, 100.0]}))
    assert out["a"].iloc[0] == pytest.approx(0.0)  # (3-3)/2
    assert out["a"].iloc[1] == pytest.approx(1.0)  # (5-3)/2
    assert out["a"].iloc[2] == pytest.approx(5.0)  # (100-3)/2 clipped to 5


def test_scaler_column_mismatch_and_unfitted_fail_closed() -> None:
    sc = TrainFitScaler()
    with pytest.raises(ScalerError, match="before fit"):
        sc.transform(pd.DataFrame({"a": [1.0]}))
    sc.fit(pd.DataFrame({"a": [1.0, 2, 3]}))
    with pytest.raises(ScalerError, match="column mismatch"):
        sc.transform(pd.DataFrame({"b": [1.0]}))


def test_scaler_constant_column_no_inf() -> None:
    sc = TrainFitScaler(method="robust").fit(pd.DataFrame({"k": [7.0, 7.0, 7.0]}))
    out = sc.transform(pd.DataFrame({"k": [7.0, 9.0]}))
    assert np.isfinite(out["k"]).all()  # scale forced to 1, not 0 → no inf


def test_scaler_save_load_roundtrip(tmp_path) -> None:
    train = pd.DataFrame({"a": [1.0, 2, 3], "b": [4.0, 5, 6]})
    sc = TrainFitScaler(method="standard", clip=3.0).fit(train)
    p = tmp_path / "scaler.json"
    sc.save(p)
    sc2 = TrainFitScaler.load(p)
    x = pd.DataFrame({"a": [2.0], "b": [5.0]})
    pd.testing.assert_frame_equal(sc.transform(x), sc2.transform(x))


def test_scaler_json_is_strict_when_a_column_is_all_nan(tmp_path) -> None:
    # C1-8: an all-NaN train column (a source whose coverage starts later) gave
    # center=NaN, which Python writes as the bare token `NaN` — not valid JSON.
    train = pd.DataFrame({"a": [1.0, 2, 3], "late": [np.nan] * 3})
    sc = TrainFitScaler().fit(train)
    p = tmp_path / "scaler.json"
    sc.save(p)
    raw = p.read_text(encoding="utf-8")
    assert "NaN" not in raw and '"late": null' in raw
    # strict parsers (any non-Python reader) must accept it
    def _reject(token):  # pragma: no cover - only runs if the file regresses
        raise ValueError(f"non-standard JSON constant: {token}")

    json.loads(raw, parse_constant=_reject)
    back = TrainFitScaler.load(p)
    assert np.isnan(back.center_["late"])  # null round-trips back to NaN
    assert back.scale_["late"] == 1.0


def test_scaler_save_rejects_infinite_parameter(tmp_path) -> None:
    sc = TrainFitScaler().fit(pd.DataFrame({"a": [1.0, 2, 3]}))
    sc.center_["a"] = np.inf
    with pytest.raises(ScalerError, match="non-finite"):
        sc.save(tmp_path / "scaler.json")


# ── M4 cross_sectional_zscore ─────────────────────────────────────────────


def test_cross_sectional_zscore_within_date() -> None:
    d = _dates(1)
    panel = _panel(
        {
            "A": pd.DataFrame({"v": [1.0]}, index=d),
            "B": pd.DataFrame({"v": [2.0]}, index=d),
            "C": pd.DataFrame({"v": [3.0]}, index=d),
        }
    )
    z = cross_sectional_zscore(panel, method="zscore", clip=None)
    # values 1,2,3 → mean 2, population std... pandas std is sample (ddof=1)=1.
    assert z["v"].mean() == pytest.approx(0.0)
    assert z.loc[(d[0], "B"), "v"] == pytest.approx(0.0)


def test_cross_sectional_min_obs_blanks_thin_dates() -> None:
    d = _dates(1)
    panel = _panel(
        {
            "A": pd.DataFrame({"v": [1.0]}, index=d),
            "B": pd.DataFrame({"v": [2.0]}, index=d),
        }
    )
    z = cross_sectional_zscore(panel, min_obs=3, clip=None)
    assert z["v"].isna().all()  # only 2 names, need 3


def test_cross_sectional_requires_multiindex_level() -> None:
    df = pd.DataFrame({"v": [1.0, 2]}, index=_dates(2))
    with pytest.raises(ScalerError, match="MultiIndex"):
        cross_sectional_zscore(df)


# ── M9 tradability_mask ────────────────────────────────────────────────────


def test_tradability_limit_lock_and_disposition_block() -> None:
    d = _dates(3)
    df = pd.DataFrame(
        {
            "limit_status": ["+", None, None],
            "disposition_stock": [None, "D", None],
            "attention_stock": [None, None, "A"],
            "full_delivery": [None, None, None],
            "value": [1e6, 1e6, 1e6],
            "volume": [1.0, 1.0, 1.0],
        },
        index=d,
    )
    tm = tradability_mask(_panel({"X": df}), min_value=None)
    assert tm.loc[(d[0], "X"), "limit_locked"]
    assert not tm.loc[(d[0], "X"), "tradable"]  # limit lock blocks
    assert tm.loc[(d[1], "X"), "is_disposition"]
    assert not tm.loc[(d[1], "X"), "tradable"]  # disposition blocks
    # Attention alone does NOT block.
    assert tm.loc[(d[2], "X"), "is_attention"]
    assert tm.loc[(d[2], "X"), "tradable"]


def test_tradability_illiquidity_gate() -> None:
    d = _dates(2)
    df = pd.DataFrame(
        {
            "limit_status": [None, None],
            "disposition_stock": [None, None],
            "attention_stock": [None, None],
            "full_delivery": [None, None],
            "value": [10.0, 10_000.0],
            "volume": [1.0, 1.0],
        },
        index=d,
    )
    tm = tradability_mask(_panel({"X": df}), min_value=1000.0)
    assert tm.loc[(d[0], "X"), "illiquid"] and not tm.loc[(d[0], "X"), "tradable"]
    assert not tm.loc[(d[1], "X"), "illiquid"] and tm.loc[(d[1], "X"), "tradable"]


def test_tradability_full_delivery_toggle() -> None:
    d = _dates(1)
    df = pd.DataFrame(
        {
            "limit_status": [None],
            "disposition_stock": [None],
            "attention_stock": [None],
            "full_delivery": ["Y"],
            "value": [1e6],
            "volume": [1.0],
        },
        index=d,
    )
    panel = _panel({"X": df})
    assert not tradability_mask(panel, block_full_delivery=True).iloc[0]["tradable"]
    assert tradability_mask(panel, block_full_delivery=False).iloc[0]["tradable"]


# ── M12 make_labels ────────────────────────────────────────────────────────


def _ohlc(close, high, low) -> pd.DataFrame:
    d = _dates(len(close))
    return pd.DataFrame({"close": close, "high": high, "low": low}, index=d)


def test_labels_tp_hit_first() -> None:
    # entry close[0]=100; bar1 high 109 hits +8% (108) before any -5% (95).
    df = _ohlc([100, 101, 102], [100, 109, 103], [100, 100, 101])
    lab = make_labels(_panel({"X": df}), horizon=2, tp=0.08, sl=0.05)
    row = lab.xs("X", level="symbol").iloc[0]
    assert row["label"] == 1.0 and row["exit_reason"] == "tp"
    assert row["label_return"] == pytest.approx(0.08)
    assert row["exit_offset"] == 1.0


def test_labels_sl_hit_first() -> None:
    df = _ohlc([100, 99, 98], [100, 101, 99], [100, 94, 90])  # bar1 low 94 < 95
    lab = make_labels(_panel({"X": df}), horizon=2, tp=0.08, sl=0.05)
    row = lab.xs("X", level="symbol").iloc[0]
    assert row["label"] == -1.0 and row["exit_reason"] == "sl"


def test_labels_ambiguous_same_bar_resolves_to_stop() -> None:
    # bar1 range spans BOTH barriers (low 94 ≤ 95 and high 109 ≥ 108).
    df = _ohlc([100, 100, 100], [100, 109, 100], [100, 94, 100])
    lab = make_labels(_panel({"X": df}), horizon=2, tp=0.08, sl=0.05)
    assert lab.xs("X", level="symbol").iloc[0]["label"] == -1.0  # conservative


def test_labels_timeout_zero_vs_terminal_sign() -> None:
    df = _ohlc([100, 101, 103], [100, 102, 104], [100, 100, 101])  # no barrier hit
    z = make_labels(_panel({"X": df}), horizon=2, tp=0.50, sl=0.50)
    assert z.xs("X", level="symbol").iloc[0]["label"] == 0.0
    t = make_labels(
        _panel({"X": df}), horizon=2, tp=0.50, sl=0.50, label_by_terminal=True
    )
    assert t.xs("X", level="symbol").iloc[0]["label"] == 1.0  # +3% terminal


def test_labels_tail_is_nan_and_bad_horizon_raises() -> None:
    df = _ohlc([100, 101, 102, 103], [101] * 4, [99] * 4)
    lab = make_labels(_panel({"X": df}), horizon=2, tp=0.5, sl=0.5)
    xs = lab.xs("X", level="symbol")
    assert xs["label"].iloc[-2:].isna().all()  # last horizon bars unlabelled
    with pytest.raises(LabelError, match="horizon"):
        make_labels(_panel({"X": df}), horizon=0)


# --- entry_delay: the execution clock the backtest actually fills on ---------


def _bars_for_delay():
    """Prices where the up-barrier is touched on exactly one known bar."""
    import pandas as pd

    idx = pd.bdate_range("2022-01-03", periods=8)
    # close flat at 100 except the touch bar; high spikes only on index 3.
    df = pd.DataFrame(
        {
            "open": 100.0,
            "high": [100.0, 100.0, 100.0, 120.0, 100.0, 100.0, 100.0, 100.0],
            "low": 100.0,
            "close": 100.0,
            "volume": 1_000.0,
        },
        index=idx,
    )
    return df


def test_entry_delay_shifts_the_barrier_scan_and_the_offset_origin() -> None:
    """The offset must count from the bar the trade opens on.

    Same prices, same barrier, same touch bar (index 3).  Deciding on row 0 and
    filling on row 0 is 3 bars away; filling on row 1 is 2 bars away.  If the
    offset did not move with the entry, a backtest filling at t+1 would hold one
    bar too long -- the outcome-leak this parameter exists to close.
    """
    panel = _panel({"X": _bars_for_delay()})

    same_bar = make_labels(panel, horizon=5, tp=0.10, sl=0.50)
    next_bar = make_labels(panel, horizon=5, tp=0.10, sl=0.50, entry_delay=1)

    assert same_bar["exit_offset"].iloc[0] == 3.0
    assert next_bar["exit_offset"].iloc[0] == 2.0
    assert same_bar["exit_reason"].iloc[0] == "tp"
    assert next_bar["exit_reason"].iloc[0] == "tp"


def test_entry_delay_one_can_see_a_touch_on_the_very_next_bar() -> None:
    """offset=1 means "the barrier went in the bar after I filled".

    Under the old clock this case was unrepresentable at the fill bar: the exit
    was scheduled for t+2 even though the barrier had already gone at t+1.
    """
    import pandas as pd

    df = _bars_for_delay()
    df.loc[df.index[2], "high"] = 120.0   # touch one bar after a t+1 fill
    df.loc[df.index[3], "high"] = 100.0
    panel = _panel({"X": df})

    labels = make_labels(panel, horizon=5, tp=0.10, sl=0.50, entry_delay=1)

    assert labels["exit_offset"].iloc[0] == 1.0


def test_entry_delay_extends_the_unlabelled_tail() -> None:
    """A delayed fill needs one more bar of future, so one more row is NaN."""
    panel = _panel({"X": _bars_for_delay()})

    same_bar = make_labels(panel, horizon=3, tp=0.10, sl=0.50)
    next_bar = make_labels(panel, horizon=3, tp=0.10, sl=0.50, entry_delay=1)

    assert same_bar["exit_offset"].notna().sum() - next_bar["exit_offset"].notna().sum() == 1


def test_entry_delay_defaults_to_the_historical_semantics() -> None:
    """Every pre-existing caller must keep meaning what it meant."""
    panel = _panel({"X": _bars_for_delay()})

    default = make_labels(panel, horizon=5, tp=0.10, sl=0.50)
    explicit = make_labels(panel, horizon=5, tp=0.10, sl=0.50, entry_delay=0)

    pd.testing.assert_frame_equal(default, explicit)


def test_entry_delay_rejects_a_negative_value() -> None:
    panel = _panel({"X": _bars_for_delay()})
    with pytest.raises(LabelError):
        make_labels(panel, horizon=3, tp=0.10, sl=0.50, entry_delay=-1)


def test_entry_delay_does_not_count_a_touch_on_the_fill_bar_itself() -> None:
    """The scan starts after the fill, not at it.

    You are filled at ``close[e]``.  A barrier touched during bar ``e`` happened
    at or before that fill, so it cannot be the exit for a position that did not
    exist yet.  Scanning from the decision row instead would pick it up and
    report an exit that never happened.
    """
    import pandas as pd

    df = _bars_for_delay()
    df.loc[:, "high"] = 100.0
    df.loc[df.index[1], "high"] = 120.0   # the fill bar for a row-0 decision
    df.loc[df.index[5], "high"] = 120.0   # the first touch that may legitimately count
    panel = _panel({"X": df})

    labels = make_labels(panel, horizon=5, tp=0.10, sl=0.50, entry_delay=1)

    # Fill is bar 1; bar 1's own spike is not an exit.  Bar 5 is, at offset 4.
    assert labels["exit_offset"].iloc[0] == 4.0
