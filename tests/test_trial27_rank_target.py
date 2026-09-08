"""Trial 27: one dimension changed, and the control must really be a control.

The failure that would void this trial is subtle: the two arms drifting apart in
anything other than the target.  A row the baseline trains on but the challenger
never saw turns the comparison into a mixture of "new objective" and "different
population", and no result could be attributed to either.  The second failure is
the decision rule going soft -- nominating a cell after seeing which one passed,
or letting the paired improvement rescue a NO-GO.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from invest_ml.train import trial27_rank_target as t27
from invest_ml.train.mvp_run import EXPECTED_CELLS, EXPECTED_SEEDS, GATES


def test_it_declares_itself_a_counted_trial() -> None:
    assert t27.SCHEMA == "invest_ml.rank_target/v1"
    assert t27.SCHEMA != "invest_ml.mvp_screen/v1"
    assert t27.TRIAL_COUNT == "26 -> 27"
    assert t27.ARMS == ("baseline", "challenger")


def _cells(challenger_pass: set[str] = frozenset(), baseline_pass: set[str] = frozenset(),
           cagr: float = 0.05, delta: float = 0.0) -> dict:
    out = {"baseline": {}, "challenger": {}}
    for seed in EXPECTED_SEEDS:
        for q, slots in EXPECTED_CELLS:
            key = f"q{int(q * 100)}_s{slots}_seed{seed}"
            out["baseline"][key] = {
                "result": {"cagr": cagr, "max_drawdown": -0.1},
                "result_at_stress_fee": {"cagr": cagr - 0.02, "max_drawdown": -0.1},
                "clears_all_gates": key in baseline_pass,
            }
            out["challenger"][key] = {
                "result": {"cagr": cagr + delta, "max_drawdown": -0.1},
                "result_at_stress_fee": {"cagr": cagr + delta - 0.02, "max_drawdown": -0.1},
                "clears_all_gates": key in challenger_pass,
            }
    return out


def test_go_requires_the_challenger_to_clear_the_unchanged_gates() -> None:
    assert t27.decide(_cells())["go"] is False
    passing = {f"q99_s10_seed{EXPECTED_SEEDS[0]}"}
    decision = t27.decide(_cells(challenger_pass=passing))
    assert decision["go"] is True
    assert decision["cells_clearing_all_gates"] == sorted(passing)


def test_the_gates_are_the_frozen_constants() -> None:
    """A challenger judged against moved goalposts answers nothing."""
    assert t27.decide(_cells())["gates"] == GATES


def test_a_baseline_that_passes_does_not_make_it_a_go() -> None:
    """The control cannot promote; only the challenger's own cells decide."""
    decision = t27.decide(_cells(baseline_pass={f"q99_s10_seed{EXPECTED_SEEDS[0]}"}))
    assert decision["go"] is False
    assert decision["baseline_cells_clearing_all_gates"]


def test_a_large_paired_improvement_cannot_rescue_a_no_go() -> None:
    """The pre-registration's sharpest line: DELTA_CAGR is disclosure, not a gate."""
    cells = _cells(delta=5.0)
    paired = t27.paired_deltas(cells)
    assert paired["DELTA_CAGR"]["median"] == pytest.approx(5.0)
    assert t27.decide(cells)["go"] is False


def test_delta_is_averaged_over_cells_then_medianed_over_seeds() -> None:
    """Averaged, not maximised: the best cell must not stand in for the seed.

    Taking the best of the four would let one lucky (q, slots) combination
    represent the whole seed, which is nomination-after-the-fact wearing an
    aggregation's clothes.
    """
    cells = _cells(cagr=0.05)
    # Every seed gets exactly one spectacular cell out of four.
    for seed in EXPECTED_SEEDS:
        cells["challenger"][f"q99_s10_seed{seed}"]["result"]["cagr"] = 4.05
    paired = t27.paired_deltas(cells)
    # Mean over four cells: (4.0 + 0 + 0 + 0) / 4 == 1.0 for every seed.
    assert paired["DELTA_CAGR"]["median"] == pytest.approx(1.0)
    assert all(v == pytest.approx(1.0) for v in paired["DELTA_CAGR"]["per_seed"])


def test_the_stress_and_drawdown_companions_are_reported() -> None:
    paired = t27.paired_deltas(_cells())
    assert "DELTA_STRESS_CAGR" in paired
    assert "DELTA_MAX_DRAWDOWN" in paired


def _panel(symbols: list[str], periods: int) -> pd.DataFrame:
    dates = pd.date_range("2015-01-05", periods=periods, freq="B", tz="UTC")
    idx = pd.MultiIndex.from_product([dates, symbols], names=["date", "symbol"])
    return pd.DataFrame(
        {"close": np.linspace(10.0, 20.0, len(idx))}, index=idx
    ).sort_index()


class _Ctx:
    def __init__(self, joined, panel, mask, columns):
        self.joined = joined
        self.panel = panel
        self.train_mask = mask
        self.feature_columns = columns


def _ctx(periods: int = 12, symbols=("A", "B", "C")) -> _Ctx:
    panel = _panel(list(symbols), periods)
    joined = pd.DataFrame(
        {
            "f0": 1.0,
            "label": np.tile([1.0, -1.0, 1.0], len(panel) // 3 + 1)[: len(panel)],
            "exit_offset": 1.0,
        },
        index=panel.index,
    )
    return _Ctx(joined, panel, np.ones(len(joined), dtype=bool), ["f0"])


def _descriptor(symbols, years) -> dict:
    return {"membership": {str(y): list(symbols) for y in years}}


def test_rows_without_a_rank_are_dropped_from_both_arms() -> None:
    """A control trained on a different population is not a control.

    Rows that cannot be ranked -- no next bar, out of the tier, unresolvable --
    must leave the baseline's training set too, or the comparison mixes "new
    target" with "different rows".
    """
    ctx = _ctx()
    closes = ctx.panel["close"].unstack("symbol")
    shared = t27.shared_targets(ctx, _descriptor(["A", "B", "C"], [2015]), closes)

    base_idx = shared["targets"]["baseline"].index
    chal_idx = shared["targets"]["challenger"].index
    assert base_idx.equals(chal_idx)
    assert shared["rows"] == len(base_idx)
    assert shared["dropped_from_train"] > 0, "the tail cannot be ranked and must drop"


def test_a_symbol_outside_its_tier_year_earns_no_rank() -> None:
    ctx = _ctx()
    closes = ctx.panel["close"].unstack("symbol")
    two = t27.shared_targets(ctx, _descriptor(["A", "B"], [2015]), closes)
    all_three = t27.shared_targets(ctx, _descriptor(["A", "B", "C"], [2015]), closes)
    assert two["rows"] < all_three["rows"]


def test_a_day_with_one_candidate_is_excluded() -> None:
    """Its only row is simultaneously the best and the worst available."""
    ctx = _ctx()
    closes = ctx.panel["close"].unstack("symbol")
    # Only one symbol is ever in the tier, so every day offers a single candidate.
    with pytest.raises(t27.Trial27Error, match="two or more candidates"):
        t27.shared_targets(ctx, _descriptor(["A"], [2015]), closes)


def test_the_two_targets_differ_but_the_rows_do_not() -> None:
    ctx = _ctx()
    closes = ctx.panel["close"].unstack("symbol")
    shared = t27.shared_targets(ctx, _descriptor(["A", "B", "C"], [2015]), closes)

    base = shared["targets"]["baseline"]
    chal = shared["targets"]["challenger"]
    assert set(base.unique()) <= {0, 1}
    assert set(chal.unique()) <= {0, 1}
    assert not base.equals(chal), "the arms must actually be training on different targets"


def test_the_row_mask_digest_covers_the_shared_rows() -> None:
    ctx = _ctx()
    closes = ctx.panel["close"].unstack("symbol")
    a = t27.shared_targets(ctx, _descriptor(["A", "B", "C"], [2015]), closes)
    b = t27.shared_targets(ctx, _descriptor(["A", "B"], [2015]), closes)
    assert a["row_mask_sha256"] != b["row_mask_sha256"]


def test_fit_arm_changes_only_the_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """Same design matrix, same rows, same seed -- only ``y`` may differ."""
    ctx = _ctx()
    closes = ctx.panel["close"].unstack("symbol")
    shared = t27.shared_targets(ctx, _descriptor(["A", "B", "C"], [2015]), closes)

    seen = []

    class _Model:
        def predict_proba(self, x):
            return np.column_stack([np.zeros(len(x)), np.full(len(x), 0.5)])

    def _fake_fit(x, y, mask, seed):
        seen.append({"columns": list(x.columns), "rows": int(mask.sum()),
                     "seed": seed, "y": tuple(y[mask])})
        return _Model()

    monkeypatch.setattr(t27, "_fit_predict", _fake_fit)
    monkeypatch.setattr(t27, "replace", lambda c, **k: c)

    t27.fit_arm(ctx, shared, "baseline", 3)
    t27.fit_arm(ctx, shared, "challenger", 3)

    assert seen[0]["columns"] == seen[1]["columns"]
    assert seen[0]["rows"] == seen[1]["rows"]
    assert seen[0]["seed"] == seen[1]["seed"] == 3
    assert seen[0]["y"] != seen[1]["y"], "only the target may differ"


def test_the_allocation_disclosure_cannot_move_the_decision() -> None:
    """It is disclosure-only by construction: ``decide`` never reads it."""
    import inspect

    source = inspect.getsource(t27.decide)
    for forbidden in ("allocation", "D_fill", "U_filled", "spearman"):
        assert forbidden not in source


def test_the_disclosure_ranks_against_the_days_whole_choice_set() -> None:
    """Ranking inside the offered set would only say which of the model's own
    picks was best, which is a different and much easier question."""
    import inspect

    source = inspect.getsource(t27.allocation_disclosure)
    assert "official_eligible" in source
    assert "daily_percentile" in source


def test_the_disclosure_reports_the_score_rank_correlation() -> None:
    """Without it a positive D_fill is only allocation-associated and cannot be
    credited to the score."""
    import inspect

    assert "score_vs_outcome_rank_spearman" in inspect.getsource(t27.allocation_disclosure)
