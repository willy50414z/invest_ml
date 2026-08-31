"""Freeze the records-only T3 2024+ hold-out audit atomically."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

from invest_ml.train.holdout_audit import (
    AUDIT_ID,
    HOLDOUT_AUDIT_PATH,
    SCHEMA,
    audit_definition_contract,
    audit_payload_sha256,
    inventory_is_valid,
    required_by_contract,
    resolve_holdout_audit,
    scan_repository,
    scope_limits_contract,
)

EXPECTED_HOLDOUT = ("2024-04-01", "2026-07-27")
REPO_ROOT = Path(__file__).resolve().parents[2]


class HoldoutAuditFreezeError(RuntimeError):
    """Raised when a candidate artifact cannot be safely published."""


def _git_head(repo_root: Path) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def build_payload(
    *,
    repo_root: str | Path,
    expected_holdout: tuple[str, str],
    generated_at: str,
) -> dict[str, Any]:
    """Build an artifact from a fresh filesystem scan, without reading market data."""
    root = Path(repo_root).resolve()
    scan = scan_repository(root, expected_holdout=expected_holdout)
    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "audit_id": AUDIT_ID,
        "sha256_scope": "canonical JSON excluding top-level sha256",
        "generated_at": generated_at,
        "git_head": _git_head(root),
        "expected_holdout": list(expected_holdout),
        "required_by": required_by_contract(),
        "audit_definition": audit_definition_contract(),
        **scan,
        "scope_limits": scope_limits_contract(),
    }
    payload["sha256"] = audit_payload_sha256(payload)
    return payload


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def publish(
    payload: dict[str, Any],
    *,
    target: str | Path,
    repo_root: str | Path,
    expected_holdout: tuple[str, str],
    apply: bool,
) -> None:
    """Validate a sibling temp file before optional atomic replacement."""
    if not inventory_is_valid(payload.get("scan_files")):
        raise HoldoutAuditFreezeError("inventory contains a duplicate, error, or invalid sha256")
    classifications_sha256 = payload.get("classifications_sha256")
    if (
        not isinstance(classifications_sha256, str)
        or len(classifications_sha256) != 64
        or any(character not in "0123456789abcdef" for character in classifications_sha256)
    ):
        raise HoldoutAuditFreezeError("classification inventory digest is invalid")
    if payload.get("classifications_valid") is not True:
        raise HoldoutAuditFreezeError("classification table violates its closed contract")
    target_path = Path(target)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temp = target_path.with_name(f".{target_path.name}.{os.getpid()}.tmp")
    try:
        _write_json(temp, payload)
        resolution = resolve_holdout_audit(
            expected_holdout=expected_holdout,
            repo_root=repo_root,
            audit_path=temp,
        )
        if not resolution.artifact_valid:
            failed = sorted(key for key, ok in resolution.checks.items() if not ok)
            raise HoldoutAuditFreezeError(
                f"temporary artifact validation failed ({resolution.reason}): {failed}"
            )
        # An honest non-clean audit is publishable.  Only artifact validity is
        # the publication gate; ``ok`` remains the future T3 adjudication gate.
        if apply:
            temp.replace(target_path)
    finally:
        temp.unlink(missing_ok=True)


def generate(
    *,
    repo_root: str | Path,
    expected_holdout: tuple[str, str],
    target: str | Path = HOLDOUT_AUDIT_PATH,
    apply: bool = False,
    generated_at: str | None = None,
    out: TextIO | None = None,
) -> dict[str, Any]:
    """Scan repository records and validate or publish their frozen result."""
    out = out or sys.stdout
    payload = build_payload(
        repo_root=repo_root,
        expected_holdout=expected_holdout,
        generated_at=generated_at or datetime.now(timezone.utc).isoformat(),
    )
    publish(
        payload,
        target=target,
        repo_root=repo_root,
        expected_holdout=expected_holdout,
        apply=apply,
    )
    print("APPLY MODE: artifact published." if apply else "DRY RUN: no writes.", file=out)
    print(
        json.dumps(
            {
                "artifact_valid": True,
                "ok": payload["ok"],
                "status": payload["status"],
                "face_statuses": {
                    name: face["status"] for name, face in payload["faces"].items()
                },
                "scan_file_count": len(payload["scan_files"]),
                "spanning_candidate_count": payload["spanning_candidate_count"],
                "unclassified_count": payload["unclassified_count"],
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
        file=out,
    )
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="atomically publish the artifact")
    mode.add_argument(
        "--check",
        action="store_true",
        help="validate the committed artifact against the current repository without rebuilding it",
    )
    parser.add_argument("--artifact", default=str(HOLDOUT_AUDIT_PATH))
    parser.add_argument("--repo-root", default=str(REPO_ROOT))
    parser.add_argument(
        "--expected-holdout",
        nargs=2,
        metavar=("START", "END"),
        required=True,
        help="explicit inclusive candidate hold-out range",
    )
    args = parser.parse_args(argv)
    try:
        expected_holdout = tuple(args.expected_holdout)
        if args.check:
            resolution = resolve_holdout_audit(
                expected_holdout=expected_holdout,
                repo_root=args.repo_root,
                audit_path=args.artifact,
            )
            print(
                json.dumps(
                    {
                        "artifact_valid": resolution.artifact_valid,
                        "ok": resolution.ok,
                        "status": resolution.status,
                        "reason": resolution.reason,
                        "face_statuses": resolution.face_statuses,
                        "failed_checks": sorted(
                            name for name, passed in resolution.checks.items() if not passed
                        ),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
            return 0 if resolution.artifact_valid else 1
        payload = generate(
            repo_root=args.repo_root,
            expected_holdout=expected_holdout,
            target=args.artifact,
            apply=args.apply,
        )
    except Exception as exc:
        print(f"hold-out audit failed: {exc}", file=sys.stderr)
        return 1
    return 0 if payload["ok"] is True else 1


if __name__ == "__main__":  # pragma: no cover - exercised through main tests
    raise SystemExit(main())


__all__ = [
    "EXPECTED_HOLDOUT",
    "HoldoutAuditFreezeError",
    "build_payload",
    "generate",
    "main",
    "publish",
]
