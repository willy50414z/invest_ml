"""Prospective T1-v2 preflight and single-use canonical readiness entry point."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from invest_ml.feature.universe import load_universe_artifact
from invest_ml.train import t1_full
from invest_ml.train.freeze_temporal_applicability import check_manifest
from invest_ml.train.t1_v1_failure_baseline import validate_payload as validate_v1_baseline
from invest_ml.train.t1_v2_remediation import validate_ledger
from invest_ml.train.t1_v2_source_closure import (
    ACTIVE_INDEX_PATH as SOURCE_CLOSURE_ACTIVE_PATH,
    EVIDENCE_ROOT as SOURCE_CLOSURE_EVIDENCE_ROOT,
    check_generation as check_source_closure,
)


SCHEMA = "invest_ml.t1_full_v2/v1"
PREFLIGHT_SCHEMA = "invest_ml.t1_full_v2_preflight/v1"
BLOCKER_SCHEMA = "invest_ml.t1_full_v2_blocker/v1"
REPO_ROOT = Path(__file__).resolve().parents[2]
RUNS_ROOT = REPO_ROOT / "runs/t1_full_v2"
LEDGER_PATH = REPO_ROOT / "runs/trials.jsonl"
PREFLIGHT_PATH = (
    REPO_ROOT
    / "openspec/changes/remediate-t1-readiness-evidence/evidence/"
    "t1-v2-preflight-no-go.json"
)
BLOCKER_PATH = REPO_ROOT / "notes/t1-runs/20260910Z-t1-v2-preflight-blocking.json"

BASELINE_PATH = REPO_ROOT / "invest_ml/train/t1_v1_failure_baseline.json"
APPLICABILITY_PATH = (
    REPO_ROOT
    / "openspec/changes/remediate-t1-readiness-evidence/evidence/"
    "t1-v2-applicability-no-go.json"
)
REMEDIATION_PATH = (
    REPO_ROOT
    / "openspec/changes/remediate-t1-readiness-evidence/evidence/"
    "t1-v2-remediation-ledger.json"
)
SOURCE_RECONCILIATION_PATH = (
    REPO_ROOT
    / "openspec/changes/remediate-t1-readiness-evidence/evidence/"
    "t1-v2-source-reconciliation.json"
)
UNIVERSE_PATH = REPO_ROOT / "universe/tw_long_tb_v1.json"


class T1V2Error(RuntimeError):
    """The v2 preflight/canonical contract failed closed."""


def _load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise T1V2Error(f"JSON root must be an object: {path}")
    return value


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _git_state() -> dict[str, Any]:
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    return {"head": head, "clean": not dirty, "dirty_paths": sorted(dirty)}


def input_fingerprint() -> dict[str, Any]:
    paths = {
        "v1_baseline": BASELINE_PATH,
        "applicability": APPLICABILITY_PATH,
        "remediation": REMEDIATION_PATH,
        "source_reconciliation": SOURCE_RECONCILIATION_PATH,
        "frozen_universe": UNIVERSE_PATH,
    }
    if SOURCE_CLOSURE_ACTIVE_PATH.exists():
        active = _load(SOURCE_CLOSURE_ACTIVE_PATH)
        generation_id = str(active.get("generation_id", ""))
        closure_path = (
            SOURCE_CLOSURE_EVIDENCE_ROOT
            / "generations"
            / generation_id
            / "closure.json"
        )
        paths["source_closure_active"] = SOURCE_CLOSURE_ACTIVE_PATH
        paths["source_closure"] = closure_path
    artifact_hashes = {
        name: {"path": path.relative_to(REPO_ROOT).as_posix(), "sha256": _sha256(path)}
        for name, path in sorted(paths.items())
    }
    payload = {"artifacts": artifact_hashes, "git": _git_state()}
    payload["sha256"] = _digest(payload)
    return payload


def build_preflight() -> dict[str, Any]:
    baseline = _load(BASELINE_PATH)
    validate_v1_baseline(baseline)
    universe = load_universe_artifact(UNIVERSE_PATH)
    members = [str(symbol) for symbol in universe["members"]]
    if len(members) != 300:
        raise T1V2Error("T1-v2 requires the frozen 300-member universe")
    applicability_result = check_manifest(APPLICABILITY_PATH)
    remediation = _load(REMEDIATION_PATH)
    validate_ledger(remediation, baseline=baseline, repo_root=REPO_ROOT)

    source_closure = check_source_closure()

    coverage_ok = bool(remediation["readiness_preflight"]["ok"])
    applicability_ok = bool(applicability_result["ok"])
    source_closure_ok = source_closure["decision"] == "go"
    go = coverage_ok and applicability_ok and source_closure_ok
    stages = {
        "v1_baseline": "passed",
        "frozen_300": "passed",
        "source_fingerprints": "passed",
        "source_closure": "passed" if source_closure_ok else "blocked",
        "temporal_applicability": "passed" if applicability_ok else "blocked",
        "coverage_reconciliation": "passed" if coverage_ok else "blocked",
        "boundary_warmup": "pending_canonical_fit" if go else "skipped_due_coverage",
        "nan": "pending_canonical_fit" if go else "skipped_due_coverage",
        "leakage": "pending_canonical_fit" if go else "skipped_due_coverage",
        "training_feasibility": "pending_canonical_fit" if go else "skipped_due_coverage",
    }
    payload: dict[str, Any] = {
        "schema": PREFLIGHT_SCHEMA,
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "decision": "go" if go else "no_go",
        "holdout_look": False,
        "booked": False,
        "trial_count_before": 27,
        "canonical_run_permitted": go,
        "pass_ceiling": "qualified_pass",
        "applicability_used": True,
        "universe": {
            "name": universe["name"],
            "member_count": len(members),
            "members_sha256": universe["members_sha256"],
        },
        "v1_backlink": {
            "run_id": baseline["canonical_run"]["run_id"],
            "report_sha256": baseline["canonical_run"]["report_sha256"],
            "blocking_sha256": baseline["canonical_run"]["blocking_sha256"],
        },
        "input_fingerprint": input_fingerprint(),
        "source_closure": source_closure,
        "stages": stages,
        "applicability": applicability_result,
        "remediation": {
            "sha256": remediation["sha256"],
            "summary": remediation["summary"],
            "unresolved_count": remediation["unresolved_count"],
            "unresolved_exact_set": remediation["unresolved_exact_set"],
        },
    }
    payload["sha256"] = _digest(payload)
    return payload


def validate_preflight(payload: Mapping[str, Any]) -> None:
    if payload.get("schema") != PREFLIGHT_SCHEMA:
        raise T1V2Error("preflight schema mismatch")
    if payload.get("holdout_look") is not False or payload.get("booked") is not False:
        raise T1V2Error("preflight safety flags changed")
    if "readiness_outcome" in payload:
        raise T1V2Error("preflight must not publish a readiness outcome")
    unsigned = dict(payload)
    digest = unsigned.pop("sha256", None)
    if digest != _digest(unsigned):
        raise T1V2Error("preflight sha256 mismatch")
    if payload.get("decision") not in {"go", "no_go"}:
        raise T1V2Error("preflight decision is open")
    if payload.get("canonical_run_permitted") is not (payload["decision"] == "go"):
        raise T1V2Error("canonical permission disagrees with decision")
    if payload.get("pass_ceiling") != "qualified_pass" or payload.get("applicability_used") is not True:
        raise T1V2Error("applicability use must cap the pass at qualified")
    if payload.get("universe", {}).get("member_count") != 300:
        raise T1V2Error("preflight lost frozen-300 accounting")
    source_closure = payload.get("source_closure")
    if not isinstance(source_closure, Mapping) or source_closure.get("ok") is not True:
        raise T1V2Error("source-closure evidence is unavailable")
    if source_closure.get("decision") != "go" and payload.get("decision") != "no_go":
        raise T1V2Error("source-closure NO-GO did not block T1-v2")


def _publish_no_clobber(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as handle:
        handle.write(body)
        handle.flush()
        os.fsync(handle.fileno())


def publish_preflight(payload: Mapping[str, Any], *, path: Path = PREFLIGHT_PATH) -> None:
    validate_preflight(payload)
    _publish_no_clobber(path, payload)


def build_blocker(preflight: Mapping[str, Any]) -> dict[str, Any]:
    validate_preflight(preflight)
    if preflight["decision"] != "no_go":
        raise T1V2Error("a GO preflight cannot create a blocker")
    payload: dict[str, Any] = {
        "schema": BLOCKER_SCHEMA,
        "status": "blocked",
        "stage": "preflight",
        "holdout_look": False,
        "canonical_run_started": False,
        "trial_count_before": 27,
        "trial_count_after": 27,
        "preflight_sha256": preflight["sha256"],
        "input_fingerprint_sha256": preflight["input_fingerprint"]["sha256"],
        "unresolved_count": preflight["remediation"]["unresolved_count"],
        "unresolved_exact_set": preflight["remediation"]["unresolved_exact_set"],
        "next_action": "取得財報 PIT announce clock 與其餘 exact source evidence 後重建 change；不得執行 canonical。",
    }
    payload["sha256"] = _digest(payload)
    return payload


def _assert_clean_and_matching(preflight: Mapping[str, Any]) -> None:
    validate_preflight(preflight)
    if preflight["decision"] != "go":
        raise T1V2Error("canonical refused: latest preflight is NO-GO")
    current = input_fingerprint()
    if current != preflight["input_fingerprint"]:
        raise T1V2Error("canonical refused: input fingerprint drifted after preflight")
    if current["git"]["clean"] is not True:
        raise T1V2Error("canonical refused: worktree is not clean")


def run_canonical(
    *,
    preflight_path: Path,
    run_id: str,
    data_root: str | Path | None = None,
) -> tuple[dict[str, Any], Path]:
    preflight = _load(preflight_path)
    _assert_clean_and_matching(preflight)
    t1_full.validate_run_id(run_id)
    report_target = RUNS_ROOT / run_id / "report.json"
    if report_target.exists() or report_target.parent.exists():
        raise T1V2Error("canonical run id already exists")

    backup = REPO_ROOT / f"runs/backups/trials-before-t1-v2-{run_id}.jsonl"
    if backup.exists():
        raise T1V2Error("canonical ledger backup already exists")
    backup.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER_PATH.open("rb") as source, backup.open("xb") as target:
        shutil.copyfileobj(source, target)
        target.flush()
        os.fsync(target.fileno())

    return t1_full.run_t1_full(
        data_root=data_root,
        runs_root=RUNS_ROOT,
        ledger_path=LEDGER_PATH,
        run_id=run_id,
        report_schema=SCHEMA,
        eligibility_aware=True,
        provenance_extra={
            "preflight_sha256": preflight["sha256"],
            "input_fingerprint_sha256": preflight["input_fingerprint"]["sha256"],
            "applicability_manifest_sha256": _sha256(APPLICABILITY_PATH),
            "remediation_ledger_sha256": _sha256(REMEDIATION_PATH),
            "applicability_used": True,
            "pass_ceiling": "qualified_pass",
            "v1_report_sha256": preflight["v1_backlink"]["report_sha256"],
            "v1_blocking_sha256": preflight["v1_backlink"]["blocking_sha256"],
        },
        ledger_model_class="t1_full_v2/lgbm_readiness",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight", action="store_true")
    mode.add_argument("--canonical", action="store_true")
    parser.add_argument("--preflight-path", type=Path, default=PREFLIGHT_PATH)
    parser.add_argument("--blocker-path", type=Path, default=BLOCKER_PATH)
    parser.add_argument(
        "--blocker-owned-by-source-closure",
        action="store_true",
        help="Do not duplicate a validated active source-closure NO-GO blocker.",
    )
    parser.add_argument("--run-id")
    parser.add_argument("--data-root", type=Path)
    args = parser.parse_args()
    if args.preflight:
        payload = build_preflight()
        validate_preflight(payload)
        publish_preflight(payload, path=args.preflight_path)
        if args.blocker_owned_by_source_closure:
            if payload["source_closure"]["decision"] != "no_go":
                raise T1V2Error(
                    "source-closure blocker ownership requires an active source NO-GO"
                )
        elif payload["decision"] == "no_go":
            _publish_no_clobber(args.blocker_path, build_blocker(payload))
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2))
        return 2 if payload["decision"] == "no_go" else 0
    if not args.run_id:
        raise T1V2Error("--canonical requires --run-id")
    report, report_path = run_canonical(
        preflight_path=args.preflight_path,
        run_id=args.run_id,
        data_root=args.data_root,
    )
    print(json.dumps({"report_path": str(report_path), "schema": report["schema"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
