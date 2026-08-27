"""S-3 annotation script tests."""

from __future__ import annotations

import json

from invest_ml.train import annotate_s3_findings as s3
from invest_ml.train.ledger import Trial, TrialLedger


def _seed_s3_ledger(path) -> TrialLedger:
    led = TrialLedger(path)
    led._append(
        Trial(
            trial_id=s3.AUDIT_LEGACY_TRIAL_IDS[0],
            created_at="2026-07-30T09:08:55+00:00",
            model_class="LGBMClassifier",
            feature_spec_id="specA",
            inner_metric={"select_lift": 0.0045},
            notes="holdout basket lift +0.0051 over 585 events (diagnostic)",
        )
    )
    led._append(
        Trial(
            trial_id=s3.AUDIT_LEGACY_TRIAL_IDS[1],
            created_at="2026-07-30T13:11:07+00:00",
            model_class="LGBMClassifier",
            feature_spec_id="specB",
            inner_metric={"select_lift": 0.0041},
            notes="controlled A/B: holdout lift price-only/chip/sector",
        )
    )
    led._append(
        Trial(
            trial_id=s3.BOOKED_TRIAL_ID,
            created_at="2026-07-30T13:26:10+00:00",
            model_class="LGBMClassifier",
            feature_spec_id="specB",
            status="adjudicated",
            signal_id=s3.SIGNAL_ID,
            verdict={
                "signal_id": s3.SIGNAL_ID,
                "p_value": 0.0001,
                "fdr_eligible": True,
                "model_sha256": s3.MODEL_SHA256,
            },
            booked=True,
            fdr_result={"batch_id": s3.BATCH_ID, "family_size_merged": 1},
        )
    )
    return led


def test_s3_annotation_dry_run_has_no_ledger_side_effect(tmp_path) -> None:
    ledger_path = tmp_path / "trials.jsonl"
    _seed_s3_ledger(ledger_path)
    before = ledger_path.read_text(encoding="utf-8")

    assert s3.run(ledger_path=ledger_path) == 0

    assert ledger_path.read_text(encoding="utf-8") == before


def test_s3_annotation_dry_run_can_emit_mirror_payload(tmp_path) -> None:
    ledger_path = tmp_path / "trials.jsonl"
    payload_path = tmp_path / "s3-registry-mirror-payload.json"
    _seed_s3_ledger(ledger_path)
    before = ledger_path.read_text(encoding="utf-8")

    assert s3.run(ledger_path=ledger_path, emit_mirror_payload=payload_path) == 0

    assert ledger_path.read_text(encoding="utf-8") == before
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    assert payload["batch_id"] == s3.BATCH_ID
    assert payload["signal_id"] == s3.SIGNAL_ID
    assert payload["model_sha256"] == s3.MODEL_SHA256
    assert payload["credibility_patch"]["status"] == "not_credible"
    assert s3.EVIDENCE_REF in payload["evidence_refs"]


def test_s3_annotation_apply_is_append_only_and_idempotent(tmp_path) -> None:
    ledger_path = tmp_path / "trials.jsonl"
    led = _seed_s3_ledger(ledger_path)
    original_lines = ledger_path.read_text(encoding="utf-8").splitlines()

    assert s3.run(apply=True, ledger_path=ledger_path) == 0

    after_first = ledger_path.read_text(encoding="utf-8").splitlines()
    assert after_first[: len(original_lines)] == original_lines
    assert len(after_first) == len(original_lines) + 3
    summary = led.summary()
    assert summary["booked"] == 1
    assert summary["booked_not_credible"] == 1
    assert summary["audited_unclassified_trials"] == 2
    assert summary["multiple_testing_unknown_trials"] == 0
    assert led.multiple_testing_spent() == 0

    assert s3.run(apply=True, ledger_path=ledger_path) == 0
    assert ledger_path.read_text(encoding="utf-8").splitlines() == after_first
