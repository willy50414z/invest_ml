from __future__ import annotations

import copy
import hashlib
import json
import shutil
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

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
        "323e67c3ddf78f7dc6d6cf0d2e51043e04e7711bc2f4ea4a744fbd3d5f5833c7"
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
    assert face["counts"] == {"violation": 1, "unverifiable": 1, "clean": 0}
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
    assert face["counts"] == {"violation": 1, "unverifiable": 0, "clean": 1}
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


def test_text_artifact_metadata_overlap_is_a_violation(tmp_path: Path) -> None:
    root = _fixture_repo(tmp_path)
    _write(
        root / "artifacts/model/metadata.yaml",
        "holdout_range: [2024-02-01, 2024-10-31]\n",
    )

    face = scan_repository(root, expected_holdout=EXPECTED)["faces"]["artifacts"]

    assert face["status"] == "violation"
    assert face["violation_hits"][0]["violation_details"][0]["field"] == "line[1].holdout_range"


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


def test_working_tree_scan_is_clean_on_code_windows_but_still_not_ok() -> None:
    """The moved window clears code use, while P16/reports/registry keep T3 closed.

    This deliberately scans the working tree rather than the committed artifact.
    The final ``--check`` gates artifact freshness and window binding after refreeze.
    """
    scan = scan_repository(Path(__file__).resolve().parents[1], expected_holdout=EXPECTED)

    assert scan["ok"] is False
    assert scan["status"] == "unverifiable"
    assert {name: face["status"] for name, face in scan["faces"].items()} == {
        "trials": "unverifiable",
        "reports": "unverifiable",
        "notes": "clean",
        "code_windows": "clean",
        "artifacts": "clean",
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
            "path": "artifacts/unsupported.bin",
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
        "reports": "unverifiable",
        "notes": "clean",
        "code_windows": "clean",
        "artifacts": "clean",
        "registry": "unverifiable",
    }
    assert resolution.status == "unverifiable"
    assert resolution.ok is False


def test_runs_absent_probe_rejects_false_green_mutations() -> None:
    """ENG-011: checker success or a copied runs/ tree must fail the probe."""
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
    assert "mutation=checker_success exit=20" in result.stdout
    assert "mutation=copy_contains_runs exit=22" in result.stdout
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
