"""Single burned-window engineering parity replay for the frozen Trial 29."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping

import numpy as np
import pandas as pd

from invest_ml.adjudicate.portfolio_contract import (
    JUDGE_API,
    JUDGE_SCHEMA,
    MARKET_DATA_SCHEMA,
    NULL_METHOD,
    OFFERED_PAYLOAD_SCHEMA,
    PINNED_JUDGE_COMMIT,
    PORTFOLIO_POLICY,
    REQUEST_SCHEMA,
    STATISTIC,
)
from invest_ml.feature.build import build_features, default_feature_spec
from invest_ml.feature.enrich import (
    FINANCIAL_LEVEL_SOURCES,
    enrich_panel,
    financial_level_feature_spec,
)
from invest_ml.feature.labels import make_labels
from invest_ml.feature.panel import build_panel
from invest_ml.feature.pit_universe import union_members
from invest_ml.train.financial_audit import ENRICH_WINDOW
from invest_ml.train.financial_screen import (
    FEE,
    LABEL,
    SCREEN,
    SLOTS,
    default_feature_names,
)
from invest_ml.train.mvp_run import (
    _frame_digest,
    _shift_entries_one_bar,
    eligible_for_full_followup,
    resolution_dates,
    segment_mask,
)
from invest_ml.train.portfolio import PortfolioResult, simulate
from invest_ml.train.t3_v2_candidate import (
    CoordinatorLock,
    EXPECTED_FEATURES,
    REPO_ROOT,
    build_candidate_artifact,
    canonical_sha256,
    load_composite_policy,
)
from invest_ml.train.t3_v2_producer import (
    build_payload_manifest,
    judge_offered_frame,
    produce_offered_scores,
)


PARITY_SCHEMA = "invest_ml.t3_v2_trial29_parity/v1"
PARITY_BLOCKER_SCHEMA = "invest_ml.t3_v2_blocker/v1"
PARITY_BLOCKER_CODE = "candidate_identity_mismatch"
PARITY_DIR = REPO_ROOT / "evidence" / "t3-v2" / "trial29-burned-parity"
UNIVERSE_PATH = (
    REPO_ROOT / "notes" / "mvp-artifacts"
    / "financial-levels-trial29-reproduction" / "universe-manifest.json"
)


class T3V2ParityError(RuntimeError):
    """The frozen legacy and new judge paths are not the same candidate."""


def _json_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise T3V2ParityError(f"JSON root is not an object: {path}")
    return value


def _canonical_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def _records_sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _timestamp(value: Any) -> str:
    stamp = pd.Timestamp(value)
    stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
    return stamp.isoformat().replace("+00:00", "Z")


def _load_panel(data_root: str | Path | None = None) -> tuple[dict[str, Any], pd.DataFrame]:
    descriptor = _json_object(UNIVERSE_PATH)
    members = union_members(descriptor)
    panel = build_panel(
        members, start=ENRICH_WINDOW[0], end=ENRICH_WINDOW[1],
        require_chip=False, data_root=data_root,
    )
    dates = pd.DatetimeIndex(panel.index.get_level_values("date"))
    panel = panel[dates < pd.Timestamp(ENRICH_WINDOW[1], tz="UTC")]
    panel = enrich_panel(
        panel, window=ENRICH_WINDOW, data_root=data_root,
        **FINANCIAL_LEVEL_SOURCES,
    )
    return descriptor, panel


def _feature_rows(panel: pd.DataFrame) -> tuple[pd.DataFrame, np.ndarray]:
    price = build_features(panel, default_feature_spec())
    features = build_features(panel, financial_level_feature_spec())
    if tuple(features.columns) != EXPECTED_FEATURES:
        raise T3V2ParityError("built feature order differs from frozen policy")
    price_complete = np.isfinite(
        price.loc[:, default_feature_names()].to_numpy(dtype=float)
    ).all(axis=1)
    return features, price_complete


def _legacy_oracle(
    panel: pd.DataFrame,
    features: pd.DataFrame,
    price_complete: np.ndarray,
    descriptor: Mapping[str, Any],
    policy,
) -> tuple[PortfolioResult, pd.DataFrame]:
    labels = make_labels(
        panel, horizon=LABEL["horizon"], tp=LABEL["tp"], sl=LABEL["sl"],
        entry_delay=1,
    )
    label_complete = labels[["label", "exit_offset"]].notna().all(axis=1).to_numpy()
    population = price_complete & label_complete
    joined = features.loc[population].join(
        labels.loc[population, ["exit_offset"]], how="inner"
    )
    dates = joined.index.get_level_values("date")
    resolves = resolution_dates(panel, LABEL["horizon"] + 1).reindex(joined.index)
    screen_mask = segment_mask(dates, resolves, SCREEN)
    evaluate = joined[screen_mask]
    scores = policy.score(evaluate.loc[:, EXPECTED_FEATURES])
    entries = pd.DataFrame(
        {"score": scores, "exit_offset": evaluate["exit_offset"].to_numpy()},
        index=evaluate.index,
    )
    entries = entries[entries["score"] >= policy.threshold]
    entries = _shift_entries_one_bar(entries, panel)
    closes = panel["close"].unstack("symbol")
    closes = closes.loc[SCREEN.mask(closes.index)]
    entries = entries[
        eligible_for_full_followup(entries, closes, LABEL["horizon"])
    ]
    membership = {
        int(year): set(map(str, symbols))
        for year, symbols in descriptor["membership"].items()
    }
    entry_dates = entries.index.get_level_values("date")
    entry_symbols = entries.index.get_level_values("symbol").astype(str)
    entries = entries[np.asarray([
        symbol in membership.get(date.year, set())
        for date, symbol in zip(entry_dates, entry_symbols)
    ])]
    return simulate(entries, closes, slots=SLOTS, fee=FEE), entries


def _legacy_trades(result: PortfolioResult) -> list[dict[str, Any]]:
    rows = [
        {
            "symbol": trade.symbol,
            "entry_time": _timestamp(trade.entry_date),
            "exit_time": _timestamp(trade.exit_date),
            "notional": trade.notional,
            "gross_return": trade.gross_return,
            "net_return": trade.net_return,
        }
        for trade in result.trades
    ]
    return sorted(rows, key=lambda row: (row["exit_time"], row["symbol"], row["entry_time"]))


def _legacy_equity(result: PortfolioResult) -> list[dict[str, Any]]:
    return [
        {"timestamp": _timestamp(timestamp), "equity": float(equity)}
        for timestamp, equity in result.equity.items()
    ]


def _metrics(result: PortfolioResult) -> dict[str, float]:
    if result.win_rate is None or result.expectancy is None:
        raise T3V2ParityError("legacy oracle has no trades")
    return {
        "win_rate": float(result.win_rate),
        "expectancy": float(result.expectancy),
        "net_total_return": float(result.net_total_return),
        "max_drawdown_magnitude": float(result.max_drawdown_magnitude),
    }


def _judge_market(
    panel: pd.DataFrame, membership: Mapping[int, list[str] | tuple[str, ...]],
) -> dict[str, pd.DataFrame]:
    screen_panel = panel[
        SCREEN.mask(pd.DatetimeIndex(panel.index.get_level_values("date")))
    ]
    member_sets = {int(year): set(map(str, symbols)) for year, symbols in membership.items()}
    frames: dict[str, pd.DataFrame] = {}
    for symbol, chunk in screen_panel.groupby(level="symbol", sort=True):
        frame = chunk.droplevel("symbol").loc[:, ["open", "high", "low", "close"]].sort_index()
        index = pd.DatetimeIndex(frame.index)
        next_year = pd.Series(index, index=index).shift(-1).dt.year
        frame["eligible"] = [
            str(symbol) in member_sets.get(int(year), set()) if pd.notna(year) else False
            for year in next_year
        ]
        frame["tradeable"] = np.isfinite(frame["close"].to_numpy(dtype=float)) & (
            frame["close"].to_numpy(dtype=float) > 0
        )
        frames[str(symbol)] = frame
    return frames


def _judge_trade_projection(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    projected = [
        {
            "symbol": row["symbol"],
            "entry_time": row["entry_time"],
            "exit_time": row["exit_time"],
            "notional": row["notional"],
            "gross_return": row["gross_return"],
            "net_return": row["net_return"],
        }
        for row in rows
    ]
    return sorted(
        projected,
        key=lambda row: (row["exit_time"], row["symbol"], row["entry_time"]),
    )


def _judge_equity_projection(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"timestamp": row["timestamp"], "equity": row["equity"]}
        for row in rows
    ]


def run_parity(
    *,
    data_root: str | Path | None = None,
    producer_commit: str,
) -> dict[str, Any]:
    """Execute the one authorised burned replay; never book or reserve."""
    from research_workflow_v3.engine.adjudicate_portfolio import (
        adjudicate_external_portfolio,
        canonical_frame_sha256,
        canonical_market_sha256,
        normalize_market_frames,
        normalize_offered_scores,
    )

    with CoordinatorLock():
        policy = load_composite_policy()
        candidate = build_candidate_artifact(policy, producer_commit=producer_commit)
        descriptor, panel = _load_panel(data_root)
        features, price_complete = _feature_rows(panel)
        legacy, legacy_entries = _legacy_oracle(
            panel, features, price_complete, descriptor, policy
        )
        feature_rows = features.loc[price_complete, EXPECTED_FEATURES]
        feature_digest = _frame_digest(feature_rows)
        source_digest = canonical_sha256(_json_object(
            policy.bundle_path / "source-manifest.json"
        ))
        universe_digest = str(descriptor["members_sha256"])
        screen_dates = sorted({
            _timestamp(value) for value in panel.index.get_level_values("date")
            if SCREEN.mask(pd.DatetimeIndex([value]))[0]
        })
        calendar_digest = canonical_sha256(screen_dates)
        offered = produce_offered_scores(
            policy, feature_rows, panel,
            membership={int(year): symbols for year, symbols in descriptor["membership"].items()},
            decision_start=SCREEN.start, decision_end=SCREEN.end,
            feature_sha256=feature_digest, source_sha256=source_digest,
            universe_sha256=universe_digest, calendar_sha256=calendar_digest,
        )
        payload_manifest = build_payload_manifest(
            offered,
            candidate_sha256=candidate["sha256"],
            producer_commit=producer_commit,
        )
        judge_offered = normalize_offered_scores(judge_offered_frame(offered))
        frames = _judge_market(panel, {
            int(year): list(symbols) for year, symbols in descriptor["membership"].items()
        })
        normalized_frames = normalize_market_frames(frames)
        market_sha = canonical_market_sha256(normalized_frames)
        offered_sha = canonical_frame_sha256(
            judge_offered, ("decision_time", "symbol", "score")
        )
        request = {
            "schema": REQUEST_SCHEMA,
            "candidate_seal_sha256": candidate["sha256"],
            "offered_payload": {
                "schema": OFFERED_PAYLOAD_SCHEMA,
                "sha256": offered_sha,
                "row_count": len(judge_offered),
            },
            "market_data": {
                "schema": MARKET_DATA_SCHEMA,
                "sha256": market_sha,
                "source_fingerprint": source_digest,
                "universe_fingerprint": universe_digest,
            },
            "portfolio_policy": PORTFOLIO_POLICY,
            "null": {
                "method": NULL_METHOD, "B": 10_000, "seed": 29,
                "alternative": "greater", "statistic": STATISTIC,
            },
            "judge": {
                "api": JUDGE_API, "schema_version": JUDGE_SCHEMA,
                "commit": PINNED_JUDGE_COMMIT,
            },
        }
        raw = adjudicate_external_portfolio(
            request,
            judge_offered,
            {
                "schema": MARKET_DATA_SCHEMA,
                "source_fingerprint": source_digest,
                "universe_fingerprint": universe_digest,
                "frames": frames,
            },
            _iterations_for_test=1,
        )

        legacy_trades = _legacy_trades(legacy)
        judge_trades = _judge_trade_projection(raw["evidence"]["trade_ledger"])
        legacy_equity = _legacy_equity(legacy)
        judge_equity = _judge_equity_projection(raw["evidence"]["daily_equity"])
        legacy_metrics = _metrics(legacy)
        judge_metrics = raw["observed"]["raw_metrics"]
        comparisons = {
            "trade_count": len(legacy_trades) == len(judge_trades) == 212,
            "trade_ledger": _canonical_bytes(legacy_trades) == _canonical_bytes(judge_trades),
            "daily_equity": _canonical_bytes(legacy_equity) == _canonical_bytes(judge_equity),
            "raw_metrics": _canonical_bytes(legacy_metrics) == _canonical_bytes(judge_metrics),
        }
        status = "parity_passed" if all(comparisons.values()) else "candidate_identity_mismatch"
        result: dict[str, Any] = {
            "schema": PARITY_SCHEMA,
            "status": status,
            "engineering_oracle_only": True,
            "counts_as_trial": False,
            "confirmation": False,
            "prospective_outcome_accessed": False,
            "candidate": candidate,
            "offered_payload_manifest": payload_manifest,
            "legacy": {
                "offered_count": len(legacy_entries),
                "trade_count": len(legacy_trades),
                "trade_ledger_sha256": _records_sha256(legacy_trades),
                "daily_equity_sha256": _records_sha256(legacy_equity),
                "raw_metrics": legacy_metrics,
                "raw_metrics_sha256": _records_sha256(legacy_metrics),
            },
            "judge": {
                "diagnostic_only": True,
                "trade_count": len(judge_trades),
                "trade_ledger_sha256": _records_sha256(judge_trades),
                "daily_equity_sha256": _records_sha256(judge_equity),
                "raw_metrics": judge_metrics,
                "raw_metrics_sha256": _records_sha256(judge_metrics),
            },
            "comparisons": comparisons,
            "files": {
                "offered-scores.json": _records_sha256(canonical_rows_for_file(offered)),
                "legacy-trades.json": _records_sha256(legacy_trades),
                "legacy-equity.json": _records_sha256(legacy_equity),
                "judge-trades.json": _records_sha256(judge_trades),
                "judge-equity.json": _records_sha256(judge_equity),
            },
        }
        result["sha256"] = canonical_sha256(result)
        result["_artifacts"] = {
            "offered-scores.json": canonical_rows_for_file(offered),
            "legacy-trades.json": legacy_trades,
            "legacy-equity.json": legacy_equity,
            "judge-trades.json": judge_trades,
            "judge-equity.json": judge_equity,
        }
        return result


def canonical_rows_for_file(frame: pd.DataFrame) -> list[dict[str, Any]]:
    from invest_ml.train.t3_v2_producer import canonical_rows

    return canonical_rows(frame)


def validate_parity_result(value: Mapping[str, Any]) -> None:
    """Validate the terminal identity and digest of a published parity result."""
    comparisons = value.get("comparisons")
    expected_comparisons = {
        "daily_equity", "raw_metrics", "trade_count", "trade_ledger",
    }
    if value.get("schema") != PARITY_SCHEMA:
        raise T3V2ParityError("parity result schema mismatch")
    if not isinstance(comparisons, Mapping) or set(comparisons) != expected_comparisons:
        raise T3V2ParityError("parity comparison exact-set mismatch")
    if any(not isinstance(item, bool) for item in comparisons.values()):
        raise T3V2ParityError("parity comparisons must be boolean")
    expected_status = (
        "parity_passed" if all(comparisons.values()) else PARITY_BLOCKER_CODE
    )
    if value.get("status") != expected_status:
        raise T3V2ParityError("parity status conflicts with comparisons")
    if (
        value.get("engineering_oracle_only") is not True
        or value.get("counts_as_trial") is not False
        or value.get("confirmation") is not False
        or value.get("prospective_outcome_accessed") is not False
    ):
        raise T3V2ParityError("parity research-boundary flags mismatch")
    candidate = value.get("candidate")
    if not isinstance(candidate, Mapping) or not isinstance(candidate.get("sha256"), str):
        raise T3V2ParityError("parity candidate identity missing")
    unsigned = {key: item for key, item in value.items() if key != "sha256"}
    if value.get("sha256") != canonical_sha256(unsigned):
        raise T3V2ParityError("parity result SHA-256 mismatch")


def build_parity_blocker(result: Mapping[str, Any]) -> dict[str, Any]:
    """Build the mandatory terminal blocker for a failed strict parity gate."""
    validate_parity_result(result)
    if result["status"] != PARITY_BLOCKER_CODE:
        raise T3V2ParityError("cannot block a parity-passed candidate")
    comparisons = result["comparisons"]
    blocker: dict[str, Any] = {
        "schema": PARITY_BLOCKER_SCHEMA,
        "status": "blocked",
        "terminal": True,
        "blocker_code": PARITY_BLOCKER_CODE,
        "parity_result_sha256": result["sha256"],
        "candidate_sha256": result["candidate"]["sha256"],
        "failed_comparisons": sorted(
            name for name, passed in comparisons.items() if not passed
        ),
        "passed_comparisons": sorted(
            name for name, passed in comparisons.items() if passed
        ),
        "prohibited_actions": [
            "family_reservation",
            "infrastructure_preflight",
            "parity_rule_or_candidate_adjustment",
            "prospective_cutover",
            "storage_upload",
        ],
        "next_action": (
            "close the current candidate preparation; any revised parity definition "
            "requires a new OpenSpec change and candidate identity"
        ),
        "prospective_outcome_accessed": False,
    }
    blocker["sha256"] = canonical_sha256(blocker)
    return blocker


def validate_parity_blocker(
    blocker: Mapping[str, Any], result: Mapping[str, Any],
) -> None:
    validate_parity_result(result)
    expected = build_parity_blocker(result)
    if dict(blocker) != expected:
        raise T3V2ParityError("terminal parity blocker mismatch")


def _publish_bytes_no_clobber(path: Path, payload: bytes) -> None:
    if path.exists():
        if path.is_file() and path.read_bytes() == payload:
            return
        raise T3V2ParityError(f"refusing to overwrite conflicting evidence: {path}")
    with path.open("xb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())


def append_terminal_blocker(destination: Path = PARITY_DIR) -> dict[str, Any]:
    """Append the deterministic blocker to an already published failed replay."""
    result = _json_object(destination / "result.json")
    blocker = build_parity_blocker(result)
    _publish_bytes_no_clobber(destination / "blocker.json", _canonical_bytes(blocker))
    return blocker


def publish_parity(result: Mapping[str, Any], destination: Path = PARITY_DIR) -> None:
    """Publish the one replay exact set atomically; conflicting reruns fail."""
    artifacts = result.get("_artifacts")
    if not isinstance(artifacts, Mapping):
        raise T3V2ParityError("parity result lacks in-memory artifacts")
    summary = {key: value for key, value in result.items() if key != "_artifacts"}
    validate_parity_result(summary)
    base_payloads = {
        **{name: _canonical_bytes(value) for name, value in artifacts.items()},
        "result.json": _canonical_bytes(summary),
    }
    payloads = dict(base_payloads)
    if summary["status"] == PARITY_BLOCKER_CODE:
        payloads["blocker.json"] = _canonical_bytes(build_parity_blocker(summary))
    if destination.exists():
        actual = {path.name: path.read_bytes() for path in destination.iterdir() if path.is_file()}
        if actual == payloads:
            return
        if "blocker.json" in payloads and actual == base_payloads:
            _publish_bytes_no_clobber(destination / "blocker.json", payloads["blocker.json"])
            return
        raise T3V2ParityError("refusing to overwrite conflicting parity evidence")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".trial29-parity-", dir=destination.parent))
    try:
        for name, payload in payloads.items():
            path = staging / name
            with path.open("xb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
        os.replace(staging, destination)
    except Exception:
        for path in staging.iterdir():
            path.unlink(missing_ok=True)
        staging.rmdir()
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", default=None)
    parser.add_argument("--producer-commit", required=True)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args(argv)
    result = run_parity(data_root=args.data_root, producer_commit=args.producer_commit)
    if args.publish:
        publish_parity(result)
    summary = {key: value for key, value in result.items() if key != "_artifacts"}
    print(_canonical_bytes(summary).decode("utf-8"), end="")
    return 0 if result["status"] == "parity_passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "PARITY_BLOCKER_CODE", "PARITY_BLOCKER_SCHEMA", "PARITY_DIR", "PARITY_SCHEMA",
    "T3V2ParityError", "append_terminal_blocker", "build_parity_blocker",
    "publish_parity", "run_parity", "validate_parity_blocker",
    "validate_parity_result",
]
