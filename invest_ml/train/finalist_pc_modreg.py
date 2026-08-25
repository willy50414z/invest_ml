"""Persistent training recipe for the ``lgbm_pc_modreg_v3`` finalist (§13 follow-up).

This is the from-zero recipe that trains the price+chip moderate-regularisation
LightGBM finalist and freezes it into a hashable artifact — the missing training
half of the reproduction chain (the adjudication half is
:mod:`invest_ml.train.reverify_pc_modreg`).  Everything is deterministic
(``random_state=7``, no threading nondeterminism in the fit), so identical data
+ this recipe reproduce an identical ``artifact.json`` hash.

IMPORTANT — this rebuilds on the *corrected* universe, not the historical one.
The original booked artifact (sha ``12da0c6a…``, 2026-07-31) was trained against
a survivor-only chip universe (chip feather = 2303 names); that training data no
longer exists (the chip backfill overwrote it to 3304).  Running this recipe
today trains on the frozen, survivorship-corrected universe
(``universe/tw_long_tb_v1.json``) and therefore yields a *different* hash.  That
is expected and honest: U2 already showed the edge survives the correction
(p 0.0001→0.0002, lift +0.33%≥+0.32%).  The immutable historical artifact stays
pinned by its own hash in the ledger + 裁決報告; this recipe is the reproducible
going-forward finalist.  Its output is not, and must not be described as, a
bit-identical replay of v3.

Run (writes artifact into a local, git-ignored dir):
    .venv/bin/python -m invest_ml.train.finalist_pc_modreg           # -> runs/finalist_pc_modreg/
    OUT_DIR=/tmp/x .venv/bin/python -m invest_ml.train.finalist_pc_modreg
Then adjudicate it:
    ARTIFACT_DIR=runs/finalist_pc_modreg .venv/bin/python -m invest_ml.train.reverify_pc_modreg
"""

from __future__ import annotations

import os
import warnings
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

from invest_ml.feature.build import build_features
from invest_ml.feature.enriched import enriched_feature_spec, price_chip_feature_spec
from invest_ml.feature.labels import make_labels
from invest_ml.feature.panel import build_panel
from invest_ml.feature.universe import load_universe, load_universe_artifact
from invest_ml.train.artifact import FrozenArtifact, freeze_artifact

# ── recipe (identical to the booked run's training half) ──────────────────
HORIZON_BARS, TP, SL, SEED = 10, 0.06, 0.03, 7
PANEL_RANGE = ("2014-06-01", "2023-12-31")  # incl feature warm-up buffer
TRAIN = ("2015-01-01", "2020-12-31")
SELECT = ("2021-02-01", "2021-12-31")
HOLDOUT = ("2022-02-01", "2023-12-31")

PRICE = ["ret_1", "ret_5", "ret_20", "bias_20", "bias_60", "rsi_14",
         "atr_pct_14", "macd_hist_norm", "bull_struct", "bear_struct", "broke_prev_high"]
CHIP = ["foreign_net_ratio", "total_net_ratio", "foreign_hold_chg_5",
        "margin_balance_chg_5", "margin_usage", "short_to_margin", "inst_trend_days"]
FEATS = PRICE + CHIP
CFG = dict(n_estimators=200, learning_rate=0.03, num_leaves=15, max_depth=4,
           subsample=0.7, colsample_bytree=0.7, reg_lambda=5.0, min_child_samples=500)

UNIVERSE_FILE = os.environ.get("UNIVERSE_FILE", "universe/tw_long_tb_v1.json")
OUT_DIR = os.environ.get("OUT_DIR", "runs/finalist_pc_modreg")


def _in(dates: pd.Index, rng: tuple[str, str]) -> np.ndarray:
    lo = pd.Timestamp(rng[0], tz="UTC")
    hi = pd.Timestamp(rng[1], tz="UTC") + pd.Timedelta("1D")
    return (dates >= lo) & (dates < hi)


def build_finalist(
    out_dir: str | Path = OUT_DIR,
    *,
    universe_file: str = UNIVERSE_FILE,
) -> tuple[FrozenArtifact, float]:
    """Train the finalist on the frozen universe and freeze it. Returns (artifact, threshold)."""
    from lightgbm import LGBMClassifier

    uni_meta = load_universe_artifact(universe_file)
    universe = load_universe(universe_file)
    panel = build_panel(
        universe, start=PANEL_RANGE[0], end=PANEL_RANGE[1], require_chip=True
    )

    # Build the 18 price+chip columns; enriched spec computes them (+sector, dropped by [FEATS]).
    X = build_features(panel, enriched_feature_spec())[FEATS]
    labels = make_labels(panel, horizon=HORIZON_BARS, tp=TP, sl=SL)
    lab = labels["label"]
    # NaN label (tail horizon can't see the future) must stay NaN, never coerced to 0.
    y = pd.Series(np.where(lab.isna(), np.nan, (lab > 0).astype(float)), index=lab.index)
    data = X.join(y.rename("y")).join(labels["label_return"].rename("ret"))
    data = data[X.notna().all(axis=1) & data["y"].notna() & data["ret"].notna()]
    dates = data.index.get_level_values("date")
    tr, se = _in(dates, TRAIN), _in(dates, SELECT)

    clf = LGBMClassifier(
        class_weight="balanced", random_state=SEED, n_jobs=1, verbose=-1, **CFG
    )
    clf.fit(data.loc[tr, FEATS], data.loc[tr, "y"].astype(int))
    pcol = list(clf.classes_).index(1)
    thr = float(np.quantile(clf.predict_proba(data.loc[se, FEATS])[:, pcol], 0.95))

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    model_path = out / "lgbm.joblib"
    joblib.dump(clf, model_path)
    art = freeze_artifact(
        out,
        policy_path=model_path,
        spec=price_chip_feature_spec(),
        train_range=TRAIN,
        select_range=SELECT,
        holdout_range=HOLDOUT,
        scaler=None,
        direction="long",
        signal_id="lgbm_pc_modreg_v3",
        extra={
            "threshold": thr,
            "features": FEATS,
            "cfg": CFG,
            "operating_point": "select_q95_top5pct",
            "target": "tb_tp0.06_sl0.03_h10",
            "verdict": "pooled_over_universe",
            "universe": uni_meta["name"],
            "universe_combined_sha256": uni_meta["combined_sha256"],
            "note": "rebuilt on frozen corrected universe; hash differs from historical 12da0c6a",
        },
    )
    print(
        f"universe={uni_meta['name']} ({len(universe)} names)  train_rows={int(tr.sum())}  "
        f"select_rows={int(se.sum())}"
    )
    print(f"threshold(q95 select) = {thr:.6f}")
    print(f"frozen artifact.json sha256 = {art.artifact_sha256()}")
    print(f"  (historical booked artifact was 12da0c6a…; differs by design — corrected universe)")
    print(f"  wrote {out}/  (adjudicate: ARTIFACT_DIR={out} python -m invest_ml.train.reverify_pc_modreg)")
    return art, thr


if __name__ == "__main__":
    build_finalist()
