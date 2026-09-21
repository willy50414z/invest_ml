"""Sealed producer, one-shot judge, verdict package and reconciliation runtime.

Production entry points call this module only after ``t3_v2_execution`` has
published an immutable ready window.  Test seams are explicit callables; they
never weaken the formal request contract or permit a second judge call.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any, Callable, Mapping, Sequence

import numpy as np
import pandas as pd

from invest_ml.adjudicate.portfolio_contract import (
    STATISTIC,
    V2_JUDGE_API,
    V2_JUDGE_SCHEMA,
    V2_MARKET_DATA_SCHEMA,
    V2_NULL_METHOD,
    V2_OFFERED_PAYLOAD_SCHEMA,
    V2_PINNED_JUDGE_COMMIT,
    V2_PORTFOLIO_POLICY,
    V2_REQUEST_SCHEMA,
    basic_strategy_gates,
    canonical_sha256,
    validate_v2_booking_response,
    validate_v2_raw_result,
    validate_v2_request,
)
from invest_ml.feature.build import build_features, default_feature_spec
from invest_ml.feature.enrich import (
    FINANCIAL_LEVEL_SOURCES,
    enrich_panel,
    financial_level_feature_spec,
)
from invest_ml.feature.panel import build_panel
from invest_ml.feature.pit_universe import (
    Tier,
    annual_turnover,
    build_tier_descriptor,
    eligible_symbols,
)
from invest_ml.train.financial_bundle import sha256_file
from invest_ml.train.mvp_run import _frame_digest
from invest_ml.train.t3_v2_candidate import (
    CoordinatorLock,
    EXPECTED_FEATURES,
    REPO_ROOT,
    CompositePolicy,
    load_composite_policy,
)
from invest_ml.train.t3_v2_execution import (
    EXECUTION_ROOT,
    EXPECTED_BOUNDARY,
    EXPECTED_CANDIDATE_SHA256,
    EXPECTED_CUTOVER_SHA256,
    EXPECTED_DECISION_SESSIONS,
    EXPECTED_PRODUCER_COMMIT,
    EXPECTED_RESERVATION_ID,
    EXPECTED_TAIL_SESSIONS,
    SealedExecutionContext,
    T3V2ExecutionError,
    _load_json,
    _payload_sha,
    _publish_once,
    append_future_state,
    canonical_bytes,
    read_future_state,
)
from invest_ml.train.t3_v2_infrastructure import upload_exact_candidate
from invest_ml.train.t3_v2_producer import (
    build_payload_manifest,
    canonical_rows,
    judge_offered_frame,
    payload_sha256,
    produce_offered_scores,
    validate_offered_scores,
)
from invest_ml.train.trial28_financial_eligibility import validate_eligibility_artifact


ELIGIBILITY_PATH = (
    REPO_ROOT / "evidence" / "trial28_financial_eligibility_user_ruling"
    / "eligibility.json"
)
READINESS_PATH = ELIGIBILITY_PATH.with_name("readiness.json")
EXPECTED_ELIGIBILITY_SET_SHA256 = (
    "21fb0429b48325d112ad3a06c71739265a981202a41c5a6ce880043b5928cf6a"
)
EXPECTED_READINESS_FILE_SHA256 = (
    "d59f10349c64b8d87a6af20a23ad52b291f2f98054c720181a01c2c02e3acae0"
)
INCIDENT_SCHEMA = "invest_ml.t3_v2_execution_incident/v1"
OFFERED_ENVELOPE_SCHEMA = "invest_ml.t3_v2_prospective_offered/v1"
VERDICT_MANIFEST_SCHEMA = "invest_ml.t3_v2_verdict_manifest/v1"
CALL_RECEIPT_SCHEMA = "invest_ml.t3_v2_judge_call_receipt/v1"
FORMAL_TARGET = "trial29_prospective_t3_v2"
FORMAL_TIMEFRAME = "447_sessions_plus_20_tail"
PINNED_SOURCE_PATHS = (
    "invest_ml/train/t3_v2_producer.py",
    "invest_ml/train/t3_v2_candidate.py",
    "invest_ml/feature/build.py",
    "invest_ml/feature/enrich.py",
    "invest_ml/feature/pit_universe.py",
)


@dataclass(frozen=True)
class ProspectiveInputs:
    policy: CompositePolicy
    offered: pd.DataFrame
    offered_envelope: Mapping[str, Any]
    panel: pd.DataFrame
    membership: Mapping[int, tuple[str, ...]]
    source_fingerprint: str
    universe_fingerprint: str
    calendar_sha256: str
    decision_sessions: tuple[str, ...]
    data_root: str | Path | None = None


def verify_pinned_source_tree() -> dict[str, str]:
    """Require the causal implementation bytes to match the sealed commit."""
    hashes: dict[str, str] = {}
    for relative in PINNED_SOURCE_PATHS:
        current = REPO_ROOT / relative
        completed = subprocess.run(
            ("git", "show", f"{EXPECTED_PRODUCER_COMMIT}:{relative}"),
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
        )
        if completed.returncode:
            raise T3V2ExecutionError(f"pinned producer source unavailable: {relative}")
        current_bytes = current.read_bytes()
        if current_bytes != completed.stdout:
            raise T3V2ExecutionError(f"pinned producer source drifted: {relative}")
        hashes[relative] = hashlib.sha256(current_bytes).hexdigest()
    return hashes


def load_frozen_eligibility() -> tuple[set[str], dict[str, Any]]:
    if sha256_file(READINESS_PATH) != EXPECTED_READINESS_FILE_SHA256:
        raise T3V2ExecutionError("Trial 28 readiness bytes drifted")
    readiness = _load_json(READINESS_PATH)
    artifact = _load_json(ELIGIBILITY_PATH)
    validate_eligibility_artifact(artifact)
    if (
        readiness.get("decision") != "go"
        or readiness.get("eligibility_set_sha256") != EXPECTED_ELIGIBILITY_SET_SHA256
        or readiness.get("artifacts", {}).get("eligibility_artifact", {}).get("sha256")
        != artifact.get("artifact_sha256")
        or artifact.get("set_sha256") != EXPECTED_ELIGIBILITY_SET_SHA256
    ):
        raise T3V2ExecutionError("Trial 28 frozen eligibility identity mismatch")
    return set(map(str, artifact["retained_symbols"])), artifact


def derive_future_membership(
    years: Sequence[int], *, data_root: str | Path | None = None
) -> tuple[dict[int, tuple[str, ...]], dict[str, Any]]:
    """Extend the sealed PIT liquidity rule; never carry 2023 names forward."""
    years = sorted(set(int(year) for year in years))
    if not years:
        raise T3V2ExecutionError("future membership years are empty")
    retained, eligibility = load_frozen_eligibility()
    source_symbols = eligible_symbols(data_root=data_root, sources=("price", "chip"))
    turnover = annual_turnover(source_symbols, data_root=data_root)
    raw = build_tier_descriptor(
        Tier("mid_small", 151, 450), years, turnover,
        min_bars=60, sources=("price", "chip"),
    )
    membership = {
        int(year): tuple(symbol for symbol in raw["membership"][str(year)] if symbol in retained)
        for year in years
    }
    if any(not names for names in membership.values()):
        raise T3V2ExecutionError("future membership is empty after frozen eligibility")
    identity: dict[str, Any] = {
        "schema": "invest_ml.t3_v2_future_membership/v1",
        "rule": {
            "tier": "mid_small", "rank_lo": 151, "rank_hi": 450,
            "min_bars": 60,
            "ranking_rule": "mean daily price.value over calendar year (year - 1)",
            "sources": ["price", "chip"],
        },
        "raw_descriptor_sha256": raw["members_sha256"],
        "eligibility_set_sha256": eligibility["set_sha256"],
        "membership": {str(year): list(names) for year, names in membership.items()},
    }
    identity["sha256"] = _payload_sha(identity)
    return membership, identity


def _window(materialization: Mapping[str, Any]) -> tuple[str, str, str]:
    if (
        materialization.get("cutover_seal_sha256") != EXPECTED_CUTOVER_SHA256
        or materialization.get("outcome_access_permitted") is not True
        or materialization.get("decision_session_count") != EXPECTED_DECISION_SESSIONS
        or materialization.get("outcome_tail_sessions") != EXPECTED_TAIL_SESSIONS
        or materialization.get("sha256") != _payload_sha(materialization)
    ):
        raise T3V2ExecutionError("window materialization is not ready")
    concrete = materialization.get("concrete_window") or {}
    if concrete.get("complete") is not True:
        raise T3V2ExecutionError("window materialization is incomplete")
    return concrete["start"], concrete["end"], concrete["tail_end"]


def prepare_prospective_inputs(
    materialization: Mapping[str, Any],
    calendar_snapshot: Mapping[str, Any],
    *,
    data_root: str | Path | None = None,
) -> ProspectiveInputs:
    """Build scores causally; this function never imports labels or the judge."""
    verify_pinned_source_tree()
    start, end, tail_end = _window(materialization)
    sessions = [
        value for value in calendar_snapshot["sessions"]
        if start <= value <= tail_end
    ]
    if (
        len(sessions) != EXPECTED_DECISION_SESSIONS + EXPECTED_TAIL_SESSIONS
        or sessions[EXPECTED_DECISION_SESSIONS - 1] != end
        or sessions[-1] != tail_end
    ):
        raise T3V2ExecutionError("calendar does not close over the materialized window")
    decision_sessions = tuple(sessions[:EXPECTED_DECISION_SESSIONS])
    years = sorted({pd.Timestamp(value).year for value in decision_sessions})
    membership, membership_identity = derive_future_membership(years, data_root=data_root)
    members = sorted({symbol for values in membership.values() for symbol in values})
    warmup = (pd.Timestamp(start) - timedelta(days=180)).date().isoformat()
    # Outcome-blind phase stops at the final decision close.  The first entry
    # date and 20-session tail are represented below by date-only schedule
    # metadata; their prices are not opened until outcome_access_started.
    exclusive_end = (pd.Timestamp(end) + timedelta(days=1)).date().isoformat()
    panel = build_panel(
        members, start=warmup, end=exclusive_end,
        require_chip=False, data_root=data_root,
    )
    panel = enrich_panel(
        panel, window=(warmup, exclusive_end), data_root=data_root,
        **FINANCIAL_LEVEL_SOURCES,
    )
    features = build_features(panel, financial_level_feature_spec())
    price = build_features(panel, default_feature_spec())
    if tuple(features.columns) != EXPECTED_FEATURES:
        raise T3V2ExecutionError("prospective feature order differs from Trial 29")
    finite_price = np.isfinite(price.iloc[:, :].to_numpy(dtype=float)).all(axis=1)
    feature_rows = features.loc[finite_price, EXPECTED_FEATURES]
    dates = pd.DatetimeIndex(feature_rows.index.get_level_values("date"))
    allowed = {pd.Timestamp(value, tz="UTC") for value in decision_sessions}
    observed_dates = set(dates[(dates >= pd.Timestamp(start, tz="UTC")) & (dates <= pd.Timestamp(end, tz="UTC"))])
    if not observed_dates <= allowed:
        raise T3V2ExecutionError("feature decision timestamp escaped the sealed calendar")
    source_fingerprint = canonical_sha256({
        "panel": _frame_digest(panel),
        "features": _frame_digest(feature_rows),
        "pinned_sources": verify_pinned_source_tree(),
    })
    universe_fingerprint = membership_identity["sha256"]
    calendar_sha = calendar_snapshot["sha256"]
    policy = load_composite_policy()
    schedule_sessions = sessions[:EXPECTED_DECISION_SESSIONS + 1]
    schedule_index = pd.MultiIndex.from_product(
        [pd.to_datetime(schedule_sessions, utc=True), members],
        names=["date", "symbol"],
    )
    schedule = pd.DataFrame(
        {name: 1.0 for name in ("open", "high", "low", "close")},
        index=schedule_index,
    )
    offered = produce_offered_scores(
        policy, feature_rows, schedule,
        membership=membership,
        decision_start=start,
        decision_end=end,
        feature_sha256=_frame_digest(feature_rows),
        source_sha256=source_fingerprint,
        universe_sha256=universe_fingerprint,
        calendar_sha256=calendar_sha,
    )
    validate_offered_scores(offered)
    if offered.empty:
        raise T3V2ExecutionError("zero_signal")
    base_manifest = build_payload_manifest(
        offered,
        candidate_sha256=EXPECTED_CANDIDATE_SHA256,
        producer_commit=EXPECTED_PRODUCER_COMMIT,
    )
    envelope: dict[str, Any] = {
        "schema": OFFERED_ENVELOPE_SCHEMA,
        "candidate_seal_sha256": EXPECTED_CANDIDATE_SHA256,
        "window_materialization_sha256": materialization["sha256"],
        "producer_commit": EXPECTED_PRODUCER_COMMIT,
        "producer_manifest": base_manifest,
        "decision_sessions": list(decision_sessions),
        "decision_sessions_sha256": canonical_sha256(list(decision_sessions)),
        "source_fingerprint": source_fingerprint,
        "universe_fingerprint": universe_fingerprint,
        "calendar_sha256": calendar_sha,
        "feature_cutoff_rule": "feature_and_PIT_announce_time_lte_decision_time",
        "outcome_fields_present": False,
    }
    envelope["sha256"] = _payload_sha(envelope)
    return ProspectiveInputs(
        policy=policy,
        offered=offered,
        offered_envelope=envelope,
        panel=panel,
        membership=membership,
        source_fingerprint=source_fingerprint,
        universe_fingerprint=universe_fingerprint,
        calendar_sha256=calendar_sha,
        decision_sessions=decision_sessions,
        data_root=data_root,
    )


def materialize_market_frames(
    prepared: ProspectiveInputs, materialization: Mapping[str, Any]
) -> dict[str, pd.DataFrame]:
    """Build the sealed judge universe only after outcome_access_started."""
    start, _end, tail_end = _window(materialization)
    members = sorted({symbol for values in prepared.membership.values() for symbol in values})
    exclusive_end = (pd.Timestamp(tail_end) + timedelta(days=1)).date().isoformat()
    market = build_panel(
        members, start=start, end=exclusive_end,
        require_chip=False, data_root=prepared.data_root,
    )
    member_sets = {year: set(values) for year, values in prepared.membership.items()}
    frames: dict[str, pd.DataFrame] = {}
    for symbol, chunk in market.groupby(level="symbol", sort=True):
        frame = chunk.droplevel("symbol").loc[:, ["open", "high", "low", "close"]].sort_index()
        index = pd.DatetimeIndex(frame.index)
        frame["eligible"] = [str(symbol) in member_sets.get(timestamp.year, set()) for timestamp in index]
        close = pd.to_numeric(frame["close"], errors="coerce").to_numpy(dtype=float)
        frame["tradeable"] = np.isfinite(close) & (close > 0)
        frames[str(symbol)] = frame
    if not frames:
        raise T3V2ExecutionError("source_gap")
    return frames


def build_formal_request(
    prepared: ProspectiveInputs,
    frames: Mapping[str, pd.DataFrame],
) -> tuple[dict[str, Any], pd.DataFrame, dict[str, Any]]:
    from research_workflow_v3.engine.adjudicate_portfolio_v2 import (
        canonical_frame_sha256,
        canonical_market_sha256,
        normalize_market_frames,
        normalize_offered_scores,
    )

    offered = normalize_offered_scores(judge_offered_frame(prepared.offered))
    normalized_frames = normalize_market_frames(frames)
    market_sha = canonical_market_sha256(normalized_frames)
    market_source_fingerprint = canonical_sha256({
        "causal_source_fingerprint": prepared.source_fingerprint,
        "market_data_sha256": market_sha,
    })
    request = {
        "schema": V2_REQUEST_SCHEMA,
        "candidate_seal_sha256": EXPECTED_CANDIDATE_SHA256,
        "offered_payload": {
            "schema": V2_OFFERED_PAYLOAD_SCHEMA,
            "sha256": canonical_frame_sha256(offered, ("decision_time", "symbol", "score")),
            "row_count": len(offered),
        },
        "market_data": {
            "schema": V2_MARKET_DATA_SCHEMA,
            "sha256": market_sha,
            "source_fingerprint": market_source_fingerprint,
            "universe_fingerprint": prepared.universe_fingerprint,
        },
        "portfolio_policy": V2_PORTFOLIO_POLICY,
        "null": {
            "method": V2_NULL_METHOD, "B": 10_000, "seed": 29,
            "alternative": "greater", "statistic": STATISTIC,
        },
        "judge": {
            "api": V2_JUDGE_API, "schema_version": V2_JUDGE_SCHEMA,
            "commit": V2_PINNED_JUDGE_COMMIT,
        },
    }
    validate_v2_request(request)
    market_payload = {
        "schema": V2_MARKET_DATA_SCHEMA,
        "source_fingerprint": market_source_fingerprint,
        "universe_fingerprint": prepared.universe_fingerprint,
        "frames": frames,
    }
    return request, offered, market_payload


def append_incident(
    execution_root: Path,
    *,
    reason: str,
    last_state: str,
    evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    path = execution_root / "incidents.jsonl"
    existing = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    previous = json.loads(existing[-1])["sha256"] if existing else None
    incident: dict[str, Any] = {
        "schema": INCIDENT_SCHEMA,
        "ordinal": len(existing),
        "previous_sha256": previous,
        "reason": reason,
        "last_legal_state": last_state,
        "cutover_seal_sha256": EXPECTED_CUTOVER_SHA256,
        "reservation_id": EXPECTED_RESERVATION_ID,
        "automatic_retry_permitted": False,
        "occurred_at": pd.Timestamp.now(tz="UTC").isoformat(),
        "evidence": dict(evidence or {}),
    }
    incident["sha256"] = _payload_sha(incident)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(canonical_bytes(incident).decode("utf-8") + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return incident


def _package_members(
    request: Mapping[str, Any],
    prepared: ProspectiveInputs,
    raw: Mapping[str, Any],
    materialization: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "request.json": request,
        "offered-envelope.json": prepared.offered_envelope,
        "offered-scores.json": canonical_rows(prepared.offered),
        "market-fingerprints.json": request["market_data"],
        "raw-result.json": raw,
        "trade-ledger.json": raw["evidence"]["trade_ledger"],
        "daily-equity.json": raw["evidence"]["daily_equity"],
        "null-iterations.json": raw["evidence"]["null_iterations"],
        "raw-metrics.json": raw["observed"]["raw_metrics"],
        "window-materialization.json": materialization,
    }


def publish_verdict_package(
    execution_root: Path,
    *,
    request: Mapping[str, Any],
    prepared: ProspectiveInputs,
    raw: Mapping[str, Any],
    materialization: Mapping[str, Any],
) -> tuple[Path, dict[str, Any]]:
    gates = validate_v2_raw_result(raw, request)
    members = _package_members(request, prepared, raw, materialization)
    member_hashes = {
        name: hashlib.sha256(canonical_bytes(value) + b"\n").hexdigest()
        for name, value in members.items()
    }
    manifest: dict[str, Any] = {
        "schema": VERDICT_MANIFEST_SCHEMA,
        "cutover_seal_sha256": EXPECTED_CUTOVER_SHA256,
        "candidate_seal_sha256": EXPECTED_CANDIDATE_SHA256,
        "reservation_id": EXPECTED_RESERVATION_ID,
        "window_materialization_sha256": materialization["sha256"],
        "raw_result_sha256": raw["result_sha256"],
        "members": member_hashes,
        "basic_strategy_gates": gates,
        "basic_strategy_success": all(gates.values()),
        "formal_booking_status": "unbooked",
    }
    manifest["sha256"] = _payload_sha(manifest)
    destination = execution_root / "verdicts" / manifest["sha256"]
    if destination.exists():
        verify_verdict_package(destination)
        if _load_json(destination / "manifest.json") != manifest:
            raise T3V2ExecutionError("existing verdict package differs")
        return destination, manifest
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".verdict-", dir=destination.parent))
    try:
        for name, value in members.items():
            path = staging / name
            path.write_bytes(canonical_bytes(value) + b"\n")
            with path.open("rb") as handle:
                os.fsync(handle.fileno())
        (staging / "manifest.json").write_bytes(canonical_bytes(manifest) + b"\n")
        with (staging / "manifest.json").open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(staging, destination)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    verify_verdict_package(destination)
    return destination, manifest


def verify_verdict_package(root: Path) -> dict[str, Any]:
    manifest = _load_json(root / "manifest.json")
    if manifest.get("schema") != VERDICT_MANIFEST_SCHEMA or manifest.get("sha256") != _payload_sha(manifest):
        raise T3V2ExecutionError("verdict manifest identity mismatch")
    expected = set(manifest.get("members", {})) | {"manifest.json"}
    actual = {path.name for path in root.iterdir() if path.is_file() or path.is_symlink()}
    if actual != expected:
        raise T3V2ExecutionError("verdict package exact-set mismatch")
    for name, digest in manifest["members"].items():
        path = root / name
        if path.is_symlink() or not path.is_file() or sha256_file(path) != digest:
            raise T3V2ExecutionError(f"verdict package hash mismatch: {name}")
    return manifest


def run_formal_once(
    context: SealedExecutionContext,
    prepared: ProspectiveInputs,
    materialization: Mapping[str, Any],
    *,
    execution_root: Path = EXECUTION_ROOT,
    judge: Callable[..., dict[str, Any]] | None = None,
    market_builder: Callable[[ProspectiveInputs, Mapping[str, Any]], Mapping[str, pd.DataFrame]] = materialize_market_frames,
) -> tuple[Path, dict[str, Any]]:
    """Cross the outcome boundary exactly once and durably publish the result."""
    del context  # identity was required to construct and validate the ready root.
    with CoordinatorLock():
        if (execution_root / "incidents.jsonl").exists():
            raise T3V2ExecutionError("execution has a terminal incident")
        events = read_future_state(execution_root / "state.jsonl")
        if not events or events[-1]["state"] != "ready":
            raise T3V2ExecutionError("formal execution requires the unique ready state")
        receipt_path = execution_root / "judge-call-receipt.json"
        if receipt_path.exists():
            raise T3V2ExecutionError("formal judge call was already started")
        offered_hash = payload_sha256(prepared.offered)
        append_future_state(
            execution_root / "state.jsonl", "outcome_access_started",
            {"offered_payload_sha256": offered_hash},
        )
        receipt: dict[str, Any] = {
            "schema": CALL_RECEIPT_SCHEMA,
            "reservation_id": EXPECTED_RESERVATION_ID,
            "cutover_seal_sha256": EXPECTED_CUTOVER_SHA256,
            "offered_payload_sha256": offered_hash,
            "judge_calls_authorized": 1,
            "B": 10_000,
            "seed": 29,
        }
        receipt["sha256"] = _payload_sha(receipt)
        _publish_once(receipt_path, receipt)
        try:
            frames = market_builder(prepared, materialization)
            request, offered, market_payload = build_formal_request(prepared, frames)
            if judge is None:
                from research_workflow_v3.engine.adjudicate_portfolio_v2 import (
                    adjudicate_external_portfolio_v2,
                )
                judge = adjudicate_external_portfolio_v2
            raw = judge(request, offered, market_payload)
            package, manifest = publish_verdict_package(
                execution_root,
                request=request,
                prepared=prepared,
                raw=raw,
                materialization=materialization,
            )
            append_future_state(
                execution_root / "state.jsonl", "adjudicated_unbooked",
                {"verdict_manifest_sha256": manifest["sha256"], "raw_result_sha256": raw["result_sha256"]},
            )
            return package, manifest
        except Exception as exc:
            append_incident(
                execution_root,
                reason="outcome_access_exception",
                last_state="outcome_access_started",
                evidence={"exception_type": type(exc).__name__, "judge_call_receipt_sha256": receipt["sha256"]},
            )
            raise


def reconcile_verdict(
    context: SealedExecutionContext,
    package: Path,
    *,
    client: Any,
    booker: Callable[..., dict[str, Any]],
    execution_root: Path = EXECUTION_ROOT,
) -> dict[str, Any]:
    """Upload/book immutable bytes only; this function has no judge argument."""
    manifest = verify_verdict_package(package)
    raw = _load_json(package / "raw-result.json")
    request = _load_json(package / "request.json")
    if manifest["raw_result_sha256"] != raw["result_sha256"]:
        raise T3V2ExecutionError("verdict manifest/raw result mismatch")
    declared = {
        path.name: sha256_file(path)
        for path in package.iterdir() if path.is_file()
    }
    bucket = context.candidate_remote["bucket"]
    prefix = f"{context.cutover['expected_verdict_namespace']}/{manifest['sha256']}"
    remote = upload_exact_candidate(
        client, bucket=bucket, prefix=prefix, root=package,
        declared_sha256=declared,
    )
    _publish_once(execution_root / "verdict-remote-attestation.json", remote)
    response = booker(
        raw,
        reservation_id=EXPECTED_RESERVATION_ID,
        window_rule_sha256=context.window["rule_identity_sha256"],
        target=FORMAL_TARGET,
        timeframe=FORMAL_TIMEFRAME,
        provenance={
            "cutover_seal_sha256": EXPECTED_CUTOVER_SHA256,
            "verdict_manifest_sha256": manifest["sha256"],
            "remote_attestation_sha256": canonical_sha256(remote),
        },
        spec_id="prospective-t3-v2-execution",
        run_id=manifest["sha256"],
    )
    validate_v2_booking_response(response, raw, request)
    _publish_once(execution_root / "booking-response.json", response)
    state = response["formal"]["booking_status"]
    append_future_state(
        execution_root / "state.jsonl", state,
        {
            "verdict_manifest_sha256": manifest["sha256"],
            "remote_attestation_sha256": canonical_sha256(remote),
            "booking_response_sha256": canonical_sha256(response),
        },
    )
    return response


__all__ = [
    "CALL_RECEIPT_SCHEMA", "FORMAL_TARGET", "FORMAL_TIMEFRAME", "INCIDENT_SCHEMA",
    "OFFERED_ENVELOPE_SCHEMA", "ProspectiveInputs", "VERDICT_MANIFEST_SCHEMA",
    "append_incident", "build_formal_request", "derive_future_membership",
    "load_frozen_eligibility", "materialize_market_frames", "prepare_prospective_inputs",
    "publish_verdict_package", "reconcile_verdict", "run_formal_once",
    "verify_pinned_source_tree", "verify_verdict_package",
]
