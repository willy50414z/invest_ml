"""invest_ml.feature.enriched — spec shape + provenance-safety."""

from __future__ import annotations

import json

from invest_ml.feature.enriched import (
    enriched_feature_spec,
    price_chip_feature_spec,
)
from invest_ml.train.artifact import _spec_description


def test_enriched_spec_is_well_formed() -> None:
    spec = enriched_feature_spec()
    names = [f.name for f in spec.features]
    assert len(set(names)) == len(names)  # no dupes (FeatureSpec also enforces)
    # price + chip (per_symbol) then sector (panel)
    assert {"foreign_net_ratio", "margin_balance_chg_5", "chip_passthrough"} <= set(names)
    sector = [f for f in spec.features if f.kind == "panel"]
    assert {f.name for f in sector} == {"sector_rs_20", "sector_mom_rank_20"}


def test_price_chip_spec_is_per_symbol_only() -> None:
    """The finalist spec drops the cross-sectional (panel) sector features, so a
    single-symbol signals(df) can reconstruct every feature."""
    spec = price_chip_feature_spec()
    assert all(f.kind == "per_symbol" for f in spec.features)
    names = {f.name for f in spec.features}
    assert "foreign_net_ratio" in names  # chip kept
    assert "sector_rs_20" not in names and "sector_mom_rank_20" not in names
    # it is exactly the non-panel subset of the enriched spec
    enriched_per_symbol = {f.name for f in enriched_feature_spec().features
                           if f.kind == "per_symbol"}
    assert names == enriched_per_symbol


def test_spec_description_is_json_serialisable() -> None:
    """Provenance hash needs params to be plain JSON — no pandas Series (the
    sector map is loaded inside the feature func, never passed via params)."""
    desc = _spec_description(enriched_feature_spec())
    blob = json.dumps(desc, sort_keys=True)  # must not raise
    assert "sector_rs_20" in blob
    # every func reference resolves to a named callable (no <lambda>)
    assert "<lambda>" not in blob
