"""What could a clairvoyant selector earn here? The ceiling, not a strategy.

Twenty-five trials have gone into ranking quality.  None has asked the prior
question: given this label structure, this universe, this cost and this capital
constraint, **is the gate reachable at all?**  A screen that fails might be a bad
model or an impossible target, and those call for opposite next steps.

The oracle
----------
``simulate`` fills slots highest-``score``-first.  So the ceiling needs no new
simulation logic and cannot drift from the real one: hand the same simulator
every eligible row, with ``score`` set to the return that row actually went on to
realise.  It then picks the best available outcomes, still one position per
symbol, still bounded by slots and cash, still marked daily, still paying the
same fee.  Nothing about the book's mechanics is relaxed -- only the choosing.

How to read it
--------------
The number is unreachable by construction; no model can see exit prices at entry.
Its use is one-directional:

* ceiling **below** a gate  -> that gate is unreachable under this configuration,
  and no amount of feature engineering changes it.  Decisive.
* ceiling **far above** the screens -> the gap really is ranking quality, and
  modelling effort is not obviously wasted.

``decision_use = kill_only``: a configuration whose ceiling clears the gate is
**not** thereby endorsed, and this output must never be used to pick which label
or slot count to adopt.  Choosing a configuration because its ceiling looked best
is selection on outcome data, and would need its own pre-registration.

This is not a trial.  No model is fitted, no threshold is chosen, nothing is
promoted, and the trial count does not move.  It characterises the opportunity
set the way a volatility estimate does.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from invest_ml.feature.labels import make_labels
from invest_ml.feature.panel import build_panel
from invest_ml.feature.pit_universe import union_members
from invest_ml.train.mvp_run import GATES, MvpRunError, Window, _compact_utc, _git_state
from invest_ml.train.mvp_step2 import TIERS, build_descriptor

SCHEMA = "invest_ml.feasibility_ceiling/v1"
OUTPUT_ROOT = Path(__file__).resolve().parents[2] / "notes" / "mvp-runs"

#: The label variants the MVP has already screened, so the ceiling is quoted
#: against configurations whose realised results are on record.
LABELS: tuple[dict[str, Any], ...] = (
    {"horizon": 10, "tp": 0.06, "sl": 0.06},
    {"horizon": 20, "tp": 0.10, "sl": 0.05},
    {"horizon": 40, "tp": 0.20, "sl": 0.10},
    {"horizon": 60, "tp": 0.30, "sl": 0.15},
)

SLOTS = (10, 20, 40)
FEES = (0.005, GATES["stress_fee"])

WINDOWS = {
    "evaluate_2022_2023": Window("2022-02-01", "2023-12-31"),
    "train_era_2015_2020": Window("2015-01-01", "2020-12-31"),
}

PANEL_START = "2015-01-01"
PANEL_END = "2023-12-31"


class CeilingError(RuntimeError):
    """The ceiling cannot be computed honestly on these inputs."""


def oracle_entries(
    labels: pd.DataFrame, closes: pd.DataFrame, window: Window
) -> pd.DataFrame:
    """Every row that could be opened and closed inside ``window``, scored by hindsight.

    ``score`` is the gross return the position goes on to realise, which is the
    only place clairvoyance enters.  The simulator's own arithmetic then decides
    the fill price, the exit price and the fee, so the ceiling is computed under
    exactly the rules the gates are judged on.

    The oracle chooses at the bar it opens on: it has no signal, so it has no
    signal-to-fill lag.  That makes it a bound on execution too, which is the
    point -- a bound has to be generous to be worth anything.
    """
    if closes.empty:
        raise CeilingError("no prices in window")
    dates = pd.DatetimeIndex(closes.index)
    position_of_date = {d: i for i, d in enumerate(dates)}
    last = len(dates) - 1

    frame = labels.loc[labels["exit_offset"].notna()].copy()
    in_window = window.mask(pd.DatetimeIndex(frame.index.get_level_values("date")))
    frame = frame[in_window]
    if frame.empty:
        raise CeilingError("no labelled rows inside the window")

    entry_dates = frame.index.get_level_values("date")
    symbols = frame.index.get_level_values("symbol")
    offsets = frame["exit_offset"].to_numpy().astype(int)

    scores = np.full(len(frame), np.nan)
    keep = np.zeros(len(frame), dtype=bool)
    col_of = {s: i for i, s in enumerate(closes.columns)}
    values = closes.to_numpy()

    for n, (date, symbol, offset) in enumerate(zip(entry_dates, symbols, offsets)):
        i = position_of_date.get(date)
        j = col_of.get(symbol)
        # A row is only a candidate if the whole trade fits inside the window --
        # the same rule the screen applies, so the two are comparable.
        if i is None or j is None or i + offset > last:
            continue
        entry_price = values[i, j]
        exit_price = values[i + offset, j]
        if not (np.isfinite(entry_price) and entry_price > 0):
            continue
        if not (np.isfinite(exit_price) and exit_price > 0):
            continue
        scores[n] = exit_price / entry_price - 1.0
        keep[n] = True

    out = pd.DataFrame(
        {"score": scores[keep], "exit_offset": offsets[keep]},
        index=frame.index[keep],
    )
    if out.empty:
        raise CeilingError("no tradeable rows after price checks")
    return out


def _gate_verdict(cagr: float, drawdown: float, stressed_cagr: float) -> dict[str, Any]:
    """The three MVP gates, unchanged, applied to the ceiling instead of a screen."""
    gates = {
        "cagr_at_least": {
            "threshold": GATES["min_cagr"],
            "observed": round(cagr, 6),
            "clears": cagr >= GATES["min_cagr"],
        },
        "drawdown_no_worse_than": {
            "threshold": GATES["max_drawdown"],
            "observed": round(drawdown, 6),
            "clears": drawdown >= GATES["max_drawdown"],
        },
        "positive_at_stress_fee": {
            "threshold": GATES["stress_fee"],
            "observed": round(stressed_cagr, 6),
            "clears": stressed_cagr > 0,
        },
    }
    return {
        "per_gate": gates,
        "all_clear": all(g["clears"] for g in gates.values()),
    }


def ceiling_for(
    labels: pd.DataFrame,
    closes: pd.DataFrame,
    window: Window,
    *,
    slots: int,
) -> dict[str, Any]:
    """One (label, window, slots) cell at both the research and stress fee."""
    from invest_ml.train.portfolio import simulate

    entries = oracle_entries(labels, closes, window)
    windowed = closes.loc[window.mask(pd.DatetimeIndex(closes.index))]

    results = {}
    for fee in FEES:
        book = simulate(entries, windowed, slots=slots, fee=fee)
        results[f"fee_{fee}"] = {
            "cagr": round(book.cagr, 6),
            "max_drawdown": round(book.max_drawdown, 6),
            "trades": len(book.trades),
            "win_rate": book.win_rate,
        }

    base = results[f"fee_{FEES[0]}"]
    stressed = results[f"fee_{FEES[1]}"]
    return {
        "slots": slots,
        "candidate_rows": int(len(entries)),
        "results": results,
        "gates": _gate_verdict(
            base["cagr"], base["max_drawdown"], stressed["cagr"]
        ),
    }


def run_ceiling(
    tier_name: str = "mid_small", *, data_root: str | Path | None = None
) -> dict[str, Any]:
    descriptor = build_descriptor(TIERS[tier_name], data_root=data_root)
    members = union_members(descriptor)
    if not members:
        raise CeilingError("tier descriptor has no members")

    panel = build_panel(
        members,
        start=PANEL_START,
        end=PANEL_END,
        require_chip=False,
        data_root=data_root,
    )
    closes = panel["close"].unstack("symbol")
    print(f"panel: {len(panel)} rows, {len(members)} symbols")

    cells: list[dict[str, Any]] = []
    for label in LABELS:
        # entry_delay=0: the oracle picks the bar it opens on.  With no signal
        # there is nothing to lag, and a bound should be generous.
        labels = make_labels(
            panel,
            horizon=int(label["horizon"]),
            tp=label.get("tp"),
            sl=label.get("sl"),
            entry_delay=0,
        )
        tag = f"h{label['horizon']}_tp{int(label['tp'] * 100)}_sl{int(label['sl'] * 100)}"
        for window_name, window in WINDOWS.items():
            for slots in SLOTS:
                cell = ceiling_for(labels, closes, window, slots=slots)
                cell.update({"label": dict(label), "label_tag": tag, "window": window_name})
                base = cell["results"][f"fee_{FEES[0]}"]
                print(
                    f"  {tag:18} {window_name:20} s{slots:<3} "
                    f"cagr={base['cagr']:+.4f} dd={base['max_drawdown']:+.4f} "
                    f"trades={base['trades']:6d} clears={cell['gates']['all_clear']}"
                )
                cells.append(cell)

    return {
        "schema": SCHEMA,
        "purpose": "feasibility_ceiling",
        "not_a_verdict": True,
        "promotion_eligible": False,
        "decision_use": "kill_only",
        "counts_as_trial": False,
        "reading": (
            "An upper bound computed with hindsight scores under the unchanged "
            "capital, cost and mark-to-market rules. Unreachable by any model. A "
            "ceiling below a gate proves that gate unreachable for that "
            "configuration; a configuration whose ceiling clears a gate is NOT "
            "thereby endorsed, and picking a configuration because its ceiling "
            "looked best would be selection on outcome data."
        ),
        "created_at": _compact_utc(),
        "code": _git_state(),
        "config": {
            "tier": descriptor["tier"],
            "tier_members_sha256": descriptor["members_sha256"],
            "labels": [dict(l) for l in LABELS],
            "slots": list(SLOTS),
            "fees": list(FEES),
            "gates": dict(GATES),
            "windows": {k: v.as_dict() for k, v in WINDOWS.items()},
            "panel": {"start": PANEL_START, "end": PANEL_END},
            "entry_delay": 0,
        },
        "cells": cells,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="feasibility ceiling (not a trial)")
    parser.add_argument("--tier", default="mid_small", choices=sorted(TIERS))
    parser.add_argument("--data-root", default=None)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    payload = run_ceiling(args.tier, data_root=args.data_root)
    out = (
        Path(args.out)
        if args.out
        else OUTPUT_ROOT / f"{payload['created_at'][:8]}Z-feasibility-ceiling.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main tests
    raise SystemExit(main())


__all__ = [
    "LABELS",
    "SCHEMA",
    "SLOTS",
    "WINDOWS",
    "CeilingError",
    "ceiling_for",
    "main",
    "oracle_entries",
    "run_ceiling",
]
