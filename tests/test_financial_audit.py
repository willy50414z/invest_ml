"""Outcome-blind financial feasibility contract."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from invest_ml.train import financial_audit as audit


def _qualified_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        owner = _qualified_name(node.value)
        return f"{owner}.{node.attr}" if owner else node.attr
    return ""


def _source_frames(
    *,
    statement_announce: str = "2021-05-15",
    ratio_announce: str = "2021-05-15",
) -> dict[str, pd.DataFrame]:
    statement = pd.DataFrame(
        {
            "date": ["2021-03-31"],
            "symbol": ["A"],
            "announce_date": [statement_announce],
        }
    )
    ratios = pd.DataFrame(
        {
            "date": ["2021-03-31"],
            "symbol": ["A"],
            "announce_date": [ratio_announce],
            "roe": [10.0],
            "net_margin": [20.0],
            "revenue_growth": [5.0],
            "debt_to_equity": [30.0],
        }
    )
    dividends = pd.DataFrame(
        {
            "date": ["2021-07-01"],
            "symbol": ["A"],
            "announce_date": ["2021-06-01"],
            "cash_dividend_earnings_per_share": [2.0],
        }
    )
    return {
        "financial_statements": statement,
        "financial_ratios": ratios,
        "dividends": dividends,
    }


def _paths(tmp_path: Path) -> dict[str, Path]:
    paths = {}
    for source in audit.SOURCE_REQUIRED_COLUMNS:
        path = tmp_path / source / "A.feather"
        path.parent.mkdir(parents=True)
        path.write_bytes(source.encode("utf-8"))
        paths[source] = path
    return paths


def test_audit_module_has_no_outcome_dependency() -> None:
    tree = ast.parse(Path(audit.__file__).read_text(encoding="utf-8"))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    imported.update(
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    )
    forbidden = ("labels", "portfolio", "mvp_run", "trial26", "trial27")
    assert not any(any(token in module for token in forbidden) for module in imported)

    called = {
        _qualified_name(node.func)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    forbidden_calls = {
        "adjudicate_external_signal",
        "compute_metrics",
        "compute_outcomes",
        "evaluate_context",
        "fit",
        "make_labels",
        "predict",
        "predict_proba",
        "prepare_context",
        "score",
        "simulate",
    }
    assert not {
        name for name in called if name.rsplit(".", 1)[-1] in forbidden_calls
    }


def test_cross_source_announcement_mismatch_fails_closed(tmp_path: Path) -> None:
    report = audit.validate_symbol_sources(
        "A",
        _source_frames(ratio_announce="2021-05-16"),
        paths=_paths(tmp_path),
    )

    assert report["ok"] is False
    assert any(
        row["reason"] == "cross_source_announce_date_mismatch"
        for row in report["violations"]
    )


@pytest.mark.parametrize("source", list(audit.SOURCE_REQUIRED_COLUMNS))
def test_duplicate_natural_key_fails_without_dedupe(
    tmp_path: Path,
    source: str,
) -> None:
    frames = _source_frames()
    frames[source] = pd.concat([frames[source], frames[source]], ignore_index=True)

    report = audit.validate_symbol_sources("A", frames, paths=_paths(tmp_path))

    assert report["ok"] is False
    assert any(
        row["source"] == source and row["reason"] == "duplicate_natural_key"
        for row in report["violations"]
    )


def test_non_trading_announcement_maps_then_shifts_one_more_bar() -> None:
    trading = pd.DatetimeIndex(
        ["2021-05-14", "2021-05-17", "2021-05-18"], tz="UTC"
    )
    available = audit.pit_available_on(pd.Series(["2021-05-15"]), trading)

    assert available[0] == pd.Timestamp("2021-05-18", tz="UTC")


def test_eligible_denominator_never_needs_label_or_followup() -> None:
    dates = pd.date_range("2021-01-01", periods=3, freq="D", tz="UTC")
    index = pd.MultiIndex.from_product([dates, ["A"]], names=["date", "symbol"])
    panel = pd.DataFrame({"open": [10.0, 11.0, 12.0]}, index=index)
    price = pd.DataFrame({"p": [1.0, 1.0, 1.0]}, index=index)
    descriptor = {"membership": {"2021": ["A"]}}

    eligible = audit.eligible_denominator(panel, price, descriptor)

    assert eligible.tolist() == [True, True, False]
    assert "label" not in panel and "exit_offset" not in panel


def test_financial_nan_does_not_remove_price_eligible_row() -> None:
    dates = pd.date_range("2021-01-01", periods=3, freq="D", tz="UTC")
    index = pd.MultiIndex.from_product([dates, ["A"]], names=["date", "symbol"])
    panel = pd.DataFrame({"open": [10.0, 11.0, 12.0]}, index=index)
    price = pd.DataFrame({"p": [1.0, 1.0, 1.0]}, index=index)
    financial = pd.Series([np.nan, 10.0, np.nan], index=index)

    eligible = audit.eligible_denominator(
        panel, price, {"membership": {"2021": ["A"]}}
    )

    assert eligible.tolist() == [True, True, False]
    assert financial[eligible].isna().sum() == 1


def test_audit_artifact_is_append_only_and_non_trial(tmp_path: Path) -> None:
    record = {
        "schema": audit.SCHEMA,
        "created_at": "20260909T000000Z",
        "counts_as_trial": False,
        "decision": "data_feasibility_fail",
    }
    path = audit.write_audit_artifact(record, root=tmp_path)

    assert json.loads(path.read_text(encoding="utf-8"))["counts_as_trial"] is False
    with pytest.raises(audit.FinancialAuditError, match="already exists"):
        audit.write_audit_artifact(record, root=tmp_path)


def test_fixed_windows_and_features_are_not_cli_options() -> None:
    assert audit.ENRICH_WINDOW == ("2013-08-19", "2024-01-01")
    assert audit.SEGMENTS == {
        "train": ("2015-01-01", "2021-01-01"),
        "select": ("2021-01-01", "2022-01-01"),
        "screen": ("2022-02-01", "2024-01-01"),
    }
    assert audit.FINANCIAL_FEATURES == (
        "fund_roe",
        "fund_net_margin",
        "fund_revenue_growth",
        "fund_debt_to_equity",
        "div_cash_yield",
    )
