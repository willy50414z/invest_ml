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

from invest_ml.feature.universe import (
    SCHEMA,
    build_universe_members,
    freeze_universe,
    load_universe,
    load_universe_artifact,
)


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
