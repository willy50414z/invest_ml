"""Fail-closed storage and registry preparation for prospective T3-v2.

The module deliberately keeps secrets out of return values and exceptions.
Network clients and the registry adapter are injectable so the contract can be
tested without external services.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import importlib
import io
import os
from pathlib import Path
import tempfile
from typing import Any, Callable, Iterable, Mapping
from urllib.request import Request, urlopen
import uuid

from invest_ml.train.financial_bundle import sha256_file


STORAGE_REPORT_SCHEMA = "invest_ml.t3_v2_storage_preflight/v1"
REGISTRY_REPORT_SCHEMA = "invest_ml.t3_v2_registry_preflight/v1"
REMOTE_ATTESTATION_SCHEMA = "invest_ml.t3_v2_remote_attestation/v1"
DEFAULT_BUCKET = "invest-lab-artifacts"
REQUIRED_STORAGE_ENV = ("MINIO_ACCESS_KEY", "MINIO_SECRET_KEY")


class T3V2InfrastructureError(RuntimeError):
    """Infrastructure cannot prove durable, conflict-free preparation."""


def _redacted_error(code: str) -> T3V2InfrastructureError:
    return T3V2InfrastructureError(code)


def _http_ok(url: str, *, opener: Callable[..., Any] = urlopen) -> bool:
    try:
        response = opener(Request(url, method="GET"), timeout=3)
        try:
            status = int(getattr(response, "status", response.getcode()))
            return 200 <= status < 400
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()
    except Exception:
        return False


def _load_minio_class() -> Any:
    try:
        module = importlib.import_module("minio")
        return module.Minio
    except Exception as exc:
        raise _redacted_error("minio_client_unavailable") from exc


def build_minio_client(environ: Mapping[str, str] = os.environ) -> tuple[Any, str]:
    """Build a MinIO client without returning or logging credential values."""
    missing = [name for name in REQUIRED_STORAGE_ENV if not environ.get(name)]
    if missing:
        raise _redacted_error("storage_environment_incomplete")
    endpoint = environ.get("MINIO_ENDPOINT", "localhost:9090")
    bucket = environ.get("V3_ARTIFACT_BUCKET", DEFAULT_BUCKET)
    cls = _load_minio_class()
    try:
        return cls(
            endpoint,
            access_key=environ["MINIO_ACCESS_KEY"],
            secret_key=environ["MINIO_SECRET_KEY"],
            secure=environ.get("MINIO_SECURE") == "1",
        ), bucket
    except Exception as exc:
        raise _redacted_error("minio_client_construction_failed") from exc


def _read_remote(response: Any) -> bytes:
    try:
        return response.read()
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            close()
        release = getattr(response, "release_conn", None)
        if callable(release):
            release()


def storage_preflight(
    *,
    environ: Mapping[str, str] = os.environ,
    client: Any | None = None,
    bucket: str | None = None,
    opener: Callable[..., Any] = urlopen,
) -> dict[str, Any]:
    """Exercise listener, SDK, bucket, write, stat, read and cleanup paths."""
    checks: dict[str, bool] = {
        "api_listener": _http_ok(
            environ.get("MINIO_HEALTH_URL", "http://127.0.0.1:9090/minio/health/live"),
            opener=opener,
        ),
        "console_listener": _http_ok(
            environ.get("MINIO_CONSOLE_URL", "http://127.0.0.1:9091"), opener=opener
        ),
        "client_import": False,
        "environment_present": all(environ.get(name) for name in REQUIRED_STORAGE_ENV),
        "bucket_access": False,
        "put": False,
        "stat": False,
        "read_back_sha256": False,
        "cleanup": False,
    }
    error_code: str | None = None
    try:
        if client is None:
            client, configured_bucket = build_minio_client(environ)
            checks["client_import"] = True
            bucket = bucket or configured_bucket
        else:
            # An injected client proves the call boundary used by production;
            # env presence remains an independent mandatory gate.
            _load_minio_class()
            checks["client_import"] = True
            bucket = bucket or environ.get("V3_ARTIFACT_BUCKET", DEFAULT_BUCKET)
        if not checks["environment_present"]:
            raise _redacted_error("storage_environment_incomplete")
        assert bucket is not None
        checks["bucket_access"] = bool(client.bucket_exists(bucket))
        if not checks["bucket_access"]:
            raise _redacted_error("storage_bucket_unavailable")
        payload = b"invest_ml prospective t3-v2 disposable storage preflight\n"
        expected_sha = hashlib.sha256(payload).hexdigest()
        object_name = f"preflight/t3-v2-{uuid.uuid4().hex}.bin"
        with tempfile.NamedTemporaryFile(prefix="t3-v2-preflight-", delete=False) as handle:
            handle.write(payload)
            local_path = Path(handle.name)
        try:
            client.fput_object(bucket, object_name, str(local_path))
            checks["put"] = True
            stat = client.stat_object(bucket, object_name)
            checks["stat"] = int(stat.size) == len(payload)
            downloaded = _read_remote(client.get_object(bucket, object_name))
            checks["read_back_sha256"] = hashlib.sha256(downloaded).hexdigest() == expected_sha
            client.remove_object(bucket, object_name)
            try:
                client.stat_object(bucket, object_name)
            except Exception:
                checks["cleanup"] = True
        finally:
            local_path.unlink(missing_ok=True)
    except T3V2InfrastructureError as exc:
        error_code = str(exc)
    except Exception:
        error_code = "storage_io_failed"
    ready = all(checks.values())
    if not ready and error_code is None:
        error_code = "storage_preflight_incomplete"
    return {
        "schema": STORAGE_REPORT_SCHEMA,
        "status": "ready" if ready else "blocked",
        "checks": checks,
        "error_code": error_code,
        "credentials_redacted": True,
        "prospective_outcome_accessed": False,
    }


def _safe_relative_files(root: Path, declared: Mapping[str, str]) -> dict[str, Path]:
    resolved = root.resolve()
    if root.is_symlink() or not root.is_dir() or not declared:
        raise _redacted_error("candidate_source_invalid")
    actual = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() or path.is_symlink()
    }
    if actual != set(declared):
        raise _redacted_error("candidate_file_exact_set_mismatch")
    result: dict[str, Path] = {}
    for name, expected in declared.items():
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise _redacted_error("candidate_path_escape")
        path = root / relative
        if path.is_symlink() or not path.is_file():
            raise _redacted_error("candidate_non_regular_file")
        try:
            path.resolve().relative_to(resolved)
        except ValueError as exc:
            raise _redacted_error("candidate_path_escape") from exc
        if sha256_file(path) != expected:
            raise _redacted_error("candidate_local_hash_mismatch")
        result[name] = path
    return result


def attest_remote_exact_set(
    client: Any,
    *,
    bucket: str,
    prefix: str,
    declared: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """List, stat and download every expected object below an exact prefix."""
    normalized = prefix.strip("/")
    expected_keys = {f"{normalized}/{name}" for name in declared}
    remote_keys = {
        item.object_name for item in client.list_objects(
            bucket, prefix=f"{normalized}/", recursive=True
        )
    }
    if remote_keys != expected_keys:
        raise _redacted_error("remote_object_exact_set_mismatch")
    objects: list[dict[str, Any]] = []
    for name in sorted(declared):
        expected = declared[name]
        key = f"{normalized}/{name}"
        stat = client.stat_object(bucket, key)
        payload = _read_remote(client.get_object(bucket, key))
        digest = hashlib.sha256(payload).hexdigest()
        if int(stat.size) != int(expected["size"]):
            raise _redacted_error("remote_object_size_mismatch")
        if digest != expected["sha256"]:
            raise _redacted_error("remote_object_hash_mismatch")
        objects.append({
            "path": name,
            "key": key,
            "size": int(stat.size),
            "sha256": digest,
        })
    return {
        "schema": REMOTE_ATTESTATION_SCHEMA,
        "bucket": bucket,
        "prefix": normalized,
        "object_count": len(objects),
        "objects": objects,
        "exact_set": True,
        "read_back_verified": True,
    }


def upload_exact_candidate(
    client: Any,
    *,
    bucket: str,
    prefix: str,
    root: Path,
    declared_sha256: Mapping[str, str],
) -> dict[str, Any]:
    """Upload a declared local tree and prove the remote bytes independently."""
    files = _safe_relative_files(root, declared_sha256)
    normalized = prefix.strip("/")
    declared: dict[str, dict[str, Any]] = {}
    for name in sorted(files):
        path = files[name]
        key = f"{normalized}/{name}"
        client.fput_object(bucket, key, str(path))
        declared[name] = {"sha256": declared_sha256[name], "size": path.stat().st_size}
    return attest_remote_exact_set(
        client, bucket=bucket, prefix=normalized, declared=declared
    )


@dataclass(frozen=True)
class RegistryIdentity:
    research_line: str
    lineage: str
    base_research_lineage: str


def registry_preflight(
    adapter: Any,
    *,
    identity: RegistryIdentity,
) -> dict[str, Any]:
    """Verify migrations, denominator integrity and reservation conflicts read-only."""
    checks = {
        "configuration_present": False,
        "connection": False,
        "migrations": False,
        "denominator_exact_set": False,
        "reservation_api": False,
        "no_null_or_conflicting_prior": False,
    }
    counts = {"denominator_rows": 0, "lineage_rows": 0, "base_lineage_rows": 0}
    error_code: str | None = None
    conn = None
    try:
        config = adapter.load_registry_db_config()
        checks["configuration_present"] = config is not None
        if config is None:
            raise _redacted_error("registry_environment_incomplete")
        conn = adapter.connect(config)
        checks["connection"] = True
        adapter.apply_migrations(conn)
        checks["migrations"] = True
        denominator = adapter.line_denominator(conn, identity.research_line)
        if not isinstance(denominator, list) or any(
            not isinstance(row, Mapping) or any(value is None for value in row.values())
            for row in denominator
        ):
            raise _redacted_error("registry_denominator_invalid")
        required_prior = {
            "batch_id", "candidate_id", "ordinal", "p_value",
            "fdr_reject", "verdict", "family_size",
        }
        if any(not required_prior <= set(row) for row in denominator):
            raise _redacted_error("registry_denominator_invalid")
        counts["denominator_rows"] = len(denominator)
        checks["denominator_exact_set"] = True
        existing = adapter.fetch_external_portfolio_reservation(
            conn, lineage=identity.lineage, for_update=False
        )
        aliases = adapter.fetch_external_portfolio_reservations_by_base_lineage(
            conn, base_research_lineage=identity.base_research_lineage,
            for_update=False,
        )
        counts["lineage_rows"] = int(existing is not None)
        counts["base_lineage_rows"] = len(aliases)
        checks["reservation_api"] = all(callable(getattr(adapter, name, None)) for name in (
            "fetch_external_portfolio_reservation",
            "fetch_external_portfolio_reservations_by_base_lineage",
            "next_external_portfolio_serial",
            "insert_external_portfolio_reservation",
        ))
        if existing is not None and any(existing.get(key) is None for key in (
            "reservation_id", "serial", "candidate_seal_sha256",
            "window_rule_sha256", "base_research_lineage", "judge_api",
            "judge_schema", "judge_commit", "prior_exact_set",
            "prior_exact_set_sha256", "status",
        )):
            raise _redacted_error("registry_null_prior")
        conflicts = [
            row for row in aliases
            if row.get("lineage") != identity.lineage
            or row.get("base_research_lineage") != identity.base_research_lineage
        ]
        if conflicts:
            raise _redacted_error("registry_family_conflict")
        checks["no_null_or_conflicting_prior"] = True
    except T3V2InfrastructureError as exc:
        error_code = str(exc)
    except Exception:
        error_code = "registry_preflight_failed"
    finally:
        if conn is not None:
            rollback = getattr(conn, "rollback", None)
            close = getattr(conn, "close", None)
            try:
                if callable(rollback):
                    rollback()
            finally:
                if callable(close):
                    close()
    ready = all(checks.values())
    return {
        "schema": REGISTRY_REPORT_SCHEMA,
        "status": "ready" if ready else "blocked",
        "checks": checks,
        "counts": counts,
        "error_code": None if ready else error_code or "registry_preflight_incomplete",
        "connection_details_redacted": True,
        "prospective_outcome_accessed": False,
    }


__all__ = [
    "DEFAULT_BUCKET", "RegistryIdentity", "T3V2InfrastructureError",
    "attest_remote_exact_set", "build_minio_client", "registry_preflight",
    "storage_preflight", "upload_exact_candidate",
]
