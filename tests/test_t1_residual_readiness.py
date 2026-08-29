"""Qualified-pass residual gate invariants for T1 readiness."""

from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path

import pytest

from invest_ml.train import holding_cadence as hc
from invest_ml.train import t1_residual_readiness as residual
from invest_ml.train.universe_input import resolve_universe


FIXTURE_AUDIT_PATH = Path(__file__).with_name("fixtures") / "t1_live_holding_audit_20260829.json"


def _audit_report(violations: list[dict] | None = None) -> dict:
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
        "universe_digest": {
            "name": "tw_long_tb_v1",
            "member_count": 300,
            "members_sha256": "members",
            "combined_sha256": "universe",
            "verified": True,
            "path": "/home/willy/code/invest_ml/universe/tw_long_tb_v1.json",
        },
        "violations": violations
        if violations is not None
        else [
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
    }


def _smoke_report(*, all_ok: bool = False, coverage_source: str = "holding") -> dict:
    return {
        "all_ok": all_ok,
        "gate_tables": [
            "coverage",
            "nan",
            "leakage",
            "boundary_warmup",
            "training",
        ],
        "coverage": {
            "ok": all_ok,
            "violations": []
            if all_ok
            else [
                {
                    "source": coverage_source,
                    "symbol": "1213",
                    "ok": False,
                    "reason": "in_span_missing_bars",
                }
            ],
        },
        "nan": {"ok": True},
        "leakage": {"ok": True},
        "boundary_warmup": {"ok": True},
        "training": {"ok": True},
    }


def _manifest(tmp_path: Path, audit: dict) -> dict:
    baseline = tmp_path / "baseline-report.json"
    baseline.write_text('{"baseline": true}\n', encoding="utf-8")
    manifest = {
        "manifest_id": "test-residual",
        "sha256": "",
        "applies_to": {
            "affected_symbols": 2,
            "residual_violation_count": 2,
        },
        "source_report": {
            "path": str(baseline),
            "sha256": residual.sha256_file(baseline),
            "summary": {
                "schema": audit["schema"],
                "ok": audit["ok"],
                "window": audit["window"],
                "symbol_count": audit["symbol_count"],
                "classification_counts": audit["classification_counts"],
                "excluded_known_absent": audit["excluded_known_absent"],
                "cadence_policy_digest": audit["cadence_policy_digest"],
                "universe_digest": audit["universe_digest"],
            },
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
    return manifest


def _evaluate(manifest: dict, audit: dict) -> dict:
    return residual.evaluate_readiness_outcome(
        _smoke_report(),
        audit,
        manifest=manifest,
    )


def _with_refrozen(tmp_path: Path, manifest: dict, audit: dict) -> dict:
    refrozen_report = tmp_path / "refrozen-report.json"
    refrozen_report.write_text(
        json.dumps(audit, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    manifest = copy.deepcopy(manifest)
    manifest["refrozen"] = {
        "at": "2026-08-29T00:00:00+00:00",
        "from_report_path": str(refrozen_report),
        "from_report_sha256": residual.sha256_file(refrozen_report),
        "summary": residual._audit_summary_full(audit),
        "locked_projection": residual._locked_universe_digest(audit["universe_digest"]),
        "tool": "invest_ml.train.freeze_residual_manifest",
        "reason": "test",
    }
    manifest["sha256"] = residual.manifest_payload_sha256(manifest)
    return manifest


def _fixture_audit() -> dict:
    return json.loads(FIXTURE_AUDIT_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def live_holding_audit() -> dict:
    try:
        selection = resolve_universe(context="test_t1_residual_readiness")
        return hc.run_holding_cadence_audit(
            selection.members,
            (hc.PANEL_START, hc.PANEL_END_EXCLUSIVE),
            universe_selection=selection,
        )
    except Exception as exc:
        pytest.fail(f"T1 live audit requires frozen universe and holding artifacts: {exc}")


def test_exact_residual_set_is_qualified_pass(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _manifest(tmp_path, audit)

    result = _evaluate(manifest, audit)

    assert result["readiness_outcome"] == "qualified_pass"
    assert result["residual_gate"]["ok"] is True
    assert result["ledger_fields"]["residual_manifest_id"] == "test-residual"
    assert result["ledger_fields"]["affected_symbols"] == 2
    assert result["ledger_fields"]["residual_violation_count"] == 2


def test_extra_residual_is_not_qualified_pass(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _manifest(tmp_path, audit)
    changed = copy.deepcopy(audit)
    changed["violations"].append({"kind": "missing_holding_feather", "symbol": "9999"})

    result = _evaluate(manifest, changed)

    assert result["readiness_outcome"] is None
    assert result["residual_gate"]["reason"] == "residual_set_mismatch"


def test_missing_residual_is_not_qualified_pass(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _manifest(tmp_path, audit)
    changed = copy.deepcopy(audit)
    changed["violations"] = changed["violations"][:-1]

    result = _evaluate(manifest, changed)

    assert result["readiness_outcome"] is None
    assert result["residual_gate"]["reason"] == "residual_set_mismatch"


def test_same_symbol_swapped_gap_is_not_qualified_pass(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _manifest(tmp_path, audit)
    changed = copy.deepcopy(audit)
    changed["violations"][0]["next_release"] = "2019-09-28"
    changed["violations"][0]["gap_days"] = 114

    result = _evaluate(manifest, changed)

    assert result["readiness_outcome"] is None
    assert result["residual_gate"]["reason"] == "residual_set_mismatch"


def test_residual_changed_outside_smoke_subset_is_not_qualified_pass(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _manifest(tmp_path, audit)
    changed = copy.deepcopy(audit)
    changed["violations"].append(
        {
            "kind": "unclassified_gap",
            "symbol": "2028",
            "prev_release": "2016-10-21",
            "next_release": "2016-11-11",
            "gap_days": 21,
        }
    )

    result = _evaluate(manifest, changed)

    assert result["readiness_outcome"] is None
    assert result["residual_gate"]["reason"] == "residual_set_mismatch"


def test_baseline_report_sha256_mismatch_is_not_qualified_pass(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _manifest(tmp_path, audit)
    manifest["source_report"]["sha256"] = "0" * 64
    manifest["sha256"] = residual.manifest_payload_sha256(manifest)

    result = _evaluate(manifest, audit)

    assert result["readiness_outcome"] is None
    assert result["residual_gate"]["reason"] == "baseline_report_sha256_mismatch"


def test_manifest_self_sha256_mismatch_is_not_qualified_pass(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _manifest(tmp_path, audit)
    manifest["sha256"] = "0" * 64

    result = _evaluate(manifest, audit)

    assert result["readiness_outcome"] is None
    assert result["residual_gate"]["reason"] == "manifest_sha256_mismatch"


def test_non_holding_coverage_failure_is_not_qualified_pass(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _manifest(tmp_path, audit)

    result = residual.evaluate_readiness_outcome(
        _smoke_report(coverage_source="lending"),
        audit,
        manifest=manifest,
    )

    assert result["readiness_outcome"] is None
    assert result["residual_gate"]["reason"] == "coverage_failure_not_holding_only"


def test_all_green_is_clean_pass_without_residual_manifest(tmp_path: Path) -> None:
    result = residual.evaluate_readiness_outcome(
        _smoke_report(all_ok=True),
        {},
        manifest_path=tmp_path / "does-not-exist.json",
    )

    assert result["readiness_outcome"] == "clean_pass"
    assert result["all_ok"] is True
    assert result["residual_gate"]["reason"] == "not_needed_for_clean_pass"


def test_actual_audit_missing_members_sha256_is_not_qualified_pass(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _manifest(tmp_path, audit)
    changed = copy.deepcopy(audit)
    changed["universe_digest"].pop("members_sha256")

    result = _evaluate(manifest, changed)

    assert result["readiness_outcome"] is None
    assert result["residual_gate"]["reason"] == "universe_members_sha256_unavailable"


def test_absent_baseline_report_does_not_block(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _manifest(tmp_path, audit)
    Path(manifest["source_report"]["path"]).unlink()

    result = _evaluate(manifest, audit)

    assert result["readiness_outcome"] == "qualified_pass"
    assert result["residual_gate"]["baseline_report_status"]["reason"] == "baseline_report_absent"


def test_empty_baseline_sha256_is_not_qualified_pass(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _manifest(tmp_path, audit)
    manifest["source_report"]["sha256"] = ""
    manifest["sha256"] = residual.manifest_payload_sha256(manifest)

    result = _evaluate(manifest, audit)

    assert result["readiness_outcome"] is None
    assert result["residual_gate"]["reason"] == "baseline_report_sha256_missing"


def test_empty_baseline_path_is_not_qualified_pass(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _manifest(tmp_path, audit)
    manifest["source_report"]["path"] = ""
    manifest["sha256"] = residual.manifest_payload_sha256(manifest)

    result = _evaluate(manifest, audit)

    assert result["readiness_outcome"] is None
    assert result["residual_gate"]["reason"] == "baseline_report_path_missing"


def test_expected_audit_diverging_from_baseline_is_rejected(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _with_refrozen(tmp_path, _manifest(tmp_path, audit), audit)
    manifest["refrozen"]["summary"]["classification_counts"]["weekly_normal"] = 11
    manifest["sha256"] = residual.manifest_payload_sha256(manifest)

    result = _evaluate(manifest, audit)

    assert result["readiness_outcome"] is None
    assert result["residual_gate"]["reason"] == "expected_audit_diverges_from_adjudicated_baseline"


def test_expected_audit_member_count_divergence_is_rejected(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _with_refrozen(tmp_path, _manifest(tmp_path, audit), audit)
    manifest["refrozen"]["summary"]["universe_digest"]["member_count"] = 299
    manifest["refrozen"]["locked_projection"] = residual._locked_universe_digest(
        manifest["refrozen"]["summary"]["universe_digest"]
    )
    manifest["sha256"] = residual.manifest_payload_sha256(manifest)

    result = _evaluate(manifest, audit)

    assert result["readiness_outcome"] is None
    assert result["residual_gate"]["reason"] == "expected_audit_diverges_from_adjudicated_baseline"


def test_expected_audit_missing_locked_projection_is_rejected(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _with_refrozen(tmp_path, _manifest(tmp_path, audit), audit)
    manifest["refrozen"].pop("locked_projection")
    manifest["sha256"] = residual.manifest_payload_sha256(manifest)

    result = _evaluate(manifest, audit)

    assert result["readiness_outcome"] is None
    assert result["residual_gate"]["reason"] == "expected_audit_diverges_from_adjudicated_baseline"


def test_expected_audit_report_sha_mismatch_is_rejected(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _with_refrozen(tmp_path, _manifest(tmp_path, audit), audit)
    manifest["refrozen"]["from_report_sha256"] = "0" * 64
    manifest["sha256"] = residual.manifest_payload_sha256(manifest)

    result = _evaluate(manifest, audit)

    assert result["readiness_outcome"] is None
    assert result["residual_gate"]["reason"] == "baseline_report_sha256_mismatch"


def test_readiness_outcome_only_two_legal_values(tmp_path: Path) -> None:
    audit = _audit_report()
    manifest = _manifest(tmp_path, audit)
    scenarios = [
        residual.evaluate_readiness_outcome(_smoke_report(all_ok=True), {}, manifest=manifest),
        _evaluate(manifest, audit),
        _evaluate(manifest, {**audit, "violations": audit["violations"][:-1]}),
        residual.evaluate_readiness_outcome(
            _smoke_report(coverage_source="lending"),
            audit,
            manifest=manifest,
        ),
    ]

    assert {
        scenario["readiness_outcome"] for scenario in scenarios
    } <= {None, "clean_pass", "qualified_pass"}


def test_residual_manifest_is_git_tracked() -> None:
    rel_path = residual.MANIFEST_PATH.relative_to(residual.REPO_ROOT)
    completed = subprocess.run(
        ["git", "-C", str(residual.REPO_ROOT), "ls-files", "--error-unmatch", str(rel_path)],
        capture_output=True,
        check=False,
    )
    assert completed.returncode == 0


def test_audit_report_fixture_matches_producer_universe_digest_schema() -> None:
    class FakeSelection:
        name = "tw_long_tb_v1"
        members = ["1101"]
        path = "/tmp/tw_long_tb_v1.json"
        combined_sha256 = "combined"
        verified = True
        members_sha256 = "members"

    produced = hc._universe_digest(FakeSelection(), ["1101"])
    assert set(_audit_report()["universe_digest"]) == set(produced)


def test_fixture_audit_reaches_qualified_pass() -> None:
    result = residual.evaluate_readiness_outcome(_smoke_report(), _fixture_audit())

    assert result["readiness_outcome"] == "qualified_pass"
    assert result["residual_gate"]["reason"] == "exact_match"
    assert result["residual_gate"]["expected_summary_source"] == "refrozen"
    assert result["ledger_fields"]["residual_violation_count"] == 42
    assert result["ledger_fields"]["affected_symbols"] == 21
    assert result["ledger_fields"]["residual_report_path"] == (
        "runs/holding_cadence_audit/20260829T032957Z/report.json"
    )


@pytest.mark.slow
def test_live_audit_reaches_qualified_pass(live_holding_audit: dict) -> None:
    result = residual.evaluate_readiness_outcome(_smoke_report(), live_holding_audit)

    assert result["readiness_outcome"] == "qualified_pass"
    assert result["residual_gate"]["reason"] == "exact_match"
    assert result["residual_gate"]["expected_summary_source"] == "refrozen"


@pytest.mark.slow
def test_fixture_matches_live_audit(live_holding_audit: dict) -> None:
    fixture = _fixture_audit()

    for key, value in residual._audit_summary_full(live_holding_audit).items():
        assert fixture[key] == value
    assert fixture["violations"] == live_holding_audit["violations"]
