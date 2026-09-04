"""Step-2 driver: the universe it trades must be provably the recovered one."""

from __future__ import annotations

import pytest

from invest_ml.feature.pit_universe import Tier
from invest_ml.train import mvp_step2
from invest_ml.train.mvp_run import EXPECTED_CELLS, EXPECTED_SEEDS, MvpRunError


def test_tier_bounds_are_the_ones_recovered_by_hash() -> None:
    """Written down because they were nearly lost.

    Step 1's bounds lived only in a scratch snippet; recovering them took a
    parameter search against a surviving record's ``members_sha256``.  Pinning
    them here means the next person reads them instead of brute-forcing them.
    """
    assert mvp_step2.TIERS["large"] == Tier("large", 1, 150)
    assert mvp_step2.TIERS["mid_small"] == Tier("mid_small", 151, 450)
    assert mvp_step2.TIER_MIN_BARS == 60
    assert mvp_step2.TIER_SOURCES == ("price", "chip")
    assert mvp_step2.TIER_YEARS == tuple(range(2015, 2024))


def test_windows_and_label_match_the_pre_registration() -> None:
    assert mvp_step2.TRAIN.as_dict() == {"start": "2015-01-01", "end": "2020-12-31"}
    assert mvp_step2.SELECT.as_dict() == {"start": "2021-01-01", "end": "2021-12-31"}
    assert mvp_step2.EVALUATE.as_dict() == {"start": "2022-02-01", "end": "2023-12-31"}
    assert mvp_step2.LABEL == {"horizon": 20, "tp": 0.10, "sl": 0.05}
    assert mvp_step2.FEE == 0.005


def test_discovery_seed_is_not_one_of_the_pre_registered_seeds() -> None:
    """Finding and confirming on the same draw is not independent evidence."""
    assert mvp_step2.DISCOVERY_SEED not in EXPECTED_SEEDS


def test_descriptor_is_refused_when_it_is_not_the_universe_step_1_traded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The guard that makes a silent universe swap impossible.

    Changing any ranking parameter changes which names are traded, and a
    corrected run on a different universe cannot be compared with the step-1
    result it is meant to replace -- but the numbers would look perfectly
    reasonable.  So the hash decides, not the reader.
    """
    monkeypatch.setattr(mvp_step2, "annual_turnover", lambda *a, **k: object())
    monkeypatch.setattr(mvp_step2, "eligible_symbols", lambda *a, **k: ["A"])
    monkeypatch.setattr(
        mvp_step2,
        "build_tier_descriptor",
        lambda *a, **k: {"members_sha256": "f" * 64},
    )

    with pytest.raises(MvpRunError, match="not the one step 1 traded"):
        mvp_step2.build_descriptor(mvp_step2.TIERS["mid_small"])


def test_descriptor_passes_when_the_hash_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good = "4dfeec094a78" + "0" * 52
    monkeypatch.setattr(mvp_step2, "annual_turnover", lambda *a, **k: object())
    monkeypatch.setattr(mvp_step2, "eligible_symbols", lambda *a, **k: ["A"])
    monkeypatch.setattr(
        mvp_step2, "build_tier_descriptor", lambda *a, **k: {"members_sha256": good}
    )

    assert mvp_step2.build_descriptor(mvp_step2.TIERS["mid_small"])["members_sha256"] == good


def test_corrected_step1_runs_the_discovery_seed_and_step2_runs_the_five(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stage flag decides the seeds; nothing downstream may re-choose them."""
    seen = []

    def fake_run_cells(tier, seeds, *, by_year, data_root=None, records_root=None):
        seen.append((tuple(seeds), by_year))
        return []

    monkeypatch.setattr(mvp_step2, "run_cells", fake_run_cells)
    monkeypatch.setattr(mvp_step2, "build_batch_manifest", lambda r: {
        "identity": {}, "observed_cells": 0, "complete": False, "reasons": []
    })
    monkeypatch.setattr(mvp_step2, "evaluate_step2_gates", lambda r: {"complete": True})

    mvp_step2.main(["--stage", "corrected-step1"])
    mvp_step2.main(["--stage", "step2"])

    assert seen[0] == ((mvp_step2.DISCOVERY_SEED,), False)
    assert seen[1] == (tuple(EXPECTED_SEEDS), True)


def test_every_cell_of_the_two_by_two_is_run_per_seed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One fit per seed, four screens off it -- never a subset."""
    calls = []

    monkeypatch.setattr(mvp_step2, "build_descriptor", lambda tier, **k: {"tier": tier.name})
    monkeypatch.setattr(mvp_step2, "prepare_arm", lambda *a, **k: object())
    monkeypatch.setattr(mvp_step2, "write_record", lambda r, root=None: __import__("pathlib").Path("x.json"))

    def fake_screen(ctx, *, threshold_q, slots, fee, arm, by_year):
        calls.append((threshold_q, slots))
        return {"result": {"win_rate": 0.5, "trades": 10}, "config": {"arm": arm}}

    monkeypatch.setattr(mvp_step2, "screen_config", fake_screen)

    mvp_step2.run_cells(mvp_step2.TIERS["mid_small"], [1, 2], by_year=True)

    assert calls == list(EXPECTED_CELLS) * 2
