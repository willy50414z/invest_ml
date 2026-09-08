"""One-shot mechanism probe: can chip features rescue the 2023 direction failure?

**This is not a verdict and cannot become one.**  It is the ``decision_use =
kill_only`` diagnostic that
``notes/research-branches/20260906Z-price-chip-mechanism-probe-charter.md``
commits to, written down before it ran and kept in version control because the
step-1 driver lived only in a session scratchpad -- when that directory was
cleared, the tier bounds went with it and recovering them meant brute-forcing
parameters until one hashed to a surviving record's ``members_sha256``.

The one question
----------------
Step 2 established *why* the edge inverted: the model's high-confidence signals
are extreme oversold mean-reversion patterns, which worked in 2022 (market
median -14.6%) and broke in 2023 (market median +21.1%), when a name that still
fell that far was broken rather than oversold.  So: **can the chip block flip
that directionality, or does it not even get the sign back?**

Not "does price_chip pass the MVP" -- the evaluation window is already burned and
can only give an optimistic upper bound.  Nothing here is evidence that a
strategy works; a good number is at most a lead worth pre-registering on data
nobody has looked at yet.

Why both arms are re-run
------------------------
The existing step-2 price-only numbers are **not** a valid control.  The runner
drops incomplete feature rows before joining labels, so the eligible population
moves when the feature set does, and each model takes its threshold as a
quantile of its own scores on its own select rows.  With 2023's q99 cells
carrying 27-29 trades per seed, a selective row difference far below any
tolerance could flip the tail on its own.  Both arms therefore fit on **one
shared row set**, fingerprinted as ``row_mask_sha256``.

That set is defined by the 18-feature matrix plus the frozen label, and the
price-only arm is the same rows restricted to the 11 price columns -- which is
exact rather than approximate, because ``price_chip_feature_spec()``'s price
block *is* ``default_feature_spec()``.

Seeds
-----
Seed 7 only, fixed by the charter.  Running one seed to size the difference and
then deciding whether to buy the rest is optional stopping: once anyone has seen
a seed's number, that is a look.

Output
------
A single JSON under ``notes/research-branches/`` carrying raw paired summaries
and provenance.  It deliberately has no ``pass``, ``verdict``, ``gates`` or
``P1`` field, and its schema is not ``invest_ml.mvp_screen/v1``: every formal
consumer must refuse it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

from invest_ml.feature.build import build_features, default_feature_spec
from invest_ml.feature.enriched import price_chip_feature_spec
from invest_ml.feature.labels import make_labels
from invest_ml.feature.panel import build_panel
from invest_ml.feature.pit_universe import union_members
from invest_ml.train.mvp_run import (
    EXECUTION_ENTRY_DELAY,
    EXPECTED_CELLS,
    ArmContext,
    MvpRunError,
    _compact_utc,
    _fit_predict,
    _frame_digest,
    _git_state,
    screen_config,
    threshold_main_effect,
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

SCHEMA = "invest_ml.mechanism_probe/v1"
CHARTER = "notes/research-branches/20260906Z-price-chip-mechanism-probe-charter.md"
OUTPUT_ROOT = Path(__file__).resolve().parents[2] / "notes" / "research-branches"

#: The discovery seed, and the only one.  See the module docstring.
PROBE_SEED = 7

#: Result keys the probe is allowed to emit per cell -- exactly the ones the
#: charter names.  ``screen_config`` also computes ``cagr``, ``max_drawdown``,
#: the stress-fee book, the gates and a pass bit; all of that is verdict
#: apparatus, and CAGR in particular is the number most readily quoted as a
#: performance claim.  The question here is only whether the chip block changes
#: the *direction* of the threshold effect, and win rate plus trade count answers
#: it.  Dropping the rest at the boundary is cheaper than trusting a reader.
REPORTED_RESULT_KEYS = ("win_rate", "trades")

#: Fields no probe output may contain, at any depth.  Asserted before writing,
#: because "we agreed not to" is not a guarantee.
FORBIDDEN_KEYS = ("pass", "verdict", "gates", "P1", "p1")


class ProbeError(RuntimeError):
    """The probe cannot produce an honest record."""


def _row_mask_sha256(index: pd.MultiIndex) -> str:
    """Fingerprint of the shared eligibility rows, order-sensitive.

    Both arms must hash to this.  If they ever differ, the comparison is between
    two differently-censored populations and the difference is partly an artefact
    of which rows survived -- so the probe refuses rather than reports.
    """
    hasher = hashlib.sha256()
    for date, symbol in index:
        hasher.update(f"{pd.Timestamp(date).date()}|{symbol}\n".encode("utf-8"))
    return hasher.hexdigest()


def build_shared_rows(
    descriptor: Mapping[str, Any], *, data_root: str | Path | None = None
) -> dict[str, Any]:
    """One panel, one label pass, one eligible row set for both arms.

    ``require_chip=True`` because the 18-feature matrix needs the chip columns;
    the shared set is then whatever survives *that* matrix, so the price-only arm
    is held to the stricter completeness bar rather than the other way round.
    Letting each arm keep its own rows is the failure this function exists to
    prevent.
    """
    members = union_members(descriptor)
    if not members:
        raise ProbeError("tier descriptor has no members")

    panel = build_panel(
        members,
        start=TRAIN.start,
        end=EVALUATE.end,
        require_chip=True,
        data_root=data_root,
    )
    features = build_features(panel, price_chip_feature_spec())
    # Same clock as the corrected screen: the score is read off bar t and the
    # position opens on t+1, so the barriers and exit_offset are measured from
    # the bar the trade actually paid for.
    labels = make_labels(
        panel,
        horizon=int(LABEL["horizon"]),
        tp=LABEL.get("tp"),
        sl=LABEL.get("sl"),
        entry_delay=EXECUTION_ENTRY_DELAY,
    )

    usable = features.dropna()
    joined = usable.join(labels[["label", "exit_offset"]], how="inner").dropna()
    if joined.empty:
        raise ProbeError("no usable rows after feature/label join")

    price_columns = [f.name for f in default_feature_spec().features]
    all_columns = list(usable.columns)
    missing = [c for c in price_columns if c not in all_columns]
    if missing:
        raise ProbeError(
            f"price-only columns {missing} are absent from the price+chip matrix: "
            "the two specs no longer share a price block, so the price-only arm "
            "would not be a subset of the shared rows"
        )

    return {
        "panel": panel,
        "joined": joined,
        "descriptor": descriptor,
        "members": members,
        "columns": {"price_only": price_columns, "price_chip": all_columns},
        "row_mask_sha256": _row_mask_sha256(joined.index),
    }


def arm_context(
    shared: Mapping[str, Any], arm: str, *, seed: int
) -> tuple[ArmContext, str]:
    """Fit one arm on the shared rows, using only that arm's columns.

    Mirrors :func:`invest_ml.train.mvp_run.prepare_arm` from the join onward.  It
    does not call it: ``prepare_arm`` hardcodes ``require_chip=False`` and
    ``default_feature_spec()``, and generalising it would be building the paired
    infrastructure the charter declined to build for a burned window.

    Returns the context and the fingerprint of the rows the model was **actually**
    fitted on.  Hashing the design matrix rather than the frame it came from is
    the point: a future edit that drops rows for one arm -- an arm-specific
    ``dropna``, a filter, a re-join -- changes this hash, and the caller refuses.
    """
    joined: pd.DataFrame = shared["joined"]
    panel: pd.DataFrame = shared["panel"]
    columns = list(shared["columns"][arm])

    dates = joined.index.get_level_values("date")
    x = joined[columns]
    y = (joined["label"] > 0).astype(int)

    # Deliberately NOT purged: this probe ran and was recorded before H-10 was
    # found, and its published numbers came from this masking.  Purging now would
    # make the committed result unreproducible from the code that claims to
    # produce it.  The direction was killed, so there is nothing to re-run; a
    # future probe should use mvp_run.segment_mask instead.
    train_mask = TRAIN.mask(dates)
    select_mask = SELECT.mask(dates)
    eval_mask = EVALUATE.mask(dates)
    if not train_mask.any() or not select_mask.any() or not eval_mask.any():
        raise ProbeError("one of train/select/evaluate is empty")

    model = _fit_predict(x, y, train_mask, seed)
    proba = pd.Series(model.predict_proba(x)[:, 1], index=joined.index)

    closes = panel["close"].unstack("symbol")
    closes = closes.loc[EVALUATE.mask(closes.index)]

    ctx = ArmContext(
        descriptor=shared["descriptor"],
        label=LABEL,
        train=TRAIN,
        select=SELECT,
        evaluate=EVALUATE,
        seed=seed,
        members=list(shared["members"]),
        joined=joined,
        feature_columns=columns,
        proba=proba,
        train_mask=train_mask,
        select_mask=select_mask,
        eval_mask=eval_mask,
        panel=panel,
        closes=closes,
        data_sha256=_frame_digest(x),
    )
    return ctx, _row_mask_sha256(x.index)


def _cell_key(threshold_q: float, slots: int) -> str:
    return f"q{int(threshold_q * 100)}_s{slots}"


def _summarise(record: Mapping[str, Any]) -> dict[str, Any]:
    """Strip a screen record down to what a diagnostic is allowed to say."""
    result = record["result"]
    out: dict[str, Any] = {
        k: result[k] for k in REPORTED_RESULT_KEYS if k in result
    }
    out["threshold_value"] = record["threshold_value"]
    out["funnel"] = dict(record["funnel"])
    out["by_year"] = {
        year: {k: book[k] for k in (*REPORTED_RESULT_KEYS, "entries") if k in book}
        for year, book in record.get("by_year", {}).items()
    }
    return out


def _main_effects(cells: Mapping[str, Any], years: list[str]) -> dict[str, Any]:
    """The 2x2 threshold main effect overall and per year, or why it is undefined.

    A cell with no trades has no win rate, so the effect it feeds is undefined
    rather than zero -- ``threshold_main_effect`` says so by raising, and that
    reason is reported instead of a number.
    """
    def effect(pick) -> Any:
        try:
            return round(threshold_main_effect({c: pick(c) for c in EXPECTED_CELLS}), 4)
        except MvpRunError as exc:
            return {"undefined": str(exc)}

    out: dict[str, Any] = {
        "full": effect(lambda c: cells[_cell_key(*c)].get("win_rate"))
    }
    for year in years:
        out[year] = effect(
            lambda c, y=year: cells[_cell_key(*c)]["by_year"].get(y, {}).get("win_rate")
        )
    return out


def _paired_difference(arms: Mapping[str, Any], keys: list[str]) -> dict[str, Any]:
    """price_chip minus price_only, in win-rate percentage points.

    Reported only where both sides are numbers.  This is a difference of two
    point estimates on one shared row set at one seed: it has no interval, and
    the charter forbids reading it as a performance claim.
    """
    out: dict[str, Any] = {}
    for key in keys:
        chip = arms["price_chip"]["main_effect_pp"].get(key)
        price = arms["price_only"]["main_effect_pp"].get(key)
        out[key] = (
            round(chip - price, 4)
            if isinstance(chip, (int, float)) and isinstance(price, (int, float))
            else {"undefined": "one side has no defined main effect"}
        )
    return out


def _assert_clean(payload: Any, path: str = "$") -> None:
    """Refuse to write anything carrying verdict vocabulary."""
    if isinstance(payload, dict):
        for key, value in payload.items():
            if key in FORBIDDEN_KEYS:
                raise ProbeError(
                    f"{path}.{key} is a verdict field; this schema must not carry one"
                )
            _assert_clean(value, f"{path}.{key}")
    elif isinstance(payload, list):
        for i, value in enumerate(payload):
            _assert_clean(value, f"{path}[{i}]")


def run_probe(
    tier_name: str = "mid_small",
    *,
    seed: int = PROBE_SEED,
    data_root: str | Path | None = None,
) -> dict[str, Any]:
    """Both arms, one shared row set, the full 2x2 with a per-year split."""
    descriptor = build_descriptor(TIERS[tier_name], data_root=data_root)
    shared = build_shared_rows(descriptor, data_root=data_root)
    print(
        f"shared rows: {len(shared['joined'])} "
        f"row_mask={shared['row_mask_sha256'][:12]} "
        f"columns={len(shared['columns']['price_chip'])}"
    )

    arms: dict[str, Any] = {}
    years: list[str] = []
    for arm in ("price_only", "price_chip"):
        ctx, fitted_rows = arm_context(shared, arm, seed=seed)
        # The shared row set is the probe's whole claim to being a paired
        # comparison, so it is verified against the matrix the model saw rather
        # than assumed from the code path that built it.
        if fitted_rows != shared["row_mask_sha256"]:
            raise ProbeError(
                f"{arm} fitted on rows hashing to {fitted_rows[:12]}, shared set is "
                f"{shared['row_mask_sha256'][:12]}: the arms are not paired"
            )
        cells: dict[str, Any] = {}
        for threshold_q, slots in EXPECTED_CELLS:
            record = screen_config(
                ctx,
                threshold_q=threshold_q,
                slots=slots,
                fee=FEE,
                arm=f"{arm}_{_cell_key(threshold_q, slots)}_seed{seed}",
                by_year=True,
            )
            summary = _summarise(record)
            cells[_cell_key(threshold_q, slots)] = summary
            years = sorted({*years, *summary["by_year"]})
            print(
                f"  {arm:11} {_cell_key(threshold_q, slots):8} "
                f"win={summary.get('win_rate')} trades={summary.get('trades')}"
            )
        arms[arm] = {
            "feature_spec": {
                "name": (
                    "default_feature_spec (price block of price_chip_feature_spec)"
                    if arm == "price_only"
                    else "price_chip_feature_spec"
                ),
                "columns": list(shared["columns"][arm]),
                "n_columns": len(shared["columns"][arm]),
            },
            "data_sha256": ctx.data_sha256,
            "cells": cells,
            "main_effect_pp": _main_effects(cells, years),
        }

    return {
        "schema": SCHEMA,
        "purpose": "mechanism_diagnostic",
        "not_a_verdict": True,
        "promotion_eligible": False,
        "decision_use": "kill_only",
        "charter": CHARTER,
        "reading": (
            "Raw paired summaries on a burned evaluation window at one seed. "
            "Not evidence that any strategy works, and not a confirmation of "
            "anything: a favourable number may only motivate a new "
            "pre-registration on unseen data."
        ),
        "created_at": _compact_utc(),
        "code": _git_state(),
        "config": {
            "tier": descriptor["tier"],
            "tier_members_sha256": descriptor["members_sha256"],
            "seed": seed,
            "label": dict(LABEL),
            "fee": FEE,
            "train": TRAIN.as_dict(),
            "select": SELECT.as_dict(),
            "evaluate": EVALUATE.as_dict(),
            "cells": [list(c) for c in EXPECTED_CELLS],
        },
        "shared_rows": {
            "row_mask_sha256": shared["row_mask_sha256"],
            "rows": int(len(shared["joined"])),
            "symbols": int(len(shared["members"])),
            "defined_by": (
                "price_chip_feature_spec().dropna() joined to the frozen label; "
                "the price-only arm is the same rows restricted to the 11 price "
                "columns, which is exact because that block is default_feature_spec()"
            ),
        },
        "arms": arms,
        "paired_difference_pp": _paired_difference(arms, ["full", *years]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="price_chip mechanism probe")
    parser.add_argument("--tier", default="mid_small", choices=sorted(TIERS))
    parser.add_argument("--data-root", default=None)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    payload = run_probe(args.tier, data_root=args.data_root)
    _assert_clean(payload)

    out = (
        Path(args.out)
        if args.out
        # Day-stamped the way the charter is, not ISO-shaped: the hold-out audit
        # scans notes/ for in-range date tokens, and a filename is a token.
        else OUTPUT_ROOT / f"{payload['created_at'][:8]}Z-price-chip-mechanism-probe.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"\nwrote {out}")
    print(json.dumps(payload["paired_difference_pp"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main tests
    raise SystemExit(main())


__all__ = [
    "PROBE_SEED",
    "SCHEMA",
    "ProbeError",
    "arm_context",
    "build_shared_rows",
    "main",
    "run_probe",
]
