"""The T3-v2 consumer accepts only the sealed portfolio-judge contract."""

from __future__ import annotations

import copy

import pytest

from invest_ml.adjudicate import portfolio_contract as contract


SHA = "a" * 64
COMMIT = contract.PINNED_JUDGE_COMMIT


def _request() -> dict:
    return {
        "schema": contract.REQUEST_SCHEMA,
        "candidate_seal_sha256": SHA,
        "offered_payload": {
            "schema": contract.OFFERED_PAYLOAD_SCHEMA,
            "sha256": SHA,
            "row_count": 12,
        },
        "market_data": {
            "schema": contract.MARKET_DATA_SCHEMA,
            "sha256": SHA,
            "source_fingerprint": SHA,
            "universe_fingerprint": SHA,
        },
        "portfolio_policy": copy.deepcopy(contract.PORTFOLIO_POLICY),
        "null": {
            "method": contract.NULL_METHOD,
            "B": 10_000,
            "seed": 29,
            "alternative": "greater",
            "statistic": contract.STATISTIC,
        },
        "judge": {
            "api": contract.JUDGE_API,
            "schema_version": contract.JUDGE_SCHEMA,
            "commit": COMMIT,
        },
    }


def _response(request: dict) -> dict:
    return {
        "schema": contract.RESPONSE_SCHEMA,
        "request_sha256": contract.canonical_sha256(request),
        "judge": copy.deepcopy(request["judge"]),
        "execution": {"diagnostic_only": False, "fdr_eligible": True},
        "observed": {
            "trade_count": 212,
            "trade_ledger_sha256": SHA,
            "daily_equity_sha256": SHA,
            "raw_metrics": {
                "win_rate": 0.41,
                "expectancy": 0.01,
                "net_total_return": 0.21,
                "max_drawdown_magnitude": 0.29,
            },
        },
        "null": {**request["null"], "iterations_sha256": SHA},
        "statistics": {"p_value": 0.01},
        "formal": {
            "basic_strategy_success": True,
            "online_fdr": "pass",
            "booking_status": "booked_pass",
            "promotion": True,
        },
    }


def test_closed_request_and_response_accept_the_sealed_contract() -> None:
    request = _request()
    contract.validate_request(request)
    contract.validate_response(_response(request), request)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("slots", 11),
        ("entry", "same_bar_close"),
        ("same_bar_resolution", "target_first"),
        ("round_trip_fee", 0.0),
        ("incomplete_tail", "drop_after_scoring"),
    ],
)
def test_request_rejects_any_portfolio_policy_drift(field: str, value: object) -> None:
    request = _request()
    request["portfolio_policy"][field] = value
    with pytest.raises(contract.PortfolioContractError, match="policy differs"):
        contract.validate_request(request)


def test_request_rejects_undeclared_fields_and_independent_event_null() -> None:
    request = _request()
    request["unexpected"] = True
    with pytest.raises(contract.PortfolioContractError, match="undeclared"):
        contract.validate_request(request)

    request = _request()
    request["null"]["method"] = "matched_n_independent_events/v1"
    with pytest.raises(contract.PortfolioContractError, match="null contract"):
        contract.validate_request(request)


def test_diagnostic_result_can_never_be_fdr_eligible() -> None:
    request = _request()
    response = _response(request)
    response["execution"] = {"diagnostic_only": True, "fdr_eligible": True}
    with pytest.raises(contract.PortfolioContractError, match="cannot be FDR eligible"):
        contract.validate_response(response, request, allow_diagnostic=True)


def test_economic_success_is_derived_from_raw_values_not_fdr() -> None:
    request = _request()
    response = _response(request)
    response["observed"]["raw_metrics"]["win_rate"] = 0.40
    response["formal"]["basic_strategy_success"] = False
    response["formal"]["promotion"] = False
    contract.validate_response(response, request)

    response["formal"]["basic_strategy_success"] = True
    with pytest.raises(contract.PortfolioContractError, match="does not match raw metrics"):
        contract.validate_response(response, request)


def test_formal_fdr_and_economic_axes_remain_separate() -> None:
    request = _request()
    response = _response(request)
    response["formal"].update(
        {"online_fdr": "fail", "booking_status": "booked_fail", "promotion": False}
    )
    contract.validate_response(response, request)
    assert response["formal"]["basic_strategy_success"] is True


def test_response_must_bind_request_judge_and_null() -> None:
    request = _request()
    response = _response(request)
    response["judge"]["commit"] = "c" * 40
    with pytest.raises(contract.PortfolioContractError, match="judge identity"):
        contract.validate_response(response, request)

    response = _response(request)
    response["null"]["B"] = 100
    with pytest.raises(contract.PortfolioContractError, match="response null differs"):
        contract.validate_response(response, request)


def test_request_rejects_a_different_well_formed_judge_commit() -> None:
    request = _request()
    request["judge"]["commit"] = "b" * 40
    with pytest.raises(contract.PortfolioContractError, match="pinned T3-v2 judge"):
        contract.validate_request(request)
