from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from invest_ml.train import trial32_expected_return as t32
from invest_ml.train.portfolio import PortfolioResult, Trade
from invest_ml.train.trial31_financial_audit import canonical_bytes, canonical_sha256


def _preregistration() -> dict[str, object]:
    return t32.expected_preregistration(
        audit_sha256="a" * 64,
        trial29_sha256="b" * 64,
        trial31_sha256="c" * 64,
        trial31_manifest_sha256="d" * 64,
        feature_producer_sha256="e" * 64,
    )


def test_preregistration_closes_trial32_identity() -> None:
    value = _preregistration()
    assert value["trial_id"] == "expected-return-trial32"
    assert value["trial_count"] == "31 -> 32"
    assert value["features"]["order"] == list(t32.EXPECTED_FEATURES)
    assert value["features"]["count"] == 28
    assert value["features"]["feature_spec_id"] == "a86d0fdb6e6e"
    assert value["target"]["expression"] == "label_return - 0.005"
    assert value["model"]["kind"] == "lightgbm.LGBMRegressor"
    assert value["model"]["params"] == t32.MODEL_PARAMS
    assert value["model"]["seeds"] == [1, 2, 3, 4, 5]
    assert value["model"]["parameter_search_permitted"] is False
    assert [fold["id"] for fold in value["walk_forward"]] == [
        "F2018",
        "F2019",
        "F2020",
    ]
    assert value["ranking_policy"]["threshold_sweep_permitted"] is False
    assert value["evidence"]["not_a_formal_verdict"] is True
    assert value["evidence"]["fdr_eligible"] is False


def test_preregistration_identity_drift_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs = {
        "audit_sha256": "a" * 64,
        "trial29_sha256": "b" * 64,
        "trial31_sha256": "c" * 64,
        "trial31_manifest_sha256": "d" * 64,
        "feature_producer_sha256": "e" * 64,
    }
    monkeypatch.setattr(t32, "_preregistration_inputs", lambda root: inputs)
    value = t32.expected_preregistration(**inputs)
    value["self_sha256"] = canonical_sha256(value)
    value["features"]["count"] = 27
    path = tmp_path / t32.PREREGISTRATION_RELATIVE
    path.parent.mkdir(parents=True)
    path.write_bytes(canonical_bytes(value))
    with pytest.raises(t32.Trial32Error, match="differs from constants"):
        t32.validate_preregistration(tmp_path)


def test_dirty_tree_fails_before_trial32_initialization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        t32,
        "_git",
        lambda root, *args: " M docs/05-模型.md" if args[0] == "status" else "",
    )
    with pytest.raises(t32.Trial32Error, match="clean worktree"):
        t32._require_clean_committed(tmp_path)


def test_ledger_accepts_only_closed_hash_chained_state_machine(tmp_path: Path) -> None:
    ledger = tmp_path / "events.jsonl"
    t32._append_event(ledger, "preregistered", {"n": 1})
    t32._append_event(ledger, "training_started", {"n": 2})
    t32._append_event(ledger, "diagnostic_access_started", {"n": 3})
    t32._append_event(ledger, "completed_fail", {"n": 4})
    assert [event["state"] for event in t32.read_events(ledger)] == [
        "preregistered",
        "training_started",
        "diagnostic_access_started",
        "completed_fail",
    ]
    with pytest.raises(t32.Trial32Error, match="illegal"):
        t32._append_event(ledger, "training_started", {})

    lines = ledger.read_text(encoding="utf-8").splitlines()
    event = json.loads(lines[1])
    event["details"]["n"] = 999
    lines[1] = json.dumps(event, sort_keys=True)
    ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(t32.Trial32Error, match="hash mismatch"):
        t32.read_events(ledger)


def test_select_rejected_branch_never_allows_diagnostic_transition(
    tmp_path: Path,
) -> None:
    ledger = tmp_path / "events.jsonl"
    t32._append_event(ledger, "preregistered", {})
    t32._append_event(ledger, "training_started", {})
    t32._append_event(ledger, "select_rejected", {})
    with pytest.raises(t32.Trial32Error, match="illegal"):
        t32._append_event(ledger, "diagnostic_access_started", {})


def test_runtime_isolation_rejects_prospective_booking_call(tmp_path: Path) -> None:
    safe = tmp_path / "safe.py"
    safe.write_text("value = 1\n", encoding="utf-8")
    assert t32.verify_runtime_isolation(safe)["prospective_or_booking_calls"] == 0
    unsafe = tmp_path / "unsafe.py"
    unsafe.write_text("book_external_portfolio()\n", encoding="utf-8")
    with pytest.raises(t32.Trial32Error, match="forbidden call"):
        t32.verify_runtime_isolation(unsafe)


def test_preflight_blocker_is_before_training_and_creates_no_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        t32, "preflight", lambda **kwargs: (_ for _ in ()).throw(t32.Trial32Error("dirty"))
    )
    report = t32.preflight_or_block(runtime_root=tmp_path)
    assert report["status"] == "blocked"
    assert report["training_started"] is False
    assert report["diagnostic_outcome_accessed"] is False
    paths = t32.runtime_paths(tmp_path)
    assert paths["blocker"].is_file()
    assert not paths["ledger"].exists()


def test_prepare_data_uses_exact_y_net_and_keeps_native_nan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    index = pd.MultiIndex.from_product(
        [pd.date_range("2020-01-01", periods=3, tz="UTC"), ["A"]],
        names=["date", "symbol"],
    )
    panel = pd.DataFrame({"close": [10.0, 11.0, 12.0]}, index=index)
    price = pd.DataFrame(
        np.ones((3, len(t32.PRICE_FEATURES))),
        index=index,
        columns=t32.PRICE_FEATURES,
    )
    features = pd.DataFrame(
        np.ones((3, len(t32.EXPECTED_FEATURES))),
        index=index,
        columns=t32.EXPECTED_FEATURES,
    )
    features.iloc[1, -1] = np.nan
    calls = iter((price, features))
    monkeypatch.setattr(t32, "build_features", lambda panel, spec: next(calls))
    labels = pd.DataFrame(
        {
            "label": [1.0, -1.0, 0.0],
            "label_return": [0.10, -0.05, 0.02],
            "exit_offset": [1.0, 1.0, 1.0],
            "exit_reason": ["tp", "sl", "timeout"],
        },
        index=index,
    )
    monkeypatch.setattr(t32, "make_labels", lambda *args, **kwargs: labels)
    monkeypatch.setattr(
        t32,
        "resolution_dates",
        lambda *args, **kwargs: pd.Series(index.get_level_values("date"), index=index),
    )
    data = t32.prepare_data(panel)
    assert data.labels["y_net"].tolist() == pytest.approx([0.095, -0.055, 0.015])
    assert np.isnan(data.features.iloc[1, -1])
    assert data.price_complete.tolist() == [True, True, True]
    assert not {"label", "label_return", "exit_offset"}.intersection(
        data.features.columns
    )


def test_prepare_data_rejects_financial_infinity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    index = pd.MultiIndex.from_tuples(
        [(pd.Timestamp("2020-01-01", tz="UTC"), "A")], names=["date", "symbol"]
    )
    panel = pd.DataFrame({"close": [10.0]}, index=index)
    price = pd.DataFrame(
        np.ones((1, len(t32.PRICE_FEATURES))), index=index, columns=t32.PRICE_FEATURES
    )
    features = pd.DataFrame(
        np.ones((1, len(t32.EXPECTED_FEATURES))),
        index=index,
        columns=t32.EXPECTED_FEATURES,
    )
    features.iloc[0, -1] = np.inf
    calls = iter((price, features))
    monkeypatch.setattr(t32, "build_features", lambda panel, spec: next(calls))
    with pytest.raises(t32.Trial32Error, match="infinity"):
        t32.prepare_data(panel)


def test_trial32_label_target_covers_tp_sl_and_timeout() -> None:
    dates = pd.date_range("2020-01-01", periods=23, tz="UTC")
    parts = []
    for symbol, outcome in (("TP", "tp"), ("SL", "sl"), ("TO", "timeout")):
        close = np.full(len(dates), 100.0)
        high = np.full(len(dates), 101.0)
        low = np.full(len(dates), 99.0)
        if outcome == "tp":
            high[2] = 111.0
        elif outcome == "sl":
            low[2] = 94.0
        else:
            close[21] = 102.0
            high[21] = 102.0
        frame = pd.DataFrame(
            {"close": close, "high": high, "low": low}, index=dates
        )
        parts.append(pd.concat({symbol: frame}, names=["symbol"]).swaplevel())
    panel = pd.concat(parts).sort_index()
    panel.index.names = ["date", "symbol"]
    labels = t32.make_labels(
        panel,
        horizon=t32.LABEL["horizon"],
        tp=t32.LABEL["tp"],
        sl=t32.LABEL["sl"],
        entry_delay=t32.EXECUTION_ENTRY_DELAY,
    )
    first = labels.xs(dates[0], level="date")
    assert first.loc["TP", "exit_reason"] == "tp"
    assert first.loc["TP", "label_return"] - t32.FEE == pytest.approx(0.095)
    assert first.loc["SL", "exit_reason"] == "sl"
    assert first.loc["SL", "label_return"] - t32.FEE == pytest.approx(-0.055)
    assert first.loc["TO", "exit_reason"] == "timeout"
    assert first.loc["TO", "label_return"] - t32.FEE == pytest.approx(0.015)


def test_walk_forward_purge_is_strictly_before_evaluation_start() -> None:
    index = pd.MultiIndex.from_tuples(
        [
            (pd.Timestamp("2017-12-27", tz="UTC"), "A"),
            (pd.Timestamp("2017-12-28", tz="UTC"), "A"),
        ],
        names=["date", "symbol"],
    )
    data = t32.PreparedData(
        panel=pd.DataFrame(index=index),
        features=pd.DataFrame(0.0, index=index, columns=t32.EXPECTED_FEATURES),
        labels=pd.DataFrame({"y_net": [0.1, 0.2], "exit_offset": [1, 1]}, index=index),
        resolves=pd.Series(
            [
                pd.Timestamp("2017-12-31", tz="UTC"),
                pd.Timestamp("2018-01-01", tz="UTC"),
            ],
            index=index,
        ),
        price_complete=np.array([True, True]),
    )
    mask = t32._walk_forward_fit_mask(
        data, t32.FOLDS[0]["fit"], t32.FOLDS[0]["evaluate"].start
    )
    assert mask.tolist() == [True, False]


def test_five_models_share_rows_and_predictions_are_arithmetic_mean(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    features = pd.DataFrame(
        np.ones((4, len(t32.EXPECTED_FEATURES))), columns=t32.EXPECTED_FEATURES
    )
    target = pd.Series([0.1, 0.2, 0.3, 0.4])
    mask = np.array([True, False, True, False])
    seen: list[tuple[int, tuple[bool, ...]]] = []

    class Model:
        def __init__(self, seed: int) -> None:
            self.seed = seed

        def predict(self, frame: pd.DataFrame) -> np.ndarray:
            return np.full(len(frame), float(self.seed))

    def fake_fit(frame, y, selected, seed):
        seen.append((seed, tuple(selected)))
        return Model(seed)

    monkeypatch.setattr(t32, "_fit_regressor", fake_fit)
    models = t32._fit_ensemble(features, target, mask)
    assert seen == [(seed, tuple(mask)) for seed in t32.SEEDS]
    assert t32._ensemble_predict(models, features).tolist() == [3.0] * 4


def test_lightgbm_model_bytes_replay_predictions() -> None:
    import lightgbm as lgb

    rng = np.random.default_rng(32)
    features = pd.DataFrame(
        rng.normal(size=(240, len(t32.EXPECTED_FEATURES))),
        columns=t32.EXPECTED_FEATURES,
    )
    target = pd.Series(rng.normal(size=len(features)))
    model = t32._fit_regressor(
        features, target, np.ones(len(features), dtype=bool), seed=1
    )
    replay = lgb.Booster(model_str=t32._model_bytes(model).decode("utf-8"))
    assert replay.predict(features) == pytest.approx(model.predict(features))


def _scores(count: int, *, value: float = 1.0) -> pd.Series:
    index = pd.MultiIndex.from_arrays(
        [
            [pd.Timestamp("2021-01-04", tz="UTC")] * count,
            [f"S{i:03d}" for i in range(count)],
        ],
        names=["date", "symbol"],
    )
    return pd.Series(np.full(count, value), index=index, name="score")


@pytest.mark.parametrize(("count", "expected"), [(1, 1), (99, 1), (100, 1), (101, 2)])
def test_daily_rank_rounds_up_one_percent(count: int, expected: int) -> None:
    offers = t32.daily_rank_offers(_scores(count))
    assert len(offers) == expected
    assert offers["daily_k"].unique().tolist() == [expected]


def test_daily_rank_ties_by_symbol_and_drops_nonpositive_or_nan() -> None:
    index = pd.MultiIndex.from_tuples(
        [
            (pd.Timestamp("2021-01-04", tz="UTC"), "B"),
            (pd.Timestamp("2021-01-04", tz="UTC"), "A"),
            (pd.Timestamp("2021-01-04", tz="UTC"), "C"),
        ],
        names=["date", "symbol"],
    )
    tied = t32.daily_rank_offers(pd.Series([1.0, 1.0, np.nan], index=index))
    assert tied.index.get_level_values("symbol").tolist() == ["A"]
    assert t32.daily_rank_offers(pd.Series([0.0, -1.0, np.nan], index=index)).empty


def test_prediction_eligibility_does_not_use_label_values() -> None:
    index = pd.MultiIndex.from_tuples(
        [
            (pd.Timestamp("2021-01-04", tz="UTC"), "A"),
            (pd.Timestamp("2021-01-05", tz="UTC"), "A"),
        ],
        names=["date", "symbol"],
    )
    data = t32.PreparedData(
        panel=pd.DataFrame(index=index),
        features=pd.DataFrame(index=index, columns=t32.EXPECTED_FEATURES),
        labels=pd.DataFrame({"y_net": [np.nan, 999.0]}, index=index),
        resolves=pd.Series(
            [pd.Timestamp("2021-01-20", tz="UTC")] * 2, index=index
        ),
        price_complete=np.array([True, True]),
    )
    first = t32._prediction_mask(data, t32.SELECT)
    data.labels["y_net"] = [-999.0, np.nan]
    assert np.array_equal(first, t32._prediction_mask(data, t32.SELECT))


def _portfolio(trades: int, net_return: float) -> PortfolioResult:
    dates = pd.date_range("2021-01-01", periods=2, tz="UTC")
    rows = [
        Trade(
            symbol=f"S{i}",
            entry_date=dates[0],
            exit_date=dates[1],
            gross_return=net_return + 0.005,
            net_return=net_return,
            notional=0.1,
        )
        for i in range(trades)
    ]
    return PortfolioResult(pd.Series([1.0, 1.1], index=dates), rows)


def test_select_gates_are_strict_except_nonnegative_stress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    index = _scores(1).index
    ctx = SimpleNamespace(
        ensemble_score=_scores(1),
        select_mask=np.array([True]),
        closes=pd.DataFrame(index=pd.date_range("2021-01-01", periods=2, tz="UTC")),
        data=object(),
        descriptor={},
        folds=[{"top_fraction_mean_y_net_positive": True}] * 3,
    )
    empty = pd.DataFrame(index=index)
    monkeypatch.setattr(t32, "_portfolio_window", lambda *args, **kwargs: ctx.closes)
    monkeypatch.setattr(
        t32,
        "_entries_for_window",
        lambda **kwargs: (empty, empty, empty),
    )
    normal = _portfolio(100, 0.01)
    stressed = _portfolio(100, 0.0)
    monkeypatch.setattr(
        t32, "simulate", lambda *args, fee, **kwargs: normal if fee == t32.FEE else stressed
    )
    payload, _ = t32.evaluate_select(ctx)
    assert payload["passed"] is True
    assert payload["conditions"]["stress_expectancy_at_1pct_gte_0"] is True
    monkeypatch.setattr(
        t32, "simulate", lambda *args, fee, **kwargs: _portfolio(100, 0.0)
    )
    payload, _ = t32.evaluate_select(ctx)
    assert payload["passed"] is False
    assert payload["conditions"]["expectancy_at_0_5pct_gt_0"] is False


def test_diagnostic_requires_durable_matching_access_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = tmp_path / "events.jsonl"
    t32._append_event(ledger, "preregistered", {})
    t32._append_event(ledger, "training_started", {})
    select_payload = {"passed": True}
    receipt = t32._append_event(
        ledger,
        "diagnostic_access_started",
        {"select_evaluation_sha256": canonical_sha256(select_payload)},
    )
    monkeypatch.setattr(
        t32,
        "_build_enriched_panel",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("access passed")),
    )
    ctx = SimpleNamespace(members=[])
    with pytest.raises(t32.Trial32Error, match="receipt"):
        t32.evaluate_diagnostic(
            ctx,
            access_event={"event_sha256": "wrong"},
            ledger_path=ledger,
            select_payload=select_payload,
        )
    with pytest.raises(RuntimeError, match="access passed"):
        t32.evaluate_diagnostic(
            ctx,
            access_event=receipt,
            ledger_path=ledger,
            select_payload=select_payload,
        )


@pytest.mark.parametrize(
    ("metrics", "failed"),
    [
        ({"win_rate": 0.40, "expectancy": 1.0, "net_total_return": 1.0, "max_drawdown_magnitude": 0.0}, "win_rate_gt_0_40"),
        ({"win_rate": 1.0, "expectancy": 0.0, "net_total_return": 1.0, "max_drawdown_magnitude": 0.0}, "expectancy_gt_0"),
        ({"win_rate": 1.0, "expectancy": 1.0, "net_total_return": 0.20, "max_drawdown_magnitude": 0.0}, "net_total_return_gt_0_20"),
        ({"win_rate": 1.0, "expectancy": 1.0, "net_total_return": 1.0, "max_drawdown_magnitude": 0.30}, "max_drawdown_magnitude_lt_0_30"),
        ({"win_rate": np.nan, "expectancy": 1.0, "net_total_return": 1.0, "max_drawdown_magnitude": 0.0}, "win_rate_gt_0_40"),
    ],
)
def test_screen_gate_strictness(metrics: dict[str, float], failed: str) -> None:
    result = t32.evaluate_gates(metrics)
    assert result["basic_strategy_success"] is False
    assert result["conditions"][failed] is False
    assert result["decision"] == "screen_fail_not_verdict"
    assert result["not_a_formal_verdict"] is True
    assert result["fdr_eligible"] is False


def _fake_package_members(terminal_state: str) -> dict[str, bytes]:
    expected = t32._expected_package_set(terminal_state) - {"manifest.json"}
    members = {name: b"fixture\n" for name in expected}
    members["result.json"] = canonical_bytes({"terminal_state": terminal_state})
    return members


def test_package_is_atomic_exact_set_and_detects_tamper(tmp_path: Path) -> None:
    destination = tmp_path / "result-package"
    members = _fake_package_members("select_rejected")
    manifest = t32._publish_package(
        destination, members, terminal_state="select_rejected"
    )
    assert set(path.name for path in destination.iterdir()) == set(
        t32.SELECT_REJECTED_PACKAGE_MEMBERS
    )
    assert manifest == t32._verify_package(destination)
    (destination / "identity.json").write_bytes(b"{}\n")
    with pytest.raises(t32.Trial32Error, match="hash mismatch"):
        t32._verify_package(destination)


def test_completed_and_rejected_package_schemas_exclude_or_require_screen() -> None:
    screen = {
        "screen-scores.csv",
        "screen-offers.csv",
        "entry-mask.csv",
        "trade-ledger.csv",
        "daily-equity.csv",
        "raw-metrics.json",
        "gate-evaluation.json",
        "diagnostics.json",
    }
    assert not screen.intersection(t32.SELECT_REJECTED_PACKAGE_MEMBERS)
    assert screen.issubset(t32.COMPLETED_PACKAGE_MEMBERS)
    assert "preflight.json" in t32.SELECT_REJECTED_PACKAGE_MEMBERS


def test_execution_failure_exports_closed_exact_set(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    paths = t32.runtime_paths(runtime)
    paths["root"].mkdir(parents=True)
    paths["preflight"].write_bytes(b"{}\n")
    paths["t3_before"].write_bytes(b"{}\n")
    t32._append_event(paths["ledger"], "preregistered", {})
    t32._append_event(paths["ledger"], "training_started", {})
    t32._append_event(paths["ledger"], "execution_failed", {"reason": "fixture"})
    destination = t32.export_terminal_evidence(
        repo_root=tmp_path, runtime_root=runtime
    )
    assert {path.name for path in destination.iterdir()} == set(
        t32.FAILURE_EVIDENCE_MEMBERS
    )
    manifest = json.loads(
        (destination / "failure-manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["closed_exact_set"] is True
    assert set(manifest["exact_set"]) == set(t32.FAILURE_EVIDENCE_MEMBERS)


def test_trial29_and_trial31_deltas_are_diagnostic_only(tmp_path: Path) -> None:
    source = tmp_path / "comparison.json"
    source.write_bytes(
        canonical_bytes(
            {
                "baseline": {
                    "win_rate": 0.4,
                    "expectancy": 0.01,
                    "net_total_return": 0.2,
                    "max_drawdown_magnitude": 0.1,
                }
            }
        )
    )
    current = {
        "win_rate": 0.5,
        "expectancy": 0.02,
        "net_total_return": 0.3,
        "max_drawdown_magnitude": 0.15,
    }
    value = t32._source_comparison(
        tmp_path,
        Path("comparison.json"),
        reference_key="baseline",
        current_metrics=current,
    )
    assert value["diagnostic_only"] is True
    assert value["delta_trial32_minus_reference"]["win_rate"] == pytest.approx(0.1)
    assert value["refit_performed"] is False


def test_memory_guard_requires_bounded_cgroup_and_oom_priority(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    cgroup = tmp_path / "cgroup"
    (proc / "self").mkdir(parents=True)
    (cgroup / "trial32").mkdir(parents=True)
    (proc / "self/cgroup").write_text("0::/trial32\n", encoding="utf-8")
    (proc / "self/oom_score_adj").write_text("300\n", encoding="utf-8")
    (cgroup / "trial32/memory.high").write_text(str(8 * 1024**3), encoding="utf-8")
    (cgroup / "trial32/memory.max").write_text(str(10 * 1024**3), encoding="utf-8")
    report = t32.verify_memory_guard(cgroup_root=cgroup, proc_root=proc)
    assert report["memory_high"] == 8 * 1024**3
    (cgroup / "trial32/memory.max").write_text("max\n", encoding="utf-8")
    with pytest.raises(t32.Trial32Error, match="MemoryMax"):
        t32.verify_memory_guard(cgroup_root=cgroup, proc_root=proc)


def test_manifest_is_deterministic_for_identical_members(tmp_path: Path) -> None:
    members = _fake_package_members("completed_fail")
    first = t32._publish_package(
        tmp_path / "one", members, terminal_state="completed_fail"
    )
    second = t32._publish_package(
        tmp_path / "two", members, terminal_state="completed_fail"
    )
    assert canonical_sha256(first) == canonical_sha256(second)
    assert (tmp_path / "one/manifest.json").read_bytes() == (
        tmp_path / "two/manifest.json"
    ).read_bytes()


def test_cli_has_no_research_parameter_override() -> None:
    with pytest.raises(SystemExit):
        t32.main(["status", "--top-fraction", "0.10"])
