"""Append-only event ledger for the single PIT-financial MVP trial."""

from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping

EVENT_SCHEMA = "invest_ml.financial_screen_event/v1"
EVENT_LEDGER = Path(__file__).resolve().parents[2] / "notes" / "mvp-runs" / "financial-screen-events.jsonl"
RUN_STATUSES = frozenset({"started", "completed", "execution_failed"})
DECISIONS = frozenset({"not_evaluated", "screen_pass_not_verdict", "screen_fail"})
TRIAL_NUMBER = 28
TRIAL_COUNT = "27 -> 28"
PREDECESSOR_SCHEMA = "invest_ml.rank_target/v1"
PREDECESSOR_COUNT = "26 -> 27"
TRIAL28_INCIDENT_SCHEMA = "invest_ml.financial_screen_incident/v1"


class FinancialEventError(RuntimeError):
    """The event stream is inconsistent or cannot be appended safely."""


def read_events(path: Path = EVENT_LEDGER) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise FinancialEventError(
                f"invalid event JSON at {path}:{line_number}: {exc}"
            ) from exc
        if not isinstance(event, dict):
            raise FinancialEventError(f"event at {path}:{line_number} is not an object")
        events.append(event)
    return events


def _transition_error(events: list[Mapping[str, Any]]) -> str | None:
    if not events:
        return "empty_event_group"
    statuses = [event.get("run_status") for event in events]
    if statuses[0] != "started":
        return "missing_initial_started"
    if statuses.count("started") != 1:
        return "duplicate_started"
    terminal = [status for status in statuses if status in {"completed", "execution_failed"}]
    if len(terminal) > 1:
        return "duplicate_terminal"
    if any(status not in RUN_STATUSES for status in statuses):
        return "invalid_run_status"
    if len(statuses) > 2 or (len(statuses) == 2 and statuses[1] not in terminal):
        return "invalid_state_transition"
    identities = {
        json.dumps(event.get("identity"), sort_keys=True, ensure_ascii=False)
        for event in events
    }
    if len(identities) > 1:
        return "identity_conflict"
    return None


def project_events(events: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[Mapping[str, Any]]] = {}
    invalid_without_id: list[dict[str, Any]] = []
    for event in events:
        trial_id = event.get("trial_id")
        if not isinstance(trial_id, str) or not trial_id:
            invalid_without_id.append(
                {"status": "invalid", "reason": "missing_trial_id", "event": dict(event)}
            )
            continue
        groups.setdefault(trial_id, []).append(event)

    rows = invalid_without_id
    for trial_id, group in groups.items():
        error = _transition_error(group)
        if error:
            rows.append(
                {
                    "trial_id": trial_id,
                    "status": "invalid",
                    "reason": error,
                    "event_count": len(group),
                }
            )
            continue
        terminal = group[-1]
        rows.append(
            {
                "trial_id": trial_id,
                "status": "financial_screen",
                "run_status": terminal["run_status"],
                "decision": terminal.get("decision"),
                "basic_strategy_success": terminal.get("basic_strategy_success"),
                "counts_as_trial": True,
                "trial_count": terminal.get("trial_count"),
                "event_count": len(group),
                "created_at": terminal.get("created_at"),
                "schema": EVENT_SCHEMA,
            }
        )
    return rows


def _parse_transition(value: Any) -> tuple[int, int] | None:
    if not isinstance(value, str) or "->" not in value:
        return None
    left, right = (part.strip() for part in value.split("->", 1))
    if not left.isdigit() or not right.isdigit():
        return None
    return int(left), int(right)


def verify_predecessor(records_root: Path, events: list[Mapping[str, Any]]) -> None:
    predecessors: list[Path] = []
    later: list[tuple[Path, tuple[int, int]]] = []
    for path in sorted(records_root.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        transition = _parse_transition(record.get("trial_count"))
        if record.get("schema") == PREDECESSOR_SCHEMA and record.get("trial_count") == PREDECESSOR_COUNT:
            predecessors.append(path)
        if (
            transition
            and transition[1] > 27
            and record.get("schema") != TRIAL28_INCIDENT_SCHEMA
            and bool(record.get("counts_as_trial", True))
        ):
            later.append((path, transition))
    if len(predecessors) != 1:
        raise FinancialEventError(
            f"expected one rank_target/v1 predecessor 26 -> 27, found {len(predecessors)}"
        )
    if later:
        raise FinancialEventError(f"found spending records after trial 27: {later}")

    projected = project_events(events)
    if any(row["status"] == "invalid" for row in projected):
        raise FinancialEventError("event ledger contains invalid trial groups")
    if projected:
        raise FinancialEventError(
            "financial trial 28 already has an event; refusing a second started event"
        )


def verify_trial29_predecessor(
    records_root: Path,
    events: list[Mapping[str, Any]],
    *,
    trial_id: str,
    trial_count: str,
) -> None:
    """Require the single failed Trial 28 before an authorised Trial 29."""
    predecessors: list[Path] = []
    later: list[tuple[Path, tuple[int, int]]] = []
    for path in sorted(records_root.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        transition = _parse_transition(record.get("trial_count"))
        if (
            record.get("schema") == PREDECESSOR_SCHEMA
            and record.get("trial_count") == PREDECESSOR_COUNT
        ):
            predecessors.append(path)
        if (
            transition
            and transition[1] > 27
            and record.get("schema") != TRIAL28_INCIDENT_SCHEMA
            and bool(record.get("counts_as_trial", True))
        ):
            later.append((path, transition))
    if len(predecessors) != 1:
        raise FinancialEventError(
            f"expected one rank_target/v1 predecessor 26 -> 27, found {len(predecessors)}"
        )
    if later:
        raise FinancialEventError(f"found standalone spending records after trial 27: {later}")
    projected = project_events(events)
    if any(row["status"] == "invalid" for row in projected):
        raise FinancialEventError("event ledger contains invalid trial groups")
    if any(event.get("trial_id") == trial_id for event in events):
        raise FinancialEventError("Trial 29 already has an event")
    if len(projected) != 1:
        raise FinancialEventError("Trial 29 requires exactly one prior financial trial")
    prior = projected[0]
    if (
        prior.get("trial_id") != "financial-levels-trial28"
        or prior.get("trial_count") != "27 -> 28"
        or prior.get("run_status") != "execution_failed"
    ):
        raise FinancialEventError(
            "Trial 29 requires terminal execution_failed Trial 28 as predecessor"
        )
    if trial_id != "financial-levels-trial29-reproduction" or trial_count != "28 -> 29":
        raise FinancialEventError("Trial 29 successor identity is invalid")


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    with lock_path.open("a", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _validate_event(event: Mapping[str, Any]) -> None:
    if event.get("schema") != EVENT_SCHEMA:
        raise FinancialEventError("event schema mismatch")
    if event.get("run_status") not in RUN_STATUSES:
        raise FinancialEventError("invalid run_status")
    if event.get("decision") not in DECISIONS:
        raise FinancialEventError("invalid decision")
    success = event.get("basic_strategy_success")
    if success not in (True, False, None):
        raise FinancialEventError("basic_strategy_success must be true, false, or null")
    expected = {
        "started": ("not_evaluated", None),
        "execution_failed": ("not_evaluated", None),
        "completed_pass": ("screen_pass_not_verdict", True),
        "completed_fail": ("screen_fail", False),
    }
    key = (
        event["run_status"]
        if event["run_status"] != "completed"
        else f"completed_{'pass' if success is True else 'fail'}"
    )
    if expected.get(key) != (event["decision"], success):
        raise FinancialEventError("run_status/decision/success combination is invalid")


def _append(path: Path, event: Mapping[str, Any]) -> None:
    _validate_event(event)
    payload = json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    with path.open("a", encoding="utf-8", newline="") as handle:
        handle.write(payload + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def append_started(
    event: Mapping[str, Any],
    *,
    records_root: Path,
    path: Path = EVENT_LEDGER,
) -> None:
    with _locked(path):
        current = read_events(path)
        verify_predecessor(records_root, current)
        if event.get("run_status") != "started" or event.get("trial_count") != TRIAL_COUNT:
            raise FinancialEventError("started event must atomically claim trial 27 -> 28")
        _append(path, event)


def append_trial29_started(
    event: Mapping[str, Any],
    *,
    records_root: Path,
    path: Path = EVENT_LEDGER,
) -> None:
    """Atomically claim the explicitly authorised 28 -> 29 reproduction."""
    with _locked(path):
        current = read_events(path)
        verify_trial29_predecessor(
            records_root,
            current,
            trial_id=str(event.get("trial_id", "")),
            trial_count=str(event.get("trial_count", "")),
        )
        if event.get("run_status") != "started":
            raise FinancialEventError("Trial 29 event must start with started")
        _append(path, event)


def append_terminal(event: Mapping[str, Any], *, path: Path = EVENT_LEDGER) -> None:
    with _locked(path):
        current = read_events(path)
        trial_id = event.get("trial_id")
        group = [row for row in current if row.get("trial_id") == trial_id]
        if len(group) != 1 or group[0].get("run_status") != "started":
            raise FinancialEventError("terminal event requires exactly one started event")
        if event.get("run_status") not in {"completed", "execution_failed"}:
            raise FinancialEventError("terminal event has invalid status")
        if event.get("identity") != group[0].get("identity"):
            raise FinancialEventError("terminal event identity differs from started")
        _append(path, event)


__all__ = [
    "DECISIONS",
    "EVENT_LEDGER",
    "EVENT_SCHEMA",
    "FinancialEventError",
    "RUN_STATUSES",
    "TRIAL_COUNT",
    "TRIAL_NUMBER",
    "append_started",
    "append_trial29_started",
    "append_terminal",
    "project_events",
    "read_events",
    "verify_predecessor",
    "verify_trial29_predecessor",
]
