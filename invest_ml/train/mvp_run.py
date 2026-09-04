"""MVP portfolio screen over a point-in-time liquidity tier.

This is an **inner-loop screen, not a verdict**.  It produces no p-value, no
null pool and no FDR entry; every record it writes carries ``not_a_verdict``.
Its only job is to answer "is there anything here worth adjudicating?" before
the expensive machinery is pointed at it.

Retention is the point
----------------------
The first version of this runner lived in a scratch directory and was lost
along with all nine of its records — which meant nine trials had been spent and
none of them could be replayed or even counted.  So every run writes a record
under ``notes/mvp-runs/`` carrying the code commit, the input data digest, the
full config and its short hash, and the per-gate verdicts.  Timestamps are
compact UTC (``20260903T120000Z``) on purpose: ``holdout_audit`` scans
``notes/**`` line by line for ISO dates, and an expanded timestamp would turn
every record into an unclassified audit candidate.

Point-in-time membership
------------------------
A tier's membership changes every year.  A signal is only tradeable in a year
in which its symbol is actually a member, so the union of members is loaded for
frames but filtered per calendar year before entries reach the book.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pandas as pd

from invest_ml.feature.build import build_features, default_feature_spec
from invest_ml.feature.labels import make_labels
from invest_ml.feature.panel import build_panel
from invest_ml.feature.pit_universe import union_members

REPO_ROOT = Path(__file__).resolve().parents[2]
RECORDS_ROOT = REPO_ROOT / "notes" / "mvp-runs"

#: Pre-registered 2026-09-03, before any tier result was seen.  Do not tune.
GATES = {
    "min_cagr": 0.10,
    "max_drawdown": -0.20,
    "stress_fee": 0.010,
}


class MvpRunError(RuntimeError):
    """The screen cannot be run or recorded honestly."""


@dataclass(frozen=True)
class Window:
    start: str
    end: str

    def as_dict(self) -> dict[str, str]:
        # Structured pair, never "a~b": a range string reads as one ISO token
        # pair to the audit and becomes a candidate needing human attestation.
        return {"start": self.start, "end": self.end}

    def mask(self, dates: pd.Index) -> np.ndarray:
        lo = pd.Timestamp(self.start, tz="UTC")
        hi = pd.Timestamp(self.end, tz="UTC")
        return (dates >= lo) & (dates <= hi)


def _compact_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


#: Paths whose state bears on whether a screen result can be trusted and replayed.
_CODE_PATHS = ("invest_ml", "tests", "pyproject.toml")


def _git_state() -> dict[str, Any]:
    def _run(*args: str) -> str:
        return subprocess.run(
            args, cwd=REPO_ROOT, capture_output=True, text=True, check=False
        ).stdout.strip()

    # Scoped to the code that produced the result, on purpose.  An unscoped
    # ``git status`` also sees untracked files -- and the first record of a
    # batch *is* an untracked file, so every later record in the same batch
    # reported ``dirty: true`` while running identical code.  A provenance
    # flag that answers "were you first in the batch?" answers nothing.
    return {
        "sha": _run("git", "rev-parse", "HEAD"),
        "dirty": bool(_run("git", "status", "--porcelain", "--", *_CODE_PATHS)),
    }


def _digest(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _frame_digest(frame: pd.DataFrame) -> str:
    hasher = hashlib.sha256()
    hasher.update(",".join(map(str, frame.columns)).encode("utf-8"))
    hasher.update(pd.util.hash_pandas_object(frame.index, index=False).values.tobytes())
    for column in frame.columns:
        values = pd.to_numeric(frame[column], errors="coerce").to_numpy(dtype="float64")
        hasher.update(np.nan_to_num(values, nan=-9.87e30).tobytes())
    return hasher.hexdigest()


def _fit_predict(
    features: pd.DataFrame,
    target: pd.Series,
    train_mask: np.ndarray,
    seed: int,
) -> Any:
    from lightgbm import LGBMClassifier

    model = LGBMClassifier(
        n_estimators=300,
        learning_rate=0.05,
        num_leaves=31,
        min_child_samples=200,
        subsample=0.8,
        subsample_freq=1,
        colsample_bytree=0.8,
        random_state=seed,
        n_jobs=-1,
        verbose=-1,
    )
    model.fit(features[train_mask], target[train_mask])
    return model


@dataclass
class ArmContext:
    """Everything a tier's configurations share: one panel, one fit.

    Threshold quantile and slot count change nothing upstream of the model, so
    rebuilding the panel per configuration would burn minutes to arrive at
    byte-identical inputs.
    """

    descriptor: Mapping[str, Any]
    label: Mapping[str, Any]
    train: Window
    select: Window
    evaluate: Window
    seed: int
    members: list[str]
    joined: pd.DataFrame
    feature_columns: list[str]
    proba: pd.Series
    select_mask: np.ndarray
    eval_mask: np.ndarray
    panel: pd.DataFrame
    closes: pd.DataFrame
    data_sha256: str


def prepare_arm(
    descriptor: Mapping[str, Any],
    *,
    label: Mapping[str, Any],
    train: Window,
    select: Window,
    evaluate: Window,
    seed: int = 7,
    data_root: str | Path | None = None,
) -> ArmContext:
    """Load, engineer, label and fit once for a whole tier."""
    members = union_members(descriptor)
    if not members:
        raise MvpRunError("tier descriptor has no members")

    panel = build_panel(
        members,
        start=train.start,
        end=evaluate.end,
        require_chip=False,
        data_root=data_root,
    )
    features = build_features(panel, default_feature_spec())
    labels = make_labels(
        panel,
        horizon=int(label["horizon"]),
        tp=label.get("tp"),
        sl=label.get("sl"),
    )

    usable = features.dropna()
    joined = usable.join(labels[["label", "exit_offset"]], how="inner").dropna()
    if joined.empty:
        raise MvpRunError("no usable rows after feature/label join")

    dates = joined.index.get_level_values("date")
    x = joined[list(usable.columns)]
    y = (joined["label"] > 0).astype(int)

    train_mask = train.mask(dates)
    select_mask = select.mask(dates)
    eval_mask = evaluate.mask(dates)
    if not train_mask.any() or not select_mask.any() or not eval_mask.any():
        raise MvpRunError("one of train/select/evaluate is empty")

    model = _fit_predict(x, y, train_mask, seed)
    proba = pd.Series(model.predict_proba(x)[:, 1], index=joined.index)

    closes = panel["close"].unstack("symbol")
    closes = closes.loc[evaluate.mask(closes.index)]

    return ArmContext(
        descriptor=descriptor,
        label=label,
        train=train,
        select=select,
        evaluate=evaluate,
        seed=seed,
        members=members,
        joined=joined,
        feature_columns=list(usable.columns),
        proba=proba,
        select_mask=select_mask,
        eval_mask=eval_mask,
        panel=panel,
        closes=closes,
        data_sha256=_frame_digest(x),
    )


def screen_config(
    ctx: ArmContext,
    *,
    threshold_q: float,
    slots: int,
    fee: float,
    arm: str = "unnamed",
) -> dict[str, Any]:
    """Threshold, simulate and score one configuration over a prepared arm."""
    from invest_ml.train.portfolio import simulate

    descriptor = ctx.descriptor
    joined, proba = ctx.joined, ctx.proba
    eval_mask, select_mask = ctx.eval_mask, ctx.select_mask
    evaluate = ctx.evaluate

    threshold = float(proba[select_mask].quantile(threshold_q))

    # Entries: score over the bar, restricted to that year's membership.
    membership = {int(k): set(v) for k, v in descriptor["membership"].items()}
    eval_rows = joined[eval_mask]
    eval_proba = proba[eval_mask]
    eval_dates = eval_rows.index.get_level_values("date")
    eval_symbols = eval_rows.index.get_level_values("symbol")
    in_tier = np.array(
        [s in membership.get(d.year, set()) for d, s in zip(eval_dates, eval_symbols)]
    )
    fired = (eval_proba.to_numpy() >= threshold) & in_tier

    entries = pd.DataFrame(
        {
            "score": eval_proba.to_numpy()[fired],
            "exit_offset": eval_rows["exit_offset"].to_numpy()[fired],
        },
        index=eval_rows.index[fired],
    )
    # Execution clock: a score read off bar t opens the position on t+1.
    entries = _shift_entries_one_bar(entries, ctx.panel)

    closes = ctx.closes
    result = simulate(entries, closes, slots=slots, fee=fee)
    stressed = simulate(entries, closes, slots=slots, fee=GATES["stress_fee"])

    gates = {
        "cagr_at_least": {
            "threshold": GATES["min_cagr"],
            "observed": round(result.cagr, 6),
            "pass": result.cagr >= GATES["min_cagr"],
        },
        "drawdown_no_worse_than": {
            "threshold": GATES["max_drawdown"],
            "observed": round(result.max_drawdown, 6),
            "pass": result.max_drawdown >= GATES["max_drawdown"],
        },
        "positive_at_stress_fee": {
            "threshold": GATES["stress_fee"],
            "observed": round(stressed.cagr, 6),
            "pass": stressed.cagr > 0,
        },
    }

    config = {
        "arm": arm,
        "tier": descriptor["tier"],
        "tier_members_sha256": descriptor["members_sha256"],
        "label": dict(ctx.label),
        "threshold_q": threshold_q,
        "slots": slots,
        "fee": fee,
        "seed": ctx.seed,
        "train": ctx.train.as_dict(),
        "select": ctx.select.as_dict(),
        "evaluate": evaluate.as_dict(),
    }
    record: dict[str, Any] = {
        "schema": "invest_ml.mvp_screen/v1",
        "not_a_verdict": True,
        "created_at": _compact_utc(),
        "code": _git_state(),
        "data": {
            "sha256": ctx.data_sha256,
            "rows": int(len(joined)),
            "columns": int(len(ctx.feature_columns)),
            "symbols": int(len(ctx.members)),
        },
        "config": config,
        "config_sha256_8": _digest(config)[:8],
        "threshold_value": round(threshold, 6),
        "signals": int(fired.sum()),
        "result": result.summary(),
        "result_at_stress_fee": stressed.summary(),
        "gates": gates,
        "pass": all(g["pass"] for g in gates.values()),
    }
    return record


def run_screen(
    descriptor: Mapping[str, Any],
    *,
    label: Mapping[str, Any],
    threshold_q: float,
    slots: int,
    fee: float,
    train: Window,
    select: Window,
    evaluate: Window,
    seed: int = 7,
    arm: str = "unnamed",
    data_root: str | Path | None = None,
) -> dict[str, Any]:
    """Single-shot convenience: prepare the arm, then screen one config."""
    ctx = prepare_arm(
        descriptor,
        label=label,
        train=train,
        select=select,
        evaluate=evaluate,
        seed=seed,
        data_root=data_root,
    )
    return screen_config(
        ctx, threshold_q=threshold_q, slots=slots, fee=fee, arm=arm
    )


def _shift_entries_one_bar(entries: pd.DataFrame, panel: pd.DataFrame) -> pd.DataFrame:
    """Move every signal to the next bar the symbol actually trades on."""
    if entries.empty:
        return entries
    out: list[pd.DataFrame] = []
    for symbol, chunk in entries.groupby(level="symbol"):
        symbol_dates = panel.xs(symbol, level="symbol").index
        lookup = {d: i for i, d in enumerate(symbol_dates)}
        moved = []
        for date in chunk.index.get_level_values("date"):
            i = lookup.get(date)
            moved.append(symbol_dates[i + 1] if i is not None and i + 1 < len(symbol_dates) else pd.NaT)
        shifted = chunk.copy()
        shifted.index = pd.MultiIndex.from_arrays(
            [pd.DatetimeIndex(moved), [symbol] * len(moved)], names=["date", "symbol"]
        )
        out.append(shifted[shifted.index.get_level_values("date").notna()])
    return pd.concat(out).sort_index() if out else entries


def write_record(record: Mapping[str, Any], *, root: Path | None = None) -> Path:
    """Land one record under ``notes/mvp-runs/`` and return its path."""
    root = Path(root) if root is not None else RECORDS_ROOT
    root.mkdir(parents=True, exist_ok=True)
    name = (
        f"{record['created_at']}-{record['config']['arm']}"
        f"-{record['config_sha256_8']}.json"
    )
    path = root / name
    path.write_text(
        json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


__all__ = [
    "GATES",
    "ArmContext",
    "MvpRunError",
    "Window",
    "prepare_arm",
    "run_screen",
    "screen_config",
    "write_record",
]
