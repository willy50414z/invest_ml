"""Publish a committed, generation-addressed export of gitignored run evidence."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Iterator

from invest_ml.train.holdout_audit import (
    RUN_EVIDENCE_EXPORT_PATH,
    RUN_EVIDENCE_GENERATION_RE,
    RUN_EVIDENCE_ROOT,
    RUN_EVIDENCE_SCHEMA,
    RUN_EVIDENCE_SHA256_SCOPE,
    RUN_EVIDENCE_STAGING_ROOT,
    _declarations_from_payload,
    _json_loads_strict,
    _load_run_evidence_export,
    _ordinary_file_without_symlinks,
    _path_face,
    _sha256_file,
    _valid_run_logical_path,
    _validated_holdout,
    audit_payload_sha256,
    derive_report_source,
    run_evidence_generation_id,
)

EXPECTED_HOLDOUT = ("2024-04-01", "2026-07-27")
REPO_ROOT = Path(__file__).resolve().parents[2]
COPY_LIMIT_BYTES = 256 * 1024


class RunEvidenceExportError(RuntimeError):
    """Raised when the export cannot be built or published safely."""


@dataclass(frozen=True)
class _SourceSnapshot:
    """One stable private copy and the live metadata captured with it."""

    logical: str
    path: Path
    source_path: Path
    sha256: str
    size: int
    recorded_mtime: float
    source_signature: tuple[int, int, int, int, int, int]


def _fsync_file(path: Path) -> None:
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@contextmanager
def _exclusive_lock(repo_root: Path) -> Iterator[None]:
    staging_root = repo_root / RUN_EVIDENCE_STAGING_ROOT
    staging_root.mkdir(parents=True, exist_ok=True)
    lock_path = staging_root / ".lock"
    with lock_path.open("a+b") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield


def _enumerate_sources(repo_root: Path) -> list[Path]:
    runs_root = repo_root / "runs"
    if not runs_root.is_dir() or runs_root.is_symlink():
        raise RunEvidenceExportError("runs/ is missing, not a directory, or a symlink")
    paths: list[Path] = []
    for path in runs_root.rglob("*"):
        if path.is_dir() and not path.is_symlink():
            continue
        if not _ordinary_file_without_symlinks(path, runs_root):
            raise RunEvidenceExportError(f"run evidence is not an ordinary non-symlink file: {path}")
        logical = path.relative_to(repo_root).as_posix()
        if not _valid_run_logical_path(logical):
            raise RunEvidenceExportError(f"run evidence path is not canonical POSIX: {logical}")
        paths.append(path)
    return sorted(paths, key=lambda path: path.relative_to(repo_root).as_posix())


def _source_signature(path: Path) -> tuple[int, int, int, int, int, int]:
    """Return metadata that changes when a producer replaces or rewrites a file."""
    stat_result = path.stat()
    return (
        stat_result.st_dev,
        stat_result.st_ino,
        stat_result.st_mode,
        stat_result.st_size,
        stat_result.st_mtime_ns,
        stat_result.st_ctime_ns,
    )


def _snapshot_sources(repo_root: Path, snapshot_root: Path) -> list[_SourceSnapshot]:
    """Copy every source once and reject concurrent producer mutations.

    All later hashing, declaration parsing, derivation, and publication reads
    these private copies.  Comparing both content and source metadata before
    and after each copy prevents a successful mixed-generation export.
    """
    source_paths = _enumerate_sources(repo_root)
    snapshots: list[_SourceSnapshot] = []
    for source in source_paths:
        logical = source.relative_to(repo_root).as_posix()
        try:
            signature_before = _source_signature(source)
            target = snapshot_root.joinpath(*logical.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            _fsync_file(target)
            snapshot_sha256 = _sha256_file(target)
            live_sha256 = _sha256_file(source)
            signature_after = _source_signature(source)
        except OSError as exc:
            raise RunEvidenceExportError(
                f"run evidence changed or became unreadable while snapshotting: {logical}"
            ) from exc
        if (
            signature_before != signature_after
            or snapshot_sha256 != live_sha256
            or target.stat().st_size != signature_before[3]
        ):
            raise RunEvidenceExportError(
                f"run evidence changed while snapshotting: {logical}"
            )
        snapshots.append(
            _SourceSnapshot(
                logical=logical,
                path=target,
                source_path=source,
                sha256=snapshot_sha256,
                size=signature_before[3],
                recorded_mtime=signature_after[4] / 1_000_000_000,
                source_signature=signature_after,
            )
        )

    # Detect additions, removals, replacements, or later rewrites before the
    # captured set becomes the immutable input to the export builder.
    current_paths = _enumerate_sources(repo_root)
    if [path.relative_to(repo_root).as_posix() for path in current_paths] != [
        snapshot.logical for snapshot in snapshots
    ]:
        raise RunEvidenceExportError("run evidence set changed while snapshotting")
    for snapshot in snapshots:
        try:
            if _source_signature(snapshot.source_path) != snapshot.source_signature:
                raise RunEvidenceExportError(
                    f"run evidence changed while snapshotting: {snapshot.logical}"
                )
        except OSError as exc:
            raise RunEvidenceExportError(
                f"run evidence changed or became unreadable while snapshotting: {snapshot.logical}"
            ) from exc
    return snapshots


def _source_declarations(path: Path) -> tuple[list[dict[str, Any]], bool]:
    if path.suffix.lower() != ".json":
        return [], False
    try:
        payload = _json_loads_strict(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return [], False
    return _declarations_from_payload(payload)


def _resolve_commit_index(
    repo_root: Path,
    declarations: set[tuple[str, str]],
) -> tuple[list[dict[str, Any]], dict[tuple[str, str], dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    mapping: dict[tuple[str, str], dict[str, Any]] = {}
    for repo, head_sha in sorted(declarations):
        if repo == "invest_ml":
            result = subprocess.run(
                ["git", "-C", str(repo_root), "show", "-s", "--format=%ct", head_sha],
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode != 0 or not result.stdout.strip().isdigit():
                raise RunEvidenceExportError(f"declared invest_ml commit is unavailable: {head_sha}")
            detail = {"committer_epoch": int(result.stdout.strip())}
        else:
            detail = {"status": "unresolvable_external_repo"}
        rows.append({"repo": repo, "head_sha": head_sha, **detail})
        mapping[(repo, head_sha)] = detail
    return rows, mapping


def _build_payload_from_snapshots(
    repo_root: Path,
    snapshots: list[_SourceSnapshot],
    expected_holdout: tuple[str, str] = EXPECTED_HOLDOUT,
) -> dict[str, Any]:
    """Build the deterministic index solely from stable private snapshots."""
    holdout = _validated_holdout(expected_holdout)
    rows: list[dict[str, Any]] = []
    declaration_keys: set[tuple[str, str]] = set()
    for snapshot in snapshots:
        declarations, declaration_invalid = _source_declarations(snapshot.path)
        for item in declarations:
            declaration_keys.add((item["name"], item["head_sha"]))
        storage = (
            "derived"
            if snapshot.path.suffix.lower() == ".zip" or snapshot.size > COPY_LIMIT_BYTES
            else "copy"
        )
        rows.append(
            {
                "path": snapshot.logical,
                "face": _path_face(snapshot.logical),
                "sha256": snapshot.sha256,
                "size": snapshot.size,
                "recorded_mtime": snapshot.recorded_mtime,
                "storage": storage,
                "declarations": declarations,
                "declaration_invalid": declaration_invalid,
            }
        )
    commit_rows, commit_map = _resolve_commit_index(repo_root, declaration_keys)
    snapshot_by_logical = {snapshot.logical: snapshot for snapshot in snapshots}
    for row in rows:
        if row["storage"] == "derived":
            row["derived"] = derive_report_source(
                repo_root,
                row["path"],
                snapshot_by_logical[row["path"]].path,
                holdout,
                recorded_mtime=row["recorded_mtime"],
                commit_index=commit_map,
            )
    payload: dict[str, Any] = {
        "schema": RUN_EVIDENCE_SCHEMA,
        "sha256_scope": RUN_EVIDENCE_SHA256_SCOPE,
        "expected_holdout": list(expected_holdout),
        "logical_sources": rows,
        "commit_index": commit_rows,
    }
    payload["generation_id"] = run_evidence_generation_id(payload)
    payload["sha256"] = audit_payload_sha256(payload)
    return payload


def build_payload(
    repo_root: Path,
    expected_holdout: tuple[str, str] = EXPECTED_HOLDOUT,
) -> tuple[dict[str, Any], list[Path]]:
    """Build a coherent payload without publishing its temporary snapshots."""
    with tempfile.TemporaryDirectory(prefix="invest-ml-run-evidence-build-") as temp:
        snapshots = _snapshot_sources(repo_root, Path(temp))
        payload = _build_payload_from_snapshots(repo_root, snapshots, expected_holdout)
    return payload, [snapshot.source_path for snapshot in snapshots]


def _verify_generation(
    generation_root: Path,
    payload: dict[str, Any],
) -> None:
    expected = {
        row["path"]: row
        for row in payload["logical_sources"]
        if row["storage"] == "copy"
    }
    actual: set[str] = set()
    for path in generation_root.rglob("*"):
        if path.is_dir() and not path.is_symlink():
            continue
        if not _ordinary_file_without_symlinks(path, generation_root):
            raise RunEvidenceExportError(f"generation contains a non-regular path: {path}")
        logical = path.relative_to(generation_root).as_posix()
        actual.add(logical)
        row = expected.get(logical)
        if row is None or _sha256_file(path) != row["sha256"] or path.stat().st_size != row["size"]:
            raise RunEvidenceExportError(f"generation file mismatch: {logical}")
    if actual != set(expected):
        raise RunEvidenceExportError("generation copy set is not exact")


def _write_index_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
        _fsync_directory(path.parent)
    finally:
        temp.unlink(missing_ok=True)


def apply_export(repo_root: Path, expected_holdout: tuple[str, str]) -> dict[str, Any]:
    """Atomically publish one immutable generation, then its index; never run GC."""
    with _exclusive_lock(repo_root):
        staging_root = repo_root / RUN_EVIDENCE_STAGING_ROOT
        snapshot_stage = Path(tempfile.mkdtemp(prefix="snapshot-", dir=staging_root))
        stage: Path | None = None
        try:
            snapshots = _snapshot_sources(repo_root, snapshot_stage)
            payload = _build_payload_from_snapshots(repo_root, snapshots, expected_holdout)
            generation_id = payload["generation_id"]
            destination_parent = repo_root / RUN_EVIDENCE_ROOT
            destination_parent.mkdir(parents=True, exist_ok=True)
            _fsync_directory(destination_parent)
            _fsync_directory(destination_parent.parent)
            destination = destination_parent / generation_id
            stage = Path(tempfile.mkdtemp(prefix="publish-", dir=staging_root))
            source_by_logical = {snapshot.logical: snapshot.path for snapshot in snapshots}
            for row in payload["logical_sources"]:
                if row["storage"] != "copy":
                    continue
                target = stage.joinpath(*row["path"].split("/"))
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source_by_logical[row["path"]], target)
                _fsync_file(target)
            for directory in sorted(
                (path for path in stage.rglob("*") if path.is_dir()),
                key=lambda path: len(path.parts),
                reverse=True,
            ):
                _fsync_directory(directory)
            _fsync_directory(stage)
            _fsync_directory(staging_root)
            _verify_generation(stage, payload)
            if destination.exists():
                if destination.is_symlink() or not destination.is_dir():
                    raise RunEvidenceExportError(
                        f"refusing non-directory generation destination: {destination}"
                    )
                _verify_generation(destination, payload)
                shutil.rmtree(stage)
                stage = None
            else:
                os.replace(stage, destination)
                stage = None
                _fsync_directory(staging_root)
                _fsync_directory(destination_parent)
            _write_index_atomic(repo_root / RUN_EVIDENCE_EXPORT_PATH, payload)
        finally:
            if stage is not None and stage.exists():
                shutil.rmtree(stage)
            if snapshot_stage.exists():
                shutil.rmtree(snapshot_stage)
    return payload


def check_export(repo_root: Path, expected_holdout: tuple[str, str]) -> tuple[bool, str]:
    payload, error = _load_run_evidence_export(repo_root, expected_holdout)
    if payload is None:
        return False, error or "export_invalid"
    active = payload["generation_id"]
    generation_root = repo_root / RUN_EVIDENCE_ROOT
    extras = [
        path.name
        for path in generation_root.iterdir()
        if path.name != active
    ] if generation_root.is_dir() else []
    staging_root = repo_root / RUN_EVIDENCE_STAGING_ROOT
    staging = [path.name for path in staging_root.iterdir() if path.name != ".lock"] if staging_root.is_dir() else []
    if extras or staging:
        return False, "stale generations or staging entries exist; run --gc"
    return True, "ok"


def gc_export(repo_root: Path, expected_holdout: tuple[str, str]) -> None:
    """Delete only non-active immutable generations while holding the writer lock."""
    with _exclusive_lock(repo_root):
        # Re-read after acquiring the lock; a pre-lock active id is not trustworthy.
        payload, error = _load_run_evidence_export(repo_root, expected_holdout)
        if payload is None:
            raise RunEvidenceExportError(error or "cannot load active export")
        active = payload["generation_id"]
        root = repo_root / RUN_EVIDENCE_ROOT
        for path in root.iterdir():
            if path.name == active:
                continue
            if path.is_symlink() or not path.is_dir() or RUN_EVIDENCE_GENERATION_RE.fullmatch(path.name) is None:
                raise RunEvidenceExportError(f"refusing unexpected generation path: {path}")
            shutil.rmtree(path)
        staging_root = repo_root / RUN_EVIDENCE_STAGING_ROOT
        for path in staging_root.iterdir():
            if path.name == ".lock":
                continue
            if path.is_symlink() or not path.is_dir():
                raise RunEvidenceExportError(f"refusing unexpected staging path: {path}")
            shutil.rmtree(path)
        _fsync_directory(root)
        _fsync_directory(staging_root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--gc", action="store_true")
    parser.add_argument("--repo-root", default=str(REPO_ROOT))
    parser.add_argument("--expected-holdout", nargs=2, default=EXPECTED_HOLDOUT)
    args = parser.parse_args(argv)
    root = Path(args.repo_root).resolve()
    expected = tuple(args.expected_holdout)
    try:
        if args.apply:
            payload = apply_export(root, expected)
            print(json.dumps({"ok": True, "generation_id": payload["generation_id"]}, sort_keys=True))
            return 0
        if args.gc:
            gc_export(root, expected)
            print(json.dumps({"ok": True, "gc": "complete"}, sort_keys=True))
            return 0
        ok, reason = check_export(root, expected)
        print(json.dumps({"ok": ok, "reason": reason}, sort_keys=True))
        return 0 if ok else 1
    except Exception as exc:
        print(f"run evidence export failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
