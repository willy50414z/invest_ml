"""Closed, one-shot Trial 31 financial-dynamics diagnostic screen."""

from __future__ import annotations

import argparse
import ast
from contextlib import AbstractContextManager
from dataclasses import asdict
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from invest_ml.feature.build import build_features, default_feature_spec
from invest_ml.feature.trial31_financial import (
    enrich_financial_dynamics_panel,
    financial_dynamics_feature_spec,
)
from invest_ml.feature.labels import make_labels
from invest_ml.feature.panel import build_panel
from invest_ml.feature.pit_universe import union_members
from invest_ml.train.financial_audit import ENRICH_WINDOW
from invest_ml.train.financial_screen import (
    FEE,
    LABEL,
    MODEL_PARAMS,
    SCREEN,
    SEEDS,
    SELECT,
    SLOTS,
    STRESS_FEE,
    TARGET,
    THRESHOLD_Q,
    TRAIN,
    FinancialContext,
    default_feature_names,
    evaluate_context,
)
from invest_ml.train.financial_workflow import (
    _eligibility_scoped_descriptor,
)
from invest_ml.train.ledger import feature_spec_id
from invest_ml.train.mvp_run import (
    EXECUTION_ENTRY_DELAY,
    EXECUTION_POLICY,
    SPLIT_POLICY,
    _fit_predict,
    _frame_digest,
    descriptor_identity,
    resolution_dates,
    segment_mask,
)
from invest_ml.train.mvp_step2 import TIERS, build_descriptor
from invest_ml.train.trial28_financial_eligibility import (
    validate_eligibility_artifact,
)
from invest_ml.train.trial31_financial_audit import (
    DEFAULT_AUDIT_RELATIVE,
    ELIGIBILITY_RELATIVE,
    canonical_bytes,
    canonical_sha256,
    sha256_file,
    validate_audit,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
TRIAL_ID = "financial-dynamics-trial31"
TRIAL_COUNT = "30 -> 31"
SCHEMA = "invest_ml.financial_dynamics_screen/v1"
PREREGISTRATION_SCHEMA = "invest_ml.trial31_preregistration/v1"
PREFLIGHT_SCHEMA = "invest_ml.trial31_preflight/v1"
LEDGER_SCHEMA = "invest_ml.trial31_event/v1"
PACKAGE_SCHEMA = "invest_ml.trial31_result_package/v1"
RESULT_SCHEMA = "invest_ml.trial31_result/v1"
MISSING_POLICY = "price_complete_financial_native_nan_nonfinite_to_nan/v1"
PREREGISTRATION_RELATIVE = Path(
    "notes/mvp-runs/preregistration-trial31-financial-dynamics.json"
)
PREREGISTRATION_MARKDOWN_RELATIVE = Path(
    "notes/mvp-runs/preregistration-trial31-financial-dynamics.md"
)
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runs/trial31-financial-dynamics"
TRACKED_EVIDENCE_RELATIVE = Path("evidence/trial31-financial-dynamics/execution")
PROSPECTIVE_RELATIVE = Path("evidence/t3-v2-prospective")
ELIGIBILITY_SET_SHA256 = (
    "21fb0429b48325d112ad3a06c71739265a981202a41c5a6ce880043b5928cf6a"
)
TRIAL29_RESULT_RELATIVE = Path(
    "notes/mvp-runs/20260919Z-trial29-financial-reproduction-results.md"
)
DYNAMICS_FEATURES = (
    "fund_roa",
    "fund_gross_margin",
    "fund_operating_margin",
    "fund_op_income_growth",
    "fund_net_income_growth",
    "fund_cash_flow_ratio",
    "fund_debt_ratio",
    "fund_interest_coverage",
    "fund_roe_qoq_delta",
    "fund_gross_margin_qoq_delta",
    "fund_operating_margin_qoq_delta",
    "fund_debt_ratio_qoq_delta",
)
EXPECTED_FEATURES = tuple(feature.name for feature in financial_dynamics_feature_spec().features)
MODEL_FILES = tuple(f"model-seed{seed}.txt" for seed in SEEDS)
PACKAGE_MEMBERS = frozenset(
    {
        "preregistration.json",
        "source-audit.json",
        "identity.json",
        "feature-spec.json",
        "data-manifest.json",
        "universe-manifest.json",
        "threshold.json",
        "trade-ledger.csv",
        "daily-equity.csv",
        "raw-metrics.json",
        "gate-evaluation.json",
        "diagnostics.json",
        "trial29-comparison.json",
        "t3-v2-before.json",
        "t3-v2-after.json",
        "result.json",
        "manifest.json",
        *MODEL_FILES,
    }
)
TERMINAL_STATES = frozenset(
    {"completed_pass", "completed_fail", "execution_failed"}
)
LEGAL_TRANSITIONS = {
    None: "preregistered",
    "preregistered": "outcome_access_started",
    "outcome_access_started": TERMINAL_STATES,
}
FORBIDDEN_RUNTIME_MODULE_PREFIXES = (
    "invest_ml.train.t3_v2_execution",
    "invest_ml.train.t3_v2_execution_runtime",
    "invest_ml.train.t3_v2_infrastructure",
)
FORBIDDEN_CALL_NAMES = frozenset(
    {
        "adjudicate_external_portfolio",
        "adjudicate_external_portfolio_v2",
        "book_external_portfolio",
        "reserve_external_portfolio_family",
        "execute_formal_once",
    }
)
FORBIDDEN_TRIAL30_WINDOW_LITERALS = frozenset(
    {"2024-" + "04-01", "2026-" + "07-27"}
)


class Trial31Error(RuntimeError):
    """The frozen Trial 31 contract cannot be executed safely."""


def _payload_sha(value: Mapping[str, Any], *, key: str = "sha256") -> str:
    unsigned = dict(value)
    unsigned.pop(key, None)
    return canonical_sha256(unsigned)


def _read_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise Trial31Error(f"required regular JSON file missing: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise Trial31Error(f"cannot read JSON object: {path}") from exc
    if not isinstance(value, dict):
        raise Trial31Error(f"JSON root is not an object: {path}")
    return value


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _git(repo_root: Path, *args: str) -> str:
    completed = subprocess.run(
        ("git", *args), cwd=repo_root, capture_output=True, text=True, check=False
    )
    if completed.returncode:
        raise Trial31Error(completed.stderr.strip() or f"git {' '.join(args)} failed")
    return completed.stdout.strip()


def _require_clean_committed(repo_root: Path) -> str:
    if _git(repo_root, "status", "--porcelain", "--untracked-files=all"):
        raise Trial31Error("formal preflight requires a clean worktree")
    required = (
        PREREGISTRATION_RELATIVE,
        PREREGISTRATION_MARKDOWN_RELATIVE,
        DEFAULT_AUDIT_RELATIVE,
        Path("invest_ml/train/trial31_financial_audit.py"),
        Path("invest_ml/train/trial31_financial_dynamics.py"),
        Path("invest_ml/feature/trial31_financial.py"),
    )
    for relative in required:
        _git(repo_root, "cat-file", "-e", f"HEAD:{relative.as_posix()}")
    return _git(repo_root, "rev-parse", "HEAD")


def verify_runtime_isolation(source_path: Path | None = None) -> dict[str, Any]:
    """Reject prospective mutation/booking APIs and Trial 30 window reuse."""
    path = source_path or Path(__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = (
                [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else [alias.name for alias in node.names]
            )
            violations.extend(
                f"forbidden import {name}"
                for name in names
                if name.startswith(FORBIDDEN_RUNTIME_MODULE_PREFIXES)
            )
        elif isinstance(node, ast.Call):
            func = node.func
            name = (
                func.id
                if isinstance(func, ast.Name)
                else func.attr if isinstance(func, ast.Attribute) else ""
            )
            if name in FORBIDDEN_CALL_NAMES:
                violations.append(f"forbidden call {name}")
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value in FORBIDDEN_TRIAL30_WINDOW_LITERALS
        ):
            violations.append(f"forbidden Trial 30 window literal {node.value}")
    if violations:
        raise Trial31Error("; ".join(sorted(set(violations))))
    return {
        "source": path.name,
        "sha256": sha256_file(path),
        "prospective_or_booking_calls": 0,
        "trial30_window_literals": 0,
    }


def _assert_runtime_isolation() -> None:
    import sys

    loaded = sorted(
        name
        for name in sys.modules
        if name.startswith(FORBIDDEN_RUNTIME_MODULE_PREFIXES)
    )
    if loaded:
        raise Trial31Error(f"prospective mutation runtime loaded: {loaded}")


def expected_preregistration(
    *, audit_sha256: str, trial29_result_sha256: str
) -> dict[str, Any]:
    return {
        "schema": PREREGISTRATION_SCHEMA,
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
        "evaluation_kind": "burned_diagnostic_screen",
        "segments": {
            "train": TRAIN.as_dict(),
            "select": SELECT.as_dict(),
            "screen": SCREEN.as_dict(),
            "enrich_window": list(ENRICH_WINDOW),
        },
        "features": {
            "order": list(EXPECTED_FEATURES),
            "count": 28,
            "shift": 1,
            "new_dynamics": list(DYNAMICS_FEATURES),
            "missing_policy": MISSING_POLICY,
            "financial_pit_rule": "announce_date_lte_decision_time_then_shift_1",
            "feature_spec_id": feature_spec_id(financial_dynamics_feature_spec()),
        },
        "model": {
            "kind": "lightgbm.LGBMClassifier",
            "params": dict(MODEL_PARAMS),
            "seeds": list(SEEDS),
            "ensemble": "arithmetic_mean_probability",
            "target": TARGET,
            "threshold": {"source": "select_only", "quantile": THRESHOLD_Q},
            "parameter_search_permitted": False,
        },
        "universe": {
            "tier": "mid_small",
            "rank_lo": 151,
            "rank_hi": 450,
            "ranking_rule": "mean daily price.value over calendar year (year - 1)",
            "eligibility_set_sha256": ELIGIBILITY_SET_SHA256,
            "backfill_or_replacement_permitted": False,
        },
        "portfolio": {
            "direction": "long",
            "entry_policy": EXECUTION_POLICY,
            "entry_delay": EXECUTION_ENTRY_DELAY,
            "split_policy": SPLIT_POLICY,
            "horizon_sessions": LABEL["horizon"],
            "take_profit": LABEL["tp"],
            "stop_loss": LABEL["sl"],
            "slots": SLOTS,
            "round_trip_fee": FEE,
            "stress_round_trip_fee": STRESS_FEE,
        },
        "gates": {
            "only_four_basic_gates": True,
            "win_rate": {"operator": ">", "value": 0.40},
            "expectancy": {"operator": ">", "value": 0.0},
            "net_total_return": {"operator": ">", "value": 0.20},
            "max_drawdown_magnitude": {"operator": "<", "value": 0.30},
        },
        "evidence": {
            "audit_path": DEFAULT_AUDIT_RELATIVE.as_posix(),
            "audit_sha256": audit_sha256,
            "trial29_result_path": TRIAL29_RESULT_RELATIVE.as_posix(),
            "trial29_result_sha256": trial29_result_sha256,
            "independent_confirmation": False,
            "not_a_formal_verdict": True,
            "promotion_eligible": False,
            "prospective_t3_v2_mutation_permitted": False,
        },
        "execution": {
            "formal_run_limit": 1,
            "retry_after_outcome_access_permitted": False,
            "clean_committed_worktree_required": True,
            "package_exact_set": sorted(PACKAGE_MEMBERS),
        },
    }


def freeze_preregistration(
    audit_path: Path,
    *,
    repo_root: Path = REPO_ROOT,
) -> tuple[Path, Path]:
    audit_path = audit_path.resolve()
    audit = validate_audit(audit_path)
    if audit.get("decision") != "go":
        raise Trial31Error("Trial 31 audit is not GO")
    trial29 = repo_root / TRIAL29_RESULT_RELATIVE
    if not trial29.is_file():
        raise Trial31Error("frozen Trial 29 result is missing")
    expected = expected_preregistration(
        audit_sha256=sha256_file(audit_path),
        trial29_result_sha256=sha256_file(trial29),
    )
    value = dict(expected)
    value["self_sha256"] = canonical_sha256(expected)
    json_path = repo_root / PREREGISTRATION_RELATIVE
    md_path = repo_root / PREREGISTRATION_MARKDOWN_RELATIVE
    json_bytes = canonical_bytes(value)
    markdown = f"""# Trial 31 財務動態模型預註冊

狀態：已凍結、尚未開始 outcome access。試模計數固定為 `{TRIAL_COUNT}`。

本 trial 只有一個 28 欄、五 seed LightGBM ensemble；12 個新增財務動態欄、日期、模型參數、q99、10 slots、成本與四個成功條件均不得在執行後更改。

2021 select 與 2022–2023 screen 已被既有研究觀察，因此本結果永久是 diagnostic，`independent_confirmation=false`、`not_a_formal_verdict=true`，不得替換 prospective T3-v2 serial 1。

Outcome-blind audit SHA-256：`{sha256_file(audit_path)}`。
Trial 29 frozen result SHA-256：`{sha256_file(trial29)}`。
Machine preregistration SHA-256：`{value['self_sha256']}`。
"""
    for path, data in ((json_path, json_bytes), (md_path, markdown.encode("utf-8"))):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.read_bytes() != data:
                raise Trial31Error(f"existing preregistration differs: {path}")
        else:
            path.write_bytes(data)
    return json_path, md_path


def validate_preregistration(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    value = _read_json(repo_root / PREREGISTRATION_RELATIVE)
    audit_path = repo_root / DEFAULT_AUDIT_RELATIVE
    trial29_path = repo_root / TRIAL29_RESULT_RELATIVE
    audit = validate_audit(audit_path)
    if audit.get("decision") != "go":
        raise Trial31Error("committed audit is not GO")
    expected = expected_preregistration(
        audit_sha256=sha256_file(audit_path),
        trial29_result_sha256=sha256_file(trial29_path),
    )
    actual = dict(value)
    digest = actual.pop("self_sha256", None)
    if actual != expected or digest != canonical_sha256(expected):
        raise Trial31Error("Trial 31 preregistration differs from constants")
    return value


def runtime_paths(runtime_root: Path = DEFAULT_RUNTIME_ROOT) -> dict[str, Path]:
    root = runtime_root.resolve()
    return {
        "root": root,
        "preflight": root / "preflight.json",
        "t3_before": root / "t3-v2-before.json",
        "ledger": root / "events.jsonl",
        "package": root / "result-package",
    }


def read_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    if path.is_symlink() or not path.is_file():
        raise Trial31Error("Trial 31 ledger must be a regular file")
    events: list[dict[str, Any]] = []
    previous = None
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise Trial31Error(f"invalid ledger JSON at line {line_no}") from exc
        if not isinstance(event, dict) or event.get("schema") != LEDGER_SCHEMA:
            raise Trial31Error(f"invalid ledger event at line {line_no}")
        if event.get("previous_event_sha256") != previous:
            raise Trial31Error(f"ledger chain break at line {line_no}")
        digest = _payload_sha(event, key="event_sha256")
        if event.get("event_sha256") != digest:
            raise Trial31Error(f"ledger event hash mismatch at line {line_no}")
        previous = digest
        events.append(event)
    states = [event.get("state") for event in events]
    if states:
        if states[0] != "preregistered" or len(states) > 3:
            raise Trial31Error("ledger state sequence is invalid")
        if len(states) >= 2 and states[1] != "outcome_access_started":
            raise Trial31Error("ledger state sequence is invalid")
        if len(states) == 3 and states[2] not in TERMINAL_STATES:
            raise Trial31Error("ledger terminal state is invalid")
    return events


def _append_event(path: Path, state: str, details: Mapping[str, Any]) -> dict[str, Any]:
    events = read_events(path)
    prior = events[-1]["state"] if events else None
    allowed = LEGAL_TRANSITIONS.get(prior)
    valid = state == allowed if isinstance(allowed, str) else state in (allowed or ())
    if not valid:
        raise Trial31Error(f"illegal Trial 31 transition: {prior!r} -> {state!r}")
    event: dict[str, Any] = {
        "schema": LEDGER_SCHEMA,
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
        "state": state,
        "created_at": _utc_now(),
        "previous_event_sha256": events[-1]["event_sha256"] if events else None,
        "details": dict(details),
    }
    event["event_sha256"] = _payload_sha(event, key="event_sha256")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(
            descriptor,
            json.dumps(event, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n",
        )
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return event


def _tree_manifest(root: Path) -> dict[str, Any]:
    files: dict[str, Any] = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise Trial31Error(f"symlink forbidden in T3-v2 exact-set: {path}")
        if path.is_file():
            files[path.relative_to(root).as_posix()] = {
                "size": path.stat().st_size,
                "sha256": sha256_file(path),
            }
    try:
        root_label = root.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        root_label = root.name
    payload = {"root": root_label, "files": files}
    payload["sha256"] = _payload_sha(payload)
    return payload


def _load_eligibility(repo_root: Path) -> dict[str, Any]:
    artifact = _read_json(repo_root / ELIGIBILITY_RELATIVE)
    validate_eligibility_artifact(artifact)
    if artifact.get("set_sha256") != ELIGIBILITY_SET_SHA256:
        raise Trial31Error("eligibility set SHA changed")
    return artifact


def _descriptor(
    repo_root: Path, *, data_root: str | Path | None
) -> dict[str, Any]:
    source = build_descriptor(TIERS["mid_small"], data_root=data_root)
    return _eligibility_scoped_descriptor(source, _load_eligibility(repo_root))


def frozen_identity(descriptor: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
        "tier": "mid_small",
        "direction": "long",
        "enrich_window": list(ENRICH_WINDOW),
        "train": TRAIN.as_dict(),
        "select": SELECT.as_dict(),
        "screen": SCREEN.as_dict(),
        "label": dict(LABEL),
        "target": TARGET,
        "entry_delay": EXECUTION_ENTRY_DELAY,
        "execution_policy": EXECUTION_POLICY,
        "split_policy": SPLIT_POLICY,
        "threshold_q": THRESHOLD_Q,
        "slots": SLOTS,
        "fee": FEE,
        "model": "lightgbm.LGBMClassifier",
        "model_params": dict(MODEL_PARAMS),
        "seeds": list(SEEDS),
        "missing_policy": MISSING_POLICY,
        "features": list(EXPECTED_FEATURES),
        "feature_spec_id": feature_spec_id(financial_dynamics_feature_spec()),
        "universe": descriptor_identity(descriptor),
        "eligibility_set_sha256": ELIGIBILITY_SET_SHA256,
        "independent_confirmation": False,
        "not_a_formal_verdict": True,
        "promotion_eligible": False,
    }


def prepare_rows(
    panel: pd.DataFrame,
) -> tuple[pd.DataFrame, np.ndarray, np.ndarray, np.ndarray]:
    price = build_features(panel, default_feature_spec())
    candidate = build_features(panel, financial_dynamics_feature_spec())
    if tuple(candidate.columns) != EXPECTED_FEATURES:
        raise Trial31Error("Trial 31 feature order drift")
    labels = make_labels(
        panel,
        horizon=LABEL["horizon"],
        tp=LABEL["tp"],
        sl=LABEL["sl"],
        entry_delay=EXECUTION_ENTRY_DELAY,
    )
    population = np.isfinite(price.to_numpy(dtype=float)).all(axis=1)
    population &= labels[["label", "exit_offset"]].notna().all(axis=1).to_numpy()
    joined = candidate.loc[population].join(
        labels.loc[population, ["label", "exit_offset"]], how="inner"
    )
    if joined.empty:
        raise Trial31Error("no price/label eligible rows")
    financial = joined[list(EXPECTED_FEATURES[len(default_feature_names()):])]
    if np.isinf(financial.to_numpy(dtype=float)).any():
        raise Trial31Error("financial feature matrix contains infinity")
    dates = joined.index.get_level_values("date")
    resolves = resolution_dates(
        panel, LABEL["horizon"] + EXECUTION_ENTRY_DELAY
    ).reindex(joined.index)
    masks = (
        segment_mask(dates, resolves, TRAIN),
        segment_mask(dates, resolves, SELECT),
        segment_mask(dates, resolves, SCREEN),
    )
    if not all(mask.any() for mask in masks):
        raise Trial31Error("one of train/select/screen populations is empty")
    return joined, *masks


def prepare_context(
    descriptor: Mapping[str, Any], *, data_root: str | Path | None = None
) -> FinancialContext:
    members = union_members(descriptor)
    panel = build_panel(
        members,
        start=ENRICH_WINDOW[0],
        end=ENRICH_WINDOW[1],
        require_chip=False,
        data_root=data_root,
    )
    dates = pd.DatetimeIndex(panel.index.get_level_values("date"))
    panel = panel[dates < pd.Timestamp(ENRICH_WINDOW[1], tz="UTC")]
    panel = enrich_financial_dynamics_panel(
        panel,
        window=ENRICH_WINDOW,
        data_root=data_root,
    )
    joined, train_mask, select_mask, screen_mask = prepare_rows(panel)
    x = joined[list(EXPECTED_FEATURES)]
    y = (joined["label"] > 0).astype(int)
    models: list[Any] = []
    scores: list[np.ndarray] = []
    for seed in SEEDS:
        model = _fit_predict(x, y, train_mask, seed)
        models.append(model)
        scores.append(model.predict_proba(x)[:, 1])
    seed_scores = np.vstack(scores)
    ensemble = pd.Series(seed_scores.mean(axis=0), index=joined.index, name="score")
    closes = panel["close"].unstack("symbol")
    closes = closes.loc[SCREEN.mask(closes.index)]
    return FinancialContext(
        descriptor=descriptor,
        identity=frozen_identity(descriptor),
        members=members,
        panel=panel,
        joined=joined,
        feature_columns=list(EXPECTED_FEATURES),
        train_mask=train_mask,
        select_mask=select_mask,
        screen_mask=screen_mask,
        models=models,
        seed_scores=seed_scores,
        ensemble_score=ensemble,
        closes=closes,
        data_sha256=_frame_digest(x),
    )


def evaluate_gates(metrics: Mapping[str, Any]) -> dict[str, Any]:
    names = ("win_rate", "expectancy", "net_total_return", "max_drawdown_magnitude")
    values: dict[str, float | None] = {}
    for name in names:
        value = metrics.get(name)
        values[name] = (
            float(value)
            if value is not None and math.isfinite(float(value))
            else None
        )
    conditions = {
        "win_rate_gt_0_40": values["win_rate"] is not None and values["win_rate"] > 0.40,
        "expectancy_gt_0": values["expectancy"] is not None and values["expectancy"] > 0.0,
        "net_total_return_gt_0_20": values["net_total_return"] is not None and values["net_total_return"] > 0.20,
        "max_drawdown_magnitude_lt_0_30": values["max_drawdown_magnitude"] is not None and values["max_drawdown_magnitude"] < 0.30,
    }
    success = all(conditions.values())
    return {
        "only_four_basic_gates": True,
        "raw_metrics": values,
        "conditions": conditions,
        "basic_strategy_success": success,
        "decision": "screen_pass_not_verdict" if success else "screen_fail_not_verdict",
        "terminal_state": "completed_pass" if success else "completed_fail",
        "not_a_formal_verdict": True,
    }


def _write_exact(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
            raise Trial31Error(f"existing artifact differs: {path}")
        return
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        os.write(descriptor, data)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _verify_package(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_dir():
        raise Trial31Error("Trial 31 result package is missing or symlinked")
    actual = {item.name for item in path.iterdir()}
    if actual != PACKAGE_MEMBERS:
        raise Trial31Error("Trial 31 result package exact-set mismatch")
    manifest = _read_json(path / "manifest.json")
    if (
        manifest.get("schema") != PACKAGE_SCHEMA
        or set(manifest.get("files", {})) != PACKAGE_MEMBERS - {"manifest.json"}
    ):
        raise Trial31Error("Trial 31 manifest exact-set mismatch")
    for name, identity in manifest["files"].items():
        member = path / name
        if member.is_symlink() or not member.is_file():
            raise Trial31Error(f"invalid package member: {name}")
        if (
            member.stat().st_size != identity.get("size")
            or sha256_file(member) != identity.get("sha256")
        ):
            raise Trial31Error(f"package hash mismatch: {name}")
    if manifest.get("manifest_sha256") != _payload_sha(
        manifest, key="manifest_sha256"
    ):
        raise Trial31Error("Trial 31 manifest self hash mismatch")
    return manifest


def _publish_package(destination: Path, members: Mapping[str, bytes]) -> dict[str, Any]:
    if set(members) != PACKAGE_MEMBERS - {"manifest.json"}:
        raise Trial31Error("staged Trial 31 package exact-set mismatch")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging: Path | None = Path(
        tempfile.mkdtemp(prefix=".trial31-package-", dir=destination.parent)
    )
    try:
        identities: dict[str, Any] = {}
        for name in sorted(members):
            data = members[name]
            _write_exact(staging / name, data)
            identities[name] = {
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        manifest: dict[str, Any] = {
            "schema": PACKAGE_SCHEMA,
            "trial_id": TRIAL_ID,
            "closed_exact_set": True,
            "files": identities,
        }
        manifest["manifest_sha256"] = _payload_sha(
            manifest, key="manifest_sha256"
        )
        _write_exact(staging / "manifest.json", canonical_bytes(manifest))
        if destination.exists():
            existing = _verify_package(destination)
            if existing != manifest:
                raise Trial31Error("existing Trial 31 package differs")
            return existing
        os.rename(staging, destination)
        staging = None
        return _verify_package(destination)
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging)


def _model_bytes(model: Any) -> bytes:
    booster = getattr(model, "booster_", None)
    if booster is None or not hasattr(booster, "model_to_string"):
        raise Trial31Error("trained model has no LightGBM booster bytes")
    value = booster.model_to_string()
    if not value:
        raise Trial31Error("LightGBM model serialization is empty")
    return value.encode("utf-8")


def _trial29_comparison(repo_root: Path, payload: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "source_path": TRIAL29_RESULT_RELATIVE.as_posix(),
        "source_sha256": sha256_file(repo_root / TRIAL29_RESULT_RELATIVE),
        "baseline": {
            "win_rate": 0.4858490566037736,
            "expectancy": 0.013868144003286407,
            "net_total_return": 0.291706934868887,
            "max_drawdown_magnitude": 0.1186676128008749,
        },
        "trial31": dict(payload["decision"]["raw_metrics"]),
        "diagnostic_only": True,
        "baseline_refit_performed": False,
    }


def _package_members(
    ctx: FinancialContext,
    payload: dict[str, Any],
    result: Any,
    *,
    repo_root: Path,
    preflight_report: Mapping[str, Any],
    t3_after: Mapping[str, Any],
) -> dict[str, bytes]:
    metrics = dict(payload["decision"]["raw_metrics"])
    trade_frame = pd.DataFrame(
        [
            {
                **asdict(trade),
                "entry_date": trade.entry_date.isoformat(),
                "exit_date": trade.exit_date.isoformat(),
            }
            for trade in result.trades
        ],
        columns=[
            "symbol", "entry_date", "exit_date", "gross_return", "net_return", "notional"
        ],
    )
    equity = result.equity.rename_axis("date").reset_index()
    equity["date"] = equity["date"].map(lambda value: pd.Timestamp(value).isoformat())
    result_payload = {
        "schema": RESULT_SCHEMA,
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
        "terminal_state": payload["decision"]["terminal_state"],
        "basic_strategy_success": payload["decision"]["basic_strategy_success"],
        "decision": payload["decision"]["decision"],
        "independent_confirmation": False,
        "not_a_formal_verdict": True,
        "promotion_eligible": False,
        "p_value": None,
        "online_fdr_used": False,
    }
    spec = financial_dynamics_feature_spec()
    members: dict[str, bytes] = {
        "preregistration.json": canonical_bytes(validate_preregistration(repo_root)),
        "source-audit.json": (repo_root / DEFAULT_AUDIT_RELATIVE).read_bytes(),
        "identity.json": canonical_bytes(dict(ctx.identity)),
        "feature-spec.json": canonical_bytes(
            {"features": list(EXPECTED_FEATURES), "shift": spec.shift}
        ),
        "data-manifest.json": canonical_bytes(payload["data"]),
        "universe-manifest.json": canonical_bytes(dict(ctx.descriptor)),
        "threshold.json": canonical_bytes(
            {"q": THRESHOLD_Q, "value": payload["threshold_value"]}
        ),
        "trade-ledger.csv": trade_frame.to_csv(index=False, lineterminator="\n").encode("utf-8"),
        "daily-equity.csv": equity.to_csv(index=False, lineterminator="\n").encode("utf-8"),
        "raw-metrics.json": canonical_bytes(metrics),
        "gate-evaluation.json": canonical_bytes(payload["decision"]),
        "diagnostics.json": canonical_bytes(payload["diagnostics"]),
        "trial29-comparison.json": canonical_bytes(_trial29_comparison(repo_root, payload)),
        "t3-v2-before.json": canonical_bytes(preflight_report["t3_v2_before"]),
        "t3-v2-after.json": canonical_bytes(t3_after),
        "result.json": canonical_bytes(result_payload),
    }
    for name, model in zip(MODEL_FILES, ctx.models, strict=True):
        members[name] = _model_bytes(model)
    return members


def preflight(
    *,
    repo_root: Path = REPO_ROOT,
    runtime_root: Path = DEFAULT_RUNTIME_ROOT,
    data_root: str | Path | None = None,
    require_clean: bool = True,
) -> dict[str, Any]:
    repo_root = repo_root.resolve()
    paths = runtime_paths(runtime_root)
    prereg = validate_preregistration(repo_root)
    source_guard = verify_runtime_isolation(
        repo_root / "invest_ml/train/trial31_financial_dynamics.py"
    )
    _assert_runtime_isolation()
    if read_events(paths["ledger"]):
        raise Trial31Error("Trial 31 already initialized")
    if paths["package"].exists():
        raise Trial31Error("Trial 31 result package already exists")
    commit = (
        _require_clean_committed(repo_root)
        if require_clean
        else _git(repo_root, "rev-parse", "HEAD")
    )
    descriptor = _descriptor(repo_root, data_root=data_root)
    identity = frozen_identity(descriptor)
    if identity["features"] != prereg["features"]["order"]:
        raise Trial31Error("preflight feature order differs from preregistration")
    t3_before = _tree_manifest(repo_root / PROSPECTIVE_RELATIVE)
    report: dict[str, Any] = {
        "schema": PREFLIGHT_SCHEMA,
        "status": "ready",
        "outcome_accessed": False,
        "repo_commit": commit,
        "preregistration_sha256": prereg["self_sha256"],
        "audit_sha256": sha256_file(repo_root / DEFAULT_AUDIT_RELATIVE),
        "identity": identity,
        "descriptor": descriptor,
        "t3_v2_before": t3_before,
        "burned_trial30_window_used": False,
        "static_guard": source_guard,
    }
    report["sha256"] = _payload_sha(report)
    return report


def publish_ready_preflight(
    *,
    repo_root: Path = REPO_ROOT,
    runtime_root: Path = DEFAULT_RUNTIME_ROOT,
    data_root: str | Path | None = None,
) -> dict[str, Any]:
    report = preflight(
        repo_root=repo_root,
        runtime_root=runtime_root,
        data_root=data_root,
        require_clean=True,
    )
    paths = runtime_paths(runtime_root)
    _write_exact(paths["preflight"], canonical_bytes(report))
    _write_exact(paths["t3_before"], canonical_bytes(report["t3_v2_before"]))
    _append_event(
        paths["ledger"],
        "preregistered",
        {
            "preflight_sha256": report["sha256"],
            "repo_commit": report["repo_commit"],
            "outcome_accessed": False,
        },
    )
    return report


class Trial31Lock(AbstractContextManager["Trial31Lock"]):
    def __init__(self, repo_root: Path = REPO_ROOT) -> None:
        common = Path(_git(repo_root, "rev-parse", "--git-common-dir"))
        if not common.is_absolute():
            common = (repo_root / common).resolve()
        self.path = common / "invest-ml-trial31-financial-dynamics.lock"
        self._handle = None

    def __enter__(self) -> "Trial31Lock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+", encoding="utf-8", newline="")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            handle.close()
            raise Trial31Error("Trial 31 coordinator is already active") from exc
        handle.seek(0)
        handle.truncate()
        handle.write(f"pid={os.getpid()}\n")
        handle.flush()
        os.fsync(handle.fileno())
        self._handle = handle
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self._handle is not None:
            fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
            self._handle.close()
            self._handle = None


def execute_once(
    *,
    repo_root: Path = REPO_ROOT,
    runtime_root: Path = DEFAULT_RUNTIME_ROOT,
    data_root: str | Path | None = None,
) -> dict[str, Any]:
    repo_root = repo_root.resolve()
    paths = runtime_paths(runtime_root)
    with Trial31Lock(repo_root):
        _require_clean_committed(repo_root)
        _assert_runtime_isolation()
        verify_runtime_isolation(
            repo_root / "invest_ml/train/trial31_financial_dynamics.py"
        )
        events = read_events(paths["ledger"])
        if [event["state"] for event in events] != ["preregistered"]:
            raise Trial31Error("formal execute requires exactly one preregistered state")
        report = _read_json(paths["preflight"])
        if report.get("schema") != PREFLIGHT_SCHEMA or report.get("sha256") != _payload_sha(report):
            raise Trial31Error("published Trial 31 preflight is invalid")
        if canonical_bytes(report["t3_v2_before"]) != paths["t3_before"].read_bytes():
            raise Trial31Error("published T3-v2 before manifest drifted")
        receipt = _append_event(
            paths["ledger"],
            "outcome_access_started",
            {
                "preflight_sha256": report["sha256"],
                "screen": SCREEN.as_dict(),
                "automatic_retry_permitted": False,
            },
        )
        try:
            ctx = prepare_context(report["descriptor"], data_root=data_root)
            if dict(ctx.identity) != report["identity"]:
                raise Trial31Error("execution identity differs from preflight")
            payload, result = evaluate_context(ctx)
            payload["schema"] = SCHEMA
            payload["independent_confirmation"] = False
            payload["promotion_eligible"] = False
            payload["decision"] = evaluate_gates(
                payload["decision"]["metrics"]
            )
            payload["diagnostics"]["diagnostic_only"] = True
            terminal = payload["decision"]["terminal_state"]
            t3_after = _tree_manifest(repo_root / PROSPECTIVE_RELATIVE)
            if t3_after != report["t3_v2_before"]:
                raise Trial31Error("T3-v2 exact-set changed during Trial 31")
            members = _package_members(
                ctx,
                payload,
                result,
                repo_root=repo_root,
                preflight_report=report,
                t3_after=t3_after,
            )
            package = _publish_package(paths["package"], members)
            event = _append_event(
                paths["ledger"],
                terminal,
                {
                    "outcome_access_event_sha256": receipt["event_sha256"],
                    "package_manifest_sha256": package["manifest_sha256"],
                    "t3_v2_byte_identical": True,
                    "automatic_retry_permitted": False,
                },
            )
            return {
                "terminal_event": event,
                "package_manifest": package,
                "result": _read_json(paths["package"] / "result.json"),
                "raw_metrics": _read_json(paths["package"] / "raw-metrics.json"),
                "gates": _read_json(paths["package"] / "gate-evaluation.json"),
                "diagnostics": _read_json(paths["package"] / "diagnostics.json"),
            }
        except Exception as exc:
            identical = False
            after_sha = None
            try:
                after = _tree_manifest(repo_root / PROSPECTIVE_RELATIVE)
                identical = after == report["t3_v2_before"]
                after_sha = after.get("sha256")
            except Exception:
                pass
            _append_event(
                paths["ledger"],
                "execution_failed",
                {
                    "outcome_access_event_sha256": receipt["event_sha256"],
                    "reason": f"{type(exc).__name__}: {exc}",
                    "t3_v2_byte_identical": identical,
                    "t3_v2_after_sha256": after_sha,
                    "automatic_retry_permitted": False,
                },
            )
            raise


def export_terminal_evidence(
    *, repo_root: Path = REPO_ROOT, runtime_root: Path = DEFAULT_RUNTIME_ROOT
) -> Path:
    paths = runtime_paths(runtime_root)
    events = read_events(paths["ledger"])
    if len(events) != 3 or events[-1]["state"] not in TERMINAL_STATES:
        raise Trial31Error("terminal Trial 31 ledger required")
    destination = repo_root.resolve() / TRACKED_EVIDENCE_RELATIVE
    if destination.exists():
        raise Trial31Error("tracked Trial 31 evidence already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging: Path | None = Path(
        tempfile.mkdtemp(prefix=".trial31-export-", dir=destination.parent)
    )
    try:
        _write_exact(staging / "events.jsonl", paths["ledger"].read_bytes())
        _write_exact(staging / "preflight.json", paths["preflight"].read_bytes())
        _write_exact(staging / "t3-v2-before.json", paths["t3_before"].read_bytes())
        if events[-1]["state"] == "execution_failed":
            failure = {
                "schema": "invest_ml.trial31_terminal_failure/v1",
                "trial_id": TRIAL_ID,
                "terminal_event_sha256": events[-1]["event_sha256"],
                "reason": events[-1]["details"].get("reason"),
                "automatic_retry_permitted": False,
                "result_package_present": paths["package"].exists(),
            }
            failure["sha256"] = _payload_sha(failure)
            _write_exact(staging / "terminal-failure.json", canonical_bytes(failure))
        else:
            _verify_package(paths["package"])
            shutil.copytree(paths["package"], staging / "result-package")
        os.rename(staging, destination)
        staging = None
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging)
    return destination


def status(runtime_root: Path = DEFAULT_RUNTIME_ROOT) -> dict[str, Any]:
    paths = runtime_paths(runtime_root)
    events = read_events(paths["ledger"])
    return {
        "trial_id": TRIAL_ID,
        "states": [event["state"] for event in events],
        "outcome_accessed": any(
            event["state"] == "outcome_access_started" for event in events
        ),
        "terminal": (
            events[-1]["state"]
            if events and events[-1]["state"] in TERMINAL_STATES
            else None
        ),
        "package_present": paths["package"].is_dir(),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=("preregister", "preflight", "publish-ready", "execute", "export", "status"),
    )
    parser.add_argument("--audit", type=Path, default=REPO_ROOT / DEFAULT_AUDIT_RELATIVE)
    parser.add_argument("--data-root")
    parser.add_argument("--runtime-root", type=Path, default=DEFAULT_RUNTIME_ROOT)
    args = parser.parse_args(argv)
    if args.command == "preregister":
        paths = freeze_preregistration(args.audit)
        result: Any = {"written": [str(path) for path in paths]}
    elif args.command == "preflight":
        result = preflight(runtime_root=args.runtime_root, data_root=args.data_root)
    elif args.command == "publish-ready":
        result = publish_ready_preflight(
            runtime_root=args.runtime_root, data_root=args.data_root
        )
    elif args.command == "execute":
        result = execute_once(runtime_root=args.runtime_root, data_root=args.data_root)
    elif args.command == "export":
        result = {"exported_to": str(export_terminal_evidence(runtime_root=args.runtime_root))}
    else:
        result = status(args.runtime_root)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = [
    "DEFAULT_RUNTIME_ROOT",
    "DYNAMICS_FEATURES",
    "EXPECTED_FEATURES",
    "PACKAGE_MEMBERS",
    "TRIAL_COUNT",
    "TRIAL_ID",
    "Trial31Error",
    "Trial31Lock",
    "evaluate_gates",
    "execute_once",
    "expected_preregistration",
    "export_terminal_evidence",
    "freeze_preregistration",
    "frozen_identity",
    "preflight",
    "prepare_context",
    "prepare_rows",
    "publish_ready_preflight",
    "read_events",
    "status",
    "validate_preregistration",
    "verify_runtime_isolation",
]
