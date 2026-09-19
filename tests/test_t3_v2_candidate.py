"""Frozen composite candidate and coordinator contract tests."""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_ml.adjudicate.portfolio_contract import PINNED_JUDGE_COMMIT
from invest_ml.train import t3_v2_candidate as candidate
from invest_ml.train.financial_bundle import sha256_file


class _Model:
    def __init__(self, value: float) -> None:
        self.value = value

    def predict(self, features: pd.DataFrame) -> np.ndarray:
        return np.full(len(features), self.value)


def _policy() -> candidate.CompositePolicy:
    return candidate.CompositePolicy(
        root_sha256="a" * 64,
        bundle_path=Path("bundle"),
        bundle_manifest_sha256="b" * 64,
        file_sha256={"model-seed1.txt": "c" * 64},
        feature_order=candidate.EXPECTED_FEATURES,
        model_order=tuple(f"model-seed{seed}.txt" for seed in range(1, 6)),
        threshold=0.4984018225671295,
        missing_policy="price_complete_financial_native_nan/v1",
        eligibility_set_sha256="d" * 64,
        universe_members_sha256="e" * 64,
        models=tuple(_Model(value) for value in (0.1, 0.2, 0.3, 0.4, 0.5)),
    )


def test_live_bundle_loads_exact_committed_policy_without_refit() -> None:
    policy = candidate.load_composite_policy()
    assert policy.model_order == tuple(
        f"model-seed{seed}.txt" for seed in range(1, 6)
    )
    assert policy.feature_order == candidate.EXPECTED_FEATURES
    assert policy.threshold == 0.4984018225671295
    assert policy.missing_policy == "price_complete_financial_native_nan/v1"
    assert len(policy.models) == 5
    assert len(policy.root_sha256) == 64


def test_score_is_arithmetic_mean_and_preserves_native_financial_nan() -> None:
    policy = _policy()
    values = np.ones((2, 16), dtype=float)
    values[0, 11:] = np.nan
    frame = pd.DataFrame(values, columns=candidate.EXPECTED_FEATURES)
    assert policy.score(frame).tolist() == pytest.approx([0.3, 0.3])

    reordered = frame[list(reversed(frame.columns))]
    with pytest.raises(candidate.T3V2CandidateError, match="feature order"):
        policy.score(reordered)
    frame.iloc[0, 0] = np.nan
    with pytest.raises(candidate.T3V2CandidateError, match="price features"):
        policy.score(frame)


def test_numeric_threshold_is_frozen() -> None:
    policy = _policy()
    values = [policy.threshold - 1e-12, policy.threshold, policy.threshold + 1e-12]
    assert policy.offered(values).tolist() == [False, True, True]


def test_candidate_artifact_closes_judge_family_and_window_contracts() -> None:
    artifact = candidate.build_candidate_artifact(
        _policy(), producer_commit="f" * 40
    )
    candidate.validate_candidate_artifact(artifact)
    assert artifact["judge"]["commit"] == PINNED_JUDGE_COMMIT
    assert artifact["family_contract"]["lineage"] == candidate.FAMILY_LINEAGE
    assert artifact["outcome_accessed"] is False

    changed = json.loads(json.dumps(artifact))
    changed["judge"]["commit"] = "0" * 40
    changed["sha256"] = candidate.canonical_sha256(
        {key: value for key, value in changed.items() if key != "sha256"}
    )
    with pytest.raises(candidate.T3V2CandidateError, match="judge commit"):
        candidate.validate_candidate_artifact(changed)


def test_declared_file_validator_rejects_missing_undeclared_hash_and_symlink(
    tmp_path: Path,
) -> None:
    one = tmp_path / "one.txt"
    one.write_text("one\n", encoding="utf-8")
    declared = {"one.txt": sha256_file(one)}
    candidate.verify_declared_files(tmp_path, declared)

    extra = tmp_path / "extra.txt"
    extra.write_text("extra\n", encoding="utf-8")
    with pytest.raises(candidate.T3V2CandidateError, match="exact-set"):
        candidate.verify_declared_files(tmp_path, declared)
    extra.unlink()

    one.write_text("changed\n", encoding="utf-8")
    with pytest.raises(candidate.T3V2CandidateError, match="hash mismatch"):
        candidate.verify_declared_files(tmp_path, declared)
    one.unlink()
    os.symlink("missing-target", one)
    with pytest.raises(candidate.T3V2CandidateError, match="not regular"):
        candidate.verify_declared_files(tmp_path, declared)


def test_coordinator_lock_rejects_a_second_writer(tmp_path: Path) -> None:
    path = tmp_path / "coordinator.lock"
    with candidate.CoordinatorLock(path):
        with pytest.raises(candidate.T3V2CandidateError, match="already active"):
            with candidate.CoordinatorLock(path):
                raise AssertionError("unreachable")
    with candidate.CoordinatorLock(path):
        pass
