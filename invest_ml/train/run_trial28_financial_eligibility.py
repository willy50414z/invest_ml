"""Run the Trial-28 outcome-blind financial eligibility readiness audit."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd

from invest_ml.data.goodinfo_dividends import (
    GoodinfoDividendError,
    validate_manifest as validate_goodinfo_manifest,
    zero_event_attestation as goodinfo_zero_event_attestation,
)
from invest_ml.train import financial_audit
from invest_ml.train.trial28_financial_eligibility import (
    ENRICH_WINDOW,
    audit_db_feather_reconciliation,
    audit_dividend_source_files,
    build_dependency_report,
    build_eligibility_artifact,
    build_no_go_blocker,
    build_readiness_audit,
    canonical_json_bytes,
    canonical_sha256,
    validate_readiness_replay,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_ROOT = Path("/home/willy/code/invest_lab/data/tw_stock/1d")
DEFAULT_ENV_FILE = Path("/home/willy/code/invest_lab/.env")
DEFAULT_EVIDENCE_ROOT = REPO_ROOT / "evidence/trial28_financial_eligibility"
BASELINE_PATH = DEFAULT_EVIDENCE_ROOT / "baseline.json"
TEJ_DIVIDEND_AUDIT_PATH = DEFAULT_EVIDENCE_ROOT / "tej-dividend-audit.json"
DIVIDEND_USER_RULING_PATH = (
    REPO_ROOT / "evidence/trial28_goodinfo_dividends/user-ruling.json"
)


class Trial28DryRunError(RuntimeError):
    """The dry-run could not preserve its outcome-blind evidence contract."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise Trial28DryRunError(f"JSON artifact is not an object: {path}")
    return value


def _read_env_value(path: Path, name: str) -> str:
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == name:
            return value.strip().strip("\"").strip("'")
    raise Trial28DryRunError(f"missing {name} in {path}")


def _file_manifest(root: Path, source: str, symbols: Sequence[str]) -> dict[str, Any]:
    files: list[dict[str, Any]] = []
    for symbol in sorted(set(map(str, symbols))):
        path = root / source / f"{symbol}.feather"
        files.append(
            {
                "path": str(path),
                "symbol": symbol,
                "present": path.is_file(),
                "bytes": path.stat().st_size if path.is_file() else None,
                "sha256": _sha256_file(path) if path.is_file() else None,
            }
        )
    projection = {
        "schema": "invest_ml.source_file_manifest/v1",
        "source": source,
        "files": files,
    }
    projection["manifest_sha256"] = canonical_sha256(projection)
    return projection


def _identity(locator: str, digest: str, **extras: Any) -> dict[str, Any]:
    return {"locator": locator, "sha256": digest, **extras}


def _load_calendars(
    data_root: Path, symbols: Sequence[str]
) -> dict[str, pd.DatetimeIndex]:
    calendars: dict[str, pd.DatetimeIndex] = {}
    for symbol in symbols:
        path = data_root / "price" / f"{symbol}.feather"
        frame = pd.read_feather(path, columns=["date"])
        calendars[symbol] = pd.DatetimeIndex(frame["date"])
    return calendars


def _negative_dividend_attestations(
    audit: Mapping[str, Any], retained: Sequence[str]
) -> dict[str, dict[str, Any]]:
    observation = audit["dividend_db_observation"]
    zero = observation["attested_zero_events"]
    retained_set = set(retained)
    exact_symbols = sorted(zero["symbols"])
    attestations: dict[str, dict[str, Any]] = {}
    for symbol in exact_symbols:
        if symbol not in retained_set:
            continue
        envelope = {
            "schema": "invest_ml.dividend_zero_event_attestation/v1",
            "table": "public.dividend_distributions",
            "snapshot_id": observation["snapshot_id"],
            "isolation_level": observation["isolation_level"],
            "read_only": observation["read_only"],
            "window": list(ENRICH_WINDOW),
            "exact_symbol_set": exact_symbols,
            "query_sha256": observation["query"]["query_sha256"],
            "projection_sha256": observation["query"]["projection_sha256"],
            "symbol": symbol,
            "symbol_observation": zero["per_symbol"][symbol],
        }
        attestations[symbol] = {
            "locator": (
                "postgresql://public.dividend_distributions"
                f"#snapshot={observation['snapshot_id']}&symbol={symbol}"
            ),
            "sha256": canonical_sha256(envelope),
            "zero_events": True,
            "window": list(ENRICH_WINDOW),
            "attestation": envelope,
        }
    return attestations


def _goodinfo_zero_dividend_attestations(
    data_root: Path, retained: Sequence[str]
) -> dict[str, dict[str, Any]]:
    """Load only hash-bound zero-event sidecars from the gap-only batch."""
    attestations: dict[str, dict[str, Any]] = {}
    for symbol in sorted(set(map(str, retained))):
        path = data_root / "dividends" / f"{symbol}.goodinfo.json"
        if not path.is_file():
            continue
        try:
            value = _read_json(path)
            validate_goodinfo_manifest(value, expected_symbol=symbol)
            if value["zero_events"] is True:
                attestations[symbol] = goodinfo_zero_event_attestation(
                    value, locator=str(path)
                )
        except (GoodinfoDividendError, KeyError) as exc:
            raise Trial28DryRunError(
                f"invalid Goodinfo dividend sidecar for {symbol}: {path}"
            ) from exc
    return attestations


def _merged_negative_dividend_attestations(
    audit: Mapping[str, Any],
    data_root: Path,
    retained: Sequence[str],
    user_zero: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    db = _negative_dividend_attestations(audit, retained)
    goodinfo = _goodinfo_zero_dividend_attestations(data_root, retained)
    ruled = dict(user_zero or {})
    overlap = sorted((set(db) & set(goodinfo)) | (set(db) & set(ruled)) | (set(goodinfo) & set(ruled)))
    if overlap:
        raise Trial28DryRunError(
            f"duplicate dividend zero-event attestations: {overlap}"
        )
    return {**db, **goodinfo, **ruled}


def _user_dividend_attestations(
    path: Path, retained: Sequence[str]
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Validate the owner's outcome-blind missing-value/zero-event ruling."""
    value = _read_json(path)
    if value.get("schema") != "invest_ml.trial28_dividend_user_ruling/v1":
        raise Trial28DryRunError("dividend user ruling schema mismatch")
    digest = value.get("artifact_sha256")
    payload = {key: item for key, item in value.items() if key != "artifact_sha256"}
    if digest != canonical_sha256(payload):
        raise Trial28DryRunError("dividend user ruling digest mismatch")
    if (
        value.get("window") != list(ENRICH_WINDOW)
        or value.get("outcome_blind") is not True
        or value.get("basis") != "source_availability_and_maintainability_only"
    ):
        raise Trial28DryRunError("dividend user ruling boundary mismatch")
    rows = value.get("symbols")
    if not isinstance(rows, Mapping) or set(rows) != {"2305", "9103", "9105"}:
        raise Trial28DryRunError("dividend user ruling exact symbol set mismatch")
    unexpected = sorted(set(rows) - set(map(str, retained)))
    if unexpected:
        raise Trial28DryRunError(
            f"dividend user ruling escaped retained symbols: {unexpected}"
        )

    locator = str(path.resolve())
    common = {"locator": locator, "sha256": digest, "window": list(ENRICH_WINDOW)}
    zero: dict[str, dict[str, Any]] = {}
    retained_nan: dict[str, dict[str, Any]] = {}
    for symbol, row in sorted(rows.items()):
        if not isinstance(row, Mapping):
            raise Trial28DryRunError(f"invalid dividend user ruling row: {symbol}")
        treatment = row.get("treatment")
        if treatment == "attested_zero_events":
            if symbol != "2305" or row.get("zero_events") is not True:
                raise Trial28DryRunError("invalid user-ruled zero-event attestation")
            zero[symbol] = {
                **common,
                "locator": f"{locator}#symbols/{symbol}",
                "zero_events": True,
                "attestation": dict(row),
            }
        elif treatment == "retained_nan":
            if (
                symbol not in {"9103", "9105"}
                or row.get("feature") != "div_cash_yield"
                or row.get("feature_value") != "nan"
                or row.get("retained") is not True
                or row.get("basis") != "source_not_sustainably_updateable"
            ):
                raise Trial28DryRunError("invalid user-ruled retained-NaN attestation")
            retained_nan[symbol] = {
                **common,
                "locator": f"{locator}#symbols/{symbol}",
                "feature": "div_cash_yield",
                "feature_value": "nan",
                "retained": True,
                "basis": "source_not_sustainably_updateable",
                "attestation": dict(row),
            }
        else:
            raise Trial28DryRunError(f"unknown dividend user ruling: {symbol}")
    return zero, retained_nan


def _write_exclusive_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as handle:
            handle.write(canonical_json_bytes(value) + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise Trial28DryRunError(f"evidence already exists: {path}") from exc


def _render_result(
    readiness: Mapping[str, Any],
    eligibility: Mapping[str, Any],
    reconciliation: Mapping[str, Any],
    dividends: Mapping[str, Any],
    full_t1_unchanged: bool,
) -> str:
    counts = eligibility["counts"]
    lines = [
        "# Trial 28 財務資料資格集合 outcome-blind dry-run",
        "",
        f"- 裁決：**{str(readiness['decision']).upper()}**（不計入試模）",
        f"- 財報 DB／Feather 對帳：`{reconciliation['decision']}`",
        f"- Membership：{counts['membership_symbols']} 檔",
        f"- Retained：{counts['retained_symbols']} 檔",
        f"- Structural-zero excluded：{counts['excluded_symbols']} 檔",
        (
            "- Dividend："
            f"positive={dividends['counts']['positive_events']}、"
            f"attested-zero={dividends['counts']['attested_zero_events']}、"
            f"retained-NaN={dividends['counts']['retained_nan']}、"
            f"missing-source-identity={dividends['counts']['missing_source_identity']}"
        ),
        f"- Full T1 evidence bytes/SHA 未變：{str(full_t1_unchanged).lower()}",
        "- Outcome access / fit / score / ledger append / DB mutation / feather mutation：均未發生",
        "",
        "## 未解 blocker",
        "",
    ]
    missing = dividends["states"]["missing_source_identity"]
    if missing:
        lines.extend(
            [
                "Dividend source identity 仍缺：`" + "`, `".join(missing) + "`。",
                "合法下一步只有取得 authoritative source-side negative attestation、"
                "可重放的實際 dividend rows，或經證實的 canonical alias mapping；"
                "不得補零、排除標的、改窗或移除 feature。",
            ]
        )
    else:
        lines.append("無；可進入 Trial-28-specific amendment/handoff。")
    lines.extend(["", "## Segment counts", ""])
    for name, segment in counts["segments"].items():
        lines.append(
            f"- `{name}`：membership={segment['membership_symbols']}、"
            f"retained={segment['retained_symbols']}、excluded={segment['excluded_symbols']}"
        )
    lines.extend(["", "## Exact sets", ""])
    lines.append("- Retained：`" + "`, `".join(eligibility["retained_symbols"]) + "`")
    lines.append("- Excluded：`" + "`, `".join(eligibility["excluded_symbols"]) + "`")
    lines.append("")
    return "\n".join(lines)


def run(
    *,
    data_root: Path,
    evidence_root: Path,
    dsn: str,
    baseline_path: Path = BASELINE_PATH,
    tej_dividend_audit_path: Path = TEJ_DIVIDEND_AUDIT_PATH,
    dividend_user_ruling_path: Path = DIVIDEND_USER_RULING_PATH,
) -> dict[str, Any]:
    import psycopg

    baseline = _read_json(baseline_path)
    tej_audit = _read_json(tej_dividend_audit_path)
    protected_before = {
        row["path"]: {"bytes": row["bytes"], "sha256": row["sha256"]}
        for row in baseline["full_t1_evidence"]
    }
    for relative, identity in protected_before.items():
        path = REPO_ROOT / relative
        if path.stat().st_size != identity["bytes"] or _sha256_file(path) != identity["sha256"]:
            raise Trial28DryRunError(f"full T1 evidence drifted before dry-run: {relative}")

    descriptors = financial_audit.build_descriptors(data_root=data_root)
    descriptor = descriptors["mid_small"]
    symbols = sorted(
        set().union(*(set(map(str, names)) for names in descriptor["membership"].values()))
    )
    if len(symbols) != tej_audit["dividend_file_audit"]["membership_symbols"]:
        raise Trial28DryRunError("mid_small membership changed since dividend fixture audit")

    price_manifest = _file_manifest(data_root, "price", symbols)
    dividend_manifest = _file_manifest(data_root, "dividends", symbols)
    with psycopg.connect(dsn) as conn:
        reconciliation = audit_db_feather_reconciliation(
            conn,
            symbols,
            data_root=data_root,
            repeatable_read=psycopg.IsolationLevel.REPEATABLE_READ,
        )

    feather_manifest = reconciliation.report["feather_manifest"]["files"]
    source_identities = {
        "price": _identity(
            str(data_root / "price"),
            price_manifest["manifest_sha256"],
            file_count=len(price_manifest["files"]),
        ),
        "descriptor": _identity(
            "generated://invest_ml.train.financial_audit.build_descriptors#mid_small",
            canonical_sha256(descriptor),
        ),
        "financial_statements": _identity(
            str(data_root / "financial_statements"),
            canonical_sha256(feather_manifest["financial_statements"]),
            file_count=len(feather_manifest["financial_statements"]),
        ),
        "financial_ratios": _identity(
            str(data_root / "financial_ratios"),
            canonical_sha256(feather_manifest["financial_ratios"]),
            file_count=len(feather_manifest["financial_ratios"]),
        ),
        "dividends": _identity(
            str(data_root / "dividends"),
            dividend_manifest["manifest_sha256"],
            file_count=len(dividend_manifest["files"]),
        ),
        "execution_clock": _identity(
            str(data_root / "price") + "#date-index",
            price_manifest["manifest_sha256"],
            file_count=len(price_manifest["files"]),
        ),
    }
    dependency = build_dependency_report(
        source_identities,
        full_t1_evidence={
            "locator": str(baseline_path),
            "sha256": _sha256_file(baseline_path),
        },
    )
    calendars = _load_calendars(data_root, symbols)
    eligibility = build_eligibility_artifact(
        descriptor,
        reconciliation.financial_statements,
        reconciliation.financial_ratios,
        calendars,
        dependency,
    )
    retained = eligibility["retained_symbols"]
    user_zero, retained_nan = _user_dividend_attestations(
        dividend_user_ruling_path, retained
    )
    dividends = audit_dividend_source_files(
        data_root,
        retained,
        negative_attestations=_merged_negative_dividend_attestations(
            tej_audit, data_root, retained, user_zero
        ),
        retained_nan_attestations=retained_nan,
    )
    readiness = build_readiness_audit(
        dependency,
        eligibility,
        reconciliation.report,
        dividends,
    )
    validate_readiness_replay(
        readiness,
        dependency,
        eligibility,
        reconciliation.report,
        dividends,
    )

    protected_after = {
        relative: {
            "bytes": (REPO_ROOT / relative).stat().st_size,
            "sha256": _sha256_file(REPO_ROOT / relative),
        }
        for relative in protected_before
    }
    full_t1_unchanged = protected_after == protected_before
    if not full_t1_unchanged:
        raise Trial28DryRunError("full T1 evidence drifted during dry-run")

    outputs = {
        "dependency-report.json": dependency,
        "financial-reconciliation.json": reconciliation.report,
        "eligibility.json": eligibility,
        "dividend-source-report.json": dividends,
        "readiness.json": readiness,
    }
    for name, value in outputs.items():
        _write_exclusive_json(evidence_root / name, value)
    result_path = evidence_root / "result.md"
    try:
        with result_path.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(
                _render_result(
                    readiness,
                    eligibility,
                    reconciliation.report,
                    dividends,
                    full_t1_unchanged,
                )
            )
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise Trial28DryRunError(f"evidence already exists: {result_path}") from exc
    return {
        "decision": readiness["decision"],
        "membership": eligibility["counts"]["membership_symbols"],
        "retained": eligibility["counts"]["retained_symbols"],
        "excluded": eligibility["counts"]["excluded_symbols"],
        "dividend_counts": dividends["counts"],
        "full_t1_unchanged": full_t1_unchanged,
    }


def publish_no_go_blocker(evidence_root: Path) -> dict[str, Any]:
    """Publish the only legal NO-GO handoff after rechecking pristine state."""
    readiness = _read_json(evidence_root / "readiness.json")
    dividends = _read_json(evidence_root / "dividend-source-report.json")
    records_root = REPO_ROOT / "notes/mvp-runs"
    forbidden_outputs = [
        records_root / "preregistration-trial28-financial-levels.md",
        records_root / "preregistration-trial28-financial-levels.json",
        records_root / "preregistration-trial28-financial-levels-amendment.json",
        records_root / "trial28-financial-eligibility-handoff.json",
    ]
    present = [str(path) for path in forbidden_outputs if path.exists()]
    if present:
        raise Trial28DryRunError(
            f"NO-GO cannot coexist with preregistration/amendment/handoff: {present}"
        )
    event_ledger = records_root / "financial-screen-events.jsonl"
    if event_ledger.exists():
        for line in event_ledger.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("trial_id") == "financial-levels-trial28":
                raise Trial28DryRunError("Trial 28 event already exists")
    blocker = build_no_go_blocker(readiness, dividends)
    _write_exclusive_json(evidence_root / "blocker.json", blocker)
    return blocker


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA_ROOT)
    parser.add_argument("--evidence-root", type=Path, default=DEFAULT_EVIDENCE_ROOT)
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    parser.add_argument("--baseline-path", type=Path, default=BASELINE_PATH)
    parser.add_argument(
        "--tej-dividend-audit-path", type=Path, default=TEJ_DIVIDEND_AUDIT_PATH
    )
    parser.add_argument(
        "--dividend-user-ruling-path", type=Path, default=DIVIDEND_USER_RULING_PATH
    )
    parser.add_argument("--publish-blocker-only", action="store_true")
    args = parser.parse_args()
    if args.publish_blocker_only:
        blocker = publish_no_go_blocker(args.evidence_root)
        print(
            json.dumps(
                {
                    "decision": blocker["decision"],
                    "symbols": blocker["symbols"],
                    "counts_as_trial": blocker["counts_as_trial"],
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0
    result = run(
        data_root=args.data_root,
        evidence_root=args.evidence_root,
        dsn=_read_env_value(args.env_file, "REGISTRY_DB_URL"),
        baseline_path=args.baseline_path,
        tej_dividend_audit_path=args.tej_dividend_audit_path,
        dividend_user_ruling_path=args.dividend_user_ruling_path,
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
