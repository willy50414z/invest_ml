"""Trial 29 successor identity, namespace, state and golden tests."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import subprocess

import pytest

from invest_ml.adjudicate import portfolio_contract as contract
from invest_ml.train import t3_v2_successor as successor
from invest_ml.train import t3_v2_successor_parity as parity


def _resign(value: dict) -> None:
    unsigned = dict(value)
    unsigned.pop("sha256", None)
    value["sha256"] = successor.canonical_sha256(unsigned)


def test_v2_contract_is_closed_and_commit_pinned() -> None:
    request = {
        "schema": contract.V2_REQUEST_SCHEMA,
        "candidate_seal_sha256": "a" * 64,
        "offered_payload": {
            "schema": contract.V2_OFFERED_PAYLOAD_SCHEMA,
            "sha256": "b" * 64,
            "row_count": 1,
        },
        "market_data": {
            "schema": contract.V2_MARKET_DATA_SCHEMA,
            "sha256": "c" * 64,
            "source_fingerprint": "d" * 64,
            "universe_fingerprint": "e" * 64,
        },
        "portfolio_policy": contract.V2_PORTFOLIO_POLICY,
        "null": {
            "method": contract.V2_NULL_METHOD,
            "B": 10_000,
            "seed": 29,
            "alternative": "greater",
            "statistic": contract.STATISTIC,
        },
        "judge": {
            "api": contract.V2_JUDGE_API,
            "schema_version": contract.V2_JUDGE_SCHEMA,
            "commit": contract.V2_PINNED_JUDGE_COMMIT,
        },
    }
    contract.validate_v2_request(request)
    changed = copy.deepcopy(request)
    changed["judge"]["commit"] = "0" * 40
    with pytest.raises(contract.PortfolioContractError, match="identity"):
        contract.validate_v2_request(changed)
    changed = copy.deepcopy(request)
    changed["portfolio_policy"].pop("arithmetic_identity")
    with pytest.raises(contract.PortfolioContractError, match="policy"):
        contract.validate_v2_request(changed)


def test_live_predecessor_and_golden_are_exact() -> None:
    predecessor = successor.verify_predecessor()
    assert predecessor["baseline"]["trial"]["trial_count"] == "28 -> 29"
    assert predecessor["result"]["status"] == "candidate_identity_mismatch"
    golden = parity.load_golden()
    assert len(golden["offered"]) == 1025
    assert len(golden["trades"]) == 212


def test_landed_judge_v2_dependency_is_clean_and_complete(tmp_path: Path) -> None:
    report = successor.inspect_judge_v2_dependency()
    assert report["status"] == "ready"
    assert report["missing_capabilities"] == []
    assert report["expected_commit"] == contract.V2_PINNED_JUDGE_COMMIT
    assert report["checks"]["working_tree_clean"] is True
    assert report["checks"]["pinned_commit_ancestor"] is True
    assert report["checks"]["pinned_judge_tree_unchanged"] is True
    invest_lab_root = successor.REPO_ROOT.parent / "invest_lab"
    assert report["invest_lab_commit"] == subprocess.run(
        ("git", "rev-parse", "HEAD"),
        cwd=invest_lab_root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    blocked = successor.inspect_judge_v2_dependency(tmp_path / "missing")
    assert blocked["status"] == "blocked"
    blocker = successor.dependency_blocker(blocked)
    assert blocker["blocker_code"] == successor.DEPENDENCY_BLOCKER_CODE


def test_successor_candidate_preserves_ml_bytes_and_is_not_a_trial() -> None:
    candidate = successor.build_successor_candidate(
        producer_commit=successor.current_commit()
    )
    successor.validate_successor_candidate(candidate)
    assert candidate["trial_number"] == 29
    assert candidate["counts_as_trial"] is False
    assert candidate["refit_performed"] is False
    assert candidate["ml_identity"]["model_sha256"] == successor.EXPECTED_MODEL_SHA256
    assert len(candidate["ml_identity"]["feature_order"]) == 16

    for path, value in (
        (("ml_identity", "threshold"), 0.5),
        (("ml_identity", "feature_order"), list(reversed(candidate["ml_identity"]["feature_order"]))),
        (("ml_identity", "model_order"), list(reversed(candidate["ml_identity"]["model_order"]))),
        (("counts_as_trial",), True),
        (("refit_performed",), True),
    ):
        changed = copy.deepcopy(candidate)
        target = changed
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        _resign(changed)
        with pytest.raises(successor.T3V2SuccessorError, match="identity"):
            successor.validate_successor_candidate(changed)


def test_publisher_is_exact_set_no_clobber_and_rejects_symlink(tmp_path: Path) -> None:
    root = tmp_path / "successor" / "identity"
    payload = {"candidate.json": {"value": 1}}
    first = successor.publish_exact_set(root, payload)
    assert successor.publish_exact_set(root, payload) == first
    with pytest.raises(successor.T3V2SuccessorError, match="bytes differ"):
        successor.publish_exact_set(root, {"candidate.json": {"value": 2}})

    link_root = tmp_path / "linked"
    link_root.mkdir()
    os.symlink("missing", link_root / "candidate.json")
    with pytest.raises(successor.T3V2SuccessorError, match="bytes differ"):
        successor.publish_exact_set(link_root, payload)

    with pytest.raises(successor.T3V2SuccessorError, match="v1 namespace"):
        successor.publish_exact_set(successor.PREDECESSOR_DIR, payload)


def test_successor_lock_and_append_only_state(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    with successor.SuccessorCoordinatorLock(lock):
        with pytest.raises(successor.T3V2SuccessorError, match="already active"):
            with successor.SuccessorCoordinatorLock(lock):
                raise AssertionError("unreachable")

    state = tmp_path / "state.jsonl"
    successor.append_state(
        state, "identity_sealed", candidate_sha256="a" * 64, evidence={}
    )
    successor.append_state(
        state, "parity_started", candidate_sha256="a" * 64, evidence={}
    )
    successor.append_state(
        state, "parity_passed", candidate_sha256="a" * 64, evidence={}
    )
    assert [event["state"] for event in successor.read_state(state)] == [
        "identity_sealed", "parity_started", "parity_passed",
    ]
    with pytest.raises(successor.T3V2SuccessorError, match="illegal"):
        successor.append_state(
            state, "reserved", candidate_sha256="a" * 64, evidence={}
        )


def test_formal_execution_flag_is_hard_stopped() -> None:
    with pytest.raises(successor.T3V2SuccessorError, match="future OpenSpec"):
        parity.main(["--formal-execution"])


def test_golden_json_restores_sealed_producer_column_order() -> None:
    frame = parity.pd.DataFrame(parity.load_golden()["offered"], columns=parity.ROW_COLUMNS)
    assert tuple(frame.columns) == parity.ROW_COLUMNS
    parity.judge_offered_frame(frame)


def test_started_without_result_records_terminal_ambiguous_incident(
    monkeypatch, tmp_path: Path,
) -> None:
    state = tmp_path / "state.jsonl"
    incident_dir = tmp_path / "incident"
    result_dir = tmp_path / "parity"
    candidate_sha = "a" * 64
    successor.append_state(
        state, "identity_sealed", candidate_sha256=candidate_sha, evidence={}
    )
    successor.append_state(
        state, "parity_started", candidate_sha256=candidate_sha, evidence={}
    )
    monkeypatch.setattr(parity, "STATE_PATH", state)
    monkeypatch.setattr(parity, "INCIDENT_DIR", incident_dir)
    monkeypatch.setattr(parity, "PARITY_DIR", result_dir)
    incident = parity.record_prejudge_ambiguous_incident()
    assert incident["blocker_code"] == "parity_execution_ambiguous"
    assert incident["result_absent"] is True
    assert incident["judge_call_unproven_by_durable_counter"] is True
    assert successor.read_state(state)[-1]["state"] == "parity_execution_ambiguous"
    assert (incident_dir / "incident.json").is_file()


def test_published_parity_reconciles_without_judge(monkeypatch, tmp_path: Path) -> None:
    result = {
        "schema": parity.PARITY_SCHEMA,
        "status": "parity_passed",
        "engineering_oracle_only": True,
        "counts_as_trial": False,
        "confirmation": False,
        "diagnostic_only": True,
        "prospective_outcome_accessed": False,
        "candidate_sha256": "a" * 64,
        "predecessor_result_sha256": "b" * 64,
        "judge": {},
        "comparisons": {
            "trade_count": True, "trade_ledger": True,
            "daily_equity": True, "raw_metrics": True,
        },
        "legacy": {},
        "replay": {},
        "files": {"request.json": "c" * 64},
    }
    result["sha256"] = parity.hashlib.sha256(parity._canonical_bytes(result)).hexdigest()
    root = tmp_path / "parity"
    root.mkdir()
    (root / "request.json").write_bytes(b"different")
    result["files"]["request.json"] = parity.hashlib.sha256(b"different").hexdigest()
    result["sha256"] = parity.hashlib.sha256(
        parity._canonical_bytes({k: v for k, v in result.items() if k != "sha256"})
    ).hexdigest()
    (root / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(parity, "PARITY_DIR", root)
    monkeypatch.setattr(parity, "_load_panel", lambda *_: pytest.fail("judge path ran"))
    assert parity.run_once() == result
