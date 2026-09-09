"""One table of every run record, so "what have we tried?" is a query.

``notes/mvp-runs/`` already holds a replayable record per execution -- that part
of the留存 discipline works.  What it lacks is a view: answering "have we ever
screened the large tier under the corrected clock?" meant reading thirty-six JSON
files by hand.  Since the trial count is the FDR denominator, "what have we
tried" needs to be cheap to ask, not merely possible to reconstruct.

This reads; it never writes a record and never runs a model.  It is a lens over
留存, not a new source of truth, so a record it cannot parse is reported as
unreadable rather than skipped -- a silently dropped row would understate the
very count this exists to make visible.

Legacy clock
------------
Records written before Amendment A2 carry no ``execution_policy``.  Those are the
runs whose exit dates were scheduled with future information, and their results
are withdrawn as evidence.  They still count as trials, so they are listed, but
the clock column says which is which and refuses to let the two be read as one
series.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Iterator, Mapping

from invest_ml.train.mvp_run import EXECUTION_POLICY, RECORDS_ROOT, SPLIT_POLICY
from invest_ml.train.financial_events import (
    EVENT_LEDGER,
    FinancialEventError,
    project_events,
    read_events,
)

#: Schemas that are screens, i.e. that carry a gate verdict and count as trials.
SCREEN_SCHEMA = "invest_ml.mvp_screen/v1"

#: Diagnostics that deliberately do NOT spend a trial: the price_chip probe was
#: run at a fixed count of 24, and the feasibility bounds fit no model at all.
NON_TRIAL_SCHEMAS = (
    "invest_ml.mechanism_probe/v1",
    "invest_ml.feasibility_ceiling/v1",
    "invest_ml.financial_feasibility/v1",
)

#: Diagnostics that DO spend one.  Not being a screen and not costing a trial are
#: different properties, and conflating them understates the FDR denominator --
#: trial 25 fits five models per fold and is pre-registered as ``24 -> 25``.
TRIAL_SPENDING_SCHEMAS = (
    "invest_ml.scarcity_mechanism/v1",
    "invest_ml.rank_alignment/v1",
    "invest_ml.rank_target/v1",
)


class IndexError_(RuntimeError):
    """The index cannot be built honestly."""


def iter_records(root: Path | None = None) -> Iterator[tuple[Path, Any]]:
    """Every JSON under the records root, parsed or reported as broken."""
    base = Path(root) if root is not None else RECORDS_ROOT
    if not base.exists():
        raise IndexError_(f"records root does not exist: {base}")
    for path in sorted(base.glob("*.json")):
        try:
            yield path, json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            yield path, exc


def summarise(path: Path, record: Any) -> dict[str, Any]:
    """One row. Unreadable and unrecognised records get a row too, never silence."""
    if isinstance(record, Exception):
        return {"file": path.name, "status": "unreadable", "detail": str(record)}
    if not isinstance(record, Mapping):
        return {"file": path.name, "status": "unreadable", "detail": "not an object"}

    schema = record.get("schema", "")
    row: dict[str, Any] = {
        "file": path.name,
        "schema": schema,
        "created_at": record.get("created_at"),
        "code_sha": (record.get("code") or {}).get("sha", "")[:7],
        "code_dirty": (record.get("code") or {}).get("dirty"),
    }
    if schema != SCREEN_SCHEMA:
        # The record's own declaration wins where it makes one; only fall back to
        # the schema list for records that predate the field.
        declared = record.get("counts_as_trial")
        if declared is None:
            declared = schema in TRIAL_SPENDING_SCHEMAS
        known = schema in NON_TRIAL_SCHEMAS or schema in TRIAL_SPENDING_SCHEMAS
        row.update(
            {
                "status": ("diagnostic" if known else "unrecognised"),
                "counts_as_trial": bool(declared),
                "trial_count": record.get("trial_count"),
            }
        )
        return row

    config = record.get("config") or {}
    result = record.get("result") or {}
    funnel = record.get("funnel") or {}
    policy = config.get("execution_policy")
    # How many of the entries actually offered to the simulator became trades.
    # A low ratio means the book was turning signals away, so the strategy was
    # capacity-bound rather than signal-starved -- the opposite diagnosis, and
    # the opposite fix.  Skips come from slots being full, cash being short, or
    # the symbol already being held, and the record cannot separate the three.
    offered = funnel.get("in_tier_on_the_open_bar")
    filled = funnel.get("filled")
    fill_ratio = (
        filled / offered if isinstance(offered, int) and offered > 0 else None
    )
    row.update(
        {
            "status": "screen",
            "counts_as_trial": True,
            "tier": config.get("tier"),
            "seed": config.get("seed"),
            "threshold_q": config.get("threshold_q"),
            "slots": config.get("slots"),
            "fee": config.get("fee"),
            "label": config.get("label"),
            "config_sha8": record.get("config_sha256_8"),
            # No policy field means the record predates the clock fix, so its
            # exits were scheduled from a future path.  It still spent a trial.
            "clock": policy or "legacy_clock_invalid",
            "clock_valid": policy == EXECUTION_POLICY,
            # H-10: no split_policy means the fit saw training rows whose label
            # path ran into the select year.  A second, independent reason a
            # record is legacy -- tracked separately so the two never merge.
            "split": config.get("split_policy") or "legacy_unpurged",
            "split_valid": config.get("split_policy") == SPLIT_POLICY,
            "cagr": result.get("cagr"),
            "max_drawdown": result.get("max_drawdown"),
            "trades": result.get("trades"),
            "offered": offered,
            "filled": filled,
            "fill_ratio": None if fill_ratio is None else round(fill_ratio, 4),
            "passes_gates": record.get("pass"),
        }
    )
    return row


def build_index(root: Path | None = None) -> dict[str, Any]:
    rows = [summarise(p, r) for p, r in iter_records(root)]
    base = Path(root) if root is not None else RECORDS_ROOT
    event_path = base / EVENT_LEDGER.name
    if event_path.exists():
        try:
            projected = project_events(read_events(event_path))
        except FinancialEventError as exc:
            rows.append(
                {
                    "file": event_path.name,
                    "schema": "invest_ml.financial_screen_event/v1",
                    "status": "unreadable",
                    "detail": str(exc),
                }
            )
        else:
            for row in projected:
                row.setdefault("file", event_path.name)
                rows.append(row)
    screens = [r for r in rows if r["status"] == "screen"]
    return {
        "rows": rows,
        "totals": {
            "files": len(rows),
            "screens": len(screens),
            "screens_on_corrected_clock": sum(1 for r in screens if r["clock_valid"]),
            "screens_on_legacy_clock": sum(1 for r in screens if not r["clock_valid"]),
            "screens_purged": sum(1 for r in screens if r["split_valid"]),
            "screens_unpurged": sum(1 for r in screens if not r["split_valid"]),
            "screens_passing_all_gates": sum(1 for r in screens if r["passes_gates"]),
            "screens_with_fill_ratio": sum(
                1 for r in screens if r.get("fill_ratio") is not None
            ),
            "max_fill_ratio": max(
                (r["fill_ratio"] for r in screens if r.get("fill_ratio") is not None),
                default=None,
            ),
            "diagnostics": sum(1 for r in rows if r["status"] == "diagnostic"),
            "diagnostics_spending_a_trial": sum(
                1
                for r in rows
                if r["status"] == "diagnostic" and r["counts_as_trial"]
            ),
            "unreadable": sum(1 for r in rows if r["status"] == "unreadable"),
            "unrecognised": sum(1 for r in rows if r["status"] == "unrecognised"),
            "financial_screen_trials": sum(
                1 for r in rows if r["status"] == "financial_screen"
            ),
            "invalid": sum(1 for r in rows if r["status"] == "invalid"),
        },
        "tiers_screened_on_corrected_clock": sorted(
            {r["tier"] for r in screens if r["clock_valid"] and r["tier"]}
        ),
        "tiers_fully_current": sorted(
            {
                r["tier"]
                for r in screens
                if r["clock_valid"] and r["split_valid"] and r["tier"]
            }
        ),
    }


def _fmt(value: Any, width: int, spec: str = "") -> str:
    if value is None:
        return "-".ljust(width)
    return format(value, spec).ljust(width) if spec else str(value).ljust(width)


def render(index: Mapping[str, Any]) -> str:
    lines = [
        f"{'created_at':17}{'tier':11}{'seed':5}{'q':6}{'slot':5}"
        f"{'clock':10}{'cagr':>10}{'dd':>9}{'trades':>7}  pass  cfg",
        "-" * 96,
    ]
    for row in index["rows"]:
        if row["status"] != "screen":
            lines.append(
                f"{_fmt(row.get('created_at'), 17)}{row['status']:<11}"
                f"{'':<16}{'':<10}{'':>26}        {row.get('schema', '')}"
            )
            continue
        lines.append(
            f"{_fmt(row['created_at'], 17)}{_fmt(row['tier'], 11)}"
            f"{_fmt(row['seed'], 5)}{_fmt(row['threshold_q'], 6)}"
            f"{_fmt(row['slots'], 5)}"
            f"{('ok' if row['clock_valid'] and row['split_valid'] else 'LEGACY'):<10}"
            f"{row['cagr']:>10.4f}{row['max_drawdown']:>9.4f}{row['trades']:>7d}"
            f"{('-' if row['fill_ratio'] is None else format(row['fill_ratio'], '.1%')):>7}"
            f"  {'Y' if row['passes_gates'] else '.'}     {row['config_sha8']}"
        )
    totals = index["totals"]
    lines += [
        "-" * 96,
        f"files={totals['files']}  screens={totals['screens']} "
        f"(corrected clock {totals['screens_on_corrected_clock']}, "
        f"legacy {totals['screens_on_legacy_clock']})  "
        f"passing all gates={totals['screens_passing_all_gates']}",
        # Records are not trials: step 2's twenty screens are one pre-registered
        # closed batch with a single pass/fail bit, so the ledger says 25 while
        # thirty-five screen records sit on disk.  Reading this table as the FDR
        # denominator would double-count that batch.
        "NOTE: record count != trial count. Step 2's 20 records are one "
        "pre-registered batch counting as 1; see notes/mvp-runs/README.md.",
        f"diagnostic records={totals['diagnostics']} "
        f"(spending a trial: {totals['diagnostics_spending_a_trial']})  "
        f"unreadable={totals['unreadable']}  unrecognised={totals['unrecognised']}",
        (
            f"highest fill ratio across screens: {totals['max_fill_ratio']:.1%} "
            "-- the book turned the rest away, so these runs were capacity-bound, "
            "not signal-starved"
            if totals["max_fill_ratio"] is not None
            else "no screen carries a funnel"
        ),
        f"purged (H-10) screens={totals['screens_purged']}  "
        f"unpurged={totals['screens_unpurged']}",
        f"tiers screened on the corrected clock: "
        f"{index['tiers_screened_on_corrected_clock'] or 'none'}",
        f"tiers current on BOTH clock and purge: "
        f"{index['tiers_fully_current'] or 'none'}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="index every run record")
    parser.add_argument("--records-root", default=None)
    parser.add_argument("--json", action="store_true", help="emit the index as JSON")
    args = parser.parse_args(argv)

    index = build_index(Path(args.records_root) if args.records_root else None)
    if args.json:
        print(json.dumps(index, ensure_ascii=False, indent=2))
    else:
        print(render(index))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main tests
    raise SystemExit(main())


__all__ = [
    "NON_TRIAL_SCHEMAS",
    "TRIAL_SPENDING_SCHEMAS",
    "SCREEN_SCHEMA",
    "build_index",
    "iter_records",
    "main",
    "render",
    "summarise",
]
