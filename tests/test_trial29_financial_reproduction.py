"""Trial 29 must be the disclosed, exact successor to failed Trial 28."""

from __future__ import annotations

from invest_ml.train import trial29_financial_reproduction as reproduction


def test_trial29_metadata_discloses_prior_result_exposure() -> None:
    assert reproduction.TRIAL_ID == "financial-levels-trial29-reproduction"
    assert reproduction.TRIAL_COUNT == "28 -> 29"
    assert reproduction.ORIGINAL_TRIAL_ID == "financial-levels-trial28"
    assert reproduction.BUNDLE_RELATIVE.name == reproduction.TRIAL_ID


def test_substantive_identity_comparison_ignores_only_trial_metadata() -> None:
    original = {
        "trial_id": "financial-levels-trial28",
        "feature_spec_id": "fixed",
        "seeds": [1, 2, 3, 4, 5],
    }
    successor = {
        **original,
        "trial_id": reproduction.TRIAL_ID,
        "reproduction": {"independent_confirmation": False},
        "preregistration_sha256": "a" * 64,
    }

    assert reproduction._without_trial_metadata(original) == (
        reproduction._without_trial_metadata(successor)
    )
