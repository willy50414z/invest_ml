"""Freeze and verify the canonical failed T1-v1 evidence without reading outcomes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any


SCHEMA = "invest_ml.t1_v1_failure_baseline/v1"
REPO_ROOT = Path(__file__).resolve().parents[2]
ARTIFACT_PATH = Path(__file__).with_name("t1_v1_failure_baseline.json")

REPORT_REL = Path("runs/t1_full/20260909T094803Z/report.json")
BLOCKER_REL = Path("notes/t1-runs/20260909Z-t1-full-blocking.json")
LEDGER_REL = Path("runs/trials.jsonl")
BACKUP_REL = Path("runs/backups/trials-before-t1-20260909Z.jsonl")
UNIVERSE_REL = Path("universe/tw_long_tb_v1.json")

REPORT_SHA256 = "9fad1c00c716e913431185f61c40d871568f8ec63751f9e52d45902dcab8b15b"
BLOCKER_SHA256 = "d10f2feb385803c176db52dd4cf8a260a65cb056bd1acb1cac389c09afaf8523"
LEDGER_BACKUP_SHA256 = "a0174a9c963e0ea443aff84d0b7fa94ad3bae00c9a95e718b8105c6d4fb16a67"
UNIVERSE_FILE_SHA256 = "3e385e27fb684a38f52552da100ff2a79c8658cb396cd76c0f8075931099ac65"
WINDOWED_MANIFEST_SHA256 = "d6bf5457bc9bf6e4f9e7e804d3d57a5370d61ab8960d2c07d6c8459bb3b8f277"
MEMBERS_SHA256 = "4827d34defdf8f60235afeb49645e1f6c28825c87977a8aa5d38f9319d95647f"

OUT_OF_WINDOW = (
    "1107", "1294", "1295", "1311", "1480", "1523", "1573",
    "1577", "1606", "1623", "1716", "1794", "1807", "2056",
)

EXPECTED_GROUPS = {
    "broker/unknown_in_span_coverage": 4,
    "chip/in_span_missing_bars": 2,
    "chip/unknown_in_span_coverage": 14,
    "financial_ratios/pit_listing_age_unknown": 14,
    "financial_ratios/pit_zero_events_after_listing_age_floor": 24,
    "financial_statements/pit_listing_age_unknown": 14,
    "financial_statements/pit_zero_events_after_listing_age_floor": 24,
    "holding/in_span_missing_bars": 16,
    "holding/unknown_in_span_coverage": 28,
    "lending/unknown_in_span_coverage": 32,
    "price/unknown_in_span_coverage": 14,
}

EXPECTED_NON_OOW_FAMILIES = {
    "financial": 48,
    "holding": 30,
    "lending": 18,
    "chip": 2,
}


class T1V1BaselineError(RuntimeError):
    """The immutable T1-v1 failure baseline is missing or inconsistent."""


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _json_load(path: Path) -> dict[str, Any]:
    def no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in pairs:
            if key in out:
                raise T1V1BaselineError(f"duplicate JSON key in {path}: {key}")
            out[key] = value
        return out

    try:
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=no_duplicates)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise T1V1BaselineError(f"cannot read canonical JSON: {path}") from exc
    if not isinstance(value, dict):
        raise T1V1BaselineError(f"canonical JSON root must be an object: {path}")
    return value


def _canonical_bytes(payload: dict[str, Any]) -> bytes:
    return (
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def payload_sha256(payload: dict[str, Any]) -> str:
    unsigned = dict(payload)
    unsigned.pop("sha256", None)
    return _sha256_bytes(_canonical_bytes(unsigned))


def _regular_file(root: Path, relative: Path) -> Path:
    path = root / relative
    if path.is_symlink() or not path.is_file():
        raise T1V1BaselineError(f"required evidence is not a regular file: {relative}")
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise T1V1BaselineError(f"evidence escapes repository root: {relative}") from exc
    return path


def _violation_identities(report: dict[str, Any]) -> list[dict[str, str]]:
    try:
        rows = report["coverage"]["violations"]
    except (KeyError, TypeError) as exc:
        raise T1V1BaselineError("report has no coverage violations") from exc
    if not isinstance(rows, list):
        raise T1V1BaselineError("coverage violations must be a list")
    identities: list[dict[str, str]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise T1V1BaselineError(f"coverage violation {index} is not an object")
        identity = {key: row.get(key) for key in ("symbol", "source", "reason")}
        if not all(isinstance(value, str) and value for value in identity.values()):
            raise T1V1BaselineError(f"coverage violation {index} has incomplete identity")
        identities.append(identity)  # type: ignore[arg-type]
    identities.sort(key=lambda row: (row["symbol"], row["source"], row["reason"]))
    if len({tuple(row.values()) for row in identities}) != len(identities):
        raise T1V1BaselineError("coverage violation identities are not unique")
    return identities


def _group_counts(rows: list[dict[str, str]]) -> dict[str, int]:
    counts = Counter(f"{row['source']}/{row['reason']}" for row in rows)
    return dict(sorted(counts.items()))


def _non_oow_families(rows: list[dict[str, str]]) -> dict[str, int]:
    out = set(OUT_OF_WINDOW)
    counts: Counter[str] = Counter()
    for row in rows:
        if row["symbol"] in out:
            continue
        source = row["source"]
        family = "financial" if source.startswith("financial_") else source
        counts[family] += 1
    return dict(sorted(counts.items()))


def build_baseline(repo_root: str | Path = REPO_ROOT) -> dict[str, Any]:
    """Build the immutable baseline from the one authorised failed run."""
    root = Path(repo_root).resolve()
    report_path = _regular_file(root, REPORT_REL)
    blocker_path = _regular_file(root, BLOCKER_REL)
    ledger_path = _regular_file(root, LEDGER_REL)
    backup_path = _regular_file(root, BACKUP_REL)
    universe_path = _regular_file(root, UNIVERSE_REL)

    actual_hashes = {
        "report": sha256_file(report_path),
        "blocker": sha256_file(blocker_path),
        "ledger": sha256_file(ledger_path),
        "backup": sha256_file(backup_path),
        "universe": sha256_file(universe_path),
    }
    expected_hashes = {
        "report": REPORT_SHA256,
        "blocker": BLOCKER_SHA256,
        "ledger": LEDGER_BACKUP_SHA256,
        "backup": LEDGER_BACKUP_SHA256,
        "universe": UNIVERSE_FILE_SHA256,
    }
    if actual_hashes != expected_hashes:
        raise T1V1BaselineError(
            f"canonical evidence hashes changed: {actual_hashes!r}"
        )
    if ledger_path.read_bytes() != backup_path.read_bytes():
        raise T1V1BaselineError("pre-T1 backup is not byte-identical to the v1 ledger")

    report = _json_load(report_path)
    blocker = _json_load(blocker_path)
    universe = _json_load(universe_path)
    if report.get("schema") != "invest_ml.t1_full/v1":
        raise T1V1BaselineError("canonical report schema changed")
    if report.get("holdout_look") is not False or report.get("booked") is not False:
        raise T1V1BaselineError("canonical report safety flags changed")
    if report.get("readiness_outcome") is not None:
        raise T1V1BaselineError("canonical failure was retroactively reinterpreted")
    canonical = blocker.get("canonical_run", {})
    if canonical.get("report_path") != REPORT_REL.as_posix():
        raise T1V1BaselineError("blocking artifact points at another report")
    if canonical.get("report_sha256") != REPORT_SHA256:
        raise T1V1BaselineError("blocking artifact report hash changed")
    if canonical.get("rerun_permitted") is not False:
        raise T1V1BaselineError("blocking artifact no longer forbids a v1 rerun")

    manifest = report.get("manifest", {})
    load = manifest.get("load_accounting", {})
    if load != {
        "accounted": 300,
        "expected": 300,
        "loaded": 286,
        "missing": {},
        "out_of_window": {symbol: 0 for symbol in OUT_OF_WINDOW},
    }:
        raise T1V1BaselineError("canonical load accounting changed")
    windowed_sha = manifest.get("windowed_source_fingerprint", {}).get("combined_sha256")
    if windowed_sha != WINDOWED_MANIFEST_SHA256:
        raise T1V1BaselineError("canonical windowed manifest identity changed")
    verification = manifest.get("universe_verification", {})
    if (
        verification.get("name") != "tw_long_tb_v1"
        or verification.get("member_count") != 300
        or verification.get("members_sha256") != MEMBERS_SHA256
        or verification.get("verified") is not True
    ):
        raise T1V1BaselineError("canonical universe verification changed")
    if (
        universe.get("name") != "tw_long_tb_v1"
        or universe.get("members_sha256") != MEMBERS_SHA256
        or len(universe.get("members", [])) != 300
    ):
        raise T1V1BaselineError("tracked universe identity changed")

    violations = _violation_identities(report)
    groups = _group_counts(violations)
    non_oow = _non_oow_families(violations)
    oow_count = sum(row["symbol"] in set(OUT_OF_WINDOW) for row in violations)
    if len(violations) != 186 or oow_count != 88:
        raise T1V1BaselineError("canonical 186/88 violation counts changed")
    if groups != EXPECTED_GROUPS:
        raise T1V1BaselineError(f"canonical violation groups changed: {groups!r}")
    if non_oow != EXPECTED_NON_OOW_FAMILIES:
        raise T1V1BaselineError(f"canonical non-OOW families changed: {non_oow!r}")

    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "status": "frozen_failure",
        "canonical_run": {
            "schema": report["schema"],
            "run_id": "20260909T094803Z",
            "report_path": REPORT_REL.as_posix(),
            "report_sha256": REPORT_SHA256,
            "blocking_path": BLOCKER_REL.as_posix(),
            "blocking_sha256": BLOCKER_SHA256,
            "rerun_permitted": False,
            "holdout_look": False,
            "booked": False,
            "readiness_outcome": None,
        },
        "ledger_before": {
            "path": LEDGER_REL.as_posix(),
            "line_count": len(ledger_path.read_text(encoding="utf-8").splitlines()),
            "sha256": LEDGER_BACKUP_SHA256,
            "backup_path": BACKUP_REL.as_posix(),
            "backup_sha256": LEDGER_BACKUP_SHA256,
            "byte_identical": True,
        },
        "universe": {
            "path": UNIVERSE_REL.as_posix(),
            "file_sha256": UNIVERSE_FILE_SHA256,
            "name": "tw_long_tb_v1",
            "member_count": 300,
            "members_sha256": MEMBERS_SHA256,
        },
        "load_accounting": {
            "expected": 300,
            "loaded": 286,
            "out_of_window": list(OUT_OF_WINDOW),
            "missing": [],
            "accounted": 300,
        },
        "windowed_manifest_sha256": WINDOWED_MANIFEST_SHA256,
        "violation_summary": {
            "total": len(violations),
            "out_of_window_derived": oow_count,
            "non_out_of_window": len(violations) - oow_count,
            "groups": groups,
            "non_out_of_window_families": non_oow,
        },
        "violation_multiset": violations,
    }
    payload["sha256"] = payload_sha256(payload)
    validate_payload(payload)
    return payload


def validate_payload(payload: dict[str, Any]) -> None:
    """Validate a frozen payload without requiring ignored live evidence."""
    if payload.get("schema") != SCHEMA or payload.get("status") != "frozen_failure":
        raise T1V1BaselineError("baseline schema/status is invalid")
    if payload.get("sha256") != payload_sha256(payload):
        raise T1V1BaselineError("baseline payload hash mismatch")
    run = payload.get("canonical_run", {})
    if (
        run.get("report_sha256") != REPORT_SHA256
        or run.get("blocking_sha256") != BLOCKER_SHA256
        or run.get("rerun_permitted") is not False
        or run.get("holdout_look") is not False
        or run.get("booked") is not False
        or run.get("readiness_outcome") is not None
    ):
        raise T1V1BaselineError("baseline canonical run contract mismatch")
    ledger = payload.get("ledger_before", {})
    if (
        ledger.get("sha256") != LEDGER_BACKUP_SHA256
        or ledger.get("backup_sha256") != LEDGER_BACKUP_SHA256
        or ledger.get("byte_identical") is not True
        or ledger.get("line_count") != 15
    ):
        raise T1V1BaselineError("baseline ledger contract mismatch")
    universe = payload.get("universe", {})
    if (
        universe.get("file_sha256") != UNIVERSE_FILE_SHA256
        or universe.get("members_sha256") != MEMBERS_SHA256
        or universe.get("member_count") != 300
    ):
        raise T1V1BaselineError("baseline universe contract mismatch")
    rows = payload.get("violation_multiset")
    if not isinstance(rows, list):
        raise T1V1BaselineError("baseline violation multiset is absent")
    canonical_rows = _violation_identities({"coverage": {"violations": rows}})
    if rows != canonical_rows:
        raise T1V1BaselineError("baseline violation multiset is not canonical")
    summary = payload.get("violation_summary", {})
    if (
        len(rows) != 186
        or summary.get("total") != 186
        or summary.get("out_of_window_derived") != 88
        or summary.get("non_out_of_window") != 98
        or summary.get("groups") != EXPECTED_GROUPS
        or summary.get("non_out_of_window_families") != EXPECTED_NON_OOW_FAMILIES
    ):
        raise T1V1BaselineError("baseline violation summary mismatch")


def validate_live(repo_root: str | Path = REPO_ROOT) -> dict[str, Any]:
    """Rebuild and compare the ignored evidence with the tracked artifact."""
    tracked = _json_load(Path(repo_root) / ARTIFACT_PATH.relative_to(REPO_ROOT))
    validate_payload(tracked)
    rebuilt = build_baseline(repo_root)
    if rebuilt != tracked:
        raise T1V1BaselineError("live v1 evidence differs from the tracked baseline")
    return tracked


def publish(payload: dict[str, Any], target: str | Path = ARTIFACT_PATH) -> Path:
    """Publish once; an existing non-identical baseline is immutable."""
    validate_payload(payload)
    path = Path(target)
    body = _canonical_bytes(payload)
    if path.exists():
        if path.read_bytes() != body:
            raise T1V1BaselineError(f"refusing to overwrite immutable baseline: {path}")
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    temp = Path(temp_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", default=str(REPO_ROOT))
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    if args.apply and args.check:
        parser.error("--apply and --check are mutually exclusive")
    if args.check:
        payload = validate_live(args.repo_root)
    else:
        payload = build_baseline(args.repo_root)
        if args.apply:
            publish(payload, Path(args.repo_root) / ARTIFACT_PATH.relative_to(REPO_ROOT))
    print(json.dumps({
        "ok": True,
        "schema": payload["schema"],
        "sha256": payload["sha256"],
        "violation_count": payload["violation_summary"]["total"],
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ARTIFACT_PATH",
    "OUT_OF_WINDOW",
    "SCHEMA",
    "T1V1BaselineError",
    "build_baseline",
    "payload_sha256",
    "publish",
    "validate_live",
    "validate_payload",
]
