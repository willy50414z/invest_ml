"""B3 v0 — revenue-surprise cross-sectional top-K signal: select-segment sweep.

Data-driven branch B3 (see ``notes/research-branches/b3-revenue-surprise/``).
The signal is deliberately parameter-lean: one knob ``K`` (how many top-YoY names
to hold each day), swept on SELECT only.  The hold-out is a single final look and
is NOT touched here.

Generation vs adjudication split holds: this module resolves boolean entry masks
from a pit-safe cross-sectional ranking, then hands them to invest_lab's pooled
matched-N (``adjudicate_masks_pooled``).  It never computes returns/null/p-values.

U3 frozen-universe boundary: the universe list and price+chip bytes are pinned
by ``universe/tw_long_tb_v1.json`` and verified at startup.  Revenue loading is
fail-closed for coverage, but revenue feather content bytes are not in that
frozen digest until a future all-source universe re-freeze.
"""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd

from invest_lab.market_data.tw_stock import DataGapError, load_revenue

from ..adjudicate import adjudicate_masks_pooled
from ..feature.enriched import _sector_map
from ..feature.revenue import (
    align_rev_yoy_daily,
    cross_sectional_topk,
    monthly_yoy_accel,
    sector_demean,
)
from ..feature.tradability import tradability_mask
from ..train.frames import Coverage, load_universe_frames
from ..train.universe_input import env_symbol_list, resolve_universe
from invest_lab.indicators.revenue import align_revenue

# 生死線: SELECT is for choosing K; HOLDOUT is a single final look (not here).
# B3 uses a longer select->holdout embargo (6 months) than the price branches:
# a revenue event's drift can straddle the boundary (see plan §3.1).
SELECT = ("2021-02-01", "2021-12-31")
HOLDOUT = ("2022-07-01", "2023-12-31")
SELECT_LOAD = ("2020-06-01", "2022-03-01")  # warm-up + 5bar-horizon buffer
HOLDOUT_LOAD = ("2021-06-01", "2024-03-01")  # warm-up + 5bar-horizon buffer
HORIZON = "5bar"
SEED = 7
K_GRID = (5, 10, 20, 30, 50, 100)


def _tradable_wide(frame: pd.DataFrame, symbol: str) -> pd.Series:
    """Per-symbol tradability gate as a date-indexed bool Series."""
    panel = frame.copy()
    panel["symbol"] = symbol
    panel = panel.set_index("symbol", append=True)
    panel.index.names = ["date", "symbol"]
    tradable = tradability_mask(panel)["tradable"]
    return tradable.droplevel("symbol")


def build_signal_panel(universe, load_window):
    """Load frames + assemble ``date × symbol`` surprise + tradability tables.

    Returns ``(frames, surprises, tradable_wide)`` where ``frames`` maps
    symbol -> OHLCV frame (for adjudication) and ``surprises`` is a dict of
    ``date × symbol`` wide tables, one per de-beta variant:

    - ``"yoy"``        — plain pit-safe YoY growth (v0 baseline)
    - ``"accel"``      — YoY minus own trailing-12m mean (own-trend de-beta)
    - ``"sector_rel"`` — YoY minus same-day sector median (sector de-beta)
    """
    loaded = load_universe_frames(
        universe,
        load_window,
        require_chip=False,
        min_bars=0,
    ).require_complete(
        allow_missing=env_symbol_list("ALLOW_MISSING"),
        context=f"revenue_signal price {load_window}",
    )
    print(f"[load] {loaded.summary()}  range={load_window[0]}..{load_window[1]}", flush=True)

    frames: dict[str, pd.DataFrame] = {}
    yoy_cols: dict[str, pd.Series] = {}
    accel_cols: dict[str, pd.Series] = {}
    trad_cols: dict[str, pd.Series] = {}
    missing_revenue: dict[str, str] = {}
    for sym, df in loaded.frames.items():
        try:
            rev = load_revenue(sym)
        except DataGapError as exc:
            missing_revenue[sym] = str(exc)
            continue
        frames[sym] = df
        yoy_cols[sym] = align_rev_yoy_daily(df.index, rev)
        rev_accel = rev.copy()
        rev_accel["rev_accel"] = monthly_yoy_accel(rev_accel)
        accel_cols[sym] = align_revenue(
            df.index, rev_accel, columns=["rev_accel"], rename=False
        )["rev_accel"].shift(1)
        trad_cols[sym] = _tradable_wide(df, sym)

    coverage = Coverage(
        expected=list(loaded.frames),
        loaded=set(frames),
        missing=missing_revenue,
        kind="revenue",
    ).require_complete(
        allow_missing=env_symbol_list("ALLOW_MISSING_REVENUE"),
        context="revenue_signal revenue",
    )
    print(f"[revenue] {coverage.summary()}", flush=True)

    rev_yoy_wide = pd.DataFrame(yoy_cols).sort_index()
    accel_wide = pd.DataFrame(accel_cols).reindex_like(rev_yoy_wide)
    tradable_wide = pd.DataFrame(trad_cols).reindex_like(rev_yoy_wide).fillna(False)

    surprises = {
        "yoy": rev_yoy_wide,
        "accel": accel_wide,
        "sector_rel": sector_demean(rev_yoy_wide, _sector_map()),
    }
    return frames, surprises, tradable_wide


def _per_symbol_masks(entry_wide: pd.DataFrame, frames) -> dict[str, pd.Series]:
    """Split the ``date × symbol`` entry table into per-symbol masks aligned to frames."""
    out: dict[str, pd.Series] = {}
    for sym, df in frames.items():
        if sym not in entry_wide.columns:
            out[sym] = pd.Series(False, index=df.index)
            continue
        out[sym] = entry_wide[sym].reindex(df.index).fillna(False).astype(bool)
    return out


def sweep_select(
    k_grid=K_GRID,
    variants=("yoy", "accel", "sector_rel"),
) -> pd.DataFrame:
    """Dry pooled matched-N over variant × K on SELECT; return a results table."""
    selection = resolve_universe(context="revenue_signal select")
    uni = selection.members
    print(selection.banner(), flush=True)
    frames, surprises, tradable_wide = build_signal_panel(uni, SELECT_LOAD)
    yoy = surprises["yoy"]
    print(f"universe={len(uni)}  loaded={len(frames)}  days={len(yoy)}  "
          f"rev_coverage_max={int(yoy.notna().sum(axis=1).max())}")

    rows = []
    for variant in variants:
        surprise_wide = surprises[variant]
        for k in k_grid:
            entry_wide = cross_sectional_topk(surprise_wide, tradable_wide, k)
            entry_masks = _per_symbol_masks(entry_wide, frames)
            res = adjudicate_masks_pooled(
                frames,
                entry_masks,
                horizon=HORIZON,
                adjudicate_range=SELECT,
                seed=SEED,
                direction="long",
                signal_id=f"rev_{variant}_K{k}",
                mode="dry",
                phase="select",
                holdout_range=HOLDOUT,
            )
            obs = res.get("observed_mean")
            met = res.get("metrics") or {}
            row = {
                "variant": variant,
                "K": k,
                "n": res.get("n"),
                "observed": obs,
                "net@0.5%": (obs - 0.005) if obs is not None else None,
                "PF": met.get("profit_factor") or met.get("PF"),
                "p": res.get("p_value"),
                "null_mean": res.get("null_mean"),
            }
            rows.append(row)
            print(f"{variant:<11} K={k:<4} n={row['n']}  observed={obs}  "
                  f"net@0.5%={row['net@0.5%']}  PF={row['PF']}  p={row['p']}")

    table = pd.DataFrame(rows)
    out = Path(os.environ.get("B3_OUT", "runs/rev_surprise_v0"))
    out.mkdir(parents=True, exist_ok=True)
    table.to_csv(out / "select_sweep_m3.csv", index=False)
    print(f"\nwrote {out / 'select_sweep_m3.csv'}")
    return table


def run_holdout(
    variant: str = "accel",
    k: int = 100,
    *,
    mode: str = "dry",
    signal_id: str | None = None,
    model_artifact_path=None,
    upload: bool = False,
) -> dict:
    """Single hold-out look for one frozen (variant, K) finalist.

    生死線: this is the *one* look at the hold-out.  ``mode="dry"`` answers the
    OOS question without spending FDR alpha; ``mode="verdict"`` (requires a
    frozen ``model_artifact_path`` + clean git trees) is the booking step, run
    only on an explicit go.  Universe is held at the same 300 names the finalist
    K was calibrated on — so top-K keeps its meaning across select→holdout.
    """
    selection = resolve_universe(context="revenue_signal holdout")
    uni = selection.members
    print(selection.banner(), flush=True)
    frames, surprises, tradable_wide = build_signal_panel(uni, HOLDOUT_LOAD)
    entry_wide = cross_sectional_topk(surprises[variant], tradable_wide, k)
    entry_masks = _per_symbol_masks(entry_wide, frames)
    res = adjudicate_masks_pooled(
        frames,
        entry_masks,
        horizon=HORIZON,
        adjudicate_range=HOLDOUT,
        seed=SEED,
        direction="long",
        signal_id=signal_id or f"rev_{variant}_K{k}",
        mode=mode,
        model_artifact_path=model_artifact_path,
        upload=upload,
        phase="holdout",
        holdout_range=HOLDOUT,
    )
    obs = res.get("observed_mean")
    met = res.get("metrics") or {}
    print(f"[holdout {mode}] {variant} K={k}  n={res.get('n')}  observed={obs}  "
          f"net@0.5%={None if obs is None else obs - 0.005}  "
          f"PF={met.get('profit_factor') or met.get('PF')}  p={res.get('p_value')}  "
          f"null_mean={res.get('null_mean')}  fdr_eligible={res.get('fdr_eligible')}")
    return res


if __name__ == "__main__":
    if os.environ.get("B3_UNIVERSE"):
        raise SystemExit(
            "B3_UNIVERSE is retired; use UNIVERSE_DYNAMIC_N=<n> for explicit "
            "diagnostic dynamic-universe runs."
        )
    sweep_select()
