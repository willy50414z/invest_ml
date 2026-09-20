"""Preparation-only state, calendar, reservation and handoff contracts."""

from __future__ import annotations

import copy
from datetime import date, timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from invest_ml.adjudicate.portfolio_contract import (
    BASE_RESEARCH_LINEAGE,
    V2_JUDGE_API,
    V2_JUDGE_SCHEMA,
    V2_PINNED_JUDGE_COMMIT,
)
from invest_ml.train import t3_v2_cutover as cutover
from invest_ml.train.t3_v2_candidate import FAMILY_LINEAGE


def test_preparation_state_is_append_only_and_cannot_skip(tmp_path) -> None:
    ledger = tmp_path / "state.jsonl"
    first = cutover.append_state(
        ledger, "draft", {"input_sha256": "a" * 64},
        occurred_at="2026-09-20T00:00:00+00:00",
    )
    same = cutover.append_state(
        ledger, "draft", {"input_sha256": "a" * 64},
        occurred_at="2099-01-01T00:00:00+00:00",
    )
    assert same == first
    with pytest.raises(cutover.T3V2CutoverError, match="reconciliation"):
        cutover.append_state(ledger, "draft", {"input_sha256": "b" * 64})
    with pytest.raises(cutover.T3V2CutoverError, match="illegal"):
        cutover.append_state(ledger, "parity_passed", {"sha256": "c" * 64})
    cutover.append_state(ledger, "dependency_ready", {"sha256": "d" * 64})
    assert [event["state"] for event in cutover.read_state(ledger)] == [
        "draft", "dependency_ready",
    ]


def test_state_chain_rejects_mutation(tmp_path) -> None:
    ledger = tmp_path / "state.jsonl"
    cutover.append_state(ledger, "draft", {"sha256": "a" * 64})
    event = json.loads(ledger.read_text(encoding="utf-8"))
    event["evidence"]["sha256"] = "b" * 64
    ledger.write_text(json.dumps(event) + "\n", encoding="utf-8")
    with pytest.raises(cutover.T3V2CutoverError, match="chain"):
        cutover.read_state(ledger)


def test_burned_calendar_mechanically_fixes_n_and_future_rule() -> None:
    burned = cutover.SUCCESSOR_ROOT / "parity" / "judge-equity.json"
    template = cutover.derive_window_rule(burned)
    assert template["calendar"]["burned_session_count"] == 467
    assert template["decision_session_count"] == 447
    assert template["outcome_tail_sessions"] == 20
    assert template["start_boundary"] is None
    assert template["concrete_window"]["end"] is None
    assert template["outcome_access_permitted"] is False

    # 2026-01-30 + one day, then one calendar month => 2026-02-28.
    concrete = cutover.derive_window_rule(
        burned, reservation_committed_at="2026-01-30T23:00:00+00:00"
    )
    assert concrete["start_boundary"] == "2026-02-28"
    assert concrete["rule_identity_sha256"] == template["rule_identity_sha256"]
    assert concrete["concrete_window"]["end"] is None


def test_window_requires_n_plus_twenty_sessions_before_outcome_access() -> None:
    burned = cutover.SUCCESSOR_ROOT / "parity" / "judge-equity.json"
    start = date(2026, 10, 21)
    sessions = [(start + timedelta(days=index)).isoformat() for index in range(466)]
    incomplete = cutover.derive_window_rule(
        burned,
        reservation_committed_at="2026-09-20T00:00:00+00:00",
        future_sessions=sessions,
    )
    assert incomplete["concrete_window"]["end"] is not None
    assert incomplete["concrete_window"]["tail_end"] is None
    assert incomplete["outcome_access_permitted"] is False

    sessions.append((start + timedelta(days=466)).isoformat())
    complete = cutover.derive_window_rule(
        burned,
        reservation_committed_at="2026-09-20T00:00:00+00:00",
        future_sessions=sessions,
    )
    assert complete["concrete_window"]["complete"] is True
    assert complete["outcome_access_permitted"] is True


def _reservation(candidate_sha: str, window_sha: str) -> dict:
    return {
        "reservation_id": "extpf::trial29::prospective-t3-v2::r7",
        "lineage": FAMILY_LINEAGE,
        "research_line": cutover.RESEARCH_LINE,
        "serial": 7,
        "candidate_seal_sha256": candidate_sha,
        "window_rule_sha256": window_sha,
        "base_research_lineage": BASE_RESEARCH_LINEAGE,
        "judge": {
            "api": V2_JUDGE_API,
            "schema_version": V2_JUDGE_SCHEMA,
            "commit": V2_PINNED_JUDGE_COMMIT,
        },
        "prior_exact_set": [],
        "prior_exact_set_sha256": "f" * 64,
        "status": "reserved",
    }


def test_reservation_allows_only_hash_identical_reconciliation() -> None:
    reservation = _reservation("a" * 64, "b" * 64)
    cutover.validate_reservation(
        reservation, candidate_sha256="a" * 64, window_rule_sha256="b" * 64
    )
    conflict = copy.deepcopy(reservation)
    conflict["candidate_seal_sha256"] = "c" * 64
    with pytest.raises(cutover.T3V2CutoverError, match="conflict"):
        cutover.validate_reservation(
            conflict, candidate_sha256="a" * 64, window_rule_sha256="b" * 64
        )


def test_reserve_family_reads_committed_timestamp_and_reconciles() -> None:
    public = _reservation("a" * 64, "b" * 64)
    captured = {}

    def reserver(**kwargs):
        captured.update(kwargs)
        return public

    class Registry:
        def load_registry_db_config(self):
            return object()

        def connect(self, _config):
            return SimpleNamespace(close=lambda: None)

        def fetch_external_portfolio_reservation(self, _conn, **_kwargs):
            return {
                **public,
                "reserved_at": "2026-09-20T01:02:03+00:00",
            }

    result = cutover.reserve_family(
        reserver=reserver,
        registry_adapter=Registry(),
        candidate_sha256="a" * 64,
        window_rule_sha256="b" * 64,
    )
    assert captured["lineage"] == FAMILY_LINEAGE
    assert captured["base_research_lineage"] == BASE_RESEARCH_LINEAGE
    assert result["reserved_at"] == "2026-09-20T01:02:03+00:00"


def test_successor_candidate_and_cutover_bind_v2_identity(tmp_path) -> None:
    parity = cutover.verify_successor_parity()
    assert parity["sha256"] == cutover.EXPECTED_SUCCESSOR_RESULT_SHA256
    window = cutover.derive_window_rule(
        cutover.SUCCESSOR_ROOT / "parity" / "judge-equity.json"
    )
    candidate = cutover.build_candidate_seal(
        producer_commit="1" * 40, window_rule=window
    )
    assert candidate["judge"]["api"] == V2_JUDGE_API
    declared = cutover.stage_candidate(tmp_path / "candidate", candidate)
    assert "candidate-seal.json" in declared
    assert len([name for name in declared if name.startswith("trial29-bundle/")]) == 12
    assert len([name for name in declared if name.startswith("successor/")]) == 4


def test_future_handoff_separates_economic_gates_from_fdr() -> None:
    handoff = cutover.build_future_handoff({"sha256": "a" * 64})
    assert handoff["judge_calls"] == 1
    assert handoff["null"] == {
        "method": "within_day_rank_preserving_portfolio_replay/v2",
        "B": 10_000,
        "seed": 29,
        "alternative": "greater",
        "statistic": "net_total_return",
    }
    assert handoff["basic_strategy_gates"]["win_rate"] == {
        "operator": ">", "value": 0.40,
    }
    assert handoff["formal_fdr"]["separate_from_basic_strategy_success"] is True
    assert handoff["formal_fdr"]["all_pass_and_fail_consume_reservation"] is True
    assert handoff["reconciliation"]["judge_rerun_permitted"] is False
    assert set(handoff["terminal_incident_reasons"]) >= {
        "zero_signal", "source_gap", "pit_gap", "family_conflict",
        "outcome_access_exception",
    }


def test_future_state_rejects_skips_rerun_and_second_p_value() -> None:
    cutover.validate_future_transition(None, "ready")
    cutover.validate_future_transition("ready", "outcome_access_started")
    cutover.validate_future_transition("outcome_access_started", "adjudicated_unbooked")
    cutover.validate_future_transition("adjudicated_unbooked", "booked_pass")
    cutover.validate_future_transition("adjudicated_unbooked", "booked_fail")
    with pytest.raises(cutover.T3V2CutoverError):
        cutover.validate_future_transition("ready", "adjudicated_unbooked")
    with pytest.raises(cutover.T3V2CutoverError):
        cutover.validate_future_transition(
            "adjudicated_unbooked", "adjudicated_unbooked",
            same_payload_sha256=False,
        )
    with pytest.raises(cutover.T3V2CutoverError):
        cutover.validate_future_transition("booked_pass", "outcome_access_started")


@pytest.mark.parametrize("command", ["formal-execution", "judge"])
def test_cli_refuses_formal_execution(command, capsys) -> None:
    with pytest.raises(SystemExit):
        cutover.main([command])
    assert "future execution change" in capsys.readouterr().err
