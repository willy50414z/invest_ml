"""The mechanism probe: paired rows, and no verdict vocabulary on the way out.

Two things can quietly destroy this probe.  The arms can stop sharing rows, in
which case the difference it reports is partly a censoring artefact; and its
output can acquire the shape of a verdict, in which case someone downstream
reads a burned-window diagnostic as a result.  Both are tested here against the
mutation, not against the happy path.
"""

from __future__ import annotations

import json

import pandas as pd
import pytest

from invest_ml.feature.build import default_feature_spec
from invest_ml.feature.enriched import price_chip_feature_spec
from invest_ml.train import price_chip_mechanism_probe as probe
from invest_ml.train.mvp_run import EXPECTED_CELLS


def test_probe_declares_itself_unpromotable() -> None:
    """The charter's machine-readable half.  Loosening it needs a test change."""
    assert probe.SCHEMA == "invest_ml.mechanism_probe/v1"
    assert probe.SCHEMA != "invest_ml.mvp_screen/v1"
    assert probe.PROBE_SEED == 7


def test_price_block_of_price_chip_is_exactly_the_price_only_spec() -> None:
    """The whole reason the two arms can share one row set.

    ``build_shared_rows`` builds the 18-column matrix once and hands the
    price-only arm the same rows restricted to 11 columns.  That is a subset
    only while ``price_chip_feature_spec()`` starts with ``default_feature_spec()``
    -- if the specs ever drift, the "shared" rows stop being the rows either arm
    would have had, and the pairing is a fiction.
    """
    price = [f.name for f in default_feature_spec().features]
    chip = [f.name for f in price_chip_feature_spec().features]
    assert chip[: len(price)] == price


def test_shared_rows_refuse_a_price_spec_that_is_not_a_subset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The drift above must stop the run, not silently repartition the rows."""
    monkeypatch.setattr(
        probe,
        "default_feature_spec",
        lambda: type("S", (), {"features": (type("F", (), {"name": "not_built"})(),)})(),
    )
    monkeypatch.setattr(probe, "union_members", lambda descriptor: ["2330"])
    monkeypatch.setattr(probe, "build_panel", lambda *a, **k: _panel())
    monkeypatch.setattr(probe, "build_features", lambda panel, spec: _features(panel))
    monkeypatch.setattr(probe, "make_labels", lambda panel, **k: _labels(panel))

    with pytest.raises(probe.ProbeError, match="no longer share a price block"):
        probe.build_shared_rows({"tier": "mid_small"})


def _index() -> pd.MultiIndex:
    dates = pd.date_range("2015-01-05", periods=6, freq="D")
    return pd.MultiIndex.from_product([dates, ["2330"]], names=["date", "symbol"])


def _panel() -> pd.DataFrame:
    idx = _index()
    return pd.DataFrame({"close": range(1, len(idx) + 1)}, index=idx)


def _features(panel: pd.DataFrame) -> pd.DataFrame:
    names = [f.name for f in price_chip_feature_spec().features]
    return pd.DataFrame({n: 1.0 for n in names}, index=panel.index)


def _labels(panel: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {"label": 1.0, "exit_offset": 1.0}, index=panel.index
    )


def test_row_mask_distinguishes_a_dropped_row() -> None:
    """A fingerprint that missed one row would let an unpaired arm through."""
    idx = _index()
    assert probe._row_mask_sha256(idx) != probe._row_mask_sha256(idx[:-1])


def test_row_mask_distinguishes_a_different_symbol() -> None:
    dates = pd.date_range("2015-01-05", periods=3, freq="D")
    a = pd.MultiIndex.from_product([dates, ["2330"]], names=["date", "symbol"])
    b = pd.MultiIndex.from_product([dates, ["2317"]], names=["date", "symbol"])
    assert probe._row_mask_sha256(a) != probe._row_mask_sha256(b)


def test_run_refuses_arms_that_were_not_fitted_on_the_shared_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The pairing is checked against the matrix the model saw, not assumed.

    With 2023's q99 cells carrying under thirty trades, a selective row
    difference far below any tolerance can flip the tail on its own -- so an arm
    whose design matrix does not hash to the shared set must stop the run, well
    before any difference is computed and seen.
    """
    monkeypatch.setattr(probe, "build_descriptor", lambda tier, **k: {"tier": "mid_small"})
    monkeypatch.setattr(
        probe,
        "build_shared_rows",
        lambda descriptor, **k: {
            "joined": pd.DataFrame(index=_index()),
            "row_mask_sha256": "a" * 64,
            "columns": {"price_only": [], "price_chip": []},
        },
    )
    monkeypatch.setattr(probe, "arm_context", lambda shared, arm, *, seed: (None, "b" * 64))

    with pytest.raises(probe.ProbeError, match="not paired"):
        probe.run_probe()


def test_summary_drops_the_verdict_apparatus() -> None:
    """``screen_config`` computes gates and a pass bit; a diagnostic may not carry them."""
    record = {
        "result": {"win_rate": 0.4, "trades": 30, "cagr": 0.05, "max_drawdown": -0.1},
        "threshold_value": 0.7,
        "funnel": {"filled": 30},
        "gates": {"cagr_at_least": {"pass": False}},
        "pass": False,
        "by_year": {"2023": {"win_rate": 0.3, "trades": 12, "entries": 14}},
    }
    summary = probe._summarise(record)

    assert "gates" not in summary
    assert "pass" not in summary
    # CAGR and drawdown are performance claims; the probe answers a direction
    # question and is not allowed to quote them.
    assert "cagr" not in summary
    assert "max_drawdown" not in summary
    assert summary["win_rate"] == 0.4
    assert summary["by_year"]["2023"]["entries"] == 14


def test_writing_is_refused_when_a_verdict_field_survives_at_any_depth() -> None:
    """The last line of defence, and the one that has to hold under editing.

    ``_summarise`` is what strips these today.  If a later change routes a raw
    record through -- or adds a helpfully-named ``pass`` -- the run must fail
    rather than publish a diagnostic wearing verdict clothes.
    """
    payload = {"schema": probe.SCHEMA, "arms": {"price_chip": {"cells": {"q99_s10": {"pass": True}}}}}
    with pytest.raises(probe.ProbeError, match=r"arms\.price_chip\.cells\.q99_s10\.pass"):
        probe._assert_clean(payload)


@pytest.mark.parametrize("field", ["verdict", "gates", "P1"])
def test_writing_is_refused_for_every_verdict_word(field: str) -> None:
    with pytest.raises(probe.ProbeError):
        probe._assert_clean({"arms": [{field: "anything"}]})


def test_a_clean_payload_passes() -> None:
    probe._assert_clean({"schema": probe.SCHEMA, "arms": {"price_only": {"cells": {}}}})


def _cells(win: float | None, *, year_win: float | None = 0.4) -> dict:
    return {
        probe._cell_key(q, s): {
            "win_rate": (win if (q, s) == (0.99, 10) else 0.30),
            "by_year": {"2023": {"win_rate": year_win}},
        }
        for q, s in EXPECTED_CELLS
    }


def test_a_cell_with_no_trades_makes_the_effect_undefined_not_zero() -> None:
    """A book that never traded has no win rate, so the effect it feeds has no value.

    Reporting 0.0 here would read as "the threshold made no difference", which is
    a finding.  "Undefined" is the honest answer and the one that stops a reader
    from averaging it into something.
    """
    effects = probe._main_effects(_cells(None), ["2023"])
    assert isinstance(effects["full"], dict)
    assert "undefined" in effects["full"]
    assert isinstance(effects["2023"], float)


def test_effects_are_reported_per_year_and_overall() -> None:
    effects = probe._main_effects(_cells(0.50, year_win=0.40), ["2023"])
    assert effects["full"] == pytest.approx(10.0)
    assert effects["2023"] == pytest.approx(0.0)


def test_paired_difference_refuses_to_subtract_an_undefined_side() -> None:
    arms = {
        "price_chip": {"main_effect_pp": {"full": 3.0, "2023": {"undefined": "no trades"}}},
        "price_only": {"main_effect_pp": {"full": -8.05, "2023": -8.05}},
    }
    diff = probe._paired_difference(arms, ["full", "2023"])
    assert diff["full"] == pytest.approx(11.05)
    assert "undefined" in diff["2023"]


def test_output_is_json_serialisable_with_the_charter_named() -> None:
    """The link back to the contract has to survive into the artefact itself."""
    assert probe.CHARTER.endswith("price-chip-mechanism-probe-charter.md")
    json.dumps({"charter": probe.CHARTER})
