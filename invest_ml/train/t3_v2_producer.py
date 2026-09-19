"""Causal, outcome-free offered-score producer for the frozen T3-v2 policy."""

from __future__ import annotations

import ast
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from invest_ml.train.t3_v2_candidate import (
    CompositePolicy,
    EXPECTED_FEATURES,
    PRODUCER_SCHEMA,
)


PAYLOAD_SCHEMA = PRODUCER_SCHEMA
ROW_COLUMNS = (
    "decision_time", "execution_time", "symbol", "score", "threshold_pass",
    "membership", "tradeable", "feature_sha256", "source_sha256",
    "universe_sha256", "calendar_sha256",
)
FORBIDDEN_IDENTIFIERS = {
    "make_labels", "exit_offset", "label_return", "realised_return",
    "realized_return", "PortfolioResult", "simulate",
}


class T3V2ProducerError(RuntimeError):
    """The producer cannot emit a causal canonical score payload."""


def _scalar(value: Any) -> Any:
    if isinstance(value, pd.Timestamp):
        stamp = value.tz_localize("UTC") if value.tzinfo is None else value.tz_convert("UTC")
        return stamp.isoformat().replace("+00:00", "Z")
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _require_sha256(value: str, label: str) -> None:
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise T3V2ProducerError(f"{label} must be a lowercase SHA-256")


def canonical_rows(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return [
        {column: _scalar(row[column]) for column in ROW_COLUMNS}
        for row in frame.loc[:, ROW_COLUMNS].to_dict("records")
    ]


def payload_sha256(frame: pd.DataFrame) -> str:
    return canonical_sha256({"schema": PAYLOAD_SCHEMA, "rows": canonical_rows(frame)})


def validate_producer_source(path: Path | None = None) -> None:
    """AST guard: production producer has no label/portfolio outcome dependency."""
    source_path = path or Path(__file__)
    tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            module = getattr(node, "module", "") or ""
            names = {alias.name for alias in node.names}
            if module.endswith("feature.labels") or module.endswith("train.portfolio"):
                violations.append(f"import:{module}")
            violations.extend(f"import-name:{name}" for name in names & FORBIDDEN_IDENTIFIERS)
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else (
                func.attr if isinstance(func, ast.Attribute) else ""
            )
            if name in FORBIDDEN_IDENTIFIERS:
                violations.append(f"call:{name}")
    if violations:
        raise T3V2ProducerError(
            "producer contains forbidden outcome dependency: " + ", ".join(sorted(violations))
        )


def derive_membership(
    ranked_by_year: Mapping[int | str, Sequence[str]],
    frozen_eligible: set[str],
    *,
    rank_lo: int = 151,
    rank_hi: int = 450,
) -> tuple[dict[int, tuple[str, ...]], list[dict[str, Any]]]:
    """Apply the frozen rank band then intersect eligibility, without backfill."""
    if rank_lo < 1 or rank_hi < rank_lo:
        raise T3V2ProducerError("invalid frozen rank band")
    membership: dict[int, tuple[str, ...]] = {}
    exclusions: list[dict[str, Any]] = []
    for raw_year, ranked in sorted(ranked_by_year.items(), key=lambda item: int(item[0])):
        year = int(raw_year)
        values = [str(symbol) for symbol in ranked]
        if len(values) != len(set(values)):
            raise T3V2ProducerError(f"duplicate ranked symbol in {year}")
        band = values[rank_lo - 1:rank_hi]
        kept = tuple(symbol for symbol in band if symbol in frozen_eligible)
        membership[year] = kept
        exclusions.extend(
            {
                "year": year,
                "symbol": symbol,
                "reason": "outside_frozen_eligibility",
            }
            for symbol in band if symbol not in frozen_eligible
        )
    return membership, exclusions


def _normalize_features(features: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(features.index, pd.MultiIndex) or features.index.nlevels != 2:
        raise T3V2ProducerError("features require a (date, symbol) MultiIndex")
    if tuple(features.index.names) != ("date", "symbol"):
        raise T3V2ProducerError("feature index names must be date/symbol")
    if tuple(features.columns) != EXPECTED_FEATURES:
        raise T3V2ProducerError("feature order differs from frozen policy")
    frame = features.copy()
    dates = pd.to_datetime(frame.index.get_level_values("date"), utc=True)
    symbols = frame.index.get_level_values("symbol").astype(str)
    frame.index = pd.MultiIndex.from_arrays([dates, symbols], names=["date", "symbol"])
    if frame.index.has_duplicates:
        raise T3V2ProducerError("duplicate feature decision key")
    return frame.sort_index()


def _normalize_market(panel: pd.DataFrame) -> pd.DataFrame:
    required = {"open", "high", "low", "close"}
    if not isinstance(panel.index, pd.MultiIndex) or required - set(panel.columns):
        raise T3V2ProducerError("market panel requires OHLC and date/symbol index")
    market = panel.loc[:, ["open", "high", "low", "close"]].copy()
    dates = pd.to_datetime(market.index.get_level_values("date"), utc=True)
    symbols = market.index.get_level_values("symbol").astype(str)
    market.index = pd.MultiIndex.from_arrays([dates, symbols], names=["date", "symbol"])
    if market.index.has_duplicates:
        raise T3V2ProducerError("duplicate market key")
    return market.sort_index()


def produce_offered_scores(
    policy: CompositePolicy,
    features: pd.DataFrame,
    market_panel: pd.DataFrame,
    *,
    membership: Mapping[int, Sequence[str]],
    decision_start: str,
    decision_end: str,
    feature_sha256: str,
    source_sha256: str,
    universe_sha256: str,
    calendar_sha256: str,
) -> pd.DataFrame:
    """Score each causal decision row and emit only threshold-passing offers."""
    validate_producer_source()
    for label, digest in (
        ("feature_sha256", feature_sha256),
        ("source_sha256", source_sha256),
        ("universe_sha256", universe_sha256),
        ("calendar_sha256", calendar_sha256),
    ):
        _require_sha256(digest, label)
    feature_frame = _normalize_features(features)
    market = _normalize_market(market_panel)
    start = pd.Timestamp(decision_start, tz="UTC")
    end = pd.Timestamp(decision_end, tz="UTC")
    dates = feature_frame.index.get_level_values("date")
    feature_frame = feature_frame[(dates >= start) & (dates <= end)]
    if feature_frame.empty:
        raise T3V2ProducerError("decision window has no feature rows")
    scores = policy.score(feature_frame)
    passing = policy.offered(scores)
    members = {int(year): set(map(str, symbols)) for year, symbols in membership.items()}
    rows: list[dict[str, Any]] = []
    market_by_symbol = {
        symbol: chunk.droplevel("symbol").sort_index()
        for symbol, chunk in market.groupby(level="symbol", sort=True)
    }
    for (decision_time, symbol), score, threshold_pass in zip(
        feature_frame.index, scores, passing
    ):
        if not threshold_pass:
            continue
        symbol = str(symbol)
        symbol_market = market_by_symbol.get(symbol)
        if symbol_market is None or decision_time not in symbol_market.index:
            raise T3V2ProducerError(f"missing decision bar: {decision_time}/{symbol}")
        future = symbol_market.index[symbol_market.index > decision_time]
        future = [
            timestamp for timestamp in future
            if pd.notna(symbol_market.at[timestamp, "close"])
            and float(symbol_market.at[timestamp, "close"]) > 0
        ]
        if not future:
            raise T3V2ProducerError(f"missing execution bar: {decision_time}/{symbol}")
        execution_time = pd.Timestamp(future[0])
        in_membership = symbol in members.get(execution_time.year, set())
        if not in_membership:
            continue
        rows.append({
            "decision_time": decision_time,
            "execution_time": execution_time,
            "symbol": symbol,
            "score": float(score),
            "threshold_pass": True,
            "membership": True,
            "tradeable": True,
            "feature_sha256": feature_sha256,
            "source_sha256": source_sha256,
            "universe_sha256": universe_sha256,
            "calendar_sha256": calendar_sha256,
        })
    frame = pd.DataFrame(rows, columns=ROW_COLUMNS)
    if frame.empty:
        return frame
    return frame.sort_values(
        ["decision_time", "score", "symbol"],
        ascending=[True, False, True], kind="mergesort",
    ).reset_index(drop=True)


def validate_offered_scores(frame: pd.DataFrame) -> None:
    if not isinstance(frame, pd.DataFrame) or tuple(frame.columns) != ROW_COLUMNS:
        raise T3V2ProducerError("offered payload columns mismatch")
    if frame.duplicated(["decision_time", "symbol"]).any():
        raise T3V2ProducerError("duplicate offered decision key")
    scores = pd.to_numeric(frame["score"], errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(scores).all():
        raise T3V2ProducerError("offered score must be finite")
    decision = pd.to_datetime(frame["decision_time"], utc=True)
    execution = pd.to_datetime(frame["execution_time"], utc=True)
    if not (execution > decision).all():
        raise T3V2ProducerError("execution_time must be after decision_time")
    if not frame["threshold_pass"].eq(True).all():  # noqa: E712
        raise T3V2ProducerError("payload contains a non-offered row")


def judge_offered_frame(frame: pd.DataFrame) -> pd.DataFrame:
    validate_offered_scores(frame)
    return frame.loc[:, ["decision_time", "symbol", "score"]].copy()


def build_payload_manifest(
    frame: pd.DataFrame,
    *,
    candidate_sha256: str,
    producer_commit: str,
) -> dict[str, Any]:
    validate_offered_scores(frame)
    _require_sha256(candidate_sha256, "candidate_sha256")
    if len(producer_commit) != 40 or any(
        char not in "0123456789abcdef" for char in producer_commit
    ):
        raise T3V2ProducerError("producer_commit must be a full git SHA")
    manifest: dict[str, Any] = {
        "schema": PAYLOAD_SCHEMA,
        "candidate_sha256": candidate_sha256,
        "producer_commit": producer_commit,
        "row_count": len(frame),
        "columns": list(ROW_COLUMNS),
        "rows_sha256": payload_sha256(frame),
        "outcome_fields_present": False,
    }
    manifest["sha256"] = canonical_sha256(manifest)
    return manifest


__all__ = [
    "FORBIDDEN_IDENTIFIERS", "PAYLOAD_SCHEMA", "ROW_COLUMNS",
    "T3V2ProducerError", "build_payload_manifest", "canonical_rows",
    "derive_membership", "judge_offered_frame", "payload_sha256",
    "produce_offered_scores", "validate_offered_scores",
    "validate_producer_source",
]
