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

from ..feature.build import FeatureSpec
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
        "scaler": scaler_ref,
        "cost_model": asdict(cost_model or TwCostModel()),
        "policy": {"path": policy_dst.name, "sha256": _sha256(policy_dst)},
        "mask_rule": mask_rule,
        "extra": extra or {},
    }
    manifest_path = out / "artifact.json"
    # Deterministic: sorted keys, no timestamp → identical inputs hash identically.
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )
    # Human sidecar (NOT hashed): freeze time.
    (out / "freeze_info.json").write_text(
        json.dumps(
            {"created_at": datetime.now(timezone.utc).isoformat(), "signal_id": signal_id},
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


__all__ = ["DEFAULT_MASK_RULE", "FrozenArtifact", "freeze_artifact"]
