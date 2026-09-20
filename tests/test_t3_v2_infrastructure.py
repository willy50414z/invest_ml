"""Network-free durability and registry gates for prospective T3-v2."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
from types import SimpleNamespace

import pytest

from invest_ml.train import t3_v2_infrastructure as infrastructure


class _HTTP200:
    status = 200

    def getcode(self) -> int:
        return 200

    def close(self) -> None:
        return None


def _http_200(*_args, **_kwargs):
    return _HTTP200()


class FakeMinio:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def bucket_exists(self, _bucket: str) -> bool:
        return True

    def fput_object(self, bucket: str, key: str, path: str) -> None:
        self.objects[(bucket, key)] = Path(path).read_bytes()

    def stat_object(self, bucket: str, key: str):
        if (bucket, key) not in self.objects:
            raise KeyError(key)
        return SimpleNamespace(size=len(self.objects[(bucket, key)]))

    def get_object(self, bucket: str, key: str):
        if (bucket, key) not in self.objects:
            raise KeyError(key)
        return io.BytesIO(self.objects[(bucket, key)])

    def remove_object(self, bucket: str, key: str) -> None:
        del self.objects[(bucket, key)]

    def list_objects(self, bucket: str, *, prefix: str, recursive: bool):
        assert recursive is True
        return [
            SimpleNamespace(object_name=key)
            for object_bucket, key in sorted(self.objects)
            if object_bucket == bucket and key.startswith(prefix)
        ]


def _storage_env() -> dict[str, str]:
    return {
        "MINIO_ACCESS_KEY": "never-emit-access",
        "MINIO_SECRET_KEY": "never-emit-secret",
        "V3_ARTIFACT_BUCKET": "test-bucket",
    }


def test_http_200_without_client_or_environment_is_still_no_go(monkeypatch) -> None:
    def missing_client():
        raise infrastructure.T3V2InfrastructureError("minio_client_unavailable")

    monkeypatch.setattr(infrastructure, "_load_minio_class", missing_client)
    report = infrastructure.storage_preflight(environ={}, opener=_http_200)
    assert report["status"] == "blocked"
    assert report["checks"]["api_listener"] is True
    assert report["checks"]["console_listener"] is True
    assert report["checks"]["client_import"] is False
    assert report["checks"]["environment_present"] is False


def test_storage_preflight_exercises_write_read_hash_and_cleanup(monkeypatch) -> None:
    monkeypatch.setattr(infrastructure, "_load_minio_class", lambda: object)
    client = FakeMinio()
    report = infrastructure.storage_preflight(
        environ=_storage_env(), client=client, opener=_http_200
    )
    assert report["status"] == "ready"
    assert all(report["checks"].values())
    assert client.objects == {}
    serialized = repr(report)
    assert "never-emit-access" not in serialized
    assert "never-emit-secret" not in serialized


def _candidate_tree(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    root = tmp_path / "candidate"
    root.mkdir()
    (root / "candidate.json").write_bytes(b'{"candidate":true}\n')
    (root / "bundle").mkdir()
    (root / "bundle" / "model.txt").write_bytes(b"model-bytes\n")
    declared = {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.is_file()
    }
    return root, declared


def test_candidate_upload_requires_remote_exact_set_size_and_hash(tmp_path) -> None:
    root, declared = _candidate_tree(tmp_path)
    client = FakeMinio()
    report = infrastructure.upload_exact_candidate(
        client,
        bucket="bucket",
        prefix="t3-v2/candidate",
        root=root,
        declared_sha256=declared,
    )
    assert report["exact_set"] is True
    assert report["read_back_verified"] is True
    assert report["object_count"] == 2

    client.objects[("bucket", "t3-v2/candidate/candidate.json")] = b"tampered"
    with pytest.raises(infrastructure.T3V2InfrastructureError, match="size_mismatch"):
        infrastructure.attest_remote_exact_set(
            client,
            bucket="bucket",
            prefix="t3-v2/candidate",
            declared={
                name: {"sha256": digest, "size": (root / name).stat().st_size}
                for name, digest in declared.items()
            },
        )


def test_candidate_upload_rejects_undeclared_and_symlink(tmp_path) -> None:
    root, declared = _candidate_tree(tmp_path)
    (root / "extra.txt").write_text("extra", encoding="utf-8")
    with pytest.raises(infrastructure.T3V2InfrastructureError, match="exact_set"):
        infrastructure.upload_exact_candidate(
            FakeMinio(), bucket="bucket", prefix="candidate", root=root,
            declared_sha256=declared,
        )
    (root / "extra.txt").unlink()
    (root / "bundle" / "model.txt").unlink()
    (root / "bundle" / "model.txt").symlink_to(root / "candidate.json")
    with pytest.raises(infrastructure.T3V2InfrastructureError, match="non_regular"):
        infrastructure.upload_exact_candidate(
            FakeMinio(), bucket="bucket", prefix="candidate", root=root,
            declared_sha256=declared,
        )


class _Connection:
    def __init__(self) -> None:
        self.rolled_back = False
        self.closed = False

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


class FakeRegistry:
    def __init__(self, *, configured: bool = True, existing=None, aliases=None) -> None:
        self.configured = configured
        self.existing = existing
        self.aliases = list(aliases or [])
        self.conn = _Connection()

    def load_registry_db_config(self):
        return object() if self.configured else None

    def connect(self, _config):
        return self.conn

    def apply_migrations(self, _conn):
        return []

    def line_denominator(self, _conn, _line):
        return [{
            "batch_id": "b1", "candidate_id": "c1", "ordinal": 1,
            "p_value": 0.2, "fdr_reject": False, "verdict": "fail",
            "family_size": 1,
        }]

    def fetch_external_portfolio_reservation(self, _conn, **_kwargs):
        return self.existing

    def fetch_external_portfolio_reservations_by_base_lineage(self, _conn, **_kwargs):
        return self.aliases

    def next_external_portfolio_serial(self, _conn):
        return 1

    def insert_external_portfolio_reservation(self, _conn, _row):
        return None


IDENTITY = infrastructure.RegistryIdentity(
    research_line="extpf::trial29::prospective-t3-v2",
    lineage="trial29::prospective-t3-v2/v1",
    base_research_lineage="trial29::prospective-t3-v2",
)


def test_registry_preflight_is_redacted_and_ready() -> None:
    adapter = FakeRegistry()
    report = infrastructure.registry_preflight(adapter, identity=IDENTITY)
    assert report["status"] == "ready"
    assert all(report["checks"].values())
    assert report["connection_details_redacted"] is True
    assert adapter.conn.rolled_back is True
    assert adapter.conn.closed is True


def test_registry_preflight_blocks_missing_config_null_and_conflict() -> None:
    missing = infrastructure.registry_preflight(
        FakeRegistry(configured=False), identity=IDENTITY
    )
    assert missing["status"] == "blocked"
    assert missing["error_code"] == "registry_environment_incomplete"

    null_prior = {key: "x" for key in (
        "reservation_id", "serial", "candidate_seal_sha256",
        "window_rule_sha256", "base_research_lineage", "judge_api",
        "judge_schema", "judge_commit", "prior_exact_set",
        "prior_exact_set_sha256", "status",
    )}
    null_prior["judge_commit"] = None
    report = infrastructure.registry_preflight(
        FakeRegistry(existing=null_prior), identity=IDENTITY
    )
    assert report["error_code"] == "registry_null_prior"

    conflict = {"lineage": "other", "base_research_lineage": IDENTITY.base_research_lineage}
    report = infrastructure.registry_preflight(
        FakeRegistry(aliases=[conflict]), identity=IDENTITY
    )
    assert report["error_code"] == "registry_family_conflict"
