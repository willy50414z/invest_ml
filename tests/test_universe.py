"""Tests for the frozen research-universe artifact (U1).

The freeze exists to stop the pooled universe drifting when the feather set
grows on re-ingest, so the tests pin: deterministic membership, a content hash
that moves with the data, and a loader that fails closed on a tampered file.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from invest_ml.feature.audit import ALL_SOURCES, GLOBAL_FILES
from invest_ml.feature.universe import (
    SCHEMA,
    T1_ALL_SOURCE_REFREEZE_NOTE,
    UniverseDataMismatch,
    build_universe_members,
    freeze_universe,
    load_universe,
    load_universe_artifact,
    refreeze_universe_artifact,
    verify_universe_data,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
REAL_DATA_ROOT = Path("/home/willy/code/invest_lab/data/tw_stock/1d")
TW_LONG_TB_V1 = REPO_ROOT / "universe" / "tw_long_tb_v1.json"
U1_MEMBERS_SHA256 = "4827d34defdf8f60235afeb49645e1f6c28825c87977a8aa5d38f9319d95647f"


def _price(symbol: str) -> pd.DataFrame:
    idx = pd.to_datetime(["2020-01-01", "2020-01-02", "2020-01-03"], utc=True)
    n = len(idx)
    return pd.DataFrame(
        {
            "date": idx,
            "symbol": [symbol] * n,
            "close": [10.5] * n,
            "volume": list(range(n)),
        }
    )


def _chip(symbol: str) -> pd.DataFrame:
    idx = pd.to_datetime(["2020-01-01", "2020-01-02", "2020-01-03"], utc=True)
    n = len(idx)
    return pd.DataFrame(
        {"date": idx, "symbol": [symbol] * n, "foreign_net_chg": list(range(n))}
    )


@pytest.fixture()
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "price").mkdir()
    (tmp_path / "chip").mkdir()
    # 1111,2222 in both; 3333 price-only; 0050 ETF in both.
    for sym in ("1111", "2222", "3333", "0050"):
        _price(sym).to_feather(tmp_path / "price" / f"{sym}.feather")
    for sym in ("1111", "2222", "0050"):
        _chip(sym).to_feather(tmp_path / "chip" / f"{sym}.feather")
    monkeypatch.setenv("INVEST_LAB_TW_STOCK_ROOT", str(tmp_path))
    return tmp_path


def test_members_are_price_chip_intersection_no_etf(data_root: Path) -> None:
    # 3333 is price-only (dropped by intersection), 0050 is an ETF (dropped).
    assert build_universe_members(size=0) == ["1111", "2222"]


def test_members_truncate_and_sort(data_root: Path) -> None:
    assert build_universe_members(size=1) == ["1111"]


def test_freeze_writes_artifact_and_hash(data_root: Path, tmp_path: Path) -> None:
    out = tmp_path / "u" / "univ.json"
    art = freeze_universe(out, size=0, name="test_v1")
    assert out.exists()
    assert art.member_count == 2 and art.members == ["1111", "2222"]
    assert len(art.combined_sha256) == 64
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["schema"] == SCHEMA
    assert payload["member_count"] == 2
    assert payload["combined_sha256"] == art.combined_sha256


def test_round_trip_load(data_root: Path, tmp_path: Path) -> None:
    out = tmp_path / "univ.json"
    art = freeze_universe(out, size=0)
    assert load_universe(out) == art.members
    assert load_universe_artifact(out)["combined_sha256"] == art.combined_sha256


def test_hash_moves_with_data(data_root: Path, tmp_path: Path) -> None:
    before = freeze_universe(tmp_path / "a.json", size=0).combined_sha256
    # rewrite 1111 price with one extra bar -> feather bytes change -> hash moves
    df = _price("1111")
    df.loc[len(df)] = [pd.Timestamp("2020-01-06", tz="UTC"), "1111", 10.5, 99]
    df.to_feather(data_root / "price" / "1111.feather")
    after = freeze_universe(tmp_path / "b.json", size=0).combined_sha256
    assert before != after


def test_load_rejects_wrong_schema(tmp_path: Path) -> None:
    p = tmp_path / "bad.json"
    p.write_text(json.dumps({"schema": "nope", "members": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="schema"):
        load_universe(p)


def test_load_rejects_tampered_members(data_root: Path, tmp_path: Path) -> None:
    out = tmp_path / "univ.json"
    freeze_universe(out, size=0)
    payload = json.loads(out.read_text(encoding="utf-8"))
    payload["members"].append("9999")  # add a name without fixing the hash/count
    out.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError):
        load_universe(out)


# ── C1-5: the frozen list must also pin the DATA behind it ───────────


def _lending(symbol: str, volume: int = 10) -> pd.DataFrame:
    idx = pd.to_datetime(["2020-01-01", "2020-01-02"], utc=True)
    return pd.DataFrame({"date": idx, "lending_txn_volume": [volume] * len(idx)})


def test_verify_passes_on_unchanged_data(data_root: Path, tmp_path: Path) -> None:
    out = tmp_path / "univ.json"
    art = freeze_universe(out, size=0)
    manifest = verify_universe_data(out)
    assert manifest["combined_sha256"] == art.combined_sha256
    assert manifest["expected_sha256"] == art.combined_sha256


def test_verify_raises_when_a_feather_is_rebuilt(
    data_root: Path, tmp_path: Path
) -> None:
    out = tmp_path / "univ.json"
    freeze_universe(out, size=0)
    df = _price("1111")
    df.loc[len(df)] = [pd.Timestamp("2020-01-06", tz="UTC"), "1111", 10.5, 99]
    df.to_feather(data_root / "price" / "1111.feather")
    with pytest.raises(UniverseDataMismatch, match="changed since freeze"):
        verify_universe_data(out)
    with pytest.raises(UniverseDataMismatch):
        load_universe(out, verify_data=True)


def test_manifest_scope_can_cover_the_enriched_sources(
    data_root: Path, tmp_path: Path
) -> None:
    # The failure C1-5 names: members unchanged, but a non-price/chip feather is
    # rebuilt → a different feature matrix.  A price+chip manifest cannot see it.
    (data_root / "lending").mkdir()
    for sym in ("1111", "2222"):
        _lending(sym).to_feather(data_root / "lending" / f"{sym}.feather")
    narrow = tmp_path / "narrow.json"
    wide = tmp_path / "wide.json"
    freeze_universe(narrow, size=0)
    freeze_universe(wide, size=0, manifest_sources=("price", "chip", "lending"))

    _lending("1111", volume=999).to_feather(data_root / "lending" / "1111.feather")
    verify_universe_data(narrow)  # blind to it, by construction
    with pytest.raises(UniverseDataMismatch):
        verify_universe_data(wide)


def test_refreeze_widens_scope_without_changing_members(
    data_root: Path, tmp_path: Path
) -> None:
    out = tmp_path / "univ.json"
    initial = freeze_universe(out, size=0)
    initial_payload = load_universe_artifact(out)

    payload = refreeze_universe_artifact(
        out,
        size=0,
        manifest_sources=ALL_SOURCES,
        manifest_global_files=GLOBAL_FILES,
        note=T1_ALL_SOURCE_REFREEZE_NOTE,
    )

    assert payload["members"] == initial.members
    assert payload["members_sha256"] == initial_payload["members_sha256"]
    assert payload["manifest_sources"] == list(ALL_SOURCES)
    assert payload["manifest_global_files"] == list(GLOBAL_FILES)
    assert payload["combined_sha256"] != initial.combined_sha256
    assert verify_universe_data(out)["combined_sha256"] == payload["combined_sha256"]


def test_refreeze_rejects_member_drift_before_replace(
    data_root: Path, tmp_path: Path
) -> None:
    out = tmp_path / "univ.json"
    freeze_universe(out, size=0)
    before = load_universe_artifact(out)

    _price("1001").to_feather(data_root / "price" / "1001.feather")
    _chip("1001").to_feather(data_root / "chip" / "1001.feather")

    with pytest.raises(UniverseDataMismatch, match="change universe members"):
        refreeze_universe_artifact(out, size=0)

    assert load_universe_artifact(out) == before


def test_widened_scope_returns_manifest_without_comparing(
    data_root: Path, tmp_path: Path
) -> None:
    out = tmp_path / "univ.json"
    freeze_universe(out, size=0)
    manifest = verify_universe_data(out, sources=("price", "chip", "lending"))
    assert manifest["expected_sha256"] is None  # never covered by the frozen digest
    assert manifest["frozen_scope"]["sources"] == ["price", "chip"]


def test_legacy_artifact_without_manifest_sources_still_verifies(
    data_root: Path, tmp_path: Path
) -> None:
    out = tmp_path / "univ.json"
    art = freeze_universe(out, size=0)
    payload = json.loads(out.read_text(encoding="utf-8"))
    payload.pop("manifest_sources")  # as written before C1-5
    payload.pop("manifest_global_files")
    out.write_text(json.dumps(payload), encoding="utf-8")
    assert verify_universe_data(out)["combined_sha256"] == art.combined_sha256


@pytest.mark.skipif(
    not (REAL_DATA_ROOT.is_dir() and TW_LONG_TB_V1.is_file()),
    reason="real frozen universe or invest_lab feathers absent",
)
def test_committed_tw_long_tb_v1_uses_all_source_manifest_and_verifies() -> None:
    payload = load_universe_artifact(TW_LONG_TB_V1)

    assert payload["manifest_sources"] == list(ALL_SOURCES)
    assert payload["manifest_global_files"] == list(GLOBAL_FILES)
    assert payload["member_count"] == 300
    assert payload["members_sha256"] == U1_MEMBERS_SHA256
    assert payload["members"] == sorted(payload["members"])

    manifest = verify_universe_data(TW_LONG_TB_V1, data_root=REAL_DATA_ROOT)
    assert manifest["combined_sha256"] == payload["combined_sha256"]
    assert manifest["expected_sha256"] == payload["combined_sha256"]
