"""invest_ml.train T4 PolicyToMask + T5 freeze_artifact."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from invest_ml.adjudicate import SignalModel
from invest_ml.adjudicate.provenance import sha256_file
from invest_ml.feature.build import Feature, FeatureSpec
from invest_ml.feature.normalize import TrainFitScaler
from invest_ml.train.artifact import freeze_artifact
from invest_ml.train.cost import TwCostModel
from invest_ml.train.policy_mask import PolicyToMask


def _spec() -> FeatureSpec:
    # Cheap, short-warmup feature so tiny frames are enough.
    return FeatureSpec(
        features=(
            Feature(
                "ma_bias",
                lambda d: d["close"] / d["close"].rolling(3).mean() - 1,
                ("close",),
            ),
        ),
        shift=1,
    )


def _df(closes) -> pd.DataFrame:
    idx = pd.date_range("2024-01-01", periods=len(closes), freq="D", tz="UTC")
    close = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": 1.0,
            "next_open_ref": close.shift(-1).fillna(close),
        }
    )


# ── T4 PolicyToMask ────────────────────────────────────────────────────────


def test_policytomask_satisfies_signalmodel_protocol() -> None:
    ptm = PolicyToMask(lambda obs: 1, _spec())
    assert isinstance(ptm, SignalModel)  # runtime_checkable structural match


def test_always_long_enters_once_and_never_exits() -> None:
    df = _df(list(np.linspace(100, 120, 20)))
    ptm = PolicyToMask(lambda obs: 1, _spec())  # always target long
    entry, exit_ = ptm.signals(df)
    assert entry.index.equals(df.index) and entry.dtype == bool
    assert entry.sum() == 1  # a single 0->1 entry
    assert exit_ is None  # never leaves long → no exit-managed mask
    # Entry is marked at a real, early bar (causal), not the last.
    assert entry[entry].index[0] in df.index


def test_always_flat_produces_no_entries() -> None:
    df = _df(list(np.linspace(100, 120, 20)))
    entry, exit_ = PolicyToMask(lambda obs: 0, _spec()).signals(df)
    assert entry.sum() == 0 and exit_ is None


def test_toggling_policy_yields_entry_and_exit() -> None:
    df = _df(list(np.linspace(100, 120, 30)))
    # Toggle target on the position state carried in obs[-3]: flat→long→flat→…
    def toggler(obs: np.ndarray) -> int:
        return 0 if obs[-3] == 1.0 else 1

    entry, exit_ = PolicyToMask(toggler, _spec()).signals(df)
    assert entry.sum() >= 1
    assert exit_ is not None and exit_.sum() >= 1
    assert exit_.dtype == bool and exit_.index.equals(df.index)


def test_short_direction_marks_short_entries() -> None:
    df = _df(list(np.linspace(120, 100, 20)))  # falling
    ptm = PolicyToMask(
        lambda obs: 0,  # action 0 → target -1 when allow_short
        _spec(),
        allow_short=True,
        direction="short",
    )
    entry, exit_ = ptm.signals(df)
    assert entry.sum() == 1  # one 0->-1 short entry


def test_scaler_applied_without_error() -> None:
    df = _df(list(np.linspace(100, 120, 25)))
    ptm_raw = PolicyToMask(lambda obs: 1, _spec())
    # Fit a scaler on the same feature the spec builds.
    panel = ptm_raw._as_panel(df)
    from invest_ml.feature.build import build_features

    x = build_features(panel, _spec()).dropna()
    scaler = TrainFitScaler().fit(x)
    entry, _ = PolicyToMask(lambda obs: 1, _spec(), scaler=scaler).signals(df)
    assert entry.sum() == 1


def test_short_direction_requires_allow_short() -> None:
    with pytest.raises(ValueError, match="allow_short"):
        PolicyToMask(lambda obs: 0, _spec(), direction="short")


def test_default_fill_is_close_aligned_with_verdict() -> None:
    # Fix 1: the env reward must be close-to-close (invest_lab compute_outcomes
    # convention), so the default fill resolves to `close`, NOT `next_open_ref`.
    df = _df(list(np.linspace(100, 120, 10)))
    df["next_open_ref"] = df["close"] * 2  # diverge, so a wrong pick is visible
    ptm = PolicyToMask(lambda obs: 1, _spec())
    assert ptm.fill_col == "close"
    pd.testing.assert_series_equal(
        ptm._resolve_fill(df), df["close"].astype(float), check_names=False
    )
    # Opt-in realism variant still honoured when explicitly requested.
    ptm_open = PolicyToMask(lambda obs: 1, _spec(), fill_col="next_open_ref")
    pd.testing.assert_series_equal(
        ptm_open._resolve_fill(df), df["next_open_ref"].astype(float), check_names=False
    )


# ── T5 freeze_artifact ──────────────────────────────────────────────────────


def _freeze(tmp_path, name="run", **kw):
    policy_file = tmp_path / "policy.bin"
    policy_file.write_bytes(b"fake-policy-weights")
    scaler = TrainFitScaler().fit(pd.DataFrame({"ma_bias": [0.0, 0.1, -0.1]}))
    return freeze_artifact(
        tmp_path / name,
        policy_path=policy_file,
        spec=_spec(),
        train_range=("2015-01-01", "2019-12-31"),
        select_range=("2020-04-01", "2020-12-31"),
        holdout_range=("2021-04-01", "2022-12-31"),
        scaler=scaler,
        cost_model=TwCostModel(broker_discount=0.6),
        signal_id="lgbm_v1",
        **kw,
    )


def test_freeze_writes_components_and_embeds_policy_hash(tmp_path) -> None:
    fa = _freeze(tmp_path)
    assert fa.manifest_path.name == "artifact.json"
    assert fa.policy_path.exists() and fa.scaler_path.exists()
    m = fa.manifest
    assert m["signal_id"] == "lgbm_v1"
    assert m["ranges"]["holdout"] == ["2021-04-01", "2022-12-31"]
    assert m["feature_spec"]["features"][0]["name"] == "ma_bias"
    assert m["cost_model"]["broker_discount"] == 0.6
    # The policy SHA is embedded, so hashing artifact.json pins the policy too.
    assert m["policy"]["sha256"] == sha256_file(fa.policy_path)


def test_artifact_json_is_deterministic(tmp_path) -> None:
    a = _freeze(tmp_path, name="a")
    b = _freeze(tmp_path, name="b")
    # No timestamp in the hashed file → identical inputs → identical hash.
    assert a.artifact_sha256() == b.artifact_sha256()
    assert sha256_file(a.manifest_path) == sha256_file(b.manifest_path)


def test_freeze_missing_policy_raises(tmp_path) -> None:
    with pytest.raises(FileNotFoundError):
        freeze_artifact(
            tmp_path / "x",
            policy_path=tmp_path / "nope.bin",
            spec=_spec(),
            train_range=("2015-01-01", "2019-12-31"),
            holdout_range=("2021-01-01", "2022-12-31"),
        )
