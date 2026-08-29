"""Qualified-pass handling for the frozen T1 holding residual."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = Path(__file__).with_name("t1_holding_residual_manifest.json")

QUALIFIED_ALLOWED_FOR = ["T2_select_only", "T3_single_holdout_verdict"]

_UNCLASSIFIED_GAP_FIELDS = (
    "kind",
    "symbol",
    "prev_release",
    "next_release",
    "gap_days",
)
_MISSING_FEATHER_FIELDS = ("kind", "symbol")
_LOCKED_UNIVERSE_DIGEST_FIELDS = ("name", "member_count", "members_sha256")
_SUMMARY_FIELDS = (
    "schema",
    "ok",
    "window",
    "symbol_count",
    "classification_counts",
    "excluded_known_absent",
    "cadence_policy_digest",
    "universe_digest",
)
_NON_UNIVERSE_SUMMARY_FIELDS = tuple(
    field for field in _SUMMARY_FIELDS if field != "universe_digest"
)


def _json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest_payload_sha256(manifest: dict[str, Any]) -> str:
    payload = copy.deepcopy(manifest)
    payload.pop("sha256", None)
    return hashlib.sha256(_json_bytes(payload)).hexdigest()


def _resolve_path(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else REPO_ROOT / p


def load_manifest(path: str | Path = MANIFEST_PATH) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _manifest_status(manifest: dict[str, Any]) -> dict[str, Any]:
    expected = str(manifest.get("sha256") or "")
    actual = manifest_payload_sha256(manifest)
    return {
        "ok": bool(expected) and expected == actual,
        "expected_sha256": expected,
        "actual_sha256": actual,
    }


def _file_evidence(
    path_value: str | Path | None,
    expected_sha256: str | None,
) -> dict[str, Any]:
    expected = str(expected_sha256 or "")
    if not expected:
        return {
            "ok": False,
            "path": None if path_value is None else str(path_value),
            "expected_sha256": expected,
            "actual_sha256": None,
            "reason": "baseline_report_sha256_missing",
        }
    if path_value is None or str(path_value).strip() == "":
        return {
            "ok": False,
            "path": None if path_value is None else str(path_value),
            "expected_sha256": expected,
            "actual_sha256": None,
            "reason": "baseline_report_path_missing",
        }
    path = _resolve_path(path_value)
    if not path.exists():
        return {
            "ok": True,
            "path": str(path),
            "expected_sha256": expected,
            "actual_sha256": None,
            "reason": "baseline_report_absent",
        }
    if not path.is_file():
        return {
            "ok": False,
            "path": str(path),
            "expected_sha256": expected,
            "actual_sha256": None,
            "reason": "baseline_report_path_missing",
        }
    actual = sha256_file(path)
    return {
        "ok": bool(expected) and actual == expected,
        "path": str(path),
        "expected_sha256": expected,
        "actual_sha256": actual,
        "reason": "baseline_report_sha256_mismatch" if actual != expected else "match",
    }


def _report_file_status(
    manifest: dict[str, Any],
    *,
    baseline_report_path: str | Path | None = None,
) -> dict[str, Any]:
    source = manifest.get("source_report", {})
    return _file_evidence(
        baseline_report_path if baseline_report_path is not None else source.get("path"),
        source.get("sha256"),
    )


def _identity(violation: dict[str, Any]) -> dict[str, Any]:
    kind = str(violation.get("kind"))
    if kind == "unclassified_gap":
        return {
            "kind": kind,
            "symbol": str(violation["symbol"]),
            "prev_release": str(violation["prev_release"]),
            "next_release": str(violation["next_release"]),
            "gap_days": int(violation["gap_days"]),
        }
    if kind == "missing_holding_feather":
        return {
            "kind": kind,
            "symbol": str(violation["symbol"]),
        }
    raise ValueError(f"unsupported holding residual kind: {kind!r}")


def _sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
    return (
        item.get("kind"),
        item.get("symbol"),
        item.get("prev_release"),
        item.get("next_release"),
        item.get("gap_days"),
    )


def _expected_residuals(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    residuals = manifest.get("residuals", {})
    items = [
        {field: row[field] for field in _UNCLASSIFIED_GAP_FIELDS}
        for row in residuals.get("unclassified_gap", [])
    ]
    items.extend(
        {field: row[field] for field in _MISSING_FEATHER_FIELDS}
        for row in residuals.get("missing_holding_feather", [])
    )
    return sorted((_identity(item) for item in items), key=_sort_key)


def residuals_from_holding_audit(report: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(
        (_identity(v) for v in report.get("violations", [])),
        key=_sort_key,
    )


def _residual_keys(items: list[dict[str, Any]]) -> set[str]:
    return {json.dumps(item, sort_keys=True, separators=(",", ":")) for item in items}


def _locked_universe_digest(value: dict[str, Any] | None) -> dict[str, Any]:
    digest = value or {}
    return {field: digest.get(field) for field in _LOCKED_UNIVERSE_DIGEST_FIELDS}


def _audit_summary_full(report: dict[str, Any]) -> dict[str, Any]:
    return {field: report.get(field) for field in _SUMMARY_FIELDS}


def _audit_summary(report: dict[str, Any]) -> dict[str, Any]:
    summary = _audit_summary_full(report)
    summary["universe_digest"] = _locked_universe_digest(summary.get("universe_digest"))
    return summary


def _summary_expected_from_manifest(
    manifest: dict[str, Any],
) -> tuple[dict[str, Any], str, dict[str, Any] | None]:
    refrozen = manifest.get("refrozen")
    if isinstance(refrozen, dict):
        return refrozen.get("summary", {}), "refrozen", refrozen
    return manifest.get("source_report", {}).get("summary", {}), "source_report", None


def _refrozen_report_status(refrozen: dict[str, Any] | None) -> dict[str, Any] | None:
    if refrozen is None:
        return None
    return _file_evidence(refrozen.get("from_report_path"), refrozen.get("from_report_sha256"))


def _refrozen_baseline_invariant_status(
    manifest: dict[str, Any],
    refrozen: dict[str, Any] | None,
) -> dict[str, Any]:
    if refrozen is None:
        return {"ok": True, "reason": "not_applicable"}
    source_summary = manifest.get("source_report", {}).get("summary", {})
    refrozen_summary = refrozen.get("summary", {})
    for field in _NON_UNIVERSE_SUMMARY_FIELDS:
        if source_summary.get(field) != refrozen_summary.get(field):
            return {
                "ok": False,
                "reason": "expected_audit_diverges_from_adjudicated_baseline",
                "field": field,
            }
    source_universe = source_summary.get("universe_digest") or {}
    refrozen_universe = refrozen_summary.get("universe_digest") or {}
    for field in ("name", "member_count"):
        if source_universe.get(field) != refrozen_universe.get(field):
            return {
                "ok": False,
                "reason": "expected_audit_diverges_from_adjudicated_baseline",
                "field": f"universe_digest.{field}",
            }
    locked_projection = refrozen.get("locked_projection")
    if locked_projection is None:
        return {
            "ok": False,
            "reason": "expected_audit_diverges_from_adjudicated_baseline",
            "field": "locked_projection",
        }
    if locked_projection != _locked_universe_digest(refrozen_universe):
        return {
            "ok": False,
            "reason": "expected_audit_diverges_from_adjudicated_baseline",
            "field": "locked_projection",
        }
    return {"ok": True, "reason": "match"}


def _members_sha256_available(*summaries: dict[str, Any]) -> bool:
    return all(
        bool((summary.get("universe_digest") or {}).get("members_sha256"))
        for summary in summaries
    )


def _coverage_failure_is_holding_only(report: dict[str, Any]) -> tuple[bool, str]:
    failed_tables = [
        name
        for name in report.get("gate_tables", [])
        if not bool(report.get(name, {}).get("ok"))
    ]
    if failed_tables != ["coverage"]:
        return False, "non_coverage_gate_failed"

    violations = list(report.get("coverage", {}).get("violations", []))
    if not violations:
        return False, "coverage_failed_without_violations"
    sources = {str(v.get("source")) for v in violations}
    if sources != {"holding"}:
        return False, "coverage_failure_not_holding_only"
    return True, "holding_only"


def evaluate_readiness_outcome(
    report: dict[str, Any],
    holding_audit_report: dict[str, Any],
    *,
    manifest_path: str | Path = MANIFEST_PATH,
    manifest: dict[str, Any] | None = None,
    baseline_report_path: str | Path | None = None,
) -> dict[str, Any]:
    """Return clean/qualified/null readiness without mutating gate verdicts."""
    all_ok = bool(report.get("all_ok"))
    if all_ok:
        return {
            "readiness_outcome": "clean_pass",
            "all_ok": True,
            "residual_gate": {"ok": None, "reason": "not_needed_for_clean_pass"},
            "ledger_fields": {},
        }

    try:
        loaded_manifest = manifest if manifest is not None else load_manifest(manifest_path)
        manifest_status = _manifest_status(loaded_manifest)
        baseline_status = _report_file_status(
            loaded_manifest,
            baseline_report_path=baseline_report_path,
        )
        summary_source_raw, summary_source, refrozen = _summary_expected_from_manifest(
            loaded_manifest
        )
        refrozen_report_status = _refrozen_report_status(refrozen)
        refrozen_invariant_status = _refrozen_baseline_invariant_status(
            loaded_manifest,
            refrozen,
        )
        expected = _expected_residuals(loaded_manifest)
        actual = residuals_from_holding_audit(holding_audit_report)
    except Exception as exc:
        return {
            "readiness_outcome": None,
            "all_ok": False,
            "residual_gate": {
                "ok": False,
                "reason": "residual_gate_error",
                "error": str(exc),
            },
            "ledger_fields": {},
        }

    holding_only, coverage_reason = _coverage_failure_is_holding_only(report)
    expected_keys = _residual_keys(expected)
    actual_keys = _residual_keys(actual)
    summary_expected = _audit_summary(summary_source_raw)
    summary_actual = _audit_summary(holding_audit_report)
    members_available = _members_sha256_available(summary_expected, summary_actual)
    exact_match = (
        manifest_status["ok"]
        and baseline_status["ok"]
        and (refrozen_report_status is None or refrozen_report_status["ok"])
        and refrozen_invariant_status["ok"]
        and holding_only
        and expected_keys == actual_keys
        and members_available
        and summary_expected == summary_actual
    )
    reason = "exact_match" if exact_match else "mismatch"
    if not manifest_status["ok"]:
        reason = "manifest_sha256_mismatch"
    elif not baseline_status["ok"]:
        reason = baseline_status["reason"]
    elif refrozen_report_status is not None and not refrozen_report_status["ok"]:
        reason = refrozen_report_status["reason"]
    elif not refrozen_invariant_status["ok"]:
        reason = refrozen_invariant_status["reason"]
    elif not holding_only:
        reason = coverage_reason
    elif expected_keys != actual_keys:
        reason = "residual_set_mismatch"
    elif not members_available:
        reason = "universe_members_sha256_unavailable"
    elif summary_expected != summary_actual:
        reason = "holding_audit_summary_mismatch"

    manifest_sha = loaded_manifest.get("sha256")
    applies_to = loaded_manifest.get("applies_to", {})
    residual_gate = {
        "ok": exact_match,
        "reason": reason,
        "manifest_id": loaded_manifest.get("manifest_id"),
        "manifest_sha256": manifest_sha,
        "manifest_status": manifest_status,
        "baseline_report_status": baseline_status,
        "refrozen_report_status": refrozen_report_status,
        "refrozen_invariant_status": refrozen_invariant_status,
        "expected_summary_source": summary_source,
        "expected_residual_violation_count": len(expected),
        "actual_residual_violation_count": len(actual),
        "expected_affected_symbols": applies_to.get("affected_symbols"),
        "actual_affected_symbols": len({item["symbol"] for item in actual}),
        "allowed_for": QUALIFIED_ALLOWED_FOR,
        "new_residuals_require": "HUMAN_REQUIRED",
    }

    if not exact_match:
        return {
            "readiness_outcome": None,
            "all_ok": False,
            "residual_gate": residual_gate,
            "ledger_fields": {},
        }

    ledger_fields = {
        "residual_manifest_id": loaded_manifest["manifest_id"],
        "residual_manifest_sha256": str(manifest_sha),
        "residual_report_path": str(loaded_manifest["source_report"]["path"]),
        "affected_symbols": int(applies_to["affected_symbols"]),
        "residual_violation_count": int(applies_to["residual_violation_count"]),
        "allowed_for": QUALIFIED_ALLOWED_FOR,
        "new_residuals_require": "HUMAN_REQUIRED",
    }
    return {
        "readiness_outcome": "qualified_pass",
        "all_ok": False,
        "residual_gate": residual_gate,
        "ledger_fields": ledger_fields,
    }


__all__ = [
    "MANIFEST_PATH",
    "QUALIFIED_ALLOWED_FOR",
    "evaluate_readiness_outcome",
    "load_manifest",
    "manifest_payload_sha256",
    "residuals_from_holding_audit",
    "sha256_file",
]
