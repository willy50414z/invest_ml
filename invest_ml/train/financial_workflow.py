"""Operational workflow for the one authorised PIT-financial MVP trial."""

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
    FinancialEventError,
    TRIAL_COUNT,
    _locked,
    append_started,
    append_terminal,
    read_events,
    verify_predecessor,
)
from invest_ml.train.financial_screen import (
    TRIAL_ID,
    evaluate_context,
    frozen_identity,
    prepare_context,
)
from invest_ml.train.mvp_run import RECORDS_ROOT, _compact_utc
from invest_ml.train.mvp_step2 import TIERS, build_descriptor
from invest_ml.train.trial28_financial_eligibility import (
    FULL_T1_STATUS,
    READINESS_SCHEMA,
    TARGET_POPULATION,
    Trial28FinancialEligibilityError,
    canonical_json_bytes,
    canonical_sha256,
    validate_eligibility_artifact,
    validate_readiness_audit,
    validate_readiness_replay,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PREREGISTRATION = RECORDS_ROOT / "preregistration-trial28-financial-levels.md"
MACHINE_CONFIG = RECORDS_ROOT / "preregistration-trial28-financial-levels.json"
PREREGISTRATION_AMENDMENT = (
    RECORDS_ROOT / "preregistration-trial28-financial-levels-amendment.json"
)
TRIAL28_HANDOFF = RECORDS_ROOT / "trial28-financial-eligibility-handoff.json"
AMENDMENT_SCHEMA = "invest_ml.trial28_financial_preregistration_amendment/v1"
HANDOFF_SCHEMA = "invest_ml.trial28_financial_handoff/v1"


class FinancialWorkflowError(RuntimeError):
    """The sequence cannot preserve the frozen experiment contract."""


def _read_audit(path: Path) -> dict[str, Any]:
    record = json.loads(path.read_text(encoding="utf-8"))
    if record.get("schema") == READINESS_SCHEMA:
        try:
            validate_readiness_audit(record)
        except Trial28FinancialEligibilityError as exc:
            raise FinancialWorkflowError(str(exc)) from exc
    elif record.get("schema") != "invest_ml.financial_feasibility/v1":
        raise FinancialWorkflowError("unexpected audit schema")
    return record


def _read_json_object(path: Path, *, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FinancialWorkflowError(f"cannot read {label}: {path}") from exc
    if not isinstance(value, dict):
        raise FinancialWorkflowError(f"{label} is not a JSON object")
    return value


def _artifact_digest(value: Mapping[str, Any], field: str) -> str:
    return canonical_sha256({key: item for key, item in value.items() if key != field})


def _write_canonical_exclusive(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as handle:
            handle.write(canonical_json_bytes(value) + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise FinancialWorkflowError(f"artifact already exists: {path}") from exc


def _validate_machine_config(
    config: Mapping[str, Any], *, eligibility_set_sha256: str
) -> None:
    if config.get("trial_id") != TRIAL_ID or config.get("trial_count") != TRIAL_COUNT:
        raise FinancialWorkflowError("machine config does not identify trial 27 -> 28")
    if config.get("target_population") != TARGET_POPULATION:
        raise FinancialWorkflowError("machine config estimand mismatch")
    if config.get("full_t1_status") != FULL_T1_STATUS:
        raise FinancialWorkflowError("machine config changed full T1 status")
    if config.get("eligibility_set_sha256") != eligibility_set_sha256:
        raise FinancialWorkflowError("machine config eligibility set SHA mismatch")


def _eligibility_scoped_descriptor(
    descriptor: Mapping[str, Any], eligibility: Mapping[str, Any]
) -> dict[str, Any]:
    """Apply the one frozen annual set to every model/screen consumer."""
    try:
        validate_eligibility_artifact(eligibility)
    except Trial28FinancialEligibilityError as exc:
        raise FinancialWorkflowError(str(exc)) from exc
    membership = descriptor.get("membership")
    candidates = eligibility.get("annual_candidates")
    if not isinstance(membership, Mapping) or not isinstance(candidates, Mapping):
        raise FinancialWorkflowError("descriptor/eligibility membership is missing")
    if set(map(str, membership)) != set(candidates):
        raise FinancialWorkflowError("eligibility years differ from descriptor")
    for year, names in candidates.items():
        source_names = membership.get(year, membership.get(int(year)))
        if not isinstance(source_names, list) or not set(names) <= set(source_names):
            raise FinancialWorkflowError(
                f"eligibility set escaped frozen descriptor membership: {year}"
            )
    scoped = dict(descriptor)
    scoped["membership"] = {
        str(year): list(candidates[str(year)])
        for year in sorted(map(int, candidates))
    }
    scoped["source_members_sha256"] = descriptor.get("members_sha256")
    scoped["financial_eligibility_set_sha256"] = eligibility["set_sha256"]
    scoped["members_sha256"] = canonical_sha256(
        {key: value for key, value in scoped.items() if key != "members_sha256"}
    )
    return scoped


def _validate_pre_start_state(
    *,
    records_root: Path,
    event_ledger: Path,
    fit_marker_paths: tuple[Path, ...],
) -> None:
    events = read_events(event_ledger)
    try:
        verify_predecessor(records_root, events)
    except FinancialEventError as exc:
        raise FinancialWorkflowError(str(exc)) from exc
    if any(event.get("trial_id") == TRIAL_ID for event in events):
        raise FinancialWorkflowError("Trial 28 already has a started event")
    existing_markers = [str(path) for path in fit_marker_paths if path.exists()]
    if existing_markers:
        raise FinancialWorkflowError(
            f"financial screen fit marker already exists: {existing_markers}"
        )


def _validate_handoff_inputs(
    *,
    readiness_audit_path: Path,
    dependency_report_path: Path,
    eligibility_artifact_path: Path,
    financial_reconciliation_path: Path,
    dividend_source_report_path: Path,
    machine_config_path: Path,
    full_t1_evidence_path: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    audit = _read_json_object(readiness_audit_path, label="readiness audit")
    dependency = _read_json_object(dependency_report_path, label="dependency report")
    eligibility = _read_json_object(
        eligibility_artifact_path, label="eligibility artifact"
    )
    reconciliation = _read_json_object(
        financial_reconciliation_path, label="financial reconciliation"
    )
    dividends = _read_json_object(
        dividend_source_report_path, label="dividend source report"
    )
    config = _read_json_object(machine_config_path, label="machine config")
    try:
        validate_readiness_replay(
            audit,
            dependency,
            eligibility,
            reconciliation,
            dividends,
            require_go=True,
        )
    except Trial28FinancialEligibilityError as exc:
        raise FinancialWorkflowError(str(exc)) from exc
    _validate_machine_config(
        config, eligibility_set_sha256=str(audit["eligibility_set_sha256"])
    )
    if config.get("audit_sha256") != sha256_file(readiness_audit_path):
        raise FinancialWorkflowError("machine config readiness audit SHA mismatch")
    expected_full_t1 = dependency.get("full_t1_evidence", {}).get("sha256")
    if sha256_file(full_t1_evidence_path) != expected_full_t1:
        raise FinancialWorkflowError("full T1 evidence bytes changed")
    return audit, config


def write_trial28_amendment_handoff(
    readiness_audit_path: Path,
    dependency_report_path: Path,
    eligibility_artifact_path: Path,
    financial_reconciliation_path: Path,
    dividend_source_report_path: Path,
    full_t1_evidence_path: Path,
    *,
    machine_config_path: Path = MACHINE_CONFIG,
    amendment_path: Path = PREREGISTRATION_AMENDMENT,
    handoff_path: Path = TRIAL28_HANDOFF,
    records_root: Path = RECORDS_ROOT,
    event_ledger: Path = EVENT_LEDGER,
    fit_marker_paths: tuple[Path, ...] = (),
) -> tuple[Path, Path]:
    """Publish the amendment and handoff only while Trial 28 is still pristine."""
    audit = _read_json_object(readiness_audit_path, label="readiness audit")
    try:
        validate_readiness_audit(audit, require_go=True)
    except Trial28FinancialEligibilityError as exc:
        raise FinancialWorkflowError(
            "readiness is NO-GO; amendment/handoff is forbidden"
        ) from exc

    with _locked(event_ledger):
        _validate_pre_start_state(
            records_root=records_root,
            event_ledger=event_ledger,
            fit_marker_paths=fit_marker_paths,
        )
        audit, _config = _validate_handoff_inputs(
            readiness_audit_path=readiness_audit_path,
            dependency_report_path=dependency_report_path,
            eligibility_artifact_path=eligibility_artifact_path,
            financial_reconciliation_path=financial_reconciliation_path,
            dividend_source_report_path=dividend_source_report_path,
            machine_config_path=machine_config_path,
            full_t1_evidence_path=full_t1_evidence_path,
        )
        if amendment_path.exists() or handoff_path.exists():
            raise FinancialWorkflowError("amendment/handoff already exists")
        locators = {
            "preregistration_amendment": str(amendment_path),
            "readiness_audit": str(readiness_audit_path),
            "dependency_report": str(dependency_report_path),
            "eligibility_artifact": str(eligibility_artifact_path),
            "financial_reconciliation": str(financial_reconciliation_path),
            "dividend_source_report": str(dividend_source_report_path),
            "machine_config": str(machine_config_path),
            "full_t1_evidence": str(full_t1_evidence_path),
        }
        amendment: dict[str, Any] = {
            "schema": AMENDMENT_SCHEMA,
            "trial_id": TRIAL_ID,
            "trial_count": TRIAL_COUNT,
            "counts_as_trial": False,
            "holdout_look": False,
            "result_exposure": "none",
            "target_population": TARGET_POPULATION,
            "full_t1_status": FULL_T1_STATUS,
            "readiness_audit_sha256": audit["audit_sha256"],
            "eligibility_set_sha256": audit["eligibility_set_sha256"],
            "machine_config_sha256": sha256_file(machine_config_path),
            "full_t1_evidence_sha256": sha256_file(full_t1_evidence_path),
        }
        amendment["amendment_sha256"] = _artifact_digest(
            amendment, "amendment_sha256"
        )
        handoff: dict[str, Any] = {
            "schema": HANDOFF_SCHEMA,
            "trial_id": TRIAL_ID,
            "trial_count": TRIAL_COUNT,
            "counts_as_trial": False,
            "decision": "go",
            "holdout_look": False,
            "target_population": TARGET_POPULATION,
            "full_t1_status": FULL_T1_STATUS,
            "readiness_audit_sha256": audit["audit_sha256"],
            "eligibility_set_sha256": audit["eligibility_set_sha256"],
            "machine_config_sha256": amendment["machine_config_sha256"],
            "full_t1_evidence_sha256": amendment["full_t1_evidence_sha256"],
            "amendment_sha256": amendment["amendment_sha256"],
            "locators": locators,
        }
        handoff["handoff_sha256"] = _artifact_digest(handoff, "handoff_sha256")
        wrote_amendment = False
        try:
            _write_canonical_exclusive(amendment_path, amendment)
            wrote_amendment = True
            _write_canonical_exclusive(handoff_path, handoff)
        except Exception:
            if wrote_amendment and amendment_path.exists():
                amendment_path.unlink()
            raise
    return amendment_path, handoff_path


prepare_trial28_handoff = write_trial28_amendment_handoff


def validate_trial28_handoff_for_start(
    handoff_path: Path = TRIAL28_HANDOFF,
    *,
    records_root: Path = RECORDS_ROOT,
    event_ledger: Path = EVENT_LEDGER,
    fit_marker_paths: tuple[Path, ...] = (),
    require_trial28_pristine: bool = True,
) -> dict[str, Any]:
    """Recheck the immutable handoff under the ledger lock before started/fit."""
    handoff = _read_json_object(handoff_path, label="Trial 28 handoff")
    if (
        handoff.get("schema") != HANDOFF_SCHEMA
        or handoff.get("trial_id") != TRIAL_ID
        or handoff.get("trial_count") != TRIAL_COUNT
        or handoff.get("counts_as_trial") is not False
        or handoff.get("decision") != "go"
        or handoff.get("holdout_look") is not False
        or handoff.get("target_population") != TARGET_POPULATION
        or handoff.get("full_t1_status") != FULL_T1_STATUS
        or handoff.get("handoff_sha256")
        != _artifact_digest(handoff, "handoff_sha256")
    ):
        raise FinancialWorkflowError("Trial 28 handoff identity is invalid")
    locators = handoff.get("locators")
    if not isinstance(locators, Mapping):
        raise FinancialWorkflowError("Trial 28 handoff locators are missing")
    required = {
        "readiness_audit",
        "dependency_report",
        "eligibility_artifact",
        "financial_reconciliation",
        "dividend_source_report",
        "machine_config",
        "full_t1_evidence",
        "preregistration_amendment",
    }
    if set(locators) != required or any(
        not isinstance(locators[name], str) or not locators[name]
        for name in required
    ):
        raise FinancialWorkflowError("Trial 28 handoff locator set is invalid")
    with _locked(event_ledger):
        if require_trial28_pristine:
            _validate_pre_start_state(
                records_root=records_root,
                event_ledger=event_ledger,
                fit_marker_paths=fit_marker_paths,
            )
        audit, _config = _validate_handoff_inputs(
            readiness_audit_path=Path(locators["readiness_audit"]),
            dependency_report_path=Path(locators["dependency_report"]),
            eligibility_artifact_path=Path(locators["eligibility_artifact"]),
            financial_reconciliation_path=Path(locators["financial_reconciliation"]),
            dividend_source_report_path=Path(locators["dividend_source_report"]),
            machine_config_path=Path(locators["machine_config"]),
            full_t1_evidence_path=Path(locators["full_t1_evidence"]),
        )
        amendment = _read_json_object(
            Path(locators["preregistration_amendment"]),
            label="preregistration amendment",
        )
        if (
            amendment.get("schema") != AMENDMENT_SCHEMA
            or amendment.get("trial_id") != TRIAL_ID
            or amendment.get("trial_count") != TRIAL_COUNT
            or amendment.get("counts_as_trial") is not False
            or amendment.get("target_population") != TARGET_POPULATION
            or amendment.get("full_t1_status") != FULL_T1_STATUS
            or amendment.get("amendment_sha256")
            != _artifact_digest(amendment, "amendment_sha256")
            or amendment.get("amendment_sha256") != handoff.get("amendment_sha256")
        ):
            raise FinancialWorkflowError("preregistration amendment identity changed")
        if handoff.get("readiness_audit_sha256") != audit.get("audit_sha256"):
            raise FinancialWorkflowError("readiness audit identity changed")
        for field in (
            "readiness_audit_sha256",
            "eligibility_set_sha256",
            "machine_config_sha256",
            "full_t1_evidence_sha256",
        ):
            if amendment.get(field) != handoff.get(field):
                raise FinancialWorkflowError(
                    f"amendment/handoff identity differs: {field}"
                )
        if handoff.get("machine_config_sha256") != sha256_file(
            Path(locators["machine_config"])
        ):
            raise FinancialWorkflowError("machine config bytes changed")
        if handoff.get("full_t1_evidence_sha256") != sha256_file(
            Path(locators["full_t1_evidence"])
        ):
            raise FinancialWorkflowError("full T1 evidence bytes changed")
    return handoff


def preregister(
    audit_path: Path, *, data_root: str | Path | None = None
) -> tuple[Path, Path]:
    """Create candidate files only after a replayable target-tier GO."""
    audit_path = audit_path.resolve()
    audit = _read_audit(audit_path)
    if audit.get("decision") != "go":
        raise FinancialWorkflowError("audit is not GO; preregistration is forbidden")
    descriptor = build_descriptor(TIERS["mid_small"], data_root=data_root)
    identity = frozen_identity(descriptor)
    config = {
        "schema": "invest_ml.financial_preregistration/v1",
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
        "counts_as_trial": False,
        "audit_path": str(audit_path.relative_to(REPO_ROOT)),
        "audit_sha256": sha256_file(audit_path),
        "identity": identity,
        "success_gates": {
            "win_rate": "> 0.40",
            "expectancy": "> 0",
            "net_total_return": "> 0.20",
            "max_drawdown_magnitude": "< 0.30",
        },
        "burned_screen_window": True,
        "not_a_formal_verdict": True,
        "target_population": TARGET_POPULATION,
        "full_t1_status": FULL_T1_STATUS,
        "eligibility_set_sha256": audit.get("eligibility_set_sha256"),
        "readiness_artifacts": audit.get("artifacts"),
    }
    markdown = f"""# Trial 28：PIT 財務水準單一候選預註冊

狀態：已凍結、尚未 fit。試模計數固定為 `{TRIAL_COUNT}`。

本候選只在已燒過的 2022-02-01 至 2023-12-31 進行內圈篩選；無論結果如何，均不是正式裁決、clean hold-out 或 T3-v2 啟動授權。

目標母體固定為 `{TARGET_POPULATION}`；full T1 狀態固定為 `{FULL_T1_STATUS}`，不得把本支線 GO 解讀成 full T1 已通過。

唯一 identity 由同路徑 machine config 完整保存：`mid_small` long、11 個價格特徵加五個 PIT 財務水準、五個 seed 的機率算術平均、select q99、10 slots、來回成本 0.5%。財務缺值維持 native NaN，不補值、不刪列、不建立替代變體。

成功必須由同一條 portfolio equity curve 同時嚴格通過：勝率大於 40%、每筆淨報酬期望值大於 0、整段淨報酬率大於 20%、最大回撤幅度小於 30%。CAGR、1% stress、交易數、fill ratio、年度切片與 rank 統計只作診斷。

Outcome-blind audit：`{config['audit_path']}`，sha256 `{config['audit_sha256']}`。
"""
    PREREGISTRATION.parent.mkdir(parents=True, exist_ok=True)
    items = (
        (PREREGISTRATION, markdown),
        (MACHINE_CONFIG, json.dumps(config, ensure_ascii=False, indent=2, sort_keys=True) + "\n"),
    )
    for path, payload in items:
        try:
            with path.open("x", encoding="utf-8", newline="") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
        except FileExistsError as exc:
            raise FinancialWorkflowError(f"preregistration already exists: {path}") from exc
    return PREREGISTRATION, MACHINE_CONFIG


def preflight(*, data_root: str | Path | None = None) -> dict[str, Any]:
    """Outcome-free dry-run of descriptor identity and predecessor state."""
    descriptor = build_descriptor(TIERS["mid_small"], data_root=data_root)
    identity = frozen_identity(descriptor)
    events = read_events(EVENT_LEDGER)
    verify_predecessor(RECORDS_ROOT, events)
    return {"ok": True, "trial_id": TRIAL_ID, "identity": identity}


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
        block = payload["decision"]
        decision = str(block["decision"])
        success = bool(block["basic_strategy_success"])
    event = {
        "schema": EVENT_SCHEMA,
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
        "created_at": _compact_utc(),
        "run_status": status,
        "decision": decision,
        "basic_strategy_success": success,
        "identity": dict(identity),
        "not_a_formal_verdict": True,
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
    """Spend trial 28 once; pass completion follows bundle commit."""
    audit_path = audit_path.resolve()
    repo_root = repo_root.resolve()
    audit = _read_audit(audit_path)
    if audit.get("decision") != "go":
        raise FinancialWorkflowError("audit is not GO; fitting is forbidden")
    if not PREREGISTRATION.is_file() or not MACHINE_CONFIG.is_file():
        raise FinancialWorkflowError("committed preregistration/config required before fit")
    dirty = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo_root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if dirty:
        raise FinancialWorkflowError("pre-fit worktree is not clean")

    handoff = validate_trial28_handoff_for_start()
    eligibility_path = Path(handoff["locators"]["eligibility_artifact"])
    eligibility = _read_json_object(
        eligibility_path, label="financial eligibility artifact"
    )
    if eligibility.get("set_sha256") != handoff.get("eligibility_set_sha256"):
        raise FinancialWorkflowError("handoff eligibility set SHA mismatch")
    descriptor = _eligibility_scoped_descriptor(
        build_descriptor(TIERS["mid_small"], data_root=data_root), eligibility
    )
    identity = frozen_identity(descriptor)
    identity = {
        **identity,
        "trial28_financial_handoff_sha256": handoff["handoff_sha256"],
        "eligibility_set_sha256": handoff["eligibility_set_sha256"],
    }
    started = {
        "schema": EVENT_SCHEMA,
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
        "created_at": _compact_utc(),
        "run_status": "started",
        "decision": "not_evaluated",
        "basic_strategy_success": None,
        "identity": identity,
        "not_a_formal_verdict": True,
    }
    append_started(started, records_root=RECORDS_ROOT)
    staging: Path | None = None
    try:
        ctx = prepare_context(descriptor, data_root=data_root)
        payload, _result = evaluate_context(ctx)
        terminal = _terminal(identity, status="completed", payload=payload)
        if not terminal["basic_strategy_success"]:
            append_terminal(terminal)
            return terminal

        feature_spec = financial_level_feature_spec()
        feature_manifest = {
            "shift": feature_spec.shift,
            "features": list(ctx.feature_columns),
        }
        decision_payload = dict(terminal)
        staging, manifest = build_bundle(
            repo_root=repo_root,
            models=ctx.models,
            threshold=float(payload["threshold_value"]),
            feature_spec=feature_manifest,
            config=identity,
            data_manifest=payload["data"],
            source_manifest={
                "audit_path": str(audit_path.relative_to(repo_root)),
                "audit_sha256": sha256_file(audit_path),
                "source_sha256": audit.get("source_sha256"),
            },
            universe_manifest=descriptor,
            decision_payload=decision_payload,
            publish=False,
        )
        x = ctx.joined[ctx.feature_columns]
        replay_bundle(staging, x, ctx.ensemble_score.to_numpy())
        bundle_path = finalize_bundle(staging, repo_root=repo_root)
        staging = None
        commit_sha = commit_bundle(repo_root, bundle_path)
        terminal["bundle"] = {
            "path": str(bundle_path.relative_to(repo_root)),
            "manifest_sha256": sha256_file(bundle_path / "bundle-manifest.json"),
            "commit_sha": commit_sha,
            "decision_payload_sha256": manifest["decision_payload_sha256"],
        }
        append_terminal(terminal)
        return terminal
    except Exception as exc:
        if staging is not None and staging.name.startswith(".financial-levels-trial28-"):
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
