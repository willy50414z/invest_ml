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
    TRIAL_COUNT,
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

REPO_ROOT = Path(__file__).resolve().parents[2]
PREREGISTRATION = RECORDS_ROOT / "preregistration-trial28-financial-levels.md"
MACHINE_CONFIG = RECORDS_ROOT / "preregistration-trial28-financial-levels.json"


class FinancialWorkflowError(RuntimeError):
    """The sequence cannot preserve the frozen experiment contract."""


def _read_audit(path: Path) -> dict[str, Any]:
    record = json.loads(path.read_text(encoding="utf-8"))
    if record.get("schema") != "invest_ml.financial_feasibility/v1":
        raise FinancialWorkflowError("unexpected audit schema")
    return record


def preregister(
    audit_path: Path, *, data_root: str | Path | None = None
) -> tuple[Path, Path]:
    """Create candidate files only after a replayable target-tier GO."""
    audit = _read_audit(audit_path)
    if audit.get("decision") != "go":
        raise FinancialWorkflowError("audit is not GO; preregistration is forbidden")
    descriptor = build_descriptor(TIERS["mid_small"], data_root=data_root)
    identity = frozen_identity(descriptor)
    config = {
        "schema": "invest_ml.financial_preregistration/v1",
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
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
    }
    markdown = f"""# Trial 28：PIT 財務水準單一候選預註冊

狀態：已凍結、尚未 fit。試模計數固定為 `{TRIAL_COUNT}`。

本候選只在已燒過的 2022-02-01 至 2023-12-31 進行內圈篩選；無論結果如何，均不是正式裁決、clean hold-out 或 T3-v2 啟動授權。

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

    descriptor = build_descriptor(TIERS["mid_small"], data_root=data_root)
    identity = frozen_identity(descriptor)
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
