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
) -> pd.DataFrame:
    """First-passage labels for a single symbol (DatetimeIndex, sorted)."""
    close = df["close"].to_numpy(dtype=float)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    n = len(close)

    label = np.full(n, np.nan)
    ret = np.full(n, np.nan)
    offset = np.full(n, np.nan)
    reason = np.array([""] * n, dtype=object)

    for i in range(n - horizon):
        entry = close[i]
        if not np.isfinite(entry) or entry <= 0:
            continue
        up = entry * (1.0 + tp) if tp is not None else np.inf
        dn = entry * (1.0 - sl) if sl is not None else -np.inf
        hit = False
        for j in range(i + 1, i + horizon + 1):
            hi, lo = high[j], low[j]
            touched_sl = sl is not None and lo <= dn
            touched_tp = tp is not None and hi >= up
            if touched_sl or touched_tp:
                # Ambiguous same-bar touch → resolve to the stop (conservative).
                if touched_sl:
                    label[i], reason[i] = -1.0, "sl"
                    ret[i] = -sl
                else:
                    label[i], reason[i] = 1.0, "tp"
                    ret[i] = tp
                offset[i] = j - i
                hit = True
                break
        if not hit:
            exit_ret = close[i + horizon] / entry - 1.0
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

    Returns
    -------
    pd.DataFrame
        ``label`` (+1/-1/0), ``label_return``, ``exit_offset`` (bars to exit),
        ``exit_reason`` (``tp``/``sl``/``timeout``).  Last ``horizon`` bars per
        symbol are NaN.
    """
    if list(panel.index.names) != list(PANEL_INDEX_NAMES):
        raise LabelError(f"make_labels expects a {PANEL_INDEX_NAMES} MultiIndex panel")
    if horizon < 1:
        raise LabelError(f"horizon must be >= 1, got {horizon}")
    for name, v in (("tp", tp), ("sl", sl)):
        if v is not None and v <= 0:
            raise LabelError(f"{name} must be a positive fraction or None, got {v}")
    if tp is None and sl is None:
        label_by_terminal = True

    parts: list[pd.DataFrame] = []
    for sym, group in panel.groupby(level="symbol", sort=False):
        gd = group.droplevel("symbol").sort_index()
        one = _label_one(gd, horizon, tp, sl, label_by_terminal)
        one = pd.concat({sym: one}, names=["symbol"]).swaplevel(0, 1)
        parts.append(one)

    out = pd.concat(parts).sort_index()
    out.index.names = list(PANEL_INDEX_NAMES)
    return out


__all__ = ["LabelError", "make_labels"]
