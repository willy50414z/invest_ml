"""Verdict side — the thin wrapper that crosses into invest_lab.

Resolves a model to entry/exit masks on the hold-out, then hands those masks
(never the model) to invest_lab's pure adjudication entry.  invest_lab stays
free of any ML runtime dependency.  Every crossing passes a reproducibility
gate and stamps a provenance manifest (see ``provenance``).
"""

from .provenance import (
    AdjudicationManifest,
    PhaseBoundaryError,
    ReproducibilityError,
    build_manifest,
    gather_repo_states,
    ranges_overlap,
    repo_state,
)
from .run import (
    SignalModel,
    adjudicate_masks,
    adjudicate_masks_pooled,
    assert_fdr_eligible,
    run,
    run_pooled,
)

__all__ = [
    "AdjudicationManifest",
    "PhaseBoundaryError",
    "ReproducibilityError",
    "SignalModel",
    "adjudicate_masks",
    "adjudicate_masks_pooled",
    "assert_fdr_eligible",
    "build_manifest",
    "gather_repo_states",
    "ranges_overlap",
    "repo_state",
    "run",
    "run_pooled",
]
