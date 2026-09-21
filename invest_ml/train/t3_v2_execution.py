"""Fail-closed future execution contracts for the sealed prospective T3-v2.

The status and readiness paths in this module are outcome-blind.  They accept
only the already sealed metadata and a date-only official-session snapshot.
No market-data or judge import exists in this first execution layer.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Mapping

from invest_ml.adjudicate.portfolio_contract import (
    V2_JUDGE_API,
    V2_JUDGE_SCHEMA,
    V2_NULL_METHOD,
    V2_PINNED_JUDGE_COMMIT,
)
from invest_ml.train.financial_bundle import sha256_file
from invest_ml.train.t3_v2_candidate import FAMILY_LINEAGE, REPO_ROOT
from invest_ml.train.t3_v2_cutover import (
    HANDOFF_SCHEMA,
    RESEARCH_LINE,
    T3V2CutoverError,
    canonical_bytes,
    canonical_sha256,
    read_state,
)
from invest_ml.train.t3_v2_infrastructure import attest_remote_exact_set


EVIDENCE_ROOT = REPO_ROOT / "evidence" / "t3-v2-prospective"
EXECUTION_ROOT = EVIDENCE_ROOT / "execution"
EXPECTED_CANDIDATE_SHA256 = "0d78e28f514e1a5db597d1033be1f9b64adb2665e50dfbdad1a4b3b64be2dd27"
EXPECTED_CUTOVER_SHA256 = "4eead46fa3180d19b01e44f272433d3213834fed0040a3a992c29e716da80a5d"
EXPECTED_HANDOFF_SHA256 = "b4af665e0ab11a7bdffe09170fe8dcbfdbaf841ebf055408fc12826506b4cace"
EXPECTED_RESERVATION_ID = "extpf::trial29::prospective-t3-v2::r1"
EXPECTED_SERIAL = 1
EXPECTED_BOUNDARY = "2026-10-21"
EXPECTED_DECISION_SESSIONS = 447
EXPECTED_TAIL_SESSIONS = 20
EXPECTED_PRODUCER_COMMIT = "a681873086968c3404a222ab9412b9f30b54aed7"

CALENDAR_SCHEMA = "TWSE_official_sessions/v1"
MATERIALIZATION_SCHEMA = "invest_ml.t3_v2_window_materialization/v1"
FUTURE_STATE_SCHEMA = "invest_ml.t3_v2_future_execution_state/v1"
CALENDAR_SOURCE_KEYS = {"provider", "kind", "uri", "retrieved_at", "raw_sha256"}
FUTURE_STATES = (
    "ready", "outcome_access_started", "adjudicated_unbooked",
    "booked_pass", "booked_fail",
)


class T3V2ExecutionError(RuntimeError):
    """The sealed future execution cannot proceed safely."""


@dataclass(frozen=True)
class SealedExecutionContext:
    candidate: Mapping[str, Any]
    candidate_remote: Mapping[str, Any]
    cutover: Mapping[str, Any]
    cutover_remote: Mapping[str, Any]
    handoff: Mapping[str, Any]
    reservation: Mapping[str, Any]
    window: Mapping[str, Any]
    preparation_head_sha256: str


def _load_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise T3V2ExecutionError(f"required regular JSON is missing: {path.name}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise T3V2ExecutionError(f"invalid JSON artifact: {path.name}") from exc
    if not isinstance(value, dict):
        raise T3V2ExecutionError(f"JSON artifact is not an object: {path.name}")
    return value


def _payload_sha(value: Mapping[str, Any]) -> str:
    unsigned = dict(value)
    unsigned.pop("sha256", None)
    return canonical_sha256(unsigned)


def _require_sha(value: Any, label: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise T3V2ExecutionError(f"{label} is not a lowercase SHA-256")
    return value


def _verify_self_hash(value: Mapping[str, Any], label: str) -> None:
    digest = _require_sha(value.get("sha256"), f"{label}.sha256")
    if digest != _payload_sha(value):
        raise T3V2ExecutionError(f"{label} self-hash mismatch")


def _validate_remote_attestation(value: Mapping[str, Any], label: str) -> None:
    expected = {
        "schema", "bucket", "prefix", "object_count", "objects",
        "exact_set", "read_back_verified",
    }
    if set(value) != expected:
        raise T3V2ExecutionError(f"{label} attestation keys mismatch")
    if (
        value["schema"] != "invest_ml.t3_v2_remote_attestation/v1"
        or value["exact_set"] is not True
        or value["read_back_verified"] is not True
        or not isinstance(value["objects"], list)
        or value["object_count"] != len(value["objects"])
    ):
        raise T3V2ExecutionError(f"{label} attestation identity mismatch")
    paths: set[str] = set()
    for item in value["objects"]:
        if not isinstance(item, Mapping) or set(item) != {"key", "path", "sha256", "size"}:
            raise T3V2ExecutionError(f"{label} attestation object is invalid")
        path = item["path"]
        if (
            not isinstance(path, str)
            or path in paths
            or item["key"] != f"{value['prefix'].rstrip('/')}/{path}"
            or isinstance(item["size"], bool)
            or not isinstance(item["size"], int)
            or item["size"] < 0
        ):
            raise T3V2ExecutionError(f"{label} attestation exact-set is invalid")
        _require_sha(item["sha256"], f"{label}.{path}")
        paths.add(path)


def load_sealed_context(root: Path = EVIDENCE_ROOT) -> SealedExecutionContext:
    """Load and verify every local root of trust without touching outcomes."""
    candidate = _load_json(root / "candidate-seal.json")
    candidate_remote = _load_json(root / "candidate-remote-attestation.json")
    cutover = _load_json(root / "cutover-seal.json")
    cutover_remote = _load_json(root / "cutover-remote-attestation.json")
    handoff = _load_json(root / "future-handoff.json")
    reservation = _load_json(root / "reservation.json")
    window = _load_json(root / "window.json")
    for value, label in (
        (candidate, "candidate"), (cutover, "cutover"),
        (handoff, "handoff"), (window, "window"),
    ):
        _verify_self_hash(value, label)
    _validate_remote_attestation(candidate_remote, "candidate remote")
    _validate_remote_attestation(cutover_remote, "cutover remote")

    if candidate["sha256"] != EXPECTED_CANDIDATE_SHA256:
        raise T3V2ExecutionError("candidate identity mismatch")
    if cutover["sha256"] != EXPECTED_CUTOVER_SHA256:
        raise T3V2ExecutionError("cutover identity mismatch")
    if handoff["sha256"] != EXPECTED_HANDOFF_SHA256:
        raise T3V2ExecutionError("future handoff identity mismatch")
    if (
        cutover.get("candidate_sha256") != candidate["sha256"]
        or cutover.get("candidate_remote_attestation_sha256")
        != canonical_sha256(candidate_remote)
        or cutover.get("reservation") != reservation
        or cutover.get("window_rule") != window
        or cutover.get("producer_commit") != EXPECTED_PRODUCER_COMMIT
        or cutover.get("judge_commit") != V2_PINNED_JUDGE_COMMIT
        or cutover.get("prospective_outcome_accessed") is not False
    ):
        raise T3V2ExecutionError("cutover bindings mismatch")
    expected_reservation = {
        "reservation_id": EXPECTED_RESERVATION_ID,
        "serial": EXPECTED_SERIAL,
        "lineage": FAMILY_LINEAGE,
        "research_line": RESEARCH_LINE,
        "candidate_seal_sha256": EXPECTED_CANDIDATE_SHA256,
        "window_rule_sha256": window["rule_identity_sha256"],
        "status": "reserved",
    }
    if any(reservation.get(key) != expected for key, expected in expected_reservation.items()):
        raise T3V2ExecutionError("reservation identity mismatch")
    if reservation.get("judge") != {
        "api": V2_JUDGE_API,
        "schema_version": V2_JUDGE_SCHEMA,
        "commit": V2_PINNED_JUDGE_COMMIT,
    }:
        raise T3V2ExecutionError("reservation judge identity mismatch")
    if (
        handoff.get("schema") != HANDOFF_SCHEMA
        or handoff.get("cutover_seal_sha256") != EXPECTED_CUTOVER_SHA256
        or handoff.get("judge_calls") != 1
        or handoff.get("null") != {
            "method": V2_NULL_METHOD,
            "B": 10_000,
            "seed": 29,
            "alternative": "greater",
            "statistic": "net_total_return",
        }
        or handoff.get("reconciliation", {}).get("judge_rerun_permitted") is not False
    ):
        raise T3V2ExecutionError("future handoff contract mismatch")
    concrete = window.get("concrete_window") or {}
    if (
        window.get("start_boundary") != EXPECTED_BOUNDARY
        or window.get("decision_session_count") != EXPECTED_DECISION_SESSIONS
        or window.get("outcome_tail_sessions") != EXPECTED_TAIL_SESSIONS
        or concrete != {"start": None, "end": None, "tail_end": None, "complete": False}
        or window.get("outcome_access_permitted") is not False
    ):
        raise T3V2ExecutionError("sealed prospective window mismatch")
    events = read_state(root / "state.jsonl")
    if (
        not events
        or events[-1].get("state") != "waiting_for_future_holdout"
        or events[-1].get("prospective_outcome_accessed") is not False
        or events[-1].get("evidence", {}).get("cutover_seal_sha256")
        != EXPECTED_CUTOVER_SHA256
    ):
        raise T3V2ExecutionError("preparation ledger is not at the sealed waiting state")
    return SealedExecutionContext(
        candidate=candidate,
        candidate_remote=candidate_remote,
        cutover=cutover,
        cutover_remote=cutover_remote,
        handoff=handoff,
        reservation=reservation,
        window=window,
        preparation_head_sha256=events[-1]["sha256"],
    )


def attest_sealed_remote(client: Any, context: SealedExecutionContext) -> dict[str, Any]:
    """Read back both immutable namespaces without returning credentials."""
    reports: dict[str, Any] = {}
    for label, attestation in (
        ("candidate", context.candidate_remote),
        ("cutover", context.cutover_remote),
    ):
        declared = {
            item["path"]: {"sha256": item["sha256"], "size": item["size"]}
            for item in attestation["objects"]
        }
        report = attest_remote_exact_set(
            client,
            bucket=attestation["bucket"],
            prefix=attestation["prefix"],
            declared=declared,
        )
        reports[label] = {
            "bucket": report["bucket"],
            "prefix": report["prefix"],
            "object_count": report["object_count"],
            "exact_set": report["exact_set"],
            "read_back_verified": report["read_back_verified"],
            "objects": report["objects"],
        }
    return {"status": "ready", "credentials_redacted": True, "reports": reports}


def reconcile_registry(adapter: Any, context: SealedExecutionContext) -> dict[str, Any]:
    """Read the one reserved row and reject aliases or denominator drift."""
    config = adapter.load_registry_db_config()
    if config is None:
        raise T3V2ExecutionError("registry environment is unavailable")
    conn = adapter.connect(config)
    try:
        row = adapter.fetch_external_portfolio_reservation(
            conn, reservation_id=EXPECTED_RESERVATION_ID, for_update=False
        )
        aliases = adapter.fetch_external_portfolio_reservations_by_base_lineage(
            conn,
            base_research_lineage=context.reservation["base_research_lineage"],
            for_update=False,
        )
        denominator = adapter.line_denominator(conn, RESEARCH_LINE)
    finally:
        rollback = getattr(conn, "rollback", None)
        close = getattr(conn, "close", None)
        if callable(rollback):
            rollback()
        if callable(close):
            close()
    if row is None:
        raise T3V2ExecutionError("sealed reservation is missing")
    expected_flat = {
        "reservation_id": EXPECTED_RESERVATION_ID,
        "lineage": FAMILY_LINEAGE,
        "research_line": RESEARCH_LINE,
        "serial": EXPECTED_SERIAL,
        "candidate_seal_sha256": EXPECTED_CANDIDATE_SHA256,
        "window_rule_sha256": context.reservation["window_rule_sha256"],
        "base_research_lineage": context.reservation["base_research_lineage"],
        "judge_api": V2_JUDGE_API,
        "judge_schema": V2_JUDGE_SCHEMA,
        "judge_commit": V2_PINNED_JUDGE_COMMIT,
        "prior_exact_set": context.reservation["prior_exact_set"],
        "prior_exact_set_sha256": context.reservation["prior_exact_set_sha256"],
        "status": "reserved",
    }
    if any(row.get(key) != value for key, value in expected_flat.items()):
        raise T3V2ExecutionError("registry reservation drifted")
    if len(aliases) != 1 or aliases[0].get("reservation_id") != EXPECTED_RESERVATION_ID:
        raise T3V2ExecutionError("base lineage has a second reservation")
    exact_keys = (
        "batch_id", "candidate_id", "ordinal", "p_value", "fdr_reject",
        "verdict", "family_size",
    )
    exact_set = [{key: item[key] for key in exact_keys} for item in denominator]
    if (
        exact_set != context.reservation["prior_exact_set"]
        or canonical_sha256(exact_set) != context.reservation["prior_exact_set_sha256"]
    ):
        raise T3V2ExecutionError("registry denominator drifted")
    return {
        "status": "ready",
        "reservation_id": EXPECTED_RESERVATION_ID,
        "serial": EXPECTED_SERIAL,
        "denominator_rows": len(exact_set),
        "connection_details_redacted": True,
    }


def load_calendar_snapshot(path: Path) -> dict[str, Any]:
    """Validate a date-only, official exchange-session snapshot."""
    value = _load_json(path)
    if set(value) != {"schema", "source", "sessions", "sha256"}:
        raise T3V2ExecutionError("calendar snapshot keys mismatch")
    if value["schema"] != CALENDAR_SCHEMA:
        raise T3V2ExecutionError("calendar source contract mismatch")
    source = value["source"]
    if not isinstance(source, Mapping) or set(source) != CALENDAR_SOURCE_KEYS:
        raise T3V2ExecutionError("calendar source metadata mismatch")
    if (
        source["provider"] != "TWSE"
        or source["kind"] != "official_exchange_sessions"
        or not isinstance(source["uri"], str)
        or not source["uri"].startswith("https://")
        or not isinstance(source["retrieved_at"], str)
    ):
        raise T3V2ExecutionError("calendar is not an official TWSE date-only source")
    _require_sha(source["raw_sha256"], "calendar.source.raw_sha256")
    try:
        retrieved = datetime.fromisoformat(source["retrieved_at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise T3V2ExecutionError("calendar retrieved_at is invalid") from exc
    if retrieved.tzinfo is None:
        raise T3V2ExecutionError("calendar retrieved_at must include timezone")
    sessions = value["sessions"]
    if not isinstance(sessions, list) or not sessions:
        raise T3V2ExecutionError("calendar sessions must be a non-empty list")
    parsed: list[str] = []
    for session in sessions:
        if not isinstance(session, str):
            raise T3V2ExecutionError("calendar contains a non-date value")
        try:
            normalized = date.fromisoformat(session).isoformat()
        except ValueError as exc:
            raise T3V2ExecutionError("calendar contains an invalid ISO date") from exc
        if normalized != session:
            raise T3V2ExecutionError("calendar date is not canonical ISO format")
        parsed.append(session)
    if parsed != sorted(set(parsed)):
        raise T3V2ExecutionError("calendar dates must be sorted and unique")
    _verify_self_hash(value, "calendar snapshot")
    return value


def build_calendar_snapshot(
    sessions: list[str], *, uri: str, retrieved_at: str, raw_sha256: str
) -> dict[str, Any]:
    """Build and validate an official date-only snapshot from separately fetched bytes."""
    value: dict[str, Any] = {
        "schema": CALENDAR_SCHEMA,
        "source": {
            "provider": "TWSE",
            "kind": "official_exchange_sessions",
            "uri": uri,
            "retrieved_at": retrieved_at,
            "raw_sha256": raw_sha256,
        },
        "sessions": sessions,
    }
    value["sha256"] = _payload_sha(value)
    with tempfile.TemporaryDirectory(prefix="t3-v2-calendar-check-") as temp:
        probe = Path(temp) / "calendar.json"
        probe.write_bytes(canonical_bytes(value) + b"\n")
        return load_calendar_snapshot(probe)


def materialize_window(
    context: SealedExecutionContext, calendar_snapshot: Mapping[str, Any]
) -> dict[str, Any]:
    if calendar_snapshot.get("schema") != CALENDAR_SCHEMA:
        raise T3V2ExecutionError("calendar snapshot was not validated")
    sessions = [value for value in calendar_snapshot["sessions"] if value >= EXPECTED_BOUNDARY]
    required = EXPECTED_DECISION_SESSIONS + EXPECTED_TAIL_SESSIONS
    concrete = {
        "start": sessions[0] if sessions else None,
        "end": sessions[EXPECTED_DECISION_SESSIONS - 1]
        if len(sessions) >= EXPECTED_DECISION_SESSIONS else None,
        "tail_end": sessions[required - 1] if len(sessions) >= required else None,
        "complete": len(sessions) >= required,
    }
    value: dict[str, Any] = {
        "schema": MATERIALIZATION_SCHEMA,
        "cutover_seal_sha256": EXPECTED_CUTOVER_SHA256,
        "window_rule_sha256": context.window["rule_identity_sha256"],
        "calendar_snapshot_sha256": calendar_snapshot["sha256"],
        "calendar_normalized_sha256": canonical_sha256(calendar_snapshot["sessions"]),
        "calendar_coverage": {
            "first": calendar_snapshot["sessions"][0],
            "last": calendar_snapshot["sessions"][-1],
            "count": len(calendar_snapshot["sessions"]),
            "sessions_at_or_after_boundary": len(sessions),
        },
        "start_boundary": EXPECTED_BOUNDARY,
        "decision_session_count": EXPECTED_DECISION_SESSIONS,
        "outcome_tail_sessions": EXPECTED_TAIL_SESSIONS,
        "concrete_window": concrete,
        "outcome_access_permitted": concrete["complete"],
    }
    value["sha256"] = _payload_sha(value)
    return value


def _future_event_sha(value: Mapping[str, Any]) -> str:
    return _payload_sha(value)


def read_future_state(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    if path.is_symlink() or not path.is_file():
        raise T3V2ExecutionError("future state ledger is not a regular file")
    events: list[dict[str, Any]] = []
    previous: str | None = None
    for ordinal, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
        if not line:
            raise T3V2ExecutionError("future state ledger contains a blank record")
        event = json.loads(line)
        if (
            not isinstance(event, dict)
            or event.get("schema") != FUTURE_STATE_SCHEMA
            or event.get("ordinal") != ordinal
            or event.get("previous_sha256") != previous
            or event.get("sha256") != _future_event_sha(event)
        ):
            raise T3V2ExecutionError("future state ledger chain mismatch")
        events.append(event)
        previous = event["sha256"]
    return events


def append_future_state(
    path: Path,
    state: str,
    evidence: Mapping[str, Any],
    *,
    occurred_at: str | None = None,
) -> dict[str, Any]:
    events = read_future_state(path)
    current = events[-1]["state"] if events else None
    if current == state:
        if events[-1]["evidence"] == dict(evidence):
            return events[-1]
        raise T3V2ExecutionError("future state reconciliation hash mismatch")
    if state not in FUTURE_STATES:
        raise T3V2ExecutionError("unknown future state")
    transitions = {
        None: {"ready"},
        "ready": {"outcome_access_started"},
        "outcome_access_started": {"adjudicated_unbooked"},
        "adjudicated_unbooked": {"booked_pass", "booked_fail"},
        "booked_pass": set(),
        "booked_fail": set(),
    }
    valid = state in transitions.get(current, set())
    if not valid:
        raise T3V2ExecutionError("illegal future state transition")
    event: dict[str, Any] = {
        "schema": FUTURE_STATE_SCHEMA,
        "ordinal": len(events),
        "state": state,
        "previous_sha256": events[-1]["sha256"] if events else None,
        "occurred_at": occurred_at or datetime.now(timezone.utc).isoformat(),
        "cutover_seal_sha256": EXPECTED_CUTOVER_SHA256,
        "reservation_id": EXPECTED_RESERVATION_ID,
        "evidence": dict(evidence),
    }
    event["sha256"] = _future_event_sha(event)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(canonical_bytes(event).decode("utf-8") + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return event


def _publish_once(path: Path, value: Mapping[str, Any]) -> None:
    payload = canonical_bytes(value) + b"\n"
    if path.exists():
        if path.is_symlink() or path.read_bytes() != payload:
            raise T3V2ExecutionError(f"refusing to overwrite different {path.name}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
        temporary = Path(handle.name)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def publish_ready(
    context: SealedExecutionContext,
    calendar_snapshot: Mapping[str, Any],
    *,
    execution_root: Path = EXECUTION_ROOT,
) -> dict[str, Any]:
    materialization = materialize_window(context, calendar_snapshot)
    if materialization["outcome_access_permitted"] is not True:
        raise T3V2ExecutionError("future decision window and tail are incomplete")
    _publish_once(execution_root / "calendar-snapshot.json", calendar_snapshot)
    _publish_once(execution_root / "window-materialization.json", materialization)
    append_future_state(
        execution_root / "state.jsonl",
        "ready",
        {
            "preparation_head_sha256": context.preparation_head_sha256,
            "window_materialization_sha256": materialization["sha256"],
            "calendar_snapshot_sha256": calendar_snapshot["sha256"],
        },
    )
    return materialization


def readiness_status(
    *,
    root: Path = EVIDENCE_ROOT,
    calendar_path: Path | None = None,
) -> dict[str, Any]:
    context = load_sealed_context(root)
    result: dict[str, Any] = {
        "status": "waiting_for_future_holdout",
        "cutover_seal_sha256": EXPECTED_CUTOVER_SHA256,
        "reservation_id": EXPECTED_RESERVATION_ID,
        "start_boundary": EXPECTED_BOUNDARY,
        "decision_session_count": EXPECTED_DECISION_SESSIONS,
        "outcome_tail_sessions": EXPECTED_TAIL_SESSIONS,
        "outcome_access_permitted": False,
        "prospective_outcome_accessed": False,
    }
    if calendar_path is None:
        result["reason"] = "official_calendar_snapshot_missing"
        return result
    snapshot = load_calendar_snapshot(calendar_path)
    materialization = materialize_window(context, snapshot)
    result.update({
        "calendar_snapshot_sha256": snapshot["sha256"],
        "sessions_at_or_after_boundary": materialization["calendar_coverage"]["sessions_at_or_after_boundary"],
        "concrete_window": materialization["concrete_window"],
        "outcome_access_permitted": materialization["outcome_access_permitted"],
        "status": "ready" if materialization["outcome_access_permitted"] else "waiting_for_future_holdout",
        "reason": None if materialization["outcome_access_permitted"] else "decision_window_and_tail_incomplete",
    })
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Outcome-blind prospective T3-v2 readiness")
    parser.add_argument("command", choices=("status", "preflight", "execute", "reconcile"))
    parser.add_argument("--calendar", type=Path)
    parser.add_argument("--publish-ready", action="store_true")
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--package", type=Path)
    parser.add_argument(
        "--invest-lab-root", type=Path, default=Path("/home/willy/code/invest_lab")
    )
    args = parser.parse_args(argv)
    if args.command in {"execute", "reconcile"}:
        events = read_future_state(EXECUTION_ROOT / "state.jsonl")
        if not events:
            parser.error(
                "formal execution is not ready: no committed future ready state; "
                "no outcome source was opened"
            )
        source = (args.invest_lab_root / "langgraph" / "src").resolve()
        if not source.is_dir():
            parser.error("sealed invest_lab runtime source is unavailable")
        if str(source) not in sys.path:
            sys.path.insert(0, str(source))
        from invest_ml.train.t3_v2_execution_runtime import (
            prepare_prospective_inputs,
            reconcile_verdict,
            run_formal_once,
        )

        context = load_sealed_context()
        if args.command == "execute":
            if events[-1]["state"] != "ready":
                parser.error("formal judge has already started; use reconcile only")
            if (EXECUTION_ROOT / "incidents.jsonl").exists():
                parser.error("execution already has a terminal incident; retry is prohibited")
            materialization = _load_json(EXECUTION_ROOT / "window-materialization.json")
            snapshot = _load_json(EXECUTION_ROOT / "calendar-snapshot.json")
            try:
                prepared = prepare_prospective_inputs(
                    materialization, snapshot, data_root=args.data_root
                )
            except Exception as exc:
                from invest_ml.train.t3_v2_execution_runtime import append_incident

                message = str(exc)
                reason = message if message in {
                    "zero_signal", "source_gap", "pit_gap",
                } else "producer_identity_mismatch"
                append_incident(
                    EXECUTION_ROOT,
                    reason=reason,
                    last_state="ready",
                    evidence={"exception_type": type(exc).__name__},
                )
                raise
            package, manifest = run_formal_once(
                context, prepared, materialization, execution_root=EXECUTION_ROOT
            )
            print(json.dumps({
                "status": "adjudicated_unbooked",
                "package": str(package),
                "verdict_manifest_sha256": manifest["sha256"],
            }, ensure_ascii=False, indent=2, sort_keys=True))
            return 0
        if events[-1]["state"] not in {
            "adjudicated_unbooked", "booked_pass", "booked_fail",
        }:
            parser.error("reconcile requires an immutable adjudicated package")
        package = args.package
        if package is None:
            candidates = sorted((EXECUTION_ROOT / "verdicts").glob("*"))
            if len(candidates) != 1:
                parser.error("reconcile requires --package when exact package is ambiguous")
            package = candidates[0]
        from invest_ml.train.t3_v2_infrastructure import build_minio_client
        from research_workflow_v3.external_portfolio_ledger import book_external_portfolio

        client, _bucket = build_minio_client()
        response = reconcile_verdict(
            context, package, client=client,
            booker=book_external_portfolio, execution_root=EXECUTION_ROOT,
        )
        print(json.dumps(response, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    status = readiness_status(calendar_path=args.calendar)
    if args.publish_ready:
        if args.command != "preflight" or args.calendar is None:
            parser.error("--publish-ready requires preflight and an official calendar snapshot")
        context = load_sealed_context()
        source = (args.invest_lab_root / "langgraph" / "src").resolve()
        if not source.is_dir():
            parser.error("sealed invest_lab runtime source is unavailable")
        if str(source) not in sys.path:
            sys.path.insert(0, str(source))
        from invest_ml.train.t3_v2_infrastructure import build_minio_client
        from research_workflow_v3 import registry_db

        client, _bucket = build_minio_client()
        attest_sealed_remote(client, context)
        reconcile_registry(registry_db, context)
        snapshot = load_calendar_snapshot(args.calendar)
        materialization = publish_ready(context, snapshot)
        status["window_materialization_sha256"] = materialization["sha256"]
    print(json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if status["status"] == "ready" else 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = [
    "CALENDAR_SCHEMA", "EVIDENCE_ROOT", "EXECUTION_ROOT",
    "EXPECTED_CANDIDATE_SHA256", "EXPECTED_CUTOVER_SHA256",
    "EXPECTED_DECISION_SESSIONS", "EXPECTED_HANDOFF_SHA256",
    "EXPECTED_RESERVATION_ID", "EXPECTED_TAIL_SESSIONS", "FUTURE_STATE_SCHEMA",
    "MATERIALIZATION_SCHEMA", "SealedExecutionContext", "T3V2ExecutionError",
    "append_future_state", "attest_sealed_remote", "build_calendar_snapshot",
    "load_calendar_snapshot", "load_sealed_context", "materialize_window",
    "publish_ready", "read_future_state", "readiness_status", "reconcile_registry",
]
