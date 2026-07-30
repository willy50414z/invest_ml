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
import sys
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


class ReproducibilityError(RuntimeError):
    """A verdict-grade run was requested but its inputs are not reproducible."""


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
) -> dict[str, Any] | None:
    """Persist manifest (+ model artifact) to the invest_lab MinIO bucket.

    Lazy-imports the invest_lab uploader (minio is not an invest_ml dependency),
    which is fail-open: returns None when V3_ARTIFACT_UPLOAD/creds are unset or
    under pytest.  Raises only if the uploader package itself is unavailable, so
    a requested upload never silently no-ops for the wrong reason.
    """
    try:
        from research_workflow_v3.artifact_uploader import upload_run_artifacts
    except ImportError as exc:  # minio / uploader not installed
        raise ReproducibilityError(
            "upload=True but the invest_lab artifact uploader is unavailable "
            f"({exc}); install invest-lab[langgraph] (provides minio) or set "
            "upload=False"
        ) from exc

    run_id = f"{manifest.signal_id or 'signal'}-{manifest.manifest_hash()[:12]}"
    with tempfile.TemporaryDirectory(prefix="invest_ml_adj_") as tmp:
        run_dir = Path(tmp)
        (run_dir / "adjudication_manifest.json").write_text(
            json.dumps(asdict(manifest), indent=2, sort_keys=True),
            encoding="utf-8",
        )
        if model_artifact_path is not None:
            src = Path(model_artifact_path)
            shutil.copy2(src, run_dir / src.name)
        result = upload_run_artifacts(run_dir, run_id)
    if result is None:
        print(
            "WARNING: upload=True but artifact storage is not configured "
            "(V3_ARTIFACT_UPLOAD/MINIO_* unset or under pytest) — manifest "
            "kept local only",
            file=sys.stderr,
        )
    return result
