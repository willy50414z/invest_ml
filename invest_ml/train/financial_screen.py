"""Single, frozen PIT-financial MVP portfolio screen (trial 28).

The evaluation window is already burned.  This module is therefore an inner
screen only: it cannot book a verdict, publish a p-value, or start T3-v2.  Its
identity is deliberately constants-only; callers cannot tune it through CLI
arguments.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from invest_ml.feature.build import build_features, default_feature_spec
from invest_ml.feature.enrich import (
    FINANCIAL_LEVEL_SOURCES,
    enrich_panel,
    financial_level_feature_spec,
)
from invest_ml.feature.labels import make_labels
from invest_ml.feature.panel import build_panel
from invest_ml.feature.pit_universe import union_members
from invest_ml.train.financial_audit import ENRICH_WINDOW, FINANCIAL_FEATURES
from invest_ml.train.ledger import feature_spec_id
from invest_ml.train.mvp_run import (
    EXECUTION_ENTRY_DELAY,
    EXECUTION_POLICY,
    SPLIT_POLICY,
    Window,
    _fit_predict,
    _frame_digest,
    _git_state,
    _shift_entries_one_bar,
    _split_by_year,
    descriptor_identity,
    eligible_for_full_followup,
    resolution_dates,
    segment_mask,
)
from invest_ml.train.portfolio import PortfolioResult, simulate

SCHEMA = "invest_ml.financial_screen/v1"
TRIAL_ID = "financial-levels-trial28"
TIER = "mid_small"
DIRECTION = "long"
TRAIN = Window("2015-01-01", "2020-12-31")
SELECT = Window("2021-01-01", "2021-12-31")
SCREEN = Window("2022-02-01", "2023-12-31")
LABEL = {"horizon": 20, "tp": 0.10, "sl": 0.05}
TARGET = "1{label > 0}"
THRESHOLD_Q = 0.99
SLOTS = 10
FEE = 0.005
STRESS_FEE = 0.010
SEEDS = (1, 2, 3, 4, 5)
MODEL_PARAMS = {
    "n_estimators": 300,
    "learning_rate": 0.05,
    "num_leaves": 31,
    "min_child_samples": 200,
    "subsample": 0.8,
    "subsample_freq": 1,
    "colsample_bytree": 0.8,
    "n_jobs": -1,
    "verbose": -1,
}
MISSING_POLICY = "price_complete_financial_native_nan/v1"


class FinancialScreenError(RuntimeError):
    """The frozen screen cannot be executed without changing its identity."""


def frozen_identity(
    descriptor: Mapping[str, Any], *, trial_id: str = TRIAL_ID
) -> dict[str, Any]:
    if descriptor.get("tier") != TIER:
        raise FinancialScreenError(f"expected {TIER} descriptor")
    return {
        "schema": SCHEMA,
        "trial_id": trial_id,
        "tier": TIER,
        "direction": DIRECTION,
        "enrich_window": list(ENRICH_WINDOW),
        "train": TRAIN.as_dict(),
        "select": SELECT.as_dict(),
        "screen": SCREEN.as_dict(),
        "label": dict(LABEL),
        "target": TARGET,
        "entry_delay": EXECUTION_ENTRY_DELAY,
        "execution_policy": EXECUTION_POLICY,
        "split_policy": SPLIT_POLICY,
        "threshold_q": THRESHOLD_Q,
        "slots": SLOTS,
        "fee": FEE,
        "model": "lightgbm.LGBMClassifier",
        "model_params": dict(MODEL_PARAMS),
        "seeds": list(SEEDS),
        "missing_policy": MISSING_POLICY,
        "feature_spec_id": feature_spec_id(financial_level_feature_spec()),
        "universe": descriptor_identity(descriptor),
    }


def _digest(value: Any) -> str:
    raw = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def prepare_rows(
    panel: pd.DataFrame,
    *,
    descriptor: Mapping[str, Any],
) -> tuple[pd.DataFrame, np.ndarray, np.ndarray, np.ndarray]:
    """Freeze price/label eligibility before attaching native financial NaNs."""
    price = build_features(panel, default_feature_spec())
    candidate = build_features(panel, financial_level_feature_spec())
    labels = make_labels(
        panel,
        horizon=LABEL["horizon"],
        tp=LABEL["tp"],
        sl=LABEL["sl"],
        entry_delay=EXECUTION_ENTRY_DELAY,
    )

    price_complete = np.isfinite(price.to_numpy(dtype=float)).all(axis=1)
    label_complete = labels[["label", "exit_offset"]].notna().all(axis=1).to_numpy()
    population = price_complete & label_complete
    joined = candidate.loc[population].join(
        labels.loc[population, ["label", "exit_offset"]], how="inner"
    )
    if joined.empty:
        raise FinancialScreenError("no price/label eligible rows")
    if not np.isfinite(joined[list(price.columns)].to_numpy(dtype=float)).all():
        raise FinancialScreenError("price eligibility changed after financial join")

    dates = joined.index.get_level_values("date")
    resolves = resolution_dates(
        panel, LABEL["horizon"] + EXECUTION_ENTRY_DELAY
    ).reindex(joined.index)
    masks = (
        segment_mask(dates, resolves, TRAIN),
        segment_mask(dates, resolves, SELECT),
        segment_mask(dates, resolves, SCREEN),
    )
    if not all(mask.any() for mask in masks):
        raise FinancialScreenError("one of train/select/screen populations is empty")
    return joined, *masks


@dataclass
class FinancialContext:
    descriptor: Mapping[str, Any]
    identity: Mapping[str, Any]
    members: list[str]
    panel: pd.DataFrame
    joined: pd.DataFrame
    feature_columns: list[str]
    train_mask: np.ndarray
    select_mask: np.ndarray
    screen_mask: np.ndarray
    models: list[Any]
    seed_scores: np.ndarray
    ensemble_score: pd.Series
    closes: pd.DataFrame
    data_sha256: str


def prepare_context(
    descriptor: Mapping[str, Any],
    *,
    data_root: str | Path | None = None,
    trial_id: str = TRIAL_ID,
) -> FinancialContext:
    """Build/enrich/label once, then fit exactly five models on shared rows."""
    identity = frozen_identity(descriptor, trial_id=trial_id)
    members = union_members(descriptor)
    if not members:
        raise FinancialScreenError("descriptor has no members")
    panel = build_panel(
        members,
        start=ENRICH_WINDOW[0],
        end=ENRICH_WINDOW[1],
        require_chip=False,
        data_root=data_root,
    )
    dates = pd.DatetimeIndex(panel.index.get_level_values("date"))
    panel = panel[dates < pd.Timestamp(ENRICH_WINDOW[1], tz="UTC")]
    panel = enrich_panel(
        panel,
        window=ENRICH_WINDOW,
        data_root=data_root,
        **FINANCIAL_LEVEL_SOURCES,
    )
    joined, train_mask, select_mask, screen_mask = prepare_rows(
        panel, descriptor=descriptor
    )
    columns = list(default_feature_names()) + list(FINANCIAL_FEATURES)
    x = joined[columns]
    y = (joined["label"] > 0).astype(int)
    models: list[Any] = []
    scores: list[np.ndarray] = []
    for seed in SEEDS:
        model = _fit_predict(x, y, train_mask, seed)
        models.append(model)
        scores.append(model.predict_proba(x)[:, 1])
    seed_scores = np.vstack(scores)
    ensemble = pd.Series(seed_scores.mean(axis=0), index=joined.index, name="score")
    closes = panel["close"].unstack("symbol")
    closes = closes.loc[SCREEN.mask(closes.index)]
    return FinancialContext(
        descriptor=descriptor,
        identity=identity,
        members=members,
        panel=panel,
        joined=joined,
        feature_columns=columns,
        train_mask=train_mask,
        select_mask=select_mask,
        screen_mask=screen_mask,
        models=models,
        seed_scores=seed_scores,
        ensemble_score=ensemble,
        closes=closes,
        data_sha256=_frame_digest(x),
    )


def default_feature_names() -> tuple[str, ...]:
    """Canonical price output order for the all-Series default feature spec."""
    return tuple(feature.name for feature in default_feature_spec().features)


def financial_level_feature_names() -> tuple[str, ...]:
    """Canonical output order without requiring a data-dependent build."""
    return default_feature_names() + FINANCIAL_FEATURES


def _entries(
    ctx: FinancialContext,
) -> tuple[pd.DataFrame, float, dict[str, int], pd.DataFrame]:
    threshold = float(ctx.ensemble_score[ctx.select_mask].quantile(THRESHOLD_Q))
    eval_rows = ctx.joined[ctx.screen_mask]
    eval_scores = ctx.ensemble_score[ctx.screen_mask]
    offered = pd.DataFrame(
        {
            "score": eval_scores.to_numpy(),
            "exit_offset": eval_rows["exit_offset"].to_numpy(),
        },
        index=eval_rows.index,
    )
    fired = offered["score"].to_numpy() >= threshold
    signals = offered[fired]
    signals = _shift_entries_one_bar(signals, ctx.panel)
    shifted = len(signals)
    offered = _shift_entries_one_bar(offered, ctx.panel)
    followup = eligible_for_full_followup(offered, ctx.closes, LABEL["horizon"])
    offered = offered[followup]
    signals = signals[
        eligible_for_full_followup(signals, ctx.closes, LABEL["horizon"])
    ]
    followed = len(signals)
    membership = {
        int(year): set(map(str, symbols))
        for year, symbols in ctx.descriptor["membership"].items()
    }
    dates = signals.index.get_level_values("date")
    symbols = signals.index.get_level_values("symbol").astype(str)
    signal_in_tier = np.array(
        [symbol in membership.get(date.year, set()) for date, symbol in zip(dates, symbols)]
    )
    signals = signals[signal_in_tier]
    offered_dates = offered.index.get_level_values("date")
    offered_symbols = offered.index.get_level_values("symbol").astype(str)
    offered_in_tier = np.array(
        [
            symbol in membership.get(date.year, set())
            for date, symbol in zip(offered_dates, offered_symbols)
        ]
    )
    offered = offered[offered_in_tier]
    return signals, threshold, {
        "scored_over_threshold": int(fired.sum()),
        "shifted_to_a_tradeable_bar": shifted,
        "with_full_followup": followed,
        "in_tier_on_the_open_bar": int(len(signals)),
    }, offered


def _rank_diagnostics(
    ctx: FinancialContext, entries: pd.DataFrame, offered: pd.DataFrame
) -> dict[str, Any]:
    if entries.empty or offered.empty:
        return {"daily_spearman": None, "effective_days": 0, "U_offered": None}
    from invest_ml.train.trial26_rank_alignment import daily_percentile, realised_return

    returns = realised_return(offered, ctx.closes)
    valid = returns.notna()
    offered = offered[valid].copy()
    returns = returns[valid]
    if offered.empty:
        return {"daily_spearman": None, "effective_days": 0, "U_offered": None}
    offered["outcome"] = returns
    threshold = float(ctx.ensemble_score[ctx.select_mask].quantile(THRESHOLD_Q))
    signaled = offered[offered["score"] >= threshold]
    percentiles = daily_percentile(returns).reindex(signaled.index)
    daily: list[float] = []
    for _, chunk in signaled.groupby(level="date"):
        if len(chunk) > 1 and chunk["score"].nunique() > 1 and chunk["outcome"].nunique() > 1:
            value = chunk["score"].corr(chunk["outcome"], method="spearman")
            if value is not None and math.isfinite(value):
                daily.append(float(value))
    u_offered = percentiles.mean() if len(percentiles) else np.nan
    return {
        "daily_spearman": float(np.mean(daily)) if daily else None,
        "effective_days": len(daily),
        "U_offered": float(u_offered) if math.isfinite(float(u_offered)) else None,
    }


def evaluate_context(ctx: FinancialContext) -> tuple[dict[str, Any], PortfolioResult]:
    """Run one q99/s10 book; diagnostics cannot alter its four-gate decision."""
    entries, threshold, funnel, offered = _entries(ctx)
    result = simulate(entries, ctx.closes, slots=SLOTS, fee=FEE)
    stressed = simulate(entries, ctx.closes, slots=SLOTS, fee=STRESS_FEE)
    decision = result.basic_strategy_evaluation()
    funnel["filled"] = len(result.trades)
    diagnostics = {
        "cannot_change_decision": True,
        "cagr": result.cagr,
        "stress_fee": STRESS_FEE,
        "stress_cagr": stressed.cagr,
        "trade_count": len(result.trades),
        "fill_ratio": len(result.trades) / len(entries) if len(entries) else None,
        "by_year": _split_by_year(
            entries, ctx.closes, slots=SLOTS, fee=FEE, horizon=LABEL["horizon"]
        ),
        **_rank_diagnostics(ctx, entries, offered),
    }
    payload = {
        "schema": SCHEMA,
        "not_a_formal_verdict": True,
        "promotion_eligible": False,
        "identity": dict(ctx.identity),
        "identity_sha256": _digest(ctx.identity),
        "code": _git_state(),
        "data": {
            "sha256": ctx.data_sha256,
            "rows": len(ctx.joined),
            "columns": len(ctx.feature_columns),
            "symbols": len(ctx.members),
        },
        "threshold_value": threshold,
        "funnel": funnel,
        "result": result.summary(),
        "decision": decision,
        "diagnostics": diagnostics,
    }
    return payload, result


def replay_ensemble(models: Sequence[Any], features: pd.DataFrame) -> np.ndarray:
    """Replay the persisted five-model arithmetic ensemble."""
    if len(models) != len(SEEDS):
        raise FinancialScreenError(f"expected {len(SEEDS)} models")
    return np.vstack([model.predict_proba(features)[:, 1] for model in models]).mean(axis=0)


__all__ = [
    "DIRECTION",
    "ENRICH_WINDOW",
    "FEE",
    "FinancialContext",
    "FinancialScreenError",
    "LABEL",
    "MISSING_POLICY",
    "MODEL_PARAMS",
    "SCHEMA",
    "SCREEN",
    "SEEDS",
    "SELECT",
    "SLOTS",
    "TARGET",
    "THRESHOLD_Q",
    "TIER",
    "TRAIN",
    "TRIAL_ID",
    "evaluate_context",
    "default_feature_names",
    "financial_level_feature_names",
    "frozen_identity",
    "prepare_context",
    "prepare_rows",
    "replay_ensemble",
]
