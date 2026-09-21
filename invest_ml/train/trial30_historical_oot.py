"""One-shot historical OOT evaluation of the frozen Trial 29 policy.

This driver deliberately is not an ``invest_lab`` adjudication path.  It uses
the already-frozen Trial 29 model bytes and the deterministic MVP portfolio
simulator to answer four economic questions on one later, legacy window.  The
window is known to lack clean historical certification, so every output is
labelled ``historical_oot`` and is ineligible for T3/FDR/promotion claims.

The outcome boundary is mechanical: repeatable preflight may inspect source
metadata, but formal execution appends ``outcome_access_started`` durably
before building features, labels, scores, trades, or returns.  Once that event
exists this trial cannot be executed again, including after a failure.
"""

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
from invest_ml.feature.enrich import (
    FINANCIAL_LEVEL_SOURCES,
    enrich_panel,
    financial_level_feature_spec,
)
from invest_ml.feature.labels import make_labels
from invest_ml.feature.panel import build_panel
from invest_ml.feature.pit_universe import (
    Tier,
    annual_turnover,
    build_tier_descriptor,
    eligible_symbols,
    union_members,
)
from invest_ml.train.financial_bundle import sha256_file
from invest_ml.train.mvp_run import (
    _frame_digest,
    _shift_entries_one_bar,
    _split_by_year,
    eligible_for_full_followup,
)
from invest_ml.train.portfolio import PortfolioResult, simulate
from invest_ml.train.t3_v2_candidate import (
    EXPECTED_FEATURES,
    CompositePolicy,
    canonical_sha256,
    load_composite_policy,
)
from invest_ml.train.t3_v2_preparation import (
    BUNDLE_RELATIVE,
    EXPECTED_BUNDLE_COMMIT,
    EXPECTED_MANIFEST_SHA256,
    EXPECTED_MODEL_FILES,
    EXPECTED_THRESHOLD,
)
from invest_ml.train.trial28_financial_eligibility import (
    validate_eligibility_artifact,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
TRIAL_ID = "financial-levels-trial30-historical-oot"
TRIAL_COUNT = "29 -> 30"
EVALUATION_START = "2024-04-01"
EVALUATION_END = "2026-07-27"
PANEL_WARMUP_START = "2023-10-01"
PANEL_END_EXCLUSIVE = "2026-07-28"
PIT_SOURCE_WARMUP_START = "2022-11-17"
EVALUATION_YEARS = (2024, 2025, 2026)
LABEL = {"horizon": 20, "tp": 0.10, "sl": 0.05}
ENTRY_DELAY = 1
SLOTS = 10
FEE = 0.005
STRESS_FEE = 0.010
DIRECTION = "long"
TIER = Tier("mid_small", 151, 450)
MIN_BARS = 60
MISSING_POLICY = "price_complete_financial_native_nan/v1"
CANDIDATE_SEAL_SHA256 = (
    "0d78e28f514e1a5db597d1033be1f9b64adb2665e50dfbdad1a4b3b64be2dd27"
)
ELIGIBILITY_SET_SHA256 = (
    "21fb0429b48325d112ad3a06c71739265a981202a41c5a6ce880043b5928cf6a"
)
ELIGIBILITY_RELATIVE = Path(
    "evidence/trial28_financial_eligibility_user_ruling/eligibility.json"
)
PROSPECTIVE_RELATIVE = Path("evidence/t3-v2-prospective")
PREREGISTRATION_RELATIVE = Path(
    "notes/mvp-runs/preregistration-trial30-historical-oot.json"
)
PREREGISTRATION_MARKDOWN_RELATIVE = Path(
    "notes/mvp-runs/preregistration-trial30-historical-oot.md"
)
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runs" / "trial30-historical-oot"
TRACKED_EVIDENCE_RELATIVE = Path("evidence/trial30-historical-oot")

PREREGISTRATION_SCHEMA = "invest_ml.trial30_preregistration/v1"
PREFLIGHT_SCHEMA = "invest_ml.trial30_preflight/v1"
MEMBERSHIP_SCHEMA = "invest_ml.trial30_membership/v1"
SOURCE_SCHEMA = "invest_ml.trial30_source_identity/v1"
LEDGER_SCHEMA = "invest_ml.trial30_event/v1"
OFFERED_SCHEMA = "invest_ml.trial30_offered_scores/v1"
PACKAGE_SCHEMA = "invest_ml.trial30_result_package/v1"
RESULT_SCHEMA = "invest_ml.trial30_result/v1"

PREREGISTRATION_KEYS = frozenset(
    {
        "schema", "trial_id", "trial_count", "evaluation_kind", "window",
        "candidate", "features", "universe", "portfolio", "gates",
        "evidence", "execution", "package_exact_set", "self_sha256",
    }
)
PACKAGE_MEMBERS = frozenset(
    {
        "preregistration.json", "source-identity.json", "membership.json",
        "offered-scores.csv", "funnel.json", "trade-ledger.csv",
        "daily-equity.csv", "raw-metrics.json", "gate-evaluation.json",
        "diagnostics.json", "t3-v2-before.json", "t3-v2-after.json",
        "result.json", "manifest.json",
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
        "fit", "fit_predict", "_fit_predict", "adjudicate_external_portfolio",
        "adjudicate_external_portfolio_v2", "book_external_portfolio",
        "reserve_external_portfolio_family", "execute_formal_once",
    }
)


class Trial30Error(RuntimeError):
    """The frozen Trial 30 contract cannot be executed safely."""


def _canonical_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def _payload_sha(value: Mapping[str, Any], *, key: str = "sha256") -> str:
    unsigned = dict(value)
    unsigned.pop(key, None)
    return hashlib.sha256(_canonical_bytes(unsigned)).hexdigest()


def _json_object(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise Trial30Error(f"required regular JSON file missing: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise Trial30Error(f"cannot read JSON object: {path}") from exc
    if not isinstance(value, dict):
        raise Trial30Error(f"JSON root is not an object: {path}")
    return value


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def expected_preregistration() -> dict[str, Any]:
    """Return every closed contract field except the content self-hash."""
    return {
        "schema": PREREGISTRATION_SCHEMA,
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
        "evaluation_kind": "historical_oot",
        "window": {
            "start": EVALUATION_START,
            "end": EVALUATION_END,
            "bounds": "inclusive_decision_dates",
            "warmup_start": PANEL_WARMUP_START,
            "pit_source_warmup_start": PIT_SOURCE_WARMUP_START,
            "panel_end_exclusive": PANEL_END_EXCLUSIVE,
        },
        "candidate": {
            "source_trial_id": "financial-levels-trial29-reproduction",
            "bundle_path": BUNDLE_RELATIVE.as_posix(),
            "bundle_commit": EXPECTED_BUNDLE_COMMIT,
            "bundle_manifest_sha256": EXPECTED_MANIFEST_SHA256,
            "model_files": list(EXPECTED_MODEL_FILES),
            "candidate_seal_sha256": CANDIDATE_SEAL_SHA256,
            "ensemble": "five_model_arithmetic_mean",
            "threshold": EXPECTED_THRESHOLD,
            "refit_permitted": False,
            "threshold_recalculation_permitted": False,
        },
        "features": {
            "order": list(EXPECTED_FEATURES),
            "shift": 1,
            "missing_policy": MISSING_POLICY,
            "financial_pit_rule": "announce_date_lte_decision_time",
            "label_is_model_input": False,
        },
        "universe": {
            "tier": "mid_small",
            "rank_lo": 151,
            "rank_hi": 450,
            "min_bars": MIN_BARS,
            "ranking_rule": "mean daily price.value over calendar year (year - 1)",
            "ranking_sources": ["price", "chip"],
            "eligibility_set_sha256": ELIGIBILITY_SET_SHA256,
            "backfill_permitted": False,
        },
        "portfolio": {
            "direction": DIRECTION,
            "entry_policy": "next_tradeable_bar",
            "entry_delay": ENTRY_DELAY,
            "horizon_sessions": LABEL["horizon"],
            "take_profit": LABEL["tp"],
            "stop_loss": LABEL["sl"],
            "slots": SLOTS,
            "round_trip_fee": FEE,
            "stress_round_trip_fee": STRESS_FEE,
            "full_followup_required": True,
        },
        "gates": {
            "only_decision_inputs": True,
            "win_rate": {"operator": ">", "value": 0.40},
            "expectancy": {"operator": ">", "value": 0.0},
            "net_total_return": {"operator": ">", "value": 0.20},
            "max_drawdown_magnitude": {"operator": "<", "value": 0.30},
        },
        "evidence": {
            "audit_status_at_preregistration": "unverifiable",
            "legacy_window_consumed_after_start": True,
            "not_a_formal_verdict": True,
            "promotion_eligible": False,
            "p_value_computed": False,
            "online_fdr_used": False,
            "prospective_t3_v2_mutation_permitted": False,
        },
        "execution": {
            "formal_run_limit": 1,
            "automatic_retry_permitted_after_outcome_access": False,
            "required_states": [
                "preregistered", "outcome_access_started",
                "completed_pass|completed_fail|execution_failed",
            ],
            "clean_committed_worktree_required": True,
        },
        "package_exact_set": sorted(PACKAGE_MEMBERS),
    }


def validate_preregistration(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    path = repo_root / PREREGISTRATION_RELATIVE
    value = _json_object(path)
    if set(value) != PREREGISTRATION_KEYS:
        raise Trial30Error("Trial 30 preregistration exact-key mismatch")
    expected = expected_preregistration()
    actual_unsigned = dict(value)
    digest = actual_unsigned.pop("self_sha256", None)
    if actual_unsigned != expected:
        raise Trial30Error("Trial 30 preregistration differs from program constants")
    if not isinstance(digest, str) or digest != hashlib.sha256(
        _canonical_bytes(expected)
    ).hexdigest():
        raise Trial30Error("Trial 30 preregistration self hash mismatch")
    return value


def _git(repo_root: Path, *args: str) -> str:
    completed = subprocess.run(
        ("git", *args), cwd=repo_root, capture_output=True, text=True, check=False
    )
    if completed.returncode:
        raise Trial30Error(
            completed.stderr.strip() or f"git {' '.join(args)} failed"
        )
    return completed.stdout.strip()


def _require_clean_committed(repo_root: Path) -> str:
    dirty = _git(repo_root, "status", "--porcelain", "--untracked-files=all")
    if dirty:
        raise Trial30Error("formal preflight requires a clean worktree")
    for relative in (
        PREREGISTRATION_RELATIVE,
        PREREGISTRATION_MARKDOWN_RELATIVE,
        Path("invest_ml/train/trial30_historical_oot.py"),
    ):
        _git(repo_root, "cat-file", "-e", f"HEAD:{relative.as_posix()}")
    return _git(repo_root, "rev-parse", "HEAD")


def verify_no_fit_or_prospective_calls(source_path: Path | None = None) -> dict[str, Any]:
    """AST guard for training, judge booking, and prospective mutation calls."""
    path = source_path or Path(__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = []
            if isinstance(node, ast.ImportFrom):
                names.append(node.module or "")
            else:
                names.extend(alias.name for alias in node.names)
            for name in names:
                if name.startswith(FORBIDDEN_RUNTIME_MODULE_PREFIXES):
                    violations.append(f"forbidden import {name}")
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else (
                func.attr if isinstance(func, ast.Attribute) else ""
            )
            if name in FORBIDDEN_CALL_NAMES:
                violations.append(f"forbidden call {name}")
    if violations:
        raise Trial30Error("; ".join(sorted(set(violations))))
    return {
        "source": path.name,
        "sha256": sha256_file(path),
        "fit_calls": 0,
        "prospective_or_booking_calls": 0,
    }


def _assert_runtime_isolation() -> None:
    import sys

    loaded = sorted(
        name for name in sys.modules
        if name.startswith(FORBIDDEN_RUNTIME_MODULE_PREFIXES)
    )
    if loaded:
        raise Trial30Error(f"prospective mutation runtime loaded: {loaded}")


def _load_eligibility(repo_root: Path) -> tuple[set[str], dict[str, Any]]:
    artifact = _json_object(repo_root / ELIGIBILITY_RELATIVE)
    validate_eligibility_artifact(artifact)
    retained = set(map(str, artifact.get("retained_symbols", [])))
    if artifact.get("set_sha256") != ELIGIBILITY_SET_SHA256 or len(retained) != 861:
        raise Trial30Error("frozen financial eligibility identity mismatch")
    return retained, artifact


def derive_membership(
    *, repo_root: Path = REPO_ROOT, data_root: str | Path | None = None
) -> tuple[dict[int, tuple[str, ...]], dict[str, Any]]:
    retained, _artifact = _load_eligibility(repo_root)
    source_symbols = eligible_symbols(data_root=data_root, sources=("price", "chip"))
    turnover = annual_turnover(source_symbols, data_root=data_root)
    raw = build_tier_descriptor(
        TIER, EVALUATION_YEARS, turnover, min_bars=MIN_BARS,
        sources=("price", "chip"),
    )
    memberships: dict[int, tuple[str, ...]] = {}
    exclusions: dict[str, Any] = {}
    for year in EVALUATION_YEARS:
        raw_names = tuple(map(str, raw["membership"][str(year)]))
        included = tuple(name for name in raw_names if name in retained)
        if not included:
            raise Trial30Error(f"empty {year} membership after eligibility intersection")
        memberships[year] = included
        exclusions[str(year)] = {
            "raw_ranked_count": len(raw_names),
            "included_count": len(included),
            "excluded_not_financially_eligible": sorted(set(raw_names) - retained),
            "replacement_count": 0,
        }
    payload: dict[str, Any] = {
        "schema": MEMBERSHIP_SCHEMA,
        "rule": {
            "tier": TIER.name,
            "rank_lo": TIER.rank_lo,
            "rank_hi": TIER.rank_hi,
            "min_bars": MIN_BARS,
            "ranking_year": "evaluation_year_minus_1",
            "ranking_metric": "mean daily price.value",
            "sources": ["price", "chip"],
            "backfill_permitted": False,
        },
        "raw_descriptor_sha256": raw["members_sha256"],
        "eligibility_set_sha256": ELIGIBILITY_SET_SHA256,
        "membership": {str(y): list(v) for y, v in memberships.items()},
        "exclusions": exclusions,
    }
    payload["sha256"] = _payload_sha(payload)
    return memberships, payload


def _tree_manifest(root: Path) -> dict[str, Any]:
    if root.is_symlink() or not root.is_dir():
        raise Trial30Error(f"required directory missing or symlinked: {root}")
    files: dict[str, Any] = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise Trial30Error(f"symlink forbidden in exact-set: {path}")
        if path.is_file():
            relative = path.relative_to(root).as_posix()
            files[relative] = {"size": path.stat().st_size, "sha256": sha256_file(path)}
    if not files:
        raise Trial30Error(f"exact-set root contains no files: {root}")
    payload = {"root": root.relative_to(REPO_ROOT).as_posix(), "files": files}
    payload["sha256"] = _payload_sha(payload)
    return payload


def _source_metadata(
    memberships: Mapping[int, Sequence[str]],
    *,
    data_root: str | Path | None,
) -> dict[str, Any]:
    """Hash relevant source bytes and validate date/PIT metadata only."""
    from invest_lab.market_data.tw_stock import resolve_data_root

    root = Path(resolve_data_root(data_root)).resolve()
    members = sorted({str(s) for values in memberships.values() for s in values})
    required_sources = ("price", "financial_statements", "financial_ratios")
    optional_sources = ("dividends",)
    files: dict[str, dict[str, Any]] = {}
    missing: dict[str, list[str]] = {source: [] for source in (*required_sources, *optional_sources)}
    calendar_dates: set[str] = set()
    invalid_pit: list[str] = []
    coverage: dict[str, Any] = {}
    for source in (*required_sources, *optional_sources):
        present = 0
        for symbol in members:
            path = root / source / f"{symbol}.feather"
            if path.is_symlink() or not path.is_file():
                missing[source].append(symbol)
                continue
            present += 1
            relative = path.relative_to(root).as_posix()
            files[relative] = {"size": path.stat().st_size, "sha256": sha256_file(path)}
            if source == "price":
                dates = pd.to_datetime(
                    pd.read_feather(path, columns=["date"])["date"], utc=True,
                    errors="coerce",
                )
                for value in dates[
                    (dates >= pd.Timestamp(EVALUATION_START, tz="UTC"))
                    & (dates <= pd.Timestamp(EVALUATION_END, tz="UTC"))
                ]:
                    calendar_dates.add(value.date().isoformat())
            elif source in {"financial_statements", "financial_ratios", "dividends"}:
                raw = pd.read_feather(path, columns=["announce_date"])
                if "announce_date" not in raw.columns:
                    invalid_pit.append(f"{source}/{symbol}:missing_announce_date")
                else:
                    announce = pd.to_datetime(raw["announce_date"], utc=True, errors="coerce")
                    if announce.isna().any():
                        invalid_pit.append(f"{source}/{symbol}:invalid_announce_date")
        coverage[source] = {"present": present, "missing": len(missing[source])}
    required_missing = {
        source: values for source, values in missing.items()
        if source in required_sources and values
    }
    if required_missing:
        raise Trial30Error(f"required source files missing: {required_missing}")
    if invalid_pit:
        raise Trial30Error(f"invalid PIT metadata: {invalid_pit[:10]}")
    if not calendar_dates:
        raise Trial30Error("evaluation calendar metadata is empty")
    calendar = sorted(calendar_dates)
    payload: dict[str, Any] = {
        "schema": SOURCE_SCHEMA,
        "data_root": str(root),
        "window": [EVALUATION_START, EVALUATION_END],
        "members": len(members),
        "coverage": coverage,
        "optional_missing": {k: v for k, v in missing.items() if k in optional_sources and v},
        "files": dict(sorted(files.items())),
        "files_sha256": canonical_sha256(files),
        "pit_rule": "announce_date_lte_decision_time_via_backward_asof_then_feature_shift_1",
        "pit_metadata_valid": True,
        "calendar": {
            "first": calendar[0], "last": calendar[-1], "sessions": len(calendar),
            "sha256": canonical_sha256(calendar),
        },
    }
    payload["sha256"] = _payload_sha(payload)
    return payload


def _policy_identity(policy: CompositePolicy) -> dict[str, Any]:
    if (
        policy.threshold != EXPECTED_THRESHOLD
        or policy.feature_order != EXPECTED_FEATURES
        or policy.model_order != EXPECTED_MODEL_FILES
        or policy.missing_policy != MISSING_POLICY
        or policy.eligibility_set_sha256 != ELIGIBILITY_SET_SHA256
    ):
        raise Trial30Error("loaded policy differs from Trial 30 frozen constants")
    return {
        "root_sha256": policy.root_sha256,
        "bundle_manifest_sha256": policy.bundle_manifest_sha256,
        "model_order": list(policy.model_order),
        "model_sha256": {
            name: policy.file_sha256[name] for name in policy.model_order
        },
        "feature_order": list(policy.feature_order),
        "threshold": policy.threshold,
        "candidate_seal_sha256": CANDIDATE_SEAL_SHA256,
    }


def _verify_candidate_seal(repo_root: Path, policy: CompositePolicy) -> dict[str, Any]:
    seal = _json_object(repo_root / PROSPECTIVE_RELATIVE / "candidate-seal.json")
    unsigned = dict(seal)
    digest = unsigned.pop("sha256", None)
    source_files = seal.get("source_files", {})
    expected_models = {
        f"trial29-bundle/{name}": policy.file_sha256[name]
        for name in policy.model_order
    }
    if (
        digest != CANDIDATE_SEAL_SHA256
        or digest != canonical_sha256(unsigned)
        or seal.get("trial_id") != "financial-levels-trial29-reproduction"
        or seal.get("outcome_accessed") is not False
        or seal.get("refit_performed") is not False
        or source_files.get("trial29-bundle/bundle-manifest.json")
        != EXPECTED_MANIFEST_SHA256
        or any(source_files.get(name) != value for name, value in expected_models.items())
    ):
        raise Trial30Error("prospective candidate seal does not bind the frozen policy")
    return {
        "path": (PROSPECTIVE_RELATIVE / "candidate-seal.json").as_posix(),
        "sha256": digest,
        "file_sha256": sha256_file(repo_root / PROSPECTIVE_RELATIVE / "candidate-seal.json"),
        "source_model_hashes_match": True,
        "outcome_accessed": False,
        "refit_performed": False,
    }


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
        raise Trial30Error("Trial 30 ledger must be a regular file")
    events: list[dict[str, Any]] = []
    previous = None
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise Trial30Error(f"invalid ledger JSON at line {line_no}") from exc
        if not isinstance(event, dict) or event.get("schema") != LEDGER_SCHEMA:
            raise Trial30Error(f"invalid ledger event at line {line_no}")
        if event.get("previous_event_sha256") != previous:
            raise Trial30Error(f"ledger chain break at line {line_no}")
        digest = _payload_sha(event, key="event_sha256")
        if event.get("event_sha256") != digest:
            raise Trial30Error(f"ledger event hash mismatch at line {line_no}")
        previous = digest
        events.append(event)
    states = [event.get("state") for event in events]
    if states:
        if states[0] != "preregistered" or len(states) > 3:
            raise Trial30Error("ledger state sequence is invalid")
        if len(states) >= 2 and states[1] != "outcome_access_started":
            raise Trial30Error("ledger state sequence is invalid")
        if len(states) == 3 and states[2] not in TERMINAL_STATES:
            raise Trial30Error("ledger terminal state is invalid")
    return events


def _append_event(path: Path, state: str, details: Mapping[str, Any]) -> dict[str, Any]:
    events = read_events(path)
    prior = events[-1]["state"] if events else None
    allowed = LEGAL_TRANSITIONS.get(prior)
    valid = state == allowed if isinstance(allowed, str) else state in (allowed or ())
    if not valid:
        raise Trial30Error(f"illegal Trial 30 transition: {prior!r} -> {state!r}")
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
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
    descriptor = os.open(path, flags, 0o644)
    try:
        os.write(descriptor, json.dumps(event, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n")
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return event


def _write_exact(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
            raise Trial30Error(f"existing artifact differs: {path}")
        return
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(path, flags, 0o644)
    try:
        os.write(descriptor, data)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def preflight(
    *,
    repo_root: Path = REPO_ROOT,
    runtime_root: Path = DEFAULT_RUNTIME_ROOT,
    data_root: str | Path | None = None,
    require_clean: bool = True,
) -> dict[str, Any]:
    """Outcome-blind, repeatable readiness report; it does not score rows."""
    repo_root = repo_root.resolve()
    paths = runtime_paths(runtime_root)
    prereg = validate_preregistration(repo_root)
    source_guard = verify_no_fit_or_prospective_calls(repo_root / "invest_ml/train/trial30_historical_oot.py")
    _assert_runtime_isolation()
    events = read_events(paths["ledger"])
    if events:
        raise Trial30Error("Trial 30 already initialized; preflight cannot replace it")
    if paths["package"].exists():
        raise Trial30Error("Trial 30 result package already exists")
    commit = _require_clean_committed(repo_root) if require_clean else _git(repo_root, "rev-parse", "HEAD")
    policy = load_composite_policy(repo_root=repo_root)
    candidate_seal = _verify_candidate_seal(repo_root, policy)
    memberships, membership_identity = derive_membership(
        repo_root=repo_root, data_root=data_root
    )
    source = _source_metadata(memberships, data_root=data_root)
    t3_before = _tree_manifest(repo_root / PROSPECTIVE_RELATIVE)
    report: dict[str, Any] = {
        "schema": PREFLIGHT_SCHEMA,
        "status": "ready",
        "outcome_accessed": False,
        "scores_computed": False,
        "trades_computed": False,
        "returns_computed": False,
        "repo_commit": commit,
        "preregistration_sha256": prereg["self_sha256"],
        "policy": _policy_identity(policy),
        "candidate_seal": candidate_seal,
        "membership": membership_identity,
        "source": source,
        "t3_v2_before": t3_before,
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
        repo_root=repo_root, runtime_root=runtime_root, data_root=data_root,
        require_clean=True,
    )
    paths = runtime_paths(runtime_root)
    _write_exact(paths["preflight"], _canonical_bytes(report))
    _write_exact(paths["t3_before"], _canonical_bytes(report["t3_v2_before"]))
    _append_event(
        paths["ledger"], "preregistered",
        {
            "preflight_sha256": report["sha256"],
            "repo_commit": report["repo_commit"],
            "audit_status_at_preregistration": "unverifiable",
            "outcome_accessed": False,
        },
    )
    return report


class Trial30Lock(AbstractContextManager["Trial30Lock"]):
    """Non-blocking repository-wide lock shared across worktrees."""

    def __init__(self, repo_root: Path = REPO_ROOT) -> None:
        common = Path(_git(repo_root, "rev-parse", "--git-common-dir"))
        if not common.is_absolute():
            common = (repo_root / common).resolve()
        self.path = common / "invest-ml-trial30-historical-oot.lock"
        self._handle = None

    def __enter__(self) -> "Trial30Lock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+", encoding="utf-8", newline="")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            handle.close()
            raise Trial30Error("Trial 30 coordinator is already active") from exc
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


def evaluate_gates(metrics: Mapping[str, Any]) -> dict[str, Any]:
    names = (
        "win_rate", "expectancy", "net_total_return", "max_drawdown_magnitude"
    )
    values: dict[str, float | None] = {}
    for name in names:
        value = metrics.get(name)
        values[name] = float(value) if value is not None and math.isfinite(float(value)) else None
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
        "terminal_state": "completed_pass" if success else "completed_fail",
    }


def _membership_mask(index: pd.MultiIndex, memberships: Mapping[int, Sequence[str]]) -> np.ndarray:
    dates = pd.DatetimeIndex(index.get_level_values("date"))
    symbols = index.get_level_values("symbol").astype(str)
    member_sets = {int(year): set(map(str, names)) for year, names in memberships.items()}
    return np.array(
        [symbol in member_sets.get(date.year, set()) for date, symbol in zip(dates, symbols)],
        dtype=bool,
    )


def _full_followup_mask(entries: pd.DataFrame, closes: pd.DataFrame) -> np.ndarray:
    """Return a writable conjunction mask (pandas may expose read-only arrays)."""
    complete = entries["exit_offset"].notna().to_numpy(dtype=bool, copy=True)
    complete &= eligible_for_full_followup(entries, closes, LABEL["horizon"])
    return complete


def _rank_diagnostics(offered: pd.DataFrame, closes: pd.DataFrame, threshold: float) -> dict[str, Any]:
    if offered.empty:
        return {"daily_spearman": None, "effective_days": 0, "U_offered": None}
    positions = {date: i for i, date in enumerate(pd.DatetimeIndex(closes.index))}
    returns: list[float] = []
    for (date, symbol), row in offered.iterrows():
        pos = positions.get(date)
        offset = int(row["exit_offset"])
        if pos is None or pos + offset >= len(closes.index) or symbol not in closes.columns:
            returns.append(float("nan"))
            continue
        entry = closes.at[date, symbol]
        exit_ = closes.iloc[pos + offset][symbol]
        returns.append(float(exit_ / entry - 1.0) if np.isfinite(entry) and np.isfinite(exit_) and entry > 0 else float("nan"))
    frame = offered.copy()
    frame["outcome"] = returns
    frame = frame[np.isfinite(frame["outcome"].to_numpy(dtype=float))]
    if frame.empty:
        return {"daily_spearman": None, "effective_days": 0, "U_offered": None}
    percentiles = frame.groupby(level="date")["outcome"].rank(pct=True, method="average")
    signaled = frame[frame["score"] >= threshold]
    u = percentiles.reindex(signaled.index).mean() if len(signaled) else np.nan
    daily: list[float] = []
    for _, chunk in signaled.groupby(level="date"):
        if len(chunk) > 1 and chunk["score"].nunique() > 1 and chunk["outcome"].nunique() > 1:
            value = chunk["score"].corr(chunk["outcome"], method="spearman")
            if value is not None and math.isfinite(float(value)):
                daily.append(float(value))
    return {
        "daily_spearman": float(np.mean(daily)) if daily else None,
        "effective_days": len(daily),
        "U_offered": float(u) if math.isfinite(float(u)) else None,
    }


def _prepare_evaluation(
    preflight_report: Mapping[str, Any],
    *,
    repo_root: Path,
    data_root: str | Path | None,
) -> tuple[dict[str, bytes], str]:
    """Read the consumed window, score once, and return package member bytes."""
    policy = load_composite_policy(repo_root=repo_root)
    memberships_raw = preflight_report["membership"]["membership"]
    memberships = {int(year): tuple(names) for year, names in memberships_raw.items()}
    members = sorted({symbol for names in memberships.values() for symbol in names})
    panel = build_panel(
        members, start=PANEL_WARMUP_START, end=PANEL_END_EXCLUSIVE,
        require_chip=False, data_root=data_root,
    )
    if panel.empty:
        raise Trial30Error("source_gap: evaluation panel is empty")
    panel = enrich_panel(
        panel, window=(PIT_SOURCE_WARMUP_START, PANEL_END_EXCLUSIVE),
        data_root=data_root, **FINANCIAL_LEVEL_SOURCES,
    )
    features = build_features(panel, financial_level_feature_spec())
    price_features = build_features(panel, default_feature_spec())
    if tuple(features.columns) != EXPECTED_FEATURES:
        raise Trial30Error("feature_order_drift")
    price_complete = np.isfinite(price_features.to_numpy(dtype=float)).all(axis=1)
    dates = pd.DatetimeIndex(features.index.get_level_values("date"))
    in_window = (
        (dates >= pd.Timestamp(EVALUATION_START, tz="UTC"))
        & (dates <= pd.Timestamp(EVALUATION_END, tz="UTC"))
    )
    scored_features = features.loc[price_complete & in_window, list(EXPECTED_FEATURES)]
    if scored_features.empty:
        raise Trial30Error("source_gap: zero price-complete feature rows")
    scores = policy.score(scored_features)
    if scores.shape != (len(scored_features),) or not np.isfinite(scores).all():
        raise Trial30Error("nonfinite_score")
    labels = make_labels(
        panel, horizon=LABEL["horizon"], tp=LABEL["tp"], sl=LABEL["sl"],
        entry_delay=ENTRY_DELAY,
    )
    offered_decision = pd.DataFrame(
        {"score": scores}, index=scored_features.index
    ).join(labels[["exit_offset"]], how="left")
    threshold_pass = offered_decision[offered_decision["score"] >= policy.threshold]
    shifted_all = _shift_entries_one_bar(offered_decision, panel)
    shifted_signals = _shift_entries_one_bar(threshold_pass, panel)
    shifted_count = len(shifted_signals)
    closes = panel["close"].unstack("symbol")
    close_dates = pd.DatetimeIndex(closes.index)
    closes = closes.loc[
        (close_dates >= pd.Timestamp(EVALUATION_START, tz="UTC"))
        & (close_dates <= pd.Timestamp(EVALUATION_END, tz="UTC"))
    ]
    valid_all = _full_followup_mask(shifted_all, closes)
    full_all = shifted_all[valid_all]
    valid_signals = _full_followup_mask(shifted_signals, closes)
    full_signals = shifted_signals[valid_signals]
    full_count = len(full_signals)
    offered = full_all[_membership_mask(full_all.index, memberships)]
    entries = full_signals[_membership_mask(full_signals.index, memberships)]
    if entries.empty:
        raise Trial30Error("zero_signal")
    result = simulate(entries, closes, slots=SLOTS, fee=FEE)
    stressed = simulate(entries, closes, slots=SLOTS, fee=STRESS_FEE)
    raw_metrics = {
        "win_rate": result.win_rate,
        "expectancy": result.expectancy,
        "net_total_return": result.net_total_return,
        "max_drawdown_magnitude": result.max_drawdown_magnitude,
    }
    gates = evaluate_gates(raw_metrics)
    funnel = {
        "scored": len(offered_decision),
        "threshold_pass": len(threshold_pass),
        "shifted_to_next_tradeable_bar": shifted_count,
        "with_full_20_session_followup": full_count,
        "in_tier_on_open_bar": len(entries),
        "filled": len(result.trades),
    }
    diagnostics = {
        "cannot_change_decision": True,
        "trade_count": len(result.trades),
        "fill_ratio": len(result.trades) / len(entries) if len(entries) else None,
        "cagr": result.cagr,
        "stress_fee": STRESS_FEE,
        "stress_cagr": stressed.cagr,
        "stress_net_total_return": stressed.net_total_return,
        "by_year": _split_by_year(
            entries, closes, slots=SLOTS, fee=FEE, horizon=LABEL["horizon"]
        ),
        "rank": _rank_diagnostics(offered, closes, policy.threshold),
    }
    source_identity = dict(preflight_report["source"])
    source_identity.pop("sha256", None)
    source_identity["evaluated_panel_sha256"] = _frame_digest(panel)
    source_identity["evaluated_features_sha256"] = _frame_digest(scored_features)
    source_identity["labels_are_model_input"] = False
    source_identity["pit_cutoff_enforced_by"] = "backward_asof_announce_date_plus_shift_1"
    source_identity["sha256"] = _payload_sha(source_identity)
    offered_export = offered.reset_index()[["date", "symbol", "score", "exit_offset"]]
    offered_export["date"] = offered_export["date"].map(lambda value: pd.Timestamp(value).isoformat())
    offered_export.insert(0, "schema", OFFERED_SCHEMA)
    offered_export["candidate_seal_sha256"] = CANDIDATE_SEAL_SHA256
    offered_export["source_sha256"] = source_identity["sha256"]
    offered_export["membership_sha256"] = preflight_report["membership"]["sha256"]
    offered_export["calendar_sha256"] = preflight_report["source"]["calendar"]["sha256"]
    trade_rows = [
        {
            **asdict(trade),
            "entry_date": trade.entry_date.isoformat(),
            "exit_date": trade.exit_date.isoformat(),
        }
        for trade in result.trades
    ]
    trade_frame = pd.DataFrame(
        trade_rows,
        columns=["symbol", "entry_date", "exit_date", "gross_return", "net_return", "notional"],
    )
    equity_frame = result.equity.rename_axis("date").reset_index()
    equity_frame["date"] = equity_frame["date"].map(lambda value: pd.Timestamp(value).isoformat())
    result_payload = {
        "schema": RESULT_SCHEMA,
        "trial_id": TRIAL_ID,
        "trial_count": TRIAL_COUNT,
        "evaluation_kind": "historical_oot",
        "window": [EVALUATION_START, EVALUATION_END],
        "terminal_state": gates["terminal_state"],
        "basic_strategy_success": gates["basic_strategy_success"],
        "audit_status_at_preregistration": "unverifiable",
        "legacy_window_consumed": True,
        "not_a_formal_verdict": True,
        "promotion_eligible": False,
        "p_value": None,
        "online_fdr_used": False,
    }
    members_bytes: dict[str, bytes] = {
        "preregistration.json": _canonical_bytes(validate_preregistration(repo_root)),
        "source-identity.json": _canonical_bytes(source_identity),
        "membership.json": _canonical_bytes(preflight_report["membership"]),
        "offered-scores.csv": offered_export.to_csv(index=False, lineterminator="\n").encode("utf-8"),
        "funnel.json": _canonical_bytes(funnel),
        "trade-ledger.csv": trade_frame.to_csv(index=False, lineterminator="\n").encode("utf-8"),
        "daily-equity.csv": equity_frame.to_csv(index=False, lineterminator="\n").encode("utf-8"),
        "raw-metrics.json": _canonical_bytes(raw_metrics),
        "gate-evaluation.json": _canonical_bytes(gates),
        "diagnostics.json": _canonical_bytes(diagnostics),
        "t3-v2-before.json": _canonical_bytes(preflight_report["t3_v2_before"]),
        "result.json": _canonical_bytes(result_payload),
    }
    return members_bytes, gates["terminal_state"]


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _verify_package(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_dir():
        raise Trial30Error("result package is missing or symlinked")
    actual = {p.name for p in path.iterdir() if p.is_file() or p.is_symlink()}
    if actual != PACKAGE_MEMBERS:
        raise Trial30Error(
            f"result package exact-set mismatch: missing={sorted(PACKAGE_MEMBERS-actual)} "
            f"undeclared={sorted(actual-PACKAGE_MEMBERS)}"
        )
    manifest = _json_object(path / "manifest.json")
    if manifest.get("schema") != PACKAGE_SCHEMA or set(manifest.get("files", {})) != PACKAGE_MEMBERS - {"manifest.json"}:
        raise Trial30Error("result package manifest exact-set mismatch")
    for name, identity in manifest["files"].items():
        member = path / name
        if member.is_symlink() or not member.is_file():
            raise Trial30Error(f"package member is not regular: {name}")
        if member.stat().st_size != identity.get("size") or sha256_file(member) != identity.get("sha256"):
            raise Trial30Error(f"package member identity mismatch: {name}")
    expected = _payload_sha(manifest, key="manifest_sha256")
    if manifest.get("manifest_sha256") != expected:
        raise Trial30Error("package manifest self hash mismatch")
    return manifest


def _publish_package(destination: Path, members: Mapping[str, bytes]) -> dict[str, Any]:
    if set(members) != PACKAGE_MEMBERS - {"manifest.json"}:
        raise Trial30Error("staged package member exact-set mismatch")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging: Path | None = Path(
        tempfile.mkdtemp(prefix=".trial30-package-", dir=destination.parent)
    )
    try:
        identities: dict[str, Any] = {}
        for name in sorted(members):
            path = staging / name
            _write_exact(path, members[name])
            identities[name] = {"size": len(members[name]), "sha256": hashlib.sha256(members[name]).hexdigest()}
        manifest: dict[str, Any] = {
            "schema": PACKAGE_SCHEMA,
            "trial_id": TRIAL_ID,
            "closed_exact_set": True,
            "files": identities,
        }
        manifest["manifest_sha256"] = _payload_sha(manifest, key="manifest_sha256")
        _write_exact(staging / "manifest.json", _canonical_bytes(manifest))
        _fsync_directory(staging)
        if destination.exists():
            existing = _verify_package(destination)
            if existing != manifest:
                raise Trial30Error("existing result package differs")
            return existing
        os.rename(staging, destination)
        _fsync_directory(destination.parent)
        staging = None
        return _verify_package(destination)
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging)


def execute_once(
    *,
    repo_root: Path = REPO_ROOT,
    runtime_root: Path = DEFAULT_RUNTIME_ROOT,
    data_root: str | Path | None = None,
) -> dict[str, Any]:
    """Consume Trial 30 once.  There is no retry after the started receipt."""
    repo_root = repo_root.resolve()
    paths = runtime_paths(runtime_root)
    with Trial30Lock(repo_root):
        _require_clean_committed(repo_root)
        _assert_runtime_isolation()
        verify_no_fit_or_prospective_calls(repo_root / "invest_ml/train/trial30_historical_oot.py")
        events = read_events(paths["ledger"])
        if [event["state"] for event in events] != ["preregistered"]:
            raise Trial30Error("formal execute requires exactly one preregistered state")
        report = _json_object(paths["preflight"])
        if report.get("schema") != PREFLIGHT_SCHEMA or report.get("sha256") != _payload_sha(report):
            raise Trial30Error("published preflight identity is invalid")
        if _canonical_bytes(report["t3_v2_before"]) != paths["t3_before"].read_bytes():
            raise Trial30Error("published T3-v2 before manifest drifted")
        receipt = _append_event(
            paths["ledger"], "outcome_access_started",
            {
                "preflight_sha256": report["sha256"],
                "window": [EVALUATION_START, EVALUATION_END],
                "legacy_window_consumed": True,
                "automatic_retry_permitted": False,
            },
        )
        try:
            members, terminal = _prepare_evaluation(
                report, repo_root=repo_root, data_root=data_root
            )
            t3_after = _tree_manifest(repo_root / PROSPECTIVE_RELATIVE)
            members["t3-v2-after.json"] = _canonical_bytes(t3_after)
            if t3_after != report["t3_v2_before"]:
                raise Trial30Error("T3-v2 exact-set changed during Trial 30")
            package_manifest = _publish_package(paths["package"], members)
            terminal_event = _append_event(
                paths["ledger"], terminal,
                {
                    "outcome_access_event_sha256": receipt["event_sha256"],
                    "package_manifest_sha256": package_manifest["manifest_sha256"],
                    "package_path": str(paths["package"]),
                    "t3_v2_byte_identical": True,
                    "automatic_retry_permitted": False,
                },
            )
            return {
                "terminal_event": terminal_event,
                "package_manifest": package_manifest,
                "result": _json_object(paths["package"] / "result.json"),
                "raw_metrics": _json_object(paths["package"] / "raw-metrics.json"),
                "gates": _json_object(paths["package"] / "gate-evaluation.json"),
                "funnel": _json_object(paths["package"] / "funnel.json"),
                "diagnostics": _json_object(paths["package"] / "diagnostics.json"),
            }
        except Exception as exc:
            after: dict[str, Any] | None = None
            identical = False
            try:
                after = _tree_manifest(repo_root / PROSPECTIVE_RELATIVE)
                identical = after == report["t3_v2_before"]
            except Exception:
                pass
            _append_event(
                paths["ledger"], "execution_failed",
                {
                    "outcome_access_event_sha256": receipt["event_sha256"],
                    "reason": f"{type(exc).__name__}: {exc}",
                    "t3_v2_byte_identical": identical,
                    "t3_v2_after_sha256": after.get("sha256") if after else None,
                    "automatic_retry_permitted": False,
                },
            )
            raise


def export_terminal_evidence(
    *,
    repo_root: Path = REPO_ROOT,
    runtime_root: Path = DEFAULT_RUNTIME_ROOT,
) -> Path:
    """Copy terminal evidence byte-for-byte into the tracked evidence tree."""
    paths = runtime_paths(runtime_root)
    events = read_events(paths["ledger"])
    if len(events) != 3 or events[-1]["state"] not in TERMINAL_STATES:
        raise Trial30Error("terminal Trial 30 ledger required before export")
    destination = repo_root.resolve() / TRACKED_EVIDENCE_RELATIVE
    if destination.exists():
        raise Trial30Error("tracked Trial 30 evidence already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging: Path | None = Path(
        tempfile.mkdtemp(prefix=".trial30-export-", dir=destination.parent)
    )
    try:
        _write_exact(staging / "events.jsonl", paths["ledger"].read_bytes())
        _write_exact(staging / "preflight.json", paths["preflight"].read_bytes())
        _write_exact(staging / "t3-v2-before.json", paths["t3_before"].read_bytes())
        if events[-1]["state"] == "execution_failed":
            if paths["package"].exists():
                raise Trial30Error("execution_failed evidence must not invent a result package")
            after = _tree_manifest(repo_root.resolve() / PROSPECTIVE_RELATIVE)
            before = _json_object(paths["t3_before"])
            if after != before:
                raise Trial30Error("T3-v2 exact-set changed before failure evidence export")
            failure = {
                "schema": "invest_ml.trial30_terminal_failure/v1",
                "trial_id": TRIAL_ID,
                "terminal_event_sha256": events[-1]["event_sha256"],
                "reason": events[-1]["details"].get("reason"),
                "legacy_window_consumed": True,
                "automatic_retry_permitted": False,
                "result_package_present": False,
                "raw_metrics_available": False,
                "t3_v2_byte_identical": True,
            }
            failure["sha256"] = _payload_sha(failure)
            _write_exact(staging / "t3-v2-after.json", _canonical_bytes(after))
            _write_exact(staging / "terminal-failure.json", _canonical_bytes(failure))
        else:
            _verify_package(paths["package"])
            shutil.copytree(paths["package"], staging / "result-package")
            _fsync_directory(staging / "result-package")
        _fsync_directory(staging)
        os.rename(staging, destination)
        _fsync_directory(destination.parent)
        staging = None
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging)
    return destination


def status(runtime_root: Path = DEFAULT_RUNTIME_ROOT) -> dict[str, Any]:
    paths = runtime_paths(runtime_root)
    events = read_events(paths["ledger"])
    value = {
        "trial_id": TRIAL_ID,
        "states": [event["state"] for event in events],
        "ready_report_present": paths["preflight"].is_file(),
        "package_present": paths["package"].is_dir(),
        "outcome_accessed": any(event["state"] == "outcome_access_started" for event in events),
        "terminal": events[-1]["state"] if events and events[-1]["state"] in TERMINAL_STATES else None,
    }
    if paths["package"].is_dir():
        value["package_manifest"] = _verify_package(paths["package"])["manifest_sha256"]
    return value


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("preflight", "publish-ready", "execute", "status", "export"))
    parser.add_argument("--data-root")
    parser.add_argument("--runtime-root", type=Path, default=DEFAULT_RUNTIME_ROOT)
    args = parser.parse_args(argv)
    if args.command == "preflight":
        result = preflight(runtime_root=args.runtime_root, data_root=args.data_root)
    elif args.command == "publish-ready":
        result = publish_ready_preflight(runtime_root=args.runtime_root, data_root=args.data_root)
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
    "DEFAULT_RUNTIME_ROOT", "EVALUATION_END", "EVALUATION_START",
    "PACKAGE_MEMBERS", "TRIAL_COUNT", "TRIAL_ID", "Trial30Error",
    "Trial30Lock", "derive_membership", "evaluate_gates", "execute_once",
    "expected_preregistration", "export_terminal_evidence", "preflight",
    "publish_ready_preflight", "read_events", "status",
    "validate_preregistration", "verify_no_fit_or_prospective_calls",
]
