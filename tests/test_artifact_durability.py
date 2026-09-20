"""Artifact upload durability evidence for verdict-grade finalist bytes."""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from invest_ml.adjudicate.provenance import (
    AdjudicationManifest,
    ReproducibilityError,
    sha256_file,
    upload_manifest,
)


class FakeMinioClient:
    def __init__(self) -> None:
        self.uploads: list[tuple[str, str, bytes]] = []
        self.objects: dict[tuple[str, str], bytes] = {}

    def bucket_exists(self, bucket: str) -> bool:
        return True

    def make_bucket(self, bucket: str) -> None:
        raise AssertionError("test bucket should already exist")

    def fput_object(self, bucket: str, object_name: str, file_path: str) -> None:
        payload = Path(file_path).read_bytes()
        self.uploads.append((bucket, object_name, payload))
        self.objects[(bucket, object_name)] = payload

    def list_objects(self, bucket: str, *, prefix: str, recursive: bool):
        assert recursive is True
        return [
            SimpleNamespace(object_name=key)
            for object_bucket, key in sorted(self.objects)
            if object_bucket == bucket and key.startswith(prefix)
        ]

    def stat_object(self, bucket: str, key: str):
        return SimpleNamespace(size=len(self.objects[(bucket, key)]))

    def get_object(self, bucket: str, key: str):
        return io.BytesIO(self.objects[(bucket, key)])


def _manifest(artifact_path: Path) -> AdjudicationManifest:
    return AdjudicationManifest(
        signal_id="durable_sig",
        mode="verdict",
        reproducible=True,
        fdr_eligible=True,
        repos=[],
        model={
            "class": "TestModel",
            "artifact_path": str(artifact_path),
            "sha256": sha256_file(artifact_path),
        },
        data={"sha256": "d" * 64, "n_bars": 10, "range": ["2026-01-01", "2026-02-01"]},
        params={"horizon": "10D", "direction": "long", "seed": 7},
        storage=None,
        created_at="2026-08-26T00:00:00+00:00",
    )


def _artifact_dir(tmp_path: Path) -> Path:
    artifact_dir = tmp_path / "artifact"
    artifact_dir.mkdir()
    for name, payload in {
        "policy.bin": b"policy-bytes",
        "scaler.json": b'{"mean": 0.0}',
        "holdout_mask.json": b"[]",
    }.items():
        (artifact_dir / name).write_bytes(payload)
    manifest = {
        "policy": {
            "path": "policy.bin",
            "sha256": sha256_file(artifact_dir / "policy.bin"),
        },
        "scaler": {
            "path": "scaler.json",
            "sha256": sha256_file(artifact_dir / "scaler.json"),
        },
        "holdout_mask": {
            "path": "holdout_mask.json",
            "sha256": sha256_file(artifact_dir / "holdout_mask.json"),
        },
    }
    (artifact_dir / "artifact.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    return artifact_dir


def _enable_upload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("V3_ARTIFACT_UPLOAD", "1")
    monkeypatch.setenv("MINIO_ACCESS_KEY", "test-access-key")
    monkeypatch.setenv("MINIO_SECRET_KEY", "test-secret-key")
    monkeypatch.setenv("V3_ARTIFACT_BUCKET", "test-bucket")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)


def _objects_by_path(storage: dict) -> dict[str, dict]:
    return {obj["path"]: obj for obj in storage["objects"]}


def test_upload_directory_includes_policy_scaler_holdout_mask(
    tmp_path, monkeypatch
) -> None:
    artifact_dir = _artifact_dir(tmp_path)
    client = FakeMinioClient()
    _enable_upload(monkeypatch)

    storage = upload_manifest(
        _manifest(artifact_dir / "artifact.json"),
        artifact_dir,
        client=client,
    )

    objects = _objects_by_path(storage)
    assert {"policy.bin", "scaler.json", "holdout_mask.json"} <= set(objects)
    for path in ("policy.bin", "scaler.json", "holdout_mask.json"):
        assert objects[path]["sha256"] == sha256_file(artifact_dir / path)
        assert objects[path]["key"].endswith(f"/{path}")
    assert {obj["key"] for obj in storage["objects"]} <= set(
        storage["raw_upload_manifest"]["objects"]
    )
    assert storage["remote_attestation"]["read_back_verified"] is True
    assert {"policy.bin", "scaler.json", "holdout_mask.json"} <= {
        key.split("/", 1)[1]
        for _bucket, key, _payload in client.uploads
        if not key.endswith("artifact_upload.json")
    }


def test_upload_via_artifact_json_path_uploads_parent_dir(
    tmp_path, monkeypatch
) -> None:
    artifact_dir = _artifact_dir(tmp_path)
    artifact_json = artifact_dir / "artifact.json"
    client = FakeMinioClient()
    _enable_upload(monkeypatch)

    storage = upload_manifest(_manifest(artifact_json), artifact_json, client=client)

    objects = _objects_by_path(storage)
    assert {"policy.bin", "scaler.json", "holdout_mask.json"} <= set(objects)
    assert objects["policy.bin"]["sha256"] == sha256_file(artifact_dir / "policy.bin")


def test_upload_requested_but_not_configured_raises(tmp_path, monkeypatch) -> None:
    artifact_dir = _artifact_dir(tmp_path)
    artifact_json = artifact_dir / "artifact.json"
    monkeypatch.delenv("V3_ARTIFACT_UPLOAD", raising=False)
    monkeypatch.delenv("MINIO_ACCESS_KEY", raising=False)
    monkeypatch.delenv("MINIO_SECRET_KEY", raising=False)

    with pytest.raises(ReproducibilityError, match="artifact storage is not configured"):
        upload_manifest(_manifest(artifact_json), artifact_json)


def test_upload_rejects_symlink_in_artifact_tree(tmp_path, monkeypatch) -> None:
    artifact_dir = _artifact_dir(tmp_path)
    (artifact_dir / "linked.bin").symlink_to(artifact_dir / "policy.bin")
    _enable_upload(monkeypatch)

    with pytest.raises(ReproducibilityError, match="refuses symlinks"):
        upload_manifest(
            _manifest(artifact_dir / "artifact.json"),
            artifact_dir,
            client=FakeMinioClient(),
        )
