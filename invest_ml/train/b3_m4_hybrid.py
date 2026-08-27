"""B3 / M4 — revenue-accel × price-chip hybrid (two-stage filter), SELECT dry.

The standalone accel signal (B3 M3) survived the hold-out (p=0.0001) but its
net@0.5% is wafer-thin (+0.033%) because holding the daily accel top-K over a
5-bar horizon is high-turnover.  M4 tests whether *intersecting* two orthogonal
signals thickens the net edge per trade:

  stage 1 (universe)  : revenue-acceleration top-K each day (broad, orthogonal
                        fundamental tilt)
  stage 2 (timing)    : the frozen price+chip LGBM finalist ALSO fires

The intersection keeps only names that are both revenue-accelerating AND
well-timed by price/chip → far fewer, higher-conviction entries → lower turnover
→ (hypothesis) thicker net.  Everything is SELECT-only dry; the hold-out is a
single future look, not touched here.

Compared side-by-side on SELECT: accel-alone, lgbm-alone, and the hybrid for a
grid of K, so the go/no-go (does the hybrid beat BOTH standalone components with
materially fewer trades?) is a single apples-to-apples read.

U3 frozen-universe boundary: the universe list and price+chip bytes are pinned
by ``universe/tw_long_tb_v1.json`` and verified at startup.  Revenue loading is
fail-closed for coverage, but revenue feather content bytes are not in that
frozen digest until a future all-source universe re-freeze.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from invest_lab.indicators.revenue import align_revenue
from invest_lab.market_data.tw_stock import DataGapError, load_revenue

from ..adjudicate import adjudicate_masks_pooled, run_pooled
from ..feature.build import build_features
from ..feature.enriched import price_chip_feature_spec
from ..feature.labels import make_labels
from ..feature.revenue import cross_sectional_topk, monthly_yoy_accel
from ..feature.tradability import tradability_mask
from ..train.frames import Coverage, load_universe_frames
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
ACCEL_HORIZON = "5bar"            # accel-alone keeps its M3 horizon
SEED = 7
THRESHOLD_PCT = 95.0
FEE = 0.005
K_GRID = (30, 50, 100, 150, 200)

LGBM_PARAMS = dict(
    n_estimators=200, learning_rate=0.03, num_leaves=15, max_depth=4,
    min_child_samples=500, reg_lambda=5.0, subsample=0.7, colsample_bytree=0.7,
    subsample_freq=1, class_weight="balanced", random_state=7, n_jobs=-1, verbose=-1,
)


def _tz(ts: str) -> pd.Timestamp:
    return pd.Timestamp(ts, tz="UTC")


def _date_level(idx: pd.MultiIndex) -> pd.DatetimeIndex:
    return idx.get_level_values("date")


def _in_range(idx, rng):
    d = idx.get_level_values("date") if isinstance(idx, pd.MultiIndex) else idx
    return (d >= _tz(rng[0])) & (d < _tz(rng[1]) + pd.Timedelta("1D"))


def _accel_wide(panel: pd.DataFrame) -> pd.DataFrame:
    """``date × symbol`` pit-safe YoY-acceleration over the chip-joined panel."""
    expected = list(panel.index.get_level_values("symbol").unique())
    cols: dict[str, pd.Series] = {}
    missing_revenue: dict[str, str] = {}
    for sym, g in panel.groupby(level="symbol", sort=False):
        gd = g.droplevel("symbol").sort_index()
        try:
            rev = load_revenue(sym)
        except DataGapError as exc:
            missing_revenue[sym] = str(exc)
            continue
        rev = rev.copy()
        rev["rev_accel"] = monthly_yoy_accel(rev)
        cols[sym] = align_revenue(
            gd.index, rev, columns=["rev_accel"], rename=False
        )["rev_accel"].shift(1)
    coverage = Coverage(
        expected=expected,
        loaded=set(cols),
        missing=missing_revenue,
        kind="revenue",
    ).require_complete(
        allow_missing=env_symbol_list("ALLOW_MISSING_REVENUE"),
        context="b3_m4 revenue",
    )
    print(f"[revenue] {coverage.summary()}", flush=True)
    return pd.DataFrame(cols).sort_index()


def summarize(tag: str, res: dict, k=None) -> dict:
    obs = float(res["observed_mean"])
    m = res.get("metrics", {}) or {}
    return dict(
        variant=tag, K=k, n=int(res["n"]), observed_mean=obs, net_0p5=obs - FEE,
        pf=m.get("profit_factor", m.get("pf")), win_rate=m.get("win_rate", m.get("win")),
        p_value_dry=float(res["p_value"]), null_mean=float(res["null_mean"]),
    )


def main() -> None:
    spec = price_chip_feature_spec()
    selection = resolve_universe(context="b3_m4_hybrid")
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
        context="b3_m4_hybrid panel",
    )
    print(f"[load] {loaded.summary()}  range={PANEL_START}..{PANEL_END_EXCLUSIVE}", flush=True)
    panel = loaded.to_panel()
    x = build_features(panel, spec)
    cols = list(x.columns)
    labels = make_labels(panel, horizon=LABEL_HORIZON, tp=LABEL_TP, sl=LABEL_SL)
    y = (labels["label"] > 0).astype(int)
    complete = x[cols].notna().all(axis=1)
    labeled = labels["label"].notna()

    train_sel = pd.Series(_in_range(x.index, TRAIN_RANGE), index=x.index) & complete & labeled
    from lightgbm import LGBMClassifier
    lgbm = LGBMClassifier(**LGBM_PARAMS)
    lgbm.fit(x.loc[train_sel, cols].to_numpy(), y[train_sel].to_numpy())
    scorer = proba_scorer(lgbm, positive_label=1)

    select_gate = pd.Series(_in_range(x.index, SELECT_RANGE), index=x.index) & complete
    thr = float(np.percentile(np.asarray(scorer(x.loc[select_gate, cols].to_numpy()), float), THRESHOLD_PCT))
    print(f"[lgbm] train_rows={int(train_sel.sum())} thr_p95={thr:.4f}", flush=True)

    model = SupervisedSignalModel(scorer, spec, threshold=thr, direction="long",
                                  required_columns=cols, scaler=None)

    eval_panel = panel[_date_level(panel.index) >= _tz(EVAL_WARMUP_START)]
    frames = {sym: g.droplevel("symbol").sort_index()
              for sym, g in eval_panel.groupby(level="symbol", sort=False)}

    # Frozen stage-2 mask (price+chip finalist) + stage-1 inputs, all on eval_panel.
    lgbm_mask = model.panel_entry_mask(eval_panel)                 # (date,symbol) bool
    lgbm_wide = lgbm_mask.unstack("symbol").fillna(False)
    accel_wide = _accel_wide(eval_panel).reindex(index=lgbm_wide.index, columns=lgbm_wide.columns)
    tradable_wide = (tradability_mask(eval_panel)["tradable"]
                     .unstack("symbol").reindex_like(lgbm_wide).fillna(False))
    print(f"[stage] lgbm_fires={int(lgbm_wide.values.sum())}  "
          f"accel_cov_max={int(accel_wide.notna().sum(axis=1).max())}", flush=True)

    def _masks(wide):
        return {s: wide[s].reindex(frames[s].index).fillna(False).astype(bool)
                for s in frames if s in wide.columns}

    rows = []
    # standalone price+chip finalist (baseline) — run_pooled, 21D
    res_lgbm = run_pooled(model, frames, horizon=ADJ_HORIZON, adjudicate_range=SELECT_RANGE,
                          seed=SEED, direction="long", take_profit=ADJ_TP, stop_loss=ADJ_SL,
                          mode="dry", signal_id="lgbm_pc_baseline",
                          phase="select", holdout_range=HOLDOUT_RANGE)
    rows.append(summarize("lgbm_pc_baseline", res_lgbm))
    print(f"[baseline] lgbm  n={res_lgbm['n']} net@0.5%={res_lgbm['observed_mean']-FEE:.5f} "
          f"p={res_lgbm['p_value']:.5f}", flush=True)

    for k in K_GRID:
        accel_topk = cross_sectional_topk(accel_wide, tradable_wide, k)
        # accel-alone (5bar, matches M3) for reference
        res_a = adjudicate_masks_pooled(frames, _masks(accel_topk), horizon=ACCEL_HORIZON,
                                        adjudicate_range=SELECT_RANGE, seed=SEED, direction="long",
                                        mode="dry", signal_id=f"accel_K{k}",
                                        phase="select", holdout_range=HOLDOUT_RANGE)
        rows.append(summarize("accel_alone", res_a, k))
        # hybrid = accel top-K AND lgbm fires (21D, like the finalist it filters)
        hybrid = accel_topk & lgbm_wide
        res_h = adjudicate_masks_pooled(frames, _masks(hybrid), horizon=ADJ_HORIZON,
                                        adjudicate_range=SELECT_RANGE, seed=SEED, direction="long",
                                        take_profit=ADJ_TP, stop_loss=ADJ_SL,
                                        mode="dry", signal_id=f"hybrid_K{k}",
                                        phase="select", holdout_range=HOLDOUT_RANGE)
        rows.append(summarize("hybrid", res_h, k))
        print(f"K={k:<4} accel: n={res_a['n']} net={res_a['observed_mean']-FEE:+.5f} p={res_a['p_value']:.4f}  "
              f"| hybrid: n={res_h['n']} net={res_h['observed_mean']-FEE:+.5f} "
              f"PF={(res_h.get('metrics') or {}).get('profit_factor')} p={res_h['p_value']:.4f}", flush=True)

    print("=== RESULT_JSON_BEGIN ===")
    print(json.dumps({"lgbm_thr_p95": thr, "rows": rows}, indent=2, default=str))
    print("=== RESULT_JSON_END ===")


if __name__ == "__main__":
    main()
