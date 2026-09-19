from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

from invest_ml.train import holdout_audit as H


REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = (
    REPO_ROOT
    / "openspec/changes/remediate-t1-readiness-evidence/evidence/t3-candidate-baseline.json"
)
CLASSIFICATIONS_PATH = (
    REPO_ROOT / "invest_ml/train/t3_holdout_2024_audit_classifications.json"
)
EXPORT_INDEX_PATH = REPO_ROOT / "invest_ml/train/t3_run_evidence_export.json"

RELOCATED_REASON_SHA256 = {
    "2a2525195b1e061dea39260dccbf86c12f7a6520715af0988c945bab7239d1dc": "c023b07f26f85e0d34a1a4a3c66506dd9bb18141c754dc1c522807d28d988221",
    "59d87cdfe345188ebe5af90ed5f5d30b10fa0054d4b0de3a3cffdf0cf9b6f855": "c023b07f26f85e0d34a1a4a3c66506dd9bb18141c754dc1c522807d28d988221",
    "ecf131b809394a631dddd79883a141016574bfd0116ef48da4d713df585af274": "426a1bea6d62eaf7c0ab5830922a6349eeea15ddae4daf8567b8cb5a550547c4",
    "ac2cb6727e44ca5789b9f739090705bf456da08b82dca0be3f0c02d4ad99fff8": "26bef5aba146c7583cfb2d685001316547c6f6ad85e4b9e0d8caa46428455e34",
    "9f29e42dd65fecab866d7806532cbc07d910bdc5dcbb7b35459bbff483e661c6": "9e25c120b9ca8d683479d077fb78d423308a5cd17a48d89a634be4bd0987fddb",
    "59f9f9bd46deb6f1dca2e939caed3f86a47e29f462af5aba10d24780997f71a7": "cac9ece0c665653bb2bc6224d3af2fa25429a4049472156cf9d94bf19dfbeeb8",
    "a5bb98537bfcdcc86f506bc9bb0363db348f7807a242e3fb5d29d263a01e448f": "98e1796ea421d942996e3919b591e664f45bb557a8ab2640672c292302fc0149",
    "7b46fda885fc090b7413e707e71cb0706845fa5d95d845acc6f633b7706bab2d": "98e1796ea421d942996e3919b591e664f45bb557a8ab2640672c292302fc0149",
    "a208e2494575fcecbfa82168447ed3d935c9d73f17484164ddd5774bb8379a68": "0edc44bd3e330436e2d6f13dbbf40e6fbac4a3a960e7d69fcb9d1a6a10ccc9f9",
    "03e17d7e2d973e589882b09a07b769c91a4b99f3330230c2b088ba0b325cce10": "0edc44bd3e330436e2d6f13dbbf40e6fbac4a3a960e7d69fcb9d1a6a10ccc9f9",
    "031cc9ca70db26fe9a96a13247544cd6e9ad485b2cb69d3aa586b8fbb2673351": "7cb3f4636ce9e701be9ad2cbb3929180fba5892be61a47c974669f03582fb892",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _baseline() -> dict[str, Any]:
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


def _active_export_backup_path() -> Path:
    export = json.loads(EXPORT_INDEX_PATH.read_text(encoding="utf-8"))
    return (
        REPO_ROOT
        / "evidence/run_evidence"
        / export["generation_id"]
        / "runs/backups/trials-before-t1-20260909Z.jsonl"
    )


def _expected_report_keys(payload: dict[str, Any]) -> set[tuple[str, str, str]]:
    backup = payload["backup_report_windows"]
    keys = {
        (backup["path"], locator, digest)
        for locator, digest in backup["candidates"]
    }
    report = payload["t1_report_window"]
    keys.add((report["path"], report["locator"], report["digest"]))
    return keys


def test_fresh_baseline_has_exact_reconciled_composition() -> None:
    payload = _baseline()
    counts = payload["count_reconciliation"]

    assert counts == {
        "backup_report_window": 15,
        "t1_report_window": 1,
        "relocated_in_range_token": 11,
        "spanning_file_hash_drift": 4,
    }
    assert payload["historical_blocker_count"] == 28
    assert payload["fresh_unique_count"] == sum(counts.values()) == 31
    assert len(payload["backup_report_windows"]["candidates"]) == 15
    assert len(payload["relocated_in_range_tokens"]) == 11
    assert len(payload["spanning_file_hashes"]) == 4
    assert len(payload["shape_first_candidates_outside_count"]) == 4


def test_report_window_classifications_are_exact_and_remain_unverifiable() -> None:
    baseline = _baseline()
    expected = _expected_report_keys(baseline)
    classifications = json.loads(CLASSIFICATIONS_PATH.read_text(encoding="utf-8"))[
        "classifications"
    ]
    rows = [
        row
        for row in classifications
        if row.get("candidate_type") == "report_window"
        and row.get("path")
        in {
            baseline["backup_report_windows"]["path"],
            baseline["t1_report_window"]["path"],
        }
    ]

    actual = {(row["path"], row["locator"], row["digest"]) for row in rows}
    assert actual == expected
    assert len(rows) == len(actual) == 16
    assert all(row["category"] == "unverifiable" for row in rows)
    assert all(row["verdict"] == "unverifiable" for row in rows)
    assert all(row["producer_identity"] == "identity_absent" for row in rows)


def test_exported_backup_reproduces_exact_unique_candidates_and_hash() -> None:
    baseline = _baseline()
    backup = baseline["backup_report_windows"]
    export_backup_path = _active_export_backup_path()
    assert _sha256(export_backup_path) == backup["file_sha256"]

    _, _, candidates = H._scan_run_reports(
        REPO_ROOT,
        (date(2024, 4, 1), date(2026, 7, 27)),
        lambda path: path.read_text(encoding="utf-8"),
        paths=[
            (
                backup["path"],
                export_backup_path,
                {"filesystem_mtime": export_backup_path.stat().st_mtime},
            )
        ],
        commit_index={},
    )
    actual = {
        (candidate["path"], candidate["locator"], candidate["digest"])
        for candidate in candidates
    }
    expected = {
        (backup["path"], locator, digest)
        for locator, digest in backup["candidates"]
    }

    assert actual == expected
    assert len(actual) == 15
    assert all(candidate["producer_identity"] == "identity_absent" for candidate in candidates)


def test_live_t1_report_matches_frozen_candidate_when_available() -> None:
    baseline = _baseline()
    expected = baseline["t1_report_window"]
    report_path = REPO_ROOT / expected["path"]
    if not report_path.exists():
        return

    assert _sha256(report_path) == expected["file_sha256"]
    _, _, candidates = H._scan_run_reports(
        REPO_ROOT,
        (date(2024, 4, 1), date(2026, 7, 27)),
        lambda path: path.read_text(encoding="utf-8"),
        paths=[
            (
                expected["path"],
                report_path,
                {"filesystem_mtime": report_path.stat().st_mtime},
            )
        ],
        commit_index={},
    )
    actual = {
        (candidate["path"], candidate["locator"], candidate["digest"])
        for candidate in candidates
    }

    assert (
        expected["path"],
        expected["locator"],
        expected["digest"],
    ) in actual


def test_relocated_lines_are_rekeyed_without_stale_duplicates() -> None:
    baseline = _baseline()
    classifications = json.loads(CLASSIFICATIONS_PATH.read_text(encoding="utf-8"))[
        "classifications"
    ]
    rows = {
        (row.get("path"), row.get("line_sha256")): row
        for row in classifications
        if row.get("candidate_type") == "in_range_token"
    }
    seen = set()
    for path, stale_line, line_sha256 in baseline["relocated_in_range_tokens"]:
        source_lines = (REPO_ROOT / path).read_text(encoding="utf-8").splitlines()
        live_lines = [
            line_no
            for line_no, line in enumerate(source_lines, 1)
            if hashlib.sha256(line.encode("utf-8")).hexdigest() == line_sha256
        ]
        assert len(live_lines) == 1
        row = rows[(path, line_sha256)]
        assert row["line_no"] == live_lines[0]
        assert row["verdict"] == "clean"
        assert hashlib.sha256(row["reason"].encode("utf-8")).hexdigest() == (
            RELOCATED_REASON_SHA256[line_sha256]
        )
        key = (path, row["line_no"], line_sha256)
        assert key not in seen
        seen.add(key)
        if stale_line != live_lines[0]:
            assert not any(
                candidate.get("candidate_type") == "in_range_token"
                and candidate.get("path") == path
                and candidate.get("line_no") == stale_line
                and candidate.get("line_sha256") == line_sha256
                for candidate in classifications
            )
