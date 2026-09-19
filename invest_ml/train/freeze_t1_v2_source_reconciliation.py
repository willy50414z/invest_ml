"""Freeze outcome-blind source reconciliation for the T1-v2 remediation lane.

The producer is deliberately separate from the runtime consumer.  It reads the
two raw tables in one read-only repeatable-read transaction, compares their
natural keys with the existing feathers, and publishes an immutable artifact.
No model outcome or hold-out data is read.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

from invest_lab.market_data.tw_stock import load_chip

from invest_ml.feature.audit import build_windowed_data_manifest
from invest_ml.train.t1_v1_failure_baseline import ARTIFACT_PATH as BASELINE_PATH


SCHEMA = "invest_ml.t1_v2_source_reconciliation/v1"
REPO_ROOT = Path(__file__).resolve().parents[2]
OUTPUT_PATH = (
    REPO_ROOT
    / "openspec/changes/remediate-t1-readiness-evidence/evidence/"
    "t1-v2-source-reconciliation.json"
)
DATA_ROOT = Path("/home/willy/code/invest_lab/data/tw_stock/1d")
WINDOW = ("2014-06-01", "2022-01-01")


class SourceReconciliationError(RuntimeError):
    """The raw/materialized reconciliation is incomplete or inconsistent."""


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def candidate_sets(baseline: Mapping[str, Any]) -> dict[str, list[str]]:
    oow = set(baseline["load_accounting"]["out_of_window"])
    grouped: dict[str, set[str]] = {"lending": set(), "chip": set()}
    for row in baseline["violation_multiset"]:
        source = str(row["source"])
        if str(row["symbol"]) not in oow and source in grouped:
            grouped[source].add(str(row["symbol"]))
    result = {source: sorted(symbols) for source, symbols in grouped.items()}
    if len(result["lending"]) != 18 or len(result["chip"]) != 2:
        raise SourceReconciliationError("v1 lending/chip candidate exact set drifted")
    return result


def read_raw(conn: Any, candidates: Mapping[str, Sequence[str]], *, repeatable_read: Any) -> dict[str, Any]:
    conn.read_only = True
    conn.isolation_level = repeatable_read
    statements = 0
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                "SELECT current_setting('transaction_isolation'), "
                "current_setting('transaction_read_only')"
            )
            statements += 1
            isolation, read_only = cur.fetchone()
            if str(isolation).lower() != "repeatable read" or str(read_only).lower() != "on":
                raise SourceReconciliationError("database transaction is not read-only repeatable-read")

            cur.execute(
                """
                SELECT stock_id,
                       count(*)::bigint,
                       count(*) FILTER (WHERE date >= %s AND date < %s)::bigint,
                       min(date), max(date)
                FROM finmind.securities_lending
                WHERE stock_id = ANY(%s)
                GROUP BY stock_id
                """,
                (WINDOW[0], WINDOW[1], list(candidates["lending"])),
            )
            statements += 1
            lending_raw = {
                str(symbol): {
                    "all_time_rows": int(all_rows),
                    "window_rows": int(window_rows),
                    "first": _iso(first),
                    "last": _iso(last),
                }
                for symbol, all_rows, window_rows, first, last in cur.fetchall()
            }

            cur.execute(
                """
                SELECT company_id, date, foreign_net_chg
                FROM public.daily_chip
                WHERE company_id = ANY(%s) AND date >= %s AND date < %s
                ORDER BY company_id, date
                """,
                (list(candidates["chip"]), WINDOW[0], WINDOW[1]),
            )
            statements += 1
            chip_rows: dict[str, list[tuple[str, bool]]] = {
                symbol: [] for symbol in candidates["chip"]
            }
            for symbol, row_date, value in cur.fetchall():
                chip_rows[str(symbol)].append((_iso(row_date) or "", value is None))

    return {
        "transaction": {
            "read_only": True,
            "isolation_level": "repeatable read",
            "statement_count": statements,
        },
        "lending": lending_raw,
        "chip": chip_rows,
    }


def build_payload(
    *,
    baseline: Mapping[str, Any],
    raw: Mapping[str, Any],
    data_root: Path = DATA_ROOT,
    generated_at: str | None = None,
    db_locator: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    candidates = candidate_sets(baseline)
    windowed = build_windowed_data_manifest(
        sorted(set(candidates["lending"]) | set(candidates["chip"])),
        WINDOW,
        data_root=data_root,
        sources=("lending", "chip"),
        global_files=(),
    )
    lending_rows = []
    for symbol in candidates["lending"]:
        raw_row = raw["lending"].get(
            symbol, {"all_time_rows": 0, "window_rows": 0, "first": None, "last": None}
        )
        materialized = windowed["symbols"][symbol]["lending"]
        lending_rows.append(
            {
                "symbol": symbol,
                "raw": dict(raw_row),
                "materialized": materialized,
                "window_zero_activity_attested": raw_row["window_rows"] == 0,
            }
        )

    chip_rows = []
    for symbol in candidates["chip"]:
        raw_keys = [[day, is_null] for day, is_null in raw["chip"].get(symbol, [])]
        feather = load_chip(symbol, data_root=data_root)
        feather = feather[(feather.index >= WINDOW[0]) & (feather.index < WINDOW[1])]
        feather_keys = [
            [stamp.date().isoformat(), bool(is_null)]
            for stamp, is_null in zip(feather.index, feather["foreign_net_chg"].isna())
        ]
        chip_rows.append(
            {
                "symbol": symbol,
                "natural_key": ["company_id", "date"],
                "checked_column": "foreign_net_chg",
                "raw_rows": len(raw_keys),
                "materialized_rows": len(feather_keys),
                "raw_projection_sha256": _digest(raw_keys),
                "materialized_projection_sha256": _digest(feather_keys),
                "projection_exact_match": raw_keys == feather_keys,
                "raw_null_dates": [day for day, is_null in raw_keys if is_null],
                "materialized_null_dates": [day for day, is_null in feather_keys if is_null],
                "safe_backfill_available": False,
            }
        )

    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "created_at": generated_at
        or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "outcome_blind": True,
        "window": list(WINDOW),
        "baseline": {
            "path": BASELINE_PATH.relative_to(REPO_ROOT).as_posix(),
            "sha256": _file_sha256(BASELINE_PATH),
        },
        "candidate_sets": candidates,
        "candidate_sets_sha256": _digest(candidates),
        "database": dict(db_locator or {}),
        "transaction": dict(raw["transaction"]),
        "lending": lending_rows,
        "chip": chip_rows,
    }
    unsigned = dict(payload)
    payload["sha256"] = _digest(unsigned)
    validate_payload(payload)
    return payload


def validate_payload(payload: Mapping[str, Any]) -> None:
    if payload.get("schema") != SCHEMA or payload.get("outcome_blind") is not True:
        raise SourceReconciliationError("schema or outcome_blind mismatch")
    unsigned = dict(payload)
    digest = unsigned.pop("sha256", None)
    if digest != _digest(unsigned):
        raise SourceReconciliationError("artifact sha256 mismatch")
    candidates = payload.get("candidate_sets")
    if not isinstance(candidates, Mapping) or set(candidates) != {"lending", "chip"}:
        raise SourceReconciliationError("candidate sets have an open shape")
    if payload.get("candidate_sets_sha256") != _digest(candidates):
        raise SourceReconciliationError("candidate set digest mismatch")
    lending = payload.get("lending")
    chip = payload.get("chip")
    if [row.get("symbol") for row in lending or []] != candidates["lending"]:
        raise SourceReconciliationError("lending exact set mismatch")
    if [row.get("symbol") for row in chip or []] != candidates["chip"]:
        raise SourceReconciliationError("chip exact set mismatch")
    for row in lending:
        if row.get("window_zero_activity_attested") is not (row["raw"]["window_rows"] == 0):
            raise SourceReconciliationError("lending attestation is inconsistent")
    for row in chip:
        exact = row["raw_projection_sha256"] == row["materialized_projection_sha256"]
        if row.get("projection_exact_match") is not exact:
            raise SourceReconciliationError("chip projection reconciliation is inconsistent")
        if row.get("safe_backfill_available") is not False:
            raise SourceReconciliationError("chip backfill cannot be asserted by this audit")


def publish(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())


def _load_dsn() -> str:
    value = os.environ.get("REGISTRY_DB_URL", "").strip()
    if value:
        return value
    env_path = Path("/home/willy/code/invest_lab/.env")
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("REGISTRY_DB_URL="):
            return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    raise SourceReconciliationError("REGISTRY_DB_URL is unavailable")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    args = parser.parse_args()
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    dsn = _load_dsn()
    psycopg = importlib.import_module("psycopg")
    with psycopg.connect(dsn) as conn:
        raw = read_raw(conn, candidate_sets(baseline), repeatable_read=psycopg.IsolationLevel.REPEATABLE_READ)
    parsed = urlsplit(dsn)
    payload = build_payload(
        baseline=baseline,
        raw=raw,
        data_root=args.data_root,
        db_locator={
            "host": parsed.hostname,
            "port": parsed.port,
            "database": parsed.path.lstrip("/"),
            "tables": ["finmind.securities_lending", "public.daily_chip"],
        },
    )
    if args.apply:
        publish(args.output, payload)
    print(json.dumps({"sha256": payload["sha256"], "lending": len(payload["lending"]), "chip": len(payload["chip"]), "applied": args.apply}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
