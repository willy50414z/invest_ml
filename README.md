# invest_ml

Data-driven ML research path — a parallel sub-project to
[`invest_lab`](../invest_lab).

`invest_lab` is hypothesis-driven: it takes known market strategies and
falsifies them with a rigorous v3 pipeline. `invest_ml` comes from the other
angle: it asks the data itself whether a tradeable strategy exists, by training
models that emit entry/exit signals.

**One rule above all:** models here decide *where to enter/exit*; `invest_lab`
owns *how returns are computed, what they're compared against, and whether they
win*. Same judge for both paths.

See [`CLAUDE.md`](./CLAUDE.md) for the full architecture, the boundary contract,
the train/hold-out separation invariant ("生死線"), and how to call the
adjudication entry.

## Layout

- `invest_ml/feature/` — ML-specific feature engineering (normalization,
  pruning, labels). You own the leakage discipline here.
- `invest_ml/train/` — multi-model training + selection. Fast inner loop.
- `invest_ml/adjudicate/` — thin wrapper: resolve a model to entry/exit masks,
  then call `invest_lab`'s `adjudicate_external_signal`.

## Setup

The two repos live side by side under one parent directory:

```
code/
  invest_lab/
  invest_ml/     <- you are here
```

```bash
cd invest_ml
uv sync                    # installs invest-lab[adjudication] (editable) + core
uv sync --extra models     # add the model zoo (lightgbm/xgboost/optuna/sklearn)
uv run pytest -q           # runs the boundary smoke test
```

## Verdict, in one call

```python
from research_workflow_v3.engine import adjudicate_external_signal

result = adjudicate_external_signal(
    df, entry_mask,
    horizon="24h",
    adjudicate_range=("2024-06-01", "2024-12-31"),  # the ML hold-out
    seed=7, direction="long", signal_id="lgbm_v3",
)
# result["p_value"], result["metrics"], result["outcomes"], ...
```
