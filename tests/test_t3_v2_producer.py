"""Outcome-free offered-score producer tests."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_ml.train import t3_v2_candidate as candidate
from invest_ml.train import t3_v2_producer as producer


class _Model:
    def __init__(self, values: list[float]) -> None:
        self.values = np.asarray(values, dtype=float)

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        return self.values[: len(frame)]


def _policy(score: float = 0.9) -> candidate.CompositePolicy:
    return candidate.CompositePolicy(
        root_sha256="a" * 64,
        bundle_path=Path("bundle"),
        bundle_manifest_sha256="b" * 64,
        file_sha256={"x": "c" * 64},
        feature_order=candidate.EXPECTED_FEATURES,
        model_order=tuple(f"model-seed{n}.txt" for n in range(1, 6)),
        threshold=0.5,
        missing_policy="price_complete_financial_native_nan/v1",
        eligibility_set_sha256="d" * 64,
        universe_members_sha256="e" * 64,
        models=tuple(_Model([score]) for _ in range(5)),
    )


def _inputs():
    dates = pd.date_range("2025-01-02", periods=3, tz="UTC")
    feature_index = pd.MultiIndex.from_tuples(
        [(dates[0], "A")], names=["date", "symbol"]
    )
    values = np.ones((1, 16), dtype=float)
    values[0, 11:] = np.nan
    features = pd.DataFrame(
        values, index=feature_index, columns=candidate.EXPECTED_FEATURES
    )
    market_index = pd.MultiIndex.from_product(
        [dates, ["A", "B"]], names=["date", "symbol"]
    )
    market = pd.DataFrame(
        {name: 100.0 for name in ("open", "high", "low", "close")},
        index=market_index,
    )
    kwargs = {
        "membership": {2025: ["A"]},
        "decision_start": "2025-01-02",
        "decision_end": "2025-01-02",
        "feature_sha256": "1" * 64,
        "source_sha256": "2" * 64,
        "universe_sha256": "3" * 64,
        "calendar_sha256": "4" * 64,
    }
    return features, market, kwargs


def test_producer_source_has_no_label_or_portfolio_calls() -> None:
    producer.validate_producer_source()
    source = Path(producer.__file__).read_text(encoding="utf-8")
    assert "from invest_ml.feature.labels import" not in source
    assert "from invest_ml.train.portfolio import" not in source


def test_causal_score_row_and_future_injection_are_byte_stable() -> None:
    features, market, kwargs = _inputs()
    first = producer.produce_offered_scores(
        _policy(), features, market, **kwargs
    )
    assert first.loc[0, "decision_time"] == pd.Timestamp("2025-01-02", tz="UTC")
    assert first.loc[0, "execution_time"] == pd.Timestamp("2025-01-03", tz="UTC")
    assert first.loc[0, "symbol"] == "A"
    assert first.loc[0, "score"] == pytest.approx(0.9)

    future = pd.MultiIndex.from_tuples(
        [(pd.Timestamp("2030-01-01", tz="UTC"), "A")],
        names=["date", "symbol"],
    )
    extended = pd.concat([
        market,
        pd.DataFrame(
            {name: [999.0] for name in ("open", "high", "low", "close")},
            index=future,
        ),
    ])
    second = producer.produce_offered_scores(
        _policy(), features, extended, **kwargs
    )
    assert producer.canonical_rows(first) == producer.canonical_rows(second)
    assert producer.payload_sha256(first) == producer.payload_sha256(second)


def test_membership_intersection_never_backfills() -> None:
    ranked = {2025: [f"S{number:03d}" for number in range(1, 501)]}
    eligible = {f"S{number:03d}" for number in range(151, 451) if number != 200}
    membership, exclusions = producer.derive_membership(ranked, eligible)
    assert len(membership[2025]) == 299
    assert "S200" not in membership[2025]
    assert "S451" not in membership[2025]
    assert exclusions == [{
        "year": 2025,
        "symbol": "S200",
        "reason": "outside_frozen_eligibility",
    }]


def test_missing_execution_and_nonfinite_score_fail_closed() -> None:
    features, market, kwargs = _inputs()
    decision_only = market.loc[
        market.index.get_level_values("date") == pd.Timestamp("2025-01-02", tz="UTC")
    ]
    with pytest.raises(producer.T3V2ProducerError, match="missing execution bar"):
        producer.produce_offered_scores(
            _policy(), features, decision_only, **kwargs
        )

    bad = _policy(score=float("nan"))
    with pytest.raises(candidate.T3V2CandidateError, match="prediction"):
        producer.produce_offered_scores(bad, features, market, **kwargs)


def test_payload_schema_rejects_duplicate_and_mutation() -> None:
    features, market, kwargs = _inputs()
    frame = producer.produce_offered_scores(_policy(), features, market, **kwargs)
    producer.validate_offered_scores(frame)
    manifest = producer.build_payload_manifest(
        frame, candidate_sha256="a" * 64, producer_commit="b" * 40
    )
    assert manifest["row_count"] == 1
    assert manifest["outcome_fields_present"] is False

    duplicate = pd.concat([frame, frame], ignore_index=True)
    with pytest.raises(producer.T3V2ProducerError, match="duplicate"):
        producer.validate_offered_scores(duplicate)
    nonfinite = frame.copy()
    nonfinite.loc[0, "score"] = np.nan
    with pytest.raises(producer.T3V2ProducerError, match="finite"):
        producer.validate_offered_scores(nonfinite)
