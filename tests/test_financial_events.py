"""Financial screen event stream counts one trial and fails closed."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from invest_ml.train import financial_events as events


def _legacy(root: Path, *, transition: str = "26 -> 27") -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "trial27.json").write_text(
        json.dumps(
            {
                "schema": events.PREDECESSOR_SCHEMA,
                "trial_count": transition,
                "counts_as_trial": True,
            }
        ),
        encoding="utf-8",
    )


def _event(status: str, *, trial_id: str = "financial-levels-trial28") -> dict:
    success = True if status == "completed" else None
    decision = "screen_pass_not_verdict" if status == "completed" else "not_evaluated"
    return {
        "schema": events.EVENT_SCHEMA,
        "created_at": "20260909T000000Z",
        "trial_id": trial_id,
        "trial_count": events.TRIAL_COUNT,
        "run_status": status,
        "decision": decision,
        "basic_strategy_success": success,
        "identity": {"config_sha256": "a" * 64},
    }


def test_started_and_completed_project_as_one_trial(tmp_path: Path) -> None:
    records = tmp_path / "records"
    ledger = tmp_path / "events.jsonl"
    _legacy(records)
    events.append_started(_event("started"), records_root=records, path=ledger)
    events.append_terminal(_event("completed"), path=ledger)

    projected = events.project_events(events.read_events(ledger))
    assert len(projected) == 1
    assert projected[0]["event_count"] == 2
    assert projected[0]["counts_as_trial"] is True
    assert projected[0]["run_status"] == "completed"


def test_second_started_is_rejected_under_lock(tmp_path: Path) -> None:
    records = tmp_path / "records"
    ledger = tmp_path / "events.jsonl"
    _legacy(records)
    events.append_started(_event("started"), records_root=records, path=ledger)

    with pytest.raises(events.FinancialEventError, match="already has an event"):
        events.append_started(
            _event("started", trial_id="other"), records_root=records, path=ledger
        )
    assert len(events.read_events(ledger)) == 1


@pytest.mark.parametrize("transition", ["25 -> 26", "27 -> 28"])
def test_predecessor_mismatch_fails_before_started_append(
    tmp_path: Path, transition: str
) -> None:
    records = tmp_path / "records"
    ledger = tmp_path / "events.jsonl"
    _legacy(records, transition=transition)

    with pytest.raises(events.FinancialEventError):
        events.append_started(_event("started"), records_root=records, path=ledger)
    assert not ledger.exists()


def test_terminal_requires_started_and_matching_identity(tmp_path: Path) -> None:
    ledger = tmp_path / "events.jsonl"
    with pytest.raises(events.FinancialEventError, match="requires exactly one"):
        events.append_terminal(_event("completed"), path=ledger)

    records = tmp_path / "records"
    _legacy(records)
    events.append_started(_event("started"), records_root=records, path=ledger)
    terminal = _event("completed")
    terminal["identity"] = {"config_sha256": "b" * 64}
    with pytest.raises(events.FinancialEventError, match="identity differs"):
        events.append_terminal(terminal, path=ledger)


def test_invalid_or_duplicate_terminal_projects_invalid(tmp_path: Path) -> None:
    base = _event("started")
    done = _event("completed")
    assert events.project_events([done])[0]["reason"] == "missing_initial_started"
    assert events.project_events([base, done, done])[0]["reason"] == "duplicate_terminal"


def test_execution_failure_is_not_a_strategy_failure(tmp_path: Path) -> None:
    failed = _event("execution_failed")
    assert failed["decision"] == "not_evaluated"
    assert failed["basic_strategy_success"] is None
    events._validate_event(failed)


def test_zero_trade_completed_failure_is_legal() -> None:
    failed = _event("completed")
    failed["decision"] = "screen_fail"
    failed["basic_strategy_success"] = False
    events._validate_event(failed)


def test_trial29_requires_failed_trial28_and_claims_28_to_29(tmp_path: Path) -> None:
    records = tmp_path / "records"
    ledger = tmp_path / "events.jsonl"
    _legacy(records)
    (records / "trial28-incident.json").write_text(
        json.dumps(
            {
                "schema": events.TRIAL28_INCIDENT_SCHEMA,
                "trial_count": "27 -> 28",
                "trial_id": "financial-levels-trial28",
            }
        ),
        encoding="utf-8",
    )
    trial28_started = _event("started")
    trial28_failed = _event("execution_failed")
    ledger.write_text(
        "\n".join(json.dumps(row) for row in (trial28_started, trial28_failed)) + "\n",
        encoding="utf-8",
    )
    trial29 = _event(
        "started", trial_id="financial-levels-trial29-reproduction"
    )
    trial29["trial_count"] = "28 -> 29"

    events.append_trial29_started(trial29, records_root=records, path=ledger)

    assert [row["trial_id"] for row in events.project_events(events.read_events(ledger))] == [
        "financial-levels-trial28",
        "financial-levels-trial29-reproduction",
    ]


def test_trial29_rejects_completed_trial28_or_duplicate_start(tmp_path: Path) -> None:
    records = tmp_path / "records"
    ledger = tmp_path / "events.jsonl"
    _legacy(records)
    ledger.write_text(
        "\n".join(json.dumps(row) for row in (_event("started"), _event("completed")))
        + "\n",
        encoding="utf-8",
    )
    trial29 = _event(
        "started", trial_id="financial-levels-trial29-reproduction"
    )
    trial29["trial_count"] = "28 -> 29"
    with pytest.raises(events.FinancialEventError, match="execution_failed"):
        events.append_trial29_started(trial29, records_root=records, path=ledger)

    ledger.write_text(
        "\n".join(
            json.dumps(row)
            for row in (_event("started"), _event("execution_failed"), trial29)
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(events.FinancialEventError, match="already has an event"):
        events.append_trial29_started(trial29, records_root=records, path=ledger)
