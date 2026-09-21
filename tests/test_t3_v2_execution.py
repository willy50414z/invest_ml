"""Outcome-blind readiness and future execution contracts."""

from __future__ import annotations

import copy
from datetime import date, timedelta
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from invest_ml.adjudicate import portfolio_contract as contract
from invest_ml.train import t3_v2_execution as execution
from invest_ml.train import t3_v2_execution_runtime as runtime
from invest_ml.train import t3_v2_candidate as candidate
from invest_ml.train import t3_v2_producer as producer

import numpy as np
import pandas as pd


SEALED_FILES = (
    "candidate-seal.json",
    "candidate-remote-attestation.json",
    "cutover-seal.json",
    "cutover-remote-attestation.json",
    "future-handoff.json",
    "reservation.json",
    "window.json",
    "state.jsonl",
)


def _copy_sealed_root(tmp_path: Path) -> Path:
    root = tmp_path / "sealed"
    root.mkdir()
    for name in SEALED_FILES:
        shutil.copyfile(execution.EVIDENCE_ROOT / name, root / name)
    return root


def _snapshot(sessions: list[str]) -> dict:
    return execution.build_calendar_snapshot(
        sessions,
        uri="https://www.twse.com.tw/official-session-calendar",
        retrieved_at="2028-09-01T00:00:00+00:00",
        raw_sha256="a" * 64,
    )


def _write_snapshot(path: Path, value: dict) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )


def test_sealed_context_loads_exact_committed_identity() -> None:
    context = execution.load_sealed_context()
    assert context.candidate["sha256"] == execution.EXPECTED_CANDIDATE_SHA256
    assert context.cutover["sha256"] == execution.EXPECTED_CUTOVER_SHA256
    assert context.handoff["sha256"] == execution.EXPECTED_HANDOFF_SHA256
    assert context.reservation["reservation_id"] == execution.EXPECTED_RESERVATION_ID
    assert context.preparation_head_sha256


@pytest.mark.parametrize(
    ("name", "mutate"),
    [
        ("candidate-seal.json", lambda value: value.update({"producer_commit": "0" * 40})),
        ("future-handoff.json", lambda value: value["null"].update({"seed": 30})),
        ("reservation.json", lambda value: value.update({"serial": 2})),
        ("window.json", lambda value: value.update({"decision_session_count": 446})),
    ],
)
def test_sealed_context_rejects_identity_drift(tmp_path, name, mutate) -> None:
    root = _copy_sealed_root(tmp_path)
    value = json.loads((root / name).read_text(encoding="utf-8"))
    mutate(value)
    (root / name).write_text(json.dumps(value) + "\n", encoding="utf-8")
    with pytest.raises(execution.T3V2ExecutionError):
        execution.load_sealed_context(root)


class _RegistryConnection:
    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None


class _Registry:
    def __init__(self, context, *, aliases=None, denominator=None) -> None:
        reservation = context.reservation
        self.row = {
            "reservation_id": reservation["reservation_id"],
            "lineage": reservation["lineage"],
            "research_line": reservation["research_line"],
            "serial": reservation["serial"],
            "candidate_seal_sha256": reservation["candidate_seal_sha256"],
            "window_rule_sha256": reservation["window_rule_sha256"],
            "base_research_lineage": reservation["base_research_lineage"],
            "judge_api": reservation["judge"]["api"],
            "judge_schema": reservation["judge"]["schema_version"],
            "judge_commit": reservation["judge"]["commit"],
            "prior_exact_set": reservation["prior_exact_set"],
            "prior_exact_set_sha256": reservation["prior_exact_set_sha256"],
            "status": "reserved",
        }
        self.aliases = aliases if aliases is not None else [self.row]
        self.denominator = denominator if denominator is not None else reservation["prior_exact_set"]

    def load_registry_db_config(self):
        return object()

    def connect(self, _config):
        return _RegistryConnection()

    def fetch_external_portfolio_reservation(self, _conn, **_kwargs):
        return self.row

    def fetch_external_portfolio_reservations_by_base_lineage(self, _conn, **_kwargs):
        return self.aliases

    def line_denominator(self, _conn, _line):
        return self.denominator


def test_registry_reconciliation_rejects_second_serial_and_denominator_drift() -> None:
    context = execution.load_sealed_context()
    ready = execution.reconcile_registry(_Registry(context), context)
    assert ready == {
        "status": "ready",
        "reservation_id": execution.EXPECTED_RESERVATION_ID,
        "serial": 1,
        "denominator_rows": 0,
        "connection_details_redacted": True,
    }
    with pytest.raises(execution.T3V2ExecutionError, match="second reservation"):
        execution.reconcile_registry(_Registry(context, aliases=[{}, {}]), context)
    prior = [{
        "batch_id": "b", "candidate_id": "c", "ordinal": 0, "p_value": 0.5,
        "fdr_reject": False, "verdict": "fail", "family_size": 1,
    }]
    with pytest.raises(execution.T3V2ExecutionError, match="denominator"):
        execution.reconcile_registry(_Registry(context, denominator=prior), context)


def test_calendar_adapter_is_closed_date_only_schema(tmp_path) -> None:
    sessions = ["2026-10-21", "2026-10-22"]
    value = _snapshot(sessions)
    path = tmp_path / "calendar.json"
    _write_snapshot(path, value)
    assert execution.load_calendar_snapshot(path)["sessions"] == sessions

    with_outcome = copy.deepcopy(value)
    with_outcome["close"] = [100.0, 101.0]
    _write_snapshot(path, with_outcome)
    with pytest.raises(execution.T3V2ExecutionError, match="keys"):
        execution.load_calendar_snapshot(path)

    duplicate = copy.deepcopy(value)
    duplicate["sessions"] = ["2026-10-21", "2026-10-21"]
    duplicate["sha256"] = execution._payload_sha(duplicate)
    _write_snapshot(path, duplicate)
    with pytest.raises(execution.T3V2ExecutionError, match="sorted and unique"):
        execution.load_calendar_snapshot(path)


def test_window_materialization_requires_447_plus_20_sessions() -> None:
    context = execution.load_sealed_context()
    start = date.fromisoformat(execution.EXPECTED_BOUNDARY)
    sessions = [(start + timedelta(days=index)).isoformat() for index in range(467)]

    no_tail = execution.materialize_window(context, _snapshot(sessions[:447]))
    assert no_tail["concrete_window"]["end"] == sessions[446]
    assert no_tail["concrete_window"]["tail_end"] is None
    assert no_tail["outcome_access_permitted"] is False

    one_short = execution.materialize_window(context, _snapshot(sessions[:466]))
    assert one_short["outcome_access_permitted"] is False

    complete = execution.materialize_window(context, _snapshot(sessions))
    assert complete["concrete_window"] == {
        "start": sessions[0], "end": sessions[446],
        "tail_end": sessions[466], "complete": True,
    }
    assert complete["outcome_access_permitted"] is True


def test_boundary_closed_uses_first_official_session_after_boundary() -> None:
    context = execution.load_sealed_context()
    start = date.fromisoformat("2026-10-22")
    sessions = [(start + timedelta(days=index)).isoformat() for index in range(467)]
    result = execution.materialize_window(context, _snapshot(sessions))
    assert result["concrete_window"]["start"] == "2026-10-22"


def test_status_is_side_effect_free_and_ready_publication_is_idempotent(tmp_path) -> None:
    before = {
        path.name: path.read_bytes()
        for path in execution.EVIDENCE_ROOT.iterdir()
        if path.is_file()
    }
    status = execution.readiness_status()
    assert status["status"] == "waiting_for_future_holdout"
    assert status["prospective_outcome_accessed"] is False
    after = {
        path.name: path.read_bytes()
        for path in execution.EVIDENCE_ROOT.iterdir()
        if path.is_file()
    }
    assert after == before

    context = execution.load_sealed_context()
    start = date.fromisoformat(execution.EXPECTED_BOUNDARY)
    snapshot = _snapshot([
        (start + timedelta(days=index)).isoformat() for index in range(467)
    ])
    root = tmp_path / "execution"
    first = execution.publish_ready(context, snapshot, execution_root=root)
    second = execution.publish_ready(context, snapshot, execution_root=root)
    assert second == first
    assert len(execution.read_future_state(root / "state.jsonl")) == 1
    changed = copy.deepcopy(snapshot)
    changed["source"]["raw_sha256"] = "b" * 64
    changed["sha256"] = execution._payload_sha(changed)
    with pytest.raises(execution.T3V2ExecutionError, match="overwrite"):
        execution.publish_ready(context, changed, execution_root=root)


def test_real_execute_cli_fails_before_outcome_access(capsys) -> None:
    assert not execution.EXECUTION_ROOT.exists()
    with pytest.raises(SystemExit):
        execution.main(["execute"])
    assert "no outcome source was opened" in capsys.readouterr().err
    assert not execution.EXECUTION_ROOT.exists()


def _formal_request() -> dict:
    return {
        "schema": contract.V2_REQUEST_SCHEMA,
        "candidate_seal_sha256": "a" * 64,
        "offered_payload": {
            "schema": contract.V2_OFFERED_PAYLOAD_SCHEMA,
            "sha256": "b" * 64,
            "row_count": 1,
        },
        "market_data": {
            "schema": contract.V2_MARKET_DATA_SCHEMA,
            "sha256": "c" * 64,
            "source_fingerprint": "d" * 64,
            "universe_fingerprint": "e" * 64,
        },
        "portfolio_policy": contract.V2_PORTFOLIO_POLICY,
        "null": {
            "method": contract.V2_NULL_METHOD,
            "B": 10_000,
            "seed": 29,
            "alternative": "greater",
            "statistic": "net_total_return",
        },
        "judge": {
            "api": contract.V2_JUDGE_API,
            "schema_version": contract.V2_JUDGE_SCHEMA,
            "commit": contract.V2_PINNED_JUDGE_COMMIT,
        },
    }


def _raw_result(request: dict) -> dict:
    trade_ledger: list[dict] = []
    daily_equity: list[dict] = []
    iterations = [0.0] * 10_000
    metrics = {
        "win_rate": 0.5,
        "expectancy": 0.01,
        "net_total_return": 0.21,
        "max_drawdown_magnitude": 0.29,
    }
    value = {
        "schema": contract.V2_JUDGE_SCHEMA,
        "status": "unbooked",
        "request_sha256": contract.canonical_sha256(request),
        "judge": {
            **request["judge"],
            "runtime_dependencies": {"python": "3.11", "numpy": "2", "pandas": "2"},
        },
        "execution": {"diagnostic_only": False, "fdr_eligible": True},
        "input_hashes": {
            "candidate_seal_sha256": request["candidate_seal_sha256"],
            "offered_payload_sha256": request["offered_payload"]["sha256"],
            "market_data_sha256": request["market_data"]["sha256"],
        },
        "observed": {
            "trade_count": 0,
            "trade_ledger_sha256": contract.canonical_sha256(trade_ledger),
            "daily_equity_sha256": contract.canonical_sha256(daily_equity),
            "raw_metrics": metrics,
            "diagnostics": {},
        },
        "null": {
            **request["null"],
            "requested_B": 10_000,
            "iterations_sha256": contract.canonical_sha256(iterations),
            "mean": 0.0,
            "std": 0.0,
        },
        "statistics": {"p_value": 0.01},
        "economic": {"basic_strategy_success": True},
        "evidence": {
            "trade_ledger": trade_ledger,
            "daily_equity": daily_equity,
            "null_iterations": iterations,
        },
    }
    value["result_sha256"] = contract.canonical_sha256(value)
    return value


def test_v2_raw_and_booking_validators_keep_gates_separate() -> None:
    request = _formal_request()
    result = _raw_result(request)
    assert contract.validate_v2_raw_result(result, request) == {
        "win_rate": True,
        "expectancy": True,
        "net_total_return": True,
        "max_drawdown_magnitude": True,
    }
    response = {
        "schema": contract.V2_RESPONSE_SCHEMA,
        "request_sha256": result["request_sha256"],
        "judge": result["judge"],
        "execution": result["execution"],
        "observed": {
            key: result["observed"][key]
            for key in ("trade_count", "trade_ledger_sha256", "daily_equity_sha256", "raw_metrics")
        },
        "null": {
            key: result["null"][key]
            for key in ("method", "B", "seed", "alternative", "statistic", "iterations_sha256")
        },
        "statistics": result["statistics"],
        "formal": {
            "basic_strategy_success": True,
            "online_fdr": "fail",
            "booking_status": "booked_fail",
            "promotion": False,
        },
    }
    contract.validate_v2_booking_response(response, result, request)
    response["formal"]["promotion"] = True
    with pytest.raises(contract.PortfolioContractError, match="promotion"):
        contract.validate_v2_booking_response(response, result, request)


def test_v2_raw_result_rejects_diagnostic_and_evidence_drift() -> None:
    request = _formal_request()
    result = _raw_result(request)
    result["execution"]["diagnostic_only"] = True
    result["execution"]["fdr_eligible"] = False
    result["result_sha256"] = contract.canonical_sha256({
        key: value for key, value in result.items() if key != "result_sha256"
    })
    with pytest.raises(contract.PortfolioContractError, match="bookable"):
        contract.validate_v2_raw_result(result, request)

    result = _raw_result(request)
    result["evidence"]["trade_ledger"] = [{"tampered": True}]
    result["result_sha256"] = contract.canonical_sha256({
        key: value for key, value in result.items() if key != "result_sha256"
    })
    with pytest.raises(contract.PortfolioContractError, match="trade ledger"):
        contract.validate_v2_raw_result(result, request)


def _runtime_policy() -> candidate.CompositePolicy:
    return candidate.CompositePolicy(
        root_sha256="a" * 64,
        bundle_path=Path("bundle"),
        bundle_manifest_sha256="b" * 64,
        file_sha256={"model": "c" * 64},
        feature_order=candidate.EXPECTED_FEATURES,
        model_order=tuple(f"model-seed{seed}.txt" for seed in range(1, 6)),
        threshold=0.5,
        missing_policy="price_complete_financial_native_nan/v1",
        eligibility_set_sha256="d" * 64,
        universe_members_sha256="e" * 64,
        models=(),
    )


def _prepared() -> runtime.ProspectiveInputs:
    decision = pd.Timestamp("2026-10-21", tz="UTC")
    offered = pd.DataFrame([{
        "decision_time": decision,
        "execution_time": decision + pd.Timedelta(days=1),
        "symbol": "A",
        "score": 0.9,
        "threshold_pass": True,
        "membership": True,
        "tradeable": True,
        "feature_sha256": "1" * 64,
        "source_sha256": "2" * 64,
        "universe_sha256": "3" * 64,
        "calendar_sha256": "4" * 64,
    }], columns=producer.ROW_COLUMNS)
    return runtime.ProspectiveInputs(
        policy=_runtime_policy(),
        offered=offered,
        offered_envelope={"schema": runtime.OFFERED_ENVELOPE_SCHEMA, "sha256": "5" * 64},
        panel=pd.DataFrame(),
        membership={2026: ("A",)},
        source_fingerprint="2" * 64,
        universe_fingerprint="3" * 64,
        calendar_sha256="4" * 64,
        decision_sessions=("2026-10-21",),
        data_root=None,
    )


def _complete_materialization() -> dict:
    value = {
        "schema": execution.MATERIALIZATION_SCHEMA,
        "cutover_seal_sha256": execution.EXPECTED_CUTOVER_SHA256,
        "window_rule_sha256": "6" * 64,
        "calendar_snapshot_sha256": "7" * 64,
        "calendar_normalized_sha256": "8" * 64,
        "calendar_coverage": {
            "first": "2026-10-21", "last": "2028-02-10", "count": 467,
            "sessions_at_or_after_boundary": 467,
        },
        "start_boundary": execution.EXPECTED_BOUNDARY,
        "decision_session_count": 447,
        "outcome_tail_sessions": 20,
        "concrete_window": {
            "start": "2026-10-21", "end": "2028-01-21",
            "tail_end": "2028-02-10", "complete": True,
        },
        "outcome_access_permitted": True,
    }
    value["sha256"] = execution._payload_sha(value)
    return value


def _market_builder(_prepared, _materialization):
    dates = pd.date_range("2026-10-21", periods=22, tz="UTC")
    frame = pd.DataFrame(
        {
            "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
            "eligible": True, "tradeable": True,
        },
        index=dates,
    )
    return {"A": frame}


def _judge_result(request, _offered, _market):
    return _raw_result(request)


def _ready_root(tmp_path: Path) -> Path:
    root = tmp_path / "execution"
    execution.append_future_state(
        root / "state.jsonl",
        "ready",
        {
            "preparation_head_sha256": "a" * 64,
            "window_materialization_sha256": _complete_materialization()["sha256"],
            "calendar_snapshot_sha256": "b" * 64,
        },
        occurred_at="2028-02-11T00:00:00+00:00",
    )
    return root


@pytest.mark.parametrize(
    ("terminal_state", "opposite_state"),
    (("booked_pass", "booked_fail"), ("booked_fail", "booked_pass")),
)
def test_booked_state_is_terminal(
    tmp_path: Path, terminal_state: str, opposite_state: str
) -> None:
    path = tmp_path / "state.jsonl"
    execution.append_future_state(path, "ready", {"window": "sealed"})
    execution.append_future_state(path, "outcome_access_started", {"receipt": "sealed"})
    execution.append_future_state(path, "adjudicated_unbooked", {"verdict": "sealed"})
    execution.append_future_state(path, terminal_state, {"booking": "sealed"})

    with pytest.raises(execution.T3V2ExecutionError, match="illegal future state transition"):
        execution.append_future_state(path, opposite_state, {"booking": "different"})


def test_pinned_producer_source_tree_and_frozen_eligibility_are_stable() -> None:
    hashes = runtime.verify_pinned_source_tree()
    assert set(hashes) == set(runtime.PINNED_SOURCE_PATHS)
    retained, artifact = runtime.load_frozen_eligibility()
    assert len(retained) == 861
    assert artifact["set_sha256"] == runtime.EXPECTED_ELIGIBILITY_SET_SHA256


def test_formal_runtime_is_exactly_once_and_publishes_closed_package(tmp_path) -> None:
    root = _ready_root(tmp_path)
    package, manifest = runtime.run_formal_once(
        execution.load_sealed_context(),
        _prepared(),
        _complete_materialization(),
        execution_root=root,
        judge=_judge_result,
        market_builder=_market_builder,
    )
    assert runtime.verify_verdict_package(package) == manifest
    assert [event["state"] for event in execution.read_future_state(root / "state.jsonl")] == [
        "ready", "outcome_access_started", "adjudicated_unbooked",
    ]
    assert (root / "judge-call-receipt.json").is_file()
    with pytest.raises(execution.T3V2ExecutionError, match="ready state"):
        runtime.run_formal_once(
            execution.load_sealed_context(), _prepared(), _complete_materialization(),
            execution_root=root, judge=_judge_result, market_builder=_market_builder,
        )

    (package / "raw-metrics.json").write_text("{}\n", encoding="utf-8")
    with pytest.raises(execution.T3V2ExecutionError, match="hash mismatch"):
        runtime.verify_verdict_package(package)


def test_outcome_exception_is_terminal_and_cannot_retry(tmp_path) -> None:
    root = _ready_root(tmp_path)

    def explode(*_args, **_kwargs):
        raise RuntimeError("synthetic judge failure")

    with pytest.raises(RuntimeError, match="synthetic"):
        runtime.run_formal_once(
            execution.load_sealed_context(), _prepared(), _complete_materialization(),
            execution_root=root, judge=explode, market_builder=_market_builder,
        )
    incidents = [
        json.loads(line)
        for line in (root / "incidents.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert incidents[-1]["automatic_retry_permitted"] is False
    assert incidents[-1]["last_legal_state"] == "outcome_access_started"
    with pytest.raises(execution.T3V2ExecutionError, match="terminal incident"):
        runtime.run_formal_once(
            execution.load_sealed_context(), _prepared(), _complete_materialization(),
            execution_root=root, judge=_judge_result, market_builder=_market_builder,
        )


class _FakeMinio:
    def __init__(self) -> None:
        self.objects = {}

    def fput_object(self, bucket, key, path):
        self.objects[(bucket, key)] = Path(path).read_bytes()

    def list_objects(self, bucket, *, prefix, recursive):
        assert recursive
        return [
            SimpleNamespace(object_name=key)
            for object_bucket, key in sorted(self.objects)
            if object_bucket == bucket and key.startswith(prefix)
        ]

    def stat_object(self, bucket, key):
        return SimpleNamespace(size=len(self.objects[(bucket, key)]))

    def get_object(self, bucket, key):
        import io
        return io.BytesIO(self.objects[(bucket, key)])


def _booking_response(result, fdr="pass"):
    basic = result["economic"]["basic_strategy_success"]
    return {
        "schema": contract.V2_RESPONSE_SCHEMA,
        "request_sha256": result["request_sha256"],
        "judge": result["judge"],
        "execution": result["execution"],
        "observed": {
            key: result["observed"][key]
            for key in ("trade_count", "trade_ledger_sha256", "daily_equity_sha256", "raw_metrics")
        },
        "null": {
            key: result["null"][key]
            for key in ("method", "B", "seed", "alternative", "statistic", "iterations_sha256")
        },
        "statistics": result["statistics"],
        "formal": {
            "basic_strategy_success": basic,
            "online_fdr": fdr,
            "booking_status": f"booked_{fdr}",
            "promotion": basic and fdr == "pass",
        },
    }


@pytest.mark.parametrize("fdr", ["pass", "fail"])
def test_reconcile_uploads_and_books_only_existing_package(tmp_path, fdr) -> None:
    root = _ready_root(tmp_path)
    package, _manifest = runtime.run_formal_once(
        execution.load_sealed_context(), _prepared(), _complete_materialization(),
        execution_root=root, judge=_judge_result, market_builder=_market_builder,
    )
    calls = []

    def booker(result, **kwargs):
        calls.append((result["result_sha256"], kwargs))
        return _booking_response(result, fdr=fdr)

    response = runtime.reconcile_verdict(
        execution.load_sealed_context(), package,
        client=_FakeMinio(), booker=booker, execution_root=root,
    )
    assert response["formal"]["booking_status"] == f"booked_{fdr}"
    assert len(calls) == 1
    assert execution.read_future_state(root / "state.jsonl")[-1]["state"] == f"booked_{fdr}"


def test_basic_gate_boundaries_are_strict() -> None:
    assert contract.basic_strategy_gates({
        "win_rate": 0.40,
        "expectancy": 0.0,
        "net_total_return": 0.20,
        "max_drawdown_magnitude": 0.30,
    }) == {
        "win_rate": False,
        "expectancy": False,
        "net_total_return": False,
        "max_drawdown_magnitude": False,
    }
