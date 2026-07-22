"""ML-specific feature engineering (generation side).

Scope: transforms that only make sense as *model input* — normalization,
pruning, lags, interactions, target encoding, label construction.

Leakage discipline is YOURS here (invest_lab's causal indicators are not in
this path): any statistic that scales/centres/thresholds a feature must be
**fit on the train segment only** and applied frozen to the hold-out.  A
statistic fit on the full sample silently contaminates the adjudication.

Reusable *market* primitives (RSI, MA, ATR, funding, chip flows) do NOT belong
here — import them from ``invest_lab.indicators`` so both research paths share
one implementation and inherit its point-in-time safety.  Decision rule: "could
a v3 hypothesis-driven candidate legitimately use this as an operand?"  Yes →
invest_lab.indicators.  No → here.
"""
