"""Closed consumer contract for the prospective T3-v2 portfolio judge.

This module validates transport metadata only.  It deliberately does not
compute outcomes, a null distribution, metrics, or an FDR decision; those
remain the responsibility of the sealed ``invest_lab`` judge.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping


REQUEST_SCHEMA = "invest_ml.external_portfolio_judge_request/v1"
RESPONSE_SCHEMA = "invest_ml.external_portfolio_judge_response/v1"
OFFERED_PAYLOAD_SCHEMA = "invest_ml.t3_v2_offered_scores/v1"
MARKET_DATA_SCHEMA = "invest_lab.external_portfolio_market_data/v1"
JUDGE_SCHEMA = "invest_lab.external_portfolio_judge/v1"
JUDGE_API = "adjudicate_external_portfolio"
PINNED_JUDGE_COMMIT = "28b0905bfc165cf9f0637123d982192e047d6d61"
NULL_METHOD = "within_day_rank_preserving_portfolio_replay/v1"
STATISTIC = "net_total_return"

PORTFOLIO_POLICY: dict[str, Any] = {
    "direction": "long",
    "slots": 10,
    "initial_equity": 1.0,
    "event_order": "exit_mark_entry",
    "mark_to_market": "daily_close",
    "tie_break": ["score_desc", "symbol_asc"],
    "position_uniqueness": "one_per_symbol",
    "sizing": "min(equity_div_10,cash)",
    "entry": "next_tradeable_bar_close",
    "horizon_bars": 20,
    "take_profit": 0.10,
    "stop_loss": 0.05,
    "same_bar_resolution": "stop_first",
    "exit_settlement": "first_passage_bar_close",
    "round_trip_fee": 0.005,
    "missing_mark_price": "carry_entry_price",
    "missing_exit_price": "flat_exit_at_entry_price",
    "incomplete_tail": "do_not_open",
}

# Judge v2 is a separate executable identity.  The unsuffixed v1 constants
# above remain frozen because committed terminal evidence imports them.
V2_REQUEST_SCHEMA = "invest_ml.external_portfolio_judge_request/v2"
V2_RESPONSE_SCHEMA = "invest_ml.external_portfolio_judge_response/v2"
V2_OFFERED_PAYLOAD_SCHEMA = "invest_ml.t3_v2_offered_scores/v2"
V2_MARKET_DATA_SCHEMA = "invest_lab.external_portfolio_market_data/v2"
V2_JUDGE_SCHEMA = "invest_lab.external_portfolio_judge/v2"
V2_JUDGE_API = "adjudicate_external_portfolio_v2"
V2_PINNED_JUDGE_COMMIT = "e7daef9c08901e851b32c80fd87c98b356713c9d"
V2_NULL_METHOD = "within_day_rank_preserving_portfolio_replay/v2"
BASE_RESEARCH_LINEAGE = "trial29::prospective-t3-v2"
V2_PORTFOLIO_POLICY: dict[str, Any] = {
    **PORTFOLIO_POLICY,
    "arithmetic_identity": "legacy_byte_order/v1",
}


class PortfolioContractError(RuntimeError):
    """The external portfolio request or response violates the sealed schema."""


def canonical_sha256(value: Mapping[str, Any]) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _exact_keys(value: Any, expected: set[str], label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise PortfolioContractError(f"{label} must be an object")
    actual = set(value)
    if actual != expected:
        raise PortfolioContractError(
            f"{label} keys mismatch: missing={sorted(expected - actual)} "
            f"undeclared={sorted(actual - expected)}"
        )
    return value


def _sha256(value: Any, label: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise PortfolioContractError(f"{label} must be a lowercase SHA-256")
    return value


def _commit(value: Any, label: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 40
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise PortfolioContractError(f"{label} must be a full git commit SHA")
    return value


def _finite(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PortfolioContractError(f"{label} must be numeric")
    number = float(value)
    if not math.isfinite(number):
        raise PortfolioContractError(f"{label} must be finite")
    return number


def validate_request(request: Mapping[str, Any]) -> None:
    root = _exact_keys(
        request,
        {
            "schema",
            "candidate_seal_sha256",
            "offered_payload",
            "market_data",
            "portfolio_policy",
            "null",
            "judge",
        },
        "request",
    )
    if root["schema"] != REQUEST_SCHEMA:
        raise PortfolioContractError("request schema mismatch")
    _sha256(root["candidate_seal_sha256"], "candidate_seal_sha256")

    offered = _exact_keys(
        root["offered_payload"], {"schema", "sha256", "row_count"}, "offered_payload"
    )
    if offered["schema"] != OFFERED_PAYLOAD_SCHEMA:
        raise PortfolioContractError("offered payload schema mismatch")
    _sha256(offered["sha256"], "offered_payload.sha256")
    if isinstance(offered["row_count"], bool) or not isinstance(offered["row_count"], int):
        raise PortfolioContractError("offered_payload.row_count must be an integer")
    if offered["row_count"] < 0:
        raise PortfolioContractError("offered_payload.row_count must be non-negative")

    market = _exact_keys(
        root["market_data"],
        {"schema", "sha256", "source_fingerprint", "universe_fingerprint"},
        "market_data",
    )
    if market["schema"] != MARKET_DATA_SCHEMA:
        raise PortfolioContractError("market data schema mismatch")
    for key in ("sha256", "source_fingerprint", "universe_fingerprint"):
        _sha256(market[key], f"market_data.{key}")

    if root["portfolio_policy"] != PORTFOLIO_POLICY:
        raise PortfolioContractError("portfolio policy differs from Trial 29")

    null = _exact_keys(
        root["null"], {"method", "B", "seed", "alternative", "statistic"}, "null"
    )
    if null != {
        "method": NULL_METHOD,
        "B": 10_000,
        "seed": null.get("seed"),
        "alternative": "greater",
        "statistic": STATISTIC,
    }:
        raise PortfolioContractError("null contract mismatch")
    if isinstance(null["seed"], bool) or not isinstance(null["seed"], int):
        raise PortfolioContractError("null.seed must be an integer")

    judge = _exact_keys(
        root["judge"], {"api", "schema_version", "commit"}, "judge"
    )
    if judge["api"] != JUDGE_API or judge["schema_version"] != JUDGE_SCHEMA:
        raise PortfolioContractError("judge identity mismatch")
    _commit(judge["commit"], "judge.commit")
    if judge["commit"] != PINNED_JUDGE_COMMIT:
        raise PortfolioContractError("judge commit differs from the pinned T3-v2 judge")


def validate_v2_request(request: Mapping[str, Any]) -> None:
    """Validate the closed byte-stable judge v2 request contract."""
    root = _exact_keys(
        request,
        {
            "schema", "candidate_seal_sha256", "offered_payload", "market_data",
            "portfolio_policy", "null", "judge",
        },
        "request",
    )
    if root["schema"] != V2_REQUEST_SCHEMA:
        raise PortfolioContractError("v2 request schema mismatch")
    _sha256(root["candidate_seal_sha256"], "candidate_seal_sha256")
    offered = _exact_keys(
        root["offered_payload"], {"schema", "sha256", "row_count"},
        "offered_payload",
    )
    if offered["schema"] != V2_OFFERED_PAYLOAD_SCHEMA:
        raise PortfolioContractError("v2 offered payload schema mismatch")
    _sha256(offered["sha256"], "offered_payload.sha256")
    if (
        isinstance(offered["row_count"], bool)
        or not isinstance(offered["row_count"], int)
        or offered["row_count"] < 0
    ):
        raise PortfolioContractError("offered_payload.row_count must be non-negative")
    market = _exact_keys(
        root["market_data"],
        {"schema", "sha256", "source_fingerprint", "universe_fingerprint"},
        "market_data",
    )
    if market["schema"] != V2_MARKET_DATA_SCHEMA:
        raise PortfolioContractError("v2 market data schema mismatch")
    for key in ("sha256", "source_fingerprint", "universe_fingerprint"):
        _sha256(market[key], f"market_data.{key}")
    if root["portfolio_policy"] != V2_PORTFOLIO_POLICY:
        raise PortfolioContractError("v2 portfolio policy differs from Trial 29")
    null = _exact_keys(
        root["null"], {"method", "B", "seed", "alternative", "statistic"},
        "null",
    )
    if (
        null["method"] != V2_NULL_METHOD
        or null["B"] != 10_000
        or null["alternative"] != "greater"
        or null["statistic"] != STATISTIC
        or isinstance(null["seed"], bool)
        or not isinstance(null["seed"], int)
    ):
        raise PortfolioContractError("v2 null contract mismatch")
    judge = _exact_keys(
        root["judge"], {"api", "schema_version", "commit"}, "judge"
    )
    if (
        judge["api"] != V2_JUDGE_API
        or judge["schema_version"] != V2_JUDGE_SCHEMA
        or judge["commit"] != V2_PINNED_JUDGE_COMMIT
    ):
        raise PortfolioContractError("v2 judge identity mismatch")


def basic_strategy_gates(metrics: Mapping[str, Any]) -> dict[str, bool]:
    """Evaluate the four economic conditions from unrounded finite values."""
    values = _exact_keys(
        metrics,
        {"win_rate", "expectancy", "net_total_return", "max_drawdown_magnitude"},
        "raw_metrics",
    )
    numbers = {key: _finite(value, f"raw_metrics.{key}") for key, value in values.items()}
    return {
        "win_rate": numbers["win_rate"] > 0.40,
        "expectancy": numbers["expectancy"] > 0.0,
        "net_total_return": numbers["net_total_return"] > 0.20,
        "max_drawdown_magnitude": numbers["max_drawdown_magnitude"] < 0.30,
    }


def validate_v2_raw_result(
    result: Mapping[str, Any], request: Mapping[str, Any]
) -> dict[str, bool]:
    """Validate the complete, bookable judge-v2 result without importing invest_lab."""
    validate_v2_request(request)
    root = _exact_keys(
        result,
        {
            "schema", "status", "request_sha256", "judge", "execution",
            "input_hashes", "observed", "null", "statistics", "economic",
            "evidence", "result_sha256",
        },
        "v2 raw result",
    )
    if root["schema"] != V2_JUDGE_SCHEMA or root["status"] != "unbooked":
        raise PortfolioContractError("v2 raw result identity mismatch")
    if root["request_sha256"] != canonical_sha256(request):
        raise PortfolioContractError("v2 raw result does not bind the request")
    judge = _exact_keys(
        root["judge"],
        {"api", "schema_version", "commit", "runtime_dependencies"},
        "v2 raw result judge",
    )
    if {
        "api": judge["api"],
        "schema_version": judge["schema_version"],
        "commit": judge["commit"],
    } != request["judge"]:
        raise PortfolioContractError("v2 raw result judge differs from request")
    dependencies = _exact_keys(
        judge["runtime_dependencies"], {"python", "numpy", "pandas"},
        "v2 runtime dependencies",
    )
    if not all(isinstance(value, str) and value for value in dependencies.values()):
        raise PortfolioContractError("v2 runtime dependency values are invalid")
    if root["execution"] != {"diagnostic_only": False, "fdr_eligible": True}:
        raise PortfolioContractError("v2 raw result is not formally bookable")

    inputs = _exact_keys(
        root["input_hashes"],
        {"candidate_seal_sha256", "offered_payload_sha256", "market_data_sha256"},
        "v2 input hashes",
    )
    expected_inputs = {
        "candidate_seal_sha256": request["candidate_seal_sha256"],
        "offered_payload_sha256": request["offered_payload"]["sha256"],
        "market_data_sha256": request["market_data"]["sha256"],
    }
    if dict(inputs) != expected_inputs:
        raise PortfolioContractError("v2 raw result input hashes differ from request")

    observed = _exact_keys(
        root["observed"],
        {"trade_count", "trade_ledger_sha256", "daily_equity_sha256", "raw_metrics", "diagnostics"},
        "v2 observed",
    )
    if (
        isinstance(observed["trade_count"], bool)
        or not isinstance(observed["trade_count"], int)
        or observed["trade_count"] < 0
    ):
        raise PortfolioContractError("v2 observed trade_count is invalid")
    _sha256(observed["trade_ledger_sha256"], "trade_ledger_sha256")
    _sha256(observed["daily_equity_sha256"], "daily_equity_sha256")
    gates = basic_strategy_gates(observed["raw_metrics"])
    if not isinstance(observed["diagnostics"], Mapping):
        raise PortfolioContractError("v2 observed diagnostics must be an object")

    null = _exact_keys(
        root["null"],
        {
            "method", "B", "requested_B", "seed", "alternative", "statistic",
            "iterations_sha256", "mean", "std",
        },
        "v2 result null",
    )
    if any(null[key] != request["null"][key] for key in (
        "method", "B", "seed", "alternative", "statistic"
    )) or null["requested_B"] != request["null"]["B"]:
        raise PortfolioContractError("v2 raw result null differs from request")
    _sha256(null["iterations_sha256"], "iterations_sha256")
    _finite(null["mean"], "null.mean")
    std = _finite(null["std"], "null.std")
    if std < 0:
        raise PortfolioContractError("null.std must be non-negative")

    statistics = _exact_keys(root["statistics"], {"p_value"}, "v2 statistics")
    p_value = _finite(statistics["p_value"], "statistics.p_value")
    if not 0.0 <= p_value <= 1.0:
        raise PortfolioContractError("statistics.p_value must be in [0, 1]")
    economic = _exact_keys(
        root["economic"], {"basic_strategy_success"}, "v2 economic"
    )
    if economic["basic_strategy_success"] is not all(gates.values()):
        raise PortfolioContractError("v2 economic verdict differs from raw metrics")

    evidence = _exact_keys(
        root["evidence"], {"trade_ledger", "daily_equity", "null_iterations"},
        "v2 evidence",
    )
    if canonical_sha256(evidence["trade_ledger"]) != observed["trade_ledger_sha256"]:
        raise PortfolioContractError("trade ledger evidence hash mismatch")
    if canonical_sha256(evidence["daily_equity"]) != observed["daily_equity_sha256"]:
        raise PortfolioContractError("daily equity evidence hash mismatch")
    if canonical_sha256(evidence["null_iterations"]) != null["iterations_sha256"]:
        raise PortfolioContractError("null iteration evidence hash mismatch")
    if len(evidence["null_iterations"]) != request["null"]["B"]:
        raise PortfolioContractError("null iteration evidence count mismatch")

    unsigned = dict(root)
    digest = unsigned.pop("result_sha256")
    _sha256(digest, "result_sha256")
    if digest != canonical_sha256(unsigned):
        raise PortfolioContractError("v2 raw result SHA-256 mismatch")
    return gates


def validate_v2_booking_response(
    response: Mapping[str, Any],
    result: Mapping[str, Any],
    request: Mapping[str, Any],
) -> None:
    """Validate the registry response while keeping economic and FDR facts separate."""
    gates = validate_v2_raw_result(result, request)
    root = _exact_keys(
        response,
        {"schema", "request_sha256", "judge", "execution", "observed", "null", "statistics", "formal"},
        "v2 booking response",
    )
    if root["schema"] != V2_RESPONSE_SCHEMA:
        raise PortfolioContractError("v2 booking response schema mismatch")
    for key in ("request_sha256", "judge", "execution", "statistics"):
        if root[key] != result[key]:
            raise PortfolioContractError(f"booking response differs from raw result at {key}")
    expected_observed = {
        key: result["observed"][key]
        for key in ("trade_count", "trade_ledger_sha256", "daily_equity_sha256", "raw_metrics")
    }
    if root["observed"] != expected_observed:
        raise PortfolioContractError("booking response observed evidence mismatch")
    expected_null = {
        key: result["null"][key]
        for key in ("method", "B", "seed", "alternative", "statistic", "iterations_sha256")
    }
    if root["null"] != expected_null:
        raise PortfolioContractError("booking response null evidence mismatch")
    formal = _exact_keys(
        root["formal"],
        {"basic_strategy_success", "online_fdr", "booking_status", "promotion"},
        "v2 formal verdict",
    )
    basic = all(gates.values())
    if formal["basic_strategy_success"] is not basic:
        raise PortfolioContractError("booking basic verdict differs from raw metrics")
    if formal["online_fdr"] not in {"pass", "fail"}:
        raise PortfolioContractError("booking online_fdr is invalid")
    expected_status = f"booked_{formal['online_fdr']}"
    if formal["booking_status"] != expected_status:
        raise PortfolioContractError("booking status differs from online_fdr")
    if formal["promotion"] is not (basic and formal["online_fdr"] == "pass"):
        raise PortfolioContractError("booking promotion improperly combines verdicts")


def validate_response(
    response: Mapping[str, Any], request: Mapping[str, Any], *, allow_diagnostic: bool = False
) -> None:
    validate_request(request)
    root = _exact_keys(
        response,
        {
            "schema",
            "request_sha256",
            "judge",
            "execution",
            "observed",
            "null",
            "statistics",
            "formal",
        },
        "response",
    )
    if root["schema"] != RESPONSE_SCHEMA:
        raise PortfolioContractError("response schema mismatch")
    if root["request_sha256"] != canonical_sha256(request):
        raise PortfolioContractError("response does not bind the request")
    if root["judge"] != request["judge"]:
        raise PortfolioContractError("response judge identity differs from request")

    execution = _exact_keys(
        root["execution"], {"diagnostic_only", "fdr_eligible"}, "execution"
    )
    if not all(isinstance(execution[key], bool) for key in execution):
        raise PortfolioContractError("execution flags must be booleans")
    if execution["diagnostic_only"] and execution["fdr_eligible"]:
        raise PortfolioContractError("diagnostic result cannot be FDR eligible")
    if not allow_diagnostic and execution != {
        "diagnostic_only": False,
        "fdr_eligible": True,
    }:
        raise PortfolioContractError("formal response must be non-diagnostic and FDR eligible")

    observed = _exact_keys(
        root["observed"],
        {"trade_count", "trade_ledger_sha256", "daily_equity_sha256", "raw_metrics"},
        "observed",
    )
    if (
        isinstance(observed["trade_count"], bool)
        or not isinstance(observed["trade_count"], int)
        or observed["trade_count"] < 0
    ):
        raise PortfolioContractError("observed.trade_count must be non-negative")
    _sha256(observed["trade_ledger_sha256"], "observed.trade_ledger_sha256")
    _sha256(observed["daily_equity_sha256"], "observed.daily_equity_sha256")
    metrics = _exact_keys(
        observed["raw_metrics"],
        {"win_rate", "expectancy", "net_total_return", "max_drawdown_magnitude"},
        "observed.raw_metrics",
    )
    numbers = {key: _finite(value, f"raw_metrics.{key}") for key, value in metrics.items()}

    null = _exact_keys(
        root["null"],
        {"method", "B", "seed", "alternative", "statistic", "iterations_sha256"},
        "response.null",
    )
    expected_null = dict(request["null"])
    for key, value in expected_null.items():
        if null[key] != value:
            raise PortfolioContractError(f"response null differs at {key}")
    _sha256(null["iterations_sha256"], "null.iterations_sha256")

    statistics = _exact_keys(root["statistics"], {"p_value"}, "statistics")
    p_value = _finite(statistics["p_value"], "statistics.p_value")
    if not 0.0 <= p_value <= 1.0:
        raise PortfolioContractError("statistics.p_value must be in [0, 1]")

    formal = _exact_keys(
        root["formal"],
        {"basic_strategy_success", "online_fdr", "booking_status", "promotion"},
        "formal",
    )
    if not isinstance(formal["basic_strategy_success"], bool) or not isinstance(
        formal["promotion"], bool
    ):
        raise PortfolioContractError("formal success/promotion flags must be booleans")
    expected_success = (
        numbers["win_rate"] > 0.40
        and numbers["expectancy"] > 0.0
        and numbers["net_total_return"] > 0.20
        and numbers["max_drawdown_magnitude"] < 0.30
    )
    if formal["basic_strategy_success"] is not expected_success:
        raise PortfolioContractError("basic strategy success does not match raw metrics")
    if formal["online_fdr"] not in {"pass", "fail"}:
        raise PortfolioContractError("online_fdr must be pass or fail")
    expected_booking = "booked_pass" if formal["online_fdr"] == "pass" else "booked_fail"
    if formal["booking_status"] != expected_booking:
        raise PortfolioContractError("booking status differs from the formal FDR verdict")
    expected_promotion = expected_success and formal["online_fdr"] == "pass"
    if formal["promotion"] is not expected_promotion:
        raise PortfolioContractError("promotion improperly mixes economic and FDR verdicts")


__all__ = [
    "BASE_RESEARCH_LINEAGE",
    "JUDGE_API",
    "JUDGE_SCHEMA",
    "MARKET_DATA_SCHEMA",
    "NULL_METHOD",
    "OFFERED_PAYLOAD_SCHEMA",
    "PORTFOLIO_POLICY",
    "PINNED_JUDGE_COMMIT",
    "PortfolioContractError",
    "REQUEST_SCHEMA",
    "RESPONSE_SCHEMA",
    "STATISTIC",
    "basic_strategy_gates",
    "canonical_sha256",
    "validate_request",
    "validate_response",
    "validate_v2_booking_response",
    "validate_v2_raw_result",
    "validate_v2_request",
    "V2_JUDGE_API",
    "V2_JUDGE_SCHEMA",
    "V2_MARKET_DATA_SCHEMA",
    "V2_NULL_METHOD",
    "V2_OFFERED_PAYLOAD_SCHEMA",
    "V2_PINNED_JUDGE_COMMIT",
    "V2_PORTFOLIO_POLICY",
    "V2_REQUEST_SCHEMA",
    "V2_RESPONSE_SCHEMA",
]
