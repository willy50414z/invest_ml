from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from invest_ml.feature.universe import load_universe_artifact
from invest_ml.train import coverage_gate
from invest_ml.train.lending_zero_activity import LENDING_AUDIT_PATH, SCHEMA, resolve_audit
from invest_ml.train.t1_residual_readiness import manifest_payload_sha256
from invest_ml.train.universe_input import FROZEN_UNIVERSE_FILE, UniverseSelection

WINDOW = ("2014-06-01", "2022-01-01")

# Independent test-only oracle from the reviewed DB evidence.  Deliberately not
# derived from the committed artifact: missing, duplicated, or substituted rows
# in that artifact must make the integration test fail.
EXPECTED_ZERO_ACTIVITY = frozenset(
    {
        "1107", "1213", "1259", "1260", "1269", "1271", "1293", "1311",
        "1333", "1343", "1413", "1418", "1435", "1441", "1443", "1465",
        "1468", "1469", "1480", "1523", "1573", "1577", "1585", "1594",
        "1606", "1742", "1757", "1780", "1794", "1805", "1807", "1813",
        "1814", "1816", "1818", "1819", "2025", "2056",
    }
)


def _universe(*, members_sha256: str = "a" * 64) -> UniverseSelection:
    return UniverseSelection(
        members=["1111", "2222", "3333"],
        source="frozen",
        name="fixture-universe",
        combined_sha256="b" * 64,
        path="universe/fixture.json",
        verified=True,
        members_sha256=members_sha256,
    )


def _valid_payload() -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "manifest_id": "fixture-audit-v1",
        "sha256_scope": "canonical JSON excluding top-level sha256",
        "ruling": {"fixture": True},
        "applies_to": {
            "workflow": "T1",
            "source": "lending",
            "panel_window": list(WINDOW),
            "universe": {
                "name": "fixture-universe",
                "member_count": 3,
                "members_sha256": "a" * 64,
            },
        },
        "generation_integrity": {
            "read_only": True,
            "single_transaction": True,
            "isolation_level": "repeatable read",
            "statement_count": 7,
        },
        "provenance": {"fixture": True},
        "db_snapshot": {
            "total_rows": 100,
            "zero_volume_rows": 0,
            "distinct_stock_id": 20,
            "volume_min": 1,
            "volume_max": 400000,
            "min_date": "2001-03-18",
            "max_date": "2026-07-31",
        },
        "scan": {
            "candidates_scanned": 3,
            "members_with_lending_rows": 2,
            "materialize_gap_candidates": [],
        },
        "symbol_count": 1,
        "symbols": [
            {
                "symbol": "3333",
                "lending_raw_rows_all_time": 0,
                "lending_raw_rows_in_tradable_span": 0,
                "price_tradable_span": ["2005-01-03", "2020-12-31"],
                "price_bars": 100,
                "other_finmind_presence": {
                    "holding_shares_per": True,
                    "margin_short_sale_suspension": False,
                    "trading_daily_report": False,
                },
            }
        ],
        "review_trigger": ["fixture source changes"],
    }
    payload["sha256"] = manifest_payload_sha256(payload)
    return payload


def _set(payload: dict[str, Any], path: str, value: Any) -> None:
    target: Any = payload
    parts = path.split(".")
    for part in parts[:-1]:
        target = target[int(part)] if isinstance(target, list) else target[part]
    if isinstance(target, list):
        target[int(parts[-1])] = value
    else:
        target[parts[-1]] = value


def _write(path: Path, payload: Any, *, rehash: bool = True) -> None:
    if rehash and isinstance(payload, dict):
        payload["sha256"] = manifest_payload_sha256(payload)
    path.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")


def _resolve_payload(
    tmp_path: Path,
    payload: dict[str, Any],
    *,
    universe: UniverseSelection | None = None,
    rehash: bool = True,
) -> Any:
    path = tmp_path / "audit.json"
    _write(path, payload, rehash=rehash)
    return resolve_audit(
        universe=_universe() if universe is None else universe,
        window=WINDOW,
        audit_path=path,
    )


def test_valid_synthetic_audit_resolves_allowed_symbol(tmp_path: Path) -> None:
    resolution = _resolve_payload(tmp_path, _valid_payload())
    assert resolution.ok is True
    assert resolution.reason == "ok"
    assert resolution.symbols == frozenset({"3333"})
    assert all(resolution.checks.values())


def test_symbol_outside_universe_fails_closed(tmp_path: Path) -> None:
    payload = _valid_payload()
    payload["symbols"][0]["symbol"] = "9999"
    resolution = _resolve_payload(tmp_path, payload)
    assert resolution.ok is False
    assert resolution.reason == "symbol_not_in_universe"
    assert resolution.symbols == frozenset()


def test_nonzero_raw_count_fails_closed(tmp_path: Path) -> None:
    payload = _valid_payload()
    payload["symbols"][0]["lending_raw_rows_all_time"] = 3
    resolution = _resolve_payload(tmp_path, payload)
    assert resolution.ok is False
    assert resolution.reason == "symbol_raw_count_not_zero"
    assert resolution.symbols == frozenset()


def test_sha256_tampering_fails_closed(tmp_path: Path) -> None:
    payload = _valid_payload()
    payload["symbols"][0]["price_bars"] = 101
    resolution = _resolve_payload(tmp_path, payload, rehash=False)
    assert resolution.ok is False
    assert resolution.reason == "audit_sha256_mismatch"
    assert resolution.symbols == frozenset()


def test_membership_sha_mismatch_fails_closed(tmp_path: Path) -> None:
    resolution = _resolve_payload(
        tmp_path,
        _valid_payload(),
        universe=_universe(members_sha256="c" * 64),
    )
    assert resolution.ok is False
    assert resolution.reason == "applies_to_mismatch"
    assert resolution.checks["applies_to.universe.members_sha256"] is False
    assert resolution.symbols == frozenset()


def test_zero_volume_foundation_failure_fails_closed(tmp_path: Path) -> None:
    payload = _valid_payload()
    payload["db_snapshot"]["zero_volume_rows"] = 1
    resolution = _resolve_payload(tmp_path, payload)
    assert resolution.ok is False
    assert resolution.reason == "db_snapshot_inconsistent"
    assert resolution.checks["db_snapshot.zero_volume_rows.foundation"] is False
    assert resolution.symbols == frozenset()


@pytest.mark.parametrize(
    ("case", "expected_reason"),
    [
        ("unavailable", "audit_unavailable"),
        ("unreadable", "audit_unreadable"),
        ("schema", "audit_schema_mismatch"),
        ("self", "audit_self_inconsistent"),
        ("sha", "audit_sha256_mismatch"),
        ("universe", "universe_unavailable"),
        ("applies", "applies_to_mismatch"),
        ("integrity", "generation_integrity_unverified"),
        ("snapshot", "db_snapshot_inconsistent"),
        ("scan", "scan_inconsistent"),
        ("gap", "materialize_gap_present"),
        ("symbol", "symbol_not_in_universe"),
        ("raw", "symbol_raw_count_not_zero"),
    ],
)
def test_every_fail_closed_reason_family_returns_no_symbols(
    tmp_path: Path, case: str, expected_reason: str
) -> None:
    path = tmp_path / "audit.json"
    universe: UniverseSelection | None = _universe()
    if case == "unavailable":
        resolution = resolve_audit(universe=universe, window=WINDOW, audit_path=None)
    elif case == "unreadable":
        path.write_text("not-json", encoding="utf-8")
        resolution = resolve_audit(universe=universe, window=WINDOW, audit_path=path)
    else:
        payload = _valid_payload()
        rehash = True
        if case == "schema":
            payload["schema"] = "wrong"
        elif case == "self":
            payload["manifest_id"] = ""
        elif case == "sha":
            payload["symbols"][0]["price_bars"] = 101
            rehash = False
        elif case == "universe":
            universe = None
        elif case == "applies":
            payload["applies_to"]["workflow"] = "T2"
        elif case == "integrity":
            payload["generation_integrity"]["read_only"] = False
        elif case == "snapshot":
            payload["db_snapshot"]["volume_min"] = 0
        elif case == "scan":
            payload["scan"]["candidates_scanned"] = 4
        elif case == "gap":
            payload["scan"]["materialize_gap_candidates"] = ["1111"]
        elif case == "symbol":
            payload["symbols"][0]["symbol"] = "9999"
        elif case == "raw":
            payload["symbols"][0]["lending_raw_rows_in_tradable_span"] = 1
        _write(path, payload, rehash=rehash)
        resolution = resolve_audit(universe=universe, window=WINDOW, audit_path=path)
    assert resolution.ok is False
    assert resolution.reason == expected_reason
    assert resolution.symbols == frozenset()


@pytest.mark.parametrize(
    ("path", "value", "reason"),
    [
        ("sha256_scope", "all fields", "audit_self_inconsistent"),
        ("review_trigger", [], "audit_self_inconsistent"),
        ("applies_to.panel_window", ["2020-01-01", "bad"], "applies_to_mismatch"),
        ("generation_integrity.isolation_level", "read committed", "generation_integrity_unverified"),
        ("generation_integrity.read_only", False, "generation_integrity_unverified"),
        ("generation_integrity.single_transaction", False, "generation_integrity_unverified"),
        ("generation_integrity.statement_count", 0, "generation_integrity_unverified"),
        ("db_snapshot.total_rows", 0, "db_snapshot_inconsistent"),
        ("db_snapshot.zero_volume_rows", 101, "db_snapshot_inconsistent"),
        ("db_snapshot.max_date", "1999-01-01", "db_snapshot_inconsistent"),
        ("scan.members_with_lending_rows", 1, "scan_inconsistent"),
        ("symbol_count", 2, "scan_inconsistent"),
        ("symbols.0.price_bars", 0, "audit_self_inconsistent"),
        ("symbols.0.price_tradable_span", ["2020-01-02", "2020-01-01"], "audit_self_inconsistent"),
        ("symbols.0.other_finmind_presence.holding_shares_per", 1, "audit_self_inconsistent"),
    ],
)
def test_structural_checks_reject_targeted_invalid_values(
    tmp_path: Path, path: str, value: Any, reason: str
) -> None:
    payload = _valid_payload()
    _set(payload, path, value)
    resolution = _resolve_payload(tmp_path, payload)
    assert resolution.ok is False
    assert resolution.reason == reason
    assert resolution.symbols == frozenset()


def test_duplicate_symbol_fails_as_self_inconsistent(tmp_path: Path) -> None:
    payload = _valid_payload()
    payload["symbols"].append(copy.deepcopy(payload["symbols"][0]))
    payload["symbol_count"] = 2
    payload["scan"]["members_with_lending_rows"] = 1
    resolution = _resolve_payload(tmp_path, payload)
    assert resolution.reason == "audit_self_inconsistent"
    assert resolution.symbols == frozenset()


def _frozen_selection() -> UniverseSelection:
    artifact = load_universe_artifact(FROZEN_UNIVERSE_FILE)
    return UniverseSelection(
        members=list(artifact["members"]),
        source="frozen",
        name=str(artifact["name"]),
        combined_sha256=str(artifact["combined_sha256"]),
        path=str(FROZEN_UNIVERSE_FILE),
        verified=True,
        members_sha256=str(artifact["members_sha256"]),
    )


def _absent_lending_row(symbol: str) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "source": "lending",
        "source_file_absent": True,
        "present": False,
        "rows": 0,
        "first": None,
        "last": None,
        "coverage_status": coverage_gate.UNKNOWN_DAILY_COVERAGE_STATUS,
    }


def test_committed_audit_resolves_exact_independent_38_symbol_oracle() -> None:
    universe = _frozen_selection()
    resolution = resolve_audit(universe=universe, window=WINDOW, audit_path=LENDING_AUDIT_PATH)
    assert resolution.ok is True
    assert resolution.reason == "ok"
    assert resolution.symbols == EXPECTED_ZERO_ACTIVITY
    assert len(resolution.symbols) == 38
    assert resolution.symbols <= set(universe.members)
    assert all(resolution.checks.values())


def test_committed_audit_allows_and_records_all_38_coverage_rows() -> None:
    resolution = resolve_audit(
        universe=_frozen_selection(), window=WINDOW, audit_path=LENDING_AUDIT_PATH
    )
    rows = [_absent_lending_row(symbol) for symbol in sorted(EXPECTED_ZERO_ACTIVITY)]
    result = coverage_gate.evaluate_coverage_table(
        rows,
        window=WINDOW,
        lending_zero_activity=resolution.symbols,
    )
    assert result["lending_zero_activity_passed"] == sorted(EXPECTED_ZERO_ACTIVITY)
    assert all(
        row["coverage_status"] == coverage_gate.LENDING_ZERO_ACTIVITY_STATUS
        for row in result["row_results"]
    )
    assert not any(row["source"] == "lending" for row in result["violations"])


def test_lending_exemption_still_requires_all_seven_row_conditions() -> None:
    row = _absent_lending_row(next(iter(EXPECTED_ZERO_ACTIVITY)))
    row["rows"] = 1
    result = coverage_gate.evaluate_coverage_table(
        [row],
        window=WINDOW,
        lending_zero_activity=EXPECTED_ZERO_ACTIVITY,
    )
    assert result["lending_zero_activity_passed"] == []
    assert result["violations"][0]["source"] == "lending"
    assert result["violations"][0]["ok"] is False
