"""Feature normalization — the two 生死線-safe strategies (M3, M4).

Financial features are fat-tailed and non-stationary across a 20-year panel, so
raw values are useless to a model.  Two ways to standardise them, differing in
*where the centring statistic comes from*:

``TrainFitScaler`` (M3)
    Pools all train rows, freezes a per-column median/IQR, and applies them
    verbatim to select/hold-out.  This is the 生死線 tool: the hold-out is scaled
    by numbers it never contributed to, so scaling leaks nothing.  Fit on the
    train segment ONLY — fitting on the full sample is the classic silent
    contamination that turns a null test into a lie.

``cross_sectional_zscore`` (M4)
    Standardises within each date, across symbols.  Needs no fitted parameters
    at all — every date is self-contained — so it is the safest normalization
    and the default choice where a cross-section exists.  It also removes
    market-wide moves, leaving the relative signal a single-name model wants.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


class ScalerError(ValueError):
    """Misuse that would silently corrupt scaling.  Fail-closed."""


def _json_float(column: str, value: Any, kind: str) -> float | None:
    """NaN → ``null``; ±inf is a corrupt parameter and fails closed."""
    f = float(value)
    if np.isnan(f):
        return None
    if np.isinf(f):
        raise ScalerError(f"non-finite {kind} for column {column!r}: {f}")
    return f


def _from_json(mapping: dict[str, Any], columns: list[str]) -> pd.Series:
    """Rebuild a parameter Series, mapping JSON ``null`` back to NaN."""
    return pd.Series(
        {k: (np.nan if v is None else float(v)) for k, v in mapping.items()},
        dtype=float,
    ).reindex(columns)


# ── M3  train-fit, frozen-apply scaler ───────────────────────────────────


class TrainFitScaler:
    """Robust (median / IQR) or standard (mean / std) scaler, fit once.

    Parameters
    ----------
    method:
        ``"robust"`` (default) uses median and inter-quartile range — the right
        choice for fat-tailed features; ``"standard"`` uses mean and std.
    clip:
        After scaling, clip to ``±clip`` (default 5.0) so a hold-out outlier a
        neural net would choke on is bounded.  ``None`` disables clipping.
    """

    def __init__(self, method: str = "robust", clip: float | None = 5.0) -> None:
        if method not in ("robust", "standard"):
            raise ScalerError(f"method must be 'robust'|'standard', got {method!r}")
        if clip is not None and clip <= 0:
            raise ScalerError(f"clip must be > 0 or None, got {clip}")
        self.method = method
        self.clip = clip
        self.columns_: list[str] | None = None
        self.center_: pd.Series | None = None
        self.scale_: pd.Series | None = None

    @property
    def fitted(self) -> bool:
        return self.columns_ is not None

    def fit(self, x_train: pd.DataFrame) -> "TrainFitScaler":
        """Freeze per-column center/scale from the TRAIN segment only."""
        if x_train.empty:
            raise ScalerError("cannot fit on an empty frame")
        if self.method == "robust":
            center = x_train.median()
            q = x_train.quantile([0.25, 0.75])
            scale = (q.loc[0.75] - q.loc[0.25]).astype(float)
        else:
            center = x_train.mean()
            scale = x_train.std(ddof=0).astype(float)
        # A zero/NaN spread means a constant (or all-NaN) column: scaling by it
        # would produce inf/NaN.  Use 1.0 so the column passes through centred.
        scale = scale.mask((scale == 0) | scale.isna(), 1.0)
        self.columns_ = list(x_train.columns)
        self.center_ = center
        self.scale_ = scale
        return self

    def transform(self, x: pd.DataFrame) -> pd.DataFrame:
        """Apply the frozen center/scale.  Column set must match ``fit`` exactly."""
        if not self.fitted:
            raise ScalerError("transform before fit")
        if list(x.columns) != self.columns_:
            raise ScalerError(
                "column mismatch vs fit — a differing hold-out schema is a bug, "
                f"not a rescale (fit={self.columns_}, got={list(x.columns)})"
            )
        out = (x - self.center_) / self.scale_
        if self.clip is not None:
            out = out.clip(lower=-self.clip, upper=self.clip)
        return out

    def fit_transform(self, x_train: pd.DataFrame) -> pd.DataFrame:
        return self.fit(x_train).transform(x_train)

    def save(self, path: str | Path) -> None:
        """Persist the frozen parameters as **strict** UTF-8 JSON (C1-8).

        A column that is all-NaN over the train segment (a source whose coverage
        starts later) has ``center=NaN``.  Python's ``json`` would happily write
        the bare token ``NaN``, which is not JSON — any strict parser reading the
        artifact (another language, a validator) rejects the file.  NaN is
        written as ``null`` and read back as NaN; ``allow_nan=False`` then makes
        any remaining non-finite value fail loudly here rather than downstream.
        """
        if not self.fitted:
            raise ScalerError("cannot save an unfitted scaler")
        payload = {
            "method": self.method,
            "clip": self.clip,
            "columns": self.columns_,
            "center": {k: _json_float(k, v, "center") for k, v in self.center_.items()},
            "scale": {k: _json_float(k, v, "scale") for k, v in self.scale_.items()},
        }
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False), "utf-8"
        )

    @classmethod
    def load(cls, path: str | Path) -> "TrainFitScaler":
        payload = json.loads(Path(path).read_text("utf-8"))
        obj = cls(method=payload["method"], clip=payload["clip"])
        obj.columns_ = list(payload["columns"])
        obj.center_ = _from_json(payload["center"], obj.columns_)
        obj.scale_ = _from_json(payload["scale"], obj.columns_)
        return obj


# ── M4  cross-sectional (within-date) standardisation ─────────────────────


def cross_sectional_zscore(
    x: pd.DataFrame,
    *,
    by: str = "date",
    method: str = "zscore",
    min_obs: int | None = None,
    clip: float | None = 5.0,
) -> pd.DataFrame:
    """Standardise each column within every *by* group (default: within-date).

    Needs no fitted parameters — each date is self-contained, so this leaks
    nothing across the train/hold-out boundary and is the preferred
    normalization wherever a cross-section exists.

    Parameters
    ----------
    method:
        ``"zscore"`` = ``(x - mean) / std``; ``"robust"`` = ``(x - median) /
        IQR`` (fat-tail resistant).
    min_obs:
        Dates with fewer than *min_obs* non-NaN values in a column are set to
        NaN for that column — a 3-name cross-section has no meaningful rank.
    clip:
        Clip the result to ``±clip`` (default 5.0); ``None`` to disable.
    """
    if not isinstance(x.index, pd.MultiIndex) or by not in (x.index.names or []):
        raise ScalerError(
            f"cross_sectional_zscore needs a MultiIndex with a {by!r} level"
        )
    if method not in ("zscore", "robust"):
        raise ScalerError(f"method must be 'zscore'|'robust', got {method!r}")

    grp = x.groupby(level=by, sort=False)
    if method == "zscore":
        center = grp.transform("mean")
        spread = grp.transform("std")
    else:
        center = grp.transform("median")
        spread = grp.transform(lambda s: s.quantile(0.75) - s.quantile(0.25))

    spread = spread.mask((spread == 0) | spread.isna(), np.nan)
    out = (x - center) / spread

    if min_obs is not None:
        counts = grp.transform("count")
        out = out.mask(counts < min_obs)
    if clip is not None:
        out = out.clip(lower=-clip, upper=clip)
    return out


__all__ = [
    "ScalerError",
    "TrainFitScaler",
    "cross_sectional_zscore",
]
