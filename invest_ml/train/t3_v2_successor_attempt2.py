"""Authorised one-shot Trial 29 successor parity attempt 2."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess
from typing import Any, Callable, Mapping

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
    validate_v2_request,
)
from invest_ml.train.financial_bundle import sha256_file
from invest_ml.train.financial_screen import SCREEN
from invest_ml.train.t3_v2_candidate import REPO_ROOT, canonical_sha256
from invest_ml.train.t3_v2_parity import (
    _judge_equity_projection,
    _judge_market,
    _judge_trade_projection,
    _load_panel,
    _timestamp,
)
from invest_ml.train.t3_v2_producer import ROW_COLUMNS
from invest_ml.train.t3_v2_successor import (
    SuccessorCoordinatorLock,
    T3V2SuccessorError,
    inspect_judge_v2_dependency,
    publish_exact_set,
    read_state as read_attempt1_state,
    validate_successor_candidate,
)
from invest_ml.train.t3_v2_successor_parity import load_golden


ATTEMPT_ID = "trial29-successor-parity-attempt-2"
ATTEMPT_SCHEMA = "invest_ml.t3_v2_successor_parity_attempt/v1"
AUTHORIZATION_SCHEMA = "invest_ml.t3_v2_successor_attempt_authorization/v1"
PRECALL_SCHEMA = "invest_ml.t3_v2_successor_precall/v1"
RESULT_SCHEMA = "invest_ml.t3_v2_successor_attempt_parity/v1"
INCIDENT_SCHEMA = "invest_ml.t3_v2_successor_attempt_incident/v1"
STATE_SCHEMA = "invest_ml.t3_v2_successor_attempt_state/v1"

ATTEMPT1_SEAL_COMMIT = "9c469892fd1ff23b989bfaa0e185d53cc81aba4a"
ATTEMPT1_DIR = REPO_ROOT / "evidence/t3-v2-successor"
ATTEMPT_DIR = REPO_ROOT / "evidence/t3-v2-successor-attempt-2"
AUTHORIZATION_DIR = ATTEMPT_DIR / "authorization"
DEPENDENCY_DIR = ATTEMPT_DIR / "dependency"
IDENTITY_DIR = ATTEMPT_DIR / "identity"
PRECALL_DIR = ATTEMPT_DIR / "precall"
PARITY_DIR = ATTEMPT_DIR / "parity"
INCIDENT_DIR = ATTEMPT_DIR / "incident"
STATE_PATH = ATTEMPT_DIR / "state.jsonl"

ATTEMPT1_FILE_SHA256 = {
    "dependency/report.json": "65623a249b7a9ab67c0a9ceba9be1f6fd7eb4065c25205ca093ceffe8b30364c",
    "identity/candidate.json": "011eb6a0cfdc250192276f492620c0357e98df08c764039593be66a525387448",
    "incident/incident.json": "29f22a8e579bff21fd0df65ffa2b71e8d1140f97f574b4e9baedafe69634d49c",
    "state.jsonl": "794a036a90190f4a19241ddff8f1ada4d35aea59c83035b34f19a9fe32a8f9ed",
}
ATTEMPT1_CANDIDATE_SHA256 = (
    "c193cf78cd40dbcf8e88b46fcd2924294f42b8233ed94f6998c318086a4b80da"
)
ATTEMPT1_INCIDENT_SHA256 = (
    "c9676cd9c094aeb753a275583b961cc3aea3479cf9c2d1dfce2934433cc00f98"
)
ATTEMPT1_TERMINAL_EVENT_SHA256 = (
    "5a07f1ffbee7ce3af185272dca2167d95de5a0b2b43905e8049a2ff08261c622"
)


def _canonical_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )


def _sha(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _publish_and_verify(root: Path, files: Mapping[str, Any]) -> dict[str, str]:
    """Publish once, then force the no-clobber path to read every byte back."""
    published = publish_exact_set(root, files)
    reconciled = publish_exact_set(root, files)
    if reconciled != published:
        raise T3V2SuccessorError("attempt-2 artifact read-back mismatch")
    return published


def _load_json(path: Path) -> Any:
    if path.is_symlink() or not path.is_file():
        raise T3V2SuccessorError(f"required regular JSON file missing: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise T3V2SuccessorError(f"cannot read JSON: {path}") from exc


def _git(*args: str) -> bytes:
    completed = subprocess.run(
        ("git", *args), cwd=REPO_ROOT, capture_output=True, check=False
    )
    if completed.returncode:
        raise T3V2SuccessorError(
            completed.stderr.decode("utf-8", errors="replace").strip()
            or f"git {' '.join(args)} failed"
        )
    return completed.stdout


def current_commit() -> str:
    return _git("rev-parse", "HEAD").decode("ascii").strip()


def _assert_clean() -> None:
    lines = _git("status", "--porcelain").decode("utf-8").splitlines()
    allowed_prefix = "evidence/t3-v2-successor-attempt-2/"
    disallowed = [
        line for line in lines
        if not (line.startswith("?? ") and line[3:].startswith(allowed_prefix))
    ]
    if disallowed:
        raise T3V2SuccessorError("attempt 2 requires a clean producer checkpoint")


def verify_attempt1() -> dict[str, Any]:
    """Verify the complete attempt-1 terminal before creating attempt-2 bytes."""
    if subprocess.run(
        ("git", "merge-base", "--is-ancestor", ATTEMPT1_SEAL_COMMIT, "HEAD"),
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
    ).returncode:
        raise T3V2SuccessorError("attempt-1 seal commit is not an ancestor")
    actual = {
        path.relative_to(ATTEMPT1_DIR).as_posix()
        for path in ATTEMPT1_DIR.rglob("*")
        if path.is_file() or path.is_symlink()
    }
    if actual != set(ATTEMPT1_FILE_SHA256):
        raise T3V2SuccessorError("attempt-1 physical exact-set mismatch")
    for name, expected in ATTEMPT1_FILE_SHA256.items():
        path = ATTEMPT1_DIR / name
        if path.is_symlink() or not path.is_file() or sha256_file(path) != expected:
            raise T3V2SuccessorError(f"attempt-1 hash mismatch: {name}")
        committed = _git("show", f"{ATTEMPT1_SEAL_COMMIT}:{path.relative_to(REPO_ROOT)}")
        if hashlib.sha256(committed).hexdigest() != expected:
            raise T3V2SuccessorError(f"attempt-1 committed bytes mismatch: {name}")

    candidate = _load_json(ATTEMPT1_DIR / "identity/candidate.json")
    validate_successor_candidate(candidate)
    incident = _load_json(ATTEMPT1_DIR / "incident/incident.json")
    state = read_attempt1_state(ATTEMPT1_DIR / "state.jsonl")
    if (
        candidate.get("sha256") != ATTEMPT1_CANDIDATE_SHA256
        or incident.get("sha256") != ATTEMPT1_INCIDENT_SHA256
        or incident.get("blocker_code") != "parity_execution_ambiguous"
        or incident.get("result_absent") is not True
        or not state
        or state[-1].get("state") != "parity_execution_ambiguous"
        or state[-1].get("sha256") != ATTEMPT1_TERMINAL_EVENT_SHA256
        or state[-1].get("candidate_sha256") != ATTEMPT1_CANDIDATE_SHA256
        or (ATTEMPT1_DIR / "parity/result.json").exists()
    ):
        raise T3V2SuccessorError("attempt-1 terminal backlink mismatch")
    return {"candidate": candidate, "incident": incident, "state": state}


def build_authorization() -> dict[str, Any]:
    value: dict[str, Any] = {
        "schema": AUTHORIZATION_SCHEMA,
        "attempt_id": ATTEMPT_ID,
        "authorized_by": "project_owner",
        "authorization_date": "2026-09-20",
        "authorization_statement": "授權建立新的 successor parity attempt",
        "scope": {
            "judge_calls": 1,
            "engineering_oracle_only": True,
            "refit_permitted": False,
            "counts_as_trial": False,
            "prospective_outcome_permitted": False,
            "infrastructure_side_effects_permitted": False,
        },
        "attempt1_incident_sha256": ATTEMPT1_INCIDENT_SHA256,
    }
    value["sha256"] = canonical_sha256(value)
    return value


def validate_authorization(value: Mapping[str, Any]) -> None:
    unsigned = dict(value)
    digest = unsigned.pop("sha256", None)
    if (
        set(value) != {
            "schema", "attempt_id", "authorized_by", "authorization_date",
            "authorization_statement", "scope", "attempt1_incident_sha256", "sha256",
        }
        or value.get("schema") != AUTHORIZATION_SCHEMA
        or value.get("attempt_id") != ATTEMPT_ID
        or value.get("authorized_by") != "project_owner"
        or value.get("authorization_date") != "2026-09-20"
        or value.get("authorization_statement")
        != "授權建立新的 successor parity attempt"
        or value.get("scope") != {
            "judge_calls": 1,
            "engineering_oracle_only": True,
            "refit_permitted": False,
            "counts_as_trial": False,
            "prospective_outcome_permitted": False,
            "infrastructure_side_effects_permitted": False,
        }
        or value.get("attempt1_incident_sha256") != ATTEMPT1_INCIDENT_SHA256
        or digest != canonical_sha256(unsigned)
    ):
        raise T3V2SuccessorError("attempt-2 authorization mismatch")


def build_identity(*, producer_commit: str, authorization: Mapping[str, Any]) -> dict[str, Any]:
    validate_authorization(authorization)
    if producer_commit != current_commit():
        raise T3V2SuccessorError("attempt-2 producer commit is not current HEAD")
    value: dict[str, Any] = {
        "schema": ATTEMPT_SCHEMA,
        "attempt_id": ATTEMPT_ID,
        "attempt_number": 2,
        "authorization_sha256": authorization["sha256"],
        "candidate_sha256": ATTEMPT1_CANDIDATE_SHA256,
        "attempt1": {
            "seal_commit": ATTEMPT1_SEAL_COMMIT,
            "physical_file_sha256": dict(ATTEMPT1_FILE_SHA256),
            "incident_sha256": ATTEMPT1_INCIDENT_SHA256,
            "terminal_event_sha256": ATTEMPT1_TERMINAL_EVENT_SHA256,
        },
        "judge": {
            "api": V2_JUDGE_API,
            "schema": V2_JUDGE_SCHEMA,
            "commit": V2_PINNED_JUDGE_COMMIT,
            "arithmetic_identity": "legacy_byte_order/v1",
        },
        "producer_commit": producer_commit,
        "counts_as_trial": False,
        "refit_performed": False,
        "confirmation": False,
        "engineering_oracle_only": True,
        "prospective_outcome_accessed": False,
    }
    value["sha256"] = canonical_sha256(value)
    return value


def validate_identity(value: Mapping[str, Any], authorization: Mapping[str, Any]) -> None:
    expected_keys = {
        "schema", "attempt_id", "attempt_number", "authorization_sha256",
        "candidate_sha256", "attempt1", "judge", "producer_commit",
        "counts_as_trial", "refit_performed", "confirmation",
        "engineering_oracle_only", "prospective_outcome_accessed", "sha256",
    }
    unsigned = dict(value)
    digest = unsigned.pop("sha256", None)
    if (
        set(value) != expected_keys
        or value.get("schema") != ATTEMPT_SCHEMA
        or value.get("attempt_id") != ATTEMPT_ID
        or value.get("attempt_number") != 2
        or value.get("authorization_sha256") != authorization.get("sha256")
        or value.get("candidate_sha256") != ATTEMPT1_CANDIDATE_SHA256
        or value.get("attempt1") != {
            "seal_commit": ATTEMPT1_SEAL_COMMIT,
            "physical_file_sha256": ATTEMPT1_FILE_SHA256,
            "incident_sha256": ATTEMPT1_INCIDENT_SHA256,
            "terminal_event_sha256": ATTEMPT1_TERMINAL_EVENT_SHA256,
        }
        or value.get("judge") != {
            "api": V2_JUDGE_API,
            "schema": V2_JUDGE_SCHEMA,
            "commit": V2_PINNED_JUDGE_COMMIT,
            "arithmetic_identity": "legacy_byte_order/v1",
        }
        or not isinstance(value.get("producer_commit"), str)
        or len(value["producer_commit"]) != 40
        or value.get("counts_as_trial") is not False
        or value.get("refit_performed") is not False
        or value.get("confirmation") is not False
        or value.get("engineering_oracle_only") is not True
        or value.get("prospective_outcome_accessed") is not False
        or digest != canonical_sha256(unsigned)
    ):
        raise T3V2SuccessorError("attempt-2 identity mismatch")


_TRANSITIONS = {
    None: {"identity_sealed"},
    "identity_sealed": {"preflight_passed"},
    "preflight_passed": {"judge_call_committed"},
    "judge_call_committed": {
        "parity_passed", "candidate_identity_mismatch", "judge_execution_failed",
    },
}
_TERMINAL_STATES = {
    "parity_passed", "candidate_identity_mismatch", "judge_execution_failed",
}


def read_state(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or STATE_PATH
    if not path.exists():
        return []
    if path.is_symlink() or not path.is_file():
        raise T3V2SuccessorError("attempt-2 state must be a regular file")
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    previous = None
    for ordinal, event in enumerate(events):
        unsigned = dict(event)
        digest = unsigned.pop("sha256", None)
        if (
            event.get("schema") != STATE_SCHEMA
            or event.get("ordinal") != ordinal
            or event.get("attempt_id") != ATTEMPT_ID
            or event.get("state") not in _TRANSITIONS.get(previous, set())
            or digest != canonical_sha256(unsigned)
        ):
            raise T3V2SuccessorError("attempt-2 state ledger mismatch")
        previous = event["state"]
    return events


def append_state(
    state: str,
    *,
    identity_sha256: str,
    evidence: Mapping[str, Any],
    path: Path | None = None,
) -> dict[str, Any]:
    path = path or STATE_PATH
    events = read_state(path)
    previous = events[-1]["state"] if events else None
    if state not in _TRANSITIONS.get(previous, set()):
        raise T3V2SuccessorError(
            f"illegal attempt-2 state transition: {previous} -> {state}"
        )
    event: dict[str, Any] = {
        "schema": STATE_SCHEMA,
        "attempt_id": ATTEMPT_ID,
        "ordinal": len(events),
        "state": state,
        "identity_sha256": identity_sha256,
        "evidence": dict(evidence),
    }
    event["sha256"] = canonical_sha256(event)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    return event


@dataclass(frozen=True)
class PrecallInputs:
    request: dict[str, Any]
    judge_offered: pd.DataFrame
    market_payload: dict[str, Any]
    envelope: dict[str, Any]
    judge: Callable[..., dict[str, Any]]


def restore_offered_frame(rows: Any) -> pd.DataFrame:
    if not isinstance(rows, list):
        raise T3V2SuccessorError("golden offered payload is not a list")
    frame = pd.DataFrame(rows, columns=ROW_COLUMNS)
    if tuple(frame.columns) != ROW_COLUMNS:
        raise T3V2SuccessorError("offered columns could not be restored")
    return frame


def prepare_precall(
    *, identity: Mapping[str, Any], data_root: str | Path | None = None
) -> PrecallInputs:
    """Build and validate every judge input before the durable call boundary."""
    from research_workflow_v3.engine.adjudicate_portfolio_v2 import (
        adjudicate_external_portfolio_v2,
        canonical_frame_sha256,
        canonical_market_sha256,
        normalize_market_frames,
        normalize_offered_scores,
    )

    golden = load_golden()
    descriptor, panel = _load_panel(data_root)
    offered_frame = restore_offered_frame(golden["offered"])
    source_values = set(offered_frame["source_sha256"])
    universe_values = set(offered_frame["universe_sha256"])
    calendar_values = set(offered_frame["calendar_sha256"])
    if any(len(values) != 1 for values in (source_values, universe_values, calendar_values)):
        raise T3V2SuccessorError("golden source/universe/calendar fingerprints are not singular")
    source_digest = str(next(iter(source_values)))
    universe_digest = str(next(iter(universe_values)))
    calendar_digest = str(next(iter(calendar_values)))
    if str(descriptor.get("members_sha256")) != universe_digest:
        raise T3V2SuccessorError("frozen universe fingerprint mismatch")
    panel_dates = pd.DatetimeIndex(panel.index.get_level_values("date"))
    screen_dates = sorted({
        _timestamp(value) for value in panel_dates[SCREEN.mask(panel_dates)]
    })
    if canonical_sha256(screen_dates) != calendar_digest:
        raise T3V2SuccessorError("frozen calendar fingerprint mismatch")

    from invest_ml.train.t3_v2_parity import judge_offered_frame

    judge_offered = normalize_offered_scores(judge_offered_frame(offered_frame))
    frames = _judge_market(
        panel,
        {int(year): list(symbols) for year, symbols in descriptor["membership"].items()},
    )
    normalized_frames = normalize_market_frames(frames)
    offered_sha = canonical_frame_sha256(
        judge_offered, ("decision_time", "symbol", "score")
    )
    market_sha = canonical_market_sha256(normalized_frames)
    request = {
        "schema": V2_REQUEST_SCHEMA,
        "candidate_seal_sha256": identity["candidate_sha256"],
        "offered_payload": {
            "schema": V2_OFFERED_PAYLOAD_SCHEMA,
            "sha256": offered_sha,
            "row_count": len(judge_offered),
        },
        "market_data": {
            "schema": V2_MARKET_DATA_SCHEMA,
            "sha256": market_sha,
            "source_fingerprint": source_digest,
            "universe_fingerprint": universe_digest,
        },
        "portfolio_policy": V2_PORTFOLIO_POLICY,
        "null": {
            "method": V2_NULL_METHOD,
            "B": 10_000,
            "seed": 29,
            "alternative": "greater",
            "statistic": STATISTIC,
        },
        "judge": {
            "api": V2_JUDGE_API,
            "schema_version": V2_JUDGE_SCHEMA,
            "commit": V2_PINNED_JUDGE_COMMIT,
        },
    }
    validate_v2_request(request)
    market_payload = {
        "schema": V2_MARKET_DATA_SCHEMA,
        "source_fingerprint": source_digest,
        "universe_fingerprint": universe_digest,
        "frames": frames,
    }
    frame_dates = [index for frame in frames.values() for index in frame.index]
    envelope: dict[str, Any] = {
        "schema": PRECALL_SCHEMA,
        "attempt_id": ATTEMPT_ID,
        "identity_sha256": identity["sha256"],
        "request": request,
        "request_sha256": canonical_sha256(request),
        "offered": {
            "columns": list(ROW_COLUMNS),
            "row_count": len(judge_offered),
            "sha256": offered_sha,
            "calendar_sha256": calendar_digest,
        },
        "market": {
            "symbol_count": len(frames),
            "row_count": sum(len(frame) for frame in frames.values()),
            "first_timestamp": _timestamp(min(frame_dates)),
            "last_timestamp": _timestamp(max(frame_dates)),
            "sha256": market_sha,
        },
        "judge_commit": V2_PINNED_JUDGE_COMMIT,
        "producer_commit": identity["producer_commit"],
        "golden": {
            "trade_count": len(golden["trades"]),
            "trade_ledger_sha256": _sha(golden["trades"]),
            "daily_equity_sha256": _sha(golden["equity"]),
            "raw_metrics_sha256": _sha(golden["metrics"]),
        },
        "prospective_outcome_accessed": False,
    }
    envelope["sha256"] = canonical_sha256(envelope)
    return PrecallInputs(
        request=request,
        judge_offered=judge_offered,
        market_payload=market_payload,
        envelope=envelope,
        judge=adjudicate_external_portfolio_v2,
    )


def _build_result(
    *, identity: Mapping[str, Any], authorization: Mapping[str, Any],
    precall: PrecallInputs, raw: Mapping[str, Any], golden: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    judge_trades = _judge_trade_projection(raw["evidence"]["trade_ledger"])
    judge_equity = _judge_equity_projection(raw["evidence"]["daily_equity"])
    judge_metrics = raw["observed"]["raw_metrics"]
    comparisons = {
        "trade_count": len(judge_trades) == len(golden["trades"]) == 212,
        "trade_ledger": _canonical_bytes(judge_trades) == _canonical_bytes(golden["trades"]),
        "daily_equity": _canonical_bytes(judge_equity) == _canonical_bytes(golden["equity"]),
        "raw_metrics": _canonical_bytes(judge_metrics) == _canonical_bytes(golden["metrics"]),
    }
    status = "parity_passed" if all(comparisons.values()) else "candidate_identity_mismatch"
    artifacts = {
        "request.json": precall.request,
        "judge-trades.json": judge_trades,
        "judge-equity.json": judge_equity,
        "judge-metrics.json": judge_metrics,
    }
    result: dict[str, Any] = {
        "schema": RESULT_SCHEMA,
        "attempt_id": ATTEMPT_ID,
        "status": status,
        "engineering_oracle_only": True,
        "counts_as_trial": False,
        "refit_performed": False,
        "confirmation": False,
        "formal_verdict": False,
        "prospective_outcome_accessed": False,
        "infrastructure_side_effects": False,
        "identity_sha256": identity["sha256"],
        "authorization_sha256": authorization["sha256"],
        "precall_sha256": precall.envelope["sha256"],
        "candidate_sha256": identity["candidate_sha256"],
        "judge": raw["judge"],
        "comparisons": comparisons,
        "legacy": {
            "trade_count": len(golden["trades"]),
            "trade_ledger_sha256": _sha(golden["trades"]),
            "daily_equity_sha256": _sha(golden["equity"]),
            "raw_metrics_sha256": _sha(golden["metrics"]),
            "raw_metrics": golden["metrics"],
        },
        "replay": {
            "trade_count": len(judge_trades),
            "trade_ledger_sha256": _sha(judge_trades),
            "daily_equity_sha256": _sha(judge_equity),
            "raw_metrics_sha256": _sha(judge_metrics),
            "raw_metrics": judge_metrics,
        },
        "files": {
            name: hashlib.sha256(_canonical_bytes(value)).hexdigest()
            for name, value in artifacts.items()
        },
    }
    result["sha256"] = canonical_sha256(result)
    validate_result(result)
    return result, artifacts


def validate_result(value: Mapping[str, Any]) -> None:
    comparisons = value.get("comparisons")
    unsigned = dict(value)
    digest = unsigned.pop("sha256", None)
    if (
        value.get("schema") != RESULT_SCHEMA
        or value.get("attempt_id") != ATTEMPT_ID
        or not isinstance(comparisons, Mapping)
        or set(comparisons) != {"trade_count", "trade_ledger", "daily_equity", "raw_metrics"}
        or any(not isinstance(item, bool) for item in comparisons.values())
        or value.get("status")
        != ("parity_passed" if all(comparisons.values()) else "candidate_identity_mismatch")
        or value.get("engineering_oracle_only") is not True
        or value.get("counts_as_trial") is not False
        or value.get("refit_performed") is not False
        or value.get("confirmation") is not False
        or value.get("formal_verdict") is not False
        or value.get("prospective_outcome_accessed") is not False
        or value.get("infrastructure_side_effects") is not False
        or digest != canonical_sha256(unsigned)
    ):
        raise T3V2SuccessorError("attempt-2 parity result mismatch")


def _build_mismatch_blocker(result: Mapping[str, Any]) -> dict[str, Any]:
    validate_result(result)
    blocker: dict[str, Any] = {
        "schema": INCIDENT_SCHEMA,
        "attempt_id": ATTEMPT_ID,
        "status": "blocked",
        "terminal": True,
        "blocker_code": "candidate_identity_mismatch",
        "result_sha256": result["sha256"],
        "failed_comparisons": sorted(
            key for key, passed in result["comparisons"].items() if not passed
        ),
        "prohibited_actions": [
            "judge_replay", "storage_upload", "family_reservation", "prospective_cutover",
        ],
        "prospective_outcome_accessed": False,
    }
    blocker["sha256"] = canonical_sha256(blocker)
    return blocker


def _record_execution_failure(
    *, identity_sha256: str, reason: str, exception: Exception | None = None,
) -> dict[str, Any]:
    incident: dict[str, Any] = {
        "schema": INCIDENT_SCHEMA,
        "attempt_id": ATTEMPT_ID,
        "status": "blocked",
        "terminal": True,
        "blocker_code": reason,
        "identity_sha256": identity_sha256,
        "judge_replay_permitted": False,
        "exception": None if exception is None else {
            "type": f"{type(exception).__module__}.{type(exception).__name__}",
            "message": str(exception)[:1000],
        },
        "prohibited_actions": [
            "judge_replay", "storage_upload", "family_reservation", "prospective_cutover",
        ],
        "prospective_outcome_accessed": False,
    }
    incident["sha256"] = canonical_sha256(incident)
    _publish_and_verify(INCIDENT_DIR, {"incident.json": incident})
    append_state(
        "judge_execution_failed",
        identity_sha256=identity_sha256,
        evidence={"incident_sha256": incident["sha256"]},
    )
    return incident


def _load_published_result() -> dict[str, Any] | None:
    result_path = PARITY_DIR / "result.json"
    if not result_path.exists():
        return None
    result = _load_json(result_path)
    validate_result(result)
    if sha256_file(result_path) != hashlib.sha256(_canonical_bytes(result)).hexdigest():
        raise T3V2SuccessorError("attempt-2 result canonical bytes mismatch")
    expected = set(result["files"]) | {"result.json"}
    if result["status"] == "candidate_identity_mismatch":
        expected.add("blocker.json")
    actual = {
        path.name for path in PARITY_DIR.iterdir()
        if path.is_file() or path.is_symlink()
    }
    if actual != expected:
        raise T3V2SuccessorError("attempt-2 parity exact-set mismatch")
    for name, digest in result["files"].items():
        path = PARITY_DIR / name
        if path.is_symlink() or sha256_file(path) != digest:
            raise T3V2SuccessorError(f"attempt-2 result file mismatch: {name}")
    if result["status"] == "candidate_identity_mismatch":
        blocker = _load_json(PARITY_DIR / "blocker.json")
        unsigned_blocker = dict(blocker)
        blocker_sha = unsigned_blocker.pop("sha256", None)
        if (
            blocker.get("blocker_code") != "candidate_identity_mismatch"
            or blocker.get("result_sha256") != result["sha256"]
            or blocker_sha != canonical_sha256(unsigned_blocker)
            or sha256_file(PARITY_DIR / "blocker.json")
            != hashlib.sha256(_canonical_bytes(blocker)).hexdigest()
        ):
            raise T3V2SuccessorError("attempt-2 blocker backlink mismatch")
    return result


def _existing_terminal() -> dict[str, Any] | None:
    events = read_state()
    if not events or events[-1]["state"] not in _TERMINAL_STATES:
        return None
    if events[-1]["state"] == "judge_execution_failed":
        incident = _load_json(INCIDENT_DIR / "incident.json")
        unsigned_incident = dict(incident)
        incident_sha = unsigned_incident.pop("sha256", None)
        actual = {
            path.name for path in INCIDENT_DIR.iterdir()
            if path.is_file() or path.is_symlink()
        }
        if (
            actual != {"incident.json"}
            or incident_sha != canonical_sha256(unsigned_incident)
            or incident_sha != events[-1]["evidence"].get("incident_sha256")
            or sha256_file(INCIDENT_DIR / "incident.json")
            != hashlib.sha256(_canonical_bytes(incident)).hexdigest()
        ):
            raise T3V2SuccessorError("attempt-2 incident backlink mismatch")
        return incident
    result = _load_published_result()
    if (
        result is None
        or result["status"] != events[-1]["state"]
        or result["identity_sha256"] != events[-1]["identity_sha256"]
        or result["sha256"] != events[-1]["evidence"].get("result_sha256")
    ):
        raise T3V2SuccessorError("attempt-2 result backlink mismatch")
    return result


def run_once(*, data_root: str | Path | None = None) -> dict[str, Any]:
    existing = _existing_terminal()
    if existing is not None:
        return existing
    _assert_clean()
    with SuccessorCoordinatorLock():
        existing = _existing_terminal()
        if existing is not None:
            return existing
        events = read_state()
        if events and events[-1]["state"] == "judge_call_committed":
            try:
                result = _load_published_result()
            except Exception as exc:
                return _record_execution_failure(
                    identity_sha256=events[-1]["identity_sha256"],
                    reason="published_result_invalid",
                    exception=exc,
                )
            if result is not None:
                if result["identity_sha256"] != events[-1]["identity_sha256"]:
                    return _record_execution_failure(
                        identity_sha256=events[-1]["identity_sha256"],
                        reason="published_result_identity_mismatch",
                    )
                append_state(
                    result["status"],
                    identity_sha256=events[-1]["identity_sha256"],
                    evidence={"result_sha256": result["sha256"]},
                )
                return result
            return _record_execution_failure(
                identity_sha256=events[-1]["identity_sha256"],
                reason="judge_call_interrupted",
            )

        predecessor = verify_attempt1()
        dependency = inspect_judge_v2_dependency()
        if dependency["status"] != "ready":
            raise T3V2SuccessorError("invest_lab_byte_stable_judge_v2_unavailable")
        authorization = build_authorization()
        identity = build_identity(
            producer_commit=current_commit(), authorization=authorization
        )
        validate_identity(identity, authorization)
        if predecessor["candidate"]["sha256"] != identity["candidate_sha256"]:
            raise T3V2SuccessorError("attempt-2 candidate backlink mismatch")
        precall = prepare_precall(identity=identity, data_root=data_root)

        _publish_and_verify(AUTHORIZATION_DIR, {"authorization.json": authorization})
        _publish_and_verify(DEPENDENCY_DIR, {"report.json": dependency})
        _publish_and_verify(IDENTITY_DIR, {"attempt.json": identity})
        _publish_and_verify(PRECALL_DIR, {"envelope.json": precall.envelope})

        events = read_state()
        if not events:
            append_state(
                "identity_sealed",
                identity_sha256=identity["sha256"],
                evidence={
                    "authorization_sha256": authorization["sha256"],
                    "attempt1_incident_sha256": ATTEMPT1_INCIDENT_SHA256,
                },
            )
            append_state(
                "preflight_passed",
                identity_sha256=identity["sha256"],
                evidence={"precall_sha256": precall.envelope["sha256"]},
            )
        elif events[-1]["state"] == "identity_sealed":
            append_state(
                "preflight_passed",
                identity_sha256=identity["sha256"],
                evidence={"precall_sha256": precall.envelope["sha256"]},
            )
        elif events[-1]["state"] != "preflight_passed":
            raise T3V2SuccessorError("attempt-2 state cannot enter judge call")

        append_state(
            "judge_call_committed",
            identity_sha256=identity["sha256"],
            evidence={
                "precall_sha256": precall.envelope["sha256"],
                "request_sha256": precall.envelope["request_sha256"],
                "judge_commit": V2_PINNED_JUDGE_COMMIT,
            },
        )
        try:
            raw = precall.judge(
                precall.request,
                precall.judge_offered,
                precall.market_payload,
                _iterations_for_test=1,
            )
            golden = load_golden()
            result, artifacts = _build_result(
                identity=identity,
                authorization=authorization,
                precall=precall,
                raw=raw,
                golden=golden,
            )
            published = {**artifacts, "result.json": result}
            if result["status"] == "candidate_identity_mismatch":
                published["blocker.json"] = _build_mismatch_blocker(result)
            _publish_and_verify(PARITY_DIR, published)
            append_state(
                result["status"],
                identity_sha256=identity["sha256"],
                evidence={"result_sha256": result["sha256"]},
            )
            return result
        except Exception as exc:
            if (PARITY_DIR / "result.json").exists():
                raise
            return _record_execution_failure(
                identity_sha256=identity["sha256"],
                reason="judge_execution_failed",
                exception=exc,
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--formal-execution", action="store_true")
    args = parser.parse_args(argv)
    if args.formal_execution:
        raise T3V2SuccessorError(
            "attempt 2 is engineering parity only; formal execution is prohibited"
        )
    result = run_once(data_root=args.data_root)
    print(json.dumps({"status": result["status"], "sha256": result["sha256"]}))
    return 0 if result["status"] == "parity_passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ATTEMPT1_FILE_SHA256", "ATTEMPT1_INCIDENT_SHA256",
    "ATTEMPT1_SEAL_COMMIT", "ATTEMPT1_TERMINAL_EVENT_SHA256", "ATTEMPT_DIR",
    "ATTEMPT_ID", "AUTHORIZATION_DIR", "DEPENDENCY_DIR", "IDENTITY_DIR",
    "INCIDENT_DIR", "PARITY_DIR", "PRECALL_DIR", "STATE_PATH", "PrecallInputs",
    "append_state", "build_authorization", "build_identity", "current_commit", "main",
    "prepare_precall", "read_state", "restore_offered_frame", "run_once",
    "validate_authorization", "validate_identity", "validate_result", "verify_attempt1",
]
