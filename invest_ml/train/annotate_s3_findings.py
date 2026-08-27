"""Annotate S-3 ledger findings without rewriting historical rows.

Default mode is dry-run.  Use ``--apply`` only after director review: it appends
new TrialLedger snapshots for the booked credibility downgrade and the two
legacy audit dispositions.  ``--emit-mirror-payload`` writes the invest_lab
registry mirror payload without touching the registry.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, TextIO

from .ledger import TrialLedger, credibility_status

LEDGER_PATH = Path("runs/trials.jsonl")
MIRROR_PAYLOAD_PATH = Path("runs/s3-registry-mirror-payload.json")

BOOKED_TRIAL_ID = "bb5bd7cb5b11"
AUDIT_LEGACY_TRIAL_IDS = ("f5ec4d7770c3", "dde917bf5209")
EVIDENCE_REF = "notes/reviews/2026-08-27-生死線-booked-verdict.md"
DECIDED_BY = "codex+deepseek-arbiter/director-verified"
DECIDED_AT = "2026-08-27T00:00:00+00:00"

BATCH_ID = "ext::tw_long_tb::2022-2023::lgbm_pc_modreg_v3"
SIGNAL_ID = "lgbm_pc_modreg_v3"
MODEL_SHA256 = "12da0c6a08b12bd1e32cd6e5e454966fe3f011ef8c47cdb7902be73cc700a7e2"

CREDIBILITY_REASON = (
    "selection (feature set + regularization) for the booked finalist appears "
    "to have used HOLDOUT-segment lift (notes/lgbm_pc_modreg_v3-裁決報告.md §7); "
    "audit-grade evidence, not replay-grade; codex + deepseek arbiter, "
    "director-verified 2026-08-27"
)
AUDIT_REASON = (
    "trial notes explicitly say holdout lift / holdout basket lift; treated as "
    "a holdout look for multiple-testing accounting without retroactively "
    "writing inner_metric.kind (S-3 red line)"
)


def credibility_patch() -> dict[str, str]:
    return {
        "status": "not_credible",
        "reason": CREDIBILITY_REASON,
        "evidence_ref": EVIDENCE_REF,
        "decided_by": DECIDED_BY,
        "decided_at": DECIDED_AT,
    }


def mirror_payload() -> dict[str, Any]:
    return {
        "batch_id": BATCH_ID,
        "signal_id": SIGNAL_ID,
        "model_sha256": MODEL_SHA256,
        "credibility_patch": credibility_patch(),
        "evidence_refs": [
            EVIDENCE_REF,
            "notes/lgbm_pc_modreg_v3-裁決報告.md",
            "docs/06-測試與裁決摘要.md",
        ],
    }


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _write_payload(path: Path, out: TextIO) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_json_dumps(mirror_payload()) + "\n", encoding="utf-8")
    print(f"wrote mirror payload: {path}", file=out)


def _already_audited(trial) -> bool:
    audit = trial.audit or {}
    return (
        isinstance(audit, dict)
        and audit.get("disposition") == "holdout_look_legacy"
        and audit.get("evidence_ref") == EVIDENCE_REF
    )


def run(
    *,
    apply: bool = False,
    ledger_path: str | Path = LEDGER_PATH,
    emit_mirror_payload: str | Path | None = None,
    out: TextIO | None = None,
) -> int:
    out = out or sys.stdout
    ledger = TrialLedger(ledger_path)

    print("APPLY MODE: append S-3 annotations." if apply else "DRY RUN: no ledger writes.", file=out)
    print(f"ledger_path: {ledger_path}", file=out)

    booked = ledger.get(BOOKED_TRIAL_ID)
    if credibility_status(booked) == "not_credible":
        print(f"skip credibility: {BOOKED_TRIAL_ID} already not_credible", file=out)
    else:
        print(f"would mark not_credible: {BOOKED_TRIAL_ID}", file=out)
        print(_json_dumps(credibility_patch()), file=out)
        if apply:
            ledger.mark_not_credible(
                BOOKED_TRIAL_ID,
                reason=CREDIBILITY_REASON,
                evidence_ref=EVIDENCE_REF,
                decided_by=DECIDED_BY,
                decided_at=DECIDED_AT,
            )

    for trial_id in AUDIT_LEGACY_TRIAL_IDS:
        trial = ledger.get(trial_id)
        if _already_audited(trial):
            print(f"skip audit: {trial_id} already holdout_look_legacy", file=out)
            continue
        print(f"would annotate audit: {trial_id}", file=out)
        if apply:
            ledger.annotate_audit(
                trial_id,
                disposition="holdout_look_legacy",
                reason=AUDIT_REASON,
                evidence_ref=EVIDENCE_REF,
                decided_by=DECIDED_BY,
                decided_at=DECIDED_AT,
            )

    if emit_mirror_payload is not None:
        _write_payload(Path(emit_mirror_payload), out)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Append S-3 credibility/audit annotations to the local ledger."
    )
    parser.add_argument("--apply", action="store_true", help="append ledger snapshots")
    parser.add_argument(
        "--ledger-path",
        default=str(LEDGER_PATH),
        help="TrialLedger JSONL path (default: runs/trials.jsonl)",
    )
    parser.add_argument(
        "--emit-mirror-payload",
        default=None,
        help="write invest_lab registry mirror payload JSON without touching registry",
    )
    args = parser.parse_args(argv)
    return run(
        apply=args.apply,
        ledger_path=args.ledger_path,
        emit_mirror_payload=args.emit_mirror_payload,
    )


if __name__ == "__main__":
    raise SystemExit(main())
