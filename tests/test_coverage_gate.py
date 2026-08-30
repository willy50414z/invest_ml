"""Executable T1 coverage gate rules."""

from __future__ import annotations

from pathlib import Path

import pytest

from invest_ml.train import coverage_gate as gate


WINDOW = ("2021-01-01", "2022-12-31")

_REAL_ROOT = Path("/home/willy/code/invest_lab/data/tw_stock/1d")
_UNIVERSE_FILE = Path(__file__).resolve().parents[1] / "universe" / "tw_long_tb_v1.json"
_has_real_broker = _REAL_ROOT.is_dir() and _UNIVERSE_FILE.is_file()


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
    assert result["excluded_known_absent"] == []


def test_broker_known_absent_members_are_excluded_from_the_denominator() -> None:
    """2026-08-29 ruling: 26 verified source-absent members drop out of the gate.

    Neither of the two known-absent members in this universe has broker data
    available, but they must not count as missing — the gate should read as
    complete once every OTHER member is covered.
    """
    known_absent = next(iter(gate.BROKER_KNOWN_ABSENT)), sorted(gate.BROKER_KNOWN_ABSENT)[1]
    members = list(known_absent) + [f"{i:04d}" for i in range(298)]
    available = [f"{i:04d}" for i in range(298)]  # neither known-absent member present

    result = gate.evaluate_broker_hard_gate(members, available)

    assert result["ok"] is True
    assert result["required"] == 298
    assert result["available"] == 298
    assert result["missing_symbols"] == []
    assert result["excluded_known_absent"] == sorted(known_absent)


def test_broker_known_absent_does_not_excuse_a_genuinely_missing_member() -> None:
    """Excluding known-absent members must not mask an unrelated real gap."""
    known_absent_member = next(iter(gate.BROKER_KNOWN_ABSENT))
    members = [known_absent_member] + [f"{i:04d}" for i in range(299)]
    available = [f"{i:04d}" for i in range(298)]  # "0298" missing, not known-absent

    result = gate.evaluate_broker_hard_gate(members, available)

    assert result["ok"] is False
    assert result["required"] == 299
    assert result["missing_symbols"] == ["0298"]
    assert result["excluded_known_absent"] == [known_absent_member]


def test_broker_known_absent_override_is_respected() -> None:
    """A caller-supplied ``known_absent`` set replaces the module default."""
    members = [f"{i:04d}" for i in range(3)]
    available = ["0000", "0001"]

    result = gate.evaluate_broker_hard_gate(members, available, known_absent={"0002"})

    assert result["ok"] is True
    assert result["required"] == 2
    assert result["excluded_known_absent"] == ["0002"]


def test_broker_known_absent_row_is_excluded_not_failed() -> None:
    symbol = sorted(gate.BROKER_KNOWN_ABSENT)[0]
    row = _daily_row(
        "broker",
        symbol=symbol,
        coverage_rate=None,
        missing_bars_in_span=None,
        status=gate.UNKNOWN_DAILY_COVERAGE_STATUS,
    )

    result = gate.evaluate_coverage_row(row)

    assert result["ok"] is None
    assert result["gate"] is False
    assert result["reason"] == "broker_known_absent_excluded"
    assert result["coverage_status"] == gate.BROKER_KNOWN_ABSENT_STATUS
    assert result["excluded_known_absent"] is True


def test_coverage_table_records_excluded_known_absent_broker_row() -> None:
    symbol = sorted(gate.BROKER_KNOWN_ABSENT)[0]
    row = _daily_row(
        "broker",
        symbol=symbol,
        coverage_rate=None,
        missing_bars_in_span=None,
        status=gate.UNKNOWN_DAILY_COVERAGE_STATUS,
    )

    result = gate.evaluate_coverage_table([row], window=WINDOW)

    assert result["ok"] is True
    assert result["violations"] == []
    assert result["excluded_known_absent"] == [symbol]


def test_broker_unknown_span_outside_known_absent_still_fails_closed() -> None:
    row = _daily_row(
        "broker",
        symbol="1111",
        coverage_rate=None,
        missing_bars_in_span=None,
        status=gate.UNKNOWN_DAILY_COVERAGE_STATUS,
    )

    result = gate.evaluate_coverage_table([row], window=WINDOW)

    assert result["ok"] is False
    assert result["violations"][0]["reason"] == "unknown_in_span_coverage"
    assert result["excluded_known_absent"] == []


def test_lending_row_is_never_excluded_even_for_broker_known_absent_symbol() -> None:
    symbol = sorted(gate.BROKER_KNOWN_ABSENT)[0]
    row = _daily_row(
        "lending",
        symbol=symbol,
        coverage_rate=None,
        missing_bars_in_span=None,
        status=gate.UNKNOWN_DAILY_COVERAGE_STATUS,
    )

    result = gate.evaluate_coverage_table([row], window=WINDOW)

    assert result["ok"] is False
    assert result["violations"][0]["reason"] == "unknown_in_span_coverage"
    assert result["excluded_known_absent"] == []


def test_broker_known_absent_is_excluded_even_with_real_span_holes() -> None:
    symbol = sorted(gate.BROKER_KNOWN_ABSENT)[0]
    row = _daily_row(
        "broker",
        symbol=symbol,
        coverage_rate=0.75,
        missing_bars_in_span=1,
    )

    result = gate.evaluate_coverage_row(row)

    assert result["ok"] is None
    assert result["gate"] is False
    assert result["coverage_status"] == gate.BROKER_KNOWN_ABSENT_STATUS
    assert result["excluded_known_absent"] is True
    assert result["missing_bars_in_span"] == 1


def test_coverage_row_and_table_known_absent_override_is_respected() -> None:
    row = _daily_row(
        "broker",
        symbol="0002",
        coverage_rate=None,
        missing_bars_in_span=None,
        status=gate.UNKNOWN_DAILY_COVERAGE_STATUS,
    )

    row_result = gate.evaluate_coverage_row(row, known_absent={"0002"})
    table_result = gate.evaluate_coverage_table([row], window=WINDOW, known_absent={"0002"})

    assert row_result["ok"] is None
    assert row_result["excluded_known_absent"] is True
    assert table_result["ok"] is True
    assert table_result["excluded_known_absent"] == ["0002"]


def test_coverage_table_and_hard_gate_exclude_the_same_set() -> None:
    known_absent = sorted(gate.BROKER_KNOWN_ABSENT)[:2]
    members = [*known_absent, "0001", "0002", "0003"]
    rows = [
        _daily_row(
            "broker",
            symbol=known_absent[0],
            coverage_rate=None,
            missing_bars_in_span=None,
            status=gate.UNKNOWN_DAILY_COVERAGE_STATUS,
        ),
        _daily_row(
            "broker",
            symbol=known_absent[1],
            coverage_rate=0.75,
            missing_bars_in_span=1,
        ),
        _daily_row("broker", symbol="0001", missing_bars_in_span=0),
        _daily_row(
            "broker",
            symbol="0002",
            coverage_rate=None,
            missing_bars_in_span=None,
            status=gate.UNKNOWN_DAILY_COVERAGE_STATUS,
        ),
        _daily_row("broker", symbol="0003", missing_bars_in_span=0),
    ]

    table = gate.evaluate_coverage_table(rows, window=WINDOW)
    hard = gate.evaluate_broker_hard_gate(members, available_members=[])

    assert set(table["excluded_known_absent"]) == set(hard["excluded_known_absent"])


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


@pytest.mark.skipif(not _has_real_broker, reason="frozen universe or broker feathers absent")
def test_real_frozen_universe_reaches_274_274_after_known_absent_exclusion() -> None:
    """2026-08-29 G0: materialize closed the gap to exactly the achievable ceiling.

    Coverage was 200/300 before the 2026-08-29 materialize run, 274/300 raw
    after it, and every one of the 26 still-missing members is in
    :data:`gate.BROKER_KNOWN_ABSENT` — so the gate must read complete once
    those are excluded, and the achievable member count must not silently
    grow or shrink on a stale feather set.
    """
    from invest_ml.feature.panel import available_symbols
    from invest_ml.feature.universe import load_universe

    members = load_universe(str(_UNIVERSE_FILE))
    avail = available_symbols(source="broker", data_root=str(_REAL_ROOT))

    result = gate.evaluate_broker_hard_gate(members, avail)

    assert result["ok"] is True
    assert result["required"] == 274
    assert result["available"] == 274
    assert result["missing_symbols"] == []
    assert set(result["excluded_known_absent"]) == gate.BROKER_KNOWN_ABSENT
