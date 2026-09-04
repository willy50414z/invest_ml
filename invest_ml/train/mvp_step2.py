"""Driver for MVP-L step 2: the pre-registered robustness screen.

This is the entry point the pre-registration describes, in version control on
purpose.  Step 1 was driven by an ad-hoc snippet that lived only in a session
scratchpad; when that directory was cleared the tier bounds went with it, and
recovering them meant brute-forcing candidate parameters until one hashed to the
``members_sha256`` a surviving record happened to carry.  A screen whose
definition exists only in someone's terminal is not reproducible, whatever its
records say.

What it runs
------------
Five pre-registered seeds, each fitted once, each screened over the full 2x2
(``threshold_q`` in {0.95, 0.99} x ``slots`` in {10, 40}), with the per-year
split taken off that same fit.  Twenty records, one closed batch manifest, one
machine-decided verdict on R1-R4.

What it deliberately does not do
--------------------------------
It never picks a seed, never re-thresholds per year, and never reports a subset.
The batch is complete or it is incomplete; a partially-run batch has no verdict.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from invest_ml.feature.pit_universe import (
    Tier,
    annual_turnover,
    build_tier_descriptor,
    eligible_symbols,
)
from invest_ml.train.mvp_run import (
    EXPECTED_CELLS,
    EXPECTED_SEEDS,
    MvpRunError,
    RECORDS_ROOT,
    Window,
    build_batch_manifest,
    evaluate_step2_gates,
    prepare_arm,
    screen_config,
    write_record,
)

#: Recovered from the surviving step-1 records by hash, not by guesswork: these
#: are the only parameters whose descriptor reproduces the ``members_sha256``
#: those records carry.  Changing any of them changes which names are traded and
#: makes the corrected run incomparable with the step-1 result it replaces.
TIER_YEARS = tuple(range(2015, 2024))
TIER_MIN_BARS = 60
TIER_SOURCES = ("price", "chip")
TIERS = {
    "large": Tier("large", 1, 150),
    "mid_small": Tier("mid_small", 151, 450),
}

#: Proof the universe is the one step 1 traded.  Recovered by searching the
#: parameter space until a descriptor reproduced the hash a surviving record
#: carries -- a hash can verify a descriptor even though it cannot describe one,
#: which is the whole reason this search was necessary and why the full
#: parameters are now written down instead of living in someone's shell.
RECOVERED_MEMBERS_SHA256 = {
    "large": "cd707c3a5f22",
    "mid_small": "4dfeec094a78",
}

TRAIN = Window("2015-01-01", "2020-12-31")
SELECT = Window("2021-01-01", "2021-12-31")
EVALUATE = Window("2022-02-01", "2023-12-31")
LABEL = {"horizon": 20, "tp": 0.10, "sl": 0.05}
FEE = 0.005

#: Step 1's discovery seed.  Reported alongside, never counted in R1/R2 --
#: finding and confirming on the same draw is not independent evidence.
DISCOVERY_SEED = 7


def build_descriptor(tier: Tier, *, data_root: str | Path | None = None) -> dict[str, Any]:
    """The tier exactly as step 1 built it, verified against the recorded hash."""
    turnover = annual_turnover(
        eligible_symbols(sources=TIER_SOURCES, data_root=data_root), data_root=data_root
    )
    descriptor = build_tier_descriptor(
        tier,
        TIER_YEARS,
        turnover,
        min_bars=TIER_MIN_BARS,
        sources=TIER_SOURCES,
    )
    expected = RECOVERED_MEMBERS_SHA256.get(tier.name)
    if expected and not descriptor["members_sha256"].startswith(expected):
        raise MvpRunError(
            f"{tier.name} descriptor hashes to {descriptor['members_sha256'][:12]}, "
            f"expected {expected}: the universe is not the one step 1 traded"
        )
    return descriptor


def run_cells(
    tier: Tier,
    seeds: Sequence[int],
    *,
    by_year: bool,
    data_root: str | Path | None = None,
    records_root: Path | None = None,
) -> list[dict[str, Any]]:
    """One fit per seed, every cell of the 2x2 off that fit."""
    descriptor = build_descriptor(tier, data_root=data_root)
    records: list[dict[str, Any]] = []
    for seed in seeds:
        ctx = prepare_arm(
            descriptor,
            label=LABEL,
            train=TRAIN,
            select=SELECT,
            evaluate=EVALUATE,
            seed=seed,
            data_root=data_root,
        )
        for threshold_q, slots in EXPECTED_CELLS:
            arm = f"{tier.name}_q{int(threshold_q * 100)}_s{slots}_seed{seed}"
            record = screen_config(
                ctx,
                threshold_q=threshold_q,
                slots=slots,
                fee=FEE,
                arm=arm,
                by_year=by_year,
            )
            path = write_record(record, root=records_root)
            print(
                f"  {arm:34} win={record['result']['win_rate']} "
                f"trades={record['result']['trades']:5d} -> {path.name}"
            )
            records.append(record)
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tier", default="mid_small", choices=sorted(TIERS))
    parser.add_argument(
        "--stage",
        required=True,
        choices=("corrected-step1", "step2"),
        help="corrected-step1 re-runs the 2x2 at the discovery seed under the "
        "fixed clock; step2 runs the pre-registered five seeds",
    )
    parser.add_argument("--data-root", default=None)
    parser.add_argument("--records-root", default=None)
    args = parser.parse_args(argv)

    tier = TIERS[args.tier]
    records_root = Path(args.records_root) if args.records_root else RECORDS_ROOT
    seeds = (DISCOVERY_SEED,) if args.stage == "corrected-step1" else EXPECTED_SEEDS

    print(f"{args.stage}: tier={tier.name} rank={tier.rank_lo}..{tier.rank_hi} seeds={list(seeds)}")
    records = run_cells(
        tier,
        seeds,
        by_year=args.stage == "step2",
        data_root=args.data_root,
        records_root=records_root,
    )

    if args.stage == "step2":
        verdict = evaluate_step2_gates(records)
        print(json.dumps(verdict, ensure_ascii=False, indent=2))
        return 0 if verdict.get("complete") else 1

    manifest = build_batch_manifest(records)
    # A single-seed batch is not the pre-registered twenty; the manifest will say
    # so, and that is correct.  What matters here is that the four cells agree on
    # code, data and policy.
    print(json.dumps({k: manifest[k] for k in ("identity", "observed_cells")},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main tests
    raise SystemExit(main())


__all__ = [
    "DISCOVERY_SEED",
    "EVALUATE",
    "LABEL",
    "SELECT",
    "TIERS",
    "TRAIN",
    "build_descriptor",
    "main",
    "run_cells",
]
