"""Freeze a finalist into a hashable artifact (T5).

Before a model can be adjudicated it must be *frozen*: the policy weights, the
frozen train-fit scaler, the feature spec, the train/select/hold-out ranges, the
cost model, and the position→mask rule — everything needed to reproduce the
signal — bundled so the whole thing has one content hash.

``freeze_artifact`` writes those into ``out_dir`` and produces a single
deterministic ``artifact.json`` that *embeds the policy file's SHA256*.  Hashing
that one file (what ``invest_ml.adjudicate`` pins as ``model_artifact_path``)
therefore pins the entire finalist, and re-freezing identical inputs yields an
identical hash (no timestamps in the hashed file — ``created_at`` is kept in a
separate, non-hashed sidecar).

Round trip: the caller serialises their own policy however they like
(torch/SB3/sklearn), passes its path here, then to adjudicate reconstructs
``PolicyToMask`` from their loaded policy + ``TrainFitScaler.load(scaler.json)`` +
the same ``FeatureSpec`` and calls ``invest_ml.adjudicate.run(model, holdout_df,
model_artifact_path=artifact.json)``.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from ..feature.build import FeatureSpec
from ..feature.enrich import SINGLE_SYMBOL_CAPABILITIES, spec_capability
from ..feature.normalize import TrainFitScaler
from .cost import TwCostModel

Range = tuple[str, str]

DEFAULT_MASK_RULE = (
    "entry when the greedy policy position enters the adjudicated direction "
    "(0 -> +1 long / 0 -> -1 short); exit when it leaves it (-> 0 or a flip). "
    "Each decision uses shift(1) features (info <= t-1) and is marked at bar t "
    "— causal, no look-ahead."
)


def _sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def artifact_root() -> Path:
    """Controlled, git-ignored root for local frozen artifacts."""
    return Path(__file__).resolve().parents[2] / "artifacts"


def resolve_artifact_dir(name: str) -> Path:
    """Resolve a single artifact directory name under :func:`artifact_root`."""
    if not name or name in {".", ".."}:
        raise ValueError("artifact name must be a non-empty single path component")
    if "/" in name or "\\" in name or Path(name).name != name:
        raise ValueError(
            f"artifact name must be a single path component, got {name!r}"
        )
    return artifact_root() / name


def _reject_ephemeral(out: Path, allow_ephemeral: bool) -> None:
    """Reject scratch/tmp artifact targets unless a test opts in explicitly."""
    if allow_ephemeral:
        return
    resolved = out.resolve()
    tmp_roots = (Path("/tmp"), Path("/var/tmp"))
    in_tmp = any(resolved == root or root in resolved.parents for root in tmp_roots)
    in_scratchpad = "scratchpad" in str(resolved).lower()
    if in_tmp or in_scratchpad:
        raise ValueError(
            "Refusing to freeze an artifact under a temporary/scratchpad path "
            f"({resolved}). A-1 lost the booked finalist exactly this way. "
            "Use resolve_artifact_dir(<name>) for repo-local artifacts, or pass "
            "allow_ephemeral=True only for tests."
        )


def _spec_description(spec: FeatureSpec) -> dict[str, Any]:
    return {
        "shift": spec.shift,
        "features": [
            {
                "name": f.name,
                "func": f"{f.func.__module__}.{getattr(f.func, '__qualname__', repr(f.func))}",
                "params": f.params,
                "columns": list(f.columns),
                "kind": f.kind,
            }
            for f in spec.features
        ],
    }


def _encode_enrich_window(window: Range | None) -> list[str] | None:
    return list(window) if window is not None else None


def read_single_symbol_capability(manifest: dict[str, Any]) -> str:
    """Read the single-symbol path capability from an artifact manifest.

    Old or hand-written manifests without this key fail closed instead of being
    guessed as native single-symbol artifacts.
    """
    value = manifest.get("single_symbol_capability")
    if value not in SINGLE_SYMBOL_CAPABILITIES:
        raise ValueError(
            "artifact manifest is missing a valid single_symbol_capability; "
            "refuse to route it through SupervisedSignalModel.signals(df)"
        )
    return str(value)


def _encode_mask_series(
    symbol: str, kind: str, series: pd.Series
) -> tuple[dict[str, Any], pd.Index]:
    if len(series) == 0:
        raise ValueError(f"holdout mask for {symbol!r}/{kind} must not be empty")
    if series.isna().any():
        raise ValueError(f"holdout mask for {symbol!r}/{kind} contains NA values")
    if not series.index.is_unique:
        raise ValueError(f"holdout mask for {symbol!r}/{kind} has duplicate index")

    invalid = [
        value
        for value in series.to_numpy(dtype=object)
        if value not in {0, 1, True, False}
    ]
    if invalid:
        raise ValueError(
            f"holdout mask for {symbol!r}/{kind} must contain only boolean-like "
            f"0/1 values; saw {invalid[0]!r}"
        )

    sorted_series = series.sort_index().astype(bool)
    try:
        index_ns = [int(ts.value) for ts in sorted_series.index]
    except AttributeError as exc:
        raise ValueError(
            f"holdout mask for {symbol!r}/{kind} must use a timestamp-like index"
        ) from exc

    return (
        {
            "index_ns": index_ns,
            "values": [bool(v) for v in sorted_series.to_numpy(dtype=bool)],
        },
        sorted_series.index,
    )


def _write_holdout_mask(
    out: Path,
    holdout_masks: dict[str, tuple[pd.Series, pd.Series | None]] | None,
) -> dict[str, Any] | None:
    """Write a deterministic JSON hold-out mask sequence.

    This deliberately uses plain JSON instead of NPZ: ``numpy.savez`` writes a
    zip container whose entries can carry mtimes, so identical arrays are not
    guaranteed to produce identical bytes.  Sorted symbols, sorted indexes, and
    ``sort_keys=True`` keep the content hash stable for identical masks.
    """
    if not holdout_masks:
        return None

    symbols = sorted(holdout_masks)
    entry_payload: dict[str, dict[str, Any]] = {}
    exit_payload: dict[str, dict[str, Any]] = {}
    has_exit = False
    for symbol in symbols:
        entry, exit_ = holdout_masks[symbol]
        encoded_entry, entry_index = _encode_mask_series(symbol, "entry", entry)
        entry_payload[symbol] = encoded_entry
        if exit_ is not None:
            encoded_exit, exit_index = _encode_mask_series(symbol, "exit", exit_)
            if not entry_index.equals(exit_index):
                raise ValueError(
                    f"holdout mask for {symbol!r} has mismatched entry/exit "
                    "indexes; reindex or align masks before freezing"
                )
            exit_payload[symbol] = encoded_exit
            has_exit = True

    payload = {
        "format": "invest_ml.holdout_mask.v1",
        "symbols": symbols,
        "has_exit": has_exit,
        "entry": entry_payload,
        "exit": exit_payload,
    }
    path = out / "holdout_mask.json"
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )
    return {
        "path": path.name,
        "sha256": _sha256(path),
        "symbols": symbols,
        "has_exit": has_exit,
    }


@dataclass(frozen=True)
class FrozenArtifact:
    """Paths + manifest of a frozen finalist."""

    dir: Path
    manifest_path: Path  # artifact.json — the hashable file for provenance
    policy_path: Path
    scaler_path: Path | None
    manifest: dict[str, Any]

    def artifact_sha256(self) -> str:
        """Content hash of ``artifact.json`` — the finalist's identity."""
        return _sha256(self.manifest_path)


def freeze_artifact(
    out_dir: str | Path,
    *,
    policy_path: str | Path,
    spec: FeatureSpec,
    train_range: Range,
    holdout_range: Range,
    select_range: Range | None = None,
    scaler: TrainFitScaler | str | Path | None = None,
    cost_model: TwCostModel | None = None,
    allow_short: bool = False,
    direction: str = "long",
    signal_id: str = "",
    mask_rule: str = DEFAULT_MASK_RULE,
    extra: dict[str, Any] | None = None,
    allow_ephemeral: bool = False,
    holdout_masks: dict[str, tuple[pd.Series, pd.Series | None]] | None = None,
    enrich_window: Range | None = None,
) -> FrozenArtifact:
    """Bundle a finalist into ``out_dir`` and return the hashable artifact.

    Parameters
    ----------
    policy_path:
        Path to the caller-serialised policy file (any format); copied in and
        hashed.
    scaler:
        A fitted :class:`TrainFitScaler` (saved here) or a path to an existing
        scaler JSON (copied in).  ``None`` if the pipeline is scaler-free.
    train_range / select_range / holdout_range:
        The segments the finalist was fit/selected on and will be judged on —
        recorded so the 生死線 disjointness is auditable from the artifact.
    """
    out = Path(out_dir)
    _reject_ephemeral(out, allow_ephemeral)
    out.mkdir(parents=True, exist_ok=True)

    src = Path(policy_path)
    if not src.is_file():
        raise FileNotFoundError(f"policy_path is not a file: {src}")
    policy_dst = out / f"policy{src.suffix}"
    if policy_dst.resolve() != src.resolve():
        shutil.copy2(src, policy_dst)

    scaler_ref: dict[str, Any] | None = None
    scaler_path: Path | None = None
    if scaler is not None:
        scaler_path = out / "scaler.json"
        if isinstance(scaler, TrainFitScaler):
            scaler.save(scaler_path)
        else:
            shutil.copy2(Path(scaler), scaler_path)
        scaler_ref = {"path": scaler_path.name, "sha256": _sha256(scaler_path)}

    manifest: dict[str, Any] = {
        "signal_id": signal_id,
        "direction": direction,
        "allow_short": allow_short,
        "ranges": {
            "train": list(train_range),
            "select": list(select_range) if select_range else None,
            "holdout": list(holdout_range),
        },
        "feature_spec": _spec_description(spec),
        "single_symbol_capability": spec_capability(spec),
        "single_symbol_enrich_window": _encode_enrich_window(enrich_window),
        "scaler": scaler_ref,
        "cost_model": asdict(cost_model or TwCostModel()),
        "policy": {"path": policy_dst.name, "sha256": _sha256(policy_dst)},
        "mask_rule": mask_rule,
        "extra": extra or {},
    }
    holdout_mask = _write_holdout_mask(out, holdout_masks)
    if holdout_mask is not None:
        manifest["holdout_mask"] = holdout_mask
    manifest_path = out / "artifact.json"
    # Deterministic: sorted keys, no timestamp → identical inputs hash identically.
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )
    # Human sidecar (NOT hashed): freeze time.
    (out / "freeze_info.json").write_text(
        json.dumps(
            {
                "created_at": datetime.now(timezone.utc).isoformat(),
                "signal_id": signal_id,
                "resolved_dir": str(out.resolve()),
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    return FrozenArtifact(
        dir=out,
        manifest_path=manifest_path,
        policy_path=policy_dst,
        scaler_path=scaler_path,
        manifest=manifest,
    )


def attach_holdout_mask(
    artifact_path: str | Path,
    holdout_masks: dict[str, tuple[pd.Series, pd.Series | None]],
    *,
    allow_ephemeral: bool = False,
) -> dict[str, Any]:
    """Attach hold-out masks to an already-frozen artifact manifest."""
    if not holdout_masks:
        raise ValueError("attach_holdout_mask requires at least one mask")
    path = Path(artifact_path)
    out = path.parent
    _reject_ephemeral(out, allow_ephemeral)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError(f"artifact manifest must be a JSON object: {path}")
    holdout_mask = _write_holdout_mask(out, holdout_masks)
    if holdout_mask is None:
        raise ValueError("attach_holdout_mask requires at least one mask")
    manifest["holdout_mask"] = holdout_mask
    path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )
    return manifest


__all__ = [
    "DEFAULT_MASK_RULE",
    "FrozenArtifact",
    "artifact_root",
    "attach_holdout_mask",
    "freeze_artifact",
    "read_single_symbol_capability",
    "resolve_artifact_dir",
]
