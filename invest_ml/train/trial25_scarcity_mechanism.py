"""Trial 25: does the price-only pattern lose its edge in the years it grows rare?

Pre-registered in ``notes/mvp-runs/preregistration-trial25-scarcity-mechanism.md``,
committed before this driver ran.  The diagnosis observed that the q99 high-score
group held +17.67pp of lift in 2021 at 1.00% breadth and +0.25pp in 2023 at
0.10%, and proposed that scarcity and failure arrive together -- explicitly as a
hypothesis needing a new trial.  This is that trial.

What it is not
--------------
It is not a verdict, not a tradeable filter, and not a hold-out ticket.  Annual
breadth cannot be known at the start of the year it describes, so nothing here
can decide whether to trade; a pass authorises writing a *further*
pre-registration for a point-in-time policy, nothing more.

Why every quantity is measured on raw rows
------------------------------------------
The diagnosis measured ``label > 0`` success on raw signal rows, not portfolio
win rate, and the portfolio layer would confound the very axis being tested: on
scarce days almost every signal fills, on abundant days slot competition keeps
only the highest-scoring ones.  So this module never imports the simulator, and
a test asserts it.

Why the test is a five-point exact permutation
----------------------------------------------
Five years is the resolution the evidence actually has.  Splitting a per-year
observation into hundreds of daily pseudo-replicates would manufacture power for
a claim the diagnosis never made at that timescale.  ``p_exact`` therefore comes
from all 5! = 120 orderings, and demanding ``<= 0.05`` on five points means
demanding near-perfect rank agreement.  That is deliberate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from itertools import permutations
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from invest_ml.feature.build import build_features, default_feature_spec
from invest_ml.feature.labels import make_labels
from invest_ml.feature.panel import build_panel
from invest_ml.feature.pit_universe import union_members
from invest_ml.train.mvp_run import (
    EXECUTION_ENTRY_DELAY,
    MvpRunError,
    Window,
    _compact_utc,
    _fit_predict,
    _git_state,
)
from invest_ml.train.mvp_step2 import LABEL, TIERS, build_descriptor

SCHEMA = "invest_ml.scarcity_mechanism/v1"
PREREGISTRATION = "notes/mvp-runs/preregistration-trial25-scarcity-mechanism.md"
OUTPUT_ROOT = Path(__file__).resolve().parents[2] / "notes" / "mvp-runs"

TRIAL_COUNT = "24 -> 25"

#: One fold per evaluation year, each fitted on its own expanding history.  The
#: threshold comes from that fold's select year alone -- recomputing it on the
#: evaluation year would re-select the model against the data it is being scored
#: on, which is the freedom the walk-forward exists to remove.
FOLDS: tuple[tuple[int, Window, Window, Window], ...] = tuple(
    (
        year,
        Window("2015-01-01", f"{year - 2}-12-31"),
        Window(f"{year - 1}-01-01", f"{year - 1}-12-31"),
        Window(f"{year}-01-01", f"{year}-12-31"),
    )
    for year in (2017, 2018, 2019, 2020, 2021)
)

SEEDS = (1, 2, 3, 4, 5)
PRIMARY_Q = 0.99
SECONDARY_Q = 0.95

#: Resolution floor, not a sample-size claim.  Thirty rows means one flip moves a
#: proportion by at most 3.33pp; the probe's five-trade cells moved ~20pp per
#: flip.  Rows on the same day, on adjacent days, and in the same market state
#: are heavily dependent, so this must never be read as thirty independent
#: Bernoulli draws -- the inferential unit is the fold, of which there are five.
MIN_SIGNAL_ROWS = 30

ALPHA = 0.05

PANEL_START = "2015-01-01"
PANEL_END = "2021-12-31"


class Trial25Error(RuntimeError):
    """The trial cannot produce an honest record."""


def _row_mask_sha256(index: pd.MultiIndex) -> str:
    hasher = hashlib.sha256()
    for date, symbol in index:
        hasher.update(f"{pd.Timestamp(date).date()}|{symbol}\n".encode("utf-8"))
    return hasher.hexdigest()


def resolution_dates(panel: pd.DataFrame, lookahead: int) -> pd.Series:
    """For each row, the bar its label path finishes on -- ``NaT`` if it runs out.

    ``lookahead`` is ``horizon + entry_delay``: the decision is read off bar
    ``t``, the position opens on ``t+1``, and the barrier scan ends at
    ``t+1+horizon``.  A row therefore consumes bars out to ``t + lookahead``,
    counted on that symbol's own trading calendar rather than the panel's,
    because a symbol that did not trade on a day never had that bar.
    """
    out: list[pd.Series] = []
    for symbol, chunk in panel.groupby(level="symbol", sort=False):
        dates = pd.DatetimeIndex(chunk.index.get_level_values("date"))
        shifted = list(dates[lookahead:]) + [pd.NaT] * min(lookahead, len(dates))
        out.append(pd.Series(shifted[: len(dates)], index=chunk.index))
    if not out:
        return pd.Series(dtype="datetime64[ns]")
    return pd.concat(out).reindex(panel.index)


def segment_mask(
    dates: pd.DatetimeIndex, resolves: pd.Series, window: Window
) -> np.ndarray:
    """Rows a segment may use: decided inside it AND resolved inside it.

    A row whose label path runs past the segment end is excluded even though its
    decision date falls inside.  Keeping it would let a fold's training labels be
    drawn from bars belonging to the next fold's selection or evaluation year --
    the boundary leak that a walk-forward is supposed to close, and the same
    class of error as the execution-clock look-ahead fixed in Amendment A2.
    """
    # Reuse Window.mask rather than re-deriving the bounds: it already fixes the
    # UTC convention the panel index carries, and a second implementation is a
    # second place for that convention to drift.
    decided = window.mask(dates)
    end = pd.Timestamp(window.end, tz="UTC")
    resolved = (resolves.notna() & (resolves <= end)).to_numpy()
    return decided & resolved


def spearman_rho(x: Sequence[float], y: Sequence[float]) -> float:
    """Spearman correlation with midranks for ties."""
    rx = pd.Series(list(x)).rank(method="average").to_numpy()
    ry = pd.Series(list(y)).rank(method="average").to_numpy()
    rx = rx - rx.mean()
    ry = ry - ry.mean()
    denom = float(np.sqrt((rx**2).sum() * (ry**2).sum()))
    if denom == 0.0:
        raise Trial25Error(
            "rank correlation is undefined: one of the two series is constant "
            "across all five folds"
        )
    return float((rx * ry).sum() / denom)


def exact_one_sided_p(x: Sequence[float], y: Sequence[float]) -> dict[str, Any]:
    """One-sided p from every ordering of ``y``, not from an asymptotic formula.

    With five points the normal approximation is meaningless, and the exact
    reference set is small enough to enumerate outright.  The observed ordering
    is one of the 120, so ``p_exact`` can never fall below 1/120.
    """
    observed = spearman_rho(x, y)
    rhos = [spearman_rho(x, list(perm)) for perm in permutations(list(y))]
    at_least = sum(1 for r in rhos if r >= observed - 1e-12)
    return {
        "rho_observed": observed,
        "p_exact": at_least / len(rhos),
        "permutations": len(rhos),
        "permuted_rho": {
            "min": min(rhos),
            "max": max(rhos),
            "mean": float(np.mean(rhos)),
            "at_or_above_observed": at_least,
        },
    }


def _fold_frames(
    joined: pd.DataFrame,
    columns: list[str],
    resolves: pd.Series,
    train: Window,
    select: Window,
    evaluate: Window,
) -> dict[str, Any]:
    dates = pd.DatetimeIndex(joined.index.get_level_values("date"))
    masks = {
        "train": segment_mask(dates, resolves, train),
        "select": segment_mask(dates, resolves, select),
        "evaluate": segment_mask(dates, resolves, evaluate),
    }
    for name, mask in masks.items():
        if not mask.any():
            raise Trial25Error(f"fold segment {name} is empty after purging")
    return masks


def run_fold(
    joined: pd.DataFrame,
    columns: list[str],
    resolves: pd.Series,
    *,
    year: int,
    train: Window,
    select: Window,
    evaluate: Window,
    seed: int,
) -> dict[str, Any]:
    """One fit, then the raw-row quantities the pre-registration names."""
    masks = _fold_frames(joined, columns, resolves, train, select, evaluate)
    x = joined[columns]
    y = (joined["label"] > 0).astype(int)

    model = _fit_predict(x, y, masks["train"], seed)
    proba = pd.Series(model.predict_proba(x)[:, 1], index=joined.index)

    eval_hits = y.to_numpy()[masks["evaluate"]].astype(bool)
    eligible_rows = int(masks["evaluate"].sum())
    base_success = float(eval_hits.mean())

    out: dict[str, Any] = {
        "year": year,
        "seed": seed,
        "eligible_rows": eligible_rows,
        "base_success": base_success,
        "segments": {
            "train": train.as_dict(),
            "select": select.as_dict(),
            "evaluate": evaluate.as_dict(),
        },
        "segment_rows": {k: int(v.sum()) for k, v in masks.items()},
        "by_q": {},
    }
    for q in (PRIMARY_Q, SECONDARY_Q):
        threshold = float(proba[masks["select"]].quantile(q))
        fired = proba.to_numpy()[masks["evaluate"]] >= threshold
        signal_rows = int(fired.sum())
        high = float(eval_hits[fired].mean()) if signal_rows else None
        out["by_q"][f"q{int(q * 100)}"] = {
            "threshold_value": threshold,
            "signal_rows": signal_rows,
            "annual_breadth": signal_rows / eligible_rows if eligible_rows else None,
            "high_score_success": high,
            "annual_lift": None if high is None else high - base_success,
        }
    return out


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def aggregate(records: list[Mapping[str, Any]], q_key: str) -> dict[int, dict[str, Any]]:
    """Unweighted median across seeds, on unrounded values, never pooled.

    Pooling rows across seeds would let a seed that fired more signals dominate,
    and rounding first would let a display choice move the estimate.  Both are
    forbidden by the pre-registration for the same reason step 2 forbids them.
    """
    by_year: dict[int, list[Mapping[str, Any]]] = {}
    for record in records:
        by_year.setdefault(int(record["year"]), []).append(record)

    out: dict[int, dict[str, Any]] = {}
    for year, rows in sorted(by_year.items()):
        cells = [r["by_q"][q_key] for r in rows]
        if any(c["annual_lift"] is None for c in cells):
            out[year] = {"undefined": "a seed produced no signals in this fold"}
            continue
        out[year] = {
            "breadth_year": _median([float(c["annual_breadth"]) for c in cells]),
            "lift_year": _median([float(c["annual_lift"]) for c in cells]),
            "min_signal_rows": min(int(c["signal_rows"]) for c in cells),
            "seeds": len(cells),
        }
    return out


def support_gate(records: list[Mapping[str, Any]], q_key: str) -> dict[str, Any]:
    """Every seed x fold needs enough signal rows for the proportion to mean anything."""
    short = [
        {
            "year": int(r["year"]),
            "seed": int(r["seed"]),
            "signal_rows": int(r["by_q"][q_key]["signal_rows"]),
        }
        for r in records
        if int(r["by_q"][q_key]["signal_rows"]) < MIN_SIGNAL_ROWS
    ]
    return {"threshold": MIN_SIGNAL_ROWS, "passed": not short, "below": short}


def decide(aggregated: Mapping[int, Mapping[str, Any]], support: Mapping[str, Any]) -> dict[str, Any]:
    """The single pre-registered bit, plus the audit fields that explain it."""
    years = sorted(aggregated)
    undefined = [y for y in years if "undefined" in aggregated[y]]
    if undefined or not support["passed"]:
        return {
            "go": False,
            "mechanism_status": "not_testable",
            "reason": (
                "a fold produced no signals for some seed"
                if undefined
                else "support gate: a seed x fold fell below the signal-row floor"
            ),
        }

    breadth = [float(aggregated[y]["breadth_year"]) for y in years]
    lift = [float(aggregated[y]["lift_year"]) for y in years]
    try:
        test = exact_one_sided_p(breadth, lift)
    except Trial25Error as exc:
        return {"go": False, "mechanism_status": "not_testable", "reason": str(exc)}

    passed = test["rho_observed"] > 0 and test["p_exact"] <= ALPHA
    spread = max(breadth) - min(breadth)
    return {
        "go": bool(passed),
        "mechanism_status": "mechanism_pass" if passed else "mechanism_fail",
        "alpha": ALPHA,
        "test": test,
        # Disclosure, not a gate: the go bit is identical either way, so this
        # adds no freedom.  Without it a flat breadth series would be reported as
        # "the hypothesis failed" when the truth is "there was nothing to test".
        "breadth_spread": spread,
        "no_variation_observed": spread < 1e-9,
    }


def run_trial(
    tier_name: str = "mid_small", *, data_root: str | Path | None = None
) -> dict[str, Any]:
    descriptor = build_descriptor(TIERS[tier_name], data_root=data_root)
    members = union_members(descriptor)
    if not members:
        raise Trial25Error("tier descriptor has no members")

    panel = build_panel(
        members,
        start=PANEL_START,
        end=PANEL_END,
        require_chip=False,
        data_root=data_root,
    )
    features = build_features(panel, default_feature_spec())
    labels = make_labels(
        panel,
        horizon=int(LABEL["horizon"]),
        tp=LABEL.get("tp"),
        sl=LABEL.get("sl"),
        entry_delay=EXECUTION_ENTRY_DELAY,
    )
    usable = features.dropna()
    joined = usable.join(labels[["label"]], how="inner").dropna()
    if joined.empty:
        raise Trial25Error("no usable rows after feature/label join")

    lookahead = int(LABEL["horizon"]) + EXECUTION_ENTRY_DELAY
    resolves = resolution_dates(panel, lookahead).reindex(joined.index)
    columns = list(usable.columns)
    row_mask = _row_mask_sha256(joined.index)
    print(f"rows={len(joined)} row_mask={row_mask[:12]} lookahead={lookahead}")

    records: list[dict[str, Any]] = []
    for year, train, select, evaluate in FOLDS:
        for seed in SEEDS:
            record = run_fold(
                joined,
                columns,
                resolves,
                year=year,
                train=train,
                select=select,
                evaluate=evaluate,
                seed=seed,
            )
            cell = record["by_q"]["q99"]
            print(
                f"  F{year} seed{seed}  breadth={cell['annual_breadth']:.5f} "
                f"signals={cell['signal_rows']:5d} lift="
                f"{'n/a' if cell['annual_lift'] is None else format(cell['annual_lift'] * 100, '+.2f')}pp"
            )
            records.append(record)

    primary = aggregate(records, "q99")
    support = support_gate(records, "q99")
    decision = decide(primary, support)

    return {
        "schema": SCHEMA,
        "purpose": "mechanism_diagnostic",
        "not_a_verdict": True,
        "promotion_eligible": False,
        "decision_use": "kill_or_authorize_policy_preregistration",
        "preregistration": PREREGISTRATION,
        "trial_count": TRIAL_COUNT,
        "reading": (
            "Annual breadth cannot be known at the start of the year it "
            "describes, so nothing here defines a tradeable filter. A pass "
            "authorises writing a further point-in-time policy pre-registration "
            "and nothing else; the formal hold-out is untouched."
        ),
        "created_at": _compact_utc(),
        "code": _git_state(),
        "config": {
            "tier": descriptor["tier"],
            "tier_members_sha256": descriptor["members_sha256"],
            "seeds": list(SEEDS),
            "primary_q": PRIMARY_Q,
            "secondary_q": SECONDARY_Q,
            "label": dict(LABEL),
            "entry_delay": EXECUTION_ENTRY_DELAY,
            "purge_bars": lookahead,
            "panel": {"start": PANEL_START, "end": PANEL_END},
            "folds": [
                {
                    "year": year,
                    "train": train.as_dict(),
                    "select": select.as_dict(),
                    "evaluate": evaluate.as_dict(),
                }
                for year, train, select, evaluate in FOLDS
            ],
            "eligible_row_definition": (
                "every common eligible row of the evaluation segment over the "
                "tier's union members; no per-year membership filter, no "
                "portfolio allocation, no slots"
            ),
        },
        "shared_rows": {"row_mask_sha256": row_mask, "rows": int(len(joined))},
        "support_gate": support,
        "primary": {str(y): v for y, v in primary.items()},
        "secondary_q95": {str(y): v for y, v in aggregate(records, "q95").items()},
        "decision": decision,
        "per_seed": records,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="trial 25: scarcity mechanism")
    parser.add_argument("--tier", default="mid_small", choices=sorted(TIERS))
    parser.add_argument("--data-root", default=None)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    payload = run_trial(args.tier, data_root=args.data_root)
    out = (
        Path(args.out)
        if args.out
        else OUTPUT_ROOT / f"{payload['created_at'][:8]}Z-trial25-scarcity-mechanism.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"\nwrote {out}")
    print(json.dumps(payload["decision"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main tests
    raise SystemExit(main())


__all__ = [
    "FOLDS",
    "MIN_SIGNAL_ROWS",
    "SCHEMA",
    "SEEDS",
    "Trial25Error",
    "aggregate",
    "decide",
    "exact_one_sided_p",
    "main",
    "resolution_dates",
    "run_trial",
    "segment_mask",
    "spearman_rho",
    "support_gate",
]
