"""B4/B5 — end-to-end RL scaffolding compose + cross-sectional panel rollout.

Proves the RL path actually plugs together — train(stub) → freeze → PolicyToMask
→ adjudicate — through the *dry* gate (non-reproducible, FDR-ineligible), and
that:

* the SB3-style ``.predict`` policy path is exercised (previously zero coverage);
* a cross-sectional feature is unreconstructable single-symbol (``signals`` →
  all-False) but rolled correctly by :meth:`PolicyToMask.panel_signals`;
* the frozen per-symbol masks (entry AND exit) adjudicate as a pooled basket.

invest_lab still only ever sees masks — this test asserts the seam without any
real RL training loop (that is the next step, not the plumbing under test here).
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from invest_ml import adjudicate
from invest_ml.adjudicate.provenance import sha256_file
from invest_ml.feature.build import Feature, FeatureSpec
from invest_ml.train import rl_train
from invest_ml.train.artifact import freeze_artifact
from invest_ml.train.policy_mask import PolicyToMask
from invest_ml.train.supervised import PrecomputedSignalModel

HORIZON = "5D"


# ── stubs ────────────────────────────────────────────────────────────────────


class FakeSB3Policy:
    """Mimics a trained SB3 policy: ``.predict(obs, deterministic) -> (a, state)``.

    Toggles on the position state carried in ``obs[-3]`` (flat→long→flat…), so it
    produces both entries and exits and exercises the ``.predict`` tuple-return
    branch in ``PolicyToMask._act``.
    """

    def predict(self, obs, deterministic: bool = True):
        pos = float(np.asarray(obs).reshape(-1)[-3])
        action = 0 if pos == 1.0 else 1  # flat if long, else go long
        return np.array([action]), None


def _bias3(df: pd.DataFrame) -> pd.Series:
    return df["close"] / df["close"].rolling(3).mean() - 1.0


def _xs_z(panel: pd.DataFrame) -> pd.Series:
    """Cross-sectional z-score of close within each date (needs >1 symbol)."""
    close = panel["close"]
    g = close.groupby(level="date")
    return ((close - g.transform("mean")) / g.transform("std")).rename("xs_z")


def _per_symbol_spec() -> FeatureSpec:
    return FeatureSpec(features=(Feature("bias3", _bias3, ("close",)),), shift=1)


def _cross_sectional_spec() -> FeatureSpec:
    return FeatureSpec(
        features=(
            Feature("bias3", _bias3, ("close",)),
            Feature("xs_z", _xs_z, ("close",), kind="panel"),
        ),
        shift=1,
    )


def _sym_frame(periods: int, seed: int, drift: float) -> pd.DataFrame:
    idx = pd.date_range("2020-01-01", periods=periods, freq="D", tz="UTC")
    rng = np.random.default_rng(seed)
    close = pd.Series(100 * np.cumprod(1 + rng.normal(drift, 0.02, periods)), index=idx)
    return pd.DataFrame(
        {"open": close, "high": close * 1.01, "low": close * 0.99, "close": close, "volume": 1.0}
    )


def _panel(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    parts = []
    for sym, df in frames.items():
        d = df.copy()
        d.index = d.index.rename("date")
        parts.append(pd.concat({sym: d}, names=["symbol"]).swaplevel(0, 1))
    p = pd.concat(parts).sort_index()
    p.index.names = ["date", "symbol"]
    return p


# ── B4: SB3 policy composes through the dry verdict (single symbol) ───────────


def test_sb3_policy_composes_through_dry_verdict() -> None:
    df = _sym_frame(400, seed=1, drift=0.001)
    ptm = PolicyToMask(FakeSB3Policy(), _per_symbol_spec())

    entry, exit_ = ptm.signals(df)
    assert entry.dtype == bool and entry.index.equals(df.index)
    assert entry.sum() >= 1  # the SB3 .predict path actually fired entries
    assert exit_ is not None and exit_.sum() >= 1  # and exits (exit-managed)

    result = adjudicate.run(
        ptm, df, horizon=HORIZON,
        adjudicate_range=("2020-02-01", "2021-01-31"), seed=7,
        direction="long", mode="dry",
    )
    assert result["evaluated"] is True
    assert 0.0 <= result["p_value"] <= 1.0
    assert result["n"] >= 1
    assert result["reproducible"] is False  # dry
    assert result["fdr_eligible"] is False  # never spends alpha


# ── B5: cross-sectional rollout, freeze, and pooled dry adjudication ──────────


def test_cross_sectional_needs_panel_rollout() -> None:
    frames = {"AAA": _sym_frame(400, 1, 0.001), "BBB": _sym_frame(400, 2, 0.0)}
    ptm = PolicyToMask(FakeSB3Policy(), _cross_sectional_spec())
    # Single-symbol signals() cannot reconstruct the cross-sectional feature
    # (std over one name is NaN) → every row drops → fail-closed all-False.
    single, _ = ptm.signals(frames["AAA"])
    assert single.sum() == 0
    # panel_signals rolls with panel-computed features → a real mask exists.
    entry_panel, _exit = ptm.panel_signals(_panel(frames))
    assert entry_panel.sum() >= 1


def test_panel_rollout_freeze_and_pooled_dry_verdict(tmp_path) -> None:
    frames = {
        "AAA": _sym_frame(400, 1, 0.001),
        "BBB": _sym_frame(400, 2, 0.0),
        "CCC": _sym_frame(400, 3, -0.001),
    }
    panel = _panel(frames)
    spec = _cross_sectional_spec()
    ptm = PolicyToMask(FakeSB3Policy(), spec)

    entry_panel, exit_panel = ptm.panel_signals(panel)
    assert list(entry_panel.index.names) == ["date", "symbol"]
    assert entry_panel.sum() >= 1
    assert exit_panel is not None  # toggler exits → exit-managed basket

    # train → freeze: pin the frozen policy into an artifact.
    policy_file = tmp_path / "policy.bin"
    policy_file.write_bytes(b"fake-rl-policy-weights")
    art = freeze_artifact(
        tmp_path / "run", policy_path=policy_file, spec=spec,
        train_range=("2020-01-01", "2020-06-30"),
        select_range=("2020-07-01", "2020-08-31"),
        holdout_range=("2020-09-01", "2021-01-31"),
        signal_id="rl_xs_v0",
        allow_ephemeral=True,
    )

    # PrecomputedSignalModel carries the frozen entry AND exit slice.
    pm = PrecomputedSignalModel(entry_panel, exit_mask=exit_panel, symbol="AAA")
    e, x = pm.signals(frames["AAA"])
    assert e.index.equals(frames["AAA"].index)
    assert x is not None and x.index.equals(frames["AAA"].index)

    # Adjudicate the frozen per-symbol masks as a pooled basket (dry).
    entry_masks = {s: entry_panel.xs(s, level="symbol") for s in frames}
    exit_masks = {s: exit_panel.xs(s, level="symbol") for s in frames}
    result = adjudicate.adjudicate_masks_pooled(
        frames, entry_masks, horizon=HORIZON,
        adjudicate_range=("2020-09-01", "2021-01-31"), seed=7,
        direction="long", signal_id="rl_xs_v0", exit_masks=exit_masks,
        mode="dry", phase="holdout", holdout_range=("2020-09-01", "2021-01-31"),
        model_artifact_path=art.manifest_path,
    )
    assert result["n"] >= 1
    assert result["n_symbols"] >= 1
    assert 0.0 <= result["p_value"] <= 1.0
    assert result["fdr_eligible"] is False  # dry basket never enters the ledger


def test_evaluate_segment_holdout_freezes_mask_before_adjudicating(tmp_path) -> None:
    frames = {
        "AAA": _sym_frame(400, 1, 0.001),
        "BBB": _sym_frame(400, 2, 0.0),
    }
    policy_file = tmp_path / "policy.bin"
    policy_file.write_bytes(b"fake-rl-policy-weights")
    art = freeze_artifact(
        tmp_path / "run",
        policy_path=policy_file,
        spec=_per_symbol_spec(),
        train_range=("2020-01-01", "2020-06-30"),
        select_range=("2020-07-01", "2020-08-31"),
        holdout_range=("2020-09-01", "2021-01-31"),
        signal_id="rl_holdout_wiring_test",
        allow_ephemeral=True,
    )
    before_hash = art.artifact_sha256()

    result = rl_train._evaluate_masks(
        PolicyToMask(FakeSB3Policy(), _per_symbol_spec()),
        frames,
        art.manifest_path,
        adjudicate_range=("2020-02-01", "2021-01-31"),
        segment="holdout",
        mode="dry",
        signal_id="rl_holdout_wiring_test",
        allow_ephemeral=True,
    )

    manifest = json.loads(art.manifest_path.read_text(encoding="utf-8"))
    ref = manifest["holdout_mask"]
    mask_path = art.dir / ref["path"]
    assert result["n"] >= 1
    assert mask_path.is_file()
    assert ref["sha256"] == sha256_file(mask_path)
    assert ref["symbols"] == sorted(frames)
    assert art.artifact_sha256() != before_hash


def test_evaluate_segment_select_does_not_freeze_mask(tmp_path) -> None:
    frames = {
        "AAA": _sym_frame(400, 1, 0.001),
        "BBB": _sym_frame(400, 2, 0.0),
    }
    policy_file = tmp_path / "policy.bin"
    policy_file.write_bytes(b"fake-rl-policy-weights")
    art = freeze_artifact(
        tmp_path / "run",
        policy_path=policy_file,
        spec=_per_symbol_spec(),
        train_range=("2020-01-01", "2020-06-30"),
        select_range=("2020-07-01", "2020-08-31"),
        holdout_range=("2020-09-01", "2021-01-31"),
        signal_id="rl_select_wiring_test",
        allow_ephemeral=True,
    )
    before_hash = art.artifact_sha256()

    result = rl_train._evaluate_masks(
        PolicyToMask(FakeSB3Policy(), _per_symbol_spec()),
        frames,
        art.manifest_path,
        adjudicate_range=("2020-02-01", "2021-01-31"),
        segment="select",
        mode="dry",
        signal_id="rl_select_wiring_test",
        allow_ephemeral=True,
    )

    manifest = json.loads(art.manifest_path.read_text(encoding="utf-8"))
    assert result["n"] >= 1
    assert "holdout_mask" not in manifest
    assert art.artifact_sha256() == before_hash
