"""Frozen single-candidate financial screen contract."""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pandas as pd

from invest_ml.feature.enrich import financial_level_feature_spec
from invest_ml.train import financial_screen as screen


def test_identity_is_fully_frozen_and_has_no_tuning_cli() -> None:
    descriptor = {
        "schema": "invest_ml.pit_liquidity_tier/v1",
        "tier": "mid_small",
        "rank_lo": 151,
        "rank_hi": 450,
        "min_bars": 60,
        "sources": ["price", "chip"],
        "ranking_rule": "annual_turnover_desc",
        "members_sha256": "abc",
        "membership": {"2022": ["A"]},
    }
    identity = screen.frozen_identity(descriptor)

    assert screen.ENRICH_WINDOW == ("2013-08-19", "2024-01-01")
    assert identity["tier"] == "mid_small"
    assert identity["direction"] == "long"
    assert identity["train"] == {"start": "2015-01-01", "end": "2020-12-31"}
    assert identity["select"] == {"start": "2021-01-01", "end": "2021-12-31"}
    assert identity["screen"] == {"start": "2022-02-01", "end": "2023-12-31"}
    assert identity["label"] == {"horizon": 20, "tp": 0.10, "sl": 0.05}
    assert identity["target"] == "1{label > 0}"
    assert identity["entry_delay"] == 1
    assert identity["threshold_q"] == 0.99
    assert identity["slots"] == 10
    assert identity["fee"] == 0.005
    assert identity["seeds"] == [1, 2, 3, 4, 5]
    assert identity["missing_policy"] == "price_complete_financial_native_nan/v1"

    reproduction = screen.frozen_identity(
        descriptor, trial_id="financial-levels-trial29-reproduction"
    )
    assert reproduction == {
        **identity,
        "trial_id": "financial-levels-trial29-reproduction",
    }

    tree = ast.parse(Path(screen.__file__).read_text(encoding="utf-8"))
    assert not any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "add_argument"
        for node in ast.walk(tree)
    )


def test_feature_order_is_price_then_exact_five_financial_levels() -> None:
    spec = financial_level_feature_spec()
    names = tuple(feature.name for feature in spec.features)

    assert spec.shift == 1
    assert names == screen.financial_level_feature_names()
    assert names[-5:] == (
        "fund_roe",
        "fund_net_margin",
        "fund_revenue_growth",
        "fund_debt_to_equity",
        "div_cash_yield",
    )


def test_prepare_rows_keeps_native_financial_nan(monkeypatch) -> None:
    dates = pd.DatetimeIndex(["2020-01-02", "2021-01-04", "2022-02-02"], tz="UTC")
    index = pd.MultiIndex.from_arrays([dates, ["A"] * 3], names=["date", "symbol"])
    panel = pd.DataFrame(
        {"open": [10.0] * 3, "high": [11.0] * 3, "low": [9.0] * 3, "close": [10.0] * 3},
        index=index,
    )
    price_names = screen.default_feature_names()
    price = pd.DataFrame(1.0, index=index, columns=price_names)
    candidate = price.copy()
    for name in screen.FINANCIAL_FEATURES:
        candidate[name] = [np.nan, 2.0, np.nan]
    labels = pd.DataFrame({"label": [1.0, -1.0, 1.0], "exit_offset": [2, 2, 2]}, index=index)

    monkeypatch.setattr(
        screen,
        "build_features",
        lambda _panel, spec: price if len(spec.features) == len(price_names) else candidate,
    )
    monkeypatch.setattr(screen, "make_labels", lambda *_args, **_kwargs: labels)
    monkeypatch.setattr(screen, "resolution_dates", lambda *_args, **_kwargs: pd.Series(dates, index=index))
    monkeypatch.setattr(
        screen,
        "segment_mask",
        lambda _dates, _resolves, window: np.array(
            [window is screen.TRAIN, window is screen.SELECT, window is screen.SCREEN]
        ),
    )

    joined, train, select, evaluate = screen.prepare_rows(panel, descriptor={})

    assert len(joined) == 3
    assert joined[list(screen.FINANCIAL_FEATURES)].isna().sum().sum() == 10
    assert train.tolist() == [True, False, False]
    assert select.tolist() == [False, True, False]
    assert evaluate.tolist() == [False, False, True]


class _FakeModel:
    def __init__(self, values: list[float]):
        self.values = np.asarray(values)

    def predict_proba(self, features: pd.DataFrame) -> np.ndarray:
        assert len(features) == len(self.values)
        return np.column_stack([1.0 - self.values, self.values])


def test_five_models_form_one_arithmetic_score() -> None:
    features = pd.DataFrame({"x": [1.0, 2.0]})
    models = [_FakeModel([n / 10, (n + 1) / 10]) for n in range(1, 6)]

    score = screen.replay_ensemble(models, features)

    assert score.tolist() == [0.3, 0.4]


def test_source_has_no_seed_specific_portfolio_selection() -> None:
    source = Path(screen.__file__).read_text(encoding="utf-8")
    assert "best_seed" not in source
    assert "median_seed" not in source
    assert source.count("simulate(entries, ctx.closes") == 2  # main + diagnostic stress
