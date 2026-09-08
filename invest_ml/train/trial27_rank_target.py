"""Trial 27: train on "top half of the day's realised returns" instead of "hit TP first".

Pre-registered in ``notes/mvp-runs/preregistration-trial27-rank-target.md``,
committed before this driver ran.  Counted ``26 -> 27``.

Why
---
Trial 26 found the same signals carry a +16-18pp lift on ``label > 0`` and rank
*below* the day's median realised return (``U = 0.4612``).  The model is good at
predicting "touched +10% before -5%", and that is not the same as picking a fat
trade.  This changes exactly one thing -- the training target -- to see whether
the objective was the problem.

Not "one bit" changed
---------------------
Before H-10 the official split had no purge, so training labels reached into the
select year.  That is fixed now, which means the control here is a **commonly
corrected** baseline, not the baseline that produced the 35 records on disk.
Those records are pre-purge and cannot serve as this trial's control.

The shared row mask
-------------------
Both arms train on **exactly** the same rows.  A row earns a rank only if it
could really have been traded -- next tradeable bar, in the tier that year, a
resolvable outcome, and a full follow-up inside the train segment.  Rows that
earn no rank are dropped from *both* arms, because a control trained on a
different population is not a control.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pandas as pd

from invest_ml.train.mvp_run import (
    EXECUTION_ENTRY_DELAY,
    EXPECTED_CELLS,
    EXPECTED_SEEDS,
    GATES,
    SPLIT_POLICY,
    MvpRunError,
    _compact_utc,
    _fit_predict,
    _git_state,
    _shift_entries_one_bar,
    prepare_arm,
    screen_config,
)
from invest_ml.train.mvp_step2 import (
    EVALUATE,
    FEE,
    LABEL,
    SELECT,
    TIERS,
    TRAIN,
    build_descriptor,
)
from invest_ml.train.trial26_rank_alignment import (
    daily_percentile,
    official_eligible,
    realised_return,
)

SCHEMA = "invest_ml.rank_target/v1"
PREREGISTRATION = "notes/mvp-runs/preregistration-trial27-rank-target.md"
OUTPUT_ROOT = Path(__file__).resolve().parents[2] / "notes" / "mvp-runs"

TRIAL_COUNT = "26 -> 27"
ARMS = ("baseline", "challenger")
PRIMARY_Q = 0.99


class Trial27Error(RuntimeError):
    """The trial cannot produce an honest record."""


def _digest_index(index: pd.MultiIndex) -> str:
    hasher = hashlib.sha256()
    for date, symbol in index:
        hasher.update(f"{pd.Timestamp(date).date()}|{symbol}\n".encode("utf-8"))
    return hasher.hexdigest()


def train_outcome_ranks(
    ctx, descriptor: Mapping[str, Any], closes_all: pd.DataFrame
) -> pd.Series:
    """Percentile of each training row's realised return among that open bar's peers.

    The denominator is the pre-threshold choice set: what the model could really
    have bought that day.  No score, no quantile, no allocation -- applying any of
    those would rank a row against a set it was already selected into.

    Indexed back on the **decision** row, because that is what the model is
    trained on; the ranking happens on the **open** bar, because that is where
    the alternatives actually competed.
    """
    train_rows = ctx.joined[ctx.train_mask]
    if train_rows.empty:
        raise Trial27Error("training segment is empty after purging")

    frame = pd.DataFrame(
        {
            "score": np.zeros(len(train_rows)),
            "exit_offset": train_rows["exit_offset"].to_numpy(),
            "decision_date": train_rows.index.get_level_values("date"),
        },
        index=train_rows.index,
    )
    opened = _shift_entries_one_bar(frame, ctx.panel)
    if opened.empty:
        raise Trial27Error("no training row could be shifted to a tradeable bar")

    membership = {int(k): set(v) for k, v in descriptor["membership"].items()}
    dates = opened.index.get_level_values("date")
    symbols = opened.index.get_level_values("symbol")
    opened = opened[
        np.array([s in membership.get(d.year, set()) for d, s in zip(dates, symbols)])
    ]
    if opened.empty:
        raise Trial27Error("no training row is in its tier on the open bar")

    returns = realised_return(opened, closes_all)
    keep = returns.notna()
    opened, returns = opened[keep], returns[keep]

    # Days with a single candidate carry no ranking information: the only row is
    # simultaneously the best and the worst available.
    sizes = returns.groupby(level="date").transform("size")
    opened, returns = opened[sizes >= 2], returns[sizes >= 2]
    if opened.empty:
        raise Trial27Error("no open bar has two or more candidates")

    pct = daily_percentile(returns)
    return pd.Series(
        pct.to_numpy(),
        index=pd.MultiIndex.from_arrays(
            [opened["decision_date"].to_numpy(), opened.index.get_level_values("symbol")],
            names=["date", "symbol"],
        ),
    )


def shared_targets(
    ctx, descriptor: Mapping[str, Any], closes_all: pd.DataFrame
) -> dict[str, Any]:
    """One frozen training mask, two targets over it.

    A row without a rank is dropped from **both** arms.  Letting the baseline keep
    rows the challenger never saw would make the comparison a mixture of "new
    target" and "different training population", and no result could be
    attributed to either.
    """
    ranks = train_outcome_ranks(ctx, descriptor, closes_all)
    ranks = ranks[~ranks.index.duplicated(keep="first")]

    common = ctx.joined.index.isin(ranks.index) & ctx.train_mask
    if not common.any():
        raise Trial27Error("no row survives into the shared training mask")

    aligned = ranks.reindex(ctx.joined.index[common])
    baseline = (ctx.joined["label"][common] > 0).astype(int)
    challenger = (aligned > 0.5).astype(int)

    return {
        "mask": common,
        "targets": {
            "baseline": pd.Series(baseline.to_numpy(), index=ctx.joined.index[common]),
            "challenger": pd.Series(
                challenger.to_numpy(), index=ctx.joined.index[common]
            ),
        },
        "row_mask_sha256": _digest_index(ctx.joined.index[common]),
        "rows": int(common.sum()),
        "dropped_from_train": int(int(ctx.train_mask.sum()) - int(common.sum())),
        "positive_rate": {
            "baseline": float(baseline.mean()),
            "challenger": float(challenger.mean()),
        },
    }


def fit_arm(ctx, shared: Mapping[str, Any], arm: str, seed: int):
    """Same features, same rows, same hyperparameters -- only ``y`` differs."""
    x = ctx.joined[ctx.feature_columns]
    y = pd.Series(0, index=ctx.joined.index)
    y.loc[shared["targets"][arm].index] = shared["targets"][arm].to_numpy()
    model = _fit_predict(x, y, shared["mask"], seed)
    return replace(
        ctx,
        seed=seed,
        proba=pd.Series(model.predict_proba(x)[:, 1], index=ctx.joined.index),
    )


def _cell_key(q: float, slots: int) -> str:
    return f"q{int(q * 100)}_s{slots}"


def allocation_disclosure(
    ctx, descriptor: Mapping[str, Any], *, threshold_q: float, slots: int, fee: float
) -> dict[str, Any]:
    """The pre-registered disclosures: does allocation raise what actually trades?

    ``allocation_disclosure_only``.  It **cannot** separate "the target was right"
    from "the threshold sat in the right place": a fill also depends on open
    positions, free slots, the one-position-per-symbol rule and the order signals
    arrive in.  Reported because the pre-registration requires it, flagged
    because it does not identify what it might look like it identifies.

    The percentile denominator is the day's whole official choice set, not the
    offered signals -- ranking inside the offered set would only say which of the
    model's own picks was best.
    """
    from invest_ml.train.portfolio import simulate

    choices = official_eligible(ctx, descriptor)
    returns = realised_return(choices, ctx.closes)
    keep = returns.notna()
    choices, returns = choices[keep], returns[keep]
    pct = daily_percentile(returns)

    threshold = float(ctx.proba[ctx.select_mask].quantile(threshold_q))
    offered = choices["proba"].to_numpy() >= threshold
    if not offered.any():
        return {"undefined": "no row cleared the threshold"}

    entries = pd.DataFrame(
        {
            "score": choices["proba"].to_numpy()[offered],
            "exit_offset": choices["exit_offset"].to_numpy()[offered],
        },
        index=choices.index[offered],
    )
    book = simulate(entries, ctx.closes, slots=slots, fee=fee)
    filled = {(pd.Timestamp(t.entry_date), t.symbol) for t in book.trades}

    u_offered = pct[offered]
    is_filled = np.array([k in filled for k in u_offered.index])
    dates = u_offered.index.get_level_values("date")

    per_day_offered = u_offered.groupby(level="date").mean()
    per_day_filled = u_offered[is_filled].groupby(level="date").mean()
    both = per_day_offered.index.intersection(per_day_filled.index)

    # score vs outcome rank inside the offered set, per day.  Without it a
    # positive D_fill is only allocation-associated and cannot be credited to the
    # score at all.
    spearman_days = []
    frame = pd.DataFrame({"score": choices["proba"].to_numpy()[offered],
                          "pct": u_offered.to_numpy()}, index=u_offered.index)
    for _date, chunk in frame.groupby(level="date"):
        if len(chunk) < 2:
            continue
        rs = chunk["score"].rank()
        rp = chunk["pct"].rank()
        if rs.std() == 0 or rp.std() == 0:
            continue
        spearman_days.append(float(rs.corr(rp)))

    years = pd.Index(dates).year
    by_year = {
        str(int(y)): {
            "offered": int((years == y).sum()),
            "signal_bearing_days": int(
                len(pd.Index(dates[years == y]).unique())
            ),
        }
        for y in sorted(set(years))
    }

    return {
        "note": (
            "allocation_disclosure_only; cannot identify target-vs-threshold on "
            "its own because fills also depend on held positions, free slots, "
            "the one-position-per-symbol rule and signal arrival order"
        ),
        "U_offered": float(per_day_offered.mean()),
        "U_filled": float(per_day_filled.mean()) if len(per_day_filled) else None,
        "D_fill": (
            float((per_day_filled[both] - per_day_offered[both]).mean())
            if len(both)
            else None
        ),
        "days_offered": int(len(per_day_offered)),
        "days_with_a_fill": int(len(per_day_filled)),
        "score_vs_outcome_rank_spearman": {
            "mean": float(np.mean(spearman_days)) if spearman_days else None,
            "days": len(spearman_days),
        },
        "by_year": by_year,
    }


def run_trial(
    tier_name: str = "mid_small", *, data_root: str | Path | None = None
) -> dict[str, Any]:
    descriptor = build_descriptor(TIERS[tier_name], data_root=data_root)
    base = prepare_arm(
        descriptor,
        label=LABEL,
        train=TRAIN,
        select=SELECT,
        evaluate=EVALUATE,
        seed=EXPECTED_SEEDS[0],
        data_root=data_root,
    )
    closes_all = base.panel["close"].unstack("symbol")
    shared = shared_targets(base, descriptor, closes_all)
    print(
        f"shared train rows={shared['rows']} "
        f"(dropped {shared['dropped_from_train']}) "
        f"mask={shared['row_mask_sha256'][:12]} "
        f"pos_rate base={shared['positive_rate']['baseline']:.4f} "
        f"chal={shared['positive_rate']['challenger']:.4f}"
    )

    cells: dict[str, dict[str, dict[str, Any]]] = {a: {} for a in ARMS}
    disclosures: dict[str, Any] = {a: {} for a in ARMS}
    for arm in ARMS:
        allocation: dict[str, Any] = {}
        for seed in EXPECTED_SEEDS:
            ctx = fit_arm(base, shared, arm, seed)
            for q, slots in EXPECTED_CELLS:
                allocation[f"{_cell_key(q, slots)}_seed{seed}"] = allocation_disclosure(
                    ctx, descriptor, threshold_q=q, slots=slots, fee=FEE
                )
            for q, slots in EXPECTED_CELLS:
                key = f"{_cell_key(q, slots)}_seed{seed}"
                record = screen_config(
                    ctx,
                    threshold_q=q,
                    slots=slots,
                    fee=FEE,
                    arm=f"{arm}_{key}",
                )
                cells[arm][key] = {
                    "seed": seed,
                    "cell": _cell_key(q, slots),
                    "config_sha256_8": record["config_sha256_8"],
                    "result": record["result"],
                    "result_at_stress_fee": record["result_at_stress_fee"],
                    "gates": record["gates"],
                    "clears_all_gates": record["pass"],
                    "funnel": dict(record["funnel"]),
                    "threshold_value": record["threshold_value"],
                }
            print(
                f"  {arm:11} seed{seed}  "
                + "  ".join(
                    f"{_cell_key(q, s)}={cells[arm][f'{_cell_key(q, s)}_seed{seed}']['result']['cagr']:+.4f}"
                    for q, s in EXPECTED_CELLS
                )
            )
        disclosures[arm] = {
            "cells_clearing_all_gates": sorted(
                k for k, v in cells[arm].items() if v["clears_all_gates"]
            ),
            "allocation": allocation,
        }

    return _assemble(descriptor, base, shared, cells, disclosures)


def paired_deltas(cells: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """``DELTA_CAGR`` and its fixed companions. One named estimand, no picking.

    Averaged over the four cells for each seed, then a median across seeds --
    fixed in advance precisely so a good-looking cell cannot be nominated after
    the fact.
    """
    def delta(field: str, scope: str) -> dict[str, Any]:
        per_seed = []
        for seed in EXPECTED_SEEDS:
            diffs = []
            for q, slots in EXPECTED_CELLS:
                key = f"{_cell_key(q, slots)}_seed{seed}"
                chal = cells["challenger"][key][scope][field]
                base = cells["baseline"][key][scope][field]
                diffs.append(float(chal) - float(base))
            per_seed.append(sum(diffs) / len(diffs))
        ordered = sorted(per_seed)
        return {
            "per_seed": per_seed,
            "median": ordered[len(ordered) // 2],
        }

    return {
        "DELTA_CAGR": delta("cagr", "result"),
        "DELTA_STRESS_CAGR": delta("cagr", "result_at_stress_fee"),
        "DELTA_MAX_DRAWDOWN": delta("max_drawdown", "result"),
        "note": (
            "DELTA_CAGR is disclosure-grade only: however large, it cannot turn "
            "NO-GO into GO. It separates 'no improvement' from 'improved but "
            "still short'."
        ),
    }


def decide(cells: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """GO iff the challenger clears the unchanged gates in at least one fixed cell."""
    clearing = sorted(k for k, v in cells["challenger"].items() if v["clears_all_gates"])
    return {
        "go": bool(clearing),
        "cells_clearing_all_gates": clearing,
        "baseline_cells_clearing_all_gates": sorted(
            k for k, v in cells["baseline"].items() if v["clears_all_gates"]
        ),
        "gates": dict(GATES),
        "note": (
            "The promotable cells were fixed before the run: the four "
            "pre-registered (q, slots) combinations. A cell may not be nominated "
            "after seeing which one passed."
        ),
    }


def _assemble(descriptor, base, shared, cells, disclosures) -> dict[str, Any]:
    decision = decide(cells)
    return {
        "schema": SCHEMA,
        "purpose": "objective_change_screen",
        "not_a_verdict": True,
        "promotion_eligible": False,
        "decision_use": "kill_or_motivate_new_preregistration",
        "counts_as_trial": True,
        "trial_count": TRIAL_COUNT,
        "preregistration": PREREGISTRATION,
        "reading": (
            "One dimension changed: the training target. The control is a "
            "COMMONLY CORRECTED baseline -- the 35 records on disk are pre-purge "
            "(H-10) and are not this trial's control. The evaluation window is "
            "burned for the fourth time, so at most this says whether the new "
            "target is worth continuing, never that it works."
        ),
        "created_at": _compact_utc(),
        "code": _git_state(),
        "config": {
            "tier": descriptor["tier"],
            "tier_members_sha256": descriptor["members_sha256"],
            "split_policy": SPLIT_POLICY,
            "seeds": list(EXPECTED_SEEDS),
            "cells": [list(c) for c in EXPECTED_CELLS],
            "label": dict(LABEL),
            "fee": FEE,
            "gates": dict(GATES),
            "train": TRAIN.as_dict(),
            "select": SELECT.as_dict(),
            "evaluate": EVALUATE.as_dict(),
            "targets": {
                "baseline": "1{label > 0}",
                "challenger": "1{outcome_rank_pct > 0.5}",
            },
            "rank_denominator": (
                "pre-threshold choice set per OPEN bar within the train segment: "
                "next tradeable bar, tier membership on that bar's year, "
                "resolvable outcome, full follow-up inside train; no score, no "
                "quantile, no allocation"
            ),
        },
        "shared_training_rows": {
            "row_mask_sha256": shared["row_mask_sha256"],
            "rows": shared["rows"],
            "dropped_from_train": shared["dropped_from_train"],
            "positive_rate": shared["positive_rate"],
        },
        "data": {"sha256": base.data_sha256, "columns": len(base.feature_columns)},
        "cells": cells,
        "paired": paired_deltas(cells),
        "disclosures": disclosures,
        "decision": decision,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="trial 27: rank target")
    parser.add_argument("--tier", default="mid_small", choices=sorted(TIERS))
    parser.add_argument("--data-root", default=None)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    payload = run_trial(args.tier, data_root=args.data_root)
    out = (
        Path(args.out)
        if args.out
        else OUTPUT_ROOT / f"{payload['created_at'][:8]}Z-trial27-rank-target.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"\nwrote {out}")
    print(json.dumps(payload["decision"], ensure_ascii=False, indent=2))
    print(json.dumps({k: v for k, v in payload["paired"].items() if k != "note"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main tests
    raise SystemExit(main())


__all__ = [
    "ARMS",
    "SCHEMA",
    "Trial27Error",
    "decide",
    "fit_arm",
    "main",
    "allocation_disclosure",
    "paired_deltas",
    "run_trial",
    "shared_targets",
    "train_outcome_ranks",
]
