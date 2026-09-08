"""MVP screen: retention contract, pre-registered gates, not-a-verdict."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_ml.train import mvp_run
from invest_ml.train.mvp_run import GATES, Window, write_record

COMPACT_UTC = re.compile(r"\A\d{8}T\d{6}Z\Z")
EXPANDED_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T")


def _record(**overrides):
    base = {
        "schema": "invest_ml.mvp_screen/v1",
        "not_a_verdict": True,
        "created_at": "20260903T120000Z",
        "code": {"sha": "0" * 40, "dirty": False},
        "data": {"sha256": "a" * 64, "rows": 10, "columns": 3, "symbols": 2},
        "config": {"arm": "large_q95_s20", "slots": 20},
        "config_sha256_8": "deadbeef",
        "result": {"cagr": 0.01},
        "gates": {},
        "pass": False,
    }
    base.update(overrides)
    return base


def test_gates_are_the_pre_registered_values() -> None:
    """Pinned so a disappointing run cannot be rescued by moving the bar."""
    assert GATES == {"min_cagr": 0.10, "max_drawdown": -0.20, "stress_fee": 0.010}


def test_window_serialises_as_a_structured_pair_not_a_range_string() -> None:
    """A "a~b" string becomes an unclassified candidate in holdout_audit."""
    window = Window("2022-02-01", "2023-12-31")

    assert window.as_dict() == {"start": "2022-02-01", "end": "2023-12-31"}
    assert "~" not in json.dumps(window.as_dict())


def test_record_carries_everything_needed_to_replay_it(tmp_path: Path) -> None:
    path = write_record(_record(), root=tmp_path)
    landed = json.loads(path.read_text(encoding="utf-8"))

    # The three identities that make a run replayable and countable.
    assert landed["code"]["sha"]
    assert "dirty" in landed["code"]
    assert landed["data"]["sha256"]
    assert landed["config_sha256_8"]


def test_record_is_marked_not_a_verdict_and_carries_no_adjudication_fields(
    tmp_path: Path,
) -> None:
    landed = json.loads(
        write_record(_record(), root=tmp_path).read_text(encoding="utf-8")
    )

    assert landed["not_a_verdict"] is True
    flat = json.dumps(landed)
    for forbidden in ("p_value", "pvalue", "fdr", "null_mean", "booked"):
        assert forbidden not in flat


def test_timestamps_are_compact_utc_so_the_audit_stays_clean(tmp_path: Path) -> None:
    """`holdout_audit` scans notes/** line by line for ISO dates; an expanded
    timestamp turns every record into a candidate needing human attestation."""
    path = write_record(_record(), root=tmp_path)
    landed = json.loads(path.read_text(encoding="utf-8"))

    assert COMPACT_UTC.match(landed["created_at"])
    assert not EXPANDED_ISO.search(path.read_text(encoding="utf-8"))


def test_filename_identifies_the_arm_and_the_config(tmp_path: Path) -> None:
    path = write_record(_record(), root=tmp_path)

    assert path.name == "20260903T120000Z-large_q95_s20-deadbeef.json"


def test_two_records_from_different_configs_do_not_collide(tmp_path: Path) -> None:
    a = write_record(_record(), root=tmp_path)
    b = write_record(
        _record(config_sha256_8="cafef00d", config={"arm": "large_q95_s20"}),
        root=tmp_path,
    )

    assert a != b
    assert len(list(tmp_path.glob("*.json"))) == 2


def test_window_mask_is_inclusive_on_both_ends() -> None:
    import pandas as pd

    dates = pd.DatetimeIndex(
        ["2022-01-31", "2022-02-01", "2023-12-31", "2024-01-01"], tz="UTC"
    )

    mask = Window("2022-02-01", "2023-12-31").mask(dates)

    assert list(mask) == [False, True, True, False]


def _git_repo(root: Path) -> None:
    for args in (
        ("init", "-q"),
        ("config", "user.email", "t@t"),
        ("config", "user.name", "t"),
    ):
        subprocess.run(("git", *args), cwd=root, check=True, capture_output=True)


def test_writing_a_record_does_not_make_the_next_record_look_dirty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The batch-position bug: an unscoped ``git status`` sees the untracked
    record the previous config just wrote, so every record after the first
    claimed the code was modified when nothing had been.  A provenance flag
    that flips on its own sibling is not provenance."""
    _git_repo(tmp_path)
    (tmp_path / "invest_ml").mkdir()
    (tmp_path / "invest_ml" / "m.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(("git", "add", "-A"), cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ("git", "commit", "-qm", "c"), cwd=tmp_path, check=True, capture_output=True
    )
    monkeypatch.setattr(mvp_run, "REPO_ROOT", tmp_path)

    assert mvp_run._git_state()["dirty"] is False

    # What a previous config in the same batch leaves behind.
    records = tmp_path / "notes" / "mvp-runs"
    records.mkdir(parents=True)
    (records / "20260903T000000Z-arm-deadbeef.json").write_text("{}", encoding="utf-8")
    assert mvp_run._git_state()["dirty"] is False

    # Counter-example: touching the code that computes the result must show.
    (tmp_path / "invest_ml" / "m.py").write_text("x = 2\n", encoding="utf-8")
    assert mvp_run._git_state()["dirty"] is True


# --- Step ② year splitting (D1-D4) ------------------------------------------


def _bars(start: str, periods: int, *, tz: str | None = None) -> pd.DatetimeIndex:
    return pd.bdate_range(start, periods=periods, tz=tz)


def _closes(dates: pd.DatetimeIndex, symbols=("A", "B")) -> pd.DataFrame:
    """Flat prices: any return in these tests comes from the fee, not drift."""
    return pd.DataFrame(1.0, index=dates, columns=list(symbols))


def _entries(pairs, *, exit_offset: int = 3, score: float = 0.9) -> pd.DataFrame:
    index = pd.MultiIndex.from_tuples(
        [(pd.Timestamp(d), s) for d, s in pairs], names=["date", "symbol"]
    )
    return pd.DataFrame(
        {"score": score, "exit_offset": float(exit_offset)}, index=index
    )


def test_year_slice_extends_the_tail_so_december_entries_can_resolve() -> None:
    """D3: simulate refuses to open a position that cannot exit inside closes.

    A hard slice at 31 December would therefore drop every December signal.
    """
    dates = _bars("2022-12-26", 12)  # spans the new year
    closes = _closes(dates)
    entries = _entries([("2022-12-30", "A")], exit_offset=3)

    year_entries, year_closes = mvp_run._year_slice(entries, closes, 2022, 3)

    assert len(year_entries) == 1
    # The tail reaches past 31 December by exactly the offset needed.
    assert year_closes.index[-1] > pd.Timestamp("2022-12-31")
    entry_pos = year_closes.index.get_loc(pd.Timestamp("2022-12-30"))
    assert entry_pos + 3 <= len(year_closes) - 1


def test_year_slice_tail_comes_from_the_horizon_not_from_this_arm_s_entries() -> None:
    """Arm-independence, the property the lift comparison rests on.

    The tail used to be this arm's observed ``max(exit_offset)``, so the q95 and
    q99 arms resolved different sets of signals and part of any lift was a
    censoring difference.  Same horizon must now give the same window whatever
    the offsets in that arm happen to be.
    """
    dates = _bars("2022-12-01", 40)
    closes = _closes(dates)
    last_2022 = [d for d in dates if d.year == 2022][-1]

    short_offsets = _entries([(last_2022, "A")], exit_offset=2)
    long_offsets = _entries([(last_2022, "A")], exit_offset=6)

    a = mvp_run._year_slice(short_offsets, closes, 2022, 4)[1]
    b = mvp_run._year_slice(long_offsets, closes, 2022, 4)[1]

    assert a.index.equals(b.index), "window moved with the arm's own offsets"

    # And it does move with the horizon, which is fixed in advance for both arms.
    wider = mvp_run._year_slice(short_offsets, closes, 2022, 6)[1]
    assert len(wider) - len(a) == 2


def test_eligibility_is_the_same_for_every_arm() -> None:
    """A high threshold keeps fewer signals, but not a differently-censored set."""
    dates = _bars("2022-01-03", 30)
    closes = _closes(dates)
    all_entries = _entries([(d, "A") for d in dates], exit_offset=2)
    q99_subset = all_entries.iloc[:5]      # what a stricter threshold would leave

    mask_all = mvp_run.eligible_for_full_followup(all_entries, closes, 4)
    mask_sub = mvp_run.eligible_for_full_followup(q99_subset, closes, 4)

    # The verdict on a given fill bar does not depend on who else is in the set.
    assert list(mask_sub) == list(mask_all[:5])
    # And the rule bites: the last horizon bars have no room for a follow-up.
    assert list(mask_all[-4:]) == [False, False, False, False]
    assert mask_all[-5] == True


def test_hard_slicing_at_the_year_boundary_would_drop_the_december_entry() -> None:
    """The counter-example D3 exists to prevent -- kept executable."""
    from invest_ml.train.portfolio import simulate

    dates = _bars("2022-12-26", 12)
    closes = _closes(dates)
    entries = _entries([("2022-12-30", "A")], exit_offset=3)

    hard = closes[closes.index.year == 2022]
    assert simulate(entries, hard, slots=5, fee=0.0).trades == []

    _, buffered = mvp_run._year_slice(entries, closes, 2022, 3)
    assert len(simulate(entries, buffered, slots=5, fee=0.0).trades) == 1


def test_positions_are_attributed_to_the_year_they_open_in() -> None:
    dates = _bars("2022-12-26", 12)
    closes = _closes(dates)
    jan = [d for d in dates if d.year == 2023][0]
    entries = _entries([("2022-12-30", "A"), (jan, "B")], exit_offset=2)

    e2022, _ = mvp_run._year_slice(entries, closes, 2022, 3)
    e2023, _ = mvp_run._year_slice(entries, closes, 2023, 3)

    assert list(e2022.index.get_level_values("symbol")) == ["A"]
    assert list(e2023.index.get_level_values("symbol")) == ["B"]


def test_each_year_starts_from_fresh_capital() -> None:
    """D4: otherwise the later year's CAGR depends on how the earlier one went."""
    dates = _bars("2022-01-03", 400)
    closes = _closes(dates)
    entries = _entries(
        [(dates[5], "A"), ([d for d in dates if d.year == 2023][5], "B")],
        exit_offset=2,
    )

    by_year = mvp_run._split_by_year(entries, closes, slots=4, fee=0.0, horizon=2)

    assert set(by_year) == {"2022", "2023"}
    # Flat prices and no fee: an untouched book ends exactly where it started.
    assert by_year["2022"]["final_equity"] == pytest.approx(1.0)
    assert by_year["2023"]["final_equity"] == pytest.approx(1.0)


def test_year_slice_rejects_a_year_the_closes_do_not_cover() -> None:
    closes = _closes(_bars("2022-01-03", 20))
    with pytest.raises(mvp_run.MvpRunError):
        mvp_run._year_slice(_entries([("2022-01-04", "A")]), closes, 2024, 3)


def _descriptor(symbols, years) -> dict:
    """A tier descriptor with every field the record has to be able to show."""
    return {
        "schema": "invest_ml.pit_liquidity_universe/v1",
        "tier": "t",
        "rank_lo": 1,
        "rank_hi": 100,
        "min_bars": 120,
        "sources": ["price"],
        "ranking_rule": "mean daily price.value over calendar year (year - 1)",
        "members_sha256": "0" * 64,
        "membership": {y: list(symbols) for y in years},
    }


def _arm_context(entry_dates, symbols=("A", "B")) -> mvp_run.ArmContext:
    """Minimal ArmContext whose eval segment spans two calendar years."""
    dates = _bars("2022-01-03", 400, tz="UTC")
    symbols = list(symbols)
    index = pd.MultiIndex.from_product([dates, symbols], names=["date", "symbol"])
    panel = pd.DataFrame({"close": 1.0}, index=index)
    joined = pd.DataFrame({"f0": 0.0, "exit_offset": 2.0}, index=index)

    # Distinct scores, all clearing the threshold: a filter that keeps only the
    # better half has something to bite on, so a per-year re-threshold shows up.
    ranks = {k: 1.0 - 0.1 * i for i, k in enumerate(
        [(pd.Timestamp(d), s) for d, s in entry_dates]
    )}
    proba = pd.Series([ranks.get((d, s), 0.0) for d, s in index], index=index)
    row_dates = index.get_level_values("date")
    select = Window("2022-01-03", "2022-01-31")
    evaluate = Window("2022-02-01", "2023-12-31")
    # Give the select segment a spread, so the quantile is a real threshold and
    # only the intended entries clear it.  A flat select segment makes every
    # eval row fire and the fixture stops testing what it claims to.
    sel = select.mask(row_dates)
    proba[sel] = np.linspace(0.0, 0.9, int(sel.sum()))
    years = sorted({int(d.year) for d in dates})
    return mvp_run.ArmContext(
        descriptor=_descriptor(symbols, years),
        label={"horizon": 2},
        train=Window("2022-01-03", "2022-01-31"),
        select=select,
        evaluate=evaluate,
        seed=7,
        members=symbols,
        joined=joined,
        feature_columns=["f0"],
        proba=proba,
        train_mask=Window("2022-01-03", "2022-01-31").mask(row_dates),
        select_mask=select.mask(row_dates),
        eval_mask=evaluate.mask(row_dates),
        panel=panel,
        closes=panel["close"].unstack("symbol").loc[evaluate.mask(dates)],
        data_sha256="a" * 64,
    )


def test_by_year_sees_every_entry_the_full_window_run_sees() -> None:
    """D2: the threshold comes from the 2021 select segment and is NOT
    recomputed per year -- re-selecting annually would re-choose the model once
    a year, the selection freedom this screen exists to avoid.  Pinned through
    ``screen_config`` because that is the seam where a per-year re-threshold
    would be introduced; asserting on ``_split_by_year`` alone tests nothing,
    since a filter applied before the call is invisible to it.
    """
    bars = _bars("2022-01-03", 400, tz="UTC")
    eval_bars = [d for d in bars if pd.Timestamp("2022-02-01", tz="UTC") <= d]
    y2023 = [d for d in eval_bars if d.year == 2023]
    ctx = _arm_context(
        [(eval_bars[5], "A"), (eval_bars[6], "B"), (y2023[5], "A"), (y2023[6], "B")]
    )

    record = mvp_run.screen_config(
        ctx, threshold_q=0.5, slots=4, fee=0.0, by_year=True
    )

    assert set(record["by_year"]) == {"2022", "2023"}
    assert sum(v["entries"] for v in record["by_year"].values()) == record["signals"]


def test_by_year_is_a_view_and_does_not_change_the_recorded_config() -> None:
    """Same fit, same threshold, same entries -- so it must not move the hash
    that identifies the experiment, or existing records stop reproducing."""
    ctx = _arm_context([(_bars("2022-01-03", 400, tz="UTC")[40], "A")])

    plain = mvp_run.screen_config(ctx, threshold_q=0.5, slots=4, fee=0.0)
    split = mvp_run.screen_config(
        ctx, threshold_q=0.5, slots=4, fee=0.0, by_year=True
    )

    assert "by_year" not in plain
    assert plain["config"] == split["config"]
    assert plain["config_sha256_8"] == split["config_sha256_8"]
    assert plain["result"] == split["result"]
    assert plain["gates"] == split["gates"]


def test_prepare_arm_labels_on_the_bar_it_actually_fills_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The seam where the outcome leak lived.

    ``screen_config`` shifts entries to t+1; if the labels are still generated
    with ``entry_delay=0`` the exit comes from a future path traced around a
    price the trade never paid.  Pinned at the call site because that is where
    the two clocks are made to agree -- asserting the constant alone would not
    notice the argument being dropped.
    """
    seen = {}

    def fake_make_labels(panel, **kwargs):
        seen.update(kwargs)
        idx = panel.index
        return pd.DataFrame(
            {"label": 1.0, "label_return": 0.01, "exit_offset": 2.0}, index=idx
        )

    dates = _bars("2022-01-03", 60, tz="UTC")
    symbols = ["A", "B"]
    index = pd.MultiIndex.from_product([dates, symbols], names=["date", "symbol"])
    panel = pd.DataFrame(
        {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0}, index=index
    )

    monkeypatch.setattr(mvp_run, "union_members", lambda d: symbols)
    monkeypatch.setattr(mvp_run, "build_panel", lambda *a, **k: panel)
    monkeypatch.setattr(
        mvp_run, "build_features", lambda p, spec: pd.DataFrame({"f0": 0.5}, index=p.index)
    )
    monkeypatch.setattr(mvp_run, "default_feature_spec", lambda: None)
    monkeypatch.setattr(mvp_run, "make_labels", fake_make_labels)
    monkeypatch.setattr(mvp_run, "_fit_predict", lambda x, y, m, s: _ConstantModel())

    mvp_run.prepare_arm(
        _descriptor(symbols, [2022]),
        label={"horizon": 2, "tp": 0.1, "sl": 0.05},
        train=Window("2022-01-03", "2022-02-01"),
        select=Window("2022-02-02", "2022-02-15"),
        evaluate=Window("2022-02-16", "2022-03-25"),
    )

    assert seen["entry_delay"] == mvp_run.EXECUTION_ENTRY_DELAY
    assert mvp_run.EXECUTION_ENTRY_DELAY == 1


class _ConstantModel:
    def predict_proba(self, x):
        return np.column_stack([np.zeros(len(x)), np.full(len(x), 0.9)])


def test_execution_policy_is_part_of_the_config_identity() -> None:
    """Two clocks must never share a config hash, or their results could be
    pooled or compared as if they described the same experiment."""
    ctx = _arm_context([(_bars("2022-01-03", 400, tz="UTC")[40], "A")])

    record = mvp_run.screen_config(ctx, threshold_q=0.5, slots=4, fee=0.0)

    assert record["config"]["execution_policy"] == mvp_run.EXECUTION_POLICY
    legacy = {k: v for k, v in record["config"].items() if k != "execution_policy"}
    assert mvp_run._digest(legacy)[:8] != record["config_sha256_8"]


def test_membership_is_checked_on_the_bar_the_position_opens_in() -> None:
    """A late-December signal fills in January.

    Admitting it on the previous year's roster would trade a name the tier no
    longer holds -- point-in-time membership decided by the wrong calendar year.
    """
    bars = _bars("2022-01-03", 400, tz="UTC")
    dec = [d for d in bars if d.year == 2022][-1]
    ctx = _arm_context([(dec, "B")], symbols=("A", "B"))
    # B is a member in 2022 but dropped for 2023; the fill lands in 2023.
    ctx.descriptor["membership"] = {2022: ["A", "B"], 2023: ["A"]}

    record = mvp_run.screen_config(ctx, threshold_q=0.5, slots=4, fee=0.0)

    assert record["funnel"]["scored_over_threshold"] == 1
    assert record["funnel"]["in_tier_on_the_open_bar"] == 0, (
        "a January fill was admitted on the 2022 roster"
    )


def test_year_split_refuses_an_arm_built_for_a_single_year() -> None:
    """Task 3.1's real defence.

    Demonstrating that a hard slice loses December is not the same as stopping
    anyone from building one arm per year -- the entry point that produces that
    slice.  This refuses it.
    """
    dates = _bars("2022-01-03", 200, tz="UTC")   # 2022 only
    symbols = ["A", "B"]
    index = pd.MultiIndex.from_product([dates, symbols], names=["date", "symbol"])
    panel = pd.DataFrame({"close": 1.0}, index=index)
    evaluate = Window("2022-02-01", "2022-12-31")
    ctx = _arm_context([(dates[40], "A")])
    ctx.closes = panel["close"].unstack("symbol").loc[evaluate.mask(dates)]

    with pytest.raises(mvp_run.MvpRunError, match="one arm spanning every year"):
        mvp_run.screen_config(ctx, threshold_q=0.5, slots=4, fee=0.0, by_year=True)


def test_record_can_show_which_universe_rule_produced_it() -> None:
    """A hash verifies a descriptor; it cannot describe one.

    "Take an existing record's config and re-run it" was not a self-sufficient
    instruction while only ``members_sha256`` was stored -- nobody could tell
    from the record which rank band or bar minimum had selected the names.
    """
    ctx = _arm_context([(_bars("2022-01-03", 400, tz="UTC")[40], "A")])

    identity = mvp_run.screen_config(
        ctx, threshold_q=0.5, slots=4, fee=0.0
    )["config"]["tier_identity"]

    for field in mvp_run.DESCRIPTOR_IDENTITY_FIELDS:
        assert field in identity, f"{field} is not recoverable from the record"
    assert identity["rank_lo"] == 1 and identity["rank_hi"] == 100
    assert identity["min_bars"] == 120
    assert identity["membership_counts"]["2022"] == 2


def test_an_incomplete_descriptor_is_refused_rather_than_silently_recorded() -> None:
    with pytest.raises(mvp_run.MvpRunError, match="missing"):
        mvp_run.descriptor_identity(
            {"tier": "t", "members_sha256": "0" * 64, "membership": {}}
        )


def _cell(seed: int, q: float, slots: int, **over) -> dict:
    """One well-formed record, so batch-level faults are the only variable."""
    base = {
        "config": {
            "arm": f"t_q{int(q*100)}_s{slots}",
            "seed": seed,
            "threshold_q": q,
            "slots": slots,
            "execution_policy": mvp_run.EXECUTION_POLICY,
            "split_policy": mvp_run.SPLIT_POLICY,
            "tier": "t",
            "tier_members_sha256": "0" * 64,
        },
        "code": {"sha": "a" * 40, "dirty": False},
        "data": {"sha256": "b" * 64},
        "result": {"trades": 100, "win_rate": 0.5},
        "by_year": {"2022": {"trades": 40, "win_rate": 0.5},
                    "2023": {"trades": 60, "win_rate": 0.5}},
    }
    for k, v in over.items():
        if k in ("config", "code", "data", "result"):
            base[k].update(v)
        else:
            base[k] = v
    return base


def _full_batch() -> list[dict]:
    return [
        _cell(seed, q, slots)
        for seed in mvp_run.EXPECTED_SEEDS
        for q, slots in mvp_run.EXPECTED_CELLS
    ]


def test_a_complete_batch_is_exactly_the_pre_registered_twenty_cells() -> None:
    manifest = mvp_run.build_batch_manifest(_full_batch())

    assert manifest["complete"] is True
    assert manifest["reasons"] == []
    assert manifest["expected_cells"] == 20
    assert manifest["observed_cells"] == 20


def test_batch_is_incomplete_when_a_cell_is_missing() -> None:
    """Nineteen perfectly valid records are still not the pre-registered batch."""
    manifest = mvp_run.build_batch_manifest(_full_batch()[:-1])

    assert manifest["complete"] is False
    assert any("missing cell" in r for r in manifest["reasons"])


def test_batch_is_incomplete_when_a_cell_was_run_twice() -> None:
    batch = _full_batch()
    manifest = mvp_run.build_batch_manifest(batch + [batch[0]])

    assert manifest["complete"] is False
    assert any("appears 2 times" in r for r in manifest["reasons"])


def test_batch_is_incomplete_when_cells_came_from_different_code() -> None:
    """Two clocks, or two commits, do not make one experiment."""
    batch = _full_batch()
    batch[3] = _cell(2, 0.95, 10, code={"sha": "c" * 40})
    manifest = mvp_run.build_batch_manifest(batch)

    assert manifest["complete"] is False
    assert any("code.sha" in r for r in manifest["reasons"])


def test_batch_is_incomplete_when_a_cell_never_traded() -> None:
    """Zero trades makes that cell's main effect undefined, not zero."""
    batch = _full_batch()
    batch[7]["result"] = {"trades": 0, "win_rate": None}
    manifest = mvp_run.build_batch_manifest(batch)

    assert manifest["complete"] is False
    assert any("no trades in full window" in r for r in manifest["reasons"])


def test_batch_is_incomplete_when_a_single_year_never_traded() -> None:
    batch = _full_batch()
    batch[11]["by_year"]["2022"] = {"trades": 0, "win_rate": None}
    manifest = mvp_run.build_batch_manifest(batch)

    assert manifest["complete"] is False
    assert any("no trades in year 2022" in r for r in manifest["reasons"])


def test_batch_manifest_is_not_a_verdict() -> None:
    manifest = mvp_run.build_batch_manifest(_full_batch())

    assert manifest["not_a_verdict"] is True
    flat = json.dumps(manifest)
    for forbidden in ("p_value", "fdr", "booked"):
        assert forbidden not in flat


def test_main_effect_averages_both_slot_settings() -> None:
    """The two simple effects are not interchangeable.

    Step 1 measured +9.04pp at s10 and +6.55pp at s40; taking either alone
    answers a different question from the one the pre-registration names.
    """
    cells = {(0.95, 10): 0.40, (0.99, 10): 0.50, (0.95, 40): 0.45, (0.99, 40): 0.51}

    assert mvp_run.threshold_main_effect(cells) == pytest.approx((10.0 + 6.0) / 2)


def test_main_effect_refuses_an_undefined_cell() -> None:
    cells = {(0.95, 10): 0.40, (0.99, 10): None, (0.95, 40): 0.45, (0.99, 40): 0.51}

    with pytest.raises(mvp_run.MvpRunError, match="no win rate"):
        mvp_run.threshold_main_effect(cells)


def _batch_with(effect_by_seed, year_effects=None):
    """Records whose win rates realise a chosen per-seed main effect."""
    out = []
    for seed, eff in effect_by_seed.items():
        base = 0.45
        for q, slots in mvp_run.EXPECTED_CELLS:
            win = base + (eff / 100.0 if q == 0.99 else 0.0)
            years = {}
            for year, ye in (year_effects or {"2022": eff, "2023": eff}).items():
                years[year] = {
                    "trades": 50,
                    "win_rate": base + (ye / 100.0 if q == 0.99 else 0.0),
                }
            out.append(
                _cell(seed, q, slots, result={"trades": 100, "win_rate": win}, by_year=years)
            )
    return out


def test_gates_pass_when_every_seed_and_year_holds_up() -> None:
    verdict = mvp_run.evaluate_step2_gates(
        _batch_with({1: 8.0, 2: 7.0, 3: 9.0, 4: 6.0, 5: 7.5})
    )

    assert verdict["complete"] is True
    assert verdict["verdict"] == "pass"
    assert verdict["gates"]["R2_median_at_least"]["observed_pp"] == pytest.approx(7.5)


def test_r1_fails_when_one_seed_turns_negative() -> None:
    verdict = mvp_run.evaluate_step2_gates(
        _batch_with({1: 8.0, 2: 7.0, 3: -1.0, 4: 6.0, 5: 7.5})
    )

    assert verdict["gates"]["R1_all_seeds_positive"]["pass"] is False
    assert verdict["verdict"] == "fail"


def test_r2_uses_the_median_so_one_huge_seed_cannot_carry_the_batch() -> None:
    """A mean would pass this; the median is why it does not."""
    verdict = mvp_run.evaluate_step2_gates(
        _batch_with({1: 0.5, 2: 0.5, 3: 0.5, 4: 0.5, 5: 40.0})
    )

    assert verdict["gates"]["R1_all_seeds_positive"]["pass"] is True
    assert verdict["gates"]["R2_median_at_least"]["observed_pp"] == pytest.approx(0.5)
    assert verdict["gates"]["R2_median_at_least"]["pass"] is False


def test_r3_fails_when_the_effect_lives_in_only_one_year() -> None:
    verdict = mvp_run.evaluate_step2_gates(
        _batch_with(
            {1: 8.0, 2: 8.0, 3: 8.0, 4: 8.0, 5: 8.0},
            year_effects={"2022": 16.0, "2023": -1.0},
        )
    )

    assert verdict["gates"]["R3_every_year_positive"]["pass"] is False


def test_an_incomplete_batch_is_never_a_pass() -> None:
    records = _batch_with({1: 8.0, 2: 7.0, 3: 9.0, 4: 6.0, 5: 7.5})[:-1]

    verdict = mvp_run.evaluate_step2_gates(records)

    assert verdict["complete"] is False
    assert verdict["verdict"] == "incomplete"
    assert "gates" not in verdict


def test_passing_the_gates_is_not_a_claim_that_mvp_passed() -> None:
    verdict = mvp_run.evaluate_step2_gates(
        _batch_with({1: 8.0, 2: 7.0, 3: 9.0, 4: 6.0, 5: 7.5})
    )

    assert verdict["means"] == "threshold effect is robust"
    assert verdict["not_a_verdict"] is True


def test_prepare_arm_purges_training_rows_whose_label_reaches_the_select_year(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H-10: masking on the decision date alone let the fit see the next segment.

    A late-December training row carries a label traced through the following
    January -- the select year -- so the model is fitted on outcomes from a
    segment it is meant to be separated from.  Same class as the execution-clock
    look-ahead: the target reaching forward.
    """
    fitted = {}

    def fake_make_labels(panel, **kwargs):
        return pd.DataFrame(
            {"label": 1.0, "label_return": 0.01, "exit_offset": 2.0}, index=panel.index
        )

    dates = _bars("2022-01-03", 60, tz="UTC")
    symbols = ["A"]
    index = pd.MultiIndex.from_product([dates, symbols], names=["date", "symbol"])
    panel = pd.DataFrame(
        {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0}, index=index
    )

    monkeypatch.setattr(mvp_run, "union_members", lambda d: symbols)
    monkeypatch.setattr(mvp_run, "build_panel", lambda *a, **k: panel)
    monkeypatch.setattr(
        mvp_run, "build_features", lambda p, spec: pd.DataFrame({"f0": 0.5}, index=p.index)
    )
    monkeypatch.setattr(mvp_run, "default_feature_spec", lambda: None)
    monkeypatch.setattr(mvp_run, "make_labels", fake_make_labels)

    def fake_fit(x, y, mask, seed):
        fitted["last_train_date"] = max(x.index[mask].get_level_values("date"))
        return _ConstantModel()

    monkeypatch.setattr(mvp_run, "_fit_predict", fake_fit)

    train_end = dates[19]
    mvp_run.prepare_arm(
        _descriptor(symbols, [2022]),
        label={"horizon": 2, "tp": 0.1, "sl": 0.05},
        train=Window("2022-01-03", str(train_end.date())),
        select=Window(str(dates[20].date()), str(dates[34].date())),
        evaluate=Window(str(dates[35].date()), str(dates[59].date())),
    )

    # horizon 2 + entry_delay 1 == 3 bars of purge, so the last usable training
    # decision is three bars before the segment ends.
    assert fitted["last_train_date"] == dates[16]
    assert fitted["last_train_date"] < train_end


def test_the_purge_is_the_pre_fixed_horizon_not_the_observed_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shortening it for trades that exited early would make the boundary depend
    on the outcome, which is the freedom the purge exists to remove."""
    dates = _bars("2022-01-03", 12, tz="UTC")
    index = pd.MultiIndex.from_product([dates, ["A"]], names=["date", "symbol"])
    panel = pd.DataFrame({"close": 1.0}, index=index)

    resolves = mvp_run.resolution_dates(panel, 3)
    mask = mvp_run.segment_mask(
        pd.DatetimeIndex(index.get_level_values("date")),
        resolves,
        Window("2022-01-03", str(dates[5].date())),
    )
    # Rows 0..2 resolve on rows 3..5; rows 3..5 would resolve past the window.
    assert list(pd.DatetimeIndex(index.get_level_values("date"))[mask]) == list(dates[:3])


def test_split_policy_is_part_of_the_config_identity() -> None:
    """A purged run and an unpurged one must never share a config hash."""
    ctx = _arm_context([(_bars("2022-01-03", 400, tz="UTC")[40], "A")])

    record = mvp_run.screen_config(ctx, threshold_q=0.5, slots=4, fee=0.0)

    assert record["config"]["split_policy"] == mvp_run.SPLIT_POLICY
    unpurged = {k: v for k, v in record["config"].items() if k != "split_policy"}
    assert mvp_run._digest(unpurged)[:8] != record["config_sha256_8"]


def test_a_batch_mixing_purged_and_unpurged_records_is_incomplete() -> None:
    """Pre- and post-H-10 records describe different experiments."""
    records = _full_batch()
    records[0]["config"].pop("split_policy", None)

    manifest = mvp_run.build_batch_manifest(records)

    assert manifest["complete"] is False
    assert any("split_policy" in r for r in manifest["reasons"])
