"""S-3 phase boundary gate for pooled adjudication."""

from __future__ import annotations

import pytest
import pandas as pd

from invest_ml.adjudicate import PhaseBoundaryError, ranges_overlap
from invest_ml.adjudicate import provenance
from invest_ml.adjudicate.run import adjudicate_masks_pooled, run_pooled


SELECT = ("2021-02-01", "2021-12-31")
HOLDOUT = ("2022-02-01", "2023-12-31")


class SpyModel:
    def __init__(self) -> None:
        self.calls = 0

    def signals(self, df: pd.DataFrame):
        self.calls += 1
        return pd.Series(False, index=df.index), None


def _frame() -> pd.DataFrame:
    idx = pd.date_range("2022-06-01", periods=5, tz="UTC")
    return pd.DataFrame(
        {
            "open": [1.0] * len(idx),
            "high": [1.0] * len(idx),
            "low": [1.0] * len(idx),
            "close": [1.0] * len(idx),
            "volume": [1.0] * len(idx),
        },
        index=idx,
    )


def test_ranges_overlap_is_inclusive() -> None:
    assert ranges_overlap(("2021-01-01", "2021-12-31"), ("2021-12-31", "2022-01-01"))
    assert not ranges_overlap(SELECT, HOLDOUT)


def test_phase_boundary_requires_phase() -> None:
    with pytest.raises(PhaseBoundaryError, match="requires phase"):
        adjudicate_masks_pooled(
            {},
            {},
            horizon="21D",
            adjudicate_range=SELECT,
            seed=7,
            mode="dry",
        )


def test_phase_boundary_rejects_invalid_phase() -> None:
    with pytest.raises(PhaseBoundaryError, match="phase must be"):
        provenance.enforce_phase_boundary(
            phase="diagnostic",
            adjudicate_range=SELECT,
            holdout_range=HOLDOUT,
        )


def test_select_phase_requires_holdout_range() -> None:
    with pytest.raises(PhaseBoundaryError, match="requires holdout_range"):
        provenance.enforce_phase_boundary(
            phase="select",
            adjudicate_range=SELECT,
            holdout_range=None,
        )


def test_select_phase_rejects_range_overlapping_holdout() -> None:
    with pytest.raises(PhaseBoundaryError, match="cannot overlap"):
        provenance.enforce_phase_boundary(
            phase="select",
            adjudicate_range=("2022-06-01", "2022-12-31"),
            holdout_range=HOLDOUT,
        )


def test_run_pooled_phase_gate_runs_before_model_signals_and_artifact_write(
    tmp_path,
) -> None:
    model = SpyModel()
    artifact_path = tmp_path / "artifact.json"
    artifact_path.write_text("not touched", encoding="utf-8")
    before = artifact_path.read_text(encoding="utf-8")

    with pytest.raises(PhaseBoundaryError, match="cannot overlap"):
        run_pooled(
            model,
            {"AAA": _frame()},
            horizon="21D",
            adjudicate_range=("2022-06-01", "2022-12-31"),
            seed=7,
            mode="dry",
            phase="select",
            holdout_range=HOLDOUT,
            model_artifact_path=artifact_path,
            is_new_finalist_holdout=True,
            allow_ephemeral=True,
        )

    assert model.calls == 0
    assert artifact_path.read_text(encoding="utf-8") == before


def test_holdout_phase_accepts_holdout_range() -> None:
    provenance.enforce_phase_boundary(
        phase="holdout",
        adjudicate_range=HOLDOUT,
        holdout_range=HOLDOUT,
    )
