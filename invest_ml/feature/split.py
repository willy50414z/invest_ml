"""Train / select / hold-out time splitting — the 生死線 tool.

CLAUDE.md's one hard constraint: the data an ML model is trained *and selected*
on must be disjoint from the data it is adjudicated on.  invest_lab's matched-N
null pool is built on the SAME segment as the observed outcome, so a model
fitted on that segment contaminates the null and turns a green p-value into a
lie.

Why three segments and not two
------------------------------
A two-way train/hold-out split is enough for a single fixed model, but not for
anything that *chooses*: RL early-stopping, checkpoint selection, hyper-parameter
sweeps, feature pruning.  Whatever segment the choice is made on has been
optimized against and is therefore burned.  So:

    train    — gradients / fitting
    select   — checkpoint choice, early stopping, hyper-parameter comparison
    hold-out — adjudication ONLY, touched exactly once, after freezing

Embargo
-------
Adjacent segments must be separated by an embargo at least as long as the
longest feature lookback.  Without it, the first bars of ``select`` carry
rolling-window state computed from the last bars of ``train`` — a quiet leak
across a boundary that looks clean on the calendar.
"""

from __future__ import annotations

from typing import NamedTuple

import pandas as pd

Range = tuple[str, str]
"""Inclusive-day ``(start, end)`` pair, e.g. ``("2010-01-01", "2018-12-31")``."""


class SplitError(ValueError):
    """A requested split violates the 生死線 invariants.  Always fail-closed:
    a silently-wrong split produces a false green light downstream."""


class Split(NamedTuple):
    """The three disjoint segments, plus the ranges they were cut from."""

    train: pd.DataFrame
    select: pd.DataFrame
    holdout: pd.DataFrame
    train_range: Range
    select_range: Range
    holdout_range: Range


def _bounds(rng: Range, name: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Half-open ``[start 00:00, end+1day 00:00)`` — matches
    ``research_workflow_v3.engine.segments.slice_segment`` so a segment cut here
    and one cut there contain exactly the same bars."""
    start = pd.Timestamp(rng[0], tz="UTC")
    end_exclusive = pd.Timestamp(rng[1], tz="UTC") + pd.Timedelta("1D")
    if end_exclusive <= start:
        raise SplitError(f"{name}_range start must precede end, got {rng}")
    return start, end_exclusive


def _dates(panel: pd.DataFrame) -> pd.DatetimeIndex:
    """Date axis of a plain DatetimeIndex frame or a (date, symbol) MultiIndex."""
    idx = panel.index
    if isinstance(idx, pd.MultiIndex):
        level = idx.get_level_values(0)
        if not isinstance(level, pd.DatetimeIndex):
            raise SplitError(
                "MultiIndex panel must carry dates on level 0, got "
                f"{type(level).__name__}"
            )
        return level
    if not isinstance(idx, pd.DatetimeIndex):
        raise SplitError(f"panel must be datetime-indexed, got {type(idx).__name__}")
    return idx


def _slice(panel: pd.DataFrame, rng: Range, name: str) -> pd.DataFrame:
    start, end_exclusive = _bounds(rng, name)
    dates = _dates(panel)
    out = panel[(dates >= start) & (dates < end_exclusive)]
    if out.empty:
        raise SplitError(
            f"{name}_range {rng} selects zero rows from the panel "
            f"(panel spans {dates.min()} .. {dates.max()}); an empty segment is "
            f"never intentional"
        )
    return out


def split_train_select_holdout(
    panel: pd.DataFrame,
    *,
    train_range: Range,
    select_range: Range,
    holdout_range: Range,
    embargo: str | pd.Timedelta,
    max_lookback: str | pd.Timedelta | None = None,
) -> Split:
    """Cut *panel* into disjoint train / select / hold-out segments.

    Enforces, fail-closed, every invariant the 生死線 depends on:

    1. each range is well-formed (start precedes end) and non-empty on the panel;
    2. strict chronological order train → select → hold-out;
    3. no overlap between any two segments;
    4. each seam separated by at least *embargo*;
    5. if *max_lookback* is given, ``embargo >= max_lookback`` — the caller's
       longest rolling window must fit inside the gap.

    Parameters
    ----------
    panel:
        DatetimeIndex frame, or a ``(date, symbol)`` MultiIndex panel.
    embargo:
        Minimum gap between adjacent segments, e.g. ``"30D"``.
    max_lookback:
        Longest feature lookback, e.g. ``"200D"``.  Cross-checked against
        *embargo* so an under-sized embargo is caught here rather than showing
        up as an inexplicably good p-value later.

    Raises
    ------
    SplitError
        On any violation.  There is no permissive mode by design.
    """
    embargo_td = pd.Timedelta(embargo)
    if embargo_td < pd.Timedelta(0):
        raise SplitError(f"embargo must be non-negative, got {embargo!r}")
    if max_lookback is not None:
        lookback_td = pd.Timedelta(max_lookback)
        if embargo_td < lookback_td:
            raise SplitError(
                f"embargo {embargo_td} is shorter than max_lookback "
                f"{lookback_td}; the first bars of the next segment would carry "
                f"rolling state from the previous one"
            )

    ranges = {
        "train": train_range,
        "select": select_range,
        "holdout": holdout_range,
    }
    bounds = {name: _bounds(rng, name) for name, rng in ranges.items()}

    # Chronological order + embargo at both seams. Segments are half-open, so
    # the gap is measured from the previous segment's exclusive end.
    for earlier, later in (("train", "select"), ("select", "holdout")):
        _, earlier_end = bounds[earlier]
        later_start, _ = bounds[later]
        if later_start < earlier_end:
            raise SplitError(
                f"{later}_range starts {later_start.date()} before "
                f"{earlier}_range ends {earlier_end.date()} — segments must be "
                f"disjoint and in order train → select → holdout"
            )
        gap = later_start - earlier_end
        if gap < embargo_td:
            raise SplitError(
                f"gap between {earlier} and {later} is {gap}, shorter than the "
                f"required embargo {embargo_td}"
            )

    return Split(
        train=_slice(panel, train_range, "train"),
        select=_slice(panel, select_range, "select"),
        holdout=_slice(panel, holdout_range, "holdout"),
        train_range=train_range,
        select_range=select_range,
        holdout_range=holdout_range,
    )
