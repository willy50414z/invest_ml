"""Full-universe RL finalist trainer (T6) — MaskablePPO over the panel.

The repeatable driver the research report flagged as missing: it trains one
MaskablePPO policy on episodes drawn from the whole live-stock panel, freezes it
into an artifact, and scores it through the same pooled matched-N machinery the
supervised finalist used.

Model selection vs the hold-out
-------------------------------
Hyperparameter tuning is scored on the **select** segment (2021), the default
``eval_on``.  The **hold-out** (2022–2023) is reserved for a single final look at
the chosen finalist — scoring every tuning variant on it would be silent multiple
testing (p-hacking the hold-out), exactly what the 生死線 + online-FDR exist to
prevent.  ``evaluate_run(dir, segment=...)`` scores an already-frozen run without
retraining, so variants are comparable on select cheaply.

生死線 discipline baked in
--------------------------
* Features are built once, then the ``TrainFitScaler`` is fit on the **train
  segment only** and applied frozen everywhere (no full-sample leakage).
* The :class:`PanelEpisodeSampler` is constructed with ``valid_range=TRAIN`` so
  an episode can never touch the hold-out, and ``max_bar_return`` guards the 2013
  gap.
* Reward is close-to-close (``fill_price = close``), matching invest_lab's
  ``compute_outcomes`` — the same convention :class:`PolicyToMask` uses to resolve
  masks at adjudication, so the trained objective and the verdict agree.

Run: ``python -m invest_ml.train.rl_train`` (needs the ``models`` + ``rl`` extras
and the invest_lab data root).  Survivorship is acknowledged, not solved — the
price∩chip universe is survivor-only (see B6); the verdict overstates live edge
until delisted names are ingested.
"""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..feature.build import build_features
from ..feature.enriched import price_chip_feature_spec
from ..feature.normalize import TrainFitScaler
from ..feature.tradability import tradability_mask
from .artifact import freeze_artifact, resolve_artifact_dir
from .cost import TwCostModel
from .frames import load_universe_frames
from .gym_env import SampledTradingEnv
from .policy_mask import PolicyToMask
from .sampler import PanelEpisodeSampler
from .universe_input import env_symbol_list, resolve_universe

TRAIN = ("2015-01-01", "2020-12-31")
SELECT = ("2021-02-01", "2021-12-31")
HOLDOUT = ("2022-02-01", "2023-12-31")
TRAIN_LOAD_WINDOW = ("2014-06-01", "2024-01-01")
TP, SL = 0.06, 0.03
SEED = 7
EPISODE_LEN = (40, 120)  # ~2–6 trading months per episode
MAX_BAR_RETURN = 0.25  # 2013-gap guard
DEFAULT_TIMESTEPS = 300_000
DEFAULT_OUT_DIR = resolve_artifact_dir("rl_maskppo_v0")

# Model SELECTION happens on the select segment; the hold-out is reserved for a
# single final look (生死線 + no p-hacking).  Each entry: (adjudicate_range,
# data-load window with warm-up + 21D-horizon buffer).
SEGMENTS = {
    "select": (SELECT, ("2020-06-01", "2022-03-01")),
    "holdout": (HOLDOUT, ("2021-06-01", "2024-03-01")),
}


def _train_frozen_features(panel: pd.DataFrame):
    """Build features, fit the scaler on TRAIN only, return scaled X + scaler."""
    spec = price_chip_feature_spec()
    x = build_features(panel, spec)
    dates = x.index.get_level_values("date")
    lo = pd.Timestamp(TRAIN[0], tz="UTC")
    hi = pd.Timestamp(TRAIN[1], tz="UTC") + pd.Timedelta("1D")
    train_rows = x[(dates >= lo) & (dates < hi)].dropna()
    scaler = TrainFitScaler().fit(train_rows)
    x_scaled = scaler.transform(x[scaler.columns_])
    return spec, x_scaled, scaler


def train(
    *,
    total_timesteps: int = DEFAULT_TIMESTEPS,
    out_dir: str | Path = DEFAULT_OUT_DIR,
    mode: str = "dry",
    signal_id: str = "rl_maskppo_v0",
    ent_coef: float = 0.01,
    learning_rate: float = 3e-4,
    slippage: float = 0.0,
    eval_on: str = "select",
):
    """Train → freeze → pooled dry-adjudicate one MaskablePPO finalist.

    ``slippage`` (per side, on top of commission+tax) raises the cost the policy
    faces during training — a principled selectivity lever: a higher trading cost
    makes the agent enter only when the expected stint clears it, pruning marginal
    trades and thickening the net edge per trade (the same lesson the supervised
    finalist learned via top-quantile operation).
    """
    from sb3_contrib import MaskablePPO  # rl extra; imported late to keep core light

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cost_model = TwCostModel(slippage_rate=slippage)

    selection = resolve_universe(context="rl_train")
    uni = selection.members
    print(selection.banner(), flush=True)
    loaded = load_universe_frames(
        uni,
        TRAIN_LOAD_WINDOW,
        require_chip=True,
        min_bars=0,
    ).require_complete(
        allow_missing=env_symbol_list("ALLOW_MISSING"),
        context="rl_train train panel",
    )
    print(f"[train] {loaded.summary()}  range={TRAIN_LOAD_WINDOW[0]}..{TRAIN_LOAD_WINDOW[1]}", flush=True)
    panel = loaded.to_panel()
    spec, x_scaled, scaler = _train_frozen_features(panel)

    fill = panel["close"].astype(float)  # close-to-close reward, verdict-aligned
    tradable = tradability_mask(panel)["tradable"]

    sampler = PanelEpisodeSampler(
        x_scaled, fill, tradable,
        episode_length=EPISODE_LEN,
        valid_range=TRAIN,            # 生死線: episodes are train-only
        max_bar_return=MAX_BAR_RETURN,
        assume_survivorship_ok=True,  # B6: survivor-only universe, acknowledged
        weighting="by_windows",
        seed=SEED,
    )
    print(f"universe={len(uni)}  sampler eligible={sampler.n_eligible}  "
          f"round_trip_cost={cost_model.round_trip_rate():.4f}  "
          f"stats={sampler.stats()}")

    env = SampledTradingEnv(sampler, cost_model, allow_short=False, seed=SEED)
    model = MaskablePPO(
        "MlpPolicy", env, seed=SEED, verbose=1,
        n_steps=2048, batch_size=256, gamma=0.99, gae_lambda=0.95,
        ent_coef=ent_coef, learning_rate=learning_rate,
    )
    model.learn(total_timesteps=total_timesteps, progress_bar=False)

    policy_path = out / "policy"
    model.save(policy_path)  # → policy.zip
    art = freeze_artifact(
        out, policy_path=out / "policy.zip", spec=spec,
        train_range=TRAIN, select_range=SELECT, holdout_range=HOLDOUT,
        scaler=scaler, cost_model=cost_model, direction="long",
        signal_id=signal_id,
        extra={"algo": "MaskablePPO", "total_timesteps": total_timesteps,
               "episode_length": list(EPISODE_LEN), "target": "close_to_close_reward",
               "ent_coef": ent_coef, "learning_rate": learning_rate,
               "train_slippage": slippage, "features": scaler.columns_},
    )
    print(f"frozen artifact.json sha256 = {art.artifact_sha256()[:16]}…")

    result = evaluate_segment(
        model, scaler, uni, art.manifest_path,
        segment=eval_on, mode=mode, signal_id=signal_id,
    )
    if eval_on == "holdout":
        print(f"post-holdout artifact.json sha256 = {art.artifact_sha256()[:16]}…")
    return model, art, result




def _evaluate_masks(
    policy: PolicyToMask,
    frames: dict[str, pd.DataFrame],
    artifact_path: str | Path,
    *,
    adjudicate_range: tuple[str, str],
    segment: str,
    mode: str = "dry",
    signal_id: str = "rl_maskppo_v0",
    seed: int = SEED,
    allow_ephemeral: bool = False,
) -> dict[str, Any]:
    """Resolve masks and attach hold-out sequences before adjudication.

    The hold-out branch freezes the exact per-symbol masks before calling the
    judge, so ``model_artifact_path`` pins the post-mask artifact version.  The
    select branch remains a tuning proxy and does not mutate the artifact.
    """
    entry_masks: dict[str, pd.Series] = {}
    exit_masks: dict[str, pd.Series] = {}
    for sym, df in frames.items():
        entry_masks[sym], exit_mask = policy.signals(df)
        if exit_mask is not None:
            exit_masks[sym] = exit_mask

    n_entries = sum(int(mask.sum()) for mask in entry_masks.values())
    print(f"[{segment}] policy entries across basket: {n_entries}")
    if n_entries == 0:
        print(f"[{segment}] ZERO entries (collapsed to flat) — no verdict.")
        return {
            "n": 0,
            "segment": segment,
            "signal_id": signal_id,
            "collapsed_to_flat": True,
        }

    if segment == "holdout":
        from .artifact import attach_holdout_mask

        attach_holdout_mask(
            artifact_path,
            {sym: (entry_masks[sym], exit_masks.get(sym)) for sym in entry_masks},
            allow_ephemeral=allow_ephemeral,
        )

    from .. import adjudicate as adj

    result = adj.adjudicate_masks_pooled(
        frames,
        entry_masks,
        horizon="21D",
        adjudicate_range=adjudicate_range,
        seed=seed,
        direction="long",
        signal_id=signal_id,
        exit_masks=exit_masks or None,
        take_profit=TP,
        stop_loss=SL,
        mode=mode,
        model_artifact_path=artifact_path,
        model_class=type(policy).__name__,
        fee_rate=0.0005,
        phase=segment,
        holdout_range=HOLDOUT,
    )
    result["segment"] = segment
    return result


def evaluate_segment(
    model, scaler, universe, artifact_path,
    *, segment="select", mode="dry", signal_id="rl_maskppo_v0",
):
    """Resolve the policy to masks on *segment* and pooled-adjudicate.

    ``segment="select"`` is the model-SELECTION metric (tune here).
    ``segment="holdout"`` is the reserved final look — call it once, for the
    chosen finalist only, or the hold-out stops being a hold-out.
    """
    adj_range, load_window = SEGMENTS[segment]
    # C1-3: fail closed — a policy evaluated on a silently shrunken universe is
    # not the policy the artifact claims to be.
    loaded = load_universe_frames(
        universe,
        load_window,
        min_bars=0,
    ).require_complete(
        allow_missing=env_symbol_list("ALLOW_MISSING"),
        context=f"rl evaluate_segment({segment})",
    )
    frames = loaded.frames
    print(f"[{segment}] {loaded.summary()}  range={adj_range}")

    policy = PolicyToMask(
        model, price_chip_feature_spec(), scaler=scaler,
        cost_model=TwCostModel(), direction="long", fill_col="close",
    )
    result = _evaluate_masks(
        policy,
        frames,
        artifact_path,
        adjudicate_range=adj_range,
        segment=segment,
        mode=mode,
        signal_id=signal_id,
    )
    if result.get("collapsed_to_flat"):
        return result
    result["segment"] = segment
    m = result.get("metrics", {})
    print("\n" + "=" * 60)
    print(f"RL POOLED {result.get('signal_id')}  [{segment}]  (mode={mode})")
    print("=" * 60)
    print(f"  n={result['n']}  across {result.get('n_symbols')} names")
    print(f"  observed_mean {result['observed_mean']:+.4f}  "
          f"net@0.5% {result['observed_mean'] - 0.005:+.4f}")
    print(f"  null {result['null_mean']:+.4f}/{result['null_std']:.4f}  "
          f"p={result['p_value']:.5f}")
    print(f"  PF/win {m.get('profit_factor')}/{m.get('win_rate')}  "
          f"reproducible={result['reproducible']} fdr_eligible={result['fdr_eligible']}")
    return result


def load_frozen(out_dir: str | Path):
    """Load a frozen (policy, scaler) pair from an artifact directory."""
    from sb3_contrib import MaskablePPO

    from ..feature.normalize import TrainFitScaler

    out = Path(out_dir)
    model = MaskablePPO.load(out / "policy.zip")
    scaler = TrainFitScaler.load(out / "scaler.json")
    return model, scaler


def evaluate_run(out_dir, *, segment="select", signal_id=None):
    """Score an already-frozen run on a segment WITHOUT retraining (tuning proxy)."""
    out = Path(out_dir)
    model, scaler = load_frozen(out)
    selection = resolve_universe(context="rl_train evaluate_run")
    uni = selection.members
    print(selection.banner(), flush=True)
    return evaluate_segment(
        model, scaler, uni, out / "artifact.json",
        segment=segment, mode="dry", signal_id=signal_id or out.name,
    )


def main() -> None:
    import os

    warnings.filterwarnings("ignore")
    if os.environ.get("RL_UNIVERSE"):
        raise SystemExit(
            "RL_UNIVERSE is retired; use UNIVERSE_DYNAMIC_N=<n> for explicit "
            "diagnostic dynamic-universe runs."
        )
    segment = os.environ.get("RL_EVAL", "select")  # tune on select by default

    eval_only = os.environ.get("RL_EVAL_ONLY")  # artifact dir → score, don't retrain
    if eval_only:
        evaluate_run(eval_only, segment=segment)
        return

    train(
        total_timesteps=int(os.environ.get("RL_TIMESTEPS", DEFAULT_TIMESTEPS)),
        out_dir=os.environ.get("RL_OUT", str(DEFAULT_OUT_DIR)),
        mode=os.environ.get("RL_MODE", "dry"),
        signal_id=os.environ.get("RL_SIGNAL_ID", "rl_maskppo_v0"),
        ent_coef=float(os.environ.get("RL_ENT_COEF", 0.01)),
        learning_rate=float(os.environ.get("RL_LR", 3e-4)),
        slippage=float(os.environ.get("RL_SLIPPAGE", 0.0)),
        eval_on=segment,
    )


if __name__ == "__main__":
    main()
