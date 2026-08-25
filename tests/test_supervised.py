"""invest_ml.train T7 SupervisedSignalModel."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from invest_ml.feature.build import Feature, FeatureSpec, default_feature_spec
from invest_ml.feature.tradability import tradability_mask
from invest_ml.train.supervised import (
    PrecomputedSignalModel,
    SupervisedSignalModel,
    proba_scorer,
)


def _ohlcv(n=200, seed=0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2020-01-01", periods=n, freq="D", tz="UTC")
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


def _close_feature(df: pd.DataFrame) -> pd.Series:
    return df["close"]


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
