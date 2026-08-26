"""invest_ml.train T7 SupervisedSignalModel."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_ml.feature.build import (
    Feature,
    FeatureSpec,
    build_features,
    default_feature_spec,
)
from invest_ml.feature.enrich import enrich_panel, full_feature_spec, fund_roe
from invest_ml.feature.enriched import (
    enriched_feature_spec,
    price_chip_feature_spec,
    sector_redo_feature_spec,
)
from invest_ml.feature.tradability import tradability_mask
from invest_ml.train.supervised import (
    PrecomputedSignalModel,
    SingleSymbolPathError,
    SupervisedSignalModel,
    proba_scorer,
)


def _ohlcv(n=200, seed=0, start: str = "2020-01-01") -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=n, freq="D", tz="UTC")
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    high = close * (1 + rng.uniform(0, 0.01, n))
    low = close * (1 - rng.uniform(0, 0.01, n))
    return pd.DataFrame(
        {
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": rng.uniform(1e6, 5e6, n),
        },
        index=idx,
    )


def _chip_ohlcv(n=120, seed=0) -> pd.DataFrame:
    df = _ohlcv(n=n, seed=seed)
    df["foreign_net_chg"] = np.linspace(-1000.0, 1000.0, n)
    df["total_net_chg"] = np.linspace(-1500.0, 1500.0, n)
    df["outstanding_shares_mn"] = 1000.0
    df["foreign_hold_ratio"] = np.linspace(35.0, 36.0, n)
    df["margin_balance"] = np.linspace(100.0, 120.0, n)
    df["margin_usage_ratio"] = np.linspace(0.1, 0.2, n)
    df["short_to_margin_ratio"] = np.linspace(0.01, 0.03, n)
    df["inst_trend_days"] = np.arange(n) % 7
    return df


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
        ["2021-09-30", "2021-12-31", "2022-03-31"],
        ["2021-12-30", "2022-01-02", "2022-01-10"],
        [10.0, 20.0, 99.0],
        symbol=symbol,
    )
    frame.to_feather(root / "financial_statements" / f"{symbol}.feather")
    frame.to_feather(root / "financial_ratios" / f"{symbol}.feather")


def _close_feature(df: pd.DataFrame) -> pd.Series:
    return df["close"]


def _fund_roe_spec() -> FeatureSpec:
    return FeatureSpec(
        features=(Feature("fund_roe", fund_roe, ("roe",)),),
        shift=0,
    )


def _unshifted_close_spec() -> FeatureSpec:
    return FeatureSpec(
        features=(Feature("close_raw", _close_feature, ("close",)),),
        shift=0,
    )


def test_signals_are_causal_boolean_aligned() -> None:
    df = _ohlcv()
    # Constant scorer at 1.0 → every feature-valid bar fires.
    model = SupervisedSignalModel(
        lambda x: np.ones(len(x)), default_feature_spec(), threshold=0.5
    )
    entry, exit_mask = model.signals(df)
    assert exit_mask is None
    assert entry.dtype == bool and entry.index.equals(df.index)
    # Warm-up bars (features NaN → dropped) never fire.
    assert not entry.iloc[:20].any()
    assert entry.sum() > 0


def test_threshold_gates_entries() -> None:
    df = _ohlcv()
    hot = SupervisedSignalModel(
        lambda x: np.full(len(x), 0.7), default_feature_spec(), threshold=0.6
    )
    cold = SupervisedSignalModel(
        lambda x: np.full(len(x), 0.7), default_feature_spec(), threshold=0.8
    )
    assert hot.signals(df)[0].sum() > 0
    assert cold.signals(df)[0].sum() == 0


def test_proba_scorer_picks_positive_class_column() -> None:
    class Est:
        classes_ = [-1, 1]

        def predict_proba(self, x):
            n = len(x)
            # column 0 = P(-1)=0.3, column 1 = P(+1)=0.7
            return np.tile([0.3, 0.7], (n, 1))

    score = proba_scorer(Est(), positive_label=1)
    out = score(np.zeros((4, 3)))
    assert np.allclose(out, 0.7)


def test_bad_threshold_and_direction_raise() -> None:
    spec = default_feature_spec()
    with pytest.raises(ValueError, match="threshold"):
        SupervisedSignalModel(lambda x: x, spec, threshold=1.5)
    with pytest.raises(ValueError, match="direction"):
        SupervisedSignalModel(lambda x: x, spec, direction="sideways")


def test_single_symbol_enrich_spec_without_symbol_raises() -> None:
    model = SupervisedSignalModel(
        lambda x: np.ones(len(x)),
        _fund_roe_spec(),
        feature_columns=["fund_roe"],
        required_columns=["fund_roe"],
    )

    with pytest.raises(
        SingleSymbolPathError,
        match=r"df\.attrs\['symbol'\].*roe.*enrich_panel",
    ):
        model.signals(_ohlcv(n=5))


@pytest.mark.parametrize(
    "spec_factory",
    [enriched_feature_spec, full_feature_spec, sector_redo_feature_spec],
)
def test_panel_only_spec_raises_even_with_symbol(spec_factory) -> None:
    model = SupervisedSignalModel(lambda x: np.ones(len(x)), spec_factory())

    for attrs in ({}, {"symbol": "2330"}):
        df = _ohlcv(n=5)
        df.attrs.update(attrs)
        with pytest.raises(
            SingleSymbolPathError,
            match=r"panel_entry_mask\(\).*PrecomputedSignalModel",
        ):
            model.signals(df)


def test_single_symbol_enrich_x_matches_panel_path_with_window(
    tmp_path: Path,
) -> None:
    _write_financial_sources(tmp_path)
    spec = _fund_roe_spec()
    window = ("2022-01-01", "2022-01-05")
    df = _ohlcv(n=11, start="2022-01-01")
    df.attrs["symbol"] = "TST"

    class CapturingModel(SupervisedSignalModel):
        def panel_entry_mask(self, panel: pd.DataFrame) -> pd.Series:
            self.seen_x = build_features(panel, self.spec)
            return super().panel_entry_mask(panel)

    model = CapturingModel(
        lambda x: np.ones(len(x)),
        spec,
        feature_columns=["fund_roe"],
        required_columns=["fund_roe"],
        enrich_window=window,
        enrich_data_root=tmp_path,
    )
    entry, _ = model.signals(df)

    panel = model._as_panel(df, symbol="TST")
    expected_panel = enrich_panel(
        panel,
        financials=True,
        dividends=False,
        lending=False,
        holding=False,
        broker=False,
        window=window,
        data_root=tmp_path,
    )
    expected_x = build_features(expected_panel, spec)
    pd.testing.assert_frame_equal(model.seen_x, expected_x)

    x_tst = model.seen_x.xs("TST", level="symbol")
    assert pd.isna(x_tst.loc[pd.Timestamp("2022-01-01", tz="UTC"), "fund_roe"])
    assert x_tst.loc[pd.Timestamp("2022-01-10", tz="UTC"), "fund_roe"] == 20.0
    assert entry.sum() > 0


def test_single_symbol_enrich_all_nan_source_with_symbol_raises(
    tmp_path: Path,
) -> None:
    for source in ("financial_statements", "financial_ratios"):
        (tmp_path / source).mkdir(parents=True, exist_ok=True)
    df = _ohlcv(n=5, start="2022-01-01")
    df.attrs["symbol"] = "MISS"
    model = SupervisedSignalModel(
        lambda x: np.ones(len(x)),
        _fund_roe_spec(),
        feature_columns=["fund_roe"],
        required_columns=["fund_roe"],
        enrich_data_root=tmp_path,
    )

    with pytest.raises(
        SingleSymbolPathError,
        match=r"symbol='MISS'.*roe.*data_root=.*not a model.*zero signals",
    ):
        model.signals(df)


def test_single_symbol_no_scoreable_rows_raises_data_error() -> None:
    df = _ohlcv(n=5)
    model = SupervisedSignalModel(
        lambda x: np.ones(len(x)),
        default_feature_spec(),
    )

    with pytest.raises(
        SingleSymbolPathError,
        match=r"no row is scoreable.*not a valid zero-signal",
    ):
        model.signals(df)


def test_single_symbol_scoreable_but_no_model_fires_returns_all_false() -> None:
    df = _ohlcv(n=5)
    model = SupervisedSignalModel(
        lambda x: np.zeros(len(x)),
        _unshifted_close_spec(),
        threshold=0.5,
    )

    entry, exit_mask = model.signals(df)

    assert exit_mask is None
    assert entry.index.equals(df.index)
    assert entry.dtype == bool
    assert not entry.any()


def test_panel_no_scoreable_rows_raises_data_error() -> None:
    df = _ohlcv(n=5)
    df["close"] = np.nan
    model = SupervisedSignalModel(
        lambda x: np.ones(len(x)),
        _unshifted_close_spec(),
        feature_columns=["close_raw"],
        required_columns=["close_raw"],
    )

    with pytest.raises(
        ValueError,
        match=r"panel_entry_mask.*close_raw.*all NaN.*enrich_panel.*warm-up.*spec",
    ):
        model.panel_entry_mask(model._as_panel(df))


def test_panel_scoreable_but_no_model_fires_returns_all_false() -> None:
    df = _ohlcv(n=5)
    model = SupervisedSignalModel(
        lambda x: np.zeros(len(x)),
        _unshifted_close_spec(),
        threshold=0.5,
    )
    panel = model._as_panel(df)

    mask = model.panel_entry_mask(panel)

    assert mask.index.equals(panel.index)
    assert mask.dtype == bool
    assert not mask.any()


def test_price_chip_single_symbol_path_matches_existing_panel_reference() -> None:
    df = _chip_ohlcv(n=90)
    model = SupervisedSignalModel(
        lambda x: np.ones(len(x)),
        price_chip_feature_spec(),
        required_columns=["ret_1"],
    )
    no_symbol, _ = model.signals(df)

    with_symbol_df = df.copy()
    with_symbol_df.attrs["symbol"] = "2330"
    with_symbol, _ = model.signals(with_symbol_df)

    expected = (
        model.panel_entry_mask(model._as_panel(df))
        .droplevel("symbol")
        .reindex(df.index)
        .fillna(False)
        .astype(bool)
    )
    pd.testing.assert_series_equal(no_symbol, expected, check_names=False)
    pd.testing.assert_series_equal(with_symbol, expected, check_names=False)


def test_required_columns_allow_nan_in_other_features() -> None:
    """A NaN-carrying non-required feature must not drop the whole bar."""
    df = _ohlcv()
    panel = SupervisedSignalModel(
        lambda x: np.ones(len(x)), default_feature_spec()
    )._as_panel(df)
    # Score everything on ret_1 alone; the rest may be NaN (tree would route).
    model = SupervisedSignalModel(
        lambda x: np.ones(len(x)),
        default_feature_spec(),
        required_columns=["ret_1"],
    )
    mask = model.panel_entry_mask(panel)
    # ret_1 warms up in 1 bar, so far more bars are scoreable than the ~60-bar
    # warm-up of bias_60 that a full-dropna would have required.
    assert mask.sum() > 150


def test_short_direction_uses_short_tradability_mask() -> None:
    df = _ohlcv(n=5)
    df["short_balance"] = 0.0
    df["short_suspended"] = pd.array(
        [False, True, False, False, False],
        dtype="boolean",
    )
    panel = SupervisedSignalModel(
        lambda x: np.ones(len(x)),
        _unshifted_close_spec(),
    )._as_panel(df)

    long_model = SupervisedSignalModel(
        lambda x: np.ones(len(x)),
        _unshifted_close_spec(),
        direction="long",
    )
    short_model = SupervisedSignalModel(
        lambda x: np.ones(len(x)),
        _unshifted_close_spec(),
        direction="short",
    )

    long_entry = long_model.panel_entry_mask(panel).droplevel("symbol")
    short_entry = short_model.panel_entry_mask(panel).droplevel("symbol")
    assert long_entry.tolist() == [True, True, True, True, True]
    assert short_entry.tolist() == [True, False, True, True, True]


def test_long_direction_matches_tradability_mask_reference() -> None:
    df = _ohlcv(n=5)
    df.loc[df.index[2], "volume"] = 0.0
    df["short_balance"] = 0.0
    df["short_suspended"] = pd.array(
        [True, False, True, False, True],
        dtype="boolean",
    )
    panel = SupervisedSignalModel(
        lambda x: np.ones(len(x)),
        _unshifted_close_spec(),
    )._as_panel(df)
    model = SupervisedSignalModel(
        lambda x: np.ones(len(x)),
        _unshifted_close_spec(),
        direction="long",
    )

    actual = model.panel_entry_mask(panel)
    expected = tradability_mask(panel)["tradable"].astype(bool)
    pd.testing.assert_series_equal(actual, expected, check_names=False)


def test_long_signals_match_panel_reference_for_native_spec() -> None:
    df = _ohlcv(n=5)
    df.loc[df.index[2], "volume"] = 0.0
    model = SupervisedSignalModel(
        lambda x: np.ones(len(x)),
        _unshifted_close_spec(),
        direction="long",
    )

    entry, exit_mask = model.signals(df)
    expected = model.panel_entry_mask(model._as_panel(df)).droplevel("symbol")

    assert exit_mask is None
    pd.testing.assert_series_equal(entry, expected, check_names=False)


def test_precomputed_model_slices_panel_mask() -> None:
    df = _ohlcv(n=50)
    idx = pd.MultiIndex.from_product(
        [df.index, ["AAA", "BBB"]], names=["date", "symbol"]
    )
    mask = pd.Series(False, index=idx)
    mask.loc[(df.index[10], "AAA")] = True
    mask.loc[(df.index[20], "BBB")] = True

    model = PrecomputedSignalModel(mask, symbol="AAA")
    entry, exit_mask = model.signals(df)
    assert exit_mask is None
    assert entry.index.equals(df.index)
    assert entry.sum() == 1 and entry.iloc[10]  # only AAA's fire, aligned

    with pytest.raises(ValueError, match="requires a symbol"):
        PrecomputedSignalModel(mask)
