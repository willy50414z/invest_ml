"""Outcome-blind temporal applicability manifest for prospective T1-v2.

The frozen universe identity never changes.  This module only determines when
each frozen member and source can be evaluated.  Missing evidence remains a
blocking classification; it is never converted into a smaller universe.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


SCHEMA = "invest_ml.temporal_applicability/v1"
LIFECYCLE_STATUSES = frozenset(
    {
        "pre_window_delisted",
        "post_window_listed",
        "listed_during_window",
        "tradable_overlap",
        "unverifiable",
    }
)
SOURCE_STATUSES = frozenset(
    {
        "applicable",
        "source_not_started",
        "zero_activity_attested",
        "missing_or_incomplete",
        "unverifiable",
    }
)
PASS_CEILING = "qualified_pass"
EXPECTED_MEMBER_COUNT = 300
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SYMBOL_RE = re.compile(r"^[0-9A-Z]{4,6}$")
_SECRET_RE = re.compile(
    r"(?:postgres(?:ql)?://|password\s*[=:]|token\s*[=:]|secret\s*[=:])",
    re.IGNORECASE,
)

# 2026-09-02 使用者裁示的唯一 price-breakpoint 封閉集合。任何擴張、改日或
# 改事件型別都必須另立 change，不能由 producer 從新的 price bytes 自動推導。
APPROVED_PRICE_BREAKPOINTS = frozenset(
    {
        ("1269", "listed", "2016-08-29"),
        ("1271", "listed", "2021-01-18"),
        ("1293", "listed", "2021-10-29"),
        ("1343", "listed", "2021-03-25"),
        ("1480", "listed", "2023-10-27"),
        ("1818", "listed", "2014-11-19"),
        ("1819", "listed", "2015-06-24"),
        ("1573", "delisted", "2008-04-21"),
        ("1577", "delisted", "2011-01-28"),
        ("1585", "delisted", "2025-05-26"),
        ("1757", "delisted", "2016-03-21"),
        ("1794", "delisted", "2008-02-18"),
        ("1814", "delisted", "2019-10-23"),
        ("1816", "delisted", "2015-07-09"),
        ("1818", "delisted", "2018-05-30"),
        ("1819", "delisted", "2019-07-04"),
        ("2056", "delisted", "2012-11-19"),
    }
)


class ApplicabilityError(RuntimeError):
    """The manifest is incomplete, inconsistent, mutable, or unsafe."""


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _members_sha256(members: Sequence[str]) -> str:
    return _sha256_bytes("\n".join(sorted(members)).encode("utf-8"))


def _payload_sha256(payload: Mapping[str, Any]) -> str:
    body = {key: copy.deepcopy(value) for key, value in payload.items() if key != "sha256"}
    return _sha256_bytes(_canonical_json(body).encode("utf-8"))


def _iso(value: Any) -> date:
    if not isinstance(value, str):
        raise ApplicabilityError(f"expected ISO date string, got {type(value).__name__}")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ApplicabilityError(f"invalid ISO date: {value!r}") from exc
    if parsed.isoformat() != value:
        raise ApplicabilityError(f"non-canonical ISO date: {value!r}")
    return parsed


def _window(value: Sequence[str]) -> tuple[date, date]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ApplicabilityError("window must be a two-element array")
    lo, hi = (_iso(item) for item in value)
    if lo >= hi:
        raise ApplicabilityError("window must be non-empty and half-open")
    return lo, hi


def _entry_interval(entry: Mapping[str, Any] | None) -> tuple[date, date] | None:
    if not isinstance(entry, Mapping):
        return None
    first = entry.get("first")
    last = entry.get("last")
    if first is None or last is None:
        return None
    lo = _iso(first)
    hi = _iso(last) + timedelta(days=1)
    return (lo, hi) if lo < hi else None


def intersect_intervals(*intervals: tuple[date, date] | None) -> tuple[date, date] | None:
    """Intersect half-open intervals; ``None`` means no provable interval."""
    if not intervals or any(interval is None for interval in intervals):
        return None
    lo = max(interval[0] for interval in intervals if interval is not None)
    hi = min(interval[1] for interval in intervals if interval is not None)
    return (lo, hi) if lo < hi else None


def _event_identity(event: Mapping[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(event.get("symbol", "")),
        str(event.get("event_type", "")),
        str(event.get("event_date", "")),
        str(event.get("provenance", "")),
    )


def classify_lifecycle(
    symbol: str,
    *,
    evaluation_window: Sequence[str],
    price_entry: Mapping[str, Any] | None,
    listing_events: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Classify one frozen member without using absence of price as evidence."""
    lo, hi = _window(evaluation_window)
    relevant = [event for event in listing_events if str(event.get("symbol")) == symbol]
    listed = sorted(
        _iso(event["event_date"])
        for event in relevant
        if event.get("event_type") == "listed"
    )
    delisted = sorted(
        _iso(event["event_date"])
        for event in relevant
        if event.get("event_type") == "delisted"
    )
    price_interval = _entry_interval(price_entry)
    price_overlap = intersect_intervals((lo, hi), price_interval)

    if listed and lo <= listed[0] < hi:
        status = "listed_during_window"
        lifecycle_interval = (listed[0], min(delisted[-1] + timedelta(days=1), hi)) if delisted else (listed[0], hi)
    elif price_overlap is not None:
        status = "tradable_overlap"
        lifecycle_interval = price_overlap
    elif delisted and delisted[-1] < lo:
        status = "pre_window_delisted"
        lifecycle_interval = None
    elif listed and listed[0] >= hi:
        status = "post_window_listed"
        lifecycle_interval = None
    else:
        status = "unverifiable"
        lifecycle_interval = None

    return {
        "symbol": symbol,
        "status": status,
        "evaluation_window": [lo.isoformat(), hi.isoformat()],
        "effective_interval": (
            [lifecycle_interval[0].isoformat(), lifecycle_interval[1].isoformat()]
            if lifecycle_interval is not None
            else None
        ),
        "price_presence": (
            [price_interval[0].isoformat(), price_interval[1].isoformat()]
            if price_interval is not None
            else None
        ),
        "listing_event_identities": [list(_event_identity(event)) for event in relevant],
    }


def classify_source(
    lifecycle: Mapping[str, Any],
    *,
    source: str,
    source_entry: Mapping[str, Any] | None,
    source_availability: Sequence[str] | None,
    zero_activity_attested: bool = False,
    activation_lag_days: int = 0,
) -> dict[str, Any]:
    evaluation = _window(lifecycle["evaluation_window"])
    lifecycle_interval = (
        _window(lifecycle["effective_interval"])
        if lifecycle.get("effective_interval") is not None
        else None
    )
    availability = _window(source_availability) if source_availability is not None else None
    entry_interval = _entry_interval(source_entry)
    if type(activation_lag_days) is not int or activation_lag_days < 0:
        raise ApplicabilityError("source activation lag must be a non-negative integer")
    eligible_from: date | None = None
    if lifecycle_interval is not None and activation_lag_days:
        listed_dates = [
            _iso(identity[2])
            for identity in lifecycle.get("listing_event_identities", [])
            if isinstance(identity, list) and len(identity) == 4 and identity[1] == "listed"
        ]
        price_presence = lifecycle.get("price_presence")
        if listed_dates:
            anchor = min(listed_dates)
        elif isinstance(price_presence, list) and len(price_presence) == 2:
            anchor = _iso(price_presence[0])
        else:
            anchor = lifecycle_interval[0]
        eligible_from = anchor + timedelta(days=activation_lag_days)
        lifecycle_interval = intersect_intervals(
            lifecycle_interval,
            (eligible_from, lifecycle_interval[1]),
        )
    effective = intersect_intervals(evaluation, lifecycle_interval, availability)

    if lifecycle.get("status") in {"pre_window_delisted", "post_window_listed"}:
        status = "source_not_started"
    elif lifecycle.get("status") == "unverifiable" or availability is None:
        status = "unverifiable"
    elif effective is None:
        status = "source_not_started"
    elif zero_activity_attested:
        status = "zero_activity_attested"
    elif entry_interval is not None and intersect_intervals(effective, entry_interval) is not None:
        status = "applicable"
    else:
        status = "missing_or_incomplete"

    return {
        "symbol": lifecycle["symbol"],
        "source": source,
        "status": status,
        "evaluation_window": [evaluation[0].isoformat(), evaluation[1].isoformat()],
        "source_availability": (
            [availability[0].isoformat(), availability[1].isoformat()]
            if availability is not None
            else None
        ),
        "effective_interval": (
            [effective[0].isoformat(), effective[1].isoformat()]
            if effective is not None
            else None
        ),
        "source_entry": copy.deepcopy(dict(source_entry)) if isinstance(source_entry, Mapping) else None,
        "zero_activity_attested": bool(zero_activity_attested),
        "activation_lag_days": activation_lag_days,
        "eligible_from": eligible_from.isoformat() if eligible_from is not None else None,
    }


def _sanitised_listing_events(events: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    allowed = {
        "symbol",
        "event_type",
        "event_date",
        "provenance",
        "market",
        "source_file",
        "source_sha256",
        "corroboration",
        "note",
    }
    rows = [{key: copy.deepcopy(value) for key, value in event.items() if key in allowed} for event in events]
    return sorted(rows, key=_event_identity)


def build_manifest(
    *,
    universe: Mapping[str, Any],
    windows: Mapping[str, Sequence[str]],
    sources: Sequence[str],
    windowed_sources: Mapping[str, Mapping[str, Mapping[str, Any] | None]],
    source_availability: Mapping[str, Sequence[str] | None],
    source_activation_lag_days: Mapping[str, int] | None = None,
    listing_events: Sequence[Mapping[str, Any]],
    evidence_files: Sequence[Mapping[str, str]],
    zero_activity_attestations: Iterable[tuple[str, str]] = (),
    created_at: str | None = None,
) -> dict[str, Any]:
    """Build a deterministic manifest; callers publish only after validation."""
    members = [str(item) for item in universe.get("members", [])]
    readiness = windows.get("readiness")
    if readiness is None:
        raise ApplicabilityError("windows.readiness is required")
    events = _sanitised_listing_events(listing_events)
    lifecycle = [
        classify_lifecycle(
            symbol,
            evaluation_window=readiness,
            price_entry=windowed_sources.get(symbol, {}).get("price"),
            listing_events=events,
        )
        for symbol in members
    ]
    by_symbol = {row["symbol"]: row for row in lifecycle}
    attested = set(zero_activity_attestations)
    activation_lags = {
        source: int((source_activation_lag_days or {}).get(source, 0))
        for source in sources
    }
    source_rows = [
        classify_source(
            by_symbol[symbol],
            source=source,
            source_entry=windowed_sources.get(symbol, {}).get(source),
            source_availability=source_availability.get(source),
            zero_activity_attested=(symbol, source) in attested,
            activation_lag_days=activation_lags[source],
        )
        for symbol in members
        for source in sources
    ]
    candidates = sorted(
        row["symbol"] for row in lifecycle if row["status"] != "tradable_overlap"
    )
    breakpoint_set = sorted(
        [list(identity[:3]) for identity in map(_event_identity, events) if identity[3] == "price_breakpoint"]
    )
    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "created_at": created_at or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "outcome_blind": True,
        "pass_ceiling": PASS_CEILING,
        "universe": {
            "name": universe.get("name"),
            "member_count": len(members),
            "members": members,
            "members_sha256": universe.get("members_sha256"),
            "artifact_path": universe.get("artifact_path"),
            "artifact_sha256": universe.get("artifact_sha256"),
        },
        "windows": {key: list(value) for key, value in sorted(windows.items())},
        "sources": list(sources),
        "source_availability": {
            key: (list(value) if value is not None else None)
            for key, value in sorted(source_availability.items())
        },
        "source_activation_lag_days": activation_lags,
        "evidence_files": sorted(
            [dict(row) for row in evidence_files], key=lambda row: (row["path"], row.get("locator", ""))
        ),
        "listing_events": events,
        "approved_price_breakpoints": breakpoint_set,
        "approved_price_breakpoints_sha256": _sha256_bytes(
            _canonical_json(breakpoint_set).encode("utf-8")
        ),
        "candidate_symbols": candidates,
        "candidate_symbols_sha256": _members_sha256(candidates),
        "lifecycle": lifecycle,
        "source_applicability": source_rows,
    }
    payload["sha256"] = _payload_sha256(payload)
    return payload


def validate_manifest(
    payload: Mapping[str, Any],
    *,
    expected_members: Sequence[str],
    repo_root: str | Path | None = None,
) -> None:
    if payload.get("schema") != SCHEMA or payload.get("outcome_blind") is not True:
        raise ApplicabilityError("schema or outcome_blind declaration mismatch")
    if payload.get("pass_ceiling") != PASS_CEILING:
        raise ApplicabilityError("applicability manifests must cap readiness at qualified_pass")
    if payload.get("sha256") != _payload_sha256(payload):
        raise ApplicabilityError("manifest sha256 mismatch")
    if _SECRET_RE.search(_canonical_json(payload)):
        raise ApplicabilityError("manifest contains credential-shaped material")

    members = [str(item) for item in expected_members]
    universe = payload.get("universe")
    if not isinstance(universe, Mapping):
        raise ApplicabilityError("universe declaration is missing")
    if len(members) != EXPECTED_MEMBER_COUNT or len(set(members)) != len(members):
        raise ApplicabilityError("expected frozen universe must contain exactly 300 unique members")
    if any(_SYMBOL_RE.fullmatch(symbol) is None for symbol in members):
        raise ApplicabilityError("expected frozen universe contains an invalid symbol")
    if (
        universe.get("member_count") != EXPECTED_MEMBER_COUNT
        or universe.get("members") != members
        or universe.get("members_sha256") != _members_sha256(members)
    ):
        raise ApplicabilityError("frozen 300 accounting or membership digest mismatch")

    windows = payload.get("windows")
    if not isinstance(windows, Mapping) or set(windows) != {"readiness", "train", "select"}:
        raise ApplicabilityError("windows must be the closed readiness/train/select set")
    for value in windows.values():
        _window(value)

    sources = payload.get("sources")
    if not isinstance(sources, list) or not sources or len(set(sources)) != len(sources):
        raise ApplicabilityError("sources must be a non-empty unique list")
    availability = payload.get("source_availability")
    if not isinstance(availability, Mapping) or set(availability) != set(sources):
        raise ApplicabilityError("source availability exact set mismatch")
    for interval in availability.values():
        if interval is not None:
            _window(interval)
    activation_lags = payload.get("source_activation_lag_days")
    if (
        not isinstance(activation_lags, Mapping)
        or set(activation_lags) != set(sources)
        or any(type(value) is not int or value < 0 for value in activation_lags.values())
    ):
        raise ApplicabilityError("source activation lag exact set is invalid")

    events = payload.get("listing_events")
    if not isinstance(events, list):
        raise ApplicabilityError("listing_events must be an array")
    breakpoint_set = {
        identity[:3]
        for identity in map(_event_identity, events)
        if identity[3] == "price_breakpoint"
    }
    if breakpoint_set and breakpoint_set != APPROVED_PRICE_BREAKPOINTS:
        raise ApplicabilityError("price_breakpoint exact set differs from the 2026-09-02 ruling")
    recorded_breakpoints = payload.get("approved_price_breakpoints")
    if recorded_breakpoints != sorted([list(row) for row in breakpoint_set]):
        raise ApplicabilityError("approved_price_breakpoints does not match listing events")
    if payload.get("approved_price_breakpoints_sha256") != _sha256_bytes(
        _canonical_json(recorded_breakpoints).encode("utf-8")
    ):
        raise ApplicabilityError("approved price breakpoint digest mismatch")

    lifecycle = payload.get("lifecycle")
    if not isinstance(lifecycle, list) or [row.get("symbol") for row in lifecycle] != members:
        raise ApplicabilityError("lifecycle exact set or order differs from frozen members")
    if any(row.get("status") not in LIFECYCLE_STATUSES for row in lifecycle):
        raise ApplicabilityError("lifecycle row uses an unknown status")
    candidates = sorted(row["symbol"] for row in lifecycle if row["status"] != "tradable_overlap")
    if payload.get("candidate_symbols") != candidates or payload.get(
        "candidate_symbols_sha256"
    ) != _members_sha256(candidates):
        raise ApplicabilityError("candidate symbol exact set or digest mismatch")

    source_rows = payload.get("source_applicability")
    expected_keys = [(symbol, source) for symbol in members for source in sources]
    if not isinstance(source_rows, list) or [
        (row.get("symbol"), row.get("source")) for row in source_rows
    ] != expected_keys:
        raise ApplicabilityError("source applicability is not the frozen member/source product")
    if any(row.get("status") not in SOURCE_STATUSES for row in source_rows):
        raise ApplicabilityError("source applicability row uses an unknown status")
    for row in source_rows:
        if row.get("activation_lag_days") != activation_lags[row["source"]]:
            raise ApplicabilityError("source row activation lag differs from source contract")
        effective = row.get("effective_interval")
        if effective is not None:
            _window(effective)
        if row["status"] == "source_not_started" and effective is not None:
            raise ApplicabilityError("source_not_started cannot retain an effective interval")
        if row["status"] == "zero_activity_attested" and row.get("zero_activity_attested") is not True:
            raise ApplicabilityError("zero_activity_attested lacks its attestation")

    evidence = payload.get("evidence_files")
    if not isinstance(evidence, list) or not evidence:
        raise ApplicabilityError("at least one evidence file is required")
    for row in evidence:
        if not isinstance(row, Mapping) or set(row) - {"path", "sha256", "locator", "provenance"}:
            raise ApplicabilityError("evidence file row has an open or invalid shape")
        if not isinstance(row.get("path"), str) or not isinstance(row.get("locator"), str):
            raise ApplicabilityError("evidence path and locator are required")
        if not isinstance(row.get("provenance"), str) or not row["provenance"]:
            raise ApplicabilityError("evidence provenance is required")
        if not isinstance(row.get("sha256"), str) or _SHA256_RE.fullmatch(row["sha256"]) is None:
            raise ApplicabilityError("evidence sha256 is invalid")
        if repo_root is not None:
            root = Path(repo_root).resolve()
            target = (root / row["path"]).resolve(strict=True)
            try:
                target.relative_to(root)
            except ValueError as exc:
                raise ApplicabilityError("evidence path escapes repository") from exc
            if target.is_symlink() or not target.is_file() or _sha256_file(target) != row["sha256"]:
                raise ApplicabilityError("evidence bytes drifted")


def evaluate_manifest(
    payload: Mapping[str, Any],
    *,
    expected_members: Sequence[str],
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    validate_manifest(payload, expected_members=expected_members, repo_root=repo_root)
    blockers = [
        {"symbol": row["symbol"], "status": row["status"], "surface": "lifecycle"}
        for row in payload["lifecycle"]
        if row["status"] == "unverifiable"
    ]
    blockers.extend(
        {
            "symbol": row["symbol"],
            "source": row["source"],
            "status": row["status"],
            "surface": "source",
        }
        for row in payload["source_applicability"]
        if row["status"] in {"missing_or_incomplete", "unverifiable"}
    )
    return {
        "ok": not blockers,
        "decision": "go" if not blockers else "no_go",
        "pass_ceiling": PASS_CEILING,
        "frozen_member_count": EXPECTED_MEMBER_COUNT,
        "blockers": blockers,
    }


def publish_manifest(path: str | Path, payload: Mapping[str, Any]) -> Path:
    """Publish one immutable manifest with no-clobber and fsync semantics."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(target, flags, 0o644)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            target.unlink()
        except OSError:
            pass
        raise
    return target


__all__ = [
    "APPROVED_PRICE_BREAKPOINTS",
    "ApplicabilityError",
    "EXPECTED_MEMBER_COUNT",
    "LIFECYCLE_STATUSES",
    "PASS_CEILING",
    "SCHEMA",
    "SOURCE_STATUSES",
    "build_manifest",
    "classify_lifecycle",
    "classify_source",
    "evaluate_manifest",
    "intersect_intervals",
    "publish_manifest",
    "validate_manifest",
]
