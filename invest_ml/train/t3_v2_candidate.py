"""Frozen Trial 29 composite policy and single-writer coordination.

This module is preparation-only.  It loads committed model text bytes and
scores features, but it never builds labels, refits a model, computes an
outcome, or adjudicates a prospective window.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from invest_ml.adjudicate.portfolio_contract import (
    JUDGE_API,
    JUDGE_SCHEMA,
    NULL_METHOD,
    PINNED_JUDGE_COMMIT,
    PORTFOLIO_POLICY,
)
from invest_ml.train.financial_bundle import sha256_file, verify_bundle
from invest_ml.train.t3_v2_preparation import (
    BUNDLE_RELATIVE,
    EXPECTED_BUNDLE_COMMIT,
    EXPECTED_MANIFEST_SHA256,
    EXPECTED_MODEL_FILES,
    EXPECTED_THRESHOLD,
    REPO_ROOT,
    TRIAL_ID,
)


CANDIDATE_SCHEMA = "invest_ml.t3_v2_candidate/v1"
COMPOSITE_SCHEMA = "invest_ml.t3_v2_composite_policy/v1"
PRODUCER_SCHEMA = "invest_ml.t3_v2_offered_scores/v1"
FAMILY_LINEAGE = "trial29::prospective-t3-v2/v1"
WINDOW_RULE_SCHEMA = "invest_ml.t3_v2_window_rule/v1"
EXPECTED_MISSING_POLICY = "price_complete_financial_native_nan/v1"
EXPECTED_FEATURES = (
    "ret_1", "ret_5", "ret_20", "bias_20", "bias_60", "rsi_14",
    "atr_pct_14", "macd_hist_norm", "bull_struct", "bear_struct",
    "broke_prev_high", "fund_roe", "fund_net_margin",
    "fund_revenue_growth", "fund_debt_to_equity", "div_cash_yield",
)


class T3V2CandidateError(RuntimeError):
    """The candidate is not the exact frozen Trial 29 composite policy."""


def canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _json_object(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise T3V2CandidateError(f"required regular file missing: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise T3V2CandidateError(f"cannot read JSON object: {path}") from exc
    if not isinstance(value, dict):
        raise T3V2CandidateError(f"JSON root is not an object: {path}")
    return value


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ("git", *args), cwd=repo, capture_output=True, text=True, check=False
    )
    if completed.returncode:
        raise T3V2CandidateError(
            completed.stderr.strip() or f"git {' '.join(args)} failed"
        )
    return completed.stdout.strip()


def coordinator_lock_path(repo_root: Path = REPO_ROOT) -> Path:
    common = Path(_git(repo_root, "rev-parse", "--git-common-dir"))
    if not common.is_absolute():
        common = (repo_root / common).resolve()
    return common / "invest-ml-t3-v2-coordinator.lock"


class CoordinatorLock(AbstractContextManager["CoordinatorLock"]):
    """Non-blocking lock shared by every worktree of this repository."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or coordinator_lock_path()
        self._handle = None

    def __enter__(self) -> "CoordinatorLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+", encoding="utf-8", newline="")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            handle.close()
            raise T3V2CandidateError("T3-v2 coordinator is already active") from exc
        handle.seek(0)
        handle.truncate()
        handle.write(f"pid={os.getpid()}\n")
        handle.flush()
        self._handle = handle
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self._handle is not None:
            fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
            self._handle.close()
            self._handle = None


def verify_declared_files(root: Path, declared: Mapping[str, str]) -> None:
    """Require a regular-file exact set contained by *root*."""
    root = root.resolve()
    if not isinstance(declared, Mapping) or not declared:
        raise T3V2CandidateError("declared file map must be non-empty")
    actual = {
        path.name for path in root.iterdir()
        if path.is_file() or path.is_symlink()
    }
    if actual != set(declared):
        raise T3V2CandidateError(
            f"file exact-set mismatch: missing={sorted(set(declared) - actual)} "
            f"undeclared={sorted(actual - set(declared))}"
        )
    for name, expected in declared.items():
        if Path(name).name != name or name in {".", ".."}:
            raise T3V2CandidateError(f"declared path is not a basename: {name}")
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise T3V2CandidateError(f"declared file is not regular: {name}")
        try:
            path.resolve().relative_to(root)
        except ValueError as exc:
            raise T3V2CandidateError(f"declared path escapes root: {name}") from exc
        if sha256_file(path) != expected:
            raise T3V2CandidateError(f"declared file hash mismatch: {name}")


@dataclass(frozen=True)
class CompositePolicy:
    root_sha256: str
    bundle_path: Path
    bundle_manifest_sha256: str
    file_sha256: Mapping[str, str]
    feature_order: tuple[str, ...]
    model_order: tuple[str, ...]
    threshold: float
    missing_policy: str
    eligibility_set_sha256: str
    universe_members_sha256: str
    models: tuple[Any, ...]

    def score(self, features: pd.DataFrame) -> np.ndarray:
        if not isinstance(features, pd.DataFrame):
            raise T3V2CandidateError("features must be a DataFrame")
        if tuple(features.columns) != self.feature_order:
            raise T3V2CandidateError("feature order differs from frozen policy")
        values = features.to_numpy(dtype=float)
        if not np.isfinite(values[:, :11]).all():
            raise T3V2CandidateError("price features must be finite")
        if np.isinf(values[:, 11:]).any():
            raise T3V2CandidateError("financial features may be NaN but not infinite")
        scores = np.vstack(
            [np.asarray(model.predict(features), dtype=float) for model in self.models]
        )
        if scores.shape != (5, len(features)) or not np.isfinite(scores).all():
            raise T3V2CandidateError("model prediction shape/value is invalid")
        return scores.mean(axis=0)

    def offered(self, scores: Sequence[float]) -> np.ndarray:
        values = np.asarray(scores, dtype=float)
        if values.ndim != 1 or not np.isfinite(values).all():
            raise T3V2CandidateError("scores must be one-dimensional and finite")
        return values >= self.threshold


def load_composite_policy(
    *,
    repo_root: Path = REPO_ROOT,
    loader=None,
) -> CompositePolicy:
    """Load the exact committed Trial 29 text models without fitting."""
    repo_root = repo_root.resolve()
    bundle = repo_root / BUNDLE_RELATIVE
    manifest = verify_bundle(bundle, trial_id=TRIAL_ID)
    if sha256_file(bundle / "bundle-manifest.json") != EXPECTED_MANIFEST_SHA256:
        raise T3V2CandidateError("bundle manifest SHA-256 mismatch")
    file_hashes = manifest.get("files")
    if not isinstance(file_hashes, dict):
        raise T3V2CandidateError("bundle file hash map is invalid")
    verify_declared_files(
        bundle,
        {**file_hashes, "bundle-manifest.json": EXPECTED_MANIFEST_SHA256},
    )
    for name, digest in {**file_hashes, "bundle-manifest.json": EXPECTED_MANIFEST_SHA256}.items():
        committed = subprocess.run(
            ("git", "show", f"{EXPECTED_BUNDLE_COMMIT}:{(BUNDLE_RELATIVE / name).as_posix()}"),
            cwd=repo_root, capture_output=True, check=False,
        )
        if committed.returncode or hashlib.sha256(committed.stdout).hexdigest() != digest:
            raise T3V2CandidateError(f"bundle differs from committed Trial 29: {name}")

    feature_spec = _json_object(bundle / "feature-spec.json")
    config = _json_object(bundle / "config.json")
    threshold = _json_object(bundle / "threshold.json")
    universe = _json_object(bundle / "universe-manifest.json")
    if feature_spec != {"features": list(EXPECTED_FEATURES), "shift": 1}:
        raise T3V2CandidateError("feature spec differs from frozen 16-column policy")
    if threshold != {"q": 0.99, "value": EXPECTED_THRESHOLD}:
        raise T3V2CandidateError("threshold differs from frozen numeric value")
    if config.get("missing_policy") != EXPECTED_MISSING_POLICY:
        raise T3V2CandidateError("missing policy differs from frozen native-NaN policy")
    if config.get("seeds") != [1, 2, 3, 4, 5]:
        raise T3V2CandidateError("model seed order differs from frozen policy")
    if config.get("eligibility_set_sha256") != universe.get("financial_eligibility_set_sha256"):
        raise T3V2CandidateError("financial eligibility identity mismatch")
    model_order = tuple(EXPECTED_MODEL_FILES)
    if loader is None:
        from lightgbm import Booster

        loader = lambda path: Booster(model_file=str(path))
    models = tuple(loader(bundle / name) for name in model_order)
    identity = {
        "schema": COMPOSITE_SCHEMA,
        "trial_id": TRIAL_ID,
        "bundle_commit": EXPECTED_BUNDLE_COMMIT,
        "bundle_manifest_sha256": EXPECTED_MANIFEST_SHA256,
        "file_sha256": dict(sorted(file_hashes.items())),
        "model_order": list(model_order),
        "feature_order": list(EXPECTED_FEATURES),
        "ensemble": "arithmetic_mean",
        "threshold": EXPECTED_THRESHOLD,
        "missing_policy": EXPECTED_MISSING_POLICY,
        "eligibility_set_sha256": config["eligibility_set_sha256"],
        "universe_members_sha256": universe["members_sha256"],
        "portfolio_policy": PORTFOLIO_POLICY,
    }
    return CompositePolicy(
        root_sha256=canonical_sha256(identity),
        bundle_path=bundle,
        bundle_manifest_sha256=EXPECTED_MANIFEST_SHA256,
        file_sha256=dict(sorted(file_hashes.items())),
        feature_order=EXPECTED_FEATURES,
        model_order=model_order,
        threshold=EXPECTED_THRESHOLD,
        missing_policy=EXPECTED_MISSING_POLICY,
        eligibility_set_sha256=config["eligibility_set_sha256"],
        universe_members_sha256=universe["members_sha256"],
        models=models,
    )


def build_candidate_artifact(
    policy: CompositePolicy,
    *,
    producer_commit: str,
) -> dict[str, Any]:
    if len(producer_commit) != 40 or any(c not in "0123456789abcdef" for c in producer_commit):
        raise T3V2CandidateError("producer_commit must be a full git SHA")
    artifact: dict[str, Any] = {
        "schema": CANDIDATE_SCHEMA,
        "trial_id": TRIAL_ID,
        "outcome_accessed": False,
        "refit_performed": False,
        "composite_policy_sha256": policy.root_sha256,
        "bundle": {
            "path": BUNDLE_RELATIVE.as_posix(),
            "commit": EXPECTED_BUNDLE_COMMIT,
            "manifest_sha256": policy.bundle_manifest_sha256,
            "file_sha256": dict(policy.file_sha256),
        },
        "producer": {
            "schema": PRODUCER_SCHEMA,
            "commit": producer_commit,
            "outcome_free": True,
        },
        "judge": {
            "api": JUDGE_API,
            "schema": JUDGE_SCHEMA,
            "commit": PINNED_JUDGE_COMMIT,
            "null_method": NULL_METHOD,
        },
        "window_contract": {
            "schema": WINDOW_RULE_SCHEMA,
            "embargo": "reservation_utc_date_plus_1_day_plus_1_calendar_month",
            "calendar": "TWSE_official_sessions",
            "tail_sessions": 20,
        },
        "family_contract": {
            "lineage": FAMILY_LINEAGE,
            "reservation_required": True,
            "single_writer": True,
        },
    }
    artifact["sha256"] = canonical_sha256(artifact)
    return artifact


def validate_candidate_artifact(value: Mapping[str, Any]) -> None:
    expected = {
        "schema", "trial_id", "outcome_accessed", "refit_performed",
        "composite_policy_sha256", "bundle", "producer", "judge",
        "window_contract", "family_contract", "sha256",
    }
    if set(value) != expected:
        raise T3V2CandidateError("candidate artifact keys mismatch")
    if (
        value["schema"] != CANDIDATE_SCHEMA
        or value["trial_id"] != TRIAL_ID
        or value["outcome_accessed"] is not False
        or value["refit_performed"] is not False
    ):
        raise T3V2CandidateError("candidate artifact identity mismatch")
    unsigned = dict(value)
    digest = unsigned.pop("sha256")
    if digest != canonical_sha256(unsigned):
        raise T3V2CandidateError("candidate artifact SHA-256 mismatch")
    if value["judge"].get("commit") != PINNED_JUDGE_COMMIT:
        raise T3V2CandidateError("candidate judge commit mismatch")
    if value["family_contract"].get("lineage") != FAMILY_LINEAGE:
        raise T3V2CandidateError("candidate family lineage mismatch")


__all__ = [
    "CANDIDATE_SCHEMA", "COMPOSITE_SCHEMA", "CoordinatorLock",
    "CompositePolicy", "EXPECTED_FEATURES", "FAMILY_LINEAGE",
    "PRODUCER_SCHEMA", "T3V2CandidateError", "WINDOW_RULE_SCHEMA",
    "build_candidate_artifact", "canonical_sha256", "coordinator_lock_path",
    "load_composite_policy", "validate_candidate_artifact",
    "verify_declared_files",
]
