"""PIT liquidity universe: no look-ahead, delisted retained, fail-closed."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from invest_ml.feature import pit_universe as pu
from invest_ml.feature.pit_universe import (
    SCHEMA,
    PitUniverseError,
    Tier,
    annual_turnover,
    build_tier_descriptor,
    eligible_symbols,
    members_for_year,
    union_members,
)


def _write(root: Path, symbol: str, spans: list[tuple[str, str, float]]) -> None:
    """One feather per symbol; each span is (start, end, daily turnover)."""
    frames = []
    for start, end, value in spans:
        dates = pd.date_range(start, end, freq="B", tz="UTC")
        frames.append(pd.DataFrame({"date": dates, "value": value}))
    frame = pd.concat(frames, ignore_index=True)
    for source in ("price", "chip"):
        (root / source).mkdir(parents=True, exist_ok=True)
        frame.to_feather(root / source / f"{symbol}.feather")


@pytest.fixture()
def market(tmp_path: Path) -> Path:
    # Three liquid names, descending turnover, plus a thin one.
    _write(tmp_path, "1001", [("2020-01-01", "2021-12-31", 900.0)])
    _write(tmp_path, "1002", [("2020-01-01", "2021-12-31", 500.0)])
    _write(tmp_path, "1003", [("2020-01-01", "2021-12-31", 100.0)])
    # Delists mid-2021: liquid in 2020, so it must still be picked FOR 2021.
    _write(tmp_path, "1004", [("2020-01-01", "2021-06-30", 700.0)])
    # Thin: only a handful of bars in 2020, huge turnover on each.
    _write(tmp_path, "1005", [("2020-12-01", "2020-12-10", 99999.0)])
    # An ETF, which must never appear.
    _write(tmp_path, "0050", [("2020-01-01", "2021-12-31", 100000.0)])
    return tmp_path


def test_etfs_and_missing_sources_are_excluded(market: Path) -> None:
    names = eligible_symbols(data_root=market)

    assert "0050" not in names
    assert names == ["1001", "1002", "1003", "1004", "1005"]


def test_ranking_uses_the_prior_year_only(market: Path) -> None:
    turnover = annual_turnover(eligible_symbols(data_root=market), data_root=market)

    ranked = members_for_year(turnover, 2021, Tier("all", 1, 10))

    # 2020 turnover order: 1001 (900) > 1004 (700) > 1002 (500) > 1003 (100).
    # 1005 is thin and excluded by min_bars.
    assert ranked == ["1001", "1004", "1002", "1003"]


def test_membership_is_unchanged_when_the_selection_year_is_rewritten(
    tmp_path: Path,
) -> None:
    """The PIT proof: mutate everything dated on/after the selection date and
    the answer must not move.  If it does, the builder saw the future."""
    before = tmp_path / "before"
    after = tmp_path / "after"
    for root, y2021 in ((before, 10.0), (after, 999999.0)):
        _write(root, "2001", [("2020-01-01", "2020-12-31", 300.0), ("2021-01-01", "2021-12-31", y2021)])
        _write(root, "2002", [("2020-01-01", "2020-12-31", 200.0), ("2021-01-01", "2021-12-31", 1.0)])

    picks = []
    for root in (before, after):
        turnover = annual_turnover(eligible_symbols(data_root=root), data_root=root)
        picks.append(members_for_year(turnover, 2021, Tier("all", 1, 5)))

    assert picks[0] == picks[1] == ["2001", "2002"]


def test_a_name_that_delists_during_the_year_is_still_selected(market: Path) -> None:
    """Dropping it would be survivorship: it was liquid when we had to choose."""
    turnover = annual_turnover(eligible_symbols(data_root=market), data_root=market)

    assert "1004" in members_for_year(turnover, 2021, Tier("all", 1, 10))


def test_thin_names_are_filtered_by_min_bars(market: Path) -> None:
    turnover = annual_turnover(eligible_symbols(data_root=market), data_root=market)

    assert "1005" not in members_for_year(turnover, 2021, Tier("all", 1, 10))
    # ...but it is the top name once the floor is removed, which is exactly the
    # failure the floor exists to prevent.
    assert members_for_year(turnover, 2021, Tier("all", 1, 1), min_bars=1) == ["1005"]


def test_tiers_are_disjoint_and_sized(market: Path) -> None:
    turnover = annual_turnover(eligible_symbols(data_root=market), data_root=market)

    large = members_for_year(turnover, 2021, Tier("large", 1, 2))
    small = members_for_year(turnover, 2021, Tier("mid_small", 3, 4))

    assert large == ["1001", "1004"]
    assert small == ["1002", "1003"]
    assert set(large).isdisjoint(small)


def test_fails_closed_when_the_ranking_year_has_nothing(market: Path) -> None:
    turnover = annual_turnover(eligible_symbols(data_root=market), data_root=market)

    with pytest.raises(PitUniverseError):
        members_for_year(turnover, 1999, Tier("all", 1, 10))
    with pytest.raises(PitUniverseError):
        members_for_year(turnover, 2021, Tier("all", 1, 10), min_bars=10_000)


def test_descriptor_is_content_addressed_and_not_loadable_as_a_frozen_universe(
    market: Path,
) -> None:
    turnover = annual_turnover(eligible_symbols(data_root=market), data_root=market)

    descriptor = build_tier_descriptor(Tier("large", 1, 2), [2021], turnover)

    assert descriptor["schema"] == SCHEMA
    # Must NOT be readable by load_universe(): a PIT tier can never be mistaken
    # for the frozen artifact a booked verdict depends on.
    assert descriptor["schema"] != "invest_ml.universe/v1"
    assert descriptor["membership"]["2021"] == ["1001", "1004"]
    assert union_members(descriptor) == ["1001", "1004"]

    again = build_tier_descriptor(Tier("large", 1, 2), [2021], turnover)
    assert again["members_sha256"] == descriptor["members_sha256"]

    moved = build_tier_descriptor(Tier("large", 1, 3), [2021], turnover)
    assert moved["members_sha256"] != descriptor["members_sha256"]


def test_rejects_nonsense_tier_bounds() -> None:
    with pytest.raises(ValueError):
        Tier("bad", 0, 5)
    with pytest.raises(ValueError):
        Tier("bad", 5, 4)


def test_annual_turnover_fails_closed_on_an_empty_market(tmp_path: Path) -> None:
    (tmp_path / "price").mkdir(parents=True)
    with pytest.raises(PitUniverseError):
        annual_turnover(["nope"], data_root=tmp_path)
