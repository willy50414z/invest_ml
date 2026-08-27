"""Model -> masks -> invest_lab verdict, with a reproducibility gate.

This module is the ONLY place model execution meets the verdict path, and it
lives on the ML side of the repo boundary on purpose: invest_lab never imports
a model, so a trained artifact's opaque runtime (lightgbm/torch/...) never
leaks into the adjudication library.  Only the resolved boolean masks + a
provenance label cross the line.

Every crossing passes a reproducibility gate (see ``provenance``): a
verdict-grade run refuses dirty git trees / an unfrozen model and stamps a
manifest that pins invest_ml + invest_lab SHAs, the model artifact hash, and
the hold-out data hash.  ``mode="dry"`` relaxes the gate for exploration but
marks the result non-reproducible and NOT eligible for the FDR ledger.
"""

from __future__ import annotations

import warnings
from dataclasses import asdict
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import pandas as pd

# The pure verdict entry from invest_lab (invest-lab[adjudication] — no langgraph).
from research_workflow_v3.engine import (
    adjudicate_external_signal,
    adjudicate_external_signal_pooled,
)

from . import provenance
from .provenance import ReproducibilityError


@runtime_checkable
class SignalModel(Protocol):
    """What the verdict path needs from a trained model.

    ``signals`` maps a hold-out OHLCV frame to an entry mask and an optional
    exit mask, both boolean Series index-aligned to ``df``.  Feature building
    and (frozen, train-fit) normalization happen INSIDE this call, on the ML
    side — see ``invest_ml.feature``.
    """

    def signals(
        self, df: pd.DataFrame
    ) -> tuple[pd.Series, pd.Series | None]: ...


def _copy_with_symbol_attr(df: pd.DataFrame, symbol: str | None) -> pd.DataFrame:
    out = df.copy()
    out.attrs = dict(df.attrs)
    if symbol is not None:
        out.attrs["symbol"] = symbol
    return out


def assert_fdr_eligible(result: dict[str, Any]) -> None:
    """Guard the FDR ledger: only reproducible verdicts may spend alpha.

    Call this before recording a verdict into the (future) online-FDR ledger.
    A provisional (dry / dirty / unfrozen) result raises, so a non-reproducible
    signal can never silently consume the family's error budget.
    """
    if not result.get("fdr_eligible"):
        m = result.get("manifest", {})
        raise ReproducibilityError(
            f"signal_id={result.get('signal_id')!r} is not FDR-eligible "
            f"(mode={m.get('mode')}, reproducible={m.get('reproducible')}); "
            f"a non-reproducible verdict must not enter the FDR ledger"
        )


def adjudicate_masks(
    df: pd.DataFrame,
    entry_mask: pd.Series,
    *,
    horizon: str,
    adjudicate_range: tuple[str, str],
    seed: int,
    direction: str = "long",
    signal_id: str = "",
    exit_mask: pd.Series | None = None,
    take_profit: float | None = None,
    stop_loss: float | None = None,
    mode: str = "verdict",
    model_artifact_path: str | Path | None = None,
    model_class: str | None = None,
    upload: bool = False,
    b: int = 10_000,
    fee_rate: float = 0.0005,
    terminal_fill: bool = False,
) -> dict[str, Any]:
    """Adjudicate pre-computed masks through invest_lab, with provenance.

    The verdict boundary in one place: (1) reproducibility gate, (2) invest_lab
    verdict, (3) manifest pinning both repo SHAs + model + data, (4) optional
    upload.  The returned invest_lab result is augmented with ``manifest``,
    ``reproducible``, and ``fdr_eligible``.

    ``terminal_fill`` (Q-6) is forwarded to invest_lab and pinned in the
    manifest params: it settles a delisted name's tail events at the last close
    on the observed and null side together.  The rule itself lives in the judge
    — this repo only chooses whether to ask for it, and records that it did.
    """
    states = provenance.gather_repo_states()
    provenance.enforce_gate(states, mode)

    result = adjudicate_external_signal(
        df,
        entry_mask,
        horizon=horizon,
        adjudicate_range=adjudicate_range,
        seed=seed,
        direction=direction,
        signal_id=signal_id,
        exit_mask=exit_mask,
        take_profit=take_profit,
        stop_loss=stop_loss,
        b=b,
        fee_rate=fee_rate,
        terminal_fill=terminal_fill,
    )

    manifest = provenance.build_manifest(
        signal_id=signal_id,
        mode=mode,
        states=states,
        model_class=model_class,
        model_artifact_path=model_artifact_path,
        df=df,
        adjudicate_range=adjudicate_range,
        params={
            "horizon": horizon,
            "direction": direction,
            "seed": seed,
            "b": b,
            "fee_rate": fee_rate,
            "take_profit": take_profit,
            "stop_loss": stop_loss,
            "exit_managed": result.get("exit_managed"),
            "terminal_fill": bool(terminal_fill),
            "terminal_filled": result.get("terminal_filled"),
        },
    )

    storage = provenance.upload_manifest(manifest, model_artifact_path) if upload else None
    if storage is not None:
        manifest = provenance.AdjudicationManifest(
            **{**asdict(manifest), "storage": storage}
        )

    result["manifest"] = asdict(manifest)
    result["reproducible"] = manifest.reproducible
    result["fdr_eligible"] = manifest.fdr_eligible
    return result


def run(
    model: SignalModel,
    holdout_df: pd.DataFrame,
    *,
    horizon: str,
    adjudicate_range: tuple[str, str],
    seed: int,
    direction: str = "long",
    signal_id: str = "",
    model_artifact_path: str | Path | None = None,
    mode: str = "verdict",
    upload: bool = False,
    symbol: str | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Resolve a model to masks on the hold-out, then adjudicate.

    ``adjudicate_range`` MUST be the hold-out the model never saw during
    training/selection (the 生死線 in CLAUDE.md).  For a verdict-grade run
    (default ``mode="verdict"``) both repos must be committed clean and
    ``model_artifact_path`` must point at the frozen finalist so it can be
    hashed; otherwise use ``mode="dry"`` for a provisional result.
    ``symbol`` is stamped only on the frame copy passed to ``model.signals`` so
    single-symbol models can join enrich sources without mutating ``holdout_df``.
    """
    signal_df = _copy_with_symbol_attr(holdout_df, symbol)
    entry_mask, exit_mask = model.signals(signal_df)
    return adjudicate_masks(
        holdout_df,
        entry_mask,
        horizon=horizon,
        adjudicate_range=adjudicate_range,
        seed=seed,
        direction=direction,
        signal_id=signal_id or type(model).__name__,
        exit_mask=exit_mask,
        mode=mode,
        model_artifact_path=model_artifact_path,
        model_class=type(model).__name__,
        upload=upload,
        **kwargs,
    )


def adjudicate_masks_pooled(
    frames: dict[str, pd.DataFrame],
    entry_masks: dict[str, pd.Series],
    *,
    horizon: str,
    adjudicate_range: tuple[str, str],
    seed: int,
    phase: str | None = None,
    holdout_range: tuple[str, str] | None = None,
    direction: str = "long",
    signal_id: str = "",
    exit_masks: dict[str, pd.Series] | None = None,
    take_profit: float | None = None,
    stop_loss: float | None = None,
    mode: str = "verdict",
    model_artifact_path: str | Path | None = None,
    model_class: str | None = None,
    upload: bool = False,
    b: int = 10_000,
    fee_rate: float = 0.0005,
    terminal_fill: bool = False,
) -> dict[str, Any]:
    """Pooled matched-N adjudication of a basket — one model, one p-value.

    The basket analogue of :func:`adjudicate_masks`: the same reproducibility
    gate + provenance manifest, but the verdict is invest_lab's
    ``adjudicate_external_signal_pooled`` (events pooled across symbols, one
    universe-wide matched-N null).  The manifest's data hash fingerprints every
    symbol's hold-out (:func:`provenance.hash_holdout_pooled`).

    ``terminal_fill`` (Q-6) is per symbol on invest_lab's side — only names whose
    frame ends inside the hold-out (delisted) are filled — and the manifest pins
    both the request and the resulting ``terminal_symbols``.
    """
    provenance.enforce_phase_boundary(
        phase=phase,
        adjudicate_range=adjudicate_range,
        holdout_range=holdout_range,
    )
    states = provenance.gather_repo_states()
    provenance.enforce_gate(states, mode)

    result = adjudicate_external_signal_pooled(
        frames,
        entry_masks,
        horizon=horizon,
        adjudicate_range=adjudicate_range,
        seed=seed,
        direction=direction,
        signal_id=signal_id,
        exit_masks=exit_masks,
        take_profit=take_profit,
        stop_loss=stop_loss,
        b=b,
        fee_rate=fee_rate,
        terminal_fill=terminal_fill,
    )

    terminal_symbols = result.get("terminal_symbols") or []
    if terminal_fill and frames and len(terminal_symbols) == len(frames) > 1:
        # Every name looking delisted means the frames were pre-sliced to the
        # hold-out: then terminal_fill is settling the WINDOW EDGE, not
        # delistings, and it silently changes every number in the basket.
        warnings.warn(
            f"terminal_fill: all {len(frames)} symbols were treated as terminal "
            f"— frames that stop at the hold-out edge make every name look "
            f"delisted.  Pass frames that extend past {adjudicate_range[1]} "
            f"(the load window is hold-out + warm-up + horizon tail) so the "
            f"fill applies to real delistings only.",
            UserWarning,
            stacklevel=2,
        )

    manifest = provenance.build_manifest(
        signal_id=signal_id,
        mode=mode,
        states=states,
        model_class=model_class,
        model_artifact_path=model_artifact_path,
        adjudicate_range=adjudicate_range,
        data_override=provenance.hash_holdout_pooled(frames, adjudicate_range),
        params={
            "horizon": horizon,
            "direction": direction,
            "seed": seed,
            "b": b,
            "fee_rate": fee_rate,
            "take_profit": take_profit,
            "stop_loss": stop_loss,
            "exit_managed": result.get("exit_managed"),
            "n_symbols": result.get("n_symbols"),
            "phase": phase,
            "holdout_range": list(holdout_range) if holdout_range else None,
            "terminal_fill": bool(terminal_fill),
            "terminal_symbols": terminal_symbols,
        },
    )

    storage = provenance.upload_manifest(manifest, model_artifact_path) if upload else None
    if storage is not None:
        manifest = provenance.AdjudicationManifest(
            **{**asdict(manifest), "storage": storage}
        )

    result["manifest"] = asdict(manifest)
    result["reproducible"] = manifest.reproducible
    result["fdr_eligible"] = manifest.fdr_eligible
    return result


def run_pooled(
    model: SignalModel,
    holdout_frames: dict[str, pd.DataFrame],
    *,
    horizon: str,
    adjudicate_range: tuple[str, str],
    seed: int,
    direction: str = "long",
    signal_id: str = "",
    model_artifact_path: str | Path | None = None,
    mode: str = "verdict",
    upload: bool = False,
    is_new_finalist_holdout: bool = False,
    allow_ephemeral: bool = False,
    **kwargs: Any,
) -> dict[str, Any]:
    """Resolve one model to per-symbol masks across a basket, then pool-adjudicate.

    Each frame in ``holdout_frames`` is the hold-out OHLCV for one symbol; the
    model produces that symbol's masks via the same ``signals`` contract.  The
    pooled verdict is the honest single hypothesis for a cross-sectional model.
    Callers must pass ``phase`` and, for select probes, ``holdout_range`` through
    ``**kwargs``; the boundary is enforced before mask generation so a bad range
    cannot make the model look at reserved hold-out data.
    """
    provenance.enforce_phase_boundary(
        phase=kwargs.get("phase"),
        adjudicate_range=adjudicate_range,
        holdout_range=kwargs.get("holdout_range"),
    )
    entry_masks: dict[str, pd.Series] = {}
    exit_masks: dict[str, pd.Series] = {}
    for sym, df in holdout_frames.items():
        signal_df = _copy_with_symbol_attr(df, sym)
        entry_masks[sym], exit_mask = model.signals(signal_df)
        if exit_mask is not None:
            exit_masks[sym] = exit_mask
    if is_new_finalist_holdout:
        if model_artifact_path is None:
            raise ValueError(
                "run_pooled(is_new_finalist_holdout=True) requires "
                "model_artifact_path so the adjudicated hold-out masks can be "
                "attached to the frozen finalist artifact before provenance is "
                "hashed"
            )
        from ..train.artifact import attach_holdout_mask

        attach_holdout_mask(
            model_artifact_path,
            {
                sym: (entry_masks[sym], exit_masks.get(sym))
                for sym in entry_masks
            },
            allow_ephemeral=allow_ephemeral,
        )
    return adjudicate_masks_pooled(
        holdout_frames,
        entry_masks,
        horizon=horizon,
        adjudicate_range=adjudicate_range,
        seed=seed,
        direction=direction,
        signal_id=signal_id or type(model).__name__,
        exit_masks=exit_masks or None,
        mode=mode,
        model_artifact_path=model_artifact_path,
        model_class=type(model).__name__,
        upload=upload,
        **kwargs,
    )
