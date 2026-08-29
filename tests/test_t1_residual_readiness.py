"""Qualified-pass residual gate invariants for T1 readiness."""

from __future__ import annotations

import copy
from pathlib import Path

from invest_ml.train import t1_residual_readiness as residual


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
