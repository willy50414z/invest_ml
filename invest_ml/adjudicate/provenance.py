"""Reproducibility gate + provenance manifest for the verdict boundary.

A verdict (a p-value you will cite) is only valid if everything that produced it
can be reproduced.  So at the adjudication boundary we pin the four inputs —
invest_ml code, invest_lab code, the model artifact, the hold-out data — into a
manifest, and *enforce* clean git trees for a verdict-grade run.  A dirty tree
means the recorded SHA lies (uncommitted edits sit on top of it), so a verdict
in that state is refused; ``mode="dry"`` allows it but marks the result
non-reproducible and NOT eligible for the FDR ledger.

This lives on the ML side on purpose: invest_lab's ``adjudicate_external_signal``
stays a pure function that knows nothing about git or two repos.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


class ReproducibilityError(RuntimeError):
    """A verdict-grade run was requested but its inputs are not reproducible."""


class PhaseBoundaryError(RuntimeError):
    """A select-phase adjudication call touched the reserved hold-out."""


_VALID_PHASES = {"select", "holdout"}


def ranges_overlap(
    a: tuple[str, str] | list[str],
    b: tuple[str, str] | list[str],
) -> bool:
    """Return whether two inclusive date ranges overlap."""
    if len(a) != 2 or len(b) != 2:
        raise PhaseBoundaryError(f"date ranges must have exactly two bounds: {a!r}, {b!r}")
    a_start, a_end = pd.Timestamp(a[0]), pd.Timestamp(a[1])
    b_start, b_end = pd.Timestamp(b[0]), pd.Timestamp(b[1])
    if a_start > a_end or b_start > b_end:
        raise PhaseBoundaryError(f"date range start must be <= end: {a!r}, {b!r}")
    return a_start <= b_end and b_start <= a_end


def enforce_phase_boundary(
    *,
    phase: str | None,
    adjudicate_range: tuple[str, str],
    holdout_range: tuple[str, str] | None,
) -> None:
    """Fail closed when a select-phase pooled adjudication touches hold-out."""
    if phase is None:
        raise PhaseBoundaryError(
            "pooled adjudication requires phase='select' or phase='holdout' "
            "so select-time probes cannot silently touch the hold-out"
        )
    if phase not in _VALID_PHASES:
        raise PhaseBoundaryError(
            f"pooled adjudication phase must be 'select' or 'holdout', got {phase!r}"
        )
    if phase == "select":
        if holdout_range is None:
            raise PhaseBoundaryError(
                "select-phase pooled adjudication requires holdout_range so "
                "the reserved hold-out can be blocked"
            )
        if ranges_overlap(adjudicate_range, holdout_range):
            raise PhaseBoundaryError(
                "select-phase pooled adjudication cannot overlap the reserved "
                f"hold-out: adjudicate_range={adjudicate_range!r}, "
                f"holdout_range={holdout_range!r}"
            )


@dataclass(frozen=True)
class RepoState:
    name: str
    root: str
    head_sha: str
    branch: str
    dirty: bool


def _git(root: str | Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.strip()


def repo_root_for(path_inside: str | Path) -> Path:
    """Git top-level of the repo containing *path_inside* (file or dir)."""
    p = Path(path_inside)
    start = p.parent if p.is_file() else p
    return Path(_git(start, "rev-parse", "--show-toplevel"))


def repo_state(name: str, path_inside: str | Path) -> RepoState:
    """Snapshot a repo's head + dirty flag.

    ``dirty`` is True whenever ``git status --porcelain`` is non-empty, i.e.
    there are uncommitted or untracked (non-ignored) files — the exact
    condition under which a recorded HEAD SHA would misrepresent what ran.
    """
    root = repo_root_for(path_inside)
    head = _git(root, "rev-parse", "HEAD")
    try:
        branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    except subprocess.CalledProcessError:
        branch = ""
    porcelain = _git(root, "status", "--porcelain")
    return RepoState(
        name=name,
        root=str(root),
        head_sha=head,
        branch=branch,
        dirty=bool(porcelain.strip()),
    )


def gather_repo_states() -> list[RepoState]:
    """The two repos whose code produces a verdict: invest_ml + invest_lab."""
    import research_workflow_v3

    return [
        repo_state("invest_ml", __file__),
        repo_state("invest_lab", research_workflow_v3.__file__),
    ]


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _upload_source_dir(model_artifact_path: str | Path | None) -> Path | None:
    if model_artifact_path is None:
        return None
    src = Path(model_artifact_path)
    if src.is_symlink():
        raise ReproducibilityError(
            "upload=True refuses a symlink model_artifact_path"
        )
    if src.is_dir():
        return src
    if src.is_file():
        return src.parent
    raise ReproducibilityError(
        f"upload=True but model_artifact_path is not readable: {src}"
    )


def _copy_dir_contents(src_dir: Path, dst_dir: Path) -> None:
    for child in src_dir.rglob("*"):
        if child.is_symlink():
            raise ReproducibilityError(
                "upload=True refuses symlinks in the artifact tree"
            )
    for child in src_dir.iterdir():
        target = dst_dir / child.name
        if child.is_dir():
            shutil.copytree(child, target, dirs_exist_ok=True)
        elif child.is_file():
            shutil.copy2(child, target)


def _local_upload_objects(run_dir: Path, run_id: str) -> list[dict[str, Any]]:
    objects: list[dict[str, str]] = []
    for path in sorted(
        p
        for p in run_dir.rglob("*")
        if p.is_file() and p.name != "artifact_upload.json"
    ):
        rel = path.relative_to(run_dir).as_posix()
        objects.append(
            {
                "path": rel,
                "key": f"{run_id}/{rel}",
                "sha256": sha256_file(path),
                "size": path.stat().st_size,
            }
        )
    return objects


def hash_holdout(
    df: pd.DataFrame, adjudicate_range: tuple[str, str]
) -> dict[str, Any]:
    """Fingerprint the exact bars that will be adjudicated.

    Slices with invest_lab's ``slice_segment`` (same bars the verdict uses) and
    hashes the timestamps + close series, so a changed data source or range is
    detectable from the manifest alone.
    """
    from research_workflow_v3.engine.segments import slice_segment

    seg = slice_segment(df, adjudicate_range[0], adjudicate_range[1])
    h = hashlib.sha256()
    h.update(np.asarray(seg.index.astype("int64")).tobytes())
    h.update(seg["close"].to_numpy(dtype="float64").tobytes())
    return {
        "sha256": h.hexdigest(),
        "n_bars": int(len(seg)),
        "range": list(adjudicate_range),
    }


def hash_holdout_pooled(
    frames: dict[str, pd.DataFrame], adjudicate_range: tuple[str, str]
) -> dict[str, Any]:
    """Fingerprint the exact bars of a whole basket (pooled adjudication).

    Hashes each symbol's holdout timestamps + close, symbol-sorted so the digest
    is order-independent — a changed name, source, or range is detectable from
    the manifest alone, same as :func:`hash_holdout` for a single symbol.
    """
    from research_workflow_v3.engine.segments import slice_segment

    h = hashlib.sha256()
    per_symbol: dict[str, int] = {}
    total = 0
    for sym in sorted(frames):
        seg = slice_segment(frames[sym], adjudicate_range[0], adjudicate_range[1])
        h.update(sym.encode("utf-8"))
        h.update(np.asarray(seg.index.astype("int64")).tobytes())
        h.update(seg["close"].to_numpy(dtype="float64").tobytes())
        per_symbol[sym] = int(len(seg))
        total += int(len(seg))
    return {
        "sha256": h.hexdigest(),
        "n_bars": total,
        "n_symbols": len(frames),
        "symbols": sorted(frames),
        "per_symbol_bars": per_symbol,
        "range": list(adjudicate_range),
    }


@dataclass(frozen=True)
class AdjudicationManifest:
    signal_id: str
    mode: str  # "verdict" | "dry"
    reproducible: bool  # all repos clean AND model artifact hashed
    fdr_eligible: bool  # == reproducible; only these may spend FDR alpha
    repos: list[dict[str, Any]]
    model: dict[str, Any]  # {class, artifact_path, sha256|None}
    data: dict[str, Any]  # hash_holdout output
    params: dict[str, Any]  # horizon, direction, seed, b, fee_rate, exit-managed
    storage: dict[str, Any] | None  # MinIO refs, or None when not uploaded
    created_at: str

    def manifest_hash(self) -> str:
        """Content hash of the pinned inputs (excludes storage/created_at)."""
        core = {
            "signal_id": self.signal_id,
            "repos": self.repos,
            "model": self.model,
            "data": self.data,
            "params": self.params,
        }
        blob = json.dumps(core, sort_keys=True).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()


def enforce_gate(states: list[RepoState], mode: str) -> None:
    """Refuse a verdict-grade run when any producing repo is dirty."""
    if mode not in ("verdict", "dry"):
        raise ValueError(f"mode must be 'verdict' or 'dry', got {mode!r}")
    dirty = [s.name for s in states if s.dirty]
    if mode == "verdict" and dirty:
        raise ReproducibilityError(
            f"verdict-grade adjudication requires clean git trees, but "
            f"{dirty} have uncommitted changes — the recorded SHA would not "
            f"reflect what ran.  Commit the code first, or pass mode='dry' "
            f"for a provisional (non-reproducible, non-FDR) run."
        )


def build_manifest(
    *,
    signal_id: str,
    mode: str,
    states: list[RepoState],
    model_class: str | None,
    model_artifact_path: str | Path | None,
    adjudicate_range: tuple[str, str],
    params: dict[str, Any],
    df: pd.DataFrame | None = None,
    data_override: dict[str, Any] | None = None,
) -> AdjudicationManifest:
    """Assemble the provenance manifest and decide FDR eligibility.

    In ``verdict`` mode a model artifact path is required (a verdict must pin a
    frozen model to hash); ``dry`` mode may omit it.

    Supply ``df`` for a single-symbol verdict (hashed via :func:`hash_holdout`)
    or ``data_override`` for a pooled basket verdict (precomputed by
    :func:`hash_holdout_pooled`); exactly one must be given.
    """
    if (df is None) == (data_override is None):
        raise ValueError("build_manifest needs exactly one of df / data_override")
    model_sha = None
    if model_artifact_path is not None:
        model_sha = sha256_file(model_artifact_path)
    elif mode == "verdict":
        raise ReproducibilityError(
            "verdict-grade adjudication requires model_artifact_path so the "
            "frozen model can be hashed into the manifest; a live in-memory "
            "model is not reproducible.  Freeze the finalist first, or use "
            "mode='dry'."
        )

    repos_clean = all(not s.dirty for s in states)
    reproducible = mode == "verdict" and repos_clean and model_sha is not None

    return AdjudicationManifest(
        signal_id=signal_id,
        mode=mode,
        reproducible=reproducible,
        fdr_eligible=reproducible,
        repos=[asdict(s) for s in states],
        model={
            "class": model_class,
            "artifact_path": (
                str(model_artifact_path) if model_artifact_path else None
            ),
            "sha256": model_sha,
        },
        data=data_override if data_override is not None else hash_holdout(df, adjudicate_range),
        params=params,
        storage=None,
        created_at=datetime.now(timezone.utc).isoformat(),
    )


def upload_manifest(
    manifest: AdjudicationManifest,
    model_artifact_path: str | Path | None,
    *,
    client: Any = None,
) -> dict[str, Any] | None:
    """Persist manifest (+ model artifact) to the invest_lab MinIO bucket.

    Lazy-imports the invest_lab uploader (minio is not an invest_ml dependency).
    The uploader itself is fail-open, but a caller that asks this repo to upload
    a verdict-grade artifact needs hard evidence that the bytes left the local
    ignored artifact directory.  So ``None`` or an incomplete upload report is
    promoted to :class:`ReproducibilityError`.
    """
    try:
        from research_workflow_v3.artifact_uploader import (
            _make_client,
            load_uploader_config,
            upload_run_artifacts,
        )
    except ImportError as exc:  # minio / uploader not installed
        raise ReproducibilityError(
            "upload=True but the invest_lab artifact uploader is unavailable "
            f"({exc}); install invest-ml[storage] or set "
            "upload=False"
        ) from exc

    if client is None:
        config = load_uploader_config()
        if config is not None:
            client = _make_client(config)

    run_id = f"{manifest.signal_id or 'signal'}-{manifest.manifest_hash()[:12]}"
    src_dir = _upload_source_dir(model_artifact_path)
    with tempfile.TemporaryDirectory(prefix="invest_ml_adj_") as tmp:
        run_dir = Path(tmp)
        if src_dir is not None:
            _copy_dir_contents(src_dir, run_dir)
        (run_dir / "adjudication_manifest.json").write_text(
            json.dumps(asdict(manifest), indent=2, sort_keys=True),
            encoding="utf-8",
        )
        objects = _local_upload_objects(run_dir, run_id)
        result = upload_run_artifacts(run_dir, run_id, client=client)
    if result is None:
        raise ReproducibilityError(
            "upload=True but artifact storage is not configured or did not "
            "succeed (V3_ARTIFACT_UPLOAD/MINIO_* may be unset, pytest upload "
            "guard may be active, or the uploader failed). Configure artifact "
            "storage and rerun so AdjudicationManifest.storage contains "
            "per-file path/key/sha256 evidence before booking."
        )
    if not isinstance(result, dict) or not isinstance(result.get("objects"), list):
        raise ReproducibilityError(
            f"upload=True returned an invalid artifact upload manifest: {result!r}"
        )
    uploaded_keys = set(result["objects"])
    expected_keys = {obj["key"] for obj in objects}
    missing = sorted(expected_keys - uploaded_keys)
    if missing:
        raise ReproducibilityError(
            "upload=True returned an incomplete artifact upload manifest; "
            f"missing uploaded keys: {missing}"
        )
    if client is None:
        raise ReproducibilityError(
            "upload=True cannot attest remote bytes without a storage client"
        )
    from invest_ml.train.t3_v2_infrastructure import attest_remote_exact_set

    upload_manifest_payload = json.dumps(
        result, ensure_ascii=False, indent=2
    ).encode("utf-8")
    expected_remote = {
        obj["path"]: {"sha256": obj["sha256"], "size": obj["size"]}
        for obj in objects
    }
    expected_remote["artifact_upload.json"] = {
        "sha256": hashlib.sha256(upload_manifest_payload).hexdigest(),
        "size": len(upload_manifest_payload),
    }
    try:
        remote_attestation = attest_remote_exact_set(
            client,
            bucket=result["bucket"],
            prefix=result["prefix"],
            declared=expected_remote,
        )
    except Exception as exc:
        raise ReproducibilityError(
            "upload=True remote exact-set/read-back attestation failed"
        ) from exc
    return {
        "bucket": result.get("bucket"),
        "prefix": result.get("prefix"),
        "s3_uri": result.get("s3_uri"),
        "console_url": result.get("console_url"),
        "object_count": len(objects),
        "objects": objects,
        "uploaded_at": result.get("uploaded_at"),
        "remote_attestation": remote_attestation,
        "raw_upload_manifest": result,
    }
