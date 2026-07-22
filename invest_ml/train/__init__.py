"""Multi-model training + selection (generation side, inner loop).

The fast, messy loop: try many models/feature sets, inspect importance, prune.
Zero v3 ceremony lives here.

Output contract: a *finalist* frozen as an artifact — model file + the frozen
feature/normalization params + metadata declaring the train/select range and
the hold-out range.  Only the finalist crosses into the verdict side
(``invest_ml.adjudicate``); the model itself never enters invest_lab.

Keep a running count of every model x feature-set tried: signals taken to
adjudication must be accounted for by online-FDR, or repeated trials become
silent multiple testing.
"""
