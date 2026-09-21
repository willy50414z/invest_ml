from __future__ import annotations

import json
from contextlib import nullcontext
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_ml.train import trial30_historical_oot as t30


def _json_bytes(value) -> bytes:
    return t30._canonical_bytes(value)


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_json_bytes(value))


def test_preregistration_is_closed_and_matches_constants() -> None:
    value = t30.validate_preregistration()
    assert set(value) == t30.PREREGISTRATION_KEYS
    assert value["trial_count"] == "29 -> 30"
    assert value["candidate"]["threshold"] == 0.4984018225671295
    assert value["features"]["order"] == list(t30.EXPECTED_FEATURES)
    assert value["window"]["pit_source_warmup_start"] == t30.PIT_SOURCE_WARMUP_START
    assert value["evidence"] == {
        "audit_status_at_preregistration": "unverifiable",
        "legacy_window_consumed_after_start": True,
        "not_a_formal_verdict": True,
        "online_fdr_used": False,
        "p_value_computed": False,
        "promotion_eligible": False,
        "prospective_t3_v2_mutation_permitted": False,
    }


def test_preregistration_drift_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / t30.PREREGISTRATION_RELATIVE
    value = t30.validate_preregistration()
    value["window"]["end"] = "2026-07-28"
    _write_json(path, value)
    with pytest.raises(t30.Trial30Error, match="program constants"):
        t30.validate_preregistration(tmp_path)


@pytest.mark.parametrize(
    ("metrics", "failed"),
    [
        ({"win_rate": 0.40, "expectancy": 0.01, "net_total_return": 0.21, "max_drawdown_magnitude": 0.29}, "win_rate_gt_0_40"),
        ({"win_rate": 0.41, "expectancy": 0.0, "net_total_return": 0.21, "max_drawdown_magnitude": 0.29}, "expectancy_gt_0"),
        ({"win_rate": 0.41, "expectancy": 0.01, "net_total_return": 0.20, "max_drawdown_magnitude": 0.29}, "net_total_return_gt_0_20"),
        ({"win_rate": 0.41, "expectancy": 0.01, "net_total_return": 0.21, "max_drawdown_magnitude": 0.30}, "max_drawdown_magnitude_lt_0_30"),
    ],
)
def test_gate_boundaries_are_strict(metrics, failed: str) -> None:
    result = t30.evaluate_gates(metrics)
    assert result["terminal_state"] == "completed_fail"
    assert result["conditions"][failed] is False


def test_gate_pass_uses_only_four_raw_metrics() -> None:
    result = t30.evaluate_gates(
        {
            "win_rate": 0.4000000001,
            "expectancy": 0.0000000001,
            "net_total_return": 0.2000000001,
            "max_drawdown_magnitude": 0.2999999999,
            "bad_diagnostic": -999,
        }
    )
    assert result["basic_strategy_success"] is True
    assert result["terminal_state"] == "completed_pass"
    assert set(result["conditions"]) == {
        "win_rate_gt_0_40",
        "expectancy_gt_0",
        "net_total_return_gt_0_20",
        "max_drawdown_magnitude_lt_0_30",
    }


@pytest.mark.parametrize("value", [None, float("nan"), float("inf"), -float("inf")])
def test_nonfinite_gate_value_fails(value) -> None:
    result = t30.evaluate_gates(
        {
            "win_rate": value,
            "expectancy": 0.01,
            "net_total_return": 0.21,
            "max_drawdown_magnitude": 0.29,
        }
    )
    assert result["terminal_state"] == "completed_fail"
    assert result["raw_metrics"]["win_rate"] is None


def test_ast_guard_rejects_fit_and_prospective_import(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text(
        "from invest_ml.train.t3_v2_execution import execute\nmodel.fit(X, y)\n",
        encoding="utf-8",
    )
    with pytest.raises(t30.Trial30Error, match="forbidden"):
        t30.verify_no_fit_or_prospective_calls(bad)


def test_formal_driver_ast_has_no_fit_or_prospective_calls() -> None:
    result = t30.verify_no_fit_or_prospective_calls()
    assert result["fit_calls"] == 0
    assert result["prospective_or_booking_calls"] == 0


def test_membership_mask_uses_open_year_exactly() -> None:
    index = pd.MultiIndex.from_tuples(
        [
            (pd.Timestamp("2024-12-31", tz="UTC"), "A"),
            (pd.Timestamp("2025-01-02", tz="UTC"), "A"),
            (pd.Timestamp("2025-01-02", tz="UTC"), "B"),
        ],
        names=["date", "symbol"],
    )
    mask = t30._membership_mask(index, {2024: ("A",), 2025: ("B",)})
    assert mask.tolist() == [True, False, True]


def test_full_followup_and_next_bar_exclude_right_edge() -> None:
    dates = pd.date_range("2026-06-01", periods=42, freq="B", tz="UTC")
    index = pd.MultiIndex.from_product([dates, ["A"]], names=["date", "symbol"])
    panel = pd.DataFrame(
        {"close": np.arange(len(index), dtype=float) + 10}, index=index
    )
    entries = pd.DataFrame(
        {"score": [1.0, 1.0], "exit_offset": [20.0, 20.0]},
        index=pd.MultiIndex.from_tuples(
            [(dates[10], "A"), (dates[21], "A")], names=["date", "symbol"]
        ),
    )
    shifted = t30._shift_entries_one_bar(entries, panel)
    closes = panel["close"].unstack("symbol")
    eligible = t30.eligible_for_full_followup(shifted, closes, 20)
    assert list(shifted.index.get_level_values("date")) == [dates[11], dates[22]]
    assert eligible.tolist() == [True, False]


def test_ledger_hash_chain_and_terminal_is_not_reversible(tmp_path: Path) -> None:
    ledger = tmp_path / "events.jsonl"
    t30._append_event(ledger, "preregistered", {"outcome_accessed": False})
    t30._append_event(ledger, "outcome_access_started", {"automatic_retry_permitted": False})
    t30._append_event(ledger, "completed_fail", {"automatic_retry_permitted": False})
    events = t30.read_events(ledger)
    assert [event["state"] for event in events] == [
        "preregistered", "outcome_access_started", "completed_fail"
    ]
    with pytest.raises(t30.Trial30Error, match="illegal"):
        t30._append_event(ledger, "outcome_access_started", {})


def test_ledger_detects_byte_tampering(tmp_path: Path) -> None:
    ledger = tmp_path / "events.jsonl"
    t30._append_event(ledger, "preregistered", {"x": 1})
    value = json.loads(ledger.read_text(encoding="utf-8"))
    value["details"]["x"] = 2
    ledger.write_text(json.dumps(value) + "\n", encoding="utf-8")
    with pytest.raises(t30.Trial30Error, match="hash mismatch"):
        t30.read_events(ledger)


def _package_members() -> dict[str, bytes]:
    return {
        name: (b"a,b\n1,2\n" if name.endswith(".csv") else _json_bytes({"name": name}))
        for name in t30.PACKAGE_MEMBERS - {"manifest.json"}
    }


def test_package_is_closed_hash_bound_and_idempotent(tmp_path: Path) -> None:
    package = tmp_path / "package"
    members = _package_members()
    first = t30._publish_package(package, members)
    second = t30._publish_package(package, members)
    assert first == second
    assert set(path.name for path in package.iterdir()) == t30.PACKAGE_MEMBERS
    (package / "extra.json").write_text("{}\n", encoding="utf-8")
    with pytest.raises(t30.Trial30Error, match="exact-set"):
        t30._verify_package(package)


def test_existing_different_package_is_never_overwritten(tmp_path: Path) -> None:
    package = tmp_path / "package"
    members = _package_members()
    t30._publish_package(package, members)
    changed = dict(members)
    changed["raw-metrics.json"] = _json_bytes({"changed": True})
    with pytest.raises(t30.Trial30Error, match="differs"):
        t30._publish_package(package, changed)


def test_outcome_exception_becomes_terminal_and_cannot_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = tmp_path / "runtime"
    paths = t30.runtime_paths(runtime)
    t3 = {"root": "evidence/t3-v2-prospective", "files": {"x": {"size": 1, "sha256": "a"}}}
    t3["sha256"] = t30._payload_sha(t3)
    report = {
        "schema": t30.PREFLIGHT_SCHEMA,
        "t3_v2_before": t3,
        "sha256": "placeholder",
    }
    report["sha256"] = t30._payload_sha(report)
    _write_json(paths["preflight"], report)
    _write_json(paths["t3_before"], t3)
    t30._append_event(paths["ledger"], "preregistered", {})
    monkeypatch.setattr(t30, "_require_clean_committed", lambda root: "f" * 40)
    monkeypatch.setattr(t30, "Trial30Lock", lambda root: nullcontext())
    monkeypatch.setattr(t30, "_assert_runtime_isolation", lambda: None)
    monkeypatch.setattr(t30, "verify_no_fit_or_prospective_calls", lambda path: {})
    monkeypatch.setattr(t30, "_tree_manifest", lambda root: t3)
    monkeypatch.setattr(
        t30, "_prepare_evaluation", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    with pytest.raises(RuntimeError, match="boom"):
        t30.execute_once(repo_root=tmp_path, runtime_root=runtime)
    assert [event["state"] for event in t30.read_events(paths["ledger"])] == [
        "preregistered", "outcome_access_started", "execution_failed"
    ]
    with pytest.raises(t30.Trial30Error, match="requires exactly"):
        t30.execute_once(repo_root=tmp_path, runtime_root=runtime)


def test_runtime_isolation_detects_loaded_prospective_module(monkeypatch) -> None:
    import sys

    name = "invest_ml.train.t3_v2_execution_runtime.fake"
    monkeypatch.setitem(sys.modules, name, object())
    with pytest.raises(t30.Trial30Error, match="prospective mutation runtime"):
        t30._assert_runtime_isolation()


def _write_metadata_sources(root: Path, *, ratio_announce: str | None) -> None:
    for source in ("price", "financial_statements", "financial_ratios", "dividends"):
        (root / source).mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {"date": pd.to_datetime(["2024-04-01"], utc=True), "value": [1.0]}
    ).to_feather(root / "price/A.feather")
    pd.DataFrame(
        {"announce_date": pd.to_datetime(["2024-03-31"], utc=True)}
    ).to_feather(root / "financial_statements/A.feather")
    ratio_value = [ratio_announce] if ratio_announce is not None else [None]
    pd.DataFrame(
        {"announce_date": pd.to_datetime(ratio_value, utc=True)}
    ).to_feather(root / "financial_ratios/A.feather")
    pd.DataFrame(
        {"announce_date": pd.to_datetime(["2024-03-30"], utc=True)}
    ).to_feather(root / "dividends/A.feather")


def test_source_metadata_accepts_valid_pit_announce_clock(tmp_path: Path) -> None:
    _write_metadata_sources(tmp_path, ratio_announce="2024-03-31")
    result = t30._source_metadata({2024: ("A",)}, data_root=tmp_path)
    assert result["pit_metadata_valid"] is True
    assert result["pit_rule"].startswith("announce_date_lte_decision_time")
    assert result["calendar"]["sessions"] == 1


def test_source_metadata_rejects_missing_pit_announce_clock(tmp_path: Path) -> None:
    _write_metadata_sources(tmp_path, ratio_announce=None)
    with pytest.raises(t30.Trial30Error, match="invalid PIT metadata"):
        t30._source_metadata({2024: ("A",)}, data_root=tmp_path)
