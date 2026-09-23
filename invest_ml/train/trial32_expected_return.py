"""Closed Trial 32 expected-net-return regression experiment.

The development path stops before the burned 2022--2023 diagnostic window.
Only a passing, durable select promotion decision permits the driver to build
the diagnostic labels and portfolio.  Nothing in this module is a formal
adjudication surface; invest_lab remains the only verdict authority.
"""

from __future__ import annotations

import argparse
import ast
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass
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
from invest_ml.feature.labels import make_labels
from invest_ml.feature.panel import build_panel
from invest_ml.feature.pit_universe import union_members
from invest_ml.feature.trial31_financial import (
    enrich_financial_dynamics_panel,
    financial_dynamics_feature_spec,
)
from invest_ml.train.financial_audit import ENRICH_WINDOW
from invest_ml.train.financial_screen import (
    FEE,
    LABEL,
    SCREEN,
    SEEDS,
    SELECT,
    SLOTS,
    STRESS_FEE,
    TRAIN,
    default_feature_names,
)
from invest_ml.train.financial_workflow import _eligibility_scoped_descriptor
from invest_ml.train.ledger import feature_spec_id
from invest_ml.train.mvp_run import (
    EXECUTION_ENTRY_DELAY,
    EXECUTION_POLICY,
    SPLIT_POLICY,
    Window,
    _frame_digest,
    _shift_entries_one_bar,
    descriptor_identity,
    eligible_for_full_followup,
    resolution_dates,
    segment_mask,
)
from invest_ml.train.mvp_step2 import TIERS, build_descriptor
from invest_ml.train.portfolio import PortfolioResult, simulate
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
TRIAL_ID = "expected-return-trial32"
TRIAL_COUNT = "31 -> 32"
SCHEMA = "invest_ml.expected_return_screen/v1"
PREREGISTRATION_SCHEMA = "invest_ml.trial32_preregistration/v1"
PREFLIGHT_SCHEMA = "invest_ml.trial32_preflight/v1"
BLOCKER_SCHEMA = "invest_ml.trial32_preflight_blocker/v1"
LEDGER_SCHEMA = "invest_ml.trial32_event/v1"
PACKAGE_SCHEMA = "invest_ml.trial32_result_package/v1"
RESULT_SCHEMA = "invest_ml.trial32_result/v1"
INCIDENT_SCHEMA = "invest_ml.trial32_terminal_failure/v1"
MISSING_POLICY = "price_complete_financial_native_nan_nonfinite_forbidden/v1"
TARGET_NAME = "label_return_minus_round_trip_fee"
TARGET_EXPRESSION = "label_return - 0.005"
TOP_FRACTION = 0.01
MIN_SELECT_TRADES = 100
DEVELOPMENT_END = "2022-02-01"
PREREGISTRATION_RELATIVE = Path(
    "notes/mvp-runs/preregistration-trial32-expected-return.json"
)
PREREGISTRATION_MARKDOWN_RELATIVE = Path(
    "notes/mvp-runs/preregistration-trial32-expected-return.md"
)
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runs/trial32-expected-return"
TRACKED_EVIDENCE_RELATIVE = Path("evidence/trial32-expected-return/execution")
PROSPECTIVE_RELATIVE = Path("evidence/t3-v2-prospective")
TRIAL29_RESULT_RELATIVE = Path(
    "evidence/trial31-financial-dynamics/execution/result-package/trial29-comparison.json"
)
TRIAL31_RESULT_RELATIVE = Path(
    "evidence/trial31-financial-dynamics/execution/result-package/result.json"
)
TRIAL31_PACKAGE_MANIFEST_RELATIVE = Path(
    "evidence/trial31-financial-dynamics/execution/result-package/manifest.json"
)
ELIGIBILITY_SET_SHA256 = (
    "21fb0429b48325d112ad3a06c71739265a981202a41c5a6ce880043b5928cf6a"
)
EXPECTED_FEATURES = tuple(
    feature.name for feature in financial_dynamics_feature_spec().features
)
PRICE_FEATURES = default_feature_names()
MODEL_PARAMS: dict[str, Any] = {
    "objective": "huber",
    "alpha": 0.9,
    "n_estimators": 300,
    "learning_rate": 0.05,
    "num_leaves": 31,
    "min_child_samples": 200,
    "subsample": 0.8,
    "subsample_freq": 1,
    "colsample_bytree": 0.8,
    "n_jobs": -1,
    "verbose": -1,
}
FOLDS = (
    {
        "id": "F2018",
        "fit": Window("2015-01-01", "2017-12-31"),
        "evaluate": Window("2018-01-01", "2018-12-31"),
    },
    {
        "id": "F2019",
        "fit": Window("2015-01-01", "2018-12-31"),
        "evaluate": Window("2019-01-01", "2019-12-31"),
    },
    {
        "id": "F2020",
        "fit": Window("2015-01-01", "2019-12-31"),
        "evaluate": Window("2020-01-01", "2020-12-31"),
    },
)
MODEL_FILES = tuple(f"model-seed{seed}.txt" for seed in SEEDS)
BASE_PACKAGE_MEMBERS = frozenset(
    {
        "preregistration.json",
        "preflight.json",
        "source-audit.json",
        "identity.json",
        "feature-spec.json",
        "target-spec.json",
        "ranking-policy.json",
        "data-manifest.json",
        "universe-manifest.json",
        "walk-forward.json",
        "select-evaluation.json",
        "trial29-comparison.json",
        "trial31-comparison.json",
        "t3-v2-before.json",
        "t3-v2-after.json",
        "result.json",
        "manifest.json",
        *MODEL_FILES,
    }
)
SCREEN_PACKAGE_MEMBERS = frozenset(
    {
        "screen-scores.csv",
        "screen-offers.csv",
        "entry-mask.csv",
        "trade-ledger.csv",
        "daily-equity.csv",
        "raw-metrics.json",
        "gate-evaluation.json",
        "diagnostics.json",
    }
)
SELECT_REJECTED_PACKAGE_MEMBERS = BASE_PACKAGE_MEMBERS
COMPLETED_PACKAGE_MEMBERS = BASE_PACKAGE_MEMBERS | SCREEN_PACKAGE_MEMBERS
TERMINAL_STATES = frozenset(
    {"select_rejected", "completed_pass", "completed_fail", "execution_failed"}
)
FAILURE_EVIDENCE_MEMBERS = frozenset(
    {
        "events.jsonl",
        "preflight.json",
        "t3-v2-before.json",
        "terminal-failure.json",
        "failure-manifest.json",
    }
)
LEGAL_TRANSITIONS: dict[str | None, str | frozenset[str]] = {
    None: "preregistered",
    "preregistered": "training_started",
    "training_started": frozenset(
        {"select_rejected", "diagnostic_access_started", "execution_failed"}
    ),
    "diagnostic_access_started": frozenset(
        {"completed_pass", "completed_fail", "execution_failed"}
    ),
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


class Trial32Error(RuntimeError):
    """The frozen Trial 32 contract cannot be executed safely."""


@dataclass
class PreparedData:
    panel: pd.DataFrame
    features: pd.DataFrame
    labels: pd.DataFrame
    resolves: pd.Series
    price_complete: np.ndarray


@dataclass
class DevelopmentContext:
    descriptor: Mapping[str, Any]
    identity: Mapping[str, Any]
    members: list[str]
    data: PreparedData
    models: list[Any]
    seed_scores: np.ndarray
    ensemble_score: pd.Series
    train_mask: np.ndarray
    select_mask: np.ndarray
    folds: list[dict[str, Any]]
    closes: pd.DataFrame
    data_sha256: str


def _payload_sha(value: Mapping[str, Any], *, key: str = "sha256") -> str:
    unsigned = dict(value)
    unsigned.pop(key, None)
    return canonical_sha256(unsigned)


def _read_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise Trial32Error(f"required regular JSON file missing: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise Trial32Error(f"cannot read JSON object: {path}") from exc
    if not isinstance(value, dict):
        raise Trial32Error(f"JSON root is not an object: {path}")
    return value


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _git(repo_root: Path, *args: str) -> str:
    completed = subprocess.run(
        ("git", *args), cwd=repo_root, capture_output=True, text=True, check=False
    )
    if completed.returncode:
        raise Trial32Error(completed.stderr.strip() or f"git {' '.join(args)} failed")
    return completed.stdout.strip()


def _require_clean_committed(repo_root: Path) -> str:
    if _git(repo_root, "status", "--porcelain", "--untracked-files=all"):
        raise Trial32Error("formal preflight requires a clean worktree")
    required = (
        PREREGISTRATION_RELATIVE,
        PREREGISTRATION_MARKDOWN_RELATIVE,
        DEFAULT_AUDIT_RELATIVE,
        Path("invest_ml/train/trial32_expected_return.py"),
        Path("invest_ml/feature/trial31_financial.py"),
        Path("tests/test_trial32_expected_return.py"),
    )
    for relative in required:
        _git(repo_root, "cat-file", "-e", f"HEAD:{relative.as_posix()}")
    return _git(repo_root, "rev-parse", "HEAD")


def verify_runtime_isolation(source_path: Path | None = None) -> dict[str, Any]:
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
    if violations:
        raise Trial32Error("; ".join(sorted(set(violations))))
    return {
        "source": path.name,
        "sha256": sha256_file(path),
        "prospective_or_booking_calls": 0,
    }


def _assert_runtime_isolation() -> None:
    import sys

    loaded = sorted(
        name for name in sys.modules if name.startswith(FORBIDDEN_RUNTIME_MODULE_PREFIXES)
    )
    if loaded:
        raise Trial32Error(f"prospective mutation runtime loaded: {loaded}")


def _fold_payload() -> list[dict[str, Any]]:
    return [
        {
            "id": str(fold["id"]),
            "fit": fold["fit"].as_dict(),
            "evaluate": fold["evaluate"].as_dict(),
            "purge": "label_resolution_strictly_before_evaluation_start",
        }
        for fold in FOLDS
    ]


def expected_preregistration(
    *,
    audit_sha256: str,
    trial29_sha256: str,
    trial31_sha256: str,
    trial31_manifest_sha256: str,
    feature_producer_sha256: str,
) -> dict[str, Any]:
    return {
        "schema": PREREGISTRATION_SCHEMA,
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
        "evaluation_kind": "select_gated_burned_diagnostic_screen",
        "segments": {
            "train": TRAIN.as_dict(),
            "select": SELECT.as_dict(),
            "screen": SCREEN.as_dict(),
            "development_end_exclusive": DEVELOPMENT_END,
            "enrich_window": list(ENRICH_WINDOW),
        },
        "features": {
            "order": list(EXPECTED_FEATURES),
            "count": 28,
            "shift": 1,
            "missing_policy": MISSING_POLICY,
            "feature_spec_id": feature_spec_id(financial_dynamics_feature_spec()),
            "producer_path": "invest_ml/feature/trial31_financial.py",
            "producer_sha256": feature_producer_sha256,
            "additional_fields_permitted": False,
        },
        "target": {
            "name": TARGET_NAME,
            "expression": TARGET_EXPRESSION,
            "entry_delay": EXECUTION_ENTRY_DELAY,
            "horizon_sessions": LABEL["horizon"],
            "take_profit": LABEL["tp"],
            "stop_loss": LABEL["sl"],
            "round_trip_fee": FEE,
            "transform": "none",
        },
        "model": {
            "kind": "lightgbm.LGBMRegressor",
            "params": dict(MODEL_PARAMS),
            "seeds": list(SEEDS),
            "ensemble": "arithmetic_mean_prediction",
            "early_stopping": False,
            "parameter_search_permitted": False,
        },
        "walk_forward": _fold_payload(),
        "ranking_policy": {
            "scope": "per_decision_date",
            "fraction": TOP_FRACTION,
            "k": "max(1, ceil(fraction * eligible_count))",
            "primary_sort": "score_descending",
            "tie_break": "symbol_ascending",
            "positive_score_required": True,
            "threshold_sweep_permitted": False,
        },
        "select_promotion": {
            "all_fold_top_fraction_mean_y_net_gt": 0.0,
            "filled_trades_gte": MIN_SELECT_TRADES,
            "expectancy_at_fee_gt": 0.0,
            "stress_fee": STRESS_FEE,
            "stress_expectancy_gte": 0.0,
            "screen_access_on_failure": False,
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
        "screen_gates": {
            "only_four_basic_gates": True,
            "win_rate": {"operator": ">", "value": 0.40},
            "expectancy": {"operator": ">", "value": 0.0},
            "net_total_return": {"operator": ">", "value": 0.20},
            "max_drawdown_magnitude": {"operator": "<", "value": 0.30},
        },
        "evidence": {
            "audit_path": DEFAULT_AUDIT_RELATIVE.as_posix(),
            "audit_sha256": audit_sha256,
            "trial29_comparison_path": TRIAL29_RESULT_RELATIVE.as_posix(),
            "trial29_comparison_sha256": trial29_sha256,
            "trial31_result_path": TRIAL31_RESULT_RELATIVE.as_posix(),
            "trial31_result_sha256": trial31_sha256,
            "trial31_manifest_path": TRIAL31_PACKAGE_MANIFEST_RELATIVE.as_posix(),
            "trial31_manifest_sha256": trial31_manifest_sha256,
            "independent_confirmation": False,
            "not_a_formal_verdict": True,
            "promotion_eligible": False,
            "fdr_eligible": False,
            "prospective_t3_v2_mutation_permitted": False,
        },
        "execution": {
            "formal_run_limit": 1,
            "retry_after_training_started_permitted": False,
            "clean_committed_worktree_required": True,
            "memory_guard_required": True,
            "select_rejected_exact_set": sorted(SELECT_REJECTED_PACKAGE_MEMBERS),
            "completed_exact_set": sorted(COMPLETED_PACKAGE_MEMBERS),
        },
    }


def _preregistration_inputs(repo_root: Path) -> dict[str, str]:
    paths = {
        "audit_sha256": repo_root / DEFAULT_AUDIT_RELATIVE,
        "trial29_sha256": repo_root / TRIAL29_RESULT_RELATIVE,
        "trial31_sha256": repo_root / TRIAL31_RESULT_RELATIVE,
        "trial31_manifest_sha256": repo_root / TRIAL31_PACKAGE_MANIFEST_RELATIVE,
        "feature_producer_sha256": repo_root / "invest_ml/feature/trial31_financial.py",
    }
    return {key: sha256_file(path) for key, path in paths.items()}


def freeze_preregistration(*, repo_root: Path = REPO_ROOT) -> tuple[Path, Path]:
    audit = validate_audit(repo_root / DEFAULT_AUDIT_RELATIVE)
    if audit.get("decision") != "go":
        raise Trial32Error("Trial 31 source audit is not GO")
    expected = expected_preregistration(**_preregistration_inputs(repo_root))
    value = dict(expected)
    value["self_sha256"] = canonical_sha256(expected)
    json_path = repo_root / PREREGISTRATION_RELATIVE
    md_path = repo_root / PREREGISTRATION_MARKDOWN_RELATIVE
    markdown = f"""# Trial 32 預期淨報酬迴歸預註冊

狀態：已凍結、尚未開始 training。試模計數固定為 `{TRIAL_COUNT}`。

本 trial 唯一候選為 Trial 31 的固定 28 欄搭配五 seed Huber LightGBM regression ensemble；target、walk-forward folds、每日 top-1% policy、select promotion gates、screen gates 與成本均不得在開始後更改。

Select gate 未全過前不得讀取 2022–2023 diagnostic outcome。即使 screen 通過，結果仍永久是 `not_a_formal_verdict=true`、`independent_confirmation=false`、`promotion_eligible=false`、`fdr_eligible=false`，不得替換 prospective T3-v2 serial 1。

Machine preregistration SHA-256：`{value['self_sha256']}`。
"""
    for path, data in (
        (json_path, canonical_bytes(value)),
        (md_path, markdown.encode("utf-8")),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.read_bytes() != data:
                raise Trial32Error(f"existing preregistration differs: {path}")
        else:
            path.write_bytes(data)
    return json_path, md_path


def validate_preregistration(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    value = _read_json(repo_root / PREREGISTRATION_RELATIVE)
    expected = expected_preregistration(**_preregistration_inputs(repo_root))
    actual = dict(value)
    digest = actual.pop("self_sha256", None)
    if actual != expected or digest != canonical_sha256(expected):
        raise Trial32Error("Trial 32 preregistration differs from constants")
    return value


def runtime_paths(runtime_root: Path = DEFAULT_RUNTIME_ROOT) -> dict[str, Path]:
    root = runtime_root.resolve()
    return {
        "root": root,
        "preflight": root / "preflight.json",
        "blocker": root / "preflight-blocker.json",
        "t3_before": root / "t3-v2-before.json",
        "ledger": root / "events.jsonl",
        "package": root / "result-package",
    }


def _valid_state_sequence(states: list[str]) -> bool:
    if not states:
        return True
    prior: str | None = None
    for state in states:
        allowed = LEGAL_TRANSITIONS.get(prior)
        valid = state == allowed if isinstance(allowed, str) else state in (allowed or ())
        if not valid:
            return False
        prior = state
    return states[-1] in TERMINAL_STATES or states[-1] in {
        "preregistered",
        "training_started",
        "diagnostic_access_started",
    }


def read_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    if path.is_symlink() or not path.is_file():
        raise Trial32Error("Trial 32 ledger must be a regular file")
    events: list[dict[str, Any]] = []
    previous = None
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise Trial32Error(f"invalid ledger JSON at line {line_no}") from exc
        if not isinstance(event, dict) or event.get("schema") != LEDGER_SCHEMA:
            raise Trial32Error(f"invalid ledger event at line {line_no}")
        if event.get("previous_event_sha256") != previous:
            raise Trial32Error(f"ledger chain break at line {line_no}")
        digest = _payload_sha(event, key="event_sha256")
        if event.get("event_sha256") != digest:
            raise Trial32Error(f"ledger event hash mismatch at line {line_no}")
        previous = digest
        events.append(event)
    if not _valid_state_sequence([str(event.get("state")) for event in events]):
        raise Trial32Error("Trial 32 ledger state sequence is invalid")
    return events


def _append_event(path: Path, state: str, details: Mapping[str, Any]) -> dict[str, Any]:
    events = read_events(path)
    prior = str(events[-1]["state"]) if events else None
    allowed = LEGAL_TRANSITIONS.get(prior)
    valid = state == allowed if isinstance(allowed, str) else state in (allowed or ())
    if not valid:
        raise Trial32Error(f"illegal Trial 32 transition: {prior!r} -> {state!r}")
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
            json.dumps(event, ensure_ascii=False, sort_keys=True).encode("utf-8")
            + b"\n",
        )
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return event


def _write_exact(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
            raise Trial32Error(f"existing artifact differs: {path}")
        return
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        os.write(descriptor, data)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _tree_manifest(root: Path) -> dict[str, Any]:
    if root.is_symlink() or not root.is_dir():
        raise Trial32Error(f"required exact-set root missing: {root}")
    files: dict[str, Any] = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise Trial32Error(f"symlink forbidden in exact-set: {path}")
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
        raise Trial32Error("eligibility set SHA changed")
    return artifact


def _descriptor(repo_root: Path, *, data_root: str | Path | None) -> dict[str, Any]:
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
        "development_end_exclusive": DEVELOPMENT_END,
        "train": TRAIN.as_dict(),
        "select": SELECT.as_dict(),
        "screen": SCREEN.as_dict(),
        "label": dict(LABEL),
        "target": {"name": TARGET_NAME, "expression": TARGET_EXPRESSION},
        "entry_delay": EXECUTION_ENTRY_DELAY,
        "execution_policy": EXECUTION_POLICY,
        "split_policy": SPLIT_POLICY,
        "slots": SLOTS,
        "fee": FEE,
        "stress_fee": STRESS_FEE,
        "model": "lightgbm.LGBMRegressor",
        "model_params": dict(MODEL_PARAMS),
        "seeds": list(SEEDS),
        "walk_forward": _fold_payload(),
        "ranking_policy": {
            "fraction": TOP_FRACTION,
            "positive_score_required": True,
            "tie_break": "symbol_ascending",
        },
        "missing_policy": MISSING_POLICY,
        "features": list(EXPECTED_FEATURES),
        "feature_spec_id": feature_spec_id(financial_dynamics_feature_spec()),
        "universe": descriptor_identity(descriptor),
        "eligibility_set_sha256": ELIGIBILITY_SET_SHA256,
        "independent_confirmation": False,
        "not_a_formal_verdict": True,
        "promotion_eligible": False,
        "fdr_eligible": False,
    }


def _comparison_identity(repo_root: Path) -> dict[str, Any]:
    return {
        "trial29": {
            "path": TRIAL29_RESULT_RELATIVE.as_posix(),
            "sha256": sha256_file(repo_root / TRIAL29_RESULT_RELATIVE),
        },
        "trial31": {
            "path": TRIAL31_RESULT_RELATIVE.as_posix(),
            "sha256": sha256_file(repo_root / TRIAL31_RESULT_RELATIVE),
        },
        "trial31_package": {
            "path": TRIAL31_PACKAGE_MANIFEST_RELATIVE.as_posix(),
            "sha256": sha256_file(repo_root / TRIAL31_PACKAGE_MANIFEST_RELATIVE),
        },
    }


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
    audit = validate_audit(repo_root / DEFAULT_AUDIT_RELATIVE)
    if audit.get("decision") != "go":
        raise Trial32Error("source audit is not GO")
    source_guard = verify_runtime_isolation(
        repo_root / "invest_ml/train/trial32_expected_return.py"
    )
    _assert_runtime_isolation()
    if read_events(paths["ledger"]):
        raise Trial32Error("Trial 32 already initialized")
    if paths["package"].exists():
        raise Trial32Error("Trial 32 result package already exists")
    commit = (
        _require_clean_committed(repo_root)
        if require_clean
        else _git(repo_root, "rev-parse", "HEAD")
    )
    descriptor = _descriptor(repo_root, data_root=data_root)
    identity = frozen_identity(descriptor)
    if identity["features"] != prereg["features"]["order"]:
        raise Trial32Error("preflight feature order differs from preregistration")
    if identity["feature_spec_id"] != prereg["features"]["feature_spec_id"]:
        raise Trial32Error("preflight feature spec differs from preregistration")
    comparisons = _comparison_identity(repo_root)
    expected_comparisons = {
        "trial29": prereg["evidence"]["trial29_comparison_sha256"],
        "trial31": prereg["evidence"]["trial31_result_sha256"],
        "trial31_package": prereg["evidence"]["trial31_manifest_sha256"],
    }
    for key, expected_sha in expected_comparisons.items():
        if comparisons[key]["sha256"] != expected_sha:
            raise Trial32Error(f"{key} comparison artifact drifted")
    t3_before = _tree_manifest(repo_root / PROSPECTIVE_RELATIVE)
    report: dict[str, Any] = {
        "schema": PREFLIGHT_SCHEMA,
        "status": "go",
        "training_started": False,
        "diagnostic_outcome_accessed": False,
        "screen_values_read": 0,
        "repo_commit": commit,
        "preregistration_sha256": prereg["self_sha256"],
        "audit_sha256": sha256_file(repo_root / DEFAULT_AUDIT_RELATIVE),
        "feature_producer_sha256": sha256_file(
            repo_root / "invest_ml/feature/trial31_financial.py"
        ),
        "identity": identity,
        "descriptor": descriptor,
        "comparisons": comparisons,
        "t3_v2_before": t3_before,
        "static_guard": source_guard,
    }
    report["sha256"] = _payload_sha(report)
    return report


def preflight_or_block(
    *,
    repo_root: Path = REPO_ROOT,
    runtime_root: Path = DEFAULT_RUNTIME_ROOT,
    data_root: str | Path | None = None,
    require_clean: bool = True,
) -> dict[str, Any]:
    paths = runtime_paths(runtime_root)
    try:
        return preflight(
            repo_root=repo_root,
            runtime_root=runtime_root,
            data_root=data_root,
            require_clean=require_clean,
        )
    except Exception as exc:
        blocker: dict[str, Any] = {
            "schema": BLOCKER_SCHEMA,
            "status": "blocked",
            "trial_id": TRIAL_ID,
            "training_started": False,
            "diagnostic_outcome_accessed": False,
            "trial_count_mutated": False,
            "reason": f"{type(exc).__name__}: {exc}",
        }
        blocker["sha256"] = _payload_sha(blocker)
        _write_exact(paths["blocker"], canonical_bytes(blocker))
        return blocker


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
            "training_started": False,
            "diagnostic_outcome_accessed": False,
        },
    )
    return report


def _build_enriched_panel(
    members: Sequence[str],
    *,
    end_exclusive: str,
    data_root: str | Path | None,
) -> pd.DataFrame:
    panel = build_panel(
        list(members),
        start=ENRICH_WINDOW[0],
        end=end_exclusive,
        require_chip=False,
        data_root=data_root,
    )
    dates = pd.DatetimeIndex(panel.index.get_level_values("date"))
    panel = panel[dates < pd.Timestamp(end_exclusive, tz="UTC")]
    return enrich_financial_dynamics_panel(
        panel,
        window=(ENRICH_WINDOW[0], end_exclusive),
        data_root=data_root,
    )


def prepare_data(panel: pd.DataFrame) -> PreparedData:
    price = build_features(panel, default_feature_spec())
    features = build_features(panel, financial_dynamics_feature_spec())
    if tuple(features.columns) != EXPECTED_FEATURES:
        raise Trial32Error("Trial 32 feature order drift")
    price_complete = np.isfinite(price.to_numpy(dtype=float)).all(axis=1)
    financial = features[list(EXPECTED_FEATURES[len(PRICE_FEATURES) :])]
    if np.isinf(financial.to_numpy(dtype=float)).any():
        raise Trial32Error("financial feature matrix contains infinity")
    forbidden = {"label", "label_return", "exit_offset", "exit_reason"}
    if forbidden.intersection(features.columns):
        raise Trial32Error("future outcome column leaked into feature matrix")
    labels = make_labels(
        panel,
        horizon=LABEL["horizon"],
        tp=LABEL["tp"],
        sl=LABEL["sl"],
        entry_delay=EXECUTION_ENTRY_DELAY,
    )
    labels = labels.copy()
    labels["y_net"] = pd.to_numeric(
        labels["label_return"], errors="coerce"
    ) - FEE
    resolves = resolution_dates(
        panel, LABEL["horizon"] + EXECUTION_ENTRY_DELAY
    ).reindex(features.index)
    return PreparedData(
        panel=panel,
        features=features,
        labels=labels,
        resolves=resolves,
        price_complete=price_complete,
    )


def _training_mask(data: PreparedData, window: Window) -> np.ndarray:
    dates = data.features.index.get_level_values("date")
    label_complete = data.labels[["y_net", "exit_offset"]].notna().all(axis=1).to_numpy()
    mask = data.price_complete & label_complete & segment_mask(dates, data.resolves, window)
    if not mask.any():
        raise Trial32Error(f"no training rows in {window.as_dict()}")
    return np.asarray(mask, dtype=bool)


def _prediction_mask(data: PreparedData, window: Window) -> np.ndarray:
    dates = data.features.index.get_level_values("date")
    # Resolution date is structural calendar information, not an outcome value.
    # It prevents selecting a row whose fixed 20-session exit runs past the
    # segment.  Label values do not participate in prediction eligibility.
    return np.asarray(
        data.price_complete & segment_mask(dates, data.resolves, window), dtype=bool
    )


def _walk_forward_fit_mask(
    data: PreparedData, fit: Window, evaluation_start: str
) -> np.ndarray:
    dates = data.features.index.get_level_values("date")
    boundary = pd.Timestamp(evaluation_start, tz="UTC")
    label_complete = data.labels[["y_net", "exit_offset"]].notna().all(axis=1).to_numpy()
    return np.asarray(
        data.price_complete
        & label_complete
        & fit.mask(dates)
        & (data.resolves.notna() & (data.resolves < boundary)).to_numpy(),
        dtype=bool,
    )


def _fit_regressor(
    features: pd.DataFrame,
    target: pd.Series,
    mask: np.ndarray,
    seed: int,
) -> Any:
    from lightgbm import LGBMRegressor

    if tuple(features.columns) != EXPECTED_FEATURES:
        raise Trial32Error("model received an unexpected feature order")
    if not np.asarray(mask, dtype=bool).any():
        raise Trial32Error("model fit mask is empty")
    y = pd.to_numeric(target[mask], errors="coerce")
    if not np.isfinite(y.to_numpy(dtype=float)).all():
        raise Trial32Error("model target contains non-finite values")
    model = LGBMRegressor(random_state=seed, **MODEL_PARAMS)
    model.fit(features[mask], y)
    return model


def _fit_ensemble(
    features: pd.DataFrame,
    target: pd.Series,
    mask: np.ndarray,
) -> list[Any]:
    return [_fit_regressor(features, target, mask, seed) for seed in SEEDS]


def _ensemble_predict(models: Sequence[Any], features: pd.DataFrame) -> np.ndarray:
    if len(models) != len(SEEDS):
        raise Trial32Error(f"expected {len(SEEDS)} regression models")
    values = np.vstack(
        [np.asarray(model.predict(features), dtype=float) for model in models]
    )
    if values.shape != (len(SEEDS), len(features)) or not np.isfinite(values).all():
        raise Trial32Error("ensemble produced invalid predictions")
    return values.mean(axis=0)


def daily_rank_offers(scores: pd.Series) -> pd.DataFrame:
    if not isinstance(scores.index, pd.MultiIndex) or list(scores.index.names) != [
        "date",
        "symbol",
    ]:
        raise Trial32Error("daily ranking expects a (date, symbol) MultiIndex")
    score = pd.to_numeric(scores, errors="coerce")
    rows: list[pd.DataFrame] = []
    for date, chunk in score.groupby(level="date", sort=True):
        valid = chunk[np.isfinite(chunk.to_numpy(dtype=float))]
        if valid.empty:
            continue
        frame = valid.rename("score").reset_index()
        frame["symbol"] = frame["symbol"].astype(str)
        frame = frame.sort_values(
            ["score", "symbol"], ascending=[False, True], kind="mergesort"
        )
        eligible_count = len(frame)
        k = max(1, math.ceil(TOP_FRACTION * eligible_count))
        frame = frame.iloc[:k]
        frame = frame[frame["score"] > 0.0]
        if frame.empty:
            continue
        frame["daily_rank"] = np.arange(1, len(frame) + 1)
        frame["daily_eligible"] = eligible_count
        frame["daily_k"] = k
        rows.append(frame.set_index(["date", "symbol"]))
    if not rows:
        index = pd.MultiIndex.from_arrays([[], []], names=["date", "symbol"])
        return pd.DataFrame(
            columns=["score", "daily_rank", "daily_eligible", "daily_k"], index=index
        )
    return pd.concat(rows).sort_index()


def _membership_mask(index: pd.MultiIndex, descriptor: Mapping[str, Any]) -> np.ndarray:
    membership = {
        int(year): set(map(str, symbols))
        for year, symbols in descriptor["membership"].items()
    }
    dates = index.get_level_values("date")
    symbols = index.get_level_values("symbol").astype(str)
    return np.array(
        [symbol in membership.get(date.year, set()) for date, symbol in zip(dates, symbols)]
    )


def _score_series(
    models: Sequence[Any], data: PreparedData, mask: np.ndarray
) -> pd.Series:
    rows = data.features[mask]
    scores = _ensemble_predict(models, rows)
    return pd.Series(scores, index=rows.index, name="score")


def _daily_spearman(scores: pd.Series, target: pd.Series) -> tuple[float | None, int]:
    aligned = pd.concat([scores.rename("score"), target.rename("target")], axis=1).dropna()
    daily: list[float] = []
    for _date, chunk in aligned.groupby(level="date"):
        if len(chunk) < 2 or chunk["score"].nunique() < 2 or chunk["target"].nunique() < 2:
            continue
        value = chunk["score"].corr(chunk["target"], method="spearman")
        if value is not None and math.isfinite(float(value)):
            daily.append(float(value))
    return (float(np.mean(daily)) if daily else None, len(daily))


def walk_forward_diagnostics(data: PreparedData) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    target = data.labels["y_net"]
    for fold in FOLDS:
        evaluate = fold["evaluate"]
        fit_mask = _walk_forward_fit_mask(data, fold["fit"], evaluate.start)
        eval_mask = _prediction_mask(data, evaluate)
        if not fit_mask.any() or not eval_mask.any():
            raise Trial32Error(f"empty walk-forward fold {fold['id']}")
        models = _fit_ensemble(data.features, target, fit_mask)
        scores = _score_series(models, data, eval_mask)
        offers = daily_rank_offers(scores)
        offered_target = target.reindex(offers.index).dropna()
        spearman, days = _daily_spearman(scores, target.reindex(scores.index))
        mean_y = float(offered_target.mean()) if len(offered_target) else None
        output.append(
            {
                "id": fold["id"],
                "fit": fold["fit"].as_dict(),
                "evaluate": evaluate.as_dict(),
                "fit_rows": int(fit_mask.sum()),
                "evaluation_rows": int(eval_mask.sum()),
                "offered_rows": int(len(offered_target)),
                "daily_spearman": spearman,
                "effective_spearman_days": days,
                "top_fraction_mean_y_net": mean_y,
                "top_fraction_mean_y_net_positive": bool(
                    mean_y is not None and math.isfinite(mean_y) and mean_y > 0.0
                ),
                "diagnostic_only": True,
            }
        )
    return output


def prepare_development_context(
    descriptor: Mapping[str, Any], *, data_root: str | Path | None = None
) -> DevelopmentContext:
    members = union_members(descriptor)
    if not members:
        raise Trial32Error("descriptor has no members")
    panel = _build_enriched_panel(
        members, end_exclusive=DEVELOPMENT_END, data_root=data_root
    )
    data = prepare_data(panel)
    train_mask = _training_mask(data, TRAIN)
    select_mask = _prediction_mask(data, SELECT)
    models = _fit_ensemble(data.features, data.labels["y_net"], train_mask)
    seed_scores = np.vstack(
        [np.asarray(model.predict(data.features), dtype=float) for model in models]
    )
    if not np.isfinite(seed_scores).all():
        raise Trial32Error("final ensemble produced non-finite scores")
    ensemble = pd.Series(
        seed_scores.mean(axis=0), index=data.features.index, name="score"
    )
    folds = walk_forward_diagnostics(data)
    closes = panel["close"].unstack("symbol")
    return DevelopmentContext(
        descriptor=descriptor,
        identity=frozen_identity(descriptor),
        members=members,
        data=data,
        models=models,
        seed_scores=seed_scores,
        ensemble_score=ensemble,
        train_mask=train_mask,
        select_mask=select_mask,
        folds=folds,
        closes=closes,
        data_sha256=_frame_digest(data.features[train_mask]),
    )


def _entries_for_window(
    *,
    scores: pd.Series,
    data: PreparedData,
    closes: pd.DataFrame,
    descriptor: Mapping[str, Any],
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    ranked = daily_rank_offers(scores)
    labels = data.labels[["exit_offset"]].reindex(ranked.index)
    simulation = ranked.join(labels, how="left")
    simulation = simulation[simulation["exit_offset"].notna()]
    shifted = _shift_entries_one_bar(simulation, data.panel)
    if not shifted.empty:
        shifted = shifted[_membership_mask(shifted.index, descriptor)]
        shifted = shifted[
            eligible_for_full_followup(shifted, closes, LABEL["horizon"])
        ]
    return ranked, simulation, shifted


def _portfolio_window(
    closes: pd.DataFrame, window: Window, *, include_tail: int = 21
) -> pd.DataFrame:
    dates = pd.DatetimeIndex(closes.index)
    start = pd.Timestamp(window.start, tz="UTC")
    end = pd.Timestamp(window.end, tz="UTC")
    positions = np.flatnonzero(dates <= end)
    if not len(positions):
        raise Trial32Error(f"closes do not cover window {window.as_dict()}")
    end_pos = min(int(positions[-1]) + include_tail, len(dates) - 1)
    mask = (dates >= start) & (np.arange(len(dates)) <= end_pos)
    return closes.loc[mask]


def evaluate_select(ctx: DevelopmentContext) -> tuple[dict[str, Any], PortfolioResult]:
    scores = ctx.ensemble_score[ctx.select_mask]
    closes = _portfolio_window(ctx.closes, SELECT)
    ranked, pre_shift, entries = _entries_for_window(
        scores=scores,
        data=ctx.data,
        closes=closes,
        descriptor=ctx.descriptor,
    )
    result = simulate(entries, closes, slots=SLOTS, fee=FEE)
    stressed = simulate(entries, closes, slots=SLOTS, fee=STRESS_FEE)
    fold_pass = all(
        item["top_fraction_mean_y_net_positive"] for item in ctx.folds
    )
    expectancy = result.expectancy
    stress_expectancy = stressed.expectancy
    conditions = {
        "all_fold_top_fraction_mean_y_net_gt_0": fold_pass,
        "filled_trades_gte_100": len(result.trades) >= MIN_SELECT_TRADES,
        "expectancy_at_0_5pct_gt_0": bool(
            expectancy is not None
            and math.isfinite(expectancy)
            and expectancy > 0.0
        ),
        "stress_expectancy_at_1pct_gte_0": bool(
            stress_expectancy is not None
            and math.isfinite(stress_expectancy)
            and stress_expectancy >= 0.0
        ),
    }
    passed = all(conditions.values())
    payload = {
        "schema": "invest_ml.trial32_select_evaluation/v1",
        "passed": passed,
        "burned_screen_access_permitted": passed,
        "conditions": conditions,
        "metrics": result.summary(),
        "stress_metrics": stressed.summary(),
        "funnel": {
            "scoreable": int(ctx.select_mask.sum()),
            "daily_ranked_positive": int(len(ranked)),
            "with_exit_offset": int(len(pre_shift)),
            "entries": int(len(entries)),
            "filled": int(len(result.trades)),
        },
    }
    return payload, result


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
        "net_total_return_gt_0_20": values["net_total_return"] is not None
        and values["net_total_return"] > 0.20,
        "max_drawdown_magnitude_lt_0_30": values["max_drawdown_magnitude"] is not None
        and values["max_drawdown_magnitude"] < 0.30,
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
        "independent_confirmation": False,
        "promotion_eligible": False,
        "fdr_eligible": False,
    }


def evaluate_diagnostic(
    ctx: DevelopmentContext,
    *,
    access_event: Mapping[str, Any],
    ledger_path: Path,
    select_payload: Mapping[str, Any],
    data_root: str | Path | None = None,
) -> tuple[dict[str, Any], PortfolioResult, dict[str, pd.DataFrame]]:
    # This function is the only place that builds the burned screen.  The
    # caller must durably append diagnostic_access_started before invoking it.
    events = read_events(ledger_path)
    select_sha = canonical_sha256(select_payload)
    if (
        not events
        or events[-1].get("state") != "diagnostic_access_started"
        or events[-1].get("event_sha256") != access_event.get("event_sha256")
        or events[-1].get("details", {}).get("select_evaluation_sha256")
        != select_sha
    ):
        raise Trial32Error("durable diagnostic access receipt is missing or invalid")
    panel = _build_enriched_panel(
        ctx.members, end_exclusive=ENRICH_WINDOW[1], data_root=data_root
    )
    data = prepare_data(panel)
    screen_mask = _prediction_mask(data, SCREEN)
    if not screen_mask.any():
        raise Trial32Error("diagnostic screen has no prediction rows")
    screen_features = data.features[screen_mask]
    scores = pd.Series(
        _ensemble_predict(ctx.models, screen_features),
        index=screen_features.index,
        name="score",
    )
    all_closes = panel["close"].unstack("symbol")
    closes = _portfolio_window(all_closes, SCREEN)
    ranked, pre_shift, entries = _entries_for_window(
        scores=scores,
        data=data,
        closes=closes,
        descriptor=ctx.descriptor,
    )
    result = simulate(entries, closes, slots=SLOTS, fee=FEE)
    stressed = simulate(entries, closes, slots=SLOTS, fee=STRESS_FEE)
    gates = evaluate_gates(result.summary())
    target = data.labels["y_net"].reindex(scores.index)
    spearman, days = _daily_spearman(scores, target)
    importance = np.vstack(
        [
            np.asarray(
                model.booster_.feature_importance(importance_type="gain"),
                dtype=float,
            )
            for model in ctx.models
        ]
    ).mean(axis=0)
    feature_importance = [
        {"feature": name, "mean_gain": float(value)}
        for name, value in sorted(
            zip(EXPECTED_FEATURES, importance, strict=True),
            key=lambda item: (-item[1], item[0]),
        )
    ]
    annual: dict[str, Any] = {}
    for year, chunk in result.equity.groupby(result.equity.index.year):
        start = float(chunk.iloc[0])
        end = float(chunk.iloc[-1])
        year_trades = [trade for trade in result.trades if trade.exit_date.year == year]
        annual[str(year)] = {
            "trades": len(year_trades),
            "net_total_return": end / start - 1.0 if start else None,
            "expectancy": (
                float(np.mean([trade.net_return for trade in year_trades]))
                if year_trades
                else None
            ),
        }
    diagnostics = {
        "diagnostic_only": True,
        "cannot_change_decision": True,
        "cagr": result.cagr,
        "stress_fee": STRESS_FEE,
        "stress_expectancy": stressed.expectancy,
        "stress_cagr": stressed.cagr,
        "trade_count": len(result.trades),
        "fill_ratio": len(result.trades) / len(entries) if len(entries) else None,
        "daily_spearman": spearman,
        "effective_spearman_days": days,
        "annual": annual,
        "feature_importance": feature_importance,
    }
    payload = {
        "schema": SCHEMA,
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
        "identity": dict(ctx.identity),
        "data": {
            "train_feature_sha256": ctx.data_sha256,
            "screen_feature_sha256": _frame_digest(screen_features),
            "screen_rows": int(len(screen_features)),
            "columns": len(EXPECTED_FEATURES),
            "symbols": len(ctx.members),
        },
        "funnel": {
            "scoreable": int(len(scores)),
            "daily_ranked_positive": int(len(ranked)),
            "with_exit_offset": int(len(pre_shift)),
            "entries": int(len(entries)),
            "filled": int(len(result.trades)),
        },
        "decision": gates,
        "diagnostics": diagnostics,
        "independent_confirmation": False,
        "not_a_formal_verdict": True,
        "promotion_eligible": False,
        "fdr_eligible": False,
    }
    # The mask is on the executable next-bar entry clock, not the decision
    # clock used by scores/offers.  Keeping these as separate artifacts avoids
    # silently describing a t decision as a t fill.
    mask = entries[["score"]].copy()
    mask["entry"] = True
    frames = {
        "scores": scores.rename("score").reset_index(),
        "offers": ranked.reset_index(),
        "mask": mask.reset_index()[["date", "symbol", "entry"]],
        "entries": entries.reset_index(),
    }
    return payload, result, frames


def _model_bytes(model: Any) -> bytes:
    booster = getattr(model, "booster_", None)
    if booster is None or not hasattr(booster, "model_to_string"):
        raise Trial32Error("trained model has no LightGBM booster bytes")
    value = booster.model_to_string()
    if not value:
        raise Trial32Error("LightGBM model serialization is empty")
    return value.encode("utf-8")


def _csv_bytes(frame: pd.DataFrame) -> bytes:
    out = frame.copy()
    for column in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[column]):
            out[column] = out[column].map(
                lambda value: pd.Timestamp(value).isoformat() if pd.notna(value) else ""
            )
    return out.to_csv(index=False, lineterminator="\n").encode("utf-8")


def _trade_frame(result: PortfolioResult) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                **asdict(trade),
                "entry_date": trade.entry_date.isoformat(),
                "exit_date": trade.exit_date.isoformat(),
            }
            for trade in result.trades
        ],
        columns=[
            "symbol",
            "entry_date",
            "exit_date",
            "gross_return",
            "net_return",
            "notional",
        ],
    )


def _equity_frame(result: PortfolioResult) -> pd.DataFrame:
    frame = result.equity.rename_axis("date").reset_index()
    frame["date"] = frame["date"].map(lambda value: pd.Timestamp(value).isoformat())
    return frame


def _source_comparison(
    repo_root: Path,
    source: Path,
    *,
    reference_key: str,
    current_metrics: Mapping[str, Any] | None,
) -> dict[str, Any]:
    value = _read_json(repo_root / source)
    reference = value.get(reference_key)
    if not isinstance(reference, dict):
        raise Trial32Error(f"comparison source lacks {reference_key!r} metrics")
    names = ("win_rate", "expectancy", "net_total_return", "max_drawdown_magnitude")
    delta = (
        {
            name: float(current_metrics[name]) - float(reference[name])
            for name in names
        }
        if current_metrics is not None
        else None
    )
    return {
        "source_path": source.as_posix(),
        "source_sha256": sha256_file(repo_root / source),
        "reference_key": reference_key,
        "reference_metrics": {name: reference[name] for name in names},
        "trial32_metrics": (
            {name: current_metrics[name] for name in names}
            if current_metrics is not None
            else None
        ),
        "delta_trial32_minus_reference": delta,
        "refit_performed": False,
        "diagnostic_only": True,
    }


def _package_members(
    ctx: DevelopmentContext,
    select_payload: Mapping[str, Any],
    *,
    repo_root: Path,
    preflight_report: Mapping[str, Any],
    t3_after: Mapping[str, Any],
    terminal_state: str,
    diagnostic: tuple[dict[str, Any], PortfolioResult, dict[str, pd.DataFrame]] | None,
) -> dict[str, bytes]:
    spec = financial_dynamics_feature_spec()
    result_payload: dict[str, Any] = {
        "schema": RESULT_SCHEMA,
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
        "terminal_state": terminal_state,
        "select_passed": bool(select_payload["passed"]),
        "diagnostic_accessed": diagnostic is not None,
        "independent_confirmation": False,
        "not_a_formal_verdict": True,
        "promotion_eligible": False,
        "fdr_eligible": False,
        "p_value": None,
        "online_fdr_used": False,
    }
    members: dict[str, bytes] = {
        "preregistration.json": canonical_bytes(validate_preregistration(repo_root)),
        "preflight.json": canonical_bytes(dict(preflight_report)),
        "source-audit.json": (repo_root / DEFAULT_AUDIT_RELATIVE).read_bytes(),
        "identity.json": canonical_bytes(dict(ctx.identity)),
        "feature-spec.json": canonical_bytes(
            {
                "features": list(EXPECTED_FEATURES),
                "shift": spec.shift,
                "feature_spec_id": feature_spec_id(spec),
            }
        ),
        "target-spec.json": canonical_bytes(
            {
                "name": TARGET_NAME,
                "expression": TARGET_EXPRESSION,
                "entry_delay": EXECUTION_ENTRY_DELAY,
                "horizon": LABEL["horizon"],
                "tp": LABEL["tp"],
                "sl": LABEL["sl"],
                "fee": FEE,
            }
        ),
        "ranking-policy.json": canonical_bytes(
            {
                "fraction": TOP_FRACTION,
                "k": "max(1, ceil(fraction * eligible_count))",
                "sort": ["score_descending", "symbol_ascending"],
                "positive_score_required": True,
            }
        ),
        "data-manifest.json": canonical_bytes(
            {
                "train_feature_sha256": ctx.data_sha256,
                "train_rows": int(ctx.train_mask.sum()),
                "select_rows": int(ctx.select_mask.sum()),
                "columns": len(EXPECTED_FEATURES),
                "screen_values_read_before_promotion": 0,
            }
        ),
        "universe-manifest.json": canonical_bytes(dict(ctx.descriptor)),
        "walk-forward.json": canonical_bytes(
            {"folds": ctx.folds, "diagnostic_only": True}
        ),
        "select-evaluation.json": canonical_bytes(dict(select_payload)),
        "trial29-comparison.json": canonical_bytes(
            _source_comparison(
                repo_root,
                TRIAL29_RESULT_RELATIVE,
                reference_key="baseline",
                current_metrics=None,
            )
        ),
        "trial31-comparison.json": canonical_bytes(
            _source_comparison(
                repo_root,
                TRIAL29_RESULT_RELATIVE,
                reference_key="trial31",
                current_metrics=None,
            )
        ),
        "t3-v2-before.json": canonical_bytes(preflight_report["t3_v2_before"]),
        "t3-v2-after.json": canonical_bytes(t3_after),
        "result.json": canonical_bytes(result_payload),
    }
    for name, model in zip(MODEL_FILES, ctx.models, strict=True):
        members[name] = _model_bytes(model)
    if diagnostic is None:
        if terminal_state != "select_rejected":
            raise Trial32Error("screen-less package must be select_rejected")
        return members
    payload, result, frames = diagnostic
    raw_metrics = payload["decision"]["raw_metrics"]
    members["trial29-comparison.json"] = canonical_bytes(
        _source_comparison(
            repo_root,
            TRIAL29_RESULT_RELATIVE,
            reference_key="baseline",
            current_metrics=raw_metrics,
        )
    )
    members["trial31-comparison.json"] = canonical_bytes(
        _source_comparison(
            repo_root,
            TRIAL29_RESULT_RELATIVE,
            reference_key="trial31",
            current_metrics=raw_metrics,
        )
    )
    members.update(
        {
            "screen-scores.csv": _csv_bytes(frames["scores"]),
            "screen-offers.csv": _csv_bytes(frames["offers"]),
            "entry-mask.csv": _csv_bytes(frames["mask"]),
            "trade-ledger.csv": _csv_bytes(_trade_frame(result)),
            "daily-equity.csv": _csv_bytes(_equity_frame(result)),
            "raw-metrics.json": canonical_bytes(payload["decision"]["raw_metrics"]),
            "gate-evaluation.json": canonical_bytes(payload["decision"]),
            "diagnostics.json": canonical_bytes(payload["diagnostics"]),
        }
    )
    result_payload.update(
        {
            "decision": payload["decision"]["decision"],
            "basic_strategy_success": payload["decision"]["basic_strategy_success"],
        }
    )
    members["result.json"] = canonical_bytes(result_payload)
    return members


def _expected_package_set(terminal_state: str) -> frozenset[str]:
    if terminal_state == "select_rejected":
        return SELECT_REJECTED_PACKAGE_MEMBERS
    if terminal_state in {"completed_pass", "completed_fail"}:
        return COMPLETED_PACKAGE_MEMBERS
    raise Trial32Error(f"no result package schema for {terminal_state}")


def _verify_package(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_dir():
        raise Trial32Error("Trial 32 result package is missing or symlinked")
    result = _read_json(path / "result.json")
    expected = _expected_package_set(str(result.get("terminal_state")))
    actual = {item.name for item in path.iterdir()}
    if actual != expected:
        raise Trial32Error("Trial 32 result package exact-set mismatch")
    manifest = _read_json(path / "manifest.json")
    if (
        manifest.get("schema") != PACKAGE_SCHEMA
        or set(manifest.get("files", {})) != expected - {"manifest.json"}
        or set(manifest.get("exact_set", [])) != expected
    ):
        raise Trial32Error("Trial 32 manifest exact-set mismatch")
    for name, identity in manifest["files"].items():
        member = path / name
        if member.is_symlink() or not member.is_file():
            raise Trial32Error(f"invalid package member: {name}")
        if (
            member.stat().st_size != identity.get("size")
            or sha256_file(member) != identity.get("sha256")
        ):
            raise Trial32Error(f"package hash mismatch: {name}")
    if manifest.get("manifest_sha256") != _payload_sha(
        manifest, key="manifest_sha256"
    ):
        raise Trial32Error("Trial 32 manifest self hash mismatch")
    return manifest


def _publish_package(
    destination: Path,
    members: Mapping[str, bytes],
    *,
    terminal_state: str,
) -> dict[str, Any]:
    expected = _expected_package_set(terminal_state)
    if set(members) != expected - {"manifest.json"}:
        raise Trial32Error("staged Trial 32 package exact-set mismatch")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging: Path | None = Path(
        tempfile.mkdtemp(prefix=".trial32-package-", dir=destination.parent)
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
            "terminal_state": terminal_state,
            "closed_exact_set": True,
            "exact_set": sorted(expected),
            "files": identities,
        }
        manifest["manifest_sha256"] = _payload_sha(
            manifest, key="manifest_sha256"
        )
        _write_exact(staging / "manifest.json", canonical_bytes(manifest))
        if destination.exists():
            existing = _verify_package(destination)
            if existing != manifest:
                raise Trial32Error("existing Trial 32 package differs")
            return existing
        os.rename(staging, destination)
        staging = None
        return _verify_package(destination)
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging)


def _parse_limit(value: str) -> int | None:
    stripped = value.strip()
    if stripped == "max":
        return None
    try:
        parsed = int(stripped)
    except ValueError as exc:
        raise Trial32Error(f"invalid cgroup memory limit: {stripped!r}") from exc
    if parsed < 0:
        raise Trial32Error("cgroup memory limit cannot be negative")
    return parsed


def verify_memory_guard(
    *,
    cgroup_root: Path = Path("/sys/fs/cgroup"),
    proc_root: Path = Path("/proc"),
) -> dict[str, Any]:
    try:
        lines = (proc_root / "self/cgroup").read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise Trial32Error("cannot inspect process cgroup") from exc
    relative = None
    for line in lines:
        if line.startswith("0::"):
            relative = line[3:].lstrip("/")
            break
    if relative is None:
        raise Trial32Error("cgroup v2 memory controller is unavailable")
    group = cgroup_root / relative
    try:
        high_raw = (group / "memory.high").read_text(encoding="utf-8")
        max_raw = (group / "memory.max").read_text(encoding="utf-8")
        oom_raw = (proc_root / "self/oom_score_adj").read_text(encoding="utf-8")
    except OSError as exc:
        raise Trial32Error("formal run requires readable cgroup memory limits") from exc
    high = _parse_limit(high_raw)
    maximum = _parse_limit(max_raw)
    try:
        oom_score_adj = int(oom_raw.strip())
    except ValueError as exc:
        raise Trial32Error("invalid OOMScoreAdjust value") from exc
    required_high = 8 * 1024**3
    required_max = 10 * 1024**3
    if high is None or high > required_high:
        raise Trial32Error("formal run requires MemoryHigh no greater than 8G")
    if maximum is None or maximum > required_max:
        raise Trial32Error("formal run requires MemoryMax no greater than 10G")
    if oom_score_adj < 300:
        raise Trial32Error("formal run requires OOMScoreAdjust at least 300")
    return {
        "cgroup": "/" + relative,
        "memory_high": high,
        "memory_max": maximum,
        "oom_score_adjust": oom_score_adj,
    }


class Trial32Lock(AbstractContextManager["Trial32Lock"]):
    def __init__(self, repo_root: Path = REPO_ROOT) -> None:
        common = Path(_git(repo_root, "rev-parse", "--git-common-dir"))
        if not common.is_absolute():
            common = (repo_root / common).resolve()
        self.path = common / "invest-ml-trial32-expected-return.lock"
        self._handle = None

    def __enter__(self) -> "Trial32Lock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+", encoding="utf-8", newline="")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            handle.close()
            raise Trial32Error("Trial 32 coordinator is already active") from exc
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


def _validate_published_preflight(paths: Mapping[str, Path]) -> dict[str, Any]:
    report = _read_json(paths["preflight"])
    if report.get("schema") != PREFLIGHT_SCHEMA or report.get("sha256") != _payload_sha(report):
        raise Trial32Error("published Trial 32 preflight is invalid")
    if canonical_bytes(report["t3_v2_before"]) != paths["t3_before"].read_bytes():
        raise Trial32Error("published T3-v2 before manifest drifted")
    return report


def execute_once(
    *,
    repo_root: Path = REPO_ROOT,
    runtime_root: Path = DEFAULT_RUNTIME_ROOT,
    data_root: str | Path | None = None,
) -> dict[str, Any]:
    repo_root = repo_root.resolve()
    paths = runtime_paths(runtime_root)
    with Trial32Lock(repo_root):
        memory_guard = verify_memory_guard()
        _require_clean_committed(repo_root)
        _assert_runtime_isolation()
        verify_runtime_isolation(
            repo_root / "invest_ml/train/trial32_expected_return.py"
        )
        events = read_events(paths["ledger"])
        if [event["state"] for event in events] != ["preregistered"]:
            raise Trial32Error("formal execute requires exactly one preregistered state")
        report = _validate_published_preflight(paths)
        training = _append_event(
            paths["ledger"],
            "training_started",
            {
                "preflight_sha256": report["sha256"],
                "memory_guard": memory_guard,
                "diagnostic_outcome_accessed": False,
                "automatic_retry_permitted": False,
            },
        )
        try:
            ctx = prepare_development_context(report["descriptor"], data_root=data_root)
            if dict(ctx.identity) != report["identity"]:
                raise Trial32Error("execution identity differs from preflight")
            select_payload, _select_result = evaluate_select(ctx)
            t3_after_select = _tree_manifest(repo_root / PROSPECTIVE_RELATIVE)
            if t3_after_select != report["t3_v2_before"]:
                raise Trial32Error("T3-v2 exact-set changed during Trial 32 development")
            if not select_payload["passed"]:
                terminal_state = "select_rejected"
                members = _package_members(
                    ctx,
                    select_payload,
                    repo_root=repo_root,
                    preflight_report=report,
                    t3_after=t3_after_select,
                    terminal_state=terminal_state,
                    diagnostic=None,
                )
                package = _publish_package(
                    paths["package"], members, terminal_state=terminal_state
                )
                terminal = _append_event(
                    paths["ledger"],
                    terminal_state,
                    {
                        "training_event_sha256": training["event_sha256"],
                        "select_evaluation_sha256": canonical_sha256(select_payload),
                        "package_manifest_sha256": package["manifest_sha256"],
                        "diagnostic_outcome_accessed": False,
                        "t3_v2_byte_identical": True,
                        "automatic_retry_permitted": False,
                    },
                )
                return {
                    "terminal_event": terminal,
                    "package_manifest": package,
                    "select": select_payload,
                    "result": _read_json(paths["package"] / "result.json"),
                }
            diagnostic_receipt = _append_event(
                paths["ledger"],
                "diagnostic_access_started",
                {
                    "training_event_sha256": training["event_sha256"],
                    "select_evaluation_sha256": canonical_sha256(select_payload),
                    "screen": SCREEN.as_dict(),
                    "automatic_retry_permitted": False,
                },
            )
            diagnostic = evaluate_diagnostic(
                ctx,
                access_event=diagnostic_receipt,
                ledger_path=paths["ledger"],
                select_payload=select_payload,
                data_root=data_root,
            )
            payload = diagnostic[0]
            terminal_state = str(payload["decision"]["terminal_state"])
            t3_after = _tree_manifest(repo_root / PROSPECTIVE_RELATIVE)
            if t3_after != report["t3_v2_before"]:
                raise Trial32Error("T3-v2 exact-set changed during Trial 32 diagnostic")
            members = _package_members(
                ctx,
                select_payload,
                repo_root=repo_root,
                preflight_report=report,
                t3_after=t3_after,
                terminal_state=terminal_state,
                diagnostic=diagnostic,
            )
            package = _publish_package(
                paths["package"], members, terminal_state=terminal_state
            )
            terminal = _append_event(
                paths["ledger"],
                terminal_state,
                {
                    "diagnostic_access_event_sha256": diagnostic_receipt["event_sha256"],
                    "package_manifest_sha256": package["manifest_sha256"],
                    "t3_v2_byte_identical": True,
                    "automatic_retry_permitted": False,
                },
            )
            return {
                "terminal_event": terminal,
                "package_manifest": package,
                "select": select_payload,
                "result": _read_json(paths["package"] / "result.json"),
                "raw_metrics": _read_json(paths["package"] / "raw-metrics.json"),
                "gates": _read_json(paths["package"] / "gate-evaluation.json"),
                "diagnostics": _read_json(paths["package"] / "diagnostics.json"),
            }
        except Exception as exc:
            current = read_events(paths["ledger"])
            prior = str(current[-1]["state"]) if current else None
            identical = False
            after_sha = None
            try:
                after = _tree_manifest(repo_root / PROSPECTIVE_RELATIVE)
                identical = after == report["t3_v2_before"]
                after_sha = after.get("sha256")
            except Exception:
                pass
            if prior not in TERMINAL_STATES:
                _append_event(
                    paths["ledger"],
                    "execution_failed",
                    {
                        "failed_after_state": prior,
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
    if not events or events[-1]["state"] not in TERMINAL_STATES:
        raise Trial32Error("terminal Trial 32 ledger required")
    destination = repo_root.resolve() / TRACKED_EVIDENCE_RELATIVE
    if destination.exists():
        raise Trial32Error("tracked Trial 32 evidence already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging: Path | None = Path(
        tempfile.mkdtemp(prefix=".trial32-export-", dir=destination.parent)
    )
    try:
        _write_exact(staging / "events.jsonl", paths["ledger"].read_bytes())
        _write_exact(staging / "preflight.json", paths["preflight"].read_bytes())
        _write_exact(staging / "t3-v2-before.json", paths["t3_before"].read_bytes())
        if events[-1]["state"] == "execution_failed":
            failure = {
                "schema": INCIDENT_SCHEMA,
                "trial_id": TRIAL_ID,
                "terminal_event_sha256": events[-1]["event_sha256"],
                "reason": events[-1]["details"].get("reason"),
                "automatic_retry_permitted": False,
                "result_package_present": paths["package"].exists(),
            }
            failure["sha256"] = _payload_sha(failure)
            _write_exact(staging / "terminal-failure.json", canonical_bytes(failure))
            identities = {
                name: {
                    "size": (staging / name).stat().st_size,
                    "sha256": sha256_file(staging / name),
                }
                for name in sorted(FAILURE_EVIDENCE_MEMBERS - {"failure-manifest.json"})
            }
            failure_manifest: dict[str, Any] = {
                "schema": "invest_ml.trial32_failure_evidence/v1",
                "trial_id": TRIAL_ID,
                "closed_exact_set": True,
                "exact_set": sorted(FAILURE_EVIDENCE_MEMBERS),
                "files": identities,
            }
            failure_manifest["manifest_sha256"] = _payload_sha(
                failure_manifest, key="manifest_sha256"
            )
            _write_exact(
                staging / "failure-manifest.json", canonical_bytes(failure_manifest)
            )
            if {path.name for path in staging.iterdir()} != FAILURE_EVIDENCE_MEMBERS:
                raise Trial32Error("failure evidence exact-set mismatch")
            for name, identity in identities.items():
                member = staging / name
                if (
                    member.stat().st_size != identity["size"]
                    or sha256_file(member) != identity["sha256"]
                ):
                    raise Trial32Error(f"failure evidence hash mismatch: {name}")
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
        "training_started": any(event["state"] == "training_started" for event in events),
        "diagnostic_accessed": any(
            event["state"] == "diagnostic_access_started" for event in events
        ),
        "terminal": (
            events[-1]["state"]
            if events and events[-1]["state"] in TERMINAL_STATES
            else None
        ),
        "package_present": paths["package"].is_dir(),
        "blocker_present": paths["blocker"].is_file(),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=("preregister", "preflight", "publish-ready", "execute", "export", "status"),
    )
    parser.add_argument("--data-root")
    parser.add_argument("--runtime-root", type=Path, default=DEFAULT_RUNTIME_ROOT)
    args = parser.parse_args(argv)
    if args.command == "preregister":
        paths = freeze_preregistration()
        result: Any = {"written": [str(path) for path in paths]}
    elif args.command == "preflight":
        result = preflight_or_block(
            runtime_root=args.runtime_root, data_root=args.data_root
        )
    elif args.command == "publish-ready":
        result = publish_ready_preflight(
            runtime_root=args.runtime_root, data_root=args.data_root
        )
    elif args.command == "execute":
        result = execute_once(
            runtime_root=args.runtime_root, data_root=args.data_root
        )
    elif args.command == "export":
        result = {
            "exported_to": str(
                export_terminal_evidence(runtime_root=args.runtime_root)
            )
        }
    else:
        result = status(args.runtime_root)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 2 if isinstance(result, dict) and result.get("status") == "blocked" else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = [
    "COMPLETED_PACKAGE_MEMBERS",
    "DEFAULT_RUNTIME_ROOT",
    "EXPECTED_FEATURES",
    "FOLDS",
    "FAILURE_EVIDENCE_MEMBERS",
    "MODEL_PARAMS",
    "SELECT_REJECTED_PACKAGE_MEMBERS",
    "TRIAL_COUNT",
    "TRIAL_ID",
    "DevelopmentContext",
    "PreparedData",
    "Trial32Error",
    "daily_rank_offers",
    "evaluate_diagnostic",
    "evaluate_gates",
    "evaluate_select",
    "execute_once",
    "expected_preregistration",
    "export_terminal_evidence",
    "freeze_preregistration",
    "frozen_identity",
    "preflight",
    "preflight_or_block",
    "prepare_data",
    "prepare_development_context",
    "publish_ready_preflight",
    "read_events",
    "status",
    "validate_preregistration",
    "verify_memory_guard",
    "verify_runtime_isolation",
    "walk_forward_diagnostics",
]
