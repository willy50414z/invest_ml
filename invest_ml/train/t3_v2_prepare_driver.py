"""Three-phase, preparation-only driver for the prospective T3-v2 cutover.

The phases intentionally require a clean repository between calls:

1. ``infrastructure`` uploads and verifies the candidate, then stops for commit.
2. ``reserve`` creates the one registry reservation and cutover seal, then stops.
3. ``publish`` uploads committed seal bytes and ends at future-holdout waiting.

There is no formal-execution command in this module.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Mapping

from invest_ml.adjudicate.portfolio_contract import BASE_RESEARCH_LINEAGE
from invest_ml.train.financial_bundle import sha256_file
from invest_ml.train.t3_v2_candidate import CoordinatorLock, FAMILY_LINEAGE, REPO_ROOT
from invest_ml.train.t3_v2_cutover import (
    EXPECTED_SUCCESSOR_RESULT_SHA256,
    RESEARCH_LINE,
    SUCCESSOR_FILES,
    SUCCESSOR_ROOT,
    T3V2CutoverError,
    append_state,
    build_candidate_seal,
    build_cutover_seal,
    build_future_handoff,
    canonical_bytes,
    derive_window_rule,
    read_state,
    reserve_family,
    stage_candidate,
)
from invest_ml.train.t3_v2_infrastructure import (
    RegistryIdentity,
    build_minio_client,
    registry_preflight,
    storage_preflight,
    upload_exact_candidate,
)


EVIDENCE_ROOT = REPO_ROOT / "evidence" / "t3-v2-prospective"
STATE_PATH = EVIDENCE_ROOT / "state.jsonl"
BURNED_CALENDAR = SUCCESSOR_ROOT / "parity" / "judge-equity.json"


def _git(*args: str) -> str:
    completed = subprocess.run(
        ("git", *args), cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )
    if completed.returncode:
        raise T3V2CutoverError(completed.stderr.strip() or "git command failed")
    return completed.stdout.strip()


def _clean_commit() -> str:
    if _git("status", "--porcelain"):
        raise T3V2CutoverError("T3-v2 phase requires a clean committed repository")
    commit = _git("rev-parse", "HEAD")
    if len(commit) != 40:
        raise T3V2CutoverError("cannot resolve the invest_ml commit")
    return commit


def _write_json(path: Path, value: Mapping[str, Any]) -> None:
    payload = canonical_bytes(value) + b"\n"
    if path.exists():
        if path.is_symlink() or path.read_bytes() != payload:
            raise T3V2CutoverError(f"refusing to overwrite non-identical evidence: {path.name}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def _load_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise T3V2CutoverError(f"required evidence is missing: {path.name}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise T3V2CutoverError(f"evidence is not an object: {path.name}")
    return value


def _load_registry_modules(invest_lab_root: Path) -> tuple[Any, Any]:
    source = (invest_lab_root / "langgraph" / "src").resolve()
    if not source.is_dir():
        raise T3V2CutoverError("invest_lab runtime source is unavailable")
    if str(source) not in sys.path:
        sys.path.insert(0, str(source))
    from research_workflow_v3 import external_portfolio_ledger, registry_db

    return external_portfolio_ledger, registry_db


def _identity() -> RegistryIdentity:
    return RegistryIdentity(
        research_line=RESEARCH_LINE,
        lineage=FAMILY_LINEAGE,
        base_research_lineage=BASE_RESEARCH_LINEAGE,
    )


def _record_blocker(code: str, reports: Mapping[str, Any]) -> None:
    blocker = {
        "schema": "invest_ml.t3_v2_preparation_blocker/v1",
        "status": "blocked",
        "terminal": True,
        "blocker_code": code,
        "reports": dict(reports),
        "prospective_outcome_accessed": False,
        "family_reserved": False,
    }
    _write_json(EVIDENCE_ROOT / "blocker.json", blocker)
    append_state(
        STATE_PATH,
        "infrastructure_blocked",
        {"blocker_sha256": hashlib.sha256(canonical_bytes(blocker)).hexdigest()},
    )


def run_infrastructure(*, invest_lab_root: Path) -> dict[str, Any]:
    """Prove services, upload candidate bytes, and stop before reservation."""
    with CoordinatorLock():
        commit = _clean_commit()
        _ledger, registry = _load_registry_modules(invest_lab_root)
        storage = storage_preflight()
        registry_report = registry_preflight(registry, identity=_identity())
        _write_json(EVIDENCE_ROOT / "preflight" / "storage.json", storage)
        _write_json(EVIDENCE_ROOT / "preflight" / "registry.json", registry_report)
        if storage["status"] != "ready" or registry_report["status"] != "ready":
            _record_blocker(
                "infrastructure_preflight_blocked",
                {
                    "storage_status": storage["status"],
                    "storage_error_code": storage["error_code"],
                    "registry_status": registry_report["status"],
                    "registry_error_code": registry_report["error_code"],
                },
            )
            raise T3V2CutoverError("infrastructure preflight blocked")
        window = derive_window_rule(BURNED_CALENDAR)
        candidate = build_candidate_seal(
            producer_commit=commit, window_rule=window
        )
        client, bucket = build_minio_client()
        with tempfile.TemporaryDirectory(prefix="t3-v2-candidate-") as temp:
            staging = Path(temp)
            declared = stage_candidate(staging, candidate)
            prefix = f"t3-v2/candidates/{candidate['sha256']}"
            remote = upload_exact_candidate(
                client,
                bucket=bucket,
                prefix=prefix,
                root=staging,
                declared_sha256=declared,
            )
        _write_json(EVIDENCE_ROOT / "window-template.json", window)
        _write_json(EVIDENCE_ROOT / "candidate-seal.json", candidate)
        _write_json(EVIDENCE_ROOT / "candidate-remote-attestation.json", remote)
        append_state(STATE_PATH, "draft", {"code_commit": commit})
        append_state(
            STATE_PATH,
            "dependency_ready",
            {"dependency_sha256": sha256_file(SUCCESSOR_FILES["successor/dependency.json"])},
        )
        append_state(
            STATE_PATH,
            "parity_passed",
            {"result_sha256": EXPECTED_SUCCESSOR_RESULT_SHA256},
        )
        append_state(
            STATE_PATH,
            "infrastructure_ready",
            {
                "storage_report_sha256": sha256_file(
                    EVIDENCE_ROOT / "preflight" / "storage.json"
                ),
                "registry_report_sha256": sha256_file(
                    EVIDENCE_ROOT / "preflight" / "registry.json"
                ),
                "candidate_sha256": candidate["sha256"],
                "candidate_remote_attestation_sha256": hashlib.sha256(
                    canonical_bytes(remote)
                ).hexdigest(),
            },
        )
        return {
            "status": "infrastructure_ready",
            "candidate_sha256": candidate["sha256"],
            "remote_object_count": remote["object_count"],
        }


def run_reserve(*, invest_lab_root: Path) -> dict[str, Any]:
    """Create/reconcile one reservation and write the un-published cutover seal."""
    with CoordinatorLock():
        commit = _clean_commit()
        events = read_state(STATE_PATH)
        if not events or events[-1]["state"] != "infrastructure_ready":
            raise T3V2CutoverError("reservation requires committed infrastructure_ready")
        candidate = _load_json(EVIDENCE_ROOT / "candidate-seal.json")
        remote = _load_json(EVIDENCE_ROOT / "candidate-remote-attestation.json")
        template = _load_json(EVIDENCE_ROOT / "window-template.json")
        ledger, registry = _load_registry_modules(invest_lab_root)
        reservation = reserve_family(
            reserver=ledger.reserve_external_portfolio_family,
            registry_adapter=registry,
            candidate_sha256=candidate["sha256"],
            window_rule_sha256=template["rule_identity_sha256"],
        )
        window = derive_window_rule(
            BURNED_CALENDAR,
            reservation_committed_at=reservation["reserved_at"],
        )
        if window["rule_identity_sha256"] != template["rule_identity_sha256"]:
            raise T3V2CutoverError("window identity changed after reservation")
        cutover = build_cutover_seal(
            candidate=candidate,
            candidate_remote=remote,
            reservation=reservation,
            reservation_committed_at=reservation["reserved_at"],
            window_rule=window,
            invest_ml_commit=commit,
        )
        handoff = build_future_handoff(cutover)
        _write_json(EVIDENCE_ROOT / "reservation.json", reservation)
        _write_json(EVIDENCE_ROOT / "window.json", window)
        _write_json(EVIDENCE_ROOT / "cutover-seal.json", cutover)
        _write_json(EVIDENCE_ROOT / "future-handoff.json", handoff)
        append_state(
            STATE_PATH,
            "family_reserved",
            {
                "reservation_id": reservation["reservation_id"],
                "serial": reservation["serial"],
                "candidate_sha256": candidate["sha256"],
                "window_rule_sha256": template["rule_identity_sha256"],
            },
        )
        return {
            "status": "family_reserved",
            "reservation_id": reservation["reservation_id"],
            "serial": reservation["serial"],
            "cutover_seal_sha256": cutover["sha256"],
        }


def run_publish() -> dict[str, Any]:
    """Upload committed cutover bytes and stop at waiting_for_future_holdout."""
    with CoordinatorLock():
        commit = _clean_commit()
        events = read_state(STATE_PATH)
        if not events or events[-1]["state"] != "family_reserved":
            raise T3V2CutoverError("publish requires committed family_reserved")
        files = {
            name: EVIDENCE_ROOT / name
            for name in (
                "reservation.json", "window.json", "cutover-seal.json",
                "future-handoff.json",
            )
        }
        cutover = _load_json(files["cutover-seal.json"])
        for path in files.values():
            relative = path.relative_to(REPO_ROOT).as_posix()
            committed = subprocess.run(
                ("git", "show", f"HEAD:{relative}"), cwd=REPO_ROOT,
                capture_output=True, check=False,
            )
            if committed.returncode or hashlib.sha256(committed.stdout).hexdigest() != sha256_file(path):
                raise T3V2CutoverError("cutover package is not committed byte-identically")
        client, bucket = build_minio_client()
        with tempfile.TemporaryDirectory(prefix="t3-v2-cutover-") as temp:
            staging = Path(temp)
            for name, source in files.items():
                (staging / name).write_bytes(source.read_bytes())
            declared = {name: sha256_file(path) for name, path in files.items()}
            remote = upload_exact_candidate(
                client,
                bucket=bucket,
                prefix=f"t3-v2/cutovers/{cutover['sha256']}",
                root=staging,
                declared_sha256=declared,
            )
        _write_json(EVIDENCE_ROOT / "cutover-remote-attestation.json", remote)
        append_state(
            STATE_PATH,
            "sealed",
            {
                "cutover_seal_sha256": cutover["sha256"],
                "remote_attestation_sha256": hashlib.sha256(
                    canonical_bytes(remote)
                ).hexdigest(),
                "committed_from": commit,
            },
        )
        append_state(
            STATE_PATH,
            "waiting_for_future_holdout",
            {
                "cutover_seal_sha256": cutover["sha256"],
                "outcome_access_permitted": False,
            },
        )
        return {
            "status": "waiting_for_future_holdout",
            "cutover_seal_sha256": cutover["sha256"],
            "remote_object_count": remote["object_count"],
            "prospective_outcome_accessed": False,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("infrastructure", "reserve", "publish"))
    parser.add_argument(
        "--invest-lab-root", type=Path, default=REPO_ROOT.parent / "invest_lab"
    )
    args = parser.parse_args(argv)
    if args.phase == "infrastructure":
        result = run_infrastructure(invest_lab_root=args.invest_lab_root)
    elif args.phase == "reserve":
        result = run_reserve(invest_lab_root=args.invest_lab_root)
    else:
        result = run_publish()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
