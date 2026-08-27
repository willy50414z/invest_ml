"""B2 / M3(b) — sector-feature redo (variant ``sector_redo_v0``), SELECT-only dry.

Milestone M3 of research branch B2 (plan §2(b)): rebuild the near-redundant
sector block into three honest cross-sectional dimensions and test whether they
buy *orthogonal* alpha on top of the pure price+chip LightGBM finalist —

  * ``peer_pct_ret_20``   — 20d return percentile within date × sector
  * ``peer_pct_chip_20``  — 20d-smoothed foreign net-flow peer percentile
  * ``sector_rot_accel``  — 5-bar change of the cross-sector momentum rank

Everything else is held identical to the M1 recipe so the comparison is
apples-to-apples: same 300-name universe, same triple-barrier labels, same
train/select split + embargo, same 95th-percentile operating threshold, same
LightGBM moderate-regularisation hyper-parameters (裁決報告 §6), same pooled
matched-N *dry* adjudication on the SELECT segment.

Two go/no-go axes (plan §4 M3):
  1. sector_redo_v0 SELECT net@0.5% must *substantially* beat the pure price+chip
     LGBM baseline (+0.68%).
  2. its entry-mask Jaccard vs that baseline must be low enough that the sector
     block is a genuinely new (orthogonal) dimension, not a re-skin.

Cross-sectional caveat: the sector features cannot be reconstructed from a single
symbol's frame, so the honest adjudication path is ``panel_entry_mask`` →
freeze the per-symbol masks → ``adjudicate_masks_pooled`` (NOT ``run_pooled``,
whose per-frame ``signals(df)`` would silently NaN every sector feature).

Nothing here touches the hold-out (panel ends 2021-12-31), books into the FDR
ledger, or writes any registry: ``mode="dry"``, select-only.

Run (from the worktree root, using an env that has invest_lab + lightgbm)::

    PYTHONPATH=<worktree> python -m invest_ml.train.b2_sector_redo_v0
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from invest_ml.adjudicate.run import adjudicate_masks_pooled, run_pooled
from invest_ml.feature.build import build_features
from invest_ml.feature.enriched import (
    price_chip_feature_spec,
    sector_redo_feature_spec,
)
from invest_ml.feature.labels import make_labels
from invest_ml.train.frames import load_universe_frames
from invest_ml.train.supervised import SupervisedSignalModel, proba_scorer
from invest_ml.train.universe_input import env_symbol_list, resolve_universe

# ── Fixed invariants (identical to the M1 / LGBM finalist recipe) ────────────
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

# LGBM finalist hyper-parameters (裁決報告 §6) — used for BOTH the price+chip
# baseline and the sector_redo variant so the only thing that changes is the
# feature set.
LGBM_PARAMS = dict(
    n_estimators=200,
    learning_rate=0.03,
    num_leaves=15,
    max_depth=4,
    min_child_samples=500,
    reg_lambda=5.0,
    subsample=0.7,
    colsample_bytree=0.7,
    subsample_freq=1,
    class_weight="balanced",
    random_state=7,
    n_jobs=-1,
    verbose=-1,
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


def fit_lgbm(x_train: pd.DataFrame, y_train: pd.Series):
    from lightgbm import LGBMClassifier

    pos = int(y_train.sum())
    neg = int(len(y_train) - pos)
    est = LGBMClassifier(**LGBM_PARAMS)
    est.fit(x_train.to_numpy(), y_train.to_numpy())
    return est, dict(pos=pos, neg=neg)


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
        n_sector=len(sa),
        n_baseline=len(sb),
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
    spec_pc = price_chip_feature_spec()
    spec_sec = sector_redo_feature_spec()
    selection = resolve_universe(context="b2_sector_redo_v0")
    universe = selection.members
    print(selection.banner(), flush=True)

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
        context="b2_sector_redo_v0 panel",
    )
    print(f"[load] {loaded.summary()}  range={PANEL_START}..{PANEL_END_EXCLUSIVE}", flush=True)
    panel = loaded.to_panel()
    print(
        f"[load] panel rows={len(panel)} "
        f"symbols={panel.index.get_level_values('symbol').nunique()}",
        flush=True,
    )

    print("[features] build_features (price+chip) ...", flush=True)
    x_pc = build_features(panel, spec_pc)
    cols_pc = list(x_pc.columns)
    print(f"[features] price+chip {len(cols_pc)} cols: {cols_pc}", flush=True)

    print("[features] build_features (sector redo) ...", flush=True)
    x_sec = build_features(panel, spec_sec)
    cols_sec = list(x_sec.columns)
    new_cols = [c for c in cols_sec if c not in cols_pc]
    print(f"[features] sector redo {len(cols_sec)} cols; new={new_cols}", flush=True)

    # NaN diagnostics for the new sector columns over the SELECT window (proves
    # small peer groups legitimately route as NaN and are NOT fillna'd).
    in_sel_x = _in_range(x_sec.index, SELECT_RANGE)
    for c in new_cols:
        col = x_sec.loc[in_sel_x, c]
        print(
            f"[nan] {c}: select non-NaN={int(col.notna().sum())}/{len(col)} "
            f"({col.notna().mean():.1%})",
            flush=True,
        )

    labels = make_labels(panel, horizon=LABEL_HORIZON, tp=LABEL_TP, sl=LABEL_SL)
    y = (labels["label"] > 0).astype(int)
    labeled = labels["label"].notna()

    # Warm-up gate = price+chip complete (the 18 required cols). The new sector
    # cols may be NaN and are routed natively by the tree — never fillna(0).
    complete_pc = x_pc[cols_pc].notna().all(axis=1)

    train_sel = _in_range(x_pc.index, TRAIN_RANGE) & complete_pc & labeled
    print(f"[train] rows={int(train_sel.sum())}", flush=True)

    # Baseline trains on the 18 price+chip cols; sector variant trains on the
    # same rows but the full 21-col matrix (sector cols carry NaN → tree routes).
    x_train_pc = x_pc.loc[train_sel, cols_pc]
    x_train_sec = x_sec.loc[train_sel, cols_sec]
    y_train = y[train_sel]

    lgbm_pc, bal_pc = fit_lgbm(x_train_pc, y_train)
    lgbm_sec, bal_sec = fit_lgbm(x_train_sec, y_train)
    print(f"[fit] balance={bal_pc}", flush=True)

    # SELECT-window rows for threshold calibration: warm-up gate = price+chip.
    select_gate = _in_range(x_pc.index, SELECT_RANGE) & complete_pc
    x_sel_pc = x_pc.loc[select_gate, cols_pc]
    x_sel_sec = x_sec.loc[select_gate, cols_sec]
    print(f"[select] gated rows={int(select_gate.sum())}", flush=True)

    scorer_pc = proba_scorer(lgbm_pc, positive_label=1)
    scorer_sec = proba_scorer(lgbm_sec, positive_label=1)
    thr_pc = select_threshold(scorer_pc, x_sel_pc)
    thr_sec = select_threshold(scorer_sec, x_sel_sec)
    print(f"[threshold] p{THRESHOLD_PCT:g} pc={thr_pc:.4f} sec={thr_sec:.4f}", flush=True)

    model_pc = SupervisedSignalModel(
        scorer_pc, spec_pc, threshold=thr_pc, direction="long",
        required_columns=cols_pc, scaler=None,
    )
    model_sec = SupervisedSignalModel(
        scorer_sec, spec_sec, threshold=thr_sec, direction="long",
        feature_columns=cols_sec, required_columns=cols_pc, scaler=None,
    )

    # Eval frames (warm-up buffer); the engine slices each to SELECT internally.
    eval_panel = panel[_date_level(panel.index) >= _tz(EVAL_WARMUP_START)]
    frames: dict[str, pd.DataFrame] = {}
    for sym, g in eval_panel.groupby(level="symbol", sort=False):
        frames[sym] = g.droplevel("symbol").sort_index()
    print(f"[eval] {len(frames)} frames span {EVAL_WARMUP_START}..{PANEL_END}", flush=True)

    # ── Baseline: price+chip is per-symbol reconstructable → run_pooled. ──────
    print("[adjudicate] LGBM price+chip baseline (dry, select) ...", flush=True)
    res_pc = run_pooled(
        model_pc, frames, horizon=ADJ_HORIZON, adjudicate_range=SELECT_RANGE,
        seed=SEED, direction="long", take_profit=ADJ_TP, stop_loss=ADJ_SL,
        mode="dry", signal_id="lgbm_pc_baseline_select",
        phase="select", holdout_range=HOLDOUT_RANGE,
    )

    # ── Sector variant: cross-sectional → panel_entry_mask, freeze, pool. ─────
    print("[adjudicate] sector_redo_v0 (dry, select) ...", flush=True)
    mask_sec_panel = model_sec.panel_entry_mask(eval_panel)
    frozen_masks: dict[str, pd.Series] = {
        sym: mask_sec_panel.xs(sym, level="symbol") for sym in frames
    }
    res_sec = adjudicate_masks_pooled(
        frames, frozen_masks, horizon=ADJ_HORIZON, adjudicate_range=SELECT_RANGE,
        seed=SEED, direction="long", take_profit=ADJ_TP, stop_loss=ADJ_SL,
        mode="dry", signal_id="sector_redo_v0",
        phase="select", holdout_range=HOLDOUT_RANGE,
    )

    # ── Decorrelation: Jaccard of SELECT entry masks (sector vs baseline). ────
    mask_pc_panel = model_pc.panel_entry_mask(eval_panel)
    in_sel = _in_range(mask_pc_panel.index, SELECT_RANGE)
    jac = jaccard(mask_sec_panel & in_sel, mask_pc_panel & in_sel)

    summary = dict(
        universe=len(universe),
        train_range=TRAIN_RANGE,
        select_range=SELECT_RANGE,
        embargo_days=EMBARGO_DAYS,
        balance=bal_pc,
        n_features=dict(price_chip=len(cols_pc), sector_redo=len(cols_sec)),
        new_sector_cols=new_cols,
        threshold_p95=dict(price_chip=thr_pc, sector_redo=thr_sec),
        lgbm_pc_baseline=summarize("lgbm_pc_baseline", res_pc),
        sector_redo_v0=summarize("sector_redo_v0", res_sec),
        jaccard=jac,
    )
    print("=== RESULT_JSON_BEGIN ===")
    print(json.dumps(summary, indent=2, default=str))
    print("=== RESULT_JSON_END ===")


if __name__ == "__main__":
    main()
