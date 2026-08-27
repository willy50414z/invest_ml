"""Q-6 across the seam: a delisted name's last bars must still get an outcome.

The judge's terminal-fill rule lives in invest_lab (this repo never re-implements
outcome / null / metrics).  What is pinned HERE is the seam behaviour the ML side
depends on:

- with the flag off, entries in a delisted name's final bars silently vanish —
  that is the pre-Q-6 behaviour and the reason the rule exists;
- with the flag on, they come back, settled at the last close, and the null pool
  moves with them;
- a name still trading at the hold-out edge is NOT filled, so the flag can never
  be mistaken for a window-edge policy;
- the request and what it actually applied to are pinned in the provenance
  manifest, because a verdict that used a different exit rule must say so.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from invest_ml.adjudicate.run import adjudicate_masks, adjudicate_masks_pooled

HOLDOUT = ("2024-01-01", "2024-06-30")
HORIZON = "21bar"


def _frame(n_bars: int, *, start: str = "2024-01-01", base: float = 100.0):
    idx = pd.date_range(start, periods=n_bars, freq="1D", tz="UTC")
    close = base + np.arange(n_bars, dtype=float)
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.001,
            "low": close * 0.999,
            "close": close,
            "volume": np.full(n_bars, 1_000.0),
        },
        index=idx,
    )


def _entries_in_last(df: pd.DataFrame, k: int) -> pd.Series:
    """Enter on each of the final *k* bars — the ones Q-6 is about."""
    mask = pd.Series(False, index=df.index)
    mask.iloc[-k:] = True
    return mask


def _adjudicate(df, mask, **kw):
    return adjudicate_masks(
        df,
        mask,
        horizon=HORIZON,
        adjudicate_range=HOLDOUT,
        seed=7,
        signal_id="q6_seam",
        mode="dry",
        b=500,
        **kw,
    )


def test_delisted_tail_entries_vanish_without_the_flag():
    """Pre-Q-6: all 21 entries drop, and the basket has no verdict at all."""
    delisted = _frame(60)  # last bar 2024-02-29, inside the hold-out
    with pytest.raises(ValueError, match="fired zero events"):
        _adjudicate(delisted, _entries_in_last(delisted, 21))


def test_delisted_tail_entries_survive_with_terminal_fill():
    delisted = _frame(60)
    filled = _adjudicate(
        delisted, _entries_in_last(delisted, 21), terminal_fill=True
    )

    assert filled["terminal_filled"] is True
    # every entry but the very last bar (which has no forward bar) is settled
    assert filled["n"] == 20
    last_close = float(delisted["close"].iloc[-1])
    assert filled["outcomes"]["exit_price"].tolist() == pytest.approx(
        [last_close] * 20
    )
    # the null moved with the observed side: every bar but the last is now a
    # pool entry (60 - 1), where the unfilled pool would hold only 60 - 21.
    assert filled["pool_size"] == len(delisted) - 1


def test_a_name_still_trading_at_the_window_edge_is_untouched():
    live = _frame(400)  # runs past 2024-06-30
    mask = pd.Series(False, index=live.index)
    mask.iloc[100:140] = True
    plain = _adjudicate(live, mask)
    asked = _adjudicate(live, mask, terminal_fill=True)

    assert asked["terminal_filled"] is False
    assert asked["n"] == plain["n"]
    assert asked["p_value"] == plain["p_value"]


def test_manifest_pins_the_exit_rule_that_produced_the_verdict():
    delisted = _frame(60)
    filled = _adjudicate(delisted, _entries_in_last(delisted, 21), terminal_fill=True)
    params = filled["manifest"]["params"]
    assert params["terminal_fill"] is True
    assert params["terminal_filled"] is True


def test_pooled_fills_only_the_delisted_member():
    live = _frame(400)
    dead = _frame(60, base=50.0)
    frames = {"LIVE": live, "DEAD": dead}
    masks = {"LIVE": _entries_in_last(live.iloc[:200], 21).reindex(
        live.index, fill_value=False
    ), "DEAD": _entries_in_last(dead, 21)}

    filled = adjudicate_masks_pooled(
        frames, masks, horizon=HORIZON, adjudicate_range=HOLDOUT, seed=7,
        signal_id="q6_pooled", mode="dry", phase="holdout",
        holdout_range=HOLDOUT, b=500, terminal_fill=True,
    )
    assert filled["terminal_symbols"] == ["DEAD"]
    assert filled["manifest"]["params"]["terminal_symbols"] == ["DEAD"]


def test_pre_sliced_frames_warn_that_the_flag_is_measuring_the_window_edge():
    a = _frame(60)
    b = _frame(60, base=50.0)
    frames = {"A": a, "B": b}
    masks = {"A": _entries_in_last(a, 21), "B": _entries_in_last(b, 21)}
    with pytest.warns(UserWarning, match="all 2 symbols were treated as terminal"):
        adjudicate_masks_pooled(
            frames, masks, horizon=HORIZON, adjudicate_range=HOLDOUT, seed=7,
            signal_id="q6_presliced", mode="dry", phase="holdout",
            holdout_range=HOLDOUT, b=500, terminal_fill=True,
        )
