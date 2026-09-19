"""Contract tests for the immutable T1-v1 failed-run baseline."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from invest_ml.train import t1_v1_failure_baseline as baseline


def _tracked_payload() -> dict:
    return json.loads(baseline.ARTIFACT_PATH.read_text(encoding="utf-8"))


def _resign(payload: dict) -> dict:
    payload["sha256"] = baseline.payload_sha256(payload)
    return payload


def test_tracked_baseline_is_self_consistent() -> None:
    payload = _tracked_payload()
    baseline.validate_payload(payload)
    assert payload["violation_summary"]["total"] == 186
    assert payload["violation_summary"]["out_of_window_derived"] == 88
    assert payload["violation_summary"]["non_out_of_window"] == 98
    assert payload["violation_summary"]["non_out_of_window_families"] == {
        "chip": 2,
        "financial": 48,
        "holding": 30,
        "lending": 18,
    }


def test_baseline_rejects_payload_hash_drift() -> None:
    payload = _tracked_payload()
    payload["status"] = "clean"
    with pytest.raises(baseline.T1V1BaselineError, match="schema/status"):
        baseline.validate_payload(payload)


def test_baseline_rejects_a_missing_violation_even_when_resigned() -> None:
    payload = _tracked_payload()
    payload["violation_multiset"].pop()
    _resign(payload)
    with pytest.raises(baseline.T1V1BaselineError, match="summary mismatch"):
        baseline.validate_payload(payload)


def test_baseline_rejects_a_duplicate_violation_even_when_resigned() -> None:
    payload = _tracked_payload()
    payload["violation_multiset"].append(copy.deepcopy(payload["violation_multiset"][0]))
    payload["violation_multiset"].sort(
        key=lambda row: (row["symbol"], row["source"], row["reason"])
    )
    _resign(payload)
    with pytest.raises(baseline.T1V1BaselineError, match="not unique"):
        baseline.validate_payload(payload)


def test_baseline_rejects_reinterpreting_the_v1_failure() -> None:
    payload = _tracked_payload()
    payload["canonical_run"]["readiness_outcome"] = "qualified_pass"
    _resign(payload)
    with pytest.raises(baseline.T1V1BaselineError, match="canonical run contract"):
        baseline.validate_payload(payload)


def test_publish_is_no_clobber(tmp_path: Path) -> None:
    payload = _tracked_payload()
    target = tmp_path / "baseline.json"
    baseline.publish(payload, target)
    assert target.read_text(encoding="utf-8").endswith("\n")

    changed = copy.deepcopy(payload)
    changed["canonical_run"]["run_id"] = "different"
    _resign(changed)
    with pytest.raises(baseline.T1V1BaselineError, match="refusing to overwrite"):
        baseline.publish(changed, target)


def test_live_evidence_matches_when_available() -> None:
    report = baseline.REPO_ROOT / baseline.REPORT_REL
    backup = baseline.REPO_ROOT / baseline.BACKUP_REL
    if not report.is_file() or not backup.is_file():
        pytest.skip("gitignored canonical evidence is not present in this checkout")
    payload = baseline.validate_live()
    assert payload["canonical_run"]["rerun_permitted"] is False
