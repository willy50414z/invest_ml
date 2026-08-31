from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from invest_ml.train import freeze_t3_holdout_2024_audit as freeze
from invest_ml.train.holdout_audit import audit_payload_sha256, resolve_holdout_audit
from tests.test_holdout_audit import EXPECTED, _fixture_repo


def test_expected_holdout_constants_agree() -> None:
    # The final --check binds this shared value to the frozen artifact. This
    # assertion only prevents the production and test constants from drifting.
    assert freeze.EXPECTED_HOLDOUT == EXPECTED


def _payload(root: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    monkeypatch.setattr(freeze, "_git_head", lambda repo_root: "a" * 40)
    return freeze.build_payload(
        repo_root=root,
        expected_holdout=EXPECTED,
        generated_at="2026-08-30T00:00:00+00:00",
    )


def test_build_payload_preserves_honest_nonclean_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fixture_repo(tmp_path)
    payload = _payload(root, monkeypatch)

    assert payload["ok"] is False
    assert payload["status"] == "unverifiable"
    assert payload["faces"]["registry"]["status"] == "unverifiable"
    assert payload["sha256"] == audit_payload_sha256(payload)


@pytest.mark.parametrize("contract", ["required_by", "audit_definition", "scope_limits"])
def test_mutating_built_payload_contract_cannot_mutate_consumer_expectation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    contract: str,
) -> None:
    root = _fixture_repo(tmp_path)
    payload = _payload(root, monkeypatch)
    if contract == "required_by":
        payload[contract].append("unexpected_consumer")
    elif contract == "audit_definition":
        payload[contract]["claim"] = "weakened claim"
    else:
        payload[contract]["unscanned"].clear()
    payload["sha256"] = audit_payload_sha256(payload)
    artifact = tmp_path / f"mutated-{contract}.json"
    artifact.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")

    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=root,
        audit_path=artifact,
    )

    assert resolution.artifact_valid is False
    assert resolution.ok is False
    assert resolution.reason in {"artifact_contract_mismatch", "scope_limits_incomplete"}


def test_publish_accepts_valid_nonclean_artifact_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fixture_repo(tmp_path)
    target = tmp_path / "published.json"
    payload = _payload(root, monkeypatch)

    freeze.publish(
        payload,
        target=target,
        repo_root=root,
        expected_holdout=EXPECTED,
        apply=True,
    )

    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=root,
        audit_path=target,
    )
    assert resolution.artifact_valid is True
    assert resolution.ok is False
    assert list(tmp_path.glob(".*.tmp")) == []


def test_publish_rejects_invalid_temp_without_clobbering_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fixture_repo(tmp_path)
    target = tmp_path / "published.json"
    target.write_bytes(b"old artifact\n")
    payload = _payload(root, monkeypatch)
    payload["faces"]["registry"]["status"] = "clean"
    payload["sha256"] = audit_payload_sha256(payload)

    with pytest.raises(freeze.HoldoutAuditFreezeError, match="validation failed"):
        freeze.publish(
            payload,
            target=target,
            repo_root=root,
            expected_holdout=EXPECTED,
            apply=True,
        )

    assert target.read_bytes() == b"old artifact\n"
    assert list(tmp_path.glob(".*.tmp")) == []


def test_publish_replace_failure_preserves_target_and_cleans_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fixture_repo(tmp_path)
    target = tmp_path / "published.json"
    target.write_bytes(b"old artifact\n")

    def fail_replace(self: Path, destination: Path) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        freeze.publish(
            _payload(root, monkeypatch),
            target=target,
            repo_root=root,
            expected_holdout=EXPECTED,
            apply=True,
        )

    assert target.read_bytes() == b"old artifact\n"
    assert list(tmp_path.glob(".*.tmp")) == []


def test_publish_dry_run_validates_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fixture_repo(tmp_path)
    target = tmp_path / "published.json"

    freeze.publish(
        _payload(root, monkeypatch),
        target=target,
        repo_root=root,
        expected_holdout=EXPECTED,
        apply=False,
    )

    assert not target.exists()
    assert list(tmp_path.glob(".*.tmp")) == []


def test_generate_reports_validity_separately_from_cleanliness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _fixture_repo(tmp_path)
    monkeypatch.setattr(freeze, "_git_head", lambda repo_root: "a" * 40)

    payload = freeze.generate(
        repo_root=root,
        expected_holdout=EXPECTED,
        target=tmp_path / "audit.json",
        apply=False,
        generated_at="2026-08-30T00:00:00+00:00",
    )

    output = capsys.readouterr().out
    assert payload["ok"] is False
    assert '"artifact_valid": true' in output
    assert '"ok": false' in output
    assert "DRY RUN: no writes." in output


def test_main_requires_explicit_expected_holdout() -> None:
    with pytest.raises(SystemExit) as exc_info:
        freeze.main([])
    assert exc_info.value.code == 2


def test_main_passes_explicit_range_to_generate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    def fake_generate(**kwargs: object) -> dict[str, object]:
        captured.update(kwargs)
        return {"ok": False}

    monkeypatch.setattr(freeze, "generate", fake_generate)
    rc = freeze.main(
        [
            "--repo-root", str(tmp_path),
            "--artifact", str(tmp_path / "audit.json"),
            "--expected-holdout", *EXPECTED,
        ]
    )

    assert rc == 1
    assert captured["expected_holdout"] == EXPECTED


@pytest.mark.parametrize(
    ("artifact_valid", "expected_rc"),
    [(True, 0), (False, 1)],
)
def test_main_check_validates_committed_target_without_generating(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    artifact_valid: bool,
    expected_rc: int,
) -> None:
    target = tmp_path / "audit.json"
    captured: dict[str, object] = {}

    def fail_generate(**kwargs: object) -> dict[str, object]:
        pytest.fail(f"--check must not generate a replacement payload: {kwargs}")

    def fake_resolve(**kwargs: object) -> object:
        captured.update(kwargs)
        return type(
            "Resolution",
            (),
            {
                "artifact_valid": artifact_valid,
                "ok": False,
                "status": "violation" if artifact_valid else "unverifiable",
                "reason": "audit_not_clean" if artifact_valid else "artifact_stale",
                "face_statuses": {"code_windows": "violation"},
                "checks": {"scan_files.current": artifact_valid},
            },
        )()

    monkeypatch.setattr(freeze, "generate", fail_generate)
    monkeypatch.setattr(freeze, "resolve_holdout_audit", fake_resolve)

    rc = freeze.main(
        [
            "--check",
            "--repo-root", str(tmp_path),
            "--artifact", str(target),
            "--expected-holdout", *EXPECTED,
        ]
    )

    assert rc == expected_rc
    assert captured == {
        "expected_holdout": EXPECTED,
        "repo_root": str(tmp_path),
        "audit_path": str(target),
    }


def test_publish_rejects_inventory_without_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fixture_repo(tmp_path)
    target = tmp_path / "published.json"
    payload = _payload(root, monkeypatch)
    payload["scan_files"][0]["sha256"] = None
    payload["scan_files"][0]["error"] = "PermissionError"
    payload["sha256"] = audit_payload_sha256(payload)

    with pytest.raises(freeze.HoldoutAuditFreezeError, match="inventory"):
        freeze.publish(
            payload,
            target=target,
            repo_root=root,
            expected_holdout=EXPECTED,
            apply=True,
        )

    assert not target.exists()


def test_unreadable_file_blocks_producer_and_consumer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fixture_repo(tmp_path)
    victim = root / "runs/untracked/report.json"
    artifact = tmp_path / "invalid-inventory.json"
    victim.chmod(0)
    try:
        payload = _payload(root, monkeypatch)
        failed_row = next(row for row in payload["scan_files"] if row["path"].endswith("report.json"))
        assert failed_row["sha256"] is None
        assert failed_row["error"] == "PermissionError"

        with pytest.raises(freeze.HoldoutAuditFreezeError, match="inventory"):
            freeze.publish(
                payload,
                target=artifact,
                repo_root=root,
                expected_holdout=EXPECTED,
                apply=True,
            )
        assert not artifact.exists()

        artifact.write_text(
            json.dumps(payload, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        resolution = resolve_holdout_audit(
            expected_holdout=EXPECTED,
            repo_root=root,
            audit_path=artifact,
        )
        assert resolution.artifact_valid is False
        assert resolution.reason == "artifact_inventory_invalid"
    finally:
        victim.chmod(0o644)


def test_invalid_classification_vocabulary_blocks_producer_and_consumer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fixture_repo(tmp_path)
    table = root / "invest_ml/train/t3_holdout_2024_audit_classifications.json"
    classification_payload = json.loads(table.read_text(encoding="utf-8"))
    classification_payload["classifications"][0]["category"] = "administrative_default"
    table.write_text(
        json.dumps(classification_payload, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    payload = _payload(root, monkeypatch)
    artifact = tmp_path / "invalid-classification.json"

    with pytest.raises(freeze.HoldoutAuditFreezeError, match="classification table"):
        freeze.publish(
            payload,
            target=artifact,
            repo_root=root,
            expected_holdout=EXPECTED,
            apply=True,
        )

    artifact.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
    resolution = resolve_holdout_audit(
        expected_holdout=EXPECTED,
        repo_root=root,
        audit_path=artifact,
    )
    assert resolution.artifact_valid is False
    assert resolution.checks["classifications.valid"] is False
