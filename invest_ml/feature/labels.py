"""Triple-barrier / first-passage labels (M12) — inner-loop ONLY.

⚠️  These labels are for the inner loop: model training, checkpoint selection,
sanity checks.  They are **forward-looking by construction** (a label is the
outcome of a *future* window) — that is correct for a target ``y`` and fatal for
a feature ``X``.  Never feed a label column into ``build_features``.

The verdict is NOT computed here.  Per CLAUDE.md, the return of an adjudicated
trade and the pass/fail decision belong to ``invest_lab`` (``compute_outcomes``
+ matched-N null).  This function only manufactures a training target so the ML
inner loop has something to fit and compare against; it must never stand in for
the adjudication outcome.

First-passage rule (per hypothetical entry at bar *t*, entry price = close[t]):
walk forward up to ``horizon`` bars and take whichever barrier is touched first —
take-profit (``+1``), stop-loss (``-1``), or neither by the horizon (``0``,
labelled by terminal-return sign only if ``label_by_terminal``).  When both
barriers fall inside the same bar's high-low range the touch order is unknown,
so we resolve it to the stop (``-1``) — the conservative choice that never
over-states edge.  The last ``horizon`` bars of each symbol get NaN (no full
future window).

Direction (``side``): ``"long"`` bets price rises — take-profit is the *upper*
barrier ``entry*(1+tp)`` (hit by ``high``), stop-loss the *lower* one
``entry*(1-sl)`` (hit by ``low``).  ``"short"`` is the mirror — take-profit is
the *lower* barrier ``entry*(1-tp)`` (a favourable fall, hit by ``low``) and
stop-loss the *upper* one ``entry*(1+sl)`` (an adverse rise, hit by ``high``).
The conservative same-bar resolution stays "resolve to the stop", so for a short
that means resolving UP — never over-stating short edge.  ``label_return`` is
always signed in the trade's favour (``+tp`` on a hit take-profit, ``-sl`` on a
hit stop, direction-adjusted terminal return on timeout), so ``y = label > 0``
means "favourable outcome" for either side.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

PANEL_INDEX_NAMES = ("date", "symbol")


class LabelError(ValueError):
    """Invalid labelling request.  Fail-closed."""


def _label_one(
    df: pd.DataFrame,
    horizon: int,
    tp: float | None,
    sl: float | None,
    label_by_terminal: bool,
    side: str = "long",
    entry_delay: int = 0,
) -> pd.DataFrame:
    """First-passage labels for a single symbol (DatetimeIndex, sorted).

    ``entry_delay`` moves the *execution* bar without moving the decision row.
    The label still lands on row ``i`` -- that is the bar whose features the
    model sees -- but the barriers, the entry price and the first-passage scan
    all start at ``i + entry_delay``, and ``exit_offset`` is counted from there.

    This exists because a backtest that opens at ``i+1`` while holding an
    ``exit_offset`` measured from ``i`` is not executable: at ``i+1`` nobody can
    know when a barrier drawn around ``close[i]`` will first be touched, and the
    position is not watching those barriers anyway -- it was filled at a
    different price.  Consuming such an offset as an exit instruction is outcome
    leakage.  With ``entry_delay=1`` the offset is relative to the bar the trade
    actually opens on, so the exit is a rule the trader could have followed.
    """
    close = df["close"].to_numpy(dtype=float)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    n = len(close)
    long_side = side == "long"

    label = np.full(n, np.nan)
    ret = np.full(n, np.nan)
    offset = np.full(n, np.nan)
    reason = np.array([""] * n, dtype=object)

    for i in range(n - horizon - entry_delay):
        e = i + entry_delay          # the bar the trade actually opens on
        entry = close[e]
        if not np.isfinite(entry) or entry <= 0:
            continue
        if long_side:
            tp_price = entry * (1.0 + tp) if tp is not None else np.inf   # favourable up
            sl_price = entry * (1.0 - sl) if sl is not None else -np.inf  # adverse down
        else:
            tp_price = entry * (1.0 - tp) if tp is not None else -np.inf  # favourable down
            sl_price = entry * (1.0 + sl) if sl is not None else np.inf   # adverse up
        hit = False
        for j in range(e + 1, e + horizon + 1):
            hi, lo = high[j], low[j]
            if long_side:
                touched_tp = tp is not None and hi >= tp_price
                touched_sl = sl is not None and lo <= sl_price
            else:
                touched_tp = tp is not None and lo <= tp_price
                touched_sl = sl is not None and hi >= sl_price
            if touched_sl or touched_tp:
                # Ambiguous same-bar touch → resolve to the stop (conservative);
                # for a short the stop is the UPPER barrier, so this never
                # over-states short edge either.
                if touched_sl:
                    label[i], reason[i] = -1.0, "sl"
                    ret[i] = -sl
                else:
                    label[i], reason[i] = 1.0, "tp"
                    ret[i] = tp
                offset[i] = j - e
                hit = True
                break
        if not hit:
            raw = close[e + horizon] / entry - 1.0
            exit_ret = raw if long_side else -raw
            ret[i] = exit_ret
            offset[i] = horizon
            reason[i] = "timeout"
            label[i] = float(np.sign(exit_ret)) if label_by_terminal else 0.0

    return pd.DataFrame(
        {
            "label": label,
            "label_return": ret,
            "exit_offset": offset,
            "exit_reason": pd.Series(reason, index=df.index).replace("", np.nan),
        },
        index=df.index,
    )


def make_labels(
    panel: pd.DataFrame,
    *,
    horizon: int,
    tp: float | None = None,
    sl: float | None = None,
    label_by_terminal: bool = False,
    side: str = "long",
    entry_delay: int = 0,
) -> pd.DataFrame:
    """First-passage labels for every ``(date, symbol)`` row (inner-loop target).

    Parameters
    ----------
    horizon:
        Max look-forward in bars.
    tp, sl:
        Take-profit / stop-loss as positive fractions of the entry close (e.g.
        ``0.10`` = 10%).  ``None`` disables that barrier; with both ``None`` the
        label is the ``horizon``-bar terminal-return sign (``label_by_terminal``
        forced on).
    label_by_terminal:
        When the horizon expires untouched, label by ``sign(terminal return)``
        instead of ``0``.
    side:
        ``"long"`` (default) or ``"short"``.  Mirrors the barriers and signs the
        return in the trade's favour; see the module docstring.  ``y = label > 0``
        means "favourable outcome" for either side.
    entry_delay:
        Bars between the decision row and the bar the trade opens on.  ``0``
        (default) keeps the historical semantics -- decide and fill on the same
        close.  ``1`` is what a backtest that fills on the next bar must pass:
        the barriers, the entry price and ``exit_offset`` are then all measured
        from that next bar, so the exit is executable rather than read off a
        future path around a price the trade never paid.  Every existing caller
        keeps ``0``; changing it changes what the label means, so it is opt-in.

    Returns
    -------
    pd.DataFrame
        ``label`` (+1/-1/0), ``label_return``, ``exit_offset`` (bars to exit),
        ``exit_reason`` (``tp``/``sl``/``timeout``).  Last
        ``horizon + entry_delay`` bars per symbol are NaN.
    """
    if list(panel.index.names) != list(PANEL_INDEX_NAMES):
        raise LabelError(f"make_labels expects a {PANEL_INDEX_NAMES} MultiIndex panel")
    if horizon < 1:
        raise LabelError(f"horizon must be >= 1, got {horizon}")
    if entry_delay < 0:
        raise LabelError(f"entry_delay must be >= 0, got {entry_delay}")
    for name, v in (("tp", tp), ("sl", sl)):
        if v is not None and v <= 0:
            raise LabelError(f"{name} must be a positive fraction or None, got {v}")
    if tp is None and sl is None:
        label_by_terminal = True
    if side not in ("long", "short"):
        raise LabelError(f"side must be 'long' or 'short', got {side!r}")

    parts: list[pd.DataFrame] = []
    for sym, group in panel.groupby(level="symbol", sort=False):
        gd = group.droplevel("symbol").sort_index()
        one = _label_one(gd, horizon, tp, sl, label_by_terminal, side, entry_delay)
        one = pd.concat({sym: one}, names=["symbol"]).swaplevel(0, 1)
        parts.append(one)

    out = pd.concat(parts).sort_index()
    out.index.names = list(PANEL_INDEX_NAMES)
    return out


__all__ = ["LabelError", "make_labels"]
