"""invest_ml.train T4 PolicyToMask + T5 freeze_artifact."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_ml.adjudicate import SignalModel
from invest_ml.adjudicate.provenance import sha256_file
from invest_ml.feature.build import Feature, FeatureSpec
from invest_ml.feature.enrich import (
    PANEL_ONLY,
    SINGLE_SYMBOL_ENRICH,
    SINGLE_SYMBOL_NATIVE,
    fund_roe,
)
from invest_ml.feature.enriched import enriched_feature_spec
from invest_ml.feature.normalize import TrainFitScaler
from invest_ml.train.artifact import (
    artifact_root,
    attach_holdout_mask,
    freeze_artifact,
    read_single_symbol_capability,
    resolve_artifact_dir,
)
from invest_ml.train.cost import TwCostModel
from invest_ml.train.policy_mask import PolicyToMask
from invest_ml.train.supervised import SingleSymbolPathError, SupervisedSignalModel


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


def _fund_roe_spec() -> FeatureSpec:
    return FeatureSpec(
        features=(Feature("fund_roe", fund_roe, ("roe",)),),
        shift=0,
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
    spec = kw.pop("spec", _spec())
    kw.setdefault("allow_ephemeral", True)
    return freeze_artifact(
        tmp_path / name,
        policy_path=policy_file,
        spec=spec,
        train_range=("2015-01-01", "2019-12-31"),
        select_range=("2020-04-01", "2020-12-31"),
        holdout_range=("2021-04-01", "2022-12-31"),
        scaler=scaler,
        cost_model=TwCostModel(broker_discount=0.6),
        signal_id="lgbm_v1",
        **kw,
    )


def _holdout_masks(reverse_index: bool = False):
    idx = pd.date_range("2024-01-01", periods=5, freq="D", tz="UTC")
    entry_a = pd.Series([True, False, True, False, False], index=idx)
    exit_a = pd.Series([False, True, False, True, False], index=idx)
    entry_b = pd.Series([False, True, False, False, True], index=idx)
    if reverse_index:
        entry_a = entry_a.iloc[::-1]
        exit_a = exit_a.iloc[::-1]
        entry_b = entry_b.iloc[::-1]
    return {
        "AAA": (entry_a, exit_a),
        "BBB": (entry_b, None),
    }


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


def test_freeze_records_single_symbol_capability(tmp_path) -> None:
    native = _freeze(tmp_path, name="native")
    enrich = _freeze(
        tmp_path,
        name="enrich",
        spec=_fund_roe_spec(),
        enrich_window=("2021-01-01", "2022-01-01"),
    )
    panel = _freeze(tmp_path, name="panel", spec=enriched_feature_spec())

    assert native.manifest["single_symbol_capability"] == SINGLE_SYMBOL_NATIVE
    assert native.manifest["single_symbol_enrich_window"] is None
    assert enrich.manifest["single_symbol_capability"] == SINGLE_SYMBOL_ENRICH
    assert enrich.manifest["single_symbol_enrich_window"] == [
        "2021-01-01",
        "2022-01-01",
    ]
    assert panel.manifest["single_symbol_capability"] == PANEL_ONLY
    assert "single_symbol_enrich_window" in panel.manifest


def test_single_symbol_capability_reader_matches_live_model_behavior(
    tmp_path,
) -> None:
    panel_art = _freeze(tmp_path, name="panel", spec=enriched_feature_spec())
    enrich_art = _freeze(tmp_path, name="enrich", spec=_fund_roe_spec())

    assert read_single_symbol_capability(panel_art.manifest) == PANEL_ONLY
    assert read_single_symbol_capability(enrich_art.manifest) == SINGLE_SYMBOL_ENRICH

    df = _df([10, 11, 12, 13, 14])
    df.attrs["symbol"] = "TST"
    with pytest.raises(SingleSymbolPathError, match="panel_entry_mask"):
        SupervisedSignalModel(lambda x: np.ones(len(x)), enriched_feature_spec()).signals(df)

    enrich_df = df.copy()
    enrich_df["roe"] = 1.0
    SupervisedSignalModel(
        lambda x: np.ones(len(x)),
        _fund_roe_spec(),
        feature_columns=["fund_roe"],
        required_columns=["fund_roe"],
    ).signals(enrich_df)


def test_single_symbol_capability_reader_fails_closed() -> None:
    with pytest.raises(ValueError, match="single_symbol_capability"):
        read_single_symbol_capability({})
    with pytest.raises(ValueError, match="single_symbol_capability"):
        read_single_symbol_capability({"single_symbol_capability": "unknown"})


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
            allow_ephemeral=True,
        )


def test_freeze_rejects_tmp_out_dir(tmp_path) -> None:
    policy_file = tmp_path / "policy.bin"
    policy_file.write_bytes(b"fake-policy-weights")

    with pytest.raises(ValueError, match="allow_ephemeral|resolve_artifact_dir"):
        freeze_artifact(
            tmp_path / "x",
            policy_path=policy_file,
            spec=_spec(),
            train_range=("2015-01-01", "2019-12-31"),
            holdout_range=("2021-01-01", "2022-12-31"),
        )


def test_freeze_rejects_scratchpad_path(tmp_path) -> None:
    policy_file = tmp_path / "policy.bin"
    policy_file.write_bytes(b"fake-policy-weights")
    out = Path("/nonexistent/scratchpad/invest_ml_artifact_guard_test")

    with pytest.raises(ValueError, match="allow_ephemeral|resolve_artifact_dir"):
        freeze_artifact(
            out,
            policy_path=policy_file,
            spec=_spec(),
            train_range=("2015-01-01", "2019-12-31"),
            holdout_range=("2021-01-01", "2022-12-31"),
        )
    assert not out.exists()


def test_freeze_allow_ephemeral_bypasses_guard(tmp_path) -> None:
    fa = _freeze(tmp_path, name="ephemeral-ok")
    assert fa.manifest_path.is_file()


def test_resolve_artifact_dir_under_repo_artifacts() -> None:
    out = resolve_artifact_dir("foo")
    assert out == artifact_root() / "foo"
    assert not str(out.resolve()).startswith("/tmp/")


def test_freeze_without_holdout_masks_has_no_holdout_mask_key(tmp_path) -> None:
    a = _freeze(tmp_path, name="a")
    b = _freeze(tmp_path, name="b")
    assert "holdout_mask" not in a.manifest
    assert a.artifact_sha256() == b.artifact_sha256()


def test_freeze_writes_holdout_mask_and_hashes_it(tmp_path) -> None:
    fa = _freeze(tmp_path, holdout_masks=_holdout_masks())
    ref = fa.manifest["holdout_mask"]
    mask_path = fa.dir / ref["path"]

    assert ref["sha256"] == sha256_file(mask_path)
    assert ref["has_exit"] is True
    assert ref["symbols"] == ["AAA", "BBB"]


def test_freeze_holdout_mask_is_deterministic(tmp_path) -> None:
    a = _freeze(tmp_path, name="a", holdout_masks=_holdout_masks())
    b = _freeze(tmp_path, name="b", holdout_masks=_holdout_masks())

    assert a.manifest["holdout_mask"]["sha256"] == b.manifest["holdout_mask"]["sha256"]
    assert a.artifact_sha256() == b.artifact_sha256()


def test_freeze_holdout_mask_hash_stable_under_reversed_input_order(tmp_path) -> None:
    masks = _holdout_masks()
    reversed_masks = {
        "BBB": (masks["BBB"][0].iloc[::-1], None),
        "AAA": (masks["AAA"][0].iloc[::-1], masks["AAA"][1].iloc[::-1]),
    }

    a = _freeze(tmp_path, name="a", holdout_masks=masks)
    b = _freeze(tmp_path, name="b", holdout_masks=reversed_masks)

    assert a.manifest["holdout_mask"]["sha256"] == b.manifest["holdout_mask"]["sha256"]


def test_freeze_holdout_mask_rejects_na_values(tmp_path) -> None:
    idx = pd.date_range("2024-01-01", periods=2, freq="D", tz="UTC")
    masks = {"AAA": (pd.Series([True, np.nan], index=idx), None)}

    with pytest.raises(ValueError, match="NA"):
        _freeze(tmp_path, holdout_masks=masks)


def test_freeze_holdout_mask_rejects_duplicate_index(tmp_path) -> None:
    ts = pd.Timestamp("2024-01-01", tz="UTC")
    masks = {"AAA": (pd.Series([True, False], index=[ts, ts]), None)}

    with pytest.raises(ValueError, match="duplicate"):
        _freeze(tmp_path, holdout_masks=masks)


def test_freeze_holdout_mask_rejects_exit_index_mismatch(tmp_path) -> None:
    idx = pd.date_range("2024-01-01", periods=3, freq="D", tz="UTC")
    entry = pd.Series([True, False, False], index=idx)
    exit_ = pd.Series(
        [False, True, False],
        index=idx + pd.Timedelta(days=1),
    )

    with pytest.raises(ValueError, match="mismatched"):
        _freeze(tmp_path, holdout_masks={"AAA": (entry, exit_)})


def test_freeze_records_resolved_dir_in_sidecar_not_manifest(tmp_path) -> None:
    fa = _freeze(tmp_path)
    info = json.loads((fa.dir / "freeze_info.json").read_text(encoding="utf-8"))
    resolved = str(fa.dir.resolve())

    assert info["resolved_dir"] == resolved
    assert resolved not in fa.manifest_path.read_text(encoding="utf-8")


def test_attach_holdout_mask_updates_existing_artifact_and_changes_hash(tmp_path) -> None:
    fa = _freeze(tmp_path)
    before_hash = fa.artifact_sha256()

    manifest = attach_holdout_mask(
        fa.manifest_path,
        _holdout_masks(),
        allow_ephemeral=True,
    )
    ref = manifest["holdout_mask"]
    mask_path = fa.dir / ref["path"]

    assert ref["sha256"] == sha256_file(mask_path)
    assert json.loads(fa.manifest_path.read_text(encoding="utf-8"))["holdout_mask"] == ref
    assert fa.artifact_sha256() != before_hash


def test_attach_holdout_mask_rejects_ephemeral_target(tmp_path) -> None:
    fa = _freeze(tmp_path)

    with pytest.raises(ValueError, match="allow_ephemeral|resolve_artifact_dir"):
        attach_holdout_mask(fa.manifest_path, _holdout_masks())
