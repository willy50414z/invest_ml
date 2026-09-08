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

#: The skill axis.  "Top X% of outcomes" is a *filtering* model: it grants the
#: selector perfect avoidance of everything below the cut and then makes it
#: choose at random above it.  Real rankers make false positives, so each point
#: is still an upper bound for that level of selectivity -- but a far tighter one
#: than the clairvoyant ceiling, and one that maps onto a question worth asking:
#: how selective must the model become before the gate is reachable?
#: ``1.0`` is the zero-skill anchor: pick uniformly at random from every
#: candidate.
SKILL_LEVELS = (0.001, 0.005, 0.01, 0.02, 0.05, 0.10, 0.20, 0.35, 0.50, 1.0)

#: Three draws per level, reported as the median.  Random selection inside the
#: band is itself noisy, and a single draw would let that noise read as skill.
SKILL_SEEDS = (1, 2, 3)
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


def outcome_percentile(entries: pd.DataFrame) -> pd.Series:
    """Rank each row's realised outcome against the SAME DAY's other candidates.

    Cross-sectional by date because that is the choice actually being made: of
    everything available today, which do I take?  Ranking against the whole
    window instead would let a selector look skilful merely for trading in good
    months, which is a different (and easier) ability.

    ``1.0`` is the best outcome available that day.
    """
    return entries.groupby(level="date")["score"].rank(pct=True, method="average")


def skill_entries(
    entries: pd.DataFrame, top_fraction: float, seed: int
) -> pd.DataFrame:
    """Keep the top ``top_fraction`` of each day's outcomes, then score at random.

    The random score is what makes this a skill *level* rather than a second
    oracle: the selector is granted the ability to stay inside the band, and
    nothing more.  Sorting by the true outcome inside the band would smuggle the
    clairvoyant back in and the curve would collapse onto the ceiling.
    """
    if not 0.0 < top_fraction <= 1.0:
        raise CeilingError(f"top_fraction must be in (0, 1], got {top_fraction}")
    keep = outcome_percentile(entries) > (1.0 - top_fraction)
    band = entries[keep]
    if band.empty:
        raise CeilingError(f"no rows in the top {top_fraction:.1%} band")
    rng = np.random.default_rng(seed)
    out = band.copy()
    out["score"] = rng.random(len(band))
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


def skill_curve(
    labels: pd.DataFrame,
    closes: pd.DataFrame,
    window: Window,
    *,
    slots: int,
    fee: float,
) -> list[dict[str, Any]]:
    """CAGR as a function of how selective the model would have to be."""
    from invest_ml.train.portfolio import simulate

    entries = oracle_entries(labels, closes, window)
    windowed = closes.loc[window.mask(pd.DatetimeIndex(closes.index))]

    rows: list[dict[str, Any]] = []
    for level in SKILL_LEVELS:
        books = []
        for seed in SKILL_SEEDS:
            band = skill_entries(entries, level, seed)
            book = simulate(band, windowed, slots=slots, fee=fee)
            books.append(book)
        cagrs = sorted(b.cagr for b in books)
        rows.append(
            {
                "top_fraction": level,
                "slots": slots,
                "fee": fee,
                "candidate_rows": int(len(skill_entries(entries, level, SKILL_SEEDS[0]))),
                "cagr_median": round(cagrs[len(cagrs) // 2], 6),
                "cagr_min": round(cagrs[0], 6),
                "cagr_max": round(cagrs[-1], 6),
                "max_drawdown_median": round(
                    sorted(b.max_drawdown for b in books)[len(books) // 2], 6
                ),
                "trades_median": sorted(len(b.trades) for b in books)[len(books) // 2],
                "win_rate_median": sorted(
                    (b.win_rate if b.win_rate is not None else 0.0) for b in books
                )[len(books) // 2],
            }
        )
    return rows


def locate(curve: Sequence[Mapping[str, Any]], target_cagr: float) -> dict[str, Any]:
    """Which selectivity band brackets a given CAGR.

    Reported as a bracket, never interpolated: the curve has ten points and three
    draws each, and a smooth-looking number between them would claim a precision
    this does not have.
    """
    ordered = sorted(curve, key=lambda r: r["top_fraction"])
    above = [r for r in ordered if r["cagr_median"] >= target_cagr]
    if not above:
        return {"target_cagr": target_cagr, "reachable": False}
    loosest = max(above, key=lambda r: r["top_fraction"])
    tighter = [r for r in ordered if r["top_fraction"] > loosest["top_fraction"]]
    return {
        "target_cagr": target_cagr,
        "reachable": True,
        "loosest_band_that_clears": loosest["top_fraction"],
        "next_band_misses": tighter[0]["top_fraction"] if tighter else None,
        "cagr_at_loosest": loosest["cagr_median"],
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


#: The best CAGR any of the 24 screened cells actually achieved, and the gate it
#: missed.  Both are quoted so the curve can be read against something real.
OBSERVED_BEST_CAGR = 0.0767
SKILL_LABEL = {"horizon": 20, "tp": 0.10, "sl": 0.05}
SKILL_WINDOW = "evaluate_2022_2023"
SKILL_SLOTS = (10, 40)


#: Deciles of the day's eligible set, plus a finer split of the top decile --
#: the ceiling run showed the oracle's returns are dominated by rare gaps, so the
#: last 10% is where any concentration would hide.
MAGNITUDE_BANDS = (
    (0.0, 0.1), (0.1, 0.2), (0.2, 0.3), (0.3, 0.4), (0.4, 0.5),
    (0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9),
    (0.9, 0.95), (0.95, 0.99), (0.99, 1.0),
)


def run_magnitude(
    tier_name: str = "mid_small", *, data_root: str | Path | None = None
) -> dict[str, Any]:
    """What is a row at each percentile of the day actually worth?

    Rank says which rows are better; it cannot say by how much.  Trial 27 moved
    the model's average signal from the 44.5th to the 59.8th percentile and bought
    almost nothing, which is only explicable if the value is not spread evenly
    across the ranks.  This measures that directly, under the official conditions
    so the numbers sit next to trial 27's rather than in another world.

    No model is used: the fit that ``prepare_arm`` performs is incidental and its
    scores are never read.  No threshold, no selection, no gate -- so no trial.
    """
    from invest_ml.train.mvp_step2 import EVALUATE, LABEL, SELECT, TRAIN
    from invest_ml.train.mvp_run import prepare_arm
    from invest_ml.train.trial26_rank_alignment import (
        daily_percentile,
        official_eligible,
        realised_return,
    )

    descriptor = build_descriptor(TIERS[tier_name], data_root=data_root)
    ctx = prepare_arm(
        descriptor,
        label=LABEL,
        train=TRAIN,
        select=SELECT,
        evaluate=EVALUATE,
        seed=7,
        data_root=data_root,
    )
    choices = official_eligible(ctx, descriptor)
    returns = realised_return(choices, ctx.closes)
    keep = returns.notna()
    returns = returns[keep]
    pct = daily_percentile(returns)
    print(f"eligible rows={len(returns)} days={len(pct.groupby(level='date'))}")

    # Two different questions, and conflating them is easy: "share of gross
    # gains" counts only winning rows, while "net contribution" is mean x rows and
    # can be negative.  The net total across ALL bands is near zero, so a share of
    # it is badly conditioned -- the well-posed version is the share within the
    # upper half, which is what a selector would actually be choosing from.
    total_gain = float(returns[returns > 0].sum())
    upper_net = float(returns[pct > 0.5].sum())
    bands = []
    for lo, hi in MAGNITUDE_BANDS:
        inside = (pct > lo) & (pct <= hi) if lo > 0 else (pct <= hi)
        chunk = returns[inside]
        if chunk.empty:
            bands.append({"band": [lo, hi], "undefined": "empty"})
            continue
        gains = float(chunk[chunk > 0].sum())
        bands.append(
            {
                "band": [lo, hi],
                "rows": int(len(chunk)),
                "mean_return": round(float(chunk.mean()), 6),
                "median_return": round(float(chunk.median()), 6),
                "share_of_gross_gains": round(gains / total_gain, 6) if total_gain else None,
                "net_contribution": round(float(chunk.sum()), 4),
                "share_of_upper_half_net": (
                    round(float(chunk.sum()) / upper_net, 6)
                    if upper_net and lo >= 0.5
                    else None
                ),
            }
        )

    # What an "everything above this percentile" selector would average, which is
    # the shape a rank target can actually deliver.
    cumulative = []
    for floor in (0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99):
        chunk = returns[pct > floor]
        cumulative.append(
            {
                "above_percentile": floor,
                "rows": int(len(chunk)),
                "mean_return": round(float(chunk.mean()), 6) if len(chunk) else None,
            }
        )

    return {
        "schema": SCHEMA,
        "purpose": "magnitude_structure",
        "not_a_verdict": True,
        "promotion_eligible": False,
        "decision_use": "kill_only",
        "counts_as_trial": False,
        "reading": (
            "How much a row at each rank is worth, under the official clock and "
            "membership. It says what a rank-based target can deliver at best; it "
            "does not evaluate any model and selects nothing."
        ),
        "created_at": _compact_utc(),
        "code": _git_state(),
        "config": {
            "tier": descriptor["tier"],
            "tier_members_sha256": descriptor["members_sha256"],
            "label": dict(LABEL),
            "evaluate": EVALUATE.as_dict(),
            "entry_delay": 1,
            "bands": [list(b) for b in MAGNITUDE_BANDS],
        },
        "rows": int(len(returns)),
        "upper_half_net": round(upper_net, 4),
        "row_weighting_caveat": (
            "Band means are row-equal-weighted. Rows on the same day are heavily "
            "correlated and h20 outcomes overlap across days, so these are not "
            "independent observations; any interval or monotonicity claim needs a "
            "date/block sampling unit."
        ),
        "bands": bands,
        "above_percentile": cumulative,
    }


def run_skill_curve(
    tier_name: str = "mid_small", *, data_root: str | Path | None = None
) -> dict[str, Any]:
    """The graded version: how selective must the model be, in units it can be judged in.

    Only the MVP-L label and the window whose 24 cells are on record, because the
    curve is only useful next to results that exist.
    """
    descriptor = build_descriptor(TIERS[tier_name], data_root=data_root)
    members = union_members(descriptor)
    panel = build_panel(
        members, start=PANEL_START, end=PANEL_END, require_chip=False, data_root=data_root
    )
    closes = panel["close"].unstack("symbol")
    labels = make_labels(
        panel,
        horizon=int(SKILL_LABEL["horizon"]),
        tp=SKILL_LABEL["tp"],
        sl=SKILL_LABEL["sl"],
        entry_delay=0,
    )
    window = WINDOWS[SKILL_WINDOW]

    curves: dict[str, Any] = {}
    for slots in SKILL_SLOTS:
        for fee in FEES:
            key = f"s{slots}_fee{fee}"
            curve = skill_curve(labels, closes, window, slots=slots, fee=fee)
            curves[key] = {
                "curve": curve,
                "to_clear_gate": locate(curve, GATES["min_cagr"]),
                "to_match_observed_best": locate(curve, OBSERVED_BEST_CAGR),
            }
            print(f"  {key}")
            for row in curve:
                print(
                    f"    top {row['top_fraction']:>6.1%}  cagr={row['cagr_median']:+9.4f}  "
                    f"[{row['cagr_min']:+.4f},{row['cagr_max']:+.4f}]  "
                    f"dd={row['max_drawdown_median']:+.4f}  trades={row['trades_median']:5d}  "
                    f"win={row['win_rate_median']:.3f}"
                )

    return {
        "schema": SCHEMA,
        "purpose": "feasibility_skill_curve",
        "not_a_verdict": True,
        "promotion_eligible": False,
        "decision_use": "kill_only",
        "counts_as_trial": False,
        "reading": (
            "Each point grants the selector perfect avoidance of everything below "
            "the cut and random choice above it, so every point remains an upper "
            "bound for that selectivity. It says how selective a model must "
            "become for the gate to be reachable -- it does not say any model can "
            "get there, and must not be used to pick a label or slot count."
        ),
        "created_at": _compact_utc(),
        "code": _git_state(),
        "config": {
            "tier": descriptor["tier"],
            "tier_members_sha256": descriptor["members_sha256"],
            "label": dict(SKILL_LABEL),
            "window": window.as_dict(),
            "slots": list(SKILL_SLOTS),
            "fees": list(FEES),
            "skill_levels": list(SKILL_LEVELS),
            "skill_seeds": list(SKILL_SEEDS),
            "gates": dict(GATES),
            "observed_best_cagr": OBSERVED_BEST_CAGR,
            "entry_delay": 0,
        },
        "curves": curves,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="feasibility ceiling (not a trial)")
    parser.add_argument("--tier", default="mid_small", choices=sorted(TIERS))
    parser.add_argument("--mode", default="ceiling", choices=("ceiling", "skill-curve", "magnitude"))
    parser.add_argument("--data-root", default=None)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    if args.mode == "magnitude":
        payload = run_magnitude(args.tier, data_root=args.data_root)
        default_name = "-feasibility-magnitude.json"
    elif args.mode == "skill-curve":
        payload = run_skill_curve(args.tier, data_root=args.data_root)
        default_name = "-feasibility-skill-curve.json"
    else:
        payload = run_ceiling(args.tier, data_root=args.data_root)
        default_name = "-feasibility-ceiling.json"
    out = (
        Path(args.out)
        if args.out
        else OUTPUT_ROOT / f"{payload['created_at'][:8]}Z{default_name}"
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
    "OBSERVED_BEST_CAGR",
    "SKILL_LEVELS",
    "SKILL_SEEDS",
    "locate",
    "outcome_percentile",
    "run_magnitude",
    "run_skill_curve",
    "skill_curve",
    "skill_entries",
    "SCHEMA",
    "SLOTS",
    "WINDOWS",
    "CeilingError",
    "ceiling_for",
    "main",
    "oracle_entries",
    "run_ceiling",
]
