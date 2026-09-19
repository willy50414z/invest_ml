"""Durable, replayable candidate bundle for a passing financial screen."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np
import pandas as pd

from invest_ml.train.financial_screen import SEEDS, TRIAL_ID

BUNDLE_RELATIVE = Path("notes/mvp-artifacts/financial-levels-trial28")
MANIFEST_SCHEMA = "invest_ml.financial_candidate_bundle/v1"


class FinancialBundleError(RuntimeError):
    """A candidate cannot be frozen and replayed byte-for-byte."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def json_sha256(value: Any) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _write_json(path: Path, value: Any) -> None:
    with path.open("x", encoding="utf-8", newline="") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())


def _save_model(model: Any, path: Path) -> None:
    booster = getattr(model, "booster_", None)
    if booster is None or not hasattr(booster, "save_model"):
        raise FinancialBundleError("model has no LightGBM booster_.save_model")
    booster.save_model(str(path))
    if not path.is_file() or path.stat().st_size == 0:
        raise FinancialBundleError(f"model writer produced no bytes: {path}")


def build_bundle(
    *,
    repo_root: Path,
    models: Sequence[Any],
    threshold: float,
    feature_spec: Mapping[str, Any],
    config: Mapping[str, Any],
    data_manifest: Mapping[str, Any],
    source_manifest: Mapping[str, Any],
    universe_manifest: Mapping[str, Any],
    decision_payload: Mapping[str, Any],
    model_writer: Callable[[Any, Path], None] = _save_model,
    publish: bool = True,
    trial_id: str = TRIAL_ID,
    bundle_relative: Path = BUNDLE_RELATIVE,
) -> tuple[Path, dict[str, Any]]:
    """Build in staging and publish only after every declared file is hashed."""
    if len(models) != len(SEEDS):
        raise FinancialBundleError(f"expected {len(SEEDS)} models, got {len(models)}")
    final = repo_root / bundle_relative
    if final.exists():
        raise FinancialBundleError(f"bundle path already exists: {final}")
    final.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{trial_id}-", dir=final.parent))
    try:
        for seed, model in zip(SEEDS, models):
            model_writer(model, staging / f"model-seed{seed}.txt")
        _write_json(staging / "threshold.json", {"q": 0.99, "value": threshold})
        _write_json(staging / "feature-spec.json", feature_spec)
        _write_json(staging / "config.json", config)
        _write_json(staging / "data-manifest.json", data_manifest)
        _write_json(staging / "source-manifest.json", source_manifest)
        _write_json(staging / "universe-manifest.json", universe_manifest)

        files = {
            path.name: sha256_file(path)
            for path in sorted(staging.iterdir())
            if path.is_file()
        }
        manifest = {
            "schema": MANIFEST_SCHEMA,
            "candidate_freeze_only": True,
            "not_a_formal_verdict": True,
            "trial_id": trial_id,
            "decision_payload_sha256": json_sha256(decision_payload),
            "files": files,
        }
        _write_json(staging / "bundle-manifest.json", manifest)
        if publish:
            os.replace(staging, final)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return (final if publish else staging), manifest


def finalize_bundle(
    staging: Path,
    *,
    repo_root: Path,
    trial_id: str = TRIAL_ID,
    bundle_relative: Path = BUNDLE_RELATIVE,
) -> Path:
    """Publish a verified staging bundle after score replay succeeds."""
    final = repo_root / bundle_relative
    if final.exists():
        raise FinancialBundleError(f"bundle path already exists: {final}")
    if not staging.name.startswith(f".{trial_id}-"):
        raise FinancialBundleError("refusing to publish an unexpected staging path")
    verify_bundle(staging, trial_id=trial_id)
    os.replace(staging, final)
    return final


def verify_bundle(path: Path, *, trial_id: str = TRIAL_ID) -> dict[str, Any]:
    manifest_path = path / "bundle-manifest.json"
    if not manifest_path.is_file():
        raise FinancialBundleError("bundle manifest is missing")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != MANIFEST_SCHEMA or manifest.get("trial_id") != trial_id:
        raise FinancialBundleError("bundle manifest identity mismatch")
    expected = manifest.get("files")
    if not isinstance(expected, dict):
        raise FinancialBundleError("bundle file hash map is invalid")
    actual_names = {p.name for p in path.iterdir() if p.is_file()}
    if actual_names != set(expected) | {"bundle-manifest.json"}:
        raise FinancialBundleError("bundle has missing or undeclared files")
    for name, digest in expected.items():
        if sha256_file(path / name) != digest:
            raise FinancialBundleError(f"bundle hash mismatch: {name}")
    return manifest


def replay_bundle(
    path: Path,
    features: pd.DataFrame,
    expected_score: np.ndarray,
    *,
    loader: Callable[[Path], Any] | None = None,
    trial_id: str = TRIAL_ID,
) -> None:
    """Load five text models and require identical ensemble predictions."""
    verify_bundle(path, trial_id=trial_id)
    if loader is None:
        from lightgbm import Booster

        loader = lambda model_path: Booster(model_file=str(model_path))
    scores = np.vstack(
        [loader(path / f"model-seed{seed}.txt").predict(features) for seed in SEEDS]
    ).mean(axis=0)
    expected = np.asarray(expected_score, dtype=float)
    if scores.shape != expected.shape or not np.array_equal(
        scores, expected, equal_nan=True
    ):
        raise FinancialBundleError("replayed ensemble score differs from the run")


def commit_bundle(
    repo_root: Path, path: Path, *, trial_id: str = TRIAL_ID
) -> str:
    """Commit only the verified candidate bundle, then return its commit SHA."""
    verify_bundle(path, trial_id=trial_id)
    relative = path.relative_to(repo_root)
    add = subprocess.run(
        ("git", "add", "--", str(relative)), cwd=repo_root, capture_output=True, text=True
    )
    if add.returncode:
        raise FinancialBundleError(add.stderr.strip() or "git add failed")
    commit = subprocess.run(
        ("git", "commit", "-m", f"freeze {trial_id} candidate", "--", str(relative)),
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    if commit.returncode:
        raise FinancialBundleError(commit.stderr.strip() or "bundle commit failed")
    sha = subprocess.run(
        ("git", "rev-parse", "HEAD"), cwd=repo_root, capture_output=True, text=True, check=True
    ).stdout.strip()
    return sha


__all__ = [
    "BUNDLE_RELATIVE",
    "FinancialBundleError",
    "MANIFEST_SCHEMA",
    "build_bundle",
    "finalize_bundle",
    "commit_bundle",
    "json_sha256",
    "replay_bundle",
    "sha256_file",
    "verify_bundle",
]
