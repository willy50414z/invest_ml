"""Mirror the applied S-3 credibility finding into the invest_lab registry.

The local ledger remains the authoritative audit trail.  This command only
adds the same credibility object to the already-booked registry batch/result;
it does not change the verdict, p-value, FDR result, or family size.

Default mode is read-only.  ``--apply`` requires an exclusive backup path and
updates both registry rows in one transaction.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, TextIO

from research_workflow_v3 import registry_db

from . import annotate_s3_findings as s3
from .ledger import TrialLedger, credibility_status

RESEARCH_LINE = "ext::tw_long_tb::2022-2023"
EXPECTED_P_VALUE = 9.999000099990002e-05
DECISION_REASON = (
    "credibility-not-credible after booking: finalist selection may have used "
    "the booked HOLDOUT segment; alpha remains spent and the row remains in "
    "the merged-FDR denominator; see spec_json.credibility.evidence_ref"
)

UPDATE_BATCH_SQL = """
UPDATE test_batches
SET spec_json = jsonb_set(
        COALESCE(spec_json, '{}'::jsonb),
        '{credibility}',
        COALESCE(spec_json->'credibility', '{}'::jsonb)
            || %(new_credibility)s::jsonb,
        true
    ),
    decision_reasons = %(new_decision_reasons)s::jsonb
WHERE batch_id = %(batch_id)s
  AND research_line = %(research_line)s
  AND family_kind = 'external_signal'
  AND spec_json->>'signal_id' = %(signal_id)s
  AND spec_json->'provenance'->>'model_sha256' = %(model_sha256)s
"""

UPDATE_RESULT_SQL = """
UPDATE test_results
SET metrics = jsonb_set(
        COALESCE(metrics, '{}'::jsonb),
        '{credibility}',
        COALESCE(metrics->'credibility', '{}'::jsonb)
            || %(new_credibility)s::jsonb,
        true
    )
WHERE batch_id = %(batch_id)s
  AND candidate_id = %(signal_id)s
  AND metrics->'provenance'->>'model_sha256' = %(model_sha256)s
"""


class MirrorError(RuntimeError):
    """The registry or local evidence is not the exact S-3 target."""


def _json_dumps(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        default=_json_default,
    )


def _json_default(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def _load_inputs(*, ledger_path: Path, payload_path: Path) -> dict[str, Any]:
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    expected = s3.mirror_payload()
    if payload != expected:
        raise MirrorError(f"mirror payload does not match S-3 constants: {payload_path}")

    ledger = TrialLedger(ledger_path)
    booked = ledger.get(s3.BOOKED_TRIAL_ID)
    if credibility_status(booked) != "not_credible":
        raise MirrorError("local booked trial is not marked not_credible")
    for trial_id in s3.AUDIT_LEGACY_TRIAL_IDS:
        if not s3._already_audited(ledger.get(trial_id)):
            raise MirrorError(f"local legacy trial is not S-3 audited: {trial_id}")
    if ledger.summary()["multiple_testing_unknown_trials"] != 0:
        raise MirrorError("local ledger still has unknown multiple-testing trials")
    ledger.multiple_testing_spent()
    return payload


def _validate_batch(batch: dict[str, Any] | None) -> dict[str, Any]:
    if batch is None:
        raise MirrorError(f"target batch not found: {s3.BATCH_ID}")
    checks = {
        "batch_id": s3.BATCH_ID,
        "research_line": RESEARCH_LINE,
        "family_kind": "external_signal",
        "verdict": "pass",
        "family_size": 1,
    }
    for key, expected in checks.items():
        if batch.get(key) != expected:
            raise MirrorError(
                f"batch {key} is {batch.get(key)!r}, expected {expected!r}"
            )
    spec = batch.get("spec_json") or {}
    if not isinstance(spec, dict):
        raise MirrorError("target batch spec_json is not a dict")
    if spec.get("signal_id") != s3.SIGNAL_ID:
        raise MirrorError("target batch signal_id does not match S-3 payload")
    provenance = spec.get("provenance") or {}
    if provenance.get("model_sha256") != s3.MODEL_SHA256:
        raise MirrorError("target batch provenance model_sha256 does not match")
    _validate_existing_credibility(spec.get("credibility"), "test_batches")
    return batch


def _fetch_result(conn) -> tuple[str, float, bool, dict[str, Any]]:
    row = conn.execute(
        "SELECT candidate_id, p_value, fdr_reject, metrics "
        "FROM test_results WHERE batch_id = %s",
        (s3.BATCH_ID,),
    ).fetchone()
    if row is None:
        raise MirrorError(f"batch {s3.BATCH_ID} has no test_results row")
    candidate_id, p_value, fdr_reject, metrics = row
    if candidate_id != s3.SIGNAL_ID:
        raise MirrorError("target result candidate_id does not match S-3 payload")
    if p_value is None or not math.isclose(
        float(p_value), EXPECTED_P_VALUE, rel_tol=0.0, abs_tol=1e-15
    ):
        raise MirrorError(f"target result p_value is unexpected: {p_value!r}")
    if fdr_reject is not True:
        raise MirrorError(f"target result fdr_reject is unexpected: {fdr_reject!r}")
    metrics = metrics or {}
    if not isinstance(metrics, dict):
        raise MirrorError("target result metrics is not a dict")
    provenance = metrics.get("provenance") or {}
    if provenance.get("model_sha256") != s3.MODEL_SHA256:
        raise MirrorError("target result provenance model_sha256 does not match")
    _validate_existing_credibility(metrics.get("credibility"), "test_results")
    return str(candidate_id), float(p_value), bool(fdr_reject), metrics


def _validate_existing_credibility(value: Any, location: str) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        raise MirrorError(f"{location} credibility is not a dict")
    for key, expected in s3.credibility_patch().items():
        if key in value and value[key] != expected:
            raise MirrorError(
                f"{location} credibility.{key} conflicts with S-3 payload"
            )


def _already_mirrored(batch: dict[str, Any], metrics: dict[str, Any]) -> bool:
    patch = s3.credibility_patch()
    batch_credibility = (batch.get("spec_json") or {}).get("credibility") or {}
    result_credibility = metrics.get("credibility") or {}
    reasons = batch.get("decision_reasons") or []
    return (
        all(batch_credibility.get(key) == value for key, value in patch.items())
        and all(result_credibility.get(key) == value for key, value in patch.items())
        and DECISION_REASON in reasons
    )


def _decision_reasons(batch: dict[str, Any]) -> list[str]:
    reasons = batch.get("decision_reasons") or []
    if not isinstance(reasons, list) or not all(isinstance(x, str) for x in reasons):
        raise MirrorError("target batch decision_reasons is not a string list")
    return reasons if DECISION_REASON in reasons else [*reasons, DECISION_REASON]


def _jsonb(value: Any) -> Any:
    from psycopg.types.json import Jsonb

    return Jsonb(value)


def _params(reasons: list[str]) -> dict[str, Any]:
    return {
        "batch_id": s3.BATCH_ID,
        "research_line": RESEARCH_LINE,
        "signal_id": s3.SIGNAL_ID,
        "model_sha256": s3.MODEL_SHA256,
        "new_credibility": _jsonb(s3.credibility_patch()),
        "new_decision_reasons": _jsonb(reasons),
    }


def _write_backup(
    path: Path,
    *,
    payload: dict[str, Any],
    batch: dict[str, Any],
    result: tuple[str, float, bool, dict[str, Any]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    candidate_id, p_value, fdr_reject, metrics = result
    backup = {
        "schema": "invest_ml.s3_registry_backup/v1",
        "payload": payload,
        "test_batches": batch,
        "test_results": {
            "batch_id": s3.BATCH_ID,
            "candidate_id": candidate_id,
            "p_value": p_value,
            "fdr_reject": fdr_reject,
            "metrics": metrics,
        },
    }
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(_json_dumps(backup) + "\n")


def _rollback(conn) -> None:
    rollback = getattr(conn, "rollback", None)
    if rollback is not None:
        rollback()


def _close(conn) -> None:
    close = getattr(conn, "close", None)
    if close is not None:
        close()


def run(
    *,
    apply: bool = False,
    ledger_path: str | Path = s3.LEDGER_PATH,
    payload_path: str | Path = s3.MIRROR_PAYLOAD_PATH,
    backup_path: str | Path | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    try:
        payload = _load_inputs(
            ledger_path=Path(ledger_path), payload_path=Path(payload_path)
        )
    except (OSError, json.JSONDecodeError, MirrorError) as exc:
        print(f"ERROR: {exc}", file=err)
        return 2
    if apply and backup_path is None:
        print("ERROR: --apply requires --backup-path", file=err)
        return 2
    cfg = registry_db.load_registry_db_config()
    if cfg is None:
        print("ERROR: REGISTRY_DB_URL is required; no connection opened", file=err)
        return 2

    conn = None
    try:
        conn = registry_db.connect(cfg)
        batch = _validate_batch(registry_db.fetch_batch(conn, s3.BATCH_ID))
        result_count = registry_db.count_results(conn, s3.BATCH_ID)
        if result_count != 1:
            raise MirrorError(
                f"batch {s3.BATCH_ID} has {result_count} test_results rows; expected 1"
            )
        result = _fetch_result(conn)
        reasons = _decision_reasons(batch)
        print("APPLY MODE" if apply else "DRY RUN: no registry writes", file=out)
        print(f"batch_id: {s3.BATCH_ID}", file=out)
        print(f"credibility_patch: {_json_dumps(s3.credibility_patch())}", file=out)
        print("statistical fields: unchanged", file=out)

        if _already_mirrored(batch, result[3]):
            print("NO-OP: registry credibility mirror already matches S-3", file=out)
            _rollback(conn)
            return 0
        if not apply:
            print("would update: test_batches=1, test_results=1", file=out)
            _rollback(conn)
            return 0

        backup = Path(backup_path)  # guarded above
        _write_backup(
            backup, payload=payload, batch=batch, result=result
        )
        print(f"backup written: {backup}", file=out)
        params = _params(reasons)
        batch_cur = conn.execute(UPDATE_BATCH_SQL, params)
        if batch_cur.rowcount != 1:
            raise MirrorError(
                f"test_batches update affected {batch_cur.rowcount} rows; expected 1"
            )
        result_cur = conn.execute(UPDATE_RESULT_SQL, params)
        if result_cur.rowcount != 1:
            raise MirrorError(
                f"test_results update affected {result_cur.rowcount} rows; expected 1"
            )
        conn.commit()
        print("APPLIED: test_batches=1; test_results=1; committed", file=out)
        return 0
    except (OSError, MirrorError) as exc:
        if conn is not None:
            _rollback(conn)
        print(f"ERROR: {exc}", file=err)
        return 2
    except Exception:
        if conn is not None:
            _rollback(conn)
        raise
    finally:
        if conn is not None:
            _close(conn)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--ledger-path", default=str(s3.LEDGER_PATH))
    parser.add_argument("--payload-path", default=str(s3.MIRROR_PAYLOAD_PATH))
    parser.add_argument("--backup-path")
    args = parser.parse_args(argv)
    return run(
        apply=args.apply,
        ledger_path=args.ledger_path,
        payload_path=args.payload_path,
        backup_path=args.backup_path,
    )


if __name__ == "__main__":
    raise SystemExit(main())
