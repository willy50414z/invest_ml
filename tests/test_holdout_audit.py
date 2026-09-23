from __future__ import annotations

import copy
import hashlib
import json
import shutil
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from invest_ml.train import holdout_audit as H
from invest_ml.train.holdout_audit import (
    AUDIT_DEFINITION,
    AUDIT_ID,
    HOLDOUT_AUDIT_PATH,
    REQUIRED_BY,
    SCHEMA,
    SCOPE_LIMITS,
    audit_payload_sha256,
    resolve_holdout_audit,
    scan_repository,
)

EXPECTED = ("2024-04-01", "2026-07-27")
HOLDOUT_START = date.fromisoformat(EXPECTED[0])
HOLDOUT_END = date.fromisoformat(EXPECTED[1])
FIRST_HOLDOUT_YEAR_END = date(HOLDOUT_START.year, 12, 31)


def _inside(day: date) -> date:
    """Fail fast when a fixture date drifts outside the candidate hold-out."""
    assert HOLDOUT_START <= day <= HOLDOUT_END, f"{day} is outside {EXPECTED}"
    return day


def _outside(day: date) -> date:
    """Fail fast when an out-of-window fixture date drifts into the hold-out."""
    assert day < HOLDOUT_START or day > HOLDOUT_END, f"{day} is inside {EXPECTED}"
    return day


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _line_sha256(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _value_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _write_classifications(root: Path, rows: list[dict[str, Any]]) -> Path:
    path = root / "invest_ml/train/t3_holdout_2024_audit_classifications.json"
    _write(
        path,
        json.dumps(
            {
                "schema": "invest_ml.t3_holdout_audit_classifications/v1",
                "classifications": rows,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
    )
    return path


def _append_classification(root: Path, row: dict[str, Any]) -> None:
    path = root / "invest_ml/train/t3_holdout_2024_audit_classifications.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["classifications"].append(row)
    _write(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _classify_line(
    root: Path,
    relative_path: str,
    line_no: int,
    line: str,
    *,
    category: str,
    verdict: str,
    reason: str,
) -> None:
    _append_classification(
        root,
        {
            "candidate_type": "in_range_token",
            "path": relative_path,
            "line_no": line_no,
            "line_sha256": _line_sha256(line),
            "category": category,
            "verdict": verdict,
            "reason": reason,
        },
    )


def _classify_report_window(
    root: Path,
    relative_path: str,
    locator: str,
    digest: str,
    *,
    category: str = "unverifiable",
    verdict: str = "unverifiable",
    reason: str = "The report does not record enough producer identity to recover this window.",
) -> dict[str, Any]:
    row = {
        "candidate_type": "report_window",
        "path": relative_path,
        "locator": locator,
        "digest": digest,
        "category": category,
        "verdict": verdict,
        "reason": reason,
    }
    _append_classification(root, row)
    return row


def _fixture_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    trial = {
        "trial_id": "fixture",
        "train_range": ["2015-01-01", "2020-12-31"],
        "select_range": ["2021-02-01", "2021-12-31"],
        "holdout_range": ["2022-02-01", "2023-12-31"],
        "inner_metric": {"kind": "select", "holdout_look": False},
        "status": "tried",
        "booked": False,
    }
    _write(root / "runs/trials.jsonl", json.dumps(trial) + "\n")
    _write(
        root / "runs/untracked/report.json",
        json.dumps({"panel_window": ["2014-06-01", "2022-01-01"]}) + "\n",
    )
    note_line = "| 1701 | 2024-08-30 | 資料稽核 |"
    _write(
        root / "notes/data-audit.md",
        f"| symbol | terminal date |\n{note_line}\n",
    )
    _write(
        root / "artifacts/model/metadata.json",
        json.dumps({"ranges": {"train": ["2015-01-01", "2020-12-31"]}}) + "\n",
    )
    # Keep every required code-window root present in synthetic repositories.
    # Individual tests add dated evidence to these surfaces as needed.
    _write(root / "invest_ml/train/fixture_driver.py", "FIXTURE = True\n")
    _write(root / "tests/test_fixture_driver.py", "def test_fixture():\n    pass\n")
    _write(root / "docs/fixture.md", "# Fixture\n")
    _write(root / "README.md", "# Fixture repository\n")
    _write_classifications(
        root,
        [
            {
                "candidate_type": "in_range_token",
                "path": "notes/data-audit.md",
                "line_no": 2,
                "line_sha256": _line_sha256(note_line),
                "category": "data_availability",
                "verdict": "clean",
                "reason": "The row records terminal-date source availability for data auditing.",
            }
        ],
    )
    return root


def _payload(root: Path) -> dict[str, Any]:
    scan = scan_repository(root, expected_holdout=EXPECTED)
    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "audit_id": AUDIT_ID,
        "sha256_scope": "canonical JSON excluding top-level sha256",
        "generated_at": "2026-08-30T00:00:00+00:00",
        "git_head": "a" * 40,
        "expected_holdout": list(EXPECTED),
        "required_by": copy.deepcopy(REQUIRED_BY),
        "audit_definition": copy.deepcopy(AUDIT_DEFINITION),
        **scan,
        "scope_limits": copy.deepcopy(SCOPE_LIMITS),
    }
    payload["sha256"] = audit_payload_sha256(payload)
    return payload


def _write_payload(path: Path, payload: dict[str, Any], *, rehash: bool = True) -> None:
    if rehash:
        payload["sha256"] = audit_payload_sha256(payload)
    path.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")


def test_valid_artifact_can_be_honestly_not_clean(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    artifact = tmp_path / "audit.json"
    _write_payload(artifact, _payload(root))

    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=root,
        audit_path=artifact,
    )

    assert resolution.artifact_valid is True
    assert resolution.ok is False
    assert resolution.reason == "audit_not_clean"
    assert resolution.status == "unverifiable"
    assert resolution.face_statuses["registry"] == "unverifiable"
    assert all(resolution.checks.values())


def test_expected_holdout_is_required(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        resolve_holdout_audit(repo_root=tmp_path, audit_path=None)  # type: ignore[call-arg]


def test_unreadable_evidence_face_is_unverifiable_and_not_ok(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)

    def reader(path: Path) -> str:
        if path.name == "report.json":
            raise PermissionError("fixture unreadable")
        return path.read_text(encoding="utf-8")

    scan = scan_repository(root, expected_holdout=EXPECTED, read_text=reader)

    assert scan["faces"]["reports"]["status"] == "unverifiable"
    assert scan["faces"]["reports"]["counts"]["unverifiable"] == 1
    assert scan["ok"] is False


def test_report_known_window_list_path_numeric_scalar_is_not_a_candidate(
    tmp_path: Path,
) -> None:
    """A1: the known feature schema proves a bounded integer is non-temporal."""
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/report.json",
        json.dumps(
            {
                "feature_spec": {
                    "features": [{"params": {"window": 5}}],
                }
            }
        )
        + "\n",
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)
    face = scan["faces"]["reports"]

    assert face["status"] == "clean"
    assert face["counts"]["unverifiable"] == 0
    assert scan["unclassified_count"] == 0


def test_report_status_enum_no_sibling_is_not_a_candidate(tmp_path: Path) -> None:
    """A2: a closed producer enum is not a temporal ``*_start`` field."""
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/report.json",
        json.dumps(
            {
                "boundary_warmup": {
                    "rows": [{"coverage_status_at_select_start": "available"}],
                }
            }
        )
        + "\n",
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)
    face = scan["faces"]["reports"]

    assert face["status"] == "clean"
    assert face["counts"]["unverifiable"] == 0
    assert scan["unclassified_count"] == 0


def test_classified_binary_asset_report_is_clean(tmp_path: Path) -> None:
    """A3: non-UTF-8 reports become hash-bound candidates, never parse errors."""
    root = _fixture_repo(tmp_path)
    policy = root / "runs/model/policy.zip"
    policy.parent.mkdir(parents=True, exist_ok=True)
    policy.write_bytes(b"PK\x03\x04\xff\xfe\x80fixture-policy")
    _append_classification(
        root,
        {
            "candidate_type": "binary_asset",
            "path": "runs/model/policy.zip",
            "file_sha256": _file_sha256(policy),
            "category": "binary_asset",
            "verdict": "clean",
            "reason": "The hash-bound SB3 policy blob contains no UTF-8 report metadata.",
        },
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)
    face = scan["faces"]["reports"]

    assert scan["classifications_valid"] is True
    assert scan["unclassified_count"] == 0
    assert face["status"] == "clean"
    assert any(
        hit["locator"] == "runs/model/policy.zip"
        and hit["classification"] == "binary_asset"
        for hit in face["clean_hits"]
    )


def _assert_unclassified_report_window(
    root: Path,
    *,
    relative_path: str,
    locator: str,
) -> dict[str, Any]:
    scan = scan_repository(root, expected_holdout=EXPECTED)
    hit = next(
        row
        for row in scan["faces"]["reports"]["unverifiable_hits"]
        if row["classification"] == "unclassified"
        and row["evidence"].get("candidate_type") == "report_window"
        and row["evidence"].get("path") == relative_path
        and row["evidence"].get("locator") == locator
    )
    assert scan["ok"] is False
    return hit


def test_report_window_iso_pair_is_detected_as_holdout_violation(tmp_path: Path) -> None:
    """B1: a date interval must not be hidden by the numeric-window exclusion."""
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/report.json",
        json.dumps(
            {"window": [HOLDOUT_START.isoformat(), FIRST_HOLDOUT_YEAR_END.isoformat()]}
        )
        + "\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    detail = face["violation_hits"][0]["violation_details"][0]
    assert detail["field"] == "window"
    assert detail["overlap"] == [
        HOLDOUT_START.isoformat(),
        FIRST_HOLDOUT_YEAR_END.isoformat(),
    ]


def test_report_window_iso_string_is_detected_as_holdout_violation(tmp_path: Path) -> None:
    """B2: two ordered ISO tokens in a string remain an interval."""
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/report.json",
        json.dumps(
            {
                "window": (
                    f"{HOLDOUT_START.isoformat()}..{FIRST_HOLDOUT_YEAR_END.isoformat()}"
                )
            }
        )
        + "\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    detail = face["violation_hits"][0]["violation_details"][0]
    assert detail["field"] == "window"
    assert detail["recorded_range"] == [
        HOLDOUT_START.isoformat(),
        FIRST_HOLDOUT_YEAR_END.isoformat(),
    ]


def test_report_window_malformed_date_like_value_is_unverifiable(tmp_path: Path) -> None:
    """B3: partial parse failure is evidence uncertainty, never non-temporal proof."""
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/report.json",
        json.dumps({"window": [HOLDOUT_START.isoformat(), "oops"]}) + "\n",
    )

    _assert_unclassified_report_window(
        root,
        relative_path="runs/untracked/report.json",
        locator="window",
    )


@pytest.mark.parametrize(
    ("payload", "locator"),
    [
        pytest.param({"params": {"window": 5}}, "params.window", id="B4-unknown-path"),
        pytest.param(
            {"feature_spec": {"features": [{"params": {"window": 20240401}}]}},
            "feature_spec.features.0.params.window",
            id="B5-out-of-shape-scalar",
        ),
        pytest.param(
            {"feature_spec": {"features": [{"params": {"window": [20240401, 20241231]}}]}},
            "feature_spec.features.0.params.window",
            id="B6-numeric-pair",
        ),
        pytest.param(
            {"feature_spec": {"features": {"0": {"params": {"window": 5}}}}},
            "feature_spec.features.0.params.window",
            id="B23-numeric-key-object",
        ),
    ],
)
def test_report_numeric_window_exclusion_is_schema_and_container_scoped(
    tmp_path: Path,
    payload: dict[str, Any],
    locator: str,
) -> None:
    root = _fixture_repo(tmp_path)
    _write(root / "runs/untracked/report.json", json.dumps(payload) + "\n")

    _assert_unclassified_report_window(
        root,
        relative_path="runs/untracked/report.json",
        locator=locator,
    )


@pytest.mark.parametrize(
    ("payload", "locator"),
    [
        pytest.param(
            {"evaluation_start": HOLDOUT_START.isoformat()},
            "evaluation_start",
            id="B7-start-only",
        ),
        pytest.param({"phase_start": "not-a-date"}, "phase_start", id="B8-unknown-string"),
        pytest.param(
            {"boundary_warmup": {"rows": [{"coverage_status_at_select_start": "brand_new_status"}]}},
            "boundary_warmup.rows.0.coverage_status_at_select_start",
            id="B9-unknown-enum",
        ),
        pytest.param({"evaluation_start": None}, "evaluation_start", id="B10-null"),
        pytest.param({"evaluation_start": 1712000000}, "evaluation_start", id="B11-epoch"),
        pytest.param({"evaluation_start": {"y": 2024}}, "evaluation_start", id="B12-object"),
        pytest.param(
            {"evaluation_start": [HOLDOUT_START.isoformat()]},
            "evaluation_start",
            id="B12-list",
        ),
        pytest.param(
            {"evaluation_end": HOLDOUT_START.isoformat()},
            "evaluation_end",
            id="B13-end-only",
        ),
        pytest.param(
            {
                "boundary_warmup": {
                    "rows": {"0": {"coverage_status_at_select_start": "available"}},
                }
            },
            "boundary_warmup.rows.0.coverage_status_at_select_start",
            id="B24-status-numeric-key-object",
        ),
    ],
)
def test_report_start_end_fields_fail_closed_except_exact_status_schema(
    tmp_path: Path,
    payload: dict[str, Any],
    locator: str,
) -> None:
    root = _fixture_repo(tmp_path)
    _write(root / "runs/untracked/report.json", json.dumps(payload) + "\n")

    _assert_unclassified_report_window(
        root,
        relative_path="runs/untracked/report.json",
        locator=locator,
    )


def test_binary_report_without_classification_is_unverifiable(tmp_path: Path) -> None:
    """B14: binary detection creates a candidate; it does not imply clean."""
    root = _fixture_repo(tmp_path)
    policy = root / "runs/model/policy.zip"
    policy.parent.mkdir(parents=True, exist_ok=True)
    policy.write_bytes(b"PK\x03\x04\xff\xfe\x80fixture-policy")

    scan = scan_repository(root, expected_holdout=EXPECTED)
    hit = next(
        row
        for row in scan["faces"]["reports"]["unverifiable_hits"]
        if row["locator"] == "runs/model/policy.zip"
    )

    assert hit["classification"] == "unclassified"
    assert hit["evidence"]["candidate_type"] == "binary_asset"


def test_binary_report_hash_drift_is_unverifiable(tmp_path: Path) -> None:
    """B15: a classification is bound to exact bytes."""
    root = _fixture_repo(tmp_path)
    policy = root / "runs/model/policy.zip"
    policy.parent.mkdir(parents=True, exist_ok=True)
    policy.write_bytes(b"PK\x03\x04\xff\xfe\x80fixture-policy-v1")
    _append_classification(
        root,
        {
            "candidate_type": "binary_asset",
            "path": "runs/model/policy.zip",
            "file_sha256": _file_sha256(policy),
            "category": "binary_asset",
            "verdict": "clean",
            "reason": "The policy bytes were reviewed at this exact digest.",
        },
    )
    policy.write_bytes(b"PK\x03\x04\xff\xfe\x80fixture-policy-v2")

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    assert any(hit["classification"] == "classification_stale" for hit in face["unverifiable_hits"])
    assert any(hit["classification"] == "unclassified" for hit in face["unverifiable_hits"])


def test_report_window_without_classification_is_unverifiable(tmp_path: Path) -> None:
    """B16: every unresolved report field requires an exact-set row."""
    root = _fixture_repo(tmp_path)
    line = "[holdout dry] n=100 observed=0.01 p=0.03"
    _write(root / "runs/untracked/holdout.log", line + "\n")

    _assert_unclassified_report_window(
        root,
        relative_path="runs/untracked/holdout.log",
        locator="line[1].holdout",
    )


def test_report_window_digest_drift_is_unverifiable(tmp_path: Path) -> None:
    """B17: textual report rows are bound to the complete source line."""
    root = _fixture_repo(tmp_path)
    path = root / "runs/untracked/holdout.log"
    old_line = "[holdout dry] n=100 observed=0.01 p=0.03"
    _write(path, old_line + "\n")
    _classify_report_window(
        root,
        "runs/untracked/holdout.log",
        "line[1].holdout",
        _line_sha256(old_line),
    )
    _write(path, old_line + " null_mean=0.001\n")

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    assert any(hit["classification"] == "classification_stale" for hit in face["unverifiable_hits"])
    assert any(hit["classification"] == "unclassified" for hit in face["unverifiable_hits"])


@pytest.mark.parametrize("direction", ["report-on-notes", "note-on-reports"])
def test_classification_table_rejects_cross_surface_candidate_types(
    tmp_path: Path,
    direction: str,
) -> None:
    """B18: a valid digest cannot move a candidate vocabulary across surfaces."""
    root = _fixture_repo(tmp_path)
    if direction == "report-on-notes":
        _append_classification(
            root,
            {
                "candidate_type": "report_window",
                "path": "notes/data-audit.md",
                "locator": "line[2].holdout",
                "digest": "a" * 64,
                "category": "unverifiable",
                "verdict": "unverifiable",
                "reason": "A report candidate type cannot classify notes evidence.",
            },
        )
    else:
        _append_classification(
            root,
            {
                "candidate_type": "in_range_token",
                "path": "runs/untracked/report.json",
                "line_no": 1,
                "line_sha256": "a" * 64,
                "category": "data_availability",
                "verdict": "clean",
                "reason": "A notes candidate type cannot classify reports evidence.",
            },
        )

    scan = scan_repository(root, expected_holdout=EXPECTED)

    assert scan["classifications_valid"] is False
    assert any(
        "candidate type is not allowed" in detail
        for face in scan["faces"].values()
        for hit in face["unverifiable_hits"]
        if hit["classification"] == "classification_table_invalid"
        for detail in hit["unverifiable_details"]
    )


def test_report_window_classification_rejects_unknown_category(tmp_path: Path) -> None:
    """B19: report_window has no clean category in this contract revision."""
    root = _fixture_repo(tmp_path)
    _classify_report_window(
        root,
        "runs/untracked/report.json",
        "params.window",
        "a" * 64,
        category="non_temporal_field_confirmed",
        verdict="clean",
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)

    assert scan["classifications_valid"] is False
    assert any(
        "closed vocabulary" in detail
        for face in scan["faces"].values()
        for hit in face["unverifiable_hits"]
        if hit["classification"] == "classification_table_invalid"
        for detail in hit["unverifiable_details"]
    )


def test_duplicate_report_window_classification_is_invalid(tmp_path: Path) -> None:
    """B20: duplicate keys cannot overwrite or wash a report candidate."""
    root = _fixture_repo(tmp_path)
    line = "[holdout dry] n=100 observed=0.01 p=0.03"
    _write(root / "runs/untracked/holdout.log", line + "\n")
    row = _classify_report_window(
        root,
        "runs/untracked/holdout.log",
        "line[1].holdout",
        _line_sha256(line),
    )
    _append_classification(root, copy.deepcopy(row))

    scan = scan_repository(root, expected_holdout=EXPECTED)

    assert scan["classifications_valid"] is False
    assert any(
        "duplicate classification key" in detail
        for face in scan["faces"].values()
        for hit in face["unverifiable_hits"]
        if hit["classification"] == "classification_table_invalid"
        for detail in hit["unverifiable_details"]
    )


def test_report_json_and_io_errors_never_enter_binary_classification(
    tmp_path: Path,
) -> None:
    """B21: only Unicode decoding failures are binary candidates."""
    root = _fixture_repo(tmp_path)
    _write(root / "runs/untracked/bad.json", "{not-json}\n")
    _write(root / "runs/untracked/denied.log", "holdout=unknown\n")

    def reader(path: Path) -> str:
        if path.name == "denied.log":
            raise PermissionError("fixture denied")
        return path.read_text(encoding="utf-8")

    scan = scan_repository(root, expected_holdout=EXPECTED, read_text=reader)
    hits = {
        hit["locator"]: hit
        for hit in scan["faces"]["reports"]["unverifiable_hits"]
        if hit["locator"] in {"runs/untracked/bad.json", "runs/untracked/denied.log"}
    }

    assert set(hits) == {"runs/untracked/bad.json", "runs/untracked/denied.log"}
    assert all(hit["classification"] == "report_unreadable" for hit in hits.values())
    assert all(hit["evidence"].get("candidate_type") is None for hit in hits.values())


def test_non_report_faces_and_locator_strings_are_byte_stable(tmp_path: Path) -> None:
    """B22: typed JSON paths must not alter any non-reports face payload."""
    root = _fixture_repo(tmp_path)
    scan = scan_repository(root, expected_holdout=EXPECTED)
    snapshot = {
        name: scan["faces"][name]
        for name in ("trials", "artifacts", "notes", "code_windows", "registry")
    }
    encoded = json.dumps(
        snapshot,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")

    assert hashlib.sha256(encoded).hexdigest() == (
        "2a6157a05898e16cf94f957a24ce05c1c119c027c4f223002e7c7a3e4bbc9b13"
    )


def test_mixed_trial_keeps_violation_and_unverifiable_independently(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    mixed = {
        "trial_id": "mixed",
        "train_range": ["2015-01-01", "2020-12-31"],
        "select_range": ["2021-02-01", "2021-12-31"],
        # holdout_range is deliberately absent while inner_metric proves overlap.
        "inner_metric": {"evaluation_date": "2024-06-03", "kind": "selection"},
    }
    _write(root / "runs/trials.jsonl", json.dumps(mixed) + "\n")

    scan = scan_repository(root, expected_holdout=EXPECTED)
    face = scan["faces"]["trials"]

    assert face["status"] == "violation"
    assert face["counts"] == {"violation": 1, "unverifiable": 1, "clean": 0, "mechanical_non_temporal": 0}
    assert face["violation_hits"][0]["locator"] == "runs/trials.jsonl:1"
    assert face["unverifiable_hits"][0]["locator"] == "runs/trials.jsonl:1"
    assert face["findings"][0]["violation_details"][0]["field"] == "inner_metric.evaluation_date"
    assert scan["status"] == "violation"


def test_every_jsonl_row_is_scanned_without_trial_id_reduction(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    clean = json.loads((root / "runs/trials.jsonl").read_text(encoding="utf-8"))
    contaminated = copy.deepcopy(clean)
    contaminated["holdout_range"] = ["2024-01-01", "2024-12-31"]
    _write(
        root / "runs/trials.jsonl",
        json.dumps(contaminated) + "\n" + json.dumps(clean) + "\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["trials"]

    assert face["record_count"] == 2
    assert face["counts"] == {"violation": 1, "unverifiable": 0, "clean": 1, "mechanical_non_temporal": 0}
    assert face["violation_hits"][0]["locator"].endswith(":1")


def test_note_selection_use_is_a_violation_with_detail(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    line = "模型選擇使用 holdout lift 評估 2024-01-01 至 2024-12-31。"
    _write(
        root / "notes/selection.md",
        f"{line}\n",
    )
    _classify_line(
        root,
        "notes/selection.md",
        1,
        line,
        category="selection_decision",
        verdict="violation",
        reason="This line records candidate hold-out results used for model selection.",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["notes"]

    assert face["status"] == "violation"
    # A syntactic interval is one evidence record, not two independent points.
    assert face["counts"]["violation"] == 1
    assert all(hit["classification"] == "selection_decision" for hit in face["violation_hits"])
    assert "模型選擇使用" in face["findings"][0]["violation_details"][0]["line"]


def test_note_data_audit_is_clean_and_rationale_is_frozen(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    payload = _payload(root)
    hits = payload["faces"]["notes"]["clean_hits"]

    audit_hit = next(hit for hit in hits if "2024-08-30" in hit["evidence"].get("dates", []))
    assert audit_hit["classification"] == "data_availability"
    assert "terminal-date" in audit_hit["evidence"]["reason"]
    assert payload["faces"]["notes"]["status"] == "clean"


@pytest.mark.parametrize("tamper", ["conclusion", "file_list", "file_hash"])
def test_rehashed_artifact_tampering_fails_independent_recompute(
    tmp_path: Path, tamper: str
) -> None:
    root = _fixture_repo(tmp_path)
    payload = _payload(root)
    if tamper == "conclusion":
        payload["faces"]["trials"]["status"] = "violation"
    elif tamper == "file_list":
        payload["scan_files"].pop()
    else:
        payload["scan_files"][0]["sha256"] = "0" * 64
    artifact = tmp_path / "audit.json"
    _write_payload(artifact, payload)

    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=root,
        audit_path=artifact,
    )

    assert resolution.artifact_valid is False
    assert resolution.ok is False
    assert resolution.reason in {"artifact_stale", "artifact_conclusion_mismatch"}


def test_direct_payload_tampering_fails_self_hash(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    payload = _payload(root)
    payload["ok"] = True
    artifact = tmp_path / "audit.json"
    _write_payload(artifact, payload, rehash=False)

    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=root,
        audit_path=artifact,
    )

    assert resolution.reason == "artifact_sha256_mismatch"
    assert resolution.artifact_valid is False
    assert resolution.ok is False


def test_changed_scanned_file_makes_artifact_stale(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    artifact = tmp_path / "audit.json"
    _write_payload(artifact, _payload(root))
    _write(root / "runs/untracked/report.json", json.dumps({"holdout_range": list(EXPECTED)}))

    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=root,
        audit_path=artifact,
    )

    assert resolution.reason == "artifact_stale"
    assert resolution.artifact_valid is False
    assert resolution.ok is False


def test_missing_artifact_fails_closed(tmp_path: Path) -> None:
    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=_fixture_repo(tmp_path),
        audit_path=tmp_path / "missing.json",
    )

    assert resolution.reason == "artifact_unavailable"
    assert resolution.artifact_valid is False
    assert resolution.ok is False


@pytest.mark.parametrize("missing", ["registry", "P16", "machine_local_runs"])
def test_scope_limits_require_registry_p16_and_machine_local_runs(
    tmp_path: Path, missing: str
) -> None:
    root = _fixture_repo(tmp_path)
    payload = _payload(root)
    if missing == "registry":
        payload["scope_limits"]["unscanned"] = [
            row for row in payload["scope_limits"]["unscanned"]
            if row["id"] != "invest_lab_registry"
        ]
    elif missing == "P16":
        payload["scope_limits"]["structural_gaps"] = []
    else:
        payload["scope_limits"]["structural_gaps"] = [
            row for row in payload["scope_limits"]["structural_gaps"]
            if row["id"] != "gitignored_run_evidence_machine_local"
        ]
    artifact = tmp_path / "audit.json"
    _write_payload(artifact, payload)

    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=root,
        audit_path=artifact,
    )

    assert resolution.reason == "scope_limits_incomplete"
    assert resolution.artifact_valid is False
    assert resolution.ok is False


def test_scan_inventory_includes_untracked_files_without_git_index(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)

    inventory = scan_repository(root, expected_holdout=EXPECTED)["scan_files"]

    assert any(row["path"] == "runs/untracked/report.json" for row in inventory)
    assert all(row["sha256"] and len(row["sha256"]) == 64 for row in inventory)


def test_invalid_json_report_is_unverifiable(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(root / "runs/untracked/report.json", "not-json\n")

    scan = scan_repository(root, expected_holdout=EXPECTED)

    assert scan["faces"]["reports"]["status"] == "unverifiable"
    assert scan["ok"] is False


def test_report_overlap_is_a_violation(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/report.json",
        json.dumps({"adjudicate_range": ["2025-01-01", "2025-06-30"]}) + "\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    assert face["status"] == "violation"
    assert face["violation_hits"][0]["violation_details"][0]["field"] == "adjudicate_range"


def test_top_level_window_overlap_is_a_violation(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    window_start = _outside(HOLDOUT_START - timedelta(days=31))
    window_end = _inside(HOLDOUT_START + timedelta(days=29))
    assert window_start < window_end
    _write(
        root / "runs/untracked/report.json",
        json.dumps({"window": [window_start.isoformat(), window_end.isoformat()]}) + "\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    assert face["status"] == "violation"
    detail = face["violation_hits"][0]["violation_details"][0]
    assert detail["field"] == "window"
    assert detail["overlap"] == [HOLDOUT_START.isoformat(), window_end.isoformat()]


def test_malformed_top_level_window_is_unverifiable(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(root / "runs/untracked/report.json", json.dumps({"window": "not-a-range"}) + "\n")

    hit = _assert_unclassified_report_window(
        root,
        relative_path="runs/untracked/report.json",
        locator="window",
    )

    assert hit["evidence"]["value"] == "not-a-range"


def test_note_selection_heading_ties_next_line_range_to_use(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    selection_end = _inside(date(HOLDOUT_START.year, 12, 31))
    range_line = f"Range: {HOLDOUT_START.isoformat()} to {selection_end.isoformat()}"
    _write(
        root / "notes/multiline-selection.md",
        "## Holdout evaluation used for model selection\n"
        f"{range_line}\n",
    )
    _classify_line(
        root,
        "notes/multiline-selection.md",
        2,
        range_line,
        category="selection_decision",
        verdict="violation",
        reason="The preceding heading establishes that this range was used for model selection.",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["notes"]

    hit = next(row for row in face["violation_hits"] if "multiline-selection" in row["locator"])
    assert hit["classification"] == "selection_decision"
    assert hit["evidence"]["dates"] == [
        HOLDOUT_START.isoformat(),
        selection_end.isoformat(),
    ]
    assert "preceding heading" in hit["evidence"]["reason"]


def test_note_holdout_definition_links_to_later_selection_evidence(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    definition_end = _inside(date(HOLDOUT_START.year, 12, 31))
    holdout_line = f"Holdout: {HOLDOUT_START.isoformat()} to {definition_end.isoformat()}"
    _write(
        root / "notes/cross-section-selection.md",
        "## Evaluation split\n"
        f"{holdout_line}\n"
        "\n"
        "## Controlled experiment deciding feature set\n"
        "| variant | HOLDOUT lift |\n"
        "| baseline | +0.2% |\n",
    )
    _classify_line(
        root,
        "notes/cross-section-selection.md",
        2,
        holdout_line,
        category="selection_decision",
        verdict="violation",
        reason="The later experiment table explicitly uses this hold-out to decide the feature set.",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["notes"]

    hit = next(row for row in face["violation_hits"] if "cross-section-selection" in row["locator"])
    assert hit["classification"] == "selection_decision"
    assert "experiment table" in hit["evidence"]["reason"]


def test_note_range_spanning_holdout_is_a_violation_when_endpoints_are_outside(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "notes/spanning-selection.md",
        "Model selection used holdout evaluation range "
        "2023-01-01 to 2027-01-01.\n",
    )
    note = root / "notes/spanning-selection.md"
    _append_classification(
        root,
        {
            "candidate_type": "spanning_candidate",
            "path": "notes/spanning-selection.md",
            "file_sha256": _file_sha256(note),
            "category": "spanning_selection_interval",
            "verdict": "violation",
            "reason": "The explicit model-selection interval spans the full candidate hold-out.",
        },
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["notes"]

    hit = next(row for row in face["violation_hits"] if "spanning-selection" in row["locator"])
    detail = hit["violation_details"][0]
    assert detail["before_dates"] == ["2023-01-01"]
    assert detail["after_dates"] == ["2027-01-01"]


def test_inner_metric_iso_timestamp_overlap_is_a_violation(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    trial = json.loads((root / "runs/trials.jsonl").read_text(encoding="utf-8"))
    trial["inner_metric"]["evaluation_date"] = "2024-06-03T00:00:00Z"
    _write(root / "runs/trials.jsonl", json.dumps(trial) + "\n")

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["trials"]

    assert face["status"] == "violation"
    detail = face["violation_hits"][0]["violation_details"][0]
    assert detail["field"] == "inner_metric.evaluation_date"
    assert detail["recorded_range"] == ["2024-06-03", "2024-06-03"]


def test_inner_metric_bad_timestamp_is_unverifiable(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    trial = json.loads((root / "runs/trials.jsonl").read_text(encoding="utf-8"))
    trial["inner_metric"]["evaluation_timestamp"] = "not-a-timestamp"
    _write(root / "runs/trials.jsonl", json.dumps(trial) + "\n")

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["trials"]

    assert face["status"] == "unverifiable"
    assert "malformed explicit range: inner_metric.evaluation_timestamp" in (
        face["unverifiable_hits"][0]["unverifiable_details"]
    )


def test_run_text_log_candidate_selection_range_is_a_violation(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/selection.log",
        "[holdout selection] range: 2024-03-01 to 2024-09-30\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    hit = next(row for row in face["violation_hits"] if row["locator"].endswith("selection.log"))
    assert hit["classification"] == "run_report_text_metadata"
    assert hit["violation_details"][0]["recorded_range"] == ["2024-03-01", "2024-09-30"]
    assert "runs/untracked/selection.log" in face["files"]


def test_run_text_line_scans_each_named_window_independently(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/multi-window.log",
        "train_range: 2015-01-01 to 2020-12-31; "
        "holdout_range: 2024-01-01 to 2024-12-31\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    hit = next(row for row in face["violation_hits"] if row["locator"].endswith("multi-window.log"))
    assert hit["violation_details"][0]["field"] == "line[1].holdout_range"
    assert hit["violation_details"][0]["recorded_range"] == ["2024-01-01", "2024-12-31"]


def test_repeated_text_field_names_have_distinct_typed_identity(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    text = (
        "window: 2024-05-01 to 2024-06-01; "
        "window: 2024-07-01 to 2024-08-01\n"
    )
    _write(root / "runs/untracked/repeated-window.log", text)
    findings: list[H.RangeFinding] = []

    intervals, malformed = H._text_usage_windows(text, findings=findings)
    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]
    hit = next(
        row
        for row in face["violation_hits"]
        if row["locator"].endswith("repeated-window.log")
    )

    assert malformed == []
    assert len(intervals) == 2
    assert {finding.display_locator for finding in findings} == {"line[1].window"}
    assert len({finding.typed_locator for finding in findings}) == 2
    assert len(hit["violation_details"]) == 2


def test_run_csv_header_and_data_row_candidate_holdout_is_a_violation(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/windows.csv",
        "train_range,holdout_range\n"
        "2015-01-01 to 2020-12-31,2024-01-01 to 2024-12-31\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    hit = next(row for row in face["violation_hits"] if row["locator"].endswith("windows.csv"))
    assert hit["violation_details"][0]["field"] == "line[2].holdout_range"
    assert hit["violation_details"][0]["recorded_range"] == ["2024-01-01", "2024-12-31"]


def test_repeated_csv_headers_have_distinct_typed_identity(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    text = (
        "window,window\n"
        "2024-05-01 to 2024-06-01,2024-07-01 to 2024-08-01\n"
    )
    _write(root / "runs/untracked/repeated-window.csv", text)
    findings: list[H.RangeFinding] = []

    intervals, malformed = H._text_usage_windows(
        text,
        csv_mode=True,
        findings=findings,
    )
    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]
    hit = next(
        row
        for row in face["violation_hits"]
        if row["locator"].endswith("repeated-window.csv")
    )

    assert malformed == []
    assert len(intervals) == 2
    assert {finding.display_locator for finding in findings} == {"line[2].window"}
    assert len({finding.typed_locator for finding in findings}) == 2
    assert len(hit["violation_details"]) == 2


def test_range_identity_collision_fails_closed_at_scan_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _fixture_repo(tmp_path)
    _write(root / "runs/untracked/collision.log", "window: 2024-05-01 to 2024-06-01\n")

    def _raise_identity_error(*args: Any, **kwargs: Any) -> Any:
        raise H.RangeFindingIdentityError("synthetic canonical identity collision")

    monkeypatch.setattr(H, "_text_usage_windows", _raise_identity_error)
    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    assert face["status"] == "unverifiable"
    assert any(
        hit["classification"] == "range_finding_identity_collision"
        for hit in face["unverifiable_hits"]
    )


def test_run_csv_unresolved_window_is_an_unclassified_candidate(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/ambiguous.csv",
        "train_range,holdout_range\n"
        "2015-01-01 to 2020-12-31,not-recorded\n",
    )

    _assert_unclassified_report_window(
        root, relative_path="runs/untracked/ambiguous.csv", locator="line[2].holdout_range"
    )
    # The helper proves this CSV cell increments the hash-bound unclassified set.


def test_run_text_log_without_machine_readable_range_is_unverifiable(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/holdout.log",
        "[holdout dry] n=100 observed=0.01 p=0.03\n",
    )

    hit = _assert_unclassified_report_window(
        root,
        relative_path="runs/untracked/holdout.log",
        locator="line[1].holdout",
    )

    assert hit["evidence"]["value"].startswith("[holdout dry]")


def test_text_artifact_metadata_overlap_is_unverifiable_until_classified(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "artifacts/model/metadata.yaml",
        "holdout_range: [2024-02-01, 2024-10-31]\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]

    assert face["status"] == "unverifiable"
    assert face["violation_hits"] == []
    hit = next(
        row for row in face["unverifiable_hits"] if row["classification"] == "unclassified"
    )
    assert hit["evidence"]["recorded_range"] == ["2024-02-01", "2024-10-31"]
    assert hit["evidence"]["overlap"] == ["2024-04-01", "2024-10-31"]


def test_note_non_allowlisted_text_suffix_is_scanned_and_inventoried(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    line = "Model selection used holdout evaluation 2024-01-01 to 2024-12-31."
    _write(
        root / "notes/selection.rst",
        f"{line}\n",
    )
    _classify_line(
        root,
        "notes/selection.rst",
        1,
        line,
        category="selection_decision",
        verdict="violation",
        reason="The RST record explicitly documents selection use.",
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)

    face = scan["faces"]["notes"]
    assert face["status"] == "violation"
    assert "notes/selection.rst" in face["files"]
    inventory = next(row for row in scan["scan_files"] if row["path"] == "notes/selection.rst")
    assert inventory["face"] == "notes"
    assert inventory["sha256"] and len(inventory["sha256"]) == 64


def test_note_non_utf8_file_is_inventoried_and_unverifiable(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    binary_note = root / "notes/evidence.bin"
    binary_note.write_bytes(b"\xff\xfe\x00\x80")

    scan = scan_repository(root, expected_holdout=EXPECTED)

    face = scan["faces"]["notes"]
    hit = next(row for row in face["unverifiable_hits"] if row["locator"] == "notes/evidence.bin")
    assert hit["classification"] == "unclassified"
    inventory = next(row for row in scan["scan_files"] if row["path"] == "notes/evidence.bin")
    assert inventory["sha256"] and len(inventory["sha256"]) == 64


def test_note_path_data_keyword_cannot_override_preceding_selection_context(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    range_line = "Range: 2024-01-01 to 2024-12-31"
    _write(
        root / "notes/finmind-selection.md",
        "## Holdout evaluation used for model selection\n"
        f"{range_line}\n",
    )
    _classify_line(
        root,
        "notes/finmind-selection.md",
        2,
        range_line,
        category="selection_decision",
        verdict="violation",
        reason="Human review confirms the range belongs to the selection heading.",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["notes"]

    hit = next(row for row in face["violation_hits"] if "finmind-selection" in row["locator"])
    assert hit["classification"] == "selection_decision"
    assert "selection heading" in hit["evidence"]["reason"]


def test_explicit_terminal_audit_negation_stays_clean_near_selection_context(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    audit_line = "1701 2024-08-30 is a terminal-outcome data audit, not model selection."
    _write(
        root / "notes/audit-summary.md",
        "Repository records contain no model selection usage.\n"
        f"{audit_line}\n",
    )
    _classify_line(
        root,
        "notes/audit-summary.md",
        2,
        audit_line,
        category="data_availability",
        verdict="clean",
        reason="Human review confirms this is terminal-outcome availability evidence.",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["notes"]

    hit = next(row for row in face["clean_hits"] if "audit-summary" in row["locator"])
    assert hit["classification"] == "data_availability"
    assert "availability evidence" in hit["evidence"]["reason"]


@pytest.mark.parametrize(
    ("timestamp", "expected_status"),
    [
        (f"{(HOLDOUT_START - timedelta(days=1)).isoformat()}T23:30:00-01:00", "violation"),
        (f"{HOLDOUT_START.isoformat()}T00:30:00+01:00", "clean"),
        (f"{HOLDOUT_END.isoformat()}T23:30:00-01:00", "clean"),
        (f"{(HOLDOUT_END + timedelta(days=1)).isoformat()}T00:30:00+01:00", "violation"),
    ],
)
def test_inner_metric_offset_timestamp_uses_utc_date(
    tmp_path: Path,
    timestamp: str,
    expected_status: str,
) -> None:
    root = _fixture_repo(tmp_path)
    trial = json.loads((root / "runs/trials.jsonl").read_text(encoding="utf-8"))
    trial["inner_metric"]["evaluation_timestamp"] = timestamp
    _write(root / "runs/trials.jsonl", json.dumps(trial) + "\n")

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["trials"]

    assert face["status"] == expected_status


def test_inner_metric_naive_timestamp_near_holdout_boundary_is_unverifiable(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    trial = json.loads((root / "runs/trials.jsonl").read_text(encoding="utf-8"))
    trial["inner_metric"]["evaluation_timestamp"] = f"{HOLDOUT_START.isoformat()}T12:00:00"
    _write(root / "runs/trials.jsonl", json.dumps(trial) + "\n")

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["trials"]

    assert face["status"] == "unverifiable"
    assert face["violation_hits"] == []
    assert "naive datetime near hold-out boundary" in " ".join(
        face["unverifiable_hits"][0]["unverifiable_details"]
    )


def test_note_selection_window_without_use_verb_is_not_clean(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "notes/selection-window.md",
        "Model selection window: 2024-01-01 to 2024-12-31\n",
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)

    assert scan["faces"]["notes"]["status"] == "unverifiable"
    assert scan["unclassified_count"] >= 1


def test_cross_line_outer_dates_create_spanning_candidate(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "notes/cross-line.yaml",
        "start: 2023-01-01\nend: 2027-01-01\n",
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)

    assert scan["spanning_candidate_count"] == 1
    assert scan["faces"]["notes"]["status"] == "unverifiable"


def test_malformed_iso_token_is_unverifiable(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(root / "notes/malformed.md", "candidate date: 2024-19-99\n")

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["notes"]

    assert face["status"] == "unverifiable"
    assert any(hit["classification"] == "malformed_iso_date" for hit in face["unverifiable_hits"])


def test_missing_runs_surface_makes_reports_unverifiable(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    shutil.rmtree(root / "runs")

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    assert face["status"] == "unverifiable"
    assert face["unverifiable_hits"][0]["classification"] == "report_surface_unavailable"


def test_missing_notes_surface_is_unverifiable(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    shutil.rmtree(root / "notes")

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["notes"]

    assert face["status"] == "unverifiable"
    assert face["unverifiable_hits"][0]["classification"] == "notes_surface_unavailable"


def test_empty_notes_surface_is_not_default_clean(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    (root / "notes/data-audit.md").unlink()
    _write_classifications(root, [])

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["notes"]

    assert face["status"] == "unverifiable"
    assert face["unverifiable_hits"][0]["classification"] == "surface_without_observation"


def test_generic_yaml_evaluation_window_is_checked(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/evaluation.yaml",
        "evaluation_window: [2024-02-01, 2024-10-31]\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    assert face["status"] == "violation"
    assert face["violation_hits"][0]["violation_details"][0]["field"] == "line[1].evaluation_window"


def test_multiline_yaml_evaluation_window_is_field_local(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    window_start = _inside(HOLDOUT_START + timedelta(days=30))
    window_end = _inside(date(HOLDOUT_START.year, 10, 31))
    assert window_start < window_end
    _write(
        root / "runs/untracked/evaluation-block.yaml",
        f"evaluation_window:\n  start: {window_start.isoformat()}\n"
        f"  end: {window_end.isoformat()}\n"
        "unrelated_date: 2025-12-31\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    hit = next(
        row for row in face["violation_hits"] if row["locator"].endswith("evaluation-block.yaml")
    )
    assert hit["violation_details"] == [
        {
            "field": "line[1].evaluation_window",
            "recorded_range": [window_start.isoformat(), window_end.isoformat()],
            "overlap": [window_start.isoformat(), window_end.isoformat()],
        }
    ]


def test_generic_csv_validation_range_is_checked(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/validation.csv",
        "validation_range\n2024-02-01 to 2024-10-31\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    assert face["status"] == "violation"
    assert face["violation_hits"][0]["violation_details"][0]["field"] == "line[2].validation_range"


def test_unclassified_candidate_is_counted_and_unverifiable(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(root / "notes/new-candidate.md", "observed 2025-02-03\n")
    classifications = _write_classifications(root, [])

    scan = scan_repository(
        root,
        expected_holdout=EXPECTED,
        classifications_path=classifications,
    )

    assert scan["unclassified_count"] >= 1
    assert scan["faces"]["notes"]["status"] == "unverifiable"


def test_stale_classification_is_unverifiable(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    note = root / "notes/stale.md"
    _write(note, "observed 2025-02-03\n")
    classifications = _write_classifications(
        root,
        [
            {
                "candidate_type": "in_range_token",
                "path": "notes/stale.md",
                "line_no": 1,
                "line_sha256": "0" * 64,
                "category": "data_availability",
                "verdict": "clean",
                "reason": "This deliberately stale row must never match changed evidence.",
            }
        ],
    )

    scan = scan_repository(
        root,
        expected_holdout=EXPECTED,
        classifications_path=classifications,
    )

    assert scan["faces"]["notes"]["status"] == "unverifiable"
    assert any(
        hit["classification"] == "classification_stale"
        for hit in scan["faces"]["notes"]["unverifiable_hits"]
    )


def test_working_tree_scan_records_trial30_planned_consumption() -> None:
    """Trial 30 truthfully consumes the legacy window while T3-v2 stays separate.

    This deliberately scans the working tree rather than the committed artifact.
    The final ``--check`` gates artifact freshness and window binding after refreeze.
    """
    scan = scan_repository(Path(__file__).resolve().parents[1], expected_holdout=EXPECTED)

    assert scan["ok"] is False
    assert scan["status"] == "violation"
    assert {name: face["status"] for name, face in scan["faces"].items()} == {
        "trials": "unverifiable",
        "reports": "violation",
        "notes": "violation",
        "code_windows": "violation",
        "artifacts": "unverifiable",
        "registry": "unverifiable",
    }
    assert scan["unclassified_count"] == 0


def test_known_horizon_tail_load_windows_stop_before_the_ruled_holdout(
    tmp_path: Path,
) -> None:
    """The R1a drivers are clean only because the ruled window moved past them.

    The old-window violation remains documented in docs/07 and git 597250d; none
    of the three driver constants is changed here.
    """
    root = _fixture_repo(tmp_path)
    drivers = {
        "invest_ml/train/reverify_pc_modreg.py": (
            'LOAD_WINDOW = ("2021-06-01", "2024-03-01")'
        ),
        "invest_ml/train/revenue_signal.py": (
            'HOLDOUT_LOAD = ("2021-06-01", "2024-03-01")'
        ),
        "invest_ml/train/rl_train.py": (
            '    "holdout": (HOLDOUT, ("2021-06-01", "2024-03-01")),'
        ),
    }
    for relative, line in drivers.items():
        _write(root / relative, f"{line}\n")

    # A face with no observations is unverifiable, never clean. One reviewed
    # boundary record keeps the face honest while the drivers remain out of range.
    boundary_relative = "invest_ml/train/coverage_gate.py"
    boundary_line = f'TRAIN_LOAD_WINDOW = ("2014-06-01", "{HOLDOUT_START.isoformat()}")'
    _write(root / boundary_relative, f"{boundary_line}\n")
    _classify_line(
        root,
        boundary_relative,
        1,
        boundary_line,
        category="boundary_touch_excluded",
        verdict="clean",
        reason="The loader uses [lo, hi), so the last loaded bar is the day before the hold-out.",
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)

    face = scan["faces"]["code_windows"]
    assert face["status"] == "clean"
    assert face["violation_hits"] == []
    assert face["unverifiable_hits"] == []
    assert scan["findings"] == []
    assert scan["unclassified_count"] == 0
    assert scan["max_touched_date"] is None
    assert scan["earliest_clean_start"] is None
    touched = {
        hit["locator"].split(":")[0]
        for key in ("clean_hits", "unverifiable_hits", "violation_hits")
        for hit in face[key]
    }
    assert touched.isdisjoint(drivers)


def test_load_window_crossing_the_ruled_holdout_is_still_a_violation(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    load_end = _inside(HOLDOUT_START + timedelta(days=61))
    last_bar = _inside(load_end - timedelta(days=1))
    embargo_end = date(load_end.year, load_end.month + 1, load_end.day)
    relative = "invest_ml/train/revenue_signal.py"
    line = f'HOLDOUT_LOAD = ("2021-06-01", "{load_end.isoformat()}")'
    _write(root / relative, f"{line}\n")
    _classify_line(
        root,
        relative,
        1,
        line,
        category="data_load_window",
        verdict="violation",
        reason="Revenue OOS evaluation loads candidate hold-out bars for horizon-tail settlement.",
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)

    face = scan["faces"]["code_windows"]
    assert face["status"] == "violation"
    window = face["violation_hits"][0]["evidence"]["window"]
    assert window["actual_last_date"] == last_bar.isoformat()
    assert window["holdout_overlap"] == [HOLDOUT_START.isoformat(), last_bar.isoformat()]
    assert scan["max_touched_date"] == last_bar.isoformat()
    assert scan["earliest_clean_start"] == embargo_end.isoformat()


def test_code_window_half_open_right_boundary_is_clean(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    relative = "invest_ml/train/rl_train.py"
    last_bar = _outside(HOLDOUT_START - timedelta(days=1))
    line = f'TRAIN_LOAD_WINDOW = ("2014-06-01", "{HOLDOUT_START.isoformat()}")'
    _write(root / relative, f"{line}\n")
    _classify_line(
        root,
        relative,
        1,
        line,
        category="boundary_touch_excluded",
        verdict="clean",
        reason="The loader uses [lo, hi), so the last loaded bar is the day before the hold-out.",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["code_windows"]

    assert face["status"] == "clean"
    assert face["violation_hits"] == []
    reviewed = next(hit for hit in face["clean_hits"] if hit["locator"].endswith(":1"))
    assert reviewed["classification"] == "boundary_touch_excluded"
    assert reviewed["evidence"]["window"]["actual_last_date"] == last_bar.isoformat()


def test_half_open_right_boundary_one_day_later_is_a_violation(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    relative = "invest_ml/train/rl_train.py"
    load_end = _inside(HOLDOUT_START + timedelta(days=1))
    embargo_end = date(load_end.year, load_end.month + 1, load_end.day)
    line = f'TRAIN_LOAD_WINDOW = ("2014-06-01", "{load_end.isoformat()}")'
    _write(root / relative, f"{line}\n")
    _classify_line(
        root,
        relative,
        1,
        line,
        category="data_load_window",
        verdict="violation",
        reason="The load window crosses one day into the candidate hold-out.",
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)

    face = scan["faces"]["code_windows"]
    assert face["status"] == "violation"
    window = face["violation_hits"][0]["evidence"]["window"]
    assert window["actual_last_date"] == HOLDOUT_START.isoformat()
    assert window["holdout_overlap"] == [HOLDOUT_START.isoformat(), HOLDOUT_START.isoformat()]
    assert scan["max_touched_date"] == HOLDOUT_START.isoformat()
    assert scan["earliest_clean_start"] == embargo_end.isoformat()


def test_consumer_rejects_artifact_without_code_windows_face(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    artifact = tmp_path / "missing-code-face.json"
    payload = _payload(root)
    payload["faces"].pop("code_windows", None)
    _write_payload(artifact, payload)

    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=root,
        audit_path=artifact,
    )

    assert resolution.artifact_valid is False
    assert resolution.ok is False
    assert resolution.reason == "artifact_contract_mismatch"
    assert resolution.checks["faces.exact"] is False


def test_new_unknown_runs_suffix_makes_artifact_stale(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    artifact = tmp_path / "audit.json"
    _write_payload(artifact, _payload(root))
    _write(
        root / "runs/untracked/decision-evidence.toml",
        'selection_window = ["2024-02-01", "2024-10-31"]\n',
    )

    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=root,
        audit_path=artifact,
    )

    assert resolution.artifact_valid is False
    assert resolution.ok is False
    assert resolution.reason == "artifact_stale"


def test_policy_zip_is_in_inventory_and_digest_changes(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    policy = root / "runs/rl_maskppo_v0/policy.zip"
    policy.parent.mkdir(parents=True, exist_ok=True)
    policy.write_bytes(b"PK\x03\x04fixture-policy-v1")

    before = scan_repository(root, expected_holdout=EXPECTED)["scan_files"]
    before_row = next(row for row in before if row["path"] == "runs/rl_maskppo_v0/policy.zip")
    policy.write_bytes(b"PK\x03\x04fixture-policy-v2")
    after = scan_repository(root, expected_holdout=EXPECTED)["scan_files"]
    after_row = next(row for row in after if row["path"] == "runs/rl_maskppo_v0/policy.zip")

    assert before_row["sha256"] != after_row["sha256"]


def test_scope_limits_require_binary_files_not_scanned(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    artifact = tmp_path / "missing-binary-limit.json"
    payload = _payload(root)
    binary_limits = [
        row
        for row in payload["scope_limits"]["unscanned"]
        if row.get("id") == "binary_files_not_scanned"
    ]
    assert len(binary_limits) == 1
    payload["scope_limits"]["unscanned"] = [
        row
        for row in payload["scope_limits"]["unscanned"]
        if row.get("id") != "binary_files_not_scanned"
    ]
    _write_payload(artifact, payload)

    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=root,
        audit_path=artifact,
    )

    assert resolution.artifact_valid is False
    assert resolution.reason == "scope_limits_incomplete"
    assert resolution.checks["scope_limits.binary_files"] is False


def test_real_runs_inventory_covers_every_regular_file() -> None:
    root = Path(__file__).resolve().parents[1]
    scan_paths = {
        row["path"] for row in scan_repository(root, expected_holdout=EXPECTED)["scan_files"]
    }
    actual_paths = {
        path.relative_to(root).as_posix()
        for path in (root / "runs").rglob("*")
        if path.is_file()
    }

    assert actual_paths <= scan_paths
    assert "runs/rl_maskppo_v0/policy.zip" in scan_paths
    assert "runs/rl_maskppo_v1/policy.zip" in scan_paths


def test_fixture_dates_are_never_derived_by_string_patching() -> None:
    """Reject silent no-op month patching when the ruled window moves again."""
    banned = "EXPECTED[0]" + ".replace("
    source = Path(__file__).read_text(encoding="utf-8")

    assert banned not in source


def test_json_report_split_start_end_fields_are_consumed_as_interval(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    evaluation_start = _inside(HOLDOUT_START + timedelta(days=30)).isoformat()
    evaluation_end = _inside(date(HOLDOUT_START.year, 10, 31)).isoformat()
    assert evaluation_start < evaluation_end
    _write(
        root / "runs/untracked/report.json",
        json.dumps(
            {
                "evaluation_start": evaluation_start,
                "evaluation_end": evaluation_end,
            }
        )
        + "\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    assert face["status"] == "violation"
    detail = face["violation_hits"][0]["violation_details"][0]
    assert detail["field"] == "evaluation_start/evaluation_end"
    assert detail["recorded_range"] == [evaluation_start, evaluation_end]


@pytest.mark.parametrize(
    ("payload", "expected_field"),
    [
        (
            {"EVALUATION_START": "2023-01-01", "EVALUATION_END": "2027-01-01"},
            "EVALUATION_START/EVALUATION_END",
        ),
        ({"start": "2023-01-01", "end": "2027-01-01"}, "start/end"),
        (
            {"evaluation": {"start": "2023-01-01", "end": "2027-01-01"}},
            "evaluation.start/end",
        ),
    ],
)
def test_json_report_cross_window_sibling_fields_are_bound_as_interval(
    tmp_path: Path,
    payload: dict[str, object],
    expected_field: str,
) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/report.json",
        json.dumps(payload) + "\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    assert face["status"] == "violation"
    detail = face["violation_hits"][0]["violation_details"][0]
    assert detail == {
        "field": expected_field,
        "recorded_range": ["2023-01-01", "2027-01-01"],
        "overlap": list(EXPECTED),
    }


@pytest.mark.parametrize(
    "payload",
    [
        {
            "evaluation_start": "2018-01-01",
            "EVALUATION_START": "2019-01-01",
            "evaluation_end": "2020-01-01",
        },
        {
            "start": "2018-01-01",
            "Start": "2019-01-01",
            "end": "2020-01-01",
        },
    ],
)
def test_json_report_duplicate_normalized_start_is_unverifiable(
    tmp_path: Path,
    payload: dict[str, str],
) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/report.json",
        json.dumps(payload) + "\n",
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)
    face = scan["faces"]["reports"]

    assert face["status"] == "unverifiable"
    assert scan["ok"] is False
    assert any(
        "ambiguous sibling interval start" in detail
        for hit in face["unverifiable_hits"]
        for detail in hit["unverifiable_details"]
    )


def test_json_report_single_date_like_field_is_consumed_as_point(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    evaluated_on = _inside(date(HOLDOUT_START.year, 8, 30)).isoformat()
    _write(
        root / "runs/untracked/report.json",
        json.dumps({"evaluated_on": evaluated_on}) + "\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    assert face["status"] == "violation"
    detail = face["violation_hits"][0]["violation_details"][0]
    assert detail["field"] == "evaluated_on"
    assert detail["recorded_range"] == [evaluated_on, evaluated_on]


def test_unkeyed_utf8_report_interval_is_not_silently_clean(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    evaluation_start = _inside(HOLDOUT_START + timedelta(days=30)).isoformat()
    evaluation_end = _inside(date(HOLDOUT_START.year, 10, 31)).isoformat()
    assert evaluation_start < evaluation_end
    _write(
        root / "runs/untracked/evaluation.txt",
        f"evaluation period {evaluation_start} to {evaluation_end}\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    assert face["status"] == "unverifiable"
    hit = next(row for row in face["unverifiable_hits"] if row["locator"].endswith("evaluation.txt"))
    assert any("unconsumed report date candidate" in reason for reason in hit["unverifiable_details"])


@pytest.mark.parametrize(
    ("section", "limit_id", "check_name"),
    [
        ("unscanned", "non_iso_date_forms", "scope_limits.non_iso_date_forms"),
        ("unscanned", "env_supplied_windows", "scope_limits.env_supplied_windows"),
        (
            "structural_gaps",
            "record_absence_not_usage_absence",
            "scope_limits.record_absence_not_usage_absence",
        ),
    ],
)
def test_scope_limits_require_each_remaining_plan_limit(
    tmp_path: Path,
    section: str,
    limit_id: str,
    check_name: str,
) -> None:
    root = _fixture_repo(tmp_path)
    artifact = tmp_path / f"missing-{limit_id}.json"
    payload = _payload(root)
    payload["scope_limits"][section] = [
        row for row in payload["scope_limits"][section] if row.get("id") != limit_id
    ]
    _write_payload(artifact, payload)

    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=root,
        audit_path=artifact,
    )

    assert resolution.artifact_valid is False
    assert resolution.reason == "scope_limits_incomplete"
    assert resolution.checks[check_name] is False


def test_classification_table_accepts_reports_and_rejects_unsupported_surface(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path / "reports")
    line = "[holdout dry] n=100 observed=0.01 p=0.03"
    _write(root / "runs/untracked/holdout.log", line + "\n")
    _classify_report_window(
        root,
        "runs/untracked/holdout.log",
        "line[1].holdout",
        _line_sha256(line),
    )

    accepted = scan_repository(root, expected_holdout=EXPECTED)

    assert accepted["classifications_valid"] is True
    assert accepted["unclassified_count"] == 0
    assert any(
        hit["classification"] == "unverifiable"
        for hit in accepted["faces"]["reports"]["unverifiable_hits"]
    )

    unsupported_root = _fixture_repo(tmp_path / "unsupported")
    _append_classification(
        unsupported_root,
        {
            "candidate_type": "binary_asset",
            "path": "unsupported/unsupported.bin",
            "file_sha256": "a" * 64,
            "category": "binary_asset",
            "verdict": "clean",
            "reason": "A digest-valid row on an unsupported surface must invalidate the table.",
        },
    )

    scan = scan_repository(unsupported_root, expected_holdout=EXPECTED)

    assert scan["classifications_valid"] is False
    invalid_hits = [
        hit
        for face_name in ("reports", "notes", "code_windows")
        for hit in scan["faces"][face_name]["unverifiable_hits"]
        if hit["classification"] == "classification_table_invalid"
    ]
    assert invalid_hits
    assert any("unsupported evidence surface" in reason for reason in invalid_hits[0]["unverifiable_details"])


def test_committed_holdout_audit_is_fresh_but_not_clean() -> None:
    """Protect the real frozen artifact against unrefrozen repository edits."""
    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=Path(__file__).resolve().parents[1],
        audit_path=HOLDOUT_AUDIT_PATH,
    )

    failed_checks = sorted(
        name for name, passed in resolution.checks.items() if not passed
    )
    assert resolution.artifact_valid is True
    assert failed_checks == []
    assert resolution.face_statuses == {
        "trials": "unverifiable",
        "reports": "violation",
        "notes": "violation",
        "code_windows": "violation",
        "artifacts": "unverifiable",
        "registry": "unverifiable",
    }
    assert resolution.status == "violation"
    assert resolution.ok is False


def test_runs_absent_probe_rejects_false_green_mutations() -> None:
    """ENG-011: stale audit/export state or a copied runs/ tree must fail."""
    import subprocess

    root = Path(__file__).resolve().parents[1]
    probe = root / "tools/verify_runs_absent_audit.sh"

    result = subprocess.run(
        [str(probe), "--self-test"],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "mutation=checker_stale exit=1" in result.stdout
    assert "mutation=copy_contains_runs exit=22" in result.stdout
    assert "mutation=export_missing exit=21" in result.stdout
    assert "mutation=export_tampered exit=21" in result.stdout
    assert "mutation=t1_copy_drift exit=21" in result.stdout
    assert "mutation=stale_generation_present exit=2" in result.stdout
    assert "OK: probe mutation self-test passed" in result.stdout


@pytest.mark.parametrize(
    "status_value",
    [
        pytest.param(["available"], id="list"),
        pytest.param({"k": "available"}, id="dict"),
        pytest.param(1, id="int"),
        pytest.param(None, id="null"),
    ],
)
def test_report_status_enum_non_string_value_is_unverifiable(
    tmp_path: Path,
    status_value: Any,
) -> None:
    """Known enum paths exclude only exact string members, never other JSON types."""
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/report.json",
        json.dumps(
            {
                "boundary_warmup": {
                    "rows": [
                        {"coverage_status_at_select_start": status_value},
                    ],
                }
            }
        )
        + "\n",
    )

    hit = _assert_unclassified_report_window(
        root,
        relative_path="runs/untracked/report.json",
        locator="boundary_warmup.rows.0.coverage_status_at_select_start",
    )

    assert hit["evidence"]["value"] == status_value


def test_report_status_enum_literal_dotted_bracket_key_does_not_match_schema(
    tmp_path: Path,
) -> None:
    """A literal dict key cannot impersonate multiple typed schema segments."""
    root = _fixture_repo(tmp_path)
    _write(
        root / "runs/untracked/report.json",
        json.dumps(
            {
                "boundary_warmup": {
                    "rows[].coverage_status_at_select_start": "available",
                }
            }
        )
        + "\n",
    )

    hit = _assert_unclassified_report_window(
        root,
        relative_path="runs/untracked/report.json",
        locator="boundary_warmup.rows[].coverage_status_at_select_start",
    )

    assert hit["evidence"]["value"] == "available"


def _t1_full_shape_findings(payload: dict[str, Any]) -> list[H.RangeFinding]:
    findings: list[H.RangeFinding] = []
    H._usage_windows(
        payload,
        findings=findings,
        schema_scope="runs/t1_full/20260909T094803Z/report.json",
    )
    return findings


def test_t1_full_closed_shape_schemas_reconcile_new_report_paths() -> None:
    payload = {
        "boundary_warmup": {
            "rows": [
                {"budget_understated_symbols": ["1215", "1235"]},
                {"budget_understated_symbols": ["1215", "1235"]},
                {},
            ]
        },
        "manifest": {
            "repos": [
                {
                    "name": "invest_ml",
                    "root": "/repo/invest_ml",
                    "head_sha": "a" * 40,
                    "branch": "main",
                    "dirty": False,
                },
                {
                    "name": "invest_lab",
                    "root": "/repo/invest_lab",
                    "head_sha": "b" * 40,
                    "branch": "main",
                    "dirty": False,
                },
            ]
        },
        "residual_gate": {
            "allowed_for": ["T2_select_only", "T3_single_holdout_verdict"],
        },
    }

    findings = _t1_full_shape_findings(payload)
    by_locator = {finding.display_locator: finding for finding in findings}

    assert by_locator[
        "boundary_warmup.rows.0.budget_understated_symbols"
    ].kind == "mechanical_non_temporal"
    assert by_locator[
        "boundary_warmup.rows.1.budget_understated_symbols"
    ].kind == "mechanical_non_temporal"
    assert by_locator["manifest.repos"].kind == "mechanical_container"
    assert by_locator["residual_gate.allowed_for"].kind == "mechanical_non_temporal"
    assert not [finding for finding in findings if finding.kind == "unresolved"]


@pytest.mark.parametrize(
    ("payload", "locator", "reason"),
    [
        (
            {"boundary_warmup": {"rows": [{"budget_understated_symbols": ["bad"]}]}},
            "boundary_warmup.rows.0.budget_understated_symbols",
            "not_a_unique_tw_symbol_list",
        ),
        (
            {"manifest": {"repos": [{"name": "invest_ml"}]}},
            "manifest.repos",
            "repo_state_declaration_invalid",
        ),
        (
            {"residual_gate": {"allowed_for": ["T3_single_holdout_verdict"]}},
            "residual_gate.allowed_for",
            "value_outside_t1_residual_allowed_for_enum",
        ),
        (
            {"residual_gate": {"allowed_for": "T2_select_only"}},
            "residual_gate.allowed_for",
            "value_outside_t1_residual_allowed_for_enum",
        ),
    ],
)
def test_t1_full_closed_shape_schemas_fail_closed_on_mutation(
    payload: dict[str, Any],
    locator: str,
    reason: str,
) -> None:
    findings = _t1_full_shape_findings(payload)
    finding = next(row for row in findings if row.display_locator == locator)

    assert finding.kind == "unresolved"
    assert finding.schema_match is not None
    assert finding.schema_match.reason == reason


def _t1_v1_failure_baseline_findings(payload: dict[str, Any]) -> list[H.RangeFinding]:
    findings: list[H.RangeFinding] = []
    H._usage_windows(
        payload,
        findings=findings,
        schema_scope="invest_ml/train/t1_v1_failure_baseline.json",
    )
    return findings


def test_t1_v1_failure_baseline_closed_shape_reconciles_non_temporal_values() -> None:
    findings = _t1_v1_failure_baseline_findings(
        {
            "load_accounting": {"out_of_window": ["1107", "1294"]},
            "violation_summary": {"non_out_of_window": 98},
        }
    )
    by_locator = {finding.display_locator: finding for finding in findings}

    assert by_locator["load_accounting.out_of_window"].kind == "mechanical_non_temporal"
    assert by_locator["violation_summary.non_out_of_window"].kind == "mechanical_non_temporal"
    assert not [finding for finding in findings if finding.kind == "unresolved"]


@pytest.mark.parametrize(
    ("payload", "locator", "reason"),
    [
        (
            {"load_accounting": {"out_of_window": ["bad"]}},
            "load_accounting.out_of_window",
            "not_a_unique_tw_symbol_list",
        ),
        (
            {"violation_summary": {"non_out_of_window": 97}},
            "violation_summary.non_out_of_window",
            "value_not_canonical_t1_v1_non_out_of_window_count",
        ),
    ],
)
def test_t1_v1_failure_baseline_closed_shape_fails_on_mutation(
    payload: dict[str, Any],
    locator: str,
    reason: str,
) -> None:
    findings = _t1_v1_failure_baseline_findings(payload)
    finding = next(row for row in findings if row.display_locator == locator)

    assert finding.kind == "unresolved"
    assert finding.schema_match is not None
    assert finding.schema_match.reason == reason


def test_run_csv_unresolved_window_accepts_exact_classification(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    cell = f"{HOLDOUT_START.isoformat()}..notadate"
    _write(root / "runs/untracked/ambiguous.csv", f"window\n{cell}\n")
    _classify_report_window(
        root,
        "runs/untracked/ambiguous.csv",
        "line[2].window",
        _line_sha256(cell),
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)
    face = scan["faces"]["reports"]

    assert scan["unclassified_count"] == 0
    assert any(
        hit["classification"] == "unverifiable"
        and hit["evidence"].get("locator") == "line[2].window"
        for hit in face["unverifiable_hits"]
    )


def test_run_csv_unresolved_window_digest_drift_is_unverifiable(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    path = root / "runs/untracked/ambiguous.csv"
    old_cell = f"{HOLDOUT_START.isoformat()}..notadate"
    _write(path, f"window\n{old_cell}\n")
    _classify_report_window(
        root,
        "runs/untracked/ambiguous.csv",
        "line[2].window",
        _line_sha256(old_cell),
    )
    changed_cell = f"{(HOLDOUT_START + timedelta(days=1)).isoformat()}..notadate"
    _write(path, f"window\n{changed_cell}\n")

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["reports"]

    assert any(hit["classification"] == "classification_stale" for hit in face["unverifiable_hits"])
    assert any(hit["classification"] == "unclassified" for hit in face["unverifiable_hits"])


@pytest.mark.parametrize(
    ("typed_path", "display"),
    [
        ((("key", "root"),), "root"),
        ((("key", "root"), ("index", "0")), "root.0"),
        ((("line", "12"), ("field", "holdout")), "line[12].holdout"),
        ((("line", "2"), ("column", "holdout")), "line[2].holdout"),
        ((("line", "7"), ("text", "0")), "line[7].text[0]"),
        ((("key", "a.b"), ("key", "c")), "a.b.c"),
        ((("key", "a"), ("key", "b.c")), "a.b.c"),
    ],
)
def test_shape_first_display_locator_is_byte_stable(
    typed_path: tuple[tuple[str, str], ...],
    display: str,
) -> None:
    assert H._display_locator(typed_path) == display
    assert H._path_key(typed_path) == display


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2024-05-01 ~ 2024-06-01", "interval"),
        ("凍結於 2026-07-18（使用者 2026-07-18）", "date_bearing_text"),
        (["2024-05-01", None], "unresolved"),
    ],
)
def test_shape_first_four_way_unknown_key_values(value: Any, expected: str) -> None:
    findings: list[H.RangeFinding] = []
    H._usage_windows({"novel_axis": value}, findings=findings)
    assert [finding.kind for finding in findings] == [expected]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-07-18", True),
        ("2026/07/18", True),
        ("07/18/2026", True),
        ("2026.07.18", True),
        ("18 Jul 2026", True),
        ("20260718", True),
        (20260718, True),
        (946684800, True),
        (946684800000, True),
        (False, False),
        ({"date": "2026-07-18"}, False),
        (7, False),
    ],
)
def test_date_like_element_closed_definition(value: Any, expected: bool) -> None:
    assert H._is_date_like_element(value) is expected


@pytest.mark.parametrize(
    "value",
    [
        {"nested": ["2026/07/18"]},
        ["not-a-date", {"nested": "07/18/2026"}],
        {"nested": {"date": "2026.07.18"}},
        [["18 Jul 2026"]],
    ],
)
def test_date_like_defense_in_depth_recurses_supported_formats_without_completeness_claim(
    value: Any,
) -> None:
    """Pin the finite second layer; the closed positive schema remains the primary gate."""
    assert H._contains_date_like_element(value) is True


def test_unknown_dev_split_is_detected_without_name_allowlisting() -> None:
    findings: list[H.RangeFinding] = []
    H._usage_windows(
        {"date_splits": {"dev": ["2024-05-01", "2024-06-01"]}},
        findings=findings,
    )
    assert '"dev"' not in Path(H.__file__).read_text(encoding="utf-8")
    hit = next(finding for finding in findings if finding.display_locator == "date_splits.dev")
    assert hit.kind == "interval"
    assert hit.legacy_disposition == "legacy_ignored"


def test_registry_fixture_has_eleven_shape_first_overlaps() -> None:
    split_rows = [
        {"date_splits": {"valid": ["2024-01-01", "2024-12-31"], "test": ["2025-01-01", "2026-06-30"]}},
        {"date_splits": {"valid": ["2024-01-01", "2024-12-31"], "test": ["2025-01-01", "2026-06-30"]}},
        {"date_splits": {"valid": ["2024-01-01", "2024-12-31"], "test": ["2025-01-01", "2026-06-30"]}},
        {"date_splits": {"valid": ["2024-01-01", "2024-12-31"], "test": ["2025-01-01", "2026-06-30"]}},
        {
            "date_splits": {
                "train": ["2021-01-01", "2024-06-30"],
                "valid": ["2024-07-01", "2024-12-31"],
                "test": ["2025-01-01", "2026-06-30"],
            }
        },
    ]
    findings: list[H.RangeFinding] = []
    H._usage_windows({"rows": split_rows}, findings=findings)
    holdout = (HOLDOUT_START, HOLDOUT_END)
    overlaps = [
        finding
        for finding in findings
        if finding.kind == "interval"
        and finding.interval is not None
        and H._overlaps(finding.interval, holdout)
    ]
    assert len(overlaps) == 11
    assert {finding.typed_path[-1][1] for finding in overlaps} == {"train", "valid", "test"}


def test_grid_schema_excludes_only_numeric_values() -> None:
    payload = {
        "rows": [
            {
                "spec_json": {
                    "indicators": [
                        {"optimize_grid": {"window": ["2024-05-01", "2024-06-01"]}}
                    ]
                }
            }
        ]
    }
    findings: list[H.RangeFinding] = []
    H._usage_windows(payload, findings=findings)
    assert any(finding.kind == "interval" for finding in findings)


def test_typed_locator_prevents_display_collision_consumption() -> None:
    findings: list[H.RangeFinding] = []
    H._usage_windows(
        {
            "train.window": ["2024-05-01", "2024-06-01"],
            "train": {"window": ["2024-05-01", "2024-06-01"]},
        },
        findings=findings,
    )
    assert len({finding.display_locator for finding in findings}) == 1
    assert len({finding.typed_locator for finding in findings}) == 2
    dispositions = {finding.typed_locator: finding.legacy_disposition for finding in findings}
    assert sorted(dispositions.values()) == ["legacy_ignored", "legacy_interval"]


def test_parent_two_item_container_does_not_hide_child_interval() -> None:
    findings: list[H.RangeFinding] = []
    H._usage_windows(
        {
            "objects": [
                {"date_splits": {"novel": ["2024-05-01", "2024-06-01"]}},
                {"kind": "second"},
            ]
        },
        findings=findings,
    )
    assert any(
        finding.kind == "unresolved" and finding.display_locator == "objects"
        for finding in findings
    )
    assert any(
        finding.kind == "interval"
        and finding.display_locator == "objects.0.date_splits.novel"
        for finding in findings
    )


def _artifact_unclassified(scan: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        hit
        for hit in scan["faces"]["artifacts"]["unverifiable_hits"]
        if hit["classification"] == "unclassified"
    ]


def _classification_for_artifact_hit(hit: dict[str, Any]) -> dict[str, Any]:
    evidence = hit["evidence"]
    return {
        key: copy.deepcopy(evidence[key])
        for key in (
            "candidate_type",
            "path",
            "typed_locator",
            "digest",
            "file_sha256",
        )
    } | {
        "category": "unverifiable",
        "verdict": "unverifiable",
        "reason": "The fixture deliberately lacks enough producer evidence to classify this overlap.",
    }


def test_artifact_candidate_without_classification_is_unverifiable(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "artifacts/model/overlap.json",
        json.dumps({"novel": ["2024-05-01", "2024-06-01"]}) + "\n",
    )
    scan = scan_repository(root, expected_holdout=EXPECTED)
    hits = _artifact_unclassified(scan)
    assert len(hits) == 1
    assert hits[0]["evidence"]["overlap"] == ["2024-05-01", "2024-06-01"]


def test_artifact_file_sha_drift_is_stale_and_unclassified(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    artifact = root / "artifacts/model/overlap.json"
    _write(artifact, json.dumps({"novel": ["2024-05-01", "2024-06-01"]}) + "\n")
    first = scan_repository(root, expected_holdout=EXPECTED)
    _append_classification(root, _classification_for_artifact_hit(_artifact_unclassified(first)[0]))
    _write(
        artifact,
        json.dumps({"novel": ["2024-05-01", "2024-06-01"], "changed": True}) + "\n",
    )
    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]
    assert any(hit["classification"] == "classification_stale" for hit in face["unverifiable_hits"])
    assert any(hit["classification"] == "unclassified" for hit in face["unverifiable_hits"])


def test_artifact_reverse_exact_set_rejects_non_candidate_row(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    artifact = root / "artifacts/model/overlap.json"
    _write(artifact, json.dumps({"novel": ["2024-05-01", "2024-06-01"]}) + "\n")
    first = scan_repository(root, expected_holdout=EXPECTED)
    _append_classification(root, _classification_for_artifact_hit(_artifact_unclassified(first)[0]))
    _write(artifact, json.dumps({"novel": ["2019-05-01", "2019-06-01"]}) + "\n")
    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]
    assert any(hit["classification"] == "classification_stale" for hit in face["unverifiable_hits"])
    assert any(hit["classification"] == "mechanical_non_overlap" for hit in face["clean_hits"])


def test_artifact_non_overlap_is_per_field_and_hash_bound(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "artifacts/model/non-overlap.json",
        json.dumps({"novel": ["2019-05-01", "2019-06-01"]}) + "\n",
    )
    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]
    hit = next(
        row
        for row in face["clean_hits"]
        if row["locator"].endswith("non-overlap.json:novel")
    )
    assert hit["classification"] == "mechanical_non_overlap"
    assert hit["evidence"]["overlap"] is False
    assert hit["evidence"]["typed_locator"] == '[["key","novel"]]'
    assert len(hit["evidence"]["file_sha256"]) == 64


def test_artifact_overlap_and_non_overlap_are_mutually_exclusive(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "artifacts/model/mutated.json",
        json.dumps({"novel": ["2024-05-01", "2024-09-01"]}) + "\n",
    )
    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]
    typed = '[["key","novel"]]'
    assert any(
        hit["classification"] == "unclassified"
        and hit["evidence"]["typed_locator"] == typed
        for hit in face["unverifiable_hits"]
    )
    assert not any(
        hit["classification"] == "mechanical_non_overlap"
        and hit["evidence"]["typed_locator"] == typed
        for hit in face["clean_hits"]
    )


def test_artifact_legacy_paired_interval_cannot_disappear(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "artifacts/model/paired.json",
        json.dumps({"span": {"start": "2019-01-01", "end": "2019-06-30"}}) + "\n",
    )
    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]
    hit = next(
        row
        for row in face["clean_hits"]
        if row["classification"] == "mechanical_non_overlap"
        and row["locator"].endswith("paired.json:span.start/end")
    )
    assert hit["evidence"]["typed_locator"] == (
        '[["key","span"],["pair","start/end"]]'
    )
    assert hit["evidence"]["overlap"] is False


def test_paired_overlap_survives_colliding_direct_display_locator(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "artifacts/model/collision.json",
        json.dumps(
            {
                "span": {"start": "2024-05-01", "end": "2024-06-01"},
                "span.start/end": ["2019-01-01", "2019-06-01"],
            }
        )
        + "\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]
    paired = next(
        row
        for row in face["unverifiable_hits"]
        if row["classification"] == "unclassified"
        and row["evidence"].get("typed_locator")
        == '[["key","span"],["pair","start/end"]]'
    )

    assert face["status"] == "unverifiable"
    assert paired["evidence"]["locator"] == "span.start/end"
    assert paired["evidence"]["recorded_range"] == ["2024-05-01", "2024-06-01"]
    assert paired["evidence"]["overlap"] == ["2024-05-01", "2024-06-01"]
    assert any(
        row["classification"] == "mechanical_non_overlap"
        and row["evidence"].get("typed_locator") == '[["key","span.start/end"]]'
        for row in face["clean_hits"]
    )


@pytest.mark.parametrize(
    "date_like_value",
    ["2026/07/18", "07/18/2026", "2026.07.18", "18 Jul 2026", "20260718"],
)
def test_artifact_non_temporal_closed_schema_rejects_date_mutations_end_to_end(
    tmp_path: Path,
    date_like_value: str,
) -> None:
    """Exercise the full scan; this does not claim the finite detector is complete."""
    root = _fixture_repo(tmp_path)
    _write(
        root / "invest_ml/train/t3_registry_export.json",
        json.dumps({"query_scope": {"tables": [date_like_value, "test_results"]}}) + "\n",
    )
    scan = scan_repository(root, expected_holdout=EXPECTED)
    hit = _artifact_unclassified(scan)[0]
    row = _classification_for_artifact_hit(hit)
    row.update(
        {
            "category": "non_temporal_value_type",
            "verdict": "clean",
            "value_type": "namespaced_identifier_list",
            "namespace": "registry_table",
            "value_semantics": "Mutation attempting to sign a date as a registry table.",
        }
    )
    _append_classification(root, row)
    result = scan_repository(root, expected_holdout=EXPECTED)
    face = result["faces"]["artifacts"]
    assert result["classifications_valid"] is False
    assert face["status"] != "clean"
    assert any(
        hit["classification"] == "classification_table_invalid"
        for hit in face["unverifiable_hits"]
    )


@pytest.mark.parametrize(
    ("candidate", "row"),
    [
        (
            {
                "path": "invest_ml/train/t1_lending_zero_activity_audit.json",
                "typed_locator": (
                    '[["key","provenance"],["key","code_identity"],'
                    '["key","gate_scope"]]'
                ),
                "value": ["invest_ml", "tests"],
            },
            {"value_type": "namespaced_identifier_list", "namespace": "code_scope"},
        ),
        (
            {
                "path": "universe/tw_long_tb_v1.json",
                "typed_locator": '[["key","manifest_global_files"]]',
                "value": [
                    "industry/categories.feather",
                    "industry/membership.feather",
                ],
            },
            {"value_type": "relative_asset_path_list"},
        ),
        (
            {
                "path": "invest_ml/train/t3_registry_export.json",
                "typed_locator": (
                    '[["key","rows"],["index","0"],["key","spec_json"],'
                    '["key","x_runner_protocol"],["key","horizons"]]'
                ),
                "value": ["24h", "72h"],
            },
            {"value_type": "duration_token_list"},
        ),
        (
            {
                "path": "invest_ml/train/t3_registry_export.json",
                "typed_locator": (
                    '[["key","rows"],["index","4"],["key","spec_json"],'
                    '["key","candidate_family"],["key","signal"],'
                    '["key","lookbacks"]]'
                ),
                "value": [7, 30],
            },
            {"value_type": "bounded_integer_grid_list"},
        ),
    ],
    ids=[
        "namespaced-identifiers",
        "relative-asset-paths",
        "duration-tokens",
        "bounded-integer-grid",
    ],
)
def test_closed_non_temporal_value_types_accept_existing_real_values(
    candidate: dict[str, Any],
    row: dict[str, Any],
) -> None:
    candidate.update(
        {"candidate_type": "artifact_unresolved_range", "kind": "unresolved"}
    )
    row.update({"category": "non_temporal_value_type"})

    assert H._candidate_classification_error(candidate, row) is None


@pytest.mark.parametrize(
    ("candidate", "row"),
    [
        (
            {
                "path": "invest_ml/train/t1_lending_zero_activity_audit.json",
                "typed_locator": (
                    '[["key","provenance"],["key","code_identity"],'
                    '["key","gate_scope"]]'
                ),
                "value": ["test_batches", "test_results"],
            },
            {
                "value_type": "namespaced_identifier_list",
                "namespace": "registry_table",
            },
        ),
        (
            {
                "path": "universe/tw_long_tb_v1.json",
                "typed_locator": '[["key","sources"]]',
                "value": [
                    "industry/categories.feather",
                    "industry/membership.feather",
                ],
            },
            {"value_type": "relative_asset_path_list"},
        ),
        (
            {
                "path": "invest_ml/train/t3_registry_export.json",
                "typed_locator": (
                    '[["key","rows"],["index","4"],["key","spec_json"],'
                    '["key","candidate_family"],["key","signal"],'
                    '["key","lookbacks"]]'
                ),
                "value": ["24h", "72h"],
            },
            {"value_type": "duration_token_list"},
        ),
        (
            {
                "path": "invest_ml/train/t3_registry_export.json",
                "typed_locator": (
                    '[["key","rows"],["index","0"],["key","spec_json"],'
                    '["key","x_runner_protocol"],["key","horizons"]]'
                ),
                "value": [7, 30],
            },
            {"value_type": "bounded_integer_grid_list"},
        ),
    ],
    ids=[
        "wrong-identifier-namespace",
        "wrong-relative-path-namespace",
        "wrong-duration-namespace",
        "wrong-integer-grid-namespace",
    ],
)
def test_closed_non_temporal_value_types_reject_values_in_wrong_typed_namespace(
    candidate: dict[str, Any],
    row: dict[str, Any],
) -> None:
    candidate.update(
        {"candidate_type": "artifact_unresolved_range", "kind": "unresolved"}
    )
    row.update({"category": "non_temporal_value_type"})

    error = H._candidate_classification_error(candidate, row)

    assert error is not None
    assert "machine-owned typed path and namespace" in error


@pytest.mark.parametrize("extra_field", ["allowed_values", "regex"])
def test_non_temporal_row_rejects_signer_defined_schema_fields(extra_field: str) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    payload = H._json_loads_strict(
        (
            repo_root / "invest_ml/train/t3_holdout_2024_audit_classifications.json"
        ).read_text(encoding="utf-8")
    )
    row = copy.deepcopy(
        next(
            item
            for item in payload["classifications"]
            if item.get("category") == "non_temporal_value_type"
        )
    )
    row[extra_field] = ["invest_ml", "tests"] if extra_field == "allowed_values" else ".*"

    key, error = H._validated_classification_row(row, repo_root=repo_root)

    assert key is None
    assert error == "non_temporal_value_type row keys do not match the closed discriminated union"


def test_free_structure_non_temporality_stays_unverifiable_with_machine_reason(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    payload = {"rows": [{}, {}, {}, {}, {"spec_json": {"indicators": [{}, {}]}}]}
    _write(
        root / "invest_ml/train/t3_registry_export.json",
        json.dumps(payload) + "\n",
    )
    first = scan_repository(root, expected_holdout=EXPECTED)
    hit = next(
        item
        for item in _artifact_unclassified(first)
        if item["evidence"].get("locator") == "rows.4.spec_json.indicators"
    )
    row = _classification_for_artifact_hit(hit)
    row.update(
        {
            "category": "free_structure_non_temporality_unverifiable",
            "verdict": "unverifiable",
            "reason": "No closed producer schema exists for this free structure.",
            "value_semantics": "Two producer-owned indicator objects.",
        }
    )
    _append_classification(root, row)

    result = scan_repository(root, expected_holdout=EXPECTED)
    face = result["faces"]["artifacts"]
    classified = next(
        item
        for item in face["unverifiable_hits"]
        if item["classification"] == "free_structure_non_temporality_unverifiable"
    )

    assert result["classifications_valid"] is True
    assert face["status"] == "unverifiable"
    assert classified["evidence"]["reason_code"] == "no_closed_non_temporal_schema"


def test_date_bearing_text_candidate_cannot_be_signed_as_non_temporal(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    authored_text = "凍結於 " + "2026-07" + "-18（覆核日 " + "2026-07" + "-19）"
    _write(
        root / "artifacts/model/authored.json",
        json.dumps({"note": authored_text}, ensure_ascii=False) + "\n",
    )
    first = scan_repository(root, expected_holdout=EXPECTED)
    hit = next(
        item
        for item in _artifact_unclassified(first)
        if item["evidence"].get("kind") == "date_bearing_text"
    )
    row = _classification_for_artifact_hit(hit)
    row.update(
        {
            "category": "non_temporal_value_type",
            "verdict": "clean",
            "value_type": "namespaced_identifier_list",
            "namespace": "registry_table",
            "value_semantics": "Mutation attempting to relabel date-bearing prose.",
        }
    )
    _append_classification(root, row)

    result = scan_repository(root, expected_holdout=EXPECTED)
    face = result["faces"]["artifacts"]

    assert result["classifications_valid"] is False
    assert any(
        item["classification"] == "classification_table_invalid"
        and any(
            "requires an unresolved candidate" in reason
            for reason in item["unverifiable_details"]
        )
        for item in face["unverifiable_hits"]
    )


def test_artifact_interval_cannot_use_unresolved_classification_vocabulary(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "artifacts/model/overlap.json",
        json.dumps({"novel": ["2024-05" + "-01", "2024-06" + "-01"]}) + "\n",
    )
    first = scan_repository(root, expected_holdout=EXPECTED)
    hit = next(
        item
        for item in _artifact_unclassified(first)
        if item["evidence"].get("kind") == "interval"
    )
    row = _classification_for_artifact_hit(hit)
    row.update(
        {
            "category": "non_temporal_value_type",
            "verdict": "clean",
            "value_semantics": "Mutation attempting to relabel an interval.",
        }
    )
    _append_classification(root, row)

    result = scan_repository(root, expected_holdout=EXPECTED)
    face = result["faces"]["artifacts"]

    assert result["classifications_valid"] is False
    assert any(
        item["classification"] == "classification_table_invalid"
        and any(
            "outside the closed vocabulary" in reason
            for reason in item["unverifiable_details"]
        )
        for item in face["unverifiable_hits"]
    )


def test_compressed_text_asset_cannot_be_signed_clean_by_container(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    path = root / "runs/untracked/stdout.log.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfecompressed-fixture")
    _append_classification(
        root,
        {
            "candidate_type": "binary_asset",
            "path": "runs/untracked/stdout.log.gz",
            "file_sha256": _file_sha256(path),
            "category": "binary_asset",
            "verdict": "clean",
            "reason": "Container-only clean classifications are forbidden for compressed logs.",
        },
    )
    scan = scan_repository(root, expected_holdout=EXPECTED)
    assert scan["classifications_valid"] is False
    assert any(
        "compressed text-like" in reason
        for hit in scan["faces"]["reports"]["unverifiable_hits"]
        for reason in hit["unverifiable_details"]
    )


def _frozen_cross_market_classification() -> tuple[Path, dict[str, Any]]:
    repo_root = Path(__file__).resolve().parents[1]
    payload = json.loads(
        (repo_root / "invest_ml/train/t3_holdout_2024_audit_classifications.json").read_text(
            encoding="utf-8"
        )
    )
    row = next(
        item
        for item in payload["classifications"]
        if item.get("category") == "cross_market_ruling_exempt"
    )
    return repo_root, copy.deepcopy(row)


@pytest.mark.parametrize(
    "basis",
    [
        " " * 50,
        "未提供具體選模傳遞證據",
        "different exchange " * 3,
        "binance different exchange 跨市場 不同交易所 " * 3,
        "different x exchange " * 3,
        "different 交易所 " * 6,
        "跨 market " * 8,
    ],
)
def test_cross_market_selection_basis_rejects_legacy_free_text(basis: str) -> None:
    repo_root, row = _frozen_cross_market_classification()
    row["selection_use_basis"] = basis

    key, error = H._validated_classification_row(row, repo_root=repo_root)

    assert key is None
    assert error == "cross-market selection-use basis schema is invalid"

_P23A_OVERLAP = ("2024" + "-05-01", "2024" + "-06-01")


def _fixture_feature(_frame: Any) -> Any:
    """Callable identity used only to exercise the real artifact producer."""
    raise AssertionError("the frozen-artifact fixture must never execute features")


def _produced_frozen_feature_artifact(
    tmp_path: Path,
    *,
    name: str = "producer",
    columns: list[list[str]] | None = None,
) -> Any:
    from invest_ml.feature.build import Feature, FeatureSpec
    from invest_ml.train.artifact import freeze_artifact

    column_sets = columns if columns is not None else [
        ["high", "close"],
        ["high", "low"],
        ["high", "low"],
        ["foreign_net_chg", "outstanding_shares_mn"],
        ["total_net_chg", "outstanding_shares_mn"],
    ]
    policy_path = tmp_path / f"{name}.policy.bin"
    policy_path.write_bytes(b"fixture-policy")
    spec = FeatureSpec(
        features=tuple(
            Feature(
                name=f"feature_{index}",
                func=_fixture_feature,
                columns=tuple(value),
            )
            for index, value in enumerate(column_sets)
        )
    )
    return freeze_artifact(
        tmp_path / name,
        policy_path=policy_path,
        spec=spec,
        train_range=("2015-01-01", "2020-12-31"),
        select_range=("2021-02-01", "2021-12-31"),
        holdout_range=("2022-02-01", "2023-12-31"),
        signal_id="fixture",
        allow_ephemeral=True,
    )


def _frozen_feature_artifact_payload(
    tmp_path: Path,
    *,
    columns: list[list[str]] | None = None,
) -> dict[str, Any]:
    return copy.deepcopy(
        _produced_frozen_feature_artifact(
            tmp_path,
            name="payload-producer",
            columns=columns,
        ).manifest
    )


def _write_frozen_feature_artifact(
    root: Path,
    *,
    model_name: str = "finalist_pc_modreg",
    columns: list[list[str]] | None = None,
) -> tuple[Path, dict[str, Any]]:
    produced = _produced_frozen_feature_artifact(
        root.parent,
        name=f"producer-{model_name}",
        columns=columns,
    )
    path = root / f"artifacts/{model_name}/artifact.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(produced.manifest_path, path)
    return path, copy.deepcopy(produced.manifest)


def test_frozen_artifact_feature_columns_do_not_block_the_artifacts_face(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    path, produced_manifest = _write_frozen_feature_artifact(root)
    fixture_manifest = json.loads(path.read_text(encoding="utf-8"))

    scan = scan_repository(root, expected_holdout=EXPECTED)
    face = scan["faces"]["artifacts"]
    hits = [
        hit
        for hit in face["clean_hits"]
        if hit["classification"] == "mechanical_non_temporal"
    ]

    assert scan["unclassified_count"] == 0
    assert face["status"] == "clean"
    assert set(fixture_manifest) == set(produced_manifest)
    assert set(fixture_manifest) == {
        "allow_short",
        "cost_model",
        "direction",
        "extra",
        "feature_spec",
        "mask_rule",
        "policy",
        "ranges",
        "scaler",
        "signal_id",
        "single_symbol_capability",
        "single_symbol_enrich_window",
    }
    assert face["counts"]["mechanical_non_temporal"] == 6
    assert len(hits) == 6
    column_hits = [
        hit
        for hit in hits
        if hit["evidence"]["schema_rule"] == "frozen_artifact_feature_columns"
    ]
    assert len(column_hits) == 5
    assert all(
        hit["evidence"]["schema_rule"] == "frozen_artifact_feature_columns"
        for hit in column_hits
    )
    assert all(
        hit["evidence"]["schema_scope"] == "artifacts/*/artifact.json"
        for hit in hits
    )
    assert all(
        len(hit["evidence"]["digest"]) == 64
        and len(hit["evidence"]["file_sha256"]) == 64
        for hit in hits
    )


def test_frozen_artifact_ranges_still_produce_mechanical_non_overlap(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    _write_frozen_feature_artifact(root)

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]
    hits = [
        hit
        for hit in face["clean_hits"]
        if hit["classification"] == "mechanical_non_overlap"
        and "finalist_pc_modreg/artifact.json:ranges." in hit["locator"]
    ]

    assert len(hits) == 3
    assert {hit["evidence"]["locator"] for hit in hits} == {
        "ranges.train",
        "ranges.select",
        "ranges.holdout",
    }


def test_frozen_artifact_null_enrich_window_has_producer_bound_observation(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    _write_frozen_feature_artifact(root, model_name="m", columns=[["high", "low"]])

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]
    hit = next(
        item
        for item in face["clean_hits"]
        if item["evidence"].get("schema_rule")
        == "frozen_artifact_null_enrich_window"
    )

    assert hit["evidence"]["value"] is None
    assert hit["evidence"]["typed_locator"] == (
        '[["key","single_symbol_enrich_window"]]'
    )
    assert hit["evidence"]["schema_basis"].startswith(
        "invest_ml/train/artifact.py:295 always emits"
    )


def test_schema_declared_path_still_yields_interval_for_iso_dates(
    tmp_path: Path,
) -> None:
    payload = _frozen_feature_artifact_payload(
        tmp_path,
        columns=[list(_P23A_OVERLAP)]
    )
    findings: list[H.RangeFinding] = []

    H._usage_windows(
        payload,
        findings=findings,
        schema_scope="artifacts/m/artifact.json",
    )
    hit = next(
        finding for finding in findings if finding.typed_path[-1] == ("key", "columns")
    )

    assert hit.kind == "interval"
    assert hit.schema_match is None or hit.schema_match.valid is False


def test_overlapping_iso_pair_on_schema_path_becomes_a_violation(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    value = list(_P23A_OVERLAP)
    _write_frozen_feature_artifact(root, model_name="m", columns=[value])
    first = scan_repository(root, expected_holdout=EXPECTED)
    hit = _artifact_unclassified(first)[0]
    row = _classification_for_artifact_hit(hit)
    row.update(
        {
            "category": "holdout_data_consumed",
            "verdict": "violation",
            "evidence_ref": "fixture: 此欄位確實消耗 hold-out 資料",
            "reason": "Fixture pins that an ISO pair remains adjudicable.",
        }
    )
    _append_classification(root, row)

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]
    detail = face["violation_hits"][0]["violation_details"][0]

    assert face["status"] == "violation"
    assert detail["recorded_range"] == value
    assert detail["overlap"] == value
    assert not any(
        item["classification"] == "mechanical_non_temporal"
        and "columns" in item["locator"]
        for item in face["clean_hits"]
    )


def test_single_symbol_enrich_window_iso_pair_becomes_a_violation(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    path, _ = _write_frozen_feature_artifact(
        root,
        model_name="m",
        columns=[["high", "low"]],
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["single_symbol_enrich_window"] = list(_P23A_OVERLAP)
    _write(path, json.dumps(payload) + "\n")
    first = scan_repository(root, expected_holdout=EXPECTED)
    hit = next(
        item
        for item in _artifact_unclassified(first)
        if item["evidence"]["typed_locator"]
        == '[["key","single_symbol_enrich_window"]]'
    )
    row = _classification_for_artifact_hit(hit)
    row.update(
        {
            "category": "holdout_data_consumed",
            "verdict": "violation",
            "evidence_ref": "fixture: enrich window crosses the hold-out",
            "reason": "A real ISO pair must remain an adjudicable interval.",
        }
    )
    _append_classification(root, row)

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]
    record = next(
        item
        for item in face["violation_hits"]
        if item["evidence"]["typed_locator"]
        == '[["key","single_symbol_enrich_window"]]'
    )
    detail = record["violation_details"][0]

    assert detail["recorded_range"] == list(_P23A_OVERLAP)
    assert detail["overlap"] == list(_P23A_OVERLAP)
    assert not any(
        item["classification"] == "mechanical_non_temporal"
        and item["evidence"]["typed_locator"]
        == '[["key","single_symbol_enrich_window"]]'
        for item in face["clean_hits"]
    )


def test_single_symbol_enrich_window_non_null_scalar_fails_closed(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    path, _ = _write_frozen_feature_artifact(
        root,
        model_name="m",
        columns=[["high", "low"]],
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["single_symbol_enrich_window"] = "not-recorded"
    _write(path, json.dumps(payload) + "\n")

    scan = scan_repository(root, expected_holdout=EXPECTED)
    hit = next(
        item
        for item in _artifact_unclassified(scan)
        if item["evidence"]["typed_locator"]
        == '[["key","single_symbol_enrich_window"]]'
    )

    assert hit["evidence"]["kind"] == "unresolved"
    assert hit["evidence"]["schema_match_reason"] == "not_json_null"


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ([], "length_out_of_range"),
        ([f"column_{index}" for index in range(65)], "length_out_of_range"),
        ("high", "not_a_list"),
        (["20240501", "20240601", "20240701"], "date_like_element_present"),
        (["high", 3], "element_not_snake_token"),
        (["High", "low"], "element_not_snake_token"),
        (["_x", "low"], "element_not_snake_token"),
    ],
)
def test_schema_path_with_invalid_value_never_disappears(
    tmp_path: Path,
    value: object,
    reason: str,
) -> None:
    root = _fixture_repo(tmp_path)
    payload = _frozen_feature_artifact_payload(tmp_path, columns=[["high"]])
    payload["feature_spec"]["features"] = [
        {
            "name": "invalid_feature",
            "func": "fixture_feature",
            "params": {},
            "columns": value,
            "kind": "per_symbol",
        }
    ]
    _write(
        root / "artifacts/m/artifact.json",
        json.dumps(payload) + "\n",
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)
    face = scan["faces"]["artifacts"]
    row = _artifact_unclassified(scan)[0]

    assert face["counts"]["mechanical_non_temporal"] == 1
    assert scan["unclassified_count"] == 1
    assert row["evidence"]["candidate_type"] == "artifact_unresolved_range"
    assert row["evidence"]["schema_match_reason"] == reason


@pytest.mark.parametrize("grid", [7, [5, 7, 10]])
def test_grid_scope_emits_mechanical_record_for_bounded_value(
    tmp_path: Path,
    grid: object,
) -> None:
    root = _fixture_repo(tmp_path)
    path = root / "invest_ml/train/t3_registry_export.json"
    payload = {
        "rows": [
            {"spec_json": {"indicators": [{"optimize_grid": {"period": grid}}]}}
        ]
    }
    _write(path, json.dumps(payload) + "\n")

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]
    hit = next(
        item
        for item in face["clean_hits"]
        if item["classification"] == "mechanical_non_temporal"
    )

    assert hit["evidence"]["schema_rule"] == "numeric_search_grid"
    assert hit["evidence"]["schema_scope"] == "invest_ml/train/t3_registry_export.json"
    assert hit["evidence"]["schema_typed_path"].endswith(
        '["key","optimize_grid"],["key","*"]]'
    )
    assert hit["evidence"]["typed_locator"].endswith(
        '["key","optimize_grid"],["key","period"]]'
    )
    assert len(hit["evidence"]["digest"]) == 64
    assert len(hit["evidence"]["file_sha256"]) == 64
    assert face["counts"]["mechanical_non_temporal"] == 1


def test_grid_typed_path_in_wrong_scope_is_not_mechanically_cleared(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    payload = {
        "rows": [
            {
                "spec_json": {
                    "indicators": [{"optimize_grid": {"window": [8, 16]}}]
                }
            }
        ]
    }
    _write(
        root / "invest_ml/train/other_export.json",
        json.dumps(payload) + "\n",
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)

    assert scan["faces"]["artifacts"]["counts"]["mechanical_non_temporal"] == 0
    assert scan["unclassified_count"] == 1
    assert _artifact_unclassified(scan)[0]["evidence"]["candidate_type"] == (
        "artifact_unresolved_range"
    )


def test_grid_matched_but_invalid_value_falls_back_to_unresolved(
    tmp_path: Path,
) -> None:
    root = _fixture_repo(tmp_path)
    payload = {
        "rows": [
            {
                "spec_json": {
                    "indicators": [{"optimize_grid": {"window": [0, 5000]}}]
                }
            }
        ]
    }
    _write(
        root / "invest_ml/train/t3_registry_export.json",
        json.dumps(payload) + "\n",
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)
    hit = _artifact_unclassified(scan)[0]

    assert scan["faces"]["artifacts"]["counts"]["mechanical_non_temporal"] == 0
    assert scan["unclassified_count"] == 1
    assert hit["evidence"]["schema_match_reason"] == "not_a_bounded_integer_grid"


@pytest.mark.parametrize(
    "model_name",
    ["finalist_pc_modreg", "finalist-v1", "b2.xgb", "模型1"],
)
def test_scope_wildcard_accepts_any_single_segment(
    tmp_path: Path,
    model_name: str,
) -> None:
    root = _fixture_repo(tmp_path)
    _write_frozen_feature_artifact(
        root,
        model_name=model_name,
        columns=[["high", "low"]],
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]

    assert face["counts"]["mechanical_non_temporal"] == 2
    assert face["status"] == "clean"


@pytest.mark.parametrize(
    "scope",
    [
        "artifacts/a/b/artifact.json",
        "artifacts/artifact.json",
        "artifacts/m/metadata.json",
        "runs/m/artifact.json",
    ],
)
def test_scope_wildcard_rejects_extra_segments_and_other_paths(
    tmp_path: Path,
    scope: str,
) -> None:
    payload = _frozen_feature_artifact_payload(
        tmp_path,
        columns=[["high", "low"]],
    )
    findings: list[H.RangeFinding] = []

    H._usage_windows(payload, findings=findings, schema_scope=scope)
    columns = next(
        finding for finding in findings if finding.typed_path[-1] == ("key", "columns")
    )

    assert columns.kind == "unresolved"
    assert not any(
        finding.kind == "mechanical_non_temporal" for finding in findings
    )


def test_misspelled_schema_path_visibly_shrinks_mechanical_coverage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _fixture_repo(tmp_path)
    _write_frozen_feature_artifact(root)
    mutated = copy.deepcopy(H._MECHANICAL_NON_TEMPORAL_SCHEMAS)
    artifact_scope = ("artifacts", "*", "artifact.json")
    columns_pattern = next(
        pattern
        for pattern, rule_id in mutated[artifact_scope].items()
        if rule_id == "frozen_artifact_feature_columns"
    )
    rule_id = mutated[artifact_scope].pop(columns_pattern)
    mutated[artifact_scope][
        (
            ("key", "feature_spec"),
            ("key", "features"),
            ("index", "*"),
            ("key", "column"),
        )
    ] = rule_id
    monkeypatch.setattr(H, "_MECHANICAL_NON_TEMPORAL_SCHEMAS", mutated)

    scan = scan_repository(root, expected_holdout=EXPECTED)

    assert scan["faces"]["artifacts"]["counts"]["mechanical_non_temporal"] == 1
    assert scan["unclassified_count"] == 5


def test_mechanical_clearance_does_not_short_circuit_traversal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    synthetic = (("key", "synthetic_parent"),)

    def _seam(
        path: H.TypedPath,
        value: object,
        scope: str | None,
    ) -> H.MechanicalSchemaMatch | None:
        if scope == "artifacts/m/artifact.json" and path == synthetic:
            return H.MechanicalSchemaMatch(
                rule_id="test_only_seam",
                scope_pattern=("artifacts", "*", "artifact.json"),
                typed_path_pattern=synthetic,
                valid=True,
                reason=None,
            )
        return None

    monkeypatch.setattr(H, "_mechanical_non_temporal_match", _seam)
    payload = {"synthetic_parent": {"train": list(_P23A_OVERLAP)}}
    findings: list[H.RangeFinding] = []
    H._usage_windows(
        payload,
        holdout=(HOLDOUT_START, HOLDOUT_END),
        findings=findings,
        schema_scope="artifacts/m/artifact.json",
    )

    parent = next(finding for finding in findings if finding.typed_path == synthetic)
    child = next(finding for finding in findings if finding.typed_path[-1] == ("key", "train"))
    assert parent.kind == "mechanical_non_temporal"
    assert child.kind == "interval"

    root = _fixture_repo(tmp_path)
    _write(root / "artifacts/m/artifact.json", json.dumps(payload) + "\n")
    scan = scan_repository(root, expected_holdout=EXPECTED)
    row = _artifact_unclassified(scan)[0]
    assert scan["unclassified_count"] == 1
    assert row["evidence"]["candidate_type"] == "artifact_window"
    assert row["evidence"]["typed_locator"].endswith('["key","train"]]')


@pytest.mark.parametrize("narrative", ["字", "！", "中英 mixed，皆可。"])
def test_cross_market_selection_basis_is_preserved_in_frozen_evidence(
    narrative: str,
) -> None:
    repo_root, row = _frozen_cross_market_classification()
    row["selection_use_basis"]["narrative"] = narrative
    basis = row["selection_use_basis"]

    key, error = H._validated_classification_row(row, repo_root=repo_root)
    record = H._candidate_record(
        {
            "candidate_type": "artifact_window",
            "path": row["path"],
            "locator": "rows.4.spec_json.date_splits.valid",
            "row_identity": {
                name: copy.deepcopy(row[name])
                for name in (
                    "batch_id",
                    "market_exchange",
                    "market_pairs_sha256",
                    "market_pairs_count",
                    "required_market_data",
                )
            },
        },
        row,
        (HOLDOUT_START, HOLDOUT_END),
    )

    assert key is not None
    assert error is None
    assert record["status"] == "clean"
    assert record["evidence"]["selection_use_basis"] == basis
    assert AUDIT_DEFINITION["artifact_rules"]["cross_market_ruling"][
        "selection_use_basis_schema"
    ]["surfaces_checked"] == ["direction", "feature", "finalist", "model", "threshold"]


@pytest.mark.parametrize(
    ("payload", "endpoint_identity"),
    [
        (
            {"start": "2024" + "-05-01"},
            {"start": ["start"], "end": []},
        ),
        (
            {
                "start": "2024" + "-05-01",
                "Start": "2024" + "-05-02",
                "end": "2024" + "-06-01",
            },
            {"start": ["Start", "start"], "end": ["end"]},
        ),
    ],
)
def test_malformed_artifact_sibling_group_fails_closed(
    tmp_path: Path,
    payload: dict[str, str],
    endpoint_identity: dict[str, list[str]],
) -> None:
    root = _fixture_repo(tmp_path)
    _write(root / "artifacts/model/malformed.json", json.dumps(payload) + "\n")

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]
    hit = next(
        row
        for row in face["unverifiable_hits"]
        if row["classification"] == "unclassified"
        and row["evidence"]["kind"] == "unresolved"
    )

    assert face["status"] == "unverifiable"
    assert hit["evidence"]["locator"] == "start/end"
    assert hit["evidence"]["typed_locator"].startswith(
        '[["pair","start/end"],["position",'
    )
    typed_locator = json.loads(hit["evidence"]["typed_locator"])
    assert json.loads(typed_locator[-1][1]) == endpoint_identity


def test_malformed_sibling_identity_is_independent_of_dict_iteration_order() -> None:
    payloads = [
        {
            "start": "2024" + "-05-01",
            "Start": "2024" + "-05-02",
            "end": "2024" + "-06-01",
        },
        {
            "end": "2024" + "-06-01",
            "Start": "2024" + "-05-02",
            "start": "2024" + "-05-01",
        },
    ]
    identities: list[str] = []
    values: list[Any] = []
    for payload in payloads:
        findings: list[H.RangeFinding] = []
        H._usage_windows(payload, findings=findings)
        assert len(findings) == 1
        assert findings[0].legacy_disposition == "legacy_malformed"
        assert findings[0].kind == "unresolved"
        identities.append(findings[0].typed_locator)
        values.append(findings[0].value)

    assert identities[0] == identities[1]
    assert values[0] == values[1]


def test_committed_registry_export_contract_and_eleven_overlaps() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    export_path = repo_root / "invest_ml/train/t3_registry_export.json"
    payload = H._json_loads_strict(export_path.read_text(encoding="utf-8"))
    canonical = json.dumps(
        {key: value for key, value in payload.items() if key != "export_sha256"},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")

    assert hashlib.sha256(canonical).hexdigest() == payload["export_sha256"]
    assert payload["query_scope"] == {
        "columns_omitted": [],
        "coverage_note": (
            "Every test_batches row is exported with its complete spec_json and source_files, "
            "and every test_results row with its complete metrics. Adjudication windows are not "
            "columns: candidate specs carry them at spec_json->date_splits, external-signal "
            "bookings at spec_json->provenance->data->range and metrics->provenance. Nothing is "
            "projected away."
        ),
        "filter": "NONE - all rows, all family_kind values",
        "no_row_limit": True,
        "tables": ["test_batches", "test_results"],
    }
    assert payload["row_count"] == {
        "by_family_kind": {"candidate": 5, "external_signal": 1},
        "test_batches": 6,
        "test_results": 705,
    }
    assert len(payload["rows"]) == 6

    findings: list[H.RangeFinding] = []
    H._usage_windows(payload, findings=findings)
    overlaps = [
        finding
        for finding in findings
        if finding.kind == "interval"
        and finding.interval is not None
        and H._overlaps(finding.interval, (HOLDOUT_START, HOLDOUT_END))
    ]
    assert len(overlaps) == 11
    assert not any(
        finding.typed_path[:2] == (("key", "rows"), ("index", "5"))
        for finding in findings
    )

    booked = payload["rows"][5]
    assert booked["batch_id"] == "ext::tw_long_tb::2022-2023::lgbm_pc_modreg_v3"
    assert booked["research_line"] == "ext::tw_long_tb::2022-2023"
    assert booked["family_kind"] == "external_signal"
    assert booked["verdict"] == "pass"
    assert booked["results"][0]["fdr_reject"] is True

    audit = H._json_loads_strict(HOLDOUT_AUDIT_PATH.read_text(encoding="utf-8"))
    inventory_row = next(
        row
        for row in audit["scan_files"]
        if row["path"] == "invest_ml/train/t3_registry_export.json"
    )
    assert inventory_row["sha256"] == _file_sha256(export_path)


@pytest.mark.parametrize("duplicate_key", ["novel", "start", "end"])
def test_artifact_duplicate_json_keys_reject_last_wins_payload(
    tmp_path: Path,
    duplicate_key: str,
) -> None:
    root = _fixture_repo(tmp_path)
    inside_lo = _inside(HOLDOUT_START + timedelta(days=30)).isoformat()
    inside_hi = _inside(HOLDOUT_START + timedelta(days=61)).isoformat()
    outside_lo = _outside(HOLDOUT_START - timedelta(days=365)).isoformat()
    outside_hi = _outside(HOLDOUT_START - timedelta(days=334)).isoformat()
    if duplicate_key == "novel":
        raw_json = (
            f'{{"novel":["{inside_lo}","{inside_hi}"],'
            f'"novel":["{outside_lo}","{outside_hi}"]}}'
        )
    elif duplicate_key == "start":
        raw_json = (
            f'{{"start":"{inside_lo}","start":"{outside_lo}",'
            f'"end":"{outside_hi}"}}'
        )
    else:
        raw_json = (
            f'{{"start":"{outside_lo}","end":"{inside_hi}",'
            f'"end":"{outside_hi}"}}'
        )
    _write(root / "artifacts/model/duplicate.json", raw_json + "\n")

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]

    assert face["status"] == "unverifiable"
    assert any(
        hit["classification"] == "artifact_duplicate_json_key"
        and hit["unverifiable_details"] == [f"duplicate JSON object key: {duplicate_key}"]
        for hit in face["unverifiable_hits"]
    )
    assert not any(
        hit["classification"] == "mechanical_non_overlap"
        and hit["locator"].startswith("artifacts/model/duplicate.json:")
        for hit in face["clean_hits"]
    )


def test_duplicate_json_keys_fail_closed_at_other_audit_boundaries(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    inside_lo = _inside(HOLDOUT_START + timedelta(days=30)).isoformat()
    inside_hi = _inside(HOLDOUT_START + timedelta(days=61)).isoformat()
    outside_lo = _outside(HOLDOUT_START - timedelta(days=365)).isoformat()
    outside_hi = _outside(HOLDOUT_START - timedelta(days=334)).isoformat()
    _write(
        root / "runs/trials.jsonl",
        f'{{"trial_id":"fixture","train_range":["{inside_lo}","{inside_hi}"],'
        f'"train_range":["{outside_lo}","{outside_hi}"]}}\n',
    )
    _write(
        root / "runs/untracked/report.json",
        f'{{"novel":["{inside_lo}","{inside_hi}"],'
        f'"novel":["{outside_lo}","{outside_hi}"]}}\n',
    )
    classification_path = root / "invest_ml/train/t3_holdout_2024_audit_classifications.json"
    _write(
        classification_path,
        '{"schema":"invest_ml.t3_holdout_audit_classifications/v1",'
        '"classifications":[],"classifications":[]}\n',
    )

    scan = scan_repository(root, expected_holdout=EXPECTED)

    assert any(
        hit["classification"] == "malformed_trial_row"
        and "duplicate JSON object key: train_range" in hit["unverifiable_details"]
        for hit in scan["faces"]["trials"]["unverifiable_hits"]
    )
    assert any(
        hit["classification"] == "report_duplicate_json_key"
        and "duplicate JSON object key: novel" in hit["unverifiable_details"]
        for hit in scan["faces"]["reports"]["unverifiable_hits"]
    )
    assert scan["classifications_valid"] is False
    assert any(
        hit["classification"] == "classification_table_unavailable"
        and "DuplicateJSONKeyError" in hit["unverifiable_details"][0]
        for face_name in ("reports", "notes", "code_windows", "artifacts")
        for hit in scan["faces"][face_name]["unverifiable_hits"]
    )


def test_frozen_audit_duplicate_json_key_is_rejected(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    artifact = tmp_path / "audit.json"
    raw = json.dumps(_payload(root), ensure_ascii=False)
    _write(artifact, '{"schema":"discarded",' + raw[1:] + "\n")

    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=root,
        audit_path=artifact,
    )

    assert resolution.artifact_valid is False
    assert resolution.status == "unverifiable"
    assert resolution.reason == "artifact_duplicate_json_key"
    assert resolution.checks["artifact.duplicate_json_key"] is False


@pytest.mark.parametrize("mutation", ["missing", "ambiguous", "date_null"])
def test_non_text_unresolved_candidate_cannot_be_signed_as_document_authoring_date(
    tmp_path: Path,
    mutation: str,
) -> None:
    root = _fixture_repo(tmp_path)
    first_date = _inside(HOLDOUT_START + timedelta(days=30)).isoformat()
    second_date = _inside(HOLDOUT_START + timedelta(days=31)).isoformat()
    end_date = _inside(HOLDOUT_START + timedelta(days=61)).isoformat()
    payload: dict[str, Any]
    if mutation == "missing":
        payload = {"start": first_date}
    elif mutation == "ambiguous":
        payload = {"start": first_date, "Start": second_date, "end": end_date}
    else:
        payload = {"novel": [first_date, None]}
    _write(root / "artifacts/model/unresolved.json", json.dumps(payload) + "\n")
    first = scan_repository(root, expected_holdout=EXPECTED)
    hit = _artifact_unclassified(first)[0]
    row = _classification_for_artifact_hit(hit)
    row.update(
        {
            "category": "document_authoring_date",
            "verdict": "clean",
            "text_date_tokens": [first_date],
            "value_semantics": "Mutation attempting to relabel a non-text unresolved value.",
        }
    )
    _append_classification(root, row)

    scan = scan_repository(root, expected_holdout=EXPECTED)
    face = scan["faces"]["artifacts"]

    assert face["status"] == "unverifiable"
    assert scan["classifications_valid"] is False
    assert any(
        hit["classification"] == "classification_table_invalid"
        and any(
            "requires a date_bearing_text string candidate" in detail
            for detail in hit["unverifiable_details"]
        )
        for hit in face["unverifiable_hits"]
    )


def test_document_authoring_date_row_requires_nonempty_tokens() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    classifications = H._json_loads_strict(
        (repo_root / "invest_ml/train/t3_holdout_2024_audit_classifications.json").read_text(
            encoding="utf-8"
        )
    )
    row = copy.deepcopy(
        next(
            item
            for item in classifications["classifications"]
            if item.get("candidate_type") == "artifact_unresolved_range"
            and item.get("category") == "document_authoring_date"
        )
    )
    row["text_date_tokens"] = []

    key, error = H._validated_classification_row(row, repo_root=repo_root)

    assert key is None
    assert error == "document authoring date tokens are invalid"


@pytest.mark.parametrize(
    "mutation",
    [
        "results_true",
        "features_true",
        "market_read_true",
        "missing_key",
        "surface_added",
        "surface_removed",
        "surface_duplicated",
        "extra_key",
        "empty_narrative",
    ],
)
def test_cross_market_selection_basis_rejects_schema_mutations(mutation: str) -> None:
    repo_root, row = _frozen_cross_market_classification()
    basis = row["selection_use_basis"]
    assert isinstance(basis, dict)
    if mutation == "results_true":
        basis["results_used_in_tw_selection"] = True
    elif mutation == "features_true":
        basis["features_used_in_tw_selection"] = True
    elif mutation == "market_read_true":
        basis["market_read_used_in_tw_selection"] = True
    elif mutation == "missing_key":
        del basis["features_used_in_tw_selection"]
    elif mutation == "surface_added":
        basis["surfaces_checked"].append("hyperparameter")
    elif mutation == "surface_removed":
        basis["surfaces_checked"].remove("threshold")
    elif mutation == "surface_duplicated":
        basis["surfaces_checked"][-1] = "model"
    elif mutation == "extra_key":
        basis["unsupported"] = False
    elif mutation == "empty_narrative":
        basis["narrative"] = "  "
    else:  # pragma: no cover - the parameter list is a closed test vocabulary.
        raise AssertionError(f"unknown mutation: {mutation}")

    key, error = H._validated_classification_row(row, repo_root=repo_root)

    assert key is None
    assert error == "cross-market selection-use basis schema is invalid"


def test_trial30_membership_sources_are_closed_non_temporal_metadata() -> None:
    findings: list[H.RangeFinding] = []
    H._usage_windows(
        {"membership": {"rule": {"sources": ["price", "chip"]}}},
        findings=findings,
        schema_scope="runs/trial30-historical-oot/preflight.json",
    )

    hit = next(
        finding
        for finding in findings
        if finding.display_locator == "membership.rule.sources"
    )
    assert hit.kind == "mechanical_non_temporal"
    assert hit.schema_match is not None
    assert hit.schema_match.rule_id == "trial30_membership_sources"
    assert hit.schema_match.valid is True


def test_trial30_membership_sources_reject_identity_drift() -> None:
    findings: list[H.RangeFinding] = []
    H._usage_windows(
        {"membership": {"rule": {"sources": ["price", "sector"]}}},
        findings=findings,
        schema_scope="runs/trial30-historical-oot/preflight.json",
    )

    hit = next(
        finding
        for finding in findings
        if finding.display_locator == "membership.rule.sources"
    )
    assert hit.kind == "unresolved"
    assert hit.schema_match is not None
    assert hit.schema_match.reason == "value_outside_trial30_membership_source_enum"


def _trial31_event_row() -> dict[str, Any]:
    return {
        "created_at": "2026-09-22T16:46:23Z",
        "details": {
            "screen": {"start": "2022-02-01", "end": "2023-12-31"}
        },
        "event_sha256": "a" * 64,
        "previous_event_sha256": None,
        "schema": "invest_ml.trial31_event/v1",
        "state": "outcome_access_started",
        "trial_count": "30 -> 31",
        "trial_id": "financial-dynamics-trial31",
    }


def _scan_one_report(
    tmp_path: Path,
    logical: str,
    text: str,
) -> list[dict[str, Any]]:
    path = tmp_path / "source"
    _write(path, text)
    _, records, _ = H._scan_run_reports(
        tmp_path,
        (HOLDOUT_START, HOLDOUT_END),
        lambda source: source.read_text(encoding="utf-8"),
        paths=[(logical, path, {"recorded_mtime": path.stat().st_mtime})],
    )
    return records


def test_trial31_event_jsonl_uses_exact_scope_structured_parser(tmp_path: Path) -> None:
    logical = "runs/trial31-financial-dynamics/events.jsonl"
    records = _scan_one_report(
        tmp_path,
        logical,
        json.dumps(_trial31_event_row()) + "\n",
    )

    assert not any(
        row["classification"] == "shape_first_candidates_unreconciled"
        for row in records
    )
    report = next(row for row in records if row["locator"] == logical)
    assert report["violation_details"] == []
    assert "line[1].details.screen.start/end" in report["evidence"]["ranges_checked"]


def test_trial31_event_jsonl_overlap_is_a_violation(tmp_path: Path) -> None:
    row = _trial31_event_row()
    row["details"]["screen"] = {
        "start": HOLDOUT_START.isoformat(),
        "end": (HOLDOUT_START + timedelta(days=1)).isoformat(),
    }
    records = _scan_one_report(
        tmp_path,
        "runs/trial31-financial-dynamics/events.jsonl",
        json.dumps(row) + "\n",
    )

    report = next(row for row in records if row["classification"] == "run_report_metadata")
    assert report["status"] == "violation"
    assert report["violation_details"][0]["field"] == "line[1].details.screen.start/end"


@pytest.mark.parametrize(
    "mutation",
    [
        {"schema": "invest_ml.unknown/v1"},
        {"state": "unknown"},
        {"created_at": "2026-09-22T16:46:23"},
        {"details": {}},
    ],
)
def test_trial31_event_jsonl_schema_drift_fails_closed(
    tmp_path: Path,
    mutation: dict[str, Any],
) -> None:
    row = _trial31_event_row()
    row.update(mutation)
    records = _scan_one_report(
        tmp_path,
        "runs/trial31-financial-dynamics/events.jsonl",
        json.dumps(row) + "\n",
    )

    assert records[0]["classification"] == "report_unreadable"
    assert records[0]["status"] == "unverifiable"


def test_trial31_event_jsonl_duplicate_key_fails_closed(tmp_path: Path) -> None:
    text = json.dumps(_trial31_event_row()).replace(
        '"schema": "invest_ml.trial31_event/v1"',
        '"schema": "invest_ml.trial31_event/v1", "schema": "invest_ml.trial31_event/v1"',
    )
    records = _scan_one_report(
        tmp_path,
        "runs/trial31-financial-dynamics/events.jsonl",
        text + "\n",
    )

    assert records[0]["classification"] == "report_duplicate_json_key"
    assert records[0]["status"] == "unverifiable"


def test_trial31_event_jsonl_unknown_date_text_remains_unreconciled(
    tmp_path: Path,
) -> None:
    row = _trial31_event_row()
    row["unknown"] = "2022-01-01 through 2027-01-01"
    records = _scan_one_report(
        tmp_path,
        "runs/trial31-financial-dynamics/events.jsonl",
        json.dumps(row) + "\n",
    )

    assert any(
        record["classification"] == "shape_first_candidates_unreconciled"
        for record in records
    )


def test_trial31_event_content_at_unknown_scope_gets_no_clearance(tmp_path: Path) -> None:
    records = _scan_one_report(
        tmp_path,
        "runs/other/events.jsonl",
        json.dumps(_trial31_event_row()) + "\n",
    )

    assert any(
        record["classification"] == "shape_first_candidates_unreconciled"
        for record in records
    )


def test_trial31_trade_ledger_binds_entry_and_exit_as_closed_intervals() -> None:
    text = (
        "symbol,entry_date,exit_date,gross_return,net_return,notional\n"
        "2330,2022-02-08T00:00:00+00:00,2022-02-14T00:00:00+00:00,0.1,0.095,0.1\n"
        "2317,2023-01-03T00:00:00+00:00,2023-01-20T00:00:00+00:00,-0.1,-0.105,0.1\n"
    )
    findings: list[H.RangeFinding] = []
    candidates: list[dict[str, Any]] = []

    intervals, malformed = H._text_usage_windows(
        text,
        csv_mode=True,
        report_window_candidates=candidates,
        findings=findings,
        schema_scope=(
            "runs/trial31-financial-dynamics/result-package/trade-ledger.csv"
        ),
    )

    assert malformed == []
    assert candidates == []
    assert intervals == [
        ("line[2].entry_date/exit_date", (date(2022, 2, 8), date(2022, 2, 14))),
        ("line[3].entry_date/exit_date", (date(2023, 1, 3), date(2023, 1, 20))),
    ]
    assert all(finding.kind == "interval" for finding in findings)
    assert all(finding.legacy_disposition == "legacy_interval" for finding in findings)


def test_trial31_trade_ledger_overlap_is_visible() -> None:
    start = f"{HOLDOUT_START.isoformat()}T00:00:00+00:00"
    end = f"{(HOLDOUT_START + timedelta(days=1)).isoformat()}T00:00:00+00:00"
    text = (
        "symbol,entry_date,exit_date,gross_return,net_return,notional\n"
        f"2330,{start},{end},0.1,0.095,0.1\n"
    )

    intervals, malformed = H._text_usage_windows(
        text,
        csv_mode=True,
        schema_scope=(
            "runs/trial31-financial-dynamics/result-package/trade-ledger.csv"
        ),
    )

    assert malformed == []
    assert H._overlaps(intervals[0][1], (HOLDOUT_START, HOLDOUT_END))


@pytest.mark.parametrize(
    "text",
    [
        "symbol,entry_date,gross_return,net_return,notional\n2330,2022-02-08T00:00:00Z,0.1,0.095,0.1\n",
        "symbol,entry_date,entry_date,exit_date,gross_return,net_return,notional\n2330,2022-02-08T00:00:00Z,2022-02-09T00:00:00Z,2022-02-14T00:00:00Z,0.1,0.095,0.1\n",
        "symbol,entry_date,exit_date,gross_return,net_return,notional,extra_date\n2330,2022-02-08T00:00:00Z,2022-02-14T00:00:00Z,0.1,0.095,0.1,2027-01-01\n",
        "symbol,entry_date,exit_date,gross_return,net_return,notional\n2330,2022-02-08T00:00:00Z,2022-02-14T00:00:00Z,0.1,0.095,0.1,extra\n",
        "symbol,entry_date,exit_date,gross_return,net_return,notional\n2330,2022-02-14T00:00:00Z,2022-02-08T00:00:00Z,0.1,0.095,0.1\n",
        "symbol,entry_date,exit_date,gross_return,net_return,notional\n2330,2022-02-08T00:00:00,2022-02-14T00:00:00,0.1,0.095,0.1\n",
    ],
)
def test_trial31_trade_ledger_schema_drift_fails_closed(text: str) -> None:
    findings: list[H.RangeFinding] = []
    candidates: list[dict[str, Any]] = []

    intervals, malformed = H._text_usage_windows(
        text,
        csv_mode=True,
        report_window_candidates=candidates,
        findings=findings,
        schema_scope=(
            "runs/trial31-financial-dynamics/result-package/trade-ledger.csv"
        ),
    )

    assert intervals == []
    assert malformed == []
    assert len(candidates) == 1
    assert len(findings) == 1
    assert findings[0].kind == "unresolved"
    assert findings[0].legacy_disposition == "legacy_report_candidate"


@pytest.mark.parametrize(
    ("scope", "payload", "locators"),
    [
        (
            "runs/trial31-financial-dynamics/preflight.json",
            {
                "descriptor": {"sources": ["price", "chip"]},
                "identity": {"universe": {"sources": ["price", "chip"]}},
            },
            {"descriptor.sources", "identity.universe.sources"},
        ),
        (
            "runs/trial31-financial-dynamics/result-package/identity.json",
            {"universe": {"sources": ["price", "chip"]}},
            {"universe.sources"},
        ),
        (
            "runs/trial31-financial-dynamics/result-package/universe-manifest.json",
            {"sources": ["price", "chip"]},
            {"sources"},
        ),
    ],
)
def test_trial31_closed_source_lists_are_mechanical_non_temporal(
    scope: str,
    payload: dict[str, Any],
    locators: set[str],
) -> None:
    findings: list[H.RangeFinding] = []

    H._usage_windows(payload, findings=findings, schema_scope=scope)

    matched = [finding for finding in findings if finding.display_locator in locators]
    assert {finding.display_locator for finding in matched} == locators
    assert all(finding.kind == "mechanical_non_temporal" for finding in matched)
    assert all(
        finding.schema_match is not None
        and finding.schema_match.rule_id == "trial31_universe_sources"
        for finding in matched
    )


def test_trial31_closed_source_list_mutation_fails_closed() -> None:
    findings: list[H.RangeFinding] = []

    H._usage_windows(
        {"universe": {"sources": ["price", "broker"]}},
        findings=findings,
        schema_scope=(
            "runs/trial31-financial-dynamics/result-package/identity.json"
        ),
    )

    finding = next(row for row in findings if row.display_locator == "universe.sources")
    assert finding.kind == "unresolved"
    assert finding.schema_match is not None
    assert (
        finding.schema_match.reason
        == "value_outside_trial31_universe_source_enum"
    )


def test_trial32_closed_sources_and_ranking_are_mechanical_non_temporal() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    cases = {
        "runs/trial32-expected-return/preflight.json": {
            "descriptor.sources": ["price", "chip"],
            "identity.universe.sources": ["price", "chip"],
        },
        "runs/trial32-expected-return/result-package/preflight.json": {
            "descriptor.sources": ["price", "chip"],
            "identity.universe.sources": ["price", "chip"],
        },
        "runs/trial32-expected-return/result-package/identity.json": {
            "universe.sources": ["price", "chip"],
        },
        "runs/trial32-expected-return/result-package/universe-manifest.json": {
            "sources": ["price", "chip"],
        },
        "runs/trial32-expected-return/result-package/ranking-policy.json": {
            "sort": ["score_descending", "symbol_ascending"],
        },
    }

    for scope, expected in cases.items():
        payload = json.loads((repo_root / scope).read_text(encoding="utf-8"))
        findings: list[H.RangeFinding] = []
        H._usage_windows(payload, findings=findings, schema_scope=scope)
        by_locator = {finding.display_locator: finding for finding in findings}
        for locator, value in expected.items():
            finding = by_locator[locator]
            assert finding.value == value
            assert finding.kind == "mechanical_non_temporal"
            assert finding.schema_match is not None


def test_trial32_closed_ranking_sort_rejects_drift() -> None:
    scope = "runs/trial32-expected-return/result-package/ranking-policy.json"
    findings: list[H.RangeFinding] = []
    H._usage_windows(
        {"sort": ["symbol_ascending", "score_descending"]},
        findings=findings,
        schema_scope=scope,
    )
    finding = findings[0]

    assert finding.kind == "unresolved"
    assert finding.schema_match is not None
    assert finding.schema_match.reason == "value_outside_trial32_ranking_sort_enum"
