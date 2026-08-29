"""Refreeze-tool invariants for the T1 holding residual manifest."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from invest_ml.train import freeze_residual_manifest as freezer
from invest_ml.train import t1_residual_readiness as residual


def _members() -> list[str]:
    return [f"{i:04d}" for i in range(1000, 1300)]


def _members_sha256(members: list[str]) -> str:
    return hashlib.sha256("\n".join(sorted(members)).encode("utf-8")).hexdigest()


def _audit_report(*, members_sha256: str | None = None) -> dict:
    universe_digest = {
        "name": "tw_long_tb_v1",
        "member_count": 300,
        "combined_sha256": "new-combined",
        "verified": True,
        "path": "/home/willy/code/invest_ml/universe/tw_long_tb_v1.json",
    }
    if members_sha256 is not None:
        universe_digest["members_sha256"] = members_sha256
    return {
        "schema": "invest_ml.holding_cadence_audit/v1",
        "ok": False,
        "window": ["2014-06-01", "2022-01-01"],
        "symbol_count": 299,
        "classification_counts": {
            "unclassified": 1,
            "weekly_normal": 10,
        },
        "excluded_known_absent": ["1311"],
        "cadence_policy_digest": {
            "known_absent": ["1311"],
            "weekly_tolerance_days": 14,
        },
        "universe_digest": universe_digest,
        "violations": [
            {
                "kind": "unclassified_gap",
                "symbol": "1213",
                "prev_release": "2019-06-06",
                "next_release": "2019-09-27",
                "gap_days": 113,
                "classification": "unclassified",
            },
            {
                "kind": "missing_holding_feather",
                "symbol": "1523",
                "error": "[1523] data file not found: /redacted/1523.feather",
            },
        ],
        "symbols": [{"symbol": "1213"}, {"symbol": "1523"}],
    }


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _manifest(tmp_path: Path, audit: dict, *, baseline_exists: bool = True) -> Path:
    baseline = tmp_path / "runs" / "baseline-report.json"
    if baseline_exists:
        _write_json(baseline, {"baseline": True})
    baseline_sha = (
        residual.sha256_file(baseline)
        if baseline_exists
        else "b" * 64
    )
    source_summary = residual._audit_summary_full(audit)
    source_summary["universe_digest"] = {
        "name": "tw_long_tb_v1",
        "member_count": 300,
        "combined_sha256": "old-combined",
        "verified": True,
        "path": "/home/willy/code/invest_ml/universe/tw_long_tb_v1.json",
    }
    manifest = {
        "manifest_id": "test-residual",
        "sha256": "",
        "sha256_scope": "canonical JSON excluding top-level sha256",
        "applies_to": {
            "affected_symbols": 2,
            "residual_violation_count": 2,
        },
        "source_report": {
            "path": str(baseline),
            "sha256": baseline_sha,
            "summary": source_summary,
        },
        "residuals": {
            "unclassified_gap": [
                {
                    "kind": "unclassified_gap",
                    "symbol": "1213",
                    "prev_release": "2019-06-06",
                    "next_release": "2019-09-27",
                    "gap_days": 113,
                }
            ],
            "missing_holding_feather": [
                {
                    "kind": "missing_holding_feather",
                    "symbol": "1523",
                }
            ],
        },
        "review_trigger": ["test"],
        "ruling": "notes/reviews/2026-08-29-t1-pass-definition-ruling.md",
    }
    manifest["sha256"] = residual.manifest_payload_sha256(manifest)
    path = tmp_path / "manifest.json"
    _write_json(path, manifest)
    return path


def _baseline_universe(tmp_path: Path, *, combined_sha256: str = "old-combined") -> Path:
    members = _members()
    path = tmp_path / "baseline_universe.json"
    _write_json(
        path,
        {
            "schema": "invest_ml.universe/v1",
            "name": "tw_long_tb_v1",
            "members": members,
            "member_count": len(members),
            "members_sha256": _members_sha256(members),
            "combined_sha256": combined_sha256,
        },
    )
    return path


def _audit_file(tmp_path: Path, audit: dict) -> Path:
    path = tmp_path / "runs" / "audit" / "report.json"
    _write_json(path, audit)
    return path


def test_bootstrap_writes_refrozen_without_changing_source_report(tmp_path: Path) -> None:
    audit = _audit_report(members_sha256=_members_sha256(_members()))
    manifest_path = _manifest(tmp_path, audit)
    audit_path = _audit_file(tmp_path, audit)
    baseline_universe = _baseline_universe(tmp_path)
    before = residual.load_manifest(manifest_path)

    freezer.run(
        audit_report=audit_path,
        manifest_path=manifest_path,
        baseline_universe_file=baseline_universe,
        apply=True,
        frozen_at="2026-08-29T00:00:00+00:00",
    )

    after = residual.load_manifest(manifest_path)
    assert after["source_report"] == before["source_report"]
    assert after["residuals"] == before["residuals"]
    assert after["refrozen"]["locked_projection"] == {
        "name": "tw_long_tb_v1",
        "member_count": 300,
        "members_sha256": _members_sha256(_members()),
    }
    assert after["sha256"] == residual.manifest_payload_sha256(after)


def test_bootstrap_without_baseline_universe_file_is_rejected(tmp_path: Path) -> None:
    audit = _audit_report(members_sha256=_members_sha256(_members()))
    manifest_path = _manifest(tmp_path, audit)
    audit_path = _audit_file(tmp_path, audit)

    with pytest.raises(freezer.ManifestFreezeError, match="baseline universe file"):
        freezer.run(audit_report=audit_path, manifest_path=manifest_path, apply=True)


def test_bootstrap_rejects_wrong_combined_sha256(tmp_path: Path) -> None:
    audit = _audit_report(members_sha256=_members_sha256(_members()))
    manifest_path = _manifest(tmp_path, audit)
    audit_path = _audit_file(tmp_path, audit)
    baseline_universe = _baseline_universe(tmp_path, combined_sha256="wrong")

    with pytest.raises(freezer.ManifestFreezeError, match="combined_sha256"):
        freezer.run(
            audit_report=audit_path,
            manifest_path=manifest_path,
            baseline_universe_file=baseline_universe,
            apply=True,
        )


def test_bootstrap_rejects_tampered_members_sha256(tmp_path: Path) -> None:
    audit = _audit_report(members_sha256=_members_sha256(_members()))
    manifest_path = _manifest(tmp_path, audit)
    audit_path = _audit_file(tmp_path, audit)
    baseline_universe = _baseline_universe(tmp_path)
    payload = json.loads(baseline_universe.read_text(encoding="utf-8"))
    payload["members_sha256"] = "0" * 64
    _write_json(baseline_universe, payload)

    with pytest.raises(freezer.ManifestFreezeError, match="artifact invalid"):
        freezer.run(
            audit_report=audit_path,
            manifest_path=manifest_path,
            baseline_universe_file=baseline_universe,
            apply=True,
        )


def test_extra_residual_is_rejected_and_manifest_is_unchanged(tmp_path: Path) -> None:
    audit = _audit_report(members_sha256=_members_sha256(_members()))
    manifest_path = _manifest(tmp_path, audit)
    changed = copy.deepcopy(audit)
    changed["violations"].append({"kind": "missing_holding_feather", "symbol": "9999"})
    audit_path = _audit_file(tmp_path, changed)
    before = manifest_path.read_bytes()

    with pytest.raises(freezer.ManifestFreezeError, match="residual set changed"):
        freezer.run(
            audit_report=audit_path,
            manifest_path=manifest_path,
            baseline_universe_file=_baseline_universe(tmp_path),
            apply=True,
        )

    assert manifest_path.read_bytes() == before


def test_audit_report_missing_members_sha256_is_rejected(tmp_path: Path) -> None:
    audit = _audit_report(members_sha256=None)
    manifest_path = _manifest(tmp_path, audit)
    audit_path = _audit_file(tmp_path, audit)
    before = manifest_path.read_bytes()

    with pytest.raises(
        freezer.ManifestFreezeError,
        match="members_sha256_missing_in_audit_report",
    ):
        freezer.run(
            audit_report=audit_path,
            manifest_path=manifest_path,
            baseline_universe_file=_baseline_universe(tmp_path),
            apply=True,
        )

    assert manifest_path.read_bytes() == before


def test_membership_change_is_rejected_after_bootstrap(tmp_path: Path) -> None:
    audit = _audit_report(members_sha256=_members_sha256(_members()))
    manifest_path = _manifest(tmp_path, audit)
    manifest = residual.load_manifest(manifest_path)
    manifest["refrozen"] = {
        "locked_projection": {
            "name": "tw_long_tb_v1",
            "member_count": 300,
            "members_sha256": "0" * 64,
        },
        "summary": residual._audit_summary_full(audit),
        "from_report_path": str(_audit_file(tmp_path, audit)),
        "from_report_sha256": "a" * 64,
    }
    manifest["sha256"] = residual.manifest_payload_sha256(manifest)
    _write_json(manifest_path, manifest)

    with pytest.raises(freezer.ManifestFreezeError, match="membership changed"):
        freezer.run(
            audit_report=_audit_file(tmp_path, audit),
            manifest_path=manifest_path,
            apply=True,
        )


def test_absent_baseline_report_is_allowed(tmp_path: Path) -> None:
    audit = _audit_report(members_sha256=_members_sha256(_members()))
    manifest_path = _manifest(tmp_path, audit, baseline_exists=False)

    freezer.run(
        audit_report=_audit_file(tmp_path, audit),
        manifest_path=manifest_path,
        baseline_universe_file=_baseline_universe(tmp_path),
        apply=True,
        frozen_at="2026-08-29T00:00:00+00:00",
    )

    assert residual.load_manifest(manifest_path)["refrozen"]["tool"] == freezer.TOOL_NAME


def test_dry_run_does_not_write(tmp_path: Path) -> None:
    audit = _audit_report(members_sha256=_members_sha256(_members()))
    manifest_path = _manifest(tmp_path, audit)
    before = manifest_path.read_bytes()

    freezer.run(
        audit_report=_audit_file(tmp_path, audit),
        manifest_path=manifest_path,
        baseline_universe_file=_baseline_universe(tmp_path),
        apply=False,
    )

    assert manifest_path.read_bytes() == before


def test_apply_is_idempotent_with_fixed_time(tmp_path: Path) -> None:
    audit = _audit_report(members_sha256=_members_sha256(_members()))
    manifest_path = _manifest(tmp_path, audit)
    audit_path = _audit_file(tmp_path, audit)
    baseline_universe = _baseline_universe(tmp_path)

    kwargs = {
        "audit_report": audit_path,
        "manifest_path": manifest_path,
        "baseline_universe_file": baseline_universe,
        "apply": True,
        "frozen_at": "2026-08-29T00:00:00+00:00",
    }
    freezer.run(**kwargs)
    first = manifest_path.read_bytes()
    freezer.run(**kwargs)

    assert manifest_path.read_bytes() == first


def test_emit_audit_fixture_matches_report_projection(tmp_path: Path) -> None:
    audit = _audit_report(members_sha256=_members_sha256(_members()))
    manifest_path = _manifest(tmp_path, audit)
    audit_path = _audit_file(tmp_path, audit)
    fixture = tmp_path / "fixture.json"

    freezer.run(
        audit_report=audit_path,
        manifest_path=manifest_path,
        baseline_universe_file=_baseline_universe(tmp_path),
        emit_audit_fixture_path=fixture,
        apply=True,
        frozen_at="2026-08-29T00:00:00+00:00",
    )

    payload = json.loads(fixture.read_text(encoding="utf-8"))
    for key, value in residual._audit_summary_full(audit).items():
        assert payload[key] == value
    assert payload["violations"] == audit["violations"]
    assert payload["_provenance"]["source_report_sha256"] == residual.sha256_file(audit_path)
