"""U2 — re-verify the booked verdict ``lgbm_pc_modreg_v3`` on the frozen universe.

The finalist was booked (2026-07-31, p=0.00010) against a *survivor-only* chip
universe (chip feather = 2303 names).  The chip backfill later added delisted
names (2303 → 3304), and U1 froze the corrected membership into
``universe/tw_long_tb_v1.json`` — 31 of its 300 names are delisted, absent from
the old survivor pool (~10% membership change).  This driver holds the frozen
model FIXED (byte-identical artifact, sha ``12da0c6a…``) and re-pools the
matched-N verdict over the frozen universe, to check whether the booked edge was
a survivorship artifact or survives the correction.

2026-08-21 provenance note: the historical v3 ``lgbm.joblib`` +
``artifact.json`` bytes are currently missing.  This driver can only replay v3
if those exact bytes are recovered; pointing it at an artifact rebuilt from
``finalist_pc_modreg.py`` would be a new corrected-universe model/new trial, not
a bit-identical replay of the booked verdict.

By construction this is a re-verification, not a re-booking: the model is loaded
from its frozen ``lgbm.joblib`` (no retrain), and the run defaults to
``mode="dry"`` (repo may be dirty; the result is NOT FDR-eligible).  Only if the
number *flips* do we touch the online-FDR ledger (see task.md U2 DoD).

Run:
    ARTIFACT_DIR=<dir with lgbm.joblib+artifact.json> \
    .venv/bin/python -m invest_ml.train.reverify_pc_modreg

``ARTIFACT_DIR`` is required and has no default: the frozen artifact lives
outside the repo, and defaulting to some path that may or may not still hold the
same bytes is how a "re-verification" quietly re-verifies something else.
Optional env: ``UNIVERSE_FILE`` (default the frozen v1 list), ``MODE``
(``dry``/``verdict``), ``ALLOW_MISSING`` (comma-separated symbols excused from
the universe-coverage check), ``ALLOW_DATA_DRIFT=1`` (skip the frozen-universe
data-hash check — records that the run is not a like-for-like replay).
"""

from __future__ import annotations

import json
import os
import warnings
from pathlib import Path

import joblib

warnings.filterwarnings("ignore")

from invest_ml import adjudicate
from invest_ml.feature.enriched import price_chip_feature_spec
from invest_ml.feature.universe import (
    UniverseDataMismatch,
    load_universe,
    load_universe_artifact,
    verify_universe_data,
)
from invest_ml.train.frames import load_universe_frames
from invest_ml.train.supervised import SupervisedSignalModel, proba_scorer

HORIZON, TP, SL, SEED = "21D", 0.06, 0.03, 7
HOLDOUT = ("2022-02-01", "2023-12-31")
LOAD_WINDOW = ("2021-06-01", "2024-03-01")  # holdout + feature warm-up + horizon tail

UNIVERSE_FILE = os.environ.get("UNIVERSE_FILE", "universe/tw_long_tb_v1.json")
ARTIFACT_DIR = os.environ.get("ARTIFACT_DIR")  # required — no default (C1-2)
MODE = os.environ.get("MODE", "dry")
ALLOW_MISSING = tuple(
    s for s in os.environ.get("ALLOW_MISSING", "").split(",") if s.strip()
)
ALLOW_DATA_DRIFT = os.environ.get("ALLOW_DATA_DRIFT") == "1"
CANONICAL_FEE = 0.005  # flat round-trip research gate (docs/01 成本慣例)

# Booked baseline (2026-07-31, old survivor-only chip=2303 universe).
BOOKED = dict(n=2209, n_symbols=148, observed=0.007619, null=0.004411, p=0.00010)


def _frozen_model(artifact_dir: str | None) -> tuple[SupervisedSignalModel, str, float]:
    """Load the frozen finalist.  Fails loudly rather than guessing a path (C1-2)."""
    if not artifact_dir:
        raise SystemExit(
            "ARTIFACT_DIR is required: point it at the directory holding the "
            "frozen lgbm_pc_modreg_v3 artifact (artifact.json + lgbm.joblib). "
            "There is no default — a re-verification must name the exact bytes "
            "it re-verifies."
        )
    root = Path(artifact_dir)
    for name in ("artifact.json", "lgbm.joblib"):
        if not (root / name).exists():
            raise SystemExit(f"ARTIFACT_DIR={root} has no {name}")
    art = json.loads((root / "artifact.json").read_text(encoding="utf-8"))
    threshold = float(art["extra"]["threshold"])
    feats = list(art["extra"]["features"])
    clf = joblib.load(root / "lgbm.joblib")
    model = SupervisedSignalModel(
        proba_scorer(clf, positive_label=1),
        price_chip_feature_spec(),
        feature_columns=feats,
        threshold=threshold,
        required_columns=feats,
        direction="long",
    )
    return model, str(root / "artifact.json"), threshold


def main() -> dict:
    uni_meta = load_universe_artifact(UNIVERSE_FILE)
    universe = load_universe(UNIVERSE_FILE)
    model, artifact_path, threshold = _frozen_model(ARTIFACT_DIR)
    print(
        f"universe={uni_meta['name']} ({len(universe)} names, "
        f"combined_sha256={uni_meta['combined_sha256'][:12]}…)  "
        f"frozen threshold={threshold:.4f}  mode={MODE}"
    )

    # C1-5: same members ≠ same bars.  A replay that re-hashes nothing cannot
    # claim to reproduce the booked verdict.
    if ALLOW_DATA_DRIFT:
        print("  ⚠ ALLOW_DATA_DRIFT=1 — universe data hash NOT checked; "
              "this run is not a like-for-like replay")
    else:
        try:
            verify_universe_data(UNIVERSE_FILE)
            print("  universe data hash verified against freeze")
        except UniverseDataMismatch as exc:
            raise SystemExit(f"{exc}\n(set ALLOW_DATA_DRIFT=1 to run anyway)")

    # C1-3: a pooled verdict over a silently shrunken universe is a different
    # experiment.  Load failures are fatal; names with no bars in the window
    # (delisted before the hold-out) are reported, not hidden.
    loaded = load_universe_frames(universe, LOAD_WINDOW).require_complete(
        allow_missing=ALLOW_MISSING, context="U2 re-verify"
    )
    frames = loaded.frames
    print(f"  {loaded.summary()}")
    if loaded.out_of_window:
        sample = ", ".join(
            f"{s}({n})" for s, n in list(loaded.out_of_window.items())[:8]
        )
        print(f"  no bars in load window (delisted/late-listed): {sample}")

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
        phase="holdout",
        holdout_range=HOLDOUT,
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
    # C1-4: three different numbers used to share one label.  ``avg_return`` is
    # invest_lab's GROSS mean; ``expectancy`` nets its own per-side ``fee_rate``
    # (5bps × 2 here); the research gate is the flat 0.5% round-trip.
    avg_ret = m.get("avg_return")
    print(f"  gross avg_return   {avg_ret}")
    print(f"  expectancy@5bps/side {m.get('expectancy')}"
          "   (invest_lab nets its own fee_rate=0.0005 per side)")
    print(f"  canonical net@0.5% {obs - CANONICAL_FEE:+.4f}   (observed − 0.005)")
    print(f"  reproducible       {result['reproducible']}   fdr_eligible {result['fdr_eligible']}")
    return result


if __name__ == "__main__":
    main()
