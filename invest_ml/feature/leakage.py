"""Automated leakage audit (M11) — the 生死線's mechanical gatekeeper.

The one hard constraint (CLAUDE.md) is that the data a model is trained/selected
on must be disjoint from the data it is adjudicated on, and that any
scaling/centring statistic is fit on train only.  Human discipline enforces this
today; ``leakage_audit`` turns it into a check you run before every experiment.

It inspects the feature matrix ``X`` and the intended segment ranges and reports
a list of :class:`Check` results.  Four checks:

- **segment_ranges** (critical): ranges well-formed, chronological train →
  (select) → holdout, non-overlapping, each seam ≥ ``embargo``.
- **row_overlap** (critical): no ``(date, symbol)`` row falls in two segments —
  catches inclusive/half-open boundary confusion the calendar check can miss.
- **feature_shift** (warning): the first ``expected_shift`` bars of every symbol
  must be NaN.  ``build_features`` shifts every column per symbol, so a non-NaN
  first bar means a column entered ``X`` unshifted — a look-ahead into bar *t*.
- **scaler_train_only** (critical, opt-in): if a fitted ``TrainFitScaler`` is
  given, re-fit a fresh one on ``X``'s train slice and confirm the supplied
  parameters match.  A mismatch means the scaler saw select/hold-out rows.

Fail-closed: :meth:`LeakageReport.raise_if_failed` raises on any critical
failure (``strict=True`` also raises on warnings).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .normalize import TrainFitScaler
from .split import Range

PANEL_INDEX_NAMES = ("date", "symbol")


class LeakageError(AssertionError):
    """A leakage check failed.  Raised by :meth:`LeakageReport.raise_if_failed`."""


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    severity: str  # "critical" | "warning"
    detail: str


@dataclass
class LeakageReport:
    checks: list[Check]

    @property
    def ok(self) -> bool:
        """True unless a *critical* check failed (warnings do not flip it)."""
        return not any(
            (not c.passed) and c.severity == "critical" for c in self.checks
        )

    @property
    def failed(self) -> list[Check]:
        return [c for c in self.checks if not c.passed]

    def to_frame(self) -> pd.DataFrame:
        return pd.DataFrame(self.checks).set_index("name")

    def raise_if_failed(self, *, strict: bool = False) -> None:
        bad = [c for c in self.failed if strict or c.severity == "critical"]
        if bad:
            lines = "\n".join(f"  [{c.severity}] {c.name}: {c.detail}" for c in bad)
            raise LeakageError(f"leakage audit failed:\n{lines}")

    def __str__(self) -> str:
        rows = []
        for c in self.checks:
            tag = "PASS" if c.passed else "FAIL"
            rows.append(f"[{tag}] {c.name} ({c.severity}): {c.detail}")
        verdict = "OK" if self.ok else "LEAK RISK"
        return f"LeakageReport({verdict})\n" + "\n".join(rows)


def _date_level(x: pd.DataFrame) -> pd.DatetimeIndex:
    idx = x.index
    if isinstance(idx, pd.MultiIndex):
        level = idx.get_level_values("date")
    else:
        level = idx
    if not isinstance(level, pd.DatetimeIndex):
        raise LeakageError("X must be datetime-indexed on the 'date' level")
    return level


def _bounds(rng: Range) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Half-open ``[start, end+1day)`` — matches ``split._bounds`` exactly."""
    start = pd.Timestamp(rng[0], tz="UTC")
    end_exclusive = pd.Timestamp(rng[1], tz="UTC") + pd.Timedelta("1D")
    return start, end_exclusive


def _slice(x: pd.DataFrame, rng: Range) -> pd.DataFrame:
    start, end_excl = _bounds(rng)
    dates = _date_level(x)
    return x[(dates >= start) & (dates < end_excl)]


def _check_segments(
    segments: list[tuple[str, Range]], embargo_td: pd.Timedelta
) -> Check:
    problems: list[str] = []
    bounds = []
    for name, rng in segments:
        start, end_excl = _bounds(rng)
        if end_excl <= start:
            problems.append(f"{name} range {rng} is not start<end")
        bounds.append((name, start, end_excl))
    for (n0, _, e0), (n1, s1, _) in zip(bounds, bounds[1:]):
        if s1 < e0:
            problems.append(
                f"{n1} starts {s1.date()} before {n0} ends {e0.date()} (overlap)"
            )
        else:
            gap = s1 - e0
            if gap < embargo_td:
                problems.append(
                    f"gap {n0}->{n1} is {gap}, shorter than embargo {embargo_td}"
                )
    ok = not problems
    detail = "chronological, disjoint, embargo respected" if ok else "; ".join(problems)
    return Check("segment_ranges", ok, "critical", detail)


def _check_row_overlap(x: pd.DataFrame, segments: list[tuple[str, Range]]) -> Check:
    idx_sets = {name: set(_slice(x, rng).index) for name, rng in segments}
    problems = []
    names = list(idx_sets)
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            shared = idx_sets[a] & idx_sets[b]
            if shared:
                problems.append(f"{a}∩{b}={len(shared)} rows")
    ok = not problems
    empties = [n for n, s in idx_sets.items() if not s]
    if empties:
        problems.append(f"empty segments: {empties}")
        ok = False
    detail = "segments share no rows" if ok else "; ".join(problems)
    return Check("row_overlap", ok, "critical", detail)


def _check_shift(x: pd.DataFrame, expected_shift: int) -> Check:
    if expected_shift < 1:
        return Check(
            "feature_shift", True, "warning", "expected_shift<1, check skipped"
        )
    if isinstance(x.index, pd.MultiIndex):
        head = x.groupby(level="symbol", sort=False).head(expected_shift)
    else:
        head = x.head(expected_shift)
    non_nan = [c for c in x.columns if head[c].notna().any()]
    ok = not non_nan
    detail = (
        f"first {expected_shift} bar(s)/symbol are NaN in all columns"
        if ok
        else f"columns with non-NaN first bar (possibly unshifted): {non_nan}"
    )
    return Check("feature_shift", ok, "warning", detail)


def _params_match(ref: pd.Series, got: pd.Series, tol: float) -> bool:
    """Compare two scaler parameter vectors, treating NaN as a legitimate value.

    A column that is entirely NaN over the train segment (a new source whose
    coverage starts after the train window — broker only exists from 2021-06)
    yields ``center=NaN`` from *both* the audited scaler and the audit's
    re-fit.  ``np.allclose`` defaults to ``equal_nan=False``, so those identical
    NaNs would compare unequal and the audit would report a critical leak on a
    scaler that is in fact train-only.  Positions must be NaN in both to match.
    """
    return bool(
        np.allclose(
            ref.to_numpy(dtype=float),
            got.to_numpy(dtype=float),
            rtol=tol,
            atol=tol,
            equal_nan=True,
        )
    )


def _check_scaler(
    x: pd.DataFrame,
    train_range: Range,
    scaler: TrainFitScaler,
    tol: float,
) -> Check:
    if not scaler.fitted:
        return Check("scaler_train_only", False, "critical", "scaler is not fitted")
    cols = scaler.columns_
    x_train = _slice(x, train_range)
    missing = [c for c in cols if c not in x_train.columns]
    if missing:
        return Check(
            "scaler_train_only",
            False,
            "critical",
            f"train slice missing scaler columns: {missing}",
        )
    train_cols = x_train[cols]
    # A scaler fit correctly matches a re-fit on the train slice.  Try both the
    # column-wise-NaN-skip fit (the natural TrainFitScaler.fit) and the
    # row-dropna fit (a common caller pattern); either matching within tol clears
    # the check, so the pattern choice is not itself flagged as a leak.
    candidates = [train_cols]
    dropped = train_cols.dropna()
    if not dropped.empty:
        candidates.append(dropped)
    best = None
    for frame in candidates:
        ref = TrainFitScaler(method=scaler.method, clip=scaler.clip).fit(frame)
        c_ok = _params_match(ref.center_, scaler.center_, tol)
        s_ok = _params_match(ref.scale_, scaler.scale_, tol)
        if c_ok and s_ok:
            best = True
            break
        best = False
    detail = (
        "scaler params reproduce a train-only fit"
        if best
        else "scaler params do NOT match a train-only re-fit — it likely saw "
        "select/hold-out rows (full-sample contamination)"
    )
    return Check("scaler_train_only", bool(best), "critical", detail)


def leakage_audit(
    x: pd.DataFrame,
    *,
    train_range: Range,
    holdout_range: Range,
    select_range: Range | None = None,
    embargo: str | pd.Timedelta = "0D",
    expected_shift: int = 1,
    scaler: TrainFitScaler | None = None,
    scaler_tol: float = 1e-2,
) -> LeakageReport:
    """Audit *x* against its intended split for the common leakage failure modes.

    Parameters
    ----------
    train_range, holdout_range, select_range:
        Inclusive ``(start, end)`` day ranges.  ``select_range`` is optional
        (two-way splits allowed); when present it must sit between train and
        hold-out.
    embargo:
        Minimum required gap at each seam, e.g. ``"30D"``.  Reported as a
        failure if any seam is shorter.
    expected_shift:
        Bars every column should be NaN at the head of each symbol (default 1,
        matching ``build_features(shift=1)``).
    scaler:
        A fitted :class:`~invest_ml.feature.normalize.TrainFitScaler` to verify
        was fit on the train slice only.  Skipped if ``None``.
    scaler_tol:
        Relative/absolute tolerance for the scaler re-fit comparison.

    Returns
    -------
    LeakageReport
        Call :meth:`LeakageReport.raise_if_failed` to fail-closed, or inspect
        :attr:`LeakageReport.checks` / print it.
    """
    if list(x.index.names) != list(PANEL_INDEX_NAMES) and isinstance(
        x.index, pd.MultiIndex
    ):
        raise LeakageError(
            f"X MultiIndex names must be {PANEL_INDEX_NAMES}, got {tuple(x.index.names)}"
        )

    segments: list[tuple[str, Range]] = [("train", train_range)]
    if select_range is not None:
        segments.append(("select", select_range))
    segments.append(("holdout", holdout_range))

    embargo_td = pd.Timedelta(embargo)
    checks = [
        _check_segments(segments, embargo_td),
        _check_row_overlap(x, segments),
        _check_shift(x, expected_shift),
    ]
    if scaler is not None:
        checks.append(_check_scaler(x, train_range, scaler, scaler_tol))

    return LeakageReport(checks)


__all__ = [
    "Check",
    "LeakageError",
    "LeakageReport",
    "leakage_audit",
]
