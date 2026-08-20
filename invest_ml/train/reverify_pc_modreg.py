"""U2 — re-verify the booked verdict ``lgbm_pc_modreg_v3`` on the frozen universe.

The finalist was booked (2026-07-31, p=0.00010) against a *survivor-only* chip
universe (chip feather = 2303 names).  The chip backfill later added delisted
names (2303 → 3304), and U1 froze the corrected membership into
``universe/tw_long_tb_v1.json`` — 31 of its 300 names are delisted, absent from
the old survivor pool (~10% membership change).  This driver holds the frozen
model FIXED (byte-identical artifact, sha ``12da0c6a…``) and re-pools the
matched-N verdict over the frozen universe, to check whether the booked edge was
a survivorship artifact or survives the correction.

By construction this is a re-verification, not a re-booking: the model is loaded
from its frozen ``lgbm.joblib`` (no retrain), and the run defaults to
``mode="dry"`` (repo may be dirty; the result is NOT FDR-eligible).  Only if the
number *flips* do we touch the online-FDR ledger (see task.md U2 DoD).

Run:
    ARTIFACT_DIR=<dir with lgbm.joblib+artifact.json> \
    .venv/bin/python -m invest_ml.train.reverify_pc_modreg
"""

from __future__ import annotations

import json
import os
import warnings
from pathlib import Path

import joblib
import pandas as pd

warnings.filterwarnings("ignore")

from invest_ml import adjudicate
from invest_ml.feature.enriched import price_chip_feature_spec
from invest_ml.feature.universe import load_universe, load_universe_artifact
from invest_ml.train.supervised import SupervisedSignalModel, proba_scorer

HORIZON, TP, SL, SEED = "21D", 0.06, 0.03, 7
HOLDOUT = ("2022-02-01", "2023-12-31")
LOAD_WINDOW = ("2021-06-01", "2024-03-01")  # holdout + feature warm-up + horizon tail

UNIVERSE_FILE = os.environ.get("UNIVERSE_FILE", "universe/tw_long_tb_v1.json")
ARTIFACT_DIR = os.environ.get(
    "ARTIFACT_DIR",
    "/tmp/claude-1000/-home-willy-code-invest-ml/"
    "e0a6462d-8c74-45a4-98a9-6f35a34a077b/scratchpad/artifact_v3",
)
MODE = os.environ.get("MODE", "dry")

# Booked baseline (2026-07-31, old survivor-only chip=2303 universe).
BOOKED = dict(n=2209, n_symbols=148, observed=0.007619, null=0.004411, p=0.00010)


def _load_frames(universe: list[str]) -> dict[str, pd.DataFrame]:
    from invest_lab.market_data.tw_stock import load_joined

    lo = pd.Timestamp(LOAD_WINDOW[0], tz="UTC")
    hi = pd.Timestamp(LOAD_WINDOW[1], tz="UTC")
    frames: dict[str, pd.DataFrame] = {}
    for sym in universe:
        try:
            df = load_joined(sym, require_chip=True)
        except Exception:
            continue
        df = df[(df.index >= lo) & (df.index < hi)]
        if len(df) > 50:
            frames[sym] = df
    return frames


def _frozen_model(artifact_dir: str) -> tuple[SupervisedSignalModel, str, float]:
    art = json.loads(Path(artifact_dir, "artifact.json").read_text(encoding="utf-8"))
    threshold = float(art["extra"]["threshold"])
    feats = list(art["extra"]["features"])
    clf = joblib.load(Path(artifact_dir, "lgbm.joblib"))
    model = SupervisedSignalModel(
        proba_scorer(clf, positive_label=1),
        price_chip_feature_spec(),
        feature_columns=feats,
        threshold=threshold,
        required_columns=feats,
        direction="long",
    )
    return model, str(Path(artifact_dir, "artifact.json")), threshold


def main() -> dict:
    uni_meta = load_universe_artifact(UNIVERSE_FILE)
    universe = load_universe(UNIVERSE_FILE)
    model, artifact_path, threshold = _frozen_model(ARTIFACT_DIR)
    print(
        f"universe={uni_meta['name']} ({len(universe)} names, "
        f"combined_sha256={uni_meta['combined_sha256'][:12]}…)  "
        f"frozen threshold={threshold:.4f}  mode={MODE}"
    )

    frames = _load_frames(universe)
    print(f"holdout frames loaded: {len(frames)} / {len(universe)}")

    result = adjudicate.run_pooled(
        model,
        frames,
        horizon=HORIZON,
        adjudicate_range=HOLDOUT,
        seed=SEED,
        direction="long",
        signal_id=f"lgbm_pc_modreg_v3_reverify_{uni_meta['name']}",
        mode=MODE,
        take_profit=TP,
        stop_loss=SL,
        fee_rate=0.0005,
        model_artifact_path=artifact_path,
    )

    m = result.get("metrics", {})
    obs, null = result["observed_mean"], result["null_mean"]
    print("\n" + "=" * 64)
    print(f"U2 RE-VERIFY  lgbm_pc_modreg_v3  on {uni_meta['name']} (mode={MODE})")
    print("=" * 64)
    print(f"  n (pooled events)  {result['n']}   across {result['n_symbols']} names")
    print(f"  observed_mean      {obs:+.4f}   (booked {BOOKED['observed']:+.4f})")
    print(f"  null_mean/std      {null:+.4f} / {result['null_std']:.4f}   (booked null {BOOKED['null']:+.4f})")
    print(f"  gross lift         {obs - null:+.4f}")
    print(f"  p_value            {result['p_value']:.5f}   (booked {BOOKED['p']:.5f})")
    print(f"  pool_size          {result.get('pool_size'):,}")
    print(f"  PF / win           {m.get('profit_factor')} / {m.get('win_rate')}")
    print(f"  net@0.5% (avg_ret) {m.get('avg_return')}")
    print(f"  reproducible       {result['reproducible']}   fdr_eligible {result['fdr_eligible']}")
    return result


if __name__ == "__main__":
    main()
