"""Outcome-blind source closure for the prospective T1-v2 readiness run.

This module deliberately separates source qualification from materialisation.
It can publish an auditable NO-GO generation without touching market data; a
qualified bundle must pass the source-specific contracts before any caller may
construct a materialisation reconciliation.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from invest_ml.feature.universe import load_universe_artifact
from invest_ml.train import freeze_t1_v2_source_reconciliation as source_reconciliation
from invest_ml.train import t1_v1_failure_baseline
from invest_ml.train import t1_v2_remediation
from invest_ml.train.temporal_applicability import validate_manifest


BASELINE_SCHEMA = "invest_ml.t1_v2_source_closure_baseline/v1"
BUNDLE_SCHEMA = "invest_ml.t1_v2_source_bundle/v1"
CLOSURE_SCHEMA = "invest_ml.t1_v2_source_closure/v1"
BLOCKER_SCHEMA = "invest_ml.t1_v2_source_closure_blocker/v1"
ACTIVE_SCHEMA = "invest_ml.t1_v2_source_closure_active/v1"
HANDOFF_SCHEMA = "invest_ml.t1_v2_parent_handoff/v1"
TRIAL28_HANDOFF_SCHEMA = "invest_ml.trial28_financial_handoff/v1"

REPO_ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_ROOT = REPO_ROOT / "evidence/t1_v2_source_closure"
GENERATION_ROOT = EVIDENCE_ROOT / "generations"
ACTIVE_INDEX_PATH = EVIDENCE_ROOT / "active-index.json"

V1_BASELINE_PATH = REPO_ROOT / "invest_ml/train/t1_v1_failure_baseline.json"
UNIVERSE_PATH = REPO_ROOT / "universe/tw_long_tb_v1.json"
OLD_SOURCE_BLOCKER_PATH = REPO_ROOT / "notes/t1-runs/20260910Z-t1-v2-source-blocking.json"
OLD_PREFLIGHT_BLOCKER_PATH = REPO_ROOT / "notes/t1-runs/20260910Z-t1-v2-preflight-blocking.json"
APPLICABILITY_PATH = (
    REPO_ROOT
    / "openspec/changes/remediate-t1-readiness-evidence/evidence/"
    "t1-v2-applicability-no-go.json"
)
REMEDIATION_PATH = (
    REPO_ROOT
    / "openspec/changes/remediate-t1-readiness-evidence/evidence/"
    "t1-v2-remediation-ledger.json"
)
SOURCE_RECONCILIATION_PATH = (
    REPO_ROOT
    / "openspec/changes/remediate-t1-readiness-evidence/evidence/"
    "t1-v2-source-reconciliation.json"
)
HOLDING_RESIDUAL_PATH = REPO_ROOT / "invest_ml/train/t1_holding_residual_manifest.json"
TRIAL_LEDGER_PATH = REPO_ROOT / "runs/trials.jsonl"
PARENT_CHANGE_ROOT = (
    REPO_ROOT
    / "openspec/changes/archive/2026-09-20-reopen-mvp-pit-financials"
)

EXPECTED_REMEDIATION_BLOCKERS = 61
EXPECTED_APPLICABILITY_BLOCKERS = 62
EXPECTED_FINANCIAL_ACQUISITION_COUNT = 24
EXPECTED_FINANCIAL_APPLICABLE_COUNT = 23
TRIAL_COUNT = 27

SOURCE_KINDS = frozenset(
    {
        "financial_statements",
        "financial_ratios",
        "holding",
        "chip",
        "lending",
        "broker",
    }
)
SOURCE_CONTRACTS = {
    "financial_statements": {
        "natural_key": ["company_id", "period_end_date"],
        "event_time": "period_end_date",
        "pit_time": "announce_date",
    },
    "financial_ratios": {
        "natural_key": ["company_id", "period_end_date"],
        "event_time": "period_end_date",
        "pit_time": "announce_date",
    },
    "holding": {
        "natural_key": ["company_id", "date"],
        "event_time": "date",
        "pit_time": None,
    },
    "chip": {
        "natural_key": ["company_id", "date"],
        "event_time": "date",
        "pit_time": None,
    },
    "lending": {
        "natural_key": ["stock_id", "date"],
        "event_time": "date",
        "pit_time": None,
    },
    "broker": {
        "natural_key": ["stock_id", "date", "securities_trader_id"],
        "event_time": "date",
        "pit_time": None,
    },
}

RESOLVED_DISPOSITIONS = frozenset(
    {"resolved_positive_data", "resolved_negative_attestation", "not_applicable"}
)
BLOCKING_DISPOSITIONS = frozenset(
    {
        "source_unavailable",
        "source_bundle_invalid",
        "schema_insufficient",
        "pit_clock_unavailable",
        "revision_history_unknown",
        "materialization_mismatch",
        "outcome_boundary_violation",
    }
)
DISPOSITIONS = RESOLVED_DISPOSITIONS | BLOCKING_DISPOSITIONS

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_RUN_ID_RE = re.compile(r"^20\d{6}T\d{6}Z$")
_SECRET_RE = re.compile(
    r"(?:postgres(?:ql)?://|(?:password|passwd|token|secret|cookie|authorization)\s*[=:])",
    re.IGNORECASE,
)
_SECRET_KEY_RE = re.compile(
    r"(?:password|passwd|token|secret|cookie|authorization|connection_string|dsn)",
    re.IGNORECASE,
)


class SourceClosureError(RuntimeError):
    """Source closure evidence is incomplete, inconsistent, or unsafe."""


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise SourceClosureError(f"JSON root must be an object: {path}")
    return value


def _iso(value: Any, *, field: str) -> date:
    if not isinstance(value, str):
        raise SourceClosureError(f"{field} must be an ISO date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise SourceClosureError(f"{field} must be an ISO date") from exc
    if parsed.isoformat() != value:
        raise SourceClosureError(f"{field} must be a canonical ISO date")
    return parsed


def _validate_window(value: Any, *, field: str) -> tuple[date, date]:
    if not isinstance(value, list) or len(value) != 2:
        raise SourceClosureError(f"{field} must be a two-element half-open window")
    lo = _iso(value[0], field=f"{field}[0]")
    hi = _iso(value[1], field=f"{field}[1]")
    if lo >= hi:
        raise SourceClosureError(f"{field} must be non-empty")
    return lo, hi


def _walk_for_secrets(value: Any, *, path: str = "$") -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            if _SECRET_KEY_RE.search(str(key)):
                raise SourceClosureError(f"credential-shaped key in bundle: {path}.{key}")
            _walk_for_secrets(item, path=f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _walk_for_secrets(item, path=f"{path}[{index}]")
    elif isinstance(value, str) and _SECRET_RE.search(value):
        raise SourceClosureError(f"credential-shaped value in bundle: {path}")


def _artifact(path: Path) -> dict[str, Any]:
    resolved = path.resolve(strict=True)
    resolved.relative_to(REPO_ROOT.resolve())
    return {
        "path": resolved.relative_to(REPO_ROOT.resolve()).as_posix(),
        "sha256": _file_sha256(resolved),
        "size": resolved.stat().st_size,
    }


def _remediation_key(row: Mapping[str, Any]) -> tuple[str, str, str]:
    return str(row["symbol"]), str(row["source"]), str(row["reason"])


def _applicability_key(row: Mapping[str, Any]) -> tuple[str, str, str, tuple[str, ...]]:
    interval = row.get("effective_interval")
    return (
        str(row["symbol"]),
        str(row["source"]),
        str(row["status"]),
        tuple(str(item) for item in interval) if isinstance(interval, list) else (),
    )


def build_baseline_manifest(*, created_at: str | None = None) -> dict[str, Any]:
    """Validate the legacy inputs and freeze the two independent inventories."""
    baseline = _load(V1_BASELINE_PATH)
    t1_v1_failure_baseline.validate_payload(baseline)
    universe = load_universe_artifact(UNIVERSE_PATH)
    members = [str(item) for item in universe["members"]]
    if len(members) != 300:
        raise SourceClosureError("source closure requires the frozen 300-member universe")

    applicability = _load(APPLICABILITY_PATH)
    validate_manifest(applicability, expected_members=members, repo_root=REPO_ROOT)
    remediation = _load(REMEDIATION_PATH)
    t1_v2_remediation.validate_ledger(
        remediation, baseline=baseline, repo_root=REPO_ROOT
    )
    reconciliation = _load(SOURCE_RECONCILIATION_PATH)
    source_reconciliation.validate_payload(reconciliation)

    remediation_identities = [
        list(_remediation_key(row)) for row in remediation["rows"]
    ]
    remediation_blockers = [
        list(_remediation_key(row))
        for row in remediation["rows"]
        if row["disposition"] == "still_blocking"
    ]
    applicability_identities = [
        [key[0], key[1], key[2], list(key[3])]
        for key in (_applicability_key(row) for row in applicability["source_applicability"])
    ]
    applicability_blockers = [
        [key[0], key[1], key[2], list(key[3])]
        for key in (
            _applicability_key(row)
            for row in applicability["source_applicability"]
            if row["status"] in {"missing_or_incomplete", "unverifiable"}
        )
    ]
    if len(remediation_identities) != 186 or len(set(map(tuple, remediation_identities))) != 186:
        raise SourceClosureError("remediation inventory does not conserve 186 identities")
    if len(remediation_blockers) != EXPECTED_REMEDIATION_BLOCKERS:
        raise SourceClosureError("remediation blocker baseline drifted from 61")
    if len(applicability_blockers) != EXPECTED_APPLICABILITY_BLOCKERS:
        raise SourceClosureError("applicability blocker baseline drifted from 62")

    remediation_pairs = {(row[0], row[1]) for row in remediation_blockers}
    applicability_pairs = {(row[0], row[1]) for row in applicability_blockers}
    holding_manifest = _load(HOLDING_RESIDUAL_PATH)
    holding_residual_identities = [
        [str(kind), copy.deepcopy(dict(row))]
        for kind, rows in holding_manifest["residuals"].items()
        for row in rows
    ]
    holding_residual_identities.sort(key=_canonical)
    source_scope_inventory = {
        "holding": {
            "applicability_symbols": sorted(
                {row[0] for row in applicability_blockers if row[1] == "holding"}
            ),
            "remediation_symbols": sorted(
                {row[0] for row in remediation_blockers if row[1] == "holding"}
            ),
            "residual_identity_count": len(holding_residual_identities),
            "residual_identity_sha256": _digest(holding_residual_identities),
        },
        "chip": {
            "remediation_symbols": sorted(
                {row[0] for row in remediation_blockers if row[1] == "chip"}
            )
        },
        "lending": {
            "applicability": [
                copy.deepcopy(row) for row in applicability_blockers if row[1] == "lending"
            ]
        },
        "broker": {
            "applicability": [
                copy.deepcopy(row) for row in applicability_blockers if row[1] == "broker"
            ]
        },
    }
    if len(source_scope_inventory["holding"]["applicability_symbols"]) != 14:
        raise SourceClosureError("holding applicability exact set drifted")
    if len(source_scope_inventory["holding"]["remediation_symbols"]) != 13:
        raise SourceClosureError("holding remediation exact set drifted")
    if source_scope_inventory["holding"]["residual_identity_count"] != 42:
        raise SourceClosureError("holding residual manifest drifted")
    if source_scope_inventory["chip"]["remediation_symbols"] != ["1585", "1814"]:
        raise SourceClosureError("chip remediation exact set drifted")
    if len(source_scope_inventory["lending"]["applicability"]) != 1:
        raise SourceClosureError("lending applicability exact set drifted")
    if len(source_scope_inventory["broker"]["applicability"]) != 1:
        raise SourceClosureError("broker applicability exact set drifted")
    payload: dict[str, Any] = {
        "schema": BASELINE_SCHEMA,
        "created_at": created_at
        or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "outcome_blind": True,
        "holdout_look": False,
        "trial_count_before": TRIAL_COUNT,
        "trial_count_after": TRIAL_COUNT,
        "universe": {
            "name": universe["name"],
            "member_count": len(members),
            "members_sha256": universe["members_sha256"],
        },
        "artifacts": {
            "v1_baseline": _artifact(V1_BASELINE_PATH),
            "universe": _artifact(UNIVERSE_PATH),
            "old_source_blocker": _artifact(OLD_SOURCE_BLOCKER_PATH),
            "old_preflight_blocker": _artifact(OLD_PREFLIGHT_BLOCKER_PATH),
            "applicability": _artifact(APPLICABILITY_PATH),
            "remediation": _artifact(REMEDIATION_PATH),
            "source_reconciliation": _artifact(SOURCE_RECONCILIATION_PATH),
            "holding_residual": _artifact(HOLDING_RESIDUAL_PATH),
            "trial_ledger": _artifact(TRIAL_LEDGER_PATH),
        },
        "remediation_inventory": {
            "identity_count": len(remediation_identities),
            "identity_sha256": _digest(remediation_identities),
            "blocker_count": len(remediation_blockers),
            "blocker_exact_set": remediation_blockers,
            "blocker_exact_set_sha256": _digest(remediation_blockers),
        },
        "applicability_inventory": {
            "identity_count": len(applicability_identities),
            "identity_sha256": _digest(applicability_identities),
            "blocker_count": len(applicability_blockers),
            "blocker_exact_set": applicability_blockers,
            "blocker_exact_set_sha256": _digest(applicability_blockers),
        },
        "pair_diff": {
            "intersection": [list(row) for row in sorted(remediation_pairs & applicability_pairs)],
            "remediation_only": [list(row) for row in sorted(remediation_pairs - applicability_pairs)],
            "applicability_only": [list(row) for row in sorted(applicability_pairs - remediation_pairs)],
        },
        "source_scope_inventory": source_scope_inventory,
    }
    payload["sha256"] = _digest(payload)
    validate_baseline_manifest(payload, verify_artifacts=True)
    return payload


def validate_baseline_manifest(
    payload: Mapping[str, Any], *, verify_artifacts: bool = False
) -> None:
    if payload.get("schema") != BASELINE_SCHEMA:
        raise SourceClosureError("baseline schema mismatch")
    if payload.get("outcome_blind") is not True or payload.get("holdout_look") is not False:
        raise SourceClosureError("baseline outcome boundary changed")
    unsigned = dict(payload)
    digest = unsigned.pop("sha256", None)
    if digest != _digest(unsigned):
        raise SourceClosureError("baseline sha256 mismatch")
    remediation = payload.get("remediation_inventory", {})
    applicability = payload.get("applicability_inventory", {})
    if remediation.get("identity_count") != 186:
        raise SourceClosureError("baseline lost the 186 remediation identities")
    if remediation.get("blocker_count") != EXPECTED_REMEDIATION_BLOCKERS:
        raise SourceClosureError("baseline remediation blocker count changed")
    if applicability.get("blocker_count") != EXPECTED_APPLICABILITY_BLOCKERS:
        raise SourceClosureError("baseline applicability blocker count changed")
    if remediation.get("blocker_exact_set_sha256") != _digest(
        remediation.get("blocker_exact_set")
    ):
        raise SourceClosureError("remediation blocker exact-set digest mismatch")
    if applicability.get("blocker_exact_set_sha256") != _digest(
        applicability.get("blocker_exact_set")
    ):
        raise SourceClosureError("applicability blocker exact-set digest mismatch")
    scopes = payload.get("source_scope_inventory", {})
    if len(scopes.get("holding", {}).get("applicability_symbols", [])) != 14:
        raise SourceClosureError("holding applicability scope mismatch")
    if len(scopes.get("holding", {}).get("remediation_symbols", [])) != 13:
        raise SourceClosureError("holding remediation scope mismatch")
    if scopes.get("holding", {}).get("residual_identity_count") != 42:
        raise SourceClosureError("holding residual scope mismatch")
    if scopes.get("chip", {}).get("remediation_symbols") != ["1585", "1814"]:
        raise SourceClosureError("chip scope mismatch")
    if verify_artifacts:
        for artifact in payload.get("artifacts", {}).values():
            path = (REPO_ROOT / str(artifact["path"])).resolve(strict=True)
            path.relative_to(REPO_ROOT.resolve())
            if _file_sha256(path) != artifact.get("sha256"):
                raise SourceClosureError("baseline evidence artifact drifted")


def validate_source_bundle(
    bundle: Mapping[str, Any], *, verify_locator: bool = False
) -> None:
    if bundle.get("schema") != BUNDLE_SCHEMA:
        raise SourceClosureError("source bundle schema mismatch")
    _walk_for_secrets(bundle)
    unsigned = dict(bundle)
    digest = unsigned.pop("sha256", None)
    if digest != _digest(unsigned):
        raise SourceClosureError("source bundle sha256 mismatch")
    source = bundle.get("source")
    if source not in SOURCE_KINDS:
        raise SourceClosureError("source bundle kind is not closed")
    if bundle.get("disposition") not in DISPOSITIONS:
        raise SourceClosureError("source bundle disposition is not closed")
    exact_query = bundle.get("exact_query")
    if not isinstance(exact_query, Mapping):
        raise SourceClosureError("source bundle exact_query is required")
    symbols = exact_query.get("symbols")
    if (
        not isinstance(symbols, list)
        or not symbols
        or symbols != sorted(set(str(item) for item in symbols))
    ):
        raise SourceClosureError("source bundle symbols must be a sorted exact set")
    _validate_window(exact_query.get("window"), field="exact_query.window")
    contract = bundle.get("contract")
    if contract != SOURCE_CONTRACTS[source]:
        raise SourceClosureError("source bundle natural-key/time contract mismatch")
    request = bundle.get("request")
    if not isinstance(request, Mapping) or not request.get("method") or not request.get("locator"):
        raise SourceClosureError("source bundle request metadata is incomplete")
    raw = bundle.get("raw")
    if not isinstance(raw, Mapping):
        raise SourceClosureError("source bundle raw metadata is required")
    required_raw = {"locator", "sha256", "row_count", "date_range", "immutable", "storage"}
    if set(raw) != required_raw:
        raise SourceClosureError("source bundle raw metadata has an open shape")
    if not isinstance(raw["locator"], str) or not raw["locator"]:
        raise SourceClosureError("source bundle raw locator is missing")
    if not isinstance(raw["sha256"], str) or not _SHA256_RE.fullmatch(raw["sha256"]):
        raise SourceClosureError("source bundle raw sha256 is invalid")
    if type(raw["row_count"]) is not int or raw["row_count"] < 0:
        raise SourceClosureError("source bundle row_count is invalid")
    if raw["date_range"] is not None:
        _validate_window(raw["date_range"], field="raw.date_range")
    if raw["immutable"] is not True:
        raise SourceClosureError("source bundle raw snapshot is not immutable")
    if raw["storage"] not in {"repo_public", "external_licensed"}:
        raise SourceClosureError("source bundle storage is not closed")
    if bundle.get("redistribution") == "licensed" and raw["storage"] != "external_licensed":
        raise SourceClosureError("licensed raw bytes must remain outside the repo")
    if bundle.get("redistribution") not in {"public", "licensed"}:
        raise SourceClosureError("source bundle redistribution status is not closed")
    if verify_locator and raw["locator"].startswith("file://"):
        path = Path(raw["locator"][7:]).resolve(strict=True)
        if raw["storage"] == "external_licensed":
            try:
                path.relative_to(REPO_ROOT.resolve())
            except ValueError:
                pass
            else:
                raise SourceClosureError("licensed raw file is inside the repo")
        if _file_sha256(path) != raw["sha256"]:
            raise SourceClosureError("source bundle raw file drifted")


def make_source_bundle(
    *,
    bundle_id: str,
    source: str,
    source_version: str,
    symbols: Sequence[str],
    window: Sequence[str],
    disposition: str,
    request: Mapping[str, Any],
    raw: Mapping[str, Any],
    redistribution: str,
    created_at: str | None = None,
) -> dict[str, Any]:
    if source not in SOURCE_CONTRACTS:
        raise SourceClosureError("unknown source contract")
    payload: dict[str, Any] = {
        "schema": BUNDLE_SCHEMA,
        "bundle_id": bundle_id,
        "created_at": created_at
        or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "source": source,
        "source_version": source_version,
        "disposition": disposition,
        "redistribution": redistribution,
        "exact_query": {"symbols": sorted(set(map(str, symbols))), "window": list(window)},
        "contract": copy.deepcopy(SOURCE_CONTRACTS[source]),
        "request": copy.deepcopy(dict(request)),
        "raw": copy.deepcopy(dict(raw)),
    }
    payload["sha256"] = _digest(payload)
    validate_source_bundle(payload)
    return payload


def adapt_tej_financial_projection(
    rows: Sequence[Mapping[str, Any]], *, source: str
) -> list[dict[str, Any]]:
    """Validate the TEJ identity/PIT fields without reimplementing its ingest."""
    if source not in {"financial_statements", "financial_ratios"}:
        raise SourceClosureError("TEJ financial adapter received a non-financial source")
    result: list[dict[str, Any]] = []
    seen: dict[tuple[str, str], str] = {}
    identity_columns = {
        "公司",
        "company_id",
        "年月",
        "period_end_date",
        "財報發布日",
        "announce_date",
        "季別",
        "quarter",
    }
    for position, row in enumerate(rows):
        raw_company = row.get("company_id", row.get("公司"))
        symbol = str(raw_company or "").strip().split(" ", 1)[0]
        if not re.fullmatch(r"[0-9A-Z]{4,6}", symbol):
            raise SourceClosureError(f"financial row {position} has an invalid company id")
        period_raw = row.get("period_end_date", row.get("年月"))
        announce_raw = row.get("announce_date", row.get("財報發布日"))
        period = _iso(str(period_raw), field="period_end_date")
        if announce_raw in {None, ""}:
            raise SourceClosureError("pit_clock_unavailable: source announce_date is required")
        announce = _iso(str(announce_raw), field="announce_date")
        if announce < period:
            raise SourceClosureError("announce_date precedes period_end_date")
        quarter_raw = row.get("quarter", row.get("季別"))
        try:
            quarter = int(quarter_raw)
        except (TypeError, ValueError) as exc:
            raise SourceClosureError("financial quarter is invalid") from exc
        if quarter not in {1, 2, 3, 4}:
            raise SourceClosureError("financial quarter is invalid")
        value_columns = {
            str(key): value
            for key, value in row.items()
            if key not in identity_columns and value is not None
        }
        if not value_columns:
            raise SourceClosureError("financial row has no statement/ratio values")
        key = (symbol, period.isoformat())
        if key in seen:
            if seen[key] != announce.isoformat():
                raise SourceClosureError("revision_history_unknown: duplicate period announcements")
            raise SourceClosureError("duplicate financial natural key")
        seen[key] = announce.isoformat()
        result.append(
            {
                "company_id": symbol,
                "period_end_date": period.isoformat(),
                "announce_date": announce.isoformat(),
                "quarter": quarter,
                "value_columns_sha256": _digest(value_columns),
            }
        )
    return sorted(result, key=lambda row: (row["company_id"], row["period_end_date"]))


def validate_staging_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    source: str,
    exact_symbols: Sequence[str],
    window: Sequence[str],
) -> dict[str, Any]:
    if source not in SOURCE_CONTRACTS:
        raise SourceClosureError("staging source is not closed")
    lo, hi = _validate_window(list(window), field="staging.window")
    exact = set(map(str, exact_symbols))
    contract = SOURCE_CONTRACTS[source]
    seen: set[tuple[str, ...]] = set()
    projection: list[dict[str, Any]] = []
    for row in rows:
        symbol_field = "stock_id" if "stock_id" in contract["natural_key"] else "company_id"
        symbol = str(row.get(symbol_field, ""))
        if symbol not in exact:
            raise SourceClosureError("staging row escaped the exact symbol set")
        key = tuple(str(row.get(field, "")) for field in contract["natural_key"])
        if any(not item for item in key):
            raise SourceClosureError("staging row is missing a natural-key field")
        if key in seen:
            raise SourceClosureError("staging contains a duplicate natural key")
        seen.add(key)
        event = _iso(str(row.get(contract["event_time"])), field=contract["event_time"])
        if not lo <= event < hi:
            raise SourceClosureError("staging row is outside the exact query window")
        pit_field = contract["pit_time"]
        if pit_field is not None:
            pit = _iso(str(row.get(pit_field)), field=pit_field)
            if pit < event:
                raise SourceClosureError("staging PIT clock precedes event time")
        projection.append({field: row[field] for field in contract["natural_key"]})
    projection = sorted(projection, key=lambda row: tuple(str(row[k]) for k in contract["natural_key"]))
    return {
        "source": source,
        "row_count": len(rows),
        "natural_key": list(contract["natural_key"]),
        "projection_sha256": _digest(projection),
        "status": "validated",
    }


def reconcile_materialization(
    *,
    source: str,
    before: Sequence[Mapping[str, Any]],
    database_after: Sequence[Mapping[str, Any]],
    feather_after: Sequence[Mapping[str, Any]],
    allowed_keys: Iterable[Sequence[Any]],
) -> dict[str, Any]:
    """Prove DB/feather identity and that changed keys stay in the manifest."""
    if source not in SOURCE_CONTRACTS:
        raise SourceClosureError("materialization source is not closed")
    natural_key = SOURCE_CONTRACTS[source]["natural_key"]

    def keyed(rows: Sequence[Mapping[str, Any]]) -> dict[tuple[str, ...], dict[str, Any]]:
        result: dict[tuple[str, ...], dict[str, Any]] = {}
        for row in rows:
            key = tuple(str(row.get(field, "")) for field in natural_key)
            if any(not item for item in key) or key in result:
                raise SourceClosureError("materialization projection has an invalid natural key")
            result[key] = copy.deepcopy(dict(row))
        return result

    before_map = keyed(before)
    database_map = keyed(database_after)
    feather_map = keyed(feather_after)
    if database_map != feather_map:
        raise SourceClosureError("materialization DB/feather projection mismatch")
    changed = {
        key
        for key in set(before_map) | set(database_map)
        if before_map.get(key) != database_map.get(key)
    }
    allowed = {tuple(str(item) for item in key) for key in allowed_keys}
    escaped = changed - allowed
    if escaped:
        raise SourceClosureError("materialization changed keys outside the exact set")
    return {
        "source": source,
        "status": "passed",
        "natural_key": list(natural_key),
        "before_projection_sha256": _digest(
            [[list(key), value] for key, value in sorted(before_map.items())]
        ),
        "database_after_projection_sha256": _digest(
            [[list(key), value] for key, value in sorted(database_map.items())]
        ),
        "feather_after_projection_sha256": _digest(
            [[list(key), value] for key, value in sorted(feather_map.items())]
        ),
        "changed_keys": [list(key) for key in sorted(changed)],
        "changed_keys_sha256": _digest([list(key) for key in sorted(changed)]),
    }


def _financial_sets(baseline: Mapping[str, Any]) -> dict[str, Any]:
    old_blocker = _load(OLD_SOURCE_BLOCKER_PATH)
    acquisition = [str(item) for item in old_blocker["financial_source_gap"]["symbols"]]
    if acquisition != sorted(set(acquisition)) or len(acquisition) != EXPECTED_FINANCIAL_ACQUISITION_COUNT:
        raise SourceClosureError("financial acquisition exact set drifted")
    applicable: dict[str, list[str]] = {}
    for source in ("financial_statements", "financial_ratios"):
        symbols = sorted(
            {
                row[0]
                for row in baseline["applicability_inventory"]["blocker_exact_set"]
                if row[1] == source
            }
        )
        if len(symbols) != EXPECTED_FINANCIAL_APPLICABLE_COUNT:
            raise SourceClosureError(f"{source} applicable exact set drifted")
        applicable[source] = symbols
    return {
        "acquisition": acquisition,
        "acquisition_sha256": _digest(acquisition),
        "applicable": applicable,
        "applicable_sha256": _digest(applicable),
    }


def discover_source_bundles(
    *, baseline: Mapping[str, Any], source_dir: Path | None = None
) -> dict[str, Any]:
    """Discover operator bundles without searching outcomes or persisting raw data."""
    financial = _financial_sets(baseline)
    candidates: list[Path] = []
    if source_dir is not None and source_dir.exists():
        candidates = sorted(path for path in source_dir.glob("*.json") if path.is_file())
    bundles: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for path in candidates:
        try:
            bundle = _load(path)
            validate_source_bundle(bundle, verify_locator=True)
        except (OSError, json.JSONDecodeError, SourceClosureError) as exc:
            rejected.append(
                {
                    "manifest": str(path),
                    "manifest_sha256": _file_sha256(path),
                    "reason": str(exc),
                }
            )
        else:
            bundles.append(bundle)
    old = _load(OLD_SOURCE_BLOCKER_PATH)
    attempts = [
        {
            "source": "existing_db_feather",
            "status": "source_unavailable",
            "evidence_path": OLD_SOURCE_BLOCKER_PATH.relative_to(REPO_ROOT).as_posix(),
            "evidence_sha256": _file_sha256(OLD_SOURCE_BLOCKER_PATH),
            "detail": "financial exact 24 has zero target rows/files; chip raw equals feather NULL projection",
        },
        {
            "source": "finmind_probe",
            "status": "pit_clock_unavailable",
            "evidence_path": OLD_SOURCE_BLOCKER_PATH.relative_to(REPO_ROOT).as_posix(),
            "evidence_sha256": _file_sha256(OLD_SOURCE_BLOCKER_PATH),
            "response_fields": old["financial_source_gap"]["finmind_probe"]["response_fields"],
            "announce_date_present": False,
        },
        {
            "source": "operator_bundle_drop",
            "status": "resolved_positive_data" if bundles else "source_unavailable",
            "configured_path": str(source_dir) if source_dir is not None else None,
            "candidate_count": len(candidates),
            "qualified_count": len(bundles),
            "rejected_count": len(rejected),
        },
        {
            "source": "official_snapshot_adapter",
            "status": "source_unavailable",
            "detail": "no qualified exact-set official bundle was configured; no date inference permitted",
        },
    ]
    return {
        "financial_sets": financial,
        "qualified_bundles": bundles,
        "qualified_bundle_sha256": _digest([bundle["sha256"] for bundle in bundles]),
        "rejected_bundles": rejected,
        "attempts": attempts,
        "attempts_sha256": _digest(attempts),
    }


def validate_parent_contract(parent_root: Path = PARENT_CHANGE_ROOT) -> dict[str, Any]:
    paths = [
        parent_root / "proposal.md",
        parent_root / "design.md",
        parent_root / "tasks.md",
        parent_root / "specs/financial-mvp-screen/spec.md",
    ]
    text = "\n".join(path.read_text(encoding="utf-8") for path in paths)
    required = [
        "win_rate > 0.40",
        "expectancy > 0",
        "net_total_return > 0.20",
        "max_drawdown_magnitude < 0.30",
        "trial 28",
    ]
    missing = [token for token in required if token.lower() not in text.lower()]
    if missing:
        raise SourceClosureError(f"parent research contract drifted: {missing}")
    return {
        "change": "reopen-mvp-pit-financials",
        "resume_point": ["7.4", "8.1"],
        "trial_count": "27 -> 28",
        "single_closed_variant": True,
        "basic_gates": {
            "win_rate": "> 0.40",
            "net_expectancy": "> 0",
            "net_total_return": "> 0.20",
            "max_drawdown_magnitude": "< 0.30",
        },
        "artifacts": [_artifact(path) for path in paths],
    }


def build_closure_payload(
    *,
    baseline: Mapping[str, Any],
    discovery: Mapping[str, Any],
    run_id: str,
    created_at: str | None = None,
) -> dict[str, Any]:
    validate_baseline_manifest(baseline, verify_artifacts=True)
    if not _RUN_ID_RE.fullmatch(run_id):
        raise SourceClosureError("run_id must use canonical UTC YYYYMMDDTHHMMSSZ")
    qualified = list(discovery.get("qualified_bundles", []))
    for bundle in qualified:
        validate_source_bundle(bundle)

    # A qualified bundle is necessary but not sufficient: rows still require
    # staging/materialisation.  This producer never mutates live market data.
    applicability_by_source: dict[str, list[list[Any]]] = {}
    for row in baseline["applicability_inventory"]["blocker_exact_set"]:
        applicability_by_source.setdefault(str(row[1]), []).append(copy.deepcopy(row))
    remediation_by_source: dict[str, list[list[Any]]] = {}
    for row in baseline["remediation_inventory"]["blocker_exact_set"]:
        remediation_by_source.setdefault(str(row[1]), []).append(copy.deepcopy(row))
    source_results = []
    source_evidence = {
        "financial_statements": [baseline["artifacts"]["old_source_blocker"]],
        "financial_ratios": [baseline["artifacts"]["old_source_blocker"]],
        "holding": [
            baseline["artifacts"]["applicability"],
            baseline["artifacts"]["holding_residual"],
        ],
        "chip": [baseline["artifacts"]["source_reconciliation"]],
        "lending": [
            baseline["artifacts"]["applicability"],
            baseline["artifacts"]["source_reconciliation"],
        ],
        "broker": [baseline["artifacts"]["applicability"]],
    }
    for source in sorted(set(applicability_by_source) | set(remediation_by_source)):
        applicability_identities = applicability_by_source.get(source, [])
        remediation_identities = remediation_by_source.get(source, [])
        pairs = sorted(
            {(str(row[0]), source) for row in applicability_identities}
            | {(str(row[0]), source) for row in remediation_identities}
        )
        matching = [bundle for bundle in qualified if bundle["source"] == source]
        if matching:
            disposition = "schema_insufficient"
            detail = "qualified manifest exists but staging/materialization evidence is not active"
        elif source.startswith("financial_"):
            disposition = "pit_clock_unavailable"
            detail = "no exact-set PIT bundle with source-provided announce_date"
        else:
            disposition = "source_unavailable"
            detail = "no exact-window positive rows or source-side negative attestation bundle"
        source_results.append(
            {
                "source": source,
                "disposition": disposition,
                "blocker_count": len(pairs),
                "blocker_pairs": [list(row) for row in pairs],
                "blocker_exact_set_sha256": _digest([list(row) for row in pairs]),
                "remediation_blockers": remediation_identities,
                "applicability_blockers": applicability_identities,
                "evidence": copy.deepcopy(source_evidence[source]),
                "detail": detail,
            }
        )

    parent = validate_parent_contract()
    payload: dict[str, Any] = {
        "schema": CLOSURE_SCHEMA,
        "run_id": run_id,
        "created_at": created_at
        or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "decision": "no_go",
        "outcome_blind": True,
        "holdout_look": False,
        "booked": False,
        "trial_count_before": TRIAL_COUNT,
        "trial_count_after": TRIAL_COUNT,
        "baseline": {"schema": baseline["schema"], "sha256": baseline["sha256"]},
        "inventory": {
            "remediation_blocker_count": baseline["remediation_inventory"]["blocker_count"],
            "remediation_blocker_exact_set_sha256": baseline["remediation_inventory"][
                "blocker_exact_set_sha256"
            ],
            "applicability_blocker_count": baseline["applicability_inventory"]["blocker_count"],
            "applicability_blocker_exact_set_sha256": baseline["applicability_inventory"][
                "blocker_exact_set_sha256"
            ],
            "pair_diff": copy.deepcopy(baseline["pair_diff"]),
        },
        "source_discovery": {
            "financial_sets": copy.deepcopy(discovery["financial_sets"]),
            "attempts": copy.deepcopy(discovery["attempts"]),
            "attempts_sha256": discovery["attempts_sha256"],
            "qualified_bundle_count": len(qualified),
            "qualified_bundle_sha256": discovery["qualified_bundle_sha256"],
            "rejected_bundles": copy.deepcopy(discovery["rejected_bundles"]),
        },
        "source_results": source_results,
        "source_result_summary": dict(
            sorted(Counter(row["disposition"] for row in source_results).items())
        ),
        "materialization": {
            "status": "not_started",
            "reason": "no source has passed both staging and materialization reconciliation",
            "active_pointer_changed": False,
            "database_mutated": False,
            "feather_mutated": False,
            "before_after_reconciliations": [],
        },
        "preflight": {
            "status": "blocked_before_rebuild",
            "canonical_run_permitted": False,
            "canonical_run_started": False,
            "reason": "source_closure_incomplete",
        },
        "parent_handoff": {
            "schema": HANDOFF_SCHEMA,
            "status": "blocked",
            "change": parent["change"],
            "resume_point": parent["resume_point"],
            "trial_lane_open": False,
            "trial_count": parent["trial_count"],
            "single_closed_variant": parent["single_closed_variant"],
            "basic_gates": parent["basic_gates"],
            "parent_artifacts": parent["artifacts"],
        },
    }
    payload["generation_id"] = _digest(payload)[:16]
    payload["sha256"] = _digest(payload)
    validate_closure_payload(payload)
    return payload


def validate_closure_payload(payload: Mapping[str, Any]) -> None:
    if payload.get("schema") != CLOSURE_SCHEMA:
        raise SourceClosureError("closure schema mismatch")
    if payload.get("outcome_blind") is not True or payload.get("holdout_look") is not False:
        raise SourceClosureError("closure outcome boundary changed")
    if payload.get("booked") is not False:
        raise SourceClosureError("source closure cannot book a result")
    if payload.get("trial_count_before") != TRIAL_COUNT or payload.get("trial_count_after") != TRIAL_COUNT:
        raise SourceClosureError("source closure changed the MVP trial count")
    unsigned = dict(payload)
    digest = unsigned.pop("sha256", None)
    if digest != _digest(unsigned):
        raise SourceClosureError("closure sha256 mismatch")
    generation_input = dict(unsigned)
    generation = generation_input.pop("generation_id", None)
    if generation != _digest(generation_input)[:16]:
        raise SourceClosureError("closure generation id mismatch")
    if payload.get("decision") not in {"go", "no_go"}:
        raise SourceClosureError("closure decision is open")
    inventory = payload.get("inventory", {})
    if inventory.get("remediation_blocker_count") != EXPECTED_REMEDIATION_BLOCKERS:
        raise SourceClosureError("closure remediation inventory drifted")
    if inventory.get("applicability_blocker_count") != EXPECTED_APPLICABILITY_BLOCKERS:
        raise SourceClosureError("closure applicability inventory drifted")
    dispositions = {row.get("disposition") for row in payload.get("source_results", [])}
    if not dispositions or not dispositions <= DISPOSITIONS:
        raise SourceClosureError("closure contains an open source disposition")
    expected_sources = {
        "financial_statements",
        "financial_ratios",
        "holding",
        "chip",
        "lending",
        "broker",
    }
    if {row.get("source") for row in payload.get("source_results", [])} != expected_sources:
        raise SourceClosureError("closure source result exact set drifted")
    validate_parent_handoff(payload.get("parent_handoff", {}))
    preflight = payload.get("preflight", {})
    if payload["decision"] == "no_go":
        if preflight.get("canonical_run_permitted") is not False:
            raise SourceClosureError("NO-GO closure permitted canonical execution")
        if preflight.get("canonical_run_started") is not False:
            raise SourceClosureError("NO-GO closure claims canonical execution")
        if payload.get("parent_handoff", {}).get("trial_lane_open") is not False:
            raise SourceClosureError("NO-GO closure opened the parent trial lane")


def validate_parent_handoff(handoff: Mapping[str, Any]) -> None:
    """Keep the full-T1 parent lane distinct from the Trial-28 handoff lane."""
    if handoff.get("schema") == TRIAL28_HANDOFF_SCHEMA:
        raise SourceClosureError("Trial 28 handoff cannot masquerade as full T1 handoff")
    if handoff.get("schema") != HANDOFF_SCHEMA:
        raise SourceClosureError("parent handoff schema mismatch")
    if handoff.get("change") != "reopen-mvp-pit-financials":
        raise SourceClosureError("parent handoff change mismatch")
    if handoff.get("resume_point") != ["7.4", "8.1"]:
        raise SourceClosureError("parent handoff resume point mismatch")
    if handoff.get("trial_count") != "27 -> 28":
        raise SourceClosureError("parent handoff trial count mismatch")
    if handoff.get("single_closed_variant") is not True:
        raise SourceClosureError("parent handoff variant contract mismatch")


def build_blocker(payload: Mapping[str, Any]) -> dict[str, Any]:
    validate_closure_payload(payload)
    if payload["decision"] != "no_go":
        raise SourceClosureError("a GO closure cannot create a blocker")
    required = []
    for row in payload["source_results"]:
        required.append(
            {
                "source": row["source"],
                "disposition": row["disposition"],
                "blocker_count": row["blocker_count"],
                "blocker_exact_set_sha256": row["blocker_exact_set_sha256"],
                "required_input": (
                    "source-provided announce_date and replayable statement/ratio values"
                    if row["source"].startswith("financial_")
                    else "exact-window positive rows or authoritative source-side negative attestation"
                ),
            }
        )
    blocker: dict[str, Any] = {
        "schema": BLOCKER_SCHEMA,
        "status": "blocked",
        "stage": "source_closure",
        "run_id": payload["run_id"],
        "generation_id": payload["generation_id"],
        "closure_sha256": payload["sha256"],
        "holdout_look": False,
        "canonical_run_started": False,
        "trial_count_before": TRIAL_COUNT,
        "trial_count_after": TRIAL_COUNT,
        "remediation_blocker_count": payload["inventory"]["remediation_blocker_count"],
        "applicability_blocker_count": payload["inventory"]["applicability_blocker_count"],
        "source_attempts_sha256": payload["source_discovery"]["attempts_sha256"],
        "required_inputs": required,
        "next_action": (
            "提供 exact-set、可重放且符合各來源自然鍵/PIT clock 的 source bundle；"
            "不得合成 announce_date、擴 whitelist 或啟動 T1-v2 canonical/Trial 28。"
        ),
    }
    blocker["sha256"] = _digest(blocker)
    return blocker


def _write_json_no_clobber(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode(
        "utf-8"
    )
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as handle:
        handle.write(body)
        handle.flush()
        os.fsync(handle.fileno())


def publish_generation(
    *,
    payload: Mapping[str, Any],
    baseline: Mapping[str, Any],
    evidence_root: Path = EVIDENCE_ROOT,
) -> Path:
    """Publish immutable files, then atomically move the active index."""
    validate_closure_payload(payload)
    validate_baseline_manifest(baseline, verify_artifacts=True)
    generation_root = evidence_root / "generations" / str(payload["generation_id"])
    generation_root.mkdir(parents=True, exist_ok=False)
    try:
        _write_json_no_clobber(generation_root / "baseline-manifest.json", baseline)
        _write_json_no_clobber(generation_root / "closure.json", payload)
        blocker = build_blocker(payload) if payload["decision"] == "no_go" else None
        if blocker is not None:
            _write_json_no_clobber(generation_root / "blocker.json", blocker)
        manifest = {
            "baseline-manifest.json": _file_sha256(generation_root / "baseline-manifest.json"),
            "closure.json": _file_sha256(generation_root / "closure.json"),
        }
        if blocker is not None:
            manifest["blocker.json"] = _file_sha256(generation_root / "blocker.json")
        _write_json_no_clobber(
            generation_root / "manifest.json",
            {"schema": ACTIVE_SCHEMA, "generation_id": payload["generation_id"], "files": manifest},
        )
        active = {
            "schema": ACTIVE_SCHEMA,
            "generation_id": payload["generation_id"],
            "closure_path": (
                generation_root / "closure.json"
            ).relative_to(REPO_ROOT if evidence_root == EVIDENCE_ROOT else evidence_root).as_posix(),
            "closure_sha256": payload["sha256"],
            "decision": payload["decision"],
            "holdout_look": False,
        }
        active["sha256"] = _digest(active)
        active_path = evidence_root / "active-index.json"
        active_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = active_path.with_name(f".{active_path.name}.{os.getpid()}.tmp")
        body = (json.dumps(active, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode(
            "utf-8"
        )
        with temporary.open("xb") as handle:
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, active_path)
    except Exception:
        # The old active index is untouched until the final os.replace.  Keep
        # the failed generation for audit rather than deleting evidence.
        raise
    return generation_root


def check_generation(*, evidence_root: Path = EVIDENCE_ROOT) -> dict[str, Any]:
    active_path = evidence_root / "active-index.json"
    active = _load(active_path)
    if active.get("schema") != ACTIVE_SCHEMA or active.get("holdout_look") is not False:
        raise SourceClosureError("active source-closure index schema/safety mismatch")
    unsigned_active = dict(active)
    active_digest = unsigned_active.pop("sha256", None)
    if active_digest != _digest(unsigned_active):
        raise SourceClosureError("active source-closure index sha256 mismatch")
    generation_id = active.get("generation_id")
    if not isinstance(generation_id, str) or not re.fullmatch(r"[0-9a-f]{16}", generation_id):
        raise SourceClosureError("active source-closure generation id is invalid")
    root = evidence_root / "generations" / generation_id
    if not root.is_dir() or root.is_symlink():
        raise SourceClosureError("active source-closure generation is unavailable")
    expected = {"baseline-manifest.json", "closure.json", "manifest.json"}
    if active.get("decision") == "no_go":
        expected.add("blocker.json")
    actual = {path.name for path in root.iterdir() if path.is_file() and not path.is_symlink()}
    if actual != expected:
        raise SourceClosureError("active source-closure generation file set drifted")
    manifest = _load(root / "manifest.json")
    if manifest.get("schema") != ACTIVE_SCHEMA or manifest.get("generation_id") != generation_id:
        raise SourceClosureError("source-closure generation manifest mismatch")
    expected_hashes = manifest.get("files")
    if not isinstance(expected_hashes, Mapping) or set(expected_hashes) != expected - {"manifest.json"}:
        raise SourceClosureError("source-closure generation hash inventory drifted")
    for name, digest in expected_hashes.items():
        if _file_sha256(root / name) != digest:
            raise SourceClosureError("source-closure generation file hash drifted")
    baseline = _load(root / "baseline-manifest.json")
    validate_baseline_manifest(baseline, verify_artifacts=True)
    closure_payload = _load(root / "closure.json")
    validate_closure_payload(closure_payload)
    if closure_payload["sha256"] != active.get("closure_sha256"):
        raise SourceClosureError("active index closure hash mismatch")
    if closure_payload["generation_id"] != generation_id:
        raise SourceClosureError("active index generation identity mismatch")
    if "blocker.json" in expected:
        blocker = _load(root / "blocker.json")
        unsigned_blocker = dict(blocker)
        blocker_digest = unsigned_blocker.pop("sha256", None)
        if blocker.get("schema") != BLOCKER_SCHEMA or blocker_digest != _digest(unsigned_blocker):
            raise SourceClosureError("source-closure blocker is invalid")
        if blocker.get("closure_sha256") != closure_payload["sha256"]:
            raise SourceClosureError("source-closure blocker backlink drifted")
    return {
        "ok": True,
        "generation_id": generation_id,
        "decision": closure_payload["decision"],
        "holdout_look": closure_payload["holdout_look"],
        "trial_count": closure_payload["trial_count_after"],
        "canonical_run_permitted": closure_payload["preflight"][
            "canonical_run_permitted"
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true")
    action.add_argument("--check", action="store_true")
    parser.add_argument("--run-id")
    parser.add_argument("--source-dir", type=Path)
    parser.add_argument("--evidence-root", type=Path, default=EVIDENCE_ROOT)
    parser.add_argument("--blocker-output", type=Path)
    args = parser.parse_args()
    if args.check:
        print(
            json.dumps(
                check_generation(evidence_root=args.evidence_root),
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0
    run_id = args.run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    baseline = build_baseline_manifest()
    discovery = discover_source_bundles(baseline=baseline, source_dir=args.source_dir)
    payload = build_closure_payload(
        baseline=baseline,
        discovery=discovery,
        run_id=run_id,
    )
    output = {
        "decision": payload["decision"],
        "generation_id": payload["generation_id"],
        "remediation_blockers": payload["inventory"]["remediation_blocker_count"],
        "applicability_blockers": payload["inventory"]["applicability_blocker_count"],
        "qualified_bundles": payload["source_discovery"]["qualified_bundle_count"],
        "canonical_run_permitted": payload["preflight"]["canonical_run_permitted"],
        "trial_count": payload["trial_count_after"],
        "applied": args.apply,
    }
    if args.apply:
        root = publish_generation(
            payload=payload, baseline=baseline, evidence_root=args.evidence_root
        )
        blocker_output = args.blocker_output or (
            REPO_ROOT / f"notes/t1-runs/{run_id[:8]}Z-t1-v2-source-closure-blocking.json"
        )
        if payload["decision"] == "no_go":
            _write_json_no_clobber(blocker_output, build_blocker(payload))
        output["generation_root"] = str(root)
        output["blocker_output"] = str(blocker_output)
    print(json.dumps(output, ensure_ascii=False, sort_keys=True))
    return 2 if payload["decision"] == "no_go" else 0


if __name__ == "__main__":
    raise SystemExit(main())
