from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from invest_ml.train import t3_v2_successor_attempt2 as attempt2
from invest_ml.train.t3_v2_successor import T3V2SuccessorError


def _resign(value: dict) -> None:
    unsigned = dict(value)
    unsigned.pop("sha256", None)
    value["sha256"] = attempt2.canonical_sha256(unsigned)


def test_attempt1_terminal_exact_set_is_required() -> None:
    predecessor = attempt2.verify_attempt1()
    assert predecessor["candidate"]["sha256"] == attempt2.ATTEMPT1_CANDIDATE_SHA256
    assert predecessor["incident"]["sha256"] == attempt2.ATTEMPT1_INCIDENT_SHA256
    assert predecessor["state"][-1]["sha256"] == attempt2.ATTEMPT1_TERMINAL_EVENT_SHA256


def test_authorization_bound_identity_is_not_a_new_trial() -> None:
    authorization = attempt2.build_authorization()
    identity = attempt2.build_identity(
        producer_commit=attempt2.current_commit(), authorization=authorization
    )
    attempt2.validate_identity(identity, authorization)
    assert authorization["authorization_statement"] == "授權建立新的 successor parity attempt"
    assert identity["candidate_sha256"] == attempt2.ATTEMPT1_CANDIDATE_SHA256
    assert identity["counts_as_trial"] is False
    assert identity["refit_performed"] is False

    changed_authorization = copy.deepcopy(authorization)
    changed_authorization["scope"]["judge_calls"] = 2
    _resign(changed_authorization)
    with pytest.raises(T3V2SuccessorError, match="authorization mismatch"):
        attempt2.build_identity(
            producer_commit=attempt2.current_commit(),
            authorization=changed_authorization,
        )

    for key, changed_value in (
        ("candidate_sha256", "0" * 64),
        ("counts_as_trial", True),
        ("refit_performed", True),
        ("attempt_number", 3),
    ):
        changed = copy.deepcopy(identity)
        changed[key] = changed_value
        _resign(changed)
        with pytest.raises(T3V2SuccessorError, match="identity mismatch"):
            attempt2.validate_identity(changed, authorization)


def test_restore_offered_frame_repairs_canonical_json_key_order() -> None:
    golden = attempt2.load_golden()["offered"]
    assert tuple(golden[0]) != attempt2.ROW_COLUMNS
    frame = attempt2.restore_offered_frame(golden)
    assert tuple(frame.columns) == attempt2.ROW_COLUMNS
    from invest_ml.train.t3_v2_parity import judge_offered_frame

    judge_offered_frame(frame)


def test_attempt2_state_machine_has_durable_call_boundary(tmp_path: Path) -> None:
    path = tmp_path / "state.jsonl"
    identity_sha = "a" * 64
    for state in (
        "identity_sealed", "preflight_passed", "judge_call_committed", "parity_passed",
    ):
        attempt2.append_state(
            state, identity_sha256=identity_sha, evidence={}, path=path
        )
    assert [event["state"] for event in attempt2.read_state(path)] == [
        "identity_sealed", "preflight_passed", "judge_call_committed", "parity_passed",
    ]
    with pytest.raises(T3V2SuccessorError, match="illegal"):
        attempt2.append_state(
            "judge_call_committed", identity_sha256=identity_sha, evidence={}, path=path
        )


def test_marker_without_result_becomes_terminal_without_judge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    state = tmp_path / "state.jsonl"
    incident = tmp_path / "incident"
    identity_sha = "b" * 64
    for status in ("identity_sealed", "preflight_passed", "judge_call_committed"):
        attempt2.append_state(
            status, identity_sha256=identity_sha, evidence={}, path=state
        )
    monkeypatch.setattr(attempt2, "STATE_PATH", state)
    monkeypatch.setattr(attempt2, "INCIDENT_DIR", incident)
    monkeypatch.setattr(attempt2, "PARITY_DIR", tmp_path / "parity")
    monkeypatch.setattr(attempt2, "_assert_clean", lambda: None)
    monkeypatch.setattr(
        attempt2,
        "prepare_precall",
        lambda **_: pytest.fail("precall or judge path must not run"),
    )
    result = attempt2.run_once()
    assert result["blocker_code"] == "judge_call_interrupted"
    assert attempt2.read_state(state)[-1]["state"] == "judge_execution_failed"


def test_committed_marker_reconciles_published_pass_without_judge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    state = tmp_path / "state.jsonl"
    parity = tmp_path / "parity"
    parity.mkdir()
    identity_sha = "c" * 64
    artifacts = {
        "request.json": {"request": 1},
        "judge-trades.json": [],
        "judge-equity.json": [],
        "judge-metrics.json": {},
    }
    for name, payload in artifacts.items():
        (parity / name).write_bytes(attempt2._canonical_bytes(payload))
    result = {
        "schema": attempt2.RESULT_SCHEMA,
        "attempt_id": attempt2.ATTEMPT_ID,
        "status": "parity_passed",
        "engineering_oracle_only": True,
        "counts_as_trial": False,
        "refit_performed": False,
        "confirmation": False,
        "formal_verdict": False,
        "prospective_outcome_accessed": False,
        "infrastructure_side_effects": False,
        "identity_sha256": identity_sha,
        "authorization_sha256": "d" * 64,
        "precall_sha256": "e" * 64,
        "candidate_sha256": attempt2.ATTEMPT1_CANDIDATE_SHA256,
        "judge": {},
        "comparisons": {
            "trade_count": True, "trade_ledger": True,
            "daily_equity": True, "raw_metrics": True,
        },
        "legacy": {},
        "replay": {},
        "files": {
            name: attempt2.hashlib.sha256(attempt2._canonical_bytes(payload)).hexdigest()
            for name, payload in artifacts.items()
        },
    }
    result["sha256"] = attempt2.canonical_sha256(result)
    (parity / "result.json").write_bytes(attempt2._canonical_bytes(result))
    for status in ("identity_sealed", "preflight_passed", "judge_call_committed"):
        attempt2.append_state(
            status, identity_sha256=identity_sha, evidence={}, path=state
        )
    monkeypatch.setattr(attempt2, "STATE_PATH", state)
    monkeypatch.setattr(attempt2, "PARITY_DIR", parity)
    monkeypatch.setattr(attempt2, "_assert_clean", lambda: None)
    monkeypatch.setattr(
        attempt2,
        "prepare_precall",
        lambda **_: pytest.fail("judge path must not run"),
    )
    assert attempt2.run_once() == result
    assert attempt2.read_state(state)[-1]["state"] == "parity_passed"


def test_formal_execution_is_prohibited() -> None:
    with pytest.raises(T3V2SuccessorError, match="engineering parity only"):
        attempt2.main(["--formal-execution"])
