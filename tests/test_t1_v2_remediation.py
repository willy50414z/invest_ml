from __future__ import annotations

import json

import pytest

from invest_ml.train import t1_v2_remediation as remediation


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _resign(payload):
    unsigned = dict(payload)
    unsigned.pop("sha256", None)
    payload["sha256"] = remediation._digest(unsigned)


def test_live_ledger_conserves_all_186_rows() -> None:
    baseline = _load(remediation.BASELINE_PATH)
    payload = _load(remediation.OUTPUT_PATH)

    remediation.validate_ledger(payload, baseline=baseline, repo_root=remediation.REPO_ROOT)
    assert payload["baseline_violation_count"] == 186
    assert payload["summary"] == {
        "known_holding_residual_exact_match": 17,
        "non_applicable_with_independent_evidence": 90,
        "still_blocking": 61,
        "window_zero_activity_attested": 18,
    }
    assert payload["readiness_preflight"] == {
        "holding_only": False,
        "ok": False,
        "reason": "non_holding_coverage_unresolved",
    }


def test_duplicate_or_missing_violation_fails_closed() -> None:
    baseline = _load(remediation.BASELINE_PATH)
    payload = _load(remediation.OUTPUT_PATH)
    payload["rows"][-1] = dict(payload["rows"][0])
    _resign(payload)

    with pytest.raises(remediation.RemediationError, match="canonical violation multiset"):
        remediation.validate_ledger(payload, baseline=baseline)


def test_reason_rewrite_fails_closed() -> None:
    baseline = _load(remediation.BASELINE_PATH)
    payload = _load(remediation.OUTPUT_PATH)
    payload["rows"][0]["reason"] = "rewritten"
    _resign(payload)

    with pytest.raises(remediation.RemediationError, match="canonical violation multiset"):
        remediation.validate_ledger(payload, baseline=baseline)


def test_unknown_disposition_fails_closed() -> None:
    baseline = _load(remediation.BASELINE_PATH)
    payload = _load(remediation.OUTPUT_PATH)
    payload["rows"][0]["disposition"] = "whitelist"
    payload["summary"] = {
        row: count for row, count in payload["summary"].items()
    }
    _resign(payload)

    with pytest.raises(remediation.RemediationError, match="open disposition"):
        remediation.validate_ledger(payload, baseline=baseline)


def test_evidence_hash_drift_fails_closed(tmp_path) -> None:
    baseline = _load(remediation.BASELINE_PATH)
    payload = _load(remediation.OUTPUT_PATH)
    payload["artifacts"]["baseline"]["sha256"] = "0" * 64
    _resign(payload)

    with pytest.raises(remediation.RemediationError, match="bytes drifted"):
        remediation.validate_ledger(
            payload,
            baseline=baseline,
            repo_root=remediation.REPO_ROOT,
        )
