"""Repair degraded provenance for the historical lgbm_pc_modreg_v3 booking.

This script intentionally does not create a new verdict and does not change any
statistical fields.  It only adds provenance evidence to the already-booked
external-signal registry rows after the original frozen artifact was found to be
unavailable.

Default mode is dry-run.  Use ``--apply`` only in a human-controlled session
with ``REGISTRY_DB_URL`` set.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, TextIO

from research_workflow_v3 import registry_db

BATCH_ID = "ext::tw_long_tb::2022-2023::lgbm_pc_modreg_v3"
RESEARCH_LINE = "ext::tw_long_tb::2022-2023"
SIGNAL_ID = "lgbm_pc_modreg_v3"
MODEL_SHA256 = "12da0c6a08b12bd1e32cd6e5e454966fe3f011ef8c47cdb7902be73cc700a7e2"

PROVENANCE_PATCH: dict[str, Any] = {
    "provenance_status": "degraded_artifact_missing_after_booking",
    "artifact_available": False,
    "bit_identical_replay_available": False,
    "artifact_loss_discovered_at": "2026-08-21",
    "signal_sequence_available": False,
    "evidence_refs": [
        "notes/lgbm_pc_modreg_v3-裁決報告.md",
        "docs/06-測試與裁決摘要.md",
        "invest_ml/train/reverify_pc_modreg.py",
        "invest_ml/train/finalist_pc_modreg.py",
    ],
}

_SCHEMA_MIGRATION_SQLSTATES = frozenset({"3F000", "42P01", "42703"})
_SCHEMA_MIGRATION_ERROR_NAMES = frozenset(
    {"InvalidSchemaName", "UndefinedColumn", "UndefinedTable"}
)

DECISION_REASON = (
    "provenance-degraded after booking: historical artifact "
    "lgbm.joblib/artifact.json for model_sha256 12da0c6a... is unavailable "
    "as of 2026-08-21; alpha remains spent; bit-identical replay unavailable; "
    "hold-out signal sequence also unavailable; see evidence_refs in "
    "spec_json.provenance"
)

UPDATE_BATCH_SQL = """
UPDATE test_batches
SET spec_json = jsonb_set(
        COALESCE(spec_json, '{}'::jsonb),
        '{provenance}',
        COALESCE(spec_json->'provenance', '{}'::jsonb)
            || %(new_provenance)s::jsonb,
        true
    ),
    decision_reasons = %(new_decision_reasons)s::jsonb
WHERE batch_id = %(batch_id)s
"""

UPDATE_RESULT_SQL = """
UPDATE test_results
SET metrics = jsonb_set(
        COALESCE(metrics, '{}'::jsonb),
        '{provenance}',
        COALESCE(metrics->'provenance', '{}'::jsonb)
            || %(new_provenance)s::jsonb,
        true
    )
WHERE batch_id = %(batch_id)s
"""


class RepairError(RuntimeError):
    """Registry state is not the exact row this repair is allowed to touch."""


def _reason_needed(existing: list[str], sentence: str) -> bool:
    return sentence not in existing


def _merged_provenance(existing: dict[str, Any] | None) -> dict[str, Any]:
    return {**(existing or {}), **PROVENANCE_PATCH}


def _jsonb(value: Any) -> Any:
    from psycopg.types.json import Jsonb

    return Jsonb(value)


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _is_schema_migration_error(exc: BaseException) -> bool:
    current: BaseException | None = exc
    while current is not None:
        sqlstate = getattr(current, "sqlstate", None)
        if sqlstate in _SCHEMA_MIGRATION_SQLSTATES:
            return True
        if type(current).__name__ in _SCHEMA_MIGRATION_ERROR_NAMES:
            return True
        current = current.__cause__ or current.__context__
    return False


def _validate_batch(batch: dict[str, Any] | None) -> dict[str, Any]:
    if batch is None:
        raise RepairError(f"target batch not found: {BATCH_ID}")
    if batch.get("batch_id") != BATCH_ID:
        raise RepairError(
            f"fetched unexpected batch_id {batch.get('batch_id')!r}; "
            f"expected {BATCH_ID!r}"
        )
    if batch.get("family_kind") != "external_signal":
        raise RepairError(
            f"batch {BATCH_ID} is not family_kind='external_signal': "
            f"{batch.get('family_kind')!r}"
        )
    if batch.get("research_line") != RESEARCH_LINE:
        raise RepairError(
            f"batch {BATCH_ID} is on research_line "
            f"{batch.get('research_line')!r}, expected {RESEARCH_LINE!r}"
        )
    spec_json = batch.get("spec_json") or {}
    if not isinstance(spec_json, dict):
        raise RepairError(f"batch {BATCH_ID} spec_json is not a dict")
    if spec_json.get("signal_id") != SIGNAL_ID:
        raise RepairError(
            f"batch {BATCH_ID} signal_id is {spec_json.get('signal_id')!r}, "
            f"expected {SIGNAL_ID!r}"
        )
    return batch


def _fetch_result(conn) -> tuple[str, dict[str, Any]]:
    cur = conn.execute(
        "SELECT candidate_id, metrics FROM test_results WHERE batch_id = %s",
        (BATCH_ID,),
    )
    row = cur.fetchone()
    if row is None:
        raise RepairError(f"batch {BATCH_ID} has no test_results row")
    candidate_id, metrics = row
    if candidate_id != SIGNAL_ID:
        raise RepairError(
            f"test_results candidate_id is {candidate_id!r}, "
            f"expected {SIGNAL_ID!r}"
        )
    if metrics is None:
        metrics = {}
    if not isinstance(metrics, dict):
        raise RepairError(f"test_results metrics for {BATCH_ID} is not a dict")
    return str(candidate_id), metrics


def _decision_reasons(batch: dict[str, Any]) -> list[str]:
    existing = batch.get("decision_reasons") or []
    if not isinstance(existing, list) or not all(
        isinstance(item, str) for item in existing
    ):
        raise RepairError(f"batch {BATCH_ID} decision_reasons is not a string list")
    if _reason_needed(existing, DECISION_REASON):
        return [*existing, DECISION_REASON]
    return existing


def _params(new_decision_reasons: list[str]) -> dict[str, Any]:
    return {
        "batch_id": BATCH_ID,
        "new_provenance": _jsonb(PROVENANCE_PATCH),
        "new_decision_reasons": _jsonb(new_decision_reasons),
    }


def _print_plan(
    *,
    apply: bool,
    batch: dict[str, Any],
    metrics: dict[str, Any],
    new_decision_reasons: list[str],
    out: TextIO,
) -> None:
    spec_json = batch.get("spec_json") or {}
    existing_spec_provenance = spec_json.get("provenance") or {}
    existing_metrics_provenance = metrics.get("provenance") or {}
    if apply:
        print("APPLY MODE: the following UPDATE statements will be executed.", file=out)
    else:
        print("DRY RUN: no UPDATE statements were executed.", file=out)
    print(f"batch_id: {BATCH_ID}", file=out)
    print(f"research_line: {batch.get('research_line')}", file=out)
    print("spec_json.provenance after repair:", file=out)
    print(_json_dumps(_merged_provenance(existing_spec_provenance)), file=out)
    print("test_results.metrics.provenance after repair:", file=out)
    print(_json_dumps(_merged_provenance(existing_metrics_provenance)), file=out)
    print("decision_reasons after repair:", file=out)
    print(_json_dumps(new_decision_reasons), file=out)
    print("SQL to apply to test_batches:", file=out)
    print(UPDATE_BATCH_SQL.strip(), file=out)
    print("SQL to apply to test_results:", file=out)
    print(UPDATE_RESULT_SQL.strip(), file=out)


def _rollback(conn) -> None:
    rollback = getattr(conn, "rollback", None)
    if rollback is not None:
        rollback()


def _close(conn) -> None:
    close = getattr(conn, "close", None)
    if close is not None:
        close()


def _apply(conn, params: dict[str, Any], out: TextIO) -> None:
    batch_cur = conn.execute(UPDATE_BATCH_SQL, params)
    if batch_cur.rowcount != 1:
        raise RepairError(
            f"test_batches update affected {batch_cur.rowcount} rows; expected 1"
        )
    result_cur = conn.execute(UPDATE_RESULT_SQL, params)
    if result_cur.rowcount != 1:
        raise RepairError(
            f"test_results update affected {result_cur.rowcount} rows; expected 1"
        )
    conn.commit()
    print(
        "APPLIED: test_batches rowcount=1; test_results rowcount=1; committed.",
        file=out,
    )


def run(
    *,
    apply: bool = False,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    cfg = registry_db.load_registry_db_config()
    if cfg is None:
        print(
            "ERROR: REGISTRY_DB_URL is required to repair registry provenance; "
            "no registry connection was opened.",
            file=err,
        )
        return 2

    conn = None
    try:
        conn = registry_db.connect(cfg)
        if apply:
            registry_db.apply_migrations(conn)
        batch = _validate_batch(registry_db.fetch_batch(conn, BATCH_ID))
        result_count = registry_db.count_results(conn, BATCH_ID)
        if result_count != 1:
            raise RepairError(
                f"batch {BATCH_ID} has {result_count} test_results rows; expected 1"
            )
        candidate_id, metrics = _fetch_result(conn)
        new_decision_reasons = _decision_reasons(batch)
        params = _params(new_decision_reasons)

        print(f"target candidate_id: {candidate_id}", file=out)
        _print_plan(
            apply=apply,
            batch=batch,
            metrics=metrics,
            new_decision_reasons=new_decision_reasons,
            out=out,
        )
        if not apply:
            _rollback(conn)
            return 0

        _apply(conn, params, out)
        return 0
    except RepairError as exc:
        if conn is not None:
            _rollback(conn)
        print(f"ERROR: {exc}", file=err)
        return 2
    except Exception as exc:
        if (not apply) and _is_schema_migration_error(exc):
            if conn is not None:
                _rollback(conn)
            print(
                "ERROR: registry schema needs migration before dry-run can "
                "inspect the target rows; rerun with --apply in a "
                "human-controlled session. Underlying error: "
                f"{exc}",
                file=err,
            )
            return 2
        raise
    finally:
        if conn is not None:
            _close(conn)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Add degraded provenance to the historical v3 registry rows."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="execute the additive registry UPDATE statements",
    )
    args = parser.parse_args(argv)
    return run(apply=args.apply)


if __name__ == "__main__":
    raise SystemExit(main())
