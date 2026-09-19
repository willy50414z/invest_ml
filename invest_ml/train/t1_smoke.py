"""T1-smoke readiness run over a deterministic train/select-only subset.

This driver proves the full-feature readiness pipeline can mechanically produce
the five audit tables before the formal all-universe T1 run.  It deliberately
loads only the train/select window, never calls adjudication, and never books a
verdict.
"""

from __future__ import annotations

import json
import math
import os
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from invest_ml.adjudicate.provenance import gather_repo_states, sha256_file
from invest_ml.feature.audit import (
    ALL_SOURCES,
    GLOBAL_FILES,
    build_windowed_data_manifest,
)
from invest_ml.feature.build import FeatureSpec, build_features
from invest_ml.feature.enrich import BROKER_OBSERVED, LENDING_OBSERVED, enrich_panel
from invest_ml.feature.enriched import price_chip_feature_spec
from invest_ml.feature.leakage import leakage_audit
from invest_ml.feature.labels import make_labels
from invest_ml.feature.panel import available_symbols
from invest_ml.feature.enrich import full_feature_spec
from invest_ml.train.coverage_gate import (
    DAILY_CONTINUOUS_SOURCES,
    UNKNOWN_DAILY_COVERAGE_STATUS,
    evaluate_coverage_table,
    source_kind,
)
from invest_ml.train.frames import load_universe_frames
from invest_ml.train.holding_cadence import run_holding_cadence_audit
from invest_ml.train.ledger import TrialLedger, feature_spec_id
from invest_ml.train.lending_zero_activity import (
    LendingZeroActivityResolution,
    resolve_audit as resolve_lending_zero_activity_audit,
)
from invest_ml.train.t1_residual_readiness import evaluate_readiness_outcome
from invest_ml.train.supervised import SupervisedSignalModel, proba_scorer
from invest_ml.train.universe_input import (
    FROZEN_UNIVERSE_FILE,
    env_symbol_list,
    resolve_universe,
)

PANEL_START = "2014-06-01"
PANEL_END_EXCLUSIVE = "2022-01-01"
TRAIN_RANGE = ("2015-01-01", "2020-12-31")
SELECT_RANGE = ("2021-02-01", "2021-12-31")
EMBARGO_DAYS = 30

LABEL_HORIZON = 10
LABEL_TP = 0.06
LABEL_SL = 0.03
THRESHOLD_PCT = 95.0
SUBSET_SIZE = 15

RUNS_ROOT = Path("runs/t1_smoke")
LEDGER_PATH = Path("runs/trials.jsonl")

LGBM_PARAMS = dict(
    n_estimators=200,
    learning_rate=0.03,
    num_leaves=15,
    max_depth=4,
    min_child_samples=500,
    reg_lambda=5.0,
    subsample=0.7,
    colsample_bytree=0.7,
    subsample_freq=1,
    class_weight="balanced",
    random_state=7,
    n_jobs=-1,
    verbose=-1,
)

_PASSTHROUGH_OUTPUTS = (
    "margin_usage",
    "short_to_margin",
    "inst_trend_days",
)
_PANEL_PEER_FEATURES = {
    "sector_rs_20",
    "sector_mom_rank_20",
    "peer_pct_ret_20",
    "peer_pct_chip_20",
    "sector_rot_accel",
}
_RAW_REF = {
    "foreign_net_ratio": "foreign_net_chg",
    "total_net_ratio": "total_net_chg",
    "foreign_hold_chg_5": "foreign_hold_ratio",
    "margin_balance_chg_5": "margin_balance",
    "margin_usage": "margin_usage_ratio",
    "short_to_margin": "short_to_margin_ratio",
    "inst_trend_days": "inst_trend_days",
    "fund_roe": "roe",
    "fund_net_margin": "net_margin",
    "fund_revenue_growth": "revenue_growth",
    "fund_debt_to_equity": "debt_to_equity",
    "div_cash_yield": "cash_dividend_earnings_per_share",
    "lending_fee": "lending_txn_fee_w",
    "lending_intensity": "lending_txn_volume",
    "big_holder_pct": "big_holder_pct",
    "big_holder_chg_20": "big_holder_pct",
    "broker_net_norm": "broker_top15_net",
}
_SIDECAREDS = {
    "lending_fee": LENDING_OBSERVED,
    "lending_intensity": LENDING_OBSERVED,
    "broker_net_norm": BROKER_OBSERVED,
}
_DAILY_COVERAGE_COLUMNS = {
    "price": "close",
    "chip": "foreign_net_chg",
    "holding": "big_holder_pct",
}
_WARMUP_OVERRIDES = {
    "ret_1": 1,
    "ret_5": 5,
    "ret_20": 20,
    "bias_20": 20,
    "bias_60": 60,
    "rsi_14": 14,
    "atr_pct_14": 14,
    "macd_hist_norm": 34,
    "bull_struct": 23,
    "bear_struct": 23,
    "broke_prev_high": 38,
    "foreign_hold_chg_5": 5,
    "margin_balance_chg_5": 5,
    "lending_intensity": 60,
    "big_holder_chg_20": 21,
    "broker_net_norm": 60,
    "sector_rot_accel": 25,
}


class T1SmokeError(RuntimeError):
    """The smoke run failed a fail-closed readiness invariant."""


def _tz(ts: str) -> pd.Timestamp:
    return pd.Timestamp(ts, tz="UTC")


def _date_level(idx: pd.Index) -> pd.DatetimeIndex:
    if isinstance(idx, pd.MultiIndex):
        return idx.get_level_values("date")
    if isinstance(idx, pd.DatetimeIndex):
        return idx
    raise T1SmokeError(f"expected a DatetimeIndex date axis, got {type(idx).__name__}")


def _in_range(idx: pd.Index, rng: tuple[str, str]) -> pd.Series:
    d = _date_level(idx)
    lo = _tz(rng[0])
    hi = _tz(rng[1]) + pd.Timedelta("1D")
    return pd.Series((d >= lo) & (d < hi), index=idx)


def _shift_panel_series(panel: pd.DataFrame, column: str, shift: int) -> pd.Series:
    if column not in panel.columns:
        return pd.Series(np.nan, index=panel.index)
    return panel[column].groupby(level="symbol", sort=False).shift(shift)


def select_deterministic_subset(
    members: list[str],
    *,
    data_root: str | Path | None = None,
    subset_size: int = SUBSET_SIZE,
) -> tuple[list[str], dict[str, Any]]:
    broker_avail = sorted(set(members) & set(available_symbols(source="broker", data_root=data_root)))
    if len(broker_avail) < subset_size:
        raise T1SmokeError(
            f"broker coverage intersection has {len(broker_avail)} symbols, "
            f"< {subset_size}; fail closed"
        )
    subset = broker_avail[:subset_size]
    return subset, {
        "subset_selection_method": "sorted(universe ∩ broker_available)[:15]",
        "subset_size": len(subset),
        "subset_symbols": subset,
        "broker_available_count": len(broker_avail),
    }


def _base_lookback(feature_name: str, params: dict[str, Any]) -> int:
    if feature_name in _WARMUP_OVERRIDES:
        return _WARMUP_OVERRIDES[feature_name]
    candidates = [
        int(params[k])
        for k in ("window", "period", "periods", "lookback", "accel")
        if k in params and isinstance(params[k], int)
    ]
    if "lookback" in params and "window" in params:
        return int(params["lookback"]) + int(params["window"])
    if feature_name in _PASSTHROUGH_OUTPUTS:
        return 0
    return max(candidates) if candidates else 0


def warmup_budget(spec: FeatureSpec, columns: list[str]) -> dict[str, int]:
    budgets: dict[str, int] = {}
    for feature in spec.features:
        base = _base_lookback(feature.name, feature.params)
        names = [feature.name]
        if feature.name == "chip_passthrough":
            names = list(_PASSTHROUGH_OUTPUTS)
        for name in names:
            budgets[name] = base + spec.shift
    for col in columns:
        budgets.setdefault(col, spec.shift)
    return budgets


def _warmup_mask(index: pd.MultiIndex, budget: int) -> pd.Series:
    pos = pd.Series(np.arange(len(index)), index=index).groupby(
        level="symbol", sort=False
    ).cumcount()
    return pos < budget


def _first_valid_positions(x: pd.DataFrame, col: str) -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    for sym, series in x[col].groupby(level="symbol", sort=False):
        valid = np.flatnonzero(series.notna().to_numpy())
        out[str(sym)] = int(valid[0]) if len(valid) else None
    return out


def _first_valid_positions_series(series: pd.Series) -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    for sym, part in series.groupby(level="symbol", sort=False):
        valid = np.flatnonzero(part.notna().to_numpy())
        out[str(sym)] = int(valid[0]) if len(valid) else None
    return out


def _select_keys(panel: pd.DataFrame) -> dict[str, tuple[pd.Timestamp, str]]:
    start = _tz(SELECT_RANGE[0])
    out: dict[str, tuple[pd.Timestamp, str]] = {}
    for sym, group in panel.groupby(level="symbol", sort=False):
        dates = group.index.get_level_values("date")
        after = group[dates >= start]
        if not after.empty:
            out[str(sym)] = after.index[0]
    return out


def _status_for(
    col: str,
    key: tuple[pd.Timestamp, str],
    x: pd.DataFrame,
    sidecars: dict[str, pd.Series],
    raws: dict[str, pd.Series],
) -> str:
    val = x[col].get(key, np.nan)
    if pd.notna(val):
        return "available"
    if col in _PANEL_PEER_FEATURES:
        return "panel_peer_gap"
    flag = _SIDECAREDS.get(col)
    if flag is not None:
        observed = sidecars[flag].get(key, np.nan)
        if pd.isna(observed):
            return "source_not_started"
        if float(observed) == 0.0:
            return "in_span_missing"
    raw_col = _RAW_REF.get(col)
    if raw_col is not None and raw_col in raws and pd.isna(raws[raw_col].get(key, np.nan)):
        return "source_not_started"
    return "raw_missing_or_math_nan"


def boundary_warmup_table(
    x: pd.DataFrame,
    panel: pd.DataFrame,
    spec: FeatureSpec,
    budgets: dict[str, int],
) -> dict[str, Any]:
    select_start = _tz(SELECT_RANGE[0])
    sidecars = {
        LENDING_OBSERVED: _shift_panel_series(panel, LENDING_OBSERVED, spec.shift),
        BROKER_OBSERVED: _shift_panel_series(panel, BROKER_OBSERVED, spec.shift),
    }
    raws = {
        raw: _shift_panel_series(panel, raw, spec.shift)
        for raw in sorted(set(_RAW_REF.values()))
    }
    keys = _select_keys(panel)
    rows = []
    for col in x.columns:
        budget = budgets[col]
        statuses = [
            _status_for(col, key, x, sidecars, raws)
            for key in keys.values()
            if key in x.index
        ]
        counts = dict(sorted(Counter(statuses).items()))
        first_valid = _first_valid_positions(x, col)
        raw_col = _RAW_REF.get(col)
        source_first = (
            _first_valid_positions_series(raws[raw_col])
            if raw_col is not None and raw_col in raws
            else {}
        )
        symbol_rows = []
        early_score_rows = 0
        late_listed_rows = 0
        excluded_rows = 0
        bars_before_select = []
        for sym, group in panel.groupby(level="symbol", sort=False):
            symbol = str(sym)
            group_index = group.index
            dates = group_index.get_level_values("date")
            bars = int((dates < select_start).sum())
            bars_before_select.append(bars)
            source_pos = source_first.get(symbol)
            if source_pos is None and raw_col is None:
                source_pos = 0 if len(group_index) else None
            eligible_pos = (
                source_pos + budget if source_pos is not None else None
            )
            eligible_from = (
                dates[eligible_pos]
                if eligible_pos is not None and eligible_pos < len(group_index)
                else None
            )
            values = x[col].reindex(group_index)
            if eligible_from is None:
                early = values.notna()
                excluded = values.index.get_level_values("date") >= select_start
            else:
                early = values.notna() & (
                    values.index.get_level_values("date") < eligible_from
                )
                excluded = (
                    values.index.get_level_values("date") >= select_start
                ) & (values.index.get_level_values("date") < eligible_from)
            early_count = int(early.sum())
            excluded_count = int(excluded.sum())
            early_score_rows += early_count
            excluded_rows += excluded_count
            if bars == 0:
                late_listed_rows += int(len(group_index))
            select_key = keys.get(symbol)
            select_status = (
                _status_for(col, select_key, x, sidecars, raws)
                if select_key is not None and select_key in x.index
                else "no_select_row"
            )
            symbol_rows.append(
                {
                    "symbol": symbol,
                    "source_first_valid": (
                        dates[source_pos].isoformat()
                        if source_pos is not None and source_pos < len(group_index)
                        else None
                    ),
                    "eligible_from": (
                        eligible_from.isoformat() if eligible_from is not None else None
                    ),
                    "bars_before_select": bars,
                    "coverage_status_at_select_start": select_status,
                    "excluded_rows_before_eligible": excluded_count,
                    "early_non_null_rows": early_count,
                }
            )
        understated = [
            sym
            for sym, pos in first_valid.items()
            if pos is not None
            and (pos - (source_first.get(sym) or 0)) > budget
            and sym in keys
            and _status_for(col, keys[sym], x, sidecars, raws) == "available"
        ]
        bars_min = min(bars_before_select) if bars_before_select else 0
        warmup_ok = early_score_rows == 0
        status = next(iter(counts)) if len(counts) == 1 else "mixed"
        ok = warmup_ok and not understated
        rows.append(
            {
                "feature": col,
                "ok": ok,
                "warmup_required_bars": budget,
                "bars_before_select_min": bars_min,
                "warmup_satisfied_before_select": warmup_ok,
                "coverage_status_at_select_start": status,
                "coverage_status_counts": counts,
                "budget_understated": bool(understated),
                "budget_understated_symbols": understated,
                "early_score_rows": early_score_rows,
                "late_listed_rows": late_listed_rows,
                "excluded_rows_before_eligible": excluded_rows,
                "symbol_eligibility": symbol_rows,
            }
        )
    return {"ok": all(r["ok"] for r in rows), "rows": rows}


def apply_eligibility_mask(x: pd.DataFrame, boundary: dict[str, Any]) -> pd.DataFrame:
    """Set feature values before their source-relative eligibility to NaN.

    This never removes a frozen member.  It only prevents a feature from being
    consumed before its own history can satisfy the preregistered warm-up.
    """
    masked = x.copy()
    rows = {str(row["feature"]): row for row in boundary.get("rows", [])}
    if set(rows) != set(map(str, x.columns)):
        raise T1SmokeError("boundary eligibility does not cover every feature")
    for feature in x.columns:
        eligibility = rows[str(feature)].get("symbol_eligibility")
        if not isinstance(eligibility, list):
            raise T1SmokeError(f"boundary eligibility missing for {feature}")
        by_symbol = {str(row["symbol"]): row.get("eligible_from") for row in eligibility}
        for symbol, group in x.groupby(level="symbol", sort=False):
            key = str(symbol)
            if key not in by_symbol:
                raise T1SmokeError(f"boundary eligibility missing for {feature}/{key}")
            eligible_from = by_symbol[key]
            dates = group.index.get_level_values("date")
            if eligible_from is None:
                mask = pd.Series(True, index=group.index)
            else:
                mask = pd.Series(dates < _tz(eligible_from), index=group.index)
            masked.loc[group.index[mask.to_numpy()], feature] = np.nan
    return masked


def coverage_table(
    windowed_manifest: dict[str, Any],
    enriched: pd.DataFrame,
    *,
    window: tuple[str, str] = (PANEL_START, PANEL_END_EXCLUSIVE),
    lending_zero_activity: LendingZeroActivityResolution | None = None,
) -> dict[str, Any]:
    daily_stats: dict[tuple[str, str], dict[str, Any]] = {}
    for sym, group in enriched.groupby(level="symbol", sort=False):
        symbol = str(sym)
        denominator = int(len(group))
        for source, column in _DAILY_COVERAGE_COLUMNS.items():
            if column not in group.columns:
                continue
            observed = int(group[column].notna().sum())
            missing = denominator - observed
            entry = windowed_manifest["symbols"].get(symbol, {}).get(source)
            stats: dict[str, Any] = {
                "denominator": denominator,
                "observed_bars": observed,
                "missing_bars": missing,
            }
            if entry is None or entry.get("first") is None or entry.get("last") is None:
                stats.update(
                    {
                        "coverage_status": UNKNOWN_DAILY_COVERAGE_STATUS,
                        "missing_bars_in_span": None,
                        "out_of_coverage_bars": None,
                    }
                )
            else:
                dates = group.index.get_level_values("date")
                first = _tz(entry["first"])
                last = _tz(entry["last"])
                missing_mask = group[column].isna()
                in_span = (dates >= first) & (dates <= last)
                in_span_missing = int((missing_mask & in_span).sum())
                out_of_coverage = missing - in_span_missing
                stats.update(
                    {
                        "missing_bars_in_span": in_span_missing,
                        "out_of_coverage_bars": out_of_coverage,
                    }
                )
            daily_stats[(symbol, source)] = stats
        for source, flag in (("lending", LENDING_OBSERVED), ("broker", BROKER_OBSERVED)):
            if flag not in group.columns:
                continue
            observed = int((group[flag] == 1.0).sum())
            stats = {
                "denominator": denominator,
                "observed_bars": observed,
                "missing_bars": denominator - observed,
            }
            entry = windowed_manifest["symbols"].get(symbol, {}).get(source)
            if entry is None:
                stats.update(
                    {
                        "coverage_status": UNKNOWN_DAILY_COVERAGE_STATUS,
                        "source_file_absent": True,
                        "missing_bars_in_span": None,
                        "zero_activity_bars_in_span": None,
                        "out_of_coverage_bars": None,
                    }
                )
            elif entry.get("first") is None or entry.get("last") is None:
                stats.update(
                    {
                        "coverage_status": UNKNOWN_DAILY_COVERAGE_STATUS,
                        "source_file_absent": False,
                        "missing_bars_in_span": None,
                        "zero_activity_bars_in_span": None,
                        "out_of_coverage_bars": None,
                    }
                )
            else:
                dates = group.index.get_level_values("date")
                first = _tz(entry["first"])
                last = _tz(entry["last"])
                in_span = (dates >= first) & (dates <= last)
                missing_mask = group[flag].isna()
                zero_activity = group[flag] == 0.0
                stats.update(
                    {
                        "missing_bars_in_span": int((missing_mask & in_span).sum()),
                        "zero_activity_bars_in_span": int((zero_activity & in_span).sum()),
                        "out_of_coverage_bars": int((missing_mask & ~in_span).sum()),
                        "source_file_absent": False,
                    }
                )
            daily_stats[(symbol, source)] = stats

    rows = []
    for sym, by_source in windowed_manifest["symbols"].items():
        for source, entry in by_source.items():
            present = entry is not None
            source_rows = int(entry["rows"]) if entry else 0
            kind = source_kind(source)
            row = {
                "symbol": sym,
                "source": source,
                "present": present,
                "rows": source_rows,
                "first": entry["first"] if entry else None,
                "last": entry["last"] if entry else None,
                "source_kind": kind,
                "gate": source in DAILY_CONTINUOUS_SOURCES,
            }
            if row["source_kind"] == "pit":
                row.update(
                    {
                        "coverage_denominator": None,
                        "observed_bars": None,
                        "coverage_rate": None,
                        "missing_bars": None,
                        "missing_bars_in_span": None,
                        "zero_activity_bars_in_span": None,
                        "out_of_coverage_bars": None,
                        "pit_event_count": source_rows,
                        "first_pit_date": entry["first"] if entry else None,
                        "last_pit_date": entry["last"] if entry else None,
                    }
                )
            elif row["source_kind"] == "event":
                row.update(
                    {
                        "coverage_denominator": None,
                        "observed_bars": None,
                        "coverage_rate": None,
                        "missing_bars": None,
                        "missing_bars_in_span": None,
                        "zero_activity_bars_in_span": None,
                        "out_of_coverage_bars": None,
                        "pit_event_count": None,
                        "first_pit_date": None,
                        "last_pit_date": None,
                    }
                )
            else:
                stats = daily_stats.get((sym, source))
                if stats is None and row["source_kind"] == "daily":
                    row["coverage_status"] = UNKNOWN_DAILY_COVERAGE_STATUS
                elif stats is not None and "coverage_status" in stats:
                    row["coverage_status"] = stats["coverage_status"]
                if stats is not None and "source_file_absent" in stats:
                    row["source_file_absent"] = stats["source_file_absent"]
                denominator = stats["denominator"] if stats else None
                observed = stats["observed_bars"] if stats else None
                row.update(
                    {
                        "coverage_denominator": denominator,
                        "observed_bars": observed,
                        "coverage_rate": (
                            float(observed / denominator)
                            if denominator and observed is not None
                            else None
                        ),
                        "missing_bars": stats["missing_bars"] if stats else None,
                        "missing_bars_in_span": (
                            stats["missing_bars_in_span"] if stats else None
                        ),
                        "zero_activity_bars_in_span": (
                            stats.get("zero_activity_bars_in_span") if stats else None
                        ),
                        "out_of_coverage_bars": (
                            stats["out_of_coverage_bars"] if stats else None
                        ),
                        "pit_event_count": None,
                        "first_pit_date": None,
                        "last_pit_date": None,
                    }
                )
            rows.append(row)
    resolution = lending_zero_activity
    allowed = resolution.symbols if resolution is not None and resolution.ok else frozenset()
    evaluation = evaluate_coverage_table(
        rows,
        window=window,
        lending_zero_activity=allowed,
    )
    updates = {
        (result["symbol"], result["source"]): result
        for result in evaluation["row_results"]
    }
    for row in rows:
        update = updates.get((row["symbol"], row["source"]))
        if update is not None:
            row.update({k: v for k, v in update.items() if k not in {"symbol", "source"}})
    return {
        "ok": evaluation["ok"],
        "rows": rows,
        "violations": evaluation["violations"],
        "excluded_known_absent": evaluation["excluded_known_absent"],
        "lending_zero_activity_passed": evaluation["lending_zero_activity_passed"],
        "lending_zero_activity_audit": (
            resolution.report()
            if resolution is not None
            else LendingZeroActivityResolution(
                ok=False,
                reason="audit_not_resolved",
            ).report()
        ),
        "event_status_by_symbol": evaluation["event_status_by_symbol"],
    }


def nan_table(
    x: pd.DataFrame,
    panel: pd.DataFrame,
    spec: FeatureSpec,
    budgets: dict[str, int],
    boundary: dict[str, Any],
) -> dict[str, Any]:
    sidecars = {
        LENDING_OBSERVED: _shift_panel_series(panel, LENDING_OBSERVED, spec.shift),
        BROKER_OBSERVED: _shift_panel_series(panel, BROKER_OBSERVED, spec.shift),
    }
    raws = {
        raw: _shift_panel_series(panel, raw, spec.shift)
        for raw in sorted(set(_RAW_REF.values()))
    }
    understated = {
        row["feature"]: bool(row["budget_understated"])
        for row in boundary["rows"]
    }
    rows = []
    total = len(x)
    for col in x.columns:
        nan = x[col].isna()
        warm = _warmup_mask(x.index, budgets[col]) & nan
        buckets = {
            "source_out_of_coverage": pd.Series(False, index=x.index),
            "in_span_missing": pd.Series(False, index=x.index),
            "undefined_no_activity": pd.Series(False, index=x.index),
            "raw_missing_or_math_nan": pd.Series(False, index=x.index),
            "panel_peer_gap": pd.Series(False, index=x.index),
            "budget_understated": pd.Series(False, index=x.index),
        }
        remaining = nan & ~warm
        if understated.get(col, False):
            buckets["budget_understated"] = remaining.copy()
        elif col in _PANEL_PEER_FEATURES:
            buckets["panel_peer_gap"] = remaining.copy()
        else:
            flag = _SIDECAREDS.get(col)
            if flag is not None:
                observed = sidecars[flag]
                out = remaining & observed.isna()
                in_span = remaining & (observed == 0.0)
                buckets["source_out_of_coverage"] |= out
                bucket_name = (
                    "undefined_no_activity"
                    if col == "lending_fee"
                    else "in_span_missing"
                )
                buckets[bucket_name] |= in_span
            raw_col = _RAW_REF.get(col)
            if raw_col is not None and raw_col in raws:
                buckets["source_out_of_coverage"] |= (
                    remaining & raws[raw_col].isna() & ~pd.concat(buckets.values(), axis=1).any(axis=1)
                )
            claimed = pd.concat(buckets.values(), axis=1).any(axis=1)
            buckets["raw_missing_or_math_nan"] |= remaining & ~claimed

        claimed = warm | pd.concat(buckets.values(), axis=1).any(axis=1)
        unclassified = nan & ~claimed
        bucket_counts = {name: int(mask.sum()) for name, mask in buckets.items()}
        true_missing = sum(bucket_counts.values())
        rows.append(
            {
                "feature": col,
                "ok": int(unclassified.sum()) == 0,
                "nan_count_total": int(nan.sum()),
                "nan_rate_total": float(nan.mean()) if total else 0.0,
                "nan_count_warmup": int(warm.sum()),
                "nan_rate_warmup": float(warm.sum() / total) if total else 0.0,
                "nan_count_true_missing_or_undefined": int(true_missing),
                "nan_rate_true_missing_or_undefined": (
                    float(true_missing / total) if total else 0.0
                ),
                "buckets": bucket_counts,
                "unclassified": int(unclassified.sum()),
            }
        )
    return {"ok": all(r["ok"] for r in rows), "rows": rows}


def leakage_table(x: pd.DataFrame, spec: FeatureSpec) -> dict[str, Any]:
    report = leakage_audit(
        x,
        train_range=TRAIN_RANGE,
        holdout_range=SELECT_RANGE,
        embargo=f"{EMBARGO_DAYS}D",
        expected_shift=spec.shift,
    )
    report.raise_if_failed(strict=True)
    return {
        "ok": True,
        "audited_boundary": "train_to_select",
        "checks": [
            {
                "name": c.name,
                "passed": c.passed,
                "severity": c.severity,
                "detail": c.detail,
            }
            for c in report.checks
        ],
    }


def fit_readiness_model(
    panel: pd.DataFrame,
    x: pd.DataFrame,
    spec: FeatureSpec,
    *,
    boundary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from lightgbm import LGBMClassifier

    if boundary is not None:
        x = apply_eligibility_mask(x, boundary)
    core_cols = list(build_features(panel, price_chip_feature_spec()).columns)
    labels = make_labels(panel, horizon=LABEL_HORIZON, tp=LABEL_TP, sl=LABEL_SL)
    y = (labels["label"] > 0).astype(int)
    core_complete = x[core_cols].notna().all(axis=1)
    labeled = labels["label"].notna()
    usable = core_complete & labeled

    train_mask = _in_range(x.index, TRAIN_RANGE) & usable
    x_train = x.loc[train_mask, list(x.columns)]
    y_train = y.loc[train_mask]
    pos = int(y_train.sum())
    neg = int(len(y_train) - pos)
    if x_train.empty:
        raise T1SmokeError("training has zero usable rows after the core completeness gate")
    if y_train.nunique(dropna=True) < 2:
        raise T1SmokeError(
            f"training labels need both classes, got pos={pos} neg={neg}"
        )

    estimator = LGBMClassifier(**LGBM_PARAMS)
    estimator.fit(x_train.to_numpy(), y_train.to_numpy())
    scorer = proba_scorer(estimator, positive_label=1)

    select_mask = _in_range(x.index, SELECT_RANGE) & core_complete
    x_select = x.loc[select_mask, list(x.columns)]
    if x_select.empty:
        raise T1SmokeError("select has zero scoreable rows after the core completeness gate")
    scores = np.asarray(scorer(x_select.to_numpy()), dtype=float)
    threshold = float(np.percentile(scores, THRESHOLD_PCT))
    SupervisedSignalModel(
        scorer,
        spec,
        feature_columns=list(x.columns),
        threshold=threshold,
        direction="long",
        required_columns=core_cols,
        scaler=None,
    )
    # Score the already-built feature matrix.  T1-v2 may have applied the
    # per-symbol eligibility mask to this matrix; rebuilding from ``panel``
    # here would silently discard that boundary and permit early entries.
    entry_mask = pd.Series(False, index=x.index, dtype=bool)
    scoreable = core_complete
    if bool(scoreable.any()):
        entry_scores = np.asarray(
            scorer(x.loc[scoreable, list(x.columns)].to_numpy()), dtype=float
        )
        entry_mask.loc[scoreable] = entry_scores >= threshold
    select_entries = int(entry_mask[_in_range(entry_mask.index, SELECT_RANGE)].sum())
    return {
        "ok": True,
        "model_class": "LGBMClassifier",
        "params": LGBM_PARAMS,
        "required_columns": core_cols,
        "feature_columns": list(x.columns),
        "train_rows": int(len(x_train)),
        "train_pos": pos,
        "train_neg": neg,
        "select_rows": int(len(x_select)),
        "threshold_percentile": THRESHOLD_PCT,
        "threshold": threshold,
        "select_entry_count": select_entries,
    }


def _json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_ready(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(v) for v in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        value = float(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    return value


def write_report(report: dict[str, Any], report_path: Path) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(_json_ready(report), indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )


def record_readiness_trial(
    report_path: Path,
    *,
    spec: FeatureSpec,
    readiness: dict[str, Any],
    ledger_path: str | Path = LEDGER_PATH,
) -> None:
    outcome = readiness.get("readiness_outcome")
    if outcome not in {"clean_pass", "qualified_pass"}:
        return
    inner_metric = {
        "kind": "readiness",
        "holdout_look": False,
        "readiness_outcome": outcome,
        "all_ok": bool(readiness.get("all_ok")),
        "audited_boundary": "train_to_select",
        "report_path": str(report_path),
        "report_sha256": sha256_file(report_path),
    }
    if outcome == "qualified_pass":
        inner_metric.update(readiness.get("ledger_fields", {}))
    TrialLedger(ledger_path).record(
        model_class="t1_smoke/lgbm_readiness",
        feature_spec=spec,
        params=LGBM_PARAMS,
        train_range=TRAIN_RANGE,
        select_range=SELECT_RANGE,
        inner_metric=inner_metric,
        notes=(
            "T1-smoke readiness run — not a model-selection trial, "
            "booked=False, hold-out never loaded"
        ),
    )


def run_t1_smoke(
    *,
    data_root: str | Path | None = None,
    runs_root: str | Path = RUNS_ROOT,
    ledger_path: str | Path = LEDGER_PATH,
    run_id: str | None = None,
) -> tuple[dict[str, Any], Path]:
    if os.environ.get("UNIVERSE_DYNAMIC_N"):
        raise T1SmokeError("T1-smoke refuses UNIVERSE_DYNAMIC_N; use the frozen universe")
    universe_file = os.environ.get("UNIVERSE_FILE")
    if universe_file and Path(universe_file).resolve() != FROZEN_UNIVERSE_FILE.resolve():
        raise T1SmokeError(
            "T1-smoke refuses UNIVERSE_FILE overrides; use "
            f"{FROZEN_UNIVERSE_FILE}"
        )

    spec = full_feature_spec()
    selection = resolve_universe(
        context="t1_smoke",
        universe_file=FROZEN_UNIVERSE_FILE,
        data_root=data_root,
    )
    subset, subset_meta = select_deterministic_subset(
        selection.members, data_root=data_root
    )
    loaded = load_universe_frames(
        subset,
        (PANEL_START, PANEL_END_EXCLUSIVE),
        require_chip=True,
        min_bars=0,
        data_root=data_root,
    ).require_complete(
        allow_missing=env_symbol_list("ALLOW_MISSING"),
        context="t1_smoke panel",
    )
    panel = loaded.to_panel()
    if panel.empty:
        raise T1SmokeError("panel is empty")
    if _date_level(panel.index).max() >= _tz(PANEL_END_EXCLUSIVE):
        raise T1SmokeError("panel includes rows at or after PANEL_END_EXCLUSIVE")

    enriched = enrich_panel(
        panel,
        window=(PANEL_START, PANEL_END_EXCLUSIVE),
        data_root=data_root,
    )
    x = build_features(enriched, spec)
    budgets = warmup_budget(spec, list(x.columns))
    windowed = build_windowed_data_manifest(
        subset,
        (PANEL_START, PANEL_END_EXCLUSIVE),
        data_root=data_root,
        sources=ALL_SOURCES,
        global_files=GLOBAL_FILES,
    )
    repos = [asdict(s) for s in gather_repo_states()]
    manifest = {
        "universe_verification": {
            "source": selection.source,
            "name": selection.name,
            "member_count": len(selection.members),
            "combined_sha256": selection.combined_sha256,
            "path": selection.path,
            "verified": selection.verified,
            "scope_note": "frozen universe verification hash is full-history price/chip integrity, not the smoke read window",
        },
        "windowed_source_fingerprint": windowed,
        "feature_spec_id": feature_spec_id(spec),
        "repos": repos,
        **subset_meta,
    }
    lending_zero_activity = resolve_lending_zero_activity_audit(
        universe=selection,
        window=(PANEL_START, PANEL_END_EXCLUSIVE),
    )
    coverage = coverage_table(
        windowed,
        enriched,
        window=(PANEL_START, PANEL_END_EXCLUSIVE),
        lending_zero_activity=lending_zero_activity,
    )
    boundary = boundary_warmup_table(x, enriched, spec, budgets)
    nans = nan_table(x, enriched, spec, budgets, boundary)
    leakage = leakage_table(x, spec)

    report_path = (
        Path(runs_root)
        / (run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
        / "report.json"
    )
    report: dict[str, Any] = {
        "schema": "invest_ml.t1_smoke/v2",
        "all_ok": False,
        "gate_tables": [
            "coverage",
            "nan",
            "leakage",
            "boundary_warmup",
            "training",
        ],
        "informational_tables": ["manifest"],
        "panel_window": [PANEL_START, PANEL_END_EXCLUSIVE],
        "train_range": list(TRAIN_RANGE),
        "select_range": list(SELECT_RANGE),
        "embargo_days": EMBARGO_DAYS,
        "holdout_look": False,
        "booked": False,
        "readiness_outcome": None,
        "residual_gate": {"ok": None, "reason": "not_evaluated"},
        "manifest": manifest,
        "coverage": coverage,
        "nan": nans,
        "leakage": leakage,
        "boundary_warmup": boundary,
    }
    try:
        training = fit_readiness_model(enriched, x, spec)
    except Exception as exc:
        report["training"] = {"ok": False, "error": str(exc)}
        report["blocked_at"] = "training"
        write_report(report, report_path)
        raise

    report["training"] = training
    report["all_ok"] = all(
        bool(report[name]["ok"])
        for name in report["gate_tables"]
    )
    if report["all_ok"]:
        readiness = evaluate_readiness_outcome(report, {})
    else:
        holding_cadence_audit = run_holding_cadence_audit(
            selection.members,
            (PANEL_START, PANEL_END_EXCLUSIVE),
            data_root=data_root,
            universe_selection=selection,
        )
        report["holding_cadence_residual_audit"] = {
            "schema": holding_cadence_audit["schema"],
            "ok": holding_cadence_audit["ok"],
            "window": holding_cadence_audit["window"],
            "symbol_count": holding_cadence_audit["symbol_count"],
            "classification_counts": holding_cadence_audit["classification_counts"],
            "excluded_known_absent": holding_cadence_audit["excluded_known_absent"],
            "violations": holding_cadence_audit["violations"],
        }
        readiness = evaluate_readiness_outcome(report, holding_cadence_audit)
    report["readiness_outcome"] = readiness["readiness_outcome"]
    report["residual_gate"] = readiness["residual_gate"]
    write_report(report, report_path)
    record_readiness_trial(report_path, spec=spec, readiness=readiness, ledger_path=ledger_path)
    return report, report_path


def main() -> None:
    report, report_path = run_t1_smoke()
    payload = {**report, "report_path": str(report_path)}
    print("=== RESULT_JSON_BEGIN ===")
    print(json.dumps(_json_ready(payload), indent=2, sort_keys=True, ensure_ascii=False))
    print("=== RESULT_JSON_END ===")


if __name__ == "__main__":
    main()
