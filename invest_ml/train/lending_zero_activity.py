"""Validate the frozen T1 lending zero-activity source-evidence artifact.

This module is intentionally pure and database-free.  It is imported by the
T1 runtime, so every malformed, stale, or unavailable artifact must resolve to
an empty exemption set instead of raising and weakening the coverage gate.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from invest_ml.train.t1_residual_readiness import manifest_payload_sha256
from invest_ml.train.universe_input import UniverseSelection

SCHEMA = "invest_ml.lending_zero_activity_audit/v1"
LENDING_AUDIT_PATH = Path(__file__).with_name("t1_lending_zero_activity_audit.json")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_REQUIRED_TOP_LEVEL = {
    "schema",
    "manifest_id",
    "sha256",
    "sha256_scope",
    "ruling",
    "applies_to",
    "generation_integrity",
    "provenance",
    "db_snapshot",
    "scan",
    "symbol_count",
    "symbols",
    "review_trigger",
}


@dataclass(frozen=True)
class LendingZeroActivityResolution:
    """Validated lending exemptions and machine-readable audit diagnostics."""

    ok: bool
    reason: str
    symbols: frozenset[str] = frozenset()
    audit_id: str | None = None
    audit_sha256: str | None = None
    checks: dict[str, bool] = field(default_factory=dict)

    def report(self) -> dict[str, Any]:
        """Return the JSON-ready evidence block embedded in T1 reports."""
        return {
            "ok": self.ok,
            "reason": self.reason,
            "audit_id": self.audit_id,
            "audit_sha256": self.audit_sha256,
            "symbols": sorted(self.symbols),
            "checks": self.checks,
        }


def _is_int(value: Any, *, minimum: int | None = None) -> bool:
    if type(value) is not int:
        return False
    return minimum is None or value >= minimum


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


def _iso_date(value: Any) -> date | None:
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def _result(
    *,
    ok: bool,
    reason: str,
    checks: dict[str, bool],
    payload: dict[str, Any] | None = None,
    symbols: frozenset[str] = frozenset(),
) -> LendingZeroActivityResolution:
    payload = payload or {}
    return LendingZeroActivityResolution(
        ok=ok,
        reason=reason,
        symbols=symbols if ok else frozenset(),
        audit_id=(
            str(payload.get("manifest_id"))
            if isinstance(payload.get("manifest_id"), str)
            else None
        ),
        audit_sha256=(
            str(payload.get("sha256")) if isinstance(payload.get("sha256"), str) else None
        ),
        checks=checks,
    )


def _fail(reason: str, checks: dict[str, bool], payload: dict[str, Any]) -> LendingZeroActivityResolution:
    return _result(ok=False, reason=reason, checks=checks, payload=payload)


def resolve_audit(
    *,
    universe: UniverseSelection | None,
    window: tuple[str, str],
    audit_path: str | Path | None = LENDING_AUDIT_PATH,
) -> LendingZeroActivityResolution:
    """Load and fully validate an audit, returning no exemptions on any failure."""
    checks: dict[str, bool] = {}
    if audit_path is None:
        checks["audit.available"] = False
        return _result(ok=False, reason="audit_unavailable", checks=checks)
    try:
        payload = json.loads(Path(audit_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        checks["audit.available"] = False
        return _result(ok=False, reason="audit_unreadable", checks=checks)
    if not isinstance(payload, dict):
        checks["audit.object"] = False
        return _result(ok=False, reason="audit_schema_mismatch", checks=checks)

    checks["audit.available"] = True
    checks["schema"] = payload.get("schema") == SCHEMA
    checks["required_fields"] = _REQUIRED_TOP_LEVEL <= payload.keys()
    checks["manifest_id"] = isinstance(payload.get("manifest_id"), str) and bool(
        payload.get("manifest_id", "").strip()
    )
    checks["sha256.format"] = _is_sha256(payload.get("sha256"))
    checks["sha256.scope"] = (
        payload.get("sha256_scope") == "canonical JSON excluding top-level sha256"
    )
    triggers = payload.get("review_trigger")
    checks["review_trigger"] = (
        isinstance(triggers, list)
        and bool(triggers)
        and all(isinstance(item, str) and bool(item.strip()) for item in triggers)
    )
    if not checks["schema"] or not checks["required_fields"]:
        return _fail("audit_schema_mismatch", checks, payload)
    if not all(
        checks[key]
        for key in ("manifest_id", "sha256.format", "sha256.scope", "review_trigger")
    ):
        return _fail("audit_self_inconsistent", checks, payload)

    checks["sha256.matches"] = manifest_payload_sha256(payload) == payload["sha256"]
    if not checks["sha256.matches"]:
        return _fail("audit_sha256_mismatch", checks, payload)

    applies = payload.get("applies_to")
    checks["applies_to.object"] = isinstance(applies, dict)
    if not checks["applies_to.object"]:
        return _fail("audit_self_inconsistent", checks, payload)
    assert isinstance(applies, dict)
    applies_universe = applies.get("universe")
    checks["applies_to.universe.object"] = isinstance(applies_universe, dict)
    if not checks["applies_to.universe.object"]:
        return _fail("audit_self_inconsistent", checks, payload)
    assert isinstance(applies_universe, dict)
    checks["applies_to.workflow"] = applies.get("workflow") == "T1"
    checks["applies_to.source"] = applies.get("source") == "lending"
    panel_window = applies.get("panel_window")
    checks["applies_to.panel_window.shape"] = (
        isinstance(panel_window, list)
        and len(panel_window) == 2
        and all(_iso_date(item) is not None for item in panel_window)
        and _iso_date(panel_window[0]) < _iso_date(panel_window[1])
    )
    if universe is None or not universe.members_sha256:
        checks["universe.available"] = False
        return _fail("universe_unavailable", checks, payload)
    checks["universe.available"] = True
    checks["applies_to.universe.name"] = applies_universe.get("name") == universe.name
    checks["applies_to.universe.member_count"] = (
        _is_int(applies_universe.get("member_count"), minimum=1)
        and applies_universe.get("member_count") == len(universe.members)
    )
    checks["applies_to.universe.members_sha256"] = (
        _is_sha256(applies_universe.get("members_sha256"))
        and applies_universe.get("members_sha256") == universe.members_sha256
    )
    checks["applies_to.panel_window"] = panel_window == [window[0], window[1]]
    if not all(
        checks[key]
        for key in (
            "applies_to.workflow",
            "applies_to.source",
            "applies_to.panel_window.shape",
            "applies_to.universe.name",
            "applies_to.universe.member_count",
            "applies_to.universe.members_sha256",
            "applies_to.panel_window",
        )
    ):
        return _fail("applies_to_mismatch", checks, payload)

    integrity = payload.get("generation_integrity")
    checks["generation_integrity.object"] = isinstance(integrity, dict)
    if not checks["generation_integrity.object"]:
        return _fail("generation_integrity_unverified", checks, payload)
    assert isinstance(integrity, dict)
    checks["generation_integrity.isolation_level"] = (
        integrity.get("isolation_level") == "repeatable read"
    )
    checks["generation_integrity.read_only"] = integrity.get("read_only") is True
    checks["generation_integrity.single_transaction"] = (
        integrity.get("single_transaction") is True
    )
    checks["generation_integrity.statement_count"] = _is_int(
        integrity.get("statement_count"), minimum=1
    )
    if not all(v for k, v in checks.items() if k.startswith("generation_integrity.")):
        return _fail("generation_integrity_unverified", checks, payload)

    snapshot = payload.get("db_snapshot")
    checks["db_snapshot.object"] = isinstance(snapshot, dict)
    if not checks["db_snapshot.object"]:
        return _fail("db_snapshot_inconsistent", checks, payload)
    assert isinstance(snapshot, dict)
    for key in ("total_rows", "zero_volume_rows", "distinct_stock_id", "volume_min", "volume_max"):
        checks[f"db_snapshot.{key}.type"] = _is_int(snapshot.get(key), minimum=0)
    if not all(v for k, v in checks.items() if k.startswith("db_snapshot.") and k.endswith(".type")):
        return _fail("db_snapshot_inconsistent", checks, payload)
    total = snapshot["total_rows"]
    zero = snapshot["zero_volume_rows"]
    distinct = snapshot["distinct_stock_id"]
    volume_min = snapshot["volume_min"]
    volume_max = snapshot["volume_max"]
    checks["db_snapshot.total_rows.positive"] = total > 0
    checks["db_snapshot.zero_volume_rows.range"] = 0 <= zero <= total
    checks["db_snapshot.zero_volume_rows.foundation"] = zero == 0
    checks["db_snapshot.distinct_stock_id.range"] = 1 <= distinct <= total
    checks["db_snapshot.volume.range"] = 1 <= volume_min <= volume_max
    min_date = _iso_date(snapshot.get("min_date"))
    max_date = _iso_date(snapshot.get("max_date"))
    checks["db_snapshot.dates"] = min_date is not None and max_date is not None
    checks["db_snapshot.date_order"] = (
        min_date is not None and max_date is not None and min_date <= max_date
    )
    if not all(v for k, v in checks.items() if k.startswith("db_snapshot.")):
        return _fail("db_snapshot_inconsistent", checks, payload)

    scan = payload.get("scan")
    symbol_count = payload.get("symbol_count")
    symbol_rows = payload.get("symbols")
    checks["symbols.list"] = isinstance(symbol_rows, list)
    checks["symbol_count.type"] = _is_int(symbol_count, minimum=0)
    if not checks["symbols.list"] or not checks["symbol_count.type"]:
        return _fail("audit_self_inconsistent", checks, payload)
    assert isinstance(symbol_rows, list) and isinstance(symbol_count, int)
    checks["symbol_count.matches"] = symbol_count == len(symbol_rows)
    checks["scan.object"] = isinstance(scan, dict)
    if not checks["scan.object"] or not checks["symbol_count.matches"]:
        return _fail("scan_inconsistent", checks, payload)
    assert isinstance(scan, dict)
    candidates = scan.get("candidates_scanned")
    with_rows = scan.get("members_with_lending_rows")
    gaps = scan.get("materialize_gap_candidates")
    checks["scan.candidates_scanned"] = (
        _is_int(candidates, minimum=1)
        and candidates == applies_universe["member_count"]
    )
    checks["scan.members_with_lending_rows"] = _is_int(with_rows, minimum=0)
    checks["scan.partition"] = (
        checks["scan.members_with_lending_rows"]
        and with_rows + symbol_count == candidates
    )
    checks["scan.materialize_gap_candidates.type"] = (
        isinstance(gaps, list)
        and all(isinstance(item, str) and bool(item) for item in gaps)
    )
    if checks["scan.materialize_gap_candidates.type"] and gaps:
        checks["scan.materialize_gap_candidates.empty"] = False
        return _fail("materialize_gap_present", checks, payload)
    checks["scan.materialize_gap_candidates.empty"] = gaps == []
    if not all(v for k, v in checks.items() if k.startswith("scan.")):
        return _fail("scan_inconsistent", checks, payload)

    universe_members = set(map(str, universe.members))
    seen: set[str] = set()
    resolved: set[str] = set()
    for index, row in enumerate(symbol_rows):
        prefix = f"symbols[{index}]"
        if not isinstance(row, dict):
            checks[f"{prefix}.object"] = False
            return _fail("audit_self_inconsistent", checks, payload)
        symbol = row.get("symbol")
        checks[f"{prefix}.symbol"] = isinstance(symbol, str) and bool(symbol)
        checks[f"{prefix}.unique"] = checks[f"{prefix}.symbol"] and symbol not in seen
        if not checks[f"{prefix}.symbol"] or not checks[f"{prefix}.unique"]:
            return _fail("audit_self_inconsistent", checks, payload)
        assert isinstance(symbol, str)
        seen.add(symbol)
        checks[f"{prefix}.in_universe"] = symbol in universe_members
        if not checks[f"{prefix}.in_universe"]:
            return _fail("symbol_not_in_universe", checks, payload)
        raw_all = row.get("lending_raw_rows_all_time")
        raw_span = row.get("lending_raw_rows_in_tradable_span")
        checks[f"{prefix}.raw_counts"] = (
            _is_int(raw_all, minimum=0)
            and _is_int(raw_span, minimum=0)
            and raw_all == 0
            and raw_span == 0
        )
        if not checks[f"{prefix}.raw_counts"]:
            return _fail("symbol_raw_count_not_zero", checks, payload)
        span = row.get("price_tradable_span")
        span_ok = (
            isinstance(span, list)
            and len(span) == 2
            and _iso_date(span[0]) is not None
            and _iso_date(span[1]) is not None
            and _iso_date(span[0]) <= _iso_date(span[1])
        )
        checks[f"{prefix}.price_tradable_span"] = span_ok
        checks[f"{prefix}.price_bars"] = _is_int(row.get("price_bars"), minimum=1)
        presence = row.get("other_finmind_presence")
        checks[f"{prefix}.other_finmind_presence"] = (
            isinstance(presence, dict)
            and all(isinstance(key, str) and type(value) is bool for key, value in presence.items())
        )
        if not all(v for k, v in checks.items() if k.startswith(prefix)):
            return _fail("audit_self_inconsistent", checks, payload)
        resolved.add(symbol)

    checks["symbols.complete"] = len(resolved) == symbol_count
    if not checks["symbols.complete"]:
        return _fail("audit_self_inconsistent", checks, payload)
    return _result(
        ok=True,
        reason="ok",
        checks=checks,
        payload=payload,
        symbols=frozenset(resolved),
    )


__all__ = [
    "LENDING_AUDIT_PATH",
    "LendingZeroActivityResolution",
    "SCHEMA",
    "resolve_audit",
]
