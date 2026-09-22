from __future__ import annotations

import ast
from contextlib import nullcontext
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_ml.feature.enrich import financial_level_feature_spec
from invest_ml.feature.trial31_financial import (
    financial_dynamics_feature_spec,
    prepare_financial_events,
)
from invest_ml.train import trial31_financial_audit as audit
from invest_ml.train import trial31_financial_dynamics as t31


TRIAL29_FEATURES = (
    "ret_1",
    "ret_5",
    "ret_20",
    "bias_20",
    "bias_60",
    "rsi_14",
    "atr_pct_14",
    "macd_hist_norm",
    "bull_struct",
    "bear_struct",
    "broke_prev_high",
    "fund_roe",
    "fund_net_margin",
    "fund_revenue_growth",
    "fund_debt_to_equity",
    "div_cash_yield",
)
TRIAL31_EXTRA = (
    "fund_roa",
    "fund_gross_margin",
    "fund_operating_margin",
    "fund_op_income_growth",
    "fund_net_income_growth",
    "fund_cash_flow_ratio",
    "fund_debt_ratio",
    "fund_interest_coverage",
    "fund_roe_qoq_delta",
    "fund_gross_margin_qoq_delta",
    "fund_operating_margin_qoq_delta",
    "fund_debt_ratio_qoq_delta",
)


def _events() -> pd.DataFrame:
    dates = pd.to_datetime(
        ["2020-03-31", "2020-06-30", "2020-12-31", "2021-03-31"], utc=True
    )
    return pd.DataFrame(
        {
            "announce_date": pd.to_datetime(
                ["2020-05-15", "2020-08-14", "2021-03-01", "2021-02-15"],
                utc=True,
            ),
            "roe": [1.0, 3.0, 7.0, 8.0],
            "gross_margin": [10.0, 13.0, 17.0, 19.0],
            "operating_margin": [5.0, 7.0, 9.0, 10.0],
            "debt_ratio": [50.0, 48.0, 47.0, 45.0],
        },
        index=dates,
    )


def test_trial29_feature_contract_remains_exact_and_trial31_appends_12() -> None:
    old = financial_level_feature_spec()
    new = financial_dynamics_feature_spec()
    assert old.shift == new.shift == 1
    assert tuple(feature.name for feature in old.features) == TRIAL29_FEATURES
    assert tuple(feature.name for feature in new.features) == (
        TRIAL29_FEATURES + TRIAL31_EXTRA
    )


def test_quarter_delta_requires_gap_and_causal_announce_order() -> None:
    result = prepare_financial_events(_events())
    assert np.isnan(result.iloc[0]["roe_qoq_delta"])
    assert result.iloc[1]["roe_qoq_delta"] == 2.0
    assert result.iloc[1]["gross_margin_qoq_delta"] == 3.0
    assert result.iloc[1]["operating_margin_qoq_delta"] == 2.0
    assert result.iloc[1]["debt_ratio_qoq_delta"] == -2.0
    assert np.isnan(result.iloc[2]["roe_qoq_delta"])  # 184-day missing quarter
    assert np.isnan(result.iloc[3]["roe_qoq_delta"])  # current announced before prior


def test_quarter_delta_converts_nonfinite_and_missing_columns_to_nan() -> None:
    frame = _events().iloc[:2].copy()
    frame.loc[frame.index[-1], "roe"] = np.inf
    frame = frame.drop(columns=["gross_margin"])
    result = prepare_financial_events(frame)
    assert np.isnan(result.iloc[-1]["roe"])
    assert np.isnan(result.iloc[-1]["roe_qoq_delta"])
    assert result["gross_margin"].isna().all()
    assert result["gross_margin_qoq_delta"].isna().all()


def _projection_frames() -> tuple[pd.DataFrame, pd.DataFrame]:
    statements = pd.DataFrame(
        {
            "company_id": ["A", "A"],
            "period_end_date": pd.to_datetime(["2020-03-31", "2020-06-30"]),
            "announce_date": pd.to_datetime(["2020-05-15", "2020-08-14"]),
        }
    )
    ratios = statements.copy()
    for i, field in enumerate(audit.RAW_RATIO_FIELDS):
        ratios[field] = [float(i), np.nan if field == "interest_coverage" else float(i + 1)]
    return statements, ratios


def _as_feather(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.rename(
        columns={"company_id": "symbol", "period_end_date": "date"}
    )


def test_projection_audit_accepts_equal_native_nan() -> None:
    statements, ratios = _projection_frames()
    report = audit.compare_projections(
        statements,
        ratios,
        _as_feather(statements),
        _as_feather(ratios),
    )
    assert report["decision"] == "go"
    assert report["reasons"] == []
    assert report["stats"]["db_ratios"]["native_nan"]["interest_coverage"] == 1


def test_projection_audit_fails_on_missing_file_duplicate_and_value_drift() -> None:
    statements, ratios = _projection_frames()
    duplicate = pd.concat([statements, statements.iloc[[0]]], ignore_index=True)
    feather_ratios = _as_feather(ratios)
    feather_ratios.loc[0, "roa"] = 999.0
    report = audit.compare_projections(
        statements,
        ratios,
        _as_feather(duplicate),
        feather_ratios,
        missing_files={"financial_ratios": ["B"]},
    )
    assert report["decision"] == "no_go"
    assert set(report["reasons"]) >= {
        "projection_contract_violation",
        "missing_feather_files",
        "statement_projection_mismatch",
        "ratio_projection_mismatch",
    }


def test_audit_module_has_no_outcome_pipeline_imports() -> None:
    tree = ast.parse(Path(audit.__file__).read_text(encoding="utf-8"))
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
        elif isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
    assert not any(
        name.startswith(
            (
                "invest_ml.feature.labels",
                "invest_ml.train.portfolio",
                "invest_ml.train.financial_screen",
                "research_workflow_v3",
            )
        )
        for name in imported
    )


def test_preregistration_contract_is_closed_to_one_28_feature_candidate() -> None:
    value = t31.expected_preregistration(
        audit_sha256="a" * 64, trial29_result_sha256="b" * 64
    )
    assert value["trial_count"] == "30 -> 31"
    assert value["features"]["order"] == list(TRIAL29_FEATURES + TRIAL31_EXTRA)
    assert value["features"]["count"] == 28
    assert value["features"]["shift"] == 1
    assert value["model"]["seeds"] == list(t31.SEEDS)
    assert value["model"]["parameter_search_permitted"] is False
    assert value["model"]["threshold"] == {"source": "select_only", "quantile": 0.99}
    assert value["execution"]["formal_run_limit"] == 1
    assert set(value["gates"]) == {
        "only_four_basic_gates",
        "win_rate",
        "expectancy",
        "net_total_return",
        "max_drawdown_magnitude",
    }


def test_preregistration_identity_drift_fails_closed(tmp_path: Path) -> None:
    audit_path = tmp_path / t31.DEFAULT_AUDIT_RELATIVE
    trial29_path = tmp_path / t31.TRIAL29_RESULT_RELATIVE
    audit_report = {
        "schema": audit.SCHEMA,
        "decision": "go",
        "holdout_look": False,
        "forbidden_inputs_read": [],
    }
    audit_report["report_sha256"] = audit.canonical_sha256(audit_report)
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_bytes(audit.canonical_bytes(audit_report))
    trial29_path.parent.mkdir(parents=True, exist_ok=True)
    trial29_path.write_text("frozen\n", encoding="utf-8")
    value = t31.expected_preregistration(
        audit_sha256=audit.sha256_file(audit_path),
        trial29_result_sha256=audit.sha256_file(trial29_path),
    )
    value["features"]["count"] = 27
    value["self_sha256"] = audit.canonical_sha256(
        {key: item for key, item in value.items() if key != "self_sha256"}
    )
    prereg_path = tmp_path / t31.PREREGISTRATION_RELATIVE
    prereg_path.parent.mkdir(parents=True, exist_ok=True)
    prereg_path.write_bytes(audit.canonical_bytes(value))
    with pytest.raises(t31.Trial31Error, match="differs from constants"):
        t31.validate_preregistration(tmp_path)


def test_dirty_tree_fails_before_outcome_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        t31,
        "_git",
        lambda root, *args: " M invest_ml/feature/enrich.py"
        if args[0] == "status"
        else "",
    )
    with pytest.raises(t31.Trial31Error, match="clean worktree"):
        t31._require_clean_committed(tmp_path)


@pytest.mark.parametrize(
    ("metrics", "failed"),
    [
        (
            {
                "win_rate": 0.40,
                "expectancy": 0.01,
                "net_total_return": 0.21,
                "max_drawdown_magnitude": 0.29,
            },
            "win_rate_gt_0_40",
        ),
        (
            {
                "win_rate": 0.41,
                "expectancy": 0.0,
                "net_total_return": 0.21,
                "max_drawdown_magnitude": 0.29,
            },
            "expectancy_gt_0",
        ),
        (
            {
                "win_rate": 0.41,
                "expectancy": 0.01,
                "net_total_return": 0.20,
                "max_drawdown_magnitude": 0.29,
            },
            "net_total_return_gt_0_20",
        ),
        (
            {
                "win_rate": 0.41,
                "expectancy": 0.01,
                "net_total_return": 0.21,
                "max_drawdown_magnitude": 0.30,
            },
            "max_drawdown_magnitude_lt_0_30",
        ),
    ],
)
def test_gate_boundaries_are_strict(metrics: dict[str, float], failed: str) -> None:
    result = t31.evaluate_gates(metrics)
    assert result["terminal_state"] == "completed_fail"
    assert result["conditions"][failed] is False
    assert len(result["conditions"]) == 4


@pytest.mark.parametrize("value", [None, np.nan, np.inf, -np.inf])
def test_nonfinite_gate_value_fails_closed(value: float | None) -> None:
    result = t31.evaluate_gates(
        {
            "win_rate": value,
            "expectancy": 0.01,
            "net_total_return": 0.21,
            "max_drawdown_magnitude": 0.29,
        }
    )
    assert result["terminal_state"] == "completed_fail"
    assert result["raw_metrics"]["win_rate"] is None


def test_gate_pass_ignores_diagnostics() -> None:
    result = t31.evaluate_gates(
        {
            "win_rate": 0.4001,
            "expectancy": 0.0001,
            "net_total_return": 0.2001,
            "max_drawdown_magnitude": 0.2999,
            "cagr": -999.0,
        }
    )
    assert result["basic_strategy_success"] is True
    assert result["decision"] == "screen_pass_not_verdict"


def test_price_population_retains_native_nan_financial_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dates = pd.to_datetime(
        ["2019-01-02", "2020-01-02", "2021-01-04", "2022-01-03"], utc=True
    )
    index = pd.MultiIndex.from_arrays(
        [dates, ["A"] * len(dates)], names=["date", "symbol"]
    )
    panel = pd.DataFrame({"close": [10.0, 11.0, 12.0, 13.0]}, index=index)
    price = pd.DataFrame({"price": [1.0] * len(index)}, index=index)
    candidate = pd.DataFrame(
        1.0, index=index, columns=list(t31.EXPECTED_FEATURES)
    )
    candidate.loc[index[1], "fund_roa"] = np.nan
    labels = pd.DataFrame(
        {"label": [1.0] * len(index), "exit_offset": [2.0] * len(index)},
        index=index,
    )
    products = iter((price, candidate))
    monkeypatch.setattr(t31, "build_features", lambda *args: next(products))
    monkeypatch.setattr(t31, "make_labels", lambda *args, **kwargs: labels)
    monkeypatch.setattr(
        t31,
        "resolution_dates",
        lambda *args, **kwargs: pd.Series(dates, index=index),
    )
    masks = iter(
        (
            np.array([True, False, False, False]),
            np.array([False, False, True, False]),
            np.array([False, False, False, True]),
        )
    )
    monkeypatch.setattr(t31, "segment_mask", lambda *args: next(masks))
    joined, *_ = t31.prepare_rows(panel)
    assert len(joined) == 4
    assert np.isnan(joined.loc[index[1], "fund_roa"])
    assert tuple(joined.loc[:, list(t31.EXPECTED_FEATURES)].columns) == t31.EXPECTED_FEATURES


def test_five_seed_ensemble_is_arithmetic_mean(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dates = pd.to_datetime(["2019-01-02", "2021-01-04", "2022-01-03"], utc=True)
    index = pd.MultiIndex.from_arrays(
        [dates, ["A"] * len(dates)], names=["date", "symbol"]
    )
    panel = pd.DataFrame({"close": [10.0, 11.0, 12.0]}, index=index)
    joined = pd.DataFrame(1.0, index=index, columns=list(t31.EXPECTED_FEATURES))
    joined["label"] = [1.0, -1.0, 1.0]
    joined["exit_offset"] = 2.0
    train = np.array([True, False, False])
    select = np.array([False, True, False])
    screen = np.array([False, False, True])

    class Model:
        def __init__(self, probability: float) -> None:
            self.probability = probability

        def predict_proba(self, features: pd.DataFrame) -> np.ndarray:
            values = np.full(len(features), self.probability)
            return np.column_stack([1.0 - values, values])

    probabilities = iter([0.1, 0.2, 0.3, 0.4, 0.5])
    monkeypatch.setattr(t31, "union_members", lambda descriptor: ["A"])
    monkeypatch.setattr(t31, "build_panel", lambda *args, **kwargs: panel)
    monkeypatch.setattr(
        t31, "enrich_financial_dynamics_panel", lambda frame, **kwargs: frame
    )
    monkeypatch.setattr(
        t31, "prepare_rows", lambda frame: (joined, train, select, screen)
    )
    monkeypatch.setattr(
        t31, "_fit_predict", lambda *args, **kwargs: Model(next(probabilities))
    )
    monkeypatch.setattr(t31, "frozen_identity", lambda descriptor: {})
    context = t31.prepare_context({"membership": {2022: ["A"]}})
    np.testing.assert_allclose(context.ensemble_score.to_numpy(), 0.3)
    assert context.seed_scores.shape == (5, 3)


def test_ledger_hash_chain_is_terminal_and_tamper_evident(tmp_path: Path) -> None:
    ledger = tmp_path / "events.jsonl"
    t31._append_event(ledger, "preregistered", {"outcome_accessed": False})
    t31._append_event(ledger, "outcome_access_started", {"retry": False})
    t31._append_event(ledger, "completed_fail", {"retry": False})
    assert [event["state"] for event in t31.read_events(ledger)] == [
        "preregistered",
        "outcome_access_started",
        "completed_fail",
    ]
    with pytest.raises(t31.Trial31Error, match="illegal"):
        t31._append_event(ledger, "outcome_access_started", {})

    rows = ledger.read_text(encoding="utf-8").splitlines()
    event = json.loads(rows[0])
    event["details"]["outcome_accessed"] = True
    rows[0] = json.dumps(event)
    ledger.write_text("\n".join(rows) + "\n", encoding="utf-8")
    with pytest.raises(t31.Trial31Error, match="hash mismatch"):
        t31.read_events(ledger)


def _package_members() -> dict[str, bytes]:
    return {
        name: (
            b"a,b\n1,2\n"
            if name.endswith(".csv")
            else b"model\n" if name.endswith(".txt") else audit.canonical_bytes({"name": name})
        )
        for name in t31.PACKAGE_MEMBERS - {"manifest.json"}
    }


def test_package_is_atomic_closed_hash_bound_and_idempotent(tmp_path: Path) -> None:
    package = tmp_path / "package"
    members = _package_members()
    first = t31._publish_package(package, members)
    second = t31._publish_package(package, members)
    assert first == second
    assert {path.name for path in package.iterdir()} == t31.PACKAGE_MEMBERS
    (package / "extra").mkdir()
    with pytest.raises(t31.Trial31Error, match="exact-set"):
        t31._verify_package(package)


def test_existing_different_package_is_never_overwritten(tmp_path: Path) -> None:
    package = tmp_path / "package"
    members = _package_members()
    t31._publish_package(package, members)
    changed = dict(members)
    changed["raw-metrics.json"] = audit.canonical_bytes({"changed": True})
    with pytest.raises(t31.Trial31Error, match="differs"):
        t31._publish_package(package, changed)


def test_driver_rejects_prospective_booking_and_trial30_window(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text(
        "from invest_ml.train.t3_v2_execution import execute\n"
        "book_external_portfolio()\n"
        "START = '2024-04-01'\n",
        encoding="utf-8",
    )
    with pytest.raises(t31.Trial31Error, match="forbidden"):
        t31.verify_runtime_isolation(bad)
    result = t31.verify_runtime_isolation()
    assert result["prospective_or_booking_calls"] == 0
    assert result["trial30_window_literals"] == 0


def test_t3_tree_manifest_is_byte_stable_and_detects_change(tmp_path: Path) -> None:
    root = tmp_path / "t3"
    root.mkdir()
    (root / "state.json").write_text("{}\n", encoding="utf-8")
    before = t31._tree_manifest(root)
    assert t31._tree_manifest(root) == before
    (root / "state.json").write_text('{"changed":true}\n', encoding="utf-8")
    assert t31._tree_manifest(root) != before


def test_outcome_exception_is_terminal_and_cannot_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = tmp_path / "runtime"
    paths = t31.runtime_paths(runtime)
    t3 = {"root": "t3-v2-prospective", "files": {}}
    t3["sha256"] = t31._payload_sha(t3)
    report = {
        "schema": t31.PREFLIGHT_SCHEMA,
        "t3_v2_before": t3,
        "identity": {},
        "descriptor": {},
        "sha256": "placeholder",
    }
    report["sha256"] = t31._payload_sha(report)
    paths["preflight"].parent.mkdir(parents=True, exist_ok=True)
    paths["preflight"].write_bytes(audit.canonical_bytes(report))
    paths["t3_before"].write_bytes(audit.canonical_bytes(t3))
    t31._append_event(paths["ledger"], "preregistered", {})
    monkeypatch.setattr(t31, "_require_clean_committed", lambda root: "f" * 40)
    monkeypatch.setattr(t31, "Trial31Lock", lambda root: nullcontext())
    monkeypatch.setattr(t31, "_assert_runtime_isolation", lambda: None)
    monkeypatch.setattr(t31, "verify_runtime_isolation", lambda path: {})
    monkeypatch.setattr(t31, "_tree_manifest", lambda root: t3)
    monkeypatch.setattr(
        t31,
        "prepare_context",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    with pytest.raises(RuntimeError, match="boom"):
        t31.execute_once(repo_root=tmp_path, runtime_root=runtime)
    assert [event["state"] for event in t31.read_events(paths["ledger"])] == [
        "preregistered",
        "outcome_access_started",
        "execution_failed",
    ]
    with pytest.raises(t31.Trial31Error, match="requires exactly"):
        t31.execute_once(repo_root=tmp_path, runtime_root=runtime)
