"""Refreeze the T1 holding residual manifest without changing the ruling anchor."""

from __future__ import annotations

import argparse
import copy
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

from invest_ml.feature.universe import load_universe_artifact

from . import t1_residual_readiness as residual

TOOL_NAME = "invest_ml.train.freeze_residual_manifest"
DEFAULT_REASON = "refreeze holding residual manifest after universe provenance refresh"


class ManifestFreezeError(RuntimeError):
    """Raised when a proposed residual-manifest refreeze is not admissible."""


def _json_dumps(value: Any, *, sort_keys: bool = True) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=sort_keys)


def _load_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write_json(path: str | Path, value: dict[str, Any]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(_json_dumps(value, sort_keys=False) + "\n", encoding="utf-8")


def _relative_or_str(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(residual.REPO_ROOT))
    except ValueError:
        return str(path)


def _diff_keys(left: set[str], right: set[str]) -> dict[str, list[str]]:
    return {
        "new-only": sorted(left - right),
        "manifest-only": sorted(right - left),
    }


def _validate_source_report_evidence(manifest: dict[str, Any]) -> dict[str, Any]:
    status = residual._report_file_status(manifest)
    if not status["ok"]:
        raise ManifestFreezeError(f"source report evidence failed: {status['reason']}")
    return status


def _validate_baseline_universe(
    *,
    baseline_universe_file: str | Path | None,
    source_summary: dict[str, Any],
    audit_members_sha256: str,
) -> dict[str, Any]:
    if baseline_universe_file is None:
        raise ManifestFreezeError("baseline universe file required for bootstrap refreeze")
    try:
        payload = load_universe_artifact(baseline_universe_file)
    except Exception as exc:
        raise ManifestFreezeError(
            f"baseline universe artifact invalid: {exc}"
        ) from exc

    if payload.get("schema") != "invest_ml.universe/v1":
        raise ManifestFreezeError("baseline universe artifact invalid: bad schema")

    members_sha256 = str(payload.get("members_sha256") or "")
    if not members_sha256:
        raise ManifestFreezeError("baseline universe artifact has no members_sha256")

    source_universe = source_summary.get("universe_digest") or {}
    name = str(payload.get("name") or Path(baseline_universe_file).stem)
    if name != source_universe.get("name"):
        raise ManifestFreezeError("baseline universe name mismatch")
    if payload.get("member_count") != source_universe.get("member_count"):
        raise ManifestFreezeError("baseline universe member_count mismatch")
    if payload.get("combined_sha256") != source_universe.get("combined_sha256"):
        raise ManifestFreezeError("baseline universe combined_sha256 mismatch")
    if members_sha256 != audit_members_sha256:
        raise ManifestFreezeError("baseline universe members_sha256 mismatch")
    return {
        "baseline_universe_path": _relative_or_str(Path(baseline_universe_file)),
        "baseline_universe_combined_sha256": str(payload.get("combined_sha256") or ""),
        "baseline_universe_members_sha256": members_sha256,
        "note": (
            "adjudicated baseline membership comes from the universe artifact whose "
            "combined_sha256 matches source_report.summary.universe_digest.combined_sha256"
        ),
    }


def _validate_refreeze(
    *,
    manifest: dict[str, Any],
    audit_report: dict[str, Any],
    baseline_universe_file: str | Path | None,
    out: TextIO,
) -> dict[str, Any] | None:
    manifest_status = residual._manifest_status(manifest)
    if not manifest_status["ok"]:
        raise ManifestFreezeError("manifest sha256 mismatch")

    _validate_source_report_evidence(manifest)

    expected_keys = residual._residual_keys(residual._expected_residuals(manifest))
    actual_keys = residual._residual_keys(residual.residuals_from_holding_audit(audit_report))
    if expected_keys != actual_keys:
        print("residual set changed - requires a new HUMAN_REQUIRED ruling", file=out)
        print(_json_dumps(_diff_keys(actual_keys, expected_keys)), file=out)
        raise ManifestFreezeError("residual set changed")

    source_summary = manifest.get("source_report", {}).get("summary", {})
    audit_summary = residual._audit_summary_full(audit_report)
    for field in residual._NON_UNIVERSE_SUMMARY_FIELDS:
        if source_summary.get(field) != audit_summary.get(field):
            raise ManifestFreezeError(f"locked summary field changed: {field}")

    source_universe = source_summary.get("universe_digest") or {}
    audit_universe = audit_summary.get("universe_digest") or {}
    for field in ("name", "member_count"):
        if source_universe.get(field) != audit_universe.get(field):
            raise ManifestFreezeError(f"universe_digest.{field} changed")

    audit_members_sha256 = str(audit_universe.get("members_sha256") or "")
    if not audit_members_sha256:
        raise ManifestFreezeError("members_sha256_missing_in_audit_report")

    refrozen = manifest.get("refrozen") or {}
    locked_projection = refrozen.get("locked_projection") or {}
    current_members_sha256 = str(locked_projection.get("members_sha256") or "")
    if current_members_sha256:
        if current_members_sha256 != audit_members_sha256:
            raise ManifestFreezeError("universe membership changed - requires a new ruling")
        return None

    return _validate_baseline_universe(
        baseline_universe_file=baseline_universe_file,
        source_summary=source_summary,
        audit_members_sha256=audit_members_sha256,
    )


def _with_refrozen(
    *,
    manifest: dict[str, Any],
    audit_report: dict[str, Any],
    audit_report_path: Path,
    audit_report_sha256: str,
    frozen_at: str,
    reason: str,
    bootstrap: dict[str, Any] | None,
) -> dict[str, Any]:
    updated = copy.deepcopy(manifest)
    summary = residual._audit_summary_full(audit_report)
    refrozen = {
        "at": frozen_at,
        "from_report_path": _relative_or_str(audit_report_path),
        "from_report_sha256": audit_report_sha256,
        "summary": summary,
        "locked_projection": residual._locked_universe_digest(summary.get("universe_digest")),
        "tool": TOOL_NAME,
        "reason": reason,
    }
    if bootstrap is None:
        existing_bootstrap = (manifest.get("refrozen") or {}).get("bootstrap")
        if existing_bootstrap is not None:
            bootstrap = copy.deepcopy(existing_bootstrap)
    if bootstrap is not None:
        refrozen["bootstrap"] = bootstrap

    ordered: dict[str, Any] = {}
    for key, value in updated.items():
        if key == "refrozen":
            continue
        ordered[key] = value
        if key == "source_report":
            ordered["refrozen"] = refrozen
    if "refrozen" not in ordered:
        ordered["refrozen"] = refrozen
    ordered["sha256"] = residual.manifest_payload_sha256(ordered)
    return ordered


def emit_audit_fixture(
    *,
    audit_report: dict[str, Any],
    audit_report_path: Path,
    audit_report_sha256: str,
    generated_at: str,
    path: str | Path,
) -> None:
    projection = residual._audit_summary_full(audit_report)
    projection["violations"] = audit_report.get("violations", [])
    projection["_provenance"] = {
        "source_report_path": _relative_or_str(audit_report_path),
        "source_report_sha256": audit_report_sha256,
        "generated_at": generated_at,
        "tool": TOOL_NAME,
        "note": (
            "symbols[] dropped; this is the projection consumed by "
            "evaluate_readiness_outcome"
        ),
    }
    _write_json(path, projection)


def run(
    *,
    audit_report: str | Path,
    manifest_path: str | Path = residual.MANIFEST_PATH,
    baseline_universe_file: str | Path | None = None,
    emit_audit_fixture_path: str | Path | None = None,
    reason: str = DEFAULT_REASON,
    apply: bool = False,
    frozen_at: str | None = None,
    out: TextIO | None = None,
) -> int:
    out = out or sys.stdout
    audit_path = Path(audit_report)
    if not audit_path.exists() or not audit_path.is_file():
        raise ManifestFreezeError(f"audit report missing: {audit_path}")

    manifest = residual.load_manifest(manifest_path)
    audit = _load_json(audit_path)
    audit_sha256 = residual.sha256_file(audit_path)
    frozen_at_value = frozen_at or datetime.now(timezone.utc).isoformat()

    bootstrap = _validate_refreeze(
        manifest=manifest,
        audit_report=audit,
        baseline_universe_file=baseline_universe_file,
        out=out,
    )
    updated = _with_refrozen(
        manifest=manifest,
        audit_report=audit,
        audit_report_path=audit_path,
        audit_report_sha256=audit_sha256,
        frozen_at=frozen_at_value,
        reason=reason,
        bootstrap=bootstrap,
    )

    print("APPLY MODE: write residual manifest." if apply else "DRY RUN: no writes.", file=out)
    print(f"manifest: {manifest_path}", file=out)
    print(f"audit_report: {audit_path}", file=out)
    print(f"new_manifest_sha256: {updated['sha256']}", file=out)
    print(_json_dumps(updated["refrozen"]), file=out)

    if apply:
        _write_json(manifest_path, updated)
        if emit_audit_fixture_path is not None:
            emit_audit_fixture(
                audit_report=audit,
                audit_report_path=audit_path,
                audit_report_sha256=audit_sha256,
                generated_at=frozen_at_value,
                path=emit_audit_fixture_path,
            )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Refreeze the T1 holding residual manifest after a live audit."
    )
    parser.add_argument("--audit-report", required=True, help="holding cadence report.json")
    parser.add_argument(
        "--manifest",
        default=str(residual.MANIFEST_PATH),
        help="residual manifest path",
    )
    parser.add_argument(
        "--baseline-universe-file",
        default=None,
        help="bootstrap universe artifact matching the adjudicated source report",
    )
    parser.add_argument(
        "--emit-audit-fixture",
        default=None,
        help="write a tracked projected audit fixture when --apply is set",
    )
    parser.add_argument("--reason", default=DEFAULT_REASON)
    parser.add_argument("--frozen-at", default=None)
    parser.add_argument("--apply", action="store_true", help="write files")
    args = parser.parse_args(argv)
    try:
        return run(
            audit_report=args.audit_report,
            manifest_path=args.manifest,
            baseline_universe_file=args.baseline_universe_file,
            emit_audit_fixture_path=args.emit_audit_fixture,
            reason=args.reason,
            apply=args.apply,
            frozen_at=args.frozen_at,
        )
    except ManifestFreezeError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
