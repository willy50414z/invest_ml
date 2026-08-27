"""B2 / M4(a) — short-side mirror (variant ``short_pc_v0``), SELECT-only dry.

Research branch B2, sub-plan (a): mirror the long price+chip finalist to the
short side.  The bet (plan §1.a) is that downside is driven by different
mechanics than the linear negative of upside (margin-short squeezes reversing,
institutional de-risking, structure breaks), so a short signal's return series
is genuinely low-correlated with the long finalist — a new orthogonal alpha
source, not the long model's mirror.

Everything but direction is held identical to the long finalist recipe so the
comparison is apples-to-apples: same 300-name universe, same price+chip 18-feature
spec, same train/select split + embargo, same 95th-percentile operating point
(re-tuned on SELECT for the short score distribution, which is NOT the long
0.7181 — plan §3.a), same pooled matched-N dry adjudication on SELECT.

What flips for the short side:
- labels: ``make_labels(..., side="short")`` — favourable move is a fall to the
  lower take-profit barrier; the adverse (stop) barrier is the upper one; the
  conservative same-bar resolution resolves UP (never over-stating short edge).
- adjudication: ``direction="short"`` so invest_lab scores short returns.

FDR: short predicts a DIFFERENT target (downside), so its honest home is a NEW
family ``ext::tw_short_tb::2022-2023`` — never pooled into the long BH.  That is
a booking-time concern; this driver is ``mode="dry"``, select-only, no booking.

Short-tradability caveat: the historical select dry run was produced before the
short-specific sidecar was connected.  Current ``SupervisedSignalModel`` uses
``short_tradability_mask`` for ``direction="short"``; rerunning this driver
unchanged will fail closed on the suspension axis because its per-symbol
``signals(df)`` path does not attach ``short_suspended``.  Meaningful new short
numbers should first attach the suspension sidecar on the full panel and freeze
the resulting panel mask.  Uptick/平盤下 restriction and borrow cost still cannot
be gated from daily data, so short net@0.5% remains optimistic.

Run::  /home/willy/code/invest_ml/.venv/bin/python -m invest_ml.train.b2_short_side_v0
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from ..adjudicate import run_pooled
from ..feature.build import build_features
from ..feature.enriched import price_chip_feature_spec
from ..feature.labels import make_labels
from ..train.frames import load_universe_frames
from ..train.supervised import SupervisedSignalModel, proba_scorer
from ..train.universe_input import env_symbol_list, resolve_universe

PANEL_START = "2014-06-01"
PANEL_END = "2021-12-31"          # select end; hold-out (2022+) never loaded
PANEL_END_EXCLUSIVE = "2022-01-01"
TRAIN_RANGE = ("2015-01-01", "2020-12-31")
SELECT_RANGE = ("2021-02-01", "2021-12-31")
HOLDOUT_RANGE = ("2022-02-01", "2023-12-31")
EVAL_WARMUP_START = "2020-06-01"
EMBARGO_DAYS = 30

LABEL_HORIZON, LABEL_TP, LABEL_SL = 10, 0.06, 0.03
ADJ_HORIZON, ADJ_TP, ADJ_SL = "21D", 0.06, 0.03
SEED = 7
THRESHOLD_PCT = 95.0
FEE = 0.005
FAMILY = "ext::tw_short_tb::2022-2023"  # booking-time only; not used in dry

LGBM_PARAMS = dict(
    n_estimators=200, learning_rate=0.03, num_leaves=15, max_depth=4,
    min_child_samples=500, reg_lambda=5.0, subsample=0.7, colsample_bytree=0.7,
    subsample_freq=1, class_weight="balanced", random_state=7, n_jobs=-1, verbose=-1,
)


def _tz(ts: str) -> pd.Timestamp:
    return pd.Timestamp(ts, tz="UTC")


def _in_range(idx, rng):
    d = idx.get_level_values("date")
    return pd.Series((d >= _tz(rng[0])) & (d < _tz(rng[1]) + pd.Timedelta("1D")), index=idx)


def summarize(tag: str, res: dict) -> dict:
    obs = float(res["observed_mean"])
    m = res.get("metrics", {}) or {}
    return dict(
        variant=tag, n=int(res["n"]), observed_mean=obs, net_0p5=obs - FEE,
        pf=m.get("profit_factor", m.get("pf")), win_rate=m.get("win_rate", m.get("win")),
        p_value_dry=float(res["p_value"]), null_mean=float(res["null_mean"]),
        n_symbols=res.get("n_symbols"),
    )


def main() -> None:
    spec = price_chip_feature_spec()
    selection = resolve_universe(context="b2_short_side_v0")
    universe = selection.members
    print(selection.banner(), flush=True)
    gap = (_tz(SELECT_RANGE[0]) - (_tz(TRAIN_RANGE[1]) + pd.Timedelta("1D"))).days
    assert gap >= EMBARGO_DAYS, f"embargo gap {gap}d < {EMBARGO_DAYS}d"
    print(f"[embargo] {gap}d", flush=True)

    loaded = load_universe_frames(
        universe,
        (PANEL_START, PANEL_END_EXCLUSIVE),
        require_chip=True,
        min_bars=0,
    ).require_complete(
        allow_missing=env_symbol_list("ALLOW_MISSING"),
        context="b2_short_side_v0 panel",
    )
    print(f"[load] {loaded.summary()}  range={PANEL_START}..{PANEL_END_EXCLUSIVE}", flush=True)
    panel = loaded.to_panel()
    x = build_features(panel, spec)
    cols = list(x.columns)

    # SHORT labels: favourable = a fall to the lower TP; adverse = the upper SL.
    labels = make_labels(panel, horizon=LABEL_HORIZON, tp=LABEL_TP, sl=LABEL_SL, side="short")
    y = (labels["label"] > 0).astype(int)
    complete = x[cols].notna().all(axis=1)
    labeled = labels["label"].notna()

    train_sel = _in_range(x.index, TRAIN_RANGE) & complete & labeled
    pos = int(y[train_sel].sum())
    neg = int(train_sel.sum()) - pos
    print(f"[train] rows={int(train_sel.sum())} short_fav_pos={pos} neg={neg} "
          f"base_rate={pos / max(train_sel.sum(),1):.3f}", flush=True)

    from lightgbm import LGBMClassifier
    lgbm = LGBMClassifier(**LGBM_PARAMS)
    lgbm.fit(x.loc[train_sel, cols].to_numpy(), y[train_sel].to_numpy())
    scorer = proba_scorer(lgbm, positive_label=1)

    # Threshold re-tuned on SELECT for the short score distribution (NOT the long
    # 0.7181): the favourable-short move has its own base rate / dispersion.
    select_gate = _in_range(x.index, SELECT_RANGE) & complete
    thr = float(np.percentile(np.asarray(scorer(x.loc[select_gate, cols].to_numpy()), float), THRESHOLD_PCT))
    print(f"[threshold] short p95={thr:.4f}", flush=True)

    model = SupervisedSignalModel(scorer, spec, threshold=thr, direction="short",
                                  required_columns=cols, scaler=None)

    eval_panel = panel[panel.index.get_level_values("date") >= _tz(EVAL_WARMUP_START)]
    frames = {sym: g.droplevel("symbol").sort_index()
              for sym, g in eval_panel.groupby(level="symbol", sort=False)}

    print("[adjudicate] short_pc_v0 (dry, select, direction=short) ...", flush=True)
    res = run_pooled(
        model, frames, horizon=ADJ_HORIZON, adjudicate_range=SELECT_RANGE,
        seed=SEED, direction="short", take_profit=ADJ_TP, stop_loss=ADJ_SL,
        mode="dry", signal_id="short_pc_v0",
        phase="select", holdout_range=HOLDOUT_RANGE,
    )
    summary = dict(
        universe=len(universe), family_for_booking=FAMILY, threshold_p95=thr,
        short_pc_v0=summarize("short_pc_v0", res),
    )
    print(f"[result] short_pc_v0  n={res['n']}  observed={res['observed_mean']:.5f}  "
          f"net@0.5%={res['observed_mean']-FEE:+.5f}  "
          f"PF={(res.get('metrics') or {}).get('profit_factor')}  p={res['p_value']:.5f}  "
          f"null_mean={res['null_mean']:.5f}", flush=True)
    print("=== RESULT_JSON_BEGIN ===")
    print(json.dumps(summary, indent=2, default=str))
    print("=== RESULT_JSON_END ===")


if __name__ == "__main__":
    main()
