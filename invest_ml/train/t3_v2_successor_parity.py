"""One-shot burned golden replay for the Trial 29 successor and judge v2."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

from invest_ml.adjudicate.portfolio_contract import (
    STATISTIC,
    V2_JUDGE_API,
    V2_JUDGE_SCHEMA,
    V2_MARKET_DATA_SCHEMA,
    V2_NULL_METHOD,
    V2_OFFERED_PAYLOAD_SCHEMA,
    V2_PINNED_JUDGE_COMMIT,
    V2_PORTFOLIO_POLICY,
    V2_REQUEST_SCHEMA,
    validate_v2_request,
)
from invest_ml.train.t3_v2_parity import (
    _judge_equity_projection,
    _judge_market,
    _judge_trade_projection,
    _load_panel,
    judge_offered_frame,
)
from invest_ml.train.t3_v2_producer import ROW_COLUMNS
from invest_ml.train.t3_v2_successor import (
    PREDECESSOR_DIR,
    SUCCESSOR_DIR,
    SuccessorCoordinatorLock,
    T3V2SuccessorError,
    append_state,
    build_successor_candidate,
    current_commit,
    dependency_blocker,
    inspect_judge_v2_dependency,
    publish_exact_set,
    read_state,
    validate_successor_candidate,
    verify_predecessor,
)


PARITY_SCHEMA = "invest_ml.t3_v2_trial29_successor_parity/v2"
BLOCKER_SCHEMA = "invest_ml.t3_v2_successor_blocker/v1"
PARITY_DIR = SUCCESSOR_DIR / "parity"
IDENTITY_DIR = SUCCESSOR_DIR / "identity"
STATE_PATH = SUCCESSOR_DIR / "state.jsonl"
DEPENDENCY_DIR = SUCCESSOR_DIR / "dependency"
INCIDENT_DIR = SUCCESSOR_DIR / "incident"


def _load_json(path: Path) -> Any:
    if path.is_symlink() or not path.is_file():
        raise T3V2SuccessorError(f"golden artifact is not a regular file: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _canonical_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )


def _sha(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _assert_clean() -> None:
    import subprocess

    completed = subprocess.run(
        ("git", "status", "--porcelain"),
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        check=True,
    )
    if completed.stdout:
        raise T3V2SuccessorError("successor parity requires a clean producer checkpoint")


def load_golden() -> dict[str, Any]:
    predecessor = verify_predecessor()
    offered = _load_json(PREDECESSOR_DIR / "offered-scores.json")
    trades = _load_json(PREDECESSOR_DIR / "legacy-trades.json")
    equity = _load_json(PREDECESSOR_DIR / "legacy-equity.json")
    if not isinstance(offered, list) or not isinstance(trades, list) or not isinstance(equity, list):
        raise T3V2SuccessorError("golden list artifact has an invalid root")
    result = predecessor["result"]
    if (
        len(offered) != 1025
        or len(trades) != 212
        or result["legacy"]["raw_metrics_sha256"] != _sha(result["legacy"]["raw_metrics"])
        or result["legacy"]["trade_ledger_sha256"] != _sha(trades)
        or result["legacy"]["daily_equity_sha256"] != _sha(equity)
    ):
        raise T3V2SuccessorError("golden payload does not match predecessor manifest")
    return {
        "offered": offered,
        "trades": trades,
        "equity": equity,
        "metrics": result["legacy"]["raw_metrics"],
        "predecessor": predecessor,
    }


def _existing_result() -> dict[str, Any] | None:
    path = PARITY_DIR / "result.json"
    if not path.exists():
        return None
    result = _load_json(path)
    validate_result(result)
    declared = result["files"]
    actual = {
        item.name for item in PARITY_DIR.iterdir()
        if item.is_file() or item.is_symlink()
    }
    expected = set(declared) | {"result.json"}
    if result["status"] == "candidate_identity_mismatch":
        expected.add("blocker.json")
    if actual != expected:
        raise T3V2SuccessorError("published parity exact-set mismatch")
    for name, digest in declared.items():
        path = PARITY_DIR / name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise T3V2SuccessorError(f"published parity artifact mismatch: {name}")
    return result


def run_once(*, data_root: str | Path | None = None) -> dict[str, Any]:
    """Call the commit-pinned judge once, or reconcile an existing terminal result."""
    existing = _existing_result()
    if existing is not None:
        return existing
    _assert_clean()
    with SuccessorCoordinatorLock():
        existing = _existing_result()
        if existing is not None:
            return existing
        golden = load_golden()
        dependency = inspect_judge_v2_dependency()
        dependency_files: dict[str, Any] = {"report.json": dependency}
        if dependency["status"] != "ready":
            dependency_files["blocker.json"] = dependency_blocker(dependency)
        publish_exact_set(DEPENDENCY_DIR, dependency_files)
        if dependency["status"] != "ready":
            raise T3V2SuccessorError(
                "invest_lab_byte_stable_judge_v2_unavailable"
            )
        producer_commit = current_commit()
        candidate = build_successor_candidate(producer_commit=producer_commit)
        validate_successor_candidate(candidate)
        publish_exact_set(IDENTITY_DIR, {"candidate.json": candidate})
        events = read_state(STATE_PATH)
        if not events:
            append_state(
                STATE_PATH, "identity_sealed", candidate_sha256=candidate["sha256"],
                evidence={"candidate_sha256": candidate["sha256"]},
            )
            append_state(
                STATE_PATH, "parity_started", candidate_sha256=candidate["sha256"],
                evidence={"judge_commit": V2_PINNED_JUDGE_COMMIT},
            )
        else:
            raise T3V2SuccessorError(
                "parity state exists without a published result; replay is forbidden"
            )

        from research_workflow_v3.engine.adjudicate_portfolio_v2 import (
            adjudicate_external_portfolio_v2,
            canonical_frame_sha256,
            canonical_market_sha256,
            normalize_market_frames,
            normalize_offered_scores,
        )

        descriptor, panel = _load_panel(data_root)
        # Golden JSON is serialized with sorted object keys; restore the sealed
        # producer column order before applying its closed-schema validator.
        offered_frame = pd.DataFrame(golden["offered"], columns=ROW_COLUMNS)
        source_values = set(offered_frame["source_sha256"])
        universe_values = set(offered_frame["universe_sha256"])
        if len(source_values) != 1 or len(universe_values) != 1:
            raise T3V2SuccessorError("golden source/universe fingerprints are not singular")
        source_digest = str(next(iter(source_values)))
        universe_digest = str(next(iter(universe_values)))
        judge_offered = normalize_offered_scores(judge_offered_frame(offered_frame))
        frames = _judge_market(
            panel,
            {int(year): list(symbols) for year, symbols in descriptor["membership"].items()},
        )
        normalized_frames = normalize_market_frames(frames)
        request = {
            "schema": V2_REQUEST_SCHEMA,
            "candidate_seal_sha256": candidate["sha256"],
            "offered_payload": {
                "schema": V2_OFFERED_PAYLOAD_SCHEMA,
                "sha256": canonical_frame_sha256(
                    judge_offered, ("decision_time", "symbol", "score")
                ),
                "row_count": len(judge_offered),
            },
            "market_data": {
                "schema": V2_MARKET_DATA_SCHEMA,
                "sha256": canonical_market_sha256(normalized_frames),
                "source_fingerprint": source_digest,
                "universe_fingerprint": universe_digest,
            },
            "portfolio_policy": V2_PORTFOLIO_POLICY,
            "null": {
                "method": V2_NULL_METHOD,
                "B": 10_000,
                "seed": 29,
                "alternative": "greater",
                "statistic": STATISTIC,
            },
            "judge": {
                "api": V2_JUDGE_API,
                "schema_version": V2_JUDGE_SCHEMA,
                "commit": V2_PINNED_JUDGE_COMMIT,
            },
        }
        validate_v2_request(request)
        raw = adjudicate_external_portfolio_v2(
            request,
            judge_offered,
            {
                "schema": V2_MARKET_DATA_SCHEMA,
                "source_fingerprint": source_digest,
                "universe_fingerprint": universe_digest,
                "frames": frames,
            },
            _iterations_for_test=1,
        )
        judge_trades = _judge_trade_projection(raw["evidence"]["trade_ledger"])
        judge_equity = _judge_equity_projection(raw["evidence"]["daily_equity"])
        judge_metrics = raw["observed"]["raw_metrics"]
        comparisons = {
            "trade_count": len(judge_trades) == len(golden["trades"]) == 212,
            "trade_ledger": _canonical_bytes(judge_trades) == _canonical_bytes(golden["trades"]),
            "daily_equity": _canonical_bytes(judge_equity) == _canonical_bytes(golden["equity"]),
            "raw_metrics": _canonical_bytes(judge_metrics) == _canonical_bytes(golden["metrics"]),
        }
        status = "parity_passed" if all(comparisons.values()) else "candidate_identity_mismatch"
        artifacts = {
            "request.json": request,
            "judge-trades.json": judge_trades,
            "judge-equity.json": judge_equity,
            "judge-metrics.json": judge_metrics,
        }
        file_hashes = {
            name: hashlib.sha256(_canonical_bytes(value)).hexdigest()
            for name, value in artifacts.items()
        }
        result: dict[str, Any] = {
            "schema": PARITY_SCHEMA,
            "status": status,
            "engineering_oracle_only": True,
            "counts_as_trial": False,
            "confirmation": False,
            "diagnostic_only": True,
            "prospective_outcome_accessed": False,
            "candidate_sha256": candidate["sha256"],
            "predecessor_result_sha256": golden["predecessor"]["result"]["sha256"],
            "judge": raw["judge"],
            "comparisons": comparisons,
            "legacy": {
                "trade_count": len(golden["trades"]),
                "trade_ledger_sha256": _sha(golden["trades"]),
                "daily_equity_sha256": _sha(golden["equity"]),
                "raw_metrics_sha256": _sha(golden["metrics"]),
                "raw_metrics": golden["metrics"],
            },
            "replay": {
                "trade_count": len(judge_trades),
                "trade_ledger_sha256": _sha(judge_trades),
                "daily_equity_sha256": _sha(judge_equity),
                "raw_metrics_sha256": _sha(judge_metrics),
                "raw_metrics": judge_metrics,
            },
            "files": file_hashes,
        }
        result["sha256"] = hashlib.sha256(_canonical_bytes(result)).hexdigest()
        validate_result(result)
        published = {**artifacts, "result.json": result}
        if status != "parity_passed":
            blocker = build_blocker(result)
            published["blocker.json"] = blocker
        publish_exact_set(PARITY_DIR, published)
        append_state(
            STATE_PATH, status, candidate_sha256=candidate["sha256"],
            evidence={"parity_result_sha256": result["sha256"]},
        )
        return result


def validate_result(value: Mapping[str, Any]) -> None:
    comparisons = value.get("comparisons")
    if (
        value.get("schema") != PARITY_SCHEMA
        or not isinstance(comparisons, Mapping)
        or set(comparisons) != {"trade_count", "trade_ledger", "daily_equity", "raw_metrics"}
        or any(not isinstance(item, bool) for item in comparisons.values())
    ):
        raise T3V2SuccessorError("successor parity identity mismatch")
    expected = "parity_passed" if all(comparisons.values()) else "candidate_identity_mismatch"
    if value.get("status") != expected:
        raise T3V2SuccessorError("successor parity status mismatch")
    for key, expected_value in (
        ("engineering_oracle_only", True),
        ("counts_as_trial", False),
        ("confirmation", False),
        ("diagnostic_only", True),
        ("prospective_outcome_accessed", False),
    ):
        if value.get(key) is not expected_value:
            raise T3V2SuccessorError("successor parity boundary flag mismatch")
    unsigned = dict(value)
    digest = unsigned.pop("sha256", None)
    if digest != hashlib.sha256(_canonical_bytes(unsigned)).hexdigest():
        raise T3V2SuccessorError("successor parity SHA-256 mismatch")


def build_blocker(result: Mapping[str, Any]) -> dict[str, Any]:
    validate_result(result)
    if result["status"] != "candidate_identity_mismatch":
        raise T3V2SuccessorError("cannot block passed parity")
    blocker: dict[str, Any] = {
        "schema": BLOCKER_SCHEMA,
        "status": "blocked",
        "terminal": True,
        "blocker_code": "candidate_identity_mismatch",
        "candidate_sha256": result["candidate_sha256"],
        "parity_result_sha256": result["sha256"],
        "failed_comparisons": sorted(
            name for name, passed in result["comparisons"].items() if not passed
        ),
        "prohibited_actions": ["storage_upload", "family_reservation", "prospective_cutover"],
        "prospective_outcome_accessed": False,
    }
    blocker["sha256"] = hashlib.sha256(_canonical_bytes(blocker)).hexdigest()
    return blocker


def record_prejudge_ambiguous_incident() -> dict[str, Any]:
    """Terminally record the 2026-09-20 started-without-result attempt."""
    with SuccessorCoordinatorLock():
        events = read_state(STATE_PATH)
        if not events or events[-1]["state"] != "parity_started":
            raise T3V2SuccessorError("incident requires terminal parity_started state")
        if (PARITY_DIR / "result.json").exists():
            raise T3V2SuccessorError("incident cannot replace an existing parity result")
        state_before = hashlib.sha256(STATE_PATH.read_bytes()).hexdigest()
        incident: dict[str, Any] = {
            "schema": "invest_ml.t3_v2_successor_execution_incident/v1",
            "status": "blocked",
            "terminal": True,
            "blocker_code": "parity_execution_ambiguous",
            "failed_execution_commit": "e3280cc7ffa76ab417e54cf4284abfcbc7bba142",
            "candidate_sha256": events[-1]["candidate_sha256"],
            "state_before_sha256": state_before,
            "result_absent": True,
            "judge_call_unproven_by_durable_counter": True,
            "observed_exception": {
                "type": "invest_ml.train.t3_v2_producer.T3V2ProducerError",
                "message": "offered payload columns mismatch",
                "frames": [
                    {
                        "path": "invest_ml/train/t3_v2_successor_parity.py",
                        "line": 190,
                        "function": "run_once",
                    },
                    {
                        "path": "invest_ml/train/t3_v2_producer.py",
                        "line": 255,
                        "function": "judge_offered_frame",
                    },
                    {
                        "path": "invest_ml/train/t3_v2_producer.py",
                        "line": 240,
                        "function": "validate_offered_scores",
                    },
                ],
            },
            "consultant_ruling": (
                "parity_started is the preregistered irreversible boundary; "
                "do not add a post-hoc recovery exception"
            ),
            "prohibited_actions": [
                "judge_replay", "storage_upload", "family_reservation", "prospective_cutover",
            ],
            "next_action": (
                "create a separately preregistered attempt identity with explicit authorization; "
                "do not overwrite or resume this attempt"
            ),
            "prospective_outcome_accessed": False,
        }
        incident["sha256"] = hashlib.sha256(_canonical_bytes(incident)).hexdigest()
        publish_exact_set(INCIDENT_DIR, {"incident.json": incident})
        append_state(
            STATE_PATH,
            "parity_execution_ambiguous",
            candidate_sha256=events[-1]["candidate_sha256"],
            evidence={"incident_sha256": incident["sha256"]},
        )
        return incident


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--formal-execution", action="store_true")
    args = parser.parse_args(argv)
    if args.formal_execution:
        raise T3V2SuccessorError(
            "formal execution belongs to a future OpenSpec change after holdout maturity"
        )
    result = run_once(data_root=args.data_root)
    print(json.dumps({"status": result["status"], "sha256": result["sha256"]}))
    return 0 if result["status"] == "parity_passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
