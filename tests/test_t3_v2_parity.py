"""Burned-window parity evidence and terminal blocker tests."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from invest_ml.train import t3_v2_parity as parity
from invest_ml.train.t3_v2_candidate import canonical_sha256


def _failed_result() -> dict[str, object]:
    result: dict[str, object] = {
        "schema": parity.PARITY_SCHEMA,
        "status": parity.PARITY_BLOCKER_CODE,
        "engineering_oracle_only": True,
        "counts_as_trial": False,
        "confirmation": False,
        "prospective_outcome_accessed": False,
        "candidate": {"sha256": "a" * 64},
        "comparisons": {
            "daily_equity": False,
            "raw_metrics": False,
            "trade_count": True,
            "trade_ledger": False,
        },
    }
    result["sha256"] = canonical_sha256(result)
    return result


def test_failed_result_builds_a_terminal_no_further_action_blocker() -> None:
    result = _failed_result()
    blocker = parity.build_parity_blocker(result)
    parity.validate_parity_blocker(blocker, result)

    assert blocker["terminal"] is True
    assert blocker["blocker_code"] == "candidate_identity_mismatch"
    assert blocker["failed_comparisons"] == [
        "daily_equity", "raw_metrics", "trade_ledger",
    ]
    assert blocker["prospective_outcome_accessed"] is False
    assert "prospective_cutover" in blocker["prohibited_actions"]


def test_publish_failed_parity_is_idempotent_and_no_clobber(tmp_path: Path) -> None:
    result = _failed_result()
    result["_artifacts"] = {"offered-scores.json": [{"score": 0.5}]}
    destination = tmp_path / "parity"

    parity.publish_parity(result, destination)
    parity.publish_parity(result, destination)
    assert (destination / "blocker.json").is_file()

    changed = copy.deepcopy(result)
    changed["_artifacts"] = {"offered-scores.json": [{"score": 0.6}]}
    with pytest.raises(parity.T3V2ParityError, match="refusing to overwrite"):
        parity.publish_parity(changed, destination)


def test_tracked_failed_parity_evidence_is_hash_bound() -> None:
    root = parity.PARITY_DIR
    result = json.loads((root / "result.json").read_text(encoding="utf-8"))
    blocker = json.loads((root / "blocker.json").read_text(encoding="utf-8"))
    parity.validate_parity_result(result)
    parity.validate_parity_blocker(blocker, result)

    assert result["status"] == parity.PARITY_BLOCKER_CODE
    assert result["legacy"]["trade_count"] == 212
    assert result["judge"]["trade_count"] == 212
    assert result["prospective_outcome_accessed"] is False
    for name, expected in result["files"].items():
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == expected
