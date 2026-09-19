"""Outcome-free baseline and fail-closed judge dependency checks."""

from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path

import pytest

from invest_ml.train import t3_v2_preparation as preparation


def _git(repo: Path, *args: str) -> None:
    subprocess.run(("git", *args), cwd=repo, check=True, capture_output=True)


def _fake_invest_lab(tmp_path: Path, *, ready: bool) -> Path:
    root = tmp_path / "invest_lab"
    root.mkdir()
    _git(root, "init", "-q")
    source = root / "judge.py"
    if ready:
        source.write_text(
            "\n".join(
                [
                    'REQUEST_SCHEMA = "invest_lab.external_portfolio_judge/v1"',
                    'NULL = "within_day_rank_preserving_portfolio_replay/v1"',
                    "def adjudicate_external_portfolio(): pass",
                    "def reserve_external_portfolio_family(): pass",
                    "def book_external_portfolio(): pass",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        spec = root / "openspec" / "changes" / "portfolio-judge" / "spec.md"
        spec.parent.mkdir(parents=True)
        spec.write_text(
            "adjudicate_external_portfolio\n"
            "within_day_rank_preserving_portfolio_replay/v1\n",
            encoding="utf-8",
        )
    else:
        source.write_text("def adjudicate_external_signal_pooled(): pass\n", encoding="utf-8")
    _git(root, "add", ".")
    subprocess.run(
        (
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "fixture",
        ),
        cwd=root,
        check=True,
        capture_output=True,
    )
    return root


def test_live_trial29_baseline_is_byte_bound_and_outcome_free() -> None:
    payload = preparation.build_trial29_baseline()
    preparation.validate_baseline(payload)
    assert payload["bundle"]["commit"] == preparation.EXPECTED_BUNDLE_COMMIT
    assert payload["bundle"]["declared_file_count"] == 11
    assert payload["bundle"]["physical_file_count"] == 12
    assert len(payload["bundle"]["model_files"]) == 5
    assert payload["policy"]["feature_count"] == 16
    assert payload["prospective_outcome_accessed"] is False
    assert payload["refit_performed"] is False


def test_tracked_trial29_baseline_matches_live_frozen_bytes() -> None:
    tracked = json.loads(preparation.BASELINE_ARTIFACT.read_text(encoding="utf-8"))
    preparation.validate_baseline(tracked)
    assert tracked == preparation.build_trial29_baseline()


def test_baseline_payload_rejects_resigned_semantic_drift() -> None:
    payload = preparation.build_trial29_baseline()
    payload["status"] = "formal_verdict"
    payload["sha256"] = preparation.payload_sha256(payload)
    with pytest.raises(preparation.T3V2PreparationError, match="schema/status"):
        preparation.validate_baseline(payload)


def test_dependency_preflight_accepts_only_the_complete_sibling_contract(
    tmp_path: Path,
) -> None:
    report = preparation.inspect_invest_lab_dependency(
        _fake_invest_lab(tmp_path, ready=True), expected_commit=None
    )
    assert report["status"] == "ready"
    assert report["missing_capabilities"] == []
    assert report["pooled_fallback_permitted"] is False


def test_missing_portfolio_judge_writes_a_named_no_fallback_blocker(
    tmp_path: Path,
) -> None:
    dependency_output = tmp_path / "evidence" / "dependency.json"
    blocker_output = tmp_path / "evidence" / "blocker.json"
    report, blocker = preparation.run_dependency_gate(
        _fake_invest_lab(tmp_path, ready=False),
        dependency_output=dependency_output,
        blocker_output=blocker_output,
        expected_commit=None,
    )

    assert report["status"] == "blocked"
    assert report["missing_capabilities"]
    assert blocker is not None
    assert blocker["blocker_code"] == preparation.BLOCKER_CODE
    assert blocker["prohibited_fallback"] == "adjudicate_external_signal_pooled"
    assert blocker["prospective_outcome_accessed"] is False
    assert dependency_output.read_text(encoding="utf-8").endswith("\n")
    assert blocker_output.read_text(encoding="utf-8").endswith("\n")


def test_tracked_dependency_blocker_is_self_consistent() -> None:
    report = json.loads(preparation.DEPENDENCY_ARTIFACT.read_text(encoding="utf-8"))
    blocker = json.loads(preparation.BLOCKER_ARTIFACT.read_text(encoding="utf-8"))
    preparation.validate_dependency_report(report)
    preparation.validate_blocker(blocker, report)
    assert report["status"] == "blocked"


def test_tracked_dependency_ready_pins_the_landed_commit() -> None:
    report = json.loads(
        preparation.DEPENDENCY_READY_ARTIFACT.read_text(encoding="utf-8")
    )
    preparation.validate_dependency_report(report)
    assert report == preparation.inspect_invest_lab_dependency(
        preparation.REPO_ROOT.parent / "invest_lab"
    )
    assert report["status"] == "ready"
    assert report["checks"]["pinned_commit"] is True


def test_dependency_evidence_is_no_clobber(tmp_path: Path) -> None:
    blocker = preparation.dependency_blocker(
        preparation.inspect_invest_lab_dependency(
            _fake_invest_lab(tmp_path, ready=False), expected_commit=None
        )
    )
    destination = tmp_path / "blocker.json"
    preparation.publish_no_clobber(blocker, destination)
    preparation.publish_no_clobber(blocker, destination)

    changed = copy.deepcopy(blocker)
    changed["next_action"] = "different"
    changed["sha256"] = preparation.payload_sha256(changed)
    with pytest.raises(preparation.T3V2PreparationError, match="refusing to overwrite"):
        preparation.publish_no_clobber(changed, destination)
