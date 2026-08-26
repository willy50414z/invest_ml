"""Executable T1 coverage gate rules."""

from __future__ import annotations

from invest_ml.train import coverage_gate as gate


WINDOW = ("2021-01-01", "2022-12-31")


def _daily_row(
    source: str,
    *,
    symbol: str = "1111",
    coverage_rate: float | None = 1.0,
    missing_bars_in_span: int | None = 0,
    status: str | None = None,
) -> dict:
    row = {
        "symbol": symbol,
        "source": source,
        "source_kind": "daily",
        "present": True,
        "coverage_rate": coverage_rate,
        "missing_bars_in_span": missing_bars_in_span,
    }
    if status is not None:
        row["coverage_status"] = status
    return row


def _pit_row(source: str, *, symbol: str = "1111", events: int = 1) -> dict:
    return {
        "symbol": symbol,
        "source": source,
        "source_kind": "pit",
        "present": events > 0,
        "rows": events,
        "pit_event_count": events,
    }


def test_late_start_but_span_complete_source_passes() -> None:
    row = _daily_row("broker", coverage_rate=0.069, missing_bars_in_span=0)

    result = gate.evaluate_coverage_row(row)

    assert result["ok"] is True
    assert result["coverage_status"] == "in_span_complete"


def test_in_span_hole_source_fails_with_symbol_detail() -> None:
    rows = [
        _daily_row("price", missing_bars_in_span=0),
        _daily_row("lending", symbol="1219", coverage_rate=0.73, missing_bars_in_span=1770),
    ]

    result = gate.evaluate_coverage_table(rows, window=WINDOW)

    assert result["ok"] is False
    assert result["violations"] == [
        {
            "symbol": "1219",
            "source": "lending",
            "gate": True,
            "ok": False,
            "reason": "in_span_missing_bars",
            "coverage_status": "in_span_missing",
            "missing_bars_in_span": 1770,
            "max_missing_bars_in_span": 0,
        }
    ]


def test_broker_299_of_300_hard_fails_with_missing_symbol() -> None:
    members = [f"{i:04d}" for i in range(300)]
    available = members[:-1]

    result = gate.evaluate_broker_hard_gate(members, available)

    assert result["ok"] is False
    assert result["required"] == 300
    assert result["available"] == 299
    assert result["missing_symbols"] == ["0299"]
    assert "0299" in result["message"]


def test_event_and_pit_sources_skip_daily_rate_gate() -> None:
    rows = [
        {
            "symbol": "1111",
            "source": "short_suspension",
            "source_kind": "event",
            "present": True,
            "rows": 1,
            "first": "2021-01-04",
            "last": "2021-01-04",
            "coverage_rate": 0.004,
            "missing_bars_in_span": None,
        },
        _pit_row("dividends", events=0),
    ]

    result = gate.evaluate_coverage_table(rows, window=WINDOW)

    assert result["ok"] is True
    assert result["violations"] == []
    assert result["event_status_by_symbol"]["1111"]["short_suspension"] == "present"


def test_unwired_daily_source_is_unknown_not_guessed() -> None:
    row = _daily_row(
        "lending",
        coverage_rate=None,
        missing_bars_in_span=None,
        status=gate.UNKNOWN_DAILY_COVERAGE_STATUS,
    )

    result = gate.evaluate_coverage_row(row)

    assert result["ok"] is False
    assert result["reason"] == "unknown_in_span_coverage"
    assert result["coverage_status"] == gate.UNKNOWN_DAILY_COVERAGE_STATUS


def test_threshold_table_is_data_not_prose() -> None:
    assert gate.DAILY_CONTINUOUS_SOURCES == (
        "price",
        "chip",
        "holding",
        "lending",
        "broker",
    )
    assert gate.EVENT_SOURCES == ("short_suspension",)
    assert gate.PIT_SOURCES == (
        "revenue",
        "financial_statements",
        "financial_ratios",
        "dividends",
    )
    assert gate.PIT_MIN_LISTING_AGE_DAYS == {
        "financial_statements": 500,
        "financial_ratios": 500,
    }
    assert all(
        rule["max_missing_bars_in_span"] == 0
        for rule in gate.DAILY_IN_SPAN_MISSING_LIMITS.values()
    )


def test_event_missing_entry_is_informational_not_fail() -> None:
    row = {
        "symbol": "1111",
        "source": "short_suspension",
        "present": False,
        "first": None,
        "last": None,
    }

    result = gate.evaluate_event_row(row, window=WINDOW)

    assert result["gate"] is False
    assert result["ok"] is None
    assert result["event_status"] == gate.EVENT_STATUS_NO_SOURCE_FILE


def test_event_present_with_zero_rows_is_informational_pass() -> None:
    row = {
        "symbol": "1111",
        "source": "short_suspension",
        "present": True,
        "rows": 0,
        "first": None,
        "last": None,
    }

    result = gate.evaluate_event_row(row, window=WINDOW)

    assert result["gate"] is False
    assert result["ok"] is None
    assert result["event_status"] == gate.EVENT_STATUS_PRESENT


def test_event_window_bounds_violation_is_flagged_defensively() -> None:
    row = {
        "symbol": "1111",
        "source": "short_suspension",
        "present": True,
        "rows": 1,
        "first": "2023-01-02",
        "last": "2023-01-02",
    }

    result = gate.evaluate_event_row(row, window=WINDOW)

    assert result["event_status"] == gate.EVENT_STATUS_WINDOW_BOUNDS_VIOLATION


def test_pit_zero_events_after_listing_age_floor_fails() -> None:
    rows = [
        {"symbol": "1111", "source": "price", "first": "2021-01-01"},
        _pit_row("financial_statements", events=0),
    ]

    result = gate.evaluate_pit_financial_density(rows, window=WINDOW)

    assert result["ok"] is False
    assert result["violations"][0]["symbol"] == "1111"
    assert result["violations"][0]["source"] == "financial_statements"
    assert result["violations"][0]["pit_status"] == (
        gate.PIT_STATUS_ZERO_EVENTS_AFTER_LISTING_AGE_FLOOR
    )


def test_pit_zero_events_within_listing_age_floor_does_not_fail() -> None:
    rows = [
        {"symbol": "1111", "source": "price", "first": "2022-12-01"},
        _pit_row("financial_statements", events=0),
    ]

    result = gate.evaluate_pit_financial_density(rows, window=WINDOW)

    assert result["ok"] is True
    assert result["row_results"][0]["pit_status"] == (
        gate.PIT_STATUS_LISTING_AGE_BELOW_FLOOR
    )


def test_pit_density_unknown_listing_age_fails_closed() -> None:
    rows = [
        {"symbol": "1111", "source": "price", "first": "2021-01-01"},
        _pit_row("financial_statements", symbol="1111", events=1),
        _pit_row("financial_statements", symbol="2222", events=0),
    ]

    result = gate.evaluate_pit_financial_density(rows, window=WINDOW)

    assert result["ok"] is False
    assert result["row_results"][-1]["symbol"] == "2222"
    assert result["row_results"][-1]["pit_status"] == gate.PIT_STATUS_LISTING_AGE_UNKNOWN
    assert result["violations"][-1]["reason"] == "pit_listing_age_unknown"


def test_coverage_table_fails_when_pit_price_first_is_unknown() -> None:
    rows = [
        {
            "symbol": "1111",
            "source": "price",
            "source_kind": "daily",
            "first": None,
            "missing_bars_in_span": 0,
        },
        _pit_row("financial_statements", symbol="1111", events=1),
    ]

    result = gate.evaluate_coverage_table(rows, window=WINDOW)

    assert result["ok"] is False
    assert result["violations"] == [
        {
            "symbol": "1111",
            "source": "financial_statements",
            "gate": True,
            "ok": False,
            "pit_status": gate.PIT_STATUS_LISTING_AGE_UNKNOWN,
            "listing_age_days": None,
            "reason": "pit_listing_age_unknown",
            "pit_event_count": 1,
        },
    ]
