"""invest_ml.train T6 TrialLedger."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from invest_ml.feature.build import default_feature_spec
from invest_ml.train.ledger import (
    LedgerError,
    Trial,
    TrialLedger,
    credibility_status,
    feature_spec_id,
    holdout_mask_available,
    trial_kind,
)

SELECT_RANGE = ("2021-02-01", "2021-12-31")
HOLDOUT_RANGE = ("2022-02-01", "2023-12-31")


def _eligible_result(
    signal_id="m1",
    p=0.01,
    eligible=True,
    *,
    artifact_path=None,
    repos=None,
    data_sha256=None,
    storage=None,
):
    manifest = {"model": {"sha256": "deadbeef"}}
    if artifact_path is not None:
        manifest["model"]["artifact_path"] = str(artifact_path)
    if repos is not None:
        manifest["repos"] = repos
    if data_sha256 is not None:
        manifest["data"] = {"sha256": data_sha256}
    if storage is not None:
        manifest["storage"] = storage
    return {
        "signal_id": signal_id,
        "p_value": p,
        "horizon": "10D",
        "direction": "long",
        "n": 20,
        "observed_mean": 0.01,
        "null_mean": 0.0,
        "null_std": 0.02,
        "metrics": {"profit_factor": 1.5},
        "exit_managed": False,
        "fdr_eligible": eligible,
        "reproducible": eligible,
        "manifest": manifest,
    }


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _write_component(path, payload: bytes) -> dict[str, str]:
    path.write_bytes(payload)
    return {"path": path.name, "sha256": _sha256(payload)}


def _storage_for_refs(refs: dict[str, dict[str, str]]) -> dict:
    objects = [
        {
            "path": ref["path"],
            "key": f"durable-prefix/{ref['path']}",
            "sha256": ref["sha256"],
        }
        for ref in refs.values()
        if ref is not None
    ]
    return {
        "bucket": "test-bucket",
        "prefix": "durable-prefix",
        "s3_uri": "s3://test-bucket/durable-prefix/",
        "console_url": "http://minio.test/browser/test-bucket/durable-prefix/",
        "object_count": len(objects),
        "objects": objects,
        "uploaded_at": "2026-08-26T00:00:00+00:00",
    }


def _record_readiness(
    led: TrialLedger,
    *,
    model_class: str = "A",
    feature_spec: str = "s",
    trial_id: str | None = None,
    params: dict | None = None,
) -> Trial:
    kwargs = {}
    if trial_id is not None:
        kwargs["trial_id"] = trial_id
    return led.record(
        model_class=model_class,
        feature_spec=feature_spec,
        params=params,
        inner_metric={"kind": "readiness", "holdout_look": False},
        **kwargs,
    )


def _record_select(
    led: TrialLedger,
    *,
    trial_id: str = "select",
    holdout_look: bool = False,
) -> Trial:
    return led.record(
        model_class="selector",
        feature_spec="specA",
        trial_id=trial_id,
        select_range=SELECT_RANGE,
        holdout_range=HOLDOUT_RANGE,
        inner_metric={
            "kind": "select",
            "holdout_look": holdout_look,
            "select_lift": 0.01,
        },
    )


def _append_legacy_unclassified(
    led: TrialLedger,
    *,
    trial_id: str = "legacy",
    inner_metric: dict | None = None,
) -> Trial:
    return led._append(
        Trial(
            trial_id=trial_id,
            created_at="2026-01-01T00:00:00+00:00",
            model_class="legacy-model",
            feature_spec_id="specA",
            inner_metric=inner_metric or {"select_fired": 777, "select_lift": 0.0045},
        )
    )


def _artifact_with_policy(
    tmp_path,
    *,
    scaler: bool = False,
    holdout_mask: bool = False,
    storage: bool = True,
) -> tuple:
    artifact_dir = tmp_path / "artifact"
    artifact_dir.mkdir()

    refs: dict[str, dict[str, str] | None] = {
        "policy": _write_component(artifact_dir / "policy.bin", b"policy-bytes"),
        "scaler": None,
    }
    paths = {"policy": artifact_dir / "policy.bin"}
    if scaler:
        refs["scaler"] = _write_component(
            artifact_dir / "scaler.json", b'{"mean": 0.0}'
        )
        paths["scaler"] = artifact_dir / "scaler.json"
    if holdout_mask:
        refs["holdout_mask"] = _write_component(
            artifact_dir / "holdout_mask.json", b"[]"
        )
        paths["holdout_mask"] = artifact_dir / "holdout_mask.json"

    manifest = {k: v for k, v in refs.items() if v is not None}
    if "scaler" not in manifest:
        manifest["scaler"] = None
    artifact = artifact_dir / "artifact.json"
    artifact.write_text(json.dumps(manifest), encoding="utf-8")
    evidence = _storage_for_refs(refs) if storage else None
    return artifact, evidence, refs, paths


# ── local counting ──────────────────────────────────────────────────────────


def test_record_counts_every_trial(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    for i in range(3):
        _record_readiness(
            led, model_class="LGBM", feature_spec="specA", params={"lr": i}
        )
    assert led.summary()["tried"] == 3
    assert len(led.all()) == 3
    assert set(led.to_frame().columns) >= {"model_class", "status", "booked"}


def test_summary_tried_stays_legacy_entry_count_with_readiness(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    led.record(
        model_class="readiness-gate",
        feature_spec="specA",
        inner_metric={"kind": "readiness", "holdout_look": False},
    )
    _append_legacy_unclassified(led)

    summary = led.summary()

    assert summary["tried"] == 2
    assert len(led.all()) == 2
    assert summary["readiness_trials"] == 1
    assert summary["unclassified_trials"] == 1


def test_summary_classifies_trial_taxonomy(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    led.record(
        model_class="readiness-gate",
        feature_spec="specA",
        trial_id="readiness",
        inner_metric={"kind": "readiness", "holdout_look": False},
    )
    led.record(
        model_class="selector",
        feature_spec="specA",
        trial_id="select",
        select_range=SELECT_RANGE,
        holdout_range=HOLDOUT_RANGE,
        inner_metric={
            "kind": "select",
            "holdout_look": False,
            "select_lift": 0.01,
        },
    )
    led.record(
        model_class="holdout-check",
        feature_spec="specA",
        trial_id="holdout",
        inner_metric={"kind": "holdout", "holdout_look": True},
    )
    led._append(
        Trial(
            trial_id="booked",
            created_at="2026-01-01T00:00:00+00:00",
            model_class="finalist",
            feature_spec_id="specA",
            status="adjudicated",
            signal_id="sig",
            verdict={"fdr_eligible": True},
            booked=True,
            fdr_result={"verdict": "pass"},
        )
    )

    kinds = {trial.trial_id: trial_kind(trial) for trial in led.all()}
    summary = led.summary()

    assert kinds == {
        "readiness": "readiness",
        "select": "select",
        "holdout": "holdout",
        "booked": "booked",
    }
    assert summary["readiness_trials"] == 1
    assert summary["select_trials"] == 1
    assert summary["holdout_trials"] == 1
    assert summary["booked"] == 1
    assert summary["unclassified_trials"] == 0


def test_unmarked_entries_are_unclassified_not_guessed(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    _append_legacy_unclassified(
        led,
        inner_metric={"select_fired": 777, "select_lift": 0.0045},
    )

    trial = led.all()[0]
    summary = led.summary()

    assert trial_kind(trial) == "unclassified"
    assert summary["unclassified_trials"] == 1
    assert summary["readiness_trials"] == 0
    assert summary["select_trials"] == 0
    assert summary["holdout_trials"] == 0
    assert summary["booked"] == 0
    assert summary["multiple_testing_spent_lower_bound"] == 0
    assert summary["multiple_testing_unknown_trials"] == 1


def test_multiple_testing_spent_raises_on_unclassified_trials(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    led.record(
        model_class="readiness-gate",
        feature_spec="specA",
        trial_id="readiness",
        inner_metric={"kind": "readiness", "holdout_look": False},
    )
    _record_select(led, trial_id="select")
    _append_legacy_unclassified(led, trial_id="legacy")

    summary = led.summary()

    assert summary["multiple_testing_spent_lower_bound"] == 1
    assert summary["multiple_testing_unknown_trials"] == 1
    with pytest.raises(
        LedgerError,
        match="legacy.*inner_metric\\.kind",
    ):
        led.multiple_testing_spent()


def test_multiple_testing_spent_counts_select_when_fully_classified(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    led.record(
        model_class="readiness-gate",
        feature_spec="specA",
        inner_metric={"kind": "readiness", "holdout_look": False},
    )
    _record_select(led)
    led.record(
        model_class="holdout-check",
        feature_spec="specA",
        inner_metric={"kind": "holdout", "holdout_look": True},
    )

    assert led.multiple_testing_spent() == 1
    assert led.summary()["multiple_testing_spent_lower_bound"] == 1
    assert led.summary()["multiple_testing_unknown_trials"] == 0


def test_mark_not_credible_leaves_statistical_fields_and_denominator_unchanged(
    tmp_path,
) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    verdict = {
        "signal_id": "lgbm_pc_modreg_v3",
        "p_value": 0.0001,
        "fdr_eligible": True,
        "reproducible": True,
        "n": 585,
        "observed_mean": 0.0123,
        "null_mean": 0.001,
    }
    led._append(
        Trial(
            trial_id="bb5bd7cb5b11",
            created_at="2026-01-01T00:00:00+00:00",
            model_class="finalist",
            feature_spec_id="specA",
            status="adjudicated",
            signal_id="lgbm_pc_modreg_v3",
            verdict=verdict,
            booked=True,
            fdr_result={"denominator": 1, "fdr_reject": True},
        )
    )
    before = led.get("bb5bd7cb5b11")
    before_summary = led.summary()

    out = led.mark_not_credible(
        "bb5bd7cb5b11",
        reason="selection used holdout lift",
        evidence_ref="notes/reviews/2026-08-27-生死線-booked-verdict.md",
        decided_by="s3-test",
        decided_at="2026-08-27T00:00:00+00:00",
    )

    after = led.get("bb5bd7cb5b11")
    after_summary = led.summary()
    after_without_credibility = dict(after.verdict)
    after_without_credibility.pop("credibility")
    assert after_without_credibility == before.verdict
    assert out.booked is True
    assert after.booked is True
    assert after.fdr_result == before.fdr_result
    assert after_summary["booked"] == before_summary["booked"] == 1
    assert after_summary["fdr_eligible"] == before_summary["fdr_eligible"] == 1
    assert after_summary["booked_not_credible"] == 1
    assert credibility_status(after) == "not_credible"


def test_summary_booked_not_credible_vs_booked_credible(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    for trial_id in ("credible", "not-credible"):
        led._append(
            Trial(
                trial_id=trial_id,
                created_at="2026-01-01T00:00:00+00:00",
                model_class="finalist",
                feature_spec_id="specA",
                status="adjudicated",
                signal_id=trial_id,
                verdict={"fdr_eligible": True},
                booked=True,
            )
        )
    led.mark_not_credible(
        "not-credible",
        reason="selection used holdout lift",
        evidence_ref="notes/reviews/2026-08-27-生死線-booked-verdict.md",
        decided_by="s3-test",
        decided_at="2026-08-27T00:00:00+00:00",
    )

    summary = led.summary()

    assert summary["booked"] == 2
    assert summary["booked_credible"] == 1
    assert summary["booked_not_credible"] == 1


def test_multiple_testing_spent_unblocked_by_annotate_audit(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    _record_select(led, trial_id="select")
    _append_legacy_unclassified(led, trial_id="f5ec4d7770c3")
    led.annotate_audit(
        "f5ec4d7770c3",
        disposition="holdout_look_legacy",
        reason="notes say holdout basket lift",
        evidence_ref="notes/reviews/2026-08-27-生死線-booked-verdict.md",
        decided_by="s3-test",
        decided_at="2026-08-27T00:00:00+00:00",
    )

    assert trial_kind(led.get("f5ec4d7770c3")) == "unclassified"
    assert led.multiple_testing_spent() == 1
    assert led.summary()["unclassified_trials"] == 1
    assert led.summary()["audited_unclassified_trials"] == 1
    assert led.summary()["multiple_testing_unknown_trials"] == 0


@pytest.mark.parametrize(
    "audit",
    [
        {},
        {"disposition": "unknown", "reason": "x", "evidence_ref": "y", "decided_by": "z", "decided_at": "t"},
        {"disposition": "holdout_look_legacy", "reason": "x", "decided_by": "z", "decided_at": "t"},
    ],
)
def test_invalid_audit_does_not_unblock_multiple_testing_spent(tmp_path, audit) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    _append_legacy_unclassified(led, trial_id="legacy")
    led._append(replace(led.get("legacy"), audit=audit))

    with pytest.raises(LedgerError, match="legacy"):
        led.multiple_testing_spent()
    assert led.summary()["multiple_testing_unknown_trials"] == 1
    assert led.summary()["audited_unclassified_trials"] == 0


def test_multiple_testing_spent_still_raises_on_fresh_unclassified_trial_even_with_other_audited(
    tmp_path,
) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    _append_legacy_unclassified(led, trial_id="audited")
    led.annotate_audit(
        "audited",
        disposition="holdout_look_legacy",
        reason="notes say holdout lift",
        evidence_ref="notes/reviews/2026-08-27-生死線-booked-verdict.md",
        decided_by="s3-test",
        decided_at="2026-08-27T00:00:00+00:00",
    )
    _append_legacy_unclassified(led, trial_id="fresh")

    with pytest.raises(LedgerError, match="fresh"):
        led.multiple_testing_spent()
    assert led.summary()["multiple_testing_unknown_trials"] == 1


def test_record_requires_kind_and_holdout_look(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    with pytest.raises(LedgerError, match="inner_metric\\.kind"):
        led.record(model_class="A", feature_spec="s")
    with pytest.raises(LedgerError, match="holdout_look"):
        led.record(
            model_class="A",
            feature_spec="s",
            inner_metric={"kind": "readiness"},
        )


def test_record_select_requires_non_overlapping_holdout_range(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    with pytest.raises(LedgerError, match="select_range and holdout_range"):
        led.record(
            model_class="A",
            feature_spec="s",
            select_range=SELECT_RANGE,
            inner_metric={"kind": "select", "holdout_look": False},
        )
    with pytest.raises(LedgerError, match="cannot overlap"):
        led.record(
            model_class="A",
            feature_spec="s",
            select_range=("2022-06-01", "2022-12-31"),
            holdout_range=HOLDOUT_RANGE,
            inner_metric={"kind": "select", "holdout_look": False},
        )


def test_promote_requires_selection_transcript_for_new_finalist(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    _record_select(led, trial_id="t1")

    with pytest.raises(LedgerError, match="selection_trial_ids"):
        led.promote("t1", signal_id="sig1")


def test_promote_rejects_non_select_trial_in_selection_transcript(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    _record_select(led, trial_id="finalist")
    _record_readiness(led, trial_id="readiness")

    with pytest.raises(LedgerError, match="trial_kind='readiness'"):
        led.promote("finalist", signal_id="sig1", selection_trial_ids=["readiness"])


def test_promote_rejects_holdout_look_in_selection_transcript(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    _record_select(led, trial_id="finalist")
    led._append(
        Trial(
            trial_id="dirty-select",
            created_at="2026-01-01T00:00:00+00:00",
            model_class="selector",
            feature_spec_id="specA",
            select_range=list(SELECT_RANGE),
            inner_metric={"kind": "select", "holdout_look": True},
        )
    )

    with pytest.raises(LedgerError, match="holdout_look is True"):
        led.promote("finalist", signal_id="sig1", selection_trial_ids=["dirty-select"])


def test_promote_rejects_dirty_target_even_with_clean_selection_transcript(
    tmp_path,
) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    _record_select(led, trial_id="clean-select")
    led.record(
        model_class="holdout-check",
        feature_spec="specA",
        trial_id="holdout-target",
        inner_metric={"kind": "holdout", "holdout_look": True},
    )
    _append_legacy_unclassified(led, trial_id="unclassified-target")
    led._append(
        Trial(
            trial_id="not-credible-target",
            created_at="2026-01-01T00:00:00+00:00",
            model_class="finalist",
            feature_spec_id="specA",
            status="adjudicated",
            signal_id="sig",
            verdict={
                "fdr_eligible": True,
                "credibility": {"status": "not_credible"},
            },
            booked=True,
        )
    )

    with pytest.raises(LedgerError, match="holdout-target.*not 'select'"):
        led.promote(
            "holdout-target", signal_id="sig", selection_trial_ids=["clean-select"]
        )
    with pytest.raises(LedgerError, match="unclassified-target.*not 'select'"):
        led.promote(
            "unclassified-target",
            signal_id="sig",
            selection_trial_ids=["clean-select"],
        )
    with pytest.raises(LedgerError, match="not-credible-target.*not_credible"):
        led.promote(
            "not-credible-target",
            signal_id="sig",
            selection_trial_ids=["clean-select"],
        )


def test_promote_legacy_escape_hatch_is_only_for_pre_s3_trials(tmp_path) -> None:
    led = TrialLedger(tmp_path / "trials.jsonl")
    led._append(
        Trial(
            trial_id="legacy-finalist",
            created_at="2026-07-30T13:26:10+00:00",
            model_class="finalist",
            feature_spec_id="specA",
        )
    )
    _record_select(led, trial_id="new-finalist")

    out = led.promote(
        "legacy-finalist",
        signal_id="legacy-sig",
        legacy_no_transcript_reason="fixture predates S-3",
    )
    assert out.status == "promoted"

    with pytest.raises(LedgerError, match="created before the S-3 gate"):
        led.promote(
            "new-finalist",
            signal_id="new-sig",
            legacy_no_transcript_reason="not actually legacy",
        )


def test_persistence_across_instances(tmp_path) -> None:
    p = tmp_path / "trials.jsonl"
    _record_readiness(TrialLedger(p), trial_id="t1")
    # A fresh handle on the same file sees the prior trial.
    assert TrialLedger(p).get("t1").model_class == "A"


def test_promote_then_verdict_is_last_write_wins(tmp_path) -> None:
    p = tmp_path / "trials.jsonl"
    led = TrialLedger(p)
    _record_select(led, trial_id="t1")
    led.promote("t1", signal_id="sig1", selection_trial_ids=["t1"])
    led.attach_verdict("t1", _eligible_result(signal_id="sig1"))
    t = led.get("t1")
    assert t.status == "adjudicated" and t.signal_id == "sig1"
    assert t.verdict["p_value"] == 0.01 and t.verdict["fdr_eligible"] is True
    assert t.verdict["artifact_path"] is None
    assert t.verdict["repos"] == []
    assert t.verdict["data_hash"] is None
    # Full history stays on disk (3 snapshots for t1) for audit.
    assert len([ln for ln in p.read_text().splitlines() if ln.strip()]) == 3


def test_feature_spec_id_hash_and_passthrough() -> None:
    spec = default_feature_spec()
    sid = feature_spec_id(spec)
    assert len(sid) == 12 and sid == feature_spec_id(spec)  # stable
    assert feature_spec_id("literal") == "literal"


def test_corrupt_line_fails_loud(tmp_path) -> None:
    p = tmp_path / "trials.jsonl"
    led = TrialLedger(p)
    _record_readiness(led, trial_id="t1")
    with p.open("a") as fh:
        fh.write("{not valid json\n")
    with pytest.raises(LedgerError, match="corrupt ledger line"):
        led.all()


def test_unknown_trial_raises(tmp_path) -> None:
    with pytest.raises(LedgerError, match="unknown trial_id"):
        TrialLedger(tmp_path / "l.jsonl").promote(
            "nope", signal_id="x", selection_trial_ids=["nope"]
        )


def test_attach_verdict_records_manifest_provenance_fields(tmp_path) -> None:
    artifact = tmp_path / "artifact.json"
    artifact.write_text("{}", encoding="utf-8")
    repos = [{"name": "invest_ml", "head_sha": "a" * 40, "dirty": False}]
    storage = {
        "bucket": "test-bucket",
        "objects": [{"path": "policy.bin", "key": "r/policy.bin", "sha256": "a"}],
    }

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict(
        "t1",
        _eligible_result(
            artifact_path=artifact,
            repos=repos,
            data_sha256="cafebabe",
            storage=storage,
        ),
    )

    verdict = led.get("t1").verdict
    assert verdict["model_sha256"] == "deadbeef"
    assert verdict["artifact_path"] == str(artifact)
    assert verdict["repos"] == repos
    assert verdict["data_hash"] == "cafebabe"
    assert verdict["storage"] == storage


def test_annotate_provenance_appends_snapshot_without_changing_verdict(tmp_path) -> None:
    led = TrialLedger(tmp_path / "l.jsonl")
    led._append(
        Trial(
            trial_id="t1",
            created_at="2026-01-01T00:00:00+00:00",
            model_class="A",
            feature_spec_id="s",
            status="adjudicated",
            signal_id="sig",
            verdict={
                "p_value": 0.01,
                "model_sha256": "deadbeef",
                "provenance": {"model_sha256": "deadbeef"},
            },
            booked=True,
            fdr_result={"verdict": "pass", "fdr_reject": True},
        )
    )

    out = led.annotate_provenance(
        "t1",
        {
            "provenance_status": "degraded_artifact_missing_after_booking",
            "artifact_available": False,
        },
    )

    assert out.booked is True
    assert out.fdr_result == {"verdict": "pass", "fdr_reject": True}
    assert out.verdict["p_value"] == 0.01
    assert out.verdict["model_sha256"] == "deadbeef"
    assert out.verdict["provenance"] == {
        "model_sha256": "deadbeef",
        "provenance_status": "degraded_artifact_missing_after_booking",
        "artifact_available": False,
    }
    assert len((tmp_path / "l.jsonl").read_text(encoding="utf-8").splitlines()) == 2


def test_annotate_provenance_requires_existing_verdict(tmp_path) -> None:
    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")

    with pytest.raises(LedgerError, match="has no verdict"):
        led.annotate_provenance("t1", {"artifact_available": False})


# ── FDR accounting ──────────────────────────────────────────────────────────


def test_assert_fdr_accounted_flags_unbooked_eligible(tmp_path) -> None:
    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict("t1", _eligible_result())
    # An eligible verdict left unbooked is silent multiple testing.
    with pytest.raises(LedgerError, match="not booked into"):
        led.assert_fdr_accounted()


def test_assert_fdr_accounted_still_uses_fdr_flags_with_taxonomy(tmp_path) -> None:
    led = TrialLedger(tmp_path / "l.jsonl")
    led.record(
        model_class="readiness-gate",
        feature_spec="s",
        trial_id="r1",
        inner_metric={"kind": "readiness", "holdout_look": False},
    )
    _record_readiness(led, model_class="legacy-finalist", trial_id="h1")
    led.attach_verdict("h1", _eligible_result())

    summary = led.summary()

    assert summary["readiness_trials"] == 1
    assert summary["holdout_trials"] == 1
    assert summary["multiple_testing_spent_lower_bound"] == 0
    assert summary["multiple_testing_unknown_trials"] == 0
    with pytest.raises(LedgerError, match="not booked into"):
        led.assert_fdr_accounted()


def test_assert_fdr_accounted_ignores_dry_verdicts(tmp_path) -> None:
    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict("t1", _eligible_result(eligible=False))  # dry
    led.assert_fdr_accounted()  # dry verdicts are counted, not booked → OK


def test_book_refuses_ineligible_verdict(tmp_path) -> None:
    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict("t1", _eligible_result(eligible=False))
    with pytest.raises(LedgerError, match="not fdr_eligible"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")


def test_book_refuses_when_artifact_missing(tmp_path, monkeypatch) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    called = False

    def fake_book(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict(
        "t1",
        _eligible_result(artifact_path=tmp_path / "missing-artifact.json"),
    )

    with pytest.raises(LedgerError, match="artifact_path"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")
    assert called is False


def test_book_routes_to_invest_lab_and_marks_booked(tmp_path, monkeypatch) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    artifact, storage, refs, _paths = _artifact_with_policy(
        tmp_path, holdout_mask=True
    )
    captured = {}

    def fake_book(result, *, research_line, target, timeframe, **kw):
        captured["research_line"] = research_line
        captured["p_value"] = result["p_value"]
        captured["fdr_eligible"] = kw.get("fdr_eligible")
        captured["provenance"] = kw.get("provenance")
        return {"fdr_reject": True, "denominator": 1}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict(
        "t1",
        _eligible_result(
            artifact_path=artifact,
            repos=[{"name": "invest_ml", "head_sha": "a" * 40}],
            data_sha256="cafebabe",
            storage=storage,
        ),
    )
    out = led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")

    assert out["fdr_reject"] is True
    assert captured["research_line"] == "ext::ret10::2021-2022"  # real helper
    assert captured["fdr_eligible"] is True
    assert captured["provenance"]["model_sha256"] == "deadbeef"
    assert captured["provenance"]["artifact_path"] == str(artifact)
    assert captured["provenance"]["artifact_available"] is True
    assert captured["provenance"]["signal_sequence_available"] is True
    assert captured["provenance"]["artifact_storage"]["policy"]["path"] == refs["policy"]["path"]
    assert (
        captured["provenance"]["artifact_storage"]["policy"]["sha256"]
        == refs["policy"]["sha256"]
    )
    assert (
        captured["provenance"]["artifact_storage"]["holdout_mask"]["sha256"]
        == refs["holdout_mask"]["sha256"]
    )
    assert captured["provenance"]["data_hash"] == "cafebabe"
    assert captured["provenance"]["repos"] == [
        {"name": "invest_ml", "head_sha": "a" * 40}
    ]
    t = led.get("t1")
    assert t.booked is True and t.fdr_result["fdr_reject"] is True
    # Now the accounting guard passes.
    led.assert_fdr_accounted()
    assert led.summary()["booked"] == 1 and led.summary()["eligible_unbooked"] == 0


def test_book_rejects_fdr_eligible_verdict_without_holdout_mask_before_booking(
    tmp_path, monkeypatch
) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    called = False

    def fake_book(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)
    artifact, storage, _refs, _paths = _artifact_with_policy(tmp_path)

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict("t1", _eligible_result(artifact_path=artifact, storage=storage))

    with pytest.raises(
        LedgerError,
        match="holdout_mask signal sequence|freeze_artifact\\(holdout_masks=|attach_holdout_mask",
    ):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")
    assert called is False


def test_book_derives_signal_sequence_available_true_when_holdout_mask_verified(
    tmp_path, monkeypatch
) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    artifact, storage, refs, paths = _artifact_with_policy(
        tmp_path, holdout_mask=True
    )
    mask = paths["holdout_mask"]
    mask_sha = refs["holdout_mask"]["sha256"]
    captured = {}

    def fake_book(result, *, research_line, target, timeframe, **kw):
        captured["result"] = result
        captured["provenance"] = kw.get("provenance")
        return {"fdr_reject": True, "denominator": 1}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict(
        "t1", _eligible_result(artifact_path=artifact, storage=storage)
    )
    led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")

    assert captured["provenance"]["signal_sequence_available"] is True
    assert captured["provenance"]["mask_sha256"] == mask_sha
    assert captured["provenance"]["mask_path"] == str(mask)
    assert (
        captured["provenance"]["artifact_storage"]["holdout_mask"]["sha256"]
        == mask_sha
    )
    assert captured["result"]["signal_sequence_available"] is True
    assert captured["result"]["mask_sha256"] == mask_sha
    assert led.get("t1").verdict["signal_sequence_available"] is True
    assert led.get("t1").verdict["mask_path"] == str(mask)


def test_book_rejects_holdout_mask_path_escaping_artifact_dir(
    tmp_path, monkeypatch
) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    called = False

    def fake_book(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)
    artifact_dir = tmp_path / "artifact"
    artifact_dir.mkdir()
    outside_mask = tmp_path / "outside_mask.json"
    payload = b"[]"
    outside_mask.write_bytes(payload)
    artifact = artifact_dir / "artifact.json"
    artifact.write_text(
        json.dumps(
            {
                "holdout_mask": {
                    "path": "../outside_mask.json",
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
            }
        ),
        encoding="utf-8",
    )

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict("t1", _eligible_result(artifact_path=artifact))

    with pytest.raises(LedgerError, match="escapes the artifact directory"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")
    assert called is False


def test_book_rejects_absolute_holdout_mask_path(tmp_path, monkeypatch) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    called = False

    def fake_book(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)
    artifact_dir = tmp_path / "artifact"
    artifact_dir.mkdir()
    mask = artifact_dir / "holdout_mask.json"
    payload = b"[]"
    mask.write_bytes(payload)
    artifact = artifact_dir / "artifact.json"
    artifact.write_text(
        json.dumps(
            {
                "holdout_mask": {
                    "path": str(mask),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
            }
        ),
        encoding="utf-8",
    )

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict("t1", _eligible_result(artifact_path=artifact))

    with pytest.raises(LedgerError, match="absolute"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")
    assert called is False


def test_book_accepts_same_dir_relative_holdout_mask_path(
    tmp_path, monkeypatch
) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    artifact, storage, _refs, paths = _artifact_with_policy(
        tmp_path, holdout_mask=True
    )
    mask = paths["holdout_mask"]
    captured = {}

    def fake_book(result, *, research_line, target, timeframe, **kw):
        captured["provenance"] = kw.get("provenance")
        return {"fdr_reject": True, "denominator": 1}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict(
        "t1", _eligible_result(artifact_path=artifact, storage=storage)
    )
    led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")

    assert captured["provenance"]["signal_sequence_available"] is True
    assert captured["provenance"]["mask_path"] == str(mask.resolve())


def test_book_rejects_policy_file_missing(tmp_path, monkeypatch) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    called = False

    def fake_book(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)
    artifact = tmp_path / "artifact.json"
    policy_ref = {"path": "policy.bin", "sha256": "0" * 64}
    mask_ref = _write_component(tmp_path / "holdout_mask.json", b"[]")
    artifact.write_text(
        json.dumps(
            {"policy": policy_ref, "scaler": None, "holdout_mask": mask_ref}
        ),
        encoding="utf-8",
    )

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict(
        "t1",
        _eligible_result(
            artifact_path=artifact,
            storage=_storage_for_refs(
                {"policy": policy_ref, "holdout_mask": mask_ref}
            ),
        ),
    )

    with pytest.raises(LedgerError, match="policy.*missing"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")
    assert called is False


def test_book_rejects_scaler_file_missing(tmp_path, monkeypatch) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    called = False

    def fake_book(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)
    artifact_dir = tmp_path / "artifact"
    artifact_dir.mkdir()
    policy_ref = _write_component(artifact_dir / "policy.bin", b"policy-bytes")
    scaler_ref = {"path": "scaler.json", "sha256": "0" * 64}
    mask_ref = _write_component(artifact_dir / "holdout_mask.json", b"[]")
    artifact = artifact_dir / "artifact.json"
    artifact.write_text(
        json.dumps(
            {"policy": policy_ref, "scaler": scaler_ref, "holdout_mask": mask_ref}
        ),
        encoding="utf-8",
    )

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict(
        "t1",
        _eligible_result(
            artifact_path=artifact,
            storage=_storage_for_refs(
                {
                    "policy": policy_ref,
                    "scaler": scaler_ref,
                    "holdout_mask": mask_ref,
                }
            ),
        ),
    )

    with pytest.raises(LedgerError, match="scaler.*missing"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")
    assert called is False


def test_book_rejects_policy_sha256_mismatch(tmp_path, monkeypatch) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    called = False

    def fake_book(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)
    artifact, storage, refs, _paths = _artifact_with_policy(
        tmp_path, holdout_mask=True
    )
    refs["policy"]["sha256"] = "0" * 64
    artifact.write_text(
        json.dumps(
            {
                "policy": refs["policy"],
                "scaler": None,
                "holdout_mask": refs["holdout_mask"],
            }
        ),
        encoding="utf-8",
    )

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict("t1", _eligible_result(artifact_path=artifact, storage=storage))

    with pytest.raises(LedgerError, match="policy sha256 mismatch"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")
    assert called is False


def test_book_rejects_scaler_sha256_mismatch(tmp_path, monkeypatch) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    called = False

    def fake_book(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)
    artifact, storage, refs, _paths = _artifact_with_policy(
        tmp_path, scaler=True, holdout_mask=True
    )
    refs["scaler"]["sha256"] = "0" * 64
    artifact.write_text(
        json.dumps(
            {
                "policy": refs["policy"],
                "scaler": refs["scaler"],
                "holdout_mask": refs["holdout_mask"],
            }
        ),
        encoding="utf-8",
    )

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict("t1", _eligible_result(artifact_path=artifact, storage=storage))

    with pytest.raises(LedgerError, match="scaler sha256 mismatch"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")
    assert called is False


def test_book_rejects_missing_durability_evidence(tmp_path, monkeypatch) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    called = False

    def fake_book(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)
    artifact, _storage, _refs, _paths = _artifact_with_policy(
        tmp_path, scaler=True, holdout_mask=True, storage=False
    )

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict("t1", _eligible_result(artifact_path=artifact))

    with pytest.raises(LedgerError, match="durability evidence|storage"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")
    assert called is False


def test_book_rejects_durability_evidence_sha256_mismatch(
    tmp_path, monkeypatch
) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    called = False

    def fake_book(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)
    artifact, storage, refs, _paths = _artifact_with_policy(
        tmp_path, holdout_mask=True
    )
    storage["objects"][0]["sha256"] = "0" * 64

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict("t1", _eligible_result(artifact_path=artifact, storage=storage))

    with pytest.raises(LedgerError, match="durability evidence.*sha256"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")
    assert refs["policy"]["path"] == storage["objects"][0]["path"]
    assert called is False


def test_book_raises_when_holdout_mask_file_missing(tmp_path, monkeypatch) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    called = False

    def fake_book(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)
    artifact = tmp_path / "artifact.json"
    artifact.write_text(
        json.dumps(
            {"holdout_mask": {"path": "holdout_mask.json", "sha256": "0" * 64}}
        ),
        encoding="utf-8",
    )

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict("t1", _eligible_result(artifact_path=artifact))

    with pytest.raises(LedgerError, match="missing"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")
    assert called is False


def test_book_raises_when_holdout_mask_hash_mismatch(tmp_path, monkeypatch) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    called = False

    def fake_book(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)
    mask = tmp_path / "holdout_mask.json"
    mask.write_bytes(b"[]")
    artifact = tmp_path / "artifact.json"
    artifact.write_text(
        json.dumps(
            {"holdout_mask": {"path": mask.name, "sha256": "0" * 64}}
        ),
        encoding="utf-8",
    )

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict("t1", _eligible_result(artifact_path=artifact))

    with pytest.raises(LedgerError, match="mismatch"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")
    assert called is False


def test_book_raises_when_holdout_mask_entry_malformed(tmp_path, monkeypatch) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    called = False

    def fake_book(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)
    artifact = tmp_path / "artifact.json"
    artifact.write_text(
        json.dumps({"holdout_mask": {"path": "holdout_mask.json"}}),
        encoding="utf-8",
    )

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict("t1", _eligible_result(artifact_path=artifact))

    with pytest.raises(LedgerError, match="malformed"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")
    assert called is False


def test_holdout_mask_available_false_when_manifest_has_no_mask(tmp_path) -> None:
    artifact, _storage, _refs, _paths = _artifact_with_policy(tmp_path)

    assert holdout_mask_available(artifact) is False


def test_holdout_mask_available_true_when_mask_verifies(tmp_path) -> None:
    artifact, _storage, _refs, _paths = _artifact_with_policy(
        tmp_path, holdout_mask=True
    )

    assert holdout_mask_available(artifact) is True


def test_holdout_mask_available_raises_for_missing_mask_file(tmp_path) -> None:
    artifact = tmp_path / "artifact.json"
    artifact.write_text(
        json.dumps(
            {"holdout_mask": {"path": "holdout_mask.json", "sha256": "0" * 64}}
        ),
        encoding="utf-8",
    )

    with pytest.raises(LedgerError, match="missing"):
        holdout_mask_available(artifact)


def test_holdout_mask_available_raises_for_hash_mismatch(tmp_path) -> None:
    mask = tmp_path / "holdout_mask.json"
    mask.write_bytes(b"[]")
    artifact = tmp_path / "artifact.json"
    artifact.write_text(
        json.dumps(
            {"holdout_mask": {"path": mask.name, "sha256": "0" * 64}}
        ),
        encoding="utf-8",
    )

    with pytest.raises(LedgerError, match="mismatch"):
        holdout_mask_available(artifact)


def test_book_raises_on_corrupt_artifact_json(tmp_path, monkeypatch) -> None:
    import research_workflow_v3.external_signal_ledger as esl

    called = False

    def fake_book(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(esl, "book_external_signal", fake_book)
    artifact = tmp_path / "artifact.json"
    artifact.write_text("{not valid json", encoding="utf-8")

    led = TrialLedger(tmp_path / "l.jsonl")
    _record_readiness(led, trial_id="t1")
    led.attach_verdict("t1", _eligible_result(artifact_path=artifact))

    with pytest.raises(LedgerError, match="not valid JSON"):
        led.book("t1", target="ret10", holdout="2021-2022", timeframe="1d")
    assert called is False
