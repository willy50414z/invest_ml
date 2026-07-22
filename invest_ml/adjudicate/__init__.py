"""Verdict side — the thin wrapper that crosses into invest_lab.

Resolves a model to entry/exit masks on the hold-out, then hands those masks
(never the model) to invest_lab's pure adjudication entry.  invest_lab stays
free of any ML runtime dependency.
"""

from .run import SignalModel, adjudicate_masks, run

__all__ = ["SignalModel", "adjudicate_masks", "run"]
