"""Closed, evidence-bound reconciliation of the canonical 186 T1-v1 violations."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence


SCHEMA = "invest_ml.t1_v2_remediation/v1"
REPO_ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = REPO_ROOT / "invest_ml/train/t1_v1_failure_baseline.json"
APPLICABILITY_PATH = (
    REPO_ROOT
    / "openspec/changes/remediate-t1-readiness-evidence/evidence/"
    "t1-v2-applicability-no-go.json"
)
SOURCE_RECONCILIATION_PATH = (
    REPO_ROOT
    / "openspec/changes/remediate-t1-readiness-evidence/evidence/"
    "t1-v2-source-reconciliation.json"
)
HOLDING_RESIDUAL_PATH = REPO_ROOT / "invest_ml/train/t1_holding_residual_manifest.json"
SOURCE_BLOCKER_PATH = REPO_ROOT / "notes/t1-runs/20260910Z-t1-v2-source-blocking.json"
OUTPUT_PATH = (
    REPO_ROOT
    / "openspec/changes/remediate-t1-readiness-evidence/evidence/"
    "t1-v2-remediation-ledger.json"
)

DISPOSITIONS = frozenset(
    {
        "non_applicable_with_independent_evidence",
        "window_zero_activity_attested",
        "backfilled_and_reverified",
        "known_holding_residual_exact_match",
        "still_blocking",
    }
)


class RemediationError(RuntimeError):
    """The remediation ledger does not conserve or bind the v1 evidence."""


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RemediationError(f"JSON root must be an object: {path}")
    return value


def _key(row: Mapping[str, Any]) -> tuple[str, str, str]:
    return str(row["symbol"]), str(row["source"]), str(row["reason"])


def build_ledger(
    *,
    baseline: Mapping[str, Any],
    applicability: Mapping[str, Any],
    source_reconciliation: Mapping[str, Any],
    holding_residual: Mapping[str, Any],
) -> dict[str, Any]:
    baseline_rows = baseline.get("violation_multiset")
    if not isinstance(baseline_rows, list) or len(baseline_rows) != 186:
        raise RemediationError("canonical baseline must contain exactly 186 rows")
    source_map = {
        (str(row["symbol"]), str(row["source"])): row
        for row in applicability["source_applicability"]
    }
    lifecycle_map = {str(row["symbol"]): row for row in applicability["lifecycle"]}
    oow = set(baseline["load_accounting"]["out_of_window"])
    lending_map = {
        str(row["symbol"]): row for row in source_reconciliation["lending"]
    }
    chip_map = {str(row["symbol"]): row for row in source_reconciliation["chip"]}
    residual_kinds: dict[str, set[str]] = {}
    for kind, residuals in holding_residual["residuals"].items():
        for row in residuals:
            residual_kinds.setdefault(str(row["symbol"]), set()).add(str(kind))

    rows = []
    for violation in baseline_rows:
        symbol, source, reason = _key(violation)
        source_row = source_map[(symbol, source)]
        evidence: list[dict[str, Any]]
        if symbol in oow:
            lifecycle = lifecycle_map[symbol]
            if lifecycle["status"] not in {"pre_window_delisted", "post_window_listed"}:
                raise RemediationError(f"out-of-window member lacks independent lifecycle evidence: {symbol}")
            disposition = "non_applicable_with_independent_evidence"
            evidence = [{"artifact": "applicability", "locator": f"lifecycle.{symbol}"}]
        elif source_row["status"] == "source_not_started":
            disposition = "non_applicable_with_independent_evidence"
            evidence = [
                {"artifact": "applicability", "locator": f"source_applicability.{symbol}.{source}"}
            ]
        elif source == "lending":
            audit = lending_map.get(symbol)
            if not audit or audit.get("window_zero_activity_attested") is not True:
                disposition = "still_blocking"
            else:
                disposition = "window_zero_activity_attested"
            evidence = [
                {"artifact": "source_reconciliation", "locator": f"lending.{symbol}"}
            ]
        elif source == "holding" and symbol in residual_kinds:
            disposition = "known_holding_residual_exact_match"
            evidence = [
                {
                    "artifact": "holding_residual",
                    "locator": f"residuals.{','.join(sorted(residual_kinds[symbol]))}.{symbol}",
                }
            ]
        elif source == "chip":
            audit = chip_map.get(symbol)
            if not audit or audit.get("projection_exact_match") is not True:
                raise RemediationError(f"chip raw/materialized identity is not reconciled: {symbol}")
            if audit.get("safe_backfill_available") is True:
                disposition = "backfilled_and_reverified"
            else:
                disposition = "still_blocking"
            evidence = [
                {"artifact": "source_reconciliation", "locator": f"chip.{symbol}"}
            ]
        else:
            disposition = "still_blocking"
            evidence = [
                {"artifact": "applicability", "locator": f"source_applicability.{symbol}.{source}"}
            ]
            if source.startswith("financial_"):
                evidence.append({"artifact": "source_blocker", "locator": "financial_source_gap"})

        rows.append(
            {
                "symbol": symbol,
                "source": source,
                "reason": reason,
                "disposition": disposition,
                "evidence": evidence,
            }
        )

    summary = Counter(row["disposition"] for row in rows)
    unresolved = [row for row in rows if row["disposition"] == "still_blocking"]
    effective = Counter()
    for source in applicability["sources"]:
        effective[source] = sum(
            row["source"] == source
            and row["status"] in {"applicable", "zero_activity_attested"}
            for row in applicability["source_applicability"]
        )
    artifacts = {
        "baseline": {
            "path": BASELINE_PATH.relative_to(REPO_ROOT).as_posix(),
            "sha256": _file_sha256(BASELINE_PATH),
        },
        "applicability": {
            "path": APPLICABILITY_PATH.relative_to(REPO_ROOT).as_posix(),
            "sha256": _file_sha256(APPLICABILITY_PATH),
        },
        "source_reconciliation": {
            "path": SOURCE_RECONCILIATION_PATH.relative_to(REPO_ROOT).as_posix(),
            "sha256": _file_sha256(SOURCE_RECONCILIATION_PATH),
        },
        "holding_residual": {
            "path": HOLDING_RESIDUAL_PATH.relative_to(REPO_ROOT).as_posix(),
            "sha256": _file_sha256(HOLDING_RESIDUAL_PATH),
        },
        "source_blocker": {
            "path": SOURCE_BLOCKER_PATH.relative_to(REPO_ROOT).as_posix(),
            "sha256": _file_sha256(SOURCE_BLOCKER_PATH),
        },
    }
    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "outcome_blind": True,
        "pass_ceiling": "qualified_pass",
        "artifacts": artifacts,
        "baseline_violation_count": 186,
        "rows": rows,
        "summary": dict(sorted(summary.items())),
        "effective_denominator": dict(sorted(effective.items())),
        "unresolved_count": len(unresolved),
        "unresolved_exact_set": [list(_key(row)) for row in unresolved],
        "readiness_preflight": {
            "ok": not unresolved,
            "reason": "ok" if not unresolved else "non_holding_coverage_unresolved",
            "holding_only": bool(unresolved)
            and all(row["source"] == "holding" for row in unresolved),
        },
    }
    payload["sha256"] = _digest(payload)
    validate_ledger(payload, baseline=baseline, repo_root=REPO_ROOT)
    return payload


def validate_ledger(
    payload: Mapping[str, Any],
    *,
    baseline: Mapping[str, Any],
    repo_root: Path | None = None,
) -> None:
    if payload.get("schema") != SCHEMA or payload.get("outcome_blind") is not True:
        raise RemediationError("schema or outcome_blind mismatch")
    unsigned = dict(payload)
    digest = unsigned.pop("sha256", None)
    if digest != _digest(unsigned):
        raise RemediationError("ledger sha256 mismatch")
    rows = payload.get("rows")
    if not isinstance(rows, list) or len(rows) != 186:
        raise RemediationError("ledger must contain exactly 186 rows")
    baseline_keys = [_key(row) for row in baseline["violation_multiset"]]
    ledger_keys = [_key(row) for row in rows]
    if ledger_keys != baseline_keys or len(set(ledger_keys)) != 186:
        raise RemediationError("ledger does not preserve the canonical violation multiset")
    if any(row.get("disposition") not in DISPOSITIONS for row in rows):
        raise RemediationError("ledger contains an open disposition")
    if any(not isinstance(row.get("evidence"), list) or not row["evidence"] for row in rows):
        raise RemediationError("every disposition must be evidence-bound")
    summary = Counter(row["disposition"] for row in rows)
    if payload.get("summary") != dict(sorted(summary.items())):
        raise RemediationError("disposition summary is inconsistent")
    unresolved = [row for row in rows if row["disposition"] == "still_blocking"]
    if payload.get("unresolved_count") != len(unresolved) or payload.get(
        "unresolved_exact_set"
    ) != [list(_key(row)) for row in unresolved]:
        raise RemediationError("unresolved exact set is inconsistent")
    if repo_root is not None:
        for artifact in payload.get("artifacts", {}).values():
            path = (repo_root / artifact["path"]).resolve(strict=True)
            path.relative_to(repo_root.resolve())
            if _file_sha256(path) != artifact["sha256"]:
                raise RemediationError("evidence artifact bytes drifted")


def publish(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())


def produce() -> dict[str, Any]:
    return build_ledger(
        baseline=_load(BASELINE_PATH),
        applicability=_load(APPLICABILITY_PATH),
        source_reconciliation=_load(SOURCE_RECONCILIATION_PATH),
        holding_residual=_load(HOLDING_RESIDUAL_PATH),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    args = parser.parse_args()
    if args.check:
        payload = _load(args.output)
        validate_ledger(payload, baseline=_load(BASELINE_PATH), repo_root=REPO_ROOT)
    else:
        payload = produce()
        if args.apply:
            publish(args.output, payload)
    print(
        json.dumps(
            {
                "ok": payload["readiness_preflight"]["ok"],
                "summary": payload["summary"],
                "unresolved_count": payload["unresolved_count"],
                "sha256": payload["sha256"],
                "applied": bool(args.apply),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
