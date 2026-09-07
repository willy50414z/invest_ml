"""Trial 26: where do the model's signals rank among the stocks it could have picked?

Pre-registered in ``notes/mvp-runs/preregistration-trial26-rank-alignment.md``,
committed before this driver ran.  **This is not a free diagnostic.**  It refits
five models, reads new statistics off a burned evaluation window, and its result
decides whether to change the training objective -- a model-design look, counted
``25 -> 26``.  The pre-registration's closure is what makes that one trial rather
than five.

Why it had to be re-run
-----------------------
The skill curve used ``entry_delay=0``, no annual tier membership, and a wider
candidate pool.  All three favour its random anchor, and the clock alone was
worth 57% of step 1's measured effect.  Until the comparison is rebuilt under the
official conditions, "did the model reach the top-50% band" has not actually been
asked.

The denominator is the whole point
----------------------------------
``u`` ranks each q99 signal against **every row the model could have chosen that
day** under the official membership, tradability and full-outcome-path rules --
not against the other q99 signals.  Ranking within the signal set answers "which
of my picks was best", which is a different and much easier question.

Percentiles are computed before allocation; CAGR, drawdown and trade counts come
from the existing simulator after it.  ``fill_ratio`` has already established
that the book was full, so which signals get taken is decided entirely by the
model's own score ordering -- which is exactly what ``u`` measures.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pandas as pd

from dataclasses import replace

from invest_ml.train.mvp_run import (
    EXPECTED_SEEDS,
    GATES,
    MvpRunError,
    _compact_utc,
    _fit_predict,
    _git_state,
    _shift_entries_one_bar,
    eligible_for_full_followup,
    prepare_arm,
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

SCHEMA = "invest_ml.rank_alignment/v1"
PREREGISTRATION = "notes/mvp-runs/preregistration-trial26-rank-alignment.md"
OUTPUT_ROOT = Path(__file__).resolve().parents[2] / "notes" / "mvp-runs"

TRIAL_COUNT = "25 -> 26"
PRIMARY_Q = 0.99

#: Identifiability floors, not sample-size claims: rows on the same day and on
#: adjacent days are heavily dependent, so these must never be read as
#: independent draws.
MIN_SIGNAL_BEARING_DAYS = 30
MIN_SIGNALS = 100

#: The skill bands, rebuilt under the official conditions so they are finally
#: comparable with the model.  Same ladder as the first curve.
SKILL_LEVELS = (0.001, 0.005, 0.01, 0.02, 0.05, 0.10, 0.20, 0.35, 0.50, 1.0)
SKILL_SEEDS = (1, 2, 3)
SKILL_SLOTS = (10, 40)


class Trial26Error(RuntimeError):
    """The trial cannot produce an honest record."""


def refit(ctx, seed: int):
    """The same arm at another seed, without rebuilding the panel.

    ``prepare_arm`` reloads and re-engineers the whole panel on every call, and
    nothing upstream of the fit depends on the seed -- so five calls burn four
    identical panel builds and the memory that goes with them.  This refits on
    the very frames that arm already holds, which is the same computation
    ``prepare_arm`` performs internally, and is therefore identical by
    construction rather than by resemblance.
    """
    x = ctx.joined[ctx.feature_columns]
    y = (ctx.joined["label"] > 0).astype(int)
    model = _fit_predict(x, y, ctx.train.mask(
        pd.DatetimeIndex(ctx.joined.index.get_level_values("date"))
    ), seed)
    return replace(
        ctx,
        seed=seed,
        proba=pd.Series(model.predict_proba(x)[:, 1], index=ctx.joined.index),
    )


def _row_mask_sha256(index: pd.MultiIndex) -> str:
    hasher = hashlib.sha256()
    for date, symbol in index:
        hasher.update(f"{pd.Timestamp(date).date()}|{symbol}\n".encode("utf-8"))
    return hasher.hexdigest()


def official_eligible(ctx, descriptor: Mapping[str, Any]) -> pd.DataFrame:
    """Every row the model could have picked, under the official funnel.

    This walks the same stages ``screen_config`` walks -- shift to the next
    tradeable bar, require a full follow-up window, check tier membership on the
    bar the position OPENS in -- but *without* the threshold.  That makes it the
    choice set the q99 signals were drawn from, which is what a percentile has to
    be measured against.

    Applying only some of those stages would inflate the denominator with rows
    the model was never allowed to trade, and every signal would rank flatteringly
    high for free.
    """
    eval_rows = ctx.joined[ctx.eval_mask]
    if eval_rows.empty:
        raise Trial26Error("evaluation segment is empty")

    frame = pd.DataFrame(
        {
            # Placeholder score: this is the choice set, not a ranking.  The real
            # score is attached per stage below.
            "score": np.zeros(len(eval_rows)),
            "exit_offset": eval_rows["exit_offset"].to_numpy(),
            "proba": ctx.proba[ctx.eval_mask].to_numpy(),
        },
        index=eval_rows.index,
    )

    frame = _shift_entries_one_bar(frame, ctx.panel)
    frame = frame[eligible_for_full_followup(frame, ctx.closes, int(ctx.label["horizon"]))]
    if frame.empty:
        raise Trial26Error("no rows survive the follow-up requirement")

    membership = {int(k): set(v) for k, v in descriptor["membership"].items()}
    dates = frame.index.get_level_values("date")
    symbols = frame.index.get_level_values("symbol")
    in_tier = np.array(
        [s in membership.get(d.year, set()) for d, s in zip(dates, symbols)]
    )
    frame = frame[in_tier]
    if frame.empty:
        raise Trial26Error("no rows in tier on the open bar")
    return frame


def realised_return(frame: pd.DataFrame, closes: pd.DataFrame) -> pd.Series:
    """The gross return each row goes on to realise, on the official clock.

    Positional lookup on the same index the simulator resolves exits on, so
    "the return this row realised" means there what it means here.
    """
    positions = {d: i for i, d in enumerate(pd.DatetimeIndex(closes.index))}
    col_of = {s: i for i, s in enumerate(closes.columns)}
    values = closes.to_numpy()
    last = len(positions) - 1

    out = np.full(len(frame), np.nan)
    for n, ((date, symbol), offset) in enumerate(
        zip(frame.index, frame["exit_offset"].to_numpy().astype(int))
    ):
        i = positions.get(date)
        j = col_of.get(symbol)
        if i is None or j is None or i + offset > last:
            continue
        entry, exit_ = values[i, j], values[i + offset, j]
        if np.isfinite(entry) and entry > 0 and np.isfinite(exit_) and exit_ > 0:
            out[n] = exit_ / entry - 1.0
    return pd.Series(out, index=frame.index)


def daily_percentile(returns: pd.Series) -> pd.Series:
    """Rank within the same day's choice set, average ties, 1.0 = that day's best."""
    return returns.groupby(level="date").rank(pct=True, method="average")


def _quantiles(values: np.ndarray) -> dict[str, float]:
    return {
        f"q{int(q * 100)}": float(np.quantile(values, q))
        for q in (0.10, 0.25, 0.50, 0.75, 0.90)
    }


def rank_alignment_for_seed(
    ctx, descriptor: Mapping[str, Any], *, seed: int
) -> dict[str, Any]:
    """Where one seed's q99 signals land among that day's choices."""
    choices = official_eligible(ctx, descriptor)
    returns = realised_return(choices, ctx.closes)
    keep = returns.notna()
    choices, returns = choices[keep], returns[keep]
    if choices.empty:
        raise Trial26Error("no rows with a resolvable return")

    pct = daily_percentile(returns)
    threshold = float(ctx.proba[ctx.select_mask].quantile(PRIMARY_Q))
    fired = choices["proba"].to_numpy() >= threshold

    signals = pct[fired]
    if signals.empty:
        raise Trial26Error("no q99 signals survived the official funnel")

    daily_mean = signals.groupby(level="date").mean()
    values = signals.to_numpy()
    hits = (ctx.joined["label"] > 0).astype(int)

    return {
        "seed": seed,
        "threshold_value": round(threshold, 6),
        "choice_rows": int(len(choices)),
        "signal_rows": int(len(signals)),
        "signal_bearing_days": int(len(daily_mean)),
        "days_without_signal": int(
            len(pct.index.get_level_values("date").unique()) - len(daily_mean)
        ),
        # PRIMARY input: dates equally weighted, so a busy day cannot dominate.
        "seed_mean": float(daily_mean.mean()),
        # Secondary disclosures, fixed in advance and unable to move the primary.
        "signal_weighted_mean": float(values.mean()),
        "median_percentile": float(np.median(values)),
        "lower_half_share": float((values <= 0.5).mean()),
        "quantiles": _quantiles(values),
        "by_year": {
            str(year): {
                "seed_mean": float(chunk.groupby(level="date").mean().mean()),
                "signals": int(len(chunk)),
            }
            for year, chunk in signals.groupby(signals.index.get_level_values("date").year)
        },
        # Same-window label lift, so trial 25's 2017-2021 lift is no longer being
        # compared against a different window's CAGR.
        "label_lift_same_window": float(
            hits[ctx.eval_mask][
                ctx.proba[ctx.eval_mask].to_numpy() >= threshold
            ].mean()
            - hits[ctx.eval_mask].mean()
        ),
    }


def corrected_skill_curve(
    choices: pd.DataFrame, returns: pd.Series, closes: pd.DataFrame
) -> dict[str, Any]:
    """The skill bands, finally built under the official conditions.

    The first curve used ``entry_delay=0``, no annual membership and a wider
    candidate pool -- all three favouring its random anchor, and the clock alone
    was worth 57% of step 1's effect.  This rebuilds the same ladder on the very
    choice set the model drew from, so "did the model reach the top-50% band" is
    at last a question about one execution world rather than two.

    It fits no model: the bands come from realised outcomes and the arm's own
    eligible rows, which is why the pre-registration folds it into this trial
    instead of charging another.
    """
    from invest_ml.train.portfolio import simulate

    pct = daily_percentile(returns)
    out: dict[str, Any] = {}
    for slots in SKILL_SLOTS:
        for fee in (FEE, GATES["stress_fee"]):
            rows = []
            for level in SKILL_LEVELS:
                band = choices[(pct > (1.0 - level)).to_numpy()]
                if band.empty:
                    rows.append({"top_fraction": level, "undefined": "empty band"})
                    continue
                books = []
                for seed in SKILL_SEEDS:
                    rng = np.random.default_rng(seed)
                    scored = band.copy()
                    # Random inside the band: the selector is granted the ability
                    # to stay above the cut and nothing more.  Sorting by the true
                    # outcome would smuggle the clairvoyant back in.
                    scored["score"] = rng.random(len(band))
                    books.append(simulate(scored, closes, slots=slots, fee=fee))
                cagrs = sorted(b.cagr for b in books)
                rows.append(
                    {
                        "top_fraction": level,
                        "cagr_median": round(cagrs[len(cagrs) // 2], 6),
                        "cagr_min": round(cagrs[0], 6),
                        "cagr_max": round(cagrs[-1], 6),
                        "trades_median": sorted(len(b.trades) for b in books)[
                            len(books) // 2
                        ],
                        "candidate_rows": int(len(band)),
                    }
                )
            out[f"s{slots}_fee{fee}"] = rows
    return out


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def support_gate(records: list[Mapping[str, Any]]) -> dict[str, Any]:
    short = [
        {
            "seed": r["seed"],
            "signal_bearing_days": r["signal_bearing_days"],
            "signal_rows": r["signal_rows"],
        }
        for r in records
        if r["signal_bearing_days"] < MIN_SIGNAL_BEARING_DAYS
        or r["signal_rows"] < MIN_SIGNALS
    ]
    return {
        "min_signal_bearing_days": MIN_SIGNAL_BEARING_DAYS,
        "min_signals": MIN_SIGNALS,
        "passed": not short,
        "below": short,
    }


def decide(
    records: list[Mapping[str, Any]],
    support: Mapping[str, Any],
    portfolio_clears: bool | None,
) -> dict[str, Any]:
    """The three pre-registered states. Never a pass/fail bit."""
    if not support["passed"]:
        return {
            "rank_alignment": "not_testable",
            "reason": "support gate: a seed fell below the signal floors",
        }
    u = _median([float(r["seed_mean"]) for r in records])
    if u <= 0.5:
        state = "absent"
    elif portfolio_clears:
        # Not a pre-registered outcome: the screens already failed all 24 cells,
        # so a book that suddenly clears means the run is not the official one.
        state = "unexpected_portfolio_pass"
    else:
        state = "present_but_economically_insufficient"
    return {
        "rank_alignment": state,
        "U": u,
        "median_lower_half_share": _median(
            [float(r["lower_half_share"]) for r in records]
        ),
        "note": (
            "U is AUC-like: how often a randomly drawn model signal beats a "
            "randomly drawn eligible candidate from the same day. U near 0.75 is "
            "still NOT the top-50% band -- that band has a lower-half share of 0, "
            "and the same mean admits very different lower tails."
        ),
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
    print(f"panel ready: {len(base.joined)} rows, {len(base.feature_columns)} columns")

    records: list[dict[str, Any]] = []
    for seed in EXPECTED_SEEDS:
        ctx = base if seed == EXPECTED_SEEDS[0] else refit(base, seed)
        record = rank_alignment_for_seed(ctx, descriptor, seed=seed)
        print(
            f"  seed{seed}  U_seed={record['seed_mean']:.4f}  "
            f"median={record['median_percentile']:.4f}  "
            f"lower_half={record['lower_half_share']:.4f}  "
            f"signals={record['signal_rows']:5d}  days={record['signal_bearing_days']:4d}  "
            f"label_lift={record['label_lift_same_window'] * 100:+.2f}pp"
        )
        records.append(record)

    # The curve is model-independent -- it needs only the eligible choice set and
    # what those rows realised -- so one build serves all five seeds.
    choices = official_eligible(base, descriptor)
    returns = realised_return(choices, base.closes)
    keep = returns.notna()
    print("computing the corrected skill curve on the official choice set")
    curve = corrected_skill_curve(choices[keep], returns[keep], base.closes)
    for key, rows in curve.items():
        best = [r for r in rows if "cagr_median" in r]
        print(
            f"  {key}: top0.5%={best[1]['cagr_median']:+.3f} "
            f"top50%={[r for r in best if r['top_fraction'] == 0.5][0]['cagr_median']:+.3f} "
            f"random={[r for r in best if r['top_fraction'] == 1.0][0]['cagr_median']:+.3f}"
        )

    support = support_gate(records)
    decision = decide(records, support, portfolio_clears=False)

    return {
        "schema": SCHEMA,
        "purpose": "rank_alignment_diagnostic",
        "not_a_verdict": True,
        "promotion_eligible": False,
        "decision_use": "kill_or_motivate_objective_change",
        "counts_as_trial": True,
        "trial_count": TRIAL_COUNT,
        "preregistration": PREREGISTRATION,
        "reading": (
            "Where the model's q99 signals rank among every row it could have "
            "picked that day, on the official clock and membership. Not a "
            "verdict; the evaluation window is burned for the third time. It can "
            "support or weaken the objective-mismatch explanation and nothing "
            "more -- it cannot show the training objective is the root cause."
        ),
        "created_at": _compact_utc(),
        "code": _git_state(),
        "config": {
            "tier": descriptor["tier"],
            "tier_members_sha256": descriptor["members_sha256"],
            "seeds": list(EXPECTED_SEEDS),
            "primary_q": PRIMARY_Q,
            "label": dict(LABEL),
            "fee": FEE,
            "gates": dict(GATES),
            "train": TRAIN.as_dict(),
            "select": SELECT.as_dict(),
            "evaluate": EVALUATE.as_dict(),
            "denominator": (
                "every row surviving the official funnel for that day -- next "
                "tradeable bar, full follow-up window, tier membership on the "
                "open bar -- with the threshold NOT applied"
            ),
        },
        "support_gate": support,
        "corrected_skill_curve": curve,
        "decision": decision,
        "per_seed": records,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="trial 26: rank alignment")
    parser.add_argument("--tier", default="mid_small", choices=sorted(TIERS))
    parser.add_argument("--data-root", default=None)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    payload = run_trial(args.tier, data_root=args.data_root)
    out = (
        Path(args.out)
        if args.out
        else OUTPUT_ROOT / f"{payload['created_at'][:8]}Z-trial26-rank-alignment.json"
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
    "MIN_SIGNALS",
    "MIN_SIGNAL_BEARING_DAYS",
    "PRIMARY_Q",
    "SCHEMA",
    "Trial26Error",
    "corrected_skill_curve",
    "daily_percentile",
    "decide",
    "main",
    "official_eligible",
    "rank_alignment_for_seed",
    "refit",
    "realised_return",
    "run_trial",
    "support_gate",
]
