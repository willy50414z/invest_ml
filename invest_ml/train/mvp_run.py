"""MVP portfolio screen over a point-in-time liquidity tier.

This is an **inner-loop screen, not a verdict**.  It produces no p-value, no
null pool and no FDR entry; every record it writes carries ``not_a_verdict``.
Its only job is to answer "is there anything here worth adjudicating?" before
the expensive machinery is pointed at it.

Retention is the point
----------------------
The first version of this runner lived in a scratch directory and was lost
along with all nine of its records — which meant nine trials had been spent and
none of them could be replayed or even counted.  So every run writes a record
under ``notes/mvp-runs/`` carrying the code commit, the input data digest, the
full config and its short hash, and the per-gate verdicts.  Timestamps are
compact UTC (``20260903T120000Z``) on purpose: ``holdout_audit`` scans
``notes/**`` line by line for ISO dates, and an expanded timestamp would turn
every record into an unclassified audit candidate.

Point-in-time membership
------------------------
A tier's membership changes every year.  A signal is only tradeable in a year
in which its symbol is actually a member, so the union of members is loaded for
frames but filtered per calendar year before entries reach the book.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pandas as pd

from invest_ml.feature.build import build_features, default_feature_spec
from invest_ml.feature.labels import make_labels
from invest_ml.feature.panel import build_panel
from invest_ml.feature.pit_universe import union_members

REPO_ROOT = Path(__file__).resolve().parents[2]
RECORDS_ROOT = REPO_ROOT / "notes" / "mvp-runs"

#: Bars between the signal bar and the fill.  Labels are generated with this
#: delay so exit_offset is relative to the bar the position actually opens on;
#: see Amendment A2 of the step-2 pre-registration.
EXECUTION_ENTRY_DELAY = 1

#: Identifies the execution semantics a record was produced under.  Records
#: written before Amendment A2 carry no such field and are clock-invalid: their
#: exits came from a future path around a price the trade never paid, so their
#: results must never be pooled or compared with these.
EXECUTION_POLICY = "entry_next_bar_first_passage/v2"

#: Segment splitting. Records without this field predate the purge and were
#: fitted on training rows whose label path ran into the select year -- see H-10.
SPLIT_POLICY = "purged_segments/v1"

#: Pre-registered 2026-09-03, before any tier result was seen.  Do not tune.
GATES = {
    "min_cagr": 0.10,
    "max_drawdown": -0.20,
    "stress_fee": 0.010,
}


class MvpRunError(RuntimeError):
    """The screen cannot be run or recorded honestly."""


@dataclass(frozen=True)
class Window:
    start: str
    end: str

    def as_dict(self) -> dict[str, str]:
        # Structured pair, never "a~b": a range string reads as one ISO token
        # pair to the audit and becomes a candidate needing human attestation.
        return {"start": self.start, "end": self.end}

    def mask(self, dates: pd.Index) -> np.ndarray:
        lo = pd.Timestamp(self.start, tz="UTC")
        hi = pd.Timestamp(self.end, tz="UTC")
        return (dates >= lo) & (dates <= hi)


def _compact_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


#: Paths whose state bears on whether a screen result can be trusted and replayed.
_CODE_PATHS = ("invest_ml", "tests", "pyproject.toml")


def _git_state() -> dict[str, Any]:
    def _run(*args: str) -> str:
        return subprocess.run(
            args, cwd=REPO_ROOT, capture_output=True, text=True, check=False
        ).stdout.strip()

    # Scoped to the code that produced the result, on purpose.  An unscoped
    # ``git status`` also sees untracked files -- and the first record of a
    # batch *is* an untracked file, so every later record in the same batch
    # reported ``dirty: true`` while running identical code.  A provenance
    # flag that answers "were you first in the batch?" answers nothing.
    return {
        "sha": _run("git", "rev-parse", "HEAD"),
        "dirty": bool(_run("git", "status", "--porcelain", "--", *_CODE_PATHS)),
    }


def _digest(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _frame_digest(frame: pd.DataFrame) -> str:
    hasher = hashlib.sha256()
    hasher.update(",".join(map(str, frame.columns)).encode("utf-8"))
    hasher.update(pd.util.hash_pandas_object(frame.index, index=False).values.tobytes())
    for column in frame.columns:
        values = pd.to_numeric(frame[column], errors="coerce").to_numpy(dtype="float64")
        hasher.update(np.nan_to_num(values, nan=-9.87e30).tobytes())
    return hasher.hexdigest()


def _fit_predict(
    features: pd.DataFrame,
    target: pd.Series,
    train_mask: np.ndarray,
    seed: int,
) -> Any:
    from lightgbm import LGBMClassifier

    model = LGBMClassifier(
        n_estimators=300,
        learning_rate=0.05,
        num_leaves=31,
        min_child_samples=200,
        subsample=0.8,
        subsample_freq=1,
        colsample_bytree=0.8,
        random_state=seed,
        n_jobs=-1,
        verbose=-1,
    )
    model.fit(features[train_mask], target[train_mask])
    return model


@dataclass
class ArmContext:
    """Everything a tier's configurations share: one panel, one fit.

    Threshold quantile and slot count change nothing upstream of the model, so
    rebuilding the panel per configuration would burn minutes to arrive at
    byte-identical inputs.
    """

    descriptor: Mapping[str, Any]
    label: Mapping[str, Any]
    train: Window
    select: Window
    evaluate: Window
    seed: int
    members: list[str]
    joined: pd.DataFrame
    feature_columns: list[str]
    proba: pd.Series
    #: Stored because H-10 made it non-trivial: it is the purged mask, not
    #: "rows whose decision date falls in the train window", and anything that
    #: needs the training population must read it rather than re-derive it.
    train_mask: np.ndarray
    select_mask: np.ndarray
    eval_mask: np.ndarray
    panel: pd.DataFrame
    closes: pd.DataFrame
    data_sha256: str


def resolution_dates(panel: pd.DataFrame, lookahead: int) -> pd.Series:
    """For each row, the bar its label path finishes on -- ``NaT`` if it runs out.

    ``lookahead`` is ``horizon + entry_delay``: the decision is read off bar
    ``t``, the position opens on ``t+1``, and the barrier scan ends at
    ``t+1+horizon``.  Counted on the symbol's own trading calendar, because a
    symbol that did not trade on a day never had that bar.
    """
    out: list[pd.Series] = []
    for _symbol, chunk in panel.groupby(level="symbol", sort=False):
        dates = pd.DatetimeIndex(chunk.index.get_level_values("date"))
        shifted = list(dates[lookahead:]) + [pd.NaT] * min(lookahead, len(dates))
        out.append(pd.Series(shifted[: len(dates)], index=chunk.index))
    if not out:
        return pd.Series(dtype="datetime64[ns, UTC]")
    return pd.concat(out).reindex(panel.index)


def segment_mask(
    dates: pd.Index, resolves: pd.Series, window: Window
) -> np.ndarray:
    """Rows a segment may use: decided inside it AND resolved inside it.

    Without the second condition a training row dated late December carries a
    label drawn from the following January -- the select year -- so the fit sees
    outcomes from a segment it is supposed to be separated from.  That is H-10,
    and it is the same class of error as the execution-clock look-ahead: the
    target reaching into a later segment.

    The purge is the pre-fixed ``horizon + entry_delay``, applied whether or not
    a particular trade happened to hit a barrier early; shortening it for early
    exits would make the boundary depend on the outcome.
    """
    decided = window.mask(dates)
    end = pd.Timestamp(window.end, tz="UTC")
    resolved = (resolves.notna() & (resolves <= end)).to_numpy()
    return decided & resolved


def prepare_arm(
    descriptor: Mapping[str, Any],
    *,
    label: Mapping[str, Any],
    train: Window,
    select: Window,
    evaluate: Window,
    seed: int = 7,
    data_root: str | Path | None = None,
) -> ArmContext:
    """Load, engineer, label and fit once for a whole tier."""
    members = union_members(descriptor)
    if not members:
        raise MvpRunError("tier descriptor has no members")

    panel = build_panel(
        members,
        start=train.start,
        end=evaluate.end,
        require_chip=False,
        data_root=data_root,
    )
    features = build_features(panel, default_feature_spec())
    # entry_delay=1 because this screen fills on the bar after the signal.  The
    # barriers, the entry price and exit_offset are therefore all measured from
    # that fill bar, and the exit is a rule the trader could have followed.
    # Passing 0 here (the historical behaviour) while still shifting entries
    # forward is outcome leakage: the exit date would come from a future path
    # traced around a price the trade never paid.  See the pre-registration's
    # Amendment A2.
    labels = make_labels(
        panel,
        horizon=int(label["horizon"]),
        tp=label.get("tp"),
        sl=label.get("sl"),
        entry_delay=EXECUTION_ENTRY_DELAY,
    )

    usable = features.dropna()
    joined = usable.join(labels[["label", "exit_offset"]], how="inner").dropna()
    if joined.empty:
        raise MvpRunError("no usable rows after feature/label join")

    dates = joined.index.get_level_values("date")
    x = joined[list(usable.columns)]
    y = (joined["label"] > 0).astype(int)

    # H-10: a segment may only use rows whose whole label path lies inside it.
    # Masking on the decision date alone let late-December training rows carry
    # labels traced through the following January, i.e. the select year.
    resolves = resolution_dates(
        panel, int(label["horizon"]) + EXECUTION_ENTRY_DELAY
    ).reindex(joined.index)
    train_mask = segment_mask(dates, resolves, train)
    select_mask = segment_mask(dates, resolves, select)
    eval_mask = segment_mask(dates, resolves, evaluate)
    if not train_mask.any() or not select_mask.any() or not eval_mask.any():
        raise MvpRunError("one of train/select/evaluate is empty")

    model = _fit_predict(x, y, train_mask, seed)
    proba = pd.Series(model.predict_proba(x)[:, 1], index=joined.index)

    closes = panel["close"].unstack("symbol")
    closes = closes.loc[evaluate.mask(closes.index)]

    return ArmContext(
        descriptor=descriptor,
        label=label,
        train=train,
        select=select,
        evaluate=evaluate,
        seed=seed,
        members=members,
        joined=joined,
        feature_columns=list(usable.columns),
        proba=proba,
        train_mask=train_mask,
        select_mask=select_mask,
        eval_mask=eval_mask,
        panel=panel,
        closes=closes,
        data_sha256=_frame_digest(x),
    )


def eligible_for_full_followup(
    entries: pd.DataFrame, closes: pd.DataFrame, horizon: int
) -> np.ndarray:
    """Signals whose fill bar leaves ``horizon`` bars of future inside the window.

    The eligible set must be the SAME for every arm, or the q95/q99 contrast
    compares two differently-censored populations and the lift is partly a
    censoring artefact.  So the rule is the pre-fixed ``horizon`` and the shared
    bar index -- never each arm's observed ``max(exit_offset)``, which is a
    property of that arm's own entries and therefore differs between arms.

    The arithmetic matches ``simulate``: it resolves an exit positionally on
    this same index, so "resolvable" here means what it means there.
    """
    if entries.empty:
        return np.zeros(0, dtype=bool)
    positions = {d: i for i, d in enumerate(pd.DatetimeIndex(closes.index))}
    last = len(positions) - 1
    fills = entries.index.get_level_values("date")
    return np.array(
        [
            (p is not None) and (p + horizon <= last)
            for p in (positions.get(d) for d in fills)
        ]
    )


def _year_slice(
    entries: pd.DataFrame, closes: pd.DataFrame, year: int, horizon: int
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Entries opened in ``year``, with closes extended so each can resolve.

    Positions are attributed to a year by their **entry** date; the exit is
    allowed to fall in the next one.  ``simulate`` refuses to open a position
    whose exit index lands past the end of ``closes``, so a hard slice at
    31 December would silently drop every December entry -- December signals
    would count for a fraction of what January signals count for, and the
    year's win rate would be measuring the calendar rather than the signal.

    The tail is extended by the pre-fixed ``horizon``.  It used to be this
    arm's observed ``max(exit_offset)``, which made the resolvable set differ
    between the q95 and q99 arms -- the two sides of the contrast were censored
    differently.  ``eligible_for_full_followup`` now guarantees upstream that
    every retained fill resolves inside ``closes``, so the tail only has to
    reach this year's own last exit and can be arm-independent.

    The final year of the evaluation window still ends where the data ends, so
    its trailing signals are ineligible -- but now they are ineligible for both
    arms by the same rule, which is what the lift comparison needs.
    """
    dates = pd.DatetimeIndex(closes.index)
    in_year = np.asarray(dates.year == year)
    if not in_year.any():
        raise MvpRunError(f"closes cover no bar in {year}")
    start_pos = int(np.argmax(in_year))
    end_pos = len(in_year) - 1 - int(np.argmax(in_year[::-1]))

    entry_years = entries.index.get_level_values("date").year
    year_entries = entries[np.asarray(entry_years == year)]

    # Every retained fill is already known to resolve inside ``closes`` (the
    # shared eligibility rule saw to that), so the tail only has to reach far
    # enough for this year's own last exit.  Taking it from the horizon rather
    # than from this arm's observed offsets keeps the window arm-independent.
    stop_pos = min(end_pos + horizon, len(dates) - 1)
    return year_entries, closes.iloc[start_pos : stop_pos + 1]


#: R3 needs both years off ONE fit.  Building a per-year arm instead truncates
#: the earlier year (see ``_year_slice``), so the driver refuses that shape.
MIN_SPLIT_YEARS = 2


def require_single_fit_for_year_split(ctx: "ArmContext") -> None:
    """Refuse an arm that cannot answer R3 on its own.

    The wrong way to get per-year numbers is to call ``prepare_arm`` once per
    year.  That makes ``build_panel`` end at each year's close, so the last
    ``horizon`` bars lose their labels and the earlier year silently loses its
    December signals while the later year does not -- the asymmetry R3 exists to
    avoid.  A demonstration test does not prevent it; this does.
    """
    years = {int(y) for y in pd.DatetimeIndex(ctx.closes.index).year}
    if len(years) < MIN_SPLIT_YEARS:
        raise MvpRunError(
            "year-split evaluation needs one arm spanning every year "
            f"(this arm covers {sorted(years)}); build a single arm over the "
            "whole evaluation window instead of one per year"
        )


def _split_by_year(
    entries: pd.DataFrame, closes: pd.DataFrame, *, slots: int, fee: float, horizon: int
) -> dict[str, Any]:
    """Per-calendar-year books, each started from fresh capital.

    Each segment restarts at ``initial_equity=1.0``.  Carrying one continuous
    curve would make the later year's CAGR a function of how the earlier one
    went, and the two years would stop being comparable -- which is the whole
    point of looking at them apart.
    """
    from invest_ml.train.portfolio import simulate

    out: dict[str, Any] = {}
    for year in sorted({int(y) for y in pd.DatetimeIndex(closes.index).year}):
        year_entries, year_closes = _year_slice(entries, closes, year, horizon)
        if year_closes.empty:
            continue
        result = simulate(year_entries, year_closes, slots=slots, fee=fee)
        out[str(year)] = {
            **result.summary(),
            "entries": int(len(year_entries)),
            "bars": {
                "start": str(year_closes.index[0].date()),
                "end": str(year_closes.index[-1].date()),
            },
        }
    return out


#: Descriptor fields that decide which names a tier holds.  Stored in full
#: because a hash can only verify a descriptor you already have -- it cannot
#: reconstruct one, and "replay this record" is not a self-sufficient
#: instruction without them.  ``membership`` itself is the big one and lives in
#: the batch manifest rather than in every record.
DESCRIPTOR_IDENTITY_FIELDS = (
    "schema",
    "tier",
    "rank_lo",
    "rank_hi",
    "min_bars",
    "sources",
    "ranking_rule",
)


def descriptor_identity(descriptor: Mapping[str, Any]) -> dict[str, Any]:
    """The tier's defining parameters, plus a per-year membership fingerprint.

    Storing ``members_sha256`` alone made "take an existing record's config and
    re-run it" impossible: the hash verifies a descriptor, it does not describe
    one.  Anyone auditing a result has to be able to see which universe rule
    produced it without being handed the original object.
    """
    missing = [f for f in DESCRIPTOR_IDENTITY_FIELDS if f not in descriptor]
    if missing:
        raise MvpRunError(f"tier descriptor is missing {missing}")
    identity = {field: descriptor[field] for field in DESCRIPTOR_IDENTITY_FIELDS}
    identity["members_sha256"] = descriptor["members_sha256"]
    identity["membership_counts"] = {
        str(year): len(names)
        for year, names in sorted(descriptor["membership"].items(), key=lambda kv: str(kv[0]))
    }
    return identity


def screen_config(
    ctx: ArmContext,
    *,
    threshold_q: float,
    slots: int,
    fee: float,
    arm: str = "unnamed",
    by_year: bool = False,
) -> dict[str, Any]:
    """Threshold, simulate and score one configuration over a prepared arm.

    ``by_year`` adds a per-year view of the *same* run under a ``by_year`` key.
    It is a view, not a configuration: the fit, the threshold and the entries
    are identical either way, so it stays out of ``config`` and leaves
    ``config_sha256_8`` untouched.
    """
    from invest_ml.train.portfolio import simulate

    descriptor = ctx.descriptor
    joined, proba = ctx.joined, ctx.proba
    eval_mask, select_mask = ctx.eval_mask, ctx.select_mask
    evaluate = ctx.evaluate

    threshold = float(proba[select_mask].quantile(threshold_q))

    eval_rows = joined[eval_mask]
    eval_proba = proba[eval_mask]
    fired = eval_proba.to_numpy() >= threshold

    entries = pd.DataFrame(
        {
            "score": eval_proba.to_numpy()[fired],
            "exit_offset": eval_rows["exit_offset"].to_numpy()[fired],
        },
        index=eval_rows.index[fired],
    )
    # Execution clock: a score read off bar t opens the position on t+1, and the
    # labels were generated with the matching entry_delay so exit_offset counts
    # from that same bar.
    entries = _shift_entries_one_bar(entries, ctx.panel)
    shifted_count = len(entries)

    # Same rule for every arm, from the pre-fixed horizon: a signal counts only
    # if its fill leaves a full follow-up window inside the evaluation data.
    eligible = eligible_for_full_followup(
        entries, ctx.closes, int(ctx.label["horizon"])
    )
    entries = entries[eligible]
    eligible_count = len(entries)

    # Tier membership is checked on the year the position OPENS in, not the year
    # the signal fired.  A 30 December signal fills in January, and admitting it
    # on the previous year's roster would trade a name the tier no longer holds.
    membership = {int(k): set(v) for k, v in descriptor["membership"].items()}
    open_dates = entries.index.get_level_values("date")
    open_symbols = entries.index.get_level_values("symbol")
    in_tier = np.array(
        [s in membership.get(d.year, set()) for d, s in zip(open_dates, open_symbols)]
    )
    entries = entries[in_tier]

    closes = ctx.closes
    result = simulate(entries, closes, slots=slots, fee=fee)
    stressed = simulate(entries, closes, slots=slots, fee=GATES["stress_fee"])

    gates = {
        "cagr_at_least": {
            "threshold": GATES["min_cagr"],
            "observed": round(result.cagr, 6),
            "pass": result.cagr >= GATES["min_cagr"],
        },
        "drawdown_no_worse_than": {
            "threshold": GATES["max_drawdown"],
            "observed": round(result.max_drawdown, 6),
            "pass": result.max_drawdown >= GATES["max_drawdown"],
        },
        "positive_at_stress_fee": {
            "threshold": GATES["stress_fee"],
            "observed": round(stressed.cagr, 6),
            "pass": stressed.cagr > 0,
        },
    }

    config = {
        "arm": arm,
        "execution_policy": EXECUTION_POLICY,
        "split_policy": SPLIT_POLICY,
        "tier": descriptor["tier"],
        "tier_members_sha256": descriptor["members_sha256"],
        "tier_identity": descriptor_identity(descriptor),
        "label": dict(ctx.label),
        "threshold_q": threshold_q,
        "slots": slots,
        "fee": fee,
        "seed": ctx.seed,
        "train": ctx.train.as_dict(),
        "select": ctx.select.as_dict(),
        "evaluate": evaluate.as_dict(),
    }
    record: dict[str, Any] = {
        "schema": "invest_ml.mvp_screen/v1",
        "not_a_verdict": True,
        "created_at": _compact_utc(),
        "code": _git_state(),
        "data": {
            "sha256": ctx.data_sha256,
            "rows": int(len(joined)),
            "columns": int(len(ctx.feature_columns)),
            "symbols": int(len(ctx.members)),
        },
        "config": config,
        "config_sha256_8": _digest(config)[:8],
        "threshold_value": round(threshold, 6),
        "signals": int(fired.sum()),
        "funnel": {
            # Where signals go, so a change in win rate can be told apart from a
            # change in how many of them ever became trades.
            "scored_over_threshold": int(fired.sum()),
            "shifted_to_a_tradeable_bar": int(shifted_count),
            "with_full_followup": int(eligible_count),
            "in_tier_on_the_open_bar": int(len(entries)),
            "filled": int(len(result.trades)),
        },
        "result": result.summary(),
        "result_at_stress_fee": stressed.summary(),
        "gates": gates,
        "pass": all(g["pass"] for g in gates.values()),
    }
    if by_year:
        # Same threshold, same entries -- only the book is cut apart.  The
        # threshold is NOT recomputed per year: it comes from the 2021 select
        # segment and has nothing to do with which evaluation year is being
        # looked at.  Recomputing it annually would re-select the model once a
        # year, which is the selection freedom this screen exists to avoid.
        require_single_fit_for_year_split(ctx)
        record["by_year"] = _split_by_year(
            entries, closes, slots=slots, fee=fee, horizon=int(ctx.label["horizon"])
        )
    return record


def run_screen(
    descriptor: Mapping[str, Any],
    *,
    label: Mapping[str, Any],
    threshold_q: float,
    slots: int,
    fee: float,
    train: Window,
    select: Window,
    evaluate: Window,
    seed: int = 7,
    arm: str = "unnamed",
    data_root: str | Path | None = None,
) -> dict[str, Any]:
    """Single-shot convenience: prepare the arm, then screen one config."""
    ctx = prepare_arm(
        descriptor,
        label=label,
        train=train,
        select=select,
        evaluate=evaluate,
        seed=seed,
        data_root=data_root,
    )
    return screen_config(
        ctx, threshold_q=threshold_q, slots=slots, fee=fee, arm=arm
    )


def _shift_entries_one_bar(entries: pd.DataFrame, panel: pd.DataFrame) -> pd.DataFrame:
    """Move every signal to the next bar the symbol actually trades on."""
    if entries.empty:
        return entries
    out: list[pd.DataFrame] = []
    for symbol, chunk in entries.groupby(level="symbol"):
        symbol_dates = panel.xs(symbol, level="symbol").index
        lookup = {d: i for i, d in enumerate(symbol_dates)}
        moved = []
        for date in chunk.index.get_level_values("date"):
            i = lookup.get(date)
            moved.append(symbol_dates[i + 1] if i is not None and i + 1 < len(symbol_dates) else pd.NaT)
        shifted = chunk.copy()
        shifted.index = pd.MultiIndex.from_arrays(
            [pd.DatetimeIndex(moved), [symbol] * len(moved)], names=["date", "symbol"]
        )
        out.append(shifted[shifted.index.get_level_values("date").notna()])
    return pd.concat(out).sort_index() if out else entries


#: The exact shape step 2 must produce.  Pre-registered: seeds 1-5 crossed with
#: the 2x2, nothing else, nothing missing, nothing twice.
EXPECTED_SEEDS = (1, 2, 3, 4, 5)
EXPECTED_CELLS = ((0.95, 10), (0.95, 40), (0.99, 10), (0.99, 40))

#: Fields every record in one batch must agree on, or the cells describe
#: different experiments and must not be aggregated.
BATCH_SHARED_FIELDS = (
    "execution_policy",
    "split_policy",
    "tier",
    "tier_members_sha256",
)


def build_batch_manifest(records: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Close the batch: exactly the pre-registered cells, one identity, no gaps.

    Every individual record can be perfectly well-formed while the batch as a
    whole is not what was pre-registered -- a seed missing, a cell run twice, or
    two cells produced under different code.  R1/R2 say "if any cell is missing
    or failed the batch is incomplete", and that rule cannot be enforced by
    looking at records one at a time.

    Returns a manifest with ``complete: False`` and the reasons, rather than
    raising: an incomplete batch is a finding to record, not a crash.
    """
    reasons: list[str] = []
    seen: dict[tuple[int, float, int], int] = {}
    for record in records:
        config = record["config"]
        key = (int(config["seed"]), float(config["threshold_q"]), int(config["slots"]))
        seen[key] = seen.get(key, 0) + 1

    expected = {
        (seed, q, slots)
        for seed in EXPECTED_SEEDS
        for q, slots in EXPECTED_CELLS
    }
    for key in sorted(expected - set(seen)):
        reasons.append(f"missing cell seed={key[0]} q={key[1]} slots={key[2]}")
    for key in sorted(set(seen) - expected):
        reasons.append(f"unexpected cell seed={key[0]} q={key[1]} slots={key[2]}")
    for key, count in sorted(seen.items()):
        if count > 1:
            reasons.append(
                f"cell seed={key[0]} q={key[1]} slots={key[2]} appears {count} times"
            )

    identity: dict[str, Any] = {}
    for field in BATCH_SHARED_FIELDS:
        values = {json.dumps(r["config"].get(field), sort_keys=True) for r in records}
        if len(values) > 1:
            reasons.append(f"records disagree on {field}: {sorted(values)}")
        elif values:
            identity[field] = records[0]["config"].get(field)
    for field in ("sha", "dirty"):
        values = {r["code"][field] for r in records}
        if len(values) > 1:
            reasons.append(f"records disagree on code.{field}: {sorted(map(str, values))}")
        elif values:
            identity[f"code_{field}"] = records[0]["code"][field]
    data_hashes = {r["data"]["sha256"] for r in records}
    if len(data_hashes) > 1:
        reasons.append("records disagree on data.sha256")
    elif data_hashes:
        identity["data_sha256"] = records[0]["data"]["sha256"]

    # A cell that never traded has no win rate, so the main effect it feeds is
    # undefined -- the batch is incomplete, not merely unimpressive.
    for record in records:
        for scope, summary in _iter_scopes(record):
            if summary.get("trades", 0) == 0 or summary.get("win_rate") is None:
                reasons.append(
                    f"{record['config']['arm']} has no trades in {scope}"
                )

    return {
        "schema": "invest_ml.mvp_batch_manifest/v1",
        "not_a_verdict": True,
        "created_at": _compact_utc(),
        "expected_cells": len(expected),
        "observed_cells": len(seen),
        "identity": identity,
        "complete": not reasons,
        "reasons": reasons,
    }


def _iter_scopes(record: Mapping[str, Any]):
    yield "full window", record["result"]
    for year, summary in (record.get("by_year") or {}).items():
        yield f"year {year}", summary


#: Pre-registered in Amendment A1, before any step-2 result existed.
R2_MIN_MEDIAN_PP = 5.0


def threshold_main_effect(cells: Mapping[tuple[float, int], Any]) -> float:
    """The 2x2 win-rate main effect of the threshold, averaged over both slots.

    Averaging the two simple effects is the estimand the pre-registration names.
    They are not interchangeable -- step 1 measured +9.04pp at s10 and +6.55pp
    at s40 -- so taking either one alone answers a different question.
    """
    missing = [c for c in EXPECTED_CELLS if c not in cells]
    if missing:
        raise MvpRunError(f"main effect needs all four cells; missing {missing}")
    values = {}
    for cell in EXPECTED_CELLS:
        win = cells[cell]
        if win is None:
            raise MvpRunError(f"cell {cell} has no win rate; the effect is undefined")
        values[cell] = float(win)
    s10 = values[(0.99, 10)] - values[(0.95, 10)]
    s40 = values[(0.99, 40)] - values[(0.95, 40)]
    return (s10 + s40) / 2.0 * 100.0


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def evaluate_step2_gates(records: list[Mapping[str, Any]]) -> dict[str, Any]:
    """R1-R4 exactly as pre-registered.  Incomplete beats a guessed pass.

    The aggregation operators are fixed here, not chosen when the numbers
    arrive: R1 counts signs, R2 and R3 take an unweighted median of unrounded
    effects.  Amendment A1 spells out why median rather than mean or per-year
    5/5, and forbids pooling, trade-count weighting and seed picking.
    """
    manifest = build_batch_manifest(records)
    if not manifest["complete"]:
        return {
            "complete": False,
            "reasons": manifest["reasons"],
            "verdict": "incomplete",
        }

    full: dict[int, dict] = {}
    per_year: dict[str, dict[int, dict]] = {}
    for record in records:
        config = record["config"]
        seed = int(config["seed"])
        cell = (float(config["threshold_q"]), int(config["slots"]))
        full.setdefault(seed, {})[cell] = record["result"]["win_rate"]
        for year, summary in (record.get("by_year") or {}).items():
            per_year.setdefault(year, {}).setdefault(seed, {})[cell] = summary["win_rate"]

    effects = {seed: threshold_main_effect(cells) for seed, cells in sorted(full.items())}
    year_medians = {
        year: _median([threshold_main_effect(c) for c in seeds.values()])
        for year, seeds in sorted(per_year.items())
    }

    r1 = all(v > 0 for v in effects.values())
    r2_median = _median(list(effects.values()))
    r3 = bool(year_medians) and all(v > 0 for v in year_medians.values())

    gates = {
        "R1_all_seeds_positive": {
            "observed": {str(s): round(v, 4) for s, v in effects.items()},
            "pass": r1,
        },
        "R2_median_at_least": {
            "threshold_pp": R2_MIN_MEDIAN_PP,
            "observed_pp": round(r2_median, 4),
            "pass": r2_median >= R2_MIN_MEDIAN_PP,
        },
        "R3_every_year_positive": {
            "observed_pp": {y: round(v, 4) for y, v in year_medians.items()},
            "pass": r3,
        },
        "R4_cost_gate_untouched": {
            "observed": dict(GATES),
            "pass": GATES == {"min_cagr": 0.10, "max_drawdown": -0.20, "stress_fee": 0.010},
        },
    }
    passed = all(g["pass"] for g in gates.values())
    return {
        "schema": "invest_ml.mvp_step2_gates/v1",
        "not_a_verdict": True,
        "complete": True,
        "gates": gates,
        "verdict": "pass" if passed else "fail",
        # Passing these says the threshold effect is real, not that any config
        # cleared the MVP bar -- both q99 cells failed CAGR in step 1.
        "means": "threshold effect is robust" if passed else "not established",
    }


def write_record(record: Mapping[str, Any], *, root: Path | None = None) -> Path:
    """Land one record under ``notes/mvp-runs/`` and return its path."""
    root = Path(root) if root is not None else RECORDS_ROOT
    root.mkdir(parents=True, exist_ok=True)
    name = (
        f"{record['created_at']}-{record['config']['arm']}"
        f"-{record['config_sha256_8']}.json"
    )
    path = root / name
    path.write_text(
        json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


__all__ = [
    "EXECUTION_ENTRY_DELAY",
    "EXECUTION_POLICY",
    "SPLIT_POLICY",
    "EXPECTED_CELLS",
    "EXPECTED_SEEDS",
    "GATES",
    "ArmContext",
    "MvpRunError",
    "Window",
    "DESCRIPTOR_IDENTITY_FIELDS",
    "build_batch_manifest",
    "evaluate_step2_gates",
    "descriptor_identity",
    "eligible_for_full_followup",
    "prepare_arm",
    "resolution_dates",
    "segment_mask",
    "require_single_fit_for_year_split",
    "run_screen",
    "screen_config",
    "threshold_main_effect",
    "write_record",
]
