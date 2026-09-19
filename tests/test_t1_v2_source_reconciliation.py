from __future__ import annotations

import copy
import json

import pytest

from invest_ml.train import freeze_t1_v2_source_reconciliation as source


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _resign(payload):
    unsigned = dict(payload)
    unsigned.pop("sha256", None)
    payload["sha256"] = source._digest(unsigned)


def test_live_reconciliation_has_exact_v1_candidates_and_raw_identity() -> None:
    baseline = _load(source.BASELINE_PATH)
    payload = _load(source.OUTPUT_PATH)

    source.validate_payload(payload)
    assert source.candidate_sets(baseline) == payload["candidate_sets"]
    assert len(payload["lending"]) == 18
    assert all(row["window_zero_activity_attested"] for row in payload["lending"])
    assert [row["symbol"] for row in payload["chip"]] == ["1585", "1814"]
    assert all(row["projection_exact_match"] for row in payload["chip"])
    assert all(row["safe_backfill_available"] is False for row in payload["chip"])


def test_lending_attestation_mutation_fails_closed() -> None:
    payload = _load(source.OUTPUT_PATH)
    payload["lending"][0]["window_zero_activity_attested"] = False
    _resign(payload)

    with pytest.raises(source.SourceReconciliationError, match="attestation"):
        source.validate_payload(payload)


def test_chip_projection_mutation_fails_closed() -> None:
    payload = _load(source.OUTPUT_PATH)
    payload["chip"][0]["projection_exact_match"] = False
    _resign(payload)

    with pytest.raises(source.SourceReconciliationError, match="projection"):
        source.validate_payload(payload)


def test_open_candidate_shape_fails_closed() -> None:
    payload = copy.deepcopy(_load(source.OUTPUT_PATH))
    payload["candidate_sets"]["broker"] = []
    payload["candidate_sets_sha256"] = source._digest(payload["candidate_sets"])
    _resign(payload)

    with pytest.raises(source.SourceReconciliationError, match="open shape"):
        source.validate_payload(payload)
