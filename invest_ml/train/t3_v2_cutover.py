"""Single-writer cutover and future-execution contract for prospective T3-v2.

This module prepares immutable inputs only.  It has no code path that loads a
prospective realised outcome or invokes the formal portfolio judge.
"""

from __future__ import annotations

import argparse
import calendar as month_calendar
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any, Iterable, Mapping

from invest_ml.adjudicate.portfolio_contract import (
    BASE_RESEARCH_LINEAGE,
    STATISTIC,
    V2_JUDGE_API,
    V2_JUDGE_SCHEMA,
    V2_NULL_METHOD,
    V2_PINNED_JUDGE_COMMIT,
)
from invest_ml.train.financial_bundle import sha256_file
from invest_ml.train.t3_v2_candidate import BUNDLE_RELATIVE, FAMILY_LINEAGE, REPO_ROOT


STATE_SCHEMA = "invest_ml.t3_v2_preparation_state/v1"
WINDOW_SCHEMA = "invest_ml.t3_v2_prospective_window/v1"
CANDIDATE_SEAL_SCHEMA = "invest_ml.t3_v2_pre_holdout_candidate/v1"
CUTOVER_SEAL_SCHEMA = "invest_ml.t3_v2_cutover_seal/v1"
HANDOFF_SCHEMA = "invest_ml.t3_v2_future_execution_handoff/v1"
FUTURE_EVENT_SCHEMA = "invest_ml.t3_v2_future_execution_state/v1"
RESEARCH_LINE = "extpf::trial29::prospective-t3-v2"
PREPARATION_STATES = (
    "draft",
    "dependency_ready",
    "parity_passed",
    "infrastructure_ready",
    "family_reserved",
    "sealed",
    "waiting_for_future_holdout",
)
FUTURE_STATES = (
    "ready",
    "outcome_access_started",
    "adjudicated_unbooked",
    "booked_pass",
    "booked_fail",
)
TERMINAL_BLOCKERS = {
    "candidate_identity_mismatch",
    "infrastructure_blocked",
    "family_reservation_conflict",
    "cutover_seal_failed",
}
SUCCESSOR_ROOT = REPO_ROOT / "evidence" / "t3-v2-successor-attempt-2"
SUCCESSOR_FILES = {
    "successor/attempt.json": SUCCESSOR_ROOT / "identity" / "attempt.json",
    "successor/dependency.json": SUCCESSOR_ROOT / "dependency" / "report.json",
    "successor/parity-result.json": SUCCESSOR_ROOT / "parity" / "result.json",
    "successor/precall.json": SUCCESSOR_ROOT / "precall" / "envelope.json",
}
EXPECTED_SUCCESSOR_RESULT_SHA256 = (
    "36b13f2b803d0a965770c7734f4e7961940866b76c954b2fe66fcb97f922afce"
)


class T3V2CutoverError(RuntimeError):
    """The prospective cutover cannot be uniquely or safely derived."""


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def _payload_sha(value: Mapping[str, Any]) -> str:
    unsigned = dict(value)
    unsigned.pop("sha256", None)
    return canonical_sha256(unsigned)


def _load_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise T3V2CutoverError(f"required regular JSON is missing: {path.name}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise T3V2CutoverError(f"invalid JSON artifact: {path.name}") from exc
    if not isinstance(value, dict):
        raise T3V2CutoverError(f"JSON artifact is not an object: {path.name}")
    return value


def verify_successor_parity() -> dict[str, Any]:
    result = _load_json(SUCCESSOR_FILES["successor/parity-result.json"])
    state_path = SUCCESSOR_ROOT / "state.jsonl"
    states = [
        json.loads(line)
        for line in state_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if (
        result.get("schema") != "invest_ml.t3_v2_successor_attempt_parity/v1"
        or result.get("status") != "parity_passed"
        or result.get("sha256") != EXPECTED_SUCCESSOR_RESULT_SHA256
        or _payload_sha(result) != EXPECTED_SUCCESSOR_RESULT_SHA256
        or result.get("comparisons") != {
            "daily_equity": True,
            "raw_metrics": True,
            "trade_count": True,
            "trade_ledger": True,
        }
        or result.get("prospective_outcome_accessed") is not False
        or result.get("refit_performed") is not False
        or not states
        or states[-1].get("state") != "parity_passed"
        or states[-1].get("evidence", {}).get("result_sha256")
        != EXPECTED_SUCCESSOR_RESULT_SHA256
    ):
        raise T3V2CutoverError("successor parity identity mismatch")
    return result


def _event_sha(event: Mapping[str, Any]) -> str:
    unsigned = dict(event)
    unsigned.pop("sha256", None)
    return canonical_sha256(unsigned)


def read_state(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    if path.is_symlink() or not path.is_file():
        raise T3V2CutoverError("state ledger is not a regular file")
    events: list[dict[str, Any]] = []
    previous: str | None = None
    for ordinal, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
        if not line:
            raise T3V2CutoverError("state ledger contains a blank record")
        event = json.loads(line)
        if (
            not isinstance(event, dict)
            or event.get("schema") != STATE_SCHEMA
            or event.get("ordinal") != ordinal
            or event.get("previous_sha256") != previous
            or event.get("sha256") != _event_sha(event)
        ):
            raise T3V2CutoverError("state ledger chain mismatch")
        events.append(event)
        previous = event["sha256"]
    return events


def append_state(
    path: Path,
    state: str,
    evidence: Mapping[str, Any],
    *,
    occurred_at: str | None = None,
) -> dict[str, Any]:
    events = read_state(path)
    current = events[-1]["state"] if events else None
    if state in TERMINAL_BLOCKERS:
        if current in TERMINAL_BLOCKERS:
            if current == state and events[-1]["evidence"] == dict(evidence):
                return events[-1]
            raise T3V2CutoverError("terminal state already recorded")
    else:
        expected_index = 0 if current is None else PREPARATION_STATES.index(current) + 1
        if current == state:
            if events[-1]["evidence"] == dict(evidence):
                return events[-1]
            raise T3V2CutoverError("state reconciliation hash mismatch")
        if expected_index >= len(PREPARATION_STATES) or PREPARATION_STATES[expected_index] != state:
            raise T3V2CutoverError("illegal preparation state transition")
    event: dict[str, Any] = {
        "schema": STATE_SCHEMA,
        "ordinal": len(events),
        "state": state,
        "previous_sha256": events[-1]["sha256"] if events else None,
        "occurred_at": occurred_at or datetime.now(timezone.utc).isoformat(),
        "evidence": dict(evidence),
        "prospective_outcome_accessed": False,
    }
    event["sha256"] = _event_sha(event)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(canonical_bytes(event).decode("utf-8") + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return event


def _add_calendar_month(day: date) -> date:
    month = day.month + 1
    year = day.year
    if month == 13:
        year += 1
        month = 1
    return date(year, month, min(day.day, month_calendar.monthrange(year, month)[1]))


def derive_window_rule(
    burned_equity_path: Path,
    *,
    reservation_committed_at: str | None = None,
    future_sessions: Iterable[str] | None = None,
) -> dict[str, Any]:
    rows = json.loads(burned_equity_path.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or len(rows) <= 20:
        raise T3V2CutoverError("burned calendar cannot derive a 20-session tail")
    burned_sessions = [str(row["timestamp"])[:10] for row in rows]
    if burned_sessions != sorted(set(burned_sessions)):
        raise T3V2CutoverError("burned calendar is not sorted and unique")
    decision_count = len(burned_sessions) - 20
    boundary: str | None = None
    concrete = {"start": None, "end": None, "tail_end": None, "complete": False}
    if reservation_committed_at is not None:
        committed = datetime.fromisoformat(reservation_committed_at.replace("Z", "+00:00"))
        if committed.tzinfo is None:
            raise T3V2CutoverError("reservation timestamp must include a timezone")
        reservation_day = committed.astimezone(timezone.utc).date()
        boundary_day = _add_calendar_month(reservation_day + timedelta(days=1))
        boundary = boundary_day.isoformat()
        sessions = sorted(set(future_sessions or ()))
        eligible = [value for value in sessions if value >= boundary]
        required = decision_count + 20
        if eligible:
            concrete["start"] = eligible[0]
        if len(eligible) >= decision_count:
            concrete["end"] = eligible[decision_count - 1]
        if len(eligible) >= required:
            concrete["tail_end"] = eligible[required - 1]
            concrete["complete"] = True
    rule: dict[str, Any] = {
        "schema": WINDOW_SCHEMA,
        "embargo_formula": "reservation_utc_date_plus_1_day_plus_1_calendar_month",
        "start_rule": "first_twse_official_session_on_or_after_boundary",
        "end_rule": "Nth_twse_official_session_from_start_inclusive",
        "calendar": {
            "source_contract": "TWSE_official_sessions/v1",
            "burned_source_path": burned_equity_path.relative_to(REPO_ROOT).as_posix(),
            "burned_source_sha256": sha256_file(burned_equity_path),
            "burned_session_count": len(burned_sessions),
            "burned_sessions_sha256": canonical_sha256(burned_sessions),
        },
        "decision_session_count": decision_count,
        "outcome_tail_sessions": 20,
        "reservation_committed_at": reservation_committed_at,
        "start_boundary": boundary,
        "concrete_window": concrete,
        "outcome_access_permitted": bool(concrete["complete"]),
    }
    rule_identity = {
        key: rule[key]
        for key in (
            "schema", "embargo_formula", "start_rule", "end_rule",
            "calendar", "decision_session_count", "outcome_tail_sessions",
        )
    }
    rule["rule_identity_sha256"] = canonical_sha256(rule_identity)
    rule["sha256"] = _payload_sha(rule)
    return rule


def _git_commit(repo_root: Path) -> str:
    completed = subprocess.run(
        ("git", "rev-parse", "HEAD"), cwd=repo_root,
        capture_output=True, text=True, check=True,
    )
    return completed.stdout.strip()


def build_candidate_seal(*, producer_commit: str, window_rule: Mapping[str, Any]) -> dict[str, Any]:
    parity = verify_successor_parity()
    if len(producer_commit) != 40:
        raise T3V2CutoverError("producer commit must be a full SHA")
    bundle = REPO_ROOT / BUNDLE_RELATIVE
    bundle_files = {
        f"trial29-bundle/{path.name}": sha256_file(path)
        for path in sorted(bundle.iterdir())
        if path.is_file() and not path.is_symlink()
    }
    successor_hashes = {name: sha256_file(path) for name, path in SUCCESSOR_FILES.items()}
    seal: dict[str, Any] = {
        "schema": CANDIDATE_SEAL_SCHEMA,
        "trial_id": "financial-levels-trial29-reproduction",
        "outcome_accessed": False,
        "refit_performed": False,
        "candidate_identity_sha256": parity["candidate_sha256"],
        "successor_parity_sha256": parity["sha256"],
        "producer_commit": producer_commit,
        "judge": {
            "api": V2_JUDGE_API,
            "schema": V2_JUDGE_SCHEMA,
            "commit": V2_PINNED_JUDGE_COMMIT,
            "null_method": V2_NULL_METHOD,
        },
        "family": {
            "research_line": RESEARCH_LINE,
            "lineage": FAMILY_LINEAGE,
            "base_research_lineage": BASE_RESEARCH_LINEAGE,
        },
        "window_rule_sha256": window_rule["rule_identity_sha256"],
        "source_files": dict(sorted({**bundle_files, **successor_hashes}.items())),
    }
    seal["sha256"] = _payload_sha(seal)
    return seal


def stage_candidate(root: Path, seal: Mapping[str, Any]) -> dict[str, str]:
    """Create a closed local exact-set for upload; refuse non-empty staging."""
    if root.exists() and any(root.iterdir()):
        raise T3V2CutoverError("candidate staging directory is not empty")
    root.mkdir(parents=True, exist_ok=True)
    sources: dict[str, Path] = {
        **{
            f"trial29-bundle/{path.name}": path
            for path in sorted((REPO_ROOT / BUNDLE_RELATIVE).iterdir())
            if path.is_file() and not path.is_symlink()
        },
        **SUCCESSOR_FILES,
    }
    if set(sources) != set(seal["source_files"]):
        raise T3V2CutoverError("candidate transitive source exact-set mismatch")
    for name, source in sources.items():
        if source.is_symlink() or sha256_file(source) != seal["source_files"][name]:
            raise T3V2CutoverError("candidate transitive source hash mismatch")
        destination = root / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    seal_path = root / "candidate-seal.json"
    seal_path.write_bytes(canonical_bytes(seal) + b"\n")
    return {
        path.relative_to(root).as_posix(): sha256_file(path)
        for path in sorted(root.rglob("*")) if path.is_file()
    }


def validate_reservation(
    reservation: Mapping[str, Any],
    *,
    candidate_sha256: str,
    window_rule_sha256: str,
) -> None:
    expected = {
        "lineage": FAMILY_LINEAGE,
        "research_line": RESEARCH_LINE,
        "candidate_seal_sha256": candidate_sha256,
        "window_rule_sha256": window_rule_sha256,
        "base_research_lineage": BASE_RESEARCH_LINEAGE,
        "status": "reserved",
    }
    if any(reservation.get(key) != value for key, value in expected.items()):
        raise T3V2CutoverError("portfolio reservation identity conflict")
    if (
        not isinstance(reservation.get("serial"), int)
        or reservation["serial"] <= 0
        or any(reservation.get(key) is None for key in (
            "reservation_id", "prior_exact_set", "prior_exact_set_sha256",
        ))
    ):
        raise T3V2CutoverError("portfolio reservation is incomplete")
    judge = reservation.get("judge") or {}
    if judge != {
        "api": V2_JUDGE_API,
        "schema_version": V2_JUDGE_SCHEMA,
        "commit": V2_PINNED_JUDGE_COMMIT,
    }:
        raise T3V2CutoverError("portfolio reservation judge conflict")


def reserve_family(
    *,
    reserver: Any,
    registry_adapter: Any,
    candidate_sha256: str,
    window_rule_sha256: str,
) -> dict[str, Any]:
    """Reserve or reconcile the one stable family, then read its DB timestamp."""
    public = reserver(
        research_line=RESEARCH_LINE,
        lineage=FAMILY_LINEAGE,
        candidate_seal_sha256=candidate_sha256,
        window_rule_sha256=window_rule_sha256,
        base_research_lineage=BASE_RESEARCH_LINEAGE,
        judge={
            "api": V2_JUDGE_API,
            "schema_version": V2_JUDGE_SCHEMA,
            "commit": V2_PINNED_JUDGE_COMMIT,
        },
    )
    validate_reservation(
        public,
        candidate_sha256=candidate_sha256,
        window_rule_sha256=window_rule_sha256,
    )
    config = registry_adapter.load_registry_db_config()
    if config is None:
        raise T3V2CutoverError("registry configuration disappeared after reservation")
    conn = registry_adapter.connect(config)
    try:
        row = registry_adapter.fetch_external_portfolio_reservation(
            conn, lineage=FAMILY_LINEAGE, for_update=False
        )
    finally:
        conn.close()
    if row is None:
        raise T3V2CutoverError("committed reservation cannot be read back")
    timestamp = row.get("reserved_at")
    if isinstance(timestamp, datetime):
        if timestamp.tzinfo is None:
            raise T3V2CutoverError("reservation timestamp has no timezone")
        reserved_at = timestamp.astimezone(timezone.utc).isoformat()
    elif isinstance(timestamp, str):
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise T3V2CutoverError("reservation timestamp has no timezone")
        reserved_at = parsed.astimezone(timezone.utc).isoformat()
    else:
        raise T3V2CutoverError("reservation timestamp is unavailable")
    reconciled = dict(public)
    reconciled["reserved_at"] = reserved_at
    for key in (
        "reservation_id", "serial", "candidate_seal_sha256",
        "window_rule_sha256", "prior_exact_set_sha256", "status",
    ):
        if row.get(key) != public.get(key):
            raise T3V2CutoverError("reservation read-back mismatch")
    return reconciled


def build_cutover_seal(
    *,
    candidate: Mapping[str, Any],
    candidate_remote: Mapping[str, Any],
    reservation: Mapping[str, Any],
    reservation_committed_at: str,
    window_rule: Mapping[str, Any],
    invest_ml_commit: str,
) -> dict[str, Any]:
    validate_reservation(
        reservation,
        candidate_sha256=candidate["sha256"],
        window_rule_sha256=window_rule["rule_identity_sha256"],
    )
    if candidate_remote.get("read_back_verified") is not True:
        raise T3V2CutoverError("candidate remote attestation is not verified")
    concrete_rule = dict(window_rule)
    if concrete_rule.get("reservation_committed_at") != reservation_committed_at:
        raise T3V2CutoverError("window rule is not bound to reservation timestamp")
    seal: dict[str, Any] = {
        "schema": CUTOVER_SEAL_SCHEMA,
        "status": "sealed",
        "prospective_outcome_accessed": False,
        "candidate_sha256": candidate["sha256"],
        "candidate_remote_attestation_sha256": canonical_sha256(candidate_remote),
        "reservation": dict(reservation),
        "reservation_committed_at": reservation_committed_at,
        "window_rule": concrete_rule,
        "judge_commit": V2_PINNED_JUDGE_COMMIT,
        "producer_commit": candidate["producer_commit"],
        "code_commits": {
            "invest_ml": invest_ml_commit,
            "invest_lab": V2_PINNED_JUDGE_COMMIT,
        },
        "expected_verdict_namespace": (
            f"t3-v2/verdicts/{reservation['reservation_id']}"
        ),
    }
    seal["sha256"] = _payload_sha(seal)
    return seal


def build_future_handoff(cutover_seal: Mapping[str, Any], *, seed: int = 29) -> dict[str, Any]:
    handoff: dict[str, Any] = {
        "schema": HANDOFF_SCHEMA,
        "initial_state": "ready",
        "allowed_states": list(FUTURE_STATES),
        "cutover_seal_sha256": cutover_seal["sha256"],
        "outcome_access_prerequisite": "decision_window_and_20_session_tail_complete",
        "judge_calls": 1,
        "null": {
            "method": V2_NULL_METHOD,
            "B": 10_000,
            "seed": seed,
            "alternative": "greater",
            "statistic": STATISTIC,
        },
        "basic_strategy_gates": {
            "win_rate": {"operator": ">", "value": 0.40},
            "expectancy": {"operator": ">", "value": 0.0},
            "net_total_return": {"operator": ">", "value": 0.20},
            "max_drawdown_magnitude": {"operator": "<", "value": 0.30},
        },
        "formal_fdr": {
            "separate_from_basic_strategy_success": True,
            "all_pass_and_fail_consume_reservation": True,
        },
        "reconciliation": {
            "upload_or_booking_only": True,
            "requires_hash_identical_bytes": True,
            "judge_rerun_permitted": False,
        },
        "automatic_retry_after_outcome_access": False,
        "terminal_incident_reasons": [
            "zero_signal", "source_gap", "pit_gap", "family_conflict",
            "outcome_access_exception",
        ],
        "prohibited_recovery": [
            "change_window", "change_seed", "change_model", "automatic_judge_rerun",
        ],
    }
    handoff["sha256"] = _payload_sha(handoff)
    return handoff


def validate_future_transition(
    current: str | None,
    target: str,
    *,
    same_payload_sha256: bool = True,
) -> None:
    if current is None:
        valid = target == "ready"
    elif current == "adjudicated_unbooked" and target == current:
        valid = same_payload_sha256
    elif current in {"booked_pass", "booked_fail"}:
        valid = current == target and same_payload_sha256
    else:
        valid = (
            current in FUTURE_STATES
            and FUTURE_STATES.index(current) + 1 < len(FUTURE_STATES)
            and target == FUTURE_STATES[FUTURE_STATES.index(current) + 1]
        )
        if current == "adjudicated_unbooked" and target in {"booked_pass", "booked_fail"}:
            valid = True
    if not valid:
        raise T3V2CutoverError("illegal future execution transition")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Prepare T3-v2 metadata; formal execution is intentionally unavailable."
    )
    parser.add_argument(
        "command", choices=("show-window", "formal-execution", "judge")
    )
    args = parser.parse_args(argv)
    if args.command in {"formal-execution", "judge"}:
        parser.error(
            "formal T3-v2 execution is outside this change; wait for the future execution change"
        )
    rule = derive_window_rule(
        SUCCESSOR_ROOT / "parity" / "judge-equity.json"
    )
    print(json.dumps(rule, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = [
    "CANDIDATE_SEAL_SCHEMA", "CUTOVER_SEAL_SCHEMA", "FUTURE_STATES",
    "HANDOFF_SCHEMA", "PREPARATION_STATES", "RESEARCH_LINE",
    "T3V2CutoverError", "append_state", "build_candidate_seal",
    "build_cutover_seal", "build_future_handoff", "derive_window_rule",
    "read_state", "reserve_family", "stage_candidate", "validate_future_transition",
    "validate_reservation", "verify_successor_parity",
]
