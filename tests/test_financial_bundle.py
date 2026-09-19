"""Candidate bytes must be hash-bound and replayable before completion."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_ml.train import financial_bundle as bundle


class _Predictor:
    def __init__(self, values):
        self.values = np.asarray(values, dtype=float)

    def predict(self, _features):
        return self.values


def _writer(model, path: Path) -> None:
    path.write_text(json.dumps(model), encoding="utf-8")


def _loader(path: Path):
    return _Predictor(json.loads(path.read_text(encoding="utf-8")))


def _build(tmp_path: Path):
    models = [[seed / 10, (seed + 1) / 10] for seed in range(1, 6)]
    decision = {"decision": "screen_pass_not_verdict", "result": {"x": 1}}
    return bundle.build_bundle(
        repo_root=tmp_path,
        models=models,
        threshold=0.91,
        feature_spec={"features": ["x"], "shift": 1},
        config={"seeds": [1, 2, 3, 4, 5]},
        data_manifest={"sha256": "data"},
        source_manifest={"sha256": "source"},
        universe_manifest={"sha256": "universe"},
        decision_payload=decision,
        model_writer=_writer,
    )


def test_bundle_hashes_every_payload_and_binds_decision(tmp_path: Path) -> None:
    path, manifest = _build(tmp_path)

    verified = bundle.verify_bundle(path)

    assert verified == manifest
    assert manifest["trial_id"] == "financial-levels-trial28"
    assert manifest["candidate_freeze_only"] is True
    assert manifest["decision_payload_sha256"] == bundle.json_sha256(
        {"decision": "screen_pass_not_verdict", "result": {"x": 1}}
    )
    bundle.replay_bundle(
        path,
        pd.DataFrame({"x": [1.0, 2.0]}),
        np.array([0.3, 0.4]),
        loader=_loader,
    )


def test_replay_mismatch_and_byte_tampering_fail_closed(tmp_path: Path) -> None:
    path, manifest = _build(tmp_path)
    with pytest.raises(bundle.FinancialBundleError, match="differs"):
        bundle.replay_bundle(
            path,
            pd.DataFrame({"x": [1.0, 2.0]}),
            np.array([0.1, 0.2]),
            loader=_loader,
        )

    (path / "threshold.json").write_text("{}", encoding="utf-8")
    with pytest.raises(bundle.FinancialBundleError, match="hash mismatch"):
        bundle.verify_bundle(path)
    assert len([name for name in manifest["files"] if name.startswith("model-")]) == 5
    assert "bundle-manifest.json" not in manifest["files"]


def test_bundle_replays_same_arithmetic_ensemble(tmp_path: Path) -> None:
    path, _ = _build(tmp_path)
    features = pd.DataFrame({"x": [1.0, 2.0]})

    bundle.replay_bundle(path, features, np.array([0.3, 0.4]), loader=_loader)


def test_tampered_bundle_fails_closed(tmp_path: Path) -> None:
    path, _ = _build(tmp_path)
    (path / "model-seed3.txt").write_text("[]", encoding="utf-8")

    with pytest.raises(bundle.FinancialBundleError, match="hash mismatch"):
        bundle.verify_bundle(path)


def test_existing_bundle_is_never_overwritten(tmp_path: Path) -> None:
    _build(tmp_path)

    with pytest.raises(bundle.FinancialBundleError, match="already exists"):
        _build(tmp_path)


def test_staging_is_published_only_after_explicit_finalize(tmp_path: Path) -> None:
    models = [[seed / 10, (seed + 1) / 10] for seed in range(1, 6)]
    staging, _ = bundle.build_bundle(
        repo_root=tmp_path,
        models=models,
        threshold=0.91,
        feature_spec={"features": ["x"], "shift": 1},
        config={"seeds": [1, 2, 3, 4, 5]},
        data_manifest={"sha256": "data"},
        source_manifest={"sha256": "source"},
        universe_manifest={"sha256": "universe"},
        decision_payload={"decision": "screen_pass_not_verdict"},
        model_writer=_writer,
        publish=False,
    )

    assert staging.name.startswith(".financial-levels-trial28-")
    assert not (tmp_path / bundle.BUNDLE_RELATIVE).exists()
    final = bundle.finalize_bundle(staging, repo_root=tmp_path)
    assert final == tmp_path / bundle.BUNDLE_RELATIVE
    bundle.verify_bundle(final)


def test_trial29_bundle_uses_an_isolated_identity_and_path(tmp_path: Path) -> None:
    trial_id = "financial-levels-trial29-reproduction"
    relative = Path("notes/mvp-artifacts") / trial_id
    models = [[seed / 10, (seed + 1) / 10] for seed in range(1, 6)]

    staging, manifest = bundle.build_bundle(
        repo_root=tmp_path,
        models=models,
        threshold=0.91,
        feature_spec={"features": ["x"], "shift": 1},
        config={"seeds": [1, 2, 3, 4, 5]},
        data_manifest={"sha256": "data"},
        source_manifest={"sha256": "source"},
        universe_manifest={"sha256": "universe"},
        decision_payload={"decision": "screen_pass_not_verdict"},
        model_writer=_writer,
        publish=False,
        trial_id=trial_id,
        bundle_relative=relative,
    )

    assert staging.name.startswith(f".{trial_id}-")
    assert manifest["trial_id"] == trial_id
    with pytest.raises(bundle.FinancialBundleError, match="identity mismatch"):
        bundle.verify_bundle(staging)
    bundle.verify_bundle(staging, trial_id=trial_id)
    final = bundle.finalize_bundle(
        staging,
        repo_root=tmp_path,
        trial_id=trial_id,
        bundle_relative=relative,
    )
    assert final == tmp_path / relative
