"""Freeze the outcome-blind T1-v2 temporal-applicability preflight manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence

from invest_ml.data.listing_master import build_import_plan, crosscheck_inventory
from invest_ml.feature.audit import build_windowed_data_manifest
from invest_ml.feature.universe import load_universe_artifact
from invest_ml.train.temporal_applicability import (
    ApplicabilityError,
    build_manifest,
    evaluate_manifest,
    publish_manifest,
    validate_manifest,
)
from invest_ml.train.lending_zero_activity import resolve_audit
from invest_ml.train.universe_input import UniverseSelection


REPO_ROOT = Path(__file__).resolve().parents[2]
UNIVERSE_PATH = REPO_ROOT / "universe/tw_long_tb_v1.json"
LENDING_AUDIT_PATH = REPO_ROOT / "invest_ml/train/t1_lending_zero_activity_audit.json"
SOURCE_BLOCKER_PATH = REPO_ROOT / "notes/t1-runs/20260910Z-t1-v2-source-blocking.json"
SOURCE_RECONCILIATION_PATH = (
    REPO_ROOT
    / "openspec/changes/remediate-t1-readiness-evidence/evidence/"
    "t1-v2-source-reconciliation.json"
)
OUTPUT_PATH = (
    REPO_ROOT
    / "openspec/changes/remediate-t1-readiness-evidence/evidence/t1-v2-applicability-no-go.json"
)
READINESS_WINDOW = ("2014-06-01", "2022-01-01")
WINDOWS = {
    "readiness": READINESS_WINDOW,
    "train": ("2015-01-01", "2021-01-01"),
    "select": ("2021-02-01", "2022-01-01"),
}
SOURCES = (
    "price",
    "chip",
    "financial_statements",
    "financial_ratios",
    "lending",
    "holding",
    "broker",
)
SOURCE_ACTIVATION_LAG_DAYS = {
    "price": 0,
    "chip": 0,
    "financial_statements": 500,
    "financial_ratios": 500,
    "lending": 0,
    "holding": 0,
    "broker": 0,
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _availability(
    symbols: Mapping[str, Mapping[str, Mapping[str, Any] | None]],
    sources: Sequence[str],
) -> dict[str, list[str] | None]:
    result: dict[str, list[str] | None] = {}
    for source in sources:
        entries = [by_source.get(source) for by_source in symbols.values()]
        firsts = [date.fromisoformat(row["first"]) for row in entries if row and row.get("first")]
        lasts = [date.fromisoformat(row["last"]) for row in entries if row and row.get("last")]
        result[source] = (
            [min(firsts).isoformat(), (max(lasts) + timedelta(days=1)).isoformat()]
            if firsts and lasts
            else None
        )
    return result


def _event_dict(event: Any) -> dict[str, Any]:
    row = asdict(event)
    row["event_date"] = event.event_date.isoformat()
    return row


def _evidence(path: Path, *, locator: str, provenance: str) -> dict[str, str]:
    return {
        "path": path.relative_to(REPO_ROOT).as_posix(),
        "locator": locator,
        "sha256": _sha256(path),
        "provenance": provenance,
    }


def produce_manifest(*, data_root: str | Path | None = None) -> dict[str, Any]:
    universe = load_universe_artifact(UNIVERSE_PATH)
    members = [str(symbol) for symbol in universe["members"]]
    windowed = build_windowed_data_manifest(
        members,
        READINESS_WINDOW,
        data_root=data_root,
        sources=SOURCES,
        global_files=(),
    )
    listing_plan = build_import_plan(data_root=data_root, run_id="t1-v2-applicability")
    inventory = crosscheck_inventory(listing_plan.events, REPO_ROOT / "notes/listing_master/爭議標的盤點.md")
    if not inventory.matches:
        raise ApplicabilityError("listing-master breakpoint inventory drifted")
    member_set = set(members)
    listing_events = [
        _event_dict(event) for event in listing_plan.events if event.symbol in member_set
    ]
    selection = UniverseSelection(
        members=members,
        source="frozen",
        name=str(universe["name"]),
        combined_sha256=str(universe["combined_sha256"]),
        path=str(UNIVERSE_PATH),
        verified=True,
        members_sha256=str(universe["members_sha256"]),
    )
    lending = resolve_audit(
        universe=selection,
        window=READINESS_WINDOW,
        audit_path=LENDING_AUDIT_PATH,
    )
    if not lending.ok:
        raise ApplicabilityError(
            f"lending zero-activity attestation is not valid: {lending.reason}"
        )
    zero_attestations = [(str(symbol), "lending") for symbol in lending.symbols]
    if SOURCE_RECONCILIATION_PATH.exists():
        reconciliation = json.loads(SOURCE_RECONCILIATION_PATH.read_text(encoding="utf-8"))
        if reconciliation.get("schema") != "invest_ml.t1_v2_source_reconciliation/v1":
            raise ApplicabilityError("T1-v2 source reconciliation schema drifted")
        zero_attestations.extend(
            (str(row["symbol"]), "lending")
            for row in reconciliation.get("lending", [])
            if row.get("window_zero_activity_attested") is True
        )
    source_files = [
        REPO_ROOT / "notes/listing_master/上市.csv",
        REPO_ROOT / "notes/listing_master/上櫃.csv",
        REPO_ROOT / "notes/listing_master/下市.csv",
        REPO_ROOT / "notes/listing_master/下櫃.json",
    ]
    evidence_files = [
        _evidence(path, locator="whole_file", provenance="exchange_listing_master")
        for path in source_files
    ]
    evidence_files.extend(
        [
            _evidence(UNIVERSE_PATH, locator="members", provenance="frozen_universe"),
            _evidence(
                LENDING_AUDIT_PATH,
                locator="symbols",
                provenance="window_zero_activity_attestation",
            ),
            _evidence(
                SOURCE_BLOCKER_PATH,
                locator="financial_source_gap",
                provenance="outcome_blind_source_feasibility",
            ),
        ]
    )
    if SOURCE_RECONCILIATION_PATH.exists():
        evidence_files.append(
            _evidence(
                SOURCE_RECONCILIATION_PATH,
                locator="lending",
                provenance="window_zero_activity_attestation",
            )
        )
    payload = build_manifest(
        universe={
            "name": universe["name"],
            "members": members,
            "members_sha256": universe["members_sha256"],
            "artifact_path": UNIVERSE_PATH.relative_to(REPO_ROOT).as_posix(),
            "artifact_sha256": _sha256(UNIVERSE_PATH),
        },
        windows=WINDOWS,
        sources=SOURCES,
        windowed_sources=windowed["symbols"],
        source_availability=_availability(windowed["symbols"], SOURCES),
        source_activation_lag_days=SOURCE_ACTIVATION_LAG_DAYS,
        listing_events=listing_events,
        evidence_files=evidence_files,
        zero_activity_attestations=zero_attestations,
    )
    validate_manifest(payload, expected_members=members, repo_root=REPO_ROOT)
    return payload


def check_manifest(path: Path = OUTPUT_PATH) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    universe = load_universe_artifact(UNIVERSE_PATH)
    members = [str(symbol) for symbol in universe["members"]]
    validate_manifest(payload, expected_members=members, repo_root=REPO_ROOT)
    return evaluate_manifest(payload, expected_members=members, repo_root=REPO_ROOT)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--apply", action="store_true")
    action.add_argument("--check", action="store_true")
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    parser.add_argument("--data-root", type=Path)
    args = parser.parse_args()

    if args.check:
        result = check_manifest(args.output)
    else:
        payload = produce_manifest(data_root=args.data_root)
        publish_manifest(args.output, payload)
        universe = load_universe_artifact(UNIVERSE_PATH)
        result = evaluate_manifest(
            payload,
            expected_members=[str(symbol) for symbol in universe["members"]],
            repo_root=REPO_ROOT,
        )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
