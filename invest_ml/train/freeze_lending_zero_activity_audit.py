"""Freeze the T1 lending zero-activity audit from one read-only DB snapshot.

The runtime consumer in :mod:`invest_ml.train.lending_zero_activity` remains
database-free.  This module is the separate, operator-run producer: it reads
all evidence in one repeatable-read transaction, reconciles the materialized
feathers, validates a sibling temporary artifact with the existing consumer,
and only then atomically publishes it.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, TextIO
from urllib.parse import urlsplit

import pyarrow as pa
import pyarrow.ipc as ipc

from invest_lab.market_data.tw_stock import resolve_data_root
from invest_ml.adjudicate.provenance import repo_state, sha256_file
from invest_ml.feature.universe import load_universe_artifact
from invest_ml.train.lending_zero_activity import (
    LENDING_AUDIT_PATH,
    SCHEMA,
    resolve_audit,
)
from invest_ml.train.t1_residual_readiness import manifest_payload_sha256
from invest_ml.train.universe_input import (
    FROZEN_UNIVERSE_FILE,
    UniverseSelection,
    resolve_universe,
)

TOOL_NAME = "invest_ml.train.freeze_lending_zero_activity_audit"
MANIFEST_ID = "t1-lending-zero-activity-20260830-v1"
PANEL_WINDOW = ("2014-06-01", "2022-01-01")
REPO_ROOT = Path(__file__).resolve().parents[2]
CONSUMER_FILE = Path(__file__).with_name("lending_zero_activity.py")
GATE_SCOPE = ("invest_ml", "tests")
_USERINFO_RE = re.compile(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s]+@")


class AuditFreezeError(RuntimeError):
    """Raised when evidence cannot support an atomic audit freeze."""


@dataclass(frozen=True)
class LendingEvidence:
    """Database evidence read from one repeatable-read transaction."""

    snapshot: dict[str, Any]
    db_symbols: frozenset[str]
    member_counts: dict[str, int]
    price_rows: dict[str, tuple[str, str, int]]
    span_counts: dict[str, int]
    presence: dict[str, dict[str, bool]]
    isolation_level: str
    read_only: bool
    statement_count: int


@dataclass(frozen=True)
class MaterializeReconciliation:
    """Decision-relevant feather checks plus informational full-table diff."""

    gap_candidates: tuple[str, ...]
    zero_activity_files_absent: tuple[str, ...]
    file_symbols: frozenset[str]


def _iso(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
    return str(value)


def _rows_as_dict(rows: Iterable[tuple[Any, ...]]) -> dict[str, int]:
    return {str(symbol): int(count) for symbol, count in rows}


def read_evidence(
    conn: Any,
    members: list[str],
    *,
    repeatable_read: Any,
) -> LendingEvidence:
    """Read all DB evidence with seven SELECTs in exactly one transaction."""
    call_count = 0

    # psycopg requires these attributes before the transaction starts.  Keeping
    # the token injectable makes the ordering contract testable without a DB.
    conn.read_only = True
    conn.isolation_level = repeatable_read

    with conn.transaction():
        with conn.cursor() as cur:
            def execute(sql: str, params: Any = None) -> None:
                nonlocal call_count
                if params is None:
                    cur.execute(sql)
                else:
                    cur.execute(sql, params)
                call_count += 1

            execute(
                "SELECT current_setting('transaction_isolation'), "
                "current_setting('transaction_read_only')"
            )
            isolation, read_only_setting = cur.fetchone()
            isolation_text = str(isolation).lower()
            read_only = str(read_only_setting).lower() == "on"
            if isolation_text != "repeatable read" or not read_only:
                raise AuditFreezeError(
                    "database did not establish read-only repeatable-read transaction"
                )

            execute(
                """
                SELECT count(*)::bigint,
                       count(*) FILTER (WHERE volume = 0)::bigint,
                       count(DISTINCT stock_id)::bigint,
                       min(volume)::bigint,
                       max(volume)::bigint,
                       min(date),
                       max(date)
                FROM finmind.securities_lending
                """
            )
            total, zero, distinct, volume_min, volume_max, min_date, max_date = cur.fetchone()

            execute("SELECT DISTINCT stock_id FROM finmind.securities_lending")
            db_symbols = frozenset(str(row[0]) for row in cur.fetchall())

            execute(
                """
                SELECT stock_id, count(*)::bigint
                FROM finmind.securities_lending
                WHERE stock_id = ANY(%s)
                GROUP BY stock_id
                """,
                (members,),
            )
            member_counts = {symbol: 0 for symbol in members}
            member_counts.update(_rows_as_dict(cur.fetchall()))
            zero_symbols = sorted(symbol for symbol, count in member_counts.items() if count == 0)

            execute(
                """
                SELECT company_id, min(date), max(date), count(*)::bigint
                FROM public.daily_prices_adj
                WHERE company_id = ANY(%s)
                GROUP BY company_id
                """,
                (zero_symbols,),
            )
            price_rows = {
                str(symbol): (_iso(first), _iso(last), int(count))
                for symbol, first, last, count in cur.fetchall()
            }

            spans = [price_rows[symbol] for symbol in zero_symbols if symbol in price_rows]
            execute(
                """
                SELECT v.stock_id, count(sl.stock_id)::bigint
                FROM unnest(%s::text[], %s::date[], %s::date[])
                     AS v(stock_id, first_date, last_date)
                LEFT JOIN finmind.securities_lending sl
                  ON sl.stock_id = v.stock_id
                 AND sl.date BETWEEN v.first_date AND v.last_date
                GROUP BY v.stock_id
                """,
                (
                    [s for s in zero_symbols if s in price_rows],
                    [span[0] for span in spans],
                    [span[1] for span in spans],
                ),
            )
            span_counts = _rows_as_dict(cur.fetchall())

            execute(
                """
                SELECT source, stock_id
                FROM (
                    SELECT 'holding_shares_per' AS source, stock_id
                    FROM finmind.holding_shares_per WHERE stock_id = ANY(%s)
                    UNION
                    SELECT 'margin_short_sale_suspension', stock_id
                    FROM finmind.margin_short_sale_suspension WHERE stock_id = ANY(%s)
                    UNION
                    SELECT 'trading_daily_report', stock_id
                    FROM finmind.trading_daily_report WHERE stock_id = ANY(%s)
                ) evidence
                GROUP BY source, stock_id
                """,
                (zero_symbols, zero_symbols, zero_symbols),
            )
            presence = {
                symbol: {
                    "holding_shares_per": False,
                    "margin_short_sale_suspension": False,
                    "trading_daily_report": False,
                }
                for symbol in zero_symbols
            }
            for source, symbol in cur.fetchall():
                if str(symbol) in presence:
                    presence[str(symbol)][str(source)] = True

    return LendingEvidence(
        snapshot={
            "total_rows": int(total),
            "zero_volume_rows": int(zero),
            "distinct_stock_id": int(distinct),
            "volume_min": int(volume_min),
            "volume_max": int(volume_max),
            "min_date": _iso(min_date),
            "max_date": _iso(max_date),
        },
        db_symbols=db_symbols,
        member_counts=member_counts,
        price_rows=price_rows,
        span_counts=span_counts,
        presence=presence,
        isolation_level=isolation_text,
        read_only=read_only,
        statement_count=call_count,
    )


def _feather_row_count(path: Path) -> int:
    """Read IPC batch metadata while determining whether a feather is empty."""
    with pa.memory_map(str(path), "r") as source:
        reader = ipc.open_file(source)
        return sum(reader.get_batch(index).num_rows for index in range(reader.num_record_batches))


def reconcile_materialize(
    evidence: LendingEvidence,
    *,
    materialize_root: str | Path,
) -> MaterializeReconciliation:
    """Separate genuine zero activity from missing/empty materialized data."""
    lending_root = Path(materialize_root) / "lending"
    file_symbols = frozenset(path.stem for path in lending_root.glob("*.feather"))
    with_rows = sorted(symbol for symbol, count in evidence.member_counts.items() if count > 0)
    zero_symbols = sorted(symbol for symbol, count in evidence.member_counts.items() if count == 0)
    gaps = tuple(
        symbol
        for symbol in with_rows
        if not (lending_root / f"{symbol}.feather").is_file()
        or _feather_row_count(lending_root / f"{symbol}.feather") <= 0
    )
    zero_absent = tuple(
        symbol for symbol in zero_symbols if not (lending_root / f"{symbol}.feather").exists()
    )
    unexpected_zero_files = sorted(set(zero_symbols) - set(zero_absent))
    if unexpected_zero_files:
        raise AuditFreezeError(
            "zero-activity members unexpectedly have lending feathers: "
            + ", ".join(unexpected_zero_files)
        )
    return MaterializeReconciliation(
        gap_candidates=gaps,
        zero_activity_files_absent=zero_absent,
        file_symbols=file_symbols,
    )


def _validate_evidence(
    evidence: LendingEvidence,
    reconciliation: MaterializeReconciliation,
    *,
    member_count: int,
) -> None:
    if evidence.snapshot["zero_volume_rows"] != 0:
        raise AuditFreezeError("volume=0 rows invalidate the zero-activity foundation")
    with_rows = sum(count > 0 for count in evidence.member_counts.values())
    zero_count = sum(count == 0 for count in evidence.member_counts.values())
    if len(evidence.member_counts) != member_count or with_rows + zero_count != member_count:
        raise AuditFreezeError("universe lending partition is inconsistent")
    if reconciliation.gap_candidates:
        raise AuditFreezeError(
            "materialize gaps remain for members with DB rows: "
            + ", ".join(reconciliation.gap_candidates)
        )
    zero_symbols = {symbol for symbol, count in evidence.member_counts.items() if count == 0}
    if set(evidence.price_rows) != zero_symbols:
        raise AuditFreezeError("every zero-activity member must have a price history")
    for symbol in zero_symbols:
        first, last, bars = evidence.price_rows[symbol]
        if bars < 1 or first > last:
            raise AuditFreezeError(f"invalid price history for {symbol}")
        if evidence.span_counts.get(symbol) != 0:
            raise AuditFreezeError(f"lending rows found in tradable span for {symbol}")


def build_payload(
    evidence: LendingEvidence,
    reconciliation: MaterializeReconciliation,
    *,
    universe: UniverseSelection,
    window: tuple[str, str],
    generated_at: str,
    provenance: dict[str, Any],
) -> dict[str, Any]:
    """Build a consumer-valid payload from already-collected pure evidence."""
    _validate_evidence(evidence, reconciliation, member_count=len(universe.members))
    zero_symbols = sorted(symbol for symbol, count in evidence.member_counts.items() if count == 0)
    with_rows = len(universe.members) - len(zero_symbols)
    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "manifest_id": MANIFEST_ID,
        "sha256_scope": "canonical JSON excluding top-level sha256",
        "ruling": {
            "path": "notes/reviews/2026-08-30-lending-broker-coverage-ruling.md",
            "commit": "2c9b5d5",
            "blocking_issue": "docs/07-缺料與阻塞問題.md#L-3",
        },
        "applies_to": {
            "workflow": "T1",
            "source": "lending",
            "panel_window": list(window),
            "universe": {
                "name": universe.name,
                "member_count": len(universe.members),
                "members_sha256": universe.members_sha256,
            },
        },
        "generation_integrity": {
            "read_only": evidence.read_only,
            "single_transaction": True,
            "isolation_level": evidence.isolation_level,
            "statement_count": evidence.statement_count,
            "tool": TOOL_NAME,
            "generated_at": generated_at,
        },
        "provenance": provenance,
        "db_snapshot": evidence.snapshot,
        "scan": {
            "candidates_scanned": len(universe.members),
            "members_with_lending_rows": with_rows,
            "materialize_gap_candidates": list(reconciliation.gap_candidates),
            "zero_activity_files_absent": list(reconciliation.zero_activity_files_absent),
        },
        "symbol_count": len(zero_symbols),
        "symbols": [
            {
                "symbol": symbol,
                "lending_raw_rows_all_time": evidence.member_counts[symbol],
                "lending_raw_rows_in_tradable_span": evidence.span_counts[symbol],
                "price_tradable_span": list(evidence.price_rows[symbol][:2]),
                "price_bars": evidence.price_rows[symbol][2],
                "other_finmind_presence": evidence.presence[symbol],
            }
            for symbol in zero_symbols
        ],
        "review_trigger": [
            "securities_lending 補資料或重新 backfill",
            "universe 重凍（members_sha256 變動）",
            "panel window 變動",
            "全表出現任何 volume = 0 的 row",
            "lending feather 重新 materialize",
        ],
    }
    payload["sha256"] = manifest_payload_sha256(payload)
    return payload


def _git_status(repo_root: Path, *scope: str) -> list[str]:
    command = ["git", "-C", str(repo_root), "status", "--porcelain"]
    if scope:
        command.extend(["--", *scope])
    result = subprocess.run(command, check=True, capture_output=True, text=True)
    return [line for line in result.stdout.splitlines() if line.strip()]


def _provenance(
    *,
    dsn: str,
    universe: UniverseSelection,
    materialize_root: Path,
    gate_clean: bool,
    evidence: LendingEvidence,
    reconciliation: MaterializeReconciliation,
) -> dict[str, Any]:
    parsed = urlsplit(dsn)
    universe_path = Path(universe.path or FROZEN_UNIVERSE_FILE)
    universe_payload = load_universe_artifact(universe_path)
    state = asdict(repo_state("invest_ml", __file__))
    state.pop("name", None)
    state.pop("root", None)
    return {
        "tool": TOOL_NAME,
        "host": parsed.hostname or "",
        "port": parsed.port,
        "dbname": parsed.path.lstrip("/"),
        "schema": "finmind",
        "table": "securities_lending",
        "repo": state,
        "code_identity": {
            "gate_scope": list(GATE_SCOPE),
            "gate_clean": gate_clean,
            "tool_file_sha256": sha256_file(__file__),
            "consumer_file_sha256": sha256_file(CONSUMER_FILE),
        },
        "universe_path": str(universe_path.resolve().relative_to(REPO_ROOT)),
        "universe_combined_sha256": universe_payload.get("combined_sha256"),
        "materialize_root": str(materialize_root),
        "materialize_table_reconciliation": {
            "db_symbols": len(evidence.db_symbols),
            "file_symbols": len(reconciliation.file_symbols),
            "db_only": sorted(evidence.db_symbols - reconciliation.file_symbols),
            "file_only": sorted(reconciliation.file_symbols - evidence.db_symbols),
        },
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def publish(
    payload: dict[str, Any],
    *,
    target: str | Path,
    universe: UniverseSelection,
    window: tuple[str, str],
    apply: bool,
) -> None:
    """Validate a sibling temp artifact before optional atomic publication."""
    target_path = Path(target)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temp = target_path.with_name(f".{target_path.name}.{os.getpid()}.tmp")
    try:
        _write_json(temp, payload)
        resolution = resolve_audit(universe=universe, window=window, audit_path=temp)
        if not resolution.ok:
            failed = sorted(key for key, ok in resolution.checks.items() if not ok)
            raise AuditFreezeError(
                f"temporary artifact validation failed ({resolution.reason}): {failed}"
            )
        if apply:
            temp.replace(target_path)
    finally:
        temp.unlink(missing_ok=True)


def generate(
    conn_factory: Callable[[], Any],
    *,
    dsn: str,
    repeatable_read: Any,
    apply: bool = False,
    universe: UniverseSelection | None = None,
    universe_file: str | Path = FROZEN_UNIVERSE_FILE,
    materialize_root: str | Path | None = None,
    target: str | Path = LENDING_AUDIT_PATH,
    window: tuple[str, str] = PANEL_WINDOW,
    generated_at: str | None = None,
    out: TextIO | None = None,
) -> dict[str, Any]:
    """Collect, validate, and optionally publish the lending audit."""
    out = out or sys.stdout
    gate_lines = _git_status(REPO_ROOT, *GATE_SCOPE)
    if apply and gate_lines:
        raise AuditFreezeError(
            "--apply requires clean producer code scope (invest_ml tests): "
            + "; ".join(gate_lines)
        )
    global_dirty = _git_status(REPO_ROOT)
    outside_scope = [line for line in global_dirty if line not in gate_lines]
    if outside_scope:
        print(
            "NOTICE: repository dirty only/outside producer gate scope: "
            + "; ".join(outside_scope),
            file=out,
        )

    selection = universe or resolve_universe(
        context="freeze lending zero activity audit",
        universe_file=universe_file,
    )
    root = Path(materialize_root or resolve_data_root()).resolve()
    with conn_factory() as conn:
        evidence = read_evidence(conn, selection.members, repeatable_read=repeatable_read)
    reconciliation = reconcile_materialize(evidence, materialize_root=root)
    provenance = _provenance(
        dsn=dsn,
        universe=selection,
        materialize_root=root,
        gate_clean=not gate_lines,
        evidence=evidence,
        reconciliation=reconciliation,
    )
    payload = build_payload(
        evidence,
        reconciliation,
        universe=selection,
        window=window,
        generated_at=generated_at or datetime.now(timezone.utc).isoformat(),
        provenance=provenance,
    )
    publish(payload, target=target, universe=selection, window=window, apply=apply)

    table_diff = provenance["materialize_table_reconciliation"]
    if table_diff["db_only"] or table_diff["file_only"]:
        print("WARNING: informational full-table DB/feather reconciliation differs", file=out)
    print("APPLY MODE: artifact published." if apply else "DRY RUN: no writes.", file=out)
    print(
        json.dumps(
            {
                **payload["db_snapshot"],
                "members_with_lending_rows": payload["scan"]["members_with_lending_rows"],
                "symbol_count": payload["symbol_count"],
                "materialize_gap_candidates": payload["scan"]["materialize_gap_candidates"],
                "statement_count": payload["generation_integrity"]["statement_count"],
                "temp_validated": True,
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
        file=out,
    )
    return payload


def _redact(text: str) -> str:
    return _USERINFO_RE.sub(r"\g<scheme>***@", text)


def _load_psycopg() -> Any:
    try:
        return importlib.import_module("psycopg")
    except ModuleNotFoundError as exc:
        raise AuditFreezeError(
            "Postgres driver unavailable; run: uv pip install 'invest-ml[booking]'"
        ) from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="atomically publish the audit")
    parser.add_argument("--artifact", default=str(LENDING_AUDIT_PATH))
    parser.add_argument("--universe-file", default=str(FROZEN_UNIVERSE_FILE))
    parser.add_argument("--materialize-root", default=None)
    args = parser.parse_args(argv)
    dsn = os.environ.get("REGISTRY_DB_URL", "").strip()
    if not dsn:
        print("REGISTRY_DB_URL is required; export it before running this audit", file=sys.stderr)
        return 2
    try:
        psycopg = _load_psycopg()
        generate(
            lambda: psycopg.connect(dsn),
            dsn=dsn,
            repeatable_read=psycopg.IsolationLevel.REPEATABLE_READ,
            apply=args.apply,
            universe_file=args.universe_file,
            materialize_root=args.materialize_root,
            target=args.artifact,
        )
    except Exception as exc:
        print(_redact(f"lending audit failed: {exc}"), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main tests
    raise SystemExit(main())


__all__ = [
    "AuditFreezeError",
    "LendingEvidence",
    "MANIFEST_ID",
    "MaterializeReconciliation",
    "PANEL_WINDOW",
    "build_payload",
    "generate",
    "main",
    "publish",
    "read_evidence",
    "reconcile_materialize",
]
