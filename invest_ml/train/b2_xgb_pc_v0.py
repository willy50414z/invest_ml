"""B2 / M1 — XGBoost drop-in (variant ``xgb_pc_v0``), SELECT-only dry eval.

Reproducible recipe for research branch B2, milestone M1 (plan §6): swap the
LightGBM finalist's estimator for ``XGBClassifier`` while holding *everything
else* fixed — same 300-name universe, same price+chip 18-feature spec, same
triple-barrier labels, same train/select split, same 95th-percentile operating
threshold, same pooled matched-N dry adjudication on the SELECT segment.

Nothing here touches the hold-out, books into the FDR ledger, or writes any
registry: it is a ``mode="dry"`` select-only experiment used to decide (plan §4
go/no-go) whether XGB is worth carrying into M2 (ensemble).

The LightGBM finalist (``lgbm_pc_modreg_v3``) is re-fit here from its published
hyper-parameters (裁決報告 §6) purely as the apples-to-apples baseline and to
produce a LGBM SELECT entry-mask for the Jaccard decorrelation check — the
original finalist driver lived in an ephemeral scratchpad and is gone.

Run (from the worktree root, using an env that has invest_lab + xgboost)::

    PYTHONPATH=<worktree> python -m invest_ml.train.b2_xgb_pc_v0
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from invest_ml.adjudicate import run_pooled
from invest_ml.feature.build import build_features
from invest_ml.feature.enriched import price_chip_feature_spec
from invest_ml.feature.labels import make_labels
from invest_ml.train.frames import load_universe_frames
from invest_ml.train.supervised import (
    SupervisedSignalModel,
    proba_scorer,
)
from invest_ml.train.universe_input import env_symbol_list, resolve_universe

# ── Fixed invariants (identical to the LGBM finalist recipe) ─────────────────
PANEL_START = "2014-06-01"      # warm-up buffer before train start
PANEL_END = "2021-12-31"        # select end; hold-out (2022+) never loaded
PANEL_END_EXCLUSIVE = "2022-01-01"
TRAIN_RANGE = ("2015-01-01", "2020-12-31")
SELECT_RANGE = ("2021-02-01", "2021-12-31")
HOLDOUT_RANGE = ("2022-02-01", "2023-12-31")
EVAL_WARMUP_START = "2020-06-01"  # warm-up for the SELECT eval frames
EMBARGO_DAYS = 30

LABEL_HORIZON = 10
LABEL_TP = 0.06
LABEL_SL = 0.03

ADJ_HORIZON = "21D"
ADJ_TP = 0.06
ADJ_SL = 0.03
SEED = 7
THRESHOLD_PCT = 95.0
FEE = 0.005  # flat 0.5% round-trip (net gate, not in p-value)

# LGBM finalist hyper-parameters (裁決報告 §6).
LGBM_PARAMS = dict(
    n_estimators=200,
    learning_rate=0.03,
    num_leaves=15,
    max_depth=4,
    min_child_samples=500,
    reg_lambda=5.0,
    subsample=0.7,
    colsample_bytree=0.7,
    subsample_freq=1,  # subsample only bites when bagging is scheduled
    class_weight="balanced",
    random_state=7,
    n_jobs=-1,
    verbose=-1,
)

# XGB moderate-regularisation mirror (plan §6).  ``min_child_weight`` is the XGB
# analogue of LGBM's ``min_child_samples=500``: it is a floor on the summed
# Hessian in a leaf, not a raw row count.  For binary logloss the per-row Hessian
# is p(1-p) <= 0.25, so ~500 rows corresponds to a Hessian sum of order 100 —
# same order of magnitude as the LGBM leaf floor.
XGB_PARAMS = dict(
    n_estimators=200,
    learning_rate=0.03,
    max_depth=4,
    min_child_weight=100.0,
    reg_lambda=5.0,
    subsample=0.7,
    colsample_bytree=0.7,
    tree_method="hist",
    random_state=7,
    n_jobs=-1,
)


def _tz(ts: str) -> pd.Timestamp:
    return pd.Timestamp(ts, tz="UTC")


def _date_level(idx: pd.MultiIndex) -> pd.DatetimeIndex:
    return idx.get_level_values("date")


def _in_range(idx: pd.MultiIndex, rng: tuple[str, str]) -> pd.Series:
    d = _date_level(idx)
    lo = _tz(rng[0])
    hi = _tz(rng[1]) + pd.Timedelta("1D")
    return pd.Series((d >= lo) & (d < hi), index=idx)


def fit_estimators(x_train: pd.DataFrame, y_train: pd.Series):
    from lightgbm import LGBMClassifier
    from xgboost import XGBClassifier

    pos = int(y_train.sum())
    neg = int(len(y_train) - pos)
    spw = neg / pos if pos else 1.0

    lgbm = LGBMClassifier(**LGBM_PARAMS)
    lgbm.fit(x_train.to_numpy(), y_train.to_numpy())

    xgb = XGBClassifier(scale_pos_weight=spw, **XGB_PARAMS)
    xgb.fit(x_train.to_numpy(), y_train.to_numpy())
    return lgbm, xgb, dict(pos=pos, neg=neg, scale_pos_weight=spw)


def select_threshold(scorer, x_select: pd.DataFrame) -> float:
    scores = np.asarray(scorer(x_select.to_numpy()), dtype=float)
    return float(np.percentile(scores, THRESHOLD_PCT))


def jaccard(a: pd.Series, b: pd.Series) -> dict:
    """Jaccard over the set of fired (date, symbol) entry events (True cells)."""
    sa = set(a[a].index)
    sb = set(b[b].index)
    inter = len(sa & sb)
    union = len(sa | sb)
    return dict(
        n_xgb=len(sa),
        n_lgbm=len(sb),
        intersection=inter,
        union=union,
        jaccard=(inter / union) if union else float("nan"),
    )


def summarize(tag: str, res: dict) -> dict:
    obs = float(res["observed_mean"])
    m = res.get("metrics", {}) or {}
    pf = m.get("profit_factor", m.get("pf"))
    win = m.get("win_rate", m.get("win"))
    return dict(
        variant=tag,
        n=int(res["n"]),
        observed_mean=obs,
        net_0p5=obs - FEE,
        pf=pf,
        win_rate=win,
        p_value_dry=float(res["p_value"]),
        null_mean=float(res["null_mean"]),
        null_std=float(res["null_std"]),
        n_symbols=res.get("n_symbols"),
        fdr_eligible=res.get("fdr_eligible"),
    )


def main() -> None:
    spec = price_chip_feature_spec()
    selection = resolve_universe(context="b2_xgb_pc_v0")
    universe = selection.members
    print(selection.banner(), flush=True)

    # Embargo sanity (fail-loud): train end -> select start gap >= embargo.
    gap = (_tz(SELECT_RANGE[0]) - (_tz(TRAIN_RANGE[1]) + pd.Timedelta("1D"))).days
    assert gap >= EMBARGO_DAYS, f"embargo gap {gap}d < {EMBARGO_DAYS}d"
    print(f"[embargo] train->select gap = {gap}d (>= {EMBARGO_DAYS}d)", flush=True)

    print("[load] building panel ...", flush=True)
    loaded = load_universe_frames(
        universe,
        (PANEL_START, PANEL_END_EXCLUSIVE),
        require_chip=True,
        min_bars=0,
    ).require_complete(
        allow_missing=env_symbol_list("ALLOW_MISSING"),
        context="b2_xgb_pc_v0 panel",
    )
    print(f"[load] {loaded.summary()}  range={PANEL_START}..{PANEL_END_EXCLUSIVE}", flush=True)
    panel = loaded.to_panel()
    print(
        f"[load] panel rows={len(panel)} "
        f"symbols={panel.index.get_level_values('symbol').nunique()}",
        flush=True,
    )

    print("[features] build_features ...", flush=True)
    x = build_features(panel, spec)
    cols = list(x.columns)
    print(f"[features] {len(cols)} columns: {cols}", flush=True)

    labels = make_labels(panel, horizon=LABEL_HORIZON, tp=LABEL_TP, sl=LABEL_SL)
    y = (labels["label"] > 0).astype(int)

    complete = x[cols].notna().all(axis=1)
    labeled = labels["label"].notna()
    usable = complete & labeled

    train_sel = _in_range(x.index, TRAIN_RANGE) & usable
    x_train = x[train_sel]
    y_train = y[train_sel]
    print(f"[train] rows={len(x_train)} pos={int(y_train.sum())} neg={int(len(y_train)-y_train.sum())}", flush=True)

    lgbm, xgb, balance = fit_estimators(x_train, y_train)
    print(f"[fit] balance={balance}", flush=True)

    # SELECT-window feature-complete rows for threshold calibration.
    select_sel = _in_range(x.index, SELECT_RANGE) & complete
    x_select = x[select_sel]
    print(f"[select] feature-complete rows={len(x_select)}", flush=True)

    scorer_lgbm = proba_scorer(lgbm, positive_label=1)
    scorer_xgb = proba_scorer(xgb, positive_label=1)
    thr_lgbm = select_threshold(scorer_lgbm, x_select)
    thr_xgb = select_threshold(scorer_xgb, x_select)
    print(f"[threshold] p{THRESHOLD_PCT:g} lgbm={thr_lgbm:.4f} xgb={thr_xgb:.4f}", flush=True)

    model_lgbm = SupervisedSignalModel(
        scorer_lgbm, spec, threshold=thr_lgbm, direction="long",
        required_columns=cols, scaler=None,
    )
    model_xgb = SupervisedSignalModel(
        scorer_xgb, spec, threshold=thr_xgb, direction="long",
        required_columns=cols, scaler=None,
    )

    # SELECT eval frames: per-symbol OHLCV(+chip) with warm-up buffer; the engine
    # slices each internally to SELECT_RANGE for entries/outcomes/null.
    eval_panel = panel[_date_level(panel.index) >= _tz(EVAL_WARMUP_START)]
    frames: dict[str, pd.DataFrame] = {}
    for sym, g in eval_panel.groupby(level="symbol", sort=False):
        frames[sym] = g.droplevel("symbol").sort_index()
    print(f"[eval] {len(frames)} frames span {EVAL_WARMUP_START}..{PANEL_END}", flush=True)

    print("[adjudicate] LGBM baseline (dry, select) ...", flush=True)
    res_lgbm = run_pooled(
        model_lgbm, frames, horizon=ADJ_HORIZON, adjudicate_range=SELECT_RANGE,
        seed=SEED, direction="long", take_profit=ADJ_TP, stop_loss=ADJ_SL,
        mode="dry", signal_id="lgbm_pc_baseline_select",
        phase="select", holdout_range=HOLDOUT_RANGE,
    )
    print("[adjudicate] XGB v0 (dry, select) ...", flush=True)
    res_xgb = run_pooled(
        model_xgb, frames, horizon=ADJ_HORIZON, adjudicate_range=SELECT_RANGE,
        seed=SEED, direction="long", take_profit=ADJ_TP, stop_loss=ADJ_SL,
        mode="dry", signal_id="xgb_pc_v0",
        phase="select", holdout_range=HOLDOUT_RANGE,
    )

    # Decorrelation: build both models' SELECT entry masks on the eval panel and
    # compare over the SELECT window only.
    mask_lgbm = model_lgbm.panel_entry_mask(eval_panel)
    mask_xgb = model_xgb.panel_entry_mask(eval_panel)
    in_sel = _in_range(mask_lgbm.index, SELECT_RANGE)
    jac = jaccard(mask_xgb & in_sel, mask_lgbm & in_sel)

    summary = dict(
        universe=len(universe),
        train_range=TRAIN_RANGE,
        select_range=SELECT_RANGE,
        embargo_days=EMBARGO_DAYS,
        balance=balance,
        threshold_p95=dict(lgbm=thr_lgbm, xgb=thr_xgb),
        lgbm_baseline=summarize("lgbm_pc_baseline", res_lgbm),
        xgb_v0=summarize("xgb_pc_v0", res_xgb),
        jaccard=jac,
    )
    print("=== RESULT_JSON_BEGIN ===")
    print(json.dumps(summary, indent=2, default=str))
    print("=== RESULT_JSON_END ===")


if __name__ == "__main__":
    main()
