"""The index must not flatter the trial count.

Its only job is to make "what have we tried" cheap to ask, and the two ways it
could lie both understate: silently dropping a record it cannot parse, or letting
a legacy-clock run pass as a corrected one.  Both are tested against the
mutation.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from invest_ml.train import run_index as ri
from invest_ml.train import financial_events
from invest_ml.train.mvp_run import EXECUTION_POLICY, SPLIT_POLICY


def _screen(tmp: Path, name: str, **overrides) -> None:
    config = {
        "tier": "mid_small",
        "seed": 1,
        "threshold_q": 0.99,
        "slots": 10,
        "fee": 0.005,
        "label": {"horizon": 20, "tp": 0.1, "sl": 0.05},
        "execution_policy": EXECUTION_POLICY,
        "split_policy": SPLIT_POLICY,
    }
    config.update(overrides.pop("config", {}))
    record = {
        "schema": ri.SCREEN_SCHEMA,
        "created_at": "20260903T095314Z",
        "code": {"sha": "abcdef1234567890", "dirty": False},
        "config": config,
        "config_sha256_8": "0bbd038b",
        "result": {"cagr": 0.05, "max_drawdown": -0.1, "trades": 100},
        "pass": False,
    }
    record.update(overrides)
    (tmp / name).write_text(json.dumps(record), encoding="utf-8")


def test_a_record_without_an_execution_policy_is_marked_legacy(tmp_path: Path) -> None:
    """Those runs scheduled exits from a future path; their results are withdrawn.

    They still spent a trial, so they must appear -- but never in the same series
    as corrected-clock runs.
    """
    _screen(tmp_path, "new.json")
    _screen(tmp_path, "old.json", config={"execution_policy": None})

    index = ri.build_index(tmp_path)
    clocks = {r["file"]: r["clock_valid"] for r in index["rows"]}
    assert clocks["new.json"] is True
    assert clocks["old.json"] is False
    assert index["totals"]["screens_on_legacy_clock"] == 1
    assert index["totals"]["screens_on_corrected_clock"] == 1


def test_a_missing_policy_key_is_legacy_not_corrected(tmp_path: Path) -> None:
    """Absent is not the same as present-and-matching; defaulting the other way
    would quietly promote every pre-A2 record."""
    _screen(tmp_path, "old.json")
    raw = json.loads((tmp_path / "old.json").read_text(encoding="utf-8"))
    del raw["config"]["execution_policy"]
    (tmp_path / "old.json").write_text(json.dumps(raw), encoding="utf-8")

    row = ri.build_index(tmp_path)["rows"][0]
    assert row["clock_valid"] is False
    assert row["clock"] == "legacy_clock_invalid"


def test_an_unparseable_record_gets_a_row_rather_than_vanishing(tmp_path: Path) -> None:
    """A dropped row understates the very count this exists to make visible."""
    _screen(tmp_path, "good.json")
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")

    index = ri.build_index(tmp_path)
    assert index["totals"]["files"] == 2
    assert index["totals"]["unreadable"] == 1
    assert any(r["status"] == "unreadable" for r in index["rows"])


def test_an_unknown_schema_is_flagged_not_counted_as_a_screen(tmp_path: Path) -> None:
    (tmp_path / "odd.json").write_text(
        json.dumps({"schema": "something.else/v9"}), encoding="utf-8"
    )
    index = ri.build_index(tmp_path)
    assert index["totals"]["unrecognised"] == 1
    assert index["totals"]["screens"] == 0


def test_diagnostics_that_declare_no_trial_are_not_counted(tmp_path: Path) -> None:
    """Their whole point is not counting; the index must not undo that."""
    for schema in ri.NON_TRIAL_SCHEMAS:
        (tmp_path / f"{schema.replace('/', '_').replace('.', '_')}.json").write_text(
            json.dumps({"schema": schema, "created_at": "20260906T000000Z"}),
            encoding="utf-8",
        )
    index = ri.build_index(tmp_path)
    assert index["totals"]["diagnostics"] == len(ri.NON_TRIAL_SCHEMAS)
    assert index["totals"]["diagnostics_spending_a_trial"] == 0
    assert index["totals"]["screens"] == 0
    assert all(r["counts_as_trial"] is False for r in index["rows"])


def test_a_diagnostic_that_spends_a_trial_is_counted_as_one(tmp_path: Path) -> None:
    """Not being a screen and not costing a trial are different properties.

    Trial 25 fits five models per fold and is pre-registered as ``24 -> 25``.
    Filing it with the free diagnostics understates the FDR denominator, which is
    exactly the error this index exists to prevent.
    """
    (tmp_path / "t25.json").write_text(
        json.dumps(
            {
                "schema": "invest_ml.scarcity_mechanism/v1",
                "created_at": "20260906T065727Z",
                "trial_count": "24 -> 25",
            }
        ),
        encoding="utf-8",
    )
    index = ri.build_index(tmp_path)
    assert index["totals"]["diagnostics_spending_a_trial"] == 1
    assert index["rows"][0]["counts_as_trial"] is True


def test_an_explicit_declaration_overrides_the_schema_list(tmp_path: Path) -> None:
    """The record is the authority on what it spent; the list is only a fallback."""
    (tmp_path / "odd.json").write_text(
        json.dumps(
            {
                "schema": "invest_ml.scarcity_mechanism/v1",
                "created_at": "20260906T000000Z",
                "counts_as_trial": False,
            }
        ),
        encoding="utf-8",
    )
    assert ri.build_index(tmp_path)["totals"]["diagnostics_spending_a_trial"] == 0


def test_the_two_schema_lists_do_not_overlap() -> None:
    assert ri.SCREEN_SCHEMA == "invest_ml.mvp_screen/v1"
    assert ri.SCREEN_SCHEMA not in ri.NON_TRIAL_SCHEMAS
    assert not set(ri.NON_TRIAL_SCHEMAS) & set(ri.TRIAL_SPENDING_SCHEMAS)


def test_the_render_warns_that_records_are_not_trials(tmp_path: Path) -> None:
    """Step 2's twenty records are one batch counting as one; reading this table
    as the FDR denominator would double-count it."""
    _screen(tmp_path, "a.json")
    text = ri.render(ri.build_index(tmp_path))
    assert "record count != trial count" in text


def test_tiers_are_reported_only_for_corrected_clock_runs(tmp_path: Path) -> None:
    """The question worth asking is "screened under the fixed clock?", not "ever run?".

    Listing a legacy tier here would answer the wrong question and could send
    someone off believing a universe had been properly screened.
    """
    _screen(tmp_path, "large_legacy.json", config={"tier": "large", "execution_policy": None})
    _screen(tmp_path, "mid_ok.json", config={"tier": "mid_small"})

    index = ri.build_index(tmp_path)
    assert index["tiers_screened_on_corrected_clock"] == ["mid_small"]


def test_passing_screens_are_counted(tmp_path: Path) -> None:
    _screen(tmp_path, "fail.json")
    _screen(tmp_path, "win.json", **{"pass": True})
    assert ri.build_index(tmp_path)["totals"]["screens_passing_all_gates"] == 1


def test_a_missing_records_root_raises_rather_than_reporting_zero(tmp_path: Path) -> None:
    """"No records" and "I could not look" are different answers."""
    with pytest.raises(ri.IndexError_):
        ri.build_index(tmp_path / "nope")


def test_render_marks_legacy_rows_visibly(tmp_path: Path) -> None:
    _screen(tmp_path, "old.json", config={"execution_policy": None})
    text = ri.render(ri.build_index(tmp_path))
    assert "LEGACY" in text


def test_main_runs_over_the_real_records(capsys: pytest.CaptureFixture[str]) -> None:
    """Smoke test against what is actually on disk, so a schema drift shows up."""
    assert ri.main([]) == 0
    out = capsys.readouterr().out
    assert "screens=" in out
    assert "tiers screened on the corrected clock" in out


def test_fill_ratio_is_filled_over_offered(tmp_path: Path) -> None:
    """The direct test of whether slots bound: how many offered entries became trades."""
    _screen(
        tmp_path,
        "a.json",
        funnel={
            "scored_over_threshold": 2000,
            "shifted_to_a_tradeable_bar": 2000,
            "with_full_followup": 2000,
            "in_tier_on_the_open_bar": 800,
            "filled": 200,
        },
    )
    row = ri.build_index(tmp_path)["rows"][0]
    assert row["fill_ratio"] == pytest.approx(0.25)
    assert row["offered"] == 800


def test_fill_ratio_uses_offered_entries_not_raw_signals(tmp_path: Path) -> None:
    """Dividing by the raw signal count would blame the funnel's earlier stages.

    Signals are lost to the execution shift, the follow-up requirement and tier
    membership long before the simulator sees them; only the last step says
    anything about capacity.
    """
    _screen(
        tmp_path,
        "a.json",
        funnel={
            "scored_over_threshold": 10000,
            "shifted_to_a_tradeable_bar": 10000,
            "with_full_followup": 10000,
            "in_tier_on_the_open_bar": 100,
            "filled": 50,
        },
    )
    assert ri.build_index(tmp_path)["rows"][0]["fill_ratio"] == pytest.approx(0.5)


def test_a_record_without_a_funnel_reports_no_ratio_rather_than_zero(tmp_path: Path) -> None:
    """Legacy records predate the funnel; 0.0 would read as "nothing ever filled"."""
    _screen(tmp_path, "old.json")
    row = ri.build_index(tmp_path)["rows"][0]
    assert row["fill_ratio"] is None
    assert ri.build_index(tmp_path)["totals"]["max_fill_ratio"] is None


def test_zero_offered_does_not_divide(tmp_path: Path) -> None:
    _screen(
        tmp_path,
        "a.json",
        funnel={
            "scored_over_threshold": 0,
            "shifted_to_a_tradeable_bar": 0,
            "with_full_followup": 0,
            "in_tier_on_the_open_bar": 0,
            "filled": 0,
        },
    )
    assert ri.build_index(tmp_path)["rows"][0]["fill_ratio"] is None


def test_a_record_without_a_split_policy_is_marked_unpurged(tmp_path: Path) -> None:
    """H-10: those fits saw training rows whose label path ran into the select year.

    A second, independent reason a record is legacy. Merging it with the clock
    column would let a record that is current on one axis pass as current on both.
    """
    _screen(tmp_path, "new.json")
    _screen(tmp_path, "old.json", config={"split_policy": None})

    index = ri.build_index(tmp_path)
    splits = {r["file"]: r["split_valid"] for r in index["rows"]}
    assert splits["new.json"] is True
    assert splits["old.json"] is False
    assert index["totals"]["screens_purged"] == 1
    assert index["totals"]["screens_unpurged"] == 1


def test_a_tier_is_only_fully_current_when_both_axes_are(tmp_path: Path) -> None:
    """Clock-corrected but unpurged is not "screened properly"."""
    _screen(tmp_path, "clock_only.json", config={"tier": "large", "split_policy": None})
    _screen(tmp_path, "both.json", config={"tier": "mid_small"})

    index = ri.build_index(tmp_path)
    assert index["tiers_screened_on_corrected_clock"] == ["large", "mid_small"]
    assert index["tiers_fully_current"] == ["mid_small"]


def test_trial_26_counts_as_a_trial(tmp_path: Path) -> None:
    """It refits five models and decided a direction; filing it as free would
    understate the FDR denominator."""
    (tmp_path / "t26.json").write_text(
        json.dumps(
            {
                "schema": "invest_ml.rank_alignment/v1",
                "created_at": "20260907T000000Z",
                "trial_count": "25 -> 26",
            }
        ),
        encoding="utf-8",
    )
    index = ri.build_index(tmp_path)
    assert index["totals"]["unrecognised"] == 0
    assert index["totals"]["diagnostics_spending_a_trial"] == 1


def test_trial_27_rank_target_is_recognised_as_spending(tmp_path: Path) -> None:
    (tmp_path / "t27.json").write_text(
        json.dumps(
            {
                "schema": "invest_ml.rank_target/v1",
                "created_at": "20260908T000000Z",
                "trial_count": "26 -> 27",
                "counts_as_trial": True,
            }
        ),
        encoding="utf-8",
    )

    row = ri.build_index(tmp_path)["rows"][0]
    assert row["status"] == "diagnostic"
    assert row["counts_as_trial"] is True


def test_financial_audit_is_recognised_as_non_trial(tmp_path: Path) -> None:
    (tmp_path / "audit.json").write_text(
        json.dumps(
            {
                "schema": "invest_ml.financial_feasibility/v1",
                "counts_as_trial": False,
            }
        ),
        encoding="utf-8",
    )
    row = ri.build_index(tmp_path)["rows"][0]
    assert row["status"] == "diagnostic"
    assert row["counts_as_trial"] is False


def test_financial_event_pair_is_projected_and_counted_once(tmp_path: Path) -> None:
    ledger = tmp_path / financial_events.EVENT_LEDGER.name
    started = {
        "schema": financial_events.EVENT_SCHEMA,
        "created_at": "20260909T000000Z",
        "trial_id": "trial28",
        "trial_count": "27 -> 28",
        "run_status": "started",
        "decision": "not_evaluated",
        "basic_strategy_success": None,
        "identity": {"config_sha256": "a" * 64},
    }
    completed = {
        **started,
        "created_at": "20260909T000001Z",
        "run_status": "completed",
        "decision": "screen_fail",
        "basic_strategy_success": False,
    }
    ledger.write_text(
        "\n".join(json.dumps(row) for row in (started, completed)) + "\n",
        encoding="utf-8",
    )

    index = ri.build_index(tmp_path)
    rows = [row for row in index["rows"] if row["status"] == "financial_screen"]
    assert len(rows) == 1
    assert rows[0]["event_count"] == 2
    assert index["totals"]["financial_screen_trials"] == 1


def test_invalid_financial_event_group_remains_visible(tmp_path: Path) -> None:
    ledger = tmp_path / financial_events.EVENT_LEDGER.name
    ledger.write_text(
        json.dumps(
            {
                "schema": financial_events.EVENT_SCHEMA,
                "trial_id": "trial28",
                "run_status": "completed",
                "decision": "screen_fail",
                "basic_strategy_success": False,
                "identity": {},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    index = ri.build_index(tmp_path)
    assert index["totals"]["invalid"] == 1
    assert any(row["status"] == "invalid" for row in index["rows"])
