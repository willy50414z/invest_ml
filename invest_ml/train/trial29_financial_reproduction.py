"""Authorised exact reproduction of the failed Trial 28 financial screen.

Trial 28 reached the pass-only publication branch but lost its in-memory
metrics and models before a durable bundle was created.  This module spends a
new trial, preserves the frozen candidate, and makes that prior exposure
explicit.  It is an inner screen, not an independent confirmation or verdict.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Mapping

from invest_ml.feature.enrich import financial_level_feature_spec
from invest_ml.train.financial_bundle import (
    build_bundle,
    commit_bundle,
    finalize_bundle,
    replay_bundle,
    sha256_file,
)
from invest_ml.train.financial_events import (
    EVENT_LEDGER,
    EVENT_SCHEMA,
    append_terminal,
    append_trial29_started,
    read_events,
    verify_trial29_predecessor,
)
from invest_ml.train.financial_screen import (
    evaluate_context,
    frozen_identity,
    prepare_context,
)
from invest_ml.train.financial_workflow import (
    REPO_ROOT,
    TRIAL28_HANDOFF,
    FinancialWorkflowError,
    _eligibility_scoped_descriptor,
    _read_audit,
    _read_json_object,
    validate_trial28_handoff_for_start,
)
from invest_ml.train.mvp_run import RECORDS_ROOT, _compact_utc
from invest_ml.train.mvp_step2 import TIERS, build_descriptor
from invest_ml.train.trial28_financial_eligibility import (
    FULL_T1_STATUS,
    TARGET_POPULATION,
)

TRIAL_ID = "financial-levels-trial29-reproduction"
TRIAL_COUNT = "28 -> 29"
ORIGINAL_TRIAL_ID = "financial-levels-trial28"
ORIGINAL_TRIAL_COUNT = "27 -> 28"
PREREGISTRATION = RECORDS_ROOT / "preregistration-trial29-financial-reproduction.md"
MACHINE_CONFIG = RECORDS_ROOT / "preregistration-trial29-financial-reproduction.json"
INCIDENT = RECORDS_ROOT / "20260919Z-trial28-execution-incident.json"
BUNDLE_RELATIVE = Path("notes/mvp-artifacts/financial-levels-trial29-reproduction")
INCIDENT_SHA256 = "e3952e743f005029d20e3c8df8a9925055953107f67dafd46ddec09467f1f8d5"


def _without_trial_metadata(identity: Mapping[str, Any]) -> dict[str, Any]:
    value = dict(identity)
    value.pop("trial_id", None)
    value.pop("reproduction", None)
    value.pop("preregistration_sha256", None)
    return value


def _validate_incident() -> dict[str, Any]:
    incident = _read_json_object(INCIDENT, label="Trial 28 incident")
    if (
        incident.get("incident_sha256") != INCIDENT_SHA256
        or incident.get("trial_id") != ORIGINAL_TRIAL_ID
        or incident.get("trial_count") != ORIGINAL_TRIAL_COUNT
        or incident.get("control_flow_observation", {}).get("value")
        != "pass_only_branch_reached"
        or incident.get("final_state", {}).get("run_status") != "execution_failed"
    ):
        raise FinancialWorkflowError("Trial 28 incident identity changed")
    return incident


def _validate_successor_state() -> None:
    verify_trial29_predecessor(
        RECORDS_ROOT,
        read_events(EVENT_LEDGER),
        trial_id=TRIAL_ID,
        trial_count=TRIAL_COUNT,
    )


def _write_exclusive(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8", newline="") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise FinancialWorkflowError(f"preregistration already exists: {path}") from exc


def preregister(
    audit_path: Path, *, data_root: str | Path | None = None
) -> tuple[Path, Path]:
    """Freeze Trial 29 only when it exactly reproduces the Trial 28 candidate."""
    audit_path = audit_path.resolve()
    audit = _read_audit(audit_path)
    if audit.get("decision") != "go":
        raise FinancialWorkflowError("audit is not GO; reproduction is forbidden")
    handoff = validate_trial28_handoff_for_start(
        TRIAL28_HANDOFF, require_trial28_pristine=False
    )
    _validate_incident()
    _validate_successor_state()

    original_config_path = Path(handoff["locators"]["machine_config"])
    original = _read_json_object(original_config_path, label="Trial 28 machine config")
    descriptor = build_descriptor(TIERS["mid_small"], data_root=data_root)
    identity = frozen_identity(descriptor, trial_id=TRIAL_ID)
    if _without_trial_metadata(identity) != _without_trial_metadata(original["identity"]):
        raise FinancialWorkflowError("Trial 29 candidate differs from frozen Trial 28")
    config = {
        **original,
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
        "identity": identity,
        "reproduction": {
            "of_trial_id": ORIGINAL_TRIAL_ID,
            "of_trial_count": ORIGINAL_TRIAL_COUNT,
            "independent_confirmation": False,
            "prior_result_exposure": "pass_only_branch_reached",
            "incident_sha256": INCIDENT_SHA256,
            "original_machine_config_sha256": sha256_file(original_config_path),
        },
    }
    markdown = f"""# Trial 29：Trial 28 財務候選精確重現

狀態：已授權、已凍結、尚未 fit。試模計數固定為 `{TRIAL_COUNT}`。

本次只重現 Trial 28 的同一個 16-feature、五-seed ensemble 候選；資料範圍、eligibility、模型參數、target、q99、s10、成本與四個成功條件均不得變更。未新增任何資料表、feature 或模型變體。

Trial 28 已在發布 bundle 前因路徑 bug 終止，且控制流已暴露 `pass_only_branch_reached`。因此 Trial 29 明確標記為事故後 reproduction，**不是獨立確認、clean hold-out、正式裁決或 T3-v2 啟動授權**。

原始 Trial 28 machine config SHA-256：`{config['reproduction']['original_machine_config_sha256']}`。
事故證據 SHA-256：`{INCIDENT_SHA256}`。
Outcome-blind audit：`{config['audit_path']}`，SHA-256 `{config['audit_sha256']}`。
"""
    _write_exclusive(PREREGISTRATION, markdown)
    try:
        _write_exclusive(
            MACHINE_CONFIG,
            json.dumps(config, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        )
    except Exception:
        PREREGISTRATION.unlink(missing_ok=True)
        raise
    return PREREGISTRATION, MACHINE_CONFIG


def _validated_config(audit_path: Path, descriptor: Mapping[str, Any]) -> dict[str, Any]:
    config = _read_json_object(MACHINE_CONFIG, label="Trial 29 machine config")
    expected_identity = frozen_identity(descriptor, trial_id=TRIAL_ID)
    reproduction = config.get("reproduction")
    if (
        config.get("trial_id") != TRIAL_ID
        or config.get("trial_count") != TRIAL_COUNT
        or config.get("counts_as_trial") is not False
        or config.get("target_population") != TARGET_POPULATION
        or config.get("full_t1_status") != FULL_T1_STATUS
        or config.get("audit_sha256") != sha256_file(audit_path)
        or config.get("identity") != expected_identity
        or not isinstance(reproduction, Mapping)
        or reproduction.get("of_trial_id") != ORIGINAL_TRIAL_ID
        or reproduction.get("independent_confirmation") is not False
        or reproduction.get("prior_result_exposure") != "pass_only_branch_reached"
        or reproduction.get("incident_sha256") != INCIDENT_SHA256
    ):
        raise FinancialWorkflowError("Trial 29 preregistration identity is invalid")
    return config


def _terminal(
    identity: Mapping[str, Any],
    *,
    status: str,
    payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if status == "execution_failed":
        decision, success = "not_evaluated", None
    else:
        assert payload is not None
        decision = str(payload["decision"]["decision"])
        success = bool(payload["decision"]["basic_strategy_success"])
    event: dict[str, Any] = {
        "schema": EVENT_SCHEMA,
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
        "created_at": _compact_utc(),
        "run_status": status,
        "decision": decision,
        "basic_strategy_success": success,
        "identity": dict(identity),
        "not_a_formal_verdict": True,
        "independent_confirmation": False,
    }
    if payload is not None:
        event["payload"] = dict(payload)
    return event


def execute_once(
    audit_path: Path,
    *,
    data_root: str | Path | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Spend the single authorised Trial 29 and durably publish a pass."""
    audit_path = audit_path.resolve()
    repo_root = repo_root.resolve()
    audit = _read_audit(audit_path)
    if audit.get("decision") != "go":
        raise FinancialWorkflowError("audit is not GO; fitting is forbidden")
    if not PREREGISTRATION.is_file() or not MACHINE_CONFIG.is_file():
        raise FinancialWorkflowError("committed Trial 29 preregistration required")
    dirty = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo_root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if dirty:
        raise FinancialWorkflowError("pre-fit worktree is not clean")

    handoff = validate_trial28_handoff_for_start(
        TRIAL28_HANDOFF, require_trial28_pristine=False
    )
    _validate_incident()
    eligibility = _read_json_object(
        Path(handoff["locators"]["eligibility_artifact"]),
        label="financial eligibility artifact",
    )
    if eligibility.get("set_sha256") != handoff.get("eligibility_set_sha256"):
        raise FinancialWorkflowError("handoff eligibility set SHA mismatch")
    source_descriptor = build_descriptor(TIERS["mid_small"], data_root=data_root)
    _validated_config(audit_path, source_descriptor)
    descriptor = _eligibility_scoped_descriptor(source_descriptor, eligibility)
    identity = frozen_identity(descriptor, trial_id=TRIAL_ID)
    identity = {
        **identity,
        "trial28_financial_handoff_sha256": handoff["handoff_sha256"],
        "eligibility_set_sha256": handoff["eligibility_set_sha256"],
    }

    prior_started = next(
        (
            event
            for event in read_events(EVENT_LEDGER)
            if event.get("trial_id") == ORIGINAL_TRIAL_ID
            and event.get("run_status") == "started"
        ),
        None,
    )
    if prior_started is None or _without_trial_metadata(identity) != _without_trial_metadata(
        prior_started.get("identity", {})
    ):
        raise FinancialWorkflowError("Trial 29 execution identity differs from Trial 28")
    identity = {
        **identity,
        "preregistration_sha256": sha256_file(MACHINE_CONFIG),
        "reproduction": {
            "of_trial_id": ORIGINAL_TRIAL_ID,
            "independent_confirmation": False,
            "prior_result_exposure": "pass_only_branch_reached",
            "incident_sha256": INCIDENT_SHA256,
        },
    }
    started = _terminal(identity, status="execution_failed")
    started.update(
        {
            "created_at": _compact_utc(),
            "run_status": "started",
            "decision": "not_evaluated",
            "basic_strategy_success": None,
        }
    )
    append_trial29_started(started, records_root=RECORDS_ROOT)

    staging: Path | None = None
    try:
        ctx = prepare_context(descriptor, data_root=data_root, trial_id=TRIAL_ID)
        ctx.identity = identity
        payload, _result = evaluate_context(ctx)
        terminal = _terminal(identity, status="completed", payload=payload)
        if not terminal["basic_strategy_success"]:
            append_terminal(terminal)
            return terminal

        spec = financial_level_feature_spec()
        staging, manifest = build_bundle(
            repo_root=repo_root,
            models=ctx.models,
            threshold=float(payload["threshold_value"]),
            feature_spec={"shift": spec.shift, "features": list(ctx.feature_columns)},
            config=identity,
            data_manifest=payload["data"],
            source_manifest={
                "audit_path": str(audit_path.relative_to(repo_root)),
                "audit_sha256": sha256_file(audit_path),
                "source_sha256": audit.get("source_sha256"),
            },
            universe_manifest=descriptor,
            decision_payload=dict(terminal),
            publish=False,
            trial_id=TRIAL_ID,
            bundle_relative=BUNDLE_RELATIVE,
        )
        features = ctx.joined[ctx.feature_columns]
        replay_bundle(
            staging,
            features,
            ctx.ensemble_score.to_numpy(),
            trial_id=TRIAL_ID,
        )
        bundle_path = finalize_bundle(
            staging,
            repo_root=repo_root,
            trial_id=TRIAL_ID,
            bundle_relative=BUNDLE_RELATIVE,
        )
        staging = None
        commit_sha = commit_bundle(repo_root, bundle_path, trial_id=TRIAL_ID)
        terminal["bundle"] = {
            "path": str(bundle_path.relative_to(repo_root)),
            "manifest_sha256": sha256_file(bundle_path / "bundle-manifest.json"),
            "commit_sha": commit_sha,
            "decision_payload_sha256": manifest["decision_payload_sha256"],
        }
        append_terminal(terminal)
        return terminal
    except Exception as exc:
        if staging is not None and staging.name.startswith(f".{TRIAL_ID}-"):
            shutil.rmtree(staging, ignore_errors=True)
        failed = _terminal(identity, status="execution_failed")
        failed["error"] = {"type": type(exc).__name__, "message": str(exc)}
        append_terminal(failed)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("preregister", "execute"))
    parser.add_argument("--audit", required=True)
    parser.add_argument("--data-root", default=None)
    args = parser.parse_args(argv)
    if args.stage == "preregister":
        paths = preregister(Path(args.audit), data_root=args.data_root)
        print(json.dumps({"written": [str(path) for path in paths]}, ensure_ascii=False))
        return 0
    event = execute_once(Path(args.audit), data_root=args.data_root)
    print(json.dumps(event, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
